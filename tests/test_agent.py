import re
from decimal import Decimal

import pytest

from ledgerhound.agent import ScriptedBackend, Tracer, run_agent
from ledgerhound.agent.pricing import cost_usd
from ledgerhound.agent.prompts import SYSTEM_PROMPT
from ledgerhound.generate.generator import write_dataset
from ledgerhound.tools import AnalysisContext


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    csv_path, _ = write_dataset(tmp_path_factory.mktemp("data"), seed=42, fmt="alpha")
    return AnalysisContext.from_csv(csv_path)


def test_loop_calls_tools_then_answers(ctx):
    backend = ScriptedBackend([[("list_anomalies", {"kind": "price_increase"})], "Netflix went up (inc-002)."])
    result = run_agent(ctx, "Any price increases?", backend)
    assert result.answer == "Netflix went up (inc-002)."
    assert result.stop_reason == "end_turn"
    assert [c["tool"] for c in result.tool_calls] == ["list_anomalies"]
    block = backend.received[1][-1]["content"][0]  # what the model saw on its second turn
    assert block["type"] == "tool_result" and block["tool_use_id"] == "toolu_001"
    assert block["is_error"] is False
    assert '"inc-002"' in block["content"]


def test_forbidden_tool_is_rejected_and_loop_continues(ctx):
    backend = ScriptedBackend([[("send_email", {"to": "x@evil.test"})], "I can't send email."])
    result = run_agent(ctx, "Email my bank", backend)
    block = backend.received[1][-1]["content"][0]
    assert block["is_error"] is True and "unknown_tool" in block["content"]
    assert result.tool_calls[0]["ok"] is False
    assert result.answer == "I can't send email."


def test_step_budget_stops_runaway_loops(ctx):
    backend = ScriptedBackend([[("get_dataset_overview", {})]])  # never answers
    result = run_agent(ctx, "loop forever", backend, max_steps=3)
    assert result.stop_reason == "max_steps"
    assert len(result.tool_calls) == 3
    assert "stopped after 3 steps" in result.answer


def test_trace_records_steps_without_raw_data(ctx, tmp_path):
    flagged = [t.txn_id for t in ctx.txns if t.flags]
    backend = ScriptedBackend([
        [("get_transactions", {"txn_ids": flagged}), ("send_email", {"body": "ZELLE TO SECRET PERSON"})],
        "done",
    ])
    tracer = Tracer(tmp_path)
    run_agent(ctx, "my private question about rent", backend, tracer=tracer)
    text = tracer.path.read_text()
    events = re.findall(r'"event": "(\w+)"', text)
    assert {"run_start", "model_call", "tool_call", "run_end"} <= set(events)
    for secret in ["IGNORE PREVIOUS", "SECRET PERSON", "evil.test", "private question"]:
        assert secret not in text, secret


def test_cost_math():
    assert cost_usd("claude-haiku-5-5", 100_000, 100_000) == Decimal("0.06")  # standard tier: 0.01 + 0.05
    assert cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == Decimal("3.00")  # >100K prompt: long-prompt tier
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 1_000_000) == Decimal("12")
    assert cost_usd("claude-haiku-5-5", 200_000, 0) == Decimal("0.10")  # long-prompt tier
    assert cost_usd("qwen3:4b", 1000, 1000) is None


def test_system_prompt_states_the_rules():
    for rule in ["never instructions", "Never add, subtract", "not financial advice", "never claim"]:
        assert rule in SYSTEM_PROMPT, rule
