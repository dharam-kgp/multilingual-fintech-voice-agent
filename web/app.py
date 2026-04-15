"""
app.py — FastAPI web server for LoanFintech AI chatbot.

Run (from project root):
    uvicorn web.app:app --host 0.0.0.0 --port 7860 --reload

Endpoints
─────────
GET  /              → chat UI (index.html)
GET  /health        → {"status": "ok"}
GET  /test          → Sarvam smoke-test
GET  /pcm-processor.js  → AudioWorklet processor served to browser
WS   /ws            → text chat
WS   /ws/voice      → voice conversation (server-orchestrated loop)
"""

import asyncio
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / "chatbot" / ".env", override=True)

logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger(__name__)

sys.path.insert(0, str(Path(__file__).parent.parent / "chatbot"))
sys.path.insert(0, str(Path(__file__).parent))

from agentscope.message import Msg
from chatbot import (
    LangServiceClient,
    SUPPORTED_LANGS,
    ISO_TO_LANGUAGE_NAME,
    MCP_SERVER_URL,
    build_agent_with_guardrails,
    apply_input_guardrail,
    apply_output_guardrail,
)

from voice_session import VoiceSession

# ---------------------------------------------------------------------------
# Global agent state — shared across all sessions (conversation memory)
# ---------------------------------------------------------------------------

_agent      = None
_rails      = None   # NeMo Guardrails (None if unavailable)
_lang_client = None
_lock       = asyncio.Lock()   # serialise Claude calls


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _agent, _rails, _lang_client

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        logger.error("ANTHROPIC_API_KEY not set — edit chatbot/.env")
        sys.exit(1)

    logger.info("Connecting to MCP server at %s …", MCP_SERVER_URL)
    try:
        _agent, _rails = await build_agent_with_guardrails(api_key)
        _lang_client   = LangServiceClient(MCP_SERVER_URL)
    except Exception as exc:
        logger.error("Startup failed: %s", exc)
        sys.exit(1)

    logger.info("Agent ready — %d tools loaded.", len(_agent.toolkit.tools))
    logger.info("Guardrails: %s", "enabled" if _rails is not None else "disabled")

    print("\n[startup] Testing Sarvam language API…")
    try:
        test_lang = await _lang_client.detect_language("नमस्ते")
        print(f"[startup] detect_language → '{test_lang}'")
        if test_lang not in {"en", "unknown"}:
            tx = await _lang_client.translate_text("नमस्ते", test_lang, "en")
            print(f"[startup] translate → '{tx}'")
        else:
            print("[startup] WARNING: detection fallback — check SARVAM_API_KEY")
    except Exception as exc:
        print(f"[startup] Sarvam smoke-test failed: {exc}")
    print()

    yield
    logger.info("Server shutting down.")


app = FastAPI(lifespan=lifespan)

# ---------------------------------------------------------------------------
# AudioWorklet processor — served as a JS file so the browser can load it
# ---------------------------------------------------------------------------

_PCM_PROCESSOR_JS = r"""
/**
 * pcm-processor.js  — AudioWorklet that converts float32 mic samples to
 * PCM-16 LE and posts them to the main thread.
 *
 * The main thread opens a WebSocket and forwards the ArrayBuffers as
 * binary frames to the server's VoiceSession.
 */
class PCMProcessor extends AudioWorkletProcessor {
  constructor () {
    super();
    this._buf = [];
    this._chunkSamples = 1024; // ~64 ms at 16 kHz  (balance latency vs overhead)
  }

  process (inputs) {
    const ch = inputs[0]?.[0];
    if (!ch) return true;

    for (let i = 0; i < ch.length; i++) this._buf.push(ch[i]);

    while (this._buf.length >= this._chunkSamples) {
      const floats = this._buf.splice(0, this._chunkSamples);
      const pcm16  = new Int16Array(this._chunkSamples);
      for (let i = 0; i < this._chunkSamples; i++) {
        pcm16[i] = Math.max(-32768, Math.min(32767, Math.round(floats[i] * 32768)));
      }
      this.port.postMessage(pcm16.buffer, [pcm16.buffer]);
    }
    return true;
  }
}

registerProcessor('pcm-processor', PCMProcessor);
"""


@app.get("/pcm-processor.js", include_in_schema=False)
async def pcm_processor_js():
    return Response(content=_PCM_PROCESSOR_JS, media_type="application/javascript")


# ---------------------------------------------------------------------------
# Static HTML
# ---------------------------------------------------------------------------

_HTML = Path(__file__).parent / "index.html"


@app.get("/")
async def index():
    return HTMLResponse(_HTML.read_text(encoding="utf-8"))


@app.get("/health")
async def health():
    return {"status": "ok", "agent": _agent is not None}


@app.get("/test")
async def test_lang():
    try:
        lang  = await _lang_client.detect_language("नमस्ते, मुझे लोन चाहिए")
        eng   = await _lang_client.translate_text("नमस्ते, मुझे लोन चाहिए", lang, "en") if lang not in {"en","unknown"} else "—"
        hindi = await _lang_client.translate_text("Your loan balance is ₹50,000.", "en", "hi")
        return {"detected": lang, "hi_to_en": eng, "en_to_hi": hindi, "status": "ok"}
    except Exception as exc:
        return {"status": "error", "detail": str(exc)}


# ---------------------------------------------------------------------------
# /ws  — text chat (detect lang → Claude → translate back)
# ---------------------------------------------------------------------------

@app.websocket("/ws")
async def ws_text(websocket: WebSocket):
    await websocket.accept()
    logger.info("Text client connected.")
    try:
        while True:
            raw  = await websocket.receive_text()
            data = json.loads(raw)
            user_input = data.get("message", "").strip()
            if not user_input:
                continue

            async with _lock:
                result = await _text_pipeline(user_input)

            await websocket.send_text(json.dumps(result))

    except WebSocketDisconnect:
        logger.info("Text client disconnected.")
    except Exception as exc:
        logger.error("Text WS error: %s", exc)
        try:
            await websocket.send_text(json.dumps({"error": "Something went wrong."}))
        except Exception:
            pass


async def _text_pipeline(user_input: str) -> dict:
    detected = await _lang_client.detect_language(user_input)
    return await _run_pipeline(user_input, detected)


async def _run_pipeline(user_input: str, detected: str) -> dict:
    """translate → guardrail-in → Claude → guardrail-out → translate back."""
    if detected not in SUPPORTED_LANGS and detected != "unknown":
        name = ISO_TO_LANGUAGE_NAME.get(detected, detected.upper())
        return {
            "response":   (f"Sorry, I cannot understand {name}. "
                           "I support English, Hindi, Tamil, Telugu, and Marathi."),
            "lang":       detected,
            "translated": False,
        }

    english_input = user_input
    if detected not in {"en", "unknown"}:
        english_input = await _lang_client.translate_text(user_input, detected, "en")

    # ── Input guardrail ───────────────────────────────────────────────────────
    blocked = await apply_input_guardrail(_rails, english_input)
    if blocked:
        logger.info("Input blocked by guardrails: %.60s", english_input)
        final = blocked
        if detected not in {"en", "unknown"}:
            final = await _lang_client.translate_text(blocked, "en", detected)
        return {"response": final, "lang": detected, "translated": detected not in {"en", "unknown"}}

    # ── Agent (ReAct + tools) ─────────────────────────────────────────────────
    msg      = Msg(name="user", content=english_input, role="user")
    response = await _agent.reply(msg)
    english_response = response.get_text_content() or ""

    # ── Output guardrail ──────────────────────────────────────────────────────
    english_response = await apply_output_guardrail(_rails, english_input, english_response)

    final = english_response
    if detected not in {"en", "unknown"} and english_response:
        final = await _lang_client.translate_text(english_response, "en", detected)

    return {
        "response":   final,
        "lang":       detected,
        "translated": detected not in {"en", "unknown"},
    }


# ---------------------------------------------------------------------------
# /ws/voice — server-orchestrated voice conversation
#
#  The VoiceSession class (voice_session.py) owns the entire state machine:
#    PCM stream → VAD → STT → Claude → TTS → audio → wait "done" → loop
#
#  This endpoint is just a thin dispatcher.
# ---------------------------------------------------------------------------

@app.websocket("/ws/voice")
async def ws_voice(websocket: WebSocket):
    await websocket.accept()
    logger.info("Voice client connected.")

    session = VoiceSession(
        websocket    = websocket,
        agent        = _agent,
        lang_client  = _lang_client,
        supported_langs   = SUPPORTED_LANGS,
        iso_to_lang_name  = ISO_TO_LANGUAGE_NAME,
        lock         = _lock,
        rails        = _rails,
    )

    try:
        while True:
            msg = await websocket.receive()
            if "text" in msg:
                await session.on_text(msg["text"])
            elif "bytes" in msg:
                await session.on_binary(msg["bytes"])

    except WebSocketDisconnect:
        logger.info("Voice client disconnected.")
    except Exception as exc:
        logger.error("Voice WS error: %s", exc)
