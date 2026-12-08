"""Model backends behind one small interface, so the loop never depends on a vendor SDK.

- AnthropicBackend: Claude via the Anthropic API (cloud mode).
- ScriptedBackend: a fake model that replays scripted turns, for deterministic tests and CI.
- Step 7 adds an Ollama backend (local mode) with the same interface.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    raw_content: Any  # what to append to the conversation as the assistant message


class AnthropicBackend:
    name = "anthropic"

    def __init__(self, model: str, max_tokens: int = 2048, client: Any = None) -> None:
        import anthropic

        self.model = model
        self.max_tokens = max_tokens
        self.client = client or anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        started = perf_counter()
        resp = self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system, tools=tools, messages=messages
        )
        return ModelTurn(
            text="".join(b.text for b in resp.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, b.input) for b in resp.content if b.type == "tool_use"],
            stop_reason=resp.stop_reason or "",
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            latency_ms=round((perf_counter() - started) * 1000),
            raw_content=resp.content,
        )


@dataclass
class ScriptedBackend:
    """Replays a script. Each item is either a final answer (str) or a list of (tool_name, input) calls."""

    script: list[Any]
    model: str = "scripted"
    name: str = "scripted"
    received: list[list[dict]] = field(default_factory=list)  # messages seen on each call, for assertions
    _n: int = 0

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        self.received.append(copy.deepcopy(messages))
        step = self.script[min(len(self.received) - 1, len(self.script) - 1)]
        if isinstance(step, str):
            return ModelTurn(step, [], "end_turn", 100, 20, 0, [{"type": "text", "text": step}])
        calls = []
        for name, args in step:
            self._n += 1
            calls.append(ToolCall(f"toolu_{self._n:03d}", name, args))
        raw = [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls]
        return ModelTurn("", calls, "tool_use", 100, 20, 0, raw)
