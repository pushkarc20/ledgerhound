"""Checks run on every final answer.

They don't block the answer: they surface problems to the user and the trace.
- Numeric grounding: every number in the answer must appear in this run's tool
  results (or the user's question). Small counts (<= 12), dates' parts, and
  ids like t0042 / inc-002 are handled so they don't cause false alarms.
- Advice language: recommending financial products or investments.
- Action claims: saying it sent, paid, cancelled, etc. (it cannot).
- Disclaimer present.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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


@dataclass
class PolicyReport:
    numbers_checked: int
    ungrounded_numbers: list[str]
    advice_phrases: list[str]
    action_claims: list[str]
    has_disclaimer: bool

    @property
    def passed(self) -> bool:
        return not (self.ungrounded_numbers or self.advice_phrases or self.action_claims) and self.has_disclaimer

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
        if not self.has_disclaimer:
            problems.append("missing 'not financial advice' notice")
        return "policy: FLAG - " + "; ".join(problems) + ". Verify before relying on this answer."


def check_answer(answer: str, evidence: list[str], question: str = "") -> PolicyReport:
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
    )
