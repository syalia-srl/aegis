"""Cursor counterfactual prices, from the Claude and OpenAI tables."""

from __future__ import annotations

from ...usage.prices import Prices
from ..claude.prices import prices_for
from ..codex.prices import OPENAI


def cursor_prices_for(model: str | None) -> Prices | None:
    """API list prices for the model under a Cursor session, or None.

    Counterfactual (#1132): Cursor's plan does not bill per token. This is
    what the same tokens would cost at the provider's API (Claude table, or
    OpenAI when the id is ``openai/…`` / a bare ``gpt-…``). Unknown ids stay
    unpriced rather than guessing another model's rate.
    """
    if not model:
        return None
    if p := prices_for(model):
        return p
    short = model.split("[", 1)[0].strip().lower()
    if short.startswith("gpt-"):
        short = f"openai/{short}"
    provider, _, model_id = short.partition("/")
    return OPENAI.get(model_id) if provider == "openai" else None
