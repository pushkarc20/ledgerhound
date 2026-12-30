"""python -m ledgerhound.agent FILE "question" [--mode local|cloud|routed] [--model ID] : ask the agent."""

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
from .routing import ROUTED_DEFAULTS, Route, plan
from .trace import Tracer

CLOUD_NOTICE = (
    "Cloud mode: your question and tool results (merchant names, categories, amounts, dates, finding ids) "
    "are sent to the Anthropic API. Transaction descriptions, card numbers, and payee names are never sent."
)
LOCAL_NOTICE = "Local mode: the model runs on this machine through Ollama. Nothing leaves your computer."
ROUTED_NOTICE = (
    "Routed mode: merchant categorization runs on this machine (Ollama), so merchant name fragments never leave it. "
    "The agent's reasoning runs on the Anthropic API: your question and tool results (merchant names, categories, "
    "amounts, dates, finding ids) are sent there. Descriptions, card numbers, and payee names are never sent."
)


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


def _build_backend(mode: str, model: str, allow_remote: bool, cache: bool = True, quiet: bool = False):
    if mode == "cloud":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit('ANTHROPIC_API_KEY is not set. In this Terminal window run:\n  read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY')
        if not quiet:
            print(CLOUD_NOTICE, file=sys.stderr)
        return AnthropicBackend(model, cache=cache)
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not is_local_host(host) and not allow_remote:
        raise SystemExit(f"OLLAMA_HOST is {host}, which is not this machine. Local mode refuses to send data elsewhere. "
                         "Use --allow-remote-ollama only if you control that machine.")
    if not quiet:
        print(LOCAL_NOTICE, file=sys.stderr)
    return OllamaBackend(model, host=host)


def categorize_step(txns, route: Route, backend, tracer: Tracer, *, soft_fail: bool, unload_after: bool):
    """Run the LLM categorization fallback on its routed model.

    soft_fail (routed mode): if the local model is unavailable, continue with rules only. It never
    falls back to the cloud, because that would send merchant fragments the user expected to stay local.
    """
    cost_fn = (lambda i, o: Decimal(0)) if route.mode == "local" else (lambda i, o: cost_usd(route.model, i, o))
    try:
        out, cat = apply_llm_categories(txns, backend, cost_fn)
    except Exception as e:
        if not soft_fail:
            raise
        why = _explain(e, route.mode, route.model) or type(e).__name__
        print(f"Local categorization unavailable: {why}\nContinuing with rules only. Nothing was sent to the cloud in its place.", file=sys.stderr)
        tracer.event("llm_categorize_skipped", mode=route.mode, model=route.model, reason=type(e).__name__)
        return txns, None
    finally:
        if unload_after and isinstance(backend, OllamaBackend):
            backend.unload()  # free RAM before the next step
    tracer.event("llm_categorize", mode=route.mode, model=route.model, fragments_sent=cat.keys_sent,
                 txns_recategorized=cat.txns_recategorized, rejected_assignments=cat.rejected_assignments,
                 cost_usd=str(cat.cost_usd), latency_ms=cat.latency_ms)
    where = "kept on this machine" if route.mode == "local" else "sent to the Anthropic API"
    print(f"LLM categorization ({route.model}, {route.mode}): {cat.keys_sent} merchant name fragments {where} "
          f"(letters only; no amounts, dates, or descriptions); recategorized {cat.txns_recategorized} transactions.", file=sys.stderr)
    return out, cat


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
    parser.add_argument("--mode", choices=["local", "cloud", "routed"], default=os.environ.get("LEDGERHOUND_MODE", "cloud"),
                        help="routed: categorize merchants locally, reason in the cloud (see evals/results/routing.md)")
    parser.add_argument("--model", default=None, help="model for the agent's reasoning. Defaults: cloud and routed claude-haiku-5-5, "
                        "local qwen3:4b-instruct (or LEDGERHOUND_CLOUD_MODEL / LEDGERHOUND_LOCAL_MODEL)")
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--no-trace", action="store_true", help="do not write a trace file")
    parser.add_argument("--no-cache", action="store_true", help="cloud mode: turn off prompt caching (for comparison)")
    parser.add_argument("--allow-remote-ollama", action="store_true", help="permit an OLLAMA_HOST that is not this machine")
    parser.add_argument("--llm-categorize", action="store_true",
                        help="local/cloud modes: also ask the model to categorize merchants the rules don't know "
                        "(sends letters-only merchant fragments). Always on in routed mode, where it runs locally.")
    args = parser.parse_args(argv)

    cloud_model = os.environ.get("LEDGERHOUND_CLOUD_MODEL", ROUTED_DEFAULTS["reason"])
    local_model = os.environ.get("LEDGERHOUND_LOCAL_MODEL", ROUTED_DEFAULTS["categorize"])
    if args.model:
        cloud_model, local_model = (args.model, local_model) if args.mode in ("cloud", "routed") else (cloud_model, args.model)
    routes = plan(args.mode, cloud_model=cloud_model, local_model=local_model, llm_categorize=args.llm_categorize)
    reason, categorize = routes["reason"], routes["categorize"]
    model = reason.model
    if args.mode == "routed":
        print(ROUTED_NOTICE, file=sys.stderr)
    backend = _build_backend(reason.mode, reason.model, args.allow_remote_ollama, cache=not args.no_cache, quiet=args.mode == "routed")
    cat_backend = None
    if categorize is not None:
        cat_backend = backend if categorize == reason else _build_backend(categorize.mode, categorize.model, args.allow_remote_ollama, quiet=True)
    tracer = Tracer(None if args.no_trace else Path("runs"))
    tracer.event("routing", mode=args.mode, categorize=None if categorize is None else f"{categorize.model} ({categorize.mode})",
                 reason=f"{reason.model} ({reason.mode})")
    txns = read_transactions(args.csv)
    cat = None
    try:
        if categorize is not None:
            txns, cat = categorize_step(txns, categorize, cat_backend, tracer, soft_fail=args.mode == "routed",
                                        unload_after=cat_backend is not backend)
        ctx = AnalysisContext(txns)
        result = run_agent(ctx, args.question, backend, max_steps=args.max_steps, tracer=tracer)
    except Exception as e:
        message = _explain(e, reason.mode, model)
        if message is None:
            raise
        raise SystemExit(message) from None
    finally:
        if isinstance(backend, OllamaBackend):
            backend.unload()

    print("\n" + result.answer + "\n")
    tools_used = ", ".join(f"{c['tool']}{'' if c['ok'] else ' (rejected)'}" for c in result.tool_calls) or "none"
    cost = f"${result.cost_usd:.5f}" if result.cost_usd is not None else "n/a"
    if categorize is not None:
        if cat is None:
            print(f"---\ncategorize: {categorize.model} ({categorize.mode}) skipped, rules only", file=sys.stderr)
        else:
            cat_cost = f"${cat.cost_usd:.5f}" if cat.cost_usd is not None else "n/a"
            total = (f"${cat.cost_usd + result.cost_usd:.5f}" if cat.cost_usd is not None and result.cost_usd is not None else "n/a")
            print(f"---\ncategorize: {categorize.model} ({categorize.mode}) | {cat.keys_sent} fragments | {cat.calls} call(s) | "
                  f"est. cost {cat_cost} | {cat.latency_ms} ms   (total est. cost {total})", file=sys.stderr)
    print(
        f"---\nmode {args.mode} | reason: {model} ({reason.mode}) | steps {result.steps} | stop {result.stop_reason} | tools: {tools_used}\n"
        f"tokens in {result.input_tokens} (+ cache read {result.cache_read_tokens}, cache write {result.cache_write_tokens}) "
        f"/ out {result.output_tokens} | est. cost {cost} | {result.latency_ms} ms\n"
        f"{result.policy.summary()}\n"
        f"trace: {result.trace_path or 'off'}",
        file=sys.stderr,
    )
    review_drafts(ctx, tracer)


if __name__ == "__main__":
    main()
