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


# Prompt caching (5-minute cache): writes cost 1.25x base input; hits cost 0.1x (Haiku) or 0.05x (Sonnet, Opus).
CACHE_WRITE_MULT = Decimal("1.25")
CACHE_HIT_MULT = {
    "claude-haiku-5-5": Decimal("0.1"),
    "claude-sonnet-5-5": Decimal("0.05"),
    "claude-opus-5-5": Decimal("0.05"),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int,
             cache_write_tokens: int = 0, cache_read_tokens: int = 0) -> Decimal | None:
    """Cost of ONE request. Returns None for models without a known price (e.g. local).

    input_tokens are the uncached input tokens; cached reads and writes are billed separately.
    Haiku 5.5's long-prompt tier is decided by the whole prompt, cached parts included.
    """
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    if model == "claude-haiku-5-5" and input_tokens + cache_write_tokens + cache_read_tokens > HAIKU_THRESHOLD:
        price_in, price_out = HAIKU_LONG_PROMPT
    total = (
        Decimal(input_tokens) * price_in
        + Decimal(cache_write_tokens) * price_in * CACHE_WRITE_MULT
        + Decimal(cache_read_tokens) * price_in * CACHE_HIT_MULT[model]
        + Decimal(output_tokens) * price_out
    )
    return total / MTOK
