"""The constitutional gate: one maintainer chain, one reviewer artifact.

A merge to ``main`` needs two things. If the pull request changes the
constitution text, its signatures or its history, the maintainer's signed chain
must run from the base text to the candidate text, verified by the checker from
the base revision. Every merge needs a reviewer artifact under
``.constitution/review.json``: a signed attestation that names the repository,
the pull request, the verdict ``pass``, the ``reviewer`` issuer, and the exact
commit being merged.

The artifact names the commit it covers, and it cannot name itself, so the rule
is: the subject is the pull request head, or the head's parent when the last
commit changes only the artifact and its signature. A release uses the same
rules with ``.constitution/release.json`` at the tagged commit.

The base revision is the trust root, and the trust root is accepted because the
maintainer enrolled it: ``.constitution/trust/aegis.pub.sig`` is a detached
signature over the key's exact bytes, and its signer must be the pinned
maintainer fingerprint. When the base has no ``.constitution/trust/aegis.pub``
there is no gate on ``main`` yet, so this run is a bootstrap: it reads the trust
root, the checker and the aegis code from the candidate, still requires the
signature, the subject and the reviewer, and additionally verifies that the
candidate's enrollment and its transition chain carry the pinned fingerprint.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import authority

ARTIFACT = Path(".constitution") / "review.json"
RELEASE_ARTIFACT = Path(".constitution") / "release.json"
TRUST = Path(".constitution") / "trust" / "aegis.pub"
SIGNERS = Path(".constitution") / "trust" / "maintainer.allowed_signers"
CONSTITUTION = "CONSTITUTION.md"
CHAIN_PATHS = (
    "CONSTITUTION.md",
    ".constitution/approval.sig",
    ".constitution/history/",
)
ARTIFACT_FILES = frozenset(
    {
        ".constitution/review.json",
        ".constitution/review.json.sig",
        ".constitution/release.json",
        ".constitution/release.json.sig",
    }
)
# Where this file lives: the checkout whose code is running, used as the checker
# when neither the base nor the candidate carries one.
ROOT = Path(__file__).resolve().parents[2]


class GateError(RuntimeError):
    """A rule of the gate was not met."""


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise GateError(
            f"git -C {root} {' '.join(args)}: "
            f"{result.stderr.strip() or result.returncode}"
        )
    return result.stdout.strip()


def _try_git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def changed_paths(root: Path, base: str, head: str) -> list[str]:
    """Every path the range touches, with a rename shown as a delete and an add."""
    text = _git(root, "diff", "--name-only", "--no-renames", base, head)
    return [line for line in text.splitlines() if line]


def touches_constitution(paths: list[str]) -> bool:
    return any(path == p or path.startswith(p) for path in paths for p in CHAIN_PATHS)


def _package(root: Path) -> bool:
    return (root / "scripts" / "constitution" / "__main__.py").is_file()


def checker_for(base: Path, candidate: Path) -> Path:
    """The base's checker when it exists, else the candidate's, else this checkout."""
    for root in (base, candidate, ROOT):
        if _package(root):
            return root
    raise GateError(
        "no scripts/constitution checker in the base, the candidate or here"
    )


def verify_chain(
    candidate: Path,
    checker: Path,
    signers: Path,
    repository: str,
    base: str,
    head: str,
    fingerprint: str | None = None,
) -> dict:
    """Run the checker from ``checker`` over the chain in ``candidate``."""
    command = [
        sys.executable,
        "-m",
        "scripts.constitution",
        "verify-transition",
        "--root",
        str(candidate),
        "--repository",
        repository,
        "--base",
        base,
        "--revision",
        head,
        "--allowed-signers",
        str(signers),
    ]
    if fingerprint is not None:
        command += ["--fingerprint", fingerprint]
    env = {**os.environ, "PYTHONPATH": str(checker)}
    result = subprocess.run(command, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GateError(f"the maintainer's transition does not verify: {detail}")
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise GateError(f"the checker printed no JSON: {exc}") from exc


def verify_authority(root: Path, fingerprint: str) -> dict:
    """Verify the maintainer's enrollment of the key at ``root``."""
    try:
        return authority.verify(root, fingerprint=fingerprint)
    except authority.AuthorityError as exc:
        raise GateError(f"the authorization is not independent of the candidate: {exc}")


def _artifact(candidate: Path, path: Path) -> dict:
    document = candidate / path
    if not document.is_file():
        raise GateError(f"{path} is not at the head")
    try:
        return json.loads(document.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GateError(f"{path}: {exc}") from exc


def subject_of(document: dict) -> str:
    subject = document.get("subject")
    commit = subject.get("commit") if isinstance(subject, dict) else None
    if not isinstance(commit, str) or not commit:
        raise GateError("the artifact names no subject commit")
    return commit


def subject_rule(candidate: Path, head: str, subject: str) -> str:
    """``head`` when the artifact names the head; ``parent`` under the artifact rule."""
    if subject == head:
        return "head"
    parent = _try_git(candidate, "rev-parse", "--verify", f"{head}^")
    if parent is None or subject != parent:
        raise GateError(
            f"the artifact names {subject}, not the head {head} or its parent"
        )
    touched = changed_paths(candidate, parent, head)
    extra = sorted(path for path in touched if path not in ARTIFACT_FILES)
    if extra:
        raise GateError(
            "the last commit changes more than the artifact: " + ", ".join(extra)
        )
    return "parent"


def verify_artifact(
    candidate: Path,
    path: Path,
    signers: Path,
    aegis: list[str],
    expects: dict[str, str],
    receipt: dict,
) -> dict:
    """Authenticate the artifact with ``aegis attest verify`` and its expects."""
    document = candidate / path
    signature = document.with_name(document.name + ".sig")
    if not signature.is_file():
        raise GateError(f"{path}.sig is not at the head")
    command = [
        *aegis,
        "attest",
        "verify",
        str(document),
        "--sig",
        str(signature),
        "--signers",
        str(signers),
    ]
    for name, value in expects.items():
        command += ["--expect", f"{name}={value}"]
    result = subprocess.run(command, capture_output=True, text=True, cwd=candidate)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GateError(f"{path} does not verify: {detail}")
    checks = receipt.get("checks")
    if not isinstance(checks, list) or "independent-session" not in checks:
        raise GateError(f"{path} lacks the signed independent-session check")
    author, issuer = receipt.get("author"), receipt.get("issuer")
    for role, identity in (("author", author), ("reviewer", issuer)):
        for field in ("session", "agent"):
            value = identity.get(field) if isinstance(identity, dict) else None
            if not isinstance(value, str) or not value or value != value.strip():
                raise GateError(f"{path} lacks an identified {role} {field}")
    if author["session"] == issuer["session"] or author["agent"] == issuer["agent"]:
        raise GateError(f"{path} was issued by the author session or agent")
    return {"status": "pass", "fields": expects}


def merge(
    *,
    base: Path,
    candidate: Path,
    repository: str,
    pull_request: int,
    head: str | None,
    aegis: list[str],
    checker: Path | None = None,
    claim: str = "constitution-check",
    issuer: str = "reviewer",
    maintainer_fingerprint: str = authority.MAINTAINER_FINGERPRINT,
) -> dict:
    base = base.resolve()
    candidate = candidate.resolve()
    head_sha = _git(candidate, "rev-parse", "HEAD")
    if head and head_sha != head:
        raise GateError(f"the candidate is at {head_sha}, not at the head {head}")
    base_sha = _git(base, "rev-parse", "HEAD")
    bootstrap = not (base / TRUST).is_file()
    trust_root = candidate if bootstrap else base
    trust = trust_root / TRUST
    if not trust.is_file():
        raise GateError(f"{TRUST} is at neither the base nor the candidate")
    checks: list[str] = []
    enrollment = verify_authority(trust_root, maintainer_fingerprint)
    checks.append("authority-enrollment")

    changed = changed_paths(candidate, base_sha, head_sha)
    chain = None
    if touches_constitution(changed):
        signers_root = candidate if bootstrap else base
        signers = signers_root / SIGNERS
        if not signers.is_file():
            raise GateError(f"{SIGNERS} is missing at {signers_root}")
        chain = verify_chain(
            candidate,
            checker or checker_for(base, candidate),
            signers,
            repository,
            base_sha,
            head_sha,
            fingerprint=maintainer_fingerprint if bootstrap else None,
        )
        checks.append("maintainer-chain")

    document = _artifact(candidate, ARTIFACT)
    subject = subject_of(document)
    verified = verify_artifact(
        candidate,
        ARTIFACT,
        trust,
        aegis,
        {
            "claim": claim,
            "repository": repository,
            "pull_request": str(pull_request),
            "verdict": "pass",
            "commit": subject,
            "issuer.agent": issuer,
            "result.exit": "0",
        },
        document,
    )
    checks.append("artifact")
    bound = subject_rule(candidate, head_sha, subject)
    checks.append(f"subject-{bound}")

    report = {
        "status": "pass",
        "bootstrap": bootstrap,
        "repository": repository,
        "pull_request": pull_request,
        "base": base_sha,
        "head": head_sha,
        "subject": subject,
        "checks": checks,
        "artifact": verified,
        "authority": enrollment,
    }
    if chain is not None:
        report["maintainer"] = {
            "fingerprint": chain["fingerprint"],
            "transitions": len(chain["transitions"]),
        }
    return report


def release(
    *,
    candidate: Path,
    repository: str,
    tag: str,
    aegis: list[str],
    claim: str = "constitution-release",
    issuer: str = "reviewer",
) -> dict:
    candidate = candidate.resolve()
    head_sha = _git(candidate, "rev-parse", "HEAD")
    tagged = _git(candidate, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    if head_sha != tagged:
        raise GateError(f"the checkout is at {head_sha}, not at {tag} ({tagged})")
    trust = candidate / TRUST
    if not trust.is_file():
        raise GateError(f"{TRUST} is not in the tagged tree")
    document = _artifact(candidate, RELEASE_ARTIFACT)
    subject = subject_of(document)
    verify_artifact(
        candidate,
        RELEASE_ARTIFACT,
        trust,
        aegis,
        {
            "claim": claim,
            "repository": repository,
            "verdict": "pass",
            "commit": subject,
            "issuer.agent": issuer,
            "result.exit": "0",
        },
        document,
    )
    bound = subject_rule(candidate, head_sha, subject)
    return {
        "status": "pass",
        "repository": repository,
        "tag": tag,
        "tagged": tagged,
        "subject": subject,
        "checks": ["artifact", f"subject-{bound}"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.constitution.gate")
    sub = parser.add_subparsers(dest="command", required=True)

    merge_args = sub.add_parser("merge", help="judge a pull request")
    merge_args.add_argument("--base", required=True, help="a checkout of the base")
    merge_args.add_argument("--candidate", required=True, help="a checkout of the head")
    merge_args.add_argument("--repository", required=True)
    merge_args.add_argument("--pull-request", type=int, required=True)
    merge_args.add_argument("--head", help="the head commit the candidate must hold")
    merge_args.add_argument(
        "--aegis", default="aegis", help="how to run the aegis CLI that verifies"
    )
    merge_args.add_argument("--checker", help="the checkout whose checker runs")
    merge_args.add_argument("--claim", default="constitution-check")
    merge_args.add_argument("--issuer", default="reviewer")
    merge_args.add_argument(
        "--maintainer-fingerprint",
        default=authority.MAINTAINER_FINGERPRINT,
        help="the pinned maintainer fingerprint the workflow supplies",
    )
    merge_args.set_defaults(func=_merge_command)

    release_args = sub.add_parser("release", help="judge a tagged tree")
    release_args.add_argument("--candidate", required=True)
    release_args.add_argument("--repository", required=True)
    release_args.add_argument("--tag", required=True)
    release_args.add_argument("--aegis", default="aegis")
    release_args.add_argument("--claim", default="constitution-release")
    release_args.add_argument("--issuer", default="reviewer")
    release_args.set_defaults(func=_release_command)
    return parser


def _report(value: dict) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False))


def _merge_command(args: argparse.Namespace) -> int:
    try:
        report = merge(
            base=Path(args.base),
            candidate=Path(args.candidate),
            repository=args.repository,
            pull_request=args.pull_request,
            head=args.head,
            aegis=shlex.split(args.aegis),
            checker=Path(args.checker) if args.checker else None,
            claim=args.claim,
            issuer=args.issuer,
            maintainer_fingerprint=args.maintainer_fingerprint,
        )
    except GateError as exc:
        _report({"status": "fail", "error": str(exc)})
        return 1
    _report(report)
    return 0


def _release_command(args: argparse.Namespace) -> int:
    try:
        report = release(
            candidate=Path(args.candidate),
            repository=args.repository,
            tag=args.tag,
            aegis=shlex.split(args.aegis),
            claim=args.claim,
            issuer=args.issuer,
        )
    except GateError as exc:
        _report({"status": "fail", "error": str(exc)})
        return 1
    _report(report)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (GateError, OSError) as exc:
        _report({"status": "fail", "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
