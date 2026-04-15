"""
voice_session.py — Server-side voice conversation orchestrator.

One VoiceSession per WebSocket connection. Manages the full loop:
    PCM stream → VAD → STT → Claude → TTS → send audio → wait "done" → repeat

WebSocket protocol
──────────────────
Client → Server  (JSON text frames):
    {"type": "start"}                    begin conversation
    {"type": "stop"}                     end conversation
    {"type": "done"}                     client finished playing TTS audio
    {"type": "text", "message": "..."}   text-mode turn (no STT/TTS)

Client → Server  (binary frames):
    Raw PCM-16 LE, 16 kHz, mono          audio chunks while listening

Server → Client  (JSON text frames):
    {"type": "state",      "state": "idle|listening|processing|speaking"}
    {"type": "transcript", "text": "...",  "lang": "hi"}
    {"type": "response",   "text": "...",  "lang": "hi", "translated": true}
    {"type": "audio",      "data": "<base64 WAV>"}
    {"type": "error",      "message": "..."}
"""

import array
import asyncio
import io
import json
import logging
import wave

from agentscope.message import Msg
from chatbot import apply_input_guardrail, apply_output_guardrail

logger = logging.getLogger(__name__)

# ── Audio constants ────────────────────────────────────────────────
SAMPLE_RATE  = 16_000   # Hz expected from AudioWorklet
SAMPLE_WIDTH = 2        # bytes per sample (int16)

# ── VAD thresholds ─────────────────────────────────────────────────
SPEECH_RMS     = 400    # int16 RMS above this   → speech detected
SILENCE_RMS    = 280    # int16 RMS below this   → silence
SILENCE_SECS   = 1.3    # seconds of silence after speech → end of turn
MIN_SPEECH_SEC = 0.5    # minimum speech length before VAD can end a turn


# ── Helpers ────────────────────────────────────────────────────────

def _rms(chunk: bytes) -> float:
    """Root-mean-square energy of a raw int16-LE PCM chunk."""
    n = len(chunk) - (len(chunk) % 2)
    if n < 2:
        return 0.0
    samples = array.array("h", chunk[:n])
    return (sum(s * s for s in samples) / len(samples)) ** 0.5


def _make_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw PCM-16 LE mono data in a WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


# ── Session ────────────────────────────────────────────────────────

class VoiceSession:
    """
    Owns the full conversation loop for one WebSocket client.

    The browser is a dumb audio terminal:
        - streams raw PCM-16 chunks (binary WS frames)
        - receives JSON state events + base64 WAV audio
        - signals playback completion with {"type": "done"}
    """

    def __init__(self, websocket, agent, lang_client,
                 supported_langs, iso_to_lang_name, lock, rails=None):
        self.ws              = websocket
        self.agent           = agent
        self.lang_client     = lang_client
        self.supported_langs = supported_langs
        self.iso_to_lang     = iso_to_lang_name
        self.lock            = lock
        self.rails           = rails

        # State machine
        self.state      = "idle"
        self.conv_mode  = False

        # VAD accumulators
        self._pcm_buf        = bytearray()
        self._speech_found   = False
        self._last_speech_t  = None   # event-loop time of last speech chunk
        self._pipeline_task  = None   # running STT→LLM→TTS task (at most one)

    # ── Public entry points ────────────────────────────────────────

    async def on_text(self, raw: str):
        try:
            data = json.loads(raw)
        except Exception:
            return

        t = data.get("type", "")

        if t == "start":
            self.conv_mode = True
            self._reset_vad()
            await self._set_state("listening")
            logger.info("[voice] conversation started")

        elif t == "stop":
            await self._end_conversation()

        elif t == "done":
            # Browser finished playing the last TTS audio → restart listening
            if self.conv_mode:
                self._reset_vad()
                await self._set_state("listening")
                logger.info("[voice] turn done — back to listening")

        elif t == "text":
            msg = data.get("message", "").strip()
            if msg:
                await self._text_turn(msg)

    async def on_binary(self, chunk: bytes):
        """Called for every PCM-16 binary frame while the client is streaming."""
        if self.state != "listening" or not self.conv_mode:
            return
        if self._pipeline_task and not self._pipeline_task.done():
            return   # pipeline still running — ignore stale audio

        self._pcm_buf.extend(chunk)

        rms = _rms(chunk)
        now = asyncio.get_event_loop().time()

        if rms >= SPEECH_RMS:
            self._speech_found  = True
            self._last_speech_t = now
        elif (
            self._speech_found
            and self._last_speech_t is not None
            and rms < SILENCE_RMS
            and (now - self._last_speech_t) >= SILENCE_SECS
        ):
            min_bytes = int(SAMPLE_RATE * SAMPLE_WIDTH * MIN_SPEECH_SEC)
            if len(self._pcm_buf) >= min_bytes:
                # ── End of speech detected ──
                pcm_data = bytes(self._pcm_buf)
                self._reset_vad()
                self.state = "processing"   # block further triggers immediately
                self._pipeline_task = asyncio.create_task(
                    self._voice_turn(pcm_data)
                )

    # ── Internal: state machine helpers ───────────────────────────

    async def _set_state(self, state: str):
        self.state = state
        await self._send({"type": "state", "state": state})

    async def _send(self, msg: dict):
        await self.ws.send_text(json.dumps(msg))

    def _reset_vad(self):
        self._pcm_buf.clear()
        self._speech_found  = False
        self._last_speech_t = None

    async def _end_conversation(self):
        self.conv_mode = False
        self._reset_vad()
        if self._pipeline_task and not self._pipeline_task.done():
            self._pipeline_task.cancel()
        await self._set_state("idle")
        logger.info("[voice] conversation ended")

    # ── Internal: pipeline ─────────────────────────────────────────

    async def _voice_turn(self, pcm_data: bytes):
        """Full STT → LLM → TTS pipeline for one voice turn."""
        await self._set_state("processing")
        loop = asyncio.get_event_loop()

        # ── 1. STT ───────────────────────────────────────────────
        import stt as _stt
        wav_bytes = _make_wav(pcm_data)
        try:
            stt_res = await loop.run_in_executor(
                None, _stt.speech_to_text, wav_bytes, "audio.wav"
            )
        except Exception as exc:
            logger.error("[voice] STT failed: %s", exc)
            await self._send({"type": "error", "message": f"Speech recognition failed: {exc}"})
            await self._maybe_restart()
            return

        transcript = stt_res["transcript"]
        detected   = stt_res["language"]
        logger.info("[voice] STT → '%s' [%s]", transcript[:60], detected)

        if not transcript:
            await self._maybe_restart()
            return

        await self._send({"type": "transcript", "text": transcript, "lang": detected})

        # ── 2. LLM ───────────────────────────────────────────────
        try:
            result = await self._run_pipeline(f"[Voice] {transcript}", detected)
        except Exception as exc:
            logger.error("[voice] LLM failed: %s", exc)
            await self._send({"type": "error", "message": "I couldn't process that. Please try again."})
            await self._maybe_restart()
            return

        await self._send({
            "type":       "response",
            "text":       result["response"],
            "lang":       result["lang"],
            "translated": result["translated"],
        })
        logger.info("[voice] LLM → '%s'", result["response"][:60])

        # ── 3. TTS ───────────────────────────────────────────────
        import tts as _tts
        tts_lang  = result["lang"] if result["lang"] in self.supported_langs else "en"
        audio_b64 = None
        try:
            audio_b64 = await loop.run_in_executor(
                None, _tts.text_to_speech, result["response"], tts_lang
            )
        except Exception as exc:
            logger.warning("[voice] TTS failed: %s", exc)

        if audio_b64:
            await self._send({"type": "audio", "data": audio_b64})
            await self._set_state("speaking")
            # Loop continues when client sends {"type": "done"}
        else:
            # No audio — loop immediately
            await self._maybe_restart()

    async def _text_turn(self, message: str):
        """Text-only turn — shares agent memory with voice turns."""
        prev = self.state
        await self._set_state("processing")
        try:
            result = await self._run_pipeline(message, "unknown")
        except Exception as exc:
            await self._send({"type": "error", "message": str(exc)})
            await self._set_state(prev)
            return
        await self._send({
            "type":       "response",
            "text":       result["response"],
            "lang":       result["lang"],
            "translated": result["translated"],
        })
        if self.conv_mode:
            self._reset_vad()
            await self._set_state("listening")
        else:
            await self._set_state("idle")

    async def _maybe_restart(self):
        """Go back to listening if still in conversation mode."""
        if self.conv_mode:
            self._reset_vad()
            await self._set_state("listening")
        else:
            await self._set_state("idle")

    # ── Internal: translate → Claude → translate ───────────────────

    async def _run_pipeline(self, user_input: str, detected: str) -> dict:
        if detected not in self.supported_langs and detected != "unknown":
            name = self.iso_to_lang.get(detected, detected.upper())
            return {
                "response":   (f"Sorry, I cannot understand {name}. "
                               "I support English, Hindi, Tamil, Telugu, and Marathi."),
                "lang":       detected,
                "translated": False,
            }

        english_input = user_input
        if detected not in {"en", "unknown"}:
            english_input = await self.lang_client.translate_text(user_input, detected, "en")

        # ── Input guardrail ───────────────────────────────────────────────────
        blocked = await apply_input_guardrail(self.rails, english_input)
        if blocked:
            logger.info("[voice] Input blocked by guardrails: %.60s", english_input)
            final = blocked
            if detected not in {"en", "unknown"}:
                final = await self.lang_client.translate_text(blocked, "en", detected)
            return {"response": final, "lang": detected, "translated": detected not in {"en", "unknown"}}

        # ── Agent ─────────────────────────────────────────────────────────────
        async with self.lock:
            msg      = Msg(name="user", content=english_input, role="user")
            response = await self.agent.reply(msg)
        english_response = response.get_text_content() or ""

        # ── Output guardrail ──────────────────────────────────────────────────
        english_response = await apply_output_guardrail(self.rails, english_input, english_response)

        final = english_response
        if detected not in {"en", "unknown"} and english_response:
            final = await self.lang_client.translate_text(english_response, "en", detected)

        return {
            "response":   final,
            "lang":       detected,
            "translated": detected not in {"en", "unknown"},
        }
