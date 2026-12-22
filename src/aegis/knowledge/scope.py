"""The ``knowledge:`` block of an agent: which of its skills and memories a
session may see in the hint, in searches and in reads (#1112 v1).

An agent's ``knowledge:`` names ``skills`` and ``memories`` as ``allow`` or
``deny`` over glob patterns, plus ``hint`` to switch the ``may be relevant``
block off. Each session uses its own agent's block: no inheritance, no meet
with its starter's, and old spawn records without it read as unrestricted.

Patterns are compared with :func:`fnmatch.fnmatchcase` over the full item
name. A pattern that matches nothing is not an error.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Literal, cast

_OK = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-_*?[]!")

Mode = Literal["allow", "deny"]


def _valid_pattern(pattern: str) -> bool:
    return bool(pattern) and all(c in _OK for c in pattern)


@dataclass(frozen=True)
class Selector:
    """``allow`` or ``deny`` over glob patterns; ``matches`` names what passes."""

    mode: Mode
    patterns: tuple[str, ...] = field(default_factory=tuple)

    def matches(self, name: str) -> bool:
        """True when ``name`` is in scope: any pattern hits under allow, none
        under deny. ``deny: []`` lets everything through; ``allow: []`` none."""
        hit = any(fnmatchcase(name, p) for p in self.patterns)
        return hit if self.mode == "allow" else not hit


@dataclass(frozen=True)
class KnowledgeScope:
    """An agent's ``knowledge:``. None of it set means no restriction."""

    hint: bool = True
    skills: Selector | None = None
    memories: Selector | None = None

    @property
    def any(self) -> bool:
        return self.hint and self.skills is None and self.memories is None

    def record(self) -> dict:
        """The JSON-friendly form a spawn record keeps; ``{}`` unrestricted."""
        if self.any:
            return {}
        out: dict = {}
        if not self.hint:
            out["hint"] = False
        if self.skills is not None:
            out["skills"] = {self.skills.mode: list(self.skills.patterns)}
        if self.memories is not None:
            out["memories"] = {self.memories.mode: list(self.memories.patterns)}
        return out

    @classmethod
    def from_record(cls, d: dict | None) -> "KnowledgeScope":
        """A scope read back from a spawn record; missing means unrestricted."""
        return parse(d if isinstance(d, dict) else None)[0]


def parse(raw: Any, where: str = "knowledge") -> tuple[KnowledgeScope, str | None]:
    """An agent's ``knowledge:`` block, or the error that stops the agent.

    ``where`` names the config route used in error messages, e.g.
    ``agents.operador.knowledge``.
    """
    if raw is None:
        return KnowledgeScope(), None
    if not isinstance(raw, dict):
        return KnowledgeScope(), f"{where} must be a map of hint, skills and memories"
    extra = [k for k in raw if k not in ("hint", "skills", "memories")]
    if extra:
        parts = []
        for k in extra:
            if k == "know_how":
                parts.append(
                    f"{k} is reserved for upstream issue #1112, not supported yet"
                )
            else:
                parts.append(f"{where} does not take {k!r}")
        return KnowledgeScope(), "; ".join(parts)
    hint = raw.get("hint", True)
    if not isinstance(hint, bool):
        return KnowledgeScope(), (
            f"{where}.hint must be true or false, not {type(hint).__name__}"
        )
    skills, err = _selector(raw.get("skills"), f"{where}.skills", allow_bare=True)
    if err:
        return KnowledgeScope(), err
    memories, err = _selector(
        raw.get("memories"), f"{where}.memories", allow_bare=False
    )
    if err:
        return KnowledgeScope(), err
    return KnowledgeScope(hint=hint, skills=skills, memories=memories), None


def _selector(
    raw: Any, where: str, *, allow_bare: bool
) -> tuple[Selector | None, str | None]:
    if raw is None:
        return None, None
    if raw == "none":
        return Selector("allow"), None
    if isinstance(raw, list):
        if not allow_bare:
            return (
                None,
                f"{where} is a list; memory lists are tags in #1112; use allow or deny",
            )
        return _list_selector("allow", raw, where)
    if isinstance(raw, dict):
        if "allow" in raw and "deny" in raw:
            return None, f"{where} takes allow or deny, not both"
        key = "allow" if "allow" in raw else "deny" if "deny" in raw else None
        if key is None:
            return None, f"{where} needs allow or deny"
        return _list_selector(key, raw[key], where)
    return None, f"{where} must be none, a list, or a map of allow or deny"


def _list_selector(
    mode: Mode, names: Any, where: str
) -> tuple[Selector | None, str | None]:
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        return None, f"{where}.{mode} must be a list of names"
    patterns: list[str] = []
    for i, p in enumerate(names):
        name = cast(str, p)
        if not _valid_pattern(name):
            return None, (
                f"{where}.{mode}[{i}] {name!r} is not a glob of lowercase, "
                "digits, - and _"
            )
        patterns.append(name)
    return Selector(mode, tuple(patterns)), None


def form(raw: Any) -> dict:
    """The block as the file writes it, for the agent's wire form; ``{}`` when
    it has none or one parse refuses."""
    if parse(raw)[1] is not None or not raw:
        return {}
    return dict(raw)


def describe(raw: Any) -> str:
    """One line for the agent's row in ``aegis doctor``; ``""`` without a
    restriction."""
    scope, err = parse(raw)
    if err or scope.any:
        return ""
    parts: list[str] = []
    if not scope.hint:
        parts.append("hint off")
    for kind, sel in (("skills", scope.skills), ("memories", scope.memories)):
        if sel is not None:
            parts.append(f"{kind} {sel.mode} {', '.join(sel.patterns) or 'none'}")
    return "; ".join(parts)


def out_of_scope(scope: KnowledgeScope | None, kind: str, name: str) -> str | None:
    """The out_of_scope message for ``name`` of ``kind`` ("skill" or "memory"),
    or None when it is in scope."""
    if scope is None or scope.any:
        return None
    sel = scope.skills if kind == "skill" else scope.memories
    if sel is None or sel.matches(name):
        return None
    what = "skill" if kind == "skill" else "memory"
    patterns = ", ".join(sel.patterns) or "none"
    return f"{what} {name} is outside this session's knowledge scope; {sel.mode} {patterns}"
