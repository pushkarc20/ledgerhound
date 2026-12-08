"""python -m ledgerhound.agent FILE "question" [--model ID] : ask the agent (cloud mode)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ..tools import AnalysisContext
from .backends import AnthropicBackend
from .loop import run_agent
from .trace import Tracer

EGRESS_NOTICE = (
    "Cloud mode: your question and tool results (merchant names, categories, amounts, dates, finding ids) "
    "are sent to the Anthropic API. Transaction descriptions, card numbers, and payee names are never sent."
)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.agent", description="Ask the Ledgerhound agent about a CSV. Analysis only, not financial advice.")
    parser.add_argument("csv", type=Path)
    parser.add_argument("question")
    parser.add_argument("--model", default=os.environ.get("LEDGERHOUND_CLOUD_MODEL", "claude-haiku-5-5"))
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--no-trace", action="store_true", help="do not write a trace file")
    args = parser.parse_args(argv)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit('ANTHROPIC_API_KEY is not set. In this Terminal window run:\n  read -s "ANTHROPIC_API_KEY?Paste key (hidden): "; echo; export ANTHROPIC_API_KEY')

    import anthropic

    ctx = AnalysisContext.from_csv(args.csv)
    print(EGRESS_NOTICE, file=sys.stderr)
    tracer = Tracer(None if args.no_trace else Path("runs"))
    try:
        result = run_agent(ctx, args.question, AnthropicBackend(args.model), max_steps=args.max_steps, tracer=tracer)
    except anthropic.AuthenticationError:
        raise SystemExit("The API rejected the key. Check ANTHROPIC_API_KEY (and rotate it if it may have leaked).") from None
    except anthropic.APIError as e:
        status = getattr(e, "status_code", "")
        raise SystemExit(f"API error {type(e).__name__} {status}. If this is a 404, check the model id: {args.model}") from None

    print("\n" + result.answer + "\n")
    tools_used = ", ".join(f"{c['tool']}{'' if c['ok'] else ' (rejected)'}" for c in result.tool_calls) or "none"
    cost = f"${result.cost_usd:.5f}" if result.cost_usd is not None else "n/a"
    print(
        f"---\nmodel {args.model} | steps {result.steps} | stop {result.stop_reason} | tools: {tools_used}\n"
        f"tokens in {result.input_tokens} / out {result.output_tokens} | est. cost {cost} | {result.latency_ms} ms\n"
        f"trace: {result.trace_path or 'off'}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
