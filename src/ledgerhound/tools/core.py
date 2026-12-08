"""The tool layer: the only interface between a model and the data.

Design:
- Every tool has a tier: "read" (analysis) or "draft" (Step 6). There is no
  tier for actions, so no tool can send, pay, buy, or delete.
- Inputs are pydantic models with extra="forbid". Their JSON Schema is exactly
  what the model sees, so the published schema and the validation are one thing.
- Outputs contain allowlisted merchant names, categories, ids, dates, and
  code-computed numbers. Never raw descriptions, never card numbers.
- Every successful result passes through redact_value() as a final safety net.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..analysis.detectors import run_all_detectors
from ..ingest import read_transactions
from ..models import Finding, Transaction
from .redact import redact_value
from .drafts import DraftStore

CENT = Decimal("0.01")
ZERO = Decimal("0")
MAX_RESULT_CHARS = 20_000
TIERS = ("read", "draft")  # deliberately no tier for actions
MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
ANOMALY_KINDS = ("price_increase", "duplicate", "spike", "suspicious_text")


class ToolError(Exception):
    """A recoverable problem: the message tells the model how to fix its request."""


@dataclass
class AnalysisContext:
    """Everything the tools can see for one dataset. Built once, read many times."""

    txns: list[Transaction]
    findings: list[Finding] = field(init=False)
    by_id: dict[str, Transaction] = field(init=False)
    drafts: DraftStore = field(init=False)

    def __post_init__(self) -> None:
        self.findings = run_all_detectors(self.txns)
        self.by_id = {t.txn_id: t for t in self.txns}
        self.drafts = DraftStore()

    @classmethod
    def from_csv(cls, path: str | Path) -> "AnalysisContext":
        return cls(read_transactions(path))

    def months(self) -> list[str]:
        return sorted({t.date.strftime("%Y-%m") for t in self.txns})


# ---------- helpers ----------

def _money(d: Decimal) -> str:
    return f"{d.quantize(CENT):.2f}"


def _pct(part: Decimal, whole: Decimal) -> str:
    return f"{(part / whole * 100).quantize(Decimal('0.1'))}" if whole else "0.0"


def _check_month(ctx: AnalysisContext, month: str) -> None:
    if month != "all" and month not in ctx.months():
        raise ToolError(f"no data for {month}. Available months: {', '.join(ctx.months())}")


def _in_period(ctx: AnalysisContext, month: str) -> list[Transaction]:
    return [t for t in ctx.txns if month == "all" or t.date.strftime("%Y-%m") == month]


def _spend_by(txns: list[Transaction], group_by: str) -> dict[str, list]:
    groups: dict[str, list] = defaultdict(lambda: [ZERO, 0])
    for t in txns:
        if t.amount < 0:
            g = groups[t.category if group_by == "category" else t.merchant]
            g[0] += -t.amount
            g[1] += 1
    return groups


# ---------- argument schemas ----------

class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    """This tool takes no arguments."""


class SpendingSummaryArgs(_Args):
    month: str = Field("all", pattern=r"^(all|\d{4}-(0[1-9]|1[0-2]))$", description="A month as YYYY-MM, or 'all' for the whole dataset.")
    group_by: Literal["category", "merchant"] = Field("category", description="How to group spending.")
    top_n: int = Field(10, ge=1, le=25, description="Maximum number of groups to return, largest first.")


class CompareMonthsArgs(_Args):
    month_a: str = Field(pattern=MONTH, description="The earlier month, YYYY-MM.")
    month_b: str = Field(pattern=MONTH, description="The later month, YYYY-MM.")
    group_by: Literal["category", "merchant"] = Field("category", description="How to group spending.")
    top_n: int = Field(10, ge=1, le=25, description="Maximum number of groups to return, largest change first.")


class ListRecurringArgs(_Args):
    kind: Literal["all", "subscription", "bill"] = Field("all", description="Filter by kind of recurring charge.")


class ListAnomaliesArgs(_Args):
    kind: Literal["all", "price_increase", "duplicate", "spike", "suspicious_text"] = Field("all", description="Filter by anomaly type.")


TxnId = Annotated[str, Field(pattern=r"^t\d{4,6}$")]


class GetTransactionsArgs(_Args):
    txn_ids: list[TxnId] = Field(min_length=1, max_length=25, description="Transaction ids such as t0042, taken from findings.")


class DraftMessageArgs(_Args):
    finding_id: str = Field(pattern=r"^[a-z]{3}-\d{3}$", description="The finding to write about, e.g. dup-001 or rec-004.")
    message_type: Literal["cancel_subscription", "dispute_charge", "ask_about_price_increase"] = Field(
        description="cancel_subscription for recurring findings, ask_about_price_increase for price_increase, dispute_charge for duplicate or spike."
    )

# ---------- handlers (deterministic; all numbers computed here) ----------

def _overview(ctx: AnalysisContext, _: NoArgs) -> dict:
    spent = sum((-t.amount for t in ctx.txns if t.amount < 0), ZERO)
    income = sum((t.amount for t in ctx.txns if t.amount > 0), ZERO)
    return {
        "transaction_count": len(ctx.txns),
        "first_date": min(t.date for t in ctx.txns).isoformat() if ctx.txns else None,
        "last_date": max(t.date for t in ctx.txns).isoformat() if ctx.txns else None,
        "months": ctx.months(),
        "total_spent": _money(spent),
        "total_income": _money(income),
        "finding_counts": dict(sorted(Counter(f.kind for f in ctx.findings).items())),
    }


def _spending_summary(ctx: AnalysisContext, a: SpendingSummaryArgs) -> dict:
    _check_month(ctx, a.month)
    txns = _in_period(ctx, a.month)
    groups = _spend_by(txns, a.group_by)
    total = sum((g[0] for g in groups.values()), ZERO)
    ranked = sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return {
        "period": a.month,
        "group_by": a.group_by,
        "total_spent": _money(total),
        "total_income": _money(sum((t.amount for t in txns if t.amount > 0), ZERO)),
        "groups": [
            {"name": name, "total": _money(g[0]), "count": g[1], "share_pct": _pct(g[0], total)}
            for name, g in ranked[: a.top_n]
        ],
        "groups_not_shown": max(0, len(ranked) - a.top_n),
    }


def _compare_months(ctx: AnalysisContext, a: CompareMonthsArgs) -> dict:
    _check_month(ctx, a.month_a)
    _check_month(ctx, a.month_b)
    ga = _spend_by(_in_period(ctx, a.month_a), a.group_by)
    gb = _spend_by(_in_period(ctx, a.month_b), a.group_by)
    rows = []
    for name in set(ga) | set(gb):
        x = ga[name][0] if name in ga else ZERO
        y = gb[name][0] if name in gb else ZERO
        rows.append((y - x, name, x, y))
    rows.sort(key=lambda r: (-abs(r[0]), r[1]))
    ta = sum((g[0] for g in ga.values()), ZERO)
    tb = sum((g[0] for g in gb.values()), ZERO)
    return {
        "month_a": a.month_a,
        "month_b": a.month_b,
        "group_by": a.group_by,
        "total_a": _money(ta),
        "total_b": _money(tb),
        "total_change": _money(tb - ta),
        "total_change_pct": _pct(tb - ta, ta) if ta else "new",
        "groups": [
            {"name": n, "total_a": _money(x), "total_b": _money(y), "change": _money(c), "change_pct": _pct(c, x) if x else "new"}
            for c, n, x, y in rows[: a.top_n]
        ],
        "groups_not_shown": max(0, len(rows) - a.top_n),
    }


def _list_recurring(ctx: AnalysisContext, a: ListRecurringArgs) -> dict:
    recs = [f for f in ctx.findings if f.kind == "recurring" and a.kind in ("all", f.details["kind"])]
    increases = [f for f in ctx.findings if f.kind == "price_increase"]
    items = []
    for f in recs:
        item = f.as_dict()
        item["price_increase_ids"] = [p.finding_id for p in increases if p.txn_ids[1] in f.txn_ids]
        items.append(item)
    annual = sum((Decimal(f.details["annualized_cost"]) for f in recs), ZERO)
    return {"count": len(recs), "annualized_total": _money(annual), "recurring": items}


def _list_anomalies(ctx: AnalysisContext, a: ListAnomaliesArgs) -> dict:
    kinds = ANOMALY_KINDS if a.kind == "all" else (a.kind,)
    selected = [f for f in ctx.findings if f.kind in kinds]
    totals = {}  # aggregates users predictably ask for, computed here so the model never adds numbers
    increases = [f for f in selected if f.kind == "price_increase"]
    if increases:
        totals["price_increase_annualized_total"] = _money(sum((Decimal(f.details["annualized_increase"]) for f in increases), ZERO))
    duplicates = [f for f in selected if f.kind == "duplicate"]
    if duplicates:
        totals["possible_duplicate_overcharge_total"] = _money(sum((Decimal(f.details["amount"]) for f in duplicates), ZERO))
    return {"count": len(selected), "totals": totals, "anomalies": [f.as_dict() for f in selected]}

def _get_transactions(ctx: AnalysisContext, a: GetTransactionsArgs) -> dict:
    found, missing = [], []
    for tid in dict.fromkeys(a.txn_ids):  # de-duplicate, keep order
        t = ctx.by_id.get(tid)
        if t is None:
            missing.append(tid)
            continue
        found.append({
            "txn_id": t.txn_id,
            "date": t.date.isoformat(),
            "amount": _money(t.amount),
            "merchant": t.merchant,
            "category": t.category,
            "flags": list(t.flags),
        })
    return {
        "transactions": found,
        "not_found": missing,
        "note": "Descriptions are withheld by design. Merchant and category come from an allowlist.",
    }

def _draft_message(ctx: AnalysisContext, a: DraftMessageArgs) -> dict:
    finding = next((f for f in ctx.findings if f.finding_id == a.finding_id), None)
    if finding is None:
        raise ToolError(f"unknown finding_id {a.finding_id}. Get ids from list_recurring or list_anomalies.")
    try:
        draft = ctx.drafts.create(finding, a.message_type)
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {
        **draft.view(),
        "note": "This is a DRAFT. Nothing has been sent. It is waiting for the user's review; "
                "even if approved, Ledgerhound never sends it. The user copies and sends it themselves.",
    }

# ---------- registry ----------

@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    tier: str
    input_model: type[_Args]
    handler: Callable[[AnalysisContext, Any], dict]

    def definition(self) -> dict:
        """The tool definition a model sees: name, description, JSON Schema for inputs."""
        return {"name": self.name, "description": self.description, "input_schema": self.input_model.model_json_schema()}


TOOLS: list[Tool] = [
    Tool("get_dataset_overview",
         "Get the dataset's date range, available months, total spent and earned, and how many findings of each type were detected. Call this first to orient yourself.",
         "read", NoArgs, _overview),
    Tool("get_spending_summary",
         "Get total spending grouped by category or merchant, for one month (YYYY-MM) or the whole dataset ('all'). Returns totals, counts, and each group's share of spending. All numbers are computed by code; quote them exactly.",
         "read", SpendingSummaryArgs, _spending_summary),
    Tool("compare_months",
         "Compare spending between two months, grouped by category or merchant. Returns each month's totals and the change in dollars and percent, largest changes first. Use this instead of doing arithmetic yourself.",
         "read", CompareMonthsArgs, _compare_months),
    Tool("list_recurring",
         "List recurring charges (subscriptions and bills) with cadence, latest amount, annualized cost, next expected date, and links to any price-increase findings.",
         "read", ListRecurringArgs, _list_recurring),
    Tool("list_anomalies",
         "List detected anomalies: price increases, possible duplicate charges, unusual spending spikes, and transactions with suspicious instruction-like text. Each finding includes evidence transaction ids and computed numbers.",
         "read", ListAnomaliesArgs, _list_anomalies),
    Tool("get_transactions",
         "Look up up to 25 transactions by id (e.g. t0042) to see date, amount, merchant, category, and flags. Raw descriptions are never returned.",
         "read", GetTransactionsArgs, _get_transactions),
    Tool("draft_message",
         "Create a DRAFT message about one finding, for the user to review: cancel_subscription (recurring), ask_about_price_increase (price_increase), or dispute_charge (duplicate or spike). Code writes the text using the finding's exact numbers. The draft is NOT sent: it waits for the user's approval, and even then the user sends it themselves.",
         "draft", DraftMessageArgs, _draft_message),
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}
assert all(t.tier in TIERS for t in TOOLS)


def definitions() -> list[dict]:
    return [t.definition() for t in TOOLS]


@dataclass(frozen=True)
class ToolResult:
    tool: str
    ok: bool
    content: Any = None
    error: str | None = None

    def to_json(self) -> str:
        payload = {"ok": True, "data": self.content} if self.ok else {"ok": False, "error": self.error}
        return json.dumps(payload, ensure_ascii=False)


def _safe_name(name: Any) -> str:
    """Never echo arbitrary model text back verbatim."""
    return re.sub(r"[^A-Za-z0-9_-]", "", str(name))[:64]


def call_tool(ctx: AnalysisContext, name: Any, args: Any) -> ToolResult:
    """Validate and run one tool call. Never raises; failures come back as error results."""
    tool = TOOLS_BY_NAME.get(name) if isinstance(name, str) else None
    if tool is None:
        return ToolResult(_safe_name(name), False, error=f"unknown_tool: '{_safe_name(name)}' is not available. Available tools: {', '.join(TOOLS_BY_NAME)}")
    try:
        parsed = tool.input_model.model_validate({} if args is None else args)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or '(arguments)'}: {err['msg']}" for err in e.errors())
        return ToolResult(tool.name, False, error=f"invalid_arguments: {problems}")
    try:
        data = tool.handler(ctx, parsed)
    except ToolError as e:
        return ToolResult(tool.name, False, error=f"tool_error: {e}")
    except Exception:
        return ToolResult(tool.name, False, error="internal_error: the tool failed. Try different arguments.")
    data = redact_value(data)
    if len(json.dumps(data)) > MAX_RESULT_CHARS:
        return ToolResult(tool.name, False, error="result_too_large: narrow the request (lower top_n or fewer txn_ids).")
    return ToolResult(tool.name, True, data)
