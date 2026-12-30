"""Typed Python client for the Ledgerhound local API.

    from ledgerhound.client import Ledgerhound

    with Ledgerhound() as lh:                       # talks to http://127.0.0.1:8000
        ds = lh.create_sample_dataset(seed=42)
        for f in lh.findings(ds.dataset_id, kind="price_increase"):
            print(f.merchant, f.details)

Response models are generated from docs/openapi.json (see models.py), so the SDK
and the API cannot silently disagree: a test regenerates them and fails on drift.
"""

from __future__ import annotations

from ._client import Ledgerhound
from .errors import (
    APITimeoutError,
    BadRequestError,
    ConflictError,
    HumanConfirmationRequired,
    InvalidRequestError,
    LedgerhoundError,
    ModelBackendError,
    NotFoundError,
    PermissionDeniedError,
    ServerNotRunningError,
)
from .models import AgentRunResponse, DatasetInfo, DraftView, FindingView, Health, PolicyView, ToolCallView

__all__ = [
    "Ledgerhound",
    "AgentRunResponse", "DatasetInfo", "DraftView", "FindingView", "Health", "PolicyView", "ToolCallView",
    "LedgerhoundError", "ServerNotRunningError", "APITimeoutError", "BadRequestError", "PermissionDeniedError",
    "NotFoundError", "ConflictError", "InvalidRequestError", "ModelBackendError", "HumanConfirmationRequired",
]
