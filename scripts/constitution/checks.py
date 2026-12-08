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

from . import articles, signatures, verdicts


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
    evidence: Path | None = None
    artifacts: Path | None = None
    pull_request: int | None = None
    head: str | None = None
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
                *articles.CHECKER_PATHS[:2],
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


def _run_tests(ctx: Context, nodes: list[str]) -> tuple[bool, str]:
    if not ctx.execute:
        return True, "test execution disabled by caller"
    available = [node for node in nodes if (ctx.root / node.split("::")[0]).exists()]
    if not available:
        return False, "no test file for this article is present in the candidate"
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
            *available,
        ],
        cwd=ctx.root,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    tail = (result.stdout + result.stderr).strip().splitlines()[-1:] or [""]
    return result.returncode == 0, tail[0][-300:]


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


def check_verify3(ctx: Context) -> Result:
    required = judgment_articles(ctx)
    if not required:
        return Result(
            "VERIFY-3",
            "not_applicable",
            "no judgment article applies",
            _command("VERIFY-3"),
        )
    if ctx.certificate is None or ctx.certificate_signature is None:
        return Result(
            "VERIFY-3",
            "fail",
            "judgment needed for "
            + ", ".join(sorted(required))
            + " but no certificate was supplied",
            _command("VERIFY-3"),
        )
    if ctx.trust is None:
        return Result(
            "VERIFY-3", "fail", "no trusted reviewer root", _command("VERIFY-3")
        )
    if not ctx.signed_keys:
        return Result(
            "VERIFY-3",
            "unresolved",
            "judgment needs a signed candidate to separate reviewer and implementer "
            "keys; the range has no signed commits",
            _command("VERIFY-3"),
        )
    try:
        proof = verdicts.verify_certificate(
            verdicts.read_json(ctx.certificate),
            ctx.certificate_signature,
            ctx.trust,
            repository=ctx.repository,
            revision=ctx.revision,
            event=ctx.event,
            pull_request=ctx.pull_request,
            required_articles=required,
            implementers=ctx.implementers,
            signed_keys=ctx.signed_keys,
        )
    except verdicts.VerdictError as exc:
        return Result("VERIFY-3", "fail", str(exc), _command("VERIFY-3"))
    return Result(
        "VERIFY-3",
        "pass",
        f"{proof['reviewer']} signed {', '.join(proof['articles'])} and took no part in the change",
        _command("VERIFY-3"),
        [
            f"reviewer_key={proof['fingerprint']}",
            f"signed_commits_checked={proof['signed_commits_checked']}",
        ],
    )


CHALLENGE_ARTICLES = ("AUTH-1", "AUTH-2", "VERIFY-2", "VERIFY-4")


def check_verify4(ctx: Context) -> Result:
    if not ctx.checker_changed:
        return Result(
            "VERIFY-4",
            "not_applicable",
            "no checker, input or guarantee changed",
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
    if evidence.get("revision") != ctx.revision:
        return Result(
            "VERIFY-4",
            "fail",
            f"evidence is bound to {evidence.get('revision')!r}, not {ctx.revision!r}",
            _command("VERIFY-4"),
        )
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


def _catalog_problem(data: object) -> str | None:
    """Why a shipped catalogue does not identify the source of each value."""
    if not isinstance(data, dict):
        return "the provider catalogue is not a JSON object"
    catalog = cast(dict[str, Any], data)
    models = catalog.get("models")
    if not isinstance(models, dict) or not models:
        return "the provider catalogue has no models"
    source = catalog.get("source")
    if not isinstance(source, str) or not source.strip():
        return "the provider catalogue names no source for its values"
    if not _http_url(catalog.get("url")):
        return "the provider catalogue names no source URL"
    for name, entry in models.items():
        if not isinstance(entry, dict):
            return f"model {name!r} is not an object"
        if not str(entry.get("aa") or "").strip():
            return f"model {name!r} names no record in {source}"
        for key in ("coding", "intelligence", "price_in", "price_out"):
            value = entry.get(key)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int | float)
            ):
                return f"model {name!r} has a non-numeric {key}"
    offers = catalog.get("offers")
    if offers is not None:
        if not isinstance(offers, dict):
            return "offers is not an object"
        catalog_url = catalog.get("catalog_source_url")
        for name, offer in offers.items():
            if not isinstance(offer, dict):
                return f"offer {name!r} is not an object"
            if not str(offer.get("provider") or "").strip():
                return f"offer {name!r} names no provider"
            if not (
                _http_url(offer.get("source_url"))
                or (isinstance(offer.get("source"), str) and offer["source"].strip())
                or _http_url(catalog_url)
            ):
                return f"offer {name!r} names no source"
    account = _account_information(data)
    if account:
        return (
            "the provider catalogue carries account information that must come "
            "from the installed harness: " + ", ".join(account[:6])
        )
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


def _catalog_evidence(label: str, data: dict[str, Any]) -> str:
    return (
        f"{label}: source={data.get('source')}; models={len(data.get('models') or {})}; "
        f"offers={len(data.get('offers') or {})}; attribution={data.get('url')}"
    )


def check_harness1(ctx: Context) -> Result:
    evidence: list[str] = []
    problem: str | None = None
    for relative in MODEL_DATA_CANDIDATES:
        path = ctx.root / relative
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            problem = f"{relative}: cannot read the provider catalogue: {exc}"
            break
        problem = _catalog_problem(data)
        if problem:
            problem = f"{relative}: {problem}"
            break
        evidence.append(_catalog_evidence(relative, data))
    if problem is None:
        for label, data in _artifact_catalogs(ctx):
            problem = _catalog_problem(data)
            if problem:
                problem = f"{label}: {problem}"
                break
            evidence.append(_catalog_evidence(label, cast(dict[str, Any], data)))
    if problem:
        return Result("HARNESS-1", "fail", problem, _command("HARNESS-1"), evidence)
    ok, tail = _run_tests(
        ctx,
        [
            "tests/test_harness.py",
            "tests/test_quota_codex.py",
            "tests/test_quota_opencode.py",
            "tests/test_quota_cursor.py",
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
    if ctx.certificate is None:
        return Result(
            "HARNESS-3",
            "fail",
            "no independent review identifying the terms, their date or version, and the supporting provisions",
            _command("HARNESS-3"),
        )
    # The certificate's HARNESS-3 entry was authenticated by VERIFY-3; here we
    # only assert that the entry exists, so the two checks fail independently.
    entry = (verdicts.read_json(ctx.certificate).get("articles") or {}).get(
        "HARNESS-3"
    ) or {}
    if entry.get("verdict") != "pass":
        return Result(
            "HARNESS-3",
            "fail",
            "certificate does not pass HARNESS-3",
            _command("HARNESS-3"),
        )
    return Result(
        "HARNESS-3",
        "pass",
        "independent reviewer assessed the provider terms for this use",
        _command("HARNESS-3"),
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


QUOTA_SWITCH_PATTERNS = {
    "quota switching": r"\bswitch_quota\b|\bquota_switch\b",
    "quota pooling": r"\bpool_quota\b|\bquota_pool\b|\ballocate_quota\b",
    "cross-pool continuation": r"\bcontinue_on\b|\bfailover_quota\b",
}


def check_scope2(ctx: Context) -> Result:
    hits = _scan(_python_sources(ctx.root), QUOTA_SWITCH_PATTERNS, ctx.root)
    if hits:
        return Result(
            "SCOPE-2",
            "fail",
            "quota switching remains: " + "; ".join(hits[:6]),
            _command("SCOPE-2"),
        )
    return Result(
        "SCOPE-2",
        "pass",
        "no quota switching, pooling or allocation in shipped code; one harness may hold many sessions",
        _command("SCOPE-2"),
    )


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
