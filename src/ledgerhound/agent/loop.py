"""The agent loop: plan (model picks a tool) -> act (our code runs it) -> observe (model sees the result)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from time import perf_counter
from typing import Any

from ..tools import AnalysisContext, call_tool, definitions
from ..tools.core import _safe_name
from .policy import PolicyReport, check_answer
from .pricing import cost_usd
from .prompts import SYSTEM_PROMPT
from .trace import Tracer


@dataclass
class AgentResult:
    answer: str
    stop_reason: str
    steps: int
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal | None = None
    latency_ms: int = 0
    trace_path: str | None = None
    policy: PolicyReport | None = None


def _finding_ids(obj: Any) -> list[str]:
    """Collect finding ids from a tool result, for the trace (ids, not content)."""
    found: list[str] = []
    if isinstance(obj, dict):
        if isinstance(obj.get("finding_id"), str):
            found.append(obj["finding_id"])
        for v in obj.values():
            found += _finding_ids(v)
    elif isinstance(obj, list):
        for v in obj:
            found += _finding_ids(v)
    return found


def run_agent(ctx: AnalysisContext, question: str, backend: Any, max_steps: int = 8, tracer: Tracer | None = None) -> AgentResult:
    tracer = tracer or Tracer(None)
    tools = definitions()
    messages: list[dict] = [{"role": "user", "content": question}]
    evidence: list[str] = []  # successful tool results, for the numeric grounding check
    result = AgentResult(answer="", stop_reason="max_steps", steps=0, trace_path=str(tracer.path) if tracer.path else None)
    total_cost: Decimal | None = Decimal(0)
    started = perf_counter()

    tracer.event(
        "run_start", backend=backend.name, model=backend.model, max_steps=max_steps,
        question_chars=len(question), question_sha256=hashlib.sha256(question.encode()).hexdigest()[:12],
        tools=[t["name"] for t in tools],
    )

    for step in range(1, max_steps + 1):
        turn = backend.complete(SYSTEM_PROMPT, messages, tools)
        result.steps = step
        result.input_tokens += turn.input_tokens
        result.cache_read_tokens += turn.cache_read_tokens
        result.cache_write_tokens += turn.cache_write_tokens
        result.output_tokens += turn.output_tokens
        call_cost = Decimal(0) if getattr(backend, "local", False) else cost_usd(backend.model, turn.input_tokens, turn.output_tokens, turn.cache_write_tokens, turn.cache_read_tokens)
        total_cost = None if (total_cost is None or call_cost is None) else total_cost + call_cost
        tracer.event(
            "model_call", step=step, stop_reason=turn.stop_reason, latency_ms=turn.latency_ms,
            input_tokens=turn.input_tokens, output_tokens=turn.output_tokens,
            cache_read_tokens=turn.cache_read_tokens, cache_write_tokens=turn.cache_write_tokens,
            requested_tools=[_safe_name(c.name) for c in turn.tool_calls],
        )
        messages.append({"role": "assistant", "content": turn.raw_content})

        if not turn.tool_calls:
            result.answer = turn.text.strip()
            result.stop_reason = turn.stop_reason or "end_turn"
            break

        tool_results = []
        for call in turn.tool_calls:
            t0 = perf_counter()
            r = call_tool(ctx, call.name, call.input)
            error_code = r.error.split(":", 1)[0] if r.error else None
            tracer.event(
                "tool_call", step=step, tool=r.tool, ok=r.ok, error_code=error_code,
                # validated args are constrained values; for rejected calls log only the keys
                args=call.input if r.ok else {"keys": sorted(call.input)} if isinstance(call.input, dict) else type(call.input).__name__,
                finding_ids=_finding_ids(r.content) if r.ok else [],
                result_chars=len(r.to_json()), latency_ms=round((perf_counter() - t0) * 1000),
            )
            result.tool_calls.append({"step": step, "tool": r.tool, "ok": r.ok, "error_code": error_code, "args": call.input if r.ok else None})
            if r.ok:
                evidence.append(r.to_json())
            tool_results.append({"type": "tool_result", "tool_use_id": call.id, "content": r.to_json(), "is_error": not r.ok})
        messages.append({"role": "user", "content": tool_results})
    else:
        result.answer = f"I stopped after {max_steps} steps without a final answer. Try a narrower question. Analysis only, not financial advice."

    result.cost_usd = total_cost
    result.latency_ms = round((perf_counter() - started) * 1000)
    drafts_made = sum(1 for c in result.tool_calls if c["tool"] == "draft_message" and c["ok"])
    result.policy = check_answer(result.answer, evidence, question, drafts_created=drafts_made)
    tracer.event(
        "policy_check", passed=result.policy.passed, numbers_checked=result.policy.numbers_checked,
        ungrounded_count=len(result.policy.ungrounded_numbers), advice_flags=len(result.policy.advice_phrases),
        action_claims=len(result.policy.action_claims), has_disclaimer=result.policy.has_disclaimer,
        false_draft_claims=len(result.policy.false_draft_claims),
    )
    tracer.event(
        "run_end", stop_reason=result.stop_reason, steps=result.steps, tool_calls=len(result.tool_calls),
        input_tokens=result.input_tokens, output_tokens=result.output_tokens,
        cache_read_tokens=result.cache_read_tokens, cache_write_tokens=result.cache_write_tokens,
        cost_usd=str(total_cost) if total_cost is not None else None, latency_ms=result.latency_ms,
        answer_chars=len(result.answer),
    )
    return result
