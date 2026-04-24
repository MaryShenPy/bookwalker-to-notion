from __future__ import annotations

import logging
import shutil
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"
LOGS_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOGS_DIR / "backup_and_reset_data.log"

TARGET_DIRS = {
    "raw": {"clear_after_backup": True},
    "processed": {"clear_after_backup": True},
    "session": {"clear_after_backup": True},
    "manual": {"clear_after_backup": True},
    "final": {"clear_after_backup": True},
}

MANUAL_FILES_TO_KEEP = {"publisher_alias_manual.csv"}


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("backup_and_reset_data")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)

    return logger


def iter_contents(path: Path) -> list[Path]:
    if not path.exists() or not path.is_dir():
        return []
    return [p for p in path.iterdir()]


def is_non_empty_dir(path: Path) -> bool:
    return len(iter_contents(path)) > 0


def copy_directory_contents(src: Path, dst: Path) -> int:
    if not src.exists() or not src.is_dir():
        return 0

    items = iter_contents(src)
    if not items:
        return 0

    dst_root = dst / src.name
    dst_root.mkdir(parents=True, exist_ok=True)

    copied_count = 0

    for item in items:
        target = dst_root / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
        copied_count += 1

    return copied_count


def clear_directory_contents(path: Path) -> int:
    if not path.exists() or not path.is_dir():
        return 0

    items = iter_contents(path)
    removed_count = 0

    for item in items:
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
        removed_count += 1

    return removed_count


def clear_manual_directory_contents(path: Path) -> tuple[int, int]:
    if not path.exists() or not path.is_dir():
        return 0, 0

    items = iter_contents(path)
    removed_count = 0
    kept_count = 0

    for item in items:
        if item.is_file() and item.name in MANUAL_FILES_TO_KEEP:
            kept_count += 1
            continue

        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
        removed_count += 1

    return removed_count, kept_count


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    existing_targets: dict[str, Path] = {
        name: DATA_DIR / name for name in TARGET_DIRS
    }

    non_empty_targets = {
        name: path
        for name, path in existing_targets.items()
        if is_non_empty_dir(path)
    }

    logs_has_content = is_non_empty_dir(LOGS_DIR)

    if not non_empty_targets and not logs_has_content:
        logger = setup_logger()
        logger.info("No non-empty target folders found. Backup skipped.")
        logger.info("Script finished.")
        return

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup_root = HISTORY_DIR / f"backup_{timestamp}"
    backup_root.mkdir(parents=True, exist_ok=True)

    summary_lines: list[str] = []
    summary_lines.append(f"Created backup folder: {backup_root}")

    for name, src_path in non_empty_targets.items():
        copied = copy_directory_contents(src_path, backup_root)
        summary_lines.append(f"Backed up data/{name} ({copied} top-level entries).")

        if name == "manual":
            removed, kept = clear_manual_directory_contents(src_path)
            kept_text = ", ".join(sorted(MANUAL_FILES_TO_KEEP)) if kept else "none"
            summary_lines.append(
                f"Cleared data/manual ({removed} top-level entries removed, {kept} kept: {kept_text})."
            )
        elif TARGET_DIRS[name]["clear_after_backup"]:
            removed = clear_directory_contents(src_path)
            summary_lines.append(f"Cleared data/{name} ({removed} top-level entries removed).")
        else:
            summary_lines.append(f"Kept data/{name} unchanged after backup.")

    if logs_has_content:
        copied_logs = copy_directory_contents(LOGS_DIR, backup_root)
        clear_directory_contents(LOGS_DIR)
        summary_lines.append(f"Backed up logs ({copied_logs} top-level entries).")
        summary_lines.append("Cleared logs (all top-level entries removed).")
    else:
        summary_lines.append("Logs folder is empty. Logs backup skipped.")

    logger = setup_logger()
    logger.info("Script started.")
    for line in summary_lines:
        logger.info(line)
    logger.info("Backup and reset completed.")
    logger.info("Script finished.")


if __name__ == "__main__":
    main()
