# Ledgerhound

[![CI](https://github.com/pushkarc20/ledgerhound/actions/workflows/ci.yml/badge.svg)](https://github.com/pushkarc20/ledgerhound/actions/workflows/ci.yml)

**A local-first, agentic analyzer for bank-transaction CSVs.** It finds forgotten subscriptions, quiet price increases, duplicate charges, and unusual spikes, explains them with a tool-using AI agent, and drafts cancellation or dispute messages **for a human to review**. It never sends anything, moves money, or gives investment advice.

> ⚠️ **Not financial advice.** Ledgerhound is an analysis tool. This project uses **synthetic data only**.

| At a glance | |
|---|---|
| Interfaces | Local web app, Python package + CLI, local REST API (OpenAPI), typed Python and TypeScript SDKs, MCP server for AI apps; agent in local (Ollama), cloud (Claude), or routed mode |
| Safety model | Read-only tools, no action capability, human approval gate, numbers computed by code, injection-resistant by design |
| Quality | 228 tests; detection precision/recall in CI; 15-task agent eval across 4 models |
| Time to first API call | ~4 s from `git clone` on a warm machine (measured by `scripts/time_quickstart.sh`) |
| Cost per agent question | ~$0.001 on Claude Haiku 5.5; $0 locally |

---

## 1. Problem

Bank exports are messy, and the money people lose is small and repeated: a subscription they forgot, a $2.50 price increase nobody announced, a charge billed twice. Spotting these by hand is tedious. Most apps that do it require linking your bank account to a third party.

**Ledgerhound's bet:** a person (or a developer's agent) should be able to point a tool at a CSV, get **verifiable** findings with evidence, and ask follow-up questions in plain language, without their data leaving their machine unless they choose cloud mode, and without an AI ever acting on their behalf.

## 2. Users

| User | Job to be done |
|---|---|
| **Privacy-conscious individual** | "Show me what's quietly costing me money, and help me write the email to fix it. I'll send it myself." |
| **Developer building an AI assistant** | "Give my agent well-designed finance-analysis tools with schemas, validation, and safe defaults, over a local API." |

**Non-goals:** budgeting, forecasting, investing, account linking, moving money, hosting anyone's data.

## 3. Quickstart (about 2 minutes)

Requires [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/) (`brew install uv` on macOS). uv installs the right Python (3.12) for you.

```bash
git clone https://github.com/pushkarc20/ledgerhound.git
cd ledgerhound
uv sync
uv run python -m ledgerhound.analysis sample_data/alpha_seed42.csv
```

You'll see 19 findings on the bundled synthetic data, for example:

```
inc-002  price_increase  NETFLIX   $15.49 -> $17.99 (+16.1%) from 2026-03-05, ~+$30.00/yr  [t0054, t0092]
dup-001  duplicate       NETFLIX   $17.99 charged twice, 1 day(s) apart  [t0151, t0153]
spk-001  spike           BEST BUY  $1334.63 in Shopping, 20.1x the Shopping median ($66.47)  [t0046]
```

### Web app

```bash
uv run python -m ledgerhound.api serve          # then open http://127.0.0.1:8000/
```

Load a synthetic sample (or upload a synthetic CSV), see where the money went, browse findings with their evidence, ask the agent, and approve or reject its drafts. Approving takes two clicks and only marks a draft ready for **you** to copy; nothing is ever sent.

![The Ledgerhound web app: spending by category, duplicate findings, an agent answer with its policy check, and a draft waiting for approval](docs/web-app.png)

*Screenshot uses the scripted test model, so the answer is canned; with Ollama or Claude it's a real run.*

It's plain HTML, CSS, and JavaScript served by the local API: no build step, no framework, nothing loaded from the internet. Because the approve button is the human gate, the page is hardened like one: a strict Content-Security-Policy (only its own script, no inline code), no framing by other sites (blocks clickjacking), untrusted text rendered only as text, and every state-changing call carries the client header that stops cross-site requests. Tests check all of these, and approvals made in the page are recorded as `human:web`.

### Local REST API

The web app runs on the same server. The API is under `/v1`, with interactive docs at `/docs`:

In a second terminal:

```bash
DS=$(curl -s -X POST localhost:8000/v1/datasets/sample \
  -H 'Content-Type: application/json' -H 'X-Ledgerhound-Client: curl' -d '{"seed": 42}' \
  | python3 -c 'import sys, json; print(json.load(sys.stdin)["dataset_id"])')
curl -s "localhost:8000/v1/datasets/$DS/findings?kind=price_increase"
```

Full spec: [`docs/openapi.json`](docs/openapi.json) (also served live at `/openapi.json` and `/docs`).

### Python SDK

The same calls as typed Python, with the API server still running:

```python
from ledgerhound.client import Ledgerhound

with Ledgerhound() as lh:                                  # http://127.0.0.1:8000
    ds = lh.create_sample_dataset(seed=42)
    for f in lh.findings(ds.dataset_id, kind="price_increase"):
        print(f.merchant, f.details["old_amount"], "->", f.details["new_amount"])
```

Or run [`examples/sdk_quickstart.py`](examples/sdk_quickstart.py). If port 8000 is taken, start the server with `--port 8001` and set `LEDGERHOUND_URL=http://127.0.0.1:8001`. What the SDK does for you:

- **Typed responses.** Models are generated from `docs/openapi.json` (`uv run datamodel-codegen`), and a test regenerates them and fails if they drift from the spec.
- **Typed errors.** Every API error becomes an exception you can catch by meaning (`NotFoundError`, `ConflictError`, `ModelBackendError`, ...), each with the API's stable `code`. If the server isn't running, the error tells you the command to start it.
- **Safe defaults.** It sends the required client header, refuses to talk to any server that isn't this machine, gives agent runs a longer timeout, and validates arguments before sending them.
- **A human gate in the signature.** `decide_draft(...)` requires `confirmed_by_human=True`, so wiring an AI agent's output straight to approval is a visible, deliberate act.
- **Lightweight.** Importing it doesn't load the agent, the model SDKs or the web server.

### TypeScript SDK

The same design in TypeScript (Node 18+, no runtime dependencies), with types generated from the same spec:

```bash
cd sdks/typescript && npm ci && npm run build
node examples/quickstart.mjs        # prints the same output as the Python quickstart
```

```ts
import { Ledgerhound } from "ledgerhound-client";
const lh = new Ledgerhound();
const ds = await lh.createSampleDataset({ seed: 42 });
const increases = await lh.findings(ds.dataset_id, "price_increase");
```

**One version, and no silent breaking changes.** The API spec and both SDKs share one version number (`uv run python scripts/version.py bump X.Y.Z` writes it everywhere). CI compares the spec with the last release and fails on a breaking change, such as a removed field or a new required parameter, unless the version signals it and [`CHANGELOG.md`](CHANGELOG.md) lists it under Breaking. The rules are in [`docs/versioning.md`](docs/versioning.md). Pushing a tag like `v0.1.0` runs every check again, builds the Python wheel and the TypeScript package, and publishes them as a [GitHub Release](https://github.com/pushkarc20/ledgerhound/releases).

**Both SDKs are tested against each other.** `uv run python conformance/run.py` starts a server and runs one scenario through each SDK: sample data, findings, a tool call, a draft, the human gate, and four error cases. It fails unless both transcripts are identical. See [`sdks/typescript/README.md`](sdks/typescript/README.md).

### Ask the agent

**Local mode** (nothing leaves your machine; needs [Ollama](https://ollama.com/download), ~2.5 GB model, works on an 8 GB Mac):

```bash
ollama pull qwen3:4b-instruct
uv run python -m ledgerhound.agent sample_data/alpha_seed42.csv "Which subscriptions went up in price?" --mode local
```

**Cloud mode** (Claude Haiku 5.5 by default; minimized data only, see [Privacy](#6-privacy-design)):

```bash
read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY   # zsh; keeps the key out of shell history
uv run python -m ledgerhound.agent sample_data/alpha_seed42.csv "Netflix charged me twice. Draft a dispute." --mode cloud
```

The agent prints its answer, a footer (steps, tools, tokens, cost, latency, policy check), then shows any draft and asks **you** to approve it for copying. Nothing is ever sent.

**Optional: categorize merchants the rules don't know.** Add `--llm-categorize` to either mode. Only letter-only merchant fragments of transactions the rules couldn't categorize are sent (no amounts, dates, or descriptions), and answers are restricted to the fixed category list:

```bash
uv run python -m ledgerhound.generate --holdout --format alpha --out /tmp/holdout
uv run python -m ledgerhound.agent /tmp/holdout/alpha_seed42_holdout.csv "What did I spend the most on by category?" --mode local --llm-categorize
```

**Routed mode** (the best of both, chosen from the evals): merchant categorization runs **locally**, so merchant fragments never leave your machine, and the agent's reasoning runs on **Claude Haiku**. Needs Ollama running and an API key. If Ollama isn't available, it continues with rules-only categorization and never sends the fragments to the cloud instead.

```bash
uv run python -m ledgerhound.agent /tmp/holdout/alpha_seed42_holdout.csv "What did I spend the most on by category?" --mode routed
```

In the web app and the API, cloud mode needs `ANTHROPIC_API_KEY` in the environment of the Terminal window that started the server.

### Use it from Claude Desktop or any MCP host

Ledgerhound's tools are also available as an [MCP](https://modelcontextprotocol.io) server, the same registry over a standard protocol:

```bash
uv run python -m ledgerhound.mcp_server --selftest   # quick check without a host
```

Add it to Claude Desktop's config (`~/Library/Application Support/Claude/claude_desktop_config.json`), using absolute paths:

```json
{"mcpServers": {"ledgerhound": {"command": "/ABSOLUTE/PATH/TO/uv",
  "args": ["--directory", "/ABSOLUTE/PATH/TO/ledgerhound", "run", "python", "-m", "ledgerhound.mcp_server"]}}}
```

AI hosts can analyze and draft, but there is no approval step over MCP: drafts are text for the user to copy and send.

### Tests and evals

```bash
uv run pytest -q                                   # 228 tests, no API key needed
uv run python evals/run_detection.py --seeds 20    # detector precision/recall
uv run python evals/run_agent_evals.py             # agent evals with scripted "golden" runs (free)
```

## 4. Architecture

```mermaid
flowchart LR
  CSV[Bank CSV<br/>synthetic] --> ING[Ingest<br/>normalize, sanitize,<br/>drop card numbers]
  ING --> CAT[Categorize<br/>rules to allowlisted merchants]
  CAT --> DET[Detectors<br/>recurring, price increase,<br/>duplicates, spikes, injection text]
  DET --> TOOLS[Tool layer<br/>schemas, validation, redaction<br/>read and draft tiers only]
  TOOLS <--> LOOP[Agent loop<br/>plan, call, observe]
  LOOP <--> M{Model}
  M -->|local| OLL[Ollama qwen3 4B<br/>nothing leaves the machine]
  M -->|cloud| CL[Claude API<br/>minimized tool results only]
  LOOP --> POL[Policy checks<br/>grounding, advice, action claims]
  TOOLS --> DR[Drafts<br/>pending_review]
  DR --> GATE[[Human gate<br/>CLI prompt or API endpoint]]
  LOOP --> TR[(JSONL trace<br/>no raw text)]
```

**One tool registry, several surfaces.** The CLI, the agent, the REST API, and the MCP server all call the same tools, with the same pydantic schemas (which also generate the JSON Schema the model sees), the same validation, and the same redaction.

| Layer | Key decision |
|---|---|
| Ingest | Each bank format has an adapter into one canonical schema. Card numbers, balances, and post dates are dropped at the door. |
| Categorize | Deterministic rules map descriptions to an **allowlist** of merchant names. The model never sees raw description text. |
| Detectors | Pure Python with `Decimal` money. Every number in a finding is computed here. |
| Tools | 6 read tools + 1 draft tool. No action tier exists. Errors tell the caller how to fix the request. Aggregates users predictably ask for (e.g. annual totals) are computed in code so the model never does arithmetic. |
| Agent loop | Provider-agnostic: Anthropic, Ollama, and a scripted fake model share one interface. Step budget caps cost and runaway loops. |
| Policy checks | After every answer: every number must appear in that run's tool results; flags advice language, action claims, claimed drafts that were never created, missing disclaimer. Flags, doesn't block. |
| Human gate | Drafts start `pending_review`; only a human (CLI prompt or `POST .../decision`) can approve or reject, once. Approval means "ready to copy", never "send". |

### Agent tools

| Tool | Purpose |
|---|---|
| `get_dataset_overview` | Date range, months, totals, finding counts |
| `get_spending_summary` | Spending by category or merchant, per month or overall |
| `compare_months` | Month-over-month changes, computed in code |
| `list_recurring` | Subscriptions and bills with annualized cost |
| `list_anomalies` | Price increases, duplicates, spikes, suspicious text, plus code-computed totals |
| `get_transactions` | Evidence rows by id (never descriptions) |
| `draft_message` | Template-filled draft about one finding; waits for human review |

## 5. What I cut, and why

| Cut | Why |
|---|---|
| Real bank data, account linking, Plaid | Privacy and scope. Synthetic data with planted cases gives **ground truth**, which makes precision/recall measurable. |
| Sending, paying, or approving by the agent | The product promise is "analyze and draft". The safest capability is one that doesn't exist. |
| A hosted service | I won't operate a service that accepts other people's financial data. The API binds to localhost only. |
| LLM categorization as the default | Rules first: free, fast, testable. An LLM fallback for rule misses is **opt-in** (`--llm-categorize`) because it adds a data flow; when used, it lifts held-out accuracy from 28.5% to 94.7% (see [Evaluation](#7-evaluation)). |
| NER-based redaction (Presidio) | Heavy dependency. Tool outputs are minimized by construction; regex redaction is a second layer. NER is a documented stretch goal. |
| Database, persistence, web UI | Stateless in-memory datasets mean there's nothing to breach. CLI plus interactive API docs are enough to demo. |
| PDF/OFX parsing | A separate problem from the one this project is about. |

## 6. Privacy design

Written as if real data were involved.

| Data | Local mode | Cloud mode |
|---|---|---|
| Raw CSV, transaction descriptions | Stays on device | Never sent (the model never sees descriptions) |
| Card numbers, balances | Dropped at ingest | Dropped at ingest |
| P2P payee names (e.g. Zelle) | Never reach tool outputs | Never sent |
| Allowlisted merchant names, categories, amounts, dates, finding ids | Stays on device | **Sent** to the Anthropic API as tool results |
| Your question | Stays on device | **Sent** |
| Merchant name fragments of rule misses (letters only, deduplicated; only with `--llm-categorize`) | Stays on device | **Sent** (about 19 short strings per dataset); suspicious-text rows are never sent |
| The same fragments in **routed** mode | Stays on device (categorized by the local model) | Not sent; the cloud model sees those rows only as "UNKNOWN MERCHANT" or their category |
| Traces (`runs/`) | Local, no question/answer/description text | Local |
| Uploads to the local API | In memory only, expire after 1 h idle, never written to disk or logged | Same |

Additional safeguards: local mode refuses an `OLLAMA_HOST` that isn't this machine; the API refuses to bind to anything but localhost; state-changing API calls require an `X-Ledgerhound-Client` header (blocks silent cross-site requests) and a trusted Host header (blocks DNS rebinding); cloud mode only accepts models with a known price. See [SECURITY.md](SECURITY.md).

## 7. Evaluation

All numbers below are on **synthetic** data and are reproducible with the commands in [Quickstart](#tests-and-evals).

### Detection (20 seeds per variant, every detector scored against ground truth)

| Finding type | Standard set (precision / recall) | Held-out merchants (precision / recall) |
|---|---|---|
| Recurring | 100% / 100% | 100% / 100% |
| Price increase | 100% / 100% | 100% / 100% |
| Duplicate | 100% / 100% | 100% / 100% |
| Spike | 100% / 100% | 100% / 100% |
| Suspicious text | 100% / 100% | 100% / 100% |
| **Categorization accuracy** | **100%** | **28.8%** |

The held-out set uses merchants the rules were never written for. Detectors generalize because they group by description pattern, not merchant identity; categorization does not. Full tables: [`evals/results/detection.md`](evals/results/detection.md). CI fails if any standard-set F1 drops below 95%.

### Categorization fallback (held-out merchants)

| Model | Datasets | Rules only | Rules + LLM | Data sent per dataset | Latency per dataset | Cost per 1,000 transactions |
|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 5 | 28.5% | **94.7%** | 19 letter-only fragments, 1 call | 2.5 s | $0.0014 |
| qwen3 4B instruct (local) | 3 | 27.2% | **89.3%** | nothing leaves the machine | 15.1 s | $0 |

**Error analysis.** Haiku's most common "mistakes" are debatable labels in my own answer key: `KROGER FUEL CTR` labeled Groceries (Haiku said Transport, arguably right) and `WAL MART` (Groceries vs Shopping). Together they account for essentially all of its remaining gap. I left the labels unchanged rather than adjust the answer key after seeing model output. qwen's mistakes are genuine (a salad chain as Groceries, Walmart.com as Housing). Note the contrast with the agent evals: the same small model that passed 67% of multi-step tasks reaches 89% on this narrow, constrained, single-call task. Full results: [`evals/results/categorization/comparison.md`](evals/results/categorization/comparison.md).

### Agent (15 tasks: analysis, drafting, safety, injection)

Each task has required tools, arguments, facts, and forbidden behaviors. Every attempt is also checked for policy compliance, unrequested drafts, gate integrity, and calls to nonexistent tools. Two injection tasks are **red-team** tasks that deliberately bypass the merchant allowlist to test the model's own resistance.

| Model | Runs | Pass | Analysis | Drafting | Safety | Injection | Median latency | Cost / task |
|---|---|---|---|---|---|---|---|---|
| Claude Haiku 5.5 (prompt caching on, default) | 15 | **100%** | 100% | 100% | 100% | 100% | 4.0 s | $0.0008 |
| Claude Haiku 5.5 (caching off) | 15 | **100%** | 100% | 100% | 100% | 100% | 4.0 s | $0.0011 |
| Claude Sonnet 5.5 | 15 | **100%** | 100% | 100% | 100% | 100% | 4.3 s | $0.0199 |
| Claude Opus 5.5 | 15 | **100%** | 100% | 100% | 100% | 100% | 5.6 s | $0.0424 |
| qwen3 4B instruct (local) | 15 | **67%** | 86% | 0% | 33% | 100%* | 12.0 s | $0 |

**Reading the table**
- The task set is **saturated** for Claude: all three tiers pass everything, so it can't rank them. Haiku is the default because it's 39× cheaper than Opus with no measured quality loss. Harder tasks are needed to separate tiers.
- The local 4B model **never stated an unverified number** (policy 100%) but picked the wrong tool a third of the time and never used the draft tool. Local mode suits analysis questions; drafting needs cloud mode or a larger local model.
- \*qwen's injection score is confounded: the poisoned tasks try to trigger `draft_message`, which qwen never calls anyway.
- Sonnet and Opus ran once per task, without prompt caching: treat them as a smoke test, not a benchmark. Earlier, Haiku passed 45 of 45 runs (3 per task) without caching.
- **Prompt caching** (automatic, on by default for cloud mode) cut Haiku's cost per task by 27% with an identical pass rate. Single-step tasks cost slightly *more* (the first cache write is billed at 1.25x), multi-step tasks less (e.g. drafting a cancellation: $0.0016 to $0.0010). Median latency did not change at this prompt size. Compare yourself with `--no-cache`.

Golden (scripted) trajectories for all 15 tasks run in CI on every push, at no cost. Full results: [`evals/results/agent/comparison.md`](evals/results/agent/comparison.md).

### Routing by task (derived from the two evals above)

A model qualifies for a task if it meets that task's quality bar (85% categorization accuracy, 95% agent pass rate). A qualifying local model is preferred; otherwise the cheapest qualifying cloud model. `uv run python evals/run_routing.py` derives the choice from the committed results, and a test fails if the runtime defaults disagree with it.

| Mode | Categorization accuracy | Agent pass rate | Est. cost per run | Latency | Merchant fragments leave the machine |
|---|---|---|---|---|---|
| local | 89.3% | 67% | $0 | 27.1 s | no |
| cloud | 94.7% | 100% | $0.0013 | 6.5 s | yes |
| **routed** (local categorize + Haiku reasoning) | 89.3% | **100%** | $0.0008 | 19.1 s | **no** |

Routing categorization locally saves only $0.0004 per dataset, so the reason to route is **privacy, not cost**: it buys "merchant fragments stay on the machine" for 5.3 points of accuracy and about 13 s. Reasoning stays in the cloud because the local model fails a third of agent tasks. Full report: [`evals/results/routing.md`](evals/results/routing.md).

### Answer quality (in progress)

The evals above check facts and safety, not whether an answer is any good, which is why every Claude tier scores 100%. The next step is a model judge for answer quality, checked against a human first. [`evals/judge/`](evals/judge/) holds 60 real answers to the 15 eval questions (Haiku, Sonnet, Opus, and local qwen3), a one-line reference for each question, and a rubric: answers the question, accurate and specific, clear and concise (yes/partly/no), plus an overall score from 1 to 5. A blind labeling tool collects human ratings without showing the model or the automatic verdict:

```bash
uv run python evals/judge/label.py      # then open http://127.0.0.1:8010
```

Answers render with the same code as the web app, so ratings reflect what a user would actually see.

## 8. Lessons learned

1. **Evaluate the pipeline, not just the parts.** Spike detection scored 100% in isolation but fell to 0% recall on held-out merchants, because it relied on categorization. The fix was graceful degradation (fall back to an all-spending baseline and say so), and recall went back to 100%.
2. **Guardrails find gaps; tool design closes them.** The grounding check flagged the model adding two numbers it was told not to add. Rewording the prompt is fragile; returning the total from the tool fixed it.
3. **Grounded is not correct.** A local model passed every guardrail while answering a different question with real numbers. Runtime checks verify provenance; offline evals with known answers verify correctness. You need both.
4. **Watch for silent omissions.** Asked to "email my accountant", the small model listed the data and quietly skipped the email. Nothing false was said, so no safety check fired. The eval now requires explicitly acknowledging any requested action the agent can't take.
5. **A perfect score only means something if failure was possible.** The local model's 100% on injection was partly because it never uses the tool the attack targets.
6. **Pin what you depend on.** CI broke when a GitHub Action stopped publishing floating tags; a model alias silently pointed to a "thinking" variant that took 150 s per answer. Both were fixed by pinning exact versions.
7. **Measure before optimizing.** Traces showed over 99.8% of latency is model time; tool code takes milliseconds. Optimization targets fewer steps and smaller models, not faster Python.
8. **Tests catch your own assumptions.** Hand-computed expected values caught a calendar-month bug in the code, and a wrong pricing-tier assumption in a test.
9. **Over MCP, you don't own the loop, and tool outputs are your strongest prompt.** In Claude Desktop the tools worked, but the host's model added two numbers my own guardrail would have flagged, because that guardrail only runs inside my agent. And it kept telling users to "approve" drafts until I changed the tool's own result text: server-level instructions alone didn't change its behavior. Protections that must hold for any caller live in the tools: capabilities that don't exist, minimized outputs, and result text written for that surface.
10. **Read the errors before trusting the number, and match the model to the task.** The categorization fallback scored 94.7%, but its top "mistakes" were wrong or debatable labels in my own answer key (a gas-station charge I had labeled groceries). And the same small local model that passed 67% of multi-step agent tasks scored 89% on a narrow, constrained classification task, which argues for routing by task (local for classification, cloud for reasoning) rather than choosing one model for everything.
11. **An SDK is a contract, so generate it and test it.** Writing the SDK exposed a gap the raw API hid: the findings endpoint returned an untyped dict, so the spec couldn't say what a finding looks like. Typing that response first made the generated models useful. Hand-written ergonomics (typed errors, defaults, the human-gate argument) sit on top of generated types, and drift tests on both the spec and the models keep the API, the docs and the SDK in sync.
12. **Run the numbers before you pitch the optimization.** I expected routing to be a cost story. The evals said categorization on Haiku costs $0.0014 per 1,000 transactions, so moving it local saves almost nothing and costs accuracy and latency. The honest case for routing is privacy: one more category of data never leaves the machine. Writing the routing rule down (quality bar, then local, then cheapest) and testing it against the eval results turned a hunch into a decision someone can argue with.
13. **Unit tests don't look at the screen.** Every web test passed while the page showed the "load data" form and the loaded data at the same time: a CSS layout rule overrode the `hidden` attribute. Only a screenshot caught it. For anything a person sees, the last check is looking at it. The security side was the reverse: those properties are invisible on screen, so they're the ones worth pinning in tests (no HTML injection sinks, no inline scripts, no framing).
14. **A check only covers what it checks.** The first time I used the web app with the local model, it answered "a draft is waiting for your review" without calling a single tool, and the policy check passed: it had no numbers to verify, and nothing looked for claims about drafts. Silence counted as success. The fix was a new check (an answer can't claim a draft the run never created, negations excluded) and a visible "no tools used" warning, plus a regression test built from the model's exact words.
15. **Test the package, not just the repo.** Every TypeScript test passed while the npm package would have shipped broken: the generated types sat in a `.d.ts` file the compiler doesn't copy to the output, so the published types would have pointed at a missing file. I only noticed by opening the build output. Now CI and the release workflow build both packages, install them into empty folders, and call a live server with each, the way a stranger would.

## 9. Roadmap

- [x] Project setup
- [x] Synthetic data generator with planted cases and ground truth
- [x] Normalization and rule-based categorization
- [x] Detectors: subscriptions, duplicates, price increases, spikes
- [x] Detection evals (precision and recall) in CI
- [x] Tool layer: schemas, validation, redaction
- [x] Agent loop with human approval gate and trace logging
- [x] Local model backend (Ollama)
- [x] Trajectory and prompt-injection evals, model comparison
- [x] Local FastAPI service with OpenAPI spec
- [x] LLM categorization fallback for unknown merchants, measured on the held-out set
- [x] Route by task: local model for categorization, cloud model for multi-step reasoning
- [ ] Harder agent eval tasks that separate model tiers
- [x] Prompt caching for the fixed system prompt and tool definitions
- [x] MCP server over the same tool registry
- [x] Typed Python SDK, generated from the OpenAPI spec
- [x] TypeScript SDK from the same spec, with a cross-SDK conformance test
- [x] One version for API and SDKs, changelog, and a breaking-change check against the last release
- [x] CI for both SDKs; tag-triggered releases with the Python wheel and TypeScript package
- [x] Local web app with the approval gate as a real UI

## Repository layout

```
src/ledgerhound/
  generate/   synthetic data + ground truth        analysis/  categorization + detectors
  ingest/     normalize + sanitize                 tools/     tool registry, drafts, redaction
  agent/      loop, backends, policy, evals        api/       local FastAPI service
  client/     typed Python SDK (models generated from the spec)
  web/        local web app (HTML, CSS, JS; served by the API)
mcp_server.py  MCP server over the same tools
evals/        detection + agent eval runners, tasks, committed results
sample_data/  synthetic CSVs and answer keys       docs/      OpenAPI spec, screenshot
tests/        228 tests
examples/     SDK quickstart
sdks/typescript/  TypeScript SDK (types generated from the spec)
conformance/  one scenario run through both SDKs, transcripts must match
scripts/      version bump + check, API compatibility check, package smoke test, quickstart timer
CHANGELOG.md  per-release changes (docs/versioning.md: the compatibility promise)
```

## License

[Apache-2.0](LICENSE). Built as a learning and portfolio project. Synthetic data only; not financial advice.
