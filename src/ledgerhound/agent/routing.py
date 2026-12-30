"""Route by task: pick a model per task from eval evidence, not one model for everything.

Two tasks call a model:
- categorize: label merchants the rules don't know (narrow, constrained output; evals/run_categorization.py)
- reason:     the multi-step agent loop (tool use, drafting, safety; evals/run_agent_evals.py)

Rule (a product decision, written down so it can be argued with):
  1. A model qualifies for a task if its eval score meets that task's quality bar.
  2. Prefer a qualifying LOCAL model: nothing leaves the machine and it costs $0.
  3. Otherwise take the cheapest qualifying cloud model.
  4. If nothing qualifies, take the best scorer and say so.

The runtime uses ROUTED_DEFAULTS (no eval files needed at runtime); a test re-derives the choice from
the committed eval results and fails if they disagree, so the routing can't silently go stale.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Task = Literal["categorize", "reason"]
TASKS: tuple[Task, ...] = ("categorize", "reason")
QUALITY_BARS: dict[Task, float] = {"categorize": 0.85, "reason": 0.95}
ROUTED_DEFAULTS: dict[Task, str] = {"categorize": "qwen3:4b-instruct", "reason": "claude-haiku-5-5"}


def is_local_model(model: str) -> bool:
    return not model.startswith("claude-")


@dataclass(frozen=True)
class Evidence:
    model: str
    quality: float          # categorization accuracy, or agent task pass rate
    cost_usd: float         # per dataset (categorize) or per task (reason)
    latency_ms: int

    @property
    def local(self) -> bool:
        return is_local_model(self.model)


@dataclass(frozen=True)
class Choice:
    task: Task
    model: str
    meets_bar: bool
    why: str


def load_evidence(results_dir: Path) -> dict[Task, list[Evidence]]:
    """Read committed eval results. Skips scripted runs and ablations such as '(no cache)'."""
    out: dict[Task, list[Evidence]] = {"categorize": [], "reason": []}
    for p in sorted((results_dir / "categorization").glob("*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r.get("datasets"):
            out["categorize"].append(Evidence(r["model"], r["accuracy_with_llm"], r["total_cost_usd"] / r["datasets"],
                                              r["median_latency_ms_per_dataset"]))
    for p in sorted((results_dir / "agent").glob("*.json")):
        s = json.loads(p.read_text(encoding="utf-8"))["summary"]
        if s["model"] == "scripted" or " " in s["model"]:
            continue
        out["reason"].append(Evidence(s["model"], s["pass_rate"], s["mean_cost_usd"] or 0.0, s["median_latency_ms"]))
    return out


def choose(task: Task, candidates: list[Evidence], bar: float | None = None) -> Choice:
    bar = QUALITY_BARS[task] if bar is None else bar
    if not candidates:
        raise ValueError(f"No eval evidence for task {task!r}")
    ok = [c for c in candidates if c.quality >= bar]
    local = sorted((c for c in ok if c.local), key=lambda c: -c.quality)
    if local:
        c = local[0]
        return Choice(task, c.model, True, f"local model meets the {bar:.0%} bar ({c.quality:.1%}): stays on this machine, $0")
    cloud = sorted((c for c in ok if not c.local), key=lambda c: (c.cost_usd, -c.quality))
    if cloud:
        c = cloud[0]
        best_local = max((x for x in candidates if x.local), key=lambda x: x.quality, default=None)
        gap = f"; best local scored {best_local.quality:.1%}" if best_local else ""
        return Choice(task, c.model, True, f"no local model meets the {bar:.0%} bar{gap}; cheapest cloud model that does ({c.quality:.1%})")
    c = max(candidates, key=lambda x: x.quality)
    return Choice(task, c.model, False, f"nothing meets the {bar:.0%} bar; best available ({c.quality:.1%})")


@dataclass(frozen=True)
class Route:
    mode: Literal["local", "cloud"]
    model: str


def plan(mode: Literal["local", "cloud", "routed"], *, cloud_model: str, local_model: str,
         llm_categorize: bool) -> dict[Task, Route | None]:
    """Which model handles which task. In routed mode, categorization always runs (locally)."""
    if mode == "routed":
        return {"categorize": Route("local", local_model), "reason": Route("cloud", cloud_model)}
    model = cloud_model if mode == "cloud" else local_model
    return {"categorize": Route(mode, model) if llm_categorize else None, "reason": Route(mode, model)}
