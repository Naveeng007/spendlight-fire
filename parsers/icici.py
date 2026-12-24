"""ICICI Bank & Amazon Pay ICICI credit card statement parser."""

from __future__ import annotations

import re
from typing import Any

from .common import ParserSpec, extract_card_label, money, new_transaction, parse_date


def parse_icici_statement(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse ICICI Bank (Sapphiro, Coral, etc.) and Amazon Pay ICICI statements."""
    upper = text.upper()
    is_amazon = "AMAZON PAY" in upper and "ICICI" in upper
    bank_label = "ICICI Amazon" if is_amazon else "ICICI"
    account = extract_card_label(text, bank_label)

    # Restrict to the transaction section before Terms & Conditions / illustrations.
    end_match = re.search(r"MOST IMPORTANT TERMS AND CONDITIONS|#\s*INTERNATIONAL SPENDS", text, flags=re.I)
    body = text[: end_match.start()] if end_match else text

    # Split on DD/MM/YYYY followed by a numeric SerNo (8-14 digits) so wrapped lines join cleanly.
    chunks = re.split(r"(?=\b\d{2}/\d{2}/\d{4}\s+\d{8,14}\b)", body)
    pattern = re.compile(
        r"^(?P<date>\d{2}/\d{2}/\d{4})\s+(?P<serno>\d{8,14})\s+(?P<rest>.+?)\s+(?P<points>\d{1,6})\s+(?P<amount>[\d,]+\.\d{2})\s*(?P<dc>CR|DR)?\b",
        re.I,
    )
    rows: list[dict[str, Any]] = []
    seen_sernos: set[str] = set()
    for chunk in chunks:
        collapsed = re.sub(r"\s+", " ", chunk).strip()
        match = pattern.match(collapsed)
        if not match:
            continue
        serno = match.group("serno")
        if serno in seen_sernos:
            continue
        seen_sernos.add(serno)
        parsed_date = parse_date(match.group("date"))
        value = money(match.group("amount"))
        rest = match.group("rest").strip(" -|")
        if not parsed_date or value is None or not rest:
            continue
        dc = (match.group("dc") or "").upper()
        direction = "credit" if dc == "CR" else "debit"
        txn = new_transaction(
            parsed_date,
            rest,
            value,
            direction,
            source,
            account,
            "",
            "icici_credit_card_v1",
            custom_rules=custom_rules,
        )
        txn["external_id"] = serno
        rows.append(txn)

    if not rows:
        return [], ["ICICI credit card layout was recognised, but no transaction rows could be read."]
    return rows, []


SPEC = ParserSpec(
    id="icici_credit_card_v1",
    name="ICICI & Amazon Pay Credit Cards",
    description="ICICI Sapphiro, Coral & Amazon Pay ICICI PDFs",
    kind="pdf",
    badge="IC",
    matcher=lambda text, _fn: "ICICI" in text.upper() and ("CREDIT CARD" in text.upper() or "CREDIT SUMMARY" in text.upper() or "AMAZON PAY" in text.upper()),
    parser=parse_icici_statement,
)
