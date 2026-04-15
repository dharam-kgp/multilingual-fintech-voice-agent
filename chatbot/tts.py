"""
tts.py — Sarvam AI Text-to-Speech using bulbul:v3.

API: POST https://api.sarvam.ai/text-to-speech
Model: bulbul:v3  — 30+ voices, 2500 char limit, returns base64 WAV

.env key: SARVAM_API_KEY
"""

import logging
import os

import requests

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"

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

# Professional, clear voice for a finance bot (bulbul:v3 compatible)
_DEFAULT_SPEAKER = "anand"


def text_to_speech(text: str, lang: str = "en") -> str:
    """Convert *text* to speech using Sarvam bulbul:v3.

    Args:
        text: The response text to speak (max 2500 chars).
        lang: ISO 639-1 language code (e.g. "hi", "en").

    Returns:
        Base64-encoded WAV audio string.

    Raises on API/network errors.
    """
    if not text or not text.strip():
        raise ValueError("Empty text for TTS")

    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("SARVAM_API_KEY is not set in .env")

    target_lang = _ISO_TO_SARVAM.get(lang, "en-IN")
    # Truncate to bulbul:v3 limit
    text = text[:2500].strip()

    response = requests.post(
        f"{SARVAM_BASE}/text-to-speech",
        headers={
            "api-subscription-key": api_key,
            "Content-Type": "application/json",
        },
        json={
            "text": text,
            "target_language_code": target_lang,
            "speaker": "shubh",   # bulbul:v3 default — clear, professional, multilingual
            "model": "bulbul:v3",
            "speech_sample_rate": "16000",
            "output_audio_codec": "wav",
            "pace": 1.0,
            "temperature": 0.5,
        },
        timeout=30,
    )
    if not response.ok:
        try:
            err_body = response.json()
        except Exception:
            err_body = response.text
        raise RuntimeError(f"Sarvam TTS {response.status_code}: {err_body}")

    audios = response.json().get("audios", [])
    if not audios:
        raise ValueError("No audio in Sarvam TTS response")

    logger.info("TTS ok [bulbul:v3/shubh] %s→%s %d chars", lang, target_lang, len(text))
    return audios[0]
