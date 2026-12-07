"""Artifact hashes and the publisher's second look before bytes leave the host.

A release verdict names the revision, the publication event and the SHA-256 of
every artifact. The publisher job downloads those files, recomputes the hashes,
and only then hands them to the credential-bearing step. Pages uses the same
shape over the uploaded tar. Substituting a wheel, a tar or a verdict fails
before anything is published.
"""

from __future__ import annotations

import hashlib
import tarfile
from pathlib import Path
from typing import Any

from . import admission, verdicts

ARTIFACTS_KIND = "aegis-constitution-artifacts/v1"
RECEIPT_KIND = "aegis-constitution-publication/v1"

RELEASE_EVENTS = ("tag", "workflow_dispatch")
PAGES_EVENTS = ("push", "workflow_dispatch")


class PublicationError(RuntimeError):
    """The artifacts or the verdict do not match what is about to be published."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def artifacts(paths: list[Path]) -> dict[str, Any]:
    if not paths:
        raise PublicationError("no artifacts to bind")
    return {
        "kind": ARTIFACTS_KIND,
        "files": {
            path.name: {"sha256": sha256_file(path), "bytes": path.stat().st_size}
            for path in sorted(paths)
        },
    }


def files_in(directory: Path) -> list[Path]:
    if not directory.is_dir():
        raise PublicationError(f"no artifact directory at {directory}")
    found = [
        path
        for path in sorted(directory.rglob("*"))
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(directory).parts)
    ]
    if not found:
        raise PublicationError(f"{directory} holds no files")
    return found


def pages_bundle(site: Path, output: Path) -> Path:
    """One tar over the site directory, so the deployed bytes have one hash."""
    if not site.is_dir():
        raise PublicationError(f"no Pages directory at {site}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w") as archive:
        for path in sorted(site.rglob("*")):
            archive.add(path, arcname=path.relative_to(site))
    return output


def compare(declared: dict[str, Any], actual: dict[str, Any]) -> None:
    declared_files = declared.get("files") or {}
    actual_files = actual.get("files") or {}
    if set(declared_files) != set(actual_files):
        missing = set(declared_files) - set(actual_files)
        extra = set(actual_files) - set(declared_files)
        raise PublicationError(
            "artifact set changed: "
            + (f"missing {sorted(missing)} " if missing else "")
            + (f"extra {sorted(extra)}" if extra else "")
        )
    for name, entry in declared_files.items():
        if entry.get("sha256") != actual_files[name]["sha256"]:
            raise PublicationError(
                f"{name} is {actual_files[name]['sha256']}, verdict binds {entry.get('sha256')}"
            )


def check_publication(
    verdict: dict[str, Any],
    signature: Path,
    trust: verdicts.TrustRoot,
    issuer: str,
    *,
    repository: str,
    revision: str,
    release_event: str,
    kind: str,
    artifact_paths: list[Path],
    admission_verdict: dict[str, Any] | None = None,
    admission_signature: Path | None = None,
    admission_issuer: str | None = None,
    require_admission: bool = True,
    tree: str | None = None,
) -> dict[str, Any]:
    if verdict.get("event") != "publication":
        raise verdicts.VerdictError(f"verdict event is {verdict.get('event')!r}")
    if verdict.get("release_event") != release_event:
        raise verdicts.VerdictError(
            f"verdict covers release event {verdict.get('release_event')!r}, not {release_event!r}"
        )
    proof = verdicts.verify_verdict(
        verdict,
        signature,
        trust,
        issuer,
        repository=repository,
        revision=revision,
        event="publication",
    )
    if verdict.get("publication_kind") != kind:
        raise verdicts.VerdictError(
            f"verdict covers {verdict.get('publication_kind')!r}, not {kind!r}"
        )
    if tree is not None and verdict.get("tree") != tree:
        raise verdicts.VerdictError(
            f"verdict covers tree {verdict.get('tree')!r}, artifact tree is {tree!r}"
        )
    actual = artifacts(artifact_paths)
    compare(verdict.get("artifacts") or {}, actual)
    admission_receipt: dict[str, Any] | None = None
    if require_admission:
        if (
            admission_verdict is None
            or admission_signature is None
            or not admission_issuer
        ):
            raise PublicationError(
                "publication requires an admission verdict from the designated issuer"
            )
        admission_receipt = admission.check_admission(
            admission_verdict,
            admission_signature,
            trust,
            admission_issuer,
            repository=repository,
            revision=revision,
            base=admission_verdict.get("base"),
            tree=tree or admission_verdict.get("tree"),
        )
        if (
            verdict.get("admission_verdict_sha256")
            != admission_receipt["verdict_sha256"]
        ):
            raise PublicationError(
                "publication verdict is not bound to the admission verdict being presented"
            )
    return {
        "kind": RECEIPT_KIND,
        "repository": repository,
        "revision": revision,
        "release_event": release_event,
        "publication_kind": kind,
        "verdict_sha256": proof["digest"],
        "artifacts": actual["files"],
        "admission": admission_receipt,
        "accepted_at": verdicts.now(),
    }
