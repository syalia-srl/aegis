"""Command line for constitutional admission and publication.

Every subcommand prints one JSON document. A non-zero exit is the verdict, so a
workflow reads it directly instead of grepping prose. The commands a reviewer
reruns are named in each article result.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import (
    admission,
    articles,
    checks,
    host,
    inputs,
    promotion,
    publishing,
    rehearsal,
    signatures,
    verdicts,
)


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False))


def _context(args: argparse.Namespace) -> checks.Context:
    root = Path(args.root).resolve()
    trust = None
    if args.trusted_root:
        trust = verdicts.TrustRoot.load(
            Path(args.trusted_root),
            candidate=root,
            fingerprint=getattr(args, "fingerprint", None),
        )
    certificate = Path(args.certificate) if getattr(args, "certificate", None) else None
    certificate_signature = (
        Path(args.certificate_signature)
        if getattr(args, "certificate_signature", None)
        else None
    )
    if certificate and not certificate_signature:
        certificate_signature = certificate.with_suffix(certificate.suffix + ".sig")
    provenance = Path(args.provenance) if getattr(args, "provenance", None) else None
    provenance_signature = (
        Path(args.provenance_signature)
        if getattr(args, "provenance_signature", None)
        else None
    )
    if provenance and not provenance_signature:
        provenance_signature = provenance.with_suffix(provenance.suffix + ".sig")
    evidence = Path(args.evidence) if getattr(args, "evidence", None) else None
    execution_evidence = (
        Path(args.execution_evidence)
        if getattr(args, "execution_evidence", None)
        else None
    )
    execution_origin = (
        Path(args.execution_origin) if getattr(args, "execution_origin", None) else None
    )
    execution_logs = (
        Path(args.execution_logs) if getattr(args, "execution_logs", None) else None
    )
    return checks.Context(
        root=root,
        repository=args.repository,
        revision=args.revision,
        base=args.base or None,
        event=args.event,
        trust=trust,
        certificate=certificate,
        certificate_signature=certificate_signature,
        provenance=provenance,
        provenance_signature=provenance_signature,
        evidence=evidence,
        execution=execution_evidence,
        execution_origin=execution_origin,
        execution_logs=execution_logs,
        authority_repository=getattr(
            args, "authority_repository", "syalia-srl/aegis-authority"
        ),
        authority_revision=getattr(args, "authority_revision", "") or "",
        run_id=getattr(args, "run_id", None),
        run_attempt=getattr(args, "run_attempt", None),
        pull_request=getattr(args, "pull_request", None),
        head=getattr(args, "head", None),
        merge_ref=getattr(args, "merge_ref", None),
        merge_candidate=getattr(args, "merge_candidate", False),
        implementers=set(getattr(args, "implementer", []) or []),
        execute=not getattr(args, "no_execute", False),
        all_articles=getattr(args, "all_articles", False),
        external_authority=getattr(args, "external_authority", False),
    )


def _add_context(
    parser: argparse.ArgumentParser, *, event_choices: tuple[str, ...]
) -> None:
    parser.add_argument("--root", default=".")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--base", default="")
    parser.add_argument("--event", choices=event_choices, default="admission")
    parser.add_argument("--trusted-root")
    parser.add_argument("--fingerprint")
    parser.add_argument("--certificate")
    parser.add_argument("--certificate-signature")
    parser.add_argument("--provenance")
    parser.add_argument("--provenance-signature")
    parser.add_argument("--evidence")
    parser.add_argument("--execution-evidence")
    parser.add_argument("--execution-origin")
    parser.add_argument("--execution-logs")
    parser.add_argument("--authority-repository", default="syalia-srl/aegis-authority")
    parser.add_argument("--authority-revision")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--run-attempt", type=int)
    parser.add_argument("--pull-request", type=int)
    parser.add_argument("--head", help="the PR head when evaluating a merge candidate")
    parser.add_argument("--merge-ref", help="the GitHub refs/pull/<n>/merge commit")
    parser.add_argument("--merge-candidate", action="store_true")
    parser.add_argument("--implementer", action="append", default=[])
    parser.add_argument("--all-articles", action="store_true")
    parser.add_argument("--external-authority", action="store_true")
    parser.add_argument("--no-execute", action="store_true")


def cmd_inventory(args: argparse.Namespace) -> int:
    path = Path(args.constitution)
    inventory = articles.read_inventory(path)
    payload = {
        "ok": inventory.ok,
        "sha256": inventory.sha256,
        "articles": {
            key: {"title": value.title, "sha256": value.sha256}
            for key, value in inventory.articles.items()
        },
        "errors": inventory.errors,
    }
    _print(payload)
    return 0 if inventory.ok else 1


def cmd_verify(args: argparse.Namespace) -> int:
    ctx = _context(args)
    verdict = admission.evaluate(ctx)
    if ctx.event == "publication" and getattr(args, "artifacts", None):
        paths = (
            publishing.files_in(Path(args.artifacts))
            if Path(args.artifacts).is_dir()
            else [Path(args.artifacts)]
        )
        verdict["artifacts"] = publishing.artifacts(paths)
        verdict["publication_kind"] = getattr(args, "kind", None)
        verdict["release_event"] = getattr(args, "release_event", None)
    if args.output:
        verdicts.write_json(Path(args.output), verdict)
    _print(verdict)
    if getattr(args, "require_pull_request", False) and args.pull_request is None:
        print("admission refused: no pull request on the candidate", file=sys.stderr)
        return 1
    return 0 if verdict["status"] == "pass" else 1


def cmd_verify_article(args: argparse.Namespace) -> int:
    ctx = _context(args)
    ctx.paths = ctx.paths_for()
    if ctx.revision not in ("worktree", "HEAD"):
        head = checks.head_revision(ctx.root)
        if head != ctx.revision:
            print(f"checkout is at {head}, not {ctx.revision}", file=sys.stderr)
            return 1
    else:
        ctx.revision = checks.head_revision(ctx.root)
    result = checks.run_article(ctx, args.article)
    _print(result.to_json())
    return 0 if result.status in ("pass", "not_applicable") else 1


def cmd_admit(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    trust = verdicts.TrustRoot.load(
        Path(args.trusted_root), candidate=root, fingerprint=args.fingerprint
    )
    verdict = verdicts.read_json(Path(args.verdict))
    signature = Path(args.signature)
    receipt = admission.check_admission(
        verdict,
        signature,
        trust,
        args.issuer,
        repository=args.repository,
        revision=args.revision,
        base=args.base or None,
        tree=args.tree or None,
        head=args.head,
        merge_ref=args.merge_ref,
    )
    if args.out:
        verdicts.write_json(Path(args.out), receipt)
    _print(receipt)
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    if args.event == "push" and args.ref == "refs/heads/main" and not args.admitted:
        print(
            json.dumps(
                {
                    "status": "reject",
                    "reason": "a direct push to main carries no protected admission verdict",
                    "event": args.event,
                    "ref": args.ref,
                }
            )
        )
        return 1
    _print({"status": "accept", "event": args.event, "ref": args.ref})
    return 0


def cmd_sign_transition(args: argparse.Namespace) -> int:
    old = None if args.old == "absent" else Path(args.old).read_bytes()
    new = None if args.new == "absent" else Path(args.new).read_bytes()
    data = signatures.payload(args.repository, old, new)
    signatures.sign(data, Path(args.key), Path(args.out))
    _print({"payload_sha256": signatures.sha256(data), "signature": args.out})
    return 0


def cmd_sign_verdict(args: argparse.Namespace) -> int:
    value = verdicts.read_json(Path(args.input))
    signatures.sign(
        verdicts.canonical(value),
        Path(args.key),
        Path(args.out),
        namespace=signatures.VERDICT_NAMESPACE,
    )
    _print({"verdict": args.input, "signature": args.out})
    return 0


def cmd_sign_provenance(args: argparse.Namespace) -> int:
    """Sign the exact canonical bytes of a maintainer-authorized roster."""
    from . import provenance

    manifest, payload = provenance.read(Path(args.input))
    signatures.sign(
        payload,
        Path(args.key),
        Path(args.out),
        namespace=provenance.NAMESPACE,
    )
    _print(
        {
            "provenance": args.input,
            "signature": args.out,
            "canonical_sha256": verdicts.digest(manifest),
            "payload_bytes": len(payload),
        }
    )
    return 0


def cmd_validate_inputs(args: argparse.Namespace) -> int:
    """Reject unsafe dispatch inputs before any candidate checkout or shell."""
    try:
        inputs.validate_workflow(
            repository_value=args.repository,
            candidate_ref_value=args.candidate_ref,
            base=args.base,
            head=args.head,
            merge_ref=args.merge_ref,
            pull_request_value=args.pull_request,
            merge_candidate=args.merge_candidate,
            certificate=args.certificate,
            certificate_signature=args.certificate_signature,
            provenance=args.provenance,
            provenance_signature=args.provenance_signature,
            authority_root=Path(args.authority_root),
        )
    except inputs.InputError as exc:
        _print({"status": "reject", "reason": str(exc)})
        return 1
    _print({"status": "accept"})
    return 0


def cmd_execution_origin(args: argparse.Namespace) -> int:
    """Reduce the GitHub Actions API payload to a canonical origin document."""
    from . import execution

    run = verdicts.read_json(Path(args.run))
    jobs = verdicts.read_json(Path(args.jobs))
    artifacts = verdicts.read_json(Path(args.artifacts))
    origin = execution.build_origin(
        repository=args.repository,
        run=run,
        jobs=jobs,
        artifacts=artifacts,
        collected_at=args.collected_at,
    )
    verdicts.write_json(Path(args.out), origin)
    _print(origin)
    return 0


def cmd_certify(args: argparse.Namespace) -> int:
    covered: dict[str, dict[str, str]] = {}
    for item in args.article:
        try:
            article_id, verdict, evidence, reasoning = item.split("=", 3)
        except ValueError as exc:
            raise SystemExit("each --article is ID=verdict=evidence=reasoning") from exc
        covered[article_id] = {
            "verdict": verdict,
            "evidence": evidence,
            "reasoning": reasoning,
        }
    cert = verdicts.certificate(
        reviewer=args.reviewer,
        identities=args.identity,
        repository=args.repository,
        revision=args.revision,
        event=args.event,
        articles=covered,
        pull_request=args.pull_request,
        base=getattr(args, "base", None) or None,
        head=getattr(args, "head", None),
        merge_ref=getattr(args, "merge_ref", None),
    )
    verdicts.write_json(Path(args.out), cert)
    verdicts.sign_certificate(cert, Path(args.key), Path(args.signature))
    _print({"certificate": args.out, "signature": args.signature})
    return 0


def cmd_publication_verdict(args: argparse.Namespace) -> int:
    ctx = _context(args)
    paths = (
        publishing.files_in(Path(args.artifacts))
        if Path(args.artifacts).is_dir()
        else [Path(args.artifacts)]
    )
    ctx.event = "publication"
    ctx.artifacts = Path(args.artifacts)
    verdict = admission.evaluate(ctx)
    verdict["artifacts"] = publishing.artifacts(paths)
    verdict["publication_kind"] = args.kind
    verdict["release_event"] = args.release_event
    if args.admission_verdict:
        admitted = verdicts.read_json(Path(args.admission_verdict))
        verdict["admission_verdict_sha256"] = verdicts.digest(admitted)
    verdicts.write_json(Path(args.output), verdict)
    _print(verdict)
    return 0 if verdict["status"] == "pass" else 1


def cmd_attest_publication(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    trust = verdicts.TrustRoot.load(
        Path(args.trusted_root), candidate=root, fingerprint=args.fingerprint
    )
    admitted = verdicts.read_json(Path(args.admission_verdict))
    receipt = admission.check_admission(
        admitted,
        Path(args.admission_signature),
        trust,
        args.admission_issuer,
        repository=args.repository,
        revision=args.revision,
        base=admitted.get("base"),
        tree=args.tree or admitted.get("tree"),
    )
    paths = (
        publishing.files_in(Path(args.artifacts))
        if Path(args.artifacts).is_dir()
        else [Path(args.artifacts)]
    )
    publication = {
        "kind": verdicts.VERDICT_KIND,
        "repository": args.repository,
        "revision": args.revision,
        "base": admitted.get("base"),
        "event": "publication",
        "release_event": args.release_event,
        "publication_kind": args.kind,
        "pull_request": admitted.get("pull_request"),
        "status": "pass",
        "artifacts": publishing.artifacts(paths),
        "admission_verdict_sha256": receipt["verdict_sha256"],
        "tree": admitted.get("tree") or args.tree,
        "articles": admitted.get("articles") or {},
        "generated_at": verdicts.now(),
    }
    verdicts.write_json(Path(args.out), publication)
    signatures.sign(
        verdicts.canonical(publication),
        Path(args.key),
        Path(args.signature),
        namespace=signatures.VERDICT_NAMESPACE,
    )
    _print({"verdict": args.out, "signature": args.signature, "admission": receipt})
    return 0


def cmd_publication_check(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    trust = verdicts.TrustRoot.load(
        Path(args.trusted_root), candidate=root, fingerprint=args.fingerprint
    )
    artifact_paths = (
        publishing.files_in(Path(args.artifacts))
        if Path(args.artifacts).is_dir()
        else [Path(args.artifacts)]
    )
    verdict = verdicts.read_json(Path(args.verdict))
    admission_verdict = (
        verdicts.read_json(Path(args.admission_verdict))
        if args.admission_verdict
        else None
    )
    receipt = publishing.check_publication(
        verdict,
        Path(args.signature),
        trust,
        args.issuer,
        repository=args.repository,
        revision=args.revision,
        release_event=args.release_event,
        kind=args.kind,
        artifact_paths=artifact_paths,
        admission_verdict=admission_verdict,
        admission_signature=Path(args.admission_signature)
        if args.admission_signature
        else None,
        admission_issuer=args.admission_issuer,
        require_admission=args.require_admission,
        tree=args.tree,
    )
    if args.out:
        verdicts.write_json(Path(args.out), receipt)
    _print(receipt)
    return 0


def cmd_readiness(args: argparse.Namespace) -> int:
    result = host.readiness(host.load(Path(args.snapshot)))
    _print(result)
    return 0 if result["ready"] else 1


def cmd_activation(args: argparse.Namespace) -> int:
    readiness = host.readiness(host.load(Path(args.snapshot)))
    if not readiness["ready"]:
        _print({"status": "refuse", "stage": "host_controls", **readiness})
        return 1
    if not args.verdict or not args.signature:
        _print(
            {
                "status": "refuse",
                "stage": "admission",
                "missing": ["no signed admission verdict"],
            }
        )
        return 1
    trust = verdicts.TrustRoot.load(
        Path(args.trusted_root), candidate=Path(args.root).resolve()
    )
    try:
        receipt = admission.check_admission(
            verdicts.read_json(Path(args.verdict)),
            Path(args.signature),
            trust,
            args.issuer,
            repository=args.repository,
            revision=args.revision,
            base=args.base or None,
            tree=args.tree or None,
        )
    except (
        admission.AdmissionError,
        verdicts.VerdictError,
        signatures.SignatureError,
    ) as exc:
        _print({"status": "refuse", "stage": "admission", "reason": str(exc)})
        return 1
    _print({"status": "ready", "readiness": readiness, "admission": receipt})
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    token = os.environ.get(args.token_env) if args.token_env else None
    try:
        receipt = promotion.promote(
            work=Path(args.work).resolve(),
            repository=args.repository,
            pull_number=args.pull_request,
            target_branch=args.target_branch,
            remote=args.remote,
            trust_path=Path(args.trusted_root),
            verdict_path=Path(args.verdict),
            signature_path=Path(args.signature),
            issuer=args.issuer,
            ssh_key=Path(args.ssh_key),
            key_inventory_path=Path(args.key_inventory),
            expected_key_fingerprint=args.key_fingerprint,
            required_checks=args.check or promotion.DEFAULT_CHECKS,
            token=token,
            dry_run=args.dry_run,
            staging=args.staging,
        )
    except (promotion.PromotionError, verdicts.VerdictError) as exc:
        _print({"status": "refuse", "reason": str(exc)})
        return 1
    if args.out:
        verdicts.write_json(Path(args.out), receipt)
        if args.sign_key:
            promotion.sign_receipt(
                receipt,
                Path(args.sign_key),
                Path(args.signature_out or args.out + ".sig"),
            )
    _print(receipt)
    return 0


def cmd_sign_promotion(args: argparse.Namespace) -> int:
    receipt = verdicts.read_json(Path(args.input))
    promotion.sign_receipt(receipt, Path(args.key), Path(args.out))
    _print({"receipt": args.input, "signature": args.out})
    return 0


def cmd_rehearse(args: argparse.Namespace) -> int:
    result = rehearsal.run(Path(args.out_dir) if args.out_dir else None)
    _print(result)
    return 0 if result["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.constitution")
    sub = parser.add_subparsers(dest="command", required=True)

    inventory = sub.add_parser("inventory", help="read and validate every article")
    inventory.add_argument("--constitution", default="CONSTITUTION.md")
    inventory.set_defaults(func=cmd_inventory)

    verify = sub.add_parser("verify", help="evaluate every applicable article")
    _add_context(verify, event_choices=("admission", "publication"))
    verify.add_argument("--artifacts")
    verify.add_argument("--kind", choices=("pypi", "pages"))
    verify.add_argument("--release-event")
    verify.add_argument("--require-pull-request", action="store_true")
    verify.add_argument("--output")
    verify.set_defaults(func=cmd_verify)

    one = sub.add_parser("verify-article", help="run one article's command")
    one.add_argument("article", choices=articles.ARTICLE_IDS)
    _add_context(one, event_choices=("admission", "publication"))
    one.set_defaults(func=cmd_verify_article)

    admit = sub.add_parser("admit", help="authenticate a signed admission verdict")
    admit.add_argument("--verdict", required=True)
    admit.add_argument("--signature", required=True)
    admit.add_argument("--issuer", default="verifier")
    admit.add_argument("--trusted-root", required=True)
    admit.add_argument("--fingerprint")
    admit.add_argument("--root", default=".")
    admit.add_argument("--repository", required=True)
    admit.add_argument("--revision", required=True)
    admit.add_argument("--base", default="")
    admit.add_argument("--tree")
    admit.add_argument("--head")
    admit.add_argument("--merge-ref")
    admit.add_argument("--out")
    admit.set_defaults(func=cmd_admit)

    gate = sub.add_parser("gate", help="refuse a push that carries no verdict")
    gate.add_argument("--event", required=True)
    gate.add_argument("--ref", required=True)
    gate.add_argument("--admitted", action="store_true")
    gate.set_defaults(func=cmd_gate)

    transition = sub.add_parser("sign-transition", help="sign an amendment payload")
    transition.add_argument("--key", required=True)
    transition.add_argument("--repository", required=True)
    transition.add_argument("--old", required=True, help="path, or the word absent")
    transition.add_argument("--new", required=True, help="path, or the word absent")
    transition.add_argument("--out", required=True)
    transition.set_defaults(func=cmd_sign_transition)

    sign_verdict = sub.add_parser("sign-verdict", help="sign a verdict JSON")
    sign_verdict.add_argument("--key", required=True)
    sign_verdict.add_argument("--input", required=True)
    sign_verdict.add_argument("--out", required=True)
    sign_verdict.set_defaults(func=cmd_sign_verdict)
    sign_provenance = sub.add_parser(
        "sign-provenance", help="sign an implementer provenance statement"
    )
    sign_provenance.add_argument("--key", required=True)
    sign_provenance.add_argument("--input", required=True)
    sign_provenance.add_argument("--out", required=True)
    sign_provenance.set_defaults(func=cmd_sign_provenance)

    validate = sub.add_parser(
        "validate-inputs",
        help="reject unsafe dispatch inputs before any candidate code runs",
    )
    validate.add_argument("--authority-root", required=True)
    validate.add_argument("--repository", required=True)
    validate.add_argument("--candidate-ref", required=True)
    validate.add_argument("--base", required=True)
    validate.add_argument("--head", default="")
    validate.add_argument("--merge-ref", default="")
    validate.add_argument("--pull-request", default="")
    validate.add_argument("--merge-candidate", default="false")
    validate.add_argument("--certificate", default="")
    validate.add_argument("--certificate-signature", default="")
    validate.add_argument("--provenance", default="")
    validate.add_argument("--provenance-signature", default="")
    validate.set_defaults(func=cmd_validate_inputs)

    execution_origin = sub.add_parser(
        "execution-origin",
        help="build the authenticated run/job/artifact origin for execution evidence",
    )
    execution_origin.add_argument("--run", required=True)
    execution_origin.add_argument("--jobs", required=True)
    execution_origin.add_argument("--artifacts", required=True)
    execution_origin.add_argument("--repository", required=True)
    execution_origin.add_argument("--collected-at")
    execution_origin.add_argument("--out", required=True)
    execution_origin.set_defaults(func=cmd_execution_origin)

    certify = sub.add_parser("certify", help="build and sign a review certificate")
    certify.add_argument("--key", required=True)
    certify.add_argument("--reviewer", required=True)
    certify.add_argument("--repository", required=True)
    certify.add_argument("--revision", required=True)
    certify.add_argument(
        "--event", choices=("admission", "publication"), default="admission"
    )
    certify.add_argument("--pull-request", type=int)
    certify.add_argument("--base")
    certify.add_argument("--head")
    certify.add_argument("--merge-ref")
    certify.add_argument("--article", action="append", default=[])
    certify.add_argument("--identity", action="append", default=[])
    certify.add_argument("--out", required=True)
    certify.add_argument("--signature", required=True)
    certify.set_defaults(func=cmd_certify)

    publication = sub.add_parser(
        "publication-verdict", help="bind artifacts to a verdict"
    )
    _add_context(publication, event_choices=("publication",))
    publication.add_argument("--artifacts", required=True)
    publication.add_argument("--kind", choices=("pypi", "pages"), required=True)
    publication.add_argument(
        "--release-event",
        choices=publishing.RELEASE_EVENTS + publishing.PAGES_EVENTS,
        required=True,
    )
    publication.add_argument("--admission-verdict")
    publication.add_argument("--output", required=True)
    publication.set_defaults(func=cmd_publication_verdict)

    attest = sub.add_parser(
        "attest-publication", help="sign artifacts against an admission"
    )
    attest.add_argument("--root", default=".")
    attest.add_argument("--trusted-root", required=True)
    attest.add_argument("--fingerprint")
    attest.add_argument("--repository", required=True)
    attest.add_argument("--revision", required=True)
    attest.add_argument("--kind", choices=("pypi", "pages"), required=True)
    attest.add_argument("--release-event", required=True)
    attest.add_argument("--artifacts", required=True)
    attest.add_argument("--admission-verdict", required=True)
    attest.add_argument("--admission-signature", required=True)
    attest.add_argument("--admission-issuer", default="verifier")
    attest.add_argument("--tree")
    attest.add_argument("--key", required=True)
    attest.add_argument("--out", required=True)
    attest.add_argument("--signature", required=True)
    attest.set_defaults(func=cmd_attest_publication)

    check = sub.add_parser("publication-check", help="recheck bytes before publishing")
    check.add_argument("--root", default=".")
    check.add_argument("--trusted-root", required=True)
    check.add_argument("--fingerprint")
    check.add_argument("--repository", required=True)
    check.add_argument("--revision", required=True)
    check.add_argument("--kind", choices=("pypi", "pages"), required=True)
    check.add_argument("--release-event", required=True)
    check.add_argument("--artifacts", required=True)
    check.add_argument("--verdict", required=True)
    check.add_argument("--signature", required=True)
    check.add_argument("--issuer", default="verifier")
    check.add_argument("--admission-verdict")
    check.add_argument("--admission-signature")
    check.add_argument("--admission-issuer", default="verifier")
    check.add_argument("--require-admission", action="store_true")
    check.add_argument("--tree")
    check.add_argument("--out")
    check.set_defaults(func=cmd_publication_check)

    readiness = sub.add_parser("readiness", help="refuse to claim absent host controls")
    readiness.add_argument("--snapshot", required=True)
    readiness.set_defaults(func=cmd_readiness)

    activation = sub.add_parser(
        "activation",
        help="refuse activation without host controls and an admitted verdict",
    )
    activation.add_argument("--snapshot", required=True)
    activation.add_argument("--root", default=".")
    activation.add_argument("--trusted-root", default="")
    activation.add_argument("--repository", default="")
    activation.add_argument("--revision", default="")
    activation.add_argument("--base", default="")
    activation.add_argument("--tree")
    activation.add_argument("--verdict")
    activation.add_argument("--signature")
    activation.add_argument("--issuer", default="verifier")
    activation.set_defaults(func=cmd_activation)

    rehearse = sub.add_parser(
        "rehearse", help="run disposable positive and negative cases"
    )
    rehearse.add_argument("--out-dir")
    rehearse.set_defaults(func=cmd_rehearse)

    promote = sub.add_parser(
        "promote",
        help="advance a protected ref to one exact admitted merge candidate",
    )
    promote.add_argument(
        "--work", required=True, help="empty or candidate git worktree"
    )
    promote.add_argument("--repository", required=True)
    promote.add_argument("--pull-request", type=int, required=True)
    promote.add_argument("--target-branch", required=True)
    promote.add_argument("--remote", default="https://github.com")
    promote.add_argument("--trusted-root", required=True)
    promote.add_argument("--verdict", required=True)
    promote.add_argument("--signature", required=True)
    promote.add_argument("--issuer", default="verifier")
    promote.add_argument("--ssh-key", required=True)
    promote.add_argument("--key-inventory", required=True)
    promote.add_argument("--key-fingerprint", required=True)
    promote.add_argument("--check", action="append", default=[])
    promote.add_argument("--token-env", default="GITHUB_TOKEN")
    promote.add_argument("--dry-run", action="store_true")
    promote.add_argument(
        "--staging",
        action="store_true",
        help="rehearse against refs/heads/promotion-staging, not the PR base",
    )
    promote.add_argument("--out")
    promote.add_argument("--sign-key")
    promote.add_argument("--signature-out")
    promote.set_defaults(func=cmd_promote)

    sign_promotion = sub.add_parser("sign-promotion", help="sign a promotion receipt")
    sign_promotion.add_argument("--key", required=True)
    sign_promotion.add_argument("--input", required=True)
    sign_promotion.add_argument("--out", required=True)
    sign_promotion.set_defaults(func=cmd_sign_promotion)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (
        admission.AdmissionError,
        articles.ConstitutionError,
        checks.CheckError,
        inputs.InputError,
        publishing.PublicationError,
        rehearsal.RehearsalError,
        signatures.SignatureError,
        verdicts.VerdictError,
        OSError,
    ) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
