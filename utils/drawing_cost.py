"""OpenAI usage and cost tracking for Review Drawing."""

from __future__ import annotations

from typing import Any

# USD per 1M tokens: (input, cached input, output). Source: developers.openai.com/api/docs/pricing
# (standard tier, short context). Requests over 272K input tokens cost 2x input and 1.5x output.
MODEL_PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.2-astra": (8.00, 0.40, 40.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6-astra": (10.00, 1.00, 50.00),
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-sol": (2.00, 0.20, 10.00),
    "gpt-6-luna": (0.10, 0.01, 0.50),
}
LONG_CONTEXT_TOKENS = 272_000


def usage_from_response(response: Any) -> tuple[int, int, int]:
    """(input tokens, cached input tokens, output tokens) from a Responses API object."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0, 0, 0
    details = getattr(usage, "input_tokens_details", None)
    return (
        int(getattr(usage, "input_tokens", 0) or 0),
        int(getattr(details, "cached_tokens", 0) or 0) if details else 0,
        int(getattr(usage, "output_tokens", 0) or 0),
    )


def estimate_cost(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> float:
    """Dollar cost for one call; 0.0 when the model has no known price."""
    prices = MODEL_PRICES.get(model)
    if prices is None:
        return 0.0
    price_in, price_cached, price_out = prices
    long_context = input_tokens > LONG_CONTEXT_TOKENS
    in_factor, out_factor = (2.0, 1.5) if long_context else (1.0, 1.0)
    fresh = max(0, input_tokens - cached_tokens)
    return (
        fresh * price_in * in_factor + cached_tokens * price_cached * in_factor + output_tokens * price_out * out_factor
    ) / 1_000_000


def record_usage(document_id: str | None, purpose: str, model: str, usage: tuple[int, int, int]) -> float:
    """Persist one call's usage in Neon and return its estimated cost."""
    from utils.drawing_store import save_usage

    cost = estimate_cost(model, *usage)
    save_usage(document_id, purpose, model, usage[0], usage[1], usage[2], cost)
    return cost
