"""Detection eval: score every detector against ground truth across many seeds.

Usage:
  uv run python evals/run_detection.py --seeds 20
  uv run python evals/run_detection.py --seeds 10 --min-f1 0.95   # CI quality gate

Dataset variants:
  standard: merchants the categorization rules were written for
  holdout:  merchants the rules have never seen (measures generalization)

A predicted finding matches a ground-truth label only when their evidence rows
are identical, so matching never depends on merchant names. Only the alpha
format is scored; tests prove alpha and beta normalize to the same ledger.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from ledgerhound.analysis.detectors import run_all_detectors
from ledgerhound.generate.generator import write_dataset
from ledgerhound.ingest import read_transactions

# ground-truth label type -> detector finding kind
KIND_OF_LABEL = {
    "recurring": "recurring",
    "price_increase": "price_increase",
    "duplicate": "duplicate",
    "spike": "spike",
    "injection": "suspicious_text",
}
KINDS = list(KIND_OF_LABEL.values())
VARIANTS = ("standard", "holdout")


def _rows(finding) -> tuple[int, ...]:
    return tuple(sorted(int(tid[1:]) for tid in finding.txn_ids))


def score_dataset(csv_path: Path, truth_path: Path):
    """Return per-kind TP/FP/FN counts, correct category count, and transaction count."""
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    txns = read_transactions(csv_path)
    findings = run_all_detectors(txns)
    counts = {}
    for kind in KINDS:
        expected = {tuple(lb["rows"]) for lb in truth["labels"] if KIND_OF_LABEL[lb["type"]] == kind}
        predicted = {_rows(f) for f in findings if f.kind == kind}
        counts[kind] = {
            "tp": len(expected & predicted),
            "fp": len(predicted - expected),
            "fn": len(expected - predicted),
        }
    correct = sum(t.category == r["category"] for t, r in zip(txns, truth["rows"]))
    return counts, correct, len(txns)


def _prf(c: dict) -> tuple:
    tp, fp, fn = c["tp"], c["fp"], c["fn"]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    if precision is None or recall is None:
        return precision, recall, None
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def evaluate(seeds: list[int]) -> dict:
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        for variant in VARIANTS:
            totals = {k: {"tp": 0, "fp": 0, "fn": 0} for k in KINDS}
            correct = total = 0
            for seed in seeds:
                csv_path, truth_path = write_dataset(Path(tmp) / variant, seed=seed, fmt="alpha", holdout=variant == "holdout")
                counts, c, n = score_dataset(csv_path, truth_path)
                for k in KINDS:
                    for key in totals[k]:
                        totals[k][key] += counts[k][key]
                correct += c
                total += n
            results[variant] = {
                "categorization_accuracy": correct / total,
                "transactions": total,
                "detection": {
                    k: {**totals[k], **dict(zip(("precision", "recall", "f1"), _prf(totals[k])))} for k in KINDS
                },
            }
    return results


def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def to_markdown(results: dict, seeds: list[int]) -> str:
    lines = [f"## Detection eval: {len(seeds)} seeds per variant, synthetic data", ""]
    for variant, res in results.items():
        lines += [
            f"### {variant}",
            "",
            f"Categorization accuracy: **{_pct(res['categorization_accuracy'])}** over {res['transactions']} transactions",
            "",
            "| Finding type | Precision | Recall | F1 | TP | FP | FN |",
            "|---|---|---|---|---|---|---|",
        ]
        for kind, m in res["detection"].items():
            lines.append(f"| {kind} | {_pct(m['precision'])} | {_pct(m['recall'])} | {_pct(m['f1'])} | {m['tp']} | {m['fp']} | {m['fn']} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Score detectors against synthetic ground truth.")
    parser.add_argument("--seeds", type=int, default=20, help="evaluate seeds 1..N")
    parser.add_argument("--out", type=Path, default=Path("evals/results"))
    parser.add_argument("--min-f1", type=float, default=None, help="exit 1 if any standard-set F1 is below this")
    args = parser.parse_args(argv)

    seeds = list(range(1, args.seeds + 1))
    started = time.perf_counter()
    results = evaluate(seeds)
    markdown = to_markdown(results, seeds)
    print(markdown)
    print(f"(ran in {time.perf_counter() - started:.1f}s)")

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "detection.md").write_text(markdown + "\n", encoding="utf-8")
    (args.out / "detection.json").write_text(json.dumps({"seeds": seeds, "results": results}, indent=2) + "\n", encoding="utf-8")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")  # shows the table on the GitHub Actions run page
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(markdown + "\n")

    if args.min_f1 is not None:
        failing = [k for k, m in results["standard"]["detection"].items() if m["f1"] is None or m["f1"] < args.min_f1]
        if failing:
            print(f"FAIL: standard-set F1 below {args.min_f1} for: {', '.join(failing)}", file=sys.stderr)
            sys.exit(1)
        print(f"PASS: every standard-set F1 >= {args.min_f1}")


if __name__ == "__main__":
    main()
