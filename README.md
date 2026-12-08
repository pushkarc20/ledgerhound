# Ledgerhound
[![CI](https://github.com/pushkarc20/ledgerhound/actions/workflows/ci.yml/badge.svg)](https://github.com/pushkarc20/ledgerhound/actions/workflows/ci.yml)
> 🚧 **Work in progress.** Built in public, step by step. The full README (product spec, architecture, eval results) lands when the core is done.

A local-first, open-source **agentic** analyzer for bank-transaction CSVs. It normalizes transactions, categorizes spending, detects recurring subscriptions, and flags anomalies (duplicate charges, price increases, unusual spikes). It can also draft a cancellation or dispute message **for a human to review**.

> ⚠️ **Not financial advice.** Ledgerhound is an analysis tool. It does not make buy, sell, or investment recommendations.

## Design principles

- **Synthetic data only.** It ships with a generator for realistic fake transactions with ground-truth labels. No real bank data, logins, or account linking.
- **Read-only, least privilege.** The agent can analyze and draft. It has no tools to send messages, move money, or make purchases. Drafts stay drafts until a human copies them.
- **Numbers come from code, not the model.** Every total, count, and percentage is computed deterministically. The model explains results and chooses the next tool.
- **Privacy by design.** It runs fully local with a small open model (Ollama), or in cloud mode with Claude using data minimization and redaction.
- **Untrusted input.** Transaction descriptions are treated as potential prompt-injection vectors and tested against in the evals.

## Roadmap

- [x] Project setup
- [x] Synthetic data generator with planted cases and ground truth
- [x] Normalization and rule-based categorization
- [x] Detectors: subscriptions, duplicates, price increases, spikes
- [x] Detection evals (precision and recall) in CI
- [x] Tool layer: schemas, validation, redaction
- [x] Agent loop with human approval gate and trace logging
- [ ] Local model backend (Ollama)
- [ ] Trajectory and prompt-injection evals, model comparison
- [ ] Local FastAPI service with OpenAPI spec
- [ ] Optional MCP server

## License

[Apache-2.0](LICENSE)
