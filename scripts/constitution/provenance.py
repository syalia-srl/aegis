"""Authenticated implementer provenance for one exact candidate.

The constitution requires an independent reviewer agent, not a GPG-signed
history. An unsigned commit range is not evidence that nobody can be separated
from a reviewer; it only means the candidate does not carry an implementer key.
The coordinator that dispatched the implementation, however, does keep
authenticated records of which task and session wrote which commit. This module
turns those records into a statement the maintainer signs under the already
ratified maintainer key:

    aegis-constitution-provenance/v1

The statement binds one repository, pull request and exact candidate, lists the
complete commit range with the task/session that produced each commit, and names
the reviewer task/session. The verifier accepts it only when

* the detached signature verifies under ``trust/maintainer`` as principal
  ``maintainer`` in namespace ``constitution-provenance``,
* every commit in ``git rev-list --reverse base..revision`` appears exactly
  once and no other commit appears,
* each commit names at least one session, and the declared implementer sets are
  exactly the union of the per-commit records,
* the reviewer task/session/principal/key differ from every implementer
  task/session, and
* the statement still names this exact repository, PR, base, head, merge ref,
  revision and tree.

A statement is an attestation by the trusted coordinator key. It does not make
the candidate's code trustworthy and it does not replace the reviewer
certificate; it authenticates *who implemented* the exact range so the
certificate's independence can be established without a signed commit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import signatures, verdicts

KIND = "aegis-constitution-provenance/v1"
NAMESPACE = "constitution-provenance"
PRINCIPAL = "maintainer"
MAX_AGE = timedelta(days=30)


class ProvenanceError(RuntimeError):
    """An implementer provenance statement is absent, malformed or forged."""


@dataclass(frozen=True)
class Proof:
    fingerprint: str
    digest: str
    commits: tuple[str, ...]
    implementer_tasks: tuple[str, ...]
    implementer_sessions: tuple[str, ...]
    reviewer_principal: str
    reviewer_task: str
    reviewer_session: str

    def summary(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "digest": self.digest,
            "commits": list(self.commits),
            "implementer_tasks": list(self.implementer_tasks),
            "implementer_sessions": list(self.implementer_sessions),
            "reviewer_principal": self.reviewer_principal,
            "reviewer_task": self.reviewer_task,
            "reviewer_session": self.reviewer_session,
        }


def read(path: Path) -> tuple[dict[str, Any], bytes]:
    """The parsed statement and the exact canonical bytes a signer signs.

    The file must hold exactly canonical JSON, optionally followed by one
    newline. A statement whose bytes differ from the canonical form of what was
    parsed is refused: otherwise a verifier could authenticate one document and
    consume another.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProvenanceError(f"cannot read {path}: {exc}") from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProvenanceError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ProvenanceError(f"{path} is not a JSON object")
    payload = verdicts.canonical(value)
    if raw not in (payload, payload + b"\n"):
        raise ProvenanceError(
            f"{path} is not the canonical JSON that was parsed; "
            "sign and consume the same bytes"
        )
    return value, payload


def _strings(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ProvenanceError(f"{field} is not a list of strings")
    if len(set(value)) != len(value):
        raise ProvenanceError(f"{field} repeats a value")
    return tuple(value)


def _exact(manifest: dict[str, Any], field: str, expected: object) -> None:
    if expected is None:
        return
    if manifest.get(field) != expected:
        raise ProvenanceError(
            f"provenance {field} is {manifest.get(field)!r}, candidate has {expected!r}"
        )


def verify(
    manifest: dict[str, Any],
    signature: Path,
    trust: verdicts.TrustRoot,
    *,
    repository: str,
    revision: str,
    base: str | None,
    head: str | None,
    merge_ref: str | None,
    tree: str | None,
    pull_request: int | None,
    range_commits: list[str] | tuple[str, ...],
    reviewer_principal: str | None = None,
    reviewer_fingerprint: str | None = None,
    max_age: timedelta = MAX_AGE,
) -> Proof:
    if manifest.get("kind") != KIND:
        raise ProvenanceError(f"provenance kind is {manifest.get('kind')!r}")
    _exact(manifest, "repository", repository)
    _exact(manifest, "revision", revision)
    _exact(manifest, "base", base)
    _exact(manifest, "head", head)
    _exact(manifest, "merge_ref", merge_ref)
    _exact(manifest, "tree", tree)
    _exact(manifest, "pull_request", pull_request)

    commits = manifest.get("commits")
    if not isinstance(commits, list) or not commits:
        raise ProvenanceError("provenance records no commits")
    declared_order: list[str] = []
    per_commit_tasks: set[str] = set()
    per_commit_sessions: set[str] = set()
    for index, entry in enumerate(commits):
        if not isinstance(entry, dict):
            raise ProvenanceError(f"commits[{index}] is not an object")
        sha = entry.get("sha")
        if not isinstance(sha, str) or not sha:
            raise ProvenanceError(f"commits[{index}] names no sha")
        declared_order.append(sha)
        tasks = _strings(entry.get("tasks", []), f"commits[{index}].tasks")
        sessions = _strings(entry.get("sessions", []), f"commits[{index}].sessions")
        if not sessions:
            raise ProvenanceError(
                f"commits[{index}] names no implementing task or session"
            )
        per_commit_tasks.update(tasks)
        per_commit_sessions.update(sessions)
    expected_order = [str(sha) for sha in range_commits]
    if declared_order != expected_order:
        raise ProvenanceError(
            "provenance commits do not equal the exact range "
            f"{base}..{revision}: declared {len(declared_order)}, "
            f"range {len(expected_order)}"
        )

    declared_tasks = set(
        _strings(manifest.get("implementer_tasks", []), "implementer_tasks")
    )
    declared_sessions = set(
        _strings(manifest.get("implementer_sessions", []), "implementer_sessions")
    )
    if declared_tasks != per_commit_tasks:
        raise ProvenanceError(
            "implementer_tasks is not the union of the per-commit tasks"
        )
    if declared_sessions != per_commit_sessions:
        raise ProvenanceError(
            "implementer_sessions is not the union of the per-commit sessions"
        )

    reviewer = manifest.get("reviewer")
    if not isinstance(reviewer, dict):
        raise ProvenanceError("provenance names no reviewer")
    reviewer_task = reviewer.get("task")
    reviewer_session = reviewer.get("session")
    reviewer_name = reviewer.get("principal")
    for field, value in (
        ("reviewer.task", reviewer_task),
        ("reviewer.session", reviewer_session),
        ("reviewer.principal", reviewer_name),
    ):
        if not isinstance(value, str) or not value:
            raise ProvenanceError(f"provenance names no {field}")
    if reviewer_principal is not None and reviewer_name != reviewer_principal:
        raise ProvenanceError(
            f"provenance reviewer principal is {reviewer_name!r}, "
            f"certificate names {reviewer_principal!r}"
        )
    if reviewer_task in per_commit_tasks or reviewer_session in per_commit_sessions:
        raise ProvenanceError(
            "the reviewer task/session implemented a commit in this range"
        )
    if reviewer_task in declared_tasks or reviewer_session in declared_sessions:
        raise ProvenanceError(
            "the reviewer task/session appears in the implementer roster"
        )

    reviewer_key = reviewer.get("fingerprint")
    if reviewer_key is not None and reviewer_fingerprint is not None:
        if reviewer_key != reviewer_fingerprint:
            raise ProvenanceError(
                f"provenance reviewer key is {reviewer_key!r}, "
                f"certificate key is {reviewer_fingerprint!r}"
            )

    source = manifest.get("source")
    if not isinstance(source, dict):
        raise ProvenanceError("provenance names no source")
    for field in ("coordinator_session", "records", "records_sha256"):
        value = source.get(field)
        if not isinstance(value, str) or not value:
            raise ProvenanceError(f"provenance source names no {field}")

    try:
        issued = verdicts.parse_time(str(manifest.get("issued_at") or ""))
    except verdicts.VerdictError as exc:
        raise ProvenanceError(str(exc)) from exc
    age = datetime.now(UTC) - issued
    if age > max_age:
        raise ProvenanceError(f"provenance is {age} old, past {max_age}")

    try:
        fingerprint = signatures.verify(
            verdicts.canonical(manifest),
            signature,
            trust.maintainer,
            identity=PRINCIPAL,
            namespace=NAMESPACE,
        )
    except signatures.SignatureError as exc:
        raise ProvenanceError(f"provenance signature did not verify: {exc}") from exc
    return Proof(
        fingerprint=fingerprint,
        digest=verdicts.digest(manifest),
        commits=tuple(expected_order),
        implementer_tasks=tuple(sorted(per_commit_tasks)),
        implementer_sessions=tuple(sorted(per_commit_sessions)),
        reviewer_principal=str(reviewer_name),
        reviewer_task=str(reviewer_task),
        reviewer_session=str(reviewer_session),
    )


def sign(manifest: Path, key: Path, signature: Path) -> Path:
    """Sign the exact canonical bytes of a provenance statement."""
    value, payload = read(manifest)
    return signatures.sign(payload, key, signature, namespace=NAMESPACE)


def build(
    *,
    repository: str,
    revision: str,
    base: str,
    head: str,
    merge_ref: str,
    tree: str,
    pull_request: int,
    commits: list[dict[str, Any]],
    reviewer: dict[str, Any],
    source: dict[str, Any],
    issued_at: str | None = None,
) -> dict[str, Any]:
    """Assemble a statement from host records, without inventing any entry."""
    tasks = sorted({task for entry in commits for task in entry.get("tasks", [])})
    sessions = sorted(
        {session for entry in commits for session in entry.get("sessions", [])}
    )
    return {
        "kind": KIND,
        "repository": repository,
        "revision": revision,
        "base": base,
        "head": head,
        "merge_ref": merge_ref,
        "tree": tree,
        "pull_request": pull_request,
        "commits": commits,
        "implementer_tasks": tasks,
        "implementer_sessions": sessions,
        "reviewer": reviewer,
        "source": source,
        "issued_at": issued_at or verdicts.now(),
    }
