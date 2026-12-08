"""Who implemented a candidate, including trailers and signed commits.

A reviewer certificate whose principal is an email is not enough: the same
person can appear as an author, a committer, a ``Co-authored-by`` trailer, or
under a different display name. This module collects every form git records and
returns normalized tokens, plus the fingerprints of any signed commits, so the
verifier can refuse an overlapping identity and a key that also signed the
change.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

TRAILER_RE = re.compile(
    r"^(?:Co-authored-by|Co-Authored-By|Signed-off-by|Signed-Off-By|"
    r"Reviewed-by|Reviewed-By|Author):\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
EMAIL_RE = re.compile(r"<([^>]+)>")
KEY_RE = re.compile(r"(SHA256:[A-Za-z0-9+/=]+|\b[0-9A-F]{16,40}\b)")


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    return result.stdout if result.returncode == 0 else ""


def identity_tokens(values: list[str] | set[str]) -> set[str]:
    """Normalized forms that mean the same person across git records.

    Emails, local parts, GitHub noreply usernames, display names and the words
    of a display name are all tokens. A token shorter than three characters is
    ignored so ``a`` or ``ci`` cannot collide by accident.
    """
    tokens: set[str] = set()
    for raw in values:
        value = str(raw).strip().lower()
        if not value:
            continue
        tokens.add(value)
        email_match = EMAIL_RE.search(value)
        email = email_match.group(1) if email_match else (value if "@" in value else "")
        if email:
            tokens.add(email)
            local = email.split("@", 1)[0]
            if local:
                tokens.add(local)
                if local.split("+", 1)[-1]:
                    tokens.add(local.split("+", 1)[-1])
        name = EMAIL_RE.sub("", value).strip(" <>")
        if name:
            # The full display name, not its words: two unrelated reviewers can
            # share a surname, and a surname is not an identity.
            tokens.add(name)
        # A GitHub noreply address carries the account after the plus sign.
        if "@users.noreply.github.com" in value and "+" in value:
            tokens.add(value.split("+", 1)[1].split("@", 1)[0])
    return {token for token in tokens if len(token) >= 3}


def collect(
    root: Path, base: str | None, head: str, extra: list[str] | None = None
) -> set[str]:
    """Every identity form git recorded between base and head, plus extras."""
    values: list[str] = list(extra or [])
    if base:
        text = _git(
            root,
            "log",
            f"{base}..{head}",
            "--format=%an%x00%ae%x00%cn%x00%ce%x00%B%x1e",
        )
        for record in text.split("\x1e"):
            fields = record.strip("\n").split("\x00")
            if len(fields) < 4:
                continue
            values.extend(fields[:4])
            # The body is fields[4:], joined because a body may contain NUL-free
            # text with its own newlines.
            body = "\x00".join(fields[4:])
            values.extend(match.group(1) for match in TRAILER_RE.finditer(body))
    return identity_tokens(values)


def signed_commit_keys(root: Path, base: str | None, head: str) -> set[str]:
    """Fingerprints of keys that verifiably signed commits in the range.

    Only a signature this checkout can verify (``git verify-commit`` exits 0)
    counts, and a merge commit is skipped: a forge signs the merge it creates,
    and that provider signature is not the implementer's identity. A cosmetic
    signed-only commit therefore buys nothing; an implementer's authenticated
    name comes from the authors and trailers ``collect`` reads.
    """
    if not base:
        return set()
    keys: set[str] = set()
    for line in _git(root, "log", "--format=%H %P", f"{base}..{head}").splitlines():
        fields = line.split()
        if not fields or len(fields) > 2:
            continue  # a merge commit's signature is its provider's, not a person's
        commit = fields[0]
        # verify-commit writes the signature diagnostics, including the key
        # fingerprint, to stderr. _git keeps stdout only on success, so this one
        # reads both streams.
        result = subprocess.run(
            ["git", "-C", str(root), "verify-commit", "--raw", commit],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            continue  # unsigned, a forged signature, or a key this checkout lacks
        keys.update(KEY_RE.findall(result.stdout + result.stderr))
    return keys
