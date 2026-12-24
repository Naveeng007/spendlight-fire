"""UPI statement PDF parser (PhonePe, Google Pay, Paytm, BHIM)."""

from __future__ import annotations

import re
from typing import Any

from .common import ParserSpec, money, new_transaction, parse_date


def parse_upi_pdf(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse UPI transaction statement PDFs (PhonePe, Google Pay, Paytm, BHIM)."""
    upper = text.upper()
    if "PHONEPE" in upper:
        account = "PhonePe UPI"
    elif "GOOGLE PAY" in upper or "GPAY" in upper:
        account = "Google Pay UPI"
    elif "PAYTM" in upper:
        account = "Paytm UPI"
    else:
        account = "UPI Statement"

    rows: list[dict[str, Any]] = []
    line_pattern = re.compile(
        r"(?P<date>\d{2}[/-]\d{2}[/-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3}\s+\d{1,2},\s+\d{4})"
        r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)?\s+"
        r"(?P<rest>.*?)\s+"
        r"(?P<sign>[+-])?\s*(?:₹|Rs\.?|INR)?\s*(?P<amount>[\d,]+(?:\.\d{1,2})?)\s*(?P<dc>DR|CR|DEBIT|CREDIT)?\b",
        re.I,
    )
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line or any(skip in line.upper() for skip in ("OPENING BALANCE", "CLOSING BALANCE", "TOTAL DEBIT", "TOTAL CREDIT")):
            continue
        match = line_pattern.search(line)
        if not match:
            continue
        parsed_date = parse_date(match.group("date"))
        value = money(match.group("amount"))
        rest = match.group("rest").strip(" -|:")
        if not parsed_date or value is None or value == 0 or not rest:
            continue
        if re.search(r"\b(FAILED|DECLINED|PENDING)\b", line, flags=re.I):
            continue
        sign = match.group("sign") or ""
        dc = (match.group("dc") or "").upper()
        if sign == "+" or dc in {"CR", "CREDIT"} or re.search(r"\b(RECEIVED FROM|CREDITED|CASHBACK)\b", rest, flags=re.I):
            direction = "credit"
        else:
            direction = "debit"
        rest = re.sub(r"^(?:Paid to|Received from|Payment to)\s+", "", rest, flags=re.I).strip()
        rows.append(
            new_transaction(
                parsed_date,
                rest,
                value,
                direction,
                source,
                account,
                "",
                "upi_pdf_v1",
                custom_rules=custom_rules,
            )
        )
    if not rows:
        return [], ["UPI PDF layout was recognised, but no complete transaction rows could be extracted."]
    return rows, []


SPEC = ParserSpec(
    id="upi_pdf_v1",
    name="UPI Statement PDFs",
    description="PhonePe, Google Pay, Paytm & BHIM PDF exports",
    kind="pdf",
    badge="₹",
    matcher=lambda text, fn: any(k in text.upper() or k in fn.upper() for k in ("PHONEPE", "GOOGLE PAY", "GPAY", "PAYTM", "UPI STATEMENT", "PAID TO")),
    parser=parse_upi_pdf,
)
