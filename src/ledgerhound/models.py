"""Core data types shared across ingest, analysis, tools, and the agent."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

CATEGORIES = (
    "Groceries", "Dining", "Transport", "Shopping", "Health", "Subscriptions",
    "Utilities", "Housing", "Income", "Transfers", "Uncategorized",
)
UNKNOWN_MERCHANT = "UNKNOWN MERCHANT"


@dataclass(frozen=True)
class Transaction:
    txn_id: str  # "t0001" = data row 1
    row: int  # 1-based data row in the source CSV
    date: date
    amount: Decimal  # negative = money out, positive = money in
    description: str  # sanitized and truncated. LOCAL ONLY: never sent to a model
    merchant: str  # canonical name from the allowlist, or UNKNOWN_MERCHANT
    merchant_key: str  # grouping key for detectors. LOCAL ONLY
    category: str  # one of CATEGORIES
    flags: tuple[str, ...] = ()  # e.g. ("suspicious_text",)
