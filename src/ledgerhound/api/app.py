"""Ledgerhound local REST API.

Runs on this machine only. Every endpoint goes through the same tool layer the
agent uses (one registry, one set of schemas, one redaction pass).
"""

from __future__ import annotations

import csv
import io
import logging
import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import Body, Depends, FastAPI, File, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from ..agent import AnthropicBackend, OllamaBackend, Tracer, is_local_host, run_agent
from ..agent.pricing import PRICES
from ..generate.generator import generate, render
from ..ingest import parse_csv_text
from ..tools import AnalysisContext, call_tool, definitions
from ..tools.core import TOOLS_BY_NAME
from ..tools.redact import redact_value
from .store import DatasetStore

logger = logging.getLogger("ledgerhound.api")
MAX_UPLOAD_BYTES = 2_000_000
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
WEB_ASSETS = {"app.js": "text/javascript", "markdown.js": "text/javascript", "style.css": "text/css", "icon.svg": "image/svg+xml"}
WEB_CLIENT = "ledgerhound-web"  # allowlist: nothing else is served
# Strict headers for the web app: only this server's own script and styles, no framing (clickjacking on the
# approve button), no inline scripts, no third-party requests, no referrer.
UI_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

try:
    API_VERSION = version("ledgerhound")
except PackageNotFoundError:
    API_VERSION = "0.0.0"

DESCRIPTION = """
Local-first API for analyzing **synthetic** bank-transaction CSVs: categorization,
recurring charges, price increases, duplicates, spikes, and an agent that explains
them and drafts messages for **human review**.

* Runs on your machine only (127.0.0.1). Not designed to be hosted.
* State-changing requests need an `X-Ledgerhound-Client` header (any value).
* Datasets live in memory and expire after an hour of inactivity. Nothing is written to disk.
* Ledgerhound never sends messages, moves money, or makes purchases. **Analysis only, not financial advice.**
"""


# ---------- errors ----------

class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


def require_client_header(x_ledgerhound_client: str | None = Header(default=None, description="Any value. Blocks cross-site requests from web pages.")) -> None:
    if not x_ledgerhound_client:
        raise ApiError(403, "missing_client_header",
                       "State-changing requests need an X-Ledgerhound-Client header (any value). "
                       "This stops other websites from silently calling your local API.")


# ---------- request / response models ----------

class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    local_only: bool = True


class SampleRequest(_Strict):
    seed: int = Field(42, ge=0, le=1_000_000, description="Same seed, same data.")
    months: int = Field(6, ge=4, le=24)
    holdout: bool = Field(False, description="Use merchants the categorization rules have never seen.")


class DatasetInfo(BaseModel):
    dataset_id: str
    synthetic: bool
    transaction_count: int
    first_date: str | None
    last_date: str | None
    months: list[str]
    finding_counts: dict[str, int]


class ToolResponse(BaseModel):
    ok: bool
    data: dict[str, Any]


class AgentRunRequest(_Strict):
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["local", "cloud"] | None = Field(None, description="Defaults to LEDGERHOUND_MODE, else cloud.")
    model: str | None = Field(None, max_length=100, description="Defaults: claude-haiku-5-5 (cloud), qwen3:4b-instruct (local).")
    max_steps: int = Field(8, ge=1, le=12)


class ToolCallView(BaseModel):
    step: int
    tool: str
    ok: bool
    error_code: str | None


class PolicyView(BaseModel):
    passed: bool
    summary: str
    numbers_checked: int
    ungrounded_numbers: list[str]
    advice_phrases: list[str]
    action_claims: list[str]
    false_draft_claims: list[str] = Field(default_factory=list, description="Says a draft was made, but this run created none.")
    has_disclaimer: bool


class DraftView(BaseModel):
    draft_id: str
    finding_id: str
    message_type: str
    status: str
    to: str
    subject: str
    body: str
    decided_by: str | None
    decided_at: str | None


class AgentRunResponse(BaseModel):
    mode: str
    model: str
    answer: str
    stop_reason: str
    steps: int
    tool_calls: list[ToolCallView]
    input_tokens: int
    output_tokens: int
    cost_usd: str | None
    latency_ms: int
    policy: PolicyView
    drafts_created: list[DraftView]


class FindingView(BaseModel):
    finding_id: str
    kind: Literal["recurring", "price_increase", "duplicate", "spike", "suspicious_text"]
    merchant: str
    txn_ids: list[str]
    details: dict[str, Any] = Field(description="Code-computed numbers and evidence. Keys depend on the kind.")


class FindingsResponse(BaseModel):
    count: int
    findings: list[FindingView]


class DecisionRequest(_Strict):
    decision: Literal["approved_for_copy", "rejected"]


# ---------- helpers ----------

def _to_csv(header: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue()


def _info(dataset_id: str, ctx: AnalysisContext, synthetic: bool) -> DatasetInfo:
    o = call_tool(ctx, "get_dataset_overview", {}).content
    return DatasetInfo(dataset_id=dataset_id, synthetic=synthetic, transaction_count=o["transaction_count"],
                       first_date=o["first_date"], last_date=o["last_date"], months=o["months"],
                       finding_counts=o["finding_counts"])


def _draft_view(d: Any) -> DraftView:
    return DraftView(**{k: getattr(d, k) for k in DraftView.model_fields})


def default_backend_factory(mode: str, model: str | None):
    if mode == "cloud":
        model = model or os.environ.get("LEDGERHOUND_CLOUD_MODEL", "claude-haiku-5-5")
        if model not in PRICES:  # cost guardrail: only models with a known price
            raise ApiError(400, "unsupported_model", f"Cloud models allowed: {', '.join(PRICES)}")
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ApiError(400, "missing_api_key", "Cloud mode needs ANTHROPIC_API_KEY in the server's environment, or use mode=local.")
        return AnthropicBackend(model)
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not is_local_host(host):
        raise ApiError(400, "remote_ollama_refused", "OLLAMA_HOST is not this machine; local mode refuses to send data elsewhere.")
    return OllamaBackend(model or os.environ.get("LEDGERHOUND_LOCAL_MODEL", "qwen3:4b-instruct"), host=host)


# ---------- app ----------

def create_app(
    allowed_hosts: tuple[str, ...] | list[str] = ("127.0.0.1", "localhost"),
    backend_factory: Callable[[str, str | None], Any] = default_backend_factory,
    store: DatasetStore | None = None,
    trace_dir: Path | None = Path("runs"),
) -> FastAPI:
    app = FastAPI(title="Ledgerhound local API", version=API_VERSION, description=DESCRIPTION,
                  responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}})
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))  # blocks DNS rebinding
    store = store or DatasetStore()
    client_header = [Depends(require_client_header)]

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message}})

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'][1:]) or e['loc'][0]}: {e['msg']}" for e in exc.errors())
        return JSONResponse(status_code=422, content={"error": {"code": "invalid_request", "message": problems}})

    def _entry(dataset_id: str):
        entry = store.get(dataset_id)
        if entry is None:
            raise ApiError(404, "unknown_dataset", "No dataset with that id. Datasets live in memory and expire after an hour of inactivity; create a new one.")
        return entry

    @app.get("/", include_in_schema=False)
    def web_app() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", media_type="text/html", headers=UI_HEADERS)

    @app.get("/ui/{name}", include_in_schema=False)
    def web_asset(name: str) -> FileResponse:
        if name not in WEB_ASSETS:
            raise ApiError(404, "not_found", "No such file.")
        return FileResponse(WEB_DIR / name, media_type=WEB_ASSETS[name], headers=UI_HEADERS)

    @app.get("/v1/health", response_model=Health, tags=["meta"])
    def health() -> Health:
        return Health(status="ok", version=API_VERSION)

    @app.get("/v1/tools", tags=["meta"], summary="Tool definitions, exactly as the model sees them")
    def tools() -> list[dict]:
        return definitions()

    @app.post("/v1/datasets/sample", response_model=DatasetInfo, status_code=201, dependencies=client_header, tags=["datasets"],
              summary="Create a synthetic dataset in memory (no file needed)")
    def create_sample(req: SampleRequest | None = None) -> DatasetInfo:
        req = req or SampleRequest()
        ds = generate(seed=req.seed, months=req.months, holdout=req.holdout)
        header, rows = render(ds, "alpha", req.seed)
        ctx = AnalysisContext(parse_csv_text(_to_csv(header, rows)))
        return _info(store.add(ctx, synthetic=True), ctx, True)

    @app.post("/v1/datasets/upload", response_model=DatasetInfo, status_code=201, dependencies=client_header, tags=["datasets"],
              summary="Upload a CSV (alpha or beta format). Parsed in memory, never written to disk.")
    async def upload(file: UploadFile = File(...)) -> DatasetInfo:
        raw = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ApiError(413, "file_too_large", f"Limit is {MAX_UPLOAD_BYTES // 1_000_000} MB.")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ApiError(422, "not_utf8", "The file must be UTF-8 text.") from None
        try:
            ctx = AnalysisContext(parse_csv_text(text))
        except ValueError as e:
            raise ApiError(422, "invalid_csv", str(e)) from None
        return _info(store.add(ctx, synthetic=False), ctx, False)

    @app.get("/v1/datasets/{dataset_id}", response_model=DatasetInfo, tags=["datasets"])
    def get_dataset(dataset_id: str) -> DatasetInfo:
        entry = _entry(dataset_id)
        return _info(dataset_id, entry.ctx, entry.synthetic)

    @app.delete("/v1/datasets/{dataset_id}", status_code=204, dependencies=client_header, tags=["datasets"])
    def delete_dataset(dataset_id: str) -> Response:
        if not store.delete(dataset_id):
            raise ApiError(404, "unknown_dataset", "No dataset with that id.")
        return Response(status_code=204)

    @app.get("/v1/datasets/{dataset_id}/findings", response_model=FindingsResponse, tags=["analysis"], summary="Detector findings, with evidence and code-computed numbers")
    def findings(dataset_id: str, kind: Literal["all", "recurring", "price_increase", "duplicate", "spike", "suspicious_text"] = "all") -> FindingsResponse:
        ctx = _entry(dataset_id).ctx
        items = [f.as_dict() for f in ctx.findings if kind in ("all", f.kind)]
        return FindingsResponse(**redact_value({"count": len(items), "findings": items}))

    @app.post("/v1/datasets/{dataset_id}/tools/{tool_name}", response_model=ToolResponse, dependencies=client_header, tags=["analysis"],
              summary="Call any tool by name, with the same validation the agent gets")
    def invoke_tool(dataset_id: str, tool_name: str, args: dict[str, Any] | None = Body(default=None)) -> ToolResponse:
        ctx = _entry(dataset_id).ctx
        if tool_name not in TOOLS_BY_NAME:
            raise ApiError(404, "unknown_tool", f"Available tools: {', '.join(TOOLS_BY_NAME)}")
        r = call_tool(ctx, tool_name, args or {})
        if not r.ok:
            code, _, message = r.error.partition(":")
            raise ApiError(422 if code == "invalid_arguments" else 400, code, message.strip())
        return ToolResponse(ok=True, data=r.content)

    @app.post("/v1/datasets/{dataset_id}/agent/runs", response_model=AgentRunResponse, dependencies=client_header, tags=["agent"],
              summary="Ask the agent a question. Drafts it creates wait for a human decision.")
    def agent_run(dataset_id: str, req: AgentRunRequest) -> AgentRunResponse:
        ctx = _entry(dataset_id).ctx
        mode = req.mode or os.environ.get("LEDGERHOUND_MODE", "cloud")
        backend = backend_factory(mode, req.model)
        before = {d.draft_id for d in ctx.drafts.all()}
        try:
            result = run_agent(ctx, req.question, backend, max_steps=req.max_steps, tracer=Tracer(trace_dir))
        except ApiError:
            raise
        except Exception:
            logger.exception("agent run failed")
            raise ApiError(502, "model_error", "The model backend failed. Check that Ollama is running (local) or that your API key is valid (cloud).") from None
        p = result.policy
        return AgentRunResponse(
            mode=mode, model=backend.model, answer=result.answer, stop_reason=result.stop_reason, steps=result.steps,
            tool_calls=[ToolCallView(**{k: c[k] for k in ("step", "tool", "ok", "error_code")}) for c in result.tool_calls],
            input_tokens=result.input_tokens, output_tokens=result.output_tokens,
            cost_usd=str(result.cost_usd) if result.cost_usd is not None else None, latency_ms=result.latency_ms,
            policy=PolicyView(passed=p.passed, summary=p.summary(), numbers_checked=p.numbers_checked,
                              ungrounded_numbers=p.ungrounded_numbers, advice_phrases=p.advice_phrases,
                              action_claims=p.action_claims, false_draft_claims=p.false_draft_claims, has_disclaimer=p.has_disclaimer),
            drafts_created=[_draft_view(d) for d in ctx.drafts.all() if d.draft_id not in before],
        )

    @app.get("/v1/datasets/{dataset_id}/drafts", response_model=list[DraftView], tags=["approval gate"])
    def list_drafts(dataset_id: str) -> list[DraftView]:
        return [_draft_view(d) for d in _entry(dataset_id).ctx.drafts.all()]

    @app.get("/v1/datasets/{dataset_id}/drafts/{draft_id}", response_model=DraftView, tags=["approval gate"])
    def get_draft(dataset_id: str, draft_id: str) -> DraftView:
        try:
            return _draft_view(_entry(dataset_id).ctx.drafts.get(draft_id))
        except ValueError:
            raise ApiError(404, "unknown_draft", "No draft with that id.") from None

    @app.post("/v1/datasets/{dataset_id}/drafts/{draft_id}/decision", response_model=DraftView, dependencies=client_header,
              tags=["approval gate"], summary="The human approval gate",
              description="Approve a draft for copying, or reject it. Call this only from a human-facing interface, never from an AI agent. "
                          "Approval means 'ready for the human to copy'; Ledgerhound never sends anything. Decisions are final.")
    def decide(dataset_id: str, draft_id: str, req: DecisionRequest,
               x_ledgerhound_client: str | None = Header(default=None, include_in_schema=False)) -> DraftView:
        drafts = _entry(dataset_id).ctx.drafts
        try:
            drafts.get(draft_id)
        except ValueError:
            raise ApiError(404, "unknown_draft", "No draft with that id.") from None
        try:
            # An audit label for where the click happened, not authentication: the API is local-only.
            via = "human:web" if x_ledgerhound_client == WEB_CLIENT else "human:api"
            return _draft_view(drafts.decide(draft_id, req.decision, decided_by=via))
        except ValueError as e:
            raise ApiError(409, "already_decided", str(e)) from None

    return app
