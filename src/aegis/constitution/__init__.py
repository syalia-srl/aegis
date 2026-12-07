"""Constitutional admission and publication verification for aegis.

The package reads ``CONSTITUTION.md`` as data, verifies the maintainer's signed
transition, evaluates each applicable article, authenticates independent review
certificates, and binds a publisher to the exact artifact bytes. It is tooling,
not an agent capability: no tool is registered from here.
"""

from . import admission, articles, checks, publishing, rehearsal, signatures, verdicts

__all__ = [
    "admission",
    "articles",
    "checks",
    "publishing",
    "rehearsal",
    "signatures",
    "verdicts",
]
