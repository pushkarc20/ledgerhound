"""Routing report: derive the per-task model choice from committed eval results, and compare modes.

Usage:
  uv run python evals/run_routing.py            # reads evals/results, writes evals/results/routing.md

No model calls: it combines the categorization eval (held-out merchants) and the agent eval (15 tasks).
Re-run it after either eval changes; tests/test_routing.py fails if the runtime defaults disagree.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from ledgerhound.agent.routing import QUALITY_BARS, ROUTED_DEFAULTS, TASKS, Evidence, choose, load_evidence

LABELS = {"categorize": "Categorize unknown merchants", "reason": "Multi-step reasoning (agent loop)"}
METRIC = {"categorize": "accuracy (held-out)", "reason": "task pass rate"}
UNIT = {"categorize": "dataset", "reason": "task"}


def _money(x: float) -> str:
    return "$0" if x == 0 else f"${x:.4f}"


def report(results_dir: Path) -> str:
    ev = load_evidence(results_dir)
    by_model = {t: {e.model: e for e in ev[t]} for t in TASKS}
    lines = ["## Routing by task, derived from the evals", "",
             "Rule: a model qualifies if it meets the task's quality bar; prefer a qualifying local model "
             "(stays on this machine, $0), else the cheapest qualifying cloud model.", ""]
    for t in TASKS:
        c = choose(t, ev[t])
        lines += [f"### {LABELS[t]} (bar: {QUALITY_BARS[t]:.0%} {METRIC[t]})", "",
                  f"| Model | Where | {METRIC[t].capitalize()} | Cost / {UNIT[t]} | Median latency | Meets bar |",
                  "|---|---|---|---|---|---|"]
        for e in sorted(ev[t], key=lambda e: (not e.local, e.cost_usd)):
            pick = " **chosen**" if e.model == c.model else ""
            lines.append(f"| {e.model}{pick} | {'local' if e.local else 'cloud'} | {e.quality:.1%} | {_money(e.cost_usd)} | "
                         f"{e.latency_ms / 1000:.1f} s | {'yes' if e.quality >= QUALITY_BARS[t] else 'no'} |")
        lines += ["", f"Chosen: **{c.model}**: {c.why}.", ""]

    def pipeline(cat: Evidence, rea: Evidence, fragments: str, rest: str) -> str:
        return (f"{cat.quality:.1%} | {rea.quality:.0%} | {_money(cat.cost_usd + rea.cost_usd)} | "
                f"{(cat.latency_ms + rea.latency_ms) / 1000:.1f} s | {fragments} | {rest} |")

    local, haiku = ROUTED_DEFAULTS["categorize"], ROUTED_DEFAULTS["reason"]
    try:
        rows = {
            "local": pipeline(by_model["categorize"][local], by_model["reason"][local], "no", "no"),
            "cloud": pipeline(by_model["categorize"][haiku], by_model["reason"][haiku], "**yes**", "yes"),
            "routed": pipeline(by_model["categorize"][local], by_model["reason"][haiku], "no", "yes"),
        }
    except KeyError as e:
        raise SystemExit(f"Missing eval results for {e}. Run the categorization and agent evals for both models first.") from None
    lines += ["### The three modes, end to end (one held-out dataset categorized, then one agent task)", "",
              "| Mode | Categorization accuracy | Agent pass rate | Est. cost | Latency | Merchant fragments leave the machine | Question and tool results leave |",
              "|---|---|---|---|---|---|---|"]
    lines += [f"| {mode}{' (local + Haiku)' if mode == 'routed' else ''} | {row}" for mode, row in rows.items()]
    cat_l, cat_c = by_model["categorize"][local], by_model["categorize"][haiku]
    lines += ["", f"Routing categorization locally saves {_money(cat_c.cost_usd)} per dataset, so the reason to route is privacy, "
              f"not cost: merchant fragments stay on the machine, for {(cat_c.quality - cat_l.quality) * 100:.1f} points of "
              f"accuracy and {(cat_l.latency_ms - cat_c.latency_ms) / 1000:.1f} s of latency. Reasoning stays in the cloud because "
              f"the local model passes {by_model['reason'][local].quality:.0%} of agent tasks against the {QUALITY_BARS['reason']:.0%} bar.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Derive per-task routing from eval results.")
    parser.add_argument("--results", type=Path, default=Path("evals/results"))
    args = parser.parse_args(argv)
    md = report(args.results)
    (args.results / "routing.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
