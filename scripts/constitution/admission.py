"""Evaluate every applicable article and aggregate one admission verdict.

The verdict is plain JSON so it can be signed by a designated issuer and checked
again by a publisher. A missing verdict, an unresolved applicability decision or
an inventory error is a failing verdict; there is no "best effort" path.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import articles, checks, identity, verdicts


class AdmissionError(RuntimeError):
    """The candidate could not be evaluated at all."""


def prepare(ctx: checks.Context) -> checks.Context:
    ctx.root = ctx.root.resolve()
    head = checks.head_revision(ctx.root)
    if ctx.revision not in ("worktree", "HEAD") and head != ctx.revision:
        raise AdmissionError(
            f"checkout is at {head}, not the candidate revision {ctx.revision}; "
            "an admission verdict must judge the exact candidate"
        )
    ctx.revision = head if ctx.revision in ("worktree", "HEAD") else ctx.revision
    parents = checks._git(ctx.root, "rev-list", "--parents", "-n1", ctx.revision)
    parts = parents.stdout.split()
    if not parts:
        raise AdmissionError(f"{ctx.revision} is not a commit in this checkout")
    ctx.tree = checks._git(
        ctx.root, "rev-parse", f"{ctx.revision}^{{tree}}"
    ).stdout.strip()
    if ctx.merge_candidate:
        if len(parts) != 3:
            raise AdmissionError(f"{ctx.revision} is not a two-parent merge candidate")
        if ctx.base and not parts[1].startswith(ctx.base[:12]):
            raise AdmissionError(
                f"merge candidate's first parent {parts[1]} is not base {ctx.base}"
            )
        if ctx.head and not parts[2].startswith(ctx.head[:12]):
            raise AdmissionError(
                f"merge candidate's second parent {parts[2]} is not head {ctx.head}"
            )
        ctx.candidate_kind = "merge"
    ctx.implementers = identity.collect(
        ctx.root, ctx.base, ctx.revision, extra=sorted(ctx.implementers)
    )
    ctx.signed_keys |= identity.signed_commit_keys(ctx.root, ctx.base, ctx.revision)
    try:
        ctx.paths = ctx.paths_for()
    except articles.ConstitutionError as exc:
        raise AdmissionError(str(exc)) from exc
    return ctx


def evaluate(ctx: checks.Context) -> dict[str, Any]:
    ctx = prepare(ctx)
    inventory_path = ctx.root / "CONSTITUTION.md"
    if not inventory_path.is_file():
        inventory = articles.Inventory(
            articles={}, sha256="", errors=["CONSTITUTION.md is absent"]
        )
    else:
        inventory = articles.read_inventory(inventory_path)

    base_has = (
        checks.git_blob(ctx.root, ctx.base, "CONSTITUTION.md") is not None
        if ctx.base
        else False
    )
    results: dict[str, checks.Result] = {}
    for article_id in articles.ARTICLE_IDS:
        if article_id == "VERIFY-1":
            continue
        if ctx.all_articles:
            on, reason = True, "the adoption audit evaluates every article"
        else:
            on, reason = articles.applicable(
                article_id, ctx.event, ctx.paths, base_has_constitution=base_has
            )
        if not on:
            results[article_id] = checks.Result(
                article_id, "not_applicable", reason, checks._command(article_id)
            )
            continue
        try:
            results[article_id] = checks.run_article(ctx, article_id)
        except (checks.CheckError, verdicts.VerdictError, OSError) as exc:
            results[article_id] = checks.Result(
                article_id,
                "fail",
                f"check could not run: {exc}",
                checks._command(article_id),
            )

    blocking = {
        article_id: result
        for article_id, result in results.items()
        if result.status in ("fail", "unresolved")
    }
    if not inventory.ok:
        verify1 = checks.Result(
            "VERIFY-1",
            "fail",
            "article inventory is not safe to admit: " + "; ".join(inventory.errors),
            checks._command("VERIFY-1"),
        )
    elif blocking:
        verify1 = checks.Result(
            "VERIFY-1",
            "fail",
            "blocking verdicts: " + ", ".join(sorted(blocking)),
            checks._command("VERIFY-1"),
        )
    else:
        evaluated = [
            article_id
            for article_id, result in results.items()
            if result.status == "pass"
        ]
        verify1 = checks.Result(
            "VERIFY-1",
            "pass",
            f"{len(evaluated)} applicable articles passed; "
            f"{len(articles.ARTICLE_IDS) - len(evaluated) - 1} did not apply",
            checks._command("VERIFY-1"),
        )
    results["VERIFY-1"] = verify1

    status = (
        "pass"
        if inventory.ok
        and all(
            result.status in ("pass", "not_applicable") for result in results.values()
        )
        else "fail"
    )
    return {
        "kind": verdicts.VERDICT_KIND,
        "repository": ctx.repository,
        "revision": ctx.revision,
        "base": ctx.base,
        "head": ctx.head,
        "tree": ctx.tree,
        "candidate_kind": ctx.candidate_kind,
        "event": ctx.event,
        "pull_request": ctx.pull_request,
        "status": status,
        "constitution_sha256": inventory.sha256,
        "inventory": {
            "articles": list(inventory.articles),
            "errors": inventory.errors,
            "warnings": inventory.warnings,
        },
        "context": checks.json_safe(checks.context_dict(ctx)),
        "articles": {key: value.to_json() for key, value in results.items()},
        "generated_at": verdicts.now(),
    }


def require_pass(verdict: dict[str, Any]) -> None:
    if verdict.get("status") != "pass":
        failed = [
            key
            for key, value in (verdict.get("articles") or {}).items()
            if value.get("status") in ("fail", "unresolved")
        ]
        raise AdmissionError(
            "admission refused; blocking verdicts: "
            + (", ".join(failed) or "inventory")
        )


def check_admission(
    verdict: dict[str, Any],
    signature: Path,
    trust: verdicts.TrustRoot,
    issuer: str,
    *,
    repository: str,
    revision: str,
    base: str | None,
    tree: str | None = None,
) -> dict[str, Any]:
    proof = verdicts.verify_verdict(
        verdict,
        signature,
        trust,
        issuer,
        repository=repository,
        revision=revision,
        event="admission",
    )
    if verdict.get("base") != base:
        raise verdicts.VerdictError(
            f"verdict was evaluated against base {verdict.get('base')!r}, not {base!r}"
        )
    if tree is not None and verdict.get("tree") != tree:
        raise verdicts.VerdictError(
            f"verdict covers tree {verdict.get('tree')!r}, candidate tree is {tree!r}"
        )
    require_pass(verdict)
    return {
        "kind": verdicts.ADMISSION_KIND,
        "repository": repository,
        "revision": revision,
        "base": base,
        "tree": verdict.get("tree"),
        "candidate_kind": verdict.get("candidate_kind", "head"),
        "issuer": proof["issuer"],
        "issuer_fingerprint": proof["fingerprint"],
        "verdict_sha256": proof["digest"],
        "accepted_at": verdicts.now(),
    }
