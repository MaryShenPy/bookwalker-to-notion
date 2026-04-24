from __future__ import annotations

import csv
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_HOLDBOOKS_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tagged_market.csv"
INPUT_BWTW_CSV = PROJECT_ROOT / "data" / "processed" / "bwtw_bookcase_enriched.csv"

OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tw_corrected.csv"
UNMATCHED_TW_CSV = PROJECT_ROOT / "data" / "manual" / "tw_title_unmatched.csv"
AMBIGUOUS_TW_CSV = PROJECT_ROOT / "data" / "manual" / "tw_title_ambiguous.csv"

LOG_FILE = PROJECT_ROOT / "logs" / "correct_tw_titles_from_bwtw.log"

ROMAN_NUMERAL_MAP = {
    "Ⅰ": "①",
    "Ⅱ": "②",
    "Ⅲ": "③",
    "Ⅳ": "④",
    "Ⅴ": "⑤",
    "Ⅵ": "⑥",
    "Ⅶ": "⑦",
    "Ⅷ": "⑧",
    "Ⅸ": "⑨",
    "Ⅹ": "⑩",
}

PUNCTUATION_MAP = {
    "（": "(",
    "）": ")",
    "【": "[",
    "】": "]",
    "［": "[",
    "］": "]",
    "｛": "{",
    "｝": "}",
    "〈": "<",
    "〉": ">",
    "《": "<",
    "》": ">",
    "「": '"',
    "」": '"',
    "『": '"',
    "』": '"',
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "：": ":",
    "；": ";",
    "，": ",",
    "、": ",",
    "。": ".",
    "．": ".",
    "！": "!",
    "？": "?",
    "／": "/",
    "＼": "\\",
    "＆": "&",
    "＋": "+",
    "＝": "=",
    "・": "・",
    "·": "・",
    "‧": "・",
    "･": "・",
    "－": "-",
    "—": "-",
    "―": "-",
    "─": "-",
    "ｰ": "-",
    "～": "~",
    "〜": "~",
}

UNMATCHED_FIELDNAMES = [
    "record_id",
    "publisher",
    "purchase_date",
    "title_raw",
]

AMBIGUOUS_FIELDNAMES = [
    "record_id",
    "publisher",
    "purchase_date",
    "title_raw",
    "candidate_titles",
]


def setup_logger() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("correct_tw_titles_from_bwtw")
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


def normalize_purchase_date_holdbooks(text: str) -> str:
    text = normalize_text(text)
    return text.replace("年", "-").replace("月", "-").replace("日", "")


def normalize_purchase_date_bwtw(text: str) -> str:
    text = normalize_text(text)
    return text.replace("年", "-").replace("月", "-").replace("日", "")


def normalize_title_for_match(title: str) -> str:
    title = normalize_text(title)

    for src, dst in ROMAN_NUMERAL_MAP.items():
        title = title.replace(src, dst)

    title = unicodedata.normalize("NFKC", title)
    title = title.replace("\u3000", " ")
    title = re.sub(r"\s+", " ", title)
    title = re.sub(r"\s+\(", "(", title)
    title = re.sub(r"\)\s+", ")", title)
    title = re.sub(r"\s+", "", title)

    return title.strip()


def normalize_title_for_punctuation_match(title: str) -> str:
    title = normalize_title_for_match(title)

    for src, dst in PUNCTUATION_MAP.items():
        title = title.replace(src, dst)

    return title


def extract_volume_token(title: str) -> str:
    title = normalize_title_for_punctuation_match(title)

    patterns = [
        r"\(\s*0*(\d+)\s*\)",
        r"(上|中|下)",
        r"\((全|完)\)",
    ]

    for pattern in patterns:
        match = re.search(pattern, title)
        if match:
            if match.lastindex:
                return normalize_text(match.group(1))
            return normalize_text(match.group(0))

    return ""


def title_to_wildcard_regex(title: str) -> str:
    escaped = re.escape(title)
    escaped = escaped.replace(r"\?", ".")
    return "^" + escaped + "$"


def same_volume(title_a: str, title_b: str) -> bool:
    volume_a = extract_volume_token(title_a)
    volume_b = extract_volume_token(title_b)

    if volume_a and volume_b:
        return volume_a == volume_b

    return True


def make_bwtw_unique_key(row: dict[str, str]) -> str:
    product_id = normalize_text(row.get("product_id"))
    if product_id:
        return f"product_id:{product_id}"

    return "fallback:" + "||".join(
        [
            normalize_text(row.get("title_raw")),
            normalize_text(row.get("publisher_raw")),
            normalize_text(row.get("purchase_date_raw")),
        ]
    )


def normalize_bwtw_row(row: dict[str, str]) -> dict[str, str]:
    clean = {
        "product_id": normalize_text(row.get("product_id")),
        "title_raw": normalize_text(row.get("title_raw")),
        "publisher_raw": normalize_text(row.get("publisher_raw")),
        "purchase_date_raw": normalize_purchase_date_bwtw(row.get("purchase_date_raw", "")),
    }
    clean["_unique_key"] = make_bwtw_unique_key(clean)
    return clean


def build_bwtw_group_index(rows: list[dict[str, str]]) -> dict[tuple[str, str], list[dict[str, str]]]:
    index: dict[tuple[str, str], list[dict[str, str]]] = {}

    for row in rows:
        clean_row = normalize_bwtw_row(row)

        publisher_raw = clean_row["publisher_raw"]
        purchase_date_raw = clean_row["purchase_date_raw"]
        title_raw = clean_row["title_raw"]

        if not publisher_raw or not purchase_date_raw or not title_raw:
            continue

        key = (publisher_raw, purchase_date_raw)
        index.setdefault(key, []).append(clean_row)

    return index


def build_bwtw_publisher_index(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    index: dict[str, list[dict[str, str]]] = {}

    for row in rows:
        clean_row = normalize_bwtw_row(row)
        publisher_raw = clean_row["publisher_raw"]
        title_raw = clean_row["title_raw"]

        if not publisher_raw or not title_raw:
            continue

        index.setdefault(publisher_raw, []).append(clean_row)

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


def filter_unused_candidates(
    candidates: list[dict[str, str]],
    used_bwtw_keys: set[str],
) -> list[dict[str, str]]:
    return [
        row for row in candidates
        if normalize_text(row.get("_unique_key")) not in used_bwtw_keys
    ]


def find_exact_matches(title_raw: str, candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    normalized_target = normalize_title_for_match(title_raw)

    return [
        row
        for row in candidates
        if normalize_title_for_match(row["title_raw"]) == normalized_target
    ]


def find_wildcard_matches(title_raw: str, candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    normalized_target = normalize_title_for_match(title_raw)
    pattern = re.compile(title_to_wildcard_regex(normalized_target))

    matched: list[dict[str, str]] = []

    for row in candidates:
        candidate_title = normalize_title_for_match(row["title_raw"])
        if not pattern.match(candidate_title):
            continue
        if not same_volume(title_raw, row["title_raw"]):
            continue
        matched.append(row)

    return matched


def find_punctuation_exact_matches(title_raw: str, candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    normalized_target = normalize_title_for_punctuation_match(title_raw)

    return [
        row
        for row in candidates
        if normalize_title_for_punctuation_match(row["title_raw"]) == normalized_target
    ]


def find_punctuation_wildcard_matches(title_raw: str, candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    normalized_target = normalize_title_for_punctuation_match(title_raw)
    pattern = re.compile(title_to_wildcard_regex(normalized_target))

    matched: list[dict[str, str]] = []

    for row in candidates:
        candidate_title = normalize_title_for_punctuation_match(row["title_raw"])
        if not pattern.match(candidate_title):
            continue
        if not same_volume(title_raw, row["title_raw"]):
            continue
        matched.append(row)

    return matched


def choose_by_occurrence(candidates: list[dict[str, str]], occurrence: int) -> dict[str, str] | None:
    if len(candidates) <= occurrence:
        return None
    return candidates[occurrence]


def format_candidate_titles(candidates: list[dict[str, str]]) -> str:
    titles = [normalize_text(row.get("title_raw")) for row in candidates]
    titles = [title for title in titles if title]

    seen: set[str] = set()
    unique_titles: list[str] = []

    for title in titles:
        if title in seen:
            continue
        seen.add(title)
        unique_titles.append(title)

    return " | ".join(unique_titles)


def try_match_from_candidates(
    holdbooks_row: dict[str, str],
    candidates: list[dict[str, str]],
    occurrence: int,
) -> tuple[dict[str, str] | None, str | None, str | None]:
    title_raw = normalize_text(holdbooks_row.get("title_raw"))

    exact_matches = find_exact_matches(title_raw, candidates)
    if len(exact_matches) == 1:
        return exact_matches[0], "exact", None
    if len(exact_matches) > 1:
        chosen = choose_by_occurrence(exact_matches, occurrence)
        if chosen is not None:
            return chosen, "occurrence", None
        return None, None, format_candidate_titles(exact_matches)

    wildcard_matches = find_wildcard_matches(title_raw, candidates)
    if len(wildcard_matches) == 1:
        return wildcard_matches[0], "wildcard", None
    if len(wildcard_matches) > 1:
        chosen = choose_by_occurrence(wildcard_matches, occurrence)
        if chosen is not None:
            return chosen, "occurrence", None
        return None, None, format_candidate_titles(wildcard_matches)

    punctuation_exact_matches = find_punctuation_exact_matches(title_raw, candidates)
    if len(punctuation_exact_matches) == 1:
        return punctuation_exact_matches[0], "punctuation_exact", None
    if len(punctuation_exact_matches) > 1:
        chosen = choose_by_occurrence(punctuation_exact_matches, occurrence)
        if chosen is not None:
            return chosen, "occurrence", None
        return None, None, format_candidate_titles(punctuation_exact_matches)

    punctuation_wildcard_matches = find_punctuation_wildcard_matches(title_raw, candidates)
    if len(punctuation_wildcard_matches) == 1:
        return punctuation_wildcard_matches[0], "punctuation_wildcard", None
    if len(punctuation_wildcard_matches) > 1:
        chosen = choose_by_occurrence(punctuation_wildcard_matches, occurrence)
        if chosen is not None:
            return chosen, "occurrence", None
        return None, None, format_candidate_titles(punctuation_wildcard_matches)

    return None, None, None


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    with INPUT_HOLDBOOKS_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        holdbooks_rows = list(csv.DictReader(f))

    with INPUT_BWTW_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        bwtw_rows = list(csv.DictReader(f))

    if not holdbooks_rows:
        raise RuntimeError(f"No rows found in {INPUT_HOLDBOOKS_CSV}")

    fieldnames = list(holdbooks_rows[0].keys())
    if "title_original_holdbooks" not in fieldnames:
        fieldnames.append("title_original_holdbooks")
    if "match_method" not in fieldnames:
        fieldnames.append("match_method")

    bwtw_group_index = build_bwtw_group_index(bwtw_rows)
    bwtw_publisher_index = build_bwtw_publisher_index(bwtw_rows)

    logger.info("Built BWTW strict group index with %s publisher-date groups", len(bwtw_group_index))
    logger.info("Built BWTW publisher index with %s publishers", len(bwtw_publisher_index))

    tw_holdbooks_rows: list[dict[str, str]] = []
    corrected_rows: list[dict[str, str]] = []

    for row in holdbooks_rows:
        if normalize_text(row.get("market_guess")) == "TW":
            tw_holdbooks_rows.append(row)
        else:
            corrected_rows.append(row)

    logger.info("TW rows to correct: %s", len(tw_holdbooks_rows))

    tw_occurrence_index = build_occurrence_index(
        tw_holdbooks_rows,
        ["title_raw", "purchase_date", "publisher_canonical", "market_guess"],
    )

    unmatched_tw_rows: list[dict[str, str]] = []
    ambiguous_tw_rows: list[dict[str, str]] = []

    used_bwtw_keys: set[str] = set()

    tw_matched_exact = 0
    tw_matched_wildcard = 0
    tw_matched_occurrence = 0
    tw_matched_punctuation_exact = 0
    tw_matched_punctuation_wildcard = 0
    tw_matched_publisher_fallback_exact = 0
    tw_matched_publisher_fallback_wildcard = 0
    tw_matched_publisher_fallback_punctuation_exact = 0
    tw_matched_publisher_fallback_punctuation_wildcard = 0

    for row_index, row in enumerate(tw_holdbooks_rows):
        purchase_date = normalize_purchase_date_holdbooks(row.get("purchase_date", ""))
        publisher_canonical = normalize_text(row.get("publisher_canonical")) or normalize_text(row.get("publisher_raw"))
        occurrence = tw_occurrence_index.get(row_index, 0)

        strict_candidates_all = bwtw_group_index.get((publisher_canonical, purchase_date), [])
        strict_candidates = filter_unused_candidates(strict_candidates_all, used_bwtw_keys)

        matched_row, merge_method, ambiguous_titles = try_match_from_candidates(
            holdbooks_row=row,
            candidates=strict_candidates,
            occurrence=occurrence,
        )

        if matched_row is not None:
            used_bwtw_keys.add(normalize_text(matched_row.get("_unique_key")))

            row["title_original_holdbooks"] = normalize_text(row.get("title_raw"))
            row["title_raw"] = normalize_text(matched_row.get("title_raw"))
            row["match_method"] = merge_method or ""

            if merge_method == "exact":
                tw_matched_exact += 1
            elif merge_method == "wildcard":
                tw_matched_wildcard += 1
            elif merge_method == "occurrence":
                tw_matched_occurrence += 1
            elif merge_method == "punctuation_exact":
                tw_matched_punctuation_exact += 1
            elif merge_method == "punctuation_wildcard":
                tw_matched_punctuation_wildcard += 1

            corrected_rows.append(row)
            continue

        if ambiguous_titles is not None:
            ambiguous_tw_rows.append(
                {
                    "record_id": normalize_text(row.get("record_id")),
                    "publisher": publisher_canonical,
                    "purchase_date": normalize_text(row.get("purchase_date")),
                    "title_raw": normalize_text(row.get("title_raw")),
                    "candidate_titles": ambiguous_titles,
                }
            )
            corrected_rows.append(row)
            continue

        publisher_candidates_all = bwtw_publisher_index.get(publisher_canonical, [])
        publisher_candidates = filter_unused_candidates(publisher_candidates_all, used_bwtw_keys)

        matched_row, publisher_merge_method, ambiguous_titles = try_match_from_candidates(
            holdbooks_row=row,
            candidates=publisher_candidates,
            occurrence=occurrence,
        )

        if matched_row is not None:
            used_bwtw_keys.add(normalize_text(matched_row.get("_unique_key")))

            row["title_original_holdbooks"] = normalize_text(row.get("title_raw"))
            row["title_raw"] = normalize_text(matched_row.get("title_raw"))

            if publisher_merge_method == "exact":
                row["match_method"] = "publisher_fallback_exact"
                tw_matched_publisher_fallback_exact += 1
            elif publisher_merge_method == "wildcard":
                row["match_method"] = "publisher_fallback_wildcard"
                tw_matched_publisher_fallback_wildcard += 1
            elif publisher_merge_method == "punctuation_exact":
                row["match_method"] = "publisher_fallback_punctuation_exact"
                tw_matched_publisher_fallback_punctuation_exact += 1
            elif publisher_merge_method == "punctuation_wildcard":
                row["match_method"] = "publisher_fallback_punctuation_wildcard"
                tw_matched_publisher_fallback_punctuation_wildcard += 1
            elif publisher_merge_method == "occurrence":
                row["match_method"] = "occurrence"
                tw_matched_occurrence += 1
            else:
                row["match_method"] = "publisher_fallback_exact"
                tw_matched_publisher_fallback_exact += 1

            corrected_rows.append(row)
            continue

        if ambiguous_titles is not None:
            ambiguous_tw_rows.append(
                {
                    "record_id": normalize_text(row.get("record_id")),
                    "publisher": publisher_canonical,
                    "purchase_date": normalize_text(row.get("purchase_date")),
                    "title_raw": normalize_text(row.get("title_raw")),
                    "candidate_titles": ambiguous_titles,
                }
            )
            corrected_rows.append(row)
            continue

        unmatched_tw_rows.append(
            {
                "record_id": normalize_text(row.get("record_id")),
                "publisher": publisher_canonical,
                "purchase_date": normalize_text(row.get("purchase_date")),
                "title_raw": normalize_text(row.get("title_raw")),
            }
        )
        corrected_rows.append(row)

    save_csv_rows(OUTPUT_CSV, fieldnames, corrected_rows)

    if unmatched_tw_rows:
        save_csv_rows(UNMATCHED_TW_CSV, UNMATCHED_FIELDNAMES, unmatched_tw_rows)
    elif UNMATCHED_TW_CSV.exists():
        UNMATCHED_TW_CSV.unlink()

    if ambiguous_tw_rows:
        save_csv_rows(AMBIGUOUS_TW_CSV, AMBIGUOUS_FIELDNAMES, ambiguous_tw_rows)
    elif AMBIGUOUS_TW_CSV.exists():
        AMBIGUOUS_TW_CSV.unlink()

    logger.info("Corrected output rows: %s", len(corrected_rows))
    logger.info("Used unique BWTW rows: %s", len(used_bwtw_keys))
    logger.info("TW matched by exact: %s", tw_matched_exact)
    logger.info("TW matched by wildcard: %s", tw_matched_wildcard)
    logger.info("TW matched by occurrence: %s", tw_matched_occurrence)
    logger.info("TW matched by punctuation exact: %s", tw_matched_punctuation_exact)
    logger.info("TW matched by punctuation wildcard: %s", tw_matched_punctuation_wildcard)
    logger.info("TW matched by publisher fallback exact: %s", tw_matched_publisher_fallback_exact)
    logger.info("TW matched by publisher fallback wildcard: %s", tw_matched_publisher_fallback_wildcard)
    logger.info(
        "TW matched by publisher fallback punctuation exact: %s",
        tw_matched_publisher_fallback_punctuation_exact,
    )
    logger.info(
        "TW matched by publisher fallback punctuation wildcard: %s",
        tw_matched_publisher_fallback_punctuation_wildcard,
    )
    logger.info("Unmatched record_id count: %s", len(unmatched_tw_rows))
    logger.info("Ambiguous record_id count: %s", len(ambiguous_tw_rows))
    logger.info("Saved corrected holdBooks table to %s", OUTPUT_CSV)
    logger.info("Script finished.")


if __name__ == "__main__":
    main()