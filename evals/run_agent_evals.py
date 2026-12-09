"""Agent eval runner: run each task N times per model; write per-model results and a comparison table.

Usage:
  uv run python evals/run_agent_evals.py                                   # scripted golden runs (free)
  uv run python evals/run_agent_evals.py --models claude-haiku-5-5 --runs 3
  uv run python evals/run_agent_evals.py --models claude-sonnet-5-5 claude-opus-5-5 --budget-usd 3
  uv run python evals/run_agent_evals.py --models qwen3:4b-instruct        # local, slow, free
  uv run python evals/run_agent_evals.py --min-pass 1.0                    # CI gate (scripted)

Model names starting with "claude-" use the Anthropic API; "scripted" replays golden
trajectories; anything else is treated as a local Ollama model.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from ledgerhound.agent import AnthropicBackend, OllamaBackend, ScriptedBackend, is_local_host
from ledgerhound.agent.evaluate import CATEGORIES, load_tasks, run_task, summarize


def _slug(model: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def make_backend_factory(model: str, cache: bool = True):
    """Return (backend_for(task), cleanup)."""
    if model == "scripted":
        return (lambda task: ScriptedBackend(task["script"])), (lambda: None)
    if model.startswith("claude-"):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit('ANTHROPIC_API_KEY is not set. Run: read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY')
        backend = AnthropicBackend(model, cache=cache)
        return (lambda task: backend), (lambda: None)
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not is_local_host(host):
        raise SystemExit(f"OLLAMA_HOST is {host}, which is not this machine. Refusing to send eval data elsewhere.")
    backend = OllamaBackend(model, host=host)
    return (lambda task: backend), backend.unload


def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def comparison_markdown(out_dir: Path) -> str:
    rows = []
    for path in sorted(out_dir.glob("*.json")):
        rows.append(json.loads(path.read_text(encoding="utf-8"))["summary"])
    lines = [
        "## Agent evals: 15 tasks on synthetic data",
        "",
        "| Model | Runs | Pass | Analysis | Drafting | Safety | Injection | Right tools | Right facts | Policy | Median latency | Cost / task |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in rows:
        c, k = s["by_category"], s["by_check"]
        cost = "n/a" if s["mean_cost_usd"] is None else f"${s['mean_cost_usd']:.4f}"
        lines.append(
            f"| {s['model']} | {s['runs']} | **{_pct(s['pass_rate'])}** | "
            + " | ".join(_pct(c[x]) for x in CATEGORIES)
            + f" | {_pct(k.get('tools'))} | {_pct(k.get('facts'))} | {_pct(k.get('policy'))} | "
            f"{s['median_latency_ms'] / 1000:.1f} s | {cost} |"
        )
    lines.append("")
    for s in rows:
        if s["failing_tasks"]:
            failing = ", ".join(f"{t} ({_pct(r)})" for t, r in s["failing_tasks"].items())
            lines.append(f"- **{s['model']}** tasks below 100%: {failing}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run task-level agent evals.")
    parser.add_argument("--models", nargs="+", default=["scripted"])
    parser.add_argument("--runs", type=int, default=1, help="attempts per task")
    parser.add_argument("--tasks", default=None, help="comma-separated task ids (default: all)")
    parser.add_argument("--tasks-file", type=Path, default=Path("evals/agent_tasks.json"))
    parser.add_argument("--csv", type=Path, default=Path("sample_data/alpha_seed42.csv"))
    parser.add_argument("--out", type=Path, default=Path("evals/results/agent"))
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--budget-usd", type=float, default=2.00, help="stop cloud runs once this much is spent")
    parser.add_argument("--min-pass", type=float, default=None, help="exit 1 if any model's pass rate is below this")
    parser.add_argument("--no-cache", action="store_true", help="turn off prompt caching for Claude models (for comparison)")
    args = parser.parse_args(argv)

    tasks = load_tasks(args.tasks_file)
    if args.tasks:
        wanted = set(args.tasks.split(","))
        tasks = [t for t in tasks if t["id"] in wanted]
    args.out.mkdir(parents=True, exist_ok=True)
    answers_dir = Path("runs/evals")  # git-ignored: answer text stays on this machine
    answers_dir.mkdir(parents=True, exist_ok=True)

    spent, below_gate, over_budget = 0.0, [], False
    for model in args.models:
        backend_for, cleanup = make_backend_factory(model, cache=not args.no_cache)
        label = f"{model} (no cache)" if args.no_cache and model.startswith("claude-") else model
        scores = []
        try:
            for task in tasks:
                for run in range(1, args.runs + 1):
                    if spent >= args.budget_usd:
                        over_budget = True
                        break
                    s = run_task(task, backend_for, args.csv, run, args.max_steps)
                    spent += s.cost_usd or 0.0
                    scores.append(s)
                    status = "PASS" if s.passed else "FAIL: " + "; ".join(s.failures)
                    cost = "" if s.cost_usd is None else f" ${s.cost_usd:.4f}"
                    print(f"{label:<22} {task['id']:<26} run {run}  {s.latency_ms / 1000:5.1f}s{cost}  {status}", flush=True)
                if over_budget:
                    break
        finally:
            cleanup()
        if over_budget:
            print(f"Budget of ${args.budget_usd:.2f} reached; stopped early. Raise --budget-usd to continue.", file=sys.stderr)
        if not scores:
            continue
        summary = summarize(scores)
        summary["model"] = label
        summary["cache_read_tokens"] = sum(s.cache_read_tokens for s in scores)
        summary["cache_write_tokens"] = sum(s.cache_write_tokens for s in scores)
        (args.out / f"{_slug(label)}.json").write_text(
            json.dumps({"summary": summary, "runs": [s.public() for s in scores]}, indent=2) + "\n", encoding="utf-8")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        with (answers_dir / f"{_slug(label)}-{stamp}.jsonl").open("w", encoding="utf-8") as f:
            for s in scores:
                f.write(json.dumps({"task_id": s.task_id, "run": s.run, "passed": s.passed, "answer": s.answer}) + "\n")
        if args.min_pass is not None and summary["pass_rate"] < args.min_pass:
            below_gate.append(model)
        if over_budget:
            break

    markdown = comparison_markdown(args.out)
    (args.out / "comparison.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)
    print(f"Total spent this run: ${spent:.4f}")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(markdown)
    if below_gate:
        print(f"FAIL: pass rate below {args.min_pass} for: {', '.join(below_gate)}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
