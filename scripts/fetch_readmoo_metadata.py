from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_CSV = PROJECT_ROOT / "data" / "processed" / "metadata_query_input.csv"
OUTPUT_CSV = PROJECT_ROOT / "data" / "processed" / "readmoo_enriched.csv"
MISSING_CSV = PROJECT_ROOT / "data" / "manual" / "readmoo_missing.csv"
PROGRESS_JSON = PROJECT_ROOT / "data" / "session" / "readmoo_progress.json"
STORAGE_STATE_JSON = PROJECT_ROOT / "data" / "session" / "readmoo_storage_state.json"
LOG_FILE = PROJECT_ROOT / "logs" / "fetch_readmoo_metadata.log"

READMOO_HOME = "https://readmoo.com/"
SEARCH_URL = "https://readmoo.com/search/keyword"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
BETWEEN_REQUEST_SLEEP_MIN = 0.2
BETWEEN_REQUEST_SLEEP_MAX = 0.6
MAX_RECORDS_PER_RUN = 3000
PROGRESS_LOG_INTERVAL = 50

BROWSER_HEADLESS = True
PAGE_TIMEOUT_MS = 45000
WAIT_AFTER_GOTO_MS = 5000
WAIT_AFTER_CHALLENGE_MS = 8000

OUTPUT_FIELDNAMES = [
    "record_id",
    "query_title",
    "matched_status",
    "matched_url",
    "matched_readmoo_id",
    "readmoo_title",
    "readmoo_subtitle",
    "readmoo_original_title",
    "readmoo_contributors",
    "readmoo_publisher",
    "readmoo_publish_date",
    "readmoo_product_format",
    "readmoo_isbn",
    "readmoo_eisbn",
    "readmoo_word_count",
    "readmoo_page_count",
    "readmoo_category_path",
]

MISSING_FIELDNAMES = [
    "record_id",
    "title_raw",
    "publisher_canonical",
    "category_raw",
    "query_title",
    "missing_reason",
    "candidate_titles",
]

ROLE_LABEL_MAP = {
    "作者": "作者",
    "原作": "原作",
    "漫畫": "漫畫",
    "漫画": "漫畫",
    "插畫": "插畫",
    "譯者": "譯者",
    "編者": "編者",
    "监修": "監修",
    "監修": "監修",
    "角色原案": "キャラクター原案",
    "キャラクター原案": "キャラクター原案",
    "作畫": "作畫",
    "脚本": "腳本",
    "腳本": "腳本",
    "構成": "構成",
}

ROMAN_NUMERAL_MAP = {
    "Ⅰ": "I",
    "Ⅱ": "II",
    "Ⅲ": "III",
    "Ⅳ": "IV",
    "Ⅴ": "V",
    "Ⅵ": "VI",
    "Ⅶ": "VII",
    "Ⅷ": "VIII",
    "Ⅸ": "IX",
    "Ⅹ": "X",
}

DECORATIVE_REMOVE_CHARS = [
    "‧", "・", "·",
    "─", "—", "–", "－",
]

COMIC_KEYWORDS = ["漫畫", "漫画"]
LIGHT_NOVEL_KEYWORDS = ["輕小說", "ライトノベル"]
LITERATURE_KEYWORDS = ["文學", "小說", "文学"]
PRACTICAL_KEYWORDS = ["實用", "商業", "生活", "人文", "社科", "旅遊", "旅游"]


class ReadmooError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def setup_logger() -> logging.Logger:
    ensure_parent_dir(LOG_FILE)
    logger = logging.getLogger("fetch_readmoo_metadata")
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


def normalize_text(value: Any) -> str:
    if value is None:
        return ""

    text = str(value)

    text = text.replace("\r", " ")
    text = text.replace("\n", " ")
    text = text.replace("\u00A0", " ")
    text = text.replace("\u3000", " ")

    text = re.sub(r"\s+", " ", text)

    return text.strip()


def safe_int(value: Any) -> int | None:
    text = normalize_text(value)
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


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


def load_progress() -> dict[str, Any]:
    if not PROGRESS_JSON.exists():
        return {}
    with PROGRESS_JSON.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_progress(data: dict[str, Any]) -> None:
    ensure_parent_dir(PROGRESS_JSON)
    with PROGRESS_JSON.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def append_or_replace_by_record_id(
    existing_rows: list[dict[str, str]],
    new_row: dict[str, Any],
) -> list[dict[str, Any]]:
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


def remove_by_record_id(rows: list[dict[str, str]], record_id: str) -> list[dict[str, str]]:
    return [row for row in rows if normalize_text(row.get("record_id")) != record_id]


def read_storage_cookies() -> dict[str, str]:
    with STORAGE_STATE_JSON.open("r", encoding="utf-8") as f:
        data = json.load(f)

    cookies: dict[str, str] = {}
    for c in data.get("cookies", []):
        name = normalize_text(c.get("name"))
        value = normalize_text(c.get("value"))
        if name:
            cookies[name] = value
    return cookies


def is_waf_challenge_html(html_text: str) -> bool:
    lowered = html_text.lower()
    markers = [
        "challenge.js",
        "awswafintegration",
        "window.awswafcookiedomainlist",
        "we need to verify that you're not a robot",
        "gokuprops",
    ]
    return any(marker in lowered for marker in markers)


def bootstrap_readmoo_storage_state(logger: logging.Logger) -> None:
    logger.info("Bootstrapping Readmoo storage state through browser...")
    ensure_parent_dir(STORAGE_STATE_JSON)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=BROWSER_HEADLESS)
        context = browser.new_context()
        page = context.new_page()
        page.set_default_timeout(PAGE_TIMEOUT_MS)

        try:
            page.goto(READMOO_HOME, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            page.wait_for_timeout(WAIT_AFTER_GOTO_MS)

            html_text = page.content()
            if is_waf_challenge_html(html_text):
                logger.info("Readmoo WAF challenge detected. Waiting for challenge resolution...")
                page.wait_for_timeout(WAIT_AFTER_CHALLENGE_MS)
                try:
                    page.wait_for_load_state("networkidle", timeout=PAGE_TIMEOUT_MS)
                except Exception:
                    pass

            context.storage_state(path=str(STORAGE_STATE_JSON))
            logger.info("Saved Readmoo storage state to %s", STORAGE_STATE_JSON)
        finally:
            context.close()
            browser.close()


def request_get_raw(session: requests.Session, url: str) -> requests.Response:
    return session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))


def request_get(session: requests.Session, url: str) -> str:
    resp = request_get_raw(session, url)
    if resp.status_code >= 400:
        raise ReadmooError(f"http_{resp.status_code}", f"HTTP {resp.status_code} for {url}")
    return resp.text


def create_session(logger: logging.Logger) -> requests.Session:
    if not STORAGE_STATE_JSON.exists():
        bootstrap_readmoo_storage_state(logger)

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
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": "https://readmoo.com/",
            "Connection": "keep-alive",
        }
    )

    for k, v in read_storage_cookies().items():
        session.cookies.set(k, v)

    return session


def ensure_valid_storage_state(logger: logging.Logger) -> None:
    if not STORAGE_STATE_JSON.exists():
        bootstrap_readmoo_storage_state(logger)
        return

    session = create_session(logger)
    test_url = build_search_url("測試")

    try:
        html_text = request_get(session, test_url)
        if is_waf_challenge_html(html_text):
            logger.warning("Existing Readmoo storage state is invalid. Rebuilding...")
            STORAGE_STATE_JSON.unlink(missing_ok=True)
            bootstrap_readmoo_storage_state(logger)
    except Exception:
        logger.warning("Readmoo storage state validation failed. Rebuilding...")
        STORAGE_STATE_JSON.unlink(missing_ok=True)
        bootstrap_readmoo_storage_state(logger)


def request_get_with_refresh(
    session: requests.Session,
    url: str,
    logger: logging.Logger,
) -> tuple[requests.Session, str]:
    html_text = request_get(session, url)
    if not is_waf_challenge_html(html_text):
        return session, html_text

    logger.warning("Readmoo WAF challenge detected during requests flow. Refreshing storage state...")
    bootstrap_readmoo_storage_state(logger)
    new_session = create_session(logger)
    html_text = request_get(new_session, url)

    if is_waf_challenge_html(html_text):
        raise ReadmooError("waf_challenge_blocked", "Readmoo WAF challenge still present after refresh")

    return new_session, html_text


def build_search_url(query: str) -> str:
    return f"{SEARCH_URL}?q={quote_plus(query)}"


def add_agree_adult_param(url: str) -> str:
    url = normalize_text(url)
    if not url:
        return ""
    if "agree_adult=yes" in url:
        return url
    if "?" in url:
        return f"{url}&agree_adult=yes"
    return f"{url}?agree_adult=yes"


def normalize_compare_text(text: str) -> str:
    s = normalize_text(text)

    for src, dst in ROMAN_NUMERAL_MAP.items():
        s = s.replace(src, dst)

    for ch in DECORATIVE_REMOVE_CHARS:
        s = s.replace(ch, "")

    s = s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    s = s.replace("＆", "&")
    s = s.replace("\u3000", " ")
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("：", ":")
    s = s.replace("，", ",")
    s = s.replace("！", "!")
    s = re.sub(r"\s+", " ", s).strip()
    return s.lower()


def normalize_match_text(text: str) -> str:
    s = normalize_compare_text(text)
    s = re.sub(r"[·・‧•．\-\–\—_:：,，.。!！?？/／\\|()\[\]{}「」『』【】〈〉《》\"'`~]+", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def extract_numeric_id(url: str) -> str:
    match = re.search(r"/book/(\d+)", url)
    if match:
        return match.group(1)
    return ""


def extract_volume_number(text: str) -> str:
    s = normalize_compare_text(text)
    patterns = [
        r"第\s*0*(\d{1,3})\s*[卷冊集部話回]",
        r"[\(（]\s*0*(\d{1,3})\s*[\)）]",
        r"\bvol\.?\s*0*(\d{1,3})\b",
        r"\bvolume\s*0*(\d{1,3})\b",
        r"\b0*(\d{1,3})\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, s, flags=re.IGNORECASE)
        if match:
            return str(int(match.group(1)))
    return ""


def title_core_for_match(text: str) -> str:
    s = normalize_match_text(text)
    s = re.sub(r"(第\d{1,3}[卷冊集部話回])$", "", s)
    s = re.sub(r"[\(（]0*\d{1,3}[\)）]$", "", s)
    s = re.sub(r"\b0*\d{1,3}\b$", "", s)
    return s.strip()


def publisher_soft_match(query_publisher: str, candidate_publisher: str) -> bool:
    q = normalize_match_text(query_publisher)
    c = normalize_match_text(candidate_publisher)

    if not q or not c:
        return False

    return q in c or c in q


def classify_input_category(category_main: str) -> str:
    category = normalize_text(category_main)

    if any(k in category for k in COMIC_KEYWORDS):
        return "comic"
    if any(k in category for k in LIGHT_NOVEL_KEYWORDS):
        return "light_novel"
    if any(k in category for k in LITERATURE_KEYWORDS):
        return "literature"
    if any(k in category for k in PRACTICAL_KEYWORDS):
        return "practical"

    return "unknown"


def category_suffix_candidates(category_main: str) -> list[str]:
    category = classify_input_category(category_main)

    if category == "comic":
        return ["漫畫"]

    if category == "light_novel":
        return ["輕小說", "小說"]

    if category == "literature":
        return ["文學", "小說"]

    return []


def clean_category_path(raw_path: str) -> str:
    parts = [normalize_text(p) for p in raw_path.split(">")]
    parts = [p for p in parts if p and p != "分類導覽"]

    cleaned: list[str] = []
    for p in parts:
        if p not in cleaned:
            cleaned.append(p)

    half = len(cleaned) // 2
    if len(cleaned) % 2 == 0 and cleaned[:half] == cleaned[half:]:
        cleaned = cleaned[:half]

    return " > ".join(cleaned)


def is_category_hard_conflict(input_category_main: str, detail_row: dict[str, str]) -> bool:
    input_category = classify_input_category(input_category_main)

    product_format = normalize_text(detail_row.get("readmoo_product_format"))
    has_word_count = bool(normalize_text(detail_row.get("readmoo_word_count")))
    has_page_count = bool(normalize_text(detail_row.get("readmoo_page_count")))

    format_fixed = "固定版面" in product_format
    format_reflow = "流動版面" in product_format

    # comic 继续严格
    if input_category == "comic":
        if format_reflow and has_word_count and not has_page_count:
            return True

    # light novel / literature 互通，不做 hard conflict
    if input_category in {"light_novel", "literature"}:
        return False

    return False


def compute_detail_category_score(input_category_main: str, detail_row: dict[str, str]) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    input_category = classify_input_category(input_category_main)

    product_format = normalize_text(detail_row.get("readmoo_product_format"))
    has_word_count = bool(normalize_text(detail_row.get("readmoo_word_count")))
    has_page_count = bool(normalize_text(detail_row.get("readmoo_page_count")))

    format_fixed = "固定版面" in product_format
    format_reflow = "流動版面" in product_format

    if input_category == "comic":
        if format_fixed:
            score += 35
            reasons.append("comic_fixed_layout")
        if has_page_count:
            score += 20
            reasons.append("comic_page_count_present")
        if has_word_count:
            score -= 10
            reasons.append("comic_word_count_present")
        if format_reflow:
            score -= 20
            reasons.append("comic_reflow_penalty")

    elif input_category == "light_novel":
        if format_reflow:
            score += 35
            reasons.append("lightnovel_reflow")
        if has_word_count:
            score += 20
            reasons.append("lightnovel_word_count")
        if format_fixed:
            score -= 8
            reasons.append("lightnovel_fixed_small_penalty")

    elif input_category == "literature":
        if format_reflow:
            score += 30
            reasons.append("literature_reflow")
        if has_word_count:
            score += 18
            reasons.append("literature_word_count")

    elif input_category == "practical":
        if format_reflow:
            score += 8
            reasons.append("practical_reflow_small_bonus")
        if format_fixed:
            score += 8
            reasons.append("practical_fixed_small_bonus")
        if has_word_count:
            score += 4
            reasons.append("practical_word_count_small_bonus")
        if has_page_count:
            score += 4
            reasons.append("practical_page_count_small_bonus")

    return score, reasons


def parse_search_results(html_text: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html_text, "html.parser")
    candidates: list[dict[str, str]] = []

    for item in soup.select("li.listItem-box"):
        links = item.select("a.product-link[href*='/book/']")
        link = links[0] if links else None
        if not link:
            continue

        href = normalize_text(link.get("href"))
        if not href:
            continue

        url = urljoin("https://readmoo.com", href)

        short_title = normalize_text(link.get("aria-label")) or normalize_text(link.get("title"))

        img = item.select_one("img")
        if not short_title and img:
            short_title = normalize_text(img.get("alt")) or normalize_text(img.get("title"))

        long_title = ""
        h4_link = item.select_one("h4 a.product-link")
        if h4_link:
            long_title = normalize_text(h4_link.get("title")) or normalize_text(h4_link.get_text(" ", strip=True))

        title = short_title or long_title

        publisher = ""
        author = ""
        publish_date = ""

        text_blocks = item.get_text(" ", strip=True)
        publisher_match = re.search(r"出版社[:：]?\s*([^\s]+)", text_blocks)
        if publisher_match:
            publisher = normalize_text(publisher_match.group(1))

        date_match = re.search(r"(\d{4}-\d{2}-\d{2})", text_blocks)
        if date_match:
            publish_date = date_match.group(1)

        contributor_node = item.select_one(".contributor-info, [class*='author'], [class*='contributor']")
        if contributor_node:
            author = normalize_text(contributor_node.get_text(" ", strip=True))

        if title and "/book/" in url:
            candidates.append(
                {
                    "title": title,
                    "title_short": short_title,
                    "title_long": long_title,
                    "url": url,
                    "readmoo_id": extract_numeric_id(url),
                    "author": author,
                    "publisher": publisher,
                    "publish_date": publish_date,
                }
            )

    deduped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for row in candidates:
        key = (
            normalize_match_text(row.get("title", "")),
            normalize_text(row.get("url", "")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)

    return deduped


def compute_match_score(query_title: str, query_publisher: str, candidate: dict[str, str]) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    candidate_title = (
        normalize_text(candidate.get("title_short"))
        or normalize_text(candidate.get("title"))
        or normalize_text(candidate.get("title_long"))
    )

    q_raw = normalize_match_text(query_title)
    c_raw = normalize_match_text(candidate_title)

    q_core = title_core_for_match(query_title)
    c_core = title_core_for_match(candidate_title)

    q_vol = extract_volume_number(query_title)
    c_vol = extract_volume_number(candidate_title)

    if q_raw and c_raw and q_raw == c_raw:
        score += 100
        reasons.append("exact_normalized_title")

    if q_core and c_core and q_core == c_core:
        score += 70
        reasons.append("same_title_core")

    if q_core and c_raw and q_core in c_raw:
        score += 45
        reasons.append("query_core_in_candidate")

    if c_core and q_raw and c_core in q_raw:
        score += 35
        reasons.append("candidate_core_in_query")

    if q_vol and c_vol:
        if q_vol == c_vol:
            score += 25
            reasons.append("same_volume")
        else:
            score -= 300
            reasons.append("different_volume")

    candidate_publisher = normalize_text(candidate.get("publisher"))
    if candidate_publisher:
        if publisher_soft_match(query_publisher, candidate_publisher):
            score += 15
            reasons.append("publisher_match")
        else:
            score -= 80
            reasons.append("publisher_mismatch")

    return score, reasons


def rank_search_candidates(query_title: str, query_publisher: str, candidates: list[dict[str, str]]) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []

    for candidate in candidates:
        score, reasons = compute_match_score(
            query_title=query_title,
            query_publisher=query_publisher,
            candidate=candidate,
        )
        ranked.append(
            {
                "score": score,
                "reasons": reasons,
                "title": candidate.get("title", ""),
                "title_short": candidate.get("title_short", ""),
                "title_long": candidate.get("title_long", ""),
                "publisher": candidate.get("publisher", ""),
                "author": candidate.get("author", ""),
                "publish_date": candidate.get("publish_date", ""),
                "url": candidate.get("url", ""),
                "readmoo_id": candidate.get("readmoo_id", ""),
            }
        )

    ranked.sort(
        key=lambda x: (
            x["score"],
            len(normalize_match_text(x["title_short"] or x["title"])),
        ),
        reverse=True,
    )
    return ranked


def contributor_bucket(label: str) -> str:
    label = normalize_text(label).replace("：", "")
    if label in {"出版社", "出版", "publisher"}:
        return ""
    return ROLE_LABEL_MAP.get(label, label or "其他")


def merge_contributors_with_roles(detail_row: dict[str, str]) -> str:
    role_pairs: list[tuple[str, str]] = []

    def add_many(names_text: str, role: str) -> None:
        for piece in re.split(r"[|;；]", normalize_text(names_text)):
            name = normalize_text(piece)
            if not name:
                continue
            role_pairs.append((name, role))

    add_many(detail_row.get("detail_authors", ""), "作者")
    add_many(detail_row.get("detail_illustrators", ""), "插畫")
    add_many(detail_row.get("detail_translators", ""), "譯者")
    add_many(detail_row.get("detail_other_contributors", ""), "其他")

    seen: set[tuple[str, str]] = set()
    merged: list[str] = []
    for name, role in role_pairs:
        key = (name, role)
        if key in seen:
            continue
        seen.add(key)

        if role == "其他" and "(" in name and name.endswith(")"):
            merged.append(name)
        else:
            merged.append(f"{name}({role})")

    return "; ".join(merged)


def extract_first_number(text: str) -> str:
    text = normalize_text(text)
    match = re.search(r"(\d[\d,]*)", text)
    if not match:
        return ""
    return match.group(1).replace(",", "")


def parse_detail_page(html_text: str) -> dict[str, str]:
    soup = BeautifulSoup(html_text, "html.parser")

    result = {
        "readmoo_title": "",
        "readmoo_subtitle": "",
        "readmoo_original_title": "",
        "detail_authors": "",
        "detail_illustrators": "",
        "detail_translators": "",
        "detail_other_contributors": "",
        "readmoo_publisher": "",
        "readmoo_publish_date": "",
        "readmoo_product_format": "",
        "readmoo_isbn": "",
        "readmoo_eisbn": "",
        "readmoo_word_count": "",
        "readmoo_page_count": "",
        "readmoo_category_path": "",
    }

    title = soup.select_one("h1.book-detail-title, h1[itemprop='name'], h1")
    subtitle = soup.select_one("h2.book-detail-subtitle")
    original_title = soup.select_one("h2.book-detail-original-title, [class*='original-title']")

    if title:
        result["readmoo_title"] = normalize_text(title.get_text(" ", strip=True))
    if subtitle:
        result["readmoo_subtitle"] = normalize_text(subtitle.get_text(" ", strip=True))
    if original_title:
        result["readmoo_original_title"] = normalize_text(original_title.get_text(" ", strip=True))

    category_links = soup.select(".mobile-breadcrumb a, .breadcrumb a, nav[aria-label='breadcrumb'] a")
    category_path = [normalize_text(link.get_text(" ", strip=True)) for link in category_links if normalize_text(link.get_text(" ", strip=True))]
    result["readmoo_category_path"] = clean_category_path(" > ".join(category_path))

    contributor_values: dict[str, list[str]] = {
        "detail_authors": [],
        "detail_illustrators": [],
        "detail_translators": [],
        "detail_other_contributors": [],
    }

    contributor_root = soup.select_one("ul.book-meta-author")
    contributor_blocks = contributor_root.select("li") if contributor_root else []

    for li in contributor_blocks:
        full_text = normalize_text(li.get_text(" ", strip=True))
        label_match = re.search(r"^\s*([^：:]+)[：:]", full_text)
        bucket_label = contributor_bucket(label_match.group(1) if label_match else "")

        if not bucket_label:
            continue

        names = [
            normalize_text(a.get_text(" ", strip=True))
            for a in li.select("a[itemprop='name'], a[href*='/contributor/'], a")
        ]
        names = [name for name in names if name and name != "關注"]

        if bucket_label == "作者":
            contributor_values["detail_authors"].extend(names)
        elif bucket_label in {"漫畫", "原作", "キャラクター原案", "編者", "監修", "作畫", "腳本", "構成"}:
            contributor_values["detail_other_contributors"].extend(
                [f"{name}({bucket_label})" for name in names]
            )
        elif bucket_label == "插畫":
            contributor_values["detail_illustrators"].extend(names)
        elif bucket_label == "譯者":
            contributor_values["detail_translators"].extend(names)
        else:
            contributor_values["detail_other_contributors"].extend(
                [f"{name}({bucket_label})" for name in names]
            )

    for key, values in contributor_values.items():
        deduped: list[str] = []
        seen: set[str] = set()
        for value in values:
            if value in seen:
                continue
            seen.add(value)
            deduped.append(value)
        result[key] = " | ".join(deduped)

    published_blocks = soup.select("ul.book-meta-published > li, [class*='published'] li, [class*='meta'] li")
    for li in published_blocks:
        text = normalize_text(li.get_text(" ", strip=True))
        lowered = text.lower()

        if text.startswith("出版日期"):
            result["readmoo_publish_date"] = text.replace("出版日期：", "").replace("出版日期:", "").strip()
        elif text.startswith("商品格式"):
            result["readmoo_product_format"] = text.replace("商品格式：", "").replace("商品格式:", "").strip()
        elif lowered.startswith("eisbn"):
            result["readmoo_eisbn"] = text.replace("eISBN:", "").replace("eISBN：", "").strip()
        elif lowered.startswith("isbn"):
            result["readmoo_isbn"] = text.replace("ISBN:", "").replace("ISBN：", "").strip()
        elif text.startswith("字數"):
            result["readmoo_word_count"] = extract_first_number(text)
        elif text.startswith("頁數"):
            result["readmoo_page_count"] = extract_first_number(text)

    publisher_link = soup.select_one("a[itemprop='publisher'], [class*='publisher'] a")
    if publisher_link:
        result["readmoo_publisher"] = normalize_text(publisher_link.get_text(" ", strip=True))

    return result


def fetch_detail_once(session: requests.Session, detail_url: str, logger: logging.Logger) -> tuple[requests.Session, dict[str, str]]:
    session, html_text = request_get_with_refresh(session, detail_url, logger)
    detail_row = parse_detail_page(html_text)
    return session, detail_row


def fetch_detail_with_fallback(session: requests.Session, detail_url: str, logger: logging.Logger) -> tuple[requests.Session, dict[str, str]]:
    session, detail_row = fetch_detail_once(session, detail_url, logger)

    if detail_row.get("readmoo_title"):
        return session, detail_row

    fallback_url = add_agree_adult_param(detail_url)
    if fallback_url != detail_url:
        session, fallback_detail_row = fetch_detail_once(session, fallback_url, logger)
        if fallback_detail_row.get("readmoo_title"):
            return session, fallback_detail_row

    return session, detail_row


def should_allow_manual_review(
    candidate: dict[str, Any],
    detail_row: dict[str, str],
    input_publisher: str,
    input_category_main: str,
) -> bool:
    if not publisher_soft_match(input_publisher, candidate.get("publisher", "")):
        return False
    if is_category_hard_conflict(input_category_main, detail_row):
        return False
    return True


def compute_detail_title_bonus(query_title: str, detail_row: dict[str, str]) -> int:
    bonus = 0
    detail_main_title = normalize_text(detail_row.get("readmoo_title"))
    if not detail_main_title:
        return bonus

    if normalize_match_text(detail_main_title) == normalize_match_text(query_title):
        bonus += 40
    elif title_core_for_match(detail_main_title) == title_core_for_match(query_title):
        bonus += 25

    return bonus


def choose_best_candidate(
    session: requests.Session,
    logger: logging.Logger,
    query_title: str,
    input_publisher: str,
    input_category_main: str,
    ranked: list[dict[str, Any]],
) -> tuple[requests.Session, str, dict[str, Any] | None, dict[str, str] | None, str, list[str]]:
    if not ranked:
        return session, "missing", None, None, "No search results", []

    top_candidates = ranked[:3]
    evaluated: list[tuple[int, dict[str, Any], dict[str, str]]] = []
    manual_titles: list[str] = []

    for item in top_candidates:
        detail_url = normalize_text(item.get("url"))
        if not detail_url:
            continue

        session, detail_row = fetch_detail_with_fallback(session, detail_url, logger)

        vol_query = extract_volume_number(query_title)
        vol_candidate = extract_volume_number(item.get("title_short") or item.get("title") or "")
        if vol_query and vol_candidate and vol_query != vol_candidate:
            continue

        if is_category_hard_conflict(input_category_main, detail_row):
            continue

        base_score = int(item.get("score", 0))
        category_score, _ = compute_detail_category_score(input_category_main, detail_row)
        detail_title_bonus = compute_detail_title_bonus(query_title, detail_row)
        total_score = base_score + category_score + detail_title_bonus

        evaluated.append((total_score, item, detail_row))

        if should_allow_manual_review(item, detail_row, input_publisher, input_category_main):
            manual_titles.append(normalize_text(item.get("title_short") or item.get("title") or ""))

    if not evaluated:
        return session, "missing", None, None, "No acceptable candidate after publisher/category/volume filtering", manual_titles

    evaluated.sort(key=lambda x: x[0], reverse=True)

    best_total, best_item, best_detail = evaluated[0]
    second_total = evaluated[1][0] if len(evaluated) > 1 else -999

    if best_total >= 118 and best_total - second_total >= 8:
        return session, "matched", best_item, best_detail, "", manual_titles

    if best_total >= 130 and len(evaluated) == 1:
        return session, "matched", best_item, best_detail, "", manual_titles

    return session, "missing", None, None, "Candidate scores remain ambiguous after strict filtering", manual_titles


def build_output_row(
    base_row: dict[str, str],
    query_title: str,
    matched_status: str,
    matched_row: dict[str, Any] | None,
    detail_row: dict[str, str] | None,
) -> dict[str, Any]:
    row = {
        "record_id": normalize_text(base_row.get("record_id")),
        "query_title": query_title,
        "matched_status": matched_status,
        "matched_url": "",
        "matched_readmoo_id": "",
        "readmoo_title": "",
        "readmoo_subtitle": "",
        "readmoo_original_title": "",
        "readmoo_contributors": "",
        "readmoo_publisher": "",
        "readmoo_publish_date": "",
        "readmoo_product_format": "",
        "readmoo_isbn": "",
        "readmoo_eisbn": "",
        "readmoo_word_count": "",
        "readmoo_page_count": "",
        "readmoo_category_path": "",
    }

    if matched_row:
        row.update(
            {
                "matched_url": normalize_text(matched_row.get("url")),
                "matched_readmoo_id": normalize_text(matched_row.get("readmoo_id")),
            }
        )

    if detail_row:
        row.update(
            {
                "readmoo_title": normalize_text(detail_row.get("readmoo_title")),
                "readmoo_subtitle": normalize_text(detail_row.get("readmoo_subtitle")),
                "readmoo_original_title": normalize_text(detail_row.get("readmoo_original_title")),
                "readmoo_contributors": merge_contributors_with_roles(detail_row),
                "readmoo_publisher": normalize_text(detail_row.get("readmoo_publisher")),
                "readmoo_publish_date": normalize_text(detail_row.get("readmoo_publish_date")),
                "readmoo_product_format": normalize_text(detail_row.get("readmoo_product_format")),
                "readmoo_isbn": normalize_text(detail_row.get("readmoo_isbn")),
                "readmoo_eisbn": normalize_text(detail_row.get("readmoo_eisbn")),
                "readmoo_word_count": normalize_text(detail_row.get("readmoo_word_count")),
                "readmoo_page_count": normalize_text(detail_row.get("readmoo_page_count")),
                "readmoo_category_path": normalize_text(detail_row.get("readmoo_category_path")),
            }
        )

    return row


def build_missing_row(
    base_row: dict[str, str],
    query_title: str,
    missing_reason: str,
    candidate_titles: list[str],
) -> dict[str, str]:
    return {
        "record_id": normalize_text(base_row.get("record_id")),
        "title_raw": normalize_text(base_row.get("title_raw")),
        "publisher_canonical": normalize_text(base_row.get("publisher_canonical")),
        "category_raw": normalize_text(base_row.get("category_raw")),
        "query_title": query_title,
        "missing_reason": missing_reason,
        "candidate_titles": " | ".join([t for t in candidate_titles if t]),
    }


def build_progress_payload(
    last_processed_record_id: str,
    processed_total: int,
    stopped_reason: str,
) -> dict[str, Any]:
    next_start_record_id = ""
    current_id_int = safe_int(last_processed_record_id)
    if current_id_int is not None:
        next_start_record_id = str(current_id_int + 1)

    return {
        "last_processed_record_id": last_processed_record_id,
        "next_start_record_id": next_start_record_id,
        "processed_total": processed_total,
        "stopped_reason": stopped_reason,
    }


def should_skip_before_start(record_id: str, next_start_record_id: str) -> bool:
    if not record_id or not next_start_record_id:
        return False

    record_id_int = safe_int(record_id)
    next_start_record_id_int = safe_int(next_start_record_id)

    if record_id_int is not None and next_start_record_id_int is not None:
        return record_id_int < next_start_record_id_int

    return record_id < next_start_record_id


def build_query_candidates(row: dict[str, str]) -> list[str]:
    title_raw = normalize_text(row.get("query_title_raw"))
    title_normalized = normalize_text(row.get("query_title_normalized"))
    category_main = normalize_text(row.get("category_main"))

    suffixes = category_suffix_candidates(category_main)

    queries: list[str] = []
    seen: set[str] = set()

    def add_query(q: str) -> None:
        q = normalize_text(q)
        if not q or q in seen:
            return
        seen.add(q)
        queries.append(q)

    # 1. raw
    add_query(title_raw)

    # 2. raw + type
    for suffix in suffixes:
        add_query(f"{title_raw} {suffix}")

    # 3. normalized
    add_query(title_normalized)

    # 4. normalized + type
    for suffix in suffixes:
        add_query(f"{title_normalized} {suffix}")

    return queries


def run_search_round(
    session: requests.Session,
    logger: logging.Logger,
    row: dict[str, str],
    query_title: str,
) -> tuple[requests.Session, dict[str, Any]]:
    input_publisher = normalize_text(row.get("publisher_canonical"))
    input_category_main = normalize_text(row.get("category_main"))

    search_url = build_search_url(query_title)
    session, html_text = request_get_with_refresh(session, search_url, logger)
    candidates = parse_search_results(html_text)

    ranked = rank_search_candidates(
        query_title=query_title,
        query_publisher=input_publisher,
        candidates=candidates,
    )

    session, status, matched_row, detail_row, error_message, manual_titles = choose_best_candidate(
        session=session,
        logger=logger,
        query_title=query_title,
        input_publisher=input_publisher,
        input_category_main=input_category_main,
        ranked=ranked,
    )

    return session, {
        "query_title": query_title,
        "status": status,
        "matched_row": matched_row,
        "detail_row": detail_row,
        "error_message": error_message,
        "manual_titles": manual_titles,
    }


def main() -> None:
    logger = setup_logger()
    logger.info("Script started.")

    ensure_valid_storage_state(logger)

    input_rows = load_csv_rows(INPUT_CSV)
    enriched_rows = load_csv_rows(OUTPUT_CSV)
    missing_rows = load_csv_rows(MISSING_CSV)

    progress = load_progress()
    next_start_record_id = normalize_text(progress.get("next_start_record_id"))
    processed_total = int(progress.get("processed_total", 0) or 0)

    total_tw = sum(1 for row in input_rows if normalize_text(row.get("market_guess")) == "TW")
    logger.info("Total TW records to process: %s", total_tw)

    if next_start_record_id:
        logger.info("Resuming from record_id=%s", next_start_record_id)
    else:
        logger.info("Starting from the beginning")

    session = create_session(logger)
    processed_tw = 0

    for row in input_rows:
        record_id = normalize_text(row.get("record_id"))

        if should_skip_before_start(record_id, next_start_record_id):
            continue

        if processed_total >= MAX_RECORDS_PER_RUN and not next_start_record_id:
            break

        market_guess = normalize_text(row.get("market_guess"))
        if market_guess != "TW":
            processed_total += 1
            save_progress(build_progress_payload(record_id, processed_total, "running"))
            continue

        query_candidates = build_query_candidates(row)

        final_result: dict[str, Any] | None = None

        for query_title in query_candidates:
            if not query_title:
                continue

            try:
                session, result = run_search_round(
                    session=session,
                    logger=logger,
                    row=row,
                    query_title=query_title,
                )
                final_result = result

                if result["status"] == "matched":
                    break

            except Exception as exc:
                final_result = {
                    "query_title": query_title,
                    "status": "missing",
                    "matched_row": None,
                    "detail_row": None,
                    "error_message": normalize_text(exc) or "Unexpected error",
                    "manual_titles": [],
                }

        if final_result is None:
            final_result = {
                "query_title": "",
                "status": "missing",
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
        enriched_rows = append_or_replace_by_record_id(enriched_rows, output_row)
        save_csv_rows(OUTPUT_CSV, OUTPUT_FIELDNAMES, enriched_rows)

        if final_result["status"] != "matched":
            missing_row = build_missing_row(
                base_row=row,
                query_title=final_result["query_title"],
                missing_reason=final_result["error_message"] or "No acceptable Readmoo match",
                candidate_titles=final_result["manual_titles"],
            )
            missing_rows = append_or_replace_by_record_id(missing_rows, missing_row)
        else:
            missing_rows = remove_by_record_id(missing_rows, normalize_text(row.get("record_id")))

        if missing_rows:
            save_csv_rows(MISSING_CSV, MISSING_FIELDNAMES, missing_rows)
        elif MISSING_CSV.exists():
            MISSING_CSV.unlink()

        processed_total += 1
        processed_tw += 1

        if processed_tw % PROGRESS_LOG_INTERVAL == 0:
            logger.info("Progress: %s/%s", processed_tw, total_tw)

        save_progress(build_progress_payload(record_id, processed_total, "running"))
        random_sleep()

    last_record_id = normalize_text(input_rows[-1].get("record_id")) if input_rows else ""
    save_progress(build_progress_payload(last_record_id, processed_total, "completed"))

    logger.info("Saved Readmoo enriched rows to %s", OUTPUT_CSV)
    logger.info("Saved Readmoo missing rows to %s", MISSING_CSV)
    logger.info("Script finished.")


if __name__ == "__main__":
    main()