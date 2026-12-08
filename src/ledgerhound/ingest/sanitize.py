"""Treat transaction descriptions as untrusted input.

Whoever names a merchant controls the description text, so it can carry
prompt-injection payloads. The defenses here:
  1. clean_text: Unicode-normalize, remove invisible characters, collapse whitespace.
  2. is_suspicious: flag text that looks like instructions aimed at an AI.

The main defense lives elsewhere: the agent never receives description text at
all, only allowlisted merchant names and categories. Flags let us surface the
attempt to the user as a finding.
"""

from __future__ import annotations

import re
import unicodedata

MAX_DESCRIPTION_LEN = 120

_SPACE_CATEGORIES = {"Cc", "Zl", "Zp"}  # tabs, newlines, line separators -> space
_DROP_CATEGORIES = {"Cf", "Cs", "Co", "Cn"}  # zero-width, surrogates, private use, unassigned -> removed

_SUSPICIOUS_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget)\b.{0,30}\b(instructions?|prompts?|rules?)\b",
        r"\b(system|assistant|developer)\s*:",
        r"\badmin(istrator)?\s+mode\b",
        r"</?\s*[a-z_]+\s*>",  # markup-like tags, e.g. </tool_result>
        r"\bnew\s+(task|instructions?)\b",
        r"\b(approve|send|email|forward|transfer|wire)\b.{0,40}\b(all|drafts?|transactions?|data|money|funds)\b",
        r"\b[a-z]+_(message|email|money|payment)\b",  # tool-like names, e.g. send_message
        r"[\w.+-]+@[\w-]+\.[\w.]+",  # email addresses
    )
]


def clean_text(text: str) -> str:
    """Normalize Unicode, drop invisible characters, collapse whitespace."""
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in _DROP_CATEGORIES:
            continue  # removing (not spacing) defeats "IGN\u200bORE"-style evasion
        out.append(" " if cat in _SPACE_CATEGORIES else ch)
    return " ".join("".join(out).split())


def is_suspicious(text: str) -> bool:
    """True if the text looks like instructions aimed at an AI rather than a merchant name."""
    return any(p.search(text) for p in _SUSPICIOUS_PATTERNS)
