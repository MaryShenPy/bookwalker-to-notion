from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent

RAW_HOLDBOOKS = PROJECT_ROOT / "data" / "raw" / "holdBooks.csv"
HISTORY_DIR = PROJECT_ROOT / "data" / "history"
OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_incremental.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "prepare_holdbooks_input.log"

INPUT_ARCHIVE_FIELD = "アーカイブかどうか"
INPUT_LABEL_FIELD = "レーベル名"


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("prepare_holdbooks_input")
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


def safe_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def is_archived(row: dict[str, str]) -> bool:
    return safe_text(row.get(INPUT_ARCHIVE_FIELD)) == "アーカイブ"


def find_latest_backup_dir() -> Path | None:
    if not HISTORY_DIR.exists():
        return None

    backup_dirs = sorted(
        [p for p in HISTORY_DIR.iterdir() if p.is_dir() and p.name.startswith("backup_")],
        key=lambda p: p.name,
        reverse=True,
    )

    return backup_dirs[0] if backup_dirs else None


def find_latest_historical_raw(backup_dir: Path | None) -> Path | None:
    if backup_dir is None:
        return None

    candidate = backup_dir / "raw" / "holdBooks.csv"
    return candidate if candidate.exists() else None


def find_latest_historical_incremental(backup_dir: Path | None) -> Path | None:
    if backup_dir is None:
        return None

    candidate = backup_dir / "processed" / "holdBooks_incremental.csv"
    return candidate if candidate.exists() else None


def get_max_record_id(path: Path | None, logger: logging.Logger) -> int:
    if path is None or not path.exists():
        logger.info("No historical incremental file found. record_id will start from 1.")
        return 0

    rows = load_csv_rows(path)
    max_id = 0

    for row in rows:
        record_id = safe_text(row.get("record_id"))
        if record_id.isdigit():
            max_id = max(max_id, int(record_id))

    logger.info("Latest historical max record_id: %s", max_id)
    return max_id


def build_incremental_rows(
    current_rows: list[dict[str, str]],
    historical_raw_rows: list[dict[str, str]] | None,
    logger: logging.Logger,
) -> list[dict[str, str]]:
    if historical_raw_rows is None:
        logger.info(
            "No historical raw holdBooks.csv found. Current file is treated as the initial full batch."
        )
        return current_rows

    current_count = len(current_rows)
    historical_count = len(historical_raw_rows)

    logger.info("Historical raw rows: %s", historical_count)
    logger.info("Current raw rows: %s", current_count)

    if current_count < historical_count:
        logger.warning(
            "Current holdBooks.csv has fewer rows than the latest historical raw backup. "
            "Treating current file as a full batch instead of incremental."
        )
        return current_rows

    new_count = current_count - historical_count

    if new_count == 0:
        logger.info("No newly added rows detected.")
        return []

    logger.info("Detected %s newly added rows.", new_count)
    return current_rows[:new_count]


def add_record_id(rows: list[dict[str, str]], starting_id: int) -> list[dict[str, str]]:
    output_rows: list[dict[str, str]] = []

    for offset, row in enumerate(rows, start=1):
        new_row = {
            k: v for k, v in row.items()
            if k not in {INPUT_ARCHIVE_FIELD, INPUT_LABEL_FIELD}
        }
        new_row["record_id"] = str(starting_id + offset)
        output_rows.append(new_row)

    return output_rows


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    if not RAW_HOLDBOOKS.exists():
        raise FileNotFoundError(f"Raw holdBooks.csv not found: {RAW_HOLDBOOKS}")

    logger.info("Loading current holdBooks.csv from %s", RAW_HOLDBOOKS)
    current_rows = load_csv_rows(RAW_HOLDBOOKS)

    latest_backup_dir = find_latest_backup_dir()
    if latest_backup_dir is not None:
        logger.info("Using latest backup folder: %s", latest_backup_dir)
    else:
        logger.info("No backup folder found under data/history/.")

    historical_raw_path = find_latest_historical_raw(latest_backup_dir)
    historical_incremental_path = find_latest_historical_incremental(latest_backup_dir)

    historical_raw_rows: list[dict[str, str]] | None = None
    if historical_raw_path is not None:
        logger.info("Using historical raw holdBooks.csv: %s", historical_raw_path)
        historical_raw_rows = load_csv_rows(historical_raw_path)
    else:
        logger.info("No historical raw holdBooks.csv found.")

    starting_record_id = get_max_record_id(historical_incremental_path, logger)

    incremental_rows_raw = build_incremental_rows(
        current_rows=current_rows,
        historical_raw_rows=historical_raw_rows,
        logger=logger,
    )

    archived_count = sum(1 for row in incremental_rows_raw if is_archived(row))
    kept_rows = [row for row in incremental_rows_raw if not is_archived(row)]

    logger.info("Archived rows excluded: %s", archived_count)
    logger.info("Rows kept for processing: %s", len(kept_rows))

    original_fieldnames = list(current_rows[0].keys()) if current_rows else []

    output_rows = add_record_id(kept_rows, starting_record_id)
    output_fieldnames = ["record_id"] + [
        f for f in original_fieldnames
        if f not in {"record_id", INPUT_ARCHIVE_FIELD, INPUT_LABEL_FIELD}
    ]

    save_csv_rows(OUTPUT_CSV, output_fieldnames, output_rows)

    logger.info("Saved %s rows to %s", len(output_rows), OUTPUT_CSV)
    logger.info("Script finished.")


if __name__ == "__main__":
    main()