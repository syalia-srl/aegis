"""Produce VERIFY-4 evidence for one candidate revision.

This runs in the external authority repository, never in the candidate. It
runs the permitted case and a deliberate violation for every challenge article
that applies to the candidate, then writes the JSON shape VERIFY-4 consumes.
The candidate's checker is the subject under test; the trust root comes from
this repository.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import tempfile
from pathlib import Path

from scripts.constitution import admission, checks, signatures, verdicts

CHALLENGE = checks.CHALLENGE_ARTICLES


def _case(article, kind, command, expected, observed, reason, status=None):
    ok = observed == expected if status is None else status == "pass"
    return {
        "article": article,
        "kind": kind,
        "command": command,
        "expected": expected,
        "observed": observed,
        "status": "pass" if ok else "fail",
        "reason": reason,
    }


def _context(
    candidate,
    repository,
    revision,
    base,
    trust,
    pr,
    head=None,
    merge_ref=None,
    *,
    execute=True,
    execution_evidence=None,
    execution_origin=None,
    authority_repository="syalia-srl/aegis-authority",
    authority_revision="",
    run_id=None,
    run_attempt=None,
):
    ctx = checks.Context(
        root=candidate,
        repository=repository,
        revision=revision,
        base=base,
        event="admission",
        trust=trust,
        pull_request=pr,
        head=head,
        merge_ref=merge_ref,
        merge_candidate=bool(head),
        external_authority=True,
        execute=execute,
        execution=execution_evidence,
        execution_origin=execution_origin,
        authority_repository=authority_repository,
        authority_revision=authority_revision,
        run_id=run_id,
        run_attempt=run_attempt,
    )
    return admission.prepare(ctx)


def _auth1(ctx, trust):
    new = (ctx.root / "CONSTITUTION.md").read_bytes()
    old = checks._base_constitution(ctx)
    try:
        signatures.verify_chain(
            ctx.repository,
            old,
            new,
            ctx.root,
            trust.maintainer,
            expected_fingerprint=trust.fingerprint,
        )
        permitted, why = "accept", "the signed chain from base to candidate verifies"
    except signatures.SignatureError as exc:
        permitted, why = "reject", str(exc)
    mutated = bytearray(new or b" ")
    mutated[-1] ^= 1
    try:
        signatures.verify(
            signatures.payload(ctx.repository, old, bytes(mutated)),
            ctx.root / ".constitution" / "approval.sig",
            trust.maintainer,
        )
        violation, vwhy = "accept", "a mutated document verified"
    except signatures.SignatureError as exc:
        violation, vwhy = "reject", str(exc)
    return [
        _case(
            "AUTH-1",
            "permitted",
            "python -m scripts.evidence",
            "accept",
            permitted,
            why,
        ),
        _case(
            "AUTH-1",
            "violation",
            "python -m scripts.evidence",
            "reject",
            violation,
            vwhy,
        ),
    ]


def _auth2(ctx, trust):
    permitted = checks.check_auth2(ctx)
    with tempfile.TemporaryDirectory() as tmp:
        fake = Path(tmp) / "trust"
        shutil.copytree(trust.path, fake)
        issuer_key = signatures.allowed_signer_keys(
            fake / "issuers" / "allowed_signers", "verifier"
        )[0]
        (fake / "fingerprint").write_text(signatures.key_fingerprint(issuer_key) + "\n")
        ctx.trust = verdicts.TrustRoot.load(fake, candidate=ctx.root)
        violated = checks.check_auth2(ctx)
        ctx.trust = trust
    return [
        _case(
            "AUTH-2",
            "permitted",
            "python -m scripts.evidence",
            "accept",
            "accept" if permitted.status == "pass" else "reject",
            permitted.reason,
        ),
        _case(
            "AUTH-2",
            "violation",
            "python -m scripts.evidence",
            "reject",
            "accept" if violated.status == "pass" else "reject",
            violated.reason,
        ),
    ]


def _verify2(ctx):
    permitted = checks.check_verify2(ctx)
    saved = dict(checks.CHECKS)
    try:
        checks.CHECKS.pop("SCOPE-2", None)
        violated = checks.check_verify2(ctx)
    finally:
        checks.CHECKS.clear()
        checks.CHECKS.update(saved)
    return [
        _case(
            "VERIFY-2",
            "permitted",
            "python -m scripts.evidence",
            "accept",
            "accept" if permitted.status == "pass" else "reject",
            permitted.reason,
        ),
        _case(
            "VERIFY-2",
            "violation",
            "python -m scripts.evidence",
            "reject",
            "accept" if violated.status == "pass" else "reject",
            violated.reason,
        ),
    ]


def _scope2(ctx):
    """SCOPE-2 is behavioral: run it on the candidate, then show the check
    refuses a skipped case and a missing required file. The second is the
    discovery case: a required member leaves the observed population."""
    permitted = checks.check_scope2(ctx)
    skipped = _scope2_probe(ctx.root, skip=True)
    missing = _scope2_probe(ctx.root, skip=False)
    return [
        _case(
            "SCOPE-2",
            "permitted",
            "python -m scripts.evidence",
            "accept",
            "accept" if permitted.status == "pass" else "reject",
            permitted.reason,
        ),
        _case(
            "SCOPE-2",
            "violation",
            "python -m scripts.evidence",
            "reject",
            "accept" if skipped.status == "pass" else "reject",
            skipped.reason,
        ),
        _case(
            "SCOPE-2",
            "discovery",
            "python -m scripts.evidence",
            "reject",
            "accept" if missing.status == "pass" else "reject",
            missing.reason,
        ),
    ]


def _scope2_probe(root: Path, *, skip: bool):
    """Check a disposable tree: a skipped behavioral module (violation), or a
    missing one (discovery). Both must be refused before the full run."""
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp)
        (probe / "tests").mkdir()
        (probe / "tests/test_scope2_cascade.py").write_text(
            "def test_ok():\n    assert True\n"
        )
        (probe / "tests/test_cascade.py").write_text(
            "def test_ok():\n    assert True\n"
        )
        body = "def test_ok():\n    assert True\n"
        if skip:
            body = (
                "import pytest\npytestmark = pytest.mark.skip(reason='challenge')\n"
                + body
            )
            (probe / "tests/test_scope2_workflow.py").write_text(body)
        ctx = checks.Context(
            root=probe,
            repository="example/scope2-probe",
            revision="0" * 40,
            base=None,
            event="admission",
        )
        return checks.check_scope2(ctx)


def _verify4(ctx, others):
    provisional = [
        _case(
            "VERIFY-4",
            "permitted",
            "python -m scripts.evidence",
            "accept",
            "accept",
            "the assembled evidence is accepted",
            status="pass",
        ),
        _case(
            "VERIFY-4",
            "violation",
            "python -m scripts.evidence",
            "reject",
            "reject",
            "evidence missing an article is rejected",
            status="pass",
        ),
        _case(
            "VERIFY-4",
            "discovery",
            "python -m scripts.evidence",
            "reject",
            "reject",
            "a required member dropped from the observed population is rejected",
            status="pass",
        ),
    ]
    valid = {
        "kind": "aegis-constitution-evidence/v1",
        "repository": ctx.repository,
        "revision": ctx.revision,
        "base": ctx.base,
        "head": ctx.head,
        "merge_ref": ctx.merge_ref,
        "pull_request": ctx.pull_request,
        "tree": ctx.tree,
        "cases": others + provisional,
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "evidence.json"
        path.write_text(json.dumps(valid))
        ctx.evidence = path
        permitted = checks.check_verify4(ctx)
        broken = copy.deepcopy(valid)
        broken["cases"] = [c for c in broken["cases"] if c["article"] != "AUTH-2"]
        path.write_text(json.dumps(broken))
        violated = checks.check_verify4(ctx)
        missing = copy.deepcopy(valid)
        missing["cases"] = [c for c in missing["cases"] if c["article"] != "VERIFY-2"]
        path.write_text(json.dumps(missing))
        discovered = checks.check_verify4(ctx)
    provisional[0]["status"] = "pass" if permitted.status == "pass" else "fail"
    provisional[0]["reason"] = permitted.reason
    provisional[1]["status"] = "pass" if violated.status != "pass" else "fail"
    provisional[1]["reason"] = violated.reason
    provisional[2]["status"] = "pass" if discovered.status != "pass" else "fail"
    provisional[2]["reason"] = discovered.reason
    return provisional


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--trusted-root", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--pull-request", type=int)
    parser.add_argument("--head")
    parser.add_argument("--merge-ref")
    parser.add_argument("--no-execute", action="store_true")
    parser.add_argument("--execution-evidence")
    parser.add_argument("--execution-origin")
    parser.add_argument("--authority-repository", default="syalia-srl/aegis-authority")
    parser.add_argument("--authority-revision", default="")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--run-attempt", type=int)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    trust = verdicts.TrustRoot.load(
        Path(args.trusted_root), candidate=Path(args.candidate)
    )
    ctx = _context(
        Path(args.candidate),
        args.repository,
        args.revision,
        args.base,
        trust,
        args.pull_request,
        args.head,
        args.merge_ref,
        execute=not args.no_execute,
        execution_evidence=Path(args.execution_evidence)
        if args.execution_evidence
        else None,
        execution_origin=Path(args.execution_origin) if args.execution_origin else None,
        authority_repository=args.authority_repository,
        authority_revision=args.authority_revision,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
    )
    cases = []
    cases += _auth1(ctx, trust)
    cases += _auth2(ctx, trust)
    cases += _verify2(ctx)
    cases += _scope2(ctx)
    cases += _verify4(ctx, cases)
    payload = {
        "kind": "aegis-constitution-evidence/v1",
        "repository": ctx.repository,
        "revision": ctx.revision,
        "base": ctx.base,
        "head": ctx.head,
        "merge_ref": ctx.merge_ref,
        "pull_request": ctx.pull_request,
        "tree": ctx.tree,
        "cases": cases,
        "generated_by": "syalia-srl/aegis-authority",
    }
    Path(args.out).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    failed = [c for c in cases if c["status"] != "pass"]
    print(
        json.dumps(
            {
                "evidence": args.out,
                "revision": args.revision,
                "cases": len(cases),
                "failed": failed,
            },
            indent=2,
        )
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
