"""Deterministic, rule-based merchant normalization and categorization.

Rules are ordered and the first match wins. The model never sees raw
description text, only a canonical merchant name from this allowlist (or
UNKNOWN MERCHANT) and a category from CATEGORIES.

Known limitation: these rules were written against the synthetic merchant
catalog, so accuracy on the sample data overstates real-world accuracy.
"""

from __future__ import annotations

import re

from ..models import CATEGORIES, UNKNOWN_MERCHANT

# (regex on cleaned description, canonical merchant, category)
MERCHANT_RULES = [
    (r"TRADER JOE'?S", "TRADER JOE'S", "Groceries"),
    (r"\bSAFEWAY\b", "SAFEWAY", "Groceries"),
    (r"WHOLEFDS|WHOLE FOODS", "WHOLE FOODS", "Groceries"),
    (r"BLUE BOTTLE", "BLUE BOTTLE COFFEE", "Dining"),
    (r"\bCHIPOTLE\b", "CHIPOTLE", "Dining"),
    (r"DOORDASH|^DD \*", "DOORDASH", "Dining"),
    (r"\bSHELL\b", "SHELL", "Transport"),
    (r"^UBER\b", "UBER", "Transport"),
    (r"AMZN|AMAZON", "AMAZON", "Shopping"),
    (r"^TARGET\b", "TARGET", "Shopping"),
    (r"BEST BUY", "BEST BUY", "Shopping"),
    (r"^CVS\b", "CVS PHARMACY", "Health"),
    (r"NETFLIX", "NETFLIX", "Subscriptions"),
    (r"SPOTIFY", "SPOTIFY", "Subscriptions"),
    (r"APPLE\.COM/BILL", "APPLE ICLOUD", "Subscriptions"),
    (r"PLANET FITNESS", "PLANET FITNESS", "Subscriptions"),
    (r"NYTIMES", "NEW YORK TIMES", "Subscriptions"),
    (r"\bADOBE\b", "ADOBE", "Subscriptions"),
    (r"PGANDE|PG&E", "PG&E", "Utilities"),
    (r"COMCAST|XFINITY", "COMCAST XFINITY", "Utilities"),
    (r"OAKWOOD APTS", "OAKWOOD APTS", "Housing"),
    (r"ACME CORP PAYROLL", "ACME CORP PAYROLL", "Income"),
    (r"^ZELLE\b", "ZELLE", "Transfers"),
]

# Fallback when no merchant matches: category only, merchant stays unknown.
KEYWORD_RULES = [
    (r"PAYROLL|DIRECT DEP", "Income"),
    (r"CAFE|COFFEE|RESTAURANT|PIZZA|GRILL", "Dining"),
    (r"GROCERY|MARKET", "Groceries"),
    (r"\bRENT\b", "Housing"),
    (r"ZELLE|VENMO", "Transfers"),
]

_MERCHANTS = [(re.compile(p, re.IGNORECASE), m, c) for p, m, c in MERCHANT_RULES]
_KEYWORDS = [(re.compile(p, re.IGNORECASE), c) for p, c in KEYWORD_RULES]
assert all(c in CATEGORIES for _, _, c in MERCHANT_RULES + [(None, None, c) for _, c in KEYWORD_RULES])


def classify(description: str) -> tuple[str, str]:
    """Return (canonical merchant, category) for a cleaned description."""
    for rx, merchant, category in _MERCHANTS:
        if rx.search(description):
            return merchant, category
    for rx, category in _KEYWORDS:
        if rx.search(description):
            return UNKNOWN_MERCHANT, category
    return UNKNOWN_MERCHANT, "Uncategorized"


def merchant_key(description: str, merchant: str) -> str:
    """Grouping key for detectors, so unknown merchants can still be grouped. Local only."""
    if merchant != UNKNOWN_MERCHANT:
        return merchant
    words = re.sub(r"[^A-Z ]", " ", description.upper()).split()
    return " ".join(words[:3]) or UNKNOWN_MERCHANT
