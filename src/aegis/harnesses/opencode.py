"""Declaration of the OpenCode harness."""

NAME = "opencode"
DEFAULT_BIN = "opencode"


def declared():
    from ..opencode.harness import OpenCode

    return OpenCode
