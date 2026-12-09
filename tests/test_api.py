import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerhound.agent import ScriptedBackend
from ledgerhound.api import create_app
from ledgerhound.tools import definitions

ROOT = Path(__file__).resolve().parents[1]
H = {"X-Ledgerhound-Client": "tests"}
SCRIPT = [
    [["list_anomalies", {"kind": "duplicate"}]],
    [["draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"}]],
    "Drafted a dispute for dup-001; nothing has been sent. Analysis only, not financial advice.",
]


@pytest.fixture
def client():
    app = create_app(allowed_hosts=["testserver"], backend_factory=lambda mode, model: ScriptedBackend(SCRIPT), trace_dir=None)
    return TestClient(app)


def _sample(client):
    r = client.post("/v1/datasets/sample", json={"seed": 42}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def test_health(client):
    assert client.get("/v1/health").json()["status"] == "ok"


def test_tools_match_what_the_model_sees(client):
    assert client.get("/v1/tools").json() == definitions()


def test_sample_dataset_matches_the_committed_sample(client):
    info = _sample(client)
    assert info["transaction_count"] == 298 and info["synthetic"] is True
    assert info["finding_counts"]["duplicate"] == 3


def test_state_changing_requests_need_the_client_header(client):
    r = client.post("/v1/datasets/sample", json={"seed": 42})
    assert r.status_code == 403 and r.json()["error"]["code"] == "missing_client_header"


def test_unexpected_host_is_rejected():
    c = TestClient(create_app())  # default: only 127.0.0.1 / localhost
    assert c.get("/v1/health").status_code == 400


def test_findings_filter_and_error_envelope(client):
    ds = _sample(client)["dataset_id"]
    assert client.get(f"/v1/datasets/{ds}/findings", params={"kind": "price_increase"}).json()["count"] == 2
    bad = client.get(f"/v1/datasets/{ds}/findings", params={"kind": "wire_money"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_request"


def test_tool_endpoint_uses_the_same_tool_layer(client):
    ds = _sample(client)["dataset_id"]
    r = client.post(f"/v1/datasets/{ds}/tools/compare_months", json={"month_a": "2026-02", "month_b": "2026-03"}, headers=H)
    assert r.json()["data"]["total_change"] == "943.86"
    assert client.post(f"/v1/datasets/{ds}/tools/send_money", json={}, headers=H).status_code == 404
    bad = client.post(f"/v1/datasets/{ds}/tools/list_anomalies", json={"kind": "x"}, headers=H)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_arguments"


def test_upload_csv(client):
    data = (ROOT / "sample_data" / "beta_seed42.csv").read_bytes()
    r = client.post("/v1/datasets/upload", files={"file": ("beta.csv", data, "text/csv")}, headers=H)
    assert r.status_code == 201 and r.json()["transaction_count"] == 298 and r.json()["synthetic"] is False
    bad = client.post("/v1/datasets/upload", files={"file": ("x.csv", b"when,what\n1,2\n", "text/csv")}, headers=H)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_csv"


def test_agent_run_then_human_gate(client):
    ds = _sample(client)["dataset_id"]
    r = client.post(f"/v1/datasets/{ds}/agent/runs", json={"question": "Netflix charged me twice. Draft a dispute.", "mode": "local"}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["policy"]["passed"]
    draft = body["drafts_created"][0]
    assert draft["status"] == "pending_review"
    url = f"/v1/datasets/{ds}/drafts/{draft['draft_id']}/decision"
    assert client.post(url, json={"decision": "approved_for_copy"}).status_code == 403  # no header
    ok = client.post(url, json={"decision": "approved_for_copy"}, headers=H).json()
    assert ok["status"] == "approved_for_copy" and ok["decided_by"] == "human:api"
    assert client.post(url, json={"decision": "rejected"}, headers=H).status_code == 409  # final


def test_unknown_and_deleted_datasets(client):
    assert client.get("/v1/datasets/ds_nope").status_code == 404
    ds = _sample(client)["dataset_id"]
    assert client.delete(f"/v1/datasets/{ds}", headers=H).status_code == 204
    assert client.get(f"/v1/datasets/{ds}").json()["error"]["code"] == "unknown_dataset"


def test_cloud_mode_only_allows_priced_models():
    c = TestClient(create_app(allowed_hosts=["testserver"], trace_dir=None))
    ds = c.post("/v1/datasets/sample", json={"seed": 42}, headers=H).json()["dataset_id"]
    r = c.post(f"/v1/datasets/{ds}/agent/runs", json={"question": "hi", "mode": "cloud", "model": "claude-fable-5-2"}, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_model"


def test_committed_openapi_spec_is_current():
    committed = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert committed == create_app().openapi(), "Spec drifted. Run: uv run python -m ledgerhound.api openapi"
