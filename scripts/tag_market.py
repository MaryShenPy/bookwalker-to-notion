from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent

BOOKS_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_incremental.csv"
PUBLISHER_MAP_CSV = PROJECT_ROOT / "data" / "processed" / "publisher_map_master.csv"
MANUAL_ALIAS_CSV = PROJECT_ROOT / "data" / "manual" / "publisher_alias_manual.csv"

OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tagged_market.csv"
CANDIDATE_CSV = PROJECT_ROOT / "data" / "manual" / "publisher_alias_candidates.csv"

LOG_FILE = PROJECT_ROOT / "logs" / "tag_market.log"

INPUT_RECORD_ID_FIELD = "record_id"
INPUT_TITLE_FIELD = "書誌名"
INPUT_PURCHASE_DATE_FIELD = "購入日"
INPUT_PUBLISHER_FIELD = "出版社名"

SOURCE_PRIORITY = {
    "MANUAL": 1,
    "BOOKWALKER_JP": 2,
    "BOOKWALKER_TW": 3,
}


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("tag_market")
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


def normalize_text(text: Any) -> str:
    if text is None:
        return ""
    return str(text).strip()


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


def build_manual_alias_index(path: Path) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}

    if not path.exists():
        return index

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        for row in reader:
            publisher_raw = normalize_text(row.get("publisher_raw"))
            publisher_canonical = normalize_text(row.get("publisher_canonical"))
            source = normalize_text(row.get("source"))
            market = normalize_text(row.get("market"))

            if not publisher_raw:
                continue

            index[publisher_raw] = {
                "publisher_canonical": publisher_canonical or publisher_raw,
                "source": source or "MANUAL",
                "market": market or "UNKNOWN",
            }

    return index


def build_publisher_index(path: Path) -> dict[str, list[dict[str, str]]]:
    index: dict[str, list[dict[str, str]]] = {}

    if not path.exists():
        return index

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        for row in reader:
            publisher_name = normalize_text(row.get("publisher_name"))
            source = normalize_text(row.get("source"))
            market = normalize_text(row.get("market"))

            if not publisher_name:
                continue

            index.setdefault(publisher_name, []).append(
                {
                    "source": source,
                    "market": market,
                }
            )

    return index


def choose_best_match(matches: list[dict[str, str]]) -> dict[str, str]:
    def sort_key(item: dict[str, str]) -> tuple[int, str]:
        return SOURCE_PRIORITY.get(item["source"], 999), item["source"]

    return sorted(matches, key=sort_key)[0]


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    if not BOOKS_CSV.exists():
        raise FileNotFoundError(f"Input file not found: {BOOKS_CSV}")

    manual_alias_index = build_manual_alias_index(MANUAL_ALIAS_CSV)
    publisher_index = build_publisher_index(PUBLISHER_MAP_CSV)

    output_rows: list[dict[str, str]] = []
    candidate_rows: list[dict[str, str]] = []

    seen_unmatched_publishers = set()

    input_rows = load_csv_rows(BOOKS_CSV)

    logger.info("Loaded %s rows from %s", len(input_rows), BOOKS_CSV)
    logger.info("Loaded %s manual alias rules", len(manual_alias_index))
    logger.info("Loaded %s publisher-map keys", len(publisher_index))

    for row in input_rows:
        record_id = normalize_text(row.get(INPUT_RECORD_ID_FIELD))
        title_raw = normalize_text(row.get(INPUT_TITLE_FIELD))
        purchase_date = normalize_text(row.get(INPUT_PURCHASE_DATE_FIELD))
        publisher_raw = normalize_text(row.get(INPUT_PUBLISHER_FIELD))

        publisher_canonical = publisher_raw
        market_guess = "UNKNOWN"
        match_source = ""
        match_status = "unmatched"

        if publisher_raw in manual_alias_index:
            manual_match = manual_alias_index[publisher_raw]

            publisher_canonical = manual_match["publisher_canonical"]
            market_guess = manual_match["market"]
            match_source = manual_match["source"]
            match_status = "matched_manual"

        elif publisher_raw in publisher_index:
            matches = publisher_index[publisher_raw]
            best = choose_best_match(matches)

            publisher_canonical = publisher_raw
            market_guess = best["market"]
            match_source = best["source"]
            match_status = "matched_platform"

        else:
            if publisher_raw not in seen_unmatched_publishers:
                candidate_rows.append(
                    {
                        "publisher_raw": publisher_raw
                    }
                )
                seen_unmatched_publishers.add(publisher_raw)

            logger.warning(
                "record_id=%s publisher not found: %s",
                record_id,
                publisher_raw,
            )

        output_rows.append(
            {
                "record_id": record_id,
                "title_raw": title_raw,
                "purchase_date": purchase_date,
                "publisher_raw": publisher_raw,
                "publisher_canonical": publisher_canonical,
                "market_guess": market_guess,
                "match_source": match_source,
                "match_status": match_status,
            }
        )

    output_fieldnames = [
        "record_id",
        "title_raw",
        "purchase_date",
        "publisher_raw",
        "publisher_canonical",
        "market_guess",
        "match_source",
        "match_status",
    ]

    candidate_fieldnames = [
        "publisher_raw"
    ]

    save_csv_rows(OUTPUT_CSV, output_fieldnames, output_rows)

    if candidate_rows:
        save_csv_rows(CANDIDATE_CSV, candidate_fieldnames, candidate_rows)
        logger.info("Saved unmatched publisher candidates to %s", CANDIDATE_CSV)
    else:
        if CANDIDATE_CSV.exists():
            CANDIDATE_CSV.unlink()
            logger.info("No unmatched publishers. Removed old candidate file.")

    matched_manual = sum(row["match_status"] == "matched_manual" for row in output_rows)
    matched_platform = sum(row["match_status"] == "matched_platform" for row in output_rows)
    unmatched = sum(row["match_status"] == "unmatched" for row in output_rows)

    logger.info("Matched by manual alias: %s", matched_manual)
    logger.info("Matched by publisher map: %s", matched_platform)
    logger.info("Unmatched rows: %s", unmatched)

    logger.info("Script finished.")


if __name__ == "__main__":
    main()