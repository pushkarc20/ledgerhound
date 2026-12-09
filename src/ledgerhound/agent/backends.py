"""Model backends behind one small interface, so the loop never depends on a vendor SDK.

- AnthropicBackend: Claude via the Anthropic API (cloud mode).
- OllamaBackend: a local open model via Ollama (local mode; nothing leaves the machine).
- ScriptedBackend: a fake model that replays scripted turns, for deterministic tests and CI.

The loop keeps conversation history in one neutral shape (text / tool_use /
tool_result blocks). Each backend translates it to its provider's format.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any
from urllib.parse import urlparse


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
    cache_read_tokens: int = 0  # prompt-cache hits (billed at a discount)
    cache_write_tokens: int = 0  # prompt-cache writes (billed at a premium)


class AnthropicBackend:
    name = "anthropic"
    local = False

    def __init__(self, model: str, max_tokens: int = 4096, client: Any = None, cache: bool = True) -> None:
        import anthropic

        self.model = model
        self.max_tokens = max_tokens
        self.cache = cache  # automatic prompt caching: the cache breakpoint moves forward each step
        self.client = client or anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        started = perf_counter()
        extra = {"cache_control": {"type": "ephemeral"}} if self.cache else {}
        resp = self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system, tools=tools, messages=messages, **extra
        )
        return ModelTurn(
            text="".join(b.text for b in resp.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, b.input) for b in resp.content if b.type == "tool_use"],
            stop_reason=resp.stop_reason or "",
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            latency_ms=round((perf_counter() - started) * 1000),
            raw_content=resp.content,
            cache_read_tokens=getattr(resp.usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(resp.usage, "cache_creation_input_tokens", 0) or 0,
        )

_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def strip_thinking(text: str) -> str:
    """Remove model reasoning that leaks into the answer: full <think> blocks, or everything before a stray </think>."""
    text = _THINK_BLOCK.sub("", text)
    if "</think>" in text:
        text = text.split("</think>")[-1]
    return text.strip()

def is_local_host(host: str) -> bool:
    """True only if the Ollama host is this machine. Local mode must never send data elsewhere."""
    url = host if "://" in host else f"http://{host}"
    return (urlparse(url).hostname or "") in {"localhost", "127.0.0.1", "::1"}


class OllamaBackend:
    name = "ollama"
    local = True  # no per-token cost; nothing leaves the machine

    def __init__(self, model: str, host: str = "http://localhost:11434", num_ctx: int = 8192,
                 keep_alive: str = "60s", client: Any = None) -> None:
        self.model = model
        self.num_ctx = num_ctx  # too small and the conversation is silently truncated
        self.keep_alive = keep_alive  # stay loaded between agent steps, not for the default 5 minutes
        if client is None:
            import ollama

            client = ollama.Client(host=host)
        self.client = client
        self._n = 0

    @staticmethod
    def _tools(tools: list[dict]) -> list[dict]:
        return [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools
        ]

    @staticmethod
    def _messages(system: str, messages: list[dict]) -> list[dict]:
        """Neutral history -> Ollama chat messages."""
        out: list[dict] = [{"role": "system", "content": system}]
        tool_names: dict[str, str] = {}
        for m in messages:
            content = m["content"]
            if isinstance(content, str):
                out.append({"role": m["role"], "content": content})
            elif m["role"] == "assistant":
                calls = [b for b in content if b["type"] == "tool_use"]
                for b in calls:
                    tool_names[b["id"]] = b["name"]
                msg: dict = {"role": "assistant", "content": "".join(b["text"] for b in content if b["type"] == "text")}
                if calls:
                    msg["tool_calls"] = [
                        {"function": {"name": b["name"], "arguments": b["input"] if isinstance(b["input"], dict) else {}}}
                        for b in calls
                    ]
                out.append(msg)
            else:
                for b in content:
                    if b["type"] == "tool_result":
                        out.append({"role": "tool", "tool_name": tool_names.get(b["tool_use_id"], ""), "content": b["content"]})
        return out

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        started = perf_counter()
        resp = self.client.chat(
            model=self.model,
            messages=self._messages(system, messages),
            tools=self._tools(tools),
            options={"num_ctx": self.num_ctx, "temperature": 0},
            think=False,
            keep_alive=self.keep_alive,
        )
        calls = []
        for tc in resp.message.tool_calls or []:
            self._n += 1
            args = tc.function.arguments
            if isinstance(args, str):  # some models return a JSON string
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    pass  # left as a string: the tool layer rejects it with a clear error
            calls.append(ToolCall(f"call_{self._n:03d}", tc.function.name, args))
        text = strip_thinking(resp.message.content or "")
        raw = ([{"type": "text", "text": text}] if text else []) + [
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls
        ]
        return ModelTurn(
            text=text,
            tool_calls=calls,
            stop_reason="tool_use" if calls else "end_turn",
            input_tokens=resp.prompt_eval_count or 0,
            output_tokens=resp.eval_count or 0,
            latency_ms=round((perf_counter() - started) * 1000),
            raw_content=raw,
        )

    def unload(self) -> None:
        """Free the model's memory now instead of waiting for keep_alive to expire."""
        try:
            self.client.chat(model=self.model, messages=[], keep_alive=0)
        except Exception:
            pass


@dataclass
class ScriptedBackend:
    """Replays a script. Each item is either a final answer (str) or a list of (tool_name, input) calls."""

    script: list[Any]
    model: str = "scripted"
    name: str = "scripted"
    local: bool = False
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
