// Unit tests with an injected fetch: no server needed. The live test (conformance) runs both SDKs against a real server.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  ConflictError,
  HumanConfirmationRequired,
  InvalidRequestError,
  Ledgerhound,
  LedgerhoundError,
  ModelBackendError,
  NotFoundError,
  ServerNotRunningError,
  VERSION,
} from "../src/index.js";

type Call = { url: string; init: RequestInit };

function fakeFetch(handler: (url: string, init: RequestInit) => Response) {
  const calls: Call[] = [];
  const f = (async (input: string | URL | Request, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ url, init });
    return handler(url, init);
  }) as typeof fetch;
  return { f, calls };
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const apiError = (status: number, code: string) => json(status, { error: { code, message: `${code} happened` } });

test("sends the client header and parses typed responses", async () => {
  const { f, calls } = fakeFetch(() => json(201, { dataset_id: "ds_1", transaction_count: 298, synthetic: true }));
  const lh = new Ledgerhound({ fetch: f, clientName: "unit" });
  const ds = await lh.createSampleDataset({ seed: 7 });
  assert.equal(ds.dataset_id, "ds_1");
  const { url, init } = calls[0];
  assert.equal(url, "http://127.0.0.1:8000/v1/datasets/sample");
  assert.equal((init.headers as Record<string, string>)["X-Ledgerhound-Client"], `ledgerhound-ts/${VERSION} (unit)`);
  assert.deepEqual(JSON.parse(String(init.body)), { seed: 7, months: 6, holdout: false });
});

test("findings unwraps the list and encodes the kind", async () => {
  const { f, calls } = fakeFetch(() => json(200, { count: 1, findings: [{ finding_id: "inc-001", kind: "price_increase" }] }));
  const found = await new Ledgerhound({ fetch: f }).findings("ds_1", "price_increase");
  assert.equal(found[0].finding_id, "inc-001");
  assert.match(calls[0].url, /\/v1\/datasets\/ds_1\/findings\?kind=price_increase$/);
});

test("API errors become typed errors with the stable code", async () => {
  const cases: [number, string, typeof LedgerhoundError][] = [
    [404, "unknown_dataset", NotFoundError], [409, "already_decided", ConflictError],
    [422, "invalid_request", InvalidRequestError], [502, "model_error", ModelBackendError],
  ];
  for (const [status, code, Cls] of cases) {
    const { f } = fakeFetch(() => apiError(status, code));
    await assert.rejects(new Ledgerhound({ fetch: f }).getDataset("x"), (e: LedgerhoundError) => {
      assert.ok(e instanceof Cls, `${status} -> ${Cls.name}`);
      assert.equal(e.code, code);
      assert.equal(e.status, status);
      return true;
    });
  }
});

test("another program on the port is named as such", async () => {
  const { f } = fakeFetch(() => json(404, { detail: "Not Found" }));
  await assert.rejects(new Ledgerhound({ fetch: f }).health(), /Another program may be using that port/);
});

test("a refused connection says how to start the server", async () => {
  const f = (async () => { throw new TypeError("fetch failed"); }) as typeof fetch;
  await assert.rejects(new Ledgerhound({ fetch: f }).health(),
    (e: Error) => e instanceof ServerNotRunningError && /ledgerhound\.api serve/.test(e.message));
});

test("draft decisions need confirmedByHuman: true, checked before any request", async () => {
  const { f, calls } = fakeFetch(() => json(200, { status: "approved_for_copy" }));
  const lh = new Ledgerhound({ fetch: f });
  await assert.rejects(lh.decideDraft("ds", "drf-001", "approved_for_copy", { confirmedByHuman: false }), HumanConfirmationRequired);
  // A caller that skips the options object entirely (e.g. plain JavaScript) is refused too.
  await assert.rejects((lh.decideDraft as Function)("ds", "drf-001", "approved_for_copy"), HumanConfirmationRequired);
  assert.equal(calls.length, 0);
  await lh.decideDraft("ds", "drf-001", "approved_for_copy", { confirmedByHuman: true });
  assert.equal(calls.length, 1);
});

test("refuses servers that aren't this machine, including via LEDGERHOUND_URL", () => {
  assert.throws(() => new Ledgerhound({ baseUrl: "https://ledgerhound.example.com" }), /this machine only/);
  process.env.LEDGERHOUND_URL = "http://evil.example:8000";
  try {
    assert.throws(() => new Ledgerhound(), /this machine only/);
    process.env.LEDGERHOUND_URL = "http://127.0.0.1:8001";
    const { f, calls } = fakeFetch(() => json(200, { status: "ok" }));
    return new Ledgerhound({ fetch: f }).health().then(() => assert.match(calls[0].url, /^http:\/\/127\.0\.0\.1:8001\//));
  } finally {
    delete process.env.LEDGERHOUND_URL;
  }
});

test("upload sends multipart form data", async () => {
  const { f, calls } = fakeFetch(() => json(201, { dataset_id: "ds_2" }));
  await new Ledgerhound({ fetch: f }).uploadCsv("date,description,amount\n", "t.csv");
  assert.ok(calls[0].init.body instanceof FormData);
  assert.equal(((calls[0].init.body as FormData).get("file") as File).name, "t.csv");
});

test("SDK version matches package.json", () => {
  const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8"));
  assert.equal(VERSION, pkg.version);
});
