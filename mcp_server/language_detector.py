"""
language_detector.py — Sarvam AI language identification.

API: POST https://api.sarvam.ai/text-lid
Docs: https://docs.sarvam.ai

.env key:
    SARVAM_API_KEY=your-key
"""

import logging
import os
import requests

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"

# Sarvam returns codes like "hi-IN" — map them to plain ISO 639-1
_SARVAM_TO_ISO: dict[str, str] = {
    "hi-IN": "hi",
    "en-IN": "en",
    "ta-IN": "ta",
    "te-IN": "te",
    "mr-IN": "mr",
    "bn-IN": "bn",
    "gu-IN": "gu",
    "kn-IN": "kn",
    "ml-IN": "ml",
    "pa-IN": "pa",
    "od-IN": "or",
}


def detect_language(text: str) -> str:
    """Return ISO 639-1 code for the language of *text*.

    Raises on API errors — the MCP tool handler surfaces the real message.
    Returns ``"unknown"`` only for very short inputs.
    """
    if not text or not text.strip():
        return "en"

    if len(text.strip()) < 3:
        return "unknown"

    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("SARVAM_API_KEY is not set in .env")

    response = requests.post(
        f"{SARVAM_BASE}/text-lid",
        headers={
            "api-subscription-key": api_key,
            "Content-Type": "application/json",
        },
        json={"input": text.strip()[:1000]},
        timeout=10,
    )
    response.raise_for_status()

    sarvam_code = response.json().get("language_code", "en-IN")
    iso_code = _SARVAM_TO_ISO.get(sarvam_code, sarvam_code.split("-")[0])
    logger.debug("detect_language('%s…') → %s (raw: %s)", text[:40], iso_code, sarvam_code)
    return iso_code
