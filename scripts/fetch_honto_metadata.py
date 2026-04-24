from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_CSV = PROJECT_ROOT / "data" / "processed" / "metadata_query_input.csv"
OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "honto_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "honto_missing.csv"
PROGRESS_JSON = PROJECT_ROOT / "data" / "session" / "honto_progress.json"
LOG_FILE = PROJECT_ROOT / "logs" / "fetch_honto_metadata.log"

SEARCH_URL_BASE = "https://honto.jp/ebook/search_10"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
PROGRESS_LOG_INTERVAL = 50
DETAIL_MAX_CANDIDATES = 3
ROW_MAX_RETRIES = 3

OUTPUT_FIELDNAMES = [
    "record_id",
    "honto_search_term",
    "honto_match_status",
    "honto_detail_url",
    "honto_product_id",
    "honto_isbn",
]

MISSING_FIELDNAMES = [
    "record_id",
    "title_raw",
    "publisher_canonical",
    "query_title",
    "missing_reason",
    "candidate_titles",
]


class HontoError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("fetch_honto_metadata")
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


def safe_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_compare_text(text: str) -> str:
    s = normalize_text(text)
    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    s = s.replace("\u3000", " ")
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("：", ":")
    s = s.replace("，", ",")
    s = re.sub(r"\s+", " ", s).strip()
    return s.lower()


def normalize_match_text(text: str) -> str:
    s = normalize_compare_text(text)
    s = re.sub(r"[·・‧•．\-\–\—_:：,，.。!！?？/／\\|()\[\]{}「」『』【】〈〉《》\"'`~]+", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def extract_volume_number(text: str) -> str:
    s = normalize_compare_text(text)

    patterns = [
        r"第\s*0*(\d{1,3})\s*[巻卷冊集部話回]",
        r"[\(（]\s*0*(\d{1,3})\s*[\)）]",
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
    s = re.sub(r"[\(（]\d{1,3}[\)）]$", "", s)
    s = re.sub(r"\b0*\d{1,3}\b$", "", s)
    return s.strip()


def title_similarity(a: str, b: str) -> float:
    a_n = normalize_match_text(a)
    b_n = normalize_match_text(b)
    if not a_n or not b_n:
        return 0.0
    return SequenceMatcher(None, a_n, b_n).ratio()


def random_sleep() -> None:
    time.sleep(random.uniform(BETWEEN_REQUEST_SLEEP_MIN, BETWEEN_REQUEST_SLEEP_MAX))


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


def append_or_replace_by_record_id(
    existing_rows: list[dict[str, Any]],
    new_row: dict[str, Any],
) -> list[dict[str, Any]]:
    record_id = safe_text(new_row.get("record_id"))
    replaced = False
    output: list[dict[str, Any]] = []

    for row in existing_rows:
        if safe_text(row.get("record_id")) == record_id:
            output.append(new_row)
            replaced = True
        else:
            output.append(row)

    if not replaced:
        output.append(new_row)

    return output


def remove_by_record_id(rows: list[dict[str, Any]], record_id: str) -> list[dict[str, Any]]:
    return [row for row in rows if safe_text(row.get("record_id")) != record_id]


def load_progress() -> dict[str, Any]:
    if not PROGRESS_JSON.exists():
        return {}
    with PROGRESS_JSON.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_progress(data: dict[str, Any]) -> None:
    ensure_parent_dir(PROGRESS_JSON)
    with PROGRESS_JSON.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def build_progress_payload(
    last_processed_record_id: str,
    processed_total: int,
    stopped_reason: str,
) -> dict[str, Any]:
    next_start_record_id = ""
    if last_processed_record_id.isdigit():
        next_start_record_id = str(int(last_processed_record_id) + 1)
    return {
        "last_processed_record_id": last_processed_record_id,
        "next_start_record_id": next_start_record_id,
        "processed_total": processed_total,
        "stopped_reason": stopped_reason,
    }


def should_skip_before_start(record_id: str, next_start_record_id: str) -> bool:
    if not record_id or not next_start_record_id:
        return False
    if record_id.isdigit() and next_start_record_id.isdigit():
        return int(record_id) < int(next_start_record_id)
    return record_id < next_start_record_id


def classify_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, HontoError):
        return exc.code, safe_text(exc)
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout", "Request timed out"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "connection_error", "Connection failed"
    if isinstance(exc, requests.exceptions.HTTPError):
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if status_code == 403:
            return "http_403", "HTTP 403 Forbidden"
        if status_code == 404:
            return "http_404", "HTTP 404 Not Found"
        if status_code == 429:
            return "http_429", "HTTP 429 Too Many Requests"
        if status_code is not None:
            return f"http_{status_code}", f"HTTP {status_code}"
        return "http_error", "HTTP error"
    if isinstance(exc, requests.exceptions.RequestException):
        return "request_error", safe_text(exc) or "Request error"
    return "unexpected_error", safe_text(exc) or "Unexpected error"


def create_session() -> requests.Session:
    session = requests.Session()

    retry = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ja,en-US;q=0.9",
            "Referer": "https://honto.jp/",
            "Connection": "keep-alive",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    return session


def request_get(session: requests.Session, url: str) -> tuple[str, str]:
    try:
        resp = session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        resp.raise_for_status()
        return resp.text, str(resp.url)
    except requests.exceptions.Timeout as exc:
        raise HontoError("timeout", "Request timed out") from exc
    except requests.exceptions.ConnectionError as exc:
        raise HontoError("connection_error", "Connection failed") from exc
    except requests.exceptions.HTTPError as exc:
        code, message = classify_exception(exc)
        raise HontoError(code, message) from exc
    except requests.exceptions.RequestException as exc:
        raise HontoError("request_error", safe_text(exc) or "Request error") from exc


def build_query_candidates(row: dict[str, str]) -> list[str]:
    query_title_raw = safe_text(row.get("query_title_raw"))
    query_title_normalized = safe_text(row.get("query_title_normalized"))

    candidates: list[str] = []
    seen: set[str] = set()

    for value in [query_title_raw, query_title_normalized]:
        normalized = normalize_match_text(value)
        if not value or not normalized or normalized in seen:
            continue
        seen.add(normalized)
        candidates.append(value)

    return candidates


def build_search_url(query_title: str) -> str:
    return f"{SEARCH_URL_BASE}{quote(query_title)}.html?srchf=1"


def normalize_honto_url(href: str) -> str:
    href = normalize_text(href)
    if not href:
        return ""
    return urljoin("https://honto.jp", href)


def looks_like_honto_detail_url(url: str) -> bool:
    return "/ebook/pd_" in normalize_text(url)


def extract_honto_id(url: str) -> str:
    m = re.search(r"/pd_(\d+)\.html", url)
    if m:
        return m.group(1)
    return ""


def pick_first_text(node: BeautifulSoup, selectors: list[str]) -> str:
    for selector in selectors:
        found = node.select_one(selector)
        if found:
            text = normalize_text(found.get_text(" ", strip=True))
            if text:
                return text
    return ""


def clean_candidate_title_from_alt(text: str) -> str:
    s = normalize_text(text)
    if not s:
        return ""
    s = re.sub(r"\([^()]*\)$", "", s).strip()
    return s


def page_looks_like_detail_page(html_text: str, final_url: str = "") -> bool:
    final_url = normalize_text(final_url)
    if looks_like_honto_detail_url(final_url):
        return True

    soup = BeautifulSoup(html_text, "html.parser")

    if soup.select_one("ul.stItemData > li"):
        return True

    og_url = soup.select_one("meta[property='og:url']")
    if og_url and looks_like_honto_detail_url(normalize_text(og_url.get("content"))):
        return True

    canonical = soup.select_one("link[rel='canonical']")
    if canonical and looks_like_honto_detail_url(normalize_text(canonical.get("href"))):
        return True

    return False


def normalize_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", normalize_text(raw)).upper()


def parse_detail_page(html_text: str) -> dict[str, str]:
    soup = BeautifulSoup(html_text, "html.parser")

    result = {
        "detail_title": "",
        "detail_publisher": "",
        "detail_isbn": "",
    }

    title = pick_first_text(
        soup,
        [
            "h1",
            ".stTitle",
            ".itemTitle",
            ".bookTitle",
        ],
    )
    if not title:
        og_title = soup.select_one("meta[property='og:title']")
        if og_title:
            title = normalize_text(og_title.get("content"))
    result["detail_title"] = title

    item_data = soup.select("ul.stItemData > li")
    for li in item_data:
        text = normalize_text(li.get_text(" ", strip=True))
        if not text:
            continue

        if text.startswith("出版社"):
            publisher_link = li.select_one("a")
            if publisher_link:
                result["detail_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))
            else:
                result["detail_publisher"] = text.split("：", 1)[-1].strip()
        elif text.startswith("ISBN"):
            result["detail_isbn"] = normalize_isbn(text.split("：", 1)[-1].strip())

    if not result["detail_publisher"]:
        publisher_link = soup.select_one("ul.stItemData a[href*='/search/pb_']")
        if publisher_link:
            result["detail_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))

    return result


def build_candidate_from_detail_page(html_text: str, final_url: str) -> dict[str, str] | None:
    url = normalize_honto_url(final_url)
    if not looks_like_honto_detail_url(url):
        return None

    detail_row = parse_detail_page(html_text)
    title = normalize_text(detail_row.get("detail_title"))
    publisher = normalize_text(detail_row.get("detail_publisher"))

    if not title:
        return None

    return {
        "title": title,
        "url": url,
        "honto_id": extract_honto_id(url),
        "author": "",
        "publisher": publisher,
        "publish_date": "",
    }


def parse_search_results(html_text: str) -> tuple[int, list[dict[str, str]], str]:
    soup = BeautifulSoup(html_text, "html.parser")
    candidates: list[dict[str, str]] = []

    blocks = soup.select("div.stInfo")
    if not blocks:
        return 0, [], "no_stInfo"

    for block in blocks:
        identifier_text = pick_first_text(
            block,
            [
                ".stIdentifier",
                ".stIdentifier img",
            ],
        )
        if "電子書籍" not in identifier_text:
            img = block.select_one(".stIdentifier img[alt]")
            if img and "電子書籍" not in normalize_text(img.get("alt")):
                continue

        link = block.select_one("a.dyPageUrl[href*='/ebook/pd_']")
        if not link:
            continue

        url = normalize_honto_url(link.get("href"))
        if not looks_like_honto_detail_url(url):
            continue

        title = pick_first_text(
            block,
            [
                ".stName",
                ".stTitle",
                "h3",
                "h4",
                ".title",
            ],
        )

        if not title:
            cover_img = block.select_one(".stCover img[alt], img[alt]")
            if cover_img:
                title = clean_candidate_title_from_alt(cover_img.get("alt"))

        if not title:
            title = clean_candidate_title_from_alt(link.get("title"))

        publisher = pick_first_text(
            block,
            [
                ".stMaker",
                ".stPublisher",
                ".publisher",
                ".maker",
            ],
        )

        candidate = {
            "title": title,
            "url": url,
            "honto_id": extract_honto_id(url),
            "author": "",
            "publisher": publisher,
            "publish_date": "",
        }
        if title:
            candidates.append(candidate)

    deduped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for row in candidates:
        key = (
            normalize_compare_text(row.get("title", "")),
            normalize_text(row.get("url", "")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)

    return len(deduped), deduped, "stInfo"


def publisher_soft_match(query_publisher: str, candidate_publisher: str) -> bool:
    q = normalize_match_text(query_publisher)
    c = normalize_match_text(candidate_publisher)
    if not q or not c:
        return False
    return q in c or c in q


def compute_match_score(
    query_title: str,
    query_title_normalized: str,
    query_publisher: str,
    candidate: dict[str, str],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    candidate_title = candidate.get("title", "")

    sims = {
        "raw_similarity": title_similarity(query_title, candidate_title),
        "normalized_similarity": title_similarity(query_title_normalized, candidate_title),
        "raw_core_similarity": title_similarity(title_core_for_match(query_title), title_core_for_match(candidate_title)),
        "normalized_core_similarity": title_similarity(title_core_for_match(query_title_normalized), title_core_for_match(candidate_title)),
    }
    best_name = max(sims, key=sims.get)
    best_sim = sims[best_name]

    if best_sim >= 0.98:
        score += 120
        reasons.append(f"{best_name}_ge_0_98")
    elif best_sim >= 0.92:
        score += 95
        reasons.append(f"{best_name}_ge_0_92")
    elif best_sim >= 0.85:
        score += 70
        reasons.append(f"{best_name}_ge_0_85")
    elif best_sim >= 0.75:
        score += 45
        reasons.append(f"{best_name}_ge_0_75")
    elif best_sim >= 0.65:
        score += 20
        reasons.append(f"{best_name}_ge_0_65")
    else:
        score -= 40
        reasons.append("low_title_similarity")

    q_raw = normalize_match_text(query_title)
    q_norm = normalize_match_text(query_title_normalized)
    c_raw = normalize_match_text(candidate_title)

    if q_raw and c_raw and q_raw == c_raw:
        score += 60
        reasons.append("exact_raw_title")
    if q_norm and c_raw and q_norm == c_raw:
        score += 60
        reasons.append("exact_normalized_title")

    q_core_raw = title_core_for_match(query_title)
    q_core_norm = title_core_for_match(query_title_normalized)
    c_core = title_core_for_match(candidate_title)
    if q_core_raw and c_core and q_core_raw == c_core:
        score += 35
        reasons.append("exact_raw_core")
    if q_core_norm and c_core and q_core_norm == c_core:
        score += 35
        reasons.append("exact_normalized_core")

    if q_core_raw and c_raw and q_core_raw in c_raw:
        score += 15
        reasons.append("raw_core_in_candidate")
    if q_core_norm and c_raw and q_core_norm in c_raw:
        score += 15
        reasons.append("normalized_core_in_candidate")

    query_volume = extract_volume_number(query_title) or extract_volume_number(query_title_normalized)
    candidate_volume = extract_volume_number(candidate_title)
    if query_volume and candidate_volume:
        if query_volume == candidate_volume:
            score += 30
            reasons.append("volume_match")
        else:
            score -= 180
            reasons.append(f"volume_mismatch_{query_volume}_vs_{candidate_volume}")

    if publisher_soft_match(query_publisher, candidate.get("publisher", "")):
        score += 15
        reasons.append("publisher_match")

    if normalize_text(candidate_title) == "電子書籍":
        score -= 80
        reasons.append("invalid_search_title")

    return score, reasons


def rank_search_candidates(
    query_title: str,
    query_title_normalized: str,
    query_publisher: str,
    candidates: list[dict[str, str]],
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []

    for candidate in candidates:
        score, reasons = compute_match_score(
            query_title=query_title,
            query_title_normalized=query_title_normalized,
            query_publisher=query_publisher,
            candidate=candidate,
        )
        ranked.append(
            {
                "score": score,
                "reasons": reasons,
                "title": candidate.get("title", ""),
                "publisher": candidate.get("publisher", ""),
                "url": candidate.get("url", ""),
                "honto_id": candidate.get("honto_id", ""),
            }
        )

    ranked.sort(
        key=lambda x: (
            x["score"],
            len(normalize_match_text(x["title"])),
        ),
        reverse=True,
    )
    return ranked


def fetch_detail_and_rerank(
    *,
    session: requests.Session,
    logger: logging.Logger,
    record_id: str,
    query_title: str,
    query_title_normalized: str,
    query_publisher: str,
    candidates: list[dict[str, str]],
) -> tuple[str, dict[str, str] | None, dict[str, str] | None, list[dict[str, Any]], str]:
    base_ranked = rank_search_candidates(
        query_title=query_title,
        query_title_normalized=query_title_normalized,
        query_publisher=query_publisher,
        candidates=candidates,
    )

    if not base_ranked:
        return "not_found", None, None, [], ""

    top_score = base_ranked[0]["score"]
    close_candidates = [row for row in base_ranked if top_score - row["score"] <= 15][:DETAIL_MAX_CANDIDATES]

    enriched_ranked: list[dict[str, Any]] = []
    best_candidate: dict[str, str] | None = None
    best_detail_row: dict[str, str] | None = None
    best_total_score = -9999

    for item in close_candidates:
        candidate = {
            "title": item["title"],
            "publisher": item["publisher"],
            "url": item["url"],
            "honto_id": item["honto_id"],
        }

        detail_html, final_url = request_get(session, candidate["url"])
        detail_row = parse_detail_page(detail_html)

        detail_score = 0
        detail_reasons: list[str] = []

        if detail_row.get("detail_isbn"):
            detail_score += 40
            detail_reasons.append("detail_isbn_present")

        if publisher_soft_match(query_publisher, detail_row.get("detail_publisher", "")):
            detail_score += 20
            detail_reasons.append("detail_publisher_match")

        detail_title_score, detail_title_reasons = compute_match_score(
            query_title=query_title,
            query_title_normalized=query_title_normalized,
            query_publisher="",
            candidate={"title": detail_row.get("detail_title", ""), "publisher": ""},
        )
        detail_score += detail_title_score
        detail_reasons.extend([f"detail::{x}" for x in detail_title_reasons])

        total_score = item["score"] + detail_score

        enriched_item = {
            "base_score": item["score"],
            "detail_score": detail_score,
            "total_score": total_score,
            "base_reasons": item["reasons"],
            "detail_reasons": detail_reasons,
            "title": candidate["title"],
            "publisher": candidate["publisher"],
            "url": final_url or candidate["url"],
            "honto_id": candidate["honto_id"],
            "detail_row": detail_row,
            "detail_title": detail_row.get("detail_title", ""),
            "detail_publisher": detail_row.get("detail_publisher", ""),
            "detail_isbn": detail_row.get("detail_isbn", ""),
        }
        enriched_ranked.append(enriched_item)

        if total_score > best_total_score:
            best_total_score = total_score
            best_candidate = {
                "title": candidate["title"],
                "publisher": candidate["publisher"],
                "url": final_url or candidate["url"],
                "honto_id": candidate["honto_id"],
            }
            best_detail_row = detail_row

    enriched_ranked.sort(key=lambda x: x["total_score"], reverse=True)

    if not enriched_ranked:
        return "not_found", None, None, [], ""

    selected = enriched_ranked[0]
    second_score = enriched_ranked[1]["total_score"] if len(enriched_ranked) > 1 else -999

    if selected["total_score"] >= 160 and selected["total_score"] - second_score >= 20:
        if selected["detail_row"].get("detail_isbn"):
            return "matched", best_candidate, best_detail_row, enriched_ranked, ""
        return "matched_no_isbn", best_candidate, best_detail_row, enriched_ranked, ""

    if selected["total_score"] >= 110:
        return "needs_review", None, None, enriched_ranked, ""

    return "not_found", None, None, enriched_ranked, ""


def run_search_round(
    *,
    session: requests.Session,
    logger: logging.Logger,
    row: dict[str, str],
    query_title: str,
) -> dict[str, Any]:
    record_id = safe_text(row.get("record_id"))
    query_title_normalized = safe_text(row.get("query_title_normalized")) or safe_text(row.get("title_normalized"))
    query_publisher = safe_text(row.get("publisher_canonical"))

    search_url = build_search_url(query_title)
    search_html, final_url = request_get(session, search_url)

    result: dict[str, Any] = {
        "query_title": query_title,
        "search_url": search_url,
        "result_count": 0,
        "status": "",
        "matched_row": None,
        "detail_row": None,
        "error_message": "",
        "manual_titles": [],
    }

    if page_looks_like_detail_page(search_html, final_url):
        direct_candidate = build_candidate_from_detail_page(search_html, final_url)
        if direct_candidate is not None:
            result_count, candidates = 1, [direct_candidate]
        else:
            result_count, candidates = 0, []
    else:
        result_count, candidates, _parse_mode = parse_search_results(search_html)

    result["result_count"] = result_count

    if not candidates:
        result["status"] = "not_found"
        result["error_message"] = "No candidates parsed from search page"
        return result

    status, matched_row, detail_row, ranked, error_message = fetch_detail_and_rerank(
        session=session,
        logger=logger,
        record_id=record_id,
        query_title=query_title,
        query_title_normalized=query_title_normalized,
        query_publisher=query_publisher,
        candidates=candidates,
    )

    result["status"] = status
    result["matched_row"] = matched_row
    result["detail_row"] = detail_row
    result["error_message"] = error_message
    result["manual_titles"] = [
        safe_text(x.get("title"))
        for x in ranked[:5]
        if safe_text(x.get("title"))
    ]
    return result


def build_output_row(
    *,
    base_row: dict[str, str],
    query_title: str,
    matched_status: str,
    matched_row: dict[str, str] | None,
    detail_row: dict[str, str] | None,
) -> dict[str, Any]:
    return {
        "record_id": safe_text(base_row.get("record_id")),
        "honto_search_term": query_title,
        "honto_match_status": matched_status,
        "honto_detail_url": safe_text((matched_row or {}).get("url")),
        "honto_product_id": safe_text((matched_row or {}).get("honto_id")),
        "honto_isbn": safe_text((detail_row or {}).get("detail_isbn")),
    }


def build_missing_row(
    *,
    base_row: dict[str, str],
    query_title: str,
    error_message: str,
    manual_titles: list[str],
) -> dict[str, str]:
    return {
        "record_id": safe_text(base_row.get("record_id")),
        "title_raw": safe_text(base_row.get("title_raw")),
        "publisher_canonical": safe_text(base_row.get("publisher_canonical")),
        "query_title": query_title,
        "missing_reason": error_message or "Unresolved Honto match",
        "candidate_titles": " | ".join([safe_text(x) for x in manual_titles if safe_text(x)]),
    }


def process_row(
    *,
    session: requests.Session,
    logger: logging.Logger,
    row: dict[str, str],
) -> dict[str, Any]:
    query_candidates = build_query_candidates(row)
    final_result: dict[str, Any] | None = None

    for query_title in query_candidates:
        if not query_title:
            continue

        result = run_search_round(
            session=session,
            logger=logger,
            row=row,
            query_title=query_title,
        )
        final_result = result

        if result["status"] in {"matched", "matched_no_isbn"}:
            break

    if final_result is None:
        final_result = {
            "query_title": "",
            "status": "not_found",
            "matched_row": None,
            "detail_row": None,
            "error_message": "No valid query field available",
            "manual_titles": [],
        }

    output_row = build_output_row(
        base_row=row,
        query_title=final_result["query_title"],
        matched_status=final_result["status"],
        matched_row=final_result["matched_row"],
        detail_row=final_result["detail_row"],
    )
    output_row["honto_error"] = final_result["error_message"]
    output_row["candidate_titles"] = final_result["manual_titles"]
    return output_row


def build_missing_from_processed(processed: dict[str, Any], row: dict[str, str]) -> dict[str, str]:
    return {
        "record_id": safe_text(row.get("record_id")),
        "title_raw": safe_text(row.get("title_raw")),
        "publisher_canonical": safe_text(row.get("publisher_canonical")),
        "query_title": safe_text(processed.get("honto_search_term")),
        "missing_reason": safe_text(processed.get("honto_error")) or safe_text(processed.get("honto_match_status")),
        "candidate_titles": " | ".join([safe_text(x) for x in processed.get("candidate_titles", []) if safe_text(x)]),
    }


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    input_rows = load_csv_rows(INPUT_CSV)
    input_rows = [row for row in input_rows if safe_text(row.get("market_guess")).upper() == "JP"]

    if not input_rows:
        logger.info("No JP rows found in input.")
        return

    enriched_rows = load_csv_rows(OUTPUT_CSV)
    missing_rows = load_csv_rows(MISSING_CSV)

    progress = load_progress()
    next_start_record_id = safe_text(progress.get("next_start_record_id"))
    processed_total = int(progress.get("processed_total", 0) or 0)

    total_jp = len(input_rows)
    logger.info("Total JP records to process: %s", total_jp)

    if next_start_record_id:
        logger.info("Resuming from record_id=%s", next_start_record_id)
    else:
        logger.info("Starting from the beginning")

    session = create_session()
    processed_jp = 0
    last_processed_record_id = safe_text(progress.get("last_processed_record_id"))

    for row in input_rows:
        record_id = safe_text(row.get("record_id"))

        if should_skip_before_start(record_id, next_start_record_id):
            continue

        processed: dict[str, Any] | None = None
        last_error = ""

        for attempt in range(1, ROW_MAX_RETRIES + 1):
            try:
                processed = process_row(
                    session=session,
                    logger=logger,
                    row=row,
                )
                break
            except Exception as exc:
                code, message = classify_exception(exc)
                last_error = f"{code}: {message}"
                logger.warning(
                    "Row failed (%s/%s) record_id=%s [%s]: %s",
                    attempt,
                    ROW_MAX_RETRIES,
                    record_id,
                    code,
                    message,
                )
                session = create_session()
                time.sleep(2 * attempt)

        if processed is None:
            processed = {
                "record_id": record_id,
                "honto_search_term": "",
                "honto_match_status": "error",
                "honto_detail_url": "",
                "honto_product_id": "",
                "honto_isbn": "",
                "honto_error": last_error or "Unknown row failure",
                "candidate_titles": [],
            }

        output_row = {
            "record_id": safe_text(processed.get("record_id")),
            "honto_search_term": safe_text(processed.get("honto_search_term")),
            "honto_match_status": safe_text(processed.get("honto_match_status")),
            "honto_detail_url": safe_text(processed.get("honto_detail_url")),
            "honto_product_id": safe_text(processed.get("honto_product_id")),
            "honto_isbn": safe_text(processed.get("honto_isbn")),
        }

        enriched_rows = append_or_replace_by_record_id(enriched_rows, output_row)
        save_csv_rows(OUTPUT_CSV, OUTPUT_FIELDNAMES, enriched_rows)

        if safe_text(processed.get("honto_match_status")) not in {"matched", "matched_no_isbn"}:
            missing_row = build_missing_from_processed(processed, row)
            missing_rows = append_or_replace_by_record_id(missing_rows, missing_row)
        else:
            missing_rows = remove_by_record_id(missing_rows, record_id)

        if missing_rows:
            save_csv_rows(MISSING_CSV, MISSING_FIELDNAMES, missing_rows)
        elif MISSING_CSV.exists():
            MISSING_CSV.unlink()

        processed_total += 1
        processed_jp += 1
        last_processed_record_id = record_id

        if processed_jp % PROGRESS_LOG_INTERVAL == 0:
            logger.info("Progress: %s/%s", processed_jp, total_jp)

        save_progress(build_progress_payload(last_processed_record_id, processed_total, "running"))
        random_sleep()

    save_progress(build_progress_payload(last_processed_record_id, processed_total, "completed"))
    logger.info("Finished. Output: %s", OUTPUT_CSV)
    logger.info("Missing: %s", MISSING_CSV)


if __name__ == "__main__":
    main()