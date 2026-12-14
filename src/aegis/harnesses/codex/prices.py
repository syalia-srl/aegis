"""Codex model prices: USD per million, by model id."""

from __future__ import annotations

from decimal import Decimal

from ...usage.prices import Prices

OPENAI_AS_OF = "2026-10-09"
_ZERO = Prices(Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0))


def _o(inp: str, cached: str, write: str, out: str) -> Prices:
    return Prices(
        Decimal(inp), Decimal(out), Decimal(write), Decimal(write), Decimal(cached)
    )


OPENAI: dict[str, Prices] = {
    "gpt-6-astra": _o("10", "1", "12.50", "50"),
    "gpt-6.1-sol": _o("2", "0.10", "2.50", "10"),
    "gpt-6-luna": _o("0.10", "0.01", "0.125", "0.50"),
    "gpt-5.6-sol": _o("4", "0.40", "5", "20"),
}


def codex_prices_for(model: str | None) -> Prices | None:
    """The rates for a Codex model (``provider/model``), or None."""
    if not model:
        return None
    provider, _, model_id = model.partition("/")
    if model_id.endswith(":free"):
        return _ZERO
    return OPENAI.get(model_id) if provider == "openai" else None
