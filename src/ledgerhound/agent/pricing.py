"""Cost per model call, computed from token counts. Prices change: re-check the Anthropic pricing page."""

from __future__ import annotations

from decimal import Decimal

MTOK = Decimal(1_000_000)

# USD per million tokens: (input, output). Checked against platform.claude.com pricing, Dec 2026.
PRICES = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),  # prompts up to 100K tokens
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
}
HAIKU_LONG_PROMPT = (Decimal("0.50"), Decimal("2.50"))  # Haiku 5.5 prompts over 100K tokens
HAIKU_THRESHOLD = 100_000


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    """Cost of ONE request. Returns None for models without a known price (e.g. local)."""
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    if model == "claude-haiku-5-5" and input_tokens > HAIKU_THRESHOLD:
        price_in, price_out = HAIKU_LONG_PROMPT
    return (Decimal(input_tokens) * price_in + Decimal(output_tokens) * price_out) / MTOK
