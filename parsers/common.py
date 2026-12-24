"""Shared parsing, classification, and PDF extraction utilities for Spendlight."""

from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv


load_dotenv(Path.cwd() / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")


DATE_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y-%m-%d",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d %B %Y",
    "%b %d, %Y",
)

def _configured_pdf_passwords() -> tuple[str, ...]:
    raw = os.getenv("SPENDLIGHT_PDF_PASSWORDS", "[]")
    try:
        passwords = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("SPENDLIGHT_PDF_PASSWORDS must be a JSON array of strings.") from error
    if not isinstance(passwords, list) or any(not isinstance(password, str) for password in passwords):
        raise ValueError("SPENDLIGHT_PDF_PASSWORDS must be a JSON array of strings.")
    return tuple(password.strip() for password in passwords if password.strip())


DEFAULT_PDF_PASSWORDS = _configured_pdf_passwords()


def parse_date(value: str) -> str | None:
    value = re.sub(r"\s+", " ", (value or "").strip())
    value_date_only = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?(\s*[AP]M)?$", "", value, flags=re.I)
    for candidate in (value, value_date_only):
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                pass
    return None


def money(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", str(value).replace(",", ""))
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        return float(Decimal(cleaned))
    except InvalidOperation:
        return None


def normalized(description: str) -> str:
    return re.sub(r"\s+", " ", description.upper()).strip()


CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Groceries", ("DMART", "BIGBASKET", "BLINKIT", "ZEPTO", "INSTAMART", "GROCER", "SUPER MARKET", "SUPERMARKET", "JIOMART", "MILK", "BREAD", "MOTHER DAIRY", "PANEER", "PROVISION STORE")),
    ("Food & dining", ("SWIGGY", "ZOMATO", "ETERNAL LIMITED", "RESTAURANT", "CAFE", "COFFEE", "PIZZA", "EATS", "KITCHEN", "BAKERY", "STARBUCKS", "MCDONALD", "DOMINOS", "KFC", "NATURAL RETAI", "BHAWAN", "SWEETS", "DHABA", "MOMOS", "BIRYANI", "BHANDAR")),
    ("Fuel", ("FUEL", "PETROL", "PETROLIUM", "DIESEL", "SERVICE STATION", "FILLING STATION", "HPCL", "IOCL", "BPCL", "INDIAN OIL", "BHARAT PETROLEUM", "SHELL")),
    ("Travel", ("UBER", "OLA", "RAPIDO", "IRCTC", "RAILWAY", "AIRLINE", "INDIGO", "AIR INDIA", "HOTEL", "MAKEMYTRIP", "GOIBIBO", "YATRA", "METRO", "DMRC", "TRAVEL", "REDBUS", "FASTAG", "PARKING", "TOLL")),
    ("Shopping", ("AMAZON", "FLIPKART", "MYNTRA", "AJIO", "MEESHO", "MALL", "RETAIL", "NYKAA", "CROMA", "RELIANCE DIGITAL", "DECATHLON", "IKEA", "MR DIY", "KALYANJWLR", "KALYAN JEWELLERS", "SMC INTERNATIONAL")),
    ("Bills & utilities", ("ELECTRIC", "WATER", "GAS", "BROADBAND", "AIRTEL", "JIO", "VODAFONE", "VI ", "RECHARGE", "UTILITY", "CRED UTILITY", "BESCOM", "TATA POWER", "ACT FIBERNET", "POSTPAID", "POLICYBAZAAR")),
    ("Entertainment", ("NETFLIX", "SPOTIFY", "YOUTUBE", "PRIME VIDEO", "HOTSTAR", "BOOKMYSHOW", "BIGTREE ENTERTAINMENT", "STEAM", "PVR", "INOX", "SONY LIV")),
    ("Health", ("PHARMACY", "PHARMA", "HOSPITAL", "CLINIC", "MEDICAL", "MEDICOS", "CHEMIST", "PATHLABS", "APOLLO", "PHARMEASY", "1MG", "NETMEDS", "DIAGNOSTIC")),
    ("Education", ("UDEMY", "COURSERA", "SCHOOL", "COLLEGE", "TUITION", "BOOKS", "EXAM")),
    ("Rent & housing", ("RENT", "NOBROKER", "MYGATE", "MAINTENANCE", "SOCIETY")),
    ("Investments", ("ZERODHA", "GROWW", "KUVERA", "COIN", "MUTUAL FUND", "INDMONEY", "SIP ", "NPS", "PPF")),
    ("Fees & taxes", ("JOINING FEE", "ANNUAL FEE", "IGST", "CGST", "SGST", "LATE PAYMENT", "SURCHARGE")),
]


def get_builtin_rules() -> dict[str, Any]:
    return {
        "excluded_types": [
            {"type": "card_payment", "label": "Credit card bill payments", "keywords": "PAYMENT RECEIVED, CARD PAYMENT, BBPS PAYMENT, CRED, TO <CARD>"},
            {"type": "transfer", "label": "Self / own-account transfers", "keywords": "SELF TRANSFER, TO SELF, OWN ACCOUNT, IMPS/SELF, NEFT/SELF, UPI/SELF"},
            {"type": "duplicate", "label": "Same-merchant nearby duplicates", "keywords": "Same merchant, amount & direction within ±2 days"},
        ],
        "category_keywords": [
            {"category": cat, "keywords": ", ".join(words[:6]) + ("…" if len(words) > 6 else "")}
            for cat, words in CATEGORY_RULES
        ],
    }


def classify(
    description: str,
    merchant_category: str = "",
    direction: str = "debit",
    custom_rules: list[dict[str, Any]] | None = None,
    is_credit_card: bool = False,
) -> dict[str, Any]:
    """Return transparent classifications; CC-provided categories take high priority."""
    text = normalized(f"{description} {merchant_category}")

    # 1. Resolve category with CC-provided merchant_category at high priority.
    category = "Other"
    category_reason = ""
    if merchant_category and merchant_category.strip():
        mc_upper = normalized(merchant_category)
        matched_cat = None
        for proposed, words in CATEGORY_RULES:
            if mc_upper == normalized(proposed) or any(word in mc_upper for word in words):
                matched_cat = proposed
                break
        category = matched_cat or merchant_category.strip().title()
        category_reason = f"Statement category: {merchant_category.strip()}"

    # 2. Custom rules (can tag uncategorised items, or override type/exclusion).
    custom_match = None
    if custom_rules:
        for rule in custom_rules:
            pattern = (rule.get("pattern") or "").strip()
            if pattern and normalized(pattern) in text:
                custom_match = rule
                break

    if category == "Other" and custom_match:
        category = custom_match.get("category") or "Other"
        category_reason = f"Custom rule matched '{custom_match['pattern']}'"

    if category == "Other":
        for proposed, words in CATEGORY_RULES:
            if any(word in text for word in words):
                category = proposed
                break

    # 3. Determine transaction type & exclusion.
    txn_type = "expense" if direction == "debit" else ("refund" if is_credit_card else "income")
    ignored = False
    reason = category_reason

    if re.search(r"PAYMENT RECEIVED|CARD PAYMENT|CREDIT CARD BILL|BBPS.*PAYMENT|CC PAYMENT|CRED\s*CLUB|CRED\.CLUB|CRED PAY|CRED CCBP|BILLPAY.*CARD", text) or (
        direction == "credit" and re.search(r"^TO\s+\d{4}\s+\d{4}", text)
    ):
        txn_type, category, ignored, reason = (
            "card_payment",
            "Transfers",
            True,
            "Credit-card payment; excluded from spending",
        )
    elif re.search(r"CASHBACK|REBATE|REWARD POINT", text):
        txn_type, category, reason = "cashback", "Cashback & rewards", "Cashback or reward credit"
    elif re.search(
        r"SELF TRANSFER|TO SELF|OWN ACCOUNT|ACCOUNT TRANSFER|FUND TRANSFER|IMPS/SELF|NEFT/SELF|UPI/SELF|MONEY ADDED TO UPI LITE|PAID TO BANK ACCOUNT|PAID TO X{4,}\d{4}",
        text,
    ):
        txn_type, category, ignored, reason = (
            "transfer",
            "Transfers",
            True,
            "Likely transfer between your accounts",
        )
    elif direction == "credit" and (is_credit_card or re.search(r"REFUND|REVERSAL|REVERSED", text)):
        txn_type, reason = "refund", reason or "Merchant refund or reversal"
    elif custom_match:
        txn_type = custom_match.get("transaction_type") or txn_type
        ignored = bool(custom_match.get("is_ignored"))
        reason = f"Custom rule matched '{custom_match['pattern']}'"

    return {
        "category": category,
        "transaction_type": txn_type,
        "is_ignored": ignored,
        "rule_reason": reason,
    }


def new_transaction(
    date: str,
    description: str,
    amount: float,
    direction: str,
    source: str,
    account: str = "",
    merchant_category: str = "",
    parser: str = "generic",
    custom_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    result = classify(
        description,
        merchant_category,
        direction,
        custom_rules=custom_rules,
        is_credit_card=("credit_card" in parser),
    )
    return {
        "date": date,
        "description": description.strip(),
        "merchant_category": merchant_category.strip(),
        "amount": abs(float(amount)),
        "direction": direction,
        "source": source,
        "account": account or "Imported account",
        "category": result["category"],
        "transaction_type": result["transaction_type"],
        "is_ignored": result["is_ignored"],
        "rule_reason": result["rule_reason"],
        "parser": parser,
    }


def extract_card_label(text: str, bank_name: str) -> str:
    match = re.search(r"CARD\s*(?:NO|NUMBER)?\s*[:#]?\s*([0-9Xx*]{4,}[\s\-]*[0-9Xx*]*\d{4})", text, flags=re.I)
    if match:
        digits = re.findall(r"\d{4}", match.group(1))
        if digits:
            return f"{bank_name} • {digits[-1]}"
    last4 = re.search(r"(?:XX|XXXX|\*{4,})\s*(\d{4})", text, flags=re.I)
    if last4:
        return f"{bank_name} • {last4.group(1)}"
    return f"{bank_name} credit card"


def _extract_with_pymupdf(
    content: bytes, password: str | None = None, candidate_passwords: tuple[str, ...] = DEFAULT_PDF_PASSWORDS
) -> tuple[str, str | None, str | None]:
    try:
        import pymupdf
    except ImportError:
        return "", None, "missing_pymupdf"
    try:
        doc = pymupdf.open(stream=content, filetype="pdf")
        if doc.needs_pass:
            unlocked = False
            if password:
                unlocked = bool(doc.authenticate(password))
                if not unlocked:
                    doc.close()
                    return "", "Incorrect PDF password. Please check and try again.", "bad_password"
            else:
                for cand in candidate_passwords:
                    if cand and doc.authenticate(cand):
                        unlocked = True
                        break
            if not unlocked:
                doc.close()
                return "", "This PDF is password-protected. Enter the statement password to unlock it locally.", "needs_password"
        text = "\n".join(page.get_text("text", sort=True) or "" for page in doc)
        doc.close()
        if not text.strip():
            return "", "No selectable text was found in this PDF (it may be a scanned image).", "empty_pdf"
        return text, None, None
    except Exception as exc:
        return "", f"This PDF could not be read: {exc}.", "read_error"


def extract_pdf_text(
    content: bytes, password: str | None = None, candidate_passwords: tuple[str, ...] = DEFAULT_PDF_PASSWORDS
) -> tuple[str, str | None, str | None]:
    pypdf_error: str | None = None
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            unlocked = False
            if password:
                unlocked = reader.decrypt(password) != 0
                if not unlocked:
                    return "", "Incorrect PDF password. Please check and try again.", "bad_password"
            else:
                for cand in candidate_passwords:
                    if cand and reader.decrypt(cand) != 0:
                        unlocked = True
                        break
            if not unlocked:
                return "", "This PDF is password-protected. Enter the statement password to unlock it locally.", "needs_password"
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        if text.strip():
            return text, None, None
        pypdf_error = "No selectable text was found in this PDF (it may be a scanned image)."
    except ImportError:
        pypdf_error = "PDF support needs pypdf or pymupdf. Run: python3 -m pip install -r requirements.txt"
    except Exception as exc:
        pypdf_error = f"This PDF could not be read: {exc}."

    text, mupdf_err, mupdf_code = _extract_with_pymupdf(content, password=password, candidate_passwords=candidate_passwords)
    if text:
        return text, None, None
    if mupdf_code in {"needs_password", "bad_password", "empty_pdf"}:
        return "", mupdf_err, mupdf_code
    if mupdf_err:
        return "", mupdf_err, mupdf_code
    return "", pypdf_error, "read_error"


@dataclass(frozen=True)
class ParserSpec:
    id: str
    name: str
    description: str
    kind: str  # "pdf" | "csv"
    badge: str
    matcher: Callable[[str, str], bool]
    parser: Callable[[str, str, list[dict[str, Any]] | None], tuple[list[dict[str, Any]], list[str]]]
