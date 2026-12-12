"""The constitution's article inventory.

The constitution is data. This module reads it as such and refuses anything it
does not recognize: a missing article, a duplicate, an article ID outside the
declared schema, or a heading the schema does not know. Each mechanically
verifiable article has a check in ``checks.py``; the rest are the reviewer's
judgment, and the split is written here so a missing command cannot hide.

Nothing here executes repository code. It reads bytes and compares text.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

# The obligations of the constitution. A candidate may change
# their text only through a signed transition (AUTH-1); it may not add, drop or
# rename one silently.
ARTICLE_IDS: tuple[str, ...] = (
    "AUTH-1",
    "AUTH-2",
    "VERIFY-1",
    "VERIFY-2",
    "VERIFY-3",
    "VERIFY-4",
    "HARNESS-1",
    "HARNESS-2",
    "HARNESS-3",
    "HARNESS-4",
    "SCOPE-1",
    "SCOPE-2",
)

ARTICLE_TITLES: dict[str, str] = {
    "AUTH-1": "Maintainer authorization",
    "AUTH-2": "Trusted authority",
    "VERIFY-1": "Admission and publication",
    "VERIFY-2": "Mechanical verification",
    "VERIFY-3": "Independent judgment",
    "VERIFY-4": "Challenging a verifier",
    "HARNESS-1": "Source of provider information",
    "HARNESS-2": "Authentication",
    "HARNESS-3": "Terms of use",
    "HARNESS-4": "Release compatibility",
    "SCOPE-1": "Users",
    "SCOPE-2": "Quotas",
}

# Articles that answer to a reproducible command, ``verify-article <ID>``.
MECHANICAL_ARTICLES: tuple[str, ...] = (
    "AUTH-1",
    "AUTH-2",
    "VERIFY-2",
    "HARNESS-1",
    "HARNESS-2",
    "HARNESS-4",
    "SCOPE-1",
    "SCOPE-2",
)

# Articles no command in this tree can decide: the gate verifies the artifact,
# and the reviewer judges the text it covers.
JUDGMENT_ARTICLES: tuple[str, ...] = (
    "VERIFY-1",
    "VERIFY-3",
    "VERIFY-4",
    "HARNESS-3",
)

ARTICLE_RE = re.compile(
    r"^\*\*(?P<id>[A-Z][A-Z0-9]*-\d+)\.\s+(?P<title>[^*\n]+?)\.\*\*",
    re.MULTILINE,
)


class ConstitutionError(ValueError):
    """The candidate constitution cannot be inventoried safely."""


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    body: str
    sha256: str


@dataclass
class Inventory:
    articles: dict[str, Article]
    sha256: str
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def ids(self) -> tuple[str, ...]:
        return tuple(self.articles)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse(text: str) -> Inventory:
    """Read every article and refuse an inventory the schema does not explain."""
    errors: list[str] = []
    matches = list(ARTICLE_RE.finditer(text))
    seen: dict[str, Article] = {}
    for index, match in enumerate(matches):
        article_id = match.group("id")
        title = " ".join(match.group("title").split())
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if article_id in seen:
            errors.append(f"{article_id} appears more than once")
            continue
        if article_id not in ARTICLE_IDS:
            errors.append(f"{article_id} is not an article this verifier recognizes")
            continue
        expected = ARTICLE_TITLES[article_id]
        if title != expected:
            errors.append(
                f"{article_id} title is {title!r}, expected {expected!r}; "
                "a rename needs a schema version, not a silent transition"
            )
        if not body:
            errors.append(f"{article_id} has no obligation text")
        seen[article_id] = Article(
            id=article_id,
            title=title,
            body=body,
            sha256=digest(body.encode()),
        )
    missing = [article_id for article_id in ARTICLE_IDS if article_id not in seen]
    if missing:
        errors.append("missing articles: " + ", ".join(missing))
    return Inventory(
        articles={key: seen[key] for key in ARTICLE_IDS if key in seen},
        sha256=digest(text.encode()),
        errors=errors,
    )


def parse_bytes(data: bytes) -> Inventory:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConstitutionError(f"CONSTITUTION.md is not UTF-8: {exc}") from exc
    return parse(text)


def read_inventory(path: Path) -> Inventory:
    return parse_bytes(path.read_bytes())
