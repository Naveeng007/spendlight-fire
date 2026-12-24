"""HDFC Bank credit card statement parser."""

from __future__ import annotations

import re
from typing import Any

from .common import ParserSpec, extract_card_label, money, new_transaction, parse_date


def parse_hdfc_statement(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse HDFC Bank credit card statements (Domestic / International transactions)."""
    account = extract_card_label(text, "HDFC")
    rows: list[dict[str, Any]] = []
    pattern = re.compile(
        r"^\s*(?P<date>\d{2}/\d{2}/\d{4})(?:\s+\d{2}:\d{2}(?::\d{2})?)?\s+(?P<rest>.+?)\s+(?P<amount>[\d,]+\.\d{2})\s*(?P<dc>Cr|Dr)?\s*$",
        re.I | re.M,
    )
    for match in pattern.finditer(text):
        rest = re.sub(r"\s+", " ", match.group("rest")).strip(" -|")
        if not rest or any(skip in rest.upper() for skip in ("OPENING BALANCE", "TOTAL DUES", "MINIMUM AMOUNT")):
            continue
        parsed_date = parse_date(match.group("date"))
        value = money(match.group("amount"))
        if not parsed_date or value is None:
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
                "hdfc_credit_card_v1",
                custom_rules=custom_rules,
            )
        )
    if not rows:
        return [], ["HDFC credit card layout was recognised, but no transaction rows could be read."]
    return rows, []


SPEC = ParserSpec(
    id="hdfc_credit_card_v1",
    name="HDFC Bank Credit Cards",
    description="HDFC Credit Card monthly statement PDFs",
    kind="pdf",
    badge="H",
    matcher=lambda text, _fn: "HDFC BANK" in text.upper() and ("CREDIT CARD" in text.upper() or "DOMESTIC TRANSACTIONS" in text.upper()),
    parser=parse_hdfc_statement,
)
