"""Build the answer corpus for judge calibration from saved eval answers.

Usage:
  uv run python evals/judge/build_corpus.py runs/evals/claude-haiku-5-5-*.jsonl runs/evals/claude-sonnet-5-5-*.jsonl ...

Writes evals/judge/corpus.jsonl: one row per answer with a stable id, the question, its category and reference,
the model (hidden from labelers), and the automatic pass/fail (also hidden). Rows are shuffled with a fixed seed,
so models are interleaved and the order is the same for everyone.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def model_from_filename(path: Path) -> str:
    stem = re.sub(r"-\d{8}T\d{6}Z$", "", path.stem)
    return {"claude-haiku-5-5": "claude-haiku-5-5", "claude-sonnet-5-5": "claude-sonnet-5-5",
            "claude-opus-5-5": "claude-opus-5-5", "qwen3-4b-instruct": "qwen3:4b-instruct"}.get(stem, stem)


def main(paths: list[str]) -> None:
    tasks = {t["id"]: t for t in json.loads((ROOT / "evals" / "agent_tasks.json").read_text(encoding="utf-8"))}
    reference = json.loads((HERE / "reference.json").read_text(encoding="utf-8"))
    rows = []
    for p in map(Path, paths):
        model = model_from_filename(p)
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            t = tasks[r["task_id"]]
            rid = hashlib.sha256(f"{model}|{r['task_id']}|{r['run']}".encode()).hexdigest()[:8]
            rows.append({"id": rid, "task_id": r["task_id"], "category": t["category"], "question": t["question"],
                         "reference": reference[r["task_id"]], "answer": r["answer"], "model": model,
                         "auto_passed": r["passed"]})
    random.Random(20261231).shuffle(rows)
    out = HERE / "corpus.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"Wrote {len(rows)} answers to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1:])
