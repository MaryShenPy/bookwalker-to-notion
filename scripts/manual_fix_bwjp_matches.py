from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from lxml import html
from requests import exceptions as requests_exceptions
from playwright.sync_api import sync_playwright
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

ENRICHED_CSV = PROJECT_ROOT / "data" / "processed" / "bwjp_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "bwjp_missing.csv"
STORAGE_STATE_JSON = PROJECT_ROOT / "data" / "session" / "bwjp_storage_state.json"
LOG_FILE = PROJECT_ROOT / "logs" / "manual_fix_bwjp_matches.log"

BOOKWALKER_LOGIN_URL = "https://member.bookwalker.jp/app/03/login"
BOOKWALKER_CHECK_URL = "https://bookwalker.jp/holdBooks/"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
MAX_STORAGE_STATE_RELOGIN_ATTEMPTS = 2


class InvalidDetailUrlError(ValueError):
    pass


class LoginExpiredError(RuntimeError):
    pass


class DetailPageParseError(RuntimeError):
    pass


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("manual_fix_bwjp_matches")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    sh = logging.StreamHandler()
    fh.setFormatter(formatter)
    sh.setFormatter(formatter)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


def safe_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def random_sleep() -> None:
    time.sleep(random.uniform(BETWEEN_REQUEST_SLEEP_MIN, BETWEEN_REQUEST_SLEEP_MAX))


def load_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    ensure_parent_dir(path)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        if not fieldnames:
            f.write("")
            return
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def save_enriched_and_missing(
    enriched_rows: list[dict[str, Any]],
    missing_rows: list[dict[str, Any]],
    enriched_fieldnames: list[str],
    missing_fieldnames: list[str],
) -> None:
    save_csv(ENRICHED_CSV, enriched_rows, enriched_fieldnames)
    if missing_rows:
        save_csv(MISSING_CSV, missing_rows, missing_fieldnames)
    elif MISSING_CSV.exists():
        MISSING_CSV.unlink()


def clean_text_piece(text: str) -> str:
    text = safe_text(text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def canonical_author_base(text: str) -> str:
    return re.sub(r"\(.*?\)$", "", text).strip()


def author_has_role(text: str) -> bool:
    return bool(re.match(r"^.*?\(.*?\)$", text))


def choose_better_author_variant(existing: str, candidate: str) -> str:
    if not existing:
        return candidate
    if not candidate:
        return existing
    if author_has_role(candidate) and not author_has_role(existing):
        return candidate
    if author_has_role(existing) and not author_has_role(candidate):
        return existing
    if len(candidate) > len(existing):
        return candidate
    return existing


def clean_joined_text_list(values: list[str]) -> str:
    cleaned: list[str] = []
    for v in values:
        v = clean_text_piece(v)
        if v:
            cleaned.append(v)
    if not cleaned:
        return ""
    role_map: dict[str, str] = {}
    for item in cleaned:
        base = canonical_author_base(item)
        role_map[base] = choose_better_author_variant(role_map.get(base, ""), item)
    ordered: list[str] = []
    seen: set[str] = set()
    for item in cleaned:
        base = canonical_author_base(item)
        final = role_map.get(base, item)
        if final in seen:
            continue
        seen.add(final)
        ordered.append(final)
    return "; ".join(ordered)


def normalize_compare_text(text: str) -> str:
    text = safe_text(text)
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def classify_request_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, InvalidDetailUrlError):
        return "invalid_url", str(exc)
    if isinstance(exc, LoginExpiredError):
        return "login_expired", str(exc)
    if isinstance(exc, DetailPageParseError):
        return "parse_error", str(exc)
    if isinstance(exc, requests_exceptions.HTTPError):
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 404:
            return "http_404", "Detail page not found (404). Please check whether the URL is correct."
        if status_code == 403:
            return "http_403", "Access forbidden (403). Login may be invalid or the page may require different access conditions."
        if status_code is not None:
            return f"http_{status_code}", f"HTTP error {status_code}."
        return "http_error", "HTTP error while fetching the detail page."
    if isinstance(exc, (requests_exceptions.ConnectTimeout, requests_exceptions.ReadTimeout, requests_exceptions.Timeout)):
        return "timeout", "Request timed out. This is likely a temporary network issue."
    if isinstance(exc, requests_exceptions.ConnectionError):
        return "connection_error", "Connection failed. Please check your network and try again."
    if isinstance(exc, requests_exceptions.RequestException):
        return "request_error", f"Request failed: {exc}"
    return "unexpected_error", f"Unexpected error: {exc}"


def ensure_storage_state() -> None:
    if STORAGE_STATE_JSON.exists():
        return
    print("storage_state not found, opening browser for manual login...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(BOOKWALKER_LOGIN_URL)
        print("Please login manually, then press Enter here...")
        input()
        page.wait_for_timeout(3000)
        ensure_parent_dir(STORAGE_STATE_JSON)
        context.storage_state(path=str(STORAGE_STATE_JSON))
        browser.close()
    print("storage_state saved.")


def load_storage_cookies() -> dict[str, str]:
    with STORAGE_STATE_JSON.open("r", encoding="utf-8") as f:
        data = json.load(f)
    cookies: dict[str, str] = {}
    for c in data.get("cookies", []):
        name = safe_text(c.get("name"))
        value = safe_text(c.get("value"))
        if name:
            cookies[name] = value
    return cookies


def create_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ja,en-US;q=0.9",
            "Referer": "https://bookwalker.jp/",
            "Connection": "keep-alive",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    for k, v in load_storage_cookies().items():
        session.cookies.set(k, v)
    return session


def detect_storage_state_valid() -> bool:
    if not STORAGE_STATE_JSON.exists():
        return False
    try:
        session = create_session()
        resp = session.get(BOOKWALKER_CHECK_URL, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        text = resp.text
        if "購入済み書籍" in text:
            return True
        if "ログイン" in text:
            return False
        return False
    except Exception:
        return False


def ensure_valid_storage_state(logger: logging.Logger) -> None:
    for attempt in range(1, MAX_STORAGE_STATE_RELOGIN_ATTEMPTS + 1):
        ensure_storage_state()
        if detect_storage_state_valid():
            logger.info("storage_state is valid")
            return
        logger.warning("storage_state invalid on attempt %s", attempt)
        print("Existing storage_state invalid, relogin required.")
        STORAGE_STATE_JSON.unlink(missing_ok=True)
    raise RuntimeError("Unable to create a valid storage_state after relogin attempts.")


def request_get(session: requests.Session, url: str) -> str:
    resp = session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    resp.raise_for_status()
    final_url = str(resp.url)
    if "login" in final_url.lower() or "member.bookwalker.jp" in final_url.lower():
        raise LoginExpiredError("Session appears to have expired and redirected to a login page.")
    return resp.text


def parse_single_dd(tree, label: str) -> str:
    values = tree.xpath(f"//dt[text()='{label}']/following-sibling::dd[1]//a//text()")
    if not values:
        values = tree.xpath(f"//dt[text()='{label}']/following-sibling::dd[1]/text()")
    return clean_joined_text_list(values)


def parse_authors(tree) -> str:
    values = tree.xpath("//dt[text()='著者']/following-sibling::dd[1]//a//text()")
    if not values:
        values = tree.xpath("//dt[text()='著者']/following-sibling::dd[1]//li//text()")
    return clean_joined_text_list(values)


def parse_page_count(tree) -> str:
    txt = clean_joined_text_list(tree.xpath("//dt[text()='ページ概数']/following-sibling::dd[1]//text()"))
    m = re.search(r"(\d+)", txt)
    return m.group(1) if m else ""


def parse_description(tree) -> str:
    desc = tree.xpath("//meta[@name='description']/@content")
    if not desc:
        desc = tree.xpath("//meta[@property='og:description']/@content")
    return clean_text_piece(desc[0]) if desc else ""


def parse_cover_url(tree) -> str:
    cover = tree.xpath("//meta[@property='og:image']/@content")
    return clean_text_piece(cover[0]) if cover else ""


def parse_title(tree) -> str:
    title = "".join(tree.xpath("//h1//text()")).strip()
    if not title:
        og = tree.xpath("//meta[@property='og:title']/@content")
        title = clean_text_piece(og[0]) if og else ""
    return clean_text_piece(title)


def parse_tax_rate_from_text(tax_text: str) -> float:
    tax_text = safe_text(tax_text)
    m_ex = re.search(r"([\d,]+)円", tax_text)
    m_tax = re.search(r"\+消費税\s*([\d,]+)円", tax_text)
    if not m_ex or not m_tax:
        return 0.1
    ex = int(m_ex.group(1).replace(",", ""))
    tax = int(m_tax.group(1).replace(",", ""))
    return tax / ex if ex > 0 else 0.1


def parse_price_info(tree) -> tuple[str, str]:
    included = ""
    excluded = ""
    value_text = clean_joined_text_list(tree.xpath("//p[contains(@class,'t-c-product-action-parts-price__value')]//text()"))
    before_text = clean_joined_text_list(tree.xpath("//p[contains(@class,'t-c-product-action-parts-price__before')]//text()"))
    tax_text = clean_joined_text_list(tree.xpath("//p[contains(@class,'t-c-product-action-parts-price__tax')]//text()"))
    if before_text:
        m_before = re.search(r"([\d,]+)", before_text)
        if m_before:
            included_int = int(m_before.group(1).replace(",", ""))
            included = str(included_int)
            rate = parse_tax_rate_from_text(tax_text)
            excluded = str(round(included_int / (1 + rate)))
    else:
        m_value = re.search(r"([\d,]+)", value_text)
        if m_value:
            included = m_value.group(1).replace(",", "")
        m_tax = re.search(r"([\d,]+)円", tax_text)
        if m_tax:
            excluded = m_tax.group(1).replace(",", "")
    return included, excluded



def normalize_bwjp_tag_text(text: str) -> str:
    text = clean_text_piece(text)
    text = re.sub(r"^[#＃]\s*", "", text)
    return text


def is_meaningful_bwjp_tag(tag: str, publisher: str = "", label: str = "", category: str = "") -> bool:
    tag_n = normalize_compare_text(tag)
    if not tag_n:
        return False

    keep_exact = {"完結", "完结"}
    if tag in keep_exact or tag_n in {normalize_compare_text(x) for x in keep_exact}:
        return True

    excluded_exact = {
        "bookwalker",
        "電子書籍",
        "マンガ",
        "漫画",
        "ラノベ",
        "小説",
        "文芸",
        "実用",
        "雑誌",
        "写真集",
        "bl",
        "tl",
        "新刊",
        "最新刊",
        "最終巻",
        "無料",
        "期間限定無料",
        "試し読み増量版",
        "電子限定版",
        "特典付き",
        "特典付",
        "限定特典",
        "購入特典",
        "書籍ジャンル",
        "ジャンル一覧",
        "無料男性マンガ",
        "無料女性マンガ",
    }
    if tag_n in excluded_exact:
        return False

    for blocked in (publisher, label, category):
        blocked_n = normalize_compare_text(blocked)
        if blocked_n and tag_n == blocked_n:
            return False

    if re.fullmatch(r"\d+", tag_n):
        return False

    return True


def parse_bwjp_tags(tree, publisher: str = "", label: str = "", category: str = "") -> str:
    raw_tags = tree.xpath(
        "//section[contains(@class,'t-c-detail-about-genre')]"
        "//ul[contains(@class,'t-c-detail-about-genre__tag-list')]"
        "//li[contains(@class,'t-o-tag-label')]//a/text()"
    )
    if not raw_tags:
        raw_tags = tree.xpath(
            "//section[contains(@class,'t-c-detail-about-genre')]"
            "//li[contains(@class,'t-o-tag-label')]//a/text()"
        )

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        text = normalize_bwjp_tag_text(item)
        if not text:
            continue
        if not is_meaningful_bwjp_tag(text, publisher=publisher, label=label, category=category):
            continue
        key = normalize_compare_text(text)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(text)

    return "; ".join(cleaned)


def is_valid_bookwalker_detail_url(url: str) -> bool:
    url = safe_text(url)
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.netloc.lower() not in {"bookwalker.jp", "www.bookwalker.jp"}:
        return False
    path = parsed.path or ""
    return bool(re.search(r"/de[0-9a-f\-]+/?$", path, flags=re.IGNORECASE))


def extract_detail_from_url(session: requests.Session, url: str) -> dict[str, str]:
    url = safe_text(url)
    if not is_valid_bookwalker_detail_url(url):
        raise InvalidDetailUrlError("Please enter a BookWalker detail page URL like https://bookwalker.jp/de.../")
    random_sleep()
    html_text = request_get(session, url)
    tree = html.fromstring(html_text)
    title = parse_title(tree)
    description = parse_description(tree)
    cover_url = parse_cover_url(tree)
    series = parse_single_dd(tree, "シリーズ")
    authors = parse_authors(tree)
    label = parse_single_dd(tree, "レーベル")
    publisher = parse_single_dd(tree, "出版社")
    category = parse_single_dd(tree, "カテゴリ")
    tags = parse_bwjp_tags(tree, publisher=publisher, label=label, category=category)
    release_date = parse_single_dd(tree, "配信開始日")
    base_publication_date = parse_single_dd(tree, "底本発行日")
    page_count = parse_page_count(tree)
    price_tax_included, price_tax_excluded = parse_price_info(tree)
    product_id_match = re.search(r"/de([0-9a-f\-]+)/?", url)
    product_id = product_id_match.group(1) if product_id_match else ""
    if not title:
        raise DetailPageParseError("Could not parse the book title from the detail page. The page structure may have changed.")
    return {
        "detail_url": url,
        "product_id": product_id,
        "detail_title": title,
        "title": title,
        "series": series,
        "authors": authors,
        "label": label,
        "publisher": publisher,
        "category": category,
        "tags": tags,
        "release_date": release_date,
        "base_publication_date": base_publication_date,
        "page_count": page_count,
        "price_tax_included": price_tax_included,
        "price_tax_excluded": price_tax_excluded,
        "cover_url": cover_url,
        "description": description,
    }



def update_enriched_row(row: dict[str, str], detail: dict[str, str]) -> None:
    row["bwjp_search_term"] = safe_text(row.get("bwjp_search_term"))
    row["bwjp_match_status"] = "manual_match"
    row["bwjp_detail_url"] = safe_text(detail.get("detail_url"))
    row["bwjp_product_id"] = safe_text(detail.get("product_id"))
    row["bwjp_title"] = safe_text(detail.get("title"))
    row["bwjp_series"] = safe_text(detail.get("series"))
    row["bwjp_authors"] = safe_text(detail.get("authors"))
    row["bwjp_label"] = safe_text(detail.get("label"))
    row["bwjp_publisher"] = safe_text(detail.get("publisher"))
    row["bwjp_category"] = safe_text(detail.get("category"))
    row["bwjp_tags"] = safe_text(detail.get("tags"))
    row["bwjp_release_date"] = safe_text(detail.get("release_date"))
    row["bwjp_base_publication_date"] = safe_text(detail.get("base_publication_date"))
    row["bwjp_page_count"] = safe_text(detail.get("page_count"))
    row["bwjp_price_tax_included"] = safe_text(detail.get("price_tax_included"))
    row["bwjp_price_tax_excluded"] = safe_text(detail.get("price_tax_excluded"))
    row["bwjp_cover_url"] = safe_text(detail.get("cover_url"))


def print_detail_preview(detail: dict[str, str]) -> None:
    print("\n--- Candidate preview ---")
    print(f"Title: {detail.get('title', '')}")
    print(f"Series: {detail.get('series', '')}")
    print(f"Authors: {detail.get('authors', '')}")
    print(f"Label: {detail.get('label', '')}")
    print(f"Publisher: {detail.get('publisher', '')}")
    print(f"Category: {detail.get('category', '')}")
    print(f"Tags: {detail.get('tags', '')}")
    print(f"Release date: {detail.get('release_date', '')}")
    print(f"Base publication date: {detail.get('base_publication_date', '')}")
    print(f"Page count: {detail.get('page_count', '')}")
    print(f"Price tax included: {detail.get('price_tax_included', '')}")
    print(f"Price tax excluded: {detail.get('price_tax_excluded', '')}")
    print(f"Product ID: {detail.get('product_id', '')}")
    print(f"URL: {detail.get('detail_url', '')}")
    print("-------------------------\n")


def resolve_single_record(
    session: requests.Session,
    logger: logging.Logger,
    enriched_rows: list[dict[str, Any]],
    record_id: str,
    title_display: str,
) -> requests.Session:
    print(f"\nManual modify record_id={record_id}")
    print(f"Title: {title_display}")

    while True:
        user_input = input("BookWalker URL / skip / quit: ").strip()

        if user_input == "skip":
            return session

        if user_input == "quit":
            raise KeyboardInterrupt

        try:
            detail = extract_detail_from_url(session, user_input)
            print_detail_preview(detail)

            confirm = input("Confirm? yes/no: ").strip().lower()
            if confirm not in {"yes", "y"}:
                continue

            found = False
            for row in enriched_rows:
                if safe_text(row.get("record_id")) == record_id:
                    update_enriched_row(row, detail)
                    found = True
                    break

            if not found:
                new_row = {
                    "record_id": record_id,
                    "bwjp_search_term": "",
                    "bwjp_match_status": "manual_match",
                    "bwjp_detail_url": safe_text(detail.get("detail_url")),
                    "bwjp_product_id": safe_text(detail.get("product_id")),
                    "bwjp_title": safe_text(detail.get("title")),
                    "bwjp_series": safe_text(detail.get("series")),
                    "bwjp_authors": safe_text(detail.get("authors")),
                    "bwjp_label": safe_text(detail.get("label")),
                    "bwjp_publisher": safe_text(detail.get("publisher")),
                    "bwjp_category": safe_text(detail.get("category")),
                    "bwjp_tags": safe_text(detail.get("tags")),
                    "bwjp_release_date": safe_text(detail.get("release_date")),
                    "bwjp_base_publication_date": safe_text(detail.get("base_publication_date")),
                    "bwjp_page_count": safe_text(detail.get("page_count")),
                    "bwjp_price_tax_included": safe_text(detail.get("price_tax_included")),
                    "bwjp_price_tax_excluded": safe_text(detail.get("price_tax_excluded")),
                    "bwjp_cover_url": safe_text(detail.get("cover_url")),
                }
                enriched_rows.append(new_row)

            logger.info("record_id %s manually modified", record_id)
            print(f"record_id {record_id} updated.")
            return session

        except Exception as e:
            error_kind, error_message = classify_request_exception(e)
            logger.warning("failed for record_id %s [%s]: %s", record_id, error_kind, e)
            print(f"Failed [{error_kind}]: {error_message}")

            if error_kind == "login_expired":
                print("Re-validating storage_state and recreating session...")
                ensure_valid_storage_state(logger)
                session = create_session()
            elif error_kind in {
                "timeout",
                "connection_error",
                "request_error",
                "http_403",
                "http_429",
                "http_500",
                "http_502",
                "http_503",
                "http_504",
                "unexpected_error",
            }:
                print("Recreating session and you can try again.")
                session = create_session()


def main() -> None:
    logger = setup_logger()
    logger.info("manual_fix_bwjp_matches started")
    print("manual_fix_bwjp_matches started")

    ensure_valid_storage_state(logger)

    enriched_rows = load_csv(ENRICHED_CSV)
    missing_rows = load_csv(MISSING_CSV)

    print(f"Missing path: {MISSING_CSV}")
    print(f"Missing rows loaded: {len(missing_rows)}")

    if not enriched_rows:
        print("No enriched rows.")
        return

    enriched_fieldnames = list(enriched_rows[0].keys())
    if "bwjp_tags" not in enriched_fieldnames:
        insert_at = enriched_fieldnames.index("bwjp_category") + 1 if "bwjp_category" in enriched_fieldnames else len(enriched_fieldnames)
        enriched_fieldnames.insert(insert_at, "bwjp_tags")
        for row in enriched_rows:
            row.setdefault("bwjp_tags", "")
    missing_fieldnames = list(missing_rows[0].keys()) if missing_rows else [
        "record_id",
        "title_raw",
        "publisher_canonical",
        "query_title",
        "missing_reason",
        "candidate_titles",
    ]

    session = create_session()

    idx = 0
    while idx < len(missing_rows):
        miss = missing_rows[idx]
        record_id = safe_text(miss.get("record_id"))
        title_raw = safe_text(miss.get("title_raw"))
        publisher_canonical = safe_text(miss.get("publisher_canonical"))

        print(f"\n[{idx + 1}/{len(missing_rows)}] {title_raw}")
        if publisher_canonical:
            print(f"Publisher: {publisher_canonical}")

        while True:
            user_input = input("BookWalker URL / no luck / skip / quit: ").strip()

            if user_input == "skip":
                idx += 1
                break

            if user_input == "quit":
                save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
                return

            if user_input == "no luck":
                save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
                idx += 1
                break

            try:
                detail = extract_detail_from_url(session, user_input)
                print_detail_preview(detail)

                confirm = input("Confirm? yes/no: ").strip().lower()
                if confirm not in {"yes", "y"}:
                    continue

                found = False
                for row in enriched_rows:
                    if safe_text(row.get("record_id")) == record_id:
                        update_enriched_row(row, detail)
                        found = True
                        break

                if not found:
                    new_row = {
                        "record_id": record_id,
                        "bwjp_search_term": safe_text(miss.get("query_title")),
                        "bwjp_match_status": "manual_match",
                        "bwjp_detail_url": safe_text(detail.get("detail_url")),
                        "bwjp_product_id": safe_text(detail.get("product_id")),
                        "bwjp_title": safe_text(detail.get("title")),
                        "bwjp_series": safe_text(detail.get("series")),
                        "bwjp_authors": safe_text(detail.get("authors")),
                        "bwjp_label": safe_text(detail.get("label")),
                        "bwjp_publisher": safe_text(detail.get("publisher")),
                        "bwjp_category": safe_text(detail.get("category")),
                        "bwjp_tags": safe_text(detail.get("tags")),
                        "bwjp_release_date": safe_text(detail.get("release_date")),
                        "bwjp_base_publication_date": safe_text(detail.get("base_publication_date")),
                        "bwjp_page_count": safe_text(detail.get("page_count")),
                        "bwjp_price_tax_included": safe_text(detail.get("price_tax_included")),
                        "bwjp_price_tax_excluded": safe_text(detail.get("price_tax_excluded")),
                        "bwjp_cover_url": safe_text(detail.get("cover_url")),
                    }
                    enriched_rows.append(new_row)

                missing_rows = [r for r in missing_rows if safe_text(r.get("record_id")) != record_id]
                save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
                logger.info("record_id %s manually resolved", record_id)
                break

            except Exception as e:
                error_kind, error_message = classify_request_exception(e)
                logger.warning("failed for record_id %s [%s]: %s", record_id, error_kind, e)
                print(f"Failed [{error_kind}]: {error_message}")

                if error_kind == "login_expired":
                    print("Re-validating storage_state and recreating session...")
                    ensure_valid_storage_state(logger)
                    session = create_session()
                elif error_kind in {
                    "timeout",
                    "connection_error",
                    "request_error",
                    "http_403",
                    "http_429",
                    "http_500",
                    "http_502",
                    "http_503",
                    "http_504",
                    "unexpected_error",
                }:
                    print("Recreating session and you can try again.")
                    session = create_session()

    save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)

    while True:
        answer = input("\nAre there any other record IDs to modify? yes/no: ").strip().lower()

        if answer in {"no", "n"}:
            break

        if answer not in {"yes", "y"}:
            print("Please answer yes or no.")
            continue

        record_id = input("Record ID: ").strip()
        if not record_id:
            print("Record ID cannot be empty.")
            continue

        existing_row = next((row for row in enriched_rows if safe_text(row.get("record_id")) == record_id), None)
        title_display = ""
        if existing_row:
            title_display = (
                safe_text(existing_row.get("bwjp_title"))
                or safe_text(existing_row.get("title_raw"))
                or record_id
            )
        else:
            title_display = record_id

        try:
            session = resolve_single_record(
                session=session,
                logger=logger,
                enriched_rows=enriched_rows,
                record_id=record_id,
                title_display=title_display,
            )
            save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
        except KeyboardInterrupt:
            save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
            return

    save_enriched_and_missing(enriched_rows, missing_rows, enriched_fieldnames, missing_fieldnames)
    print("All missing rows processed.")


if __name__ == "__main__":
    main()