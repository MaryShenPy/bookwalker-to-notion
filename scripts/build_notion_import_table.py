from __future__ import annotations

import csv
import logging
import math
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

HOLD_BOOKS_CSV = PROJECT_ROOT / "data" / "processed" / "holdBooks_tw_corrected.csv"
BWTW_CSV = PROJECT_ROOT / "data" / "processed" / "bwtw_bookcase_enriched.csv"
READMOO_CSV = PROJECT_ROOT / "data" / "processed" / "readmoo_enriched.csv"
BWJP_CSV = PROJECT_ROOT / "data" / "processed" / "bwjp_enriched.csv"
HONTO_CSV = PROJECT_ROOT / "data" / "processed" / "honto_enriched.csv"
JP_COVERS_CSV = PROJECT_ROOT / "data" / "processed" / "jp_book_covers_enriched.csv"

OUTPUT_CSV = PROJECT_ROOT / "data" / "final" / "notion_import_books.csv"
LOG_FILE = PROJECT_ROOT / "logs" / "build_notion_import_table.log"

OUTPUT_FIELDNAMES = [
    "Title",
    "Subtitle",
    "Original Title",
    "Contributors",
    "Publisher",
    "Category",
    "Series",
    "Volume",
    "Purchase Date",
    "Publish Date",
    "Length",
    "Price",
    "Tags",
    "ISBN",
    "Cover Image",
    "Market",
]

KANJI_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

DAIJI_DIGITS = {
    "零": 0,
    "壱": 1,
    "壹": 1,
    "弐": 2,
    "貳": 2,
    "参": 3,
    "參": 3,
}

KANJI_NUMBER_CHARS = set(KANJI_DIGITS) | set(DAIJI_DIGITS) | {"十", "百"}

SPECIAL_VOLUME_MAP = {
    "上": "1",
    "中": "2",
    "下": "3",
    "前": "1",
    "後": "2",
    "前編": "1",
    "後編": "2",
    "前篇": "1",
    "後篇": "2",
}

SPECIAL_VOLUME_KEYS = ["前編", "後編", "前篇", "後篇", "上", "中", "下", "前", "後"]

SERIES_NUMBER_HELPERS = [
    "外伝",
    "外傳",
    "完全版",
    "新装版",
    "新裝版",
    "愛蔵版",
    "愛藏版",
    "文庫版",
    "特装版",
    "特裝版",
    "特別版",
    "豪華版",
    "ワイド版",
    "カラー版",
    "彩色版",
    "短編集",
    "短編集版",
    "Alter.",
]

ROMAN_VALUES = {
    "I": 1,
    "V": 5,
    "X": 10,
    "L": 50,
    "C": 100,
}


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("build_notion_import_table")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    sh = logging.StreamHandler()
    fh.setFormatter(formatter)
    sh.setFormatter(formatter)

    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


LOGGER = setup_logger()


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


def safe_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            return str(int(value))
    text = str(value).strip()
    if text.lower() == "nan":
        return ""
    return text


def normalize_text(value: Any) -> str:
    return " ".join(safe_text(value).replace("\r", " ").replace("\n", " ").split())


def clean_original_title(value: Any) -> str:
    return normalize_text(value)


def format_digits(value: Any) -> str:
    text = safe_text(value)
    if not text:
        return ""
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    m = re.search(r"\d+(?:\.\d+)?", text.replace(",", ""))
    return m.group(0) if m else ""


def format_date_holdbooks(text: Any) -> str:
    s = safe_text(text)
    if not s:
        return ""
    m = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if not m:
        return s
    y, mo, d = m.groups()
    return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"


def format_date_dash_or_slash(text: Any) -> str:
    s = safe_text(text)
    if not s:
        return ""
    s = s.replace("/", "-")
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return s
    y, mo, d = m.groups()
    return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"


def clean_bwjp_series(text: Any) -> str:
    s = normalize_text(text)
    if not s:
        return ""
    s = re.sub(r"（[^（）]*）$", "", s).strip()
    s = re.sub(r"\([^()]*\)$", "", s).strip()
    s = re.sub(r"シリーズ$", "", s).strip()
    if s.startswith("「") and s.endswith("」"):
        s = s[1:-1].strip()
    return s


def format_length(market: str, readmoo_word_count: Any, readmoo_page_count: Any, bwjp_page_count: Any) -> str:
    if market == "TW":
        wc = format_digits(readmoo_word_count)
        if wc:
            return f"{wc} words"
        pc = format_digits(readmoo_page_count)
        if pc:
            return f"{pc} pages"
        return ""
    if market == "JP":
        pc = format_digits(bwjp_page_count)
        if pc:
            return f"{pc} pages"
        return ""
    return ""


def format_price(market: str, tw_price: Any, jp_price: Any) -> str:
    if market == "TW":
        price = format_digits(tw_price)
        return price if price else ""
    if market == "JP":
        price = format_digits(jp_price)
        return price if price else ""
    return ""


def format_tags(value: Any) -> str:
    s = safe_text(value)
    if not s:
        return ""
    parts = [p.strip() for p in re.split(r"[;；]", s) if p.strip()]
    return ", ".join(parts)


def build_lookup_by_key(rows: list[dict[str, str]], key_name: str) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        key = safe_text(row.get(key_name))
        if key and key not in result:
            result[key] = row
    return result


def choose_jp_price_mode() -> str:
    print("Select JP price mode:")
    print("1 = tax included")
    print("2 = tax excluded")
    while True:
        answer = input("Enter 1 or 2: ").strip()
        if answer == "1":
            return "included"
        if answer == "2":
            return "excluded"
        print("Please enter 1 or 2.")


def normalize_volume_text(text: Any) -> str:
    s = safe_text(text)
    if not s:
        return ""
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("［", "[").replace("］", "]")
    s = s.replace("〈", "<").replace("〉", ">")
    s = s.replace("《", "<").replace("》", ">")
    s = s.replace("：", ":")
    s = s.replace("．", ".")
    s = s.replace("－", "-").replace("—", "-").replace("–", "-")
    s = s.replace("　", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_compare_text(text: Any) -> str:
    s = normalize_volume_text(text).lower()
    s = re.sub(r"[「」『』【】\[\]{}()（）<>〈〉《》\"'`~!！?？:：,，.。・/／\\|\-—–＿_ ]+", "", s)
    return s


def japanese_number_to_int(text: str) -> int | None:
    s = safe_text(text)
    if not s:
        return None

    if not all(ch in KANJI_NUMBER_CHARS for ch in s):
        return None

    if all(ch in KANJI_DIGITS for ch in s):
        digits = "".join(str(KANJI_DIGITS[ch]) for ch in s)
        if digits:
            n = int(digits)
            return n if 1 <= n <= 200 else None

    if all(ch in DAIJI_DIGITS for ch in s):
        digits = "".join(str(DAIJI_DIGITS[ch]) for ch in s)
        if digits:
            n = int(digits)
            return n if 1 <= n <= 200 else None

    total = 0
    current = 0

    for ch in s:
        if ch in KANJI_DIGITS:
            current = KANJI_DIGITS[ch]
        elif ch in DAIJI_DIGITS:
            current = DAIJI_DIGITS[ch]
        elif ch == "十":
            total += (current or 1) * 10
            current = 0
        elif ch == "百":
            total += (current or 1) * 100
            current = 0

    total += current
    return total if 1 <= total <= 200 else None


def roman_to_int(text: str) -> int | None:
    s = safe_text(text).upper()
    if not s or not re.fullmatch(r"[IVXLC]+", s):
        return None

    total = 0
    i = 0
    while i < len(s):
        cur = ROMAN_VALUES[s[i]]
        if i + 1 < len(s):
            nxt = ROMAN_VALUES[s[i + 1]]
            if cur < nxt:
                total += nxt - cur
                i += 2
                continue
        total += cur
        i += 1

    return total if 1 <= total <= 200 else None


def match_near_series_prefix(title: str, series: str) -> str:
    t = normalize_volume_text(title)
    s = normalize_volume_text(series)
    if not t or not s:
        return ""

    s_cmp = normalize_compare_text(s)
    if not s_cmp:
        return ""

    for i in range(1, len(t) + 1):
        prefix = t[:i]
        if normalize_compare_text(prefix) == s_cmp:
            remainder = t[i:].strip()
            if remainder:
                return remainder

    return ""


def remove_series_background(title: str, series: str) -> str:
    t = normalize_volume_text(title)
    s = normalize_volume_text(series)
    if not t or not s:
        return t

    remainder = match_near_series_prefix(t, s)
    if remainder:
        return remainder

    t_cmp = normalize_compare_text(t)
    s_cmp = normalize_compare_text(s)

    if t_cmp == s_cmp:
        return ""

    return t


def extract_volume_from_series_structure(title: str, series: str) -> str | None:
    t = normalize_volume_text(title)
    s = normalize_volume_text(series)

    if not t or not s:
        return None

    for helper in SERIES_NUMBER_HELPERS:
        if helper not in s:
            continue

        idx = s.find(helper)
        prefix = s[:idx].strip()
        suffix = s[idx:].strip()

        if not prefix or not suffix:
            continue

        prefix_pos = t.find(prefix)
        if prefix_pos < 0:
            continue

        suffix_pos = t.find(suffix, prefix_pos + len(prefix))
        if suffix_pos < 0:
            continue

        middle = t[prefix_pos + len(prefix):suffix_pos].strip()
        if not middle:
            continue

        picked = choose_best_volume_from_text(middle, prefer_start=True)
        if picked is not None:
            return picked

    return None


def is_boundary_char(ch: str) -> bool:
    return ch.isspace() or ch in "()[]<>【】「」『』-:：,，.!！？?／/\\|"


def scan_special_blocks(text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for key in SPECIAL_VOLUME_KEYS:
        for m in re.finditer(re.escape(key), text):
            start, end = m.span()
            left_ok = start == 0 or is_boundary_char(text[start - 1])
            right_ok = end == len(text) or is_boundary_char(text[end]) or text[end:end + 1] == ""
            if left_ok and right_ok:
                blocks.append(
                    {
                        "start": start,
                        "end": end,
                        "raw": key,
                        "value": SPECIAL_VOLUME_MAP[key],
                        "kind": "special",
                    }
                )
    return blocks


def scan_numeric_blocks(text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        if ch.isdigit():
            j = i
            dot_used = False
            while j < n:
                c = text[j]
                if c.isdigit():
                    j += 1
                    continue
                if c == "." and not dot_used and j + 1 < n and text[j + 1].isdigit():
                    dot_used = True
                    j += 1
                    continue
                break

            raw = text[i:j]
            value = raw.lstrip("0")
            if value.startswith("."):
                value = "0" + value
            if value == "":
                value = "0"

            try:
                as_float = float(value)
                if 0 < as_float <= 200:
                    blocks.append(
                        {
                            "start": i,
                            "end": j,
                            "raw": raw,
                            "value": value,
                            "kind": "arabic_decimal" if "." in value else "arabic",
                        }
                    )
            except ValueError:
                pass

            i = j
            continue

        if ch in KANJI_NUMBER_CHARS:
            j = i
            while j < n and text[j] in KANJI_NUMBER_CHARS:
                j += 1
            raw = text[i:j]
            num = japanese_number_to_int(raw)
            if num is not None:
                left_ok = i == 0 or is_boundary_char(text[i - 1]) or text[i - 1] in {"第"}
                right_ok = j == n or is_boundary_char(text[j]) or text[j] in {"巻", "卷", "冊", "册", "集", "部", "編", "篇", "話", "回"}
                if left_ok and right_ok:
                    blocks.append(
                        {
                            "start": i,
                            "end": j,
                            "raw": raw,
                            "value": str(num),
                            "kind": "kanji",
                        }
                    )
            i = j
            continue

        if ch.upper() in ROMAN_VALUES:
            j = i
            while j < n and text[j].upper() in ROMAN_VALUES:
                j += 1
            raw = text[i:j]
            num = roman_to_int(raw)
            if num is not None:
                left_ok = i == 0 or is_boundary_char(text[i - 1])
                right_ok = j == n or is_boundary_char(text[j])
                if left_ok and right_ok:
                    blocks.append(
                        {
                            "start": i,
                            "end": j,
                            "raw": raw,
                            "value": str(num),
                            "kind": "roman",
                        }
                    )
            i = j
            continue

        i += 1

    return blocks


def scan_volume_blocks(text: str) -> list[dict[str, Any]]:
    t = normalize_volume_text(text)
    return scan_special_blocks(t) + scan_numeric_blocks(t)


def score_volume_block(text: str, block: dict[str, Any], prefer_start: bool = False) -> int:
    score = 0
    start = block["start"]
    end = block["end"]
    raw = block["raw"]
    kind = block["kind"]

    if prefer_start:
        score += 80
    else:
        score += 10

    if kind == "special":
        score += 140
    elif kind == "arabic_decimal":
        score += 100
    elif kind == "arabic":
        score += 80
    elif kind == "kanji":
        score += 75
    elif kind == "roman":
        score += 45

    before = text[max(0, start - 16):start]
    after = text[end:min(len(text), end + 16)]

    if start > 0 and text[start - 1] == "(" and end < len(text) and text[end] == ")":
        score += 50
    if start > 0 and text[start - 1] in "<[" and end < len(text) and text[end] in ">]":
        score += 45

    if re.search(r"第\s*$", before):
        score += 80

    if re.search(r"[:：]\s*$", before):
        score += 30

    if re.match(r"^(巻|卷|冊|册|集|部|編|篇|話|回)", after):
        score += 80

    helper_pattern = "|".join(re.escape(h) for h in SERIES_NUMBER_HELPERS)
    if helper_pattern and re.search(rf"(?:{helper_pattern})\s*$", before, flags=re.IGNORECASE):
        score += 45

    if end == len(text):
        score += 20

    if re.match(r"^\s*(?:完|END|end|【|<|\(|\[)", after):
        score += 18

    if re.search(r"(?:年|月|日)$", before) or re.match(r"^(?:年|月|日)", after):
        score -= 60

    if raw in {"0", "零", "〇"}:
        score -= 100

    return score


def choose_best_volume_from_text(text: str, prefer_start: bool = False) -> str | None:
    t = normalize_volume_text(text)
    if not t:
        return None

    blocks = scan_volume_blocks(t)
    if not blocks:
        return None

    scored = []
    for block in blocks:
        scored.append((score_volume_block(t, block, prefer_start=prefer_start), block))

    scored.sort(key=lambda x: (x[0], -x[1]["start"]), reverse=True)
    best_score, best = scored[0]

    if best_score < 40:
        return None

    return best["value"]


def extract_volume(title: Any, series: Any) -> str:
    t = normalize_volume_text(title)
    s = normalize_volume_text(series)

    if not t:
        return "1"

    structured = extract_volume_from_series_structure(t, s)
    if structured is not None:
        return structured

    stripped = remove_series_background(t, s)
    if stripped and stripped != t:
        picked = choose_best_volume_from_text(stripped, prefer_start=True)
        if picked is not None:
            return picked

    explicit_full_patterns = [
        r"第\s*(?:\d{1,3}(?:\.\d+)?|[零〇一二三四五六七八九十百壱壹弐貳参參]+)\s*[巻卷冊册集部編篇話回]",
        r"\bvol(?:ume)?\.?\s*\d{1,3}(?:\.\d+)?\b",
        r"(?:外伝|外傳|完全版|新装版|新裝版|愛蔵版|愛藏版|文庫版|特装版|特裝版|特別版|豪華版|ワイド版|カラー版|彩色版|短編集|短編集版|Alter\.)\s*\d{1,3}(?:\.\d+)?",
        r"\(\d{1,3}(?:\.\d+)?\)",
        r"[:：]\s*\d{1,3}(?:\.\d+)?(?:\D|$)",
        r"(?:^|[\s(<])(上|中|下|前|後|前編|後編|前篇|後篇)(?:[\s)>]|$)",
        r"(?:^|[\s])\d{1,3}(?:\.\d+)?(?:[\s]|$)",
    ]
    if any(re.search(pat, t, flags=re.IGNORECASE) for pat in explicit_full_patterns):
        picked_title = choose_best_volume_from_text(t, prefer_start=False)
        if picked_title is not None:
            return picked_title

    return "1"


def main() -> None:
    LOGGER.info("build_notion_import_table started")
    jp_price_mode = choose_jp_price_mode()

    hold_books = load_csv(HOLD_BOOKS_CSV)
    bwtw_rows = load_csv(BWTW_CSV)
    readmoo_rows = load_csv(READMOO_CSV)
    bwjp_rows = load_csv(BWJP_CSV)
    honto_rows = load_csv(HONTO_CSV)
    jp_cover_rows = load_csv(JP_COVERS_CSV)

    bwtw_by_title = build_lookup_by_key(bwtw_rows, "title_raw")
    readmoo_by_record = build_lookup_by_key(readmoo_rows, "record_id")
    bwjp_by_record = build_lookup_by_key(bwjp_rows, "record_id")
    honto_by_record = build_lookup_by_key(honto_rows, "record_id")
    jp_covers_by_record = build_lookup_by_key(jp_cover_rows, "record_id")

    output_rows: list[dict[str, str]] = []

    tw_count = 0
    jp_count = 0
    other_count = 0

    for base in hold_books:
        record_id = safe_text(base.get("record_id"))
        title_raw = safe_text(base.get("title_raw"))
        market = safe_text(base.get("market_guess"))
        publisher = safe_text(base.get("publisher_canonical"))

        if market == "TW":
            tw = bwtw_by_title.get(title_raw, {})
            rm = readmoo_by_record.get(record_id, {})
            final_title = safe_text(rm.get("readmoo_title")) or title_raw
            final_series = safe_text(tw.get("series_name"))
            output_rows.append(
                {
                    "Title": final_title,
                    "Subtitle": safe_text(rm.get("readmoo_subtitle")),
                    "Original Title": clean_original_title(rm.get("readmoo_original_title")),
                    "Contributors": safe_text(rm.get("readmoo_contributors")),
                    "Publisher": publisher,
                    "Category": safe_text(tw.get("category_raw")),
                    "Series": final_series,
                    "Volume": extract_volume(final_title, final_series),
                    "Purchase Date": format_date_dash_or_slash(tw.get("purchase_date_raw")),
                    "Publish Date": format_date_dash_or_slash(tw.get("publish_date_raw")),
                    "Length": format_length("TW", rm.get("readmoo_word_count"), rm.get("readmoo_page_count"), ""),
                    "Price": format_price("TW", tw.get("price"), ""),
                    "Tags": format_tags(tw.get("tags_raw")),
                    "ISBN": format_digits(rm.get("readmoo_isbn")),
                    "Cover Image": safe_text(tw.get("cover_url")),
                    "Market": market,
                }
            )
            tw_count += 1
        elif market == "JP":
            jp = bwjp_by_record.get(record_id, {})
            honto = honto_by_record.get(record_id, {})
            cover = jp_covers_by_record.get(record_id, {})
            jp_price = jp.get("bwjp_price_tax_included") if jp_price_mode == "included" else jp.get("bwjp_price_tax_excluded")
            final_title = title_raw
            final_series = clean_bwjp_series(jp.get("bwjp_series"))
            output_rows.append(
                {
                    "Title": final_title,
                    "Subtitle": "",
                    "Original Title": title_raw,
                    "Contributors": safe_text(jp.get("bwjp_authors")),
                    "Publisher": publisher,
                    "Category": safe_text(jp.get("bwjp_category")),
                    "Series": final_series,
                    "Volume": extract_volume(final_title, final_series),
                    "Purchase Date": format_date_holdbooks(base.get("purchase_date")),
                    "Publish Date": format_date_dash_or_slash(jp.get("bwjp_release_date")),
                    "Length": format_length("JP", "", "", jp.get("bwjp_page_count")),
                    "Price": format_price("JP", "", jp_price),
                    "Tags": format_tags(jp.get("bwjp_tags")),
                    "ISBN": format_digits(honto.get("honto_isbn")),
                    "Cover Image": safe_text(cover.get("cover_url")),
                    "Market": market,
                }
            )
            jp_count += 1
        else:
            output_rows.append(
                {
                    "Title": title_raw,
                    "Subtitle": "",
                    "Original Title": "",
                    "Contributors": "",
                    "Publisher": publisher,
                    "Category": "",
                    "Series": "",
                    "Volume": "1",
                    "Purchase Date": format_date_holdbooks(base.get("purchase_date")),
                    "Publish Date": "",
                    "Length": "",
                    "Price": "",
                    "Tags": "",
                    "ISBN": "",
                    "Cover Image": "",
                    "Market": market,
                }
            )
            other_count += 1

    save_csv(OUTPUT_CSV, output_rows, OUTPUT_FIELDNAMES)

    LOGGER.info("Rows exported: %s", len(output_rows))
    LOGGER.info("TW rows: %s", tw_count)
    LOGGER.info("JP rows: %s", jp_count)
    LOGGER.info("Other rows: %s", other_count)
    LOGGER.info("JP price mode: %s", "tax included" if jp_price_mode == "included" else "tax excluded")
    LOGGER.info("Output written to %s", OUTPUT_CSV)
    LOGGER.info("build_notion_import_table finished")

    print(f"Rows exported: {len(output_rows)}")
    print(f"Output: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()