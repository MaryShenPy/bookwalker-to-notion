from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import requests
from lxml import html
from playwright.sync_api import sync_playwright
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_CSV = PROJECT_ROOT / "data" / "processed" / "metadata_query_input.csv"
OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "bwjp_enriched.csv"
OUTPUT_MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "bwjp_missing.csv"
PROGRESS_JSON = PROJECT_ROOT / "data" / "session" / "bwjp_progress.json"
STORAGE_STATE_JSON = PROJECT_ROOT / "data" / "session" / "bwjp_storage_state.json"
LOG_FILE = PROJECT_ROOT / "logs" / "fetch_bwjp_metadata.log"

BOOKWALKER_LOGIN_URL = "https://member.bookwalker.jp/app/03/login"
BOOKWALKER_CHECK_URL = "https://bookwalker.jp/holdBooks/"
SEARCH_URL_TEMPLATE = "https://bookwalker.jp/search/?qcat=&word={query}&order=score&np=1"

ROW_MAX_RETRIES = 3
DETAIL_MAX_CANDIDATES = 3
EARLY_STOP_SCORE = 170

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
PROGRESS_LOG_INTERVAL = 50

OUTPUT_FIELDNAMES = [
    "record_id",
    "bwjp_search_term",
    "bwjp_match_status",
    "bwjp_detail_url",
    "bwjp_product_id",
    "bwjp_title",
    "bwjp_series",
    "bwjp_authors",
    "bwjp_label",
    "bwjp_publisher",
    "bwjp_category",
    "bwjp_tags",
    "bwjp_release_date",
    "bwjp_base_publication_date",
    "bwjp_page_count",
    "bwjp_price_tax_included",
    "bwjp_price_tax_excluded",
    "bwjp_cover_url",
]

MISSING_FIELDNAMES = [
    "record_id",
    "title_raw",
    "publisher_canonical",
    "query_title",
    "missing_reason",
    "candidate_titles",
]


class BwjpError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("fetch_bwjp_metadata")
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


def safe_text(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_parent_dir(path)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_progress() -> dict[str, Any]:
    if not PROGRESS_JSON.exists():
        return {}
    with PROGRESS_JSON.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_progress(data: dict[str, Any]) -> None:
    ensure_parent_dir(PROGRESS_JSON)
    with PROGRESS_JSON.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def random_sleep() -> None:
    time.sleep(random.uniform(BETWEEN_REQUEST_SLEEP_MIN, BETWEEN_REQUEST_SLEEP_MAX))


def append_or_replace_by_record_id(
    existing_rows: list[dict[str, Any]],
    new_row: dict[str, Any],
) -> list[dict[str, Any]]:
    record_id = safe_text(new_row.get("record_id"))
    replaced = False
    output: list[dict[str, Any]] = []

    for row in existing_rows:
        if safe_text(row.get("record_id")) == record_id:
            output.append(new_row)
            replaced = True
        else:
            output.append(row)

    if not replaced:
        output.append(new_row)

    return output


def remove_by_record_id(rows: list[dict[str, Any]], record_id: str) -> list[dict[str, Any]]:
    return [row for row in rows if safe_text(row.get("record_id")) != record_id]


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
        return "購入済み書籍" in text and "ログイン" not in text
    except Exception:
        return False


def ensure_valid_storage_state(logger: logging.Logger) -> None:
    ensure_storage_state()
    if detect_storage_state_valid():
        return
    logger.warning("Existing storage_state is invalid. Re-login required.")
    STORAGE_STATE_JSON.unlink(missing_ok=True)
    ensure_storage_state()
    if not detect_storage_state_valid():
        raise RuntimeError("storage_state was recreated, but validation still failed.")


def strip_bw_prefix_tags(text: str) -> str:
    text = safe_text(text)
    if not text:
        return ""
    while True:
        new_text = re.sub(
            r"^\s*【(最新刊|最終巻|完結|無料|期間限定無料|試し読み増量版|電子限定版|特典付き|特典付)】\s*",
            "",
            text,
        )
        if new_text == text:
            break
        text = new_text.strip()
    return text


def strip_bw_suffix_tags(text: str) -> str:
    text = safe_text(text)
    if not text:
        return ""
    while True:
        new_text = re.sub(r"\s*【(期間限定無料|無料|試し読み増量版|電子限定版|特典付き|特典付)】\s*$", "", text)
        if new_text == text:
            break
        text = new_text.strip()
    return text


def normalize_compare_text(text: str) -> str:
    text = strip_bw_prefix_tags(text)
    text = strip_bw_suffix_tags(text)
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def normalize_match_text(text: str) -> str:
    text = normalize_compare_text(text)
    text = re.sub(r"[·・‧•．\-\–\—_:：,，.。!！?？/／\\|()\[\]{}「」『』【】〈〉《》\"'`~]+", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def strip_common_suffix(text: str) -> str:
    s = normalize_compare_text(text)
    if not s:
        return ""
    while True:
        new_s = re.sub(r"\s*[【\[].*?[】\]]\s*$", "", s)
        new_s = re.sub(r"\s*[（(].*?[）)]\s*$", "", new_s)
        if new_s == s:
            break
        s = new_s.strip()
    return s.strip()


def extract_volume_number(text: str) -> str:
    s = normalize_compare_text(text)
    patterns = [
        r"第\s*0*(\d{1,3})\s*[巻卷冊集部話回]",
        r"[\(（]\s*0*(\d{1,3})\s*[\)）]",
        r"\b(?:vol\.?|volume)\s*0*(\d{1,3})\b",
        r"\b0*(\d{1,3})\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, s, flags=re.IGNORECASE)
        if m:
            return str(int(m.group(1)))
    return ""


def title_core_for_match(text: str) -> str:
    s = normalize_match_text(text)
    s = re.sub(r"(第\d{1,3}[巻卷冊集部話回])$", "", s)
    s = re.sub(r"[\(（]\d{1,3}[\)）]$", "", s)
    s = re.sub(r"\b0*\d{1,3}\b$", "", s)
    return s.strip()


def title_similarity(a: str, b: str) -> float:
    a = normalize_match_text(a)
    b = normalize_match_text(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    common = sum(1 for x, y in zip(a, b) if x == y)
    return common / max(len(a), len(b))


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
    existing_has_role = author_has_role(existing)
    candidate_has_role = author_has_role(candidate)
    if candidate_has_role and not existing_has_role:
        return candidate
    if existing_has_role and not candidate_has_role:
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


def classify_exception(exc: Exception, fallback_message: str = "") -> tuple[str, str]:
    if isinstance(exc, BwjpError):
        return exc.code, safe_text(exc) or fallback_message or exc.code
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout", fallback_message or "Request timed out"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "connection_error", fallback_message or "Connection failed"
    if isinstance(exc, requests.exceptions.HTTPError):
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if status_code == 403:
            return "http_403", "HTTP 403 Forbidden"
        if status_code == 404:
            return "http_404", "HTTP 404 Not Found"
        if status_code == 429:
            return "http_429", "HTTP 429 Too Many Requests"
        if status_code is not None:
            return f"http_{status_code}", f"HTTP {status_code}"
        return "http_error", fallback_message or "HTTP error"
    if isinstance(exc, requests.exceptions.RequestException):
        return "request_error", fallback_message or safe_text(exc) or "Request error"
    return "unexpected_error", fallback_message or safe_text(exc) or "Unexpected error"


def should_rebuild_session(error_code: str) -> bool:
    return error_code in {"login_expired", "timeout", "connection_error", "request_error", "http_403", "http_429"}


def request_get(session: requests.Session, url: str) -> str:
    try:
        resp = session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    except requests.exceptions.Timeout as exc:
        raise BwjpError("timeout", "Request timed out") from exc
    except requests.exceptions.ConnectionError as exc:
        raise BwjpError("connection_error", "Connection failed") from exc
    except requests.exceptions.RequestException as exc:
        code, message = classify_exception(exc)
        raise BwjpError(code, message) from exc

    text = resp.text
    if resp.status_code == 403:
        raise BwjpError("http_403", f"HTTP 403 for {url}")
    if resp.status_code == 404:
        raise BwjpError("http_404", f"HTTP 404 for {url}")
    if resp.status_code == 429:
        raise BwjpError("http_429", f"HTTP 429 for {url}")
    if resp.status_code >= 400:
        raise BwjpError(f"http_{resp.status_code}", f"HTTP {resp.status_code} for {url}")
    if "https://member.bookwalker.jp/" in safe_text(resp.url) and "login" in safe_text(resp.url).lower():
        raise BwjpError("login_expired", "Session redirected to BookWalker login page")
    if "/holdBooks/" in url and "購入済み書籍" not in text and "ログイン" in text:
        raise BwjpError("login_expired", "Storage state is invalid or expired")
    return text


def build_search_url(term: str) -> str:
    return SEARCH_URL_TEMPLATE.format(query=quote_plus(term))


def build_search_terms(row):
    query_title_raw = safe_text(row.get("query_title_raw"))
    query_title_normalized = safe_text(row.get("query_title_normalized"))
    query_title_publisher = safe_text(row.get("query_title_publisher"))

    terms = []
    seen = set()

    def add_term(source, term):
        normalized = normalize_compare_text(term)
        if not term or not normalized or normalized in seen:
            return
        seen.add(normalized)
        terms.append((source, term))

    add_term("query_title_raw", query_title_raw)
    add_term("query_title_normalized", query_title_normalized)
    add_term("query_title_publisher", query_title_publisher)

    return terms


def search_books(session: requests.Session, term: str) -> str:
    return request_get(session, build_search_url(term))


def parse_search_results(html_text: str) -> list[dict[str, str]]:
    tree = html.fromstring(html_text)
    cards = tree.xpath("//div[contains(@class,'m-book-item')]")
    out: list[dict[str, str]] = []
    for c in cards:
        title = "".join(c.xpath(".//p[contains(@class,'m-book-item__title')]//text()")).strip()
        href = c.xpath(".//a[contains(@href,'/de')]/@href")
        author = clean_joined_text_list(c.xpath(".//p[contains(@class,'m-book-item__author')]//text()"))
        publisher = clean_joined_text_list(c.xpath(".//p[contains(@class,'m-book-item__label')]//text()"))
        if not href:
            continue
        url = href[0]
        if url.startswith("/"):
            url = "https://bookwalker.jp" + url
        out.append(
            {
                "search_title": clean_text_piece(title),
                "url": url.split("?")[0],
                "search_author": author,
                "search_publisher": publisher,
            }
        )
    return out


def fetch_detail(session: requests.Session, url: str) -> str:
    return request_get(session, url)


def parse_single_dd(tree: html.HtmlElement, label: str) -> str:
    values = tree.xpath(f"//dt[text()='{label}']/following-sibling::dd[1]//a//text()")
    if not values:
        values = tree.xpath(f"//dt[text()='{label}']/following-sibling::dd[1]/text()")
    return clean_joined_text_list(values)


def parse_authors(tree: html.HtmlElement) -> str:
    values = tree.xpath("//dt[text()='著者']/following-sibling::dd[1]//a//text()")
    if not values:
        values = tree.xpath("//dt[text()='著者']/following-sibling::dd[1]//li//text()")
    return clean_joined_text_list(values)


def parse_page_count(tree: html.HtmlElement) -> str:
    txt = clean_joined_text_list(tree.xpath("//dt[text()='ページ概数']/following-sibling::dd[1]//text()"))
    m = re.search(r"(\d+)", txt)
    return m.group(1) if m else ""


def parse_description(tree: html.HtmlElement) -> str:
    desc = tree.xpath("//meta[@name='description']/@content")
    if not desc:
        desc = tree.xpath("//meta[@property='og:description']/@content")
    return clean_text_piece(desc[0]) if desc else ""


def parse_cover_url(tree: html.HtmlElement) -> str:
    cover = tree.xpath("//meta[@property='og:image']/@content")
    return clean_text_piece(cover[0]) if cover else ""


def parse_title(tree: html.HtmlElement) -> str:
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


def parse_price_info(tree: html.HtmlElement) -> tuple[str, str]:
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
            excluded = str(round(included_int / (1 + max(rate, 0.1))))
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
        "無料少年マンガ",
        "無料少女マンガ",
        "無料青年マンガ",
        "無料レディースマンガ",
        "無料bl",
        "無料tl",
    }
    if tag_n in excluded_exact:
        return False

    keep_exact = {"完結"}
    if tag in keep_exact or tag_n in {normalize_compare_text(x) for x in keep_exact}:
        return True

    for blocked in (publisher, label, category):
        blocked_n = normalize_compare_text(blocked)
        if blocked_n and tag_n == blocked_n:
            return False

    if re.fullmatch(r"\d+", tag_n):
        return False

    return True


def parse_bwjp_tags(tree: html.HtmlElement, publisher: str = "", label: str = "", category: str = "") -> str:
    raw_tags = tree.xpath(
        "//section[contains(@class,'t-c-detail-about-genre')]"
        "//ul[contains(@class,'t-c-detail-about-genre__tag-list')]"
        "//li[contains(@class,'t-o-tag-label')]//a/text()"
    )

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        part = normalize_bwjp_tag_text(item)
        if not part or not is_meaningful_bwjp_tag(part, publisher=publisher, label=label, category=category):
            continue
        key = normalize_compare_text(part)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(part)

    return "; ".join(cleaned)


def parse_detail(html_text: str, url: str) -> dict[str, str]:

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


def has_meaningful_suffix(input_title: str, candidate_title: str) -> bool:
    input_base = normalize_compare_text(input_title)
    candidate_base = normalize_compare_text(candidate_title)
    if not input_base or not candidate_base:
        return False
    candidate_stripped_n = normalize_compare_text(strip_common_suffix(candidate_title))
    input_stripped_n = normalize_compare_text(strip_common_suffix(input_title))
    if candidate_stripped_n == input_stripped_n:
        return False
    return candidate_base != input_base


def score_search_candidate(row: dict[str, str], search_title: str) -> int:
    input_title = safe_text(row.get("title_raw"))
    input_title_norm = safe_text(row.get("title_normalized"))
    input_title_base = strip_common_suffix(input_title)
    input_title_norm_base = strip_common_suffix(input_title_norm)
    search_title_base = strip_common_suffix(search_title)
    score = 0
    normalized_search = normalize_match_text(search_title)
    normalized_search_base = normalize_match_text(search_title_base)
    normalized_input = normalize_match_text(input_title)
    normalized_input_norm = normalize_match_text(input_title_norm)
    normalized_input_base = normalize_match_text(input_title_base)
    normalized_input_norm_base = normalize_match_text(input_title_norm_base)

    if normalized_search and normalized_input and normalized_search == normalized_input:
        score += 260
    elif normalized_search_base and normalized_input and normalized_search_base == normalized_input:
        score += 240
    elif normalized_search_base and normalized_input_base and normalized_search_base == normalized_input_base:
        score += 230
    elif normalized_search and normalized_input_norm and normalized_search == normalized_input_norm:
        score += 225
    elif normalized_search_base and normalized_input_norm_base and normalized_search_base == normalized_input_norm_base:
        score += 215
    else:
        sim = max(
            title_similarity(input_title, search_title),
            title_similarity(input_title_norm, search_title),
            title_similarity(input_title_base, search_title_base),
        )
        if sim >= 0.97:
            score += 120
        elif sim >= 0.93:
            score += 90
        elif sim >= 0.88:
            score += 45
        else:
            score -= 60

    input_volume = extract_volume_number(input_title)
    search_volume = extract_volume_number(search_title)
    if input_volume and search_volume:
        score += 55 if input_volume == search_volume else -320

    input_core = title_core_for_match(input_title)
    search_core = title_core_for_match(search_title)
    if input_core and search_core and input_core == search_core:
        score += 20

    if has_meaningful_suffix(input_title, search_title):
        score -= 130

    if normalized_input and normalized_search and normalized_input in normalized_search and normalized_input != normalized_search:
        extra = normalized_search.replace(normalized_input, "", 1)
        if re.search(r"\d", extra):
            score -= 240

    return score


def score_detail(
    row: dict[str, str],
    search_source: str,
    search_term: str,
    search_title: str,
    detail: dict[str, str],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    input_title = safe_text(row.get("title_raw"))
    input_title_norm = safe_text(row.get("title_normalized"))
    input_publisher = safe_text(row.get("publisher_canonical"))
    detail_title = safe_text(detail.get("detail_title"))
    detail_publisher = safe_text(detail.get("publisher"))
    input_title_base = strip_common_suffix(input_title)
    input_title_norm_base = strip_common_suffix(input_title_norm)
    detail_title_base = strip_common_suffix(detail_title)

    norm_sim = max(
        title_similarity(input_title_norm, detail_title),
        title_similarity(input_title, detail_title),
        title_similarity(search_term, detail_title),
        title_similarity(input_title_base, detail_title_base),
    )

    if normalize_match_text(input_title) == normalize_match_text(detail_title):
        score += 170
        reasons.append("exact_title")
    elif normalize_match_text(input_title_base) and normalize_match_text(input_title_base) == normalize_match_text(detail_title_base):
        score += 155
        reasons.append("exact_title_allowed_suffix")
    elif input_title_norm and normalize_match_text(input_title_norm) == normalize_match_text(detail_title):
        score += 150
        reasons.append("exact_normalized_title")
    elif input_title_norm_base and normalize_match_text(input_title_norm_base) == normalize_match_text(detail_title_base):
        score += 145
        reasons.append("exact_normalized_title_allowed_suffix")
    elif norm_sim >= 0.92:
        score += 85
        reasons.append("high_similarity")
    elif norm_sim >= 0.80:
        score += 45
        reasons.append("medium_similarity")
    else:
        score -= 40
        reasons.append("low_similarity")

    input_volume = extract_volume_number(input_title)
    detail_volume = extract_volume_number(detail_title)
    if input_volume and detail_volume:
        if input_volume == detail_volume:
            score += 50
            reasons.append("volume_match")
        else:
            score -= 220
            reasons.append(f"volume_mismatch_{input_volume}_vs_{detail_volume}")

    if input_publisher and detail_publisher and normalize_compare_text(input_publisher) == normalize_compare_text(detail_publisher):
        score += 20
        reasons.append("publisher_match")

    if search_source == "query_title_raw":
        score += 10
    elif search_source == "query_title_normalized":
        score += 6
    elif search_source == "query_title_publisher":
        score += 4

    if search_title and normalize_match_text(strip_common_suffix(search_title)) == normalize_match_text(detail_title_base):
        score += 12
        reasons.append("search_title_match")

    if not detail.get("release_date"):
        score -= 5
        reasons.append("release_date_missing")

    return score, reasons


def make_result_payload(row: dict[str, str], best: dict[str, Any], match_status: str, error: str = "") -> dict[str, Any]:
    return {
        "record_id": safe_text(row.get("record_id")),
        "bwjp_search_term": best.get("search_term", ""),
        "bwjp_match_status": match_status,
        "bwjp_detail_url": best.get("detail_url", ""),
        "bwjp_product_id": best.get("product_id", ""),
        "bwjp_title": best.get("title", ""),
        "bwjp_series": best.get("series", ""),
        "bwjp_authors": best.get("authors", ""),
        "bwjp_label": best.get("label", ""),
        "bwjp_publisher": best.get("publisher", ""),
        "bwjp_category": best.get("category", ""),
        "bwjp_tags": best.get("tags", ""),
        "bwjp_release_date": best.get("release_date", ""),
        "bwjp_base_publication_date": best.get("base_publication_date", ""),
        "bwjp_page_count": best.get("page_count", ""),
        "bwjp_price_tax_included": best.get("price_tax_included", ""),
        "bwjp_price_tax_excluded": best.get("price_tax_excluded", ""),
        "bwjp_cover_url": best.get("cover_url", ""),
        "bwjp_error": error,
        "candidate_titles": best.get("candidate_titles", []),
    }


def choose_best_detail(
    session: requests.Session,
    row: dict[str, str],
    logger: logging.Logger,
) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    best_score = -10**9
    last_error = ""
    best_candidate_titles: list[str] = []

    for source, term in build_search_terms(row):
        try:
            html_text = search_books(session, term)
            random_sleep()
            candidates = parse_search_results(html_text)

            ranked_candidates = []
            for c in candidates:
                score = score_search_candidate(row, c["search_title"])
                cc = dict(c)
                cc["search_score"] = score
                ranked_candidates.append(cc)

            ranked_candidates.sort(key=lambda x: x["search_score"], reverse=True)
            candidate_titles_for_term = [safe_text(c.get("search_title")) for c in ranked_candidates[:5] if safe_text(c.get("search_title"))]

            for candidate in ranked_candidates[:DETAIL_MAX_CANDIDATES]:
                try:
                    detail_html = fetch_detail(session, candidate["url"])
                    detail = parse_detail(detail_html, candidate["url"])
                except Exception as exc:
                    last_error = str(exc)
                    logger.warning("Failed to fetch detail %s: %s", candidate["url"], exc)
                    continue

                score, reasons = score_detail(row, source, term, candidate.get("search_title", ""), detail)

                if score > best_score:
                    best_score = score
                    best_candidate_titles = candidate_titles_for_term
                    best = {
                        **detail,
                        "search_source": source,
                        "search_term": term,
                        "match_score": str(score),
                        "match_notes": " | ".join(reasons),
                        "search_title": candidate.get("search_title", ""),
                        "candidate_titles": candidate_titles_for_term,
                    }

                    if source == "title_raw" and score >= EARLY_STOP_SCORE and "volume_mismatch" not in best["match_notes"]:
                        return make_result_payload(row, best, "matched", "")
        except Exception as exc:
            last_error = str(exc)
            continue

    if best is None:
        return {
            "record_id": safe_text(row.get("record_id")),
            "bwjp_search_term": "",
            "bwjp_match_status": "not_found",
            "bwjp_detail_url": "",
            "bwjp_product_id": "",
            "bwjp_title": "",
            "bwjp_series": "",
            "bwjp_authors": "",
            "bwjp_label": "",
            "bwjp_publisher": "",
            "bwjp_category": "",
            "bwjp_tags": "",
            "bwjp_release_date": "",
            "bwjp_base_publication_date": "",
            "bwjp_page_count": "",
            "bwjp_price_tax_included": "",
            "bwjp_price_tax_excluded": "",
            "bwjp_cover_url": "",
            "bwjp_error": last_error or "No candidate found",
            "candidate_titles": best_candidate_titles,
        }

    match_status = "matched" if best_score >= 60 else "needs_review"
    return make_result_payload(row, best, match_status, "")


def process_row(
    session: requests.Session,
    row: dict[str, str],
    logger: logging.Logger,
) -> dict[str, Any]:
    result = choose_best_detail(session, row, logger)
    output: dict[str, Any] = dict(row)
    output.update(
        {
            "record_id": result.get("record_id", safe_text(row.get("record_id"))),
            "bwjp_search_term": result.get("bwjp_search_term", ""),
            "bwjp_match_status": result.get("bwjp_match_status", ""),
            "bwjp_detail_url": result.get("bwjp_detail_url", ""),
            "bwjp_product_id": result.get("bwjp_product_id", ""),
            "bwjp_title": result.get("bwjp_title", ""),
            "bwjp_series": result.get("bwjp_series", ""),
            "bwjp_authors": result.get("bwjp_authors", ""),
            "bwjp_label": result.get("bwjp_label", ""),
            "bwjp_publisher": result.get("bwjp_publisher", ""),
            "bwjp_category": result.get("bwjp_category", ""),
            "bwjp_tags": result.get("bwjp_tags", ""),
            "bwjp_release_date": result.get("bwjp_release_date", ""),
            "bwjp_base_publication_date": result.get("bwjp_base_publication_date", ""),
            "bwjp_page_count": result.get("bwjp_page_count", ""),
            "bwjp_price_tax_included": result.get("bwjp_price_tax_included", ""),
            "bwjp_price_tax_excluded": result.get("bwjp_price_tax_excluded", ""),
            "bwjp_cover_url": result.get("bwjp_cover_url", ""),
        }
    )
    output["bwjp_error"] = result.get("bwjp_error", "")
    output["candidate_titles"] = result.get("candidate_titles", [])
    return output


def should_skip_before_start(record_id: str, next_start_record_id: str) -> bool:
    if not record_id or not next_start_record_id:
        return False
    if record_id.isdigit() and next_start_record_id.isdigit():
        return int(record_id) < int(next_start_record_id)
    return record_id < next_start_record_id


def build_missing_row(processed: dict[str, Any]) -> dict[str, str]:
    missing_reason = safe_text(processed.get("bwjp_error"))
    if not missing_reason:
        status = safe_text(processed.get("bwjp_match_status"))
        if status == "needs_review":
            missing_reason = "Candidate needs manual review"
        elif status == "not_found":
            missing_reason = "No candidate found"
        elif status == "error":
            missing_reason = "Unexpected row failure"
        else:
            missing_reason = status or "Unmatched"

    candidate_titles = processed.get("candidate_titles", [])
    if isinstance(candidate_titles, str):
        candidate_titles_joined = candidate_titles
    else:
        candidate_titles_joined = " | ".join([safe_text(x) for x in candidate_titles if safe_text(x)])

    return {
        "record_id": safe_text(processed.get("record_id")),
        "title_raw": safe_text(processed.get("title_raw")),
        "publisher_canonical": safe_text(processed.get("publisher_canonical")),
        "query_title": safe_text(processed.get("bwjp_search_term")),
        "missing_reason": missing_reason,
        "candidate_titles": candidate_titles_joined,
    }


def build_progress_payload(
    last_processed_record_id: str,
    processed_total: int,
    stopped_reason: str,
) -> dict[str, Any]:
    next_start_record_id = ""
    if last_processed_record_id.isdigit():
        next_start_record_id = str(int(last_processed_record_id) + 1)
    return {
        "last_processed_record_id": last_processed_record_id,
        "next_start_record_id": next_start_record_id,
        "processed_total": processed_total,
        "stopped_reason": stopped_reason,
    }


def main() -> None:
    logger = setup_logger()
    ensure_valid_storage_state(logger)
    session = create_session()

    rows = load_csv_rows(INPUT_CSV)
    rows = [r for r in rows if safe_text(r.get("market_guess")).upper() == "JP"]
    if not rows:
        logger.info("No JP rows found in input.")
        return

    enriched_rows = load_csv_rows(OUTPUT_CSV)
    missing_rows = load_csv_rows(OUTPUT_MISSING_CSV)

    progress = load_progress()
    next_start_record_id = safe_text(progress.get("next_start_record_id"))
    processed_total = int(progress.get("processed_total", 0) or 0)
    last_processed_record_id = safe_text(progress.get("last_processed_record_id"))

    total_jp = len(rows)
    logger.info("Total JP records to process: %s", total_jp)
    if next_start_record_id:
        logger.info("Resuming from record_id=%s", next_start_record_id)
    else:
        logger.info("Starting from the beginning")

    processed_jp = 0

    for row in rows:
        record_id = safe_text(row.get("record_id"))

        if should_skip_before_start(record_id, next_start_record_id):
            continue

        processed: dict[str, Any] | None = None
        last_error = ""

        for attempt in range(1, ROW_MAX_RETRIES + 1):
            try:
                processed = process_row(session, row, logger)
                break
            except Exception as exc:
                code, message = classify_exception(exc)
                last_error = f"{code}: {message}"
                logger.warning(
                    "Row failed (%s/%s) record_id=%s [%s]: %s",
                    attempt,
                    ROW_MAX_RETRIES,
                    record_id,
                    code,
                    message,
                )
                if code == "login_expired":
                    ensure_valid_storage_state(logger)
                if should_rebuild_session(code):
                    session = create_session()
                time.sleep(2 * attempt)

        if processed is None:
            processed = dict(row)
            for field in OUTPUT_FIELDNAMES:
                processed[field] = ""
            processed["record_id"] = safe_text(row.get("record_id"))
            processed["bwjp_match_status"] = "error"
            processed["bwjp_error"] = last_error or "Unknown row failure"
            processed["candidate_titles"] = []

        enriched_rows = append_or_replace_by_record_id(enriched_rows, processed)
        save_csv_rows(OUTPUT_CSV, OUTPUT_FIELDNAMES, enriched_rows)

        status = safe_text(processed.get("bwjp_match_status"))
        if status != "matched":
            missing_row = build_missing_row(processed)
            missing_rows = append_or_replace_by_record_id(missing_rows, missing_row)
        else:
            missing_rows = remove_by_record_id(missing_rows, record_id)

        if missing_rows:
            save_csv_rows(OUTPUT_MISSING_CSV, MISSING_FIELDNAMES, missing_rows)
        elif OUTPUT_MISSING_CSV.exists():
            OUTPUT_MISSING_CSV.unlink()

        processed_total += 1
        processed_jp += 1
        last_processed_record_id = record_id

        if processed_jp % PROGRESS_LOG_INTERVAL == 0:
            logger.info("Progress: %s/%s", processed_jp, total_jp)

        save_progress(build_progress_payload(last_processed_record_id, processed_total, "running"))
        random_sleep()

    save_progress(build_progress_payload(last_processed_record_id, processed_total, "completed"))
    logger.info("Finished. Output: %s", OUTPUT_CSV)
    logger.info("Missing: %s", OUTPUT_MISSING_CSV)


if __name__ == "__main__":
    main()