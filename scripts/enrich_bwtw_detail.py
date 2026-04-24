from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_CSV = PROJECT_ROOT / "data" / "raw" / "bwtw_bookcase_raw.csv"
OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "bwtw_bookcase_enriched.csv"
FAILED_CSV = PROJECT_ROOT / "data" / "processed" / "bwtw_detail_failed.csv"
PROGRESS_JSON = PROJECT_ROOT / "data" / "session" / "bwtw_detail_progress.json"
LOG_FILE = PROJECT_ROOT / "logs" / "enrich_bwtw_detail.log"

DETAIL_URL = "https://www.bookwalker.com.tw/product/{product_id}"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
ROW_MAX_RETRIES = 3
PROGRESS_LOG_INTERVAL = 50

OUTPUT_FIELDNAMES = [
    "product_id",
    "title_raw",
    "author_raw",
    "category_raw",
    "publisher_raw",
    "publish_date_raw",
    "purchase_date_raw",
    "cover_url",
    "price",
    "series_name",
    "tags_raw",
    "source_market",
]

FAILED_FIELDNAMES = [
    "product_id",
    "detail_url",
    "error",
]


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("enrich_bwtw_detail")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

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
    PROGRESS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with PROGRESS_JSON.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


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
            "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
            "Referer": "https://www.bookwalker.com.tw/",
            "Connection": "keep-alive",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )

    return session


def random_sleep() -> None:
    time.sleep(random.uniform(BETWEEN_REQUEST_SLEEP_MIN, BETWEEN_REQUEST_SLEEP_MAX))


def normalize_cover_url(url: str) -> str:
    url = normalize_text(url)
    if not url:
        return ""
    return re.sub(r"_1(?=\.[A-Za-z0-9]+$)", "", url)


def request_get(session: requests.Session, url: str) -> str:
    resp = session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code} for {url}")
    return resp.text


def extract_bwlayer_objects(html_text: str) -> list[dict[str, Any]]:
    matches = re.findall(r"window\.bwLayer\.push\((\{.*?\})\);", html_text, flags=re.DOTALL)
    objects: list[dict[str, Any]] = []

    for match in matches:
        try:
            objects.append(json.loads(match))
        except json.JSONDecodeError:
            continue

    return objects


def build_category_raw(taxonomy: Any) -> str:
    if not isinstance(taxonomy, list):
        return ""

    parts = [normalize_text(x) for x in taxonomy if normalize_text(x)]
    if not parts:
        return ""
    return " > ".join(parts)


def parse_detail_html(product_id: str, html_text: str) -> dict[str, str]:
    objects = extract_bwlayer_objects(html_text)

    product_value: dict[str, Any] = {}

    for obj in objects:
        if "productPageData" in obj:
            value = obj.get("productPageData", {}).get("value", {})
            if isinstance(value, dict):
                product_value = value
                break

    custom = product_value.get("custom", {}) if isinstance(product_value, dict) else {}
    taxonomy = product_value.get("taxonomy", []) if isinstance(product_value, dict) else []
    tags = custom.get("tags", []) if isinstance(custom, dict) else []

    cover_url = normalize_cover_url(product_value.get("product_image_url", ""))
    price = normalize_text(product_value.get("unit_price", ""))
    category_raw = build_category_raw(taxonomy)
    series_name = normalize_text(custom.get("series_name", ""))
    tags_raw = "; ".join(
        normalize_text(tag) for tag in tags if normalize_text(tag)
    ) if isinstance(tags, list) else normalize_text(tags)

    return {
        "product_id": product_id,
        "cover_url": cover_url,
        "price": price,
        "category_raw": category_raw,
        "series_name": series_name,
        "tags_raw": tags_raw,
    }


def get_existing_output_index(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for row in rows:
        product_id = normalize_text(row.get("product_id"))
        if product_id:
            index[product_id] = row
    return index


def find_resume_start_index(input_rows: list[dict[str, str]], progress: dict[str, Any]) -> int:
    last_processed_product_id = normalize_text(progress.get("last_processed_product_id"))
    if not last_processed_product_id:
        return 0

    for i, row in enumerate(input_rows):
        if normalize_text(row.get("product_id")) == last_processed_product_id:
            return i + 1

    return 0


def get_next_product_id(input_rows: list[dict[str, str]], current_index: int) -> str:
    next_index = current_index + 1
    if 0 <= next_index < len(input_rows):
        return normalize_text(input_rows[next_index].get("product_id"))
    return ""


def save_failed_rows_or_delete(failed_index: dict[str, dict[str, str]]) -> None:
    if failed_index:
        save_csv_rows(
            FAILED_CSV,
            FAILED_FIELDNAMES,
            list(failed_index.values()),
        )
    elif FAILED_CSV.exists():
        FAILED_CSV.unlink()


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"Input file not found: {INPUT_CSV}")

    input_rows = load_csv_rows(INPUT_CSV)
    output_rows = load_csv_rows(OUTPUT_CSV)
    failed_rows = load_csv_rows(FAILED_CSV)
    progress = load_progress()

    output_index = get_existing_output_index(output_rows)
    failed_index = {
        normalize_text(row.get("product_id")): row
        for row in failed_rows
        if normalize_text(row.get("product_id"))
    }

    start_index = find_resume_start_index(input_rows, progress)

    logger.info("Loaded %s input rows from %s", len(input_rows), INPUT_CSV)
    logger.info("Resume start index: %s", start_index)
    logger.info("Rows remaining in this run: %s", max(len(input_rows) - start_index, 0))

    session = create_session()

    processed_total = int(progress.get("processed_total", 0) or 0)
    last_processed_product_id = normalize_text(progress.get("last_processed_product_id"))

    processed_this_run = 0
    success_this_run = 0
    fail_this_run = 0

    for i in range(start_index, len(input_rows)):
        row = input_rows[i]

        product_id = normalize_text(row.get("product_id"))
        if not product_id:
            logger.warning("Skipping row %s because product_id is empty.", i)
            continue

        detail_url = DETAIL_URL.format(product_id=product_id)
        parsed_detail: dict[str, str] | None = None
        last_error = ""

        for attempt in range(1, ROW_MAX_RETRIES + 1):
            try:
                html_text = request_get(session, detail_url)
                parsed_detail = parse_detail_html(product_id, html_text)
                break
            except Exception as exc:
                last_error = normalize_text(exc)
                logger.warning(
                    "Failed detail fetch for product_id=%s (attempt %s/%s): %s",
                    product_id,
                    attempt,
                    ROW_MAX_RETRIES,
                    last_error,
                )
                random_sleep()

        if parsed_detail is None:
            failed_index[product_id] = {
                "product_id": product_id,
                "detail_url": detail_url,
                "error": last_error or "unknown_error",
            }
            fail_this_run += 1
        else:
            enriched_row = dict(row)
            enriched_row["cover_url"] = parsed_detail.get("cover_url") or normalize_text(row.get("cover_url"))
            enriched_row["price"] = parsed_detail.get("price", "")
            enriched_row["series_name"] = parsed_detail.get("series_name", "")
            enriched_row["tags_raw"] = parsed_detail.get("tags_raw", "")

            detail_category = parsed_detail.get("category_raw", "")
            if detail_category:
                enriched_row["category_raw"] = detail_category

            output_index[product_id] = enriched_row

            if product_id in failed_index:
                del failed_index[product_id]

            processed_total += 1
            last_processed_product_id = product_id
            success_this_run += 1

        processed_this_run += 1
        next_start_product_id = get_next_product_id(input_rows, i)

        save_csv_rows(
            OUTPUT_CSV,
            OUTPUT_FIELDNAMES,
            list(output_index.values()),
        )
        save_failed_rows_or_delete(failed_index)

        save_progress(
            {
                "last_processed_product_id": last_processed_product_id,
                "next_start_product_id": next_start_product_id,
                "processed_total": processed_total,
                "failed_count": len(failed_index),
                "stopped_reason": "running",
            }
        )

        if processed_this_run % PROGRESS_LOG_INTERVAL == 0:
            logger.info(
                "Progress summary: processed %s rows in this run, success=%s, failed=%s, current product_id=%s, remaining=%s",
                processed_this_run,
                success_this_run,
                fail_this_run,
                product_id,
                len(input_rows) - (i + 1),
            )

        random_sleep()

    save_progress(
        {
            "last_processed_product_id": last_processed_product_id,
            "next_start_product_id": "",
            "processed_total": processed_total,
            "failed_count": len(failed_index),
            "stopped_reason": "completed",
        }
    )

    save_failed_rows_or_delete(failed_index)

    logger.info(
        "Run completed: processed=%s, success=%s, failed=%s",
        processed_this_run,
        success_this_run,
        fail_this_run,
    )
    logger.info("Saved enriched output to %s", OUTPUT_CSV)
    if FAILED_CSV.exists():
        logger.info("Saved failed detail rows to %s", FAILED_CSV)
    else:
        logger.info("No failed detail rows remain. %s was removed.", FAILED_CSV)
    logger.info("Script finished.")


if __name__ == "__main__":
    main()