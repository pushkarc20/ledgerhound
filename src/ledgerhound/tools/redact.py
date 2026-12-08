"""Last-line redaction for anything that could leave the machine.

Tool outputs are already minimized (no descriptions, no card numbers). This is
an independent safety net: it walks a result and masks personal-data patterns
inside free text, while leaving well-formed structured values (money, dates,
transaction and finding ids, percentages) untouched so numbers stay exact.
Full NER-based redaction (e.g. Presidio) is a documented stretch goal.
"""

from __future__ import annotations

import re
from typing import Any

# Values with these exact shapes are structured data, not free text.
_SAFE_VALUE = re.compile(
    r"^(-?\d+\.\d{1,2}"  # money "15.49", "-2450.00"; percent "16.1"
    r"|\d{4}-\d{2}(-\d{2})?"  # "2026-03" or "2026-03-05"
    r"|t\d{4,6}"  # transaction id
    r"|[a-z]{3}-\d{3})$"  # finding id "rec-001"
)

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"\b(ZELLE|VENMO|CASH ?APP|PAYPAL)\s+(TO|FROM)\s+[A-Z][A-Z.' -]*?(?=\s+(CONF|REF|ID)\b|\s*$)", re.IGNORECASE), r"\1 \2 [NAME]"),
    (re.compile(r"X{2,}[-\s]?X{2,}[-\s]?X{2,}[-\s]?\d{4}", re.IGNORECASE), "[CARD]"),
    (re.compile(r"\b(?:\d[ -]?){12,19}\b"), "[CARD]"),
    (re.compile(r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\d{6,}"), "[NUM]"),  # account/reference numbers; leaves years and amounts intact
]


def redact_text(text: str) -> str:
    """Mask personal-data patterns in free text."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_value(value: Any) -> Any:
    """Recursively redact strings in a JSON-like structure. Keys, numbers, and safe shapes are kept."""
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    if isinstance(value, str) and not _SAFE_VALUE.match(value):
        return redact_text(value)
    return value
