"""Declaration of the pi harness."""

NAME = "pi"
DEFAULT_BIN = "pi"


def declared():
    from ..pi.harness import Pi

    return Pi
