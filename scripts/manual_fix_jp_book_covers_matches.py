from __future__ import annotations

import csv
import logging
import re
import time
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ENRICHED_CSV = PROJECT_ROOT / "data" / "processed" / "jp_book_covers_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "jp_book_covers_missing.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "manual_fix_jp_book_covers_matches.log"

ENRICHED_FIELDNAMES = [
    "record_id",
    "cover_source",
    "cover_search_term",
    "cover_match_status",
    "cover_detail_url",
    "cover_product_id",
    "cover_title",
    "cover_url",
]

DEFAULT_MISSING_FIELDNAMES = [
    "record_id",
    "query_title_raw",
    "publisher_canonical",
    "cover_search_term",
    "missing_reason",
    "candidate_title",
    "candidate_detail_url",
    "candidate_product_id",
    "candidate_cover_url",
    "candidate_best_score",
]

REQUEST_TIMEOUT_SECONDS = 30
HTTP_429_RETRY_DELAYS = [15, 30, 60]
RETRY_DELAYS = [5, 10, 20]


class InvalidManualInputError(ValueError):
    pass


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("manual_fix_jp_book_covers")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(formatter)

    sh = logging.StreamHandler()
    sh.setFormatter(formatter)

    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


LOGGER = setup_logger()


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Connection": "close",
        }
    )
    retry = Retry(total=0, connect=0, read=0, redirect=0, status=0)
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


SESSION = build_session()


def safe_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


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
    missing_fieldnames: list[str],
) -> None:
    save_csv(ENRICHED_CSV, enriched_rows, ENRICHED_FIELDNAMES)
    if missing_rows:
        save_csv(MISSING_CSV, missing_rows, missing_fieldnames)
    elif MISSING_CSV.exists():
        MISSING_CSV.unlink()


def append_or_replace_by_record_id(rows: list[dict[str, Any]], new_row: dict[str, Any]) -> list[dict[str, Any]]:
    record_id = safe_text(new_row.get("record_id"))
    replaced = False
    output: list[dict[str, Any]] = []

    for row in rows:
        if safe_text(row.get("record_id")) == record_id:
            output.append(new_row)
            replaced = True
        else:
            output.append(row)

    if not replaced:
        output.append(new_row)

    return output


def remove_missing_by_record_id(rows: list[dict[str, Any]], record_id: str) -> list[dict[str, Any]]:
    return [row for row in rows if safe_text(row.get("record_id")) != record_id]


def find_missing_row(rows: list[dict[str, Any]], record_id: str) -> dict[str, Any] | None:
    for row in rows:
        if safe_text(row.get("record_id")) == safe_text(record_id):
            return row
    return None


def find_enriched_row(rows: list[dict[str, Any]], record_id: str) -> dict[str, Any] | None:
    for row in rows:
        if safe_text(row.get("record_id")) == safe_text(record_id):
            return row
    return None


def is_valid_url(url: str) -> bool:
    return bool(re.match(r"^https?://", safe_text(url), flags=re.IGNORECASE))


def fetch_json_with_retry(url: str) -> Any:
    last_error = ""
    retry_index = 0

    while True:
        try:
            response = SESSION.get(url, timeout=REQUEST_TIMEOUT_SECONDS)

            if response.status_code == 429:
                delay = HTTP_429_RETRY_DELAYS[min(retry_index, len(HTTP_429_RETRY_DELAYS) - 1)]
                retry_index += 1
                LOGGER.info("HTTP 429 received. Sleeping %ss before retry.", delay)
                time.sleep(delay)
                continue

            if 500 <= response.status_code < 600:
                last_error = f"HTTP {response.status_code}: {response.reason}"
                if retry_index >= len(RETRY_DELAYS):
                    break
                delay = RETRY_DELAYS[retry_index]
                retry_index += 1
                LOGGER.info("Server error on attempt %s: %s. Retrying after %ss", retry_index, last_error, delay)
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response.json()

        except requests.HTTPError as exc:
            last_error = str(exc)
            if retry_index >= len(RETRY_DELAYS):
                break
            delay = RETRY_DELAYS[retry_index]
            retry_index += 1
            LOGGER.info("HTTP error on attempt %s: %s. Retrying after %ss", retry_index, exc, delay)
            time.sleep(delay)

        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
            if retry_index >= len(RETRY_DELAYS):
                break
            delay = RETRY_DELAYS[retry_index]
            retry_index += 1
            LOGGER.info("Fetch failed on attempt %s: %s. Retrying after %ss", retry_index, last_error, delay)
            time.sleep(delay)

    raise RuntimeError(last_error or "Unknown Apple lookup error")


def fetch_apple_cover_url(product_id: str) -> str:
    lookup_url = f"https://itunes.apple.com/lookup?id={product_id}&country=jp"
    data = fetch_json_with_retry(lookup_url)
    if not isinstance(data, dict):
        return ""

    results = data.get("results")
    if not isinstance(results, list) or not results:
        return ""

    artwork = safe_text(results[0].get("artworkUrl100"))
    if not artwork:
        return ""

    if "100x100bb" in artwork:
        return artwork.replace("100x100bb", "10000x10000bb")
    if "100x100" in artwork:
        return artwork.replace("100x100", "10000x10000")

    return artwork


def normalize_amazon_image_url(url: str) -> str:
    url = safe_text(url)
    if "m.media-amazon.com/images/I/" not in url:
        return url
    return re.sub(r"\._[A-Z0-9_,]+_", "", url)


def classify_manual_input(user_input: str) -> tuple[str, str]:
    value = safe_text(user_input)
    if not value:
        raise InvalidManualInputError("Empty input.")

    if re.fullmatch(r"\d{6,12}", value):
        return "apple_id", value

    if re.fullmatch(r"[A-Z0-9]{10}", value.upper()):
        return "amazon_asin", value.upper()

    if is_valid_url(value):
        return "other_url", value

    raise InvalidManualInputError(
        "Input not recognized. Please enter an Apple ID, an Amazon ASIN, or a direct image URL."
    )


def build_apple_manual_row(record_id: str, source_row: dict[str, Any], product_id: str) -> dict[str, str]:
    cover_url = fetch_apple_cover_url(product_id)
    if not cover_url:
        raise InvalidManualInputError("Could not resolve Apple cover URL from this Apple ID.")

    return {
        "record_id": record_id,
        "cover_source": "apple_books",
        "cover_search_term": safe_text(source_row.get("cover_search_term")),
        "cover_match_status": "manual_fixed",
        "cover_detail_url": f"https://books.apple.com/jp/book/id{product_id}",
        "cover_product_id": product_id,
        "cover_title": "",
        "cover_url": cover_url,
    }


def build_amazon_manual_row(record_id: str, source_row: dict[str, Any], asin: str) -> dict[str, str]:
    return {
        "record_id": record_id,
        "cover_source": "amazon_manual",
        "cover_search_term": safe_text(source_row.get("cover_search_term")),
        "cover_match_status": "manual_fixed",
        "cover_detail_url": "",
        "cover_product_id": asin,
        "cover_title": "",
        "cover_url": f"https://m.media-amazon.com/images/P/{asin}.01.MAIN._SCRM_.jpg",
    }


def build_other_url_row(record_id: str, source_row: dict[str, Any], url: str) -> dict[str, str]:
    normalized_url = normalize_amazon_image_url(url)
    return {
        "record_id": record_id,
        "cover_source": "manual_url",
        "cover_search_term": safe_text(source_row.get("cover_search_term")),
        "cover_match_status": "manual_fixed",
        "cover_detail_url": "",
        "cover_product_id": "",
        "cover_title": "",
        "cover_url": normalized_url,
    }


def print_record_context(row: dict[str, Any]) -> None:
    print("\n--- Missing record ---")
    print(f"record_id: {safe_text(row.get('record_id'))}")
    print(f"query_title_raw: {safe_text(row.get('query_title_raw'))}")
    print("----------------------\n")


def print_current_record(row: dict[str, Any]) -> None:
    print("\n--- Current enriched record ---")
    print(f"record_id: {safe_text(row.get('record_id'))}")
    print(f"cover_source: {safe_text(row.get('cover_source'))}")
    print(f"cover_product_id: {safe_text(row.get('cover_product_id'))}")
    print(f"cover_url: {safe_text(row.get('cover_url'))}")
    print("-------------------------------\n")


def print_detail_preview(new_row: dict[str, Any]) -> None:
    print("\n--- Candidate preview ---")
    print(f"record_id: {safe_text(new_row.get('record_id'))}")
    print(f"cover_source: {safe_text(new_row.get('cover_source'))}")
    print(f"cover_match_status: {safe_text(new_row.get('cover_match_status'))}")
    print(f"cover_detail_url: {safe_text(new_row.get('cover_detail_url'))}")
    print(f"cover_product_id: {safe_text(new_row.get('cover_product_id'))}")
    print(f"cover_url: {safe_text(new_row.get('cover_url'))}")
    print("-------------------------\n")


def build_manual_row_for_input(
    record_id: str,
    source_row: dict[str, Any],
    user_input: str,
) -> tuple[dict[str, str], str]:
    input_type, value = classify_manual_input(user_input)

    if input_type == "apple_id":
        return build_apple_manual_row(record_id, source_row, value), input_type
    if input_type == "amazon_asin":
        return build_amazon_manual_row(record_id, source_row, value), input_type
    if input_type == "other_url":
        return build_other_url_row(record_id, source_row, value), input_type

    raise InvalidManualInputError("Unsupported input type.")


def resolve_single_missing_record(
    enriched_rows: list[dict[str, Any]],
    missing_rows: list[dict[str, Any]],
    missing_fieldnames: list[str],
    record_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    row = find_missing_row(missing_rows, record_id)
    if row is None:
        print(f"record_id {record_id} not found in missing.")
        return enriched_rows, missing_rows

    print_record_context(row)

    while True:
        user_input = input("Apple ID / ASIN / image URL / skip / quit: ").strip()

        if user_input == "skip":
            return enriched_rows, missing_rows

        if user_input == "quit":
            raise KeyboardInterrupt

        try:
            new_row, input_type = build_manual_row_for_input(record_id, row, user_input)

            print_detail_preview(new_row)
            confirm = input("Confirm? yes/no: ").strip().lower()
            if confirm not in {"yes", "y"}:
                continue

            enriched_rows = append_or_replace_by_record_id(enriched_rows, new_row)
            missing_rows = remove_missing_by_record_id(missing_rows, record_id)

            save_enriched_and_missing(enriched_rows, missing_rows, missing_fieldnames)

            LOGGER.info("record_id %s manually fixed using %s", record_id, input_type)
            print(f"record_id {record_id} updated.")
            return enriched_rows, missing_rows

        except Exception as exc:
            LOGGER.warning("failed for record_id %s: %s", record_id, exc)
            print(f"Failed: {exc}")


def resolve_any_record_id(
    enriched_rows: list[dict[str, Any]],
    missing_rows: list[dict[str, Any]],
    missing_fieldnames: list[str],
    record_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    missing_row = find_missing_row(missing_rows, record_id)
    if missing_row is not None:
        return resolve_single_missing_record(
            enriched_rows=enriched_rows,
            missing_rows=missing_rows,
            missing_fieldnames=missing_fieldnames,
            record_id=record_id,
        )

    enriched_row = find_enriched_row(enriched_rows, record_id)
    if enriched_row is None:
        print(f"record_id {record_id} not found.")
        return enriched_rows, missing_rows

    print_current_record(enriched_row)

    while True:
        user_input = input("Apple ID / ASIN / image URL / skip / quit: ").strip()

        if user_input == "skip":
            return enriched_rows, missing_rows

        if user_input == "quit":
            raise KeyboardInterrupt

        try:
            new_row, input_type = build_manual_row_for_input(record_id, enriched_row, user_input)

            print_detail_preview(new_row)
            confirm = input("Confirm? yes/no: ").strip().lower()
            if confirm not in {"yes", "y"}:
                continue

            enriched_rows = append_or_replace_by_record_id(enriched_rows, new_row)
            save_enriched_and_missing(enriched_rows, missing_rows, missing_fieldnames)

            LOGGER.info("record_id %s manually modified in enriched using %s", record_id, input_type)
            print(f"record_id {record_id} updated.")
            return enriched_rows, missing_rows

        except Exception as exc:
            LOGGER.warning("failed for record_id %s: %s", record_id, exc)
            print(f"Failed: {exc}")


def main() -> None:
    LOGGER.info("manual_fix_jp_book_covers started")

    enriched_rows = load_csv(ENRICHED_CSV)
    missing_rows = load_csv(MISSING_CSV)

    print(f"Missing path: {MISSING_CSV}")
    print(f"Missing rows loaded: {len(missing_rows)}")

    if not missing_rows and not enriched_rows:
        print("No data found.")
        return

    missing_fieldnames = list(missing_rows[0].keys()) if missing_rows else DEFAULT_MISSING_FIELDNAMES

    try:
        for row in list(missing_rows):
            record_id = safe_text(row.get("record_id"))
            enriched_rows, missing_rows = resolve_single_missing_record(
                enriched_rows=enriched_rows,
                missing_rows=missing_rows,
                missing_fieldnames=missing_fieldnames,
                record_id=record_id,
            )

        if not missing_rows and MISSING_CSV.exists():
            MISSING_CSV.unlink()

        while True:
            extra = input("Any other record_id to modify? Enter record_id / no / quit: ").strip()
            if extra.lower() in {"no", "n", ""}:
                break
            if extra.lower() == "quit":
                raise KeyboardInterrupt

            enriched_rows, missing_rows = resolve_any_record_id(
                enriched_rows=enriched_rows,
                missing_rows=missing_rows,
                missing_fieldnames=missing_fieldnames,
                record_id=extra,
            )

        save_enriched_and_missing(enriched_rows, missing_rows, missing_fieldnames)
        LOGGER.info("manual_fix_jp_book_covers finished")

    except KeyboardInterrupt:
        save_enriched_and_missing(enriched_rows, missing_rows, missing_fieldnames)
        LOGGER.info("manual_fix_jp_book_covers interrupted by user")
        print("\nInterrupted. Current progress saved.")


if __name__ == "__main__":
    main()
