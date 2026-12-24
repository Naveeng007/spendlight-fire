"""Statement parsing and classification registry for Spendlight."""

from __future__ import annotations

from typing import Any

from . import axis, generic_card, hdfc, hsbc, icici, upi_pdf
from .axis import parse_axis_statement
from .common import (
    CATEGORY_RULES,
    DEFAULT_PDF_PASSWORDS,
    ParserSpec,
    classify,
    extract_pdf_text,
    get_builtin_rules,
    money,
    new_transaction,
    normalized,
    parse_date,
)
from .csv_parser import parse_csv
from .generic_card import parse_generic_card_statement
from .hdfc import parse_hdfc_statement
from .hsbc import parse_hsbc_statement
from .icici import parse_icici_statement
from .upi_pdf import parse_upi_pdf

PARSERS: list[ParserSpec] = [
    axis.SPEC,
    hsbc.SPEC,
    icici.SPEC,
    hdfc.SPEC,
    upi_pdf.SPEC,
    generic_card.SPEC,
]


def list_parsers() -> list[dict[str, str]]:
    items = [
        {"id": p.id, "name": p.name, "description": p.description, "kind": p.kind, "badge": p.badge, "status": "Ready"}
        for p in PARSERS
    ]
    items.append(
        {
            "id": "csv_generic_v1",
            "name": "UPI & Bank CSV / TSV",
            "description": "Auto-detects date, narration, debit/credit & status",
            "kind": "csv",
            "badge": "CSV",
            "status": "Ready",
        }
    )
    return items


def parse_document_detailed(
    filename: str,
    content: bytes,
    password: str | None = None,
    custom_rules: list[dict[str, Any]] | None = None,
    candidate_passwords: tuple[str, ...] = DEFAULT_PDF_PASSWORDS,
) -> dict[str, Any]:
    lower = filename.lower()
    if lower.endswith((".csv", ".tsv")):
        rows, notices = parse_csv(content, filename, custom_rules=custom_rules)
        return {"rows": rows, "notices": notices, "error_code": None, "parser": "csv_generic_v1"}
    if lower.endswith(".pdf"):
        text, error, error_code = extract_pdf_text(content, password=password, candidate_passwords=candidate_passwords)
        if error:
            return {"rows": [], "notices": [error], "error_code": error_code, "parser": None}
        for spec in PARSERS:
            if spec.matcher(text, filename):
                rows, notices = spec.parser(text, filename, custom_rules)
                return {"rows": rows, "notices": notices, "error_code": None, "parser": spec.id}
        return {
            "rows": [],
            "notices": [
                "The PDF was read, but this statement format has no enabled parser yet. Add a parser in parsers/; the original file is not imported."
            ],
            "error_code": "unsupported_format",
            "parser": None,
        }
    return {"rows": [], "notices": ["Use a CSV, TSV, or PDF file."], "error_code": "unsupported_extension", "parser": None}


def parse_document(filename: str, content: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    result = parse_document_detailed(filename, content)
    return result["rows"], result["notices"]


__all__ = [
    "CATEGORY_RULES",
    "DEFAULT_PDF_PASSWORDS",
    "PARSERS",
    "ParserSpec",
    "classify",
    "extract_pdf_text",
    "get_builtin_rules",
    "list_parsers",
    "money",
    "new_transaction",
    "normalized",
    "parse_axis_statement",
    "parse_csv",
    "parse_date",
    "parse_document",
    "parse_document_detailed",
    "parse_generic_card_statement",
    "parse_hdfc_statement",
    "parse_hsbc_statement",
    "parse_icici_statement",
    "parse_upi_pdf",
]
