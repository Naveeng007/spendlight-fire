"""HSBC credit card statement parser."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .common import ParserSpec, extract_card_label, money, new_transaction


def _infer_hsbc_year(text: str) -> tuple[int, int, int]:
    """Extract statement (start_year, end_year, start_month) from HSBC Statement period."""
    period = re.search(
        r"(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})\s+To\s+(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})",
        text,
        flags=re.I,
    )
    if period:
        start_month = datetime.strptime(period.group(2)[:3], "%b").month
        end_year = int(period.group(6))
        start_year = int(period.group(3))
        return start_year, end_year, start_month
    any_year = re.search(r"\b(20\d{2})\b", text)
    yr = int(any_year.group(1)) if any_year else datetime.now().year
    return yr, yr, 1


def parse_hsbc_statement(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse HSBC Credit Card statements (DDMMM dates, Statement period year inference)."""
    account = extract_card_label(text, "HSBC")
    start_year, end_year, start_month = _infer_hsbc_year(text)
    rows: list[dict[str, Any]] = []
    pattern = re.compile(
        r"^\s*(?P<day>\d{2})\s*(?P<mon>[A-Za-z]{3})\s+(?P<rest>.+?)\s+(?P<amount>[\d,]+\.\d{2})\s*(?P<dc>CR|DR)?\s*$",
        re.I | re.M,
    )
    skip_phrases = (
        "NET OUTSTANDING BALANCE",
        "OPENING BALANCE",
        "AVAILABLE CREDIT LIMIT",
        "TOTAL PURCHASE OUTSTANDING",
        "TOTAL CASH OUTSTANDING",
        "TOTAL LOAN OUTSTANDING",
    )
    for match in pattern.finditer(text):
        rest = re.sub(r"\s+", " ", match.group("rest")).strip(" -|")
        if not rest or any(skip in rest.upper() for skip in skip_phrases):
            continue
        day = int(match.group("day"))
        mon_str = match.group("mon").title()
        try:
            mon_num = datetime.strptime(mon_str, "%b").month
        except ValueError:
            continue
        year = start_year if (start_year != end_year and mon_num >= start_month) else end_year
        parsed_date = f"{year:04d}-{mon_num:02d}-{day:02d}"
        value = money(match.group("amount"))
        if value is None:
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
                "hsbc_credit_card_v1",
                custom_rules=custom_rules,
            )
        )
    if not rows:
        return [], ["HSBC credit card layout was recognised, but no transaction rows could be read."]
    return rows, []


SPEC = ParserSpec(
    id="hsbc_credit_card_v1",
    name="HSBC Credit Cards",
    description="HSBC Premier & Credit Card statement PDFs",
    kind="pdf",
    badge="HS",
    matcher=lambda text, _fn: "HSBC" in text.upper() and ("CREDIT CARD STATEMENT" in text.upper() or "TRANSACTION DETAILS" in text.upper()),
    parser=parse_hsbc_statement,
)
