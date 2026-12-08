"""python -m ledgerhound.analysis FILE : print detector findings locally."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..ingest import read_transactions
from .detectors import find_duplicates, find_recurring, find_suspicious


def _summary(f) -> str:
    d = f.details
    if f.kind == "recurring":
        return f"{d['cadence']} {d['kind']}, {d['occurrences']}x, latest ${d['latest_amount']}, ~${d['annualized_cost']}/yr"
    if f.kind == "duplicate":
        return f"${d['amount']} charged twice, {d['days_apart']} day(s) apart"
    return d.get("note", "")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.analysis", description="Run detectors on a bank CSV (local only).")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args(argv)

    txns = read_transactions(args.csv)
    findings = find_recurring(txns) + find_duplicates(txns) + find_suspicious(txns)
    for f in findings:
        evidence = ", ".join(f.txn_ids) if len(f.txn_ids) <= 3 else f"{f.txn_ids[0]} ... {f.txn_ids[-1]} ({len(f.txn_ids)})"
        print(f"{f.finding_id}  {f.kind:<15} {f.merchant:<18} {_summary(f)}  [{evidence}]")


if __name__ == "__main__":
    main()
