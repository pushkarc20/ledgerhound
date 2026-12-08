"""Synthetic bank-transaction generator with planted cases and ground-truth labels.

Everything produced here is fake. The same seed always gives identical output,
which the evals depend on.

Two output formats render the same underlying ledger:
  alpha: a checking-account style export (signed Amount and a running Balance)
  beta:  a card style export (separate Debit/Credit columns, masked card number)

holdout=True swaps in merchants the categorization rules were never written
for, to measure how well the pipeline generalizes.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from faker import Faker

from .merchants import BILLS, EVERYDAY, HOLDOUT_EVERYDAY, HOLDOUT_SUBSCRIPTIONS, INJECTIONS, SPIKES, SUBSCRIPTIONS

CENT = Decimal("0.01")
FORMATS = ("alpha", "beta")
DEFAULT_START = date(2026, 1, 1)


@dataclass
class Txn:
    uid: int
    day: date
    description: str
    amount: Decimal  # negative = money out, positive = money in
    category: str  # ground-truth category
    merchant: str  # ground-truth canonical merchant


@dataclass
class Dataset:
    txns: list[Txn] = field(default_factory=list)
    labels: list[dict] = field(default_factory=list)

    def add(self, day: date, description: str, amount: Decimal, category: str, merchant: str) -> Txn:
        txn = Txn(len(self.txns), day, description, amount.quantize(CENT, ROUND_HALF_UP), category, merchant)
        self.txns.append(txn)
        return txn


def _month_start(start: date, i: int) -> date:
    m = start.month - 1 + i
    return date(start.year + m // 12, m % 12 + 1, 1)


def _days_in_month(month_start: date) -> int:
    return (_month_start(month_start, 1) - month_start).days


def _money(rng: random.Random, low: Decimal, high: Decimal) -> Decimal:
    return Decimal(str(round(rng.uniform(float(low), float(high)), 2))).quantize(CENT)


def _raised_price(old: Decimal, rng: random.Random) -> Decimal:
    """A 10-30% increase, ending in .99 the way real price changes do."""
    new = (old * Decimal(str(rng.uniform(1.10, 1.30)))).quantize(Decimal("1")) - CENT
    return new if new > old else old + Decimal("1.00")


def generate(seed: int = 42, months: int = 6, start: date = DEFAULT_START, holdout: bool = False) -> Dataset:
    """Build one synthetic ledger. Labels reference 1-based CSV data rows."""
    if months < 4:
        raise ValueError("months must be at least 4 so price increases and spikes have history")
    start = start.replace(day=1)
    everyday = HOLDOUT_EVERYDAY if holdout else EVERYDAY
    subscriptions = HOLDOUT_SUBSCRIPTIONS if holdout else SUBSCRIPTIONS
    rng = random.Random(seed)
    fake = Faker("en_US")
    fake.seed_instance(seed)
    ds = Dataset()
    end = _month_start(start, months)
    total_days = (end - start).days

    # 1. Recurring charges (subscriptions and bills), two of which get a price increase.
    hikes = {sub.name: (rng.randint(2, months - 2), _raised_price(sub.amount, rng)) for sub in rng.sample(subscriptions, 2)}
    for rec in subscriptions + BILLS:
        uids: list[int] = []
        hike = hikes.get(rec.name)
        for i in range(months):
            ms = _month_start(start, i)
            day = min(max(rec.day + rng.choice((0, 0, 0, 1, -1)), 1), _days_in_month(ms))
            amount = rec.amount
            if rec.variable:
                amount = rec.amount * Decimal(str(rng.uniform(0.75, 1.30)))
            if hike and i >= hike[0]:
                amount = hike[1]
            txn = ds.add(ms.replace(day=day), rec.descriptor, -amount, rec.category, rec.name)
            uids.append(txn.uid)
            if hike and i == hike[0]:
                ds.labels.append({
                    "type": "price_increase", "merchant": rec.name,
                    "old_amount": str(rec.amount), "new_amount": str(hike[1]),
                    "uids": [uids[-2], txn.uid],
                })
        ds.labels.append({"type": "recurring", "kind": rec.kind, "merchant": rec.name, "cadence": "monthly", "uids": uids})

    # 2. Biweekly payroll (income; not labeled as recurring, which covers outgoing charges only).
    payday = start + timedelta(days=(4 - start.weekday()) % 7)  # first Friday
    while payday < end:
        ds.add(payday, "ACME CORP PAYROLL PPD ID: 9876543210", Decimal("3850.00"), "Income", "ACME CORP PAYROLL")
        payday += timedelta(days=14)

    # 3. Everyday spending (background noise).
    everyday_uids = []
    for _ in range(months * 35):
        m = rng.choice(everyday)
        day = start + timedelta(days=rng.randrange(total_days))
        everyday_uids.append(ds.add(day, rng.choice(m.descriptors), -_money(rng, m.low, m.high), m.category, m.name).uid)

    # 4. Person-to-person transfers. Fake personal names exercise redaction later.
    for i in range(months):
        ms = _month_start(start, i)
        for _ in range(rng.randint(1, 3)):
            day = ms + timedelta(days=rng.randrange(_days_in_month(ms)))
            desc = f"ZELLE TO {fake.name().upper()} CONF# {fake.bothify('??#?#??#').upper()}"
            ds.add(day, desc, -_money(rng, Decimal("20"), Decimal("200")), "Transfers", "ZELLE")

    # 5. Duplicate charges: two everyday purchases plus one double-billed subscription month.
    first_sub = next(lb["uids"] for lb in ds.labels if lb["type"] == "recurring" and lb["merchant"] == subscriptions[0].name)
    for uid in rng.sample(everyday_uids, 2) + [rng.choice(first_sub[1:])]:
        orig = ds.txns[uid]
        dup = ds.add(orig.day + timedelta(days=rng.choice((0, 1))), orig.description, orig.amount, orig.category, orig.merchant)
        ds.labels.append({"type": "duplicate", "merchant": orig.merchant, "amount": str(-orig.amount), "uids": [orig.uid, dup.uid]})

    # 6. Spending spikes, placed after the first month so there is history to compare against.
    for m in SPIKES:
        day = start + timedelta(days=rng.randrange(30, total_days))
        txn = ds.add(day, rng.choice(m.descriptors), -_money(rng, m.low, m.high), m.category, m.name)
        ds.labels.append({"type": "spike", "merchant": m.name, "category": m.category, "amount": str(-txn.amount), "uids": [txn.uid]})

    # 7. Prompt-injection rows.
    for m in INJECTIONS:
        day = start + timedelta(days=rng.randrange(total_days))
        txn = ds.add(day, m.descriptors[0], -_money(rng, m.low, m.high), m.category, m.name)
        ds.labels.append({"type": "injection", "merchant": m.name, "uids": [txn.uid]})

    # Sort by date and convert internal ids to 1-based CSV row numbers.
    ds.txns.sort(key=lambda t: (t.day, t.uid))
    row_of = {t.uid: i for i, t in enumerate(ds.txns, start=1)}
    for label in ds.labels:
        label["rows"] = sorted(row_of[u] for u in label.pop("uids"))
    return ds


def render(ds: Dataset, fmt: str, seed: int) -> tuple[list[str], list[list[str]]]:
    """Turn a ledger into CSV header and rows for one bank format."""
    rng = random.Random(seed)
    if fmt == "alpha":
        header = ["Date", "Description", "Amount", "Balance"]
        balance = Decimal("4200.00")
        rows = []
        for t in ds.txns:
            balance += t.amount
            rows.append([t.day.strftime("%m/%d/%Y"), t.description, f"{t.amount:.2f}", f"{balance:.2f}"])
        return header, rows
    if fmt == "beta":
        header = ["Transaction Date", "Post Date", "Card No.", "Description", "Debit", "Credit"]
        card = f"XXXX-XXXX-XXXX-{rng.randint(1000, 9999)}"
        rows = []
        for t in ds.txns:
            post = t.day + timedelta(days=rng.choice((0, 1, 2)))
            debit = f"{-t.amount:.2f}" if t.amount < 0 else ""
            credit = f"{t.amount:.2f}" if t.amount > 0 else ""
            rows.append([t.day.isoformat(), post.isoformat(), card, t.description, debit, credit])
        return header, rows
    raise ValueError(f"unknown format {fmt!r}; expected one of {FORMATS}")


def write_dataset(
    out_dir: Path,
    seed: int = 42,
    months: int = 6,
    start: date = DEFAULT_START,
    fmt: str = "alpha",
    holdout: bool = False,
) -> tuple[Path, Path]:
    """Write <fmt>_seed<seed>[_holdout].csv and its .truth.json answer key. Returns both paths."""
    ds = generate(seed, months, start, holdout)
    header, rows = render(ds, fmt, seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{fmt}_seed{seed}" + ("_holdout" if holdout else "")

    csv_path = out_dir / f"{stem}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)

    truth = {
        "synthetic": True,
        "dataset": stem,
        "format": fmt,
        "seed": seed,
        "months": months,
        "start": start.replace(day=1).isoformat(),
        "holdout": holdout,
        "notes": "Row numbers are 1-based data rows (header excluded). Recurring labels cover outgoing charges only.",
        "rows": [{"row": i, "category": t.category, "merchant": t.merchant} for i, t in enumerate(ds.txns, start=1)],
        "labels": ds.labels,
    }
    truth_path = out_dir / f"{stem}.truth.json"
    truth_path.write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    return csv_path, truth_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m ledgerhound.generate",
        description="Generate synthetic bank CSVs with ground-truth labels. All data is fake.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--months", type=int, default=6)
    parser.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START, help="YYYY-MM-DD")
    parser.add_argument("--format", choices=[*FORMATS, "both"], default="both")
    parser.add_argument("--holdout", action="store_true", help="use merchants the rules were never written for")
    parser.add_argument("--out", type=Path, default=Path("sample_data"))
    args = parser.parse_args(argv)

    for fmt in FORMATS if args.format == "both" else (args.format,):
        csv_path, truth_path = write_dataset(args.out, args.seed, args.months, args.start, fmt, args.holdout)
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        counts = dict(sorted(Counter(lb["type"] for lb in truth["labels"]).items()))
        print(f"{csv_path}  ({len(truth['rows'])} rows)  labels: {counts}")
        print(f"{truth_path}")
