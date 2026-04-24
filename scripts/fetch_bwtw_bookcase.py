from __future__ import annotations

import csv
import logging
import random
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parent.parent

OUTPUT_CSV = PROJECT_ROOT / "data" / "raw" / "bwtw_bookcase_raw.csv"
FAILED_PAGES_CSV = PROJECT_ROOT / "data" / "raw" / "bwtw_bookcase_failed_pages.csv"
STORAGE_STATE_JSON = PROJECT_ROOT / "data" / "session" / "bwtw_storage_state.json"
TARGET_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tagged_market.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "fetch_bwtw_bookcase.log"

BASE_URL = "https://www.bookwalker.com.tw/bookcase/available_book_list/all?page={page}"

FORCE_LOGIN = False
START_PAGE = 1
HEADLESS = False
BUFFER_ROWS = 10

PAGE_WAIT_MIN_MS = 1200
PAGE_WAIT_MAX_MS = 2600
BETWEEN_PAGE_SLEEP_MIN = 1.8
BETWEEN_PAGE_SLEEP_MAX = 4.2
MAX_PAGE_RETRIES = 2
PROGRESS_LOG_INTERVAL = 10

OUTPUT_FIELDNAMES = [
    "product_id",
    "title_raw",
    "author_raw",
    "category_raw",
    "publisher_raw",
    "publish_date_raw",
    "purchase_date_raw",
    "cover_url",
    "source_market",
]

FAILED_PAGE_FIELDNAMES = [
    "page_no",
    "status",
    "url",
]


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("fetch_bwtw_bookcase")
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


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_parent_dir(path)

    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def save_failed_pages_or_delete(failed_pages: list[dict[str, Any]]) -> None:
    if failed_pages:
        save_csv_rows(FAILED_PAGES_CSV, FAILED_PAGE_FIELDNAMES, failed_pages)
    elif FAILED_PAGES_CSV.exists():
        FAILED_PAGES_CSV.unlink()


def random_page_wait(page) -> None:
    page.wait_for_timeout(random.randint(PAGE_WAIT_MIN_MS, PAGE_WAIT_MAX_MS))


def random_between_page_sleep() -> None:
    time.sleep(random.uniform(BETWEEN_PAGE_SLEEP_MIN, BETWEEN_PAGE_SLEEP_MAX))


def normalize_cover_url(url: str) -> str:
    url = normalize_text(url)
    if not url:
        return ""
    return re.sub(r"_1(?=\.[A-Za-z0-9]+$)", "", url)


def detect_page_state(page) -> str:
    current_url = page.url.lower()

    if "login" in current_url:
        return "login"

    try:
        body_text = page.locator("body").inner_text(timeout=5000)
    except Exception:
        body_text = ""

    flags = ["驗證", "验证", "人機", "機器人", "captcha", "recaptcha"]
    if any(flag.lower() in body_text.lower() for flag in flags):
        return "verification"

    return "ok"


def parse_total_pages(page) -> int:
    select = page.locator("select.pageNumSelect")
    if select.count() == 0:
        return 1

    options = select.locator("option")
    max_page = 1

    for i in range(options.count()):
        value = normalize_text(options.nth(i).get_attribute("value"))
        text = normalize_text(options.nth(i).inner_text())

        match_value = re.search(r"[?&]page=(\d+)", value)
        match_text = re.search(r"第\s*(\d+)\s*頁", text)

        page_no = None
        if match_value:
            page_no = int(match_value.group(1))
        elif match_text:
            page_no = int(match_text.group(1))

        if page_no and page_no > max_page:
            max_page = page_no

    return max_page


def collect_page_rows(page) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    page.wait_for_selector("div.readerBooks", timeout=15000)

    items = page.locator("li")
    item_count = items.count()

    for i in range(item_count):
        item = items.nth(i)

        detail_li = item.locator('li[data-action="click->bookcase#display_book_info"]')
        if detail_li.count() == 0:
            continue

        detail = detail_li.first

        title_raw = normalize_text(detail.get_attribute("data-product_name"))
        author_raw = normalize_text(detail.get_attribute("data-author"))
        category_raw = normalize_text(detail.get_attribute("data-category"))
        publisher_raw = normalize_text(detail.get_attribute("data-vendor"))
        publish_date_raw = normalize_text(detail.get_attribute("data-publish_at"))
        purchase_date_raw = normalize_text(detail.get_attribute("data-buy_at"))
        cover_url = normalize_cover_url(detail.get_attribute("data-product_image"))

        product_id = ""
        checkbox = item.locator("input[name='products']")
        if checkbox.count() > 0:
            product_id = normalize_text(checkbox.first.get_attribute("value"))

        if not title_raw:
            title_node = item.locator("div.readerBookName")
            if title_node.count() > 0:
                title_raw = normalize_text(title_node.first.inner_text())

        if not author_raw:
            author_node = item.locator("div.readerBookAuthor")
            if author_node.count() > 0:
                author_raw = normalize_text(author_node.first.inner_text())

        if not category_raw:
            category_node = item.locator("div.readerBookSort")
            if category_node.count() > 0:
                category_raw = normalize_text(category_node.first.inner_text())

        if not title_raw:
            continue

        rows.append(
            {
                "product_id": product_id,
                "title_raw": title_raw,
                "author_raw": author_raw,
                "category_raw": category_raw,
                "publisher_raw": publisher_raw,
                "publish_date_raw": publish_date_raw,
                "purchase_date_raw": purchase_date_raw,
                "cover_url": cover_url,
                "source_market": "TW",
            }
        )

    return rows


def deduplicate_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, ...]] = set()
    deduplicated_rows: list[dict[str, Any]] = []

    for row in rows:
        product_id = normalize_text(row.get("product_id"))

        if product_id:
            key = ("product_id", product_id)
        else:
            key = (
                normalize_text(row.get("title_raw")),
                normalize_text(row.get("publisher_raw")),
                normalize_text(row.get("purchase_date_raw")),
            )

        if key in seen:
            continue

        seen.add(key)
        deduplicated_rows.append(row)

    return deduplicated_rows


def count_target_tw_rows() -> int:
    if not TARGET_CSV.exists():
        return 0

    with TARGET_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return sum(
            1
            for row in reader
            if normalize_text(row.get("market_guess")).upper() == "TW"
        )


def login_and_save_state(playwright, logger: logging.Logger) -> None:
    ensure_parent_dir(STORAGE_STATE_JSON)

    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()

    logger.info("Opening BookWalker TW homepage for manual login.")
    page.goto("https://www.bookwalker.com.tw/", wait_until="domcontentloaded")

    print("Please log in to BookWalker TW manually, open the bookcase page, then press Enter...")
    input()

    context.storage_state(path=str(STORAGE_STATE_JSON))
    logger.info("Saved storage state to %s", STORAGE_STATE_JSON)

    context.close()
    browser.close()


def create_context_from_state(playwright):
    browser = playwright.chromium.launch(headless=HEADLESS)
    context = browser.new_context(
        storage_state=str(STORAGE_STATE_JSON),
        viewport={"width": 1440, "height": 1000},
    )
    return browser, context


def ensure_valid_storage_state(playwright, logger: logging.Logger) -> None:
    if FORCE_LOGIN or not STORAGE_STATE_JSON.exists():
        logger.info("No valid storage state preset. Launching manual login.")
        login_and_save_state(playwright, logger)
        return

    browser, context = create_context_from_state(playwright)
    page = context.new_page()

    try:
        test_url = BASE_URL.format(page=START_PAGE)
        logger.info("Validating existing storage state using %s", test_url)
        page.goto(test_url, wait_until="domcontentloaded", timeout=30000)
        random_page_wait(page)

        state = detect_page_state(page)
        if state != "ok":
            logger.warning("Existing storage state is invalid (%s). Re-login required.", state)
            context.close()
            browser.close()
            login_and_save_state(playwright, logger)
            return

        logger.info("Existing storage state is valid.")
    finally:
        context.close()
        browser.close()


def fetch_single_page(page, page_no: int, logger: logging.Logger) -> tuple[list[dict[str, Any]], str]:
    url = BASE_URL.format(page=page_no)

    for attempt in range(1, MAX_PAGE_RETRIES + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            random_page_wait(page)

            state = detect_page_state(page)
            if state != "ok":
                return [], state

            page_rows = collect_page_rows(page)
            return page_rows, "ok"

        except PlaywrightTimeoutError:
            logger.warning("Timeout on page %s (attempt %s/%s)", page_no, attempt, MAX_PAGE_RETRIES)
            if attempt == MAX_PAGE_RETRIES:
                return [], "timeout"

        except Exception as exc:
            logger.exception(
                "Exception on page %s (attempt %s/%s): %s",
                page_no,
                attempt,
                MAX_PAGE_RETRIES,
                exc,
            )
            if attempt == MAX_PAGE_RETRIES:
                return [], f"exception: {exc}"

    return [], "unknown"


def fetch_bookcase_rows(logger: logging.Logger) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    all_rows: list[dict[str, Any]] = []
    failed_pages: list[dict[str, Any]] = []

    success_pages = 0
    total_pages = 0

    target_tw_count = count_target_tw_rows()
    stop_threshold = target_tw_count + BUFFER_ROWS if target_tw_count > 0 else 0

    logger.info("Target TW rows: %s", target_tw_count)
    logger.info("Buffer rows: %s", BUFFER_ROWS)
    logger.info("Stop threshold: %s", stop_threshold)
    logger.info("Early stop enabled: %s", bool(stop_threshold))

    with sync_playwright() as playwright:
        ensure_valid_storage_state(playwright, logger)

        browser, context = create_context_from_state(playwright)
        page = context.new_page()

        try:
            first_url = BASE_URL.format(page=START_PAGE)
            logger.info("Opening first page to detect total pages: %s", first_url)
            page.goto(first_url, wait_until="domcontentloaded", timeout=30000)
            random_page_wait(page)

            first_state = detect_page_state(page)
            if first_state != "ok":
                failed_pages.append(
                    {
                        "page_no": START_PAGE,
                        "status": first_state,
                        "url": first_url,
                    }
                )
                logger.warning("Cannot proceed. First page state: %s", first_state)
                return all_rows, failed_pages, total_pages, success_pages

            total_pages = parse_total_pages(page)
            logger.info("Detected total pages: %s", total_pages)

            first_page_rows = collect_page_rows(page)
            all_rows.extend(first_page_rows)
            success_pages += 1

            if stop_threshold and len(all_rows) >= stop_threshold:
                logger.info(
                    "Early stop reached after first page: rows=%s threshold=%s",
                    len(all_rows),
                    stop_threshold,
                )
                return all_rows, failed_pages, total_pages, success_pages

            if success_pages % PROGRESS_LOG_INTERVAL == 0:
                logger.info(
                    "Progress summary: success pages=%s/%s, failed pages=%s, raw rows=%s",
                    success_pages,
                    total_pages,
                    len(failed_pages),
                    len(all_rows),
                )

            for page_no in range(START_PAGE + 1, total_pages + 1):
                random_between_page_sleep()

                page_rows, status = fetch_single_page(page, page_no, logger)

                if status == "ok":
                    all_rows.extend(page_rows)
                    success_pages += 1

                    if stop_threshold and len(all_rows) >= stop_threshold:
                        logger.info(
                            "Early stop reached at page %s: rows=%s threshold=%s",
                            page_no,
                            len(all_rows),
                            stop_threshold,
                        )
                        break

                    if success_pages % PROGRESS_LOG_INTERVAL == 0:
                        logger.info(
                            "Progress summary: success pages=%s/%s, failed pages=%s, raw rows=%s, current page=%s",
                            success_pages,
                            total_pages,
                            len(failed_pages),
                            len(all_rows),
                            page_no,
                        )
                    continue

                failed_pages.append(
                    {
                        "page_no": page_no,
                        "status": status,
                        "url": BASE_URL.format(page=page_no),
                    }
                )

                logger.warning("Stopped at page %s due to status: %s", page_no, status)
                break

        finally:
            context.close()
            browser.close()

    return all_rows, failed_pages, total_pages, success_pages


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    all_rows, failed_pages, total_pages, success_pages = fetch_bookcase_rows(logger)
    deduplicated_rows = deduplicate_rows(all_rows)

    save_csv_rows(OUTPUT_CSV, OUTPUT_FIELDNAMES, deduplicated_rows)
    save_failed_pages_or_delete(failed_pages)

    logger.info("Total pages detected: %s", total_pages)
    logger.info("Successful pages fetched: %s", success_pages)
    logger.info("Failed pages: %s", len(failed_pages))
    logger.info("Raw rows: %s", len(all_rows))
    logger.info("Deduplicated rows: %s", len(deduplicated_rows))
    logger.info("Saved bookcase rows to %s", OUTPUT_CSV)

    if FAILED_PAGES_CSV.exists():
        logger.info("Saved failed page rows to %s", FAILED_PAGES_CSV)
    else:
        logger.info("No failed pages remain. %s was removed.", FAILED_PAGES_CSV)

    logger.info("Script finished.")


if __name__ == "__main__":
    main()