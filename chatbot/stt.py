"""
stt.py — Sarvam AI Speech-to-Text using saaras:v3.

API: POST https://api.sarvam.ai/speech-to-text  (multipart/form-data)
Model: saaras:v3  — supports 23 languages, auto-detection via language_code=unknown

.env key: SARVAM_API_KEY
"""

import logging
import os

import requests

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"

_SARVAM_TO_ISO: dict[str, str] = {
    "hi-IN": "hi", "en-IN": "en", "ta-IN": "ta",
    "te-IN": "te", "mr-IN": "mr", "bn-IN": "bn",
    "gu-IN": "gu", "kn-IN": "kn", "ml-IN": "ml",
    "pa-IN": "pa", "od-IN": "or",
}

# MIME type by file extension
_EXT_TO_MIME: dict[str, str] = {
    "webm": "audio/webm",
    "mp4":  "audio/mp4",
    "m4a":  "audio/mp4",
    "wav":  "audio/wav",
    "mp3":  "audio/mpeg",
    "ogg":  "audio/ogg",
    "flac": "audio/flac",
    "aac":  "audio/aac",
}


def speech_to_text(audio_bytes: bytes, filename: str = "audio.webm") -> dict:
    """Transcribe *audio_bytes* using Sarvam saaras:v3.

    Returns:
        {
          "transcript":       str   — transcribed text
          "language":         str   — ISO 639-1 code (e.g. "hi")
          "sarvam_lang_code": str   — raw Sarvam code (e.g. "hi-IN")
        }

    Raises on API/network errors.
    """
    api_key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("SARVAM_API_KEY is not set in .env")

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "webm"
    content_type = _EXT_TO_MIME.get(ext, "audio/webm")

    response = requests.post(
        f"{SARVAM_BASE}/speech-to-text",
        headers={"api-subscription-key": api_key},
        files={"file": (filename, audio_bytes, content_type)},
        data={
            "model": "saaras:v3",
            "mode": "transcribe",
            "language_code": "unknown",  # auto-detect
        },
        timeout=30,
    )
    if not response.ok:
        try:
            err_body = response.json()
        except Exception:
            err_body = response.text
        raise RuntimeError(f"Sarvam STT {response.status_code}: {err_body}")
    data = response.json()

    sarvam_code = data.get("language_code") or "en-IN"
    iso_code = _SARVAM_TO_ISO.get(
        sarvam_code,
        sarvam_code.split("-")[0] if "-" in sarvam_code else "en",
    )

    transcript = (data.get("transcript") or "").strip()
    logger.debug("STT [%s] '%s…'", iso_code, transcript[:60])

    return {
        "transcript": transcript,
        "language": iso_code,
        "sarvam_lang_code": sarvam_code,
    }
