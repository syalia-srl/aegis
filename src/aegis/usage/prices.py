"""The shared price value. Each harness owns its own price table."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

_M = Decimal(1_000_000)


@dataclass(frozen=True)
class Prices:
    input: Decimal
    output: Decimal
    cache_write_5m: Decimal
    cache_write_1h: Decimal
    cache_read: Decimal

    def cost(
        self, *, inp: int, out: int, cc5: int, cc1: int, cache_read: int
    ) -> Decimal:
        """USD for one call's tokens."""
        return (
            inp * self.input
            + out * self.output
            + cc5 * self.cache_write_5m
            + cc1 * self.cache_write_1h
            + cache_read * self.cache_read
        ) / _M
