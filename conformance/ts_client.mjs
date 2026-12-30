// Conformance scenario, TypeScript SDK. Prints a JSON transcript; python_client.py must print the identical one.
import { HumanConfirmationRequired, Ledgerhound, LedgerhoundError } from "../sdks/typescript/dist/index.js";

async function codeOf(fn) {
  try { await fn(); } catch (e) { if (e instanceof LedgerhoundError) return e.code; throw e; }
  return null;
}

const sortKeys = (v) => Array.isArray(v) ? v.map(sortKeys)
  : v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sortKeys(v[k])])) : v;

const lh = new Ledgerhound({ baseUrl: process.argv[2], clientName: "conformance" });
const t = { health: (await lh.health()).status };
const ds = await lh.createSampleDataset({ seed: 42 });
t.dataset = [ds.transaction_count, ds.first_date, ds.last_date, ds.finding_counts];
t.findings = (await lh.findings(ds.dataset_id)).map((f) => f.finding_id).sort();
t.price_increases = (await lh.findings(ds.dataset_id, "price_increase")).map((f) => [f.merchant, f.details.old_amount, f.details.new_amount]);
t.overview_count = (await lh.callTool(ds.dataset_id, "get_dataset_overview")).transaction_count;
const draft = await lh.callTool(ds.dataset_id, "draft_message", { finding_id: "dup-001", message_type: "dispute_charge" });
t.draft = [draft.draft_id, draft.status];
t.drafts_listed = (await lh.listDrafts(ds.dataset_id)).map((d) => [d.draft_id, d.status]);
try {
  await lh.decideDraft(ds.dataset_id, draft.draft_id, "approved_for_copy", { confirmedByHuman: false });
  t.gate = null;
} catch (e) {
  if (!(e instanceof HumanConfirmationRequired)) throw e;
  t.gate = e.code;
}
t.decided = (await lh.decideDraft(ds.dataset_id, draft.draft_id, "approved_for_copy", { confirmedByHuman: true })).status;
t.errors = {
  decide_twice: await codeOf(() => lh.decideDraft(ds.dataset_id, draft.draft_id, "rejected", { confirmedByHuman: true })),
  unknown_dataset: await codeOf(() => lh.getDataset("ds_missing")),
  unknown_tool: await codeOf(() => lh.callTool(ds.dataset_id, "wire_money")),
  bad_csv: await codeOf(() => lh.uploadCsv("not,a,ledger\n1,2,3\n")),
};
await lh.deleteDataset(ds.dataset_id);
t.after_delete = await codeOf(() => lh.getDataset(ds.dataset_id));
console.log(JSON.stringify(sortKeys(t), null, 1));
