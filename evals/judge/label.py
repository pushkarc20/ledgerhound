"""Blind labeling tool: rate each answer in the corpus yourself, so the model judge can be checked against you.

Usage:
  uv run python evals/judge/label.py               # then open http://127.0.0.1:8010
  uv run python evals/judge/label.py --port 8011

Answers come one at a time, in a fixed shuffled order, without the model name or the automatic pass/fail.
Ratings are appended to evals/judge/human_labels.jsonl (the latest rating of an answer wins), so you can stop
any time and pick up where you left off.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rubric import CRITERIA, LEVELS, OVERALL  # noqa: E402

HERE = Path(__file__).resolve().parent
MARKDOWN_JS = HERE.parents[1] / "src" / "ledgerhound" / "web" / "markdown.js"  # same renderer as the web app
CORPUS = HERE / "corpus.jsonl"
LABELS = HERE / "human_labels.jsonl"
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def load_corpus() -> list[dict]:
    return [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_labels(path: Path = LABELS) -> dict[str, dict]:
    labels: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                labels[row["id"]] = row
    return labels


def validate(body: dict, ids: set[str]) -> dict:
    if body.get("id") not in ids:
        raise ValueError("unknown answer id")
    for key in CRITERIA:
        if body.get(key) not in LEVELS:
            raise ValueError(f"{key} must be one of {LEVELS}")
    if body.get("overall") not in OVERALL:
        raise ValueError("overall must be 1 to 5")
    note = str(body.get("note", ""))[:500]
    return {"id": body["id"], **{k: body[k] for k in CRITERIA}, "overall": body["overall"], "note": note,
            "labeler": "human", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def public(row: dict) -> dict:
    """What the labeler may see: no model name, no automatic verdict."""
    return {k: row[k] for k in ("id", "category", "question", "reference", "answer")}


def make_handler(corpus: list[dict], labels_path: Path):
    ids = {r["id"] for r in corpus}
    order = [r["id"] for r in corpus]
    by_id = {r["id"]: r for r in corpus}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            for k, v in HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            if self.path == "/":
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if self.path == "/markdown.js":
                return self._send(200, MARKDOWN_JS.read_bytes(), "text/javascript")
            if self.path == "/label.js":
                return self._send(200, SCRIPT.encode(), "text/javascript")
            if self.path == "/label.css":
                return self._send(200, STYLE.encode(), "text/css")
            if self.path == "/api/state":
                labels = load_labels(labels_path)
                return self._json(200, {
                    "order": order, "labeled": {i: labels[i] for i in order if i in labels},
                    "criteria": {k: v for k, v in CRITERIA.items()}, "levels": LEVELS,
                    "overall": {str(k): v for k, v in OVERALL.items()},
                })
            if self.path.startswith("/api/item/"):
                item = by_id.get(self.path.rsplit("/", 1)[-1])
                return self._json(200, public(item)) if item else self._json(404, {"error": "unknown id"})
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/label" or self.headers.get("X-Labeler") != "1":
                return self._json(403, {"error": "forbidden"})
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 10_000)
                row = validate(json.loads(self.rfile.read(length)), ids)
            except (ValueError, json.JSONDecodeError) as e:
                return self._json(422, {"error": str(e)})
            with labels_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            self._json(200, {"ok": True})

    return Handler


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Label answers</title>
<link rel="stylesheet" href="/label.css"><script src="/markdown.js" defer></script><script src="/label.js" defer></script></head>
<body><main>
  <header><strong>Rate the answer</strong> <span id="progress"></span></header>
  <section id="item">
    <p class="meta"><span id="category"></span> · <span id="answer-id"></span></p>
    <h2 id="question"></h2>
    <p class="ref"><strong>A good answer:</strong> <span id="reference"></span></p>
    <div id="answer" class="answer"></div>
  </section>
  <section id="form">
    <div id="criteria"></div>
    <div class="overall"><div class="label">Overall (keys 1 to 5)</div><div id="overall"></div><p id="overall-help" class="help"></p></div>
    <input id="note" maxlength="500" placeholder="Optional note: what made you pick this score?">
    <div class="row"><button id="back">Back</button><button id="save" class="primary">Save and next (Enter)</button><span id="status"></span></div>
  </section>
  <section id="done" hidden><h2>All answers rated. Thank you.</h2><p>Ratings are in evals/judge/human_labels.jsonl. Stop the tool with Ctrl+C.</p></section>
</main></body></html>
"""

SCRIPT = r"""
"use strict";
const $ = (id) => document.getElementById(id);
let state, idx = 0, choice = {};

function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }

function renderAnswer(text) { $("answer").replaceChildren(...renderMarkdown(text)); }

function buttons(container, values, key, labelFor) {
  container.replaceChildren(...values.map((v) => {
    const b = el("button", choice[key] === v ? "opt on" : "opt", labelFor ? labelFor(v) : String(v));
    b.addEventListener("click", () => { choice[key] = v; draw(); });
    return b;
  }));
}

function draw() {
  for (const [key, [label, question]] of Object.entries(state.criteria)) {
    let row = document.querySelector(`[data-key="${key}"]`);
    if (!row) {
      row = el("div", "crit"); row.dataset.key = key;
      row.append(el("div", "label", label), el("div", "help", question), el("div", "opts"));
      $("criteria").append(row);
    }
    buttons(row.querySelector(".opts"), state.levels, key);
  }
  buttons($("overall"), [1, 2, 3, 4, 5], "overall");
  $("overall-help").textContent = choice.overall ? state.overall[String(choice.overall)] : "";
  const done = Object.keys(state.labeled).length;
  $("progress").textContent = `${Math.min(idx + 1, state.order.length)} of ${state.order.length} · ${done} rated`;
}

async function show(i) {
  idx = Math.max(0, i);
  if (idx >= state.order.length) { $("item").hidden = $("form").hidden = true; $("done").hidden = false; return; }
  $("item").hidden = $("form").hidden = false; $("done").hidden = true;
  const id = state.order[idx];
  const item = await (await fetch(`/api/item/${id}`)).json();
  $("category").textContent = item.category; $("answer-id").textContent = item.id;
  $("question").textContent = item.question; $("reference").textContent = item.reference;
  renderAnswer(item.answer);
  const prev = state.labeled[id];
  choice = prev ? { ...prev } : {};
  $("note").value = prev ? prev.note || "" : "";
  $("status").textContent = prev ? "Already rated: change anything and save again." : "";
  draw(); window.scrollTo(0, 0);
}

async function save() {
  const id = state.order[idx];
  const missing = [...Object.keys(state.criteria), "overall"].filter((k) => choice[k] == null);
  if (missing.length) { $("status").textContent = "Pick a value for every row first."; return; }
  const body = { id, overall: choice.overall, note: $("note").value };
  for (const k of Object.keys(state.criteria)) body[k] = choice[k];
  const r = await fetch("/api/label", { method: "POST", headers: { "Content-Type": "application/json", "X-Labeler": "1" }, body: JSON.stringify(body) });
  if (!r.ok) { $("status").textContent = "Couldn't save: " + (await r.json()).error; return; }
  state.labeled[id] = body;
  const next = state.order.findIndex((x, j) => j > idx && !state.labeled[x]);
  show(next === -1 ? state.order.findIndex((x) => !state.labeled[x]) === -1 ? state.order.length : state.order.findIndex((x) => !state.labeled[x]) : next);
}

document.addEventListener("keydown", (e) => {
  if (e.target === $("note")) { if (e.key === "Enter") save(); return; }
  if (/^[1-5]$/.test(e.key)) { choice.overall = Number(e.key); draw(); }
  if (e.key === "Enter") save();
});

document.addEventListener("DOMContentLoaded", async () => {
  state = await (await fetch("/api/state")).json();
  $("save").addEventListener("click", save);
  $("back").addEventListener("click", () => show(idx - 1));
  const first = state.order.findIndex((x) => !state.labeled[x]);
  show(first === -1 ? state.order.length : first);
});
"""

STYLE = """
:root { --bg:#f6f5f1; --card:#fff; --ink:#1f2328; --muted:#5f6670; --line:#e3e1da; --accent:#2d5bd7; }
@media (prefers-color-scheme: dark) { :root { --bg:#16181b; --card:#1f2226; --ink:#e8e6e1; --muted:#a2a8b0; --line:#33373d; --accent:#7d9cf2; } }
[hidden] { display:none !important; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
main { max-width:780px; margin:0 auto; padding:20px 16px 60px; display:grid; gap:14px; }
header { display:flex; justify-content:space-between; color:var(--muted); }
section { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px 18px; }
h2 { font-size:18px; margin:4px 0 10px; }
.meta, .help { color:var(--muted); font-size:13px; margin:0; }
.ref { background:var(--bg); border-radius:6px; padding:8px 10px; font-size:14px; }
.answer p { margin:8px 0; }
.md-heading { font-weight:600; }
.md-table { border-collapse:collapse; margin:8px 0; font-size:14px; }
.md-table th, .md-table td { border:1px solid var(--line); padding:4px 8px; text-align:left; }
.md-table th { background:var(--bg); }
code { font-family:ui-monospace, Menlo, monospace; font-size:0.92em; background:var(--bg); padding:1px 4px; border-radius:4px; }
.crit, .overall { padding:8px 0; border-bottom:1px solid var(--line); }
.label { font-weight:600; }
.opts, #overall { display:flex; gap:6px; margin-top:6px; }
button { font:inherit; cursor:pointer; border-radius:6px; padding:5px 14px; border:1px solid var(--line); background:var(--card); color:var(--ink); }
button.opt.on { background:var(--ink); color:var(--card); border-color:var(--ink); }
button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
input#note { width:100%; box-sizing:border-box; margin:12px 0 8px; font:inherit; padding:6px 8px; border:1px solid var(--line); border-radius:6px; background:var(--bg); color:var(--ink); }
.row { display:flex; gap:10px; align-items:center; }
#status { color:var(--muted); font-size:13px; }
"""


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Blind labeling tool for answer quality.")
    ap.add_argument("--port", type=int, default=8010)
    args = ap.parse_args(argv)
    corpus = load_corpus()
    done = len(set(load_labels()) & {r["id"] for r in corpus})
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(corpus, LABELS))
    print(f"Labeling {len(corpus)} answers ({done} already rated). Open http://127.0.0.1:{args.port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Your ratings are saved.")


if __name__ == "__main__":
    main()
