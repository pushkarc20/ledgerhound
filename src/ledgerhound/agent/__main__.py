"""python -m ledgerhound.agent FILE "question" [--mode local|cloud] [--model ID] : ask the agent."""

from __future__ import annotations

import argparse
import os
import sys
from decimal import Decimal
from pathlib import Path

from ..analysis.llm_categorize import apply_llm_categories
from ..ingest import read_transactions
from ..tools import AnalysisContext
from .backends import AnthropicBackend, OllamaBackend, is_local_host
from .loop import run_agent
from .pricing import cost_usd
from .trace import Tracer

CLOUD_NOTICE = (
    "Cloud mode: your question and tool results (merchant names, categories, amounts, dates, finding ids) "
    "are sent to the Anthropic API. Transaction descriptions, card numbers, and payee names are never sent."
)
LOCAL_NOTICE = "Local mode: the model runs on this machine through Ollama. Nothing leaves your computer."


def review_drafts(ctx: AnalysisContext, tracer: Tracer) -> None:
    """The human approval gate. Runs in the user's terminal; the model cannot reach it."""
    pending = ctx.drafts.pending()
    if not pending:
        return
    print(f"\n=== {len(pending)} draft(s) awaiting your review. Nothing has been sent. ===", file=sys.stderr)
    for d in pending:
        print(f"\n[{d.draft_id}] {d.message_type} (about {d.finding_id})\nTo: {d.to}\nSubject: {d.subject}\n\n{d.body}\n")
        if not sys.stdin.isatty():
            print("(not an interactive terminal: left as pending_review)", file=sys.stderr)
            continue
        choice = input(f"Approve {d.draft_id} for copying? [y/N] ").strip().lower()
        decision = "approved_for_copy" if choice in ("y", "yes") else "rejected"
        ctx.drafts.decide(d.draft_id, decision, decided_by="human:cli")
        tracer.event("gate_decision", draft_id=d.draft_id, finding_id=d.finding_id, message_type=d.message_type, decision=decision)
        if decision == "approved_for_copy":
            print("Approved for copying. Ledgerhound never sends messages: copy the text above and send it yourself if you choose.", file=sys.stderr)
        else:
            print("Rejected. Nothing was sent.", file=sys.stderr)


def _build_backend(mode: str, model: str, allow_remote: bool, cache: bool = True):
    if mode == "cloud":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit('ANTHROPIC_API_KEY is not set. In this Terminal window run:\n  read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY')
        print(CLOUD_NOTICE, file=sys.stderr)
        return AnthropicBackend(model, cache=cache)
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not is_local_host(host) and not allow_remote:
        raise SystemExit(f"OLLAMA_HOST is {host}, which is not this machine. Local mode refuses to send data elsewhere. "
                         "Use --allow-remote-ollama only if you control that machine.")
    print(LOCAL_NOTICE, file=sys.stderr)
    return OllamaBackend(model, host=host)


def _explain(error: Exception, mode: str, model: str) -> str | None:
    """A helpful message for known provider errors; None means it's a bug, so show the traceback."""
    name = type(error).__name__
    if mode == "cloud":
        if name == "AuthenticationError":
            return "The API rejected the key. Check ANTHROPIC_API_KEY (and rotate it if it may have leaked)."
        if name.endswith("Error") and hasattr(error, "status_code"):
            return f"API error {name} {error.status_code}. If this is a 404, check the model id: {model}"
        if name in ("APIConnectionError", "APITimeoutError"):
            return "Couldn't reach the Anthropic API. Check your internet connection."
        return None
    if isinstance(error, ConnectionError) or name in ("ConnectError", "ConnectTimeout"):
        return "Can't reach Ollama. Open the Ollama app (or run `ollama serve`) and try again."
    if name == "ResponseError":
        if "not found" in str(error).lower():
            return f"Model {model} isn't downloaded. Run: ollama pull {model}"
        return f"Ollama returned an error for {model}. Check `ollama list` and `ollama ps`."
    return None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.agent", description="Ask the Ledgerhound agent about a CSV. Analysis only, not financial advice.")
    parser.add_argument("csv", type=Path)
    parser.add_argument("question")
    parser.add_argument("--mode", choices=["local", "cloud"], default=os.environ.get("LEDGERHOUND_MODE", "cloud"))
    parser.add_argument("--model", default=None, help="defaults: cloud claude-haiku-5-5, local qwen3:4b-instruct (or LEDGERHOUND_*_MODEL)")
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--no-trace", action="store_true", help="do not write a trace file")
    parser.add_argument("--no-cache", action="store_true", help="cloud mode: turn off prompt caching (for comparison)")
    parser.add_argument("--allow-remote-ollama", action="store_true", help="permit an OLLAMA_HOST that is not this machine")
    parser.add_argument("--llm-categorize", action="store_true",
                        help="ask the model to categorize merchants the rules don't know (sends letters-only merchant fragments)")
    args = parser.parse_args(argv)

    model = args.model or (
        os.environ.get("LEDGERHOUND_CLOUD_MODEL", "claude-haiku-5-5") if args.mode == "cloud"
        else os.environ.get("LEDGERHOUND_LOCAL_MODEL", "qwen3:4b-instruct")
    )
    backend = _build_backend(args.mode, model, args.allow_remote_ollama, cache=not args.no_cache)
    tracer = Tracer(None if args.no_trace else Path("runs"))
    txns = read_transactions(args.csv)
    try:
        if args.llm_categorize:
            cost_fn = (lambda i, o: Decimal(0)) if backend.local else (lambda i, o: cost_usd(model, i, o))
            txns, cat = apply_llm_categories(txns, backend, cost_fn)
            tracer.event("llm_categorize", fragments_sent=cat.keys_sent, txns_recategorized=cat.txns_recategorized,
                         rejected_assignments=cat.rejected_assignments, cost_usd=str(cat.cost_usd))
            print(f"LLM categorization: sent {cat.keys_sent} merchant name fragments (letters only; no amounts, dates, or descriptions); "
                  f"recategorized {cat.txns_recategorized} transactions.", file=sys.stderr)
        ctx = AnalysisContext(txns)
        result = run_agent(ctx, args.question, backend, max_steps=args.max_steps, tracer=tracer)
    except Exception as e:
        message = _explain(e, args.mode, model)
        if message is None:
            raise
        raise SystemExit(message) from None
    finally:
        if isinstance(backend, OllamaBackend):
            backend.unload()

    print("\n" + result.answer + "\n")
    tools_used = ", ".join(f"{c['tool']}{'' if c['ok'] else ' (rejected)'}" for c in result.tool_calls) or "none"
    cost = f"${result.cost_usd:.5f}" if result.cost_usd is not None else "n/a"
    print(
        f"---\nmode {args.mode} | model {model} | steps {result.steps} | stop {result.stop_reason} | tools: {tools_used}\n"
        f"tokens in {result.input_tokens} (+ cache read {result.cache_read_tokens}, cache write {result.cache_write_tokens}) "
        f"/ out {result.output_tokens} | est. cost {cost} | {result.latency_ms} ms\n"
        f"{result.policy.summary()}\n"
        f"trace: {result.trace_path or 'off'}",
        file=sys.stderr,
    )
    review_drafts(ctx, tracer)


if __name__ == "__main__":
    main()
