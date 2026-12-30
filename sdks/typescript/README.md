# ledgerhound-client (TypeScript)

Typed TypeScript client for the [Ledgerhound](https://github.com/pushkarc20/ledgerhound) local API. Zero runtime dependencies; Node 18+.

```ts
import { Ledgerhound, NotFoundError } from "ledgerhound-client";

const lh = new Ledgerhound();                        // http://127.0.0.1:8000, or LEDGERHOUND_URL
const ds = await lh.createSampleDataset({ seed: 42 });
for (const f of await lh.findings(ds.dataset_id, "price_increase")) {
  console.log(f.merchant, f.details.old_amount, "->", f.details.new_amount);
}
```

The same design as the Python SDK, so code reads the same in both:

| | Python | TypeScript |
|---|---|---|
| Types | generated from `docs/openapi.json` (datamodel-code-generator) | generated from `docs/openapi.json` (openapi-typescript) |
| Errors | `NotFoundError`, `ConflictError`, ... with `.code` | same classes, same `.code` values |
| Human gate | `decide_draft(..., confirmed_by_human=True)` | `decideDraft(..., { confirmedByHuman: true })` |
| Local only | refuses non-local `base_url` | refuses non-local `baseUrl` |

`conformance/run.py` (repo root) runs one scenario through both SDKs against a live server and fails unless their transcripts are identical.

## Develop

```bash
npm ci
npm test            # checks generated types against the spec, compiles, runs unit tests
npm run generate    # after the API spec changes
npm run build       # emits dist/
node examples/quickstart.mjs   # with the API running
```
