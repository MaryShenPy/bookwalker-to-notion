
from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_CSV = PROJECT_ROOT / "data" / "processed" / "metadata_query_input.csv"
BWJP_CSV = PROJECT_ROOT / "data" / "processed" / "bwjp_enriched.csv"

OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "jp_book_covers_enriched.csv"
OUTPUT_MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "jp_book_covers_missing.csv"
PROGRESS_JSON = PROJECT_ROOT / "data" / "session" / "jp_book_covers_progress.json"
LOG_FILE = PROJECT_ROOT / "logs" / "fetch_jp_book_covers.log"

APPLE_SEARCH_ENDPOINT = "https://itunes.apple.com/search"

REQUEST_TIMEOUT_SECONDS = 30
REQUEST_SLEEP_MIN_SECONDS = 2.0
REQUEST_SLEEP_MAX_SECONDS = 3.2
HTTP_429_RETRY_DELAYS = [30, 60, 120]
RETRY_DELAYS = [8, 15, 30]

APPLE_STOREFRONT = "jp"
APPLE_MEDIA = "ebook"
APPLE_ENTITY = "ebook"
APPLE_RESULT_LIMIT = 50

PROGRESS_LOG_INTERVAL = 50

APPLE_AUTO_MATCH_STRONG_THRESHOLD = 90
APPLE_AUTO_MATCH_OK_THRESHOLD = 70
APPLE_EARLY_STOP_SCORE = 150

OUTPUT_FIELDNAMES = [
    "record_id",
    "cover_source",
    "cover_search_term",
    "cover_match_status",
    "cover_detail_url",
    "cover_product_id",
    "cover_title",
    "cover_url",
]

MISSING_FIELDNAMES = [
    "record_id",
    "query_title_raw",
    "publisher_canonical",
    "cover_search_term",
    "missing_reason",
    "candidate_title",
    "candidate_detail_url",
    "candidate_product_id",
    "candidate_cover_url",
    "candidate_best_score",
]

COMIC_CATEGORIES = {"マンガ"}
NOVEL_CATEGORIES = {"ライトノベル", "文芸・小説", "新文芸"}
ARTBOOK_CATEGORIES = {"画集"}

COMIC_HINTS = {"コミック", "コミックス", "漫画", "マンガ", "KC", "角川コミックス", "少年マガジン", "アフタヌーン", "ヤング", "Gファンタジー"}
NOVEL_HINTS = {"文庫", "ノベル", "小説", "新文芸", "ライトノベル", "電撃文庫", "角川文庫", "講談社ラノベ文庫", "富士見", "スニーカー文庫"}

LOGGER = logging.getLogger("fetch_books_covers")


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("fetch_books_covers")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    sh = logging.StreamHandler()
    fh.setFormatter(formatter)
    sh.setFormatter(formatter)

    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        }
    )
    retry = Retry(total=0, connect=0, read=0, redirect=0, status=0)
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def random_sleep() -> None:
    time.sleep(random.uniform(REQUEST_SLEEP_MIN_SECONDS, REQUEST_SLEEP_MAX_SECONDS))


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_parent_dir(path)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def save_missing_or_delete(rows: list[dict[str, Any]]) -> None:
    if rows:
        save_csv_rows(OUTPUT_MISSING_CSV, MISSING_FIELDNAMES, rows)
    elif OUTPUT_MISSING_CSV.exists():
        OUTPUT_MISSING_CSV.unlink()


def load_progress() -> dict[str, Any]:
    if not PROGRESS_JSON.exists():
        return {}
    with PROGRESS_JSON.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_progress(data: dict[str, Any]) -> None:
    ensure_parent_dir(PROGRESS_JSON)
    with PROGRESS_JSON.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def append_or_replace_by_record_id(existing_rows: list[dict[str, Any]], new_row: dict[str, Any]) -> list[dict[str, Any]]:
    record_id = normalize_text(new_row.get("record_id"))
    replaced = False
    output: list[dict[str, Any]] = []

    for row in existing_rows:
        if normalize_text(row.get("record_id")) == record_id:
            output.append(new_row)
            replaced = True
        else:
            output.append(row)

    if not replaced:
        output.append(new_row)

    return output


def remove_by_record_id(rows: list[dict[str, Any]], record_id: str) -> list[dict[str, Any]]:
    return [row for row in rows if normalize_text(row.get("record_id")) != record_id]


def should_skip_before_start(record_id: str, next_start_record_id: str) -> bool:
    if not record_id or not next_start_record_id:
        return False
    if record_id.isdigit() and next_start_record_id.isdigit():
        return int(record_id) < int(next_start_record_id)
    return record_id < next_start_record_id


def fetch_json_with_retry(session: requests.Session, url: str) -> Any:
    last_error = ""
    retry_index = 0

    while True:
        try:
            response = session.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
            if response.status_code == 429:
                delay = HTTP_429_RETRY_DELAYS[min(retry_index, len(HTTP_429_RETRY_DELAYS) - 1)]
                retry_index += 1
                LOGGER.info("HTTP 429 received. Sleeping %ss before retry.", delay)
                time.sleep(delay)
                continue

            if 500 <= response.status_code < 600:
                last_error = f"HTTP {response.status_code}: {response.reason}"
                if retry_index >= len(RETRY_DELAYS):
                    break
                delay = RETRY_DELAYS[retry_index]
                retry_index += 1
                LOGGER.info("Server error on attempt %s: %s. Retrying after %ss", retry_index, last_error, delay)
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response.json()

        except requests.HTTPError as exc:
            last_error = str(exc)
            if retry_index >= len(RETRY_DELAYS):
                break
            delay = RETRY_DELAYS[retry_index]
            retry_index += 1
            LOGGER.info("HTTP error on attempt %s: %s. Retrying after %ss", retry_index, exc, delay)
            time.sleep(delay)

        except (requests.RequestException, json.JSONDecodeError) as exc:
            last_error = str(exc)
            if retry_index >= len(RETRY_DELAYS):
                break
            delay = RETRY_DELAYS[retry_index]
            retry_index += 1
            LOGGER.info("Fetch failed on attempt %s: %s. Retrying after %ss", retry_index, last_error, delay)
            time.sleep(delay)

    raise RuntimeError(last_error or "Unknown books API error")


def normalize_compare_text(text: str) -> str:
    s = normalize_text(text)
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", " ")
    s = s.replace("［", "[").replace("］", "]")
    s = s.replace("【", "[").replace("】", "]")
    s = s.replace("〈", "<").replace("〉", ">")
    s = s.replace("《", "<").replace("》", ">")
    s = s.replace("〜", "～")
    s = s.replace("－", "-").replace("–", "-").replace("—", "-").replace("―", "-")
    s = s.replace("：", ":").replace("，", ",").replace("！", "!").replace("？", "?")
    s = re.sub(r"\s+", " ", s).strip()
    return s.lower()


def normalize_match_text(text: str) -> str:
    s = normalize_compare_text(text)
    s = re.sub(r"[·・‧•．\-\–\—_:：,，.。!！?？/／\\|()\[\]{}「」『』【】〈〉《》\"'`~]+", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def build_search_friendly_title(text: str) -> str:
    s = normalize_compare_text(text)
    if not s:
        return ""
    s = re.sub(r"(電子限定|限定特典|特典付き|カラーイラスト収録|無料お試し版|試し読み増量版)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[【】\[\]]", " ", s)
    s = re.sub(r"([^\d\s])(\d{1,3})(?!\d)", r"\1 \2", s)
    s = re.sub(r"(第\s*\d{1,3}\s*[巻卷冊集部話回])", r" \1 ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def title_similarity(a: str, b: str) -> float:
    a_n = normalize_match_text(a)
    b_n = normalize_match_text(b)
    if not a_n or not b_n:
        return 0.0
    return SequenceMatcher(None, a_n, b_n).ratio()


def extract_volume_number(text: str) -> str:
    s = normalize_compare_text(text)
    patterns = [
        r"第\s*0*(\d{1,3})\s*[巻卷冊集部話回]",
        r"[\(（\[]\s*0*(\d{1,3})\s*[\)）\]]",
        r"\bvol\.?\s*0*(\d{1,3})\b",
        r"\bvolume\s*0*(\d{1,3})\b",
        r"\b0*(\d{1,3})\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, s, flags=re.IGNORECASE)
        if m:
            return str(int(m.group(1)))
    return ""


def title_core_for_match(text: str) -> str:
    s = normalize_match_text(text)
    s = re.sub(r"(第\d{1,3}[巻卷冊集部話回])$", "", s)
    s = re.sub(r"[\(（\[]\d{1,3}[\)）\]]$", "", s)
    s = re.sub(r"\b0*\d{1,3}\b$", "", s)
    return s.strip()


def strip_common_suffix(text: str) -> str:
    s = normalize_compare_text(text)
    if not s:
        return ""
    while True:
        new_s = re.sub(r"\s*[\[\(（].*?[\]）\)]\s*$", "", s)
        if new_s == s:
            break
        s = new_s.strip()
    return s.strip()


def has_meaningful_suffix(base_text: str, candidate_text: str) -> bool:
    base = normalize_match_text(base_text)
    cand = normalize_match_text(candidate_text)
    if not base or not cand:
        return False
    if not cand.startswith(base):
        return False
    suffix = cand[len(base):]
    if not suffix:
        return False
    if re.fullmatch(r"\d{1,3}", suffix):
        return True
    if any(token in suffix for token in [
        normalize_match_text("コミック"),
        normalize_match_text("漫画"),
        normalize_match_text("文庫"),
        normalize_match_text("小説"),
        normalize_match_text("ノベル"),
        normalize_match_text("完全版"),
        normalize_match_text("愛蔵版"),
        normalize_match_text("特装版"),
        normalize_match_text("新装版"),
    ]):
        return True
    return len(suffix) >= 4


def classify_bwjp_category(cat: str) -> str:
    cat = normalize_text(cat)
    if cat in COMIC_CATEGORIES:
        return "comic"
    if cat in NOVEL_CATEGORIES:
        return "novel"
    if cat in ARTBOOK_CATEGORIES:
        return "artbook"
    return "unknown"


def clean_bwjp_series(series: str) -> str:
    s = normalize_text(series)
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"（[^（）]*）$", "", s).strip()
    s = re.sub(r"\([^()]*\)$", "", s).strip()
    s = s.strip("「」『』【】[]")
    return s.strip()


def contains_any_hint(text: str, hints: set[str]) -> bool:
    text_n = normalize_compare_text(text)
    return any(normalize_compare_text(h) in text_n for h in hints if h)


def build_bwjp_meta_map() -> dict[str, dict[str, str]]:
    mapping: dict[str, dict[str, str]] = {}
    for row in load_csv_rows(BWJP_CSV):
        record_id = normalize_text(row.get("record_id"))
        if not record_id:
            continue
        mapping[record_id] = {
            "bwjp_category": normalize_text(row.get("bwjp_category")),
            "bwjp_series_clean": clean_bwjp_series(row.get("bwjp_series")),
            "bwjp_title": normalize_text(row.get("bwjp_title")),
        }
    return mapping


def build_apple_search_url(term: str) -> str:
    params = {
        "country": APPLE_STOREFRONT,
        "media": APPLE_MEDIA,
        "entity": APPLE_ENTITY,
        "limit": str(APPLE_RESULT_LIMIT),
        "term": term,
    }
    return f"{APPLE_SEARCH_ENDPOINT}?{requests.compat.urlencode(params)}"


def search_apple_candidates(session: requests.Session, term: str) -> list[dict[str, Any]]:
    url = build_apple_search_url(term)
    data = fetch_json_with_retry(session, url)
    if not isinstance(data, dict):
        return []
    results = data.get("results")
    if not isinstance(results, list):
        return []
    return [item for item in results if isinstance(item, dict)]


def score_apple_candidate(
    query_title: str,
    query_title_search: str,
    query_publisher: str,
    candidate: dict[str, Any],
    bwjp_meta: dict[str, str],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    candidate_title = normalize_text(candidate.get("trackName"))
    candidate_artist = normalize_text(candidate.get("artistName"))
    candidate_desc = normalize_text(candidate.get("description"))
    candidate_blob = " ".join(x for x in [candidate_title, candidate_artist, candidate_desc] if x)

    sims = {
        "raw_similarity": title_similarity(query_title, candidate_title),
        "search_similarity": title_similarity(query_title_search, candidate_title),
        "raw_core_similarity": title_similarity(title_core_for_match(query_title), title_core_for_match(candidate_title)),
        "search_core_similarity": title_similarity(title_core_for_match(query_title_search), title_core_for_match(candidate_title)),
    }
    best_name = max(sims, key=sims.get)
    best_sim = sims[best_name]

    if best_sim >= 0.985:
        score += 120
        reasons.append(f"{best_name}_ge_0_985")
    elif best_sim >= 0.95:
        score += 100
        reasons.append(f"{best_name}_ge_0_95")
    elif best_sim >= 0.90:
        score += 78
        reasons.append(f"{best_name}_ge_0_90")
    elif best_sim >= 0.82:
        score += 55
        reasons.append(f"{best_name}_ge_0_82")
    elif best_sim >= 0.72:
        score += 30
        reasons.append(f"{best_name}_ge_0_72")
    else:
        score -= 35
        reasons.append("low_title_similarity")

    q_raw = normalize_match_text(query_title)
    q_search = normalize_match_text(query_title_search)
    c_raw = normalize_match_text(candidate_title)

    if q_raw and c_raw and q_raw == c_raw:
        score += 75
        reasons.append("exact_raw_title")
    if q_search and c_raw and q_search == c_raw:
        score += 65
        reasons.append("exact_search_title")

    q_core_raw = title_core_for_match(query_title)
    q_core_search = title_core_for_match(query_title_search)
    c_core = title_core_for_match(candidate_title)

    if q_core_raw and c_core and q_core_raw == c_core:
        score += 45
        reasons.append("exact_raw_core")
    if q_core_search and c_core and q_core_search == c_core:
        score += 35
        reasons.append("exact_search_core")

    # BWJP-style allowed suffix handling
    stripped_query = strip_common_suffix(query_title)
    stripped_candidate = strip_common_suffix(candidate_title)
    if stripped_query and stripped_candidate and normalize_match_text(stripped_query) == normalize_match_text(stripped_candidate):
        score += 22
        reasons.append("same_after_suffix_strip")
    if q_core_raw and c_raw.startswith(q_core_raw) and not has_meaningful_suffix(query_title, candidate_title):
        score += 18
        reasons.append("allowed_suffix")
    if q_core_raw and has_meaningful_suffix(query_title, candidate_title):
        score -= 18
        reasons.append("meaningful_suffix_penalty")

    query_volume = extract_volume_number(query_title)
    candidate_volume = extract_volume_number(candidate_title)
    bwjp_category = classify_bwjp_category(bwjp_meta.get("bwjp_category", ""))
    if query_volume and candidate_volume:
        if query_volume == candidate_volume:
            score += 35
            reasons.append("volume_match")
        else:
            score -= 280
            reasons.append(f"volume_mismatch_{query_volume}_vs_{candidate_volume}")
    elif query_volume and not candidate_volume and bwjp_category == "comic":
        score -= 38
        reasons.append("comic_missing_volume")
    elif query_volume and not candidate_volume and bwjp_category == "novel":
        score -= 8
        reasons.append("novel_missing_volume")

    # publisher support
    if query_publisher:
        p_norm = normalize_match_text(query_publisher)
        if p_norm and p_norm in normalize_match_text(candidate_artist):
            score += 12
            reasons.append("publisher_in_artist")
        if p_norm and p_norm in normalize_match_text(candidate_desc):
            score += 10
            reasons.append("publisher_in_description")

    # category / medium support from BWJP
    if bwjp_category == "comic":
        if contains_any_hint(query_title, COMIC_HINTS):
            if contains_any_hint(candidate_blob, COMIC_HINTS):
                score += 18
                reasons.append("comic_hint_match")
            elif contains_any_hint(candidate_blob, NOVEL_HINTS):
                score -= 55
                reasons.append("comic_vs_novel_conflict")
    elif bwjp_category == "novel":
        if contains_any_hint(query_title, NOVEL_HINTS):
            if contains_any_hint(candidate_blob, NOVEL_HINTS):
                score += 12
                reasons.append("novel_hint_match")
            elif contains_any_hint(candidate_blob, COMIC_HINTS):
                score -= 45
                reasons.append("novel_vs_comic_conflict")

    # series support
    series_clean = bwjp_meta.get("bwjp_series_clean", "")
    if series_clean:
        series_core = title_core_for_match(series_clean)
        if series_core and series_core in c_raw:
            score += 14
            reasons.append("series_core_in_candidate")

    if normalize_text(candidate.get("artworkUrl100")):
        score += 15
        reasons.append("artwork_present")

    return score, reasons


def is_apple_auto_match(best_score: int, reasons: list[str]) -> bool:
    joined = "|".join(reasons)
    if "volume_mismatch" in joined:
        return False
    if "comic_vs_novel_conflict" in joined or "novel_vs_comic_conflict" in joined:
        return False
    if best_score >= APPLE_AUTO_MATCH_STRONG_THRESHOLD:
        return True
    if (
        ("exact_raw_title" in reasons or "exact_search_title" in reasons or "same_after_suffix_strip" in reasons)
        and "volume_mismatch" not in joined
        and best_score >= APPLE_AUTO_MATCH_OK_THRESHOLD
    ):
        return True
    return False


def build_apple_artwork_url_max(candidate: dict[str, Any]) -> str:
    artwork100 = normalize_text(candidate.get("artworkUrl100"))
    if not artwork100:
        return ""
    if "100x100bb" in artwork100:
        return artwork100.replace("100x100bb", "10000x10000bb")
    if "100x100" in artwork100:
        return artwork100.replace("100x100", "10000x10000")
    return artwork100


def choose_best_apple_candidate(
    session: requests.Session,
    row: dict[str, str],
    bwjp_meta: dict[str, str],
) -> tuple[dict[str, Any] | None, str, str, int, list[str]]:
    query_title_raw = normalize_text(row.get("query_title_raw"))
    query_title_normalized = normalize_text(row.get("query_title_normalized"))
    publisher_canonical = normalize_text(row.get("publisher_canonical"))

    if not query_title_raw:
        return None, "", "", -10**9, []

    best_candidate: dict[str, Any] | None = None
    best_term = query_title_raw
    best_score = -10**9
    best_reasons: list[str] = []

    candidates = search_apple_candidates(session, query_title_raw)
    query_title_for_score = query_title_raw or query_title_normalized
    query_title_search = build_search_friendly_title(query_title_for_score)

    for candidate in candidates:
        score, reasons = score_apple_candidate(
            query_title=query_title_for_score,
            query_title_search=query_title_search,
            query_publisher=publisher_canonical,
            candidate=candidate,
            bwjp_meta=bwjp_meta,
        )
        if score > best_score:
            best_candidate = candidate
            best_score = score
            best_reasons = reasons

        if best_candidate is not None and best_score >= APPLE_EARLY_STOP_SCORE and "volume_mismatch" not in "|".join(best_reasons):
            break

    return best_candidate, "query_title_raw", best_term, best_score, best_reasons


def make_apple_enriched_row(record_id: str, search_term: str, candidate: dict[str, Any]) -> dict[str, str]:
    return {
        "record_id": record_id,
        "cover_source": "apple_books",
        "cover_search_term": search_term,
        "cover_match_status": "matched",
        "cover_detail_url": normalize_text(candidate.get("trackViewUrl")),
        "cover_product_id": normalize_text(candidate.get("trackId")),
        "cover_title": normalize_text(candidate.get("trackName")),
        "cover_url": build_apple_artwork_url_max(candidate),
    }


def make_missing_row(
    row: dict[str, str],
    search_term: str,
    reason: str,
    candidate_title: str = "",
    candidate_detail_url: str = "",
    candidate_product_id: str = "",
    candidate_cover_url: str = "",
    best_score: str = "",
) -> dict[str, str]:
    return {
        "record_id": normalize_text(row.get("record_id")),
        "query_title_raw": normalize_text(row.get("query_title_raw")),
        "publisher_canonical": normalize_text(row.get("publisher_canonical")),
        "cover_search_term": search_term,
        "missing_reason": reason,
        "candidate_title": candidate_title,
        "candidate_detail_url": candidate_detail_url,
        "candidate_product_id": candidate_product_id,
        "candidate_cover_url": candidate_cover_url,
        "candidate_best_score": best_score,
    }


def main() -> None:
    logger = setup_logger()
    session = build_session()
    bwjp_meta_map = build_bwjp_meta_map()

    input_rows = [row for row in load_csv_rows(INPUT_CSV) if normalize_text(row.get("market_guess")) == "JP"]

    existing_enriched = load_csv_rows(OUTPUT_CSV)
    existing_missing = load_csv_rows(OUTPUT_MISSING_CSV)

    progress = load_progress()
    next_start_record_id = normalize_text(progress.get("next_start_record_id"))
    processed_total = int(progress.get("processed_total", 0) or 0)

    logger.info("Program started.")
    logger.info("Total JP records to process: %s", len(input_rows))
    if next_start_record_id:
        logger.info("Resuming from record_id=%s", next_start_record_id)
    else:
        logger.info("Starting from the beginning")

    last_processed_record_id = normalize_text(progress.get("last_processed_record_id"))
    enriched_rows = existing_enriched
    missing_rows = existing_missing

    for index, row in enumerate(input_rows, start=1):
        record_id = normalize_text(row.get("record_id"))
        if should_skip_before_start(record_id, next_start_record_id):
            continue

        bwjp_meta = bwjp_meta_map.get(record_id, {})

        try:
            apple_candidate, apple_source, apple_term, apple_score, apple_reasons = choose_best_apple_candidate(session, row, bwjp_meta)
            if apple_candidate is not None and is_apple_auto_match(apple_score, apple_reasons):
                enriched_rows = append_or_replace_by_record_id(
                    enriched_rows,
                    make_apple_enriched_row(record_id, apple_term, apple_candidate),
                )
                missing_rows = remove_by_record_id(missing_rows, record_id)
            else:
                reason = "No Apple Books candidate found"
                candidate_title = ""
                candidate_detail_url = ""
                candidate_product_id = ""
                candidate_cover_url = ""
                candidate_best_score = ""

                if apple_candidate is not None:
                    candidate_title = normalize_text(apple_candidate.get("trackName"))
                    candidate_detail_url = normalize_text(apple_candidate.get("trackViewUrl"))
                    candidate_product_id = normalize_text(apple_candidate.get("trackId"))
                    candidate_cover_url = build_apple_artwork_url_max(apple_candidate)
                    candidate_best_score = str(apple_score)
                    reason = f"Needs manual review (apple): best_score={apple_score}; source={apple_source}"

                missing_rows = append_or_replace_by_record_id(
                    missing_rows,
                    make_missing_row(
                        row=row,
                        search_term=apple_term,
                        reason=reason,
                        candidate_title=candidate_title,
                        candidate_detail_url=candidate_detail_url,
                        candidate_product_id=candidate_product_id,
                        candidate_cover_url=candidate_cover_url,
                        best_score=candidate_best_score,
                    ),
                )
                enriched_rows = remove_by_record_id(enriched_rows, record_id)
        except Exception as exc:
            missing_rows = append_or_replace_by_record_id(
                missing_rows,
                make_missing_row(row, normalize_text(row.get("query_title_raw")), str(exc)),
            )
            enriched_rows = remove_by_record_id(enriched_rows, record_id)

        save_csv_rows(OUTPUT_CSV, OUTPUT_FIELDNAMES, enriched_rows)
        save_missing_or_delete(missing_rows)

        processed_total += 1
        last_processed_record_id = record_id
        next_id = ""
        if record_id.isdigit():
            next_id = str(int(record_id) + 1)

        save_progress(
            {
                "last_processed_record_id": last_processed_record_id,
                "next_start_record_id": next_id,
                "processed_total": processed_total,
                "stopped_reason": "running",
            }
        )

        random_sleep()

        if index % PROGRESS_LOG_INTERVAL == 0:
            logger.info("Processed %s/%s records", index, len(input_rows))

    save_progress(
        {
            "last_processed_record_id": last_processed_record_id,
            "next_start_record_id": "",
            "processed_total": processed_total,
            "stopped_reason": "completed",
        }
    )

    logger.info("Completed. Output written to %s", OUTPUT_CSV)
    if missing_rows:
        logger.info("Remaining unmatched or review-needed rows written to %s", OUTPUT_MISSING_CSV)
    logger.info("Program finished.")


if __name__ == "__main__":
    main()
