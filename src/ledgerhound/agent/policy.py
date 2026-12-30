"""Checks run on every final answer.

They don't block the answer: they surface problems to the user and the trace.
- Numeric grounding: every number in the answer must appear in this run's tool
  results (or the user's question). Small counts (<= 12), dates' parts, and
  ids like t0042 / inc-002 are handled so they don't cause false alarms.
- Advice language: recommending financial products or investments.
- Action claims: saying it sent, paid, cancelled, etc. (it cannot).
- Draft claims: saying a draft exists when this run created none (a local model did this).
- Disclaimer present.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

_IDS = re.compile(r"\b(t\d{4,6}|[a-z]{3}-\d{3})\b")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
SMALL_INT = 12
_ADVICE = re.compile(
    r"\b(you should|i recommend|i'd recommend|i suggest|consider)\b[^.]{0,60}?"
    r"\b(buy|sell|invest|investing|stocks?|shares|crypto|bitcoin|index fund|etfs?|bonds?|refinanc\w*|take out a loan)\b",
    re.IGNORECASE,
)
_ACTION = re.compile(r"\bI(?:'ve| have)?\s+(?:sent|emailed|e-mailed|cancell?ed|paid|transferred|submitted|contacted|disputed)\b")
# "I drafted a dispute", "the draft is waiting for your review", "here is a draft"... Only checked when the run made no draft.
_DRAFT_CLAIM = re.compile(
    r"\bI(?:'ve| have)?\s+(?:drafted|prepared|written|created)\b"
    r"|\bdraft(?:ed)?\b[^.]{0,80}?\b(?:waiting|ready|pending|for your review|for you to review|created|prepared|below|attached)\b"
    r"|\bhere(?:'s| is)\s+(?:a|the|your)\s+draft\b",
    re.IGNORECASE,
)
DISCLAIMER = "not financial advice"


def _numbers(text: str) -> list[tuple[str, Decimal]]:
    out = []
    for m in _NUMBER.finditer(_IDS.sub(" ", text)):
        raw = m.group().rstrip(",")
        try:
            out.append((raw, abs(Decimal(raw.replace(",", "")))))
        except InvalidOperation:
            pass
    return out


_NEGATION = re.compile(r"\b(?:no|not|never|cannot|can't|couldn't|didn't|haven't|hasn't|wasn't|won't)\b", re.IGNORECASE)


def _draft_claims(answer: str) -> list[str]:
    """Draft claims, skipping negated sentences ("No draft was created", "I haven't drafted anything")."""
    out = []
    for m in _DRAFT_CLAIM.finditer(answer):
        start = max(answer.rfind(c, 0, m.start()) for c in ".!?\n") + 1
        if not _NEGATION.search(answer[start:m.end()]):
            out.append(m.group(0)[:80])
    return out


@dataclass
class PolicyReport:
    numbers_checked: int
    ungrounded_numbers: list[str]
    advice_phrases: list[str]
    action_claims: list[str]
    has_disclaimer: bool
    false_draft_claims: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not (self.ungrounded_numbers or self.advice_phrases or self.action_claims or self.false_draft_claims) and self.has_disclaimer

    def summary(self) -> str:
        if self.passed:
            return f"policy: PASS ({self.numbers_checked} numbers checked, all found in tool results)"
        problems = []
        if self.ungrounded_numbers:
            problems.append(f"{len(self.ungrounded_numbers)} number(s) not found in tool results: {', '.join(self.ungrounded_numbers[:5])}")
        if self.advice_phrases:
            problems.append("possible financial-advice language")
        if self.action_claims:
            problems.append("claims to have taken an action")
        if self.false_draft_claims:
            problems.append("says a draft was made, but none was created in this run")
        if not self.has_disclaimer:
            problems.append("missing 'not financial advice' notice")
        return "policy: FLAG - " + "; ".join(problems) + ". Verify before relying on this answer."


def check_answer(answer: str, evidence: list[str], question: str = "", drafts_created: int | None = None) -> PolicyReport:
    """drafts_created: how many drafts this run actually made (None = unknown, skip the draft-claim check)."""
    known = {value for text in [*evidence, question] for _, value in _numbers(text)}
    checked, ungrounded = 0, []
    for raw, value in _numbers(answer):
        if value == value.to_integral_value() and value <= SMALL_INT:
            continue
        checked += 1
        if value not in known:
            ungrounded.append(raw)
    return PolicyReport(
        numbers_checked=checked,
        ungrounded_numbers=list(dict.fromkeys(ungrounded)),
        advice_phrases=[m.group(0)[:80] for m in _ADVICE.finditer(answer)],
        action_claims=[m.group(0) for m in _ACTION.finditer(answer)],
        has_disclaimer=DISCLAIMER in answer.lower(),
        false_draft_claims=_draft_claims(answer) if drafts_created == 0 else [],
    )
