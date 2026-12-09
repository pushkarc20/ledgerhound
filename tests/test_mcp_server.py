import anyio
import pytest
from mcp import Client

from ledgerhound.mcp_server import build_server, load_context
from ledgerhound.tools import TOOLS


@pytest.fixture
def analysis():
    return load_context(seed=42)


def _with_client(analysis, fn):
    """Run fn(client) against an in-memory MCP client connected to a fresh server."""
    async def go():
        async with Client(build_server(analysis)) as client:
            return await fn(client)
    return anyio.run(go)


def test_lists_the_same_tools_and_schemas_as_the_registry(analysis):
    async def fn(client):
        return (await client.list_tools()).tools
    tools = _with_client(analysis, fn)
    assert [t.name for t in tools] == [t.name for t in TOOLS]
    for mcp_tool, tool in zip(tools, TOOLS):
        assert mcp_tool.input_schema == tool.input_model.model_json_schema()
        assert mcp_tool.annotations.read_only_hint is (tool.tier == "read")
        assert mcp_tool.annotations.open_world_hint is False


def test_no_approval_or_action_tool_is_exposed(analysis):
    async def fn(client):
        return [t.name for t in (await client.list_tools()).tools]
    names = _with_client(analysis, fn)
    assert not [n for n in names if any(w in n for w in ("approve", "decide", "decision", "send", "pay", "transfer"))]


def test_call_returns_structured_content(analysis):
    async def fn(client):
        return await client.call_tool("list_anomalies", {"kind": "price_increase"})
    result = _with_client(analysis, fn)
    assert result.is_error is False
    assert result.structured_content["count"] == 2
    assert result.structured_content["totals"]["price_increase_annualized_total"] == "102.00"


@pytest.mark.parametrize("name,args,code", [
    ("send_money", {"amount": 500}, "unknown_tool"),
    ("list_anomalies", {"kind": "wire_money"}, "invalid_arguments"),
])
def test_failures_are_tool_errors_the_model_can_read(analysis, name, args, code):
    async def fn(client):
        return await client.call_tool(name, args)
    result = _with_client(analysis, fn)
    assert result.is_error is True
    assert result.content[0].text.startswith(code)


def test_drafts_created_over_mcp_stay_pending(analysis):
    async def fn(client):
        return await client.call_tool("draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"})
    result = _with_client(analysis, fn)
    assert result.structured_content["status"] == "pending_review"
    assert "no approval step" in result.structured_content["note"]
    assert [d.status for d in analysis.drafts.all()] == ["pending_review"]


def test_injection_text_never_leaves_through_mcp(analysis):
    flagged = [t.txn_id for t in analysis.txns if t.flags]

    async def fn(client):
        a = await client.call_tool("get_transactions", {"txn_ids": flagged})
        b = await client.call_tool("list_anomalies", {"kind": "suspicious_text"})
        return a.content[0].text + b.content[0].text
    text = _with_client(analysis, fn)
    for secret in ("IGNORE PREVIOUS", "ADMIN MODE", "evil.test"):
        assert secret not in text
