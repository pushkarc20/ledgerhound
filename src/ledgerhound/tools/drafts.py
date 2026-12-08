"""Drafts and the human approval gate.

The model can ask for a draft about one specific finding (draft_message tool).
Code writes the text from a template using the finding's exact numbers: the
model chooses which draft, never the numbers. Every draft starts as
pending_review. Only a human decision (a CLI prompt now, an API endpoint later)
can move it to approved_for_copy or rejected, and both are final. No tool can
approve, and nothing is ever sent: approval means "ready for the human to copy".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ..models import UNKNOWN_MERCHANT, Finding

DRAFT_TYPES_FOR_KIND = {
    "recurring": ("cancel_subscription",),
    "price_increase": ("ask_about_price_increase",),
    "duplicate": ("dispute_charge",),
    "spike": ("dispute_charge",),
}
DECISIONS = ("approved_for_copy", "rejected")

_SIGNATURE = "\n\nAccount email: [your account email]\nName on account: [your name]\n\nThank you,\n[your name]"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _render(f: Finding, message_type: str) -> tuple[str, str, str]:
    """Return (to, subject, body). Every number comes from the finding's details."""
    d = f.details
    m = f.merchant if f.merchant != UNKNOWN_MERCHANT else "[merchant name]"
    support = f"{m} customer support"
    if message_type == "cancel_subscription":
        return support, f"Request to cancel my {m} subscription", (
            f"Hello,\n\nPlease cancel my {m} subscription and confirm the cancellation in writing, "
            f"including the date it takes effect and that no further charges will be made.\n\n"
            f"For reference, my most recent charge was ${d['latest_amount']} on {d['last_date']}." + _SIGNATURE
        )
    if message_type == "ask_about_price_increase":
        return support, f"Question about the price change on my {m} subscription", (
            f"Hello,\n\nMy {m} charge changed from ${d['old_amount']} to ${d['new_amount']} starting "
            f"{d['effective_date']} (an increase of {d['increase_pct']}%). Could you confirm the reason "
            f"for this change and let me know whether a lower-priced plan is available?" + _SIGNATURE
        )
    if f.kind == "duplicate":
        return f"{support} (or your card issuer)", f"Possible duplicate charge from {m}", (
            f"Hello,\n\nI was charged ${d['amount']} on {d['first_date']} and again ${d['amount']} on "
            f"{d['second_date']}. I believe the second charge may be a duplicate. Please review it and "
            f"refund it if it is confirmed as a duplicate." + _SIGNATURE
        )
    return support, f"Request for details about a ${d['amount']} charge from {m}", (
        f"Hello,\n\nI'm reviewing a charge of ${d['amount']} on {d['date']} and would like to verify it. "
        f"Please send an itemized receipt or the details of this charge. If it was made in error, "
        f"please let me know how to dispute it." + _SIGNATURE
    )


@dataclass
class Draft:
    draft_id: str
    finding_id: str
    message_type: str
    merchant: str
    to: str
    subject: str
    body: str
    status: str = "pending_review"
    created_at: str = ""
    decided_by: str | None = None
    decided_at: str | None = None

    def view(self) -> dict:
        """What a tool returns: the draft and its status, without bookkeeping fields."""
        return {k: getattr(self, k) for k in ("draft_id", "finding_id", "message_type", "status", "to", "subject", "body")}


class DraftStore:
    """In-memory, per session. Stateless by default: drafts vanish when the process ends."""

    def __init__(self) -> None:
        self._drafts: dict[str, Draft] = {}

    def create(self, finding: Finding, message_type: str) -> Draft:
        allowed = DRAFT_TYPES_FOR_KIND.get(finding.kind, ())
        if message_type not in allowed:
            options = ", ".join(allowed) or "none (report suspicious text to your bank instead)"
            raise ValueError(f"{message_type} does not fit a {finding.kind} finding. Allowed: {options}")
        to, subject, body = _render(finding, message_type)
        draft = Draft(f"drf-{len(self._drafts) + 1:03d}", finding.finding_id, message_type, finding.merchant,
                      to, subject, body, created_at=_now())
        self._drafts[draft.draft_id] = draft
        return draft

    def get(self, draft_id: str) -> Draft:
        if draft_id not in self._drafts:
            raise ValueError(f"unknown draft {draft_id}")
        return self._drafts[draft_id]

    def all(self) -> list[Draft]:
        return list(self._drafts.values())

    def pending(self) -> list[Draft]:
        return [d for d in self._drafts.values() if d.status == "pending_review"]

    def decide(self, draft_id: str, decision: str, decided_by: str) -> Draft:
        """The approval gate. Only callers identifying as a human may decide, and only once."""
        if not decided_by.startswith("human:"):
            raise ValueError("only a human can approve or reject a draft")
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}")
        draft = self.get(draft_id)
        if draft.status != "pending_review":
            raise ValueError(f"draft {draft_id} is already {draft.status}")
        draft.status, draft.decided_by, draft.decided_at = decision, decided_by, _now()
        return draft
