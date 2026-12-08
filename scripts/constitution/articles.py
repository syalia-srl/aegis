"""The constitution's article inventory and its applicability.

The constitution is data. This module reads it as such and refuses anything it
does not recognize: a missing article, a duplicate, an article ID outside the
declared schema, or a heading the schema does not know. Applicability is a small
table rather than a heuristic, so an admission verdict can say why an article
was not evaluated instead of guessing.

Nothing here executes repository code. It reads bytes and compares paths.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

# The eleven obligations of the initial constitution. A candidate may change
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
    "SCOPE-1",
    "SCOPE-2",
)

ARTICLE_TITLES: dict[str, str] = {
    "AUTH-1": "Maintainer signature",
    "AUTH-2": "Trusted authority",
    "VERIFY-1": "Admission and publication",
    "VERIFY-2": "Mechanical verification",
    "VERIFY-3": "Independent judgment",
    "VERIFY-4": "Challenging a verifier",
    "HARNESS-1": "Source of provider information",
    "HARNESS-2": "Authentication",
    "HARNESS-3": "Terms of use",
    "SCOPE-1": "Users",
    "SCOPE-2": "Quotas",
}

ARTICLE_RE = re.compile(
    r"^\*\*(?P<id>[A-Z][A-Z0-9]*-\d+)\.\s+(?P<title>[^*\n]+?)\.\*\*",
    re.MULTILINE,
)

# Paths that carry provider integration. A change under one of them makes the
# harness articles applicable; nothing else does.
HARNESS_PATHS: tuple[str, ...] = (
    "src/aegis/claude/*",
    "src/aegis/codex/*",
    "src/aegis/cursor/*",
    "src/aegis/opencode/*",
    "src/aegis/pi/*",
    "src/aegis/web_agent/*",
    "src/aegis/quota/*",
    "src/aegis/quota_gate.py",
    "src/aegis/harness.py",
    "src/aegis/harness_versions.py",
    "src/aegis/signin/*",
    "src/aegis/data/models.json",
    "src/aegis/data/sign-in.toml",
    "src/aegis/data/tested-harnesses.toml",
)

# Paths that assign sessions to identities or manage more than one quota. The
# scope articles reject a change that reintroduces either capability.
SCOPE_IDENTITY_PATHS: tuple[str, ...] = (
    "src/aegis/users.py",
    "src/aegis/as_user.py",
    "src/aegis/multiuser.py",
    "src/aegis/member_view.py",
    "src/aegis/tokens.py",
    "src/aegis/session.py",
    "src/aegis/app.py",
)
SCOPE_QUOTA_PATHS: tuple[str, ...] = (
    "src/aegis/quota/*",
    "src/aegis/quota_gate.py",
    "src/aegis/scopes.py",
    "src/aegis/budgets.py",
    "src/aegis/config.py",
    # The cascade decides whether a failed turn or an automatic retry moves to
    # another model, and its inputs are the agent's models and the session,
    # app and workflow that carry the decision.
    "src/aegis/cascade.py",
    "src/aegis/agents.py",
    "src/aegis/session.py",
    "src/aegis/app.py",
    "src/aegis/workflows.py",
    "src/aegis/workflow_log.py",
    "tests/test_scope2_cascade.py",
    "tests/test_scope2_workflow.py",
    "tests/test_cascade.py",
)

# Paths whose change means the verifier itself, its inputs or the guarantees it
# observes changed. VERIFY-4 then asks for a permitted and a violating case on
# the final candidate.
CHECKER_PATHS: tuple[str, ...] = (
    "scripts/constitution/*",
    "tests/test_constitution*.py",
    # The SCOPE-2 check is behavioral: these are the code it observes and the
    # cases it runs, so a change to any of them needs a permitted case, a
    # deliberate violation and a discovery case on the final candidate.
    "tests/test_scope2_cascade.py",
    "tests/test_scope2_workflow.py",
    "tests/test_cascade.py",
    "src/aegis/cascade.py",
    "src/aegis/app.py",
    "src/aegis/session.py",
    "src/aegis/workflows.py",
    "src/aegis/workflow_log.py",
    ".constitution/*",
    ".github/workflows/constitution*.yml",
    ".github/workflows/release.yml",
    ".github/workflows/pages.yml",
    "scripts/constitution*",
)

# Enforcement definitions a candidate must not be able to relax on its own.
# AUTH-2 compares these to the base revision.
ENFORCEMENT_PATHS: tuple[str, ...] = (
    ".constitution/authority/*",
    ".github/workflows/constitution*.yml",
    ".github/workflows/release.yml",
    ".github/workflows/pages.yml",
    "scripts/constitution/*",
    "scripts/constitution*",
)

# Articles whose check is about a population: a required member can disappear
# from the observed inputs, so VERIFY-4 asks for a discovery case too.
POPULATION_ARTICLES: tuple[str, ...] = ("VERIFY-3", "VERIFY-4", "SCOPE-2")

# How each article applies. ``always`` means every admission; ``constitution``
# only when CONSTITUTION.md moved; ``harness``/``identity``/``quota``/``checker``
# only when a path in the matching set moved; ``judgment`` only when one of the
# articles that needs a signed certificate is applicable.
ADMISSION_APPLICABILITY: dict[str, str] = {
    "AUTH-1": "constitution",
    "AUTH-2": "always",
    "VERIFY-1": "always",
    "VERIFY-2": "always",
    "VERIFY-3": "judgment",
    "VERIFY-4": "checker",
    "HARNESS-1": "harness",
    "HARNESS-2": "harness",
    "HARNESS-3": "harness",
    "SCOPE-1": "identity",
    "SCOPE-2": "quota",
}

# A published artifact contains every shipped adapter and every scope decision,
# so the harness and scope articles apply to every publication. Publication
# applicability does not depend on what the release touched.
PUBLICATION_APPLICABILITY: dict[str, str] = {
    "AUTH-1": "never",
    "AUTH-2": "never",
    "VERIFY-1": "always",
    "VERIFY-2": "always",
    "VERIFY-3": "always",
    "VERIFY-4": "always",
    "HARNESS-1": "always",
    "HARNESS-2": "always",
    "HARNESS-3": "always",
    "SCOPE-1": "always",
    "SCOPE-2": "always",
}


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
    warnings: list[str] = field(default_factory=list)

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


def changed_paths(root: Path, base: str | None, head: str = "HEAD") -> list[str]:
    """Paths differing between two git revisions, without a checked-out base."""
    if not base:
        return []
    import subprocess

    result = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", f"{base}...{head}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ConstitutionError(
            "cannot diff base and candidate: " + (result.stderr.strip() or "git failed")
        )
    return [line for line in result.stdout.splitlines() if line]


def matches(paths: list[str], patterns: tuple[str, ...]) -> list[str]:
    return [path for path in paths if any(fnmatch.fnmatch(path, p) for p in patterns)]


def applicable(
    article_id: str,
    event: str,
    paths: list[str],
    *,
    base_has_constitution: bool = True,
) -> tuple[bool, str]:
    """Whether an article applies, and a sentence a reviewer can check.

    An admission that adopts the constitution, or that changes the verifier or
    an input the verifier observes, has no unchanged baseline to argue from:
    the guarantees themselves are being established or redefined. Every article
    is therefore evaluated explicitly. A path table cannot say "no harness path
    moved" when the thing that decides harness relevance moved.
    """
    table = (
        ADMISSION_APPLICABILITY if event == "admission" else PUBLICATION_APPLICABILITY
    )
    rule = table[article_id]
    if rule == "never":
        return False, f"{article_id} does not apply to {event}"
    if not base_has_constitution:
        return (
            True,
            "the initial constitution is being adopted; every guarantee is "
            "evaluated explicitly",
        )
    if event == "admission" and matches(paths, CHECKER_PATHS):
        return (
            True,
            "the verifier, an enforcement input or a guarantee it observes moved; "
            "every guarantee is evaluated explicitly",
        )
    if rule == "always":
        return True, f"{article_id} applies to every {event}"
    if rule == "constitution":
        if not base_has_constitution:
            return True, "the initial constitution is being adopted"
        if any(path == "CONSTITUTION.md" for path in paths):
            return True, "CONSTITUTION.md moved in this candidate"
        return False, "CONSTITUTION.md did not move"
    if rule == "judgment":
        harness = applicable(
            "HARNESS-3", event, paths, base_has_constitution=base_has_constitution
        )[0]
        return harness, (
            "a judgment certificate is required because HARNESS-3 applies"
            if harness
            else "no article requiring independent judgment applies"
        )
    patterns = {
        "harness": HARNESS_PATHS,
        "identity": SCOPE_IDENTITY_PATHS,
        "quota": SCOPE_QUOTA_PATHS,
        "checker": CHECKER_PATHS,
    }[rule]
    hits = matches(paths, patterns)
    if hits:
        return True, f"{rule} paths moved: " + ", ".join(hits[:6])
    return False, f"no {rule} path moved"


def required_articles(
    event: str, paths: list[str], *, base_has_constitution: bool
) -> dict[str, str]:
    out: dict[str, str] = {}
    for article_id in ARTICLE_IDS:
        on, reason = applicable(
            article_id, event, paths, base_has_constitution=base_has_constitution
        )
        if on:
            out[article_id] = reason
    return out
