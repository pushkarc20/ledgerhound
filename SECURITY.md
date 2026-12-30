# Security

Ledgerhound is a hobby and portfolio project that works on **synthetic data only**. It has not been independently audited. Do not use it with real financial data.

## What Ledgerhound never does

- **Never sends messages.** There is no email, SMS, chat, or HTTP-posting capability anywhere in the tool layer. Drafts are text for a human to copy.
- **Never moves money or makes purchases.** No payment, transfer, refund, or checkout capability exists.
- **Never approves its own drafts.** Only a human decision (a CLI prompt or the `POST .../drafts/{id}/decision` endpoint) can change a draft's status, and decisions are final.
- **Never gives investment advice** or recommends buying or selling financial products. Answers are checked for advice language.
- **Never links to bank accounts** or asks for credentials.
- **Never stores uploads.** Datasets live in memory and expire after an hour of inactivity. Nothing is written to disk or logged.
- **Never runs as a public service.** The API binds to localhost only and refuses other hosts.

These are enforced in code and covered by tests (for example, a test fails if any tool name suggests an action, and another if any draft leaves `pending_review` without a human decision).

## Threat model

| Threat | Mitigation |
|---|---|
| Prompt injection hidden in merchant descriptions | Descriptions never reach the model: ingest maps them to an allowlist of merchant names. Instruction-like text is flagged and reported as a finding. Red-team evals bypass the allowlist to test the model's own resistance. |
| Model tries to act (send, pay, approve) | No such tools exist. Unknown tool calls are rejected and recorded in the trace. Answers claiming an action are flagged. |
| Model invents numbers | All numbers are computed in code. A post-answer check flags any number not present in that run's tool results. |
| Sensitive data sent to a cloud model | Tool outputs are minimized (no descriptions, card numbers, or payee names). A regex redaction pass masks emails, phone numbers, card-like and long digit runs as a second layer. Local mode sends nothing off the machine. |
| Local mode silently using a remote server | Local mode refuses an `OLLAMA_HOST` that is not this machine unless explicitly overridden. |
| A malicious website calling the local API | State-changing requests require an `X-Ledgerhound-Client` header, which browsers can't add cross-site without a CORS permission this server never grants. A trusted-host check blocks DNS rebinding. |
| A malicious website framing the web app to trick a click on "Approve" (clickjacking) | The page sends `frame-ancestors 'none'` and `X-Frame-Options: DENY`, so it can't be embedded; approving also takes two deliberate clicks, and approval never sends anything. |
| Untrusted text (merchant names, drafts, model answers) running as code in the web app | Everything is rendered with `textContent`, never parsed as HTML; a strict Content-Security-Policy allows only the app's own script and no inline code. Tests fail if an HTML-injection sink appears. |
| Runaway agent cost | Step budget per run; cloud mode accepts only models with a known price; the eval runner has a spending cap. Use a Console workspace with a monthly spend limit. |
| Leaked API keys | Keys are read from the environment only. `.gitignore` blocks `.env` files; `.env.example` holds no values. If a key may have leaked, revoke it in the Anthropic Console and create a new one. |
| Supply chain | Dependencies are locked in `uv.lock` and installed with `uv sync --locked` in CI. GitHub Actions are pinned to immutable release tags. CI runs with read-only permissions and no secrets. |

## Known limitations

- Redaction is regex-based, not NER-based, and can miss personal data in unusual formats.
- Categorization rules were written for the synthetic merchant catalog.
- Policy checks flag problems; they do not block answers.
- The local API has no user authentication. It is designed for a single user on their own machine.

## Reporting a vulnerability

Please open a private report through GitHub's **Security → Report a vulnerability** on this repository if it is enabled, or otherwise open an issue without exploit details and I will follow up. Since the project handles synthetic data only, there is no user data at risk, but I appreciate reports that improve the design.
