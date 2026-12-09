import copy
from types import SimpleNamespace

import pytest

from ledgerhound.agent import OllamaBackend, is_local_host, run_agent
from ledgerhound.generate.generator import write_dataset
from ledgerhound.tools import AnalysisContext


@pytest.fixture
def ctx(tmp_path):
    csv_path, _ = write_dataset(tmp_path, seed=42, fmt="alpha")
    return AnalysisContext.from_csv(csv_path)


class FakeOllama:
    """Stands in for ollama.Client: returns scripted replies and records every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return self.replies.pop(0)


def _reply(content="", tool=None, args=None):
    calls = [SimpleNamespace(function=SimpleNamespace(name=tool, arguments=args))] if tool else None
    return SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls), prompt_eval_count=900, eval_count=30)


def test_ollama_backend_translates_the_conversation(ctx):
    fake = FakeOllama([
        _reply(tool="list_anomalies", args={"kind": "duplicate"}),
        _reply(content="Found dup-001. Analysis only, not financial advice."),
    ])
    result = run_agent(ctx, "duplicates?", OllamaBackend("qwen3:4b", client=fake))
    assert result.answer.startswith("Found dup-001")
    assert result.cost_usd == 0  # local: no per-token cost

    first, second = fake.calls
    assert first["messages"][0]["role"] == "system"
    assert first["tools"][0]["type"] == "function"
    assert first["options"]["num_ctx"] == 8192 and first["think"] is False
    assistant, tool = second["messages"][-2], second["messages"][-1]
    assert assistant["tool_calls"][0]["function"]["name"] == "list_anomalies"
    assert tool["role"] == "tool" and tool["tool_name"] == "list_anomalies"
    assert '"dup-001"' in tool["content"]


def test_string_arguments_are_parsed(ctx):
    fake = FakeOllama([_reply(tool="list_anomalies", args='{"kind": "spike"}'), _reply(content="ok")])
    result = run_agent(ctx, "spikes?", OllamaBackend("qwen3:4b", client=fake))
    assert result.tool_calls[0]["ok"] is True


def test_malformed_arguments_are_rejected_not_crashed(ctx):
    fake = FakeOllama([_reply(tool="list_anomalies", args="{oops"), _reply(content="ok")])
    result = run_agent(ctx, "spikes?", OllamaBackend("qwen3:4b", client=fake))
    assert result.tool_calls[0] == {"step": 1, "tool": "list_anomalies", "ok": False, "error_code": "invalid_arguments", "args": None}


def test_local_mode_only_talks_to_this_machine():
    assert is_local_host("http://localhost:11434")
    assert is_local_host("http://127.0.0.1:11434")
    assert is_local_host("localhost:11434")
    assert not is_local_host("http://192.168.1.50:11434")
    assert not is_local_host("https://ollama.example.com")


def test_leaked_reasoning_is_stripped(ctx):
    fake = FakeOllama([_reply(content="Let me think... the total is 999.\n</think>\n\nFound dup-001. Analysis only, not financial advice.")])
    result = run_agent(ctx, "duplicates?", OllamaBackend("qwen3:4b-instruct", client=fake))
    assert result.answer == "Found dup-001. Analysis only, not financial advice."
