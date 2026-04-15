"""
scraper.py — One-shot demo fintech knowledge base builder.

Run from the project root:
    python mcp_server/knowledge/scraper.py

Scrapes demo product pages, chunks the text, embeds with
sentence-transformers all-MiniLM-L6-v2, and saves to:
    mcp_server/knowledge/knowledge_store.pkl
    mcp_server/knowledge/knowledge_store_meta.json
"""

import hashlib
import json
import logging
import pickle
import re
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import numpy as np
import requests
from bs4 import BeautifulSoup
from sentence_transformers import SentenceTransformer

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

SEED_URLS = [
    "https://demo-fintech.example.com/gold-loan",
    "https://demo-fintech.example.com/personal-loan",
    "https://demo-fintech.example.com/business-loan",
    "https://demo-fintech.example.com/home-loan",
    "https://demo-fintech.example.com/gold-loan/eligibility",
    "https://demo-fintech.example.com/personal-loan/eligibility",
    "https://demo-fintech.example.com/gold-loan/documents-required",
    "https://demo-fintech.example.com/personal-loan/documents-required",
    "https://demo-fintech.example.com/interest-rates",
    "https://demo-fintech.example.com/faqs",
    "https://demo-fintech.example.com/about-us",
    "https://demo-fintech.example.com/microfinance",
    "https://demo-fintech.example.com/gold-loan/repayment",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

OUT_DIR = Path(__file__).parent
STORE_PATH = OUT_DIR / "knowledge_store.pkl"
META_PATH = OUT_DIR / "knowledge_store_meta.json"

MIN_CHUNK_TOKENS = 40   # ~30 words
MAX_CHUNK_TOKENS = 400  # ~300 words
REQUEST_DELAY = 1.0     # seconds between requests


# ---------------------------------------------------------------------------
# robots.txt check
# ---------------------------------------------------------------------------

def check_robots(base_url: str) -> urllib.robotparser.RobotFileParser:
    rp = urllib.robotparser.RobotFileParser()
    robots_url = urljoin(base_url, "/robots.txt")
    try:
        rp.set_url(robots_url)
        rp.read()
        logger.info("robots.txt fetched from %s", robots_url)
    except Exception as exc:
        logger.warning("Could not fetch robots.txt: %s — continuing anyway", exc)
    return rp


# ---------------------------------------------------------------------------
# URL → category
# ---------------------------------------------------------------------------

def _category(url: str) -> str:
    path = urlparse(url).path.lower()
    if "gold-loan" in path:
        return "gold_loan"
    if "personal-loan" in path:
        return "personal_loan"
    if "business-loan" in path:
        return "business_loan"
    if "home-loan" in path:
        return "home_loan"
    if "interest-rate" in path:
        return "interest_rates"
    if "faq" in path:
        return "faqs"
    if "about" in path:
        return "company_info"
    if "microfinance" in path:
        return "microfinance"
    return "general"


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------

_NOISE_TAGS = {"script", "style", "noscript", "iframe", "svg", "nav", "footer", "header"}
_NOISE_CLASSES = re.compile(
    r"(nav|navbar|footer|header|sidebar|breadcrumb|cookie|popup|modal|"
    r"menu|social|share|advertisement|banner)",
    re.I,
)


def scrape_page(url: str) -> dict | None:
    """Fetch and parse one page. Returns structured dict or None on failure."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("Failed to fetch %s: %s", url, exc)
        return None

    soup = BeautifulSoup(resp.text, "lxml")

    # Remove noise elements safely — collect first, then decompose
    # (decomposing while iterating can orphan child references)
    to_remove = []
    for tag in soup.find_all(True):
        if tag.name in _NOISE_TAGS:
            to_remove.append(tag)
            continue
        cls = " ".join(tag.get("class") or [])
        if _NOISE_CLASSES.search(cls):
            to_remove.append(tag)

    for tag in to_remove:
        try:
            tag.decompose()
        except Exception:
            pass

    title = soup.find("title")
    title_text = title.get_text(strip=True) if title else ""

    # Extract paragraphs with their nearest heading context
    sections: list[dict] = []
    current_heading = title_text

    for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        try:
            text = tag.get_text(separator=" ", strip=True)
        except Exception:
            continue
        if not text or len(text) < 20:
            continue
        if tag.name in {"h1", "h2", "h3"}:
            current_heading = text
        else:
            sections.append({"heading": current_heading, "text": text})

    return {
        "url": url,
        "title": title_text,
        "category": _category(url),
        "sections": sections,
    }


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def _token_estimate(text: str) -> int:
    """Rough token count: ~1.3 tokens per word."""
    return int(len(text.split()) * 1.3)


def chunk_page(scraped: dict) -> list[dict]:
    """Merge paragraph sections into 250–400 token chunks."""
    chunks: list[dict] = []
    url = scraped["url"]
    url_hash = hashlib.md5(url.encode()).hexdigest()[:8]

    buffer_texts: list[str] = []
    buffer_heading = scraped["title"]
    buffer_tokens = 0

    def flush(idx_ref: list):
        nonlocal buffer_texts, buffer_heading, buffer_tokens
        if not buffer_texts:
            return
        combined = " ".join(buffer_texts)
        chunks.append({
            "id": f"demo_{url_hash}_{idx_ref[0]}",
            "url": url,
            "category": scraped["category"],
            "section": buffer_heading,
            "text": combined,
        })
        idx_ref[0] += 1
        buffer_texts = []
        buffer_tokens = 0

    idx_ref = [0]
    for sec in scraped["sections"]:
        heading = sec["heading"]
        text = sec["text"]
        t = _token_estimate(text)

        # If heading changes and buffer is big enough, flush first
        if heading != buffer_heading and buffer_tokens >= MIN_CHUNK_TOKENS:
            flush(idx_ref)
            buffer_heading = heading

        if buffer_tokens + t > MAX_CHUNK_TOKENS and buffer_tokens >= MIN_CHUNK_TOKENS:
            flush(idx_ref)
            buffer_heading = heading

        buffer_texts.append(text)
        buffer_tokens += t
        if heading != buffer_heading:
            buffer_heading = heading

    flush(idx_ref)
    return chunks


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    rp = check_robots("https://demo-fintech.example.com")

    all_chunks: list[dict] = []
    scraped_count = 0

    for url in SEED_URLS:
        if not rp.can_fetch("*", url):
            logger.warning("robots.txt disallows %s — skipping", url)
            continue

        logger.info("Scraping %s …", url)
        page = scrape_page(url)
        if page and page["sections"]:
            chunks = chunk_page(page)
            all_chunks.extend(chunks)
            scraped_count += 1
            logger.info("  → %d sections → %d chunks", len(page["sections"]), len(chunks))
        else:
            logger.warning("  → No content extracted")

        time.sleep(REQUEST_DELAY)

    if not all_chunks:
        logger.error("No chunks collected — aborting.")
        return

    logger.info("Embedding %d chunks…", len(all_chunks))
    model = SentenceTransformer("all-MiniLM-L6-v2")
    texts = [c["text"] for c in all_chunks]
    embeddings = model.encode(
        texts,
        batch_size=32,
        show_progress_bar=True,
        normalize_embeddings=True,
    ).astype(np.float32)

    # Save pickle
    with open(STORE_PATH, "wb") as f:
        pickle.dump({"chunks": all_chunks, "embeddings": embeddings}, f, protocol=4)
    logger.info("Saved %s", STORE_PATH)

    # Save human-readable metadata
    meta = {
        "total_chunks": len(all_chunks),
        "scraped_pages": scraped_count,
        "embedding_shape": list(embeddings.shape),
        "model": "all-MiniLM-L6-v2",
        "categories": sorted({c["category"] for c in all_chunks}),
        "urls": sorted({c["url"] for c in all_chunks}),
    }
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    logger.info("Saved %s", META_PATH)

    print(
        f"\nDone! Scraped {scraped_count} pages, {len(all_chunks)} chunks, "
        f"embeddings shape {embeddings.shape}."
    )
    print(f"Store: {STORE_PATH}")


if __name__ == "__main__":
    main()
