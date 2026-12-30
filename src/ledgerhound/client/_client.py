"""The Ledgerhound client. Hand-written ergonomics on top of generated models."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from . import models as m
from .errors import APITimeoutError, HumanConfirmationRequired, LedgerhoundError, ServerNotRunningError, error_for

try:
    __version__ = version("ledgerhound")
except PackageNotFoundError:
    __version__ = "0.0.0"

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
FindingKind = Literal["all", "recurring", "price_increase", "duplicate", "spike", "suspicious_text"]


class Ledgerhound:
    """Client for a Ledgerhound API running on this machine.

    Args:
        base_url: Where `uv run python -m ledgerhound.api serve` is listening. Must be this machine.
            Defaults to the LEDGERHOUND_URL environment variable, else http://127.0.0.1:8000.
        timeout: Seconds for ordinary calls.
        agent_timeout: Seconds for agent runs, which call a model (local models can take a while).
        client_name: Sent in the X-Ledgerhound-Client header, so server logs show who called.
        http_client: Inject an httpx.Client (for tests, e.g. FastAPI's TestClient). The SDK will not close it.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float = 30.0,
        agent_timeout: float = 180.0,
        client_name: str = "app",
        http_client: httpx.Client | None = None,
    ) -> None:
        base_url = base_url or os.environ.get("LEDGERHOUND_URL") or DEFAULT_BASE_URL
        if http_client is None:
            host = urlsplit(base_url).hostname or ""
            if host not in LOCAL_HOSTS:
                raise ValueError(f"Ledgerhound runs on this machine only; refusing base_url host {host!r}. "
                                 f"Use {DEFAULT_BASE_URL}.")
        self._http = http_client or httpx.Client(base_url=base_url, timeout=timeout)
        self._owns_http = http_client is None
        self._agent_timeout = agent_timeout
        self._headers = {"X-Ledgerhound-Client": f"ledgerhound-python/{__version__} ({client_name})"}

    # ---------- lifecycle ----------

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Ledgerhound:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------- meta ----------

    def health(self) -> m.Health:
        return m.Health.model_validate(self._request("GET", "/v1/health"))

    def tools(self) -> list[dict[str, Any]]:
        """Tool definitions, exactly as the model sees them."""
        return self._request("GET", "/v1/tools")

    # ---------- datasets ----------

    def create_sample_dataset(self, *, seed: int = 42, months: int = 6, holdout: bool = False) -> m.DatasetInfo:
        """Create a synthetic dataset in server memory. Same seed, same data."""
        body = m.SampleRequest(seed=seed, months=months, holdout=holdout).model_dump()
        return m.DatasetInfo.model_validate(self._request("POST", "/v1/datasets/sample", json=body))

    def upload_csv(self, csv: str | bytes | Path, *, filename: str = "transactions.csv") -> m.DatasetInfo:
        """Upload a synthetic CSV (alpha or beta format). Accepts a path, the text, or raw bytes."""
        if isinstance(csv, Path):
            filename, data = csv.name, csv.read_bytes()
        else:
            data = csv.encode("utf-8") if isinstance(csv, str) else csv
        files = {"file": (filename, data, "text/csv")}
        return m.DatasetInfo.model_validate(self._request("POST", "/v1/datasets/upload", files=files))

    def get_dataset(self, dataset_id: str) -> m.DatasetInfo:
        return m.DatasetInfo.model_validate(self._request("GET", f"/v1/datasets/{dataset_id}"))

    def delete_dataset(self, dataset_id: str) -> None:
        self._request("DELETE", f"/v1/datasets/{dataset_id}")

    # ---------- analysis ----------

    def findings(self, dataset_id: str, kind: FindingKind = "all") -> list[m.FindingView]:
        """Detector findings. All numbers in `details` were computed by code, not a model."""
        data = self._request("GET", f"/v1/datasets/{dataset_id}/findings", params={"kind": kind})
        return m.FindingsResponse.model_validate(data).findings

    def call_tool(self, dataset_id: str, tool_name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call any agent tool directly, with the same validation the agent gets. See tools() for names."""
        data = self._request("POST", f"/v1/datasets/{dataset_id}/tools/{tool_name}", json=args or {})
        return m.ToolResponse.model_validate(data).data

    # ---------- agent ----------

    def ask(
        self,
        dataset_id: str,
        question: str,
        *,
        mode: Literal["local", "cloud"] | None = None,
        model: str | None = None,
        max_steps: int = 8,
    ) -> m.AgentRunResponse:
        """Ask the agent. Check `result.policy.passed` before showing the answer to anyone."""
        body = m.AgentRunRequest(question=question, mode=mode, model=model, max_steps=max_steps).model_dump(exclude_none=True)
        data = self._request("POST", f"/v1/datasets/{dataset_id}/agent/runs", json=body, timeout=self._agent_timeout)
        return m.AgentRunResponse.model_validate(data)

    # ---------- approval gate ----------

    def list_drafts(self, dataset_id: str) -> list[m.DraftView]:
        return [m.DraftView.model_validate(d) for d in self._request("GET", f"/v1/datasets/{dataset_id}/drafts")]

    def get_draft(self, dataset_id: str, draft_id: str) -> m.DraftView:
        return m.DraftView.model_validate(self._request("GET", f"/v1/datasets/{dataset_id}/drafts/{draft_id}"))

    def decide_draft(
        self,
        dataset_id: str,
        draft_id: str,
        decision: Literal["approved_for_copy", "rejected"],
        *,
        confirmed_by_human: bool,
    ) -> m.DraftView:
        """Record a person's decision on a draft. Final, and never sends anything.

        `confirmed_by_human=True` is required: wire it to a real person's click, never to an AI agent's output.
        """
        if confirmed_by_human is not True:
            raise HumanConfirmationRequired(
                "Draft decisions must come from a person. Pass confirmed_by_human=True only from a human-facing UI.",
                code="human_confirmation_required")
        body = m.DecisionRequest(decision=decision).model_dump()
        return m.DraftView.model_validate(
            self._request("POST", f"/v1/datasets/{dataset_id}/drafts/{draft_id}/decision", json=body))

    # ---------- transport ----------

    def _request(self, method: str, path: str, *, timeout: float | None = None, **kwargs: Any) -> Any:
        if timeout is not None and self._owns_http:  # an injected client keeps its own timeouts
            kwargs["timeout"] = timeout
        try:
            r = self._http.request(method, path, headers=self._headers, **kwargs)
        except httpx.ConnectError:
            raise ServerNotRunningError(
                "Can't reach the Ledgerhound API. Start it with: uv run python -m ledgerhound.api serve",
                code="server_not_running") from None
        except httpx.TimeoutException:
            raise APITimeoutError("The Ledgerhound API did not answer in time. Agent runs on a local model can be "
                                  "slow; raise agent_timeout or use mode='cloud'.", code="timeout") from None
        if r.status_code >= 400:
            try:
                body = r.json()
            except ValueError:
                body = None
            raise error_for(r.status_code, body, url=str(r.request.url))
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            raise LedgerhoundError("The API returned a response that is not JSON.", code="unexpected_response",
                                   status=r.status_code) from None
