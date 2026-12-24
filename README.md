# Spendlight

Spendlight is a local expense dashboard for credit-card statements and UPI exports. It runs on your computer, serves its UI at `http://127.0.0.1:8765`, and stores data in a SQLite database on that device.

## Install and run

After the package is published on PyPI:

```bash
pipx install spendlight-local
spendlight
```

For a source checkout:

```bash
python3 -m pip install .
spendlight
```

Open the local URL printed by the command. To run directly from a checkout without installing:

```bash
python3 -m pip install -r requirements.txt
python3 app.py
```

## Local data and PDF passwords

By default, the SQLite database is created in the operating system's user data directory. Set `SPENDLIGHT_DATA_DIR` to override it. A local `.env` file can hold per-device settings; copy `.env.example` and edit it as needed. `SPENDLIGHT_PDF_PASSWORDS` accepts a JSON array of default passwords for encrypted statements. Do not commit `.env`, statement files, or database files.

The server binds to `127.0.0.1`; the UI and statement parsing run locally. The app does not require an account or send imported statements to a cloud service.

## Run tests

```bash
python3 -m unittest -v
```

## Features

- CSV/TSV imports for common bank and UPI exports.
- Text-based PDF imports with bank-specific parsers and a cautious generic fallback.
- A searchable and filterable transaction ledger with categories, transfer handling, and duplicate detection.
- Local FIRE planning, expense estimates, and monthly actual-versus-plan tracking.

To add a parser, add it under `parsers/`, register it in `parsers/__init__.py`, and return normalized transaction dictionaries.
