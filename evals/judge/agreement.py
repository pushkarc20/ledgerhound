"""How well does a model judge agree with the human ratings?

Usage:
  uv run python evals/judge/agreement.py                  # calibration half only (dev)
  uv run python evals/judge/agreement.py --split test     # the held-out half: look once, after calibration
  uv run python evals/judge/agreement.py --split all --write   # final report -> evals/results/judge.md

Protocol: the 60 answers are split by id into two fixed halves. Prompt changes are made looking only at dev;
the test half measures the final prompt, so the reported agreement isn't fitted to the ratings it's scored on.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rubric import CRITERIA, LEVELS  # noqa: E402

ROOT = HERE.parents[1]


def split_of(answer_id: str) -> str:
    return "dev" if int(answer_id, 16) % 2 == 0 else "test"


def load_jsonl(path: Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["id"]] = r  # latest wins
    return rows


# ---------- statistics (small and dependency-free on purpose) ----------

def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def pearson(a: list[float], b: list[float]) -> float | None:
    n = len(a)
    if n < 3:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    if va == 0 or vb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def spearman(a: list[float], b: list[float]) -> float | None:
    return pearson(_ranks(a), _ranks(b))


def weighted_kappa(a: list[int], b: list[int], k: int = 5) -> float | None:
    """Quadratic weighted Cohen's kappa for 1..k ratings: 1 = perfect, 0 = chance, <0 = worse than chance."""
    n = len(a)
    if n == 0:
        return None
    obs = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x - 1][y - 1] += 1
    ha, hb = [sum(r) for r in obs], [sum(obs[i][j] for i in range(k)) for j in range(k)]
    w = [[(i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
    num = sum(w[i][j] * obs[i][j] for i in range(k) for j in range(k))
    den = sum(w[i][j] * ha[i] * hb[j] / n for i in range(k) for j in range(k))
    return None if den == 0 else 1 - num / den


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in set(a) | set(b))
    return None if pe == 1 else (po - pe) / (1 - pe)


# ---------- the report ----------

def _f(x: float | None, pct: bool = False, signed: bool = False) -> str:
    if x is None:
        return "n/a"
    if pct:
        return f"{x:.0%}"
    return f"{x:+.2f}" if signed else f"{x:.2f}"


def compare(corpus: dict[str, dict], human: dict[str, dict], judge: dict[str, dict], split: str) -> dict:
    ids = [i for i in corpus if i in human and i in judge and "error" not in judge[i]
           and (split == "all" or split_of(i) == split)]
    h = [human[i]["overall"] for i in ids]
    j = [judge[i]["overall"] for i in ids]
    n = len(ids)
    diffs = [y - x for x, y in zip(h, j)]
    by_model: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for i, x, y in zip(ids, h, j):
        by_model[corpus[i]["model"]].append((x, y))
    lengths = [len(corpus[i]["answer"]) for i in ids]
    return {
        "n": n,
        "invalid": sum(1 for i in judge if "error" in judge[i] and (split == "all" or split_of(i) == split)),
        "exact": sum(d == 0 for d in diffs) / n if n else None,
        "within1": sum(abs(d) <= 1 for d in diffs) / n if n else None,
        "mae": sum(abs(d) for d in diffs) / n if n else None,
        "bias": sum(diffs) / n if n else None,
        "kappa": weighted_kappa(h, j),
        "spearman": spearman(h, j),
        "criteria": {k: {"agree": sum(human[i][k] == judge[i][k] for i in ids) / n if n else None,
                         "kappa": cohen_kappa([human[i][k] for i in ids], [judge[i][k] for i in ids])} for k in CRITERIA},
        "by_model": {m: (sum(x for x, _ in v) / len(v), sum(y for _, y in v) / len(v), len(v)) for m, v in sorted(by_model.items())},
        "length_bias": pearson([float(x) for x in lengths], [float(d) for d in diffs]),
        "length_vs_human": spearman([float(x) for x in lengths], [float(x) for x in h]),
        "disagreements": sorted(((abs(d), i) for i, d in zip(ids, diffs) if abs(d) >= 2), reverse=True),
    }


def human_vs_auto(corpus: dict[str, dict], human: dict[str, dict]) -> tuple[float, float, int, int]:
    passed = [human[i]["overall"] for i in corpus if i in human and corpus[i]["auto_passed"]]
    failed = [human[i]["overall"] for i in corpus if i in human and not corpus[i]["auto_passed"]]
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")  # noqa: E731
    return mean(passed), mean(failed), len(passed), len(failed)


def render(corpus: dict[str, dict], human: dict[str, dict], judges: dict[str, dict[str, dict]], splits: list[str],
           show_disagreements: bool) -> str:
    out = ["## Answer-quality judge vs. human ratings", ""]
    p, f, np_, nf = human_vs_auto(corpus, human)
    out += [f"Human ratings: {len(human)} answers. Mean human overall score is {p:.2f} for answers that passed the automatic "
            f"checks ({np_}) and {f:.2f} for those that failed ({nf}).", ""]
    for split in splits:
        label = {"dev": "Calibration half (dev)", "test": "Held-out half (test)", "all": "All answers"}[split]
        out += [f"### {label}", "",
                "| Judge | n | Exact | Within 1 | Mean abs. error | Bias (judge - human) | Weighted kappa | Spearman | Length bias |",
                "|---|---|---|---|---|---|---|---|---|"]
        results = {name: compare(corpus, human, j, split) for name, j in judges.items()}
        for name, r in results.items():
            inv = f" ({r['invalid']} invalid)" if r["invalid"] else ""
            out.append(f"| {name} | {r['n']}{inv} | {_f(r['exact'], True)} | {_f(r['within1'], True)} | {_f(r['mae'])} | "
                       f"{_f(r['bias'], signed=True)} | {_f(r['kappa'])} | {_f(r['spearman'])} | {_f(r['length_bias'], signed=True)} |")
        out += ["", "Per criterion (agreement, kappa):", ""]
        out += ["| Judge | " + " | ".join(CRITERIA) + " |", "|---|" + "---|" * len(CRITERIA)]
        for name, r in results.items():
            out.append(f"| {name} | " + " | ".join(f"{_f(c['agree'], True)}, {_f(c['kappa'])}" for c in r["criteria"].values()) + " |")
        out += ["", "Mean overall score by answering model (human / judge):", ""]
        models = sorted({m for r in results.values() for m in r["by_model"]})
        out += ["| Judge | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
        for name, r in results.items():
            out.append(f"| {name} | " + " | ".join(
                f"{r['by_model'][m][0]:.2f} / {r['by_model'][m][1]:.2f}" if m in r["by_model"] else "n/a" for m in models) + " |")
        if show_disagreements:
            for name, r in results.items():
                if r["disagreements"]:
                    out += ["", f"Disagreements of 2+ points for {name}:", ""]
                    for d, i in r["disagreements"]:
                        c, hn = corpus[i], human[i].get("note", "")
                        out.append(f"- `{i}` ({c['task_id']}, {c['model']}): human {human[i]['overall']}"
                                   f"{' (' + hn + ')' if hn else ''}, judge {judges[name][i]['overall']}: {judges[name][i].get('reason', '')}")
        out.append("")
    out += ["Exact and within-1 are agreement on the 1-5 overall score. Weighted kappa corrects for chance (1 = perfect, "
            "0 = chance). Bias above 0 means the judge scores higher than the human. Length bias is the correlation between "
            "answer length and (judge - human): positive means the judge rewards longer answers more than the human does.", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Agreement between model judges and human ratings.")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    ap.add_argument("--write", action="store_true", help="write evals/results/judge.md")
    args = ap.parse_args(argv)
    corpus = {r["id"]: r for r in (json.loads(l) for l in (HERE / "corpus.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
    human = load_jsonl(HERE / "human_labels.jsonl")
    judges = {p.stem: load_jsonl(p) for p in sorted((HERE / "judge_labels").glob("*.jsonl"))}
    if not judges:
        raise SystemExit("No judge ratings yet. Run: uv run python evals/judge/judge.py --model claude-haiku-5-5")
    splits = ["dev", "test"] if args.split == "all" else [args.split]
    md = render(corpus, human, judges, splits, show_disagreements=args.split == "dev")
    print(md)
    if args.write:
        (ROOT / "evals" / "results" / "judge.md").write_text(md, encoding="utf-8")
        print("Wrote evals/results/judge.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
