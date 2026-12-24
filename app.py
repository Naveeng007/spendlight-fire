#!/usr/bin/env python3
"""Local HTTP server and SQLite API for Spendlight."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import mimetypes
import os
import re
import sqlite3
from datetime import date
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from platformdirs import user_data_path

from parsers import get_builtin_rules, list_parsers, new_transaction, parse_document_detailed

ROOT = Path(__file__).resolve().parent
data_dir = os.getenv("SPENDLIGHT_DATA_DIR", "").strip()
DATA = Path(data_dir).expanduser() if data_dir else user_data_path("Spendlight", appauthor=False)
if not DATA.is_absolute():
    DATA = ROOT / DATA
DB_PATH = DATA / "spendlight.db"
STATIC = ROOT / "spendlight" / "static"


def db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def setup() -> None:
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, description TEXT NOT NULL, merchant_category TEXT DEFAULT '',
            amount REAL NOT NULL, direction TEXT NOT NULL, source TEXT NOT NULL, account TEXT NOT NULL,
            category TEXT NOT NULL, transaction_type TEXT NOT NULL, is_ignored INTEGER NOT NULL DEFAULT 0,
            is_duplicate INTEGER NOT NULL DEFAULT 0, duplicate_of INTEGER, rule_reason TEXT DEFAULT '',
            parser TEXT DEFAULT '', note TEXT DEFAULT '', fingerprint TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
        CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions(category);
        CREATE TABLE IF NOT EXISTS rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern TEXT NOT NULL,
            category TEXT NOT NULL,
            transaction_type TEXT NOT NULL DEFAULT 'expense',
            is_ignored INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS fire_plans (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            settings TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        UPDATE transactions SET transaction_type='refund'
        WHERE direction='credit' AND transaction_type='income' AND parser LIKE '%credit_card%';
        """)


def json_response(handler: SimpleHTTPRequestHandler, body: object, status: int = 200) -> None:
    raw = json.dumps(body, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(raw)


def fingerprint(txn: dict) -> str:
    # Idempotency is deliberately strict enough to retain same-day separate purchases when an external_id is present.
    parts = [txn["date"], txn["description"].upper().strip(), f'{txn["amount"]:.2f}', txn["direction"], txn["account"].upper()]
    if txn.get("external_id"):
        parts.append(str(txn["external_id"]).strip())
    payload = "|".join(parts)
    return hashlib.sha256(payload.encode()).hexdigest()


def detect_duplicates(con: sqlite3.Connection, transaction_id: int, txn: dict) -> None:
    if txn["is_ignored"] or txn["transaction_type"] in {"card_payment", "transfer"}:
        return
    rows = con.execute(
        """
        SELECT id, date, description, amount, source FROM transactions
        WHERE id != ? AND direction = ? AND is_ignored = 0 AND transaction_type = 'expense'
          AND ABS(amount - ?) < 0.01 AND date BETWEEN date(?, '-2 day') AND date(?, '+2 day')
        ORDER BY id LIMIT 5
        """,
        (transaction_id, txn["direction"], txn["amount"], txn["date"], txn["date"]),
    ).fetchall()
    target = next((r for r in rows if r["description"].upper().strip() == txn["description"].upper().strip()), None)
    if target:
        # Keep both rows visible; users can reverse this classification in the drawer.
        con.execute(
            "UPDATE transactions SET is_duplicate=1, duplicate_of=?, rule_reason=? WHERE id=?",
            (target["id"], f"Likely duplicate of #{target['id']} ({target['source']})", transaction_id),
        )


TRANSFER_HINT_RE = re.compile(
    r"CRED|BBPS|BILLPAY|CARD PAYMENT|PAYMENT RECEIVED|CC PAYMENT|TRANSFER|SELF|OWN|NEFT|IMPS|UPI",
    re.I,
)


def detect_cyclic_transfers(con: sqlite3.Connection, transaction_id: int, txn: dict) -> None:
    """Detect matching debit/credit pairs across different accounts (self-transfers & CC bill payments)."""
    opposite = "credit" if txn["direction"] == "debit" else "debit"
    rows = con.execute(
        """
        SELECT id, date, description, account, transaction_type, is_ignored FROM transactions
        WHERE id != ? AND direction = ? AND account != ?
          AND ABS(amount - ?) < 0.01
          AND date BETWEEN date(?, '-3 day') AND date(?, '+3 day')
        ORDER BY id LIMIT 5
        """,
        (transaction_id, opposite, txn["account"], txn["amount"], txn["date"], txn["date"]),
    ).fetchall()
    if not rows:
        return
    for match in rows:
        txn_is_transferish = txn["transaction_type"] in {"card_payment", "transfer"} or bool(
            TRANSFER_HINT_RE.search(txn["description"])
        )
        match_is_transferish = match["transaction_type"] in {"card_payment", "transfer"} or bool(
            TRANSFER_HINT_RE.search(match["description"])
        )
        if not (txn_is_transferish or match_is_transferish):
            continue
        pair_type = (
            "card_payment"
            if ("card_payment" in (txn["transaction_type"], match["transaction_type"]) or "CARD" in (txn["description"] + match["description"]).upper() or "BBPS" in (txn["description"] + match["description"]).upper() or "CRED" in (txn["description"] + match["description"]).upper())
            else "transfer"
        )
        con.execute(
            "UPDATE transactions SET is_ignored=1, transaction_type=?, category='Transfers', rule_reason=? WHERE id=?",
            (pair_type, f"Cyclic {pair_type.replace('_', ' ')} matched with #{match['id']} ({match['account']})", transaction_id),
        )
        con.execute(
            "UPDATE transactions SET is_ignored=1, transaction_type=?, category='Transfers', rule_reason=? WHERE id=?",
            (pair_type, f"Cyclic {pair_type.replace('_', ' ')} matched with #{transaction_id} ({txn['account']})", match["id"]),
        )
        break


def load_custom_rules(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT id, pattern, category, transaction_type, is_ignored FROM rules ORDER BY id DESC").fetchall()]


def dates(query: dict[str, list[str]]) -> tuple[str, str]:
    today = date.today()
    start = query.get("from", [f"{today.year}-01-01"])[0] or "1970-01-01"
    end = query.get("to", [today.isoformat()])[0] or "2099-12-31"
    return start, end


def expense_where(query: dict[str, list[str]], include_ignored: bool = False) -> tuple[str, list]:
    start, end = dates(query)
    clauses, values = ["date BETWEEN ? AND ?"], [start, end]
    if not include_ignored:
        clauses.append("is_ignored=0 AND is_duplicate=0")
    if category := query.get("category", [""])[0]:
        clauses.append("category=?")
        values.append(category)
    if account := query.get("account", [""])[0]:
        clauses.append("account=?")
        values.append(account)
    if source := query.get("source", [""])[0]:
        clauses.append("source=?")
        values.append(source)
    if txn_type := query.get("type", [""])[0]:
        clauses.append("transaction_type=?")
        values.append(txn_type)
    if search := query.get("search", [""])[0].strip():
        clauses.append("description LIKE ?")
        values.append(f"%{search}%")
    return " AND ".join(clauses), values


def insert_transactions(rows: list[dict]) -> tuple[int, int]:
    added = duplicate = 0
    with db() as con:
        for txn in rows:
            code = fingerprint(txn)
            try:
                cursor = con.execute(
                    """
                    INSERT INTO transactions (date,description,merchant_category,amount,direction,source,account,category,transaction_type,is_ignored,rule_reason,parser,fingerprint)
                    VALUES (:date,:description,:merchant_category,:amount,:direction,:source,:account,:category,:transaction_type,:is_ignored,:rule_reason,:parser,:fingerprint)
                    """,
                    {**txn, "is_ignored": int(txn["is_ignored"]), "fingerprint": code},
                )
                detect_duplicates(con, cursor.lastrowid, txn)
                detect_cyclic_transfers(con, cursor.lastrowid, txn)
                added += 1
            except sqlite3.IntegrityError:
                duplicate += 1
    return added, duplicate


def seed_demo() -> int:
    with db() as con:
        if con.execute("SELECT 1 FROM transactions LIMIT 1").fetchone():
            return 0
        custom_rules = load_custom_rules(con)
    examples = [
            ("2025-01-02", "SAMPLE FUEL STATION", 10.00, "debit", "Sample card statement", "Sample Card • 1111", "Fuel"),
            ("2025-01-03", "SAMPLE CASHBACK", 1.00, "credit", "Sample card statement", "Sample Card • 1111", ""),
            ("2025-01-04", "SAMPLE TRAVEL SERVICE", 2.00, "debit", "Sample card statement", "Sample Card • 1111", "Travel"),
            ("2025-01-05", "SAMPLE CAFE", 3.00, "debit", "Sample UPI export", "Sample UPI", ""),
            ("2025-01-06", "SAMPLE GROCERY STORE", 4.00, "debit", "Sample UPI export", "Sample UPI", ""),
            ("2025-01-07", "SAMPLE STREAMING SERVICE", 5.00, "debit", "Sample card statement", "Sample Card • 1111", ""),
            ("2025-01-08", "SAMPLE CARD PAYMENT", 6.00, "credit", "Sample card statement", "Sample Card • 1111", ""),
            ("2025-01-08", "SAMPLE CARD PAYMENT", 6.00, "debit", "Sample UPI export", "Sample UPI", ""),
            ("2025-01-09", "SAMPLE TRANSIT", 7.00, "debit", "Sample UPI export", "Sample UPI", ""),
            ("2025-01-10", "SAMPLE ONLINE SHOP", 8.00, "debit", "Sample card statement", "Sample Card • 1111", ""),
    ]
    return insert_transactions([new_transaction(*row, parser="demo", custom_rules=custom_rules) for row in examples])[0]


class SpendlightHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # keep terminal calm
        return

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self.api_get(parsed)
            return
        path = STATIC / ("index.html" if parsed.path == "/" else parsed.path.lstrip("/"))
        if not path.is_file() or (STATIC not in path.parents and path != STATIC):
            self.send_error(404)
            return
        content = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(path))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        self.api_write("POST")

    def do_PATCH(self) -> None:
        self.api_write("PATCH")

    def do_DELETE(self) -> None:
        self.api_write("DELETE")

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return {}

    def api_get(self, parsed) -> None:
        query = parse_qs(parsed.query)
        path = parsed.path
        if path == "/api/overview":
            where, params = expense_where(query)
            net_expr = "CASE WHEN direction='debit' AND transaction_type='expense' THEN amount WHEN direction='credit' AND transaction_type='refund' THEN -amount ELSE 0 END"
            spend_filter = "( (direction='debit' AND transaction_type='expense') OR (direction='credit' AND transaction_type='refund') )"
            with db() as con:
                total = con.execute(
                    f"""
                    SELECT
                        ROUND(COALESCE(SUM({net_expr}), 0), 2) value,
                        ROUND(COALESCE(SUM(CASE WHEN direction='debit' AND transaction_type='expense' THEN amount ELSE 0 END), 0), 2) gross_total,
                        ROUND(COALESCE(SUM(CASE WHEN direction='credit' AND transaction_type='refund' THEN amount ELSE 0 END), 0), 2) refunds,
                        SUM(CASE WHEN direction='debit' AND transaction_type='expense' THEN 1 ELSE 0 END) count
                    FROM transactions WHERE {where} AND {spend_filter}
                    """,
                    params,
                ).fetchone()
                cashback = con.execute(
                    f"SELECT ROUND(COALESCE(SUM(amount),0), 2) value FROM transactions WHERE {where} AND transaction_type='cashback'",
                    params,
                ).fetchone()
                categories = con.execute(
                    f"SELECT category, ROUND(SUM({net_expr}),2) value FROM transactions WHERE {where} AND {spend_filter} GROUP BY category HAVING value > 0 ORDER BY value DESC",
                    params,
                ).fetchall()
                month_rows = con.execute(
                    f"""
                    SELECT substr(date,1,7) month, account, ROUND(SUM({net_expr}), 2) value
                    FROM transactions WHERE {where} AND {spend_filter}
                    GROUP BY month, account HAVING value > 0
                    ORDER BY month, value DESC
                    """,
                    params,
                ).fetchall()
                months_map: dict[str, dict] = {}
                chart_accounts: list[str] = []
                for mr in month_rows:
                    m = mr["month"]
                    acc = mr["account"]
                    val = mr["value"]
                    if acc not in chart_accounts:
                        chart_accounts.append(acc)
                    entry = months_map.setdefault(m, {"month": m, "value": 0.0, "breakdown": []})
                    entry["value"] = round(entry["value"] + val, 2)
                    entry["breakdown"].append({"account": acc, "value": val})
                months = list(months_map.values())
                accounts = con.execute(
                    f"SELECT account, ROUND(SUM({net_expr}),2) value FROM transactions WHERE {where} AND {spend_filter} GROUP BY account HAVING value > 0 ORDER BY value DESC",
                    params,
                ).fetchall()
                health = con.execute(
                    "SELECT COALESCE(SUM(is_ignored),0) ignored, COALESCE(SUM(is_duplicate),0) duplicates, COUNT(*) total FROM transactions"
                ).fetchone()
            json_response(
                self,
                {
                    "total": total["value"],
                    "gross_total": total["gross_total"],
                    "refunds": total["refunds"],
                    "count": total["count"] or 0,
                    "cashback": cashback["value"],
                    "categories": [dict(r) for r in categories],
                    "months": months,
                    "chart_accounts": chart_accounts,
                    "accounts": [dict(r) for r in accounts],
                    "health": dict(health),
                },
            )
        elif path == "/api/transactions":
            where, params = expense_where(query, query.get("includeIgnored", ["false"])[0] == "true")
            with db() as con:
                rows = con.execute(
                    f"SELECT * FROM transactions WHERE {where} ORDER BY date DESC, id DESC LIMIT 500", params
                ).fetchall()
                facets = {
                    "categories": [r[0] for r in con.execute("SELECT DISTINCT category FROM transactions ORDER BY category")],
                    "accounts": [r[0] for r in con.execute("SELECT DISTINCT account FROM transactions ORDER BY account")],
                    "sources": [r[0] for r in con.execute("SELECT DISTINCT source FROM transactions ORDER BY source")],
                    "types": [r[0] for r in con.execute("SELECT DISTINCT transaction_type FROM transactions ORDER BY transaction_type")],
                }
            json_response(self, {"transactions": [dict(r) for r in rows], "facets": facets})
        elif path == "/api/parsers":
            json_response(self, {"parsers": list_parsers()})
        elif path == "/api/rules":
            with db() as con:
                rules = load_custom_rules(con)
            json_response(self, {"rules": rules, "builtin": get_builtin_rules()})
        elif path == "/api/status":
            with db() as con:
                count = con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
            json_response(self, {"transactions": count})
        elif path == "/api/fire-plan":
            with db() as con:
                row = con.execute("SELECT settings FROM fire_plans WHERE id=1").fetchone()
            json_response(self, {"settings": json.loads(row["settings"]) if row else None})
        elif path == "/api/fire-plan/monthly":
            raw_year = query.get("year", [str(date.today().year)])[0]
            try:
                year = int(raw_year)
            except ValueError:
                json_response(self, {"error": "Year must be a whole number."}, 400)
                return
            if year < 1900 or year > 9998:
                json_response(self, {"error": "Year must be between 1900 and 9998."}, 400)
                return
            months = {
                month: {"month": month, "has_data": False, "expenses": None, "invested": None}
                for month in range(1, 13)
            }
            start = f"{year:04d}-01-01"
            end = f"{year:04d}-12-31"
            with db() as con:
                rows = con.execute(
                    """
                    SELECT CAST(substr(date, 6, 2) AS INTEGER) month,
                        ROUND(SUM(
                            CASE
                                WHEN direction='debit' AND transaction_type='expense' AND category != 'Investments' THEN amount
                                WHEN direction='credit' AND transaction_type='refund' THEN -amount
                                ELSE 0
                            END
                        ), 2) expenses,
                        ROUND(SUM(
                            CASE WHEN direction='debit' AND transaction_type='expense' AND category='Investments'
                                 THEN amount ELSE 0 END
                        ), 2) invested
                    FROM transactions
                    WHERE date BETWEEN ? AND ? AND is_ignored=0 AND is_duplicate=0
                    GROUP BY month
                    """,
                    (start, end),
                ).fetchall()
                available_years = [
                    int(row[0])
                    for row in con.execute(
                        """
                        SELECT DISTINCT substr(date, 1, 4) year FROM transactions
                        WHERE is_ignored=0 AND is_duplicate=0 ORDER BY year DESC
                        """
                    ).fetchall()
                ]
            for row in rows:
                months[row["month"]] = {
                    "month": row["month"],
                    "has_data": True,
                    "expenses": row["expenses"],
                    "invested": row["invested"],
                }
            available_years = sorted(set(available_years) | {date.today().year}, reverse=True)
            json_response(
                self,
                {"year": year, "years": available_years, "months": list(months.values())},
            )
        else:
            json_response(self, {"error": "Unknown API route"}, 404)

    def api_write(self, method: str) -> None:
        path = urlparse(self.path).path
        body = self.read_json() if method in {"POST", "PATCH"} else {}
        if method == "POST" and path == "/api/import":
            try:
                content = base64.b64decode(body.get("content", ""))
            except ValueError:
                json_response(self, {"error": "The selected file could not be decoded."}, 400)
                return
            with db() as con:
                custom_rules = load_custom_rules(con)
            result = parse_document_detailed(
                body.get("filename", "statement"),
                content,
                password=body.get("password") or None,
                custom_rules=custom_rules,
            )
            added, known = insert_transactions(result["rows"])
            json_response(
                self,
                {
                    "added": added,
                    "already_imported": known,
                    "notices": result["notices"],
                    "detected": len(result["rows"]),
                    "error_code": result["error_code"],
                    "parser": result["parser"],
                },
            )
            return
        if method == "POST" and path == "/api/transactions":
            txn_date = (body.get("date") or "").strip()
            description = (body.get("description") or "").strip()
            try:
                amount = abs(float(body.get("amount", 0)))
            except (TypeError, ValueError):
                amount = 0.0
            direction = body.get("direction") if body.get("direction") in {"debit", "credit"} else "debit"
            account = (body.get("account") or "Manual entry").strip()
            if not txn_date or not description or amount <= 0:
                json_response(self, {"error": "Date, description, and a positive amount are required."}, 400)
                return
            with db() as con:
                custom_rules = load_custom_rules(con)
            txn = new_transaction(txn_date, description, amount, direction, "Manual entry", account, "", "manual", custom_rules=custom_rules)
            if body.get("category"):
                txn["category"] = str(body["category"]).strip()
            if body.get("transaction_type"):
                txn["transaction_type"] = str(body["transaction_type"]).strip()
            if "is_ignored" in body:
                txn["is_ignored"] = bool(body["is_ignored"])
            txn["note"] = (body.get("note") or "").strip()
            txn["rule_reason"] = "Added manually"
            code = fingerprint(txn)
            with db() as con:
                try:
                    cur = con.execute(
                        """
                        INSERT INTO transactions (date,description,merchant_category,amount,direction,source,account,category,transaction_type,is_ignored,rule_reason,parser,note,fingerprint)
                        VALUES (:date,:description,:merchant_category,:amount,:direction,:source,:account,:category,:transaction_type,:is_ignored,:rule_reason,:parser,:note,:fingerprint)
                        """,
                        {**txn, "is_ignored": int(txn["is_ignored"]), "fingerprint": code},
                    )
                    detect_duplicates(con, cur.lastrowid, txn)
                    detect_cyclic_transfers(con, cur.lastrowid, txn)
                    json_response(self, {"ok": True, "id": cur.lastrowid})
                except sqlite3.IntegrityError:
                    json_response(self, {"error": "An identical transaction already exists."}, 409)
            return
        if method == "POST" and path == "/api/demo":
            json_response(self, {"added": seed_demo()})
            return
        if method == "POST" and path == "/api/fire-plan":
            fields = {
                "monthly_salary": (0, 1_000_000_000, False),
                "tax_rate": (0, 60, False),
                "quarterly_rsu": (0, 1_000_000_000, False),
                "annual_bonus": (0, 1_000_000_000, False),
                "bonus_month": (1, 12, True),
                "current_corpus": (0, 1_000_000_000_000, False),
                "monthly_expenses": (0, 1_000_000_000, False),
                "inflation_rate": (0, 30, False),
                "swr": (0.1, 20, False),
                "return_rate": (-99, 100, False),
                "salary_investment_rate": (0, 100, False),
                "target_years": (1, 30, True),
                "horizon_years": (1, 30, True),
            }
            settings = {}
            for key, (minimum, maximum, integer) in fields.items():
                defaults = {
                    "horizon_years": 5,
                    "target_years": 5,
                }
                value = body.get(key, defaults.get(key))
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    json_response(self, {"error": f"{key.replace('_', ' ').capitalize()} must be a number."}, 400)
                    return
                if value < minimum or value > maximum or (integer and not float(value).is_integer()):
                    json_response(self, {"error": f"{key.replace('_', ' ').capitalize()} must be between {minimum} and {maximum}."}, 400)
                    return
                settings[key] = int(value) if integer else float(value)
            if settings["target_years"] > settings["horizon_years"]:
                json_response(self, {"error": "Target year cannot exceed the projection horizon."}, 400)
                return

            expense_percentages = body.get("annual_expense_percentages", {})
            if not isinstance(expense_percentages, dict):
                json_response(self, {"error": "Annual expense percentages must be an object."}, 400)
                return
            settings["annual_expense_percentages"] = {}
            for raw_year, percentage in expense_percentages.items():
                try:
                    year = int(raw_year)
                except (TypeError, ValueError):
                    json_response(self, {"error": "Expense percentage keys must be years from 1 to 30."}, 400)
                    return
                if (
                    str(year) != str(raw_year)
                    or year < 1
                    or year > settings["horizon_years"]
                    or isinstance(percentage, bool)
                    or not isinstance(percentage, (int, float))
                    or not math.isfinite(percentage)
                    or percentage < 0
                    or percentage > 300
                ):
                    json_response(self, {"error": "Each annual expense percentage must be between 0 and 300 for a projected year."}, 400)
                    return
                settings["annual_expense_percentages"][str(year)] = float(percentage)
            for year in range(1, settings["horizon_years"] + 1):
                settings["annual_expense_percentages"].setdefault(str(year), 100.0)

            settings["salary_as_of"] = body.get("salary_as_of") or f"{date.today():%Y-%m}"
            if (
                not isinstance(settings["salary_as_of"], str)
                or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", settings["salary_as_of"])
            ):
                json_response(self, {"error": "Salary effective month must use YYYY-MM format."}, 400)
                return

            salary_changes = body.get("salary_changes", [])
            if not isinstance(salary_changes, list) or len(salary_changes) > 100:
                json_response(self, {"error": "Salary changes must be a list of at most 100 entries."}, 400)
                return
            settings["salary_changes"] = []
            seen_salary_months = set()
            for event in salary_changes:
                if not isinstance(event, dict):
                    json_response(self, {"error": "Each salary change must include a year, month, and salary."}, 400)
                    return
                year, month, salary = event.get("year"), event.get("month"), event.get("monthly_salary")
                if (
                    isinstance(year, bool) or not isinstance(year, int) or year < 1900 or year > 9998
                    or isinstance(month, bool) or not isinstance(month, int) or month < 1 or month > 12
                    or isinstance(salary, bool) or not isinstance(salary, (int, float))
                    or not math.isfinite(salary) or salary < 0 or salary > 1_000_000_000
                ):
                    json_response(self, {"error": "Salary changes need a valid year/month and a salary between 0 and 1000000000."}, 400)
                    return
                event_month = f"{year:04d}-{month:02d}"
                if event_month in seen_salary_months:
                    json_response(self, {"error": "Only one salary change is allowed per month."}, 400)
                    return
                seen_salary_months.add(event_month)
                normalized_change = {
                    "year": year,
                    "month": month,
                    "monthly_salary": float(salary),
                }
                for field in ("quarterly_rsu", "annual_bonus"):
                    if field not in event:
                        continue
                    value = event[field]
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or value < 0
                        or value > 1_000_000_000
                    ):
                        json_response(self, {"error": f"{field.replace('_', ' ').capitalize()} must be between 0 and 1000000000."}, 400)
                        return
                    normalized_change[field] = float(value)
                settings["salary_changes"].append(normalized_change)
            settings["salary_changes"].sort(key=lambda event: (event["year"], event["month"]))

            planned_expenses = body.get("planned_expenses", [])
            if not isinstance(planned_expenses, list) or len(planned_expenses) > 100:
                json_response(self, {"error": "Planned expenses must be a list of at most 100 entries."}, 400)
                return
            settings["planned_expenses"] = []
            for event in planned_expenses:
                if not isinstance(event, dict):
                    json_response(self, {"error": "Each planned expense must include a name, year, month, and amount."}, 400)
                    return
                name, year, month, amount = (
                    event.get("name"), event.get("year"), event.get("month"), event.get("amount")
                )
                if (
                    not isinstance(name, str) or not name.strip() or len(name.strip()) > 100
                    or isinstance(year, bool) or not isinstance(year, int) or year < 1900 or year > 9998
                    or isinstance(month, bool) or not isinstance(month, int) or month < 1 or month > 12
                    or isinstance(amount, bool) or not isinstance(amount, (int, float))
                    or not math.isfinite(amount) or amount <= 0 or amount > 1_000_000_000_000
                ):
                    json_response(self, {"error": "Planned expenses need a name, valid year/month, and an amount above zero."}, 400)
                    return
                settings["planned_expenses"].append(
                    {"name": name.strip(), "year": year, "month": month, "amount": float(amount)}
                )

            category_default_inflation = body.get(
                "expense_category_default_inflation", settings["inflation_rate"]
            )
            if (
                isinstance(category_default_inflation, bool)
                or not isinstance(category_default_inflation, (int, float))
                or not math.isfinite(category_default_inflation)
                or category_default_inflation < 0
                or category_default_inflation > 30
            ):
                json_response(self, {"error": "Default category inflation must be between 0 and 30."}, 400)
                return
            settings["expense_category_default_inflation"] = float(category_default_inflation)

            expense_categories = body.get("expense_categories", [])
            if not isinstance(expense_categories, list) or len(expense_categories) > 50:
                json_response(self, {"error": "Expense categories must be a list of at most 50 entries."}, 400)
                return
            settings["expense_categories"] = []
            seen_category_names = set()
            category_monthly_total = 0.0
            for category in expense_categories:
                if not isinstance(category, dict):
                    json_response(self, {"error": "Each expense category must be an object."}, 400)
                    return
                name = category.get("name")
                amount = category.get("monthly_amount")
                inflation = category.get("inflation_rate")
                notes = category.get("notes", "")
                is_custom = category.get("is_custom", False)
                if (
                    not isinstance(name, str)
                    or not name.strip()
                    or len(name.strip()) > 80
                    or name.strip().casefold() in seen_category_names
                    or not isinstance(notes, str)
                    or len(notes) > 200
                    or not isinstance(is_custom, bool)
                ):
                    json_response(self, {"error": "Expense categories need unique names, notes up to 200 characters, and a valid custom flag."}, 400)
                    return
                if amount is not None and (
                    isinstance(amount, bool)
                    or not isinstance(amount, (int, float))
                    or not math.isfinite(amount)
                    or amount < 0
                    or amount > 1_000_000_000
                ):
                    json_response(self, {"error": "Category monthly amounts must be between 0 and 1000000000."}, 400)
                    return
                if inflation is not None and (
                    isinstance(inflation, bool)
                    or not isinstance(inflation, (int, float))
                    or not math.isfinite(inflation)
                    or inflation < 0
                    or inflation > 30
                ):
                    json_response(self, {"error": "Category inflation rates must be between 0 and 30."}, 400)
                    return
                seen_category_names.add(name.strip().casefold())
                category_monthly_total += amount or 0
                settings["expense_categories"].append(
                    {
                        "name": name.strip(),
                        "monthly_amount": float(amount) if amount is not None else None,
                        "inflation_rate": float(inflation) if inflation is not None else None,
                        "notes": notes.strip(),
                        "is_custom": is_custom,
                    }
                )
            if category_monthly_total > 1_000_000_000:
                json_response(self, {"error": "The total category monthly amount cannot exceed 1000000000."}, 400)
                return
            with db() as con:
                con.execute(
                    """
                    INSERT INTO fire_plans (id, settings, updated_at) VALUES (1, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET settings=excluded.settings, updated_at=CURRENT_TIMESTAMP
                    """,
                    (json.dumps(settings),),
                )
            json_response(self, {"ok": True, "settings": settings})
            return
        if method == "POST" and path == "/api/reset":
            with db() as con:
                con.execute("DELETE FROM transactions")
            json_response(self, {"ok": True})
            return
        if method == "POST" and path == "/api/rules":
            pattern = (body.get("pattern") or "").strip()
            category = (body.get("category") or "Other").strip()
            txn_type = (body.get("transaction_type") or "expense").strip()
            is_ignored = 1 if body.get("is_ignored") else 0
            if not pattern:
                json_response(self, {"error": "Keyword pattern is required"}, 400)
                return
            with db() as con:
                cur = con.execute(
                    "INSERT INTO rules (pattern, category, transaction_type, is_ignored) VALUES (?, ?, ?, ?)",
                    (pattern, category, txn_type, is_ignored),
                )
                # Apply new rule to matching existing transactions, preserving CC-provided merchant_category priority.
                con.execute(
                    "UPDATE transactions SET category=?, transaction_type=?, is_ignored=?, rule_reason=? WHERE UPPER(description) LIKE ? AND (merchant_category = '' OR merchant_category IS NULL)",
                    (category, txn_type, is_ignored, f"Custom rule matched '{pattern}'", f"%{pattern.upper()}%"),
                )
                rule_id = cur.lastrowid
            json_response(self, {"id": rule_id, "ok": True})
            return
        if method == "DELETE" and path.startswith("/api/rules/"):
            try:
                rule_id = int(path.rsplit("/", 1)[1])
            except ValueError:
                json_response(self, {"error": "Invalid rule id"}, 400)
                return
            with db() as con:
                con.execute("DELETE FROM rules WHERE id=?", (rule_id,))
            json_response(self, {"ok": True})
            return
        if method == "PATCH" and path.startswith("/api/transactions/"):
            try:
                transaction_id = int(path.rsplit("/", 1)[1])
            except ValueError:
                json_response(self, {"error": "Invalid transaction id"}, 400)
                return
            allowed = {"category", "transaction_type", "is_ignored", "is_duplicate", "note"}
            updates = {key: body[key] for key in allowed & body.keys()}
            if not updates:
                json_response(self, {"error": "No editable fields provided"}, 400)
                return
            sets = ", ".join(f"{key}=?" for key in updates)
            with db() as con:
                con.execute(
                    f"UPDATE transactions SET {sets} WHERE id=?",
                    [int(v) if key.startswith("is_") else v for key, v in updates.items()] + [transaction_id],
                )
            json_response(self, {"ok": True})
            return
        if method == "DELETE" and path.startswith("/api/transactions/"):
            try:
                transaction_id = int(path.rsplit("/", 1)[1])
            except ValueError:
                json_response(self, {"error": "Invalid transaction id"}, 400)
                return
            with db() as con:
                con.execute("DELETE FROM transactions WHERE id=?", (transaction_id,))
            json_response(self, {"ok": True})
            return
        json_response(self, {"error": "Unknown API route"}, 404)


def main() -> None:
    setup()
    print("Spendlight is ready at http://127.0.0.1:8765")
    ThreadingHTTPServer(("127.0.0.1", 8765), SpendlightHandler).serve_forever()


if __name__ == "__main__":
    main()
