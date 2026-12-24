"""Axis Bank credit card statement parser."""

from __future__ import annotations

import re
from typing import Any

from .common import ParserSpec, extract_card_label, money, new_transaction, parse_date


def parse_axis_statement(
    text: str, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse the Axis account-summary table: DATE | DETAILS | CATEGORY | AMOUNT."""
    upper = text.upper()
    anchor = upper.find("ACCOUNT SUMMARY")
    if anchor < 0:
        return [], ["No Axis Account Summary table was found."]
    body = text[anchor:]
    end = re.search(r"\*{2,}\s*END OF STATEMENT", body, flags=re.I)
    if end:
        body = body[: end.start()]

    account = extract_card_label(body, "Axis")
    rows: list[dict[str, Any]] = []
    chunks = re.split(r"(?=\b\d{2}/\d{2}/\d{4}\b)", body)
    pattern = re.compile(
        r"^(?P<date>\d{2}/\d{2}/\d{4})\s+(?P<rest>.+?)\s+(?P<amount>[\d,]+(?:\.\d{2})?)\s*(?P<dc>DR|CR)\b",
        re.I,
    )
    known_categories = (
        "FUEL",
        "TRAVEL",
        "DINING",
        "GROCERY",
        "GROCERIES",
        "SHOPPING",
        "UTILITY",
        "UTILITIES",
        "ENTERTAINMENT",
        "MEDICAL",
        "HEALTH",
        "EDUCATION",
        "OTHER",
    )
    for chunk in chunks:
        collapsed = re.sub(r"\s+", " ", chunk).strip()
        match = pattern.match(collapsed)
        if not match:
            continue
        rest = match.group("rest").strip(" -|")
        if not rest:
            continue
        merchant_category = ""
        for candidate in known_categories:
            if rest.upper().endswith(" " + candidate):
                rest, merchant_category = rest[: -len(candidate)].strip(), candidate.title()
                break
        parsed_date = parse_date(match.group("date"))
        value = money(match.group("amount"))
        if parsed_date and value is not None:
            direction = "debit" if match.group("dc").upper() == "DR" else "credit"
            rows.append(
                new_transaction(
                    parsed_date,
                    rest,
                    value,
                    direction,
                    source,
                    account,
                    merchant_category,
                    "axis_credit_card_v1",
                    custom_rules=custom_rules,
                )
            )
    if not rows:
        return [], ["Axis layout was recognised, but no complete transaction rows could be read."]
    return rows, []


SPEC = ParserSpec(
    id="axis_credit_card_v1",
    name="Axis Bank Credit Cards",
    description="Visa Privilege & Axis Account Summary PDFs",
    kind="pdf",
    badge="A",
    matcher=lambda text, _fn: "AXIS BANK" in text.upper() and "ACCOUNT SUMMARY" in text.upper(),
    parser=parse_axis_statement,
)
