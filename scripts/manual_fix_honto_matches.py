from __future__ import annotations

import csv
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests import exceptions as requests_exceptions
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

ENRICHED_CSV = PROJECT_ROOT / "data" / "processed" / "honto_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "honto_missing.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "manual_fix_honto_matches.log"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20


class InvalidDetailUrlError(ValueError):
    pass


class HontoError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("manual_fix_honto_matches")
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


def load_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    ensure_parent_dir(path)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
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


def classify_request_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, InvalidDetailUrlError):
        return "invalid_url", str(exc)
    if isinstance(exc, HontoError):
        return exc.code, str(exc)
    if isinstance(exc, requests_exceptions.HTTPError):
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 404:
            return "http_404", "Detail page not found (404). Please check whether the URL is correct."
        if status_code == 403:
            return "http_403", "Access forbidden (403)."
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
            "Referer": "https://honto.jp/",
            "Connection": "keep-alive",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    return session


def request_get(session: requests.Session, url: str) -> tuple[str, str]:
    try:
        resp = session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        resp.raise_for_status()
        return resp.text, str(resp.url)
    except requests_exceptions.Timeout as exc:
        raise HontoError("timeout", "Request timed out") from exc
    except requests_exceptions.ConnectionError as exc:
        raise HontoError("connection_error", "Connection failed") from exc
    except requests_exceptions.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 404:
            raise HontoError("http_404", "Detail page not found (404).") from exc
        if status_code == 403:
            raise HontoError("http_403", "Access forbidden (403).") from exc
        raise HontoError(f"http_{status_code}", f"HTTP {status_code}") from exc
    except requests_exceptions.RequestException as exc:
        raise HontoError("request_error", safe_text(exc) or "Request error") from exc


def normalize_honto_url(href: str) -> str:
    href = normalize_text(href)
    if not href:
        return ""
    return urljoin("https://honto.jp", href)


def looks_like_honto_detail_url(url: str) -> bool:
    return "/ebook/pd_" in normalize_text(url)


def is_valid_honto_detail_url(url: str) -> bool:
    url = safe_text(url)
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.netloc.lower() not in {"honto.jp", "www.honto.jp"}:
        return False
    return looks_like_honto_detail_url(parsed.path)


def extract_honto_id(url: str) -> str:
    match = re.search(r"/pd_(\d+)\.html", url)
    if match:
        return match.group(1)
    return ""


def pick_first_text(node: BeautifulSoup, selectors: list[str]) -> str:
    for selector in selectors:
        found = node.select_one(selector)
        if found:
            text = normalize_text(found.get_text(" ", strip=True))
            if text:
                return text
    return ""


def normalize_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", normalize_text(raw)).upper()


def parse_detail_page(html_text: str) -> dict[str, str]:
    soup = BeautifulSoup(html_text, "html.parser")

    result = {
        "detail_title": "",
        "detail_publisher": "",
        "detail_isbn": "",
    }

    title = pick_first_text(
        soup,
        [
            "h1",
            ".stTitle",
            ".itemTitle",
            ".bookTitle",
        ],
    )
    if not title:
        og_title = soup.select_one("meta[property='og:title']")
        if og_title:
            title = normalize_text(og_title.get("content"))
    result["detail_title"] = title

    item_data = soup.select("ul.stItemData > li")
    for li in item_data:
        text = normalize_text(li.get_text(" ", strip=True))
        if not text:
            continue

        if text.startswith("出版社"):
            publisher_link = li.select_one("a")
            if publisher_link:
                result["detail_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))
            else:
                result["detail_publisher"] = text.split("：", 1)[-1].strip()
        elif text.startswith("ISBN"):
            result["detail_isbn"] = normalize_isbn(text.split("：", 1)[-1].strip())

    if not result["detail_publisher"]:
        publisher_link = soup.select_one("ul.stItemData a[href*='/search/pb_']")
        if publisher_link:
            result["detail_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))

    return result


def extract_detail_from_url(session: requests.Session, url: str) -> dict[str, str]:
    url = safe_text(url)
    if not is_valid_honto_detail_url(url):
        raise InvalidDetailUrlError("Please enter a Honto detail page URL like https://honto.jp/ebook/pd_....html")

    html_text, final_url = request_get(session, url)
    final_url = normalize_honto_url(final_url)

    if not looks_like_honto_detail_url(final_url):
        raise HontoError("unexpected_url", "The final URL is not a Honto ebook detail page.")

    detail = parse_detail_page(html_text)
    detail["detail_url"] = final_url
    detail["product_id"] = extract_honto_id(final_url)

    if not detail.get("detail_title"):
        raise HontoError("parse_error", "Could not parse title from Honto detail page.")

    return detail


def update_enriched_row(row: dict[str, str], detail: dict[str, str]) -> None:
    row["honto_search_term"] = safe_text(row.get("honto_search_term"))
    row["honto_match_status"] = "manual_match"
    row["honto_detail_url"] = safe_text(detail.get("detail_url"))
    row["honto_product_id"] = safe_text(detail.get("product_id"))
    row["honto_isbn"] = safe_text(detail.get("detail_isbn"))


def print_detail_preview(detail: dict[str, str]) -> None:
    print("\n--- Candidate preview ---")
    print(f"Title: {detail.get('detail_title', '')}")
    print(f"Publisher: {detail.get('detail_publisher', '')}")
    print(f"ISBN: {detail.get('detail_isbn', '')}")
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
        user_input = input("Honto URL / skip / quit: ").strip()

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
                    "honto_search_term": "",
                    "honto_match_status": "manual_match",
                    "honto_detail_url": safe_text(detail.get("detail_url")),
                    "honto_product_id": safe_text(detail.get("product_id")),
                    "honto_isbn": safe_text(detail.get("detail_isbn")),
                }
                enriched_rows.append(new_row)

            logger.info("record_id %s manually modified", record_id)
            print(f"record_id {record_id} updated.")
            return session

        except Exception as e:
            error_kind, error_message = classify_request_exception(e)
            logger.warning("failed for record_id %s [%s]: %s", record_id, error_kind, e)
            print(f"Failed [{error_kind}]: {error_message}")

            if error_kind in {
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
    logger.info("manual_fix_honto_matches started")
    print("manual_fix_honto_matches started")

    enriched_rows = load_csv(ENRICHED_CSV)
    missing_rows = load_csv(MISSING_CSV)

    print(f"Missing path: {MISSING_CSV}")
    print(f"Missing rows loaded: {len(missing_rows)}")

    if not enriched_rows:
        print("No enriched rows.")
        return

    enriched_fieldnames = list(enriched_rows[0].keys())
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
            user_input = input("Honto URL / no luck / skip / quit: ").strip()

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
                        "honto_search_term": safe_text(miss.get("query_title")),
                        "honto_match_status": "manual_match",
                        "honto_detail_url": safe_text(detail.get("detail_url")),
                        "honto_product_id": safe_text(detail.get("product_id")),
                        "honto_isbn": safe_text(detail.get("detail_isbn")),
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

                if error_kind in {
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
            title_display = record_id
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