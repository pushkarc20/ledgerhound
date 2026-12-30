# Changelog

All notable changes to Ledgerhound: the local API, the Python package and SDK, and the TypeScript SDK, which share one version. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow the rules in [docs/versioning.md](docs/versioning.md).

Sections per release: `Breaking`, `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`.

## [Unreleased]

## [0.1.0] - unreleased

First release.

### Added

- Synthetic data generator with planted cases and an answer key, including a held-out variant with merchants the rules never saw.
- Detectors for recurring charges, price increases, duplicates, spending spikes, and suspicious (injection-like) descriptions, scored in CI.
- Tool registry with pydantic schemas, redaction, and a human approval gate for drafts. No tool can send, pay, or approve.
- Agent loop with Claude, local Ollama, and scripted backends; policy checks on every answer (numeric grounding, advice language, action claims, claimed drafts that were never created).
- Routed mode: merchant categorization on the local model, reasoning on Claude, with the routing derived from eval results.
- Optional LLM categorization for unknown merchants, sending only letters-only merchant fragments.
- Prompt caching for the fixed system prompt and tool definitions.
- Local REST API (`/v1`) with an OpenAPI spec, a local web app, and an MCP server over the same tools.
- Python SDK (`ledgerhound.client`) and TypeScript SDK (`ledgerhound-client`), both generated from the spec, with a cross-SDK conformance test.
- Versioning policy, this changelog, and an API compatibility check against the last release.
