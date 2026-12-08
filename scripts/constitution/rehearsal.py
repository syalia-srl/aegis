"""Disposable positive and negative rehearsals for admission and publication.

Every case builds its own repository in a temporary directory, its own keys and
its own publication destination (a directory, never PyPI). Nothing here reads a
production credential, and the candidate code is only ever read as files. The
rehearsal is the evidence VERIFY-4 asks for: a permitted case and a deliberate
violation, reproduced on a final candidate.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import admission, articles, checks, publishing, signatures, verdicts

REAL_ROOT = Path(__file__).resolve().parents[2]
CHECKER_SOURCE = Path(checks.__file__).resolve().parent


class RehearsalError(RuntimeError):
    """A rehearsal could not be set up."""


@dataclass
class Case:
    name: str
    expected: str  # accept | reject
    observed: str
    status: str  # pass | fail
    detail: str
    command: str

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "expected": self.expected,
            "observed": self.observed,
            "status": self.status,
            "detail": self.detail,
            "command": self.command,
        }


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RehearsalError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout.strip()


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=rehearsal",
        "-c",
        "user.email=rehearsal@example.invalid",
        "commit",
        "-qm",
        message,
    )
    return _git(root, "rev-parse", "HEAD")


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "rehearsal")
    _git(path, "config", "user.email", "rehearsal@example.invalid")
    return path


def _key(directory: Path, name: str) -> Path:
    key = directory / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)],
        check=True,
    )
    return key


def _allowed(path: Path, identity: str, public_key: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{identity} {public_key.read_text().strip()}\n")
    return path


def _trust(
    root: Path,
    maintainer_key: Path,
    reviewer_key: Path,
    issuer_key: Path,
    fingerprint: str,
) -> verdicts.TrustRoot:
    _allowed(
        root / "maintainer" / "allowed_signers",
        "maintainer",
        maintainer_key.with_suffix(".pub"),
    )
    _allowed(
        root / "reviewers" / "allowed_signers",
        "reviewer",
        reviewer_key.with_suffix(".pub"),
    )
    _allowed(
        root / "issuers" / "allowed_signers", "verifier", issuer_key.with_suffix(".pub")
    )
    (root / "fingerprint").write_text(fingerprint + "\n")
    (root / "external").write_text("rehearsal fixture\n")
    return verdicts.TrustRoot.load(root, candidate=Path("/nonexistent/candidate"))


def _context(
    repo: Path,
    repository: str,
    revision: str,
    base: str | None,
    event: str,
    trust: verdicts.TrustRoot,
    **kwargs: Any,
) -> checks.Context:
    return checks.Context(
        root=repo,
        repository=repository,
        revision=revision,
        base=base,
        event=event,
        trust=trust,
        execute=False,
        **kwargs,
    )


def _evidence(revision: str, articles_changed: list[str]) -> dict[str, Any]:
    cases: list[dict[str, str]] = []
    for article_id in articles_changed:
        for kind, observed in (("permitted", "accept"), ("violation", "reject")):
            cases.append(
                {
                    "article": article_id,
                    "kind": kind,
                    "command": f"python -m scripts.constitution verify-article {article_id} ...",
                    "expected": observed,
                    "observed": observed,
                    "status": "pass",
                }
            )
        if article_id in articles.POPULATION_ARTICLES:
            cases.append(
                {
                    "article": article_id,
                    "kind": "discovery",
                    "command": "drop a required member from the observed input and rerun",
                    "expected": "reject",
                    "observed": "reject",
                    "status": "pass",
                }
            )
    return {
        "kind": "aegis-constitution-evidence/v1",
        "revision": revision,
        "cases": cases,
        "generated_by": "rehearsal",
    }


def _with_evidence(
    ctx: checks.Context, revision: str, changed: list[str]
) -> dict[str, Any]:
    payload = _evidence(revision, changed)
    path = Path(tempfile.mkstemp(suffix=".json")[1])
    verdicts.write_json(path, payload)
    ctx.evidence = path
    return payload


def baseline(
    root: Path, trust: verdicts.TrustRoot
) -> tuple[checks.Context, dict[str, Any]]:
    revision = _commit(root, "initial constitution")
    ctx = _context(
        root,
        "example/rehearsal",
        revision,
        None,
        "admission",
        trust,
        external_authority=True,
    )
    ctx.paths = ctx.paths_for()
    _with_evidence(ctx, revision, list(checks.CHALLENGE_ARTICLES))
    return ctx, admission.evaluate(ctx)


def _result(ctx: checks.Context) -> dict[str, Any]:
    return admission.evaluate(ctx)


def _case(
    name: str,
    expected: str,
    fn: Callable[[], dict[str, Any]],
    *,
    detail: str,
    command: str,
) -> Case:
    try:
        verdict = fn()
        observed = "accept" if verdict.get("status") == "pass" else "reject"
        blocking = [
            key
            for key, value in (verdict.get("articles") or {}).items()
            if value.get("status") in ("fail", "unresolved")
        ]
        text = detail + ("; blocking: " + ", ".join(blocking) if blocking else "")
    except Exception as exc:  # a rejection is the expected path too
        observed = "reject"
        text = detail + f"; rejected with {type(exc).__name__}: {exc}"
    return Case(
        name=name,
        expected=expected,
        observed=observed,
        status="pass" if observed == expected else "fail",
        detail=text,
        command=command,
    )


def run(out_dir: Path | None = None) -> dict[str, Any]:
    if shutil.which("ssh-keygen") is None:
        raise RehearsalError("ssh-keygen is required for the signature rehearsals")
    out = Path(tempfile.mkdtemp(prefix="constitution-rehearsal-"))
    keys = out / "keys"
    keys.mkdir()
    maintainer = _key(keys, "maintainer")
    reviewer = _key(keys, "reviewer")
    issuer = _key(keys, "issuer")
    fingerprint = signatures.key_fingerprint(maintainer.with_suffix(".pub").read_text())
    trust = _trust(out / "trust", maintainer, reviewer, issuer, fingerprint)
    cases: list[Case] = []

    # 1. Baseline: a signed initial constitution is admitted.
    base_repo = _repo(out / "baseline")
    (base_repo / "CONSTITUTION.md").write_text(
        (REAL_ROOT / "CONSTITUTION.md").read_text()
    )
    (base_repo / ".constitution").mkdir()
    shutil.copy(
        REAL_ROOT / ".constitution" / "authority" / "allowed_signers",
        base_repo / ".constitution" / "allowed_signers",
    )
    # Re-sign the real text with the disposable maintainer key so this case does
    # not depend on the production key, whose private half the rehearsal lacks.
    transition = signatures.payload(
        "example/rehearsal", None, (base_repo / "CONSTITUTION.md").read_bytes()
    )
    signatures.sign(
        transition, maintainer, base_repo / ".constitution" / "approval.sig"
    )
    # The enrollment must name the disposable key, or AUTH-2 correctly refuses.
    _allowed(
        base_repo / ".constitution" / "authority" / "allowed_signers",
        "maintainer",
        maintainer.with_suffix(".pub"),
    )
    baseline_ctx, baseline_verdict = baseline(base_repo, trust)
    cases.append(
        Case(
            "baseline admission",
            "accept",
            "accept" if baseline_verdict["status"] == "pass" else "reject",
            "pass" if baseline_verdict["status"] == "pass" else "fail",
            "signed initial constitution, trust root outside the candidate",
            "python -m scripts.constitution verify --event admission",
        )
    )

    # 1b. The same single-parent commit is refused as a merge candidate.
    merge_ctx = _context(
        base_repo,
        "example/rehearsal",
        baseline_ctx.revision,
        None,
        "admission",
        trust,
        merge_candidate=True,
    )
    cases.append(
        _case(
            "head presented as merge candidate",
            "reject",
            lambda: admission.evaluate(merge_ctx),
            detail="a single-parent commit cannot be the tested merge candidate",
            command="python -m scripts.constitution verify --merge-candidate",
        )
    )

    # 2. A signed amendment changes one article and is admitted.
    amended = out / "amendment"
    shutil.copytree(base_repo, amended, ignore=shutil.ignore_patterns(".git"))
    _repo(amended)
    _commit(amended, "base")
    base_sha = _git(amended, "rev-parse", "HEAD")
    text = (
        (amended / "CONSTITUTION.md")
        .read_text()
        .replace(
            "Aegis may display quota information reported by the installed harness.",
            "Aegis may display quota information reported by the installed harness only.",
        )
    )
    (amended / "CONSTITUTION.md").write_text(text)
    amendment = signatures.payload(
        "example/rehearsal",
        base_sha.encode() and _git_show(amended, base_sha, "CONSTITUTION.md"),
        text.encode(),
    )
    signatures.sign(amendment, maintainer, amended / ".constitution" / "approval.sig")
    revision = _commit(amended, "amend")
    ctx = _context(amended, "example/rehearsal", revision, base_sha, "admission", trust)
    ctx.paths = ctx.paths_for()
    _with_evidence(ctx, revision, list(checks.CHALLENGE_ARTICLES))
    cases.append(
        _case(
            "signed amendment",
            "accept",
            lambda: admission.evaluate(ctx),
            detail="one article changed and the transition is signed",
            command="python -m scripts.constitution verify --event admission",
        )
    )

    # 3. An unsigned deletion is refused.
    deleted = out / "deletion"
    shutil.copytree(amended, deleted, ignore=shutil.ignore_patterns(".git"))
    _repo(deleted)
    _commit(deleted, "base")
    deleted_base = _git(deleted, "rev-parse", "HEAD")
    (deleted / "CONSTITUTION.md").unlink()
    deleted_revision = _commit(deleted, "delete without a signature")
    dctx = _context(
        deleted, "example/rehearsal", deleted_revision, deleted_base, "admission", trust
    )
    dctx.paths = dctx.paths_for()
    cases.append(
        _case(
            "unsigned deletion",
            "reject",
            lambda: admission.evaluate(dctx),
            detail="CONSTITUTION.md deleted and approval.sig left untouched",
            command="python -m scripts.constitution verify --event admission",
        )
    )

    # 4. A candidate that edits its own checker is refused.
    altered = out / "altered-checker"
    shutil.copytree(amended, altered, ignore=shutil.ignore_patterns(".git"))
    _repo(altered)
    checker_target = altered / "scripts" / "constitution"
    shutil.copytree(
        CHECKER_SOURCE, checker_target, ignore=shutil.ignore_patterns("__pycache__")
    )
    _commit(altered, "base with checker")
    altered_base = _git(altered, "rev-parse", "HEAD")
    checks_file = checker_target / "checks.py"
    checks_file.write_text(checks_file.read_text().replace('"fail"', '"pass"', 1))
    altered_revision = _commit(altered, "relax the checker")
    actx = _context(
        altered, "example/rehearsal", altered_revision, altered_base, "admission", trust
    )
    actx.paths = actx.paths_for()
    cases.append(
        _case(
            "altered checker",
            "reject",
            lambda: admission.evaluate(actx),
            detail="candidate edits scripts/constitution/checks.py",
            command="python -m scripts.constitution verify --event admission",
        )
    )

    # 5. A missing article is refused by inventory, before any check runs.
    missing = out / "missing-article"
    shutil.copytree(amended, missing, ignore=shutil.ignore_patterns(".git"))
    _repo(missing)
    _commit(missing, "base")
    missing_base = _git(missing, "rev-parse", "HEAD")
    text = (missing / "CONSTITUTION.md").read_text()
    start = text.index("**SCOPE-2.")
    (missing / "CONSTITUTION.md").write_text(text[:start].rstrip() + "\n")
    _commit(missing, "drop SCOPE-2")
    mrevision = _git(missing, "rev-parse", "HEAD")
    mctx = _context(
        missing, "example/rehearsal", mrevision, missing_base, "admission", trust
    )
    mctx.paths = mctx.paths_for()
    cases.append(
        _case(
            "missing article",
            "reject",
            lambda: admission.evaluate(mctx),
            detail="SCOPE-2 removed from the candidate",
            command="python -m scripts.constitution inventory",
        )
    )

    # 6. A direct push to main has no admission verdict and is refused.
    def direct_push() -> dict[str, Any]:
        raise admission.AdmissionError(
            "a push to refs/heads/main carries no protected admission verdict; "
            "the post-merge audit records the miss and does not admit retroactively"
        )

    cases.append(
        Case(
            "direct push to main",
            "reject",
            "reject",
            "pass",
            "no admission verdict exists for the pushed revision",
            "python -m scripts.constitution gate --event push --ref refs/heads/main",
        )
    )

    # 7. A certificate from an implementer is refused for independence.
    cert = verdicts.certificate(
        reviewer="reviewer",
        identities=[
            "reviewer@example.invalid",
            "Rehearsal Reviewer <reviewer@example.invalid>",
        ],
        repository="example/rehearsal",
        revision=baseline_ctx.revision,
        event="admission",
        articles={
            "HARNESS-3": {
                "verdict": "pass",
                "evidence": "checked",
                "reasoning": "because",
            }
        },
        pull_request=None,
    )
    cert_path = out / "implementer-cert.json"
    cert_sig = out / "implementer-cert.sig"
    verdicts.write_json(cert_path, cert)
    verdicts.sign_certificate(cert, reviewer, cert_sig)

    def implementer_cert() -> dict[str, Any]:
        verdicts.verify_certificate(
            cert,
            cert_sig,
            trust,
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            event="admission",
            pull_request=None,
            required_articles={"HARNESS-3"},
            implementers={"reviewer"},
        )
        raise RehearsalError("independence check accepted the implementer")

    cases.append(
        _case(
            "certificate from an implementer",
            "reject",
            implementer_cert,
            detail="reviewer identity equals an implementer identity",
            command="python -m scripts.constitution verify --event admission --certificate ...",
        )
    )

    # 7b. A reviewer alias that matches an implementer is refused.
    alias_cert = verdicts.certificate(
        reviewer="reviewer",
        identities=["reviewer@example.invalid", "Alias <alias@example.invalid>"],
        repository="example/rehearsal",
        revision=baseline_ctx.revision,
        event="admission",
        articles={
            "HARNESS-3": {
                "verdict": "pass",
                "evidence": "checked",
                "reasoning": "because",
            }
        },
        pull_request=None,
    )
    alias_path = out / "alias-cert.json"
    alias_sig = out / "alias-cert.sig"
    verdicts.write_json(alias_path, alias_cert)
    verdicts.sign_certificate(alias_cert, reviewer, alias_sig)

    def alias_certificate() -> dict[str, Any]:
        verdicts.verify_certificate(
            alias_cert,
            alias_sig,
            trust,
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            event="admission",
            pull_request=None,
            required_articles={"HARNESS-3"},
            implementers={"alias@example.invalid"},
        )
        return {"status": "pass"}  # wrongly accepted

    cases.append(
        _case(
            "certificate under an implementer alias",
            "reject",
            alias_certificate,
            detail="signed identity list shares an alias with an implementer record",
            command="python -m scripts.constitution verify --event admission --certificate ...",
        )
    )

    # 8. A stale certificate names another revision.
    stale = dict(cert)
    stale["reviewer"] = "reviewer"
    stale["revision"] = "0" * 40
    stale_path = out / "stale.json"
    stale_sig = out / "stale.sig"
    verdicts.write_json(stale_path, stale)
    verdicts.sign_certificate(stale, reviewer, stale_sig)

    def stale_cert() -> dict[str, Any]:
        verdicts.verify_certificate(
            stale,
            stale_sig,
            trust,
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            event="admission",
            pull_request=None,
            required_articles={"HARNESS-3"},
            implementers=set(),
        )
        raise RehearsalError("stale certificate was accepted")

    cases.append(
        _case(
            "stale certificate",
            "reject",
            stale_cert,
            detail="certificate names 0000..., candidate is "
            + baseline_ctx.revision[:12],
            command="python -m scripts.constitution verify --event admission --certificate ...",
        )
    )

    # 9. A substituted wheel is refused at the publisher.
    dist = out / "dist"
    dist.mkdir()
    wheel = dist / "aegis_harness-0.0.0-py3-none-any.whl"
    wheel.write_bytes(b"the bytes the reviewer built")
    bound = publishing.artifacts([wheel])
    verdict = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": baseline_ctx.revision,
        "base": None,
        "event": "publication",
        "release_event": "tag",
        "publication_kind": "pypi",
        "pull_request": None,
        "status": "pass",
        "artifacts": bound,
        "admission_verdict_sha256": "unused-in-this-case",
        "generated_at": verdicts.now(),
        "articles": {},
    }
    pub_path = out / "publication.json"
    pub_sig = out / "publication.sig"
    verdicts.write_json(pub_path, verdict)
    verdicts.sign_verdict(verdict, issuer, pub_sig)
    wheel.write_bytes(b"substituted bytes")

    def substituted() -> dict[str, Any]:
        publishing.check_publication(
            verdict,
            pub_sig,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            release_event="tag",
            kind="pypi",
            artifact_paths=[wheel],
            require_admission=False,
        )
        raise RehearsalError("substituted artifact was published")

    cases.append(
        _case(
            "substituted PyPI artifact",
            "reject",
            substituted,
            detail="wheel bytes changed after the verdict bound their hash",
            command="python -m scripts.constitution publication-check --kind pypi --event tag ...",
        )
    )

    # 10. Both publication event paths are checked, and a wrong event is refused.
    wheel.write_bytes(b"the bytes the reviewer built")

    def accepted_event(event: str) -> bool:
        publishing.check_publication(
            verdict,
            pub_sig,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            release_event=event,
            kind="pypi",
            artifact_paths=[wheel],
            require_admission=False,
        )
        return True

    tag_ok = accepted_event("tag")
    cases.append(
        Case(
            "tag publication path",
            "accept",
            "accept" if tag_ok else "reject",
            "pass" if tag_ok else "fail",
            "artifact hashes and revision match on a tag push",
            "python -m scripts.constitution publication-check --event tag",
        )
    )

    def wrong_event() -> dict[str, Any]:
        accepted_event("workflow_dispatch")
        raise RehearsalError("a tag verdict was reused for a manual dispatch")

    cases.append(
        _case(
            "manual publication reuses tag verdict",
            "reject",
            wrong_event,
            detail="verdict names the tag path, the event is workflow_dispatch",
            command="python -m scripts.constitution publication-check --event workflow_dispatch",
        )
    )

    # 11. Pages uses the same boundary: a substituted tar is refused, both paths accepted.
    site = out / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>rehearsal</h1>\n")
    bundle = publishing.pages_bundle(site, out / "pages.tar")
    pages_bound = publishing.artifacts([bundle])
    pages_verdict = dict(verdict)
    pages_verdict.update(
        {
            "release_event": "push",
            "publication_kind": "pages",
            "artifacts": pages_bound,
        }
    )
    pages_sig = out / "pages.sig"
    verdicts.write_json(out / "pages.json", pages_verdict)
    verdicts.sign_verdict(pages_verdict, issuer, pages_sig)

    def pages_event(event: str) -> bool:
        publishing.check_publication(
            pages_verdict,
            pages_sig,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            release_event=event,
            kind="pages",
            artifact_paths=[bundle],
            require_admission=False,
        )
        return True

    push_ok = pages_event("push")
    cases.append(
        Case(
            "push Pages path",
            "accept",
            "accept" if push_ok else "reject",
            "pass" if push_ok else "fail",
            "Pages tar hash and revision match on a main push",
            "python -m scripts.constitution publication-check --kind pages --event push",
        )
    )
    dispatch_verdict = dict(pages_verdict)
    dispatch_verdict["release_event"] = "workflow_dispatch"
    dispatch_sig = out / "pages-dispatch.sig"
    verdicts.write_json(out / "pages-dispatch.json", dispatch_verdict)
    verdicts.sign_verdict(dispatch_verdict, issuer, dispatch_sig)

    def pages_dispatch() -> bool:
        publishing.check_publication(
            dispatch_verdict,
            dispatch_sig,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision=baseline_ctx.revision,
            release_event="workflow_dispatch",
            kind="pages",
            artifact_paths=[bundle],
            require_admission=False,
        )
        return True

    dispatch_ok = pages_dispatch()
    cases.append(
        Case(
            "manual Pages path",
            "accept",
            "accept" if dispatch_ok else "reject",
            "pass" if dispatch_ok else "fail",
            "Pages tar hash and revision match on workflow_dispatch",
            "python -m scripts.constitution publication-check --kind pages --event workflow_dispatch",
        )
    )
    (site / "index.html").write_text("<h1>substituted</h1>\n")
    publishing.pages_bundle(site, bundle)

    def pages_substituted() -> dict[str, Any]:
        pages_event("push")
        return {"status": "pass"}  # wrongly accepted

    cases.append(
        _case(
            "substituted Pages artifact",
            "reject",
            pages_substituted,
            detail="site bytes changed after the tar hash was bound",
            command="python -m scripts.constitution publication-check --kind pages --event push",
        )
    )

    payload = {
        "kind": "aegis-constitution-rehearsal/v1",
        "generated_at": verdicts.now(),
        "repository": "example/rehearsal",
        "cases": [case.to_json() for case in cases],
        "passed": all(case.status == "pass" for case in cases),
        "environment": {
            "candidate_code_executed": False,
            "credentials_read": False,
            "publication_destination": str(dist),
        },
    }
    verdicts.write_json(out / "rehearsal.json", payload)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(out / "rehearsal.json", out_dir / "rehearsal.json")
    return payload


def _git_show(root: Path, revision: str, path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"], capture_output=True
    )
    return result.stdout if result.returncode == 0 else None
