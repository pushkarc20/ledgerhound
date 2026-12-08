"""Deterministic detectors. Every number in a Finding is computed here, not by a model.

Step 3a: recurring charges, possible duplicates, suspicious text.
Step 3b adds: price increases, spending spikes.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from ..models import Finding, Transaction

CENT = Decimal("0.01")

# (name, min gap days, max gap days, charges per year). Every gap must fall in range.
CADENCES = (
    ("weekly", 5, 9, 52),
    ("biweekly", 12, 16, 26),
    ("monthly", 24, 38, 12),
)
BILL_CATEGORIES = {"Utilities", "Housing"}


def _money(d: Decimal) -> str:
    return f"{d.quantize(CENT):.2f}"


def _by_date(txns: list[Transaction]) -> list[Transaction]:
    return sorted(txns, key=lambda t: (t.date, t.row))


def _collapse_repeats(charges: list[Transaction], window_days: int = 3) -> list[Transaction]:
    """Drop same-amount repeats within a few days, so a double charge doesn't break the cadence."""
    kept: list[Transaction] = []
    for t in charges:
        if kept and t.amount == kept[-1].amount and (t.date - kept[-1].date).days <= window_days:
            continue
        kept.append(t)
    return kept

def _next_expected(last: date, cadence: str, gaps: list[int]) -> date:
    """Monthly charges renew on the same day of the month (clamped to month end)."""
    if cadence == "monthly":
        year, month = last.year + last.month // 12, last.month % 12 + 1
        return date(year, month, min(last.day, calendar.monthrange(year, month)[1]))
    return last + timedelta(days=round(median(gaps)))

def find_recurring(txns: list[Transaction], min_occurrences: int = 3) -> list[Finding]:
    """Outgoing charges from one merchant at a regular cadence (weekly, biweekly, monthly)."""
    groups: dict[str, list[Transaction]] = defaultdict(list)
    for t in txns:
        if t.amount < 0:
            groups[t.merchant_key].append(t)

    found = []
    for charges in groups.values():
        charges = _collapse_repeats(_by_date(charges))
        if len(charges) < min_occurrences:
            continue
        gaps = [(b.date - a.date).days for a, b in zip(charges, charges[1:])]
        cadence = next(((name, per_year) for name, lo, hi, per_year in CADENCES if all(lo <= g <= hi for g in gaps)), None)
        if cadence is None:
            continue
        name, per_year = cadence
        amounts = [-t.amount for t in charges]
        latest = amounts[-1]
        found.append((charges, {
            "cadence": name,
            "kind": "bill" if charges[-1].category in BILL_CATEGORIES else "subscription",
            "category": charges[-1].category,
            "occurrences": len(charges),
            "first_date": charges[0].date.isoformat(),
            "last_date": charges[-1].date.isoformat(),
            "typical_amount": _money(median(amounts)),
            "latest_amount": _money(latest),
            "distinct_amounts": len(set(amounts)),
            "annualized_cost": _money(latest * per_year),
            "next_expected_date": _next_expected(charges[-1].date, name, gaps).isoformat(),
        }))

    found.sort(key=lambda item: (item[0][0].merchant, item[0][0].row))
    return [
        Finding(f"rec-{i:03d}", "recurring", charges[0].merchant, tuple(t.txn_id for t in charges), details)
        for i, (charges, details) in enumerate(found, start=1)
    ]


def find_duplicates(txns: list[Transaction], max_days_apart: int = 1) -> list[Finding]:
    """Possible duplicate charges: same merchant, same amount, at most max_days_apart days apart.

    Pairs are flagged for human review. Two identical coffees can be legitimate.
    """
    groups: dict[tuple[str, Decimal], list[Transaction]] = defaultdict(list)
    for t in txns:
        if t.amount < 0:
            groups[(t.merchant_key, t.amount)].append(t)

    pairs = []
    for charges in groups.values():
        charges = _by_date(charges)
        i = 0
        while i < len(charges) - 1:
            a, b = charges[i], charges[i + 1]
            if (b.date - a.date).days <= max_days_apart:
                pairs.append((a, b))
                i += 2  # a charge belongs to at most one pair
            else:
                i += 1

    pairs.sort(key=lambda p: p[0].row)
    return [
        Finding(
            f"dup-{i:03d}", "duplicate", a.merchant, (a.txn_id, b.txn_id),
            {
                "amount": _money(-a.amount),
                "first_date": a.date.isoformat(),
                "second_date": b.date.isoformat(),
                "days_apart": (b.date - a.date).days,
            },
        )
        for i, (a, b) in enumerate(pairs, start=1)
    ]


def find_suspicious(txns: list[Transaction]) -> list[Finding]:
    """Transactions whose description contained instruction-like text."""
    flagged = [t for t in txns if "suspicious_text" in t.flags]
    return [
        Finding(
            f"sus-{i:03d}", "suspicious_text", t.merchant, (t.txn_id,),
            {
                "date": t.date.isoformat(),
                "amount": _money(abs(t.amount)),
                "note": "Description contains instruction-like text. It was not shown to the AI.",
            },
        )
        for i, t in enumerate(flagged, start=1)
    ]
