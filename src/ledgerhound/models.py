"""Core data types shared across ingest, analysis, tools, and the agent."""

from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class Finding:
    """A detector result: what was found, the evidence, and code-computed numbers.

    Money values in details are strings with 2 decimals (e.g. "15.49") so they
    serialize to JSON exactly. Dates are ISO strings.
    """

    finding_id: str  # e.g. "rec-001", "dup-002", "sus-003"
    kind: str  # "recurring" | "duplicate" | "suspicious_text" (more in Step 3b)
    merchant: str  # allowlisted merchant name, or UNKNOWN_MERCHANT
    txn_ids: tuple[str, ...]  # evidence
    details: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "finding_id": self.finding_id,
            "kind": self.kind,
            "merchant": self.merchant,
            "txn_ids": list(self.txn_ids),
            "details": dict(self.details),
        }
