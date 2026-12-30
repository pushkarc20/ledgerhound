/** Typed errors. Every API error becomes one of these, so callers catch by meaning, not by status code. */

export class LedgerhoundError extends Error {
  /** Stable machine-readable value from the API's error envelope. */
  readonly code: string;
  readonly status: number | undefined;

  constructor(message: string, options: { code?: string; status?: number } = {}) {
    super(message);
    this.name = new.target.name;
    this.code = options.code ?? "error";
    this.status = options.status;
  }
}

/** Nothing is listening at the base URL. */
export class ServerNotRunningError extends LedgerhoundError {}
/** The server did not answer in time (agent runs on a local model can be slow). */
export class APITimeoutError extends LedgerhoundError {}
/** 400: e.g. missing_api_key, unsupported_model, remote_ollama_refused. */
export class BadRequestError extends LedgerhoundError {}
/** 403: e.g. missing_client_header. The SDK sends that header for you. */
export class PermissionDeniedError extends LedgerhoundError {}
/** 404: unknown_dataset, unknown_draft, unknown_tool. Datasets expire after an hour of inactivity. */
export class NotFoundError extends LedgerhoundError {}
/** 409: already_decided. Draft decisions are final. */
export class ConflictError extends LedgerhoundError {}
/** 413 / 422: invalid_request, invalid_arguments, invalid_csv, not_utf8, file_too_large. */
export class InvalidRequestError extends LedgerhoundError {}
/** 502: model_error. Ollama is not running (local) or the API key is wrong (cloud). */
export class ModelBackendError extends LedgerhoundError {}
/** Thrown by the SDK itself, before any request, when a draft decision lacks confirmedByHuman: true. */
export class HumanConfirmationRequired extends LedgerhoundError {}

const BY_STATUS: Record<number, typeof LedgerhoundError> = {
  400: BadRequestError, 403: PermissionDeniedError, 404: NotFoundError, 409: ConflictError,
  413: InvalidRequestError, 422: InvalidRequestError, 502: ModelBackendError,
};

/** Map an HTTP error response to a typed error. Tolerates bodies that are not the usual envelope. */
export function errorFor(status: number, body: unknown, url = ""): LedgerhoundError {
  const Cls = BY_STATUS[status] ?? LedgerhoundError;
  const err = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error;
  if (err && typeof err === "object") {
    return new Cls(String(err.message ?? `HTTP ${status} from the Ledgerhound API.`), { code: String(err.code ?? "error"), status });
  }
  // Not Ledgerhound's error envelope: most often another program on the same port.
  return new Cls(
    `HTTP ${status} from ${url || "the server"}, which doesn't look like the Ledgerhound API. Another program may be using that port. ` +
      "Start Ledgerhound on a free one (uv run python -m ledgerhound.api serve --port 8001) and set LEDGERHOUND_URL=http://127.0.0.1:8001.",
    { code: "unexpected_response", status },
  );
}
