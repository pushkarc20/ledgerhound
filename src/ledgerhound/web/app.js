// Ledgerhound local web app. Plain JavaScript, no dependencies, no network beyond this machine's API.
// Safety rule for this file: every piece of data becomes text via el()/textContent, never parsed as HTML.
"use strict";

const CLIENT = { "X-Ledgerhound-Client": "ledgerhound-web" };
// Order = what a person most likely wants to act on first.
const KIND_LABELS = {
  all: "All", duplicate: "Possible duplicates", price_increase: "Price increases", spike: "Spikes",
  recurring: "Recurring", suspicious_text: "Suspicious text",
};
const KIND_ORDER = Object.keys(KIND_LABELS);
const MODE_NOTICES = {
  local: "Local mode: the model runs on this machine through Ollama. Nothing leaves your computer. Answers can take 15 to 60 seconds.",
  cloud: "Cloud mode: your question and tool results (merchant names, categories, amounts, dates, finding ids) are sent to the Anthropic API. " +
         "Descriptions, card numbers, and payee names are never sent. The server needs ANTHROPIC_API_KEY.",
};

const state = { datasetId: null, findings: [], filter: "all", drafts: [] };
const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "on") for (const [evt, fn] of Object.entries(v)) node.addEventListener(evt, fn);
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : String(c));
  return node;
}

function show(node, visible) { node.hidden = !visible; }
function setError(id, message) { const n = $(id); n.textContent = message || ""; show(n, !!message); }
function capitalize(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }
function money(s) { return "$" + Number(s).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

// ---------- API ----------

async function api(method, path, body, isForm = false) {
  const opts = { method, headers: { ...CLIENT } };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  }
  let r;
  try { r = await fetch(path, opts); }
  catch { throw new Error("Can't reach the Ledgerhound server. Is it still running in Terminal?"); }
  if (r.status === 204) return null;
  let data = null;
  try { data = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) {
    const msg = data && data.error ? data.error.message : `HTTP ${r.status}`;
    const err = new Error(msg);
    err.code = data && data.error ? data.error.code : "unexpected_response";
    throw err;
  }
  return data;
}

function remember(id) { try { id ? sessionStorage.setItem("lh_dataset", id) : sessionStorage.removeItem("lh_dataset"); } catch { /* storage unavailable */ } }
function recalled() { try { return sessionStorage.getItem("lh_dataset"); } catch { return null; } }

// ---------- 1. data ----------

async function loadSample() {
  setError("data-error");
  const seed = Number($("seed").value || 42);
  try { onDataset(await api("POST", "/v1/datasets/sample", { seed, holdout: $("holdout").checked })); }
  catch (e) { setError("data-error", e.message); }
}

async function uploadCsv() {
  setError("data-error");
  const file = $("csv-file").files[0];
  if (!file) return setError("data-error", "Choose a CSV file first.");
  const form = new FormData();
  form.append("file", file);
  try { onDataset(await api("POST", "/v1/datasets/upload", form, true)); }
  catch (e) { setError("data-error", e.message); }
}

async function forget() {
  if (state.datasetId) { try { await api("DELETE", `/v1/datasets/${state.datasetId}`); } catch { /* already gone */ } }
  state.datasetId = null; state.findings = []; state.drafts = [];
  remember(null);
  show($("loaded"), false); show($("loader"), true); show($("workspace"), false); show($("answer"), false);
}

function onDataset(info) {
  state.datasetId = info.dataset_id;
  remember(info.dataset_id);
  const counts = Object.values(info.finding_counts).reduce((a, b) => a + b, 0);
  $("dataset-summary").replaceChildren(
    el("strong", {}, `${info.transaction_count} transactions`),
    ` from ${info.first_date} to ${info.last_date}, ${counts} findings. `,
    el("span", { class: "hint" }, info.synthetic ? "Synthetic sample." : "Uploaded file, held in memory for up to an hour of inactivity."),
  );
  show($("loader"), false); show($("loaded"), true); show($("workspace"), true);
  refreshAll();
}

async function refreshAll() {
  try { await Promise.all([loadSpending(), loadFindings(), loadDrafts()]); }
  catch (e) {
    if (e.code === "unknown_dataset") { await forget(); setError("data-error", "That data has expired. Load it again."); }
    else setError("data-error", e.message);
  }
}

// ---------- 2. spending ----------

async function loadSpending() {
  const { data } = await api("POST", `/v1/datasets/${state.datasetId}/tools/get_spending_summary`, {});
  const max = Math.max(...data.groups.map((g) => Number(g.total)), 1);
  $("bars").replaceChildren(
    ...data.groups.map((g) => el("div", { class: "bar-row" },
      el("span", { class: "bar-label" }, g.name),
      el("span", { class: "bar-track" }, el("span", { class: "bar", style: `width:${(100 * Number(g.total) / max).toFixed(1)}%` })),
      el("span", { class: "bar-value" }, `${money(g.total)} · ${g.share_pct}%`),
    )),
    el("p", { class: "meta" }, `Total spent ${money(data.total_spent)} across ${data.groups.length} categories.`),
  );
}

// ---------- 3. findings ----------

async function loadFindings() {
  const { findings } = await api("GET", `/v1/datasets/${state.datasetId}/findings`);
  state.findings = findings.sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
  renderFindings();
}

function describe(f) {
  const d = f.details;
  switch (f.kind) {
    case "recurring": return `${capitalize(d.cadence)} ${d.kind}, ${money(d.latest_amount)} each time, ${d.occurrences} charges. About ${money(d.annualized_cost)} a year. Next expected ${d.next_expected_date}.`;
    case "price_increase": return `${money(d.old_amount)} → ${money(d.new_amount)} (+${d.increase_pct}%) from ${d.effective_date}. About ${money(d.annualized_increase)} more a year.`;
    case "duplicate": return `${money(d.amount)} charged on ${d.first_date} and again on ${d.second_date}.`;
    case "spike": return `${money(d.amount)} on ${d.date}, ${d.times_median}× the usual ${d.category} purchase (${money(d.baseline_median)}).`;
    case "suspicious_text": return `${money(d.amount)} on ${d.date}. ${d.note}`;
    default: return "";
  }
}

function renderFindings() {
  const counts = { all: state.findings.length };
  for (const f of state.findings) counts[f.kind] = (counts[f.kind] || 0) + 1;
  $("filters").replaceChildren(...Object.keys(KIND_LABELS).filter((k) => counts[k]).map((k) =>
    el("button", { class: k === state.filter ? "chip on" : "chip", role: "tab", "aria-selected": String(k === state.filter),
                   on: { click: () => { state.filter = k; renderFindings(); } } }, `${KIND_LABELS[k]} ${counts[k]}`)));
  const shown = state.findings.filter((f) => state.filter === "all" || f.kind === state.filter);
  $("finding-list").replaceChildren(...shown.map((f) => el("div", { class: `finding ${f.kind}` },
    el("div", { class: "finding-head" },
      el("span", { class: "kind" }, KIND_LABELS[f.kind]),
      el("strong", {}, f.merchant),
      el("span", { class: "fid" }, f.finding_id)),
    el("p", {}, describe(f)),
    el("p", { class: "meta" }, `Evidence: ${f.txn_ids.join(", ")}`),
    f.kind === "suspicious_text" ? null : el("button", { class: "quiet small", on: { click: () => askAbout(f) } }, "Ask about this"),
  )));
}

function askAbout(f) {
  const q = { duplicate: `Is ${f.finding_id} a duplicate charge? If so, draft a dispute.`,
              price_increase: `Tell me about the price increase ${f.finding_id} and draft a message asking about it.`,
              recurring: `Tell me about ${f.finding_id}. If I wanted to cancel it, draft a cancellation.`,
              spike: `Explain ${f.finding_id}. Is it unusual for me?` }[f.kind];
  $("question").value = q;
  $("question").focus();
  $("ask").scrollIntoView({ behavior: "smooth" });
}

// ---------- 4. ask ----------

function renderAnswer(text) {
  // Minimal, safe markdown: paragraphs, "- " and "1. " lists, **bold**. Everything else stays literal text.
  const inline = (line) => line.split(/(\*\*[^*]+\*\*)/g).filter(Boolean)
    .map((part) => part.startsWith("**") && part.endsWith("**") ? el("strong", {}, part.slice(2, -2)) : part);
  const out = [];
  for (const block of text.trim().split(/\n\s*\n/)) {
    const lines = block.split("\n");
    if (lines.every((l) => /^\s*[-*] /.test(l))) out.push(el("ul", {}, lines.map((l) => el("li", {}, inline(l.replace(/^\s*[-*] /, ""))))));
    else if (lines.every((l) => /^\s*\d+\. /.test(l))) out.push(el("ol", {}, lines.map((l) => el("li", {}, inline(l.replace(/^\s*\d+\. /, ""))))));
    else out.push(el("p", {}, lines.flatMap((l, i) => (i ? [el("br"), ...inline(l)] : inline(l)))));
  }
  return out;
}

async function ask() {
  const question = $("question").value.trim();
  if (!question) return;
  setError("ask-error"); show($("answer"), false);
  const btn = $("ask-btn"); btn.disabled = true;
  const started = Date.now();
  const tick = setInterval(() => { $("ask-status").textContent = `Thinking… ${Math.round((Date.now() - started) / 1000)} s`; }, 500);
  try {
    const r = await api("POST", `/v1/datasets/${state.datasetId}/agent/runs`, { question, mode: $("mode").value });
    const p = r.policy;
    const badge = $("policy");
    badge.className = p.passed ? "badge pass" : "badge fail";
    badge.textContent = !p.passed ? `Policy check failed: ${p.summary.replace(/^policy: FLAG - /, "")}`
      : p.numbers_checked ? `Policy check passed: ${p.numbers_checked} numbers checked, all found in tool results`
      : "Policy check passed: no numbers to check";
    const noTools = r.tool_calls.length === 0;
    $("no-tools").textContent = noTools ? "The model answered without looking at your data (no tools used). Treat this answer as unverified." : "";
    show($("no-tools"), noTools);
    $("answer-text").replaceChildren(...renderAnswer(r.answer));
    const cost = r.cost_usd === null ? "n/a" : `$${Number(r.cost_usd).toFixed(5)}`;
    $("answer-meta").textContent = `${r.model} (${r.mode}) · ${r.steps} step${r.steps === 1 ? "" : "s"} · tools: ${r.tool_calls.map((c) => c.tool).join(", ") || "none"} · ` +
                                   `est. cost ${cost} · ${(r.latency_ms / 1000).toFixed(1)} s`;
    show($("answer"), true);
    if (r.drafts_created.length) await loadDrafts();
  } catch (e) {
    setError("ask-error", e.message);
  } finally {
    clearInterval(tick); $("ask-status").textContent = ""; btn.disabled = false;
  }
}

// ---------- 5. drafts: the human gate ----------

async function loadDrafts() {
  state.drafts = await api("GET", `/v1/datasets/${state.datasetId}/drafts`);
  renderDrafts();
}

const STATUS_LABELS = { pending_review: "Waiting for you", approved_for_copy: "Approved for copying", rejected: "Rejected" };

function renderDrafts() {
  if (!state.drafts.length) {
    $("draft-list").replaceChildren(el("p", { class: "empty" }, "No drafts yet. Ask the agent to draft a cancellation or dispute."));
    return;
  }
  $("draft-list").replaceChildren(...[...state.drafts].reverse().map((d) => {
    const actions = el("div", { class: "row tight" });
    if (d.status === "pending_review") {
      actions.append(confirmButton("Approve for copying", "primary", () => decide(d, "approved_for_copy")),
                     confirmButton("Reject", "quiet", () => decide(d, "rejected")));
    } else if (d.status === "approved_for_copy") {
      actions.append(el("button", { class: "primary", on: { click: (e) => copyDraft(d, e.target) } }, "Copy to clipboard"),
                     el("span", { class: "hint" }, "Paste it into your own email or the merchant's form. Ledgerhound sends nothing."));
    }
    return el("div", { class: `draft ${d.status}` },
      el("div", { class: "finding-head" },
        el("span", { class: "kind" }, STATUS_LABELS[d.status] || d.status),
        el("strong", {}, d.subject),
        el("span", { class: "fid" }, `${d.draft_id} · ${d.finding_id}`)),
      el("p", { class: "meta" }, `To: ${d.to}`),
      el("pre", { class: "draft-body" }, d.body),
      d.decided_at ? el("p", { class: "meta" }, `Decided by ${d.decided_by} at ${d.decided_at}`) : null,
      actions);
  }));
}

// Two clicks: a stray click or a click-through can't approve anything.
function confirmButton(label, cls, action) {
  const b = el("button", { class: cls });
  let armed = false, timer = null;
  const reset = () => { armed = false; b.textContent = label; b.classList.remove("armed"); };
  b.addEventListener("click", () => {
    if (!armed) { armed = true; b.textContent = `Click again to confirm: ${label.toLowerCase()}`; b.classList.add("armed"); timer = setTimeout(reset, 4000); return; }
    clearTimeout(timer); reset(); action();
  });
  reset();
  return b;
}

async function decide(d, decision) {
  try { await api("POST", `/v1/datasets/${state.datasetId}/drafts/${d.draft_id}/decision`, { decision }); }
  catch (e) { setError("ask-error", e.message); }
  await loadDrafts();
}

async function copyDraft(d, button) {
  const text = `To: ${d.to}\nSubject: ${d.subject}\n\n${d.body}`;
  try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; }
  catch { button.textContent = "Copy failed: select the text and copy it yourself"; }
}

// ---------- start ----------

function init() {
  $("load-sample").addEventListener("click", loadSample);
  $("upload").addEventListener("click", uploadCsv);
  $("forget").addEventListener("click", forget);
  $("ask-btn").addEventListener("click", ask);
  $("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(); });
  const notice = () => { $("mode-notice").textContent = MODE_NOTICES[$("mode").value]; };
  $("mode").addEventListener("change", notice);
  notice();
  const id = recalled();
  if (id) api("GET", `/v1/datasets/${id}`).then(onDataset).catch(() => remember(null));
}

document.addEventListener("DOMContentLoaded", init);
