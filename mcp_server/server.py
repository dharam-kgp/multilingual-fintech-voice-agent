"""
server.py — LoanFintech Mock MCP Server

Exposes 18 tools via HTTP SSE transport at http://localhost:8000/sse.
Run: python server.py

Tools 16-17 (language services) require:
    pip install requests   (usually already installed)
    SARVAM_API_KEY set in chatbot/.env
"""

import sys
import os
from pathlib import Path
from dotenv import load_dotenv

# Allow running from any working directory
sys.path.insert(0, os.path.dirname(__file__))

# Load API keys from chatbot/.env (one level up from mcp_server/)
_env_path = Path(__file__).parent.parent / "chatbot" / ".env"
load_dotenv(_env_path)

import mock_data as db
from mcp.server.fastmcp import FastMCP
import language_detector as _ld
import translator as _tr
from knowledge.store import KnowledgeStore as _KS

_knowledge = _KS(Path(__file__).parent / "knowledge" / "knowledge_store.pkl")
_knowledge.load()

mcp = FastMCP(
    name="LoanFintech Mock MCP Server",
    instructions=(
        "Mock MCP server for a loan/fintech customer self-servicing AI agent. "
        "Provides 15 tools covering OTP-based login, loan details, dues, documents, "
        "payments, top-up eligibility, gold rate, and branch lookup. "
        "Most tools require the user to be logged in (active session via verify_otp). "
        "Login flow: check_for_existing_customer → generate_otp → verify_otp → tools."
    ),
    host="127.0.0.1",
    port=8000,
)

# ---------------------------------------------------------------------------
# Response envelope helpers
# ---------------------------------------------------------------------------

def _ok(data: dict) -> dict:
    return {"status": "success", **data}


def _err(message: str, code: str = "ERROR") -> dict:
    return {"status": "error", "error_code": code, "message": message}


# ---------------------------------------------------------------------------
# Tool 11 — check_for_existing_customer  (no auth; listed first as it gates login)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="check_for_existing_customer",
    description=(
        "Checks whether a mobile number belongs to an existing customer or a new user. "
        "Use this before initiating login, or after 3 consecutive failed OTP attempts. "
        "No active session required."
    ),
)
def check_for_existing_customer(mobile_number: str) -> dict:
    exists = db.is_existing_customer(mobile_number)
    return _ok({
        "mobile_number": mobile_number,
        "is_existing_customer": exists,
    })


# ---------------------------------------------------------------------------
# Tool 1 — generate_otp  (no auth)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="generate_otp",
    description=(
        "Generates a 6-digit OTP for login using mobile_number and prospect_number. "
        "Call this when the user wants to log in to access their loan details. "
        "The OTP is returned in the response (demo mode). "
        "After generating, call verify_otp with the OTP provided by the user."
    ),
)
def generate_otp(mobile_number: str, prospect_number: str) -> dict:
    if not db.is_existing_customer(mobile_number):
        return _err("Mobile number not registered.", "UNKNOWN_CUSTOMER")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err(
            "Prospect number does not belong to this mobile number.", "INVALID_PROSPECT"
        )
    otp = db.create_otp(mobile_number)
    masked = "X" * 6 + mobile_number[-4:]
    return _ok({
        "mobile_number": mobile_number,
        "otp": otp,
        "message": f"OTP {otp} sent to {masked}. Valid for 5 minutes.",
        "expires_in_seconds": 300,
    })


# ---------------------------------------------------------------------------
# Tool 2 — verify_otp  (no auth; creates session on success)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="verify_otp",
    description=(
        "Verifies the OTP entered by the user. "
        "mobile_number and prospect_number must match those used in generate_otp. "
        "On success, creates an active session valid for 30 minutes. "
        "Maximum 3 attempts before lockout — after lockout call check_for_existing_customer."
    ),
)
def verify_otp(mobile_number: str, prospect_number: str, otp: str) -> dict:
    result = db.verify_otp_code(mobile_number, otp)
    if not result["success"]:
        response = _err(result["error"], "OTP_VERIFICATION_FAILED")
        if "remaining_attempts" in result:
            response["remaining_attempts"] = result["remaining_attempts"]
        return response
    return _ok({
        "mobile_number": mobile_number,
        "session_token": result["session_token"],
        "message": "Login successful. Session active for 30 minutes.",
    })


# ---------------------------------------------------------------------------
# Tool 5 — get_active_prospects  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_active_prospects",
    description=(
        "Returns all active loan prospects (loans) linked to a mobile number. "
        "Use this when the user asks for their active loans or to list prospect numbers. "
        "Requires an active session."
    ),
)
def get_active_prospects(mobile_number: str) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    user = db.USERS[mobile_number]
    prospects = [
        {
            "prospect_number": pid,
            "loan_type": data["loan_type"],
            "status": data["status"],
            "outstanding": data["outstanding"],
        }
        for pid, data in user["prospects"].items()
    ]
    return _ok({
        "mobile_number": mobile_number,
        "customer_name": user["name"],
        "active_prospects": prospects,
        "count": len(prospects),
    })


# ---------------------------------------------------------------------------
# Tool 3 — get_loan_info  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_loan_info",
    description=(
        "Returns detailed loan information for a specific prospect number: "
        "loan type, principal, outstanding balance, EMI, interest rate, tenure, and dates. "
        "Use when the user asks for loan info, loan details, or loan overview. "
        "A user may have more than one prospect number. Requires an active session."
    ),
)
def get_loan_info(mobile_number: str, prospect_number: str) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err("Prospect number not linked to this account.", "INVALID_PROSPECT")
    loan = db.USERS[mobile_number]["prospects"][prospect_number]
    return _ok({"prospect_number": prospect_number, "loan_details": loan})


# ---------------------------------------------------------------------------
# Tool 4 — get_loan_dues  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_loan_dues",
    description=(
        "Fetches due and overdue EMI information for a specific loan prospect: "
        "overdue amount, overdue months, next due date, next due amount, late charges. "
        "Use when the user asks about loan dues, pending payments, or EMIs. "
        "If there are overdue dues, prompt the user to pay to avoid late charges. "
        "A user may have more than one prospect number. Requires an active session."
    ),
)
def get_loan_dues(mobile_number: str, prospect_number: str) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err("Prospect number not linked to this account.", "INVALID_PROSPECT")
    dues = db.LOAN_DUES.get(prospect_number, {})
    return _ok({"prospect_number": prospect_number, "dues": dues})


# ---------------------------------------------------------------------------
# Tool 7 — get_tansaction_history  (requires session; name typo preserved from spec)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_tansaction_history",
    description=(
        "Fetches transaction history for a specific loan prospect for a given year. "
        "Use when the user asks for transaction details or history of a loan. "
        "Requires mobile_number, prospect_number, and year (e.g. 2025). "
        "A user may have more than one prospect number. Requires an active session."
    ),
)
def get_tansaction_history(mobile_number: str, prospect_number: str, year: int) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err("Prospect number not linked to this account.", "INVALID_PROSPECT")
    all_txns = db.TRANSACTION_HISTORY.get(prospect_number, [])
    filtered = [t for t in all_txns if t["date"].endswith(str(year))]
    return _ok({
        "prospect_number": prospect_number,
        "year": year,
        "transactions": filtered,
        "count": len(filtered),
    })


# ---------------------------------------------------------------------------
# Tool 6 — get_loan_documents_list  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_loan_documents_list",
    description=(
        "Lists all loan documents available to the user, along with service IDs and "
        "service modes (Email, Download, Courier) with their service_mode_ids. "
        "Always call this first before request_document, regardless of which document "
        "the user is asking for, to obtain the correct service_id and service_mode_id. "
        "Requires an active session."
    ),
)
def get_loan_documents_list(mobile_number: str) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    return _ok({
        "documents": db.DOCUMENT_CATALOGUE,
        "count": len(db.DOCUMENT_CATALOGUE),
    })


# ---------------------------------------------------------------------------
# Tool 9 — request_document  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="request_document",
    description=(
        "Fetches a specific loan document after the user selects it from get_loan_documents_list. "
        "Requires service_id (from the document list) and service_mode_id (from the chosen mode). "
        "financial_year_start and financial_year_end must be in DD/MM/YYYY format; "
        "default to the last completed financial year if the user does not specify. "
        "A user may have more than one prospect number. Requires an active session."
    ),
)
def request_document(
    mobile_number: str,
    prospect_number: str,
    service_id: str,
    service_mode_id: str,
    financial_year_start: str,
    financial_year_end: str,
) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err("Prospect number not linked to this account.", "INVALID_PROSPECT")

    doc = next(
        (d for d in db.DOCUMENT_CATALOGUE if d["service_id"] == service_id), None
    )
    if not doc:
        return _err(f"No document found for service_id '{service_id}'.", "INVALID_SERVICE_ID")

    mode = next(
        (m for m in doc["service_modes"] if m["service_mode_id"] == service_mode_id), None
    )
    if not mode:
        return _err(
            f"Service mode '{service_mode_id}' is not available for '{doc['document_name']}'.",
            "INVALID_SERVICE_MODE",
        )

    fy_label = f"{financial_year_start} to {financial_year_end}"

    if mode["mode"] == "Download":
        fy_year = financial_year_start.split("/")[-1] if "/" in financial_year_start else financial_year_start[:4]
        url = f"https://docs.mockfintech.com/{prospect_number}/{service_id}_{fy_year}.pdf"
        return _ok({
            "document_name": doc["document_name"],
            "delivery_mode": "Download",
            "download_url": url,
            "financial_year": fy_label,
            "valid_for": "24 hours",
        })
    elif mode["mode"] == "Email":
        user = db.USERS[mobile_number]
        return _ok({
            "document_name": doc["document_name"],
            "delivery_mode": "Email",
            "message": f"'{doc['document_name']}' has been sent to the registered email for {user['name']}.",
            "financial_year": fy_label,
        })
    else:  # Courier
        return _ok({
            "document_name": doc["document_name"],
            "delivery_mode": "Courier",
            "message": "Courier request raised. Expected delivery in 5–7 business days.",
            "financial_year": fy_label,
        })


# ---------------------------------------------------------------------------
# Tool 8 — get_topup_eligible_prospects  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_topup_eligible_prospects",
    description=(
        "Returns all loan prospects that are eligible for a top-up loan, "
        "along with the maximum top-up amount and eligibility score. "
        "Use this when the user asks which loans are eligible for top-up. "
        "Requires an active session."
    ),
)
def get_topup_eligible_prospects(mobile_number: str) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    eligible = db.get_topup_eligible(mobile_number)
    return _ok({
        "mobile_number": mobile_number,
        "eligible_prospects": eligible,
        "count": len(eligible),
    })


# ---------------------------------------------------------------------------
# Tool 14 — generate_topUP_URL  (no session required; name casing preserved)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="generate_topUP_URL",
    description=(
        "Generates a top-up loan application URL using eligibility data received from "
        "get_topup_eligible_prospects. Requires prospect_number, max_topup_amount, "
        "and eligibility_score from the eligibility check result."
    ),
)
def generate_topUP_URL(
    prospect_number: str,
    max_topup_amount: float,
    eligibility_score: str,
) -> dict:
    result = db.generate_topup_url(prospect_number, max_topup_amount, eligibility_score)
    return _ok(result)


# ---------------------------------------------------------------------------
# Tool 10 — get_nearest_branch  (no auth required)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="get_nearest_branch",
    description=(
        "Returns nearest branch details (name, address, contact, IFSC, hours) "
        "for a given pin_code. Use when the user asks about nearby branches, "
        "branch contacts, or branch locations. "
        "Requires mobile_number and pin_code. No active session required."
    ),
)
def get_nearest_branch(mobile_number: str, pin_code: str) -> dict:
    branches = db.BRANCH_DATA.get(pin_code, db.BRANCH_DATA["DEFAULT"])
    return _ok({
        "pin_code": pin_code,
        "branches": branches,
        "count": len(branches),
    })


# ---------------------------------------------------------------------------
# Tool 12 — pay_loan_dues  (requires session)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="pay_loan_dues",
    description=(
        "Generates a payment link for loan EMI dues. "
        "Always confirm with the user that they want to pay before calling this tool. "
        "Requires mobile_number, prospect_number, and payment_amount. "
        "Returns a payment URL the user can open to complete the payment. "
        "Requires an active session."
    ),
)
def pay_loan_dues(mobile_number: str, prospect_number: str, payment_amount: float) -> dict:
    if not db.has_active_session(mobile_number):
        return _err("No active session. Please log in first.", "SESSION_REQUIRED")
    if not db.validate_prospect_belongs_to_user(mobile_number, prospect_number):
        return _err("Prospect number not linked to this account.", "INVALID_PROSPECT")
    if payment_amount <= 0:
        return _err("Payment amount must be greater than zero.", "INVALID_AMOUNT")
    result = db.generate_payment_link(mobile_number, prospect_number, payment_amount)
    return _ok(result)


# ---------------------------------------------------------------------------
# Tool 15 — Generate_Payment_link  (name casing preserved from spec)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="Generate_Payment_link",
    description=(
        "Generates an encrypted payment URL using session_cookie, UCID, payment_mode, "
        "and total_dues (from get_loan_dues). Returns a secure payment link. "
        "payment_mode can be: UPI, NetBanking, DebitCard, CreditCard."
    ),
)
def Generate_Payment_link(
    session_cookie: str,
    ucid: str,
    payment_mode: str,
    total_dues: float,
) -> dict:
    result = db.generate_encrypted_payment_link(session_cookie, ucid, payment_mode, total_dues)
    return _ok(result)


# ---------------------------------------------------------------------------
# Tool 13 — gold_rate  (no auth required)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="gold_rate",
    description=(
        "Returns real-time gold rates per gram for 22K and 24K gold in INR, "
        "along with the rate for 10 grams. No authentication required."
    ),
)
def gold_rate() -> dict:
    return _ok(db.get_live_gold_rate())


# ---------------------------------------------------------------------------
# Tool 16 — detect_language  (no auth required)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="detect_language",
    description=(
        "Detects the language of the given text and returns its ISO 639-1 code "
        "(e.g. 'hi' for Hindi, 'en' for English, 'ta' for Tamil). "
        "Use this before translation to identify the input language. "
        "No authentication required."
    ),
)
def detect_language(text: str) -> dict:
    """Detect the language of *text* using fastText."""
    if not text or not text.strip():
        return {"status": "error", "message": "Input text is empty.", "language": "en"}
    try:
        lang = _ld.detect_language(text)
        return {"status": "success", "language": lang}
    except Exception as exc:
        return {"status": "error", "message": str(exc), "language": "en"}


# ---------------------------------------------------------------------------
# Tool 17 — translate_text  (no auth required)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="translate_text",
    description=(
        "Translates text between English and supported Indian languages using IndicTrans2. "
        "source_lang and target_lang must be ISO 639-1 codes "
        "(e.g. 'hi', 'en', 'ta', 'te', 'mr'). "
        "Supported languages: English (en), Hindi (hi), Tamil (ta), Telugu (te), Marathi (mr). "
        "No authentication required."
    ),
)
def translate_text(text: str, source_lang: str, target_lang: str) -> dict:
    """Translate *text* from *source_lang* to *target_lang*."""
    if not text or not text.strip():
        return {"status": "error", "message": "Input text is empty.", "translated_text": ""}
    try:
        result = _tr.translate_text(text, source_lang, target_lang)
        return {"status": "success", "translated_text": result}
    except ValueError as exc:
        # Unsupported language code
        return {"status": "error", "message": str(exc), "translated_text": text}
    except Exception as exc:
        return {"status": "error", "message": str(exc), "translated_text": text}


# ---------------------------------------------------------------------------
# Tool 18 — search_demo_knowledge  (no auth required)
# ---------------------------------------------------------------------------

@mcp.tool(
    name="search_demo_knowledge",
    description=(
        "Searches the demo fintech knowledge base for product information, FAQs, "
        "eligibility criteria, interest rates, required documents, and company policies. "
        "Use when the user asks a general question about demo fintech loan products, application "
        "process, or any topic not covered by the account-specific tools. "
        "Returns relevant text snippets with source URLs. No auth required."
    ),
)
def search_demo_knowledge(query: str, top_k: int = 3) -> dict:
    if not _knowledge.is_loaded():
        return _err(
            "Knowledge base not available. Run `python mcp_server/knowledge/scraper.py` first.",
            "KB_NOT_LOADED",
        )
    top_k = max(1, min(top_k, 5))
    results = _knowledge.search(query, top_k)
    return _ok({"query": query, "results": results, "result_count": len(results)})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 60)
    print("  LoanFintech Mock MCP Server")
    print("=" * 60)
    print("  SSE endpoint : http://localhost:8000/sse")
    print("  Messages     : http://localhost:8000/messages/")
    print()
    print("  Test users:")
    print("    9999999999  →  PROP001, PROP002")
    print("    8888888888  →  PROP003")
    print("    7777777777  →  PROP004")
    print()
    print("  Login flow: check_for_existing_customer")
    print("              → generate_otp → verify_otp → tools")
    print("=" * 60)
    mcp.run(transport="sse")
