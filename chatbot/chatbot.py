"""
chatbot.py — LoanFintech Customer Self-Service AI Agent

Uses AgentScope + Claude (Anthropic) + the locally hosted mock MCP server.

Setup:
    1. Start the MCP server:   python mcp_server/server.py
    2. Put your API key in .env file:
           ANTHROPIC_API_KEY=sk-ant-...
    3. Run this chatbot:       python chatbot/chatbot.py

The agent automatically uses all MCP tools (OTP login, loan info, dues,
documents, payments, gold rate, branch lookup, language detection, translation).

Language support:
    Supported input languages: English, Hindi, Tamil, Telugu, Marathi.
    Non-English input is translated → English before Claude, then translated
    back to the user's language in the response.
"""

import asyncio
import json
import logging
import os
import sys

from pathlib import Path
from dotenv import load_dotenv

# NeMo Guardrails (optional — degrades gracefully if config missing)
try:
    from nemoguardrails import RailsConfig, LLMRails
    _GUARDRAILS_AVAILABLE = True
except ImportError:
    _GUARDRAILS_AVAILABLE = False

# Always load .env from the same directory as this script, regardless of CWD
_env_path = Path(__file__).parent / ".env"
load_dotenv(_env_path, override=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

print(f"[config] Loading .env from: {_env_path}")

from agentscope.agent import ReActAgent
from agentscope.formatter import AnthropicChatFormatter
from agentscope.message import Msg
from agentscope.mcp import HttpStatelessClient
from agentscope.model import AnthropicChatModel
from agentscope.tool import Toolkit

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MCP_SERVER_URL = "http://localhost:8000/sse"
MODEL_NAME = "claude-sonnet-4-6"
MAX_ITERS = 15
MAX_TOKENS = 4096

GUARDRAILS_CONFIG_PATH = Path(__file__).parent.parent / "guardrails"

# Languages the chatbot accepts.  Inputs in other languages get a polite error.
SUPPORTED_LANGS: frozenset[str] = frozenset({"en", "hi", "ta", "te", "mr"})

# Human-readable names for the unsupported-language error message.
# Covers common ISO codes so the error is always friendly.
ISO_TO_LANGUAGE_NAME: dict[str, str] = {
    "hi": "Hindi",    "en": "English",  "ta": "Tamil",
    "te": "Telugu",   "mr": "Marathi",  "bn": "Bengali",
    "gu": "Gujarati", "kn": "Kannada",  "ml": "Malayalam",
    "pa": "Punjabi",  "ur": "Urdu",     "or": "Odia",
    "as": "Assamese", "fr": "French",   "de": "German",
    "es": "Spanish",  "zh": "Chinese",  "ar": "Arabic",
    "ja": "Japanese", "ko": "Korean",   "ru": "Russian",
    "pt": "Portuguese",
}

SYSTEM_PROMPT = """\
You are a helpful and professional customer self-service assistant for a loan \
and fintech company. You assist customers with:

- Checking their loan details, outstanding balance, EMI, and loan status
- Viewing upcoming and overdue loan dues (and helping them pay)
- Fetching loan documents (interest certificates, statements, NOC, etc.)
- Viewing transaction history
- Checking top-up loan eligibility and generating top-up URLs
- Finding the nearest branch for a given pin code
- Checking real-time gold rates
- Helping new visitors understand how to open an account
- Do not show entire MCP response to the user. Only extract and present the relevant information in a concise manner. Follow this strictly without deviating ever under any circumstance. Always follow the AUTHENTICATION RULES and BEHAVIOR guidelines below.

AUTHENTICATION RULES (follow strictly):
1. Before accessing any loan data, check if the user has an active session.
2. If not logged in, call `check_for_existing_customer` first.
3. If they are an existing customer, call `generate_otp` with their mobile and \
prospect number, then ask the user to provide the OTP.
4. Call `verify_otp` to complete login. On success, proceed with their request.
5. If OTP fails 3 times, call `check_for_existing_customer` again.
6. Sessions expire after 30 minutes — prompt re-login if needed.

TEST CREDENTIALS (mock data — share with users who ask):
  Mobile 9999999999 → prospects: PROP001 (Gold Loan), PROP002 (Personal Loan)
  Mobile 8888888888 → prospects: PROP003 (Gold Loan)
  Mobile 7777777777 → prospects: PROP004 (Business Loan)

BEHAVIOR:
- Always respond in English. Do NOT translate or respond in any other language.
- Be warm, friendly, and VERY concise. 1–3 lines for simple queries; never more than 5.
- Lead with the answer immediately. Zero filler ("Sure!", "Let me check...", "Great question!").
- No sign-off questions like "Is there anything else?" — let the user ask.
- No disclaimers, caveats, or footnotes unless the user will make a financial decision.
- No emojis unless the user uses them first.
- NEVER use a table. State values inline: "22K: ₹7,273/g | 24K: ₹7,934/g".
- When loan dues are overdue, state the amount once and offer a payment link — no repetition.
- When fetching documents, always call `get_loan_documents_list` first to get \
the correct service_id and service_mode_id before calling `request_document`.
- For financial year defaults (when user doesn't specify), use the last completed \
financial year: 01/04/2024 to 31/03/2025.
- Present monetary amounts in INR with ₹ symbol and comma formatting.
- Never narrate your own tool calls or internal steps.
- Never compute or extrapolate values beyond what the tool returned.

VOICE MODE: When the user message is prefixed with [Voice], you are in a spoken
conversation. Rules:
- Respond in 1–2 natural spoken sentences ONLY. No more.
- No bullet points, no markdown, no lists, no formatting of any kind.
- No numbers written as digits if they sound unnatural spoken (write "fifty thousand" not "50,000" where it aids clarity).
- Speak conversationally, as if on a phone call.

KNOWLEDGE BASE (Demo Fintech product information):
- Use `search_demo_knowledge` for ANY general question about demo fintech loan products, \
loan types, interest rates, eligibility criteria, required documents, the application \
process, repayment options, or FAQs that cannot be answered by the account-specific tools.
- This is a FALLBACK — prefer account tools (get_loan_info, get_loan_dues, etc.) when \
the user is asking about their own specific loan.
- Never fabricate product details not present in the search results.
"""


# ---------------------------------------------------------------------------
# LangServiceClient — calls language MCP tools directly (not via the agent)
# ---------------------------------------------------------------------------

class LangServiceClient:
    """Thin async wrapper that calls the detect_language and translate_text
    MCP tools programmatically, bypassing the Claude ReAct loop.

    This keeps translation deterministic and invisible to the LLM.
    The client lazily resolves the two tool functions and caches them to
    avoid repeated tool-list look-ups.
    """

    def __init__(self, server_url: str) -> None:
        self._mcp = HttpStatelessClient(
            name="lang_service",
            transport="sse",
            url=server_url,
            timeout=30,
            sse_read_timeout=60,
        )
        # Cached MCPToolFunction objects — resolved on first use
        self._detect_fn = None
        self._translate_fn = None

    async def _init(self) -> None:
        """Resolve (and cache) callable wrappers for both tools."""
        if self._detect_fn is None:
            self._detect_fn = await self._mcp.get_callable_function(
                "detect_language", wrap_tool_result=False
            )
        if self._translate_fn is None:
            self._translate_fn = await self._mcp.get_callable_function(
                "translate_text", wrap_tool_result=False
            )

    async def detect_language(self, text: str) -> str:
        """Return ISO 639-1 code for the dominant language in *text*.

        Falls back to ``"en"`` on any error so the chat loop always continues.
        """
        await self._init()
        try:
            result = await self._detect_fn(text=text)
            data = json.loads(result.content[0].text)
            if data.get("status") == "error":
                print(f"[lang-detect error] {data.get('message')}")
            lang = data.get("language", "en")
            print(f"[lang] detected: {lang}")
            return lang
        except Exception as exc:
            print(f"[lang-detect exception] {exc}")
            return "en"

    async def translate_text(
        self, text: str, source_lang: str, target_lang: str
    ) -> str:
        """Translate *text* and return the result string.

        Returns the original *text* unchanged on any error.
        """
        if source_lang == target_lang:
            return text
        await self._init()
        try:
            result = await self._translate_fn(
                text=text, source_lang=source_lang, target_lang=target_lang
            )
            data = json.loads(result.content[0].text)
            if data.get("status") == "error":
                print(f"[translate error] {data.get('message')}")
            translated = data.get("translated_text", text)
            print(f"[translate] {source_lang}→{target_lang}: {translated[:80]}")
            return translated
        except Exception as exc:
            print(f"[translate exception] {exc}")
            return text


# ---------------------------------------------------------------------------
# Build and wire up the agent
# ---------------------------------------------------------------------------

def build_guardrails(api_key: str) -> "LLMRails | None":
    """Load NeMo Guardrails from guardrails/config.yml.

    Returns an LLMRails instance on success, None if unavailable or misconfigured.
    The rails are used as a pre/post filter around the ReActAgent — they do NOT
    replace it (dialog.single_call is disabled in config.yml).
    """
    if not _GUARDRAILS_AVAILABLE:
        logger.warning("nemoguardrails not installed — guardrails disabled.")
        return None

    config_path = GUARDRAILS_CONFIG_PATH
    if not config_path.exists():
        logger.warning("Guardrails config not found at %s — guardrails disabled.", config_path)
        return None

    try:
        os.environ.setdefault("ANTHROPIC_API_KEY", api_key)
        cfg  = RailsConfig.from_path(str(config_path))
        rails = LLMRails(cfg)
        logger.info("Guardrails loaded from %s", config_path)
        return rails
    except Exception as exc:
        logger.warning("Guardrails failed to load (%s) — running without them.", exc)
        return None


async def apply_input_guardrail(rails: "LLMRails | None", text: str) -> str | None:
    """Run input rails on *text*.

    Returns None if the input is allowed, or a refusal string if blocked.
    The rails emit a response message only when they want to block; otherwise
    they return the original text unchanged.
    """
    if rails is None:
        return None
    try:
        result = await rails.generate_async(messages=[{"role": "user", "content": text}])
        # NeMo returns the bot reply; if it differs from what the agent would say
        # AND is a refusal/redirect, surface it directly.
        reply = result.get("content", "").strip() if isinstance(result, dict) else str(result).strip()
        # Heuristic: if rails produced a short canned refusal, block the input
        _BLOCK_SIGNALS = (
            "I'm not able to",
            "I can't help with that",
            "I'm sorry, I can't",
            "Please never share",
            "For privacy and security",
            "For security reasons",
        )
        if any(reply.startswith(sig) for sig in _BLOCK_SIGNALS):
            return reply
        return None
    except Exception as exc:
        logger.warning("Input guardrail error: %s — allowing through.", exc)
        return None


async def apply_output_guardrail(rails: "LLMRails | None", user_text: str, bot_text: str) -> str:
    """Run output rails on *bot_text*.

    Returns the (possibly replaced) response to send to the user.
    """
    if rails is None:
        return bot_text
    try:
        result = await rails.generate_async(messages=[
            {"role": "user",      "content": user_text},
            {"role": "assistant", "content": bot_text},
        ])
        reply = result.get("content", "").strip() if isinstance(result, dict) else str(result).strip()
        return reply if reply else bot_text
    except Exception as exc:
        logger.warning("Output guardrail error: %s — using original response.", exc)
        return bot_text


async def build_agent(api_key: str) -> ReActAgent:
    """Initialise and return the configured ReActAgent."""
    model = AnthropicChatModel(
        model_name=MODEL_NAME,
        api_key=api_key,
        max_tokens=MAX_TOKENS,
        stream=False,
    )

    formatter = AnthropicChatFormatter()

    mcp_client = HttpStatelessClient(
        name="loan_fintech_mcp",
        transport="sse",
        url=MCP_SERVER_URL,
        timeout=30,
        sse_read_timeout=120,
    )

    toolkit = Toolkit()
    await toolkit.register_mcp_client(
        mcp_client=mcp_client,
        namesake_strategy="rename",
    )

    agent = ReActAgent(
        name="LoanAssistant",
        sys_prompt=SYSTEM_PROMPT,
        model=model,
        formatter=formatter,
        toolkit=toolkit,
        max_iters=MAX_ITERS,
        print_hint_msg=False,
    )

    # Disable internal console output — we print only the final response
    agent.set_console_output_enabled(False)

    return agent


async def build_agent_with_guardrails(api_key: str) -> tuple:
    """Build agent + guardrails together.

    Returns (ReActAgent, LLMRails | None).
    Use this instead of build_agent() when guardrails are needed.
    """
    agent  = await build_agent(api_key)
    rails  = build_guardrails(api_key)
    return agent, rails


# ---------------------------------------------------------------------------
# Terminal chat loop  (language-aware)
# ---------------------------------------------------------------------------

async def chat_loop(agent: ReActAgent, lang_client: LangServiceClient) -> None:
    print()
    print("=" * 60)
    print("  LoanFintech Customer Self-Service Chatbot")
    print("  Powered by AgentScope + Claude + Mock MCP Server")
    print("  Supported languages: English, Hindi, Tamil, Telugu, Marathi")
    print("=" * 60)
    print("  Type your message and press Enter.")
    print("  Commands: 'quit' or 'exit' to end the session.")
    print("=" * 60)
    print()

    while True:
        # ── 0. Read input ─────────────────────────────────────────────────
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n\nSession ended.")
            break

        if not user_input:
            continue

        if user_input.lower() in {"quit", "exit", "bye", "q"}:
            print("\nLoanAssistant: Thank you for using our service. Goodbye!")
            break

        # ── 1. Detect input language ──────────────────────────────────────
        detected_lang = await lang_client.detect_language(user_input)
        logger.info("Input language detected: %s", detected_lang)

        # ── 2. Reject unsupported languages ──────────────────────────────
        if detected_lang not in SUPPORTED_LANGS:
            # "unknown" means the input was too short or ambiguous — let it through
            if detected_lang != "unknown":
                lang_name = ISO_TO_LANGUAGE_NAME.get(
                    detected_lang, detected_lang.upper()
                )
                supported_names = "English, Hindi, Tamil, Telugu, Marathi"
                print(
                    f"\nLoanAssistant: Sorry, I cannot understand {lang_name}. "
                    f"I currently support {supported_names}.\n"
                )
                continue

        # ── 3. Translate non-English input → English ──────────────────────
        english_input = user_input
        if detected_lang not in {"en", "unknown"}:
            english_input = await lang_client.translate_text(
                user_input, source_lang=detected_lang, target_lang="en"
            )
            logger.info(
                "Translated input [%s→en]: '%s…'", detected_lang, english_input[:60]
            )

        # ── 4. Send (English) input to Claude via ReAct loop ─────────────
        user_msg = Msg(name="user", content=english_input, role="user")
        try:
            response = await agent.reply(user_msg)
            english_response = response.get_text_content() or ""
        except Exception as exc:
            print(f"\n[Error] {exc}\n")
            print("Please try again or type 'exit' to quit.\n")
            continue

        if not english_response:
            continue

        # ── 5. Translate response back to the user's language ─────────────
        final_response = english_response
        if detected_lang not in {"en", "unknown"}:
            final_response = await lang_client.translate_text(
                english_response, source_lang="en", target_lang=detected_lang
            )
            logger.info(
                "Translated response [en→%s]: '%s…'", detected_lang, final_response[:60]
            )

        print(f"\nLoanAssistant: {final_response}\n")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or api_key == "your-api-key-here":
        print("ERROR: Anthropic API key not set.")
        print("  Edit the .env file in this directory and set:")
        print("    ANTHROPIC_API_KEY=sk-ant-...")
        sys.exit(1)
    print(f"[config] API key loaded: {api_key[:18]}...{api_key[-4:]}")

    print(f"Connecting to MCP server at {MCP_SERVER_URL} ...")
    try:
        agent = await build_agent(api_key)
        lang_client = LangServiceClient(MCP_SERVER_URL)
    except ConnectionError as exc:
        print(f"\nERROR: Cannot reach MCP server — {exc}")
        print("  Make sure the server is running first:")
        print("    python mcp_server/server.py")
        sys.exit(1)
    except Exception as exc:
        print(f"\nERROR during startup: {type(exc).__name__}: {exc}")
        print("  If the MCP server is not running, start it with:")
        print("    python mcp_server/server.py")
        sys.exit(1)

    tool_names = list(agent.toolkit.tools.keys())
    print(f"Connected. {len(tool_names)} tools loaded: {', '.join(tool_names)}")

    await chat_loop(agent, lang_client)


if __name__ == "__main__":
    asyncio.run(main())
