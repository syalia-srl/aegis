"""Executed behavioral evidence for one exact candidate.

SCOPE-2 is a behavior: a tree-only re-read cannot certify it. The issuer job
does not execute candidate code, so it consumes an execution attestation
produced by the authority's isolated runner. This module binds that attestation
to

* one exact repository, pull request, base, head, merge ref, revision and tree,
* one verifier-owned command and one protected test inventory,
* a trusted GitHub Actions run, job and artifact, and
* the exact bytes the runner saw, through a SHA-256 digest.

It refuses a missing, skipped, failed, deselected, tampered, stale or
unauthorized result. It does not execute anything: the producer
(``scripts/execute.py``) runs the tests, drops privileges, disables the
network and writes the evidence only after the candidate subprocess exits.

The artifact is authenticated by origin and digest rather than by a new
signing key. The producer identity is the GitHub Actions run/job record
(``aegis-constitution-execution-origin/v1``), the artifact name carries the
evidence digest, and the artifact digest comes from the GitHub API. A
dedicated executor key would remove the residual trust in that record; it is
not needed for this path and is not a new trust anchor.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import verdicts

KIND = "aegis-constitution-execution/v1"
ORIGIN_KIND = "aegis-constitution-execution-origin/v1"
ARTICLE = "SCOPE-2"

# The protected inventory. The verifier owns the paths and the minimum count;
# the bytes are the candidate's at the exact revision, and their digests are
# checked against that revision before the evidence is accepted.
INVENTORY: tuple[str, ...] = (
    "tests/test_scope2_cascade.py",
    "tests/test_scope2_workflow.py",
    "tests/test_cascade.py",
)
MIN_PASSED = 49

# The command is also verifier-owned. Only the interpreter path may differ
# between the runner and the verifier.
COMMAND_TAIL: tuple[str, ...] = (
    "-m",
    "pytest",
    "-q",
    "--no-header",
    "-p",
    "no:cacheprovider",
    *INVENTORY,
)

ALLOWED_WORKFLOWS = (
    ".github/workflows/constitution.yml",
    ".github/workflows/verify.yml",
    ".github/workflows/promote.yml",
)
ALLOWED_EVENTS = ("workflow_dispatch", "workflow_call")
REQUIRED_JOB = "execute"
ARTIFACT_PREFIX = "execution-evidence-"
MAX_AGE = timedelta(hours=6)

COUNT_NAMES = (
    "passed",
    "failed",
    "errors",
    "skipped",
    "deselected",
    "xfailed",
    "xpassed",
)


class ExecutionError(RuntimeError):
    """An execution attestation is absent, malformed, stale or not trusted."""


@dataclass(frozen=True)
class Proof:
    digest: str
    producer: dict[str, Any]
    origin: dict[str, Any]
    command: dict[str, Any]
    inventory: tuple[dict[str, Any], ...]
    counts: dict[str, int]
    logs: tuple[dict[str, str], ...] = ()

    def summary(self) -> dict[str, Any]:
        return {
            "kind": KIND,
            "digest": self.digest,
            "article": ARTICLE,
            "command": self.command.get("argv"),
            "summary": self.command.get("summary"),
            "counts": dict(self.counts),
            "inventory": [
                {"path": item["path"], "sha256": item["sha256"]}
                for item in self.inventory
            ],
            "logs": [dict(item) for item in self.logs],
            "producer": {
                key: self.producer.get(key)
                for key in (
                    "repository",
                    "workflow_path",
                    "run_id",
                    "run_attempt",
                    "job",
                    "head_sha",
                )
            },
            "artifact": {
                "name": self.origin.get("artifact_name"),
                "digest": self.origin.get("artifact_digest"),
            },
        }


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> tuple[dict[str, Any], bytes]:
    """The parsed document and the exact canonical bytes that were consumed."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ExecutionError(f"cannot read {path}: {exc}") from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExecutionError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ExecutionError(f"{path} is not a JSON object")
    payload = verdicts.canonical(value)
    if raw not in (payload, payload + b"\n"):
        raise ExecutionError(
            f"{path} is not the canonical JSON that was parsed; the digest must "
            "cover the bytes actually consumed"
        )
    return value, payload


def read_origin(path: Path) -> dict[str, Any]:
    value, _ = read(path)
    return value


def candidate_inventory(root: Path, revision: str) -> list[dict[str, Any]]:
    """The exact bytes of every required test at the candidate revision."""
    entries: list[dict[str, Any]] = []
    for relative in INVENTORY:
        result = subprocess.run(
            ["git", "-C", str(root), "show", f"{revision}:{relative}"],
            capture_output=True,
        )
        if result.returncode != 0:
            raise ExecutionError(f"required test is missing at {revision}: {relative}")
        entries.append({"path": relative, "sha256": sha256(result.stdout)})
    return entries


SUMMARY_TOKEN = re.compile(
    r"\d+\s+(?:passed|failed|error|errors|skipped|deselected|xfailed|xpassed)\b"
)


def summary_line(text: str) -> str:
    """The last pytest summary line, even when a warning follows it on stderr."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    matches = [line for line in lines if SUMMARY_TOKEN.search(line)]
    if matches:
        return matches[-1]
    if lines:
        return lines[-1]
    raise ExecutionError("pytest printed no summary line")


def parse_summary(text: str) -> dict[str, int]:
    """Counts from pytest's final summary line, with no optimistic default."""
    summary = summary_line(text)
    counts: dict[str, int] = {name: 0 for name in COUNT_NAMES}
    for number, label in re.findall(
        r"(\d+)\s+(passed|failed|error|errors|skipped|deselected|xfailed|xpassed|warning|warnings)\b",
        summary,
    ):
        key = "errors" if label in ("error", "errors") else label
        if key in counts:
            counts[key] += int(number)
        elif label not in ("warning", "warnings"):
            raise ExecutionError(f"unrecognized pytest summary token {label!r}")
    if not any(counts.values()) and "no tests ran" not in summary:
        raise ExecutionError(f"pytest summary names no test result: {summary!r}")
    return counts


def command_ok(command: dict[str, Any]) -> tuple[dict[str, int], str]:
    """One command that ran the protected inventory and really passed."""
    argv = command.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(item, str) for item in argv)
    ):
        raise ExecutionError("the execution record has no command argv")
    if Path(argv[0]).name not in ("python", "python3") and not Path(
        argv[0]
    ).name.startswith("python3."):
        raise ExecutionError(
            f"the execution command starts with {argv[0]!r}, not a Python interpreter"
        )
    if tuple(argv[1:]) != COMMAND_TAIL:
        raise ExecutionError(
            "the execution command is not the protected verifier command"
        )
    if command.get("exit_code") != 0:
        raise ExecutionError(
            f"the protected command exited {command.get('exit_code')!r}"
        )
    summary = command.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ExecutionError("the execution record has no pytest summary")
    counts = parse_summary(summary)
    declared = command.get("counts")
    if not isinstance(declared, dict):
        raise ExecutionError("the execution record has no counts")
    normalized = {
        name: int(declared.get(name, 0))
        for name in COUNT_NAMES
        if isinstance(declared.get(name, 0), int)
    }
    if normalized != counts:
        raise ExecutionError(
            f"declared counts {normalized} do not match the summary {counts}"
        )
    for name in ("failed", "errors", "skipped", "deselected", "xfailed", "xpassed"):
        if counts[name]:
            raise ExecutionError(
                f"the protected command reported {counts[name]} {name}; SCOPE-2 "
                "needs every required test to run and pass"
            )
    if counts["passed"] < MIN_PASSED:
        raise ExecutionError(
            f"only {counts['passed']} tests passed; at least {MIN_PASSED} are required"
        )
    return counts, summary


def _exact(document: dict[str, Any], field: str, expected: object) -> None:
    if expected is None:
        return
    if document.get(field) != expected:
        raise ExecutionError(
            f"execution {field} is {document.get(field)!r}, candidate has {expected!r}"
        )


def _isolation(manifest: dict[str, Any], *, required: bool) -> None:
    isolation = manifest.get("isolation")
    if not isinstance(isolation, dict):
        raise ExecutionError("the execution record has no isolation block")
    if not required:
        return
    if isolation.get("unprivileged") is not True:
        raise ExecutionError("the execution did not run as an unprivileged user")
    user = str(isolation.get("user") or "")
    if user in ("", "root", "0"):
        raise ExecutionError("the execution user is root")
    if isolation.get("network") != "none":
        raise ExecutionError("the execution had network access")
    if isolation.get("candidate_read_only") is not True:
        raise ExecutionError("the candidate tree was writable during execution")
    if isolation.get("environment_scrubbed") is not True:
        raise ExecutionError("the execution environment was not scrubbed")
    if isolation.get("kind") != "setpriv+unshare":
        raise ExecutionError(
            "the execution did not use the protected isolation mechanism"
        )


def _producer(
    manifest: dict[str, Any],
    *,
    expected_authority: str,
    expected_authority_revision: str,
    expected_run_id: int | None,
    expected_run_attempt: int | None,
) -> dict[str, Any]:
    producer = manifest.get("producer")
    if not isinstance(producer, dict):
        raise ExecutionError("the execution record names no producer")
    for field, expected in (
        ("repository", expected_authority),
        ("head_repository", expected_authority),
        ("head_sha", expected_authority_revision),
        ("job", REQUIRED_JOB),
    ):
        if not expected:
            continue
        if producer.get(field) != expected:
            raise ExecutionError(
                f"execution producer {field} is {producer.get(field)!r}, "
                f"expected {expected!r}"
            )
    workflow = producer.get("workflow_path")
    if workflow not in ALLOWED_WORKFLOWS:
        raise ExecutionError(
            f"execution producer workflow {workflow!r} is not an authority workflow"
        )
    event = producer.get("event")
    if event not in ALLOWED_EVENTS:
        raise ExecutionError(
            f"execution producer event {event!r} is not an authorized trigger"
        )
    for field, expected in (
        ("run_id", expected_run_id),
        ("run_attempt", expected_run_attempt),
    ):
        if expected is not None and producer.get(field) != expected:
            raise ExecutionError(
                f"execution producer {field} is {producer.get(field)!r}, "
                f"expected {expected!r}"
            )
    return producer


def _origin(
    origin: dict[str, Any],
    producer: dict[str, Any],
    *,
    digest: str,
    expected_authority: str,
) -> dict[str, Any]:
    if origin.get("kind") != ORIGIN_KIND:
        raise ExecutionError(f"execution origin kind is {origin.get('kind')!r}")
    for field, expected in (
        ("repository", expected_authority),
        ("run_id", producer.get("run_id")),
        ("run_attempt", producer.get("run_attempt")),
        ("event", producer.get("event")),
        ("workflow_path", producer.get("workflow_path")),
        ("head_sha", producer.get("head_sha")),
        ("head_repository", producer.get("head_repository")),
    ):
        if origin.get(field) != expected:
            raise ExecutionError(
                f"execution origin {field} is {origin.get(field)!r}, "
                f"producer says {expected!r}"
            )
    jobs = origin.get("jobs")
    if not isinstance(jobs, list) or len(jobs) != 1:
        raise ExecutionError("execution origin must name exactly one execute job")
    job = jobs[0]
    if job.get("name") != REQUIRED_JOB:
        raise ExecutionError("execution origin does not name the execute job")
    if job.get("conclusion") != "success" or job.get("status") not in (
        "completed",
        None,
    ):
        raise ExecutionError(
            f"execution job is {job.get('status')!r}/{job.get('conclusion')!r}, "
            "not a completed success"
        )
    artifacts = origin.get("artifacts")
    if not isinstance(artifacts, list):
        raise ExecutionError("execution origin has no artifact list")
    prefix = ARTIFACT_PREFIX + digest
    matching = [
        artifact
        for artifact in artifacts
        if str(artifact.get("name") or "").startswith(ARTIFACT_PREFIX)
    ]
    if len(matching) != 1:
        raise ExecutionError(
            "execution origin must carry exactly one execution artifact"
        )
    artifact = matching[0]
    if artifact.get("name") != prefix:
        raise ExecutionError(
            f"execution artifact is {artifact.get('name')!r}, expected {prefix!r}"
        )
    if artifact.get("expired"):
        raise ExecutionError("the execution artifact is expired")
    artifact_digest = str(artifact.get("digest") or "")
    if not artifact_digest.startswith("sha256:"):
        raise ExecutionError("the execution artifact has no sha256 digest")
    return {
        "artifact_name": prefix,
        "artifact_digest": artifact_digest,
        "job_id": job.get("id"),
    }


def _logs(
    manifest: dict[str, Any], logs_dir: Path | None
) -> tuple[dict[str, str], ...]:
    declared = manifest.get("logs")
    if not isinstance(declared, list) or not declared:
        raise ExecutionError("the execution record has no log artifacts")
    seen: dict[str, str] = {}
    for entry in declared:
        if not isinstance(entry, dict):
            raise ExecutionError("a log artifact is not an object")
        name = str(entry.get("name") or "")
        digest = str(entry.get("sha256") or "")
        if not name or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ExecutionError("a log artifact has no name or digest")
        if name in seen:
            raise ExecutionError(f"the log artifact {name!r} appears twice")
        seen[name] = digest
    for required in ("stdout", "stderr"):
        if required not in seen:
            raise ExecutionError(f"the execution record has no {required} log")
    if logs_dir is not None:
        for name, expected in seen.items():
            path = Path(logs_dir) / name
            try:
                actual = sha256(path.read_bytes())
            except OSError as exc:
                raise ExecutionError(f"cannot read the {name} log: {exc}") from exc
            if actual != expected:
                raise ExecutionError(f"tampered {name} log artifact")
    return tuple(
        {"name": name, "sha256": digest} for name, digest in sorted(seen.items())
    )


def verify(
    manifest: dict[str, Any],
    origin: dict[str, Any] | None,
    *,
    repository: str,
    revision: str,
    base: str | None,
    head: str | None,
    merge_ref: str | None,
    tree: str | None,
    pull_request: int | None,
    candidate_root: Path,
    expected_authority: str = "syalia-srl/aegis-authority",
    expected_authority_revision: str = "",
    expected_run_id: int | None = None,
    expected_run_attempt: int | None = None,
    require_isolation: bool = True,
    require_origin: bool = True,
    logs_dir: Path | None = None,
    max_age: timedelta = MAX_AGE,
) -> Proof:
    if manifest.get("kind") != KIND:
        raise ExecutionError(f"execution kind is {manifest.get('kind')!r}")
    _exact(manifest, "article", ARTICLE)
    _exact(manifest, "repository", repository)
    _exact(manifest, "revision", revision)
    _exact(manifest, "base", base)
    _exact(manifest, "head", head)
    _exact(manifest, "merge_ref", merge_ref)
    _exact(manifest, "tree", tree)
    _exact(manifest, "pull_request", pull_request)

    producer = _producer(
        manifest,
        expected_authority=expected_authority,
        expected_authority_revision=expected_authority_revision,
        expected_run_id=expected_run_id,
        expected_run_attempt=expected_run_attempt,
    )
    _isolation(manifest, required=require_isolation)

    commands = manifest.get("commands")
    if not isinstance(commands, list) or len(commands) != 1:
        raise ExecutionError("the execution record must carry exactly one command")
    counts, summary = command_ok(commands[0])
    command = dict(commands[0])
    command["counts"] = counts
    command["summary"] = summary

    logs = _logs(manifest, logs_dir)
    declared = manifest.get("inventory")
    if not isinstance(declared, list):
        raise ExecutionError("the execution record has no test inventory")
    actual = candidate_inventory(candidate_root, revision)
    declared_by_path = {
        str(item.get("path")): str(item.get("sha256"))
        for item in declared
        if isinstance(item, dict)
    }
    if list(declared_by_path) != list(INVENTORY):
        raise ExecutionError(
            "the execution inventory is not the protected inventory: "
            f"declared {sorted(declared_by_path)}, protected {sorted(INVENTORY)}"
        )
    for expected in actual:
        if declared_by_path.get(expected["path"]) != expected["sha256"]:
            raise ExecutionError(
                f"tampered test inventory: {expected['path']} in the candidate "
                f"hashes to {expected['sha256']}, the evidence claims "
                f"{declared_by_path.get(expected['path'])}"
            )

    try:
        issued = verdicts.parse_time(str(manifest.get("issued_at") or ""))
    except verdicts.VerdictError as exc:
        raise ExecutionError(str(exc)) from exc
    now = datetime.now(UTC)
    age = now - issued
    if age > max_age:
        raise ExecutionError(f"execution evidence is {age} old, past {max_age}")
    if issued - now > timedelta(minutes=5):
        raise ExecutionError("execution evidence is dated in the future")

    digest = sha256(verdicts.canonical(manifest))
    proof_origin: dict[str, Any] = {}
    if require_origin:
        if origin is None:
            raise ExecutionError("no trusted execution origin was supplied")
        proof_origin = _origin(
            origin, producer, digest=digest, expected_authority=expected_authority
        )
        collected = verdicts.parse_time(str(origin.get("collected_at") or ""))
        if collected < issued:
            raise ExecutionError("the execution origin predates the evidence")
        if now - collected > max_age:
            raise ExecutionError("the execution origin is stale")

    return Proof(
        digest=digest,
        producer=producer,
        origin=proof_origin,
        command=command,
        inventory=tuple(actual),
        counts=counts,
        logs=logs,
    )


def build(
    *,
    repository: str,
    revision: str,
    base: str | None,
    head: str | None,
    merge_ref: str | None,
    tree: str,
    pull_request: int | None,
    producer: dict[str, Any],
    isolation: dict[str, Any],
    command: dict[str, Any],
    inventory: list[dict[str, Any]],
    logs: list[dict[str, Any]] | None = None,
    issued_at: str | None = None,
) -> dict[str, Any]:
    """Assemble the attestation. The producer fills every field from the run."""
    return {
        "kind": KIND,
        "article": ARTICLE,
        "repository": repository,
        "revision": revision,
        "base": base,
        "head": head,
        "merge_ref": merge_ref,
        "tree": tree,
        "pull_request": pull_request,
        "producer": producer,
        "isolation": isolation,
        "commands": [command],
        "inventory": inventory,
        "logs": logs or [],
        "issued_at": issued_at or verdicts.now(),
    }


def build_origin(
    *,
    repository: str,
    run: dict[str, Any],
    jobs: dict[str, Any],
    artifacts: dict[str, Any],
    collected_at: str | None = None,
) -> dict[str, Any]:
    """Reduce the GitHub Actions API payload to the origin we authenticate."""
    job_items = [
        {
            "id": job.get("id"),
            "name": job.get("name"),
            "status": job.get("status"),
            "conclusion": job.get("conclusion"),
        }
        for job in (jobs.get("jobs") or [])
        if job.get("name") == REQUIRED_JOB
    ]
    artifact_items = [
        {
            "id": artifact.get("id"),
            "name": artifact.get("name"),
            "digest": artifact.get("digest"),
            "expired": bool(artifact.get("expired")),
        }
        for artifact in (artifacts.get("artifacts") or [])
        if str(artifact.get("name") or "").startswith(ARTIFACT_PREFIX)
    ]
    head_repository = run.get("head_repository") or {}
    if isinstance(head_repository, dict):
        head_repository = head_repository.get("full_name")
    return {
        "kind": ORIGIN_KIND,
        "repository": repository,
        "run_id": run.get("id"),
        "run_attempt": run.get("run_attempt"),
        "event": run.get("event"),
        "workflow_path": run.get("path"),
        "head_sha": run.get("head_sha"),
        "head_repository": head_repository,
        "jobs": job_items,
        "artifacts": artifact_items,
        "collected_at": collected_at or verdicts.now(),
    }
