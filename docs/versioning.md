# Versioning and compatibility

Ledgerhound ships one contract (the local API, described by [`openapi.json`](openapi.json)) and two SDKs built from it. This page is the promise callers can rely on, and the checks that keep it.

## One version for everything

The API spec, the Python package (which includes the Python SDK), and the TypeScript SDK always carry the **same version number**. `pyproject.toml` is the source of truth.

```bash
uv run python scripts/version.py check        # fails if any place disagrees
uv run python scripts/version.py bump 0.2.0   # writes it everywhere and regenerates the spec and SDK types
```

One number means a caller never has to work out which SDK version matches which API version.

## Semantic versioning

Versions are `MAJOR.MINOR.PATCH`.

| Change | While 0.x | From 1.0 |
|---|---|---|
| Breaks existing callers | bump MINOR (0.1 → 0.2) | bump MAJOR |
| Adds something, breaks nothing | bump MINOR or PATCH | bump MINOR |
| Fixes a bug, no contract change | bump PATCH | bump PATCH |

The URL prefix `/v1` changes only for a wholesale redesign. Ordinary breaking changes are handled by the version number and the changelog, not by a new URL.

## What counts as breaking

**Breaking** (needs the bump above and a `### Breaking` entry in [`CHANGELOG.md`](../CHANGELOG.md)):

- Removing an endpoint, or changing its success status code.
- Removing a response field, or making an always-present field sometimes absent or `null`.
- Adding a required request field or parameter.
- No longer accepting a request field, type, or enum value.
- Tightening a request limit (a lower maximum, a higher minimum, a shorter max length).
- Changing an error `code` or the HTTP status for an existing error. Error codes are part of the contract: both SDKs map them to typed errors.

**Not breaking** (callers must tolerate these):

- New endpoints, new optional request fields, new response fields.
- New values in a response enum. For example, a new finding `kind`. Code should handle "something I don't know yet" instead of failing.
- New error codes for new conditions.

## Deprecation

Before anything is removed:

1. It's marked `deprecated` in the spec (and so in both SDKs' generated types), and listed under `### Deprecated` in the changelog with its replacement.
2. It keeps working for at least one more MINOR release.
3. The removal ships as a breaking change, by the rules above.

## The checks

| Check | What it catches | Where |
|---|---|---|
| `scripts/api_compat.py --against-latest-tag` | Breaking changes in `docs/openapi.json` since the last release. Fails unless the version signals a breaking release **and** the changelog lists it under Breaking. | CI |
| Spec drift test | `docs/openapi.json` differs from what the code serves | `uv run pytest` |
| SDK drift tests | Generated SDK types differ from the spec | `uv run pytest` (Python), `npm test` (TypeScript) |
| Conformance | The two SDKs behave differently against a live server | `uv run python conformance/run.py` |
| `scripts/version.py check` | Version numbers disagree | `uv run pytest`, CI |

The compatibility checker reads the spec, so it can't see behavior. A field that keeps its name and type but changes meaning (say, cents instead of dollars) passes it. That's what the conformance scenario, the tests, and code review are for.
