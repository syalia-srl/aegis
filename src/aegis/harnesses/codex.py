"""Declaration of the Codex harness."""

NAME = "codex"
DEFAULT_BIN = "codex"


def declared():
    from ..codex.harness import Codex

    return Codex
