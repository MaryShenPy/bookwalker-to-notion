from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
DATA_DIR = PROJECT_ROOT / "data"

RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
MANUAL_DIR = DATA_DIR / "manual"
FINAL_DIR = DATA_DIR / "final"

PYTHON_EXE = sys.executable


def path_str(path: Path) -> str:
    return str(path.resolve())


def exists_and_has_data_rows(path: Path) -> bool:
    if not path.exists() or not path.is_file():
        return False

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
    except Exception:
        return True

    if not rows:
        return False

    if len(rows) == 1:
        return False

    for row in rows[1:]:
        if any(str(cell).strip() for cell in row):
            return True

    return False


def print_header(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def ask_yes_no(prompt: str, default: bool | None = None) -> bool:
    if default is True:
        suffix = " [Y/n]: "
    elif default is False:
        suffix = " [y/N]: "
    else:
        suffix = " [y/n]: "

    while True:
        answer = input(prompt + suffix).strip().lower()
        if not answer and default is not None:
            return default
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        print("Please answer yes or no.")


def ask_enter(prompt: str) -> None:
    input(prompt)


def run_script(script_name: str, extra_args: list[str] | None = None) -> None:
    script_path = SCRIPTS_DIR / script_name
    if not script_path.exists():
        raise FileNotFoundError(f"Script not found: {script_path}")

    cmd = [PYTHON_EXE, str(script_path)]
    if extra_args:
        cmd.extend(extra_args)

    print(f"\n>>> Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=path_str(PROJECT_ROOT))
    if result.returncode != 0:
        raise RuntimeError(f"Script failed with exit code {result.returncode}: {script_name}")


def confirm_holdbooks_ready() -> None:
    print_header("Manual prerequisite check for Step 03-04")

    holdbooks_path = RAW_DIR / "holdBooks.csv"
    print(f"Expected file path: {holdbooks_path}")

    while True:
        if not holdbooks_path.exists():
            print("holdBooks.csv is not found yet.")
            ask_enter("Please download it to data/raw/ and press Enter to check again...")
            continue

        print("holdBooks.csv detected.")
        ok_name = ask_yes_no("Is this the correct file and filename?", True)
        ok_encoding = ask_yes_no("Have you already reopened it with the correct encoding and saved it as UTF-8?", True)

        if ok_name and ok_encoding:
            return

        ask_enter("Please fix the file first, then press Enter to check again...")


def loop_step07_until_clean() -> None:
    candidate_csv = MANUAL_DIR / "publisher_alias_candidates.csv"
    manual_alias_csv = MANUAL_DIR / "publisher_alias_manual.csv"

    while True:
        print_header("Step 07: tag_market")
        run_script("tag_market.py")

        if not exists_and_has_data_rows(candidate_csv):
            print("No publisher alias candidates remain.")
            return

        print("\nManual intervention required.")
        print(f"Detected unresolved publisher aliases in: {candidate_csv}")
        print(f"Please update: {manual_alias_csv}")
        ask_enter("After updating publisher_alias_manual.csv, press Enter to rerun Step 07...")


def loop_step09_until_clean() -> None:
    failed_csv = PROCESSED_DIR / "bwtw_detail_failed.csv"

    while True:
        print_header("Step 09: enrich_bwtw_detail")
        run_script("enrich_bwtw_detail.py")

        if not exists_and_has_data_rows(failed_csv):
            print("No BookWalker TW detail failures remain.")
            return

        print(f"\nManual review required: {failed_csv}")
        print("Please inspect the failed products and decide how to proceed.")
        rerun = ask_yes_no("Do you want to rerun Step 09 now?", True)
        if not rerun:
            raise RuntimeError("Stopped at Step 09 because failed detail rows still exist.")


def loop_step10_until_clean() -> None:
    unmatched_csv = MANUAL_DIR / "tw_title_unmatched.csv"
    ambiguous_csv = MANUAL_DIR / "tw_title_ambiguous.csv"

    while True:
        print_header("Step 10: correct_tw_titles_from_bwtw")
        run_script("correct_tw_titles_from_bwtw.py")

        unmatched = exists_and_has_data_rows(unmatched_csv)
        ambiguous = exists_and_has_data_rows(ambiguous_csv)

        if not unmatched and not ambiguous:
            print("No unresolved TW title correction files remain.")
            return

        print("\nManual review required for TW title correction.")
        if unmatched:
            print(f"- Unmatched: {unmatched_csv}")
        if ambiguous:
            print(f"- Ambiguous: {ambiguous_csv}")

        ask_enter("Please handle the TW title correction issue, then press Enter to rerun Step 10...")


def handle_manual_stage(
    script_name: str,
    missing_csv: Path,
    stage_label: str,
) -> None:
    print_header(stage_label)

    if not exists_and_has_data_rows(missing_csv):
        print(f"No unresolved rows detected for {stage_label}.")
        return

    print(f"Missing file detected: {missing_csv}")
    print("The manual-fix script may still leave some rows unresolved if you choose skip or no luck.")
    print("That is allowed. The important condition is whether you have finished this round of manual review.")

    run_script(script_name)

    print(f"\nFinished running {script_name}.")
    if exists_and_has_data_rows(missing_csv):
        print(f"Remaining unresolved rows still exist in: {missing_csv}")
    else:
        print("No missing rows remain for this stage.")

    done = ask_yes_no("Have you finished this manual-review round and want to continue to the next step?", True)
    if not done:
        raise RuntimeError(f"Stopped after {stage_label} because manual session is not finished.")


def start_batch() -> None:
    print_header("Entrypoint: start_batch")
    run_script("backup_and_reset_data.py")
    confirm_holdbooks_ready()
    run_script("prepare_holdbooks_input.py")
    run_script("build_publisher_mapping.py")
    loop_step07_until_clean()

    print_header("start_batch completed")
    print("Outputs should now be ready through Step 07.")


def run_tw_pipeline() -> None:
    print_header("Entrypoint: run_tw_pipeline")

    print_header("Step 08: fetch_bwtw_bookcase")
    run_script("fetch_bwtw_bookcase.py")

    loop_step09_until_clean()
    loop_step10_until_clean()

    print_header("Step 11: build_metadata_query_input")
    run_script("build_metadata_query_input.py")

    print_header("Step 12: fetch_readmoo_metadata")
    run_script("fetch_readmoo_metadata.py")

    readmoo_missing = MANUAL_DIR / "readmoo_missing.csv"
    if exists_and_has_data_rows(readmoo_missing):
        handle_manual_stage(
            script_name="manual_fix_readmoo_matches.py",
            missing_csv=readmoo_missing,
            stage_label="Step 13: manual_fix_readmoo_matches",
        )
    else:
        print("No Readmoo missing rows detected. Step 13 skipped.")

    print_header("run_tw_pipeline completed")
    print("TW pipeline is complete through Step 13.")


def run_jp_pipeline() -> None:
    print_header("Entrypoint: run_jp_pipeline")

    print_header("Step 14: fetch_bwjp_metadata")
    run_script("fetch_bwjp_metadata.py")

    bwjp_missing = MANUAL_DIR / "bwjp_missing.csv"
    if exists_and_has_data_rows(bwjp_missing):
        handle_manual_stage(
            script_name="manual_fix_bwjp_matches.py",
            missing_csv=bwjp_missing,
            stage_label="Step 15: manual_fix_bwjp_matches",
        )
    else:
        print("No BWJP missing rows detected. Step 15 skipped.")

    print_header("Step 16: fetch_honto_metadata")
    run_script("fetch_honto_metadata.py")

    honto_missing = MANUAL_DIR / "honto_missing.csv"
    if exists_and_has_data_rows(honto_missing):
        handle_manual_stage(
            script_name="manual_fix_honto_matches.py",
            missing_csv=honto_missing,
            stage_label="Step 17: manual_fix_honto_matches",
        )
    else:
        print("No Honto missing rows detected. Step 17 skipped.")

    print_header("Step 18: fetch_jp_book_covers")
    run_script("fetch_jp_book_covers.py")

    covers_missing = MANUAL_DIR / "jp_book_covers_missing.csv"
    if exists_and_has_data_rows(covers_missing):
        handle_manual_stage(
            script_name="manual_fix_jp_book_covers_matches.py",
            missing_csv=covers_missing,
            stage_label="Step 19: manual_fix_jp_book_covers_matches",
        )
    else:
        print("No JP cover missing rows detected. Step 19 skipped.")

    print_header("run_jp_pipeline completed")
    print("JP pipeline is complete through Step 19.")


def run_final_export() -> None:
    print_header("Entrypoint: run_final_export")
    print("This will run Step 20: build_notion_import_table.py")
    print("The Step 20 script will still ask you to choose the JP price mode.")
    run_script("build_notion_import_table.py")

    final_csv = FINAL_DIR / "notion_import_books.csv"
    if final_csv.exists():
        print_header("run_final_export completed")
        print(f"Final CSV generated: {final_csv}")
    else:
        raise RuntimeError("Step 20 finished but notion_import_books.csv was not found.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run grouped workflow entrypoints for the BookWalker-to-Notion pipeline."
    )
    parser.add_argument(
        "entrypoint",
        choices=["start_batch", "run_tw_pipeline", "run_jp_pipeline", "run_final_export"],
        help="Which grouped entrypoint to run.",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.entrypoint == "start_batch":
            start_batch()
        elif args.entrypoint == "run_tw_pipeline":
            run_tw_pipeline()
        elif args.entrypoint == "run_jp_pipeline":
            run_jp_pipeline()
        elif args.entrypoint == "run_final_export":
            run_final_export()
        else:
            raise ValueError(f"Unsupported entrypoint: {args.entrypoint}")
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(130)
    except Exception as exc:
        print(f"\nERROR: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()