"""Fallback parser for other bank credit card PDFs (ICICI, SBI, Kotak, etc.)."""

from __future__ import annotations

import re
from typing import Any

from .common import ParserSpec, extract_card_label, money, new_transaction, parse_date


def parse_generic_card_statement(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fallback parser for other bank credit card PDFs (ICICI, SBI, Kotak, etc.)."""
    upper = text.upper()
    bank = "Credit card"
    for candidate in ("ICICI", "SBI", "KOTAK", "AMEX", "INDUSIND", "YES BANK", "RBL", "IDFC"):
        if candidate in upper:
            bank = candidate.title()
            break
    account = extract_card_label(text, bank)
    rows: list[dict[str, Any]] = []
    pattern = re.compile(
        r"^\s*(?P<date>\d{2}[/-]\d{2}[/-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(?P<rest>.+?)\s+(?:₹|Rs\.?|INR)?\s*(?P<amount>[\d,]+\.\d{2})\s*(?P<dc>CR|DR|Cr|Dr)?\s*$",
        re.M,
    )
    for match in pattern.finditer(text):
        rest = re.sub(r"\s+", " ", match.group("rest")).strip(" -|")
        if not rest or any(skip in rest.upper() for skip in ("PREVIOUS BALANCE", "TOTAL PAYMENT", "MINIMUM AMOUNT", "CREDIT LIMIT")):
            continue
        parsed_date = parse_date(match.group("date"))
        value = money(match.group("amount"))
        if not parsed_date or value is None or value == 0:
            continue
        dc = (match.group("dc") or "").upper()
        direction = "credit" if dc == "CR" else "debit"
        rows.append(
            new_transaction(
                parsed_date,
                rest,
                value,
                direction,
                source,
                account,
                "",
                "generic_credit_card_v1",
                custom_rules=custom_rules,
            )
        )
    if not rows:
        return [], ["Statement looked like a credit card PDF, but no transaction rows could be mapped cleanly."]
    return rows, []


SPEC = ParserSpec(
    id="generic_credit_card_v1",
    name="Other Credit Card PDFs",
    description="ICICI, SBI, Kotak, IDFC & generic card tables",
    kind="pdf",
    badge="C",
    matcher=lambda text, _fn: any(k in text.upper() for k in ("CREDIT CARD", "CARD STATEMENT", "PAYMENT DUE", "CARD NO")),
    parser=parse_generic_card_statement,
)
