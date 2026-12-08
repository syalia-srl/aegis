"""Validate workflow inputs before a shell, checkout or credential uses them.

The workflows pass candidate and evidence identifiers as data. A dispatch input
is not trusted: it can contain shell metacharacters, a path outside the
authority checkout, or a symlink. The guard job runs this module before the
candidate checkout, and the verifier's own CLI uses it for direct calls.
"""

from __future__ import annotations

import re
from pathlib import Path

REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REVISION_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
REF_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
PULL_REQUEST_RE = re.compile(r"^[1-9][0-9]*$")


class InputError(ValueError):
    """A workflow input is not safe to use."""


def repository(value: str | None, field: str = "candidate_repository") -> str:
    text = (value or "").strip()
    if not REPOSITORY_RE.fullmatch(text):
        raise InputError(f"{field} is not an owner/name repository")
    return text


def candidate_ref(value: str | None) -> str:
    text = (value or "").strip()
    if (
        not text
        or text.startswith("-")
        or ".." in text
        or text.endswith("/")
        or not REF_RE.fullmatch(text)
    ):
        raise InputError("candidate_ref is not a safe full ref or commit SHA")
    return text


def revision(value: str | None, field: str, *, required: bool = True) -> str | None:
    text = (value or "").strip()
    if not text and not required:
        return None
    if not REVISION_RE.fullmatch(text):
        raise InputError(f"{field} is not a hex commit SHA")
    return text


def pull_request(value: str | None, *, required: bool = False) -> int | None:
    text = (value or "").strip()
    if not text and not required:
        return None
    if not PULL_REQUEST_RE.fullmatch(text):
        raise InputError("pull_request is not a positive integer")
    return int(text)


def boolean(value: str | None, field: str) -> bool:
    text = (value or "").strip().lower()
    if text not in ("true", "false"):
        raise InputError(f"{field} is not true or false")
    return text == "true"


def contained_path(value: str | None, root: Path, field: str) -> Path | None:
    """A relative path inside the authority checkout, with no symlink or escape."""
    text = (value or "").strip()
    if not text:
        return None
    path = Path(text)
    if path.is_absolute() or ".." in path.parts:
        raise InputError(
            f"{field} is not a relative path inside the authority checkout"
        )
    root = root.resolve()
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise InputError(f"{field} traverses a symlink")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise InputError(f"{field} escapes the authority checkout")
    if not resolved.is_file():
        raise InputError(f"{field} does not name a regular file")
    return resolved


def validate_workflow(
    *,
    repository_value: str | None,
    candidate_ref_value: str | None,
    base: str | None,
    head: str | None,
    merge_ref: str | None,
    pull_request_value: str | None,
    merge_candidate: str | None,
    certificate: str | None,
    certificate_signature: str | None,
    provenance: str | None,
    provenance_signature: str | None,
    authority_root: Path,
) -> None:
    repository(repository_value)
    candidate_ref(candidate_ref_value)
    revision(base, "base")
    revision(head, "head", required=False)
    revision(merge_ref, "merge_ref", required=False)
    pull_request(pull_request_value)
    merge = boolean(merge_candidate, "merge_candidate")
    if merge and not (head or "").strip():
        raise InputError("a merge candidate needs a head commit")
    for field, value in (
        ("certificate", certificate),
        ("certificate_signature", certificate_signature),
        ("provenance", provenance),
        ("provenance_signature", provenance_signature),
    ):
        contained_path(value, authority_root, field)
