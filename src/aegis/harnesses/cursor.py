"""Declaration of the Cursor harness."""

NAME = "cursor"
DEFAULT_BIN = "cursor-agent"


def declared():
    from ..cursor.harness import Cursor

    return Cursor
