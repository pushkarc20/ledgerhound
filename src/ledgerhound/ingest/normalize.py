"""Read bank CSV exports into one normalized transaction list.

Each supported format has an adapter. Fields the analysis doesn't need (card
number, balance, post date) are dropped here and never stored. Error messages
give the row number but never echo the raw value.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..analysis.categorize import classify, merchant_key
from ..models import Transaction
from .sanitize import MAX_DESCRIPTION_LEN, clean_text, is_suspicious

ALPHA_HEADER = ("Date", "Description", "Amount", "Balance")
BETA_HEADER = ("Transaction Date", "Post Date", "Card No.", "Description", "Debit", "Credit")
MAX_ROWS = 50_000
CENT = Decimal("0.01")


def detect_format(header: list[str]) -> str:
    cleaned = tuple(h.strip().lstrip("\ufeff") for h in header)
    if cleaned == ALPHA_HEADER:
        return "alpha"
    if cleaned == BETA_HEADER:
        return "beta"
    raise ValueError("Unrecognized CSV header. Supported formats: alpha, beta (see sample_data/).")


def _date(value: str, fmt: str, row: int) -> date:
    try:
        return datetime.strptime(value.strip(), fmt).date()
    except ValueError:
        raise ValueError(f"row {row}: invalid date") from None


def _money(value: str, row: int) -> Decimal:
    s = value.strip().replace("$", "").replace(",", "")
    if s.startswith("(") and s.endswith(")"):  # accounting-style negatives
        s = "-" + s[1:-1]
    try:
        return Decimal(s).quantize(CENT)
    except InvalidOperation:
        raise ValueError(f"row {row}: invalid amount") from None


def _debit_credit(debit: str, credit: str, row: int) -> Decimal:
    if bool(debit.strip()) == bool(credit.strip()):
        raise ValueError(f"row {row}: exactly one of Debit or Credit must be filled")
    return -_money(debit, row) if debit.strip() else _money(credit, row)


def _build(row: int, day: date, raw_description: str, amount: Decimal) -> Transaction:
    cleaned = clean_text(raw_description)
    merchant, category = classify(cleaned)
    return Transaction(
        txn_id=f"t{row:04d}",
        row=row,
        date=day,
        amount=amount,
        description=cleaned[:MAX_DESCRIPTION_LEN],
        merchant=merchant,
        merchant_key=merchant_key(cleaned, merchant),
        category=category,
        flags=("suspicious_text",) if is_suspicious(cleaned) else (),
    )


def parse_csv_text(text: str) -> list[Transaction]:
    """Parse CSV text in a supported format into normalized transactions."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("CSV is empty") from None
    fmt = detect_format(header)

    txns: list[Transaction] = []
    for raw in reader:
        if not any(cell.strip() for cell in raw):
            continue  # skip blank lines
        row = len(txns) + 1
        if row > MAX_ROWS:
            raise ValueError(f"too many rows (limit {MAX_ROWS})")
        if len(raw) != len(header):
            raise ValueError(f"row {row}: expected {len(header)} columns, got {len(raw)}")
        if fmt == "alpha":
            day = _date(raw[0], "%m/%d/%Y", row)
            description, amount = raw[1], _money(raw[2], row)
        else:
            day = _date(raw[0], "%Y-%m-%d", row)
            description, amount = raw[3], _debit_credit(raw[4], raw[5], row)
        txns.append(_build(row, day, description, amount))
    return txns


def read_transactions(path: str | Path) -> list[Transaction]:
    """Read a CSV file from disk. utf-8-sig handles Excel's byte-order mark."""
    return parse_csv_text(Path(path).read_text(encoding="utf-8-sig"))
