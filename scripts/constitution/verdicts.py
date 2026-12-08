"""Certificates, signed verdicts, and the trust root a verifier obtains apart.

A certificate is a reviewer's signed statement about one candidate revision and
one event. A verdict is the verifier's signed statement about every applicable
article. Both are canonical JSON so a byte-for-byte digest binds them. The trust
root is a directory the caller supplies from outside the candidate; this module
refuses one that sits inside the tree it is judging.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import identity, signatures

CERTIFICATE_KIND = "aegis-constitution-certificate/v1"
VERDICT_KIND = "aegis-constitution-verdict/v1"
ADMISSION_KIND = "aegis-constitution-admission/v1"


class VerdictError(RuntimeError):
    """A certificate or verdict does not cover the candidate it claims to."""


@dataclass(frozen=True)
class TrustRoot:
    path: Path
    maintainer: Path
    reviewers: Path
    issuers: Path
    fingerprint: str
    external: bool = False

    @classmethod
    def load(
        cls, path: Path, *, candidate: Path, fingerprint: str | None = None
    ) -> TrustRoot:
        root = path.resolve()
        candidate = candidate.resolve()
        if root == candidate or root.is_relative_to(candidate):
            raise VerdictError(
                f"trust root {root} is inside the candidate {candidate}; "
                "admission needs an authority the candidate cannot edit"
            )
        pinned = fingerprint
        pin_file = root / "fingerprint"
        if pin_file.is_file():
            pinned = pin_file.read_text().strip()
        return cls(
            path=root,
            maintainer=root / "maintainer" / "allowed_signers",
            reviewers=root / "reviewers" / "allowed_signers",
            issuers=root / "issuers" / "allowed_signers",
            fingerprint=pinned or signatures.INITIAL_FINGERPRINT,
            external=(root / "external").is_file(),
        )


def canonical(value: Any) -> bytes:
    """The bytes a signer signs and a verifier hashes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def digest(value: Any) -> str:
    return signatures.sha256(canonical(value))


def write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical(value) + b"\n")
    return path


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise VerdictError(f"cannot read {path}: {exc}") from exc


def read_certificate(path: Path) -> tuple[dict[str, Any], bytes]:
    """The certificate and the exact canonical bytes that were signed.

    The file must hold exactly canonical JSON, optionally followed by one
    newline. Re-serializing a parsed object and checking a signature over the
    result is not enough: a document could be parsed from bytes that differ from
    the bytes the reviewer signed. The verifier consumes these same bytes.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise VerdictError(f"cannot read {path}: {exc}") from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VerdictError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise VerdictError(f"{path} is not a JSON object")
    payload = canonical(value)
    if raw not in (payload, payload + b"\n"):
        raise VerdictError(
            f"{path} is not the canonical JSON that was parsed; "
            "the certificate signature must cover the bytes actually consumed"
        )
    return value, payload


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def parse_time(text: str) -> datetime:
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise VerdictError(f"issued_at {text!r} is not ISO 8601") from exc
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def certificate(
    *,
    reviewer: str,
    repository: str,
    revision: str,
    event: str,
    articles: dict[str, dict[str, str]],
    identities: list[str] | None = None,
    pull_request: int | None = None,
    base: str | None = None,
    head: str | None = None,
    merge_ref: str | None = None,
) -> dict[str, Any]:
    declared = list(identities or [])
    if reviewer not in declared:
        declared.insert(0, reviewer)
    return {
        "kind": CERTIFICATE_KIND,
        "reviewer": reviewer,
        "identities": declared,
        "repository": repository,
        "revision": revision,
        "base": base,
        "head": head,
        "merge_ref": merge_ref,
        "event": event,
        "pull_request": pull_request,
        "articles": articles,
        "issued_at": now(),
    }


def sign_certificate(cert: dict[str, Any], key: Path, signature: Path) -> Path:
    return signatures.sign(
        canonical(cert), key, signature, namespace=signatures.CERTIFICATE_NAMESPACE
    )


def verify_certificate(
    cert: dict[str, Any],
    signature: Path,
    trust: TrustRoot,
    *,
    repository: str,
    revision: str,
    event: str,
    pull_request: int | None,
    required_articles: set[str],
    implementers: set[str],
    signed_keys: set[str] | None = None,
    base: str | None = None,
    head: str | None = None,
    merge_ref: str | None = None,
    tree: str | None = None,
    payload: bytes | None = None,
    max_age: timedelta = timedelta(hours=72),
) -> dict[str, Any]:
    if cert.get("kind") != CERTIFICATE_KIND:
        raise VerdictError(f"certificate kind is {cert.get('kind')!r}")
    if payload is not None and payload != canonical(cert):
        raise VerdictError(
            "the bytes presented for signature are not the canonical certificate "
            "that was consumed"
        )
    reviewer = str(cert.get("reviewer") or "")
    if not reviewer:
        raise VerdictError("certificate names no reviewer")
    if cert.get("repository") != repository:
        raise VerdictError(
            f"certificate is for {cert.get('repository')!r}, candidate is {repository!r}"
        )
    if cert.get("revision") != revision:
        raise VerdictError(
            f"certificate is stale: it covers {cert.get('revision')!r}, "
            f"candidate is {revision!r}"
        )
    if cert.get("event") != event:
        raise VerdictError(
            f"certificate covers event {cert.get('event')!r}, not {event!r}"
        )
    if pull_request is not None and cert.get("pull_request") not in (
        None,
        pull_request,
    ):
        raise VerdictError(
            f"certificate names PR {cert.get('pull_request')!r}, not {pull_request}"
        )
    for field, value in (
        ("base", base),
        ("head", head),
        ("merge_ref", merge_ref),
        ("tree", tree),
    ):
        if value is not None and cert.get(field) != value:
            raise VerdictError(
                f"certificate names {field} {cert.get(field)!r}, not {value!r}"
            )
    try:
        fingerprint = signatures.verify(
            payload if payload is not None else canonical(cert),
            signature,
            trust.reviewers,
            identity=reviewer,
            namespace=signatures.CERTIFICATE_NAMESPACE,
        )
    except signatures.SignatureError as exc:
        raise VerdictError(f"certificate signature did not verify: {exc}") from exc
    declared = cert.get("identities")
    if not isinstance(declared, list) or not declared:
        raise VerdictError(
            "certificate declares no identities; aliases cannot be compared"
        )
    reviewer_tokens = identity.identity_tokens({reviewer, *map(str, declared)})
    overlap = reviewer_tokens & set(implementers)
    if overlap:
        raise VerdictError(
            f"reviewer {reviewer!r} is also an implementer of this candidate "
            f"(shared identity: {', '.join(sorted(overlap))})"
        )
    if signed_keys and fingerprint in signed_keys:
        raise VerdictError(
            f"reviewer key {fingerprint} also signed commits in this candidate"
        )
    age = datetime.now(UTC) - parse_time(str(cert.get("issued_at") or ""))
    if age > max_age:
        raise VerdictError(f"certificate is {age} old, past {max_age}")
    covered = cert.get("articles") or {}
    missing = required_articles - set(covered)
    if missing:
        raise VerdictError("certificate does not cover: " + ", ".join(sorted(missing)))
    for article_id in sorted(required_articles):
        entry = covered[article_id] or {}
        if entry.get("verdict") != "pass":
            raise VerdictError(
                f"{article_id}: certificate verdict is {entry.get('verdict')!r}"
            )
        if not str(entry.get("evidence") or "").strip():
            raise VerdictError(f"{article_id}: certificate records no evidence")
        if not str(entry.get("reasoning") or "").strip():
            raise VerdictError(f"{article_id}: certificate records no reasoning")
    return {
        "reviewer": reviewer,
        "fingerprint": fingerprint,
        "identities": sorted(reviewer_tokens),
        "articles": sorted(required_articles),
        "signed_commits_checked": bool(signed_keys),
        "certificate": cert,
    }


def verify_certificate_file(
    certificate: Path,
    signature: Path,
    trust: TrustRoot,
    **kwargs: Any,
) -> dict[str, Any]:
    """Authenticate the certificate bytes actually consumed by the verifier."""
    cert, payload = read_certificate(certificate)
    return verify_certificate(cert, signature, trust, payload=payload, **kwargs)


def sign_verdict(verdict: dict[str, Any], key: Path, signature: Path) -> Path:
    return signatures.sign(
        canonical(verdict), key, signature, namespace=signatures.VERDICT_NAMESPACE
    )


def verify_verdict(
    verdict: dict[str, Any],
    signature: Path,
    trust: TrustRoot,
    issuer: str,
    *,
    repository: str,
    revision: str,
    event: str,
    head: str | None = None,
    merge_ref: str | None = None,
    max_age: timedelta = timedelta(hours=72),
) -> dict[str, Any]:
    if verdict.get("kind") != VERDICT_KIND:
        raise VerdictError(f"verdict kind is {verdict.get('kind')!r}")
    if verdict.get("repository") != repository:
        raise VerdictError("verdict is for another repository")
    if verdict.get("revision") != revision:
        raise VerdictError(
            f"verdict is stale: {verdict.get('revision')!r} != {revision!r}"
        )
    if verdict.get("event") != event:
        raise VerdictError(f"verdict covers {verdict.get('event')!r}, not {event!r}")
    if head is not None and verdict.get("head") != head:
        raise VerdictError(
            f"verdict covers PR head {verdict.get('head')!r}, not {head!r}"
        )
    if merge_ref is not None and verdict.get("merge_ref") != merge_ref:
        raise VerdictError(
            f"verdict covers merge ref {verdict.get('merge_ref')!r}, not {merge_ref!r}"
        )
    fingerprint = signatures.verify(
        canonical(verdict),
        signature,
        trust.issuers,
        identity=issuer,
        namespace=signatures.VERDICT_NAMESPACE,
    )
    age = datetime.now(UTC) - parse_time(str(verdict.get("generated_at") or ""))
    if age > max_age:
        raise VerdictError(f"verdict is {age} old, past {max_age}")
    if verdict.get("status") != "pass":
        raise VerdictError(f"verdict status is {verdict.get('status')!r}")
    if not trust.external:
        raise VerdictError(
            "trust root is not independently authenticated; "
            "a copy derived from the candidate proves internal consistency only"
        )
    return {"issuer": issuer, "fingerprint": fingerprint, "digest": digest(verdict)}
