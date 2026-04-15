"""
translator.py — Sarvam AI translation (mayura:v1 model).

API: POST https://api.sarvam.ai/translate
Docs: https://docs.sarvam.ai

.env key:
    SARVAM_API_KEY=your-key

Note: We use the /translate endpoint (semantic translation), NOT /transliterate
(script conversion). Translation preserves meaning; transliteration only converts
the writing system.
"""

import logging
import os
from functools import lru_cache

import requests

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"

# ISO 639-1 → Sarvam language code
_ISO_TO_SARVAM: dict[str, str] = {
    "en": "en-IN",
    "hi": "hi-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "mr": "mr-IN",
    "bn": "bn-IN",
    "gu": "gu-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "pa": "pa-IN",
    "or": "od-IN",
}

ISO_TO_LANGUAGE_NAME: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
}

# Kept for compatibility with server.py tool schema
LANG_MAP: dict[str, str] = {
    "en": "eng_Latn",
    "hi": "hin_Deva",
    "ta": "tam_Taml",
    "te": "tel_Telu",
    "mr": "mar_Deva",
}


@lru_cache(maxsize=512)
def translate_text(text: str, source_lang: str, target_lang: str) -> str:
    """Translate *text* from *source_lang* to *target_lang* using Sarvam mayura:v1.

    Raises on API/network errors — the MCP tool handler surfaces the real message.
    """
    if not text or not text.strip():
        return text

    if source_lang == target_lang:
        return text

    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("SARVAM_API_KEY is not set in .env")

    src = _ISO_TO_SARVAM.get(source_lang, f"{source_lang}-IN")
    tgt = _ISO_TO_SARVAM.get(target_lang, f"{target_lang}-IN")

    response = requests.post(
        f"{SARVAM_BASE}/translate",
        headers={
            "api-subscription-key": api_key,
            "Content-Type": "application/json",
        },
        json={
            "input": text.strip(),
            "source_language_code": src,
            "target_language_code": tgt,
            "speaker_gender": "Male",
            "mode": "formal",
            "model": "mayura:v1",
            "enable_preprocessing": False,
        },
        timeout=15,
    )
    response.raise_for_status()

    translated = response.json()["translated_text"]
    logger.debug(
        "translate_text [%s→%s] '%s…' → '%s…'",
        source_lang, target_lang, text[:40], translated[:40],
    )
    return translated
