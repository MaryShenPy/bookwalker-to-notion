from __future__ import annotations

import csv
import logging
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


BWJP_URL = "https://bookwalker.jp/company/"
BWTW_URL = "https://www.bookwalker.com.tw/vendor_list"

PROJECT_ROOT = Path(__file__).resolve().parent.parent

RAW_JP = PROJECT_ROOT / "data" / "raw" / "jp_publishers_bwjp.csv"
RAW_TW = PROJECT_ROOT / "data" / "raw" / "tw_publishers_bwtw.csv"
MASTER_OUTPUT = PROJECT_ROOT / "data" / "processed" / "publisher_map_master.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "build_publisher_mapping.log"

FIELDNAMES = ["publisher_name", "source", "market"]


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("build_publisher_mapping")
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


def create_session() -> requests.Session:
    session = requests.Session()

    retry = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )

    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0 Safari/537.36"
            )
        }
    )

    return session


def normalize_text(text: str | None) -> str:
    if text is None:
        return ""
    return text.strip()


def deduplicate_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    cleaned: list[dict[str, str]] = []

    for row in rows:
        key = (
            row["publisher_name"],
            row["source"],
            row["market"],
        )

        if key in seen:
            continue

        seen.add(key)
        cleaned.append(row)

    cleaned.sort(
        key=lambda x: (
            x["publisher_name"],
            x["market"],
            x["source"],
        )
    )

    return cleaned


def fetch_bwjp_publishers(session: requests.Session) -> list[dict[str, str]]:
    response = session.get(BWJP_URL, timeout=20)
    response.raise_for_status()
    response.encoding = response.apparent_encoding

    soup = BeautifulSoup(response.text, "html.parser")

    company_wrap = soup.find("div", id="companyWrap")
    if not company_wrap:
        raise RuntimeError("BWJP: companyWrap not found")

    result_list = company_wrap.find("ul", class_="o-result__list")
    if not result_list:
        raise RuntimeError("BWJP: publisher list not found")

    rows: list[dict[str, str]] = []

    for li in result_list.find_all("li"):
        anchor = li.find("a")
        if not anchor:
            continue

        publisher_name = normalize_text(anchor.get_text())
        if not publisher_name:
            continue

        rows.append(
            {
                "publisher_name": publisher_name,
                "source": "BOOKWALKER_JP",
                "market": "JP",
            }
        )

    return deduplicate_rows(rows)


def fetch_bwtw_publishers(session: requests.Session) -> list[dict[str, str]]:
    response = session.get(BWTW_URL, timeout=20)
    response.raise_for_status()
    response.encoding = response.apparent_encoding

    soup = BeautifulSoup(response.text, "html.parser")

    rows: list[dict[str, str]] = []

    for div in soup.find_all("div", class_="pub_package"):
        paragraph = div.find("p")
        if not paragraph:
            continue

        publisher_name = normalize_text(paragraph.get_text())
        if not publisher_name:
            continue

        rows.append(
            {
                "publisher_name": publisher_name,
                "source": "BOOKWALKER_TW",
                "market": "TW",
            }
        )

    return deduplicate_rows(rows)


def save_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def merge_rows(
    jp_rows: list[dict[str, str]],
    tw_rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    return deduplicate_rows(jp_rows + tw_rows)


def main() -> None:
    logger = setup_logger()
    session = create_session()

    logger.info("Script started")

    logger.info("Fetching BWJP publishers")
    jp_rows = fetch_bwjp_publishers(session)
    save_csv(RAW_JP, jp_rows)
    logger.info("Saved %s BWJP rows", len(jp_rows))

    logger.info("Fetching BWTW publishers")
    tw_rows = fetch_bwtw_publishers(session)
    save_csv(RAW_TW, tw_rows)
    logger.info("Saved %s BWTW rows", len(tw_rows))

    logger.info("Merging publisher lists")
    merged_rows = merge_rows(jp_rows, tw_rows)
    save_csv(MASTER_OUTPUT, merged_rows)
    logger.info("Saved %s merged rows", len(merged_rows))

    logger.info("Script finished")


if __name__ == "__main__":
    main()
