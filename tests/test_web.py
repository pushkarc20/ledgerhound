"""The local web app: served safely, renders untrusted text safely, and records who approved."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerhound.agent import ScriptedBackend
from ledgerhound.api import create_app

WEB = Path(__file__).resolve().parents[1] / "src" / "ledgerhound" / "web"
H = {"X-Ledgerhound-Client": "test"}
SCRIPT = [[["draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"}]],
          "Drafted dup-001. Nothing was sent. Analysis only, not financial advice."]


@pytest.fixture
def client():
    return TestClient(create_app(allowed_hosts=["testserver"], backend_factory=lambda m, model: ScriptedBackend(SCRIPT), trace_dir=None))


def test_page_and_assets_are_served_with_strict_headers(client):
    for path in ("/", "/ui/app.js", "/ui/markdown.js", "/ui/style.css", "/ui/icon.svg"):
        r = client.get(path)
        assert r.status_code == 200, path
        csp = r.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and "unsafe" not in csp
        assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/").headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("path", ["/ui/index.html", "/ui/../api/app.py", "/ui/%2e%2e%2fapi%2fapp.py", "/ui/secrets.env"])
def test_only_allowlisted_assets_are_served(client, path):
    assert client.get(path).status_code == 404


def test_the_web_app_is_not_part_of_the_api_contract(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert all(p.startswith("/v1/") for p in paths)


@pytest.mark.parametrize("script", ["app.js", "markdown.js"])
def test_untrusted_text_is_never_parsed_as_html(script):
    js = (WEB / script).read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in js, sink


def test_no_inline_scripts_and_nothing_loaded_from_the_internet():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S)
    assert scripts and all(body.strip() == "" for body in scripts)  # src only; CSP would block inline anyway
    assert not re.search(r"\son[a-z]+\s*=", html)  # no inline event handlers (onclick=...)
    for name in ("index.html", "app.js", "markdown.js", "style.css"):
        assert not re.search(r"https?://", (WEB / name).read_text(encoding="utf-8")), name


def test_approval_from_the_web_app_is_recorded_as_such(client):
    ds = client.post("/v1/datasets/sample", headers=H).json()["dataset_id"]
    draft = client.post(f"/v1/datasets/{ds}/agent/runs", headers=H, json={"question": "dispute it", "mode": "local"}).json()["drafts_created"][0]
    web = {"X-Ledgerhound-Client": "ledgerhound-web"}
    d = client.post(f"/v1/datasets/{ds}/drafts/{draft['draft_id']}/decision", headers=web, json={"decision": "approved_for_copy"}).json()
    assert d["decided_by"] == "human:web"


def test_web_requests_still_need_the_client_header(client):
    assert client.post("/v1/datasets/sample").status_code == 403  # a cross-site form post can't add the header
