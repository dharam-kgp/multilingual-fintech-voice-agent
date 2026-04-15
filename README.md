# 🇮🇳 Indian Vernacular Voice Agent

> A production-grade, voice-first AI customer self-service agent for a loan/fintech company — supporting **English, Hindi, Tamil, Telugu, and Marathi** — powered by **Claude Sonnet**, **AgentScope**, **Sarvam AI**, and a custom **MCP server**.

---

## 📌 Table of Contents

- [Overview](#-overview)
- [Live Demo Flow](#-live-demo-flow)
- [Architecture](#-architecture)
- [Component Breakdown](#-component-breakdown)
- [MCP Tools Reference](#-mcp-tools-reference)
- [Language Pipeline](#-language-pipeline)
- [Voice Conversation Loop](#-voice-conversation-loop)
- [Project Structure](#-project-structure)
- [Prerequisites](#-prerequisites)
- [Installation](#-installation)
- [Configuration](#-configuration)
- [Running the Project](#-running-the-project)
- [Test Credentials](#-test-credentials)
- [Guardrails](#-guardrails)
- [API Keys](#-api-keys)

---

## 🔍 Overview

This project is a **multilingual, voice-enabled AI agent** that lets customers of a fintech/loan company self-serve entirely through natural conversation — in their native Indian language, by voice or text.

**What a customer can do:**
- 🔐 Log in via OTP (mobile + prospect number)
- 📊 Check loan details, EMI, outstanding balance
- 💸 View and pay overdue dues
- 📄 Request loan documents (Interest Certificate, NOC, Statement, etc.)
- 📈 Check top-up loan eligibility
- 💰 Get live gold rates (22K / 24K)
- 📍 Find the nearest branch by pin code
- 🔍 Ask general questions about demo fintech loan products (RAG knowledge base)

**All of this works in Hindi, Tamil, Telugu, Marathi, and English — by voice or text.**

---

## 🎬 Live Demo Flow

```
User speaks in Hindi  →  Browser captures PCM audio
        ↓
  Sarvam STT (saaras:v3)  →  Transcript + language code
        ↓
  Translate to English (Sarvam mayura:v1)
        ↓
  NeMo Guardrails (input check)
        ↓
  Claude Sonnet via AgentScope ReActAgent
        ↓
  MCP Tool calls (OTP, loan info, dues, docs, gold rate…)
        ↓
  NeMo Guardrails (output check)
        ↓
  Translate response back to Hindi (Sarvam mayura:v1)
        ↓
  Sarvam TTS (bulbul:v3)  →  Base64 WAV audio
        ↓
  Browser plays audio  →  "done" signal  →  back to listening
```

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Browser (index.html)                         │
│                                                                     │
│  ┌──────────────┐   WebSocket /ws    ┌──────────────────────────┐  │
│  │  Text Chat   │◄──────────────────►│                          │  │
│  └──────────────┘                    │    FastAPI Web Server    │  │
│                                      │       (web/app.py)       │  │
│  ┌──────────────┐   WebSocket /ws/   │                          │  │
│  │ Voice Chat   │◄──voice───────────►│  VoiceSession            │  │
│  │ AudioWorklet │   (PCM-16 binary)  │  (voice_session.py)      │  │
│  └──────────────┘                    └────────────┬─────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                                                     │
                    ┌────────────────────────────────┼──────────────────────────┐
                    │                                │                          │
                    ▼                                ▼                          ▼
        ┌───────────────────┐          ┌─────────────────────┐    ┌────────────────────┐
        │   Sarvam AI API   │          │  AgentScope         │    │  NeMo Guardrails   │
        │                   │          │  ReActAgent         │    │  (guardrails/)     │
        │  • STT saaras:v3  │          │  (chatbot.py)       │    │                    │
        │  • TTS bulbul:v3  │          │                     │    │  • Input rails     │
        │  • Translate      │          │  Claude Sonnet 4.6  │    │  • Output rails    │
        │    mayura:v1      │          │  (Anthropic API)    │    │  • Off-topic block │
        │  • Lang detect    │          └──────────┬──────────┘    └────────────────────┘
        └───────────────────┘                     │
                                                  │ MCP (HTTP SSE)
                                                  ▼
                                    ┌─────────────────────────┐
                                    │   Mock MCP Server       │
                                    │   (mcp_server/server.py)│
                                    │                         │
                                    │  18 Tools:              │
                                    │  • OTP login            │
                                    │  • Loan info / dues     │
                                    │  • Documents            │
                                    │  • Payments             │
                                    │  • Gold rate            │
                                    │  • Branch lookup        │
                                    │  • Lang detect/translate│
                                    │  • Knowledge base RAG   │
                                    └─────────────────────────┘
```

---

## 🧩 Component Breakdown

### 1. Web Server — `web/app.py`

FastAPI application with two WebSocket endpoints:

| Endpoint | Purpose |
|---|---|
| `GET /` | Serves the chat UI (`index.html`) |
| `WS /ws` | Text chat — detect lang → Claude → translate back |
| `WS /ws/voice` | Voice chat — delegates to `VoiceSession` |
| `GET /health` | Health check |
| `GET /test` | Sarvam API smoke test |
| `GET /pcm-processor.js` | Serves AudioWorklet processor to browser |

### 2. Voice Session — `web/voice_session.py`

Owns the full server-side voice conversation state machine:

```
idle ──[start]──► listening ──[VAD end]──► processing ──[TTS ready]──► speaking
  ▲                                                                         │
  └──────────────────────────[client "done"]────────────────────────────────┘
```

**VAD (Voice Activity Detection)** is done server-side using RMS energy thresholds on the raw PCM-16 stream:
- Speech detected when RMS > 400
- Turn ends after 1.3 seconds of silence (RMS < 280) following at least 0.5s of speech

### 3. Chatbot Agent — `chatbot/chatbot.py`

- Uses **AgentScope `ReActAgent`** with `AnthropicChatFormatter`
- Connects to the MCP server via `HttpStatelessClient` (SSE transport)
- Registers all 18 MCP tools automatically via `Toolkit`
- Includes a `LangServiceClient` that calls language tools directly (bypassing the LLM loop) for deterministic translation

### 4. MCP Server — `mcp_server/server.py`

A **FastMCP** server exposing 18 tools over HTTP SSE at `http://localhost:8000/sse`. All loan data is mock/in-memory. Sessions expire after 30 minutes.

### 5. STT — `chatbot/stt.py`

Calls **Sarvam saaras:v3** for speech-to-text with automatic language detection. Accepts WebM, WAV, MP3, OGG, FLAC, AAC.

### 6. TTS — `chatbot/tts.py`

Calls **Sarvam bulbul:v3** for text-to-speech. Returns base64-encoded WAV. Supports all 5 languages with the `shubh` voice (professional, multilingual).

---

## 🛠️ MCP Tools Reference

| # | Tool | Auth Required | Description |
|---|------|:---:|---|
| 1 | `check_for_existing_customer` | ❌ | Check if mobile number is registered |
| 2 | `generate_otp` | ❌ | Send OTP to mobile number |
| 3 | `verify_otp` | ❌ | Verify OTP → creates 30-min session |
| 4 | `get_active_prospects` | ✅ | List all active loans for a customer |
| 5 | `get_loan_info` | ✅ | Loan details: principal, EMI, rate, dates |
| 6 | `get_loan_dues` | ✅ | Overdue amounts, next due date, late charges |
| 7 | `get_tansaction_history` | ✅ | Transaction history by year |
| 8 | `get_loan_documents_list` | ✅ | Available documents with service IDs |
| 9 | `request_document` | ✅ | Fetch/email/courier a loan document |
| 10 | `get_topup_eligible_prospects` | ✅ | Check top-up loan eligibility |
| 11 | `generate_topUP_URL` | ❌ | Generate top-up application URL |
| 12 | `get_nearest_branch` | ❌ | Find branch by pin code |
| 13 | `pay_loan_dues` | ✅ | Generate payment link for dues |
| 14 | `Generate_Payment_link` | ❌ | Encrypted payment URL (UPI/NetBanking/Card) |
| 15 | `gold_rate` | ❌ | Live 22K / 24K gold rate in INR |
| 16 | `detect_language` | ❌ | Identify language of text (ISO 639-1) |
| 17 | `translate_text` | ❌ | Translate between English ↔ Indian languages |
| 18 | `search_demo_knowledge` | ❌ | RAG search over demo fintech product knowledge base |

---

## 🌐 Language Pipeline

```
User Input (any language)
        │
        ▼
┌───────────────────┐
│  detect_language  │  ← Sarvam text-lid API
│  (ISO 639-1 code) │
└────────┬──────────┘
         │
    ┌────┴──────────────────────────────────────┐
    │                                           │
    ▼                                           ▼
Supported?                               Not supported?
(en/hi/ta/te/mr)                    (bn/gu/kn/ml/pa/fr/…)
    │                                           │
    ▼                                           ▼
Translate → English                   Polite error message
(Sarvam mayura:v1)                    in detected language
    │
    ▼
Claude Sonnet (always in English)
    │
    ▼
Translate response → user's language
(Sarvam mayura:v1)
    │
    ▼
TTS in user's language
(Sarvam bulbul:v3)
```

**Supported languages:**

| Code | Language | Script |
|------|----------|--------|
| `en` | English | Latin |
| `hi` | Hindi | Devanagari |
| `ta` | Tamil | Tamil |
| `te` | Telugu | Telugu |
| `mr` | Marathi | Devanagari |

---

## 🎙️ Voice Conversation Loop

```
Browser                          Server (VoiceSession)
   │                                      │
   │──── WS connect /ws/voice ───────────►│
   │◄─── state: idle ────────────────────│
   │                                      │
   │──── {"type":"start"} ───────────────►│
   │◄─── state: listening ───────────────│
   │                                      │
   │==== PCM-16 binary chunks ══════════►│  ← AudioWorklet streams mic
   │     (1024 samples / ~64ms)           │    VAD running on each chunk
   │                                      │
   │     [silence detected after speech]  │
   │◄─── state: processing ──────────────│
   │                                      │
   │◄─── {"type":"transcript", text, lang}│  ← STT result shown in chat
   │                                      │
   │     [Claude + MCP tools running]     │
   │                                      │
   │◄─── {"type":"response", text, lang} │  ← Bot reply shown in chat
   │◄─── {"type":"audio", data: base64}  │  ← WAV audio
   │◄─── state: speaking ────────────────│
   │                                      │
   │     [browser plays audio]            │
   │                                      │
   │──── {"type":"done"} ───────────────►│  ← playback finished
   │◄─── state: listening ───────────────│  ← loop restarts
   │                                      │
```

---

## 📁 Project Structure

```
indian-vernacular-voice-agent/
│
├── chatbot/                        # Core agent logic
│   ├── chatbot.py                  # AgentScope ReActAgent + language pipeline
│   ├── stt.py                      # Sarvam speech-to-text (saaras:v3)
│   ├── tts.py                      # Sarvam text-to-speech (bulbul:v3)
│   └── .env.example                # API key template
│
├── mcp_server/                     # Mock MCP server (18 tools)
│   ├── server.py                   # FastMCP server (HTTP SSE, port 8000)
│   ├── mock_data.py                # In-memory loan/user/session data
│   ├── language_detector.py        # Sarvam language identification
│   ├── translator.py               # Sarvam translation (mayura:v1)
│   ├── requirements.txt            # mcp[cli] dependency
│   └── knowledge/
│       ├── __init__.py
│       ├── scraper.py              # Demo website scraper (builds knowledge store)
│       └── store.py                # Vector store for RAG search
│
├── web/                            # FastAPI web server + UI
│   ├── app.py                      # FastAPI app (WebSocket endpoints)
│   ├── voice_session.py            # Server-side voice state machine
│   └── index.html                  # Single-page chat UI (dark gold theme)
│
├── guardrails/                     # NeMo Guardrails config
│   ├── config.yml                  # Rails configuration (Claude Sonnet)
│   └── rails/
│       ├── flows.co                # Dialog flows
│       ├── input.co                # Input guardrail rules
│       └── output.co               # Output guardrail rules
│
├── .gitignore
└── README.md
```

---

## ✅ Prerequisites

- Python **3.11+**
- A modern browser (Chrome/Edge recommended for AudioWorklet support)
- API keys for:
  - [Anthropic](https://console.anthropic.com/) (Claude Sonnet)
  - [Sarvam AI](https://dashboard.sarvam.ai/) (STT, TTS, Translation, Language Detection)

---

## 📦 Installation

### 1. Clone the repository

```bash
git clone https://github.com/dharam-kgp/indian-vernacular-voice-agent.git
cd indian-vernacular-voice-agent
```

### 2. Create a virtual environment

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
# Core dependencies
pip install agentscope anthropic fastapi uvicorn websockets python-dotenv requests

# MCP server
pip install "mcp[cli]>=1.26.0"

# Optional: NeMo Guardrails
pip install nemoguardrails
```

> **Note:** AgentScope must be installed from source or via its package. See [AgentScope docs](https://github.com/modelscope/agentscope) for details.

---

## ⚙️ Configuration

Copy the example env file and fill in your keys:

```bash
cp chatbot/.env.example chatbot/.env
```

Edit `chatbot/.env`:

```env
ANTHROPIC_API_KEY=sk-ant-your-key-here
SARVAM_API_KEY=your-sarvam-key-here
```

Both the MCP server and the web server load keys from `chatbot/.env` automatically.

---

## 🚀 Running the Project

You need **two terminal windows** — one for the MCP server, one for the web server.

### Terminal 1 — Start the MCP Server

```bash
python mcp_server/server.py
```

Expected output:
```
════════════════════════════════════════════════════
  LoanFintech Mock MCP Server
════════════════════════════════════════════════════
  SSE endpoint : http://localhost:8000/sse
  Messages     : http://localhost:8000/messages/

  Test users:
    9999999999  →  PROP001, PROP002
    8888888888  →  PROP003
    7777777777  →  PROP004

  Login flow: check_for_existing_customer
              → generate_otp → verify_otp → tools
════════════════════════════════════════════════════
```

### Terminal 2 — Start the Web Server

```bash
uvicorn web.app:app --host 0.0.0.0 --port 7860 --reload
```

Expected output:
```
INFO  Connecting to MCP server at http://localhost:8000/sse …
INFO  Agent ready — 18 tools loaded.
INFO  Guardrails: enabled
[startup] Testing Sarvam language API…
[startup] detect_language → 'hi'
[startup] translate → 'Hello'
```

### Open the UI

Navigate to **http://localhost:7860** in your browser.

---

## 🧪 Test Credentials

The MCP server uses mock data. Use these credentials to test the full login + loan flow:

| Mobile | Prospect | Loan Type | Principal |
|--------|----------|-----------|-----------|
| `9999999999` | `PROP001` | Gold Loan | ₹1,50,000 |
| `9999999999` | `PROP002` | Personal Loan | ₹80,000 |
| `8888888888` | `PROP003` | Gold Loan | ₹2,00,000 |
| `7777777777` | `PROP004` | Business Loan | ₹5,00,000 |

**Login flow to try in chat:**
```
You:  My mobile is 9999999999
Bot:  [checks customer] → asks for prospect number
You:  PROP001
Bot:  [generates OTP] → "OTP 123456 sent to XXXXXX9999"
You:  123456
Bot:  [verifies OTP] → "Login successful"
You:  What is my outstanding balance?
Bot:  Your Gold Loan (PROP001) has an outstanding balance of ₹98,500.
```

**Try in Hindi:**
```
You:  मेरा लोन बैलेंस क्या है?
Bot:  आपके गोल्ड लोन (PROP001) का बकाया ₹98,500 है।
```

---

## 🛡️ Guardrails

NeMo Guardrails (optional) adds a safety layer around the agent:

**Input rails block:**
- Jailbreak attempts
- Off-topic queries (politics, religion, gambling, medical advice, competitor products)
- Sensitive PII requests

**Output rails block:**
- Financial hallucinations (fabricated rates/amounts)
- Competitor mentions (HDFC, SBI, ICICI, Bajaj Finance)

If `nemoguardrails` is not installed, the agent runs without guardrails — all other functionality is unaffected.

---

## 🔑 API Keys

| Service | Used For | Get Key |
|---------|----------|---------|
| **Anthropic** | Claude Sonnet (LLM reasoning + tool use) | [console.anthropic.com](https://console.anthropic.com/) |
| **Sarvam AI** | STT, TTS, Translation, Language Detection | [dashboard.sarvam.ai](https://dashboard.sarvam.ai/) |

Both keys go in `chatbot/.env`. The `.env` file is gitignored and never committed.

---

## 🧠 How the Agent Thinks (ReAct Loop)

```
User: "I want to pay my overdue EMI"
        │
        ▼
  [Thought] User wants to pay dues. Need to check if logged in first.
        │
        ▼
  [Action] check_for_existing_customer(mobile_number)
        │
        ▼
  [Observation] {"is_existing_customer": true}
        │
        ▼
  [Action] generate_otp(mobile_number, prospect_number)
        │
        ▼
  [Observation] {"otp": "847291", "message": "OTP sent to XXXXXX9999"}
        │
        ▼
  [Thought] OTP generated. Ask user to enter it.
        │
        ▼
  Bot: "I've sent an OTP to your registered number. Please share it."
        │
        ▼
  User: "847291"
        │
        ▼
  [Action] verify_otp(mobile_number, prospect_number, "847291")
        │
        ▼
  [Action] get_loan_dues(mobile_number, prospect_number)
        │
        ▼
  [Action] pay_loan_dues(mobile_number, prospect_number, 14400.0)
        │
        ▼
  Bot: "Your overdue amount is ₹14,400. Here's your payment link: [link]"
```

---

## 📝 License

MIT — free to use, modify, and distribute.

---

<div align="center">
  <sub>Built with Claude Sonnet · AgentScope · Sarvam AI · FastAPI · NeMo Guardrails</sub>
</div>
