"""Unit and integration tests for Spendlight."""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app as spend_app
import parsers
from parsers.common import _configured_pdf_passwords


AXIS_SAMPLE_TEXT = """
Axis Bank Visa Privilege Credit Card Statement
PAYMENT SUMMARY
Total Payment Due 6.00 Dr
Account Summary
DATE TRANSACTION DETAILS MERCHANT CATEGORY AMOUNT (Rs.)
Card No: 411111******1111 Name SAMPLE USER
02/01/2025 BBPS PAYMENT RECEIVED - SAMPLE PAYMENT 6.00 Cr
03/01/2025 SAMPLE FUEL STATION FUEL 10.00 Dr
04/01/2025 FUEL CASHBACK REBATES 1.00 Cr
05/01/2025 SAMPLE TRAVEL SERVICE TRAVEL 2.00 Dr
**** End of Statement ****
"""

UPI_PDF_SAMPLE = """
PhonePe Transaction Statement
02/01/2025 Paid to Sample Grocery Store ₹4.25 DEBIT
03/01/2025 Received from Sample Cashback Reward ₹0.25 CREDIT
04/01/2025 Paid to Sample Self Transfer ₹5.00 FAILED
"""

HDFC_SAMPLE = """
HDFC Bank Credit Card Statement
Card Number: 4111XXXXXXXX1111
DOMESTIC TRANSACTIONS
02/01/2025 SAMPLE RESTAURANT 5.40
03/01/2025 SAMPLE TELECOM BILLPAY CREDIT CARD 5.00 Cr
"""


class SpendlightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = spend_app.DB_PATH
        self.orig_data = spend_app.DATA
        spend_app.DATA = Path(self.tmpdir.name)
        spend_app.DB_PATH = spend_app.DATA / "test.db"
        spend_app.setup()

    def tearDown(self) -> None:
        spend_app.DB_PATH = self.orig_db_path
        spend_app.DATA = self.orig_data
        self.tmpdir.cleanup()

    def test_axis_statement_parser(self) -> None:
        rows, notices = parsers.parse_axis_statement(AXIS_SAMPLE_TEXT, "axis.pdf")
        self.assertEqual(notices, [])
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["account"] == "Axis • 1111" for r in rows))

        # Also verify multi-line table cell extraction (typical of PyMuPDF)
        multiline_axis = """
        Account Summary
        Card No: 411111******1111 Name SAMPLE USER
        02/01/2025
        BBPS PAYMENT RECEIVED - SAMPLE PAYMENT
        6.00 Cr
        03/01/2025
        SAMPLE FUEL STATION
        FUEL
        10.00 Dr
        """
        ml_rows, ml_notices = parsers.parse_axis_statement(multiline_axis, "axis_ml.pdf")
        self.assertEqual(ml_notices, [])
        self.assertEqual(len(ml_rows), 2)
        self.assertEqual(ml_rows[1]["category"], "Fuel")
        self.assertEqual(ml_rows[1]["amount"], 10.00)

        bbps, fuel, cashback, travel = rows
        self.assertEqual(bbps["transaction_type"], "card_payment")
        self.assertTrue(bbps["is_ignored"])
        self.assertEqual(fuel["category"], "Fuel")
        self.assertEqual(fuel["amount"], 10.00)
        self.assertEqual(fuel["direction"], "debit")
        self.assertEqual(cashback["transaction_type"], "cashback")
        self.assertEqual(cashback["category"], "Cashback & rewards")
        self.assertEqual(travel["category"], "Travel")
        self.assertEqual(travel["amount"], 2.00)

    def test_icici_and_amazon_icici_parsers(self) -> None:
        sapphiro_text = """
        ICICI Bank Credit Cards
        CREDIT SUMMARY
        4242XXXXXXXX1001
        05/01/2025 10000000001 SAMPLE TRAVEL BOOKING 0 100.00
        06/01/2025 10000000002 YOUTUBE SAMPLE 5 5.00
        07/01/2025 10000000003 BBPS Payment received 0 5.00 CR
        MOST IMPORTANT TERMS AND CONDITIONS (MITC)
        Sample terms and conditions
        """
        rows, notices = parsers.parse_icici_statement(sapphiro_text, "sapphiro.pdf")
        self.assertEqual(notices, [])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["account"], "ICICI • 1001")
        self.assertEqual(rows[0]["category"], "Travel")
        self.assertEqual(rows[0]["amount"], 100.00)
        self.assertEqual(rows[1]["category"], "Entertainment")
        self.assertTrue(rows[2]["is_ignored"])
        self.assertEqual(rows[2]["transaction_type"], "card_payment")

        amazon_text = """
        Amazon Pay ICICI Bank Credit Cards
        4315XXXXXXXX1004
        08/01/2025 10000000004 BBPS Payment received 0 10.00 CR
        09/01/2025 10000000005 SAMPLE RETAIL STORE IN 5 11.00
        10/01/2025 10000000006 SAMPLE RETAIL STORE IN 3 6.00
        """
        az_rows, az_notices = parsers.parse_icici_statement(amazon_text, "amazon.pdf")
        self.assertEqual(az_notices, [])
        self.assertEqual(len(az_rows), 3)
        self.assertTrue(all(r["account"] == "ICICI Amazon • 1004" for r in az_rows))
        self.assertTrue(az_rows[0]["is_ignored"])
        self.assertEqual(az_rows[1]["category"], "Shopping")
        self.assertEqual(az_rows[2]["amount"], 6.00)

    def test_phonepe_upi_csv_parser(self) -> None:
        phonepe_csv = (
            "Transaction Statement for +910000000000\n"
            "Duration,01 Jan 2025 - 31 Jan 2025\n\n"
            "Date,Time,Transaction Details,Transaction ID,UPI Reference Number,Transaction Type,Credit/debit instrument,Amount\n"
            "2025-01-01,\t01:12,Paid to Sample Grocery Store,SAMPLE-TX-001,SAMPLE-REF-001,Debit,XXXXXX0001,0.50\n"
            "2025-01-07,\t19:38,Money added to UPI Lite,SAMPLE-TX-002,SAMPLE-REF-002,Debit,XXXXXX0001,4.95\n"
            "2025-01-26,\t10:46,Paid to CRED Club,SAMPLE-TX-003,SAMPLE-REF-003,Debit,XXXXXX0001,15.00\n"
            "2025-01-18,\t17:06,Paid to CRED UTILITY,SAMPLE-TX-004,SAMPLE-REF-004,Debit,XXXXXX0001,2.40\n"
            "This is an automatically generated statement. Customer(s) are requested to immediately notify PhonePe\n"
        ).encode()
        rows, notices = parsers.parse_csv(phonepe_csv, "PhonePe_Statement.csv")
        self.assertEqual(notices, [])
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["account"], "PhonePe • 0001")
        self.assertTrue(rows[1]["is_ignored"])  # UPI Lite
        self.assertTrue(rows[2]["is_ignored"])  # CRED Club
        self.assertFalse(rows[3]["is_ignored"])  # CRED UTILITY
        self.assertEqual(rows[3]["category"], "Bills & utilities")

    def test_hsbc_statement_parser(self) -> None:
        hsbc_text = """
        HSBC CREDIT CARD STATEMENT
        Statement period 01 JAN 2025 To 31 JAN 2025
        Primary card number 51XX XXXX XXXX 1001
        DATE TRANSACTION DETAILS AMOUNT (₹)
        03JAN JOINING FEE SAMPLE-FEE-001 12.00
        04JAN TO 1111 2222 3333 4444 1.00 CR
        05JAN SAMPLE RESTAURANT IND 1.25
        06JAN SAMPLE SUPERMARKET IND 1.15
        07JAN SAMPLE RESTAURANT REFUND IND 0.38 CR
        08JAN SAMPLE ELECTRIC BILL 10.36
        09JAN IGST ASSESSMENT @18.00% SAMPLE-FEE-001 2.16
        10JAN NET OUTSTANDING BALANCE 28.00
        """
        rows, notices = parsers.parse_hsbc_statement(hsbc_text, "hsbc.pdf")
        self.assertEqual(notices, [])
        self.assertEqual(len(rows), 7)  # NET OUTSTANDING BALANCE skipped
        self.assertTrue(all(r["account"] == "HSBC • 1001" for r in rows))
        self.assertEqual(rows[0]["date"], "2025-01-03")
        self.assertEqual(rows[0]["category"], "Fees & taxes")
        self.assertEqual(rows[1]["transaction_type"], "card_payment")
        self.assertTrue(rows[1]["is_ignored"])
        self.assertEqual(rows[2]["category"], "Food & dining")
        self.assertEqual(rows[3]["category"], "Groceries")
        self.assertEqual(rows[4]["direction"], "credit")
        self.assertEqual(rows[4]["transaction_type"], "refund")
        self.assertEqual(rows[4]["category"], "Food & dining")
        self.assertEqual(rows[5]["category"], "Bills & utilities")
        self.assertEqual(rows[6]["category"], "Fees & taxes")

    def test_upi_pdf_and_hdfc_parsers(self) -> None:
        upi_rows, notices = parsers.parse_upi_pdf(UPI_PDF_SAMPLE, "phonepe.pdf")
        self.assertEqual(notices, [])
        self.assertEqual(len(upi_rows), 2)  # FAILED row skipped
        self.assertEqual(upi_rows[0]["account"], "PhonePe UPI")
        self.assertEqual(upi_rows[0]["category"], "Groceries")
        self.assertEqual(upi_rows[1]["transaction_type"], "cashback")

        hdfc_rows, hdfc_notices = parsers.parse_hdfc_statement(HDFC_SAMPLE, "hdfc.pdf")
        self.assertEqual(hdfc_notices, [])
        self.assertEqual(len(hdfc_rows), 2)
        self.assertEqual(hdfc_rows[0]["account"], "HDFC • 1111")
        self.assertEqual(hdfc_rows[0]["category"], "Food & dining")
        self.assertEqual(hdfc_rows[1]["direction"], "credit")

    def test_csv_parser_skips_failed_and_detects_columns(self) -> None:
        csv_data = (
            "Date,Narration,Debit,Credit,Account,Status\n"
            "05/01/2025,UPI/SAMPLE RESTAURANT,3.20,,Sample UPI,SUCCESS\n"
            "06/01/2025,UPI/SAMPLE ONLINE SHOP,9.99,,Sample UPI,FAILED\n"
            "07/01/2025,SELF TRANSFER TO SAMPLE BANK,5.00,,Sample Bank,SUCCESS\n"
        ).encode()
        rows, notices = parsers.parse_csv(csv_data, "upi.csv")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["category"], "Food & dining")
        self.assertTrue(rows[1]["is_ignored"])
        self.assertTrue(any("failed or pending" in n for n in notices))

    def test_pypdf_installed(self) -> None:
        import io
        import pypdf

        self.assertTrue(hasattr(pypdf, "PdfReader"))
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt("sample-pdf-password")
        buf = io.BytesIO()
        writer.write(buf)
        _text, err, code = parsers.extract_pdf_text(
            buf.getvalue(), candidate_passwords=("sample-pdf-password",)
        )
        self.assertNotIn(code, {"needs_password", "bad_password"})

    def test_pdf_passwords_are_loaded_from_environment(self) -> None:
        with patch.dict("os.environ", {"SPENDLIGHT_PDF_PASSWORDS": '["sample-password"]'}):
            self.assertEqual(_configured_pdf_passwords(), ("sample-password",))
        with patch.dict("os.environ", {"SPENDLIGHT_PDF_PASSWORDS": "not-json"}):
            with self.assertRaisesRegex(ValueError, "JSON array of strings"):
                _configured_pdf_passwords()

    def test_cyclic_transfer_and_duplicate_detection(self) -> None:
        # Credit card payment on Axis (credit) + UPI debit from PhonePe for same amount within 1 day
        txns = [
            parsers.new_transaction("2025-01-08", "BBPS PAYMENT RECEIVED", 6.00, "credit", "sample-card.csv", "Sample Card • 1111"),
            parsers.new_transaction("2025-01-07", "UPI/SAMPLE/CARD BILL", 6.00, "debit", "sample-upi.csv", "Sample UPI"),
            # Duplicate expense on same merchant & amount within 1 day
            parsers.new_transaction("2025-01-10", "SAMPLE CAFE", 4.32, "debit", "sample-upi.csv", "Sample UPI"),
            parsers.new_transaction("2025-01-11", "SAMPLE CAFE", 4.32, "debit", "sample-bank.csv", "Sample Bank"),
        ]
        added, dup = spend_app.insert_transactions(txns)
        self.assertEqual(added, 4)
        self.assertEqual(dup, 0)

        with spend_app.db() as con:
            rows = con.execute("SELECT * FROM transactions ORDER BY id").fetchall()
        # Both sides of the cyclic CC payment must be ignored
        self.assertEqual(rows[0]["is_ignored"], 1)
        self.assertEqual(rows[1]["is_ignored"], 1)
        self.assertEqual(rows[1]["transaction_type"], "card_payment")
        self.assertIn("Cyclic", rows[1]["rule_reason"])
        # Second Swiggy row must be flagged as duplicate
        self.assertEqual(rows[2]["is_duplicate"], 0)
        self.assertEqual(rows[3]["is_duplicate"], 1)

    def test_status_does_not_expose_database_path(self) -> None:
        import io

        class FakeSocket:
            def __init__(self) -> None:
                self.rfile = io.BytesIO(b"GET /api/status HTTP/1.1\r\nHost: localhost\r\n\r\n")
                self.wfile = io.BytesIO()

        fake = FakeSocket()
        handler = spend_app.SpendlightHandler.__new__(spend_app.SpendlightHandler)
        handler.rfile = fake.rfile
        handler.wfile = fake.wfile
        handler.raw_requestline = fake.rfile.readline()
        handler.parse_request()
        handler.do_GET()
        body = fake.wfile.getvalue().decode().split("\r\n\r\n", 1)[1]
        status = json.loads(body)
        self.assertIn("transactions", status)
        self.assertNotIn("database", status)

    def test_fire_plan_api_saves_valid_settings_and_rejects_invalid_values(self) -> None:
        import io

        class FakeSocket:
            def __init__(self, raw: bytes) -> None:
                self.rfile = io.BytesIO(raw)
                self.wfile = io.BytesIO()

        def call_handler(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
            body = json.dumps(payload).encode() if payload is not None else b""
            headers = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\nContent-Type: application/json\r\n\r\n".encode()
            fake = FakeSocket(headers + body)
            handler = spend_app.SpendlightHandler.__new__(spend_app.SpendlightHandler)
            handler.rfile = fake.rfile
            handler.wfile = fake.wfile
            handler.raw_requestline = fake.rfile.readline()
            handler.parse_request()
            getattr(handler, f"do_{method}")()
            raw_response = fake.wfile.getvalue().decode()
            head, response_body = raw_response.split("\r\n\r\n", 1)
            return int(head.splitlines()[0].split()[1]), json.loads(response_body)

        status, initial = call_handler("GET", "/api/fire-plan")
        self.assertEqual(status, 200)
        self.assertIsNone(initial["settings"])

        settings = {
            "monthly_salary": 2000,
            "tax_rate": 20,
            "quarterly_rsu": 500,
            "annual_bonus": 1000,
            "bonus_month": 3,
            "current_corpus": 10000,
            "monthly_expenses": 750,
            "inflation_rate": 6,
            "swr": 4,
            "return_rate": 8,
            "salary_investment_rate": 0,
            "target_years": 5,
            "horizon_years": 8,
            "annual_expense_percentages": {"1": 125, "8": 80},
            "salary_changes": [
                {
                    "year": spend_app.date.today().year + 1,
                    "month": 3,
                    "monthly_salary": 0,
                    "quarterly_rsu": 800,
                    "annual_bonus": 2500,
                },
                {
                    "year": spend_app.date.today().year + 2,
                    "month": 5,
                    "monthly_salary": 1200,
                },
            ],
            "planned_expenses": [
                {
                    "name": "Home",
                    "year": spend_app.date.today().year + 2,
                    "month": 6,
                    "amount": 25000,
                }
            ],
            "expense_category_default_inflation": 5.5,
            "expense_categories": [
                {
                    "name": "Rent & Maintenance",
                    "monthly_amount": 300,
                    "inflation_rate": None,
                    "notes": "Rent and society charges",
                    "is_custom": False,
                },
                {
                    "name": "School",
                    "monthly_amount": 200,
                    "inflation_rate": 8,
                    "notes": "Fees and books",
                    "is_custom": True,
                },
            ],
        }
        status, saved = call_handler("POST", "/api/fire-plan", settings)
        self.assertEqual(status, 200)
        normalized = saved["settings"]
        self.assertEqual(normalized["horizon_years"], 8)
        self.assertEqual(normalized["annual_expense_percentages"]["1"], 125)
        self.assertEqual(normalized["annual_expense_percentages"]["8"], 80)
        self.assertEqual(normalized["annual_expense_percentages"]["2"], 100)
        self.assertEqual(normalized["salary_changes"], settings["salary_changes"])
        self.assertNotIn("annual_raise_rate", normalized)
        self.assertNotIn("raise_month", normalized)
        self.assertEqual(normalized["planned_expenses"], settings["planned_expenses"])
        self.assertEqual(normalized["expense_categories"], settings["expense_categories"])
        self.assertEqual(normalized["expense_category_default_inflation"], 5.5)
        self.assertEqual(normalized["salary_as_of"], f"{spend_app.date.today():%Y-%m}")
        status, loaded = call_handler("GET", "/api/fire-plan")
        self.assertEqual(status, 200)
        self.assertEqual(loaded["settings"], normalized)

        year = spend_app.date.today().year
        monthly_rows = [
            parsers.new_transaction(f"{year}-02-05", "Sample groceries", 500, "debit", "test.csv", "Sample Bank"),
            parsers.new_transaction(f"{year}-02-08", "Sample investment", 150, "debit", "test.csv", "Sample Bank"),
            parsers.new_transaction(f"{year}-02-10", "Sample refund", 50, "credit", "test.csv", "Sample Bank"),
            parsers.new_transaction(f"{year}-02-12", "Sample excluded expense", 200, "debit", "test.csv", "Sample Bank"),
        ]
        monthly_rows[0]["category"] = "Groceries"
        monthly_rows[1]["category"] = "Investments"
        monthly_rows[2]["transaction_type"] = "refund"
        monthly_rows[3]["is_ignored"] = True
        spend_app.insert_transactions(monthly_rows)
        status, monthly = call_handler("GET", f"/api/fire-plan/monthly?year={year}")
        self.assertEqual(status, 200)
        february = monthly["months"][1]
        self.assertEqual(february["expenses"], 450)
        self.assertEqual(february["invested"], 150)
        self.assertIn(year, monthly["years"])
        status, error = call_handler("GET", "/api/fire-plan/monthly?year=invalid")
        self.assertEqual(status, 400)
        self.assertIn("whole number", error["error"])

        invalid = {**settings, "horizon_years": 5, "target_years": 6}
        status, error = call_handler("POST", "/api/fire-plan", invalid)
        self.assertEqual(status, 400)
        self.assertIn("cannot exceed", error["error"])

        invalid_percentage = {**settings, "annual_expense_percentages": {"9": 100}}
        status, error = call_handler("POST", "/api/fire-plan", invalid_percentage)
        self.assertEqual(status, 400)
        self.assertIn("percentage", error["error"])

        invalid_event = {
            **settings,
            "salary_changes": [
                {"year": 2027, "month": 3, "monthly_salary": 0},
                {"year": 2027, "month": 3, "monthly_salary": 1000},
            ],
        }
        status, error = call_handler("POST", "/api/fire-plan", invalid_event)
        self.assertEqual(status, 400)
        self.assertIn("Only one salary change", error["error"])

        invalid_compensation = {
            **settings,
            "salary_changes": [
                {
                    "year": 2027,
                    "month": 3,
                    "monthly_salary": 1000,
                    "quarterly_rsu": -1,
                }
            ],
        }
        status, error = call_handler("POST", "/api/fire-plan", invalid_compensation)
        self.assertEqual(status, 400)
        self.assertIn("Quarterly rsu", error["error"])

        invalid_category_inflation = {
            **settings,
            "expense_categories": [
                {"name": "Rent", "monthly_amount": 300, "inflation_rate": 31}
            ],
        }
        status, error = call_handler("POST", "/api/fire-plan", invalid_category_inflation)
        self.assertEqual(status, 400)
        self.assertIn("Category inflation", error["error"])

        duplicate_categories = {
            **settings,
            "expense_categories": [
                {"name": "Rent", "monthly_amount": 300},
                {"name": "rent", "monthly_amount": 200},
            ],
        }
        status, error = call_handler("POST", "/api/fire-plan", duplicate_categories)
        self.assertEqual(status, 400)
        self.assertIn("unique names", error["error"])

    def test_http_api_end_to_end(self) -> None:
        import io

        class FakeSocket:
            def __init__(self, raw: bytes) -> None:
                self.rfile = io.BytesIO(raw)
                self.wfile = io.BytesIO()

        def call_handler(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
            body = json.dumps(payload).encode() if payload is not None else b""
            headers = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\nContent-Type: application/json\r\n\r\n".encode()
            fake = FakeSocket(headers + body)
            handler = spend_app.SpendlightHandler.__new__(spend_app.SpendlightHandler)
            handler.rfile = fake.rfile
            handler.wfile = fake.wfile
            handler.raw_requestline = fake.rfile.readline()
            handler.parse_request()
            getattr(handler, f"do_{method}")()
            raw_resp = fake.wfile.getvalue().decode()
            head, resp_body = raw_resp.split("\r\n\r\n", 1)
            status = int(head.splitlines()[0].split()[1])
            return status, json.loads(resp_body)

        status, parsers_resp = call_handler("GET", "/api/parsers")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(parsers_resp["parsers"]), 4)

        csv_b64 = base64.b64encode(
            b"Date,Description,Amount,Type,Account\n"
            b"02/01/2025,SAMPLE FUEL STATION,10.00,DEBIT,Sample Card 1111\n"
            b"04/01/2025,SAMPLE TRAVEL SERVICE,2.00,DEBIT,Sample Card 1111\n"
            b"05/01/2025,REFUND SAMPLE TRAVEL,2.00,CREDIT,Sample Card 1111\n"
        ).decode()
        status, imp = call_handler("POST", "/api/import", {"filename": "test.csv", "content": csv_b64})
        self.assertEqual(status, 200)
        self.assertEqual(imp["added"], 3)

        status, ov = call_handler("GET", "/api/overview?from=2025-01-01&to=2025-01-31")
        self.assertEqual(status, 200)
        self.assertAlmostEqual(ov["total"], 10.00, places=2)
        self.assertAlmostEqual(ov["refunds"], 2.00, places=2)
        self.assertEqual(ov["count"], 2)
        self.assertIn("breakdown", ov["months"][0])
        self.assertIn("chart_accounts", ov)

        status, manual = call_handler(
            "POST",
            "/api/transactions",
            {"date": "2025-01-12", "description": "Sample Coffee", "amount": 1.50, "direction": "debit", "account": "Sample Cash", "category": "Food & dining"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(manual["ok"])

        status, rules_resp = call_handler("GET", "/api/rules")
        self.assertEqual(status, 200)
        self.assertIn("builtin", rules_resp)

        # CC-provided merchant_category takes priority over custom rules
        cc_txn = parsers.new_transaction("2025-01-11", "SAMPLE FUEL VENDOR", 1.00, "debit", "sample-card.pdf", "Sample Card • 1111", merchant_category="FUEL", parser="sample_credit_card_v1", custom_rules=[{"pattern": "SAMPLE FUEL", "category": "Bills & utilities"}])
        self.assertEqual(cc_txn["category"], "Fuel")

        status, rule = call_handler(
            "POST",
            "/api/rules",
            {"pattern": "SAMPLE FUEL", "category": "Bills & utilities", "transaction_type": "expense", "is_ignored": False},
        )
        self.assertEqual(status, 200)
        self.assertTrue(rule["ok"])
        status, txns = call_handler("GET", "/api/transactions?from=2025-01-01&to=2025-01-31&search=SAMPLE%20FUEL")
        self.assertEqual(status, 200)
        self.assertEqual(txns["transactions"][0]["category"], "Bills & utilities")


if __name__ == "__main__":
    unittest.main()
