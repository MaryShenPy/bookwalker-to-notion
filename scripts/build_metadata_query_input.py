from __future__ import annotations

import csv
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_MAIN_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tw_corrected.csv"
INPUT_BWTW_CSV = PROJECT_ROOT / "data" / "processed" / "bwtw_bookcase_enriched.csv"

OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "metadata_query_input.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "build_metadata_query_input.log"

OUTPUT_FIELDNAMES = [
    "record_id",
    "title_raw",
    "title_normalized",
    "publisher_canonical",
    "market_guess",
    "category_raw",
    "category_main",
    "query_title_raw",
    "query_title_normalized",
    "query_title_publisher",
    "normalization_notes",
]

VERSION_KEYWORDS = [
    "30週年紀念",
    "30周年紀念",
    "愛藏版",
    "爱藏版",
    "愛蔵版",
    "新裝版",
    "新装版",
    "完全版",
    "特別珍藏版",
    "特裝版",
    "特装版",
    "限定版",
    "豪華版",
    "豪华版",
    "文庫版",
    "文库版",
    "漫畫版",
    "漫画版",
    "動畫版",
    "动画版",
    "アニメカバー版",
    "カバー版",
    "世界導覽",
    "世界导览",
    "官方FANBOOK",
    "超百科全書",
    "超百科全书",
]

BRACKET_KEEP_KEYWORDS = [
    "版",
    "篇",
    "紀念",
    "纪念",
    "週年",
    "周年",
    "外傳",
    "外传",
]

PROMOTIONAL_BRACKET_PATTERNS = [
    r"電子書店共通特典",
    r"电子书店共通特典",
    r"電子限定",
    r"电子限定",
    r"限定書き下ろし",
    r"書き下ろし",
    r"書下ろし",
    r"描き下ろし",
    r"描きおろし",
    r"特典",
    r"イラスト付",
    r"イラスト付き",
    r"カラーイラスト付",
    r"カラーイラスト付き",
    r"SS付",
    r"ＳＳ付",
    r"ペーパー",
    r"期間限定無料",
    r"限定無料",
    r"試し読み",
    r"试读",
]

REMOVE_EDGE_TOKENS = {"完", "全", "限", "END", "end"}
BRACKET_PATTERN = re.compile(r"[\(\[（［【](.*?)[\)\]）］】]")
FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("build_metadata_query_input")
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


def compress_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def dedupe_notes(notes: list[str]) -> str:
    seen: set[str] = set()
    ordered: list[str] = []

    for note in notes:
        if note in seen:
            continue
        seen.add(note)
        ordered.append(note)

    return " | ".join(ordered) if ordered else "unchanged"


def normalize_unicode_width(text: str) -> str:
    text = normalize_text(text)
    text = text.replace("\u3000", " ")
    text = text.translate(FULLWIDTH_DIGITS)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("：", ":")
    return compress_spaces(text)


def should_keep_bracket_content(content: str) -> bool:
    return any(keyword in content for keyword in BRACKET_KEEP_KEYWORDS)


def is_promotional_bracket(content: str) -> bool:
    if should_keep_bracket_content(content):
        return False

    for pattern in PROMOTIONAL_BRACKET_PATTERNS:
        if re.search(pattern, content, flags=re.IGNORECASE):
            return True

    return False


def unwrap_bracket_content(text: str, notes: list[str]) -> str:
    def replacer(match: re.Match[str]) -> str:
        content = normalize_unicode_width(match.group(1))

        if not content:
            notes.append("empty_bracket_removed")
            return " "

        if content in REMOVE_EDGE_TOKENS:
            notes.append("edge_marker_bracket_removed")
            return " "

        if is_promotional_bracket(content):
            notes.append("promo_bracket_removed")
            return " "

        if re.fullmatch(r"\d+", content):
            notes.append("bracketed_volume")
        else:
            notes.append("bracket_content_unwrapped")

        return f" {content} "

    return BRACKET_PATTERN.sub(replacer, text)


def normalize_colon_volume(text: str, notes: list[str]) -> str:
    updated = re.sub(r"\s*:\s*(\d+)(?=$|\s)", r" \1", text)
    if updated != text:
        notes.append("colon_volume_normalized")
    return updated


def normalize_dai_volume(text: str, notes: list[str]) -> str:
    updated = re.sub(r"第\s*(\d+)\s*(巻|卷)?\b", r" \1", text)
    if updated != text:
        notes.append("dai_volume_normalized")
    return updated


def remove_simple_volume_suffix(text: str, notes: list[str]) -> str:
    updated = re.sub(r"\b(\d+)\s*(巻|卷)\b", r"\1", text)
    if updated != text:
        notes.append("volume_suffix_removed")
    return updated


def separate_version_keywords(text: str, notes: list[str]) -> str:
    updated = text

    for keyword in VERSION_KEYWORDS:
        replaced = re.sub(rf"(?<!\s){re.escape(keyword)}", f" {keyword}", updated)
        if replaced != updated:
            updated = replaced
            notes.append(f"version:{keyword}")

    return updated


def separate_adjacent_digits(text: str, notes: list[str]) -> str:
    updated = re.sub(
        r"(?<=[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff々ヶヵーA-Za-z])(?=\d)",
        " ",
        text,
    )
    if updated != text:
        notes.append("digit_spacing")
    return updated


def strip_edge_tokens(text: str, notes: list[str]) -> str:
    tokens = [token for token in text.split(" ") if token]
    changed = False

    while tokens and tokens[0] in REMOVE_EDGE_TOKENS:
        notes.append(f"leading:{tokens[0]}")
        tokens.pop(0)
        changed = True

    while tokens and tokens[-1] in REMOVE_EDGE_TOKENS:
        notes.append(f"trailing:{tokens[-1]}")
        tokens.pop()
        changed = True

    if not changed:
        return text

    return " ".join(tokens)


def normalize_title_for_query(title: str) -> tuple[str, str]:
    notes: list[str] = []

    text = normalize_text(title)
    normalized = normalize_unicode_width(text)
    if normalized != text:
        notes.append("unicode_nfkc")
    text = normalized

    text = unwrap_bracket_content(text, notes)
    text = normalize_colon_volume(text, notes)
    text = normalize_dai_volume(text, notes)
    text = remove_simple_volume_suffix(text, notes)
    text = separate_version_keywords(text, notes)
    text = separate_adjacent_digits(text, notes)
    text = compress_spaces(text)
    text = strip_edge_tokens(text, notes)
    text = compress_spaces(text)

    if not text:
        notes.append("empty_after_normalization")

    return text, dedupe_notes(notes)


def extract_category_main(category_raw: str) -> str:
    category_raw = normalize_text(category_raw)
    if not category_raw:
        return ""

    if " > " in category_raw:
        return normalize_text(category_raw.split(" > ", 1)[0])

    return category_raw


def normalize_bwtw_match_title(title: str) -> str:
    return normalize_text(title)


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def build_bwtw_group_index(rows: list[dict[str, str]]) -> dict[tuple[str, str], list[dict[str, str]]]:
    index: dict[tuple[str, str], list[dict[str, str]]] = {}

    for row in rows:
        title_raw = normalize_bwtw_match_title(row.get("title_raw"))
        publisher_raw = normalize_text(row.get("publisher_raw"))
        category_raw = normalize_text(row.get("category_raw"))

        if not title_raw or not publisher_raw:
            continue

        key = (publisher_raw, title_raw)
        index.setdefault(key, []).append(
            {
                "title_raw": title_raw,
                "publisher_raw": publisher_raw,
                "category_raw": category_raw,
            }
        )

    return index


def build_occurrence_index(rows: list[dict[str, str]], key_fields: list[str]) -> dict[int, int]:
    counters: dict[tuple[str, ...], int] = {}
    occurrence_index: dict[int, int] = {}

    for row_index, row in enumerate(rows):
        key = tuple(normalize_text(row.get(field)) for field in key_fields)
        count = counters.get(key, 0)
        occurrence_index[row_index] = count
        counters[key] = count + 1

    return occurrence_index


def resolve_category_raw_for_tw_rows(
    main_rows: list[dict[str, str]],
    bwtw_group_index: dict[tuple[str, str], list[dict[str, str]]],
) -> dict[str, str]:
    resolved_category_by_record_id: dict[str, str] = {}

    tw_rows: list[dict[str, str]] = [
        row for row in main_rows
        if normalize_text(row.get("market_guess")) == "TW"
    ]

    tw_occurrence_index = build_occurrence_index(
        tw_rows,
        ["title_raw", "publisher_canonical", "market_guess"],
    )

    for row_index, row in enumerate(tw_rows):
        record_id = normalize_text(row.get("record_id"))
        title_raw = normalize_bwtw_match_title(row.get("title_raw"))

        publisher_candidates = [
            normalize_text(row.get("publisher_canonical")),
            normalize_text(row.get("publisher_raw")),
        ]

        occurrence = tw_occurrence_index.get(row_index, 0)
        resolved_category = ""

        for publisher in publisher_candidates:
            if not publisher:
                continue

            key = (publisher, title_raw)
            candidates = bwtw_group_index.get(key, [])

            if len(candidates) == 1:
                resolved_category = normalize_text(candidates[0].get("category_raw"))
                break

            if len(candidates) > 1 and occurrence < len(candidates):
                resolved_category = normalize_text(candidates[occurrence].get("category_raw"))
                break

        resolved_category_by_record_id[record_id] = resolved_category

    return resolved_category_by_record_id


def build_output_row(
    row: dict[str, str],
    resolved_category_by_record_id: dict[str, str],
) -> dict[str, str]:
    record_id = normalize_text(row.get("record_id"))
    title_raw = normalize_text(row.get("title_raw"))
    publisher_canonical = normalize_text(row.get("publisher_canonical"))
    market_guess = normalize_text(row.get("market_guess"))

    current_category_raw = normalize_text(row.get("category_raw"))
    resolved_category_raw = normalize_text(resolved_category_by_record_id.get(record_id))

    category_raw = resolved_category_raw if resolved_category_raw else current_category_raw
    category_main = extract_category_main(category_raw)

    title_normalized, normalization_notes = normalize_title_for_query(title_raw)

    query_title_raw = title_raw
    query_title_normalized = title_normalized
    query_title_publisher = (
        compress_spaces(f"{title_normalized} {publisher_canonical}")
        if publisher_canonical
        else title_normalized
    )

    return {
        "record_id": record_id,
        "title_raw": title_raw,
        "title_normalized": title_normalized,
        "publisher_canonical": publisher_canonical,
        "market_guess": market_guess,
        "category_raw": category_raw,
        "category_main": category_main,
        "query_title_raw": query_title_raw,
        "query_title_normalized": query_title_normalized,
        "query_title_publisher": query_title_publisher,
        "normalization_notes": normalization_notes,
    }


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    if not INPUT_MAIN_CSV.exists():
        raise FileNotFoundError(f"Main input CSV not found: {INPUT_MAIN_CSV}")

    if not INPUT_BWTW_CSV.exists():
        raise FileNotFoundError(f"BWTW input CSV not found: {INPUT_BWTW_CSV}")

    main_rows = load_csv_rows(INPUT_MAIN_CSV)
    bwtw_rows = load_csv_rows(INPUT_BWTW_CSV)

    bwtw_group_index = build_bwtw_group_index(bwtw_rows)
    resolved_category_by_record_id = resolve_category_raw_for_tw_rows(main_rows, bwtw_group_index)

    output_rows: list[dict[str, str]] = []

    rows_changed = 0
    rows_with_publisher_query = 0
    rows_with_category_main = 0
    tw_rows_with_category = 0

    for row in main_rows:
        output_row = build_output_row(row, resolved_category_by_record_id)
        output_rows.append(output_row)

        if output_row["title_raw"] != output_row["title_normalized"]:
            rows_changed += 1
        if output_row["publisher_canonical"]:
            rows_with_publisher_query += 1
        if output_row["category_main"]:
            rows_with_category_main += 1
        if output_row["market_guess"] == "TW" and output_row["category_raw"]:
            tw_rows_with_category += 1

    save_csv_rows(OUTPUT_CSV, output_rows)

    logger.info("Main input rows: %s", len(main_rows))
    logger.info("BWTW input rows: %s", len(bwtw_rows))
    logger.info("BWTW title-publisher groups: %s", len(bwtw_group_index))
    logger.info("Output rows: %s", len(output_rows))
    logger.info("Rows changed by normalization: %s", rows_changed)
    logger.info("Rows with publisher query: %s", rows_with_publisher_query)
    logger.info("Rows with category_main: %s", rows_with_category_main)
    logger.info("TW rows with category available: %s", tw_rows_with_category)
    logger.info("Saved metadata query input to %s", OUTPUT_CSV)
    logger.info("Script finished.")


if __name__ == "__main__":
    main()