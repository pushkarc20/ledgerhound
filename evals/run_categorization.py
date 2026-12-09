"""Categorization eval: rules only vs rules + LLM fallback, on held-out merchants.

Usage:
  uv run python evals/run_categorization.py --models claude-haiku-5-5 --seeds 5
  uv run python evals/run_categorization.py --models qwen3:4b-instruct --seeds 3

Writes evals/results/categorization/<model>.json and regenerates comparison.md.
Only merchant-name fragments (letters only) of rule misses are sent to the model.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median

from ledgerhound.agent import AnthropicBackend, OllamaBackend, is_local_host
from ledgerhound.agent.pricing import cost_usd
from ledgerhound.analysis.llm_categorize import MAX_KEY_CHARS, apply_llm_categories
from ledgerhound.generate.generator import write_dataset
from ledgerhound.ingest import read_transactions
from ledgerhound.tools.redact import redact_text


def _slug(model: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def _backend(model: str):
    if model.startswith("claude-"):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit('ANTHROPIC_API_KEY is not set. Run: read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY')
        b = AnthropicBackend(model)
        return b, (lambda i, o: cost_usd(model, i, o)), (lambda: None)
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not is_local_host(host):
        raise SystemExit(f"OLLAMA_HOST is {host}, which is not this machine.")
    b = OllamaBackend(model, host=host)
    return b, (lambda i, o: Decimal(0)), b.unload


def _accuracy(txns, truth) -> float:
    return sum(t.category == r["category"] for t, r in zip(txns, truth)) / len(txns)


def evaluate(model: str, seeds: list[int], budget: float) -> dict:
    backend, cost_fn, cleanup = _backend(model)
    rows = before_hits = after_hits = calls = in_tok = out_tok = keys_sent = rejected = 0
    cost = Decimal(0)
    latencies, wrong = [], Counter()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for seed in seeds:
                if float(cost) >= budget:
                    print(f"Budget ${budget:.2f} reached; stopping.", file=sys.stderr)
                    break
                csv_path, truth_path = write_dataset(Path(tmp), seed=seed, fmt="alpha", holdout=True)
                txns = read_transactions(csv_path)
                truth = json.loads(truth_path.read_text(encoding="utf-8"))["rows"]
                out, rep = apply_llm_categories(txns, backend, cost_fn)
                rows += len(txns)
                before_hits += sum(t.category == r["category"] for t, r in zip(txns, truth))
                after_hits += sum(t.category == r["category"] for t, r in zip(out, truth))
                calls += rep.calls
                in_tok += rep.input_tokens
                out_tok += rep.output_tokens
                keys_sent += rep.keys_sent
                rejected += rep.rejected_assignments
                cost += rep.cost_usd or 0
                latencies.append(rep.latency_ms)
                for t, r in zip(out, truth):
                    if "llm_category" in t.flags and t.category != r["category"]:
                        wrong[f"{redact_text(t.merchant_key)[:MAX_KEY_CHARS]}: {t.category} (expected {r['category']})"] += 1
                print(f"{model:<20} seed {seed}: {_accuracy(txns, truth):.1%} -> {_accuracy(out, truth):.1%}  "
                      f"({rep.keys_sent} fragments, {rep.calls} call(s), {rep.latency_ms / 1000:.1f}s, ${float(rep.cost_usd or 0):.5f})", flush=True)
    finally:
        cleanup()
    return {
        "model": model,
        "datasets": len(latencies),
        "transactions": rows,
        "accuracy_rules_only": round(before_hits / rows, 4) if rows else None,
        "accuracy_with_llm": round(after_hits / rows, 4) if rows else None,
        "fragments_sent_per_dataset": round(keys_sent / len(latencies), 1) if latencies else None,
        "calls": calls,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "rejected_assignments": rejected,
        "total_cost_usd": float(cost),
        "cost_per_1000_txns_usd": round(float(cost) / rows * 1000, 6) if rows else None,
        "median_latency_ms_per_dataset": round(median(latencies)) if latencies else None,
        "wrong_assignments": dict(wrong.most_common(10)),
    }


def comparison_markdown(out_dir: Path) -> str:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out_dir.glob("*.json"))]
    lines = [
        "## Categorization on held-out merchants: rules only vs rules + LLM fallback",
        "",
        "| Model | Datasets | Rules only | Rules + LLM | Fragments sent / dataset | Median latency / dataset | Cost / 1,000 txns |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        cost = "$0" if r["total_cost_usd"] == 0 else f"${r['cost_per_1000_txns_usd']:.4f}"
        lines.append(
            f"| {r['model']} | {r['datasets']} | {r['accuracy_rules_only']:.1%} | **{r['accuracy_with_llm']:.1%}** | "
            f"{r['fragments_sent_per_dataset']} | {r['median_latency_ms_per_dataset'] / 1000:.1f} s | {cost} |"
        )
    lines.append("")
    for r in rows:
        if r["wrong_assignments"]:
            lines.append(f"- **{r['model']}** most common mistakes: " + "; ".join(f"{k} x{v}" for k, v in r["wrong_assignments"].items()))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Measure the LLM categorization fallback on held-out merchants.")
    parser.add_argument("--models", nargs="+", default=["claude-haiku-5-5"])
    parser.add_argument("--seeds", type=int, default=5, help="evaluate held-out seeds 1..N")
    parser.add_argument("--out", type=Path, default=Path("evals/results/categorization"))
    parser.add_argument("--budget-usd", type=float, default=0.50)
    args = parser.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    for model in args.models:
        result = evaluate(model, list(range(1, args.seeds + 1)), args.budget_usd)
        (args.out / f"{_slug(model)}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    markdown = comparison_markdown(args.out)
    (args.out / "comparison.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)


if __name__ == "__main__":
    main()
