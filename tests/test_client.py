"""The Python SDK, run against the real app in-process (no server, no network, scripted model)."""

import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ledgerhound.agent import ScriptedBackend
from ledgerhound.api import create_app
from ledgerhound.client import (
    ConflictError,
    HumanConfirmationRequired,
    InvalidRequestError,
    Ledgerhound,
    LedgerhoundError,
    NotFoundError,
    ServerNotRunningError,
)
from ledgerhound.client.errors import error_for
from ledgerhound.tools import definitions

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = [
    [["list_anomalies", {"kind": "duplicate"}]],
    [["draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"}]],
    "Drafted a dispute for dup-001; nothing has been sent. Analysis only, not financial advice.",
]


@pytest.fixture
def lh():
    app = create_app(allowed_hosts=["testserver"], backend_factory=lambda mode, model: ScriptedBackend(SCRIPT), trace_dir=None)
    with Ledgerhound(http_client=TestClient(app)) as client:
        yield client


def test_quickstart_flow_returns_typed_objects(lh):
    assert lh.health().status == "ok"
    ds = lh.create_sample_dataset(seed=42)  # header sent automatically: no 403
    assert ds.transaction_count == 298 and ds.synthetic
    increases = lh.findings(ds.dataset_id, kind="price_increase")
    assert len(increases) == 2 and all(f.kind == "price_increase" for f in increases)


def test_tools_and_direct_tool_calls(lh):
    assert lh.tools() == definitions()
    ds = lh.create_sample_dataset()
    overview = lh.call_tool(ds.dataset_id, "get_dataset_overview")
    assert overview["transaction_count"] == 298


def test_upload_accepts_text_bytes_and_paths(lh, tmp_path):
    csv_text = (ROOT / "sample_data" / "alpha_seed42.csv").read_text(encoding="utf-8")
    p = tmp_path / "t.csv"
    p.write_text(csv_text, encoding="utf-8")
    counts = {lh.upload_csv(x).transaction_count for x in (csv_text, csv_text.encode(), p)}
    assert counts == {298}


def test_agent_run_and_the_human_gate(lh):
    ds = lh.create_sample_dataset().dataset_id
    run = lh.ask(ds, "Any duplicate charges? Draft a dispute.", mode="local")
    assert run.policy.passed and [c.tool for c in run.tool_calls] == ["list_anomalies", "draft_message"]
    draft = run.drafts_created[0]
    assert draft.status == "pending_review"

    with pytest.raises(HumanConfirmationRequired):
        lh.decide_draft(ds, draft.draft_id, "approved_for_copy", confirmed_by_human=False)
    assert lh.get_draft(ds, draft.draft_id).status == "pending_review"  # nothing was sent to the server

    decided = lh.decide_draft(ds, draft.draft_id, "approved_for_copy", confirmed_by_human=True)
    assert decided.status == "approved_for_copy" and decided.decided_by == "human:api"
    with pytest.raises(ConflictError) as e:
        lh.decide_draft(ds, draft.draft_id, "rejected", confirmed_by_human=True)
    assert e.value.code == "already_decided"


def test_api_errors_become_typed_exceptions(lh):
    with pytest.raises(NotFoundError) as e:
        lh.findings("nope")
    assert e.value.code == "unknown_dataset" and e.value.status == 404
    ds = lh.create_sample_dataset().dataset_id
    with pytest.raises(NotFoundError):
        lh.call_tool(ds, "wire_money")
    with pytest.raises(InvalidRequestError):
        lh.findings(ds, kind="wire_money")
    with pytest.raises(InvalidRequestError):
        lh.upload_csv("not,a,ledger\n1,2,3\n")
    lh.delete_dataset(ds)
    with pytest.raises(NotFoundError):
        lh.get_dataset(ds)


def test_bad_arguments_are_caught_before_the_request(lh):
    with pytest.raises(ValueError):  # pydantic validation from the generated model
        lh.create_sample_dataset(months=99)


def test_refuses_non_local_servers():
    with pytest.raises(ValueError, match="this machine only"):
        Ledgerhound("https://ledgerhound.example.com")


def test_base_url_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("LEDGERHOUND_URL", "http://127.0.0.1:8001")
    with Ledgerhound() as lh:
        assert str(lh._http.base_url) == "http://127.0.0.1:8001"
    monkeypatch.setenv("LEDGERHOUND_URL", "https://ledgerhound.example.com")
    with pytest.raises(ValueError, match="this machine only"):
        Ledgerhound()  # the local-only rule applies to the env var too


def test_another_program_on_the_port_is_named_as_such():
    def not_ledgerhound(request):
        return httpx.Response(404, json={"detail": "Not Found"})
    http = httpx.Client(transport=httpx.MockTransport(not_ledgerhound), base_url="http://127.0.0.1:8000")
    with Ledgerhound(http_client=http) as lh, pytest.raises(LedgerhoundError, match="Another program may be using"):
        lh.create_sample_dataset()


def test_server_not_running_has_a_helpful_message():
    with Ledgerhound("http://127.0.0.1:9", timeout=2) as lh, pytest.raises(ServerNotRunningError, match="ledgerhound.api serve"):
        lh.health()


def test_unusual_error_bodies_still_map_cleanly():
    e = error_for(400, None)  # e.g. TrustedHostMiddleware's plain-text "Invalid host header"
    assert isinstance(e, LedgerhoundError) and e.code == "unexpected_response"
    assert "doesn't look like the Ledgerhound API" in e.message and "LEDGERHOUND_URL" in e.message
    assert type(error_for(418, {"error": {"code": "teapot", "message": "x"}})) is LedgerhoundError


def test_generated_models_match_the_committed_spec(tmp_path):
    """SDK drift test: regenerate models from docs/openapi.json and compare with the committed file."""
    out = tmp_path / "models.py"
    subprocess.run([sys.executable, "-m", "datamodel_code_generator", "--output", str(out)],
                   cwd=ROOT, check=True, capture_output=True)
    committed = (ROOT / "src" / "ledgerhound" / "client" / "models.py").read_text(encoding="utf-8")
    assert out.read_text(encoding="utf-8") == committed, "SDK models drifted. Run: uv run datamodel-codegen"


def test_sdk_does_not_need_the_server_stack():
    """Importing the client must not pull in the agent, model SDKs, or FastAPI."""
    code = ("import sys, ledgerhound.client; "
            "bad = [m for m in ('anthropic', 'ollama', 'fastapi', 'ledgerhound.agent') if m in sys.modules]; "
            "print(bad); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_httpx_is_a_declared_dependency():
    import tomllib
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    assert any(d.startswith("httpx") for d in deps)
    assert httpx.__version__
