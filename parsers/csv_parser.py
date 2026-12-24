"""Generic CSV/TSV parser for PhonePe, GPay, Paytm, and bank exports."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from .common import money, new_transaction, normalized, parse_date

HEADER_HINTS = {
    "date",
    "transaction date",
    "txn date",
    "value date",
    "amount",
    "debit",
    "credit",
    "transaction details",
    "description",
    "narration",
    "remarks",
    "particulars",
    "transaction type",
}


def _first(row: dict[str, str], names: tuple[str, ...]) -> str:
    lower = {str(k).lower().strip(): str(v or "").strip() for k, v in row.items()}
    for name in names:
        if name in lower and lower[name]:
            return lower[name]
    return ""


def _find_header_offset(lines: list[str]) -> int:
    for idx, line in enumerate(lines[:25]):
        cells = {c.strip().lower() for c in line.split(",")}
        if len(cells & HEADER_HINTS) >= 2:
            return idx
    return 0


def _format_instrument(raw: str, prefix: str) -> str:
    if not raw:
        return f"{prefix} UPI" if prefix else "UPI / bank import"
    digits = re.findall(r"\d{4}$", raw.strip())
    if digits and ("X" in raw.upper() or "*" in raw):
        return f"{prefix or 'UPI'} • {digits[0]}"
    return raw.strip()


def parse_csv(
    content: bytes, source: str, custom_rules: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    decoded = content.decode("utf-8-sig", errors="replace")
    if not decoded.strip():
        return [], ["The CSV file is empty."]

    lines = decoded.splitlines()
    header_idx = _find_header_offset(lines)
    preamble = "\n".join(lines[:header_idx]).upper()
    app_prefix = "PhonePe" if "PHONEPE" in decoded.upper() or "PHONEPE" in source.upper() else (
        "Google Pay" if "GOOGLE PAY" in preamble or "GPAY" in preamble else (
            "Paytm" if "PAYTM" in preamble else ""
        )
    )

    body = "\n".join(lines[header_idx:])
    try:
        dialect = csv.Sniffer().sniff(body[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(body), dialect=dialect)
    if not reader.fieldnames:
        return [], ["The CSV has no header row."]

    rows: list[dict[str, Any]] = []
    failed = 0
    skipped_status = 0
    for row in reader:
        status = normalized(_first(row, ("status", "txn status", "transaction status", "state")))
        if status and any(bad in status for bad in ("FAIL", "PENDING", "DECLIN", "CANCEL", "REVERS")):
            skipped_status += 1
            continue

        parsed_date = parse_date(_first(row, ("date", "transaction date", "txn date", "value date", "datetime", "time", "posted date")))
        description = _first(
            row,
            ("description", "narration", "remarks", "particulars", "transaction details", "merchant", "paid to", "payee", "details", "note"),
        )
        if not parsed_date or not description:
            # Silently ignore trailing disclaimer/footer lines at the bottom of PhonePe CSVs
            if parsed_date or (description and not description.lower().startswith(("this is an automatically", "visit https://", "\"do not", "\"the contents"))):
                failed += 1
            continue

        debit = money(_first(row, ("debit", "withdrawal", "paid out", "dr amount", "debit amount")))
        credit = money(_first(row, ("credit", "deposit", "paid in", "cr amount", "credit amount")))
        amount = money(_first(row, ("amount", "transaction amount", "value", "amt")))
        type_value = normalized(_first(row, ("type", "transaction type", "dr/cr", "debit credit", "direction")))

        if debit is not None and debit != 0:
            amount, direction = debit, "debit"
        elif credit is not None and credit != 0:
            amount, direction = credit, "credit"
        elif amount is not None:
            is_credit = any(word in type_value for word in ("CR", "CREDIT", "RECEIVED", "DEPOSIT")) or amount < 0
            if "DR" in type_value or "DEBIT" in type_value or "PAID" in type_value:
                direction = "debit"
            elif is_credit and amount > 0:
                direction = "credit"
            else:
                direction = "debit"
        else:
            failed += 1
            continue

        raw_account = _first(row, ("account", "account name", "bank", "card", "payment method", "upi app", "credit/debit instrument", "instrument"))
        account = _format_instrument(raw_account, app_prefix)
        merchant_category = _first(row, ("category", "merchant category"))
        txn = new_transaction(
            parsed_date,
            description,
            abs(amount),
            direction,
            source,
            account,
            merchant_category,
            "csv_generic_v1",
            custom_rules=custom_rules,
        )
        ext_id = _first(row, ("transaction id", "txn id", "upi reference number", "reference", "utr", "time"))
        if ext_id:
            txn["external_id"] = ext_id
        rows.append(txn)

    notices: list[str] = []
    if failed:
        notices.append(f"{failed} row(s) were skipped because a date, description, or amount was missing.")
    if skipped_status:
        notices.append(f"{skipped_status} failed or pending transaction(s) were skipped.")
    return rows, notices
