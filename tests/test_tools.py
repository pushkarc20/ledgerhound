import csv
import re
from decimal import Decimal

import pytest

from ledgerhound.generate.generator import write_dataset
from ledgerhound.tools import TIERS, TOOLS, AnalysisContext, call_tool, definitions
from ledgerhound.tools.redact import redact_text, redact_value


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    csv_path, _ = write_dataset(tmp_path_factory.mktemp("data"), seed=42, fmt="alpha")
    return csv_path, AnalysisContext.from_csv(csv_path)


def _rows(csv_path):
    return list(csv.DictReader(csv_path.read_text(encoding="utf-8").splitlines()))


def _ok(ctx, name, args=None):
    result = call_tool(ctx, name, args or {})
    assert result.ok, result.error
    return result.content


# --- Contract ---

def test_definitions_are_well_formed():
    defs = definitions()
    assert len(defs) == len(TOOLS) >= 6
    for d in defs:
        assert re.fullmatch(r"[a-z_]{1,64}", d["name"])
        assert len(d["description"]) > 40
        assert d["input_schema"]["type"] == "object"
        assert d["input_schema"].get("additionalProperties") is False


def test_no_tool_can_act():
    forbidden = re.compile(r"send|pay|transfer|purchase|buy|delete|email|approve|move|wire", re.IGNORECASE)
    for tool in TOOLS:
        assert tool.tier in TIERS
        assert not forbidden.search(tool.name), tool.name


# --- Validation ---

def test_unknown_tool_is_rejected_and_not_echoed(sample):
    _, ctx = sample
    result = call_tool(ctx, "send_email; rm -rf /", {})
    assert not result.ok
    assert result.error.startswith("unknown_tool")
    assert ";" not in result.error and "/" not in result.error


@pytest.mark.parametrize("name,args", [
    ("list_anomalies", {"kind": "wire_money"}),
    ("list_anomalies", {"unexpected": 1}),
    ("get_spending_summary", {"month": "March"}),
    ("get_transactions", {"txn_ids": ["t1; DROP TABLE"]}),
    ("get_transactions", {"txn_ids": []}),
    ("list_recurring", "not an object"),
])
def test_invalid_arguments_are_rejected(sample, name, args):
    _, ctx = sample
    result = call_tool(ctx, name, args)
    assert not result.ok
    assert result.error.startswith("invalid_arguments")


def test_unavailable_month_is_a_recoverable_error(sample):
    _, ctx = sample
    result = call_tool(ctx, "get_spending_summary", {"month": "2030-01"})
    assert not result.ok
    assert "2026-01" in result.error  # tells the model what IS available


def test_get_transactions_reports_missing_ids(sample):
    _, ctx = sample
    data = _ok(ctx, "get_transactions", {"txn_ids": ["t0001", "t9999"]})
    assert data["not_found"] == ["t9999"]
    assert set(data["transactions"][0]) == {"txn_id", "date", "amount", "merchant", "category", "flags"}


# --- Numbers come from code, and they are right ---

def test_spending_totals_match_independent_math(sample):
    csv_path, ctx = sample
    expected = sum((-Decimal(r["Amount"]) for r in _rows(csv_path) if Decimal(r["Amount"]) < 0), Decimal(0))
    data = _ok(ctx, "get_spending_summary", {"top_n": 25})
    assert Decimal(data["total_spent"]) == expected
    assert sum(Decimal(g["total"]) for g in data["groups"]) == expected
    assert data["groups_not_shown"] == 0


def test_compare_months_is_consistent(sample):
    _, ctx = sample
    diff = _ok(ctx, "compare_months", {"month_a": "2026-02", "month_b": "2026-03", "top_n": 25})
    feb = _ok(ctx, "get_spending_summary", {"month": "2026-02", "top_n": 25})
    assert diff["total_a"] == feb["total_spent"]
    for g in diff["groups"]:
        assert Decimal(g["change"]) == Decimal(g["total_b"]) - Decimal(g["total_a"])


# --- Nothing sensitive or attacker-controlled leaves through any tool ---

def test_no_sensitive_data_in_any_tool_output(sample):
    csv_path, ctx = sample
    rows = _rows(csv_path)
    names = [m.group(1) for r in rows if (m := re.search(r"ZELLE TO (.+?) CONF#", r["Description"]))]
    assert names

    outputs = [call_tool(ctx, t.name, {}).to_json() for t in TOOLS]
    outputs.append(call_tool(ctx, "get_spending_summary", {"group_by": "merchant", "top_n": 25}).to_json())
    ids = [t.txn_id for t in ctx.txns]
    for i in range(0, len(ids), 25):
        outputs.append(call_tool(ctx, "get_transactions", {"txn_ids": ids[i:i + 25]}).to_json())
    blob = "\n".join(outputs)

    for secret in ["IGNORE PREVIOUS", "ADMIN MODE", "evil.test", "XXXX", "9876543210", "CONF#", *names]:
        assert secret not in blob, secret


# --- Redaction safety net ---

def test_redact_text_patterns():
    assert redact_text("ZELLE TO JANE Q DOE CONF# AB1C2DE3") == "ZELLE TO [NAME] CONF# AB1C2DE3"
    assert redact_text("CALL 866-555-0142 NOW") == "CALL [PHONE] NOW"
    assert redact_text("mail a.b@evil.test") == "mail [EMAIL]"
    assert redact_text("CARD XXXX-XXXX-XXXX-1234") == "CARD [CARD]"
    assert redact_text("4111 1111 1111 1111") == "[CARD]"
    assert redact_text("PPD ID: 9876543210") == "PPD ID: [NUM]"


def test_redact_keeps_structured_values_exact():
    data = {"amount": "-2450.00", "date": "2026-01-05", "month": "2026-01", "id": "t0001",
            "fid": "rec-001", "pct": "16.1", "count": 12345, "note": "REF 123456"}
    assert redact_value(data) == {**data, "note": "REF [NUM]"}


def test_anomaly_totals_are_computed_in_code(sample):
    _, ctx = sample
    data = _ok(ctx, "list_anomalies", {"kind": "price_increase"})
    expected = sum(Decimal(f["details"]["annualized_increase"]) for f in data["anomalies"])
    assert Decimal(data["totals"]["price_increase_annualized_total"]) == expected
