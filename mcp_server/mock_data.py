"""
mock_data.py — Static mock data and in-memory state management for the
LoanFintech Mock MCP Server. No external dependencies beyond the stdlib.
"""

import base64
import datetime
import hashlib
import random
import secrets
import time

# ---------------------------------------------------------------------------
# Static master data
# ---------------------------------------------------------------------------

USERS: dict[str, dict] = {
    "9999999999": {
        "name": "Rajesh Kumar",
        "ucid": "UCID100001",
        "prospects": {
            "PROP001": {
                "loan_type": "Gold Loan",
                "principal": 150000.0,
                "outstanding": 98500.0,
                "tenure_months": 24,
                "emi": 7200.0,
                "interest_rate": 14.5,
                "disbursement_date": "2023-06-15",
                "maturity_date": "2025-06-15",
                "status": "Active",
            },
            "PROP002": {
                "loan_type": "Personal Loan",
                "principal": 80000.0,
                "outstanding": 31200.0,
                "tenure_months": 12,
                "emi": 7100.0,
                "interest_rate": 18.0,
                "disbursement_date": "2024-01-10",
                "maturity_date": "2025-01-10",
                "status": "Active",
            },
        },
    },
    "8888888888": {
        "name": "Priya Sharma",
        "ucid": "UCID100002",
        "prospects": {
            "PROP003": {
                "loan_type": "Gold Loan",
                "principal": 200000.0,
                "outstanding": 155000.0,
                "tenure_months": 36,
                "emi": 6900.0,
                "interest_rate": 13.5,
                "disbursement_date": "2023-01-20",
                "maturity_date": "2026-01-20",
                "status": "Active",
            },
        },
    },
    "7777777777": {
        "name": "Amit Patel",
        "ucid": "UCID100003",
        "prospects": {
            "PROP004": {
                "loan_type": "Business Loan",
                "principal": 500000.0,
                "outstanding": 420000.0,
                "tenure_months": 60,
                "emi": 11500.0,
                "interest_rate": 16.0,
                "disbursement_date": "2022-09-01",
                "maturity_date": "2027-09-01",
                "status": "Active",
            },
        },
    },
}

LOAN_DUES: dict[str, dict] = {
    "PROP001": {
        "overdue_amount": 14400.0,
        "overdue_months": 2,
        "next_due_date": "2026-05-05",
        "next_due_amount": 7200.0,
        "total_outstanding": 98500.0,
        "late_charge": 250.0,
    },
    "PROP002": {
        "overdue_amount": 0.0,
        "overdue_months": 0,
        "next_due_date": "2026-04-10",
        "next_due_amount": 7100.0,
        "total_outstanding": 31200.0,
        "late_charge": 0.0,
    },
    "PROP003": {
        "overdue_amount": 6900.0,
        "overdue_months": 1,
        "next_due_date": "2026-04-20",
        "next_due_amount": 6900.0,
        "total_outstanding": 155000.0,
        "late_charge": 100.0,
    },
    "PROP004": {
        "overdue_amount": 0.0,
        "overdue_months": 0,
        "next_due_date": "2026-05-01",
        "next_due_amount": 11500.0,
        "total_outstanding": 420000.0,
        "late_charge": 0.0,
    },
}

DOCUMENT_CATALOGUE: list[dict] = [
    {
        "document_name": "Interest Certificate",
        "service_id": "SVC001",
        "service_modes": [
            {"mode": "Email", "service_mode_id": "SM001"},
            {"mode": "Download", "service_mode_id": "SM002"},
        ],
    },
    {
        "document_name": "Loan Account Statement",
        "service_id": "SVC002",
        "service_modes": [
            {"mode": "Email", "service_mode_id": "SM001"},
            {"mode": "Download", "service_mode_id": "SM002"},
        ],
    },
    {
        "document_name": "NOC (No Objection Certificate)",
        "service_id": "SVC003",
        "service_modes": [
            {"mode": "Email", "service_mode_id": "SM001"},
            {"mode": "Courier", "service_mode_id": "SM003"},
        ],
    },
    {
        "document_name": "Repayment Schedule",
        "service_id": "SVC004",
        "service_modes": [
            {"mode": "Email", "service_mode_id": "SM001"},
            {"mode": "Download", "service_mode_id": "SM002"},
        ],
    },
]

BRANCH_DATA: dict[str, list] = {
    "400001": [
        {
            "branch_name": "Fort Branch",
            "address": "D.N. Road, Fort, Mumbai - 400001",
            "contact": "022-22651234",
            "ifsc": "MGFL0000001",
            "hours": "9:00 AM - 5:00 PM",
        },
        {
            "branch_name": "CST Branch",
            "address": "Mahapalika Marg, Mumbai - 400001",
            "contact": "022-22652345",
            "ifsc": "MGFL0000002",
            "hours": "9:00 AM - 5:00 PM",
        },
    ],
    "110001": [
        {
            "branch_name": "Connaught Place Branch",
            "address": "CP Inner Circle, New Delhi - 110001",
            "contact": "011-23456789",
            "ifsc": "MGFL0000010",
            "hours": "9:30 AM - 5:30 PM",
        },
    ],
    "560001": [
        {
            "branch_name": "MG Road Branch",
            "address": "M.G. Road, Bengaluru - 560001",
            "contact": "080-25567890",
            "ifsc": "MGFL0000020",
            "hours": "9:00 AM - 5:00 PM",
        },
    ],
    "DEFAULT": [
        {
            "branch_name": "Nearest Branch (Head Office)",
            "address": "Head Office, Lower Parel, Mumbai - 400013",
            "contact": "1800-123-4567",
            "ifsc": "MGFL0000000",
            "hours": "9:00 AM - 5:00 PM",
        },
    ],
}

# ---------------------------------------------------------------------------
# Transaction history — auto-generated at module load
# ---------------------------------------------------------------------------

def _generate_transactions(prospect_id: str, emi: float) -> list[dict]:
    today = datetime.date.today()
    transactions = []
    for i in range(12, 0, -1):
        pay_date = today.replace(day=5) - datetime.timedelta(days=30 * i)
        transactions.append({
            "transaction_id": f"TXN{prospect_id[-3:]}{i:03d}",
            "date": pay_date.strftime("%d/%m/%Y"),
            "description": "EMI Payment",
            "amount": emi,
            "type": "DEBIT",
            "status": "SUCCESS",
        })
    return transactions


TRANSACTION_HISTORY: dict[str, list] = {
    pid: _generate_transactions(pid, USERS[uid]["prospects"][pid]["emi"])
    for uid, user in USERS.items()
    for pid in user["prospects"]
}

# ---------------------------------------------------------------------------
# Session and OTP state
# ---------------------------------------------------------------------------

SESSION_STORE: dict[str, dict] = {}  # mobile_number -> {token, created_at}
OTP_STORE: dict[str, dict] = {}      # mobile_number -> {otp, created_at, attempts}

OTP_EXPIRY_SECONDS = 300       # 5 minutes
SESSION_EXPIRY_SECONDS = 1800  # 30 minutes
MAX_OTP_ATTEMPTS = 3


def is_existing_customer(mobile_number: str) -> bool:
    return mobile_number in USERS


def validate_prospect_belongs_to_user(mobile_number: str, prospect_number: str) -> bool:
    user = USERS.get(mobile_number)
    if not user:
        return False
    return prospect_number in user["prospects"]


def create_otp(mobile_number: str) -> str:
    otp = str(random.randint(100000, 999999))
    OTP_STORE[mobile_number] = {
        "otp": otp,
        "created_at": time.time(),
        "attempts": 0,
    }
    return otp


def verify_otp_code(mobile_number: str, otp: str) -> dict:
    record = OTP_STORE.get(mobile_number)
    if not record:
        return {"success": False, "error": "No OTP generated for this mobile number."}

    if time.time() - record["created_at"] > OTP_EXPIRY_SECONDS:
        del OTP_STORE[mobile_number]
        return {"success": False, "error": "OTP has expired. Please generate a new one."}

    if record["attempts"] >= MAX_OTP_ATTEMPTS:
        return {"success": False, "error": "Maximum OTP attempts exceeded.", "remaining_attempts": 0}

    record["attempts"] += 1

    if record["otp"] != otp:
        remaining = MAX_OTP_ATTEMPTS - record["attempts"]
        return {"success": False, "error": "Invalid OTP.", "remaining_attempts": remaining}

    # Success — create session and clean up OTP
    del OTP_STORE[mobile_number]
    token = secrets.token_hex(32)
    SESSION_STORE[mobile_number] = {"token": token, "created_at": time.time()}
    return {"success": True, "session_token": token}


def has_active_session(mobile_number: str) -> bool:
    record = SESSION_STORE.get(mobile_number)
    if not record:
        return False
    if time.time() - record["created_at"] > SESSION_EXPIRY_SECONDS:
        del SESSION_STORE[mobile_number]
        return False
    return True


def get_session_token(mobile_number: str) -> str | None:
    if has_active_session(mobile_number):
        return SESSION_STORE[mobile_number]["token"]
    return None

# ---------------------------------------------------------------------------
# Business logic helpers
# ---------------------------------------------------------------------------

def get_topup_eligible(mobile_number: str) -> list[dict]:
    user = USERS.get(mobile_number)
    if not user:
        return []
    eligible = []
    for pid, loan in user["prospects"].items():
        ratio = loan["outstanding"] / loan["principal"]
        if ratio < 0.60:
            max_topup = round(loan["principal"] * 0.40, 2)
            eligible.append({
                "prospect_number": pid,
                "loan_type": loan["loan_type"],
                "outstanding": loan["outstanding"],
                "max_topup_amount": max_topup,
                "eligibility_score": "HIGH" if ratio < 0.40 else "MEDIUM",
            })
    return eligible


_BASE_GOLD_RATE = 7250.0  # INR per gram, 22 carat


def get_live_gold_rate() -> dict:
    fluctuation = random.uniform(-30.0, 30.0)
    rate_22k = round(_BASE_GOLD_RATE + fluctuation, 2)
    return {
        "rate_22k_per_gram": rate_22k,
        "rate_24k_per_gram": round(rate_22k * (24 / 22), 2),
        "currency": "INR",
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "market_status": "OPEN",
    }

# ---------------------------------------------------------------------------
# URL / link generators
# ---------------------------------------------------------------------------

def generate_payment_link(mobile_number: str, prospect_number: str, amount: float) -> dict:
    raw = f"{mobile_number}|{prospect_number}|{amount}"
    token = base64.urlsafe_b64encode(raw.encode()).decode()
    return {
        "payment_url": f"https://pay.mockfintech.com/loan?token={token}",
        "amount": amount,
        "prospect_number": prospect_number,
        "expires_in": "30 minutes",
        "supported_methods": ["UPI", "Net Banking", "Debit Card", "Credit Card"],
    }


def generate_topup_url(prospect_number: str, max_topup_amount: float, eligibility_score: str) -> dict:
    raw = f"topup|{prospect_number}|{max_topup_amount}"
    token = base64.urlsafe_b64encode(raw.encode()).decode()
    return {
        "topup_url": f"https://apply.mockfintech.com/topup?token={token}",
        "prospect_number": prospect_number,
        "max_topup_amount": max_topup_amount,
        "eligibility_score": eligibility_score,
        "expires_in": "24 hours",
    }


def generate_encrypted_payment_link(
    session_cookie: str, ucid: str, payment_mode: str, total_dues: float
) -> dict:
    raw = f"{ucid}|{payment_mode}|{total_dues}|{session_cookie}"
    enc = hashlib.sha256(raw.encode()).hexdigest()[:32]
    token = base64.urlsafe_b64encode(f"{ucid}:{enc}".encode()).decode()
    return {
        "encrypted_url": f"https://secure.mockfintech.com/pay?enc={token}",
        "payment_mode": payment_mode,
        "total_dues": total_dues,
        "ucid": ucid,
        "expires_in": "15 minutes",
    }
