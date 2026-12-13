"""Declarations of the built-in web harnesses."""

DEFAULT_BIN = ""


def declared():
    from ..web_agent.providers import PROVIDERS

    return PROVIDERS
