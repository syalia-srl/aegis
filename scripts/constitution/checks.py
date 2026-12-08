"""One mechanical check per article, and the evidence each one records.

Every check receives the same context and returns a result that names the
command a reviewer can rerun. A check that cannot decide returns ``unresolved``;
that is a blocking verdict, not a pass. Checks read candidate files and, when a
test command is explicitly requested, run the candidate's tests in a clean
environment with no publication credentials.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, cast

from . import articles, execution, provenance, signatures, verdicts


class CheckError(RuntimeError):
    """A check could not run against the candidate it was given."""


@dataclass
class Context:
    root: Path
    repository: str
    revision: str
    base: str | None
    event: str
    trust: verdicts.TrustRoot | None = None
    certificate: Path | None = None
    certificate_signature: Path | None = None
    certificate_proof: dict[str, Any] | None = None
    certificate_error: str | None = None
    provenance: Path | None = None
    provenance_signature: Path | None = None
    provenance_proof: provenance.Proof | None = None
    provenance_error: str | None = None
    evidence: Path | None = None
    artifacts: Path | None = None
    execution: Path | None = None
    execution_origin: Path | None = None
    execution_logs: Path | None = None
    execution_proof: execution.Proof | None = None
    execution_error: str | None = None
    require_execution_isolation: bool = True
    authority_repository: str = "syalia-srl/aegis-authority"
    authority_revision: str = ""
    run_id: int | None = None
    run_attempt: int | None = None
    pull_request: int | None = None
    head: str | None = None
    merge_ref: str | None = None
    merge_candidate: bool = False
    implementers: set[str] = field(default_factory=set)
    signed_keys: set[str] = field(default_factory=set)
    execute: bool = True
    all_articles: bool = False
    external_authority: bool = False
    candidate_kind: str = "head"
    tree: str = ""

    @property
    def checker_changed(self) -> bool:
        return bool(articles.matches(self.paths, articles.CHECKER_PATHS))

    def paths_for(self) -> list[str]:
        if not self.base:
            return [
                "CONSTITUTION.md",
                ".constitution/approval.sig",
                ".constitution/authority/allowed_signers",
                *articles.CHECKER_PATHS,
            ]
        return articles.changed_paths(self.root, self.base)

    paths: list[str] = field(default_factory=list)


@dataclass
class Result:
    article: str
    status: str  # pass | fail | unresolved | not_applicable
    reason: str
    command: str
    evidence: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "article": self.article,
            "status": self.status,
            "reason": self.reason,
            "command": self.command,
            "evidence": self.evidence,
        }


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )


def git_blob(root: Path, revision: str, path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"],
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def head_revision(root: Path) -> str:
    result = _git(root, "rev-parse", "HEAD")
    if result.returncode != 0:
        raise CheckError(result.stderr.strip() or "not a git revision")
    return result.stdout.strip()


def _python_sources(root: Path) -> list[Path]:
    candidates = [root / "src" / "aegis", root / "aegis", root / "scripts"]
    found: list[Path] = []
    for base in candidates:
        if base.is_dir():
            found.extend(
                path
                for path in base.rglob("*.py")
                if "__pycache__" not in path.parts
                and "/constitution/" not in path.as_posix()
            )
    return sorted(set(found))


def _scan(sources: list[Path], patterns: dict[str, str], root: Path) -> list[str]:
    hits: list[str] = []
    for path in sources:
        text = path.read_text(errors="replace")
        for label, pattern in patterns.items():
            if re.search(pattern, text):
                try:
                    shown = path.relative_to(root)
                except ValueError:
                    shown = path
                hits.append(f"{shown}: {label}")
    return hits


def _run_tests(ctx: Context, nodes: list[str], min_passed: int = 1) -> tuple[bool, str]:
    """Run every required test file and insist each one really ran.

    A candidate cannot pass by deleting a required file, skipping a test or
    selecting a subset: every declared file must exist, pytest must report no
    skip, failure or error, and at least ``min_passed`` tests must pass.
    """
    if not ctx.execute:
        return True, "test execution disabled by caller"
    missing = [node for node in nodes if not (ctx.root / node.split("::")[0]).is_file()]
    if missing:
        return False, "required test file is missing: " + ", ".join(missing)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": str(ctx.root / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            *nodes,
        ],
        cwd=ctx.root,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    text = (result.stdout + result.stderr).strip()
    tail = text.splitlines()[-1:] or [""]
    summary = tail[0][-300:]
    if re.search(r"\b(?:skipped|xfailed|xpassed|deselected)\b", summary, re.I):
        return False, "a required test was skipped: " + summary
    if result.returncode != 0:
        return False, summary
    passed = re.search(r"\b(\d+) passed\b", summary)
    if passed is None:
        return False, "no required test ran: " + summary
    if int(passed.group(1)) < min_passed:
        return (
            False,
            f"only {passed.group(1)} of at least {min_passed} required tests "
            "passed: " + summary,
        )
    return True, summary


def _base_constitution(ctx: Context) -> bytes | None:
    if not ctx.base:
        return None
    return git_blob(ctx.root, ctx.base, "CONSTITUTION.md")


def _command(article_id: str) -> str:
    return (
        f"python -m scripts.constitution verify-article {article_id} "
        "--repository <owner/name> --revision <sha> --base <sha> --event admission "
        "--trusted-root <outside-candidate>"
    )


def check_auth1(ctx: Context) -> Result:
    new = (
        (ctx.root / "CONSTITUTION.md").read_bytes()
        if (ctx.root / "CONSTITUTION.md").is_file()
        else None
    )
    old = _base_constitution(ctx)
    if old == new:
        return Result(
            "AUTH-1",
            "pass",
            "CONSTITUTION.md did not move; no transition to sign",
            _command("AUTH-1"),
        )
    if ctx.trust is None:
        return Result(
            "AUTH-1", "fail", "no independently obtained trust root", _command("AUTH-1")
        )
    try:
        proof = signatures.verify_chain(
            ctx.repository,
            old,
            new,
            ctx.root,
            ctx.trust.maintainer,
            expected_fingerprint=ctx.trust.fingerprint,
        )
    except signatures.SignatureError as exc:
        return Result("AUTH-1", "fail", str(exc), _command("AUTH-1"))
    transitions = proof["transitions"]
    evidence = [
        f"fingerprint={proof['fingerprint']}",
        f"transitions={len(transitions)}",
        *[
            f"{step['signature']}: {step['old']} -> {step['new']}"
            for step in transitions
        ],
    ]
    if not ctx.trust.external:
        return Result(
            "AUTH-1",
            "unresolved",
            "the signature chain verifies under a trust root derived from the "
            "candidate; maintainer control is not independently authenticated",
            _command("AUTH-1"),
            evidence,
        )
    return Result(
        "AUTH-1",
        "pass",
        f"signed transition chain verified under {proof['fingerprint']} "
        f"({len(transitions)} step{'s' if len(transitions) != 1 else ''})",
        _command("AUTH-1"),
        evidence,
    )


def check_auth2(ctx: Context) -> Result:
    if ctx.trust is None:
        return Result(
            "AUTH-2", "fail", "no independently obtained trust root", _command("AUTH-2")
        )
    enrolled = ctx.root / ".constitution" / "authority" / "allowed_signers"
    try:
        enrolled_fingerprint = signatures.fingerprint_of_allowed_signers(enrolled)
    except (OSError, signatures.SignatureError) as exc:
        return Result(
            "AUTH-2",
            "fail",
            f"candidate enrollment is unusable: {exc}",
            _command("AUTH-2"),
        )
    if enrolled_fingerprint != ctx.trust.fingerprint:
        return Result(
            "AUTH-2",
            "fail",
            f"candidate enrolls {enrolled_fingerprint}, trusted root pins {ctx.trust.fingerprint}",
            _command("AUTH-2"),
        )
    if not ctx.trust.external:
        return Result(
            "AUTH-2",
            "unresolved",
            "the trust root is not independently authenticated; a candidate-derived "
            "copy establishes internal consistency only",
            _command("AUTH-2"),
            [f"fingerprint={enrolled_fingerprint}"],
        )
    base_has = _base_constitution(ctx) is not None
    if not base_has and not ctx.external_authority:
        return Result(
            "AUTH-2",
            "unresolved",
            "initial adoption only bootstraps the pinned key; no independently "
            "administered authority or enforcement snapshot was supplied",
            _command("AUTH-2"),
            [f"fingerprint={enrolled_fingerprint}", f"trust_root={ctx.trust.path}"],
        )
    if base_has:
        edits = articles.matches(ctx.paths, articles.ENFORCEMENT_PATHS)
        if edits:
            return Result(
                "AUTH-2",
                "fail",
                "candidate edits its own enforcement inputs: " + ", ".join(edits[:8]),
                _command("AUTH-2"),
            )
    return Result(
        "AUTH-2",
        "pass",
        "trust anchor is outside the candidate, enrolled key matches the pin, "
        + (
            "initial adoption bootstraps enforcement"
            if not base_has
            else "enforcement inputs unchanged"
        ),
        _command("AUTH-2"),
        [f"fingerprint={enrolled_fingerprint}", f"trust_root={ctx.trust.path}"],
    )


def check_verify2(ctx: Context) -> Result:
    registered = set(CHECKS) | {"VERIFY-1"}
    missing = set(articles.ARTICLE_IDS) - registered
    if missing:
        return Result(
            "VERIFY-2",
            "fail",
            "no command for: " + ", ".join(sorted(missing)),
            _command("VERIFY-2"),
        )
    return Result(
        "VERIFY-2",
        "pass",
        "every article ID dispatches to a check that exits non-zero on violation",
        _command("VERIFY-2"),
        [f"commands={len(registered)}"],
    )


def judgment_articles(ctx: Context) -> set[str]:
    return {
        article_id
        for article_id in ("HARNESS-3", "SCOPE-1", "SCOPE-2")
        if applicable(ctx, article_id)
    }


def applicable(ctx: Context, article_id: str) -> bool:
    if ctx.all_articles:
        return True
    base_has = _base_constitution(ctx) is not None
    return articles.applicable(
        article_id, ctx.event, ctx.paths, base_has_constitution=base_has
    )[0]


def range_commits(ctx: Context) -> list[str]:
    """Every commit an implementer roster must account for, in order.

    For a merge candidate the forge creates the merge commit; it is not an
    implementer's work. The roster covers ``base..head`` so the merge commit
    itself is never counted as evidence of who implemented the change.
    """
    if not ctx.base:
        return []
    target = ctx.head if ctx.merge_candidate and ctx.head else ctx.revision
    result = _git(ctx.root, "rev-list", "--reverse", f"{ctx.base}..{target}")
    if result.returncode != 0:
        raise CheckError(result.stderr.strip() or "cannot list the candidate range")
    return result.stdout.split()


def authenticate_certificate(ctx: Context, required: set[str]) -> dict[str, Any]:
    """Authenticate the certificate bytes once; every judgment check reuses it.

    The signature covers the exact canonical bytes read from disk, not a
    re-serialization of a possibly different document. A failed authentication
    is cached so HARNESS-3 cannot read a forged per-article verdict after
    VERIFY-3 has already refused the certificate.
    """
    if ctx.certificate_proof is not None:
        covered = set(ctx.certificate_proof.get("articles") or [])
        missing = required - covered
        if missing:
            raise verdicts.VerdictError(
                "certificate does not cover: " + ", ".join(sorted(missing))
            )
        return ctx.certificate_proof
    if ctx.certificate_error is not None:
        raise verdicts.VerdictError(ctx.certificate_error)
    if ctx.certificate is None or ctx.certificate_signature is None:
        message = (
            "judgment needed for "
            + ", ".join(sorted(required))
            + " but no certificate was supplied"
        )
        ctx.certificate_error = message
        raise verdicts.VerdictError(message)
    if ctx.trust is None:
        message = "no trusted reviewer root"
        ctx.certificate_error = message
        raise verdicts.VerdictError(message)
    try:
        proof = verdicts.verify_certificate_file(
            ctx.certificate,
            ctx.certificate_signature,
            ctx.trust,
            repository=ctx.repository,
            revision=ctx.revision,
            event=ctx.event,
            pull_request=ctx.pull_request,
            required_articles=required,
            implementers=ctx.implementers,
            signed_keys=ctx.signed_keys,
            base=ctx.base,
            head=ctx.head,
            merge_ref=ctx.merge_ref,
            tree=ctx.tree or None,
        )
    except (verdicts.VerdictError, signatures.SignatureError) as exc:
        ctx.certificate_error = str(exc)
        raise verdicts.VerdictError(str(exc)) from exc
    ctx.certificate_proof = proof
    return proof


def authenticate_provenance(
    ctx: Context, certificate: dict[str, Any]
) -> provenance.Proof:
    """Verify the maintainer-signed roster that separates reviewer from worker."""
    if ctx.provenance_proof is not None:
        return ctx.provenance_proof
    if ctx.provenance_error is not None:
        raise verdicts.VerdictError(ctx.provenance_error)
    if ctx.provenance is None or ctx.provenance_signature is None:
        message = "no authenticated implementer provenance was supplied"
        ctx.provenance_error = message
        raise verdicts.VerdictError(message)
    if ctx.trust is None:
        message = "no trusted maintainer root for implementer provenance"
        ctx.provenance_error = message
        raise verdicts.VerdictError(message)
    try:
        manifest, _ = provenance.read(ctx.provenance)
        proof = provenance.verify(
            manifest,
            ctx.provenance_signature,
            ctx.trust,
            repository=ctx.repository,
            revision=ctx.revision,
            base=ctx.base,
            head=ctx.head,
            merge_ref=ctx.merge_ref,
            tree=ctx.tree or None,
            pull_request=ctx.pull_request,
            range_commits=range_commits(ctx),
            reviewer_principal=certificate.get("reviewer"),
            reviewer_fingerprint=certificate.get("fingerprint"),
        )
    except (provenance.ProvenanceError, signatures.SignatureError) as exc:
        ctx.provenance_error = str(exc)
        raise verdicts.VerdictError(str(exc)) from exc
    ctx.provenance_proof = proof
    return proof


def check_verify3(ctx: Context) -> Result:
    required = judgment_articles(ctx)
    if not required:
        return Result(
            "VERIFY-3",
            "not_applicable",
            "no judgment article applies",
            _command("VERIFY-3"),
        )
    try:
        proof = authenticate_certificate(ctx, required)
    except verdicts.VerdictError as exc:
        return Result("VERIFY-3", "fail", str(exc), _command("VERIFY-3"))
    if ctx.provenance is not None:
        try:
            roster = authenticate_provenance(ctx, proof)
        except verdicts.VerdictError as exc:
            return Result("VERIFY-3", "fail", str(exc), _command("VERIFY-3"))
        return Result(
            "VERIFY-3",
            "pass",
            f"{proof['reviewer']} signed {', '.join(proof['articles'])} and "
            f"{roster.reviewer_task} is disjoint from "
            f"{len(roster.implementer_tasks)} implementer tasks and "
            f"{len(roster.implementer_sessions)} implementer sessions",
            _command("VERIFY-3"),
            [
                f"reviewer_key={proof['fingerprint']}",
                f"provenance_sha256={roster.digest}",
                f"provenance_fingerprint={roster.fingerprint}",
                f"reviewer_task={roster.reviewer_task}",
                f"reviewer_session={roster.reviewer_session}",
                f"implementer_tasks={len(roster.implementer_tasks)}",
                f"implementer_sessions={len(roster.implementer_sessions)}",
                f"commits={len(roster.commits)}",
            ],
        )
    if not ctx.signed_keys:
        # A forge signs the merges it makes; that signature is not the
        # implementer's identity and is ignored. The constitution does not
        # require a signed history, so an independently sourced roster signed by
        # the ratified maintainer key is the other way to establish who
        # implemented the exact range. Without either, independence cannot be
        # established and the conservative answer is unresolved.
        return Result(
            "VERIFY-3",
            "unresolved",
            "judgment needs a verified implementer signature or authenticated "
            "implementer provenance; the range has no verified non-merge "
            "signature and no signed task/session roster, and a forge merge "
            "signature does not count",
            _command("VERIFY-3"),
        )
    return Result(
        "VERIFY-3",
        "pass",
        f"{proof['reviewer']} signed {', '.join(proof['articles'])} and took no part in the change",
        _command("VERIFY-3"),
        [
            f"reviewer_key={proof['fingerprint']}",
            "signed_commits_checked=True",
        ],
    )


CHALLENGE_ARTICLES = ("AUTH-1", "AUTH-2", "VERIFY-2", "VERIFY-4", "SCOPE-2")


def _binding_fault(evidence: dict[str, Any], ctx: Context) -> str | None:
    """The first identity field that does not name this exact candidate."""
    expected = {
        "repository": ctx.repository,
        "revision": ctx.revision,
        "base": ctx.base,
        "head": ctx.head,
        "merge_ref": ctx.merge_ref,
        "pull_request": ctx.pull_request,
        "tree": ctx.tree or None,
    }
    for key, value in expected.items():
        if value is None:
            continue
        if evidence.get(key) != value:
            return (
                f"evidence {key} is {evidence.get(key)!r}, candidate has {value!r}"
            )
    return None


def check_verify4(ctx: Context) -> Result:
    if not applicable(ctx, "VERIFY-4"):
        return Result(
            "VERIFY-4",
            "not_applicable",
            "no checker, input, guarantee or adopted baseline changed",
            _command("VERIFY-4"),
        )
    if ctx.evidence is None:
        return Result(
            "VERIFY-4",
            "fail",
            "no challenge evidence for this candidate",
            _command("VERIFY-4"),
        )
    try:
        evidence = verdicts.read_json(ctx.evidence)
    except verdicts.VerdictError as exc:
        return Result("VERIFY-4", "fail", str(exc), _command("VERIFY-4"))
    fault = _binding_fault(evidence, ctx)
    if fault:
        return Result("VERIFY-4", "fail", fault, _command("VERIFY-4"))
    cases = evidence.get("cases") or []
    required = [
        article_id for article_id in CHALLENGE_ARTICLES if applicable(ctx, article_id)
    ]
    failures: list[str] = []
    for article_id in required:
        kinds = {
            case.get("kind") for case in cases if case.get("article") == article_id
        }
        needs = {"permitted", "violation"}
        if article_id in articles.POPULATION_ARTICLES:
            needs.add("discovery")
        missing = needs - kinds
        if missing:
            failures.append(f"{article_id} lacks " + ", ".join(sorted(missing)))
            continue
        for case in (case for case in cases if case.get("article") == article_id):
            if case.get("status") != "pass":
                failures.append(f"{article_id} {case.get('kind')} case did not pass")
            if not str(case.get("command") or "").strip():
                failures.append(
                    f"{article_id} {case.get('kind')} case names no command"
                )
            expected = "accept" if case.get("kind") == "permitted" else "reject"
            if case.get("observed") != expected:
                failures.append(
                    f"{article_id} {case.get('kind')} observed {case.get('observed')!r}, expected {expected!r}"
                )
    if failures:
        return Result("VERIFY-4", "fail", "; ".join(failures), _command("VERIFY-4"))
    return Result(
        "VERIFY-4",
        "pass",
        "permitted and violating cases reproduced on the final candidate for "
        + ", ".join(required),
        _command("VERIFY-4"),
        [f"evidence={ctx.evidence}", f"cases={len(cases)}"],
    )


MODEL_DATA_CANDIDATES = (
    "src/aegis/data/models.json",
    "aegis/data/models.json",
)

# An external value may be public only when it names where it came from. These
# keys would describe a provider account rather than public metadata, so they
# must come from the installed harness, not from the vendored catalogue.
ACCOUNT_INFORMATION_KEYS = frozenset(
    {
        "account",
        "account_id",
        "api_key",
        "apikey",
        "auth",
        "authorization",
        "balance",
        "credits",
        "credential",
        "credentials",
        "email",
        "login",
        "oauth",
        "password",
        "quota",
        "subscription",
        "token",
        "tokens",
        "usage",
        "user",
    }
)
HTTP_URL_RE = re.compile(r"^https?://\S+$")


def _http_url(value: object) -> bool:
    return isinstance(value, str) and bool(HTTP_URL_RE.match(value.strip()))


def _one_source(value: object) -> str | None:
    """The single source a declaration names, or None when it names none or several."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list) and len(value) == 1:
        return _one_source(value[0])
    return None


def _several_sources(value: object) -> bool:
    return isinstance(value, list) and len(value) > 1


def _account_information(value: object, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            label = f"{path}.{key}".lstrip(".")
            if str(key).lower() in ACCOUNT_INFORMATION_KEYS:
                hits.append(label)
            hits.extend(_account_information(item, label))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            hits.extend(_account_information(item, f"{path}[{index}]"))
    return hits


def _catalog_group_source(data: dict[str, Any]) -> tuple[str | None, bool]:
    """The source a catalogue declares for all its model values, if one is clear.

    The second item is true when the declaration names several sources, which
    only makes a value ambiguous if that value does not name its own source.
    """
    if "source" in data:
        named = _one_source(data["source"])
        return named, named is None and _several_sources(data["source"])
    for key in ("source_url", "url"):
        if _http_url(data.get(key)):
            return cast(str, data[key]).strip(), False
    return None, False


def _attribution(
    record: dict[str, Any],
    group: str | None,
    group_ambiguous: bool,
    *,
    label: str,
    url_keys: tuple[str, ...],
) -> tuple[str | None, str | None]:
    """The source a record names, or why it names none.

    A record may name its own source as text, which is enough: the article asks
    for an identifiable source, not a URL or a record in one particular index.
    A record that names nothing inherits the group declaration, and inherits
    ambiguity with it.
    """
    if "source" in record:
        named = _one_source(record["source"])
        if named:
            return named, None
        if _several_sources(record["source"]):
            return None, f"{label} names several sources"
        return None, f"{label} names an empty source"
    for key in url_keys:
        if _http_url(record.get(key)):
            return cast(str, record[key]).strip(), None
    if group is not None:
        return group, None
    if group_ambiguous:
        return None, (
            f"{label} inherits a catalogue that names several sources "
            "without saying which one applies"
        )
    return None, f"{label} names no source and the catalogue declares none"


def _catalog_fault(data: object) -> tuple[str, str] | None:
    """Why a shipped catalogue cannot be certified, as a blocking status and reason.

    HARNESS-1 asks only that the source of each public value be identifiable and
    that provider account information stay in the installed harness. Schema and
    data-quality defects belong to the loader (``aegis.ranking.valid``); they
    stop this check from reading attribution and are reported as ``unresolved``,
    never as a constitutional violation.
    """
    if not isinstance(data, dict):
        return (
            "unresolved",
            "the provider catalogue is not a JSON object, so attribution "
            "cannot be inspected",
        )
    catalog = cast(dict[str, Any], data)
    account = _account_information(data)
    if account:
        return (
            "fail",
            "the provider catalogue carries account information that must come "
            "from the installed harness: " + ", ".join(account[:6]),
        )
    models = catalog.get("models")
    if models is None:
        models = {}
    if not isinstance(models, dict):
        return (
            "unresolved",
            "the model records are not a JSON object, so attribution cannot be "
            "inspected",
        )
    group, group_ambiguous = _catalog_group_source(catalog)
    for name, entry in models.items():
        if not isinstance(entry, dict):
            return (
                "unresolved",
                f"model {name!r} is not a record, so its attribution cannot be "
                "inspected",
            )
        _, problem = _attribution(
            entry,
            group,
            group_ambiguous,
            label=f"model {name!r}",
            url_keys=("source_url", "url"),
        )
        if problem:
            return "fail", problem
    offers = catalog.get("offers")
    if offers is not None:
        if not isinstance(offers, dict):
            return (
                "unresolved",
                "offers is not a JSON object, so attribution cannot be inspected",
            )
        offer_group = _one_source(catalog.get("catalog_source"))
        if offer_group is None and _http_url(catalog.get("catalog_source_url")):
            offer_group = cast(str, catalog["catalog_source_url"]).strip()
        for name, offer in offers.items():
            if not isinstance(offer, dict):
                return (
                    "unresolved",
                    f"offer {name!r} is not a record, so its attribution cannot "
                    "be inspected",
                )
            if not str(offer.get("provider") or "").strip():
                return "fail", f"offer {name!r} names no provider"
            _, problem = _attribution(
                offer,
                offer_group,
                False,
                label=f"offer {name!r}",
                url_keys=("source_url",),
            )
            if problem:
                return "fail", problem
    return None


def _artifact_paths(ctx: Context) -> list[Path]:
    if ctx.artifacts is None:
        return []
    base = Path(ctx.artifacts)
    if base.is_dir():
        return sorted(path for path in base.rglob("*") if path.is_file())
    return [base]


def _catalog_in_artifact(path: Path) -> bytes | None:
    try:
        if path.name.endswith(".whl"):
            with zipfile.ZipFile(path) as archive:
                try:
                    return archive.read("aegis/data/models.json")
                except KeyError:
                    return None
        if path.name.endswith((".tar.gz", ".tgz")):
            with tarfile.open(path) as archive:
                for member in archive.getmembers():
                    if member.isfile() and member.name.endswith(
                        "/src/aegis/data/models.json"
                    ):
                        handle = archive.extractfile(member)
                        return handle.read() if handle is not None else None
    except (OSError, tarfile.TarError, zipfile.BadZipFile):
        return None
    return None


def _artifact_catalogs(ctx: Context) -> list[tuple[str, object]]:
    found: list[tuple[str, object]] = []
    for path in _artifact_paths(ctx):
        data = _catalog_in_artifact(path)
        if data is None:
            continue
        try:
            value: object = json.loads(data)
        except ValueError:
            value = None
        found.append((f"{path.name}: aegis/data/models.json", value))
    return found


def _source_counts(
    records: dict[str, Any],
    group: str | None,
    group_ambiguous: bool,
    *,
    url_keys: tuple[str, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, record in records.items():
        if not isinstance(record, dict):
            continue
        origin, _ = _attribution(
            record,
            group,
            group_ambiguous,
            label=f"record {name!r}",
            url_keys=url_keys,
        )
        key = origin or "unattributed"
        counts[key] = counts.get(key, 0) + 1
    return counts


def _source_summary(counts: dict[str, int]) -> str:
    if not counts:
        return "none"
    return ", ".join(f"{source} ({count})" for source, count in sorted(counts.items()))


def _catalog_evidence(label: str, data: dict[str, Any]) -> str:
    models = data.get("models")
    models = models if isinstance(models, dict) else {}
    offers = data.get("offers")
    offers = offers if isinstance(offers, dict) else {}
    group, group_ambiguous = _catalog_group_source(data)
    offer_group = _one_source(data.get("catalog_source"))
    if offer_group is None and _http_url(data.get("catalog_source_url")):
        offer_group = cast(str, data["catalog_source_url"]).strip()
    return (
        f"{label}: catalog_source={group or 'none'}; "
        f"models={len(models)}; "
        f"model_sources={_source_summary(_source_counts(models, group, group_ambiguous, url_keys=('source_url', 'url')))}; "
        f"offers={len(offers)}; "
        f"offer_sources={_source_summary(_source_counts(offers, offer_group, False, url_keys=('source_url',)))}"
    )


def check_harness1(ctx: Context) -> Result:
    evidence: list[str] = []
    problem: tuple[str, str] | None = None
    status = "fail"
    for relative in MODEL_DATA_CANDIDATES:
        path = ctx.root / relative
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            problem = (
                "unresolved",
                f"{relative}: cannot read the provider catalogue: {exc}",
            )
            break
        fault = _catalog_fault(data)
        if fault:
            status, reason = fault
            problem = (status, f"{relative}: {reason}")
            break
        evidence.append(_catalog_evidence(relative, cast(dict[str, Any], data)))
    if problem is None:
        for label, data in _artifact_catalogs(ctx):
            fault = _catalog_fault(data)
            if fault:
                status, reason = fault
                problem = (status, f"{label}: {reason}")
                break
            evidence.append(_catalog_evidence(label, cast(dict[str, Any], data)))
    if problem:
        return Result(
            "HARNESS-1", problem[0], problem[1], _command("HARNESS-1"), evidence
        )
    ok, tail = _run_tests(
        ctx,
        [
            "tests/test_harness.py",
            "tests/test_quota_harness_sources.py",
            "tests/test_quota_claude.py",
            "tests/test_quota_codex.py",
        ],
    )
    if not ok:
        return Result("HARNESS-1", "fail", tail, _command("HARNESS-1"), evidence)
    test_note = (
        "the adapter tests still report unknown values when the harness omits them"
        if ctx.execute
        else "the caller disabled the adapter tests"
    )
    reason = (
        "public provider metadata names its source for every value and " + test_note
        if evidence
        else "no public provider metadata ships; " + test_note
    )
    return Result(
        "HARNESS-1",
        "pass",
        reason,
        _command("HARNESS-1"),
        [*evidence, f"tests={tail}"],
    )


AUTH_FLOW_PATTERNS = {
    "authorization endpoint": r"oauth/authorize|/authorize\?",
    "client secret": r"client_secret|client-secret",
    "authorization code grant": r"grant_type\s*=\s*[\"']authorization_code",
    "PKCE": r"code_challenge|code_verifier",
}


def check_harness2(ctx: Context) -> Result:
    hits = _scan(_python_sources(ctx.root), AUTH_FLOW_PATTERNS, ctx.root)
    if hits:
        return Result(
            "HARNESS-2",
            "fail",
            "aegis implements a provider auth flow: " + "; ".join(hits[:6]),
            _command("HARNESS-2"),
        )
    return Result(
        "HARNESS-2",
        "pass",
        "no provider authorization endpoint, client secret or code grant in aegis; "
        "sign-in is delegated to the harness",
        _command("HARNESS-2"),
    )


def check_harness3(ctx: Context) -> Result:
    required = judgment_articles(ctx)
    if "HARNESS-3" not in required:
        return Result(
            "HARNESS-3",
            "not_applicable",
            "no harness path or artifact applies",
            _command("HARNESS-3"),
        )
    try:
        proof = authenticate_certificate(ctx, required)
    except verdicts.VerdictError as exc:
        return Result(
            "HARNESS-3",
            "fail",
            "no authenticated independent review of the terms: " + str(exc),
            _command("HARNESS-3"),
        )
    entry = ((proof.get("certificate") or {}).get("articles") or {}).get(
        "HARNESS-3"
    ) or {}
    if entry.get("verdict") != "pass":
        return Result(
            "HARNESS-3",
            "fail",
            "the authenticated certificate does not pass HARNESS-3",
            _command("HARNESS-3"),
        )
    if not str(entry.get("evidence") or "").strip():
        return Result(
            "HARNESS-3",
            "fail",
            "the authenticated certificate records no HARNESS-3 evidence",
            _command("HARNESS-3"),
        )
    return Result(
        "HARNESS-3",
        "pass",
        "an authenticated independent reviewer assessed the provider terms for this use",
        _command("HARNESS-3"),
        [f"certificate_key={proof['fingerprint']}"],
    )


USER_MODEL_PATTERNS = {
    "a user class": r"^class\s+(User|Member)\b",
    "identity assignment": r"^def\s+(as_user|run_as|assign_user)\b",
    "a member registry": r"\bmembers\s*=\s*\{",
}


def check_scope1(ctx: Context) -> Result:
    forbidden_files = [
        path
        for path in (
            "src/aegis/users.py",
            "src/aegis/as_user.py",
            "src/aegis/multiuser.py",
            "src/aegis/member_view.py",
        )
        if (ctx.root / path).exists()
    ]
    if forbidden_files:
        return Result(
            "SCOPE-1",
            "fail",
            "aegis ships a user model: " + ", ".join(forbidden_files),
            _command("SCOPE-1"),
        )
    hits = _scan(_python_sources(ctx.root), USER_MODEL_PATTERNS, ctx.root)
    if hits:
        return Result(
            "SCOPE-1",
            "fail",
            "identity assignment remains: " + "; ".join(hits[:6]),
            _command("SCOPE-1"),
        )
    return Result(
        "SCOPE-1",
        "pass",
        "no user model, identity assignment or member registry in shipped code",
        _command("SCOPE-1"),
    )


SCOPE2_TESTS = execution.INVENTORY
# The behavioral evidence has this many cases today; a candidate that deletes
# one, or skips the module, falls below it even when pytest exits 0.
SCOPE2_MIN_PASSED = execution.MIN_PASSED


def authenticate_execution(ctx: Context) -> execution.Proof:
    """Authenticate the issuer-side execution attestation exactly once.

    The issuer never runs the candidate. It consumes the producer's bytes,
    verifies the GitHub Actions run/job/artifact origin, and recomputes the
    protected inventory from the exact candidate tree.
    """
    if ctx.execution_proof is not None:
        return ctx.execution_proof
    if ctx.execution_error is not None:
        raise execution.ExecutionError(ctx.execution_error)
    if ctx.execution is None or ctx.execution_origin is None:
        message = "no authenticated execution evidence was supplied"
        ctx.execution_error = message
        raise execution.ExecutionError(message)
    if ctx.trust is None:
        message = "no trusted root for execution evidence"
        ctx.execution_error = message
        raise execution.ExecutionError(message)
    try:
        manifest, _ = execution.read(ctx.execution)
        origin = execution.read_origin(ctx.execution_origin)
        proof = execution.verify(
            manifest,
            origin,
            repository=ctx.repository,
            revision=ctx.revision,
            base=ctx.base,
            head=ctx.head,
            merge_ref=ctx.merge_ref,
            tree=ctx.tree or None,
            pull_request=ctx.pull_request,
            candidate_root=ctx.root,
            expected_authority=ctx.authority_repository,
            expected_authority_revision=ctx.authority_revision,
            expected_run_id=ctx.run_id,
            expected_run_attempt=ctx.run_attempt,
            require_isolation=ctx.require_execution_isolation,
            logs_dir=ctx.execution_logs,
        )
    except execution.ExecutionError as exc:
        ctx.execution_error = str(exc)
        raise
    ctx.execution_proof = proof
    return proof


def check_scope2(ctx: Context) -> Result:
    if not ctx.execute:
        # SCOPE-2 is a behavior. The issuer does not run candidate code; it
        # ingests an isolated, exact-candidate execution attestation.
        if ctx.execution is None and ctx.execution_origin is None:
            return Result(
                "SCOPE-2",
                "unresolved",
                "SCOPE-2 is behavioral and --no-execute cannot certify it without "
                "an authenticated execution result bound to this exact candidate",
                _command("SCOPE-2"),
            )
        try:
            proof = authenticate_execution(ctx)
        except execution.ExecutionError as exc:
            return Result("SCOPE-2", "fail", str(exc), _command("SCOPE-2"))
        reason = (
            "an isolated, unprivileged authority run executed the protected "
            "SCOPE-2 command on the exact candidate and every required test "
            "passed; a quota or rate-limit failure never continues a turn or an "
            "automatic workflow retry on another quota"
        )
        return Result(
            "SCOPE-2",
            "pass",
            reason,
            _command("SCOPE-2"),
            [
                f"execution_sha256={proof.digest}",
                f"tests={proof.command['summary']}",
                f"inventory={len(proof.inventory)}",
                f"producer={proof.producer.get('repository')}"
                f"@{proof.producer.get('head_sha')}",
                f"artifact={proof.origin.get('artifact_name')}"
                f" {proof.origin.get('artifact_digest')}",
            ],
        )
    ok, tail = _run_tests(ctx, list(SCOPE2_TESTS), SCOPE2_MIN_PASSED)
    if not ok:
        return Result("SCOPE-2", "fail", tail, _command("SCOPE-2"))
    reason = (
        "a quota or rate-limit failure never continues a turn or an automatic "
        "workflow retry on another quota; a normal start, an explicit model and "
        "a non-quota failure still work"
    )
    return Result("SCOPE-2", "pass", reason, _command("SCOPE-2"), [f"tests={tail}"])


CHECKS: dict[str, Callable[[Context], Result]] = {
    "AUTH-1": check_auth1,
    "AUTH-2": check_auth2,
    "VERIFY-2": check_verify2,
    "VERIFY-3": check_verify3,
    "VERIFY-4": check_verify4,
    "HARNESS-1": check_harness1,
    "HARNESS-2": check_harness2,
    "HARNESS-3": check_harness3,
    "SCOPE-1": check_scope1,
    "SCOPE-2": check_scope2,
}


def run_article(ctx: Context, article_id: str) -> Result:
    if article_id == "VERIFY-1":
        raise CheckError("VERIFY-1 aggregates the other articles; run the full verdict")
    if article_id not in CHECKS:
        raise CheckError(f"no check is registered for {article_id}")
    return CHECKS[article_id](ctx)


def context_dict(ctx: Context) -> dict:
    return {
        "root": str(ctx.root),
        "repository": ctx.repository,
        "revision": ctx.revision,
        "base": ctx.base,
        "event": ctx.event,
        "pull_request": ctx.pull_request,
        "paths": ctx.paths[:200],
        "implementers": sorted(ctx.implementers),
        "signed_keys": sorted(ctx.signed_keys),
        "all_articles": ctx.all_articles,
        "head": ctx.head,
        "external_authority": ctx.external_authority,
        "candidate_kind": ctx.candidate_kind,
        "tree": ctx.tree,
        "provenance": (
            ctx.provenance_proof.summary() if ctx.provenance_proof is not None else None
        ),
        "execution": (
            ctx.execution_proof.summary() if ctx.execution_proof is not None else None
        ),
        "certificate_reviewer": (
            ctx.certificate_proof.get("reviewer")
            if ctx.certificate_proof is not None
            else None
        ),
    }


def json_safe(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (set, tuple)):
        return sorted(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value
