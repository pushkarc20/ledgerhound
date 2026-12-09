from decimal import Decimal
from types import SimpleNamespace

from ledgerhound.agent import AnthropicBackend, ModelTurn, run_agent
from ledgerhound.agent.pricing import cost_usd
from ledgerhound.generate.generator import write_dataset
from ledgerhound.tools import AnalysisContext


class FakeMessages:
    """Stands in for client.messages: records the request, returns usage with cache fields."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.replies.pop(0)


def _reply(text="", tool=None, cache_read=0, cache_write=0):
    content = [SimpleNamespace(type="text", text=text)] if text else []
    if tool:
        content.append(SimpleNamespace(type="tool_use", id="toolu_1", name=tool[0], input=tool[1]))
    usage = SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=cache_read, cache_creation_input_tokens=cache_write)
    return SimpleNamespace(content=content, stop_reason="tool_use" if tool else "end_turn", usage=usage)


def test_cache_control_is_sent_by_default_and_can_be_turned_off():
    on = FakeMessages([_reply("hi")])
    AnthropicBackend("claude-haiku-5-5", client=SimpleNamespace(messages=on)).complete("sys", [{"role": "user", "content": "q"}], [])
    assert on.requests[0]["cache_control"] == {"type": "ephemeral"}

    off = FakeMessages([_reply("hi")])
    AnthropicBackend("claude-haiku-5-5", client=SimpleNamespace(messages=off), cache=False).complete("sys", [{"role": "user", "content": "q"}], [])
    assert "cache_control" not in off.requests[0]


def test_cache_usage_is_read_from_the_response():
    fake = FakeMessages([_reply("hi", cache_read=2000, cache_write=50)])
    turn = AnthropicBackend("claude-haiku-5-5", client=SimpleNamespace(messages=fake)).complete("sys", [], [])
    assert (turn.cache_read_tokens, turn.cache_write_tokens) == (2000, 50)


def test_missing_cache_fields_default_to_zero():
    fake = FakeMessages([SimpleNamespace(content=[], stop_reason="end_turn", usage=SimpleNamespace(input_tokens=5, output_tokens=1))])
    turn = AnthropicBackend("claude-haiku-5-5", client=SimpleNamespace(messages=fake)).complete("sys", [], [])
    assert (turn.cache_read_tokens, turn.cache_write_tokens) == (0, 0)


def test_cache_aware_pricing():
    # Haiku (prompts up to 100K): base input 0.10/MTok, write 1.25x, hit 0.1x. 100K tokens of each:
    assert cost_usd("claude-haiku-5-5", 100_000, 0) == Decimal("0.01")
    assert cost_usd("claude-haiku-5-5", 0, 0, cache_write_tokens=100_000) == Decimal("0.0125")
    assert cost_usd("claude-haiku-5-5", 0, 0, cache_read_tokens=100_000) == Decimal("0.001")
    # Sonnet and Opus cache hits are 0.05x base input
    assert cost_usd("claude-sonnet-5-5", 0, 0, cache_read_tokens=1_000_000) == Decimal("0.10")
    assert cost_usd("claude-opus-5-5", 0, 0, cache_read_tokens=1_000_000) == Decimal("0.20")
    # Haiku's long-prompt tier counts cached tokens toward the 100K threshold
    assert cost_usd("claude-haiku-5-5", 10_000, 0, cache_read_tokens=200_000) == Decimal("0.015")


def test_loop_accumulates_cache_tokens_and_prices_them(tmp_path):
    csv_path, _ = write_dataset(tmp_path, seed=42, fmt="alpha")
    ctx = AnalysisContext.from_csv(csv_path)
    fake = FakeMessages([
        _reply(tool=("get_dataset_overview", {}), cache_write=2300),
        _reply("Done. Analysis only, not financial advice.", cache_read=2300, cache_write=400),
    ])
    result = run_agent(ctx, "overview?", AnthropicBackend("claude-haiku-5-5", client=SimpleNamespace(messages=fake)))
    assert (result.cache_read_tokens, result.cache_write_tokens) == (2300, 2700)
    expected = sum(cost_usd("claude-haiku-5-5", 100, 20, w, r) for w, r in [(2300, 0), (400, 2300)])
    assert result.cost_usd == expected
