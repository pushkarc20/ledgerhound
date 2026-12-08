"""Deterministic detectors. Every number in a Finding is computed here, not by a model."""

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


# ---------- helpers ----------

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


def _runs(values: list[Decimal]) -> list[list[int]]:
    """Consecutive equal values as [start_index, length]: [10,10,12,12,12] -> [[0,2],[2,3]]."""
    runs: list[list[int]] = []
    for i, v in enumerate(values):
        if runs and values[runs[-1][0]] == v:
            runs[-1][1] += 1
        else:
            runs.append([i, 1])
    return runs


def _recurring_groups(txns: list[Transaction], min_occurrences: int = 3):
    """(charges, cadence, per_year, gaps) for each merchant charging at a regular cadence."""
    groups: dict[str, list[Transaction]] = defaultdict(list)
    for t in txns:
        if t.amount < 0:
            groups[t.merchant_key].append(t)

    out = []
    for charges in groups.values():
        charges = _collapse_repeats(_by_date(charges))
        if len(charges) < min_occurrences:
            continue
        gaps = [(b.date - a.date).days for a, b in zip(charges, charges[1:])]
        for name, lo, hi, per_year in CADENCES:
            if all(lo <= g <= hi for g in gaps):
                out.append((charges, name, per_year, gaps))
                break
    out.sort(key=lambda g: (g[0][0].merchant, g[0][0].row))
    return out


# ---------- detectors ----------

def find_recurring(txns: list[Transaction], min_occurrences: int = 3) -> list[Finding]:
    """Outgoing charges from one merchant at a regular cadence (weekly, biweekly, monthly)."""
    findings = []
    for i, (charges, cadence, per_year, gaps) in enumerate(_recurring_groups(txns, min_occurrences), start=1):
        amounts = [-t.amount for t in charges]
        latest = amounts[-1]
        findings.append(Finding(
            f"rec-{i:03d}", "recurring", charges[0].merchant, tuple(t.txn_id for t in charges),
            {
                "cadence": cadence,
                "kind": "bill" if charges[-1].category in BILL_CATEGORIES else "subscription",
                "category": charges[-1].category,
                "occurrences": len(charges),
                "first_date": charges[0].date.isoformat(),
                "last_date": charges[-1].date.isoformat(),
                "typical_amount": _money(median(amounts)),
                "latest_amount": _money(latest),
                "distinct_amounts": len(set(amounts)),
                "annualized_cost": _money(latest * per_year),
                "next_expected_date": _next_expected(charges[-1].date, cadence, gaps).isoformat(),
            },
        ))
    return findings


def find_price_increases(txns: list[Transaction], min_increase_pct: Decimal = Decimal("2")) -> list[Finding]:
    """A recurring charge that was stable, stepped up, and stayed up.

    Requires the old price to hold for at least 2 charges, and the new price to
    hold for at least 2 charges or to be the latest one. A bill whose amount
    varies every month (electricity) never forms stable runs, so it's ignored.
    """
    findings = []
    for charges, cadence, per_year, _ in _recurring_groups(txns):
        amounts = [-t.amount for t in charges]
        runs = _runs(amounts)
        for (s0, n0), (s1, n1) in zip(runs, runs[1:]):
            old, new = amounts[s0], amounts[s1]
            reaches_end = s1 + n1 == len(amounts)
            if new <= old or n0 < 2 or not (n1 >= 2 or reaches_end):
                continue
            pct = (new - old) / old * 100
            if pct < min_increase_pct:
                continue
            before, after = charges[s1 - 1], charges[s1]
            findings.append(Finding(
                f"inc-{len(findings) + 1:03d}", "price_increase", after.merchant, (before.txn_id, after.txn_id),
                {
                    "cadence": cadence,
                    "old_amount": _money(old),
                    "new_amount": _money(new),
                    "increase_amount": _money(new - old),
                    "increase_pct": f"{pct.quantize(Decimal('0.1'))}",
                    "effective_date": after.date.isoformat(),
                    "annualized_increase": _money((new - old) * per_year),
                },
            ))
    return findings


def find_spikes(
    txns: list[Transaction],
    multiplier: Decimal = Decimal("5"),
    min_excess: Decimal = Decimal("250"),
    min_history: int = 5,
) -> list[Finding]:
    """One-off charges far above typical spending.

    The baseline is the charge's category median when that category has at
    least `min_history` other charges; otherwise it falls back to the median of
    all everyday spending (so weak categorization can't silently hide a spike).
    A spike must be at least `multiplier` times the baseline AND at least
    `min_excess` dollars above it. Recurring charges (rent) are excluded.
    """
    recurring_ids = {t.txn_id for charges, *_ in _recurring_groups(txns) for t in charges}
    everyday = [t for t in txns if t.amount < 0 and t.txn_id not in recurring_ids]
    if len(everyday) < min_history + 1:
        return []
    overall_median = median(-t.amount for t in everyday)

    by_category: dict[str, list[Transaction]] = defaultdict(list)
    for t in everyday:
        by_category[t.category].append(t)
    baselines = {
        category: (("category", median(-t.amount for t in charges)) if len(charges) >= min_history + 1 else ("all_spending", overall_median))
        for category, charges in by_category.items()
    }

    hits = []
    for t in everyday:
        source, base = baselines[t.category]
        amount = -t.amount
        if amount >= base * multiplier and amount - base >= min_excess:
            hits.append((t, source, base))

    hits.sort(key=lambda h: h[0].row)
    return [
        Finding(
            f"spk-{i:03d}", "spike", t.merchant, (t.txn_id,),
            {
                "amount": _money(-t.amount),
                "category": t.category,
                "baseline": source,  # "category" or "all_spending"
                "baseline_median": _money(base),
                "times_median": f"{(-t.amount / base).quantize(Decimal('0.1'))}",
                "date": t.date.isoformat(),
            },
        )
        for i, (t, source, base) in enumerate(hits, start=1)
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


def run_all_detectors(txns: list[Transaction]) -> list[Finding]:
    """Every detector, in a stable order."""
    return (
        find_recurring(txns)
        + find_price_increases(txns)
        + find_duplicates(txns)
        + find_spikes(txns)
        + find_suspicious(txns)
    )
