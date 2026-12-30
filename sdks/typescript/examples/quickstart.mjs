// Ledgerhound TypeScript SDK quickstart. Start the API first: uv run python -m ledgerhound.api serve
// Then: cd sdks/typescript && npm ci && npm run build && node examples/quickstart.mjs
import { Ledgerhound } from "../dist/index.js";

const lh = new Ledgerhound({ clientName: "quickstart" });
const ds = await lh.createSampleDataset({ seed: 42 }); // synthetic data, in server memory only
console.log(`${ds.transaction_count} transactions, ${ds.first_date} to ${ds.last_date}`);
for (const f of await lh.findings(ds.dataset_id, "price_increase")) {
  const d = f.details; // every number here was computed by code, not a model
  console.log(`${f.merchant}: $${d.old_amount} -> $${d.new_amount} (+${d.increase_pct}%)`);
}
