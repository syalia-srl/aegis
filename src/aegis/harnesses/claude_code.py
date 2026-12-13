"""Declaration of the Claude Code harness."""

NAME = "claude-code"
DEFAULT_BIN = "claude"


def declared():
    from ..claude.harness import ClaudeCode

    return ClaudeCode
