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
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from requests import exceptions as requests_exceptions
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

ENRICHED_CSV = PROJECT_ROOT / "data" / "processed" / "readmoo_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "readmoo_missing.csv"
STORAGE_STATE_JSON = PROJECT_ROOT / "data" / "session" / "readmoo_storage_state.json"
LOG_FILE = PROJECT_ROOT / "logs" / "manual_fix_readmoo_matches.log"

READMOO_HOME = "https://readmoo.com/"
READMOO_TEST_URL = "https://readmoo.com/search/keyword?q=%E6%B8%AC%E8%A9%A6"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
MAX_STORAGE_STATE_RELOGIN_ATTEMPTS = 2

ROLE_LABEL_MAP = {
    "作者": "作者",
    "原作": "原作",
    "漫畫": "漫畫",
    "漫画": "漫畫",
    "插畫": "插畫",
    "譯者": "譯者",
    "編者": "編者",
    "监修": "監修",
    "監修": "監修",
    "角色原案": "キャラクター原案",
    "キャラクター原案": "キャラクター原案",
    "作畫": "作畫",
    "脚本": "腳本",
    "腳本": "腳本",
    "構成": "構成",
}


class InvalidDetailUrlError(ValueError):
    pass


class StorageStateInvalidError(RuntimeError):
    pass


class DetailPageParseError(RuntimeError):
    pass


class ReadmooError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("manual_fix_readmoo_matches")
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


def read_storage_cookies() -> dict[str, str]:
    with STORAGE_STATE_JSON.open("r", encoding="utf-8") as f:
        data = json.load(f)

    cookies: dict[str, str] = {}
    for c in data.get("cookies", []):
        name = safe_text(c.get("name"))
        value = safe_text(c.get("value"))
        if name:
            cookies[name] = value
    return cookies


def is_waf_challenge_html(html_text: str) -> bool:
    lowered = html_text.lower()
    markers = [
        "challenge.js",
        "awswafintegration",
        "window.awswafcookiedomainlist",
        "we need to verify that you're not a robot",
        "gokuprops",
    ]
    return any(marker in lowered for marker in markers)


def bootstrap_readmoo_storage_state(logger: logging.Logger) -> None:
    logger.info("Bootstrapping Readmoo storage state through browser...")
    ensure_parent_dir(STORAGE_STATE_JSON)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        try:
            page.goto(READMOO_HOME, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)

            html_text = page.content()
            if is_waf_challenge_html(html_text):
                logger.info("Readmoo WAF challenge detected. Waiting for challenge resolution...")
                page.wait_for_timeout(8000)
                try:
                    page.wait_for_load_state("networkidle", timeout=45000)
                except Exception:
                    pass

            context.storage_state(path=str(STORAGE_STATE_JSON))
            logger.info("Saved Readmoo storage state to %s", STORAGE_STATE_JSON)
        finally:
            context.close()
            browser.close()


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
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": "https://readmoo.com/",
            "Connection": "keep-alive",
        }
    )
    for k, v in read_storage_cookies().items():
        session.cookies.set(k, v)
    return session


def request_get_raw(session: requests.Session, url: str) -> requests.Response:
    return session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))


def request_get(session: requests.Session, url: str) -> str:
    resp = request_get_raw(session, url)
    if resp.status_code >= 400:
        raise ReadmooError(f"http_{resp.status_code}", f"HTTP {resp.status_code} for {url}")
    return resp.text


def ensure_valid_storage_state(logger: logging.Logger) -> None:
    for attempt in range(1, MAX_STORAGE_STATE_RELOGIN_ATTEMPTS + 1):
        if not STORAGE_STATE_JSON.exists():
            bootstrap_readmoo_storage_state(logger)

        try:
            session = create_session()
            html_text = request_get(session, READMOO_TEST_URL)
            if is_waf_challenge_html(html_text):
                raise StorageStateInvalidError("WAF challenge still present during validation")
            logger.info("storage_state is valid")
            return
        except Exception:
            logger.warning("storage_state invalid on attempt %s", attempt)
            print("Existing storage_state invalid, rebuild required.")
            STORAGE_STATE_JSON.unlink(missing_ok=True)

    raise RuntimeError("Unable to create a valid storage_state after relogin attempts.")


def classify_request_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, InvalidDetailUrlError):
        return "invalid_url", str(exc)
    if isinstance(exc, StorageStateInvalidError):
        return "storage_state_invalid", str(exc)
    if isinstance(exc, DetailPageParseError):
        return "parse_error", str(exc)
    if isinstance(exc, ReadmooError):
        return exc.code, str(exc)
    if isinstance(exc, requests_exceptions.HTTPError):
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 404:
            return "http_404", "Detail page not found (404). Please check whether the URL is correct."
        if status_code == 403:
            return "http_403", "Access forbidden (403). WAF or session may be invalid."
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


def is_valid_readmoo_detail_url(url: str) -> bool:
    url = safe_text(url)
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.netloc.lower() not in {"readmoo.com", "www.readmoo.com"}:
        return False
    path = parsed.path or ""
    return bool(re.search(r"/book/\d+/?$", path))


def add_agree_adult_param(url: str) -> str:
    url = safe_text(url)
    if not url:
        return ""
    if "agree_adult=yes" in url:
        return url
    if "?" in url:
        return f"{url}&agree_adult=yes"
    return f"{url}?agree_adult=yes"


def contributor_bucket(label: str) -> str:
    label = normalize_text(label).replace("：", "")
    if label in {"出版社", "出版", "publisher"}:
        return ""
    return ROLE_LABEL_MAP.get(label, label or "其他")


def merge_contributors_with_roles(detail_row: dict[str, str]) -> str:
    role_pairs: list[tuple[str, str]] = []

    def add_many(names_text: str, role: str) -> None:
        for piece in re.split(r"[|;；]", normalize_text(names_text)):
            name = normalize_text(piece)
            if not name:
                continue
            role_pairs.append((name, role))

    add_many(detail_row.get("detail_authors", ""), "作者")
    add_many(detail_row.get("detail_illustrators", ""), "插畫")
    add_many(detail_row.get("detail_translators", ""), "譯者")
    add_many(detail_row.get("detail_other_contributors", ""), "其他")

    seen: set[tuple[str, str]] = set()
    merged: list[str] = []
    for name, role in role_pairs:
        key = (name, role)
        if key in seen:
            continue
        seen.add(key)

        if role == "其他" and "(" in name and name.endswith(")"):
            merged.append(name)
        else:
            merged.append(f"{name}({role})")

    return "; ".join(merged)


def clean_category_path(raw_path: str) -> str:
    parts = [normalize_text(p) for p in raw_path.split(">")]
    parts = [p for p in parts if p and p != "分類導覽"]

    cleaned: list[str] = []
    for p in parts:
        if p not in cleaned:
            cleaned.append(p)

    half = len(cleaned) // 2
    if len(cleaned) % 2 == 0 and cleaned[:half] == cleaned[half:]:
        cleaned = cleaned[:half]

    return " > ".join(cleaned)


def extract_first_number(text: str) -> str:
    text = normalize_text(text)
    match = re.search(r"(\d[\d,]*)", text)
    if not match:
        return ""
    return match.group(1).replace(",", "")


def parse_detail_page(html_text: str) -> dict[str, str]:
    soup = BeautifulSoup(html_text, "html.parser")

    result = {
        "readmoo_title": "",
        "readmoo_subtitle": "",
        "readmoo_original_title": "",
        "detail_authors": "",
        "detail_illustrators": "",
        "detail_translators": "",
        "detail_other_contributors": "",
        "readmoo_publisher": "",
        "readmoo_publish_date": "",
        "readmoo_product_format": "",
        "readmoo_isbn": "",
        "readmoo_eisbn": "",
        "readmoo_word_count": "",
        "readmoo_page_count": "",
        "readmoo_category_path": "",
        "matched_url": "",
        "matched_readmoo_id": "",
    }

    title = soup.select_one("h1.book-detail-title, h1[itemprop='name'], h1")
    subtitle = soup.select_one("h2.book-detail-subtitle")
    original_title = soup.select_one("h2.book-detail-original-title, [class*='original-title']")

    if title:
        result["readmoo_title"] = normalize_text(title.get_text(" ", strip=True))
    if subtitle:
        result["readmoo_subtitle"] = normalize_text(subtitle.get_text(" ", strip=True))
    if original_title:
        result["readmoo_original_title"] = normalize_text(original_title.get_text(" ", strip=True))

    category_links = soup.select(".mobile-breadcrumb a, .breadcrumb a, nav[aria-label='breadcrumb'] a")
    category_path = [
        normalize_text(link.get_text(" ", strip=True))
        for link in category_links
        if normalize_text(link.get_text(" ", strip=True))
    ]
    result["readmoo_category_path"] = clean_category_path(" > ".join(category_path))

    contributor_values: dict[str, list[str]] = {
        "detail_authors": [],
        "detail_illustrators": [],
        "detail_translators": [],
        "detail_other_contributors": [],
    }

    contributor_root = soup.select_one("ul.book-meta-author")
    contributor_blocks = contributor_root.select("li") if contributor_root else []

    for li in contributor_blocks:
        full_text = normalize_text(li.get_text(" ", strip=True))
        label_match = re.search(r"^\s*([^：:]+)[：:]", full_text)
        bucket_label = contributor_bucket(label_match.group(1) if label_match else "")

        if not bucket_label:
            continue

        names = [
            normalize_text(a.get_text(" ", strip=True))
            for a in li.select("a[itemprop='name'], a[href*='/contributor/'], a")
        ]
        names = [name for name in names if name and name != "關注"]

        if bucket_label == "作者":
            contributor_values["detail_authors"].extend(names)
        elif bucket_label in {"漫畫", "原作", "キャラクター原案", "編者", "監修", "作畫", "腳本", "構成"}:
            contributor_values["detail_other_contributors"].extend(
                [f"{name}({bucket_label})" for name in names]
            )
        elif bucket_label == "插畫":
            contributor_values["detail_illustrators"].extend(names)
        elif bucket_label == "譯者":
            contributor_values["detail_translators"].extend(names)
        else:
            contributor_values["detail_other_contributors"].extend(
                [f"{name}({bucket_label})" for name in names]
            )

    for key, values in contributor_values.items():
        deduped: list[str] = []
        seen: set[str] = set()
        for value in values:
            if value in seen:
                continue
            seen.add(value)
            deduped.append(value)
        result[key] = " | ".join(deduped)

    published_blocks = soup.select("ul.book-meta-published > li, [class*='published'] li, [class*='meta'] li")
    for li in published_blocks:
        text = normalize_text(li.get_text(" ", strip=True))
        lowered = text.lower()

        if text.startswith("出版日期"):
            result["readmoo_publish_date"] = text.replace("出版日期：", "").replace("出版日期:", "").strip()
        elif text.startswith("商品格式"):
            result["readmoo_product_format"] = text.replace("商品格式：", "").replace("商品格式:", "").strip()
        elif lowered.startswith("eisbn"):
            result["readmoo_eisbn"] = text.replace("eISBN:", "").replace("eISBN：", "").strip()
        elif lowered.startswith("isbn"):
            result["readmoo_isbn"] = text.replace("ISBN:", "").replace("ISBN：", "").strip()
        elif text.startswith("字數"):
            result["readmoo_word_count"] = extract_first_number(text)
        elif text.startswith("頁數"):
            result["readmoo_page_count"] = extract_first_number(text)

    publisher_link = soup.select_one("a[itemprop='publisher'], [class*='publisher'] a")
    if publisher_link:
        result["readmoo_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))

    if not result["readmoo_title"]:
        raise DetailPageParseError("Could not parse the book title from the detail page.")

    return result


def extract_numeric_id(url: str) -> str:
    match = re.search(r"/book/(\d+)", url)
    if match:
        return match.group(1)
    return ""


def fetch_detail_once(session: requests.Session, url: str) -> dict[str, str]:
    html_text = request_get(session, url)
    if is_waf_challenge_html(html_text):
        raise StorageStateInvalidError("Readmoo WAF challenge encountered.")
    detail = parse_detail_page(html_text)
    detail["matched_url"] = url
    detail["matched_readmoo_id"] = extract_numeric_id(url)
    return detail


def extract_detail_from_url(session: requests.Session, url: str) -> dict[str, str]:
    url = safe_text(url)
    if not is_valid_readmoo_detail_url(url):
        raise InvalidDetailUrlError("Please enter a Readmoo detail page URL like https://readmoo.com/book/...")
    random_sleep()

    try:
        return fetch_detail_once(session, url)
    except Exception:
        fallback_url = add_agree_adult_param(url)
        if fallback_url != url:
            return fetch_detail_once(session, fallback_url)
        raise


def update_enriched_row(row: dict[str, str], detail: dict[str, str]) -> None:
    row["matched_status"] = "manual_match"
    row["matched_url"] = safe_text(detail.get("matched_url"))
    row["matched_readmoo_id"] = safe_text(detail.get("matched_readmoo_id"))
    row["readmoo_title"] = safe_text(detail.get("readmoo_title"))
    row["readmoo_subtitle"] = safe_text(detail.get("readmoo_subtitle"))
    row["readmoo_original_title"] = safe_text(detail.get("readmoo_original_title"))
    row["readmoo_contributors"] = merge_contributors_with_roles(detail)
    row["readmoo_publisher"] = safe_text(detail.get("readmoo_publisher"))
    row["readmoo_publish_date"] = safe_text(detail.get("readmoo_publish_date"))
    row["readmoo_product_format"] = safe_text(detail.get("readmoo_product_format"))
    row["readmoo_isbn"] = safe_text(detail.get("readmoo_isbn"))
    row["readmoo_eisbn"] = safe_text(detail.get("readmoo_eisbn"))
    row["readmoo_word_count"] = safe_text(detail.get("readmoo_word_count"))
    row["readmoo_page_count"] = safe_text(detail.get("readmoo_page_count"))
    row["readmoo_category_path"] = safe_text(detail.get("readmoo_category_path"))


def print_detail_preview(detail: dict[str, str]) -> None:
    print("\n--- Candidate preview ---")
    print(f"Title: {detail.get('readmoo_title', '')}")
    if safe_text(detail.get("readmoo_subtitle")):
        print(f"Subtitle: {detail.get('readmoo_subtitle', '')}")
    if safe_text(detail.get("readmoo_original_title")):
        print(f"Original title: {detail.get('readmoo_original_title', '')}")
    print(f"Contributors: {merge_contributors_with_roles(detail)}")
    print(f"Publisher: {detail.get('readmoo_publisher', '')}")
    print(f"Publish date: {detail.get('readmoo_publish_date', '')}")
    print(f"Format: {detail.get('readmoo_product_format', '')}")
    print(f"ISBN: {detail.get('readmoo_isbn', '')}")
    print(f"eISBN: {detail.get('readmoo_eisbn', '')}")
    print(f"Word count: {detail.get('readmoo_word_count', '')}")
    print(f"Page count: {detail.get('readmoo_page_count', '')}")
    print(f"Category path: {detail.get('readmoo_category_path', '')}")
    print(f"URL: {detail.get('matched_url', '')}")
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
        user_input = input("Readmoo URL / skip / quit: ").strip()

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
                    "query_title": "",
                    "matched_status": "manual_match",
                    "matched_url": safe_text(detail.get("matched_url")),
                    "matched_readmoo_id": safe_text(detail.get("matched_readmoo_id")),
                    "readmoo_title": safe_text(detail.get("readmoo_title")),
                    "readmoo_subtitle": safe_text(detail.get("readmoo_subtitle")),
                    "readmoo_original_title": safe_text(detail.get("readmoo_original_title")),
                    "readmoo_contributors": merge_contributors_with_roles(detail),
                    "readmoo_publisher": safe_text(detail.get("readmoo_publisher")),
                    "readmoo_publish_date": safe_text(detail.get("readmoo_publish_date")),
                    "readmoo_product_format": safe_text(detail.get("readmoo_product_format")),
                    "readmoo_isbn": safe_text(detail.get("readmoo_isbn")),
                    "readmoo_eisbn": safe_text(detail.get("readmoo_eisbn")),
                    "readmoo_word_count": safe_text(detail.get("readmoo_word_count")),
                    "readmoo_page_count": safe_text(detail.get("readmoo_page_count")),
                    "readmoo_category_path": safe_text(detail.get("readmoo_category_path")),
                }
                enriched_rows.append(new_row)

            logger.info("record_id %s manually modified", record_id)
            print(f"record_id {record_id} updated.")
            return session

        except Exception as e:
            error_kind, error_message = classify_request_exception(e)
            logger.warning("failed for record_id %s [%s]: %s", record_id, error_kind, e)
            print(f"Failed [{error_kind}]: {error_message}")

            if error_kind in {"storage_state_invalid", "http_403", "unexpected_error"}:
                print("Re-validating storage_state and recreating session...")
                ensure_valid_storage_state(logger)
                session = create_session()
            elif error_kind in {"timeout", "connection_error", "request_error", "http_429", "http_500", "http_502", "http_503", "http_504"}:
                print("Recreating session and you can try again.")
                session = create_session()


def main() -> None:
    logger = setup_logger()
    logger.info("manual_fix_readmoo_matches started")
    print("manual_fix_readmoo_matches started")

    ensure_valid_storage_state(logger)

    enriched_rows = load_csv(ENRICHED_CSV)
    missing_rows = load_csv(MISSING_CSV)

    print(f"Missing path: {MISSING_CSV}")
    print(f"Missing rows loaded: {len(missing_rows)}")

    enriched_fieldnames = list(enriched_rows[0].keys()) if enriched_rows else [
        "record_id",
        "query_title",
        "matched_status",
        "matched_url",
        "matched_readmoo_id",
        "readmoo_title",
        "readmoo_subtitle",
        "readmoo_original_title",
        "readmoo_contributors",
        "readmoo_publisher",
        "readmoo_publish_date",
        "readmoo_product_format",
        "readmoo_isbn",
        "readmoo_eisbn",
        "readmoo_word_count",
        "readmoo_page_count",
        "readmoo_category_path",
    ]
    missing_fieldnames = list(missing_rows[0].keys()) if missing_rows else [
        "record_id",
        "title_raw",
        "publisher_canonical",
        "category_raw",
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

        print(f"\n[{idx + 1}/{len(missing_rows)}] {title_raw}")

        while True:
            user_input = input("Readmoo URL / no luck / skip / quit: ").strip()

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
                        "query_title": safe_text(miss.get("query_title")),
                        "matched_status": "manual_match",
                        "matched_url": safe_text(detail.get("matched_url")),
                        "matched_readmoo_id": safe_text(detail.get("matched_readmoo_id")),
                        "readmoo_title": safe_text(detail.get("readmoo_title")),
                        "readmoo_subtitle": safe_text(detail.get("readmoo_subtitle")),
                        "readmoo_original_title": safe_text(detail.get("readmoo_original_title")),
                        "readmoo_contributors": merge_contributors_with_roles(detail),
                        "readmoo_publisher": safe_text(detail.get("readmoo_publisher")),
                        "readmoo_publish_date": safe_text(detail.get("readmoo_publish_date")),
                        "readmoo_product_format": safe_text(detail.get("readmoo_product_format")),
                        "readmoo_isbn": safe_text(detail.get("readmoo_isbn")),
                        "readmoo_eisbn": safe_text(detail.get("readmoo_eisbn")),
                        "readmoo_word_count": safe_text(detail.get("readmoo_word_count")),
                        "readmoo_page_count": safe_text(detail.get("readmoo_page_count")),
                        "readmoo_category_path": safe_text(detail.get("readmoo_category_path")),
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

                if error_kind in {"storage_state_invalid", "http_403", "unexpected_error"}:
                    print("Re-validating storage_state and recreating session...")
                    ensure_valid_storage_state(logger)
                    session = create_session()
                elif error_kind in {"timeout", "connection_error", "request_error", "http_429", "http_500", "http_502", "http_503", "http_504"}:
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
            title_display = safe_text(existing_row.get("readmoo_title")) or safe_text(existing_row.get("title_raw")) or record_id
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