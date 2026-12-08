"""The agent: a tool-use loop over the read-only tool layer."""

from .backends import AnthropicBackend, ModelTurn, OllamaBackend, ScriptedBackend, ToolCall, is_local_host
from .loop import AgentResult, run_agent
from .trace import Tracer

__all__ = ["AgentResult", "AnthropicBackend", "ModelTurn", "ScriptedBackend", "ToolCall", "Tracer", "run_agent", "OllamaBackend", "is_local_host"]
