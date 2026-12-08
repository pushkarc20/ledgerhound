"""python -m ledgerhound.ingest FILE [--truth TRUTH] : inspect and score a CSV locally."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from ..models import UNKNOWN_MERCHANT
from .normalize import read_transactions


def _same_merchant(ours: str, truth: str) -> bool:
    # An unknown merchant should be reported as unknown, not guessed.
    return ours == truth or (ours == UNKNOWN_MERCHANT and truth.startswith("UNKNOWN"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.ingest", description="Normalize and categorize a bank CSV (local only).")
    parser.add_argument("csv", type=Path)
    parser.add_argument("--truth", type=Path, help="ground-truth .truth.json to score against")
    args = parser.parse_args(argv)

    txns = read_transactions(args.csv)
    if not txns:
        raise SystemExit("no transactions found")
    print(f"{len(txns)} transactions, {min(t.date for t in txns)} to {max(t.date for t in txns)}")
    for category, n in Counter(t.category for t in txns).most_common():
        print(f"  {category:<14} {n}")

    flagged = [t for t in txns if t.flags]
    print(f"flagged: {len(flagged)}")
    for t in flagged:
        print(f"  {t.txn_id}  {t.merchant:<18} {','.join(t.flags)}")

    if args.truth:
        truth = json.loads(args.truth.read_text(encoding="utf-8"))["rows"]
        if len(truth) != len(txns):
            raise SystemExit("truth file does not match this CSV (row counts differ)")
        n = len(txns)
        cat_hits = sum(t.category == r["category"] for t, r in zip(txns, truth))
        merch_hits = sum(_same_merchant(t.merchant, r["merchant"]) for t, r in zip(txns, truth))
        print(f"category accuracy: {cat_hits}/{n} = {cat_hits / n:.1%}")
        print(f"merchant accuracy: {merch_hits}/{n} = {merch_hits / n:.1%}")
        misses = [(t, r) for t, r in zip(txns, truth) if t.category != r["category"]][:10]
        for t, r in misses:
            print(f"  miss {t.txn_id}: got {t.category}, expected {r['category']}")


if __name__ == "__main__":
    main()
