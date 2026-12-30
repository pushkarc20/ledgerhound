"""Typed errors. Every API error becomes one of these, so callers catch by meaning, not by status code."""

from __future__ import annotations


class LedgerhoundError(Exception):
    """Base class. `code` is the stable machine-readable value from the API's error envelope."""

    def __init__(self, message: str, *, code: str = "error", status: int | None = None) -> None:
        super().__init__(message)
        self.message, self.code, self.status = message, code, status

    def __str__(self) -> str:
        where = f"HTTP {self.status}, " if self.status else ""
        return f"{self.message} ({where}code={self.code})"


class ServerNotRunningError(LedgerhoundError):
    """Nothing is listening at the base URL."""


class APITimeoutError(LedgerhoundError):
    """The server did not answer in time (agent runs on a local model can be slow)."""


class BadRequestError(LedgerhoundError):
    """400: e.g. missing_api_key, unsupported_model, remote_ollama_refused."""


class PermissionDeniedError(LedgerhoundError):
    """403: e.g. missing_client_header. The SDK sends that header for you, so this means a misconfigured proxy."""


class NotFoundError(LedgerhoundError):
    """404: unknown_dataset, unknown_draft, unknown_tool. Datasets expire after an hour of inactivity."""


class ConflictError(LedgerhoundError):
    """409: already_decided. Draft decisions are final."""


class InvalidRequestError(LedgerhoundError):
    """413 / 422: invalid_request, invalid_arguments, invalid_csv, not_utf8, file_too_large."""


class ModelBackendError(LedgerhoundError):
    """502: model_error. Ollama is not running (local) or the API key is wrong (cloud)."""


class HumanConfirmationRequired(LedgerhoundError):
    """Raised by the SDK itself, before any request, when a draft decision lacks confirmed_by_human=True."""


_BY_STATUS: dict[int, type[LedgerhoundError]] = {
    400: BadRequestError, 403: PermissionDeniedError, 404: NotFoundError,
    409: ConflictError, 413: InvalidRequestError, 422: InvalidRequestError, 502: ModelBackendError,
}


def error_for(status: int, body: object, url: str = "") -> LedgerhoundError:
    """Map an HTTP error response to a typed exception. Tolerates bodies that are not the usual envelope."""
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = str(body["error"].get("code", "error"))
        message = str(body["error"].get("message", f"HTTP {status} from the Ledgerhound API."))
    else:  # not Ledgerhound's error envelope: most often another program on the same port
        code = "unexpected_response"
        message = (f"HTTP {status} from {url or 'the server'}, which doesn't look like the Ledgerhound API. "
                   "Another program may be using that port. Start Ledgerhound on a free one "
                   "(uv run python -m ledgerhound.api serve --port 8001) and set LEDGERHOUND_URL=http://127.0.0.1:8001.")
    return _BY_STATUS.get(status, LedgerhoundError)(message, code=code, status=status)
