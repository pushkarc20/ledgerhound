"""python -m ledgerhound.analysis FILE : print detector findings locally."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..ingest import read_transactions
from .detectors import run_all_detectors


def _summary(f) -> str:
    d = f.details
    if f.kind == "recurring":
        return f"{d['cadence']} {d['kind']}, {d['occurrences']}x, latest ${d['latest_amount']}, ~${d['annualized_cost']}/yr"
    if f.kind == "price_increase":
        return f"${d['old_amount']} -> ${d['new_amount']} (+{d['increase_pct']}%) from {d['effective_date']}, ~+${d['annualized_increase']}/yr"
    if f.kind == "duplicate":
        return f"${d['amount']} charged twice, {d['days_apart']} day(s) apart"
    if f.kind == "spike":
        scope = f"{d['category']} median" if d["baseline"] == "category" else "median of all everyday spending"
    return f"${d['amount']} in {d['category']}, {d['times_median']}x the {scope} (${d['baseline_median']})"    return d.get("note", "")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.analysis", description="Run detectors on a bank CSV (local only).")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args(argv)

    for f in run_all_detectors(read_transactions(args.csv)):
        evidence = ", ".join(f.txn_ids) if len(f.txn_ids) <= 3 else f"{f.txn_ids[0]} ... {f.txn_ids[-1]} ({len(f.txn_ids)})"
        print(f"{f.finding_id}  {f.kind:<15} {f.merchant:<18} {_summary(f)}  [{evidence}]")


if __name__ == "__main__":
    main()
