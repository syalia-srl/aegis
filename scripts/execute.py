"""Produce the issuer-side execution attestation for SCOPE-2.

This is the only authority process that runs candidate code. It runs exactly
the verifier-owned command over the protected test inventory, in a copy of the
exact candidate tree exported from git, as an unprivileged user with a scrubbed
environment and no network. The parent process is unprivileged on a
GitHub-hosted runner: the privileged part is confined to
``scripts/sandbox.py``, which prepares the directories, enters a private mount
and network namespace, drops uid/gid, groups and capabilities, and only then
execs the command. The parent writes the evidence after the candidate
subprocess exits; the subprocess never sees the evidence path.

Run from an unprivileged runner (``sudo -n`` is used for the sandbox setup) or
as root in a root-local rehearsal:

    python -m scripts.execute --isolate ...

A local rehearsal may use ``--no-isolate``. The resulting evidence records
``isolation.unprivileged=false`` and the issuer refuses it.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from scripts import sandbox
from scripts.constitution import execution, verdicts


def _run(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: int = 1800):
    return subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        timeout=timeout,
    )


def _scrub(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    if extra:
        env.update(extra)
    return env


def _command(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    record_argv: list[str] | None = None,
    timeout: int = 1800,
    work: Path | None = None,
    network: str = "none",
    hide: list[str] | None = None,
) -> dict[str, Any]:
    started = verdicts.now()
    if work is None:
        result = _run(argv, cwd=cwd, env=env, timeout=timeout)
    else:
        result = sandbox.launch(
            work,
            cwd,
            argv,
            env=env,
            network=network,
            hide=hide or [],
            timeout=timeout,
        )
    finished = verdicts.now()
    text = (result.stdout + result.stderr).decode(errors="replace")
    try:
        counts = execution.parse_summary(text)
    except execution.ExecutionError:
        counts = {name: 0 for name in execution.COUNT_NAMES}
    try:
        summary_line = execution.summary_line(text)
    except execution.ExecutionError:
        summary_line = ""
    return {
        "argv": record_argv or argv,
        "cwd": str(cwd),
        "exit_code": result.returncode,
        "summary": summary_line,
        "counts": counts,
        "stdout_sha256": execution.sha256(result.stdout),
        "stderr_sha256": execution.sha256(result.stderr),
        "started_at": started,
        "finished_at": finished,
        "_stdout": result.stdout,
        "_stderr": result.stderr,
    }


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise SystemExit(result.stderr.strip() or "git failed")
    return result.stdout.strip()


def _export(candidate: Path, revision: str, destination: Path) -> None:
    """Export the exact revision, never the working tree, into a fresh copy."""
    destination.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "-C", str(candidate), "archive", "--format=tar", revision],
        capture_output=True,
    )
    if archive.returncode != 0:
        raise SystemExit(archive.stderr.decode(errors="replace").strip())
    extract = subprocess.run(
        ["tar", "-x", "-C", str(destination)],
        input=archive.stdout,
        capture_output=True,
    )
    if extract.returncode != 0:
        raise SystemExit(extract.stderr.decode(errors="replace").strip())


def _hides(work: Path, candidate: Path) -> list[str]:
    """Host paths that carry credentials or the unexported checkout.

    The sandbox covers its own defaults (``/home``, ``/run``) and refuses any
    path that would hide the work tree. Extra paths here are defense in depth
    for a runner whose workspace does not live under ``/home``.
    """
    values: list[str] = []
    for value in (
        os.environ.get("GITHUB_WORKSPACE"),
        os.environ.get("RUNNER_TEMP"),
        str(candidate),
        str(Path(__file__).resolve().parents[1]),
    ):
        if value:
            real = os.path.realpath(value)
            if real not in values:
                values.append(real)
    return [value for value in values if not sandbox.covers(work, Path(value))]


def _prepare_work(
    candidate: Path, revision: str, environment: Path | None
) -> tuple[Path, Path, Path | None]:
    work = Path(tempfile.mkdtemp(prefix="aegis-execute-", dir="/tmp"))
    try:
        work.chmod(0o755)
        tree = work / "candidate"
        _export(candidate, revision, tree)
        for path in [tree, *tree.rglob("*")]:
            try:
                if path.is_symlink():
                    continue
                path.chmod(path.stat().st_mode & ~0o222)
            except OSError:
                pass
        directories = ["home", "tmp", "uv-cache"]
        for name in directories:
            (work / name).mkdir()
        if environment is None:
            (work / "venv").mkdir()
            directories.append("venv")
        sandbox.prepare(work, directories)
        return work, tree, environment
    except BaseException:
        sandbox.discard(work)
        raise


def _isolation(network: str, tree: Path, hidden: list[str]) -> dict[str, Any]:
    return {
        "kind": "setpriv+unshare",
        "unprivileged": True,
        "user": "nobody",
        "uid": sandbox.NOBODY,
        "gid": sandbox.NOBODY,
        "supplementary_groups": [],
        "capabilities": "none",
        "no_new_privs": True,
        "sudo": "disabled",
        "network": network,
        "candidate_read_only": True,
        "environment_scrubbed": True,
        "tree": str(tree),
        "hidden": hidden,
    }


def _isolated(
    work: Path,
    tree: Path,
    environment: Path | None,
    candidate: Path,
) -> dict[str, Any]:
    hidden = _hides(work, candidate)
    if environment is not None:
        python = str(Path(environment) / "bin" / "python")
    else:
        uv = shutil.which("uv")
        if uv is None:
            raise SystemExit("--isolate needs uv to prepare the candidate environment")
        sync = _command(
            [
                uv,
                "sync",
                "--locked",
                "--no-install-project",
                "--project",
                str(tree),
            ],
            cwd=tree,
            work=work,
            network="host",
            hide=hidden,
            env=_scrub(
                {
                    "HOME": str(work / "home"),
                    "TMPDIR": str(work / "tmp"),
                    "UV_CACHE_DIR": str(work / "uv-cache"),
                    "UV_PROJECT_ENVIRONMENT": str(work / "venv"),
                    "UV_PYTHON_DOWNLOADS": "never",
                    "UV_PYTHON": os.environ.get("UV_PYTHON") or sys.executable,
                }
            ),
        )
        if sync["exit_code"] != 0:
            sync["isolation"] = _isolation("host", tree, hidden)
            return sync
        python = str(work / "venv" / "bin" / "python")
    argv = [python, *execution.COMMAND_TAIL]
    child_env = {
        "HOME": str(work / "home"),
        "TMPDIR": str(work / "tmp"),
        "PYTHONPATH": str(tree / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    if environment is None:
        child_env["VIRTUAL_ENV"] = str(work / "venv")
    result = _command(
        argv,
        cwd=tree,
        record_argv=argv,
        work=work,
        network="none",
        hide=hidden,
        env=child_env,
    )
    if environment is not None:
        result["environment"] = str(environment)
    result["isolation"] = _isolation("none", tree, hidden)
    return result


def _local(candidate: Path) -> dict[str, Any]:
    env = _scrub(
        {
            "HOME": os.environ.get("HOME", "/tmp"),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
            "PYTHONPATH": str(candidate / "src"),
        }
    )
    result = _command(
        [sys.executable, *execution.COMMAND_TAIL],
        cwd=candidate,
        env=env,
    )
    result["isolation"] = {
        "kind": "none",
        "unprivileged": False,
        "user": os.environ.get("USER", "unknown"),
        "network": "unknown",
        "candidate_read_only": False,
        "environment_scrubbed": False,
    }
    return result


def _workflow_path(value: str) -> str:
    """The path part of a full workflow ref, with no repository or branch."""
    value = value.split("@", 1)[0]
    marker = "/.github/"
    if marker in value:
        return value[value.index(marker) + 1 :]
    return value


def _producer(args: argparse.Namespace, revision: str) -> dict[str, Any]:
    repository = args.authority_repository
    workflow = _workflow_path(args.workflow_path)
    return {
        "repository": repository,
        "workflow_path": workflow,
        "workflow_ref": args.workflow_ref or workflow,
        "run_id": args.run_id,
        "run_attempt": args.run_attempt,
        "job": args.job,
        "head_sha": args.authority_revision,
        "head_repository": repository,
        "event": args.event,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--merge-ref", default="")
    parser.add_argument("--tree", required=True)
    parser.add_argument("--pull-request", type=int)
    parser.add_argument("--authority-repository", default="syalia-srl/aegis-authority")
    parser.add_argument("--authority-revision", required=True)
    parser.add_argument(
        "--workflow-path",
        default=os.environ.get("GITHUB_WORKFLOW_PATH", ".github/workflows/verify.yml"),
    )
    parser.add_argument(
        "--workflow-ref", default=os.environ.get("GITHUB_WORKFLOW_REF", "")
    )
    parser.add_argument(
        "--event", default=os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    )
    parser.add_argument("--job", default=os.environ.get("GITHUB_JOB", "execute"))
    parser.add_argument(
        "--run-id", type=int, default=int(os.environ.get("GITHUB_RUN_ID", "0"))
    )
    parser.add_argument(
        "--run-attempt",
        type=int,
        default=int(os.environ.get("GITHUB_RUN_ATTEMPT", "0")),
    )
    parser.add_argument("--environment", help="prepared virtualenv for a rehearsal")
    parser.add_argument("--logs-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--isolate", action="store_true")
    args = parser.parse_args(argv)

    candidate = Path(args.candidate).resolve()
    head = _git(candidate, "rev-parse", "HEAD")
    if head != args.revision:
        raise SystemExit(f"candidate checkout is {head}, not {args.revision}")
    tree = _git(candidate, "rev-parse", "HEAD^{tree}")
    if tree != args.tree:
        raise SystemExit(f"candidate tree is {tree}, not {args.tree}")

    inventory = execution.candidate_inventory(candidate, args.revision)

    work: Path | None = None
    try:
        if args.isolate:
            work, tree_path, environment = _prepare_work(
                candidate,
                args.revision,
                Path(args.environment) if args.environment else None,
            )
            result = _isolated(work, tree_path, environment, candidate)
        else:
            result = _local(candidate)
    except sandbox.SandboxError as exc:
        raise SystemExit(f"execute: {exc}") from exc
    finally:
        if work is not None:
            sandbox.discard(work)

    stdout = result.pop("_stdout")
    stderr = result.pop("_stderr")
    isolation = result.pop("isolation")
    logs = Path(args.logs_dir).resolve()
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "stdout").write_bytes(stdout)
    (logs / "stderr").write_bytes(stderr)
    log_entries = [
        {"name": "stdout", "sha256": execution.sha256(stdout)},
        {"name": "stderr", "sha256": execution.sha256(stderr)},
    ]

    manifest = execution.build(
        repository=args.repository,
        revision=args.revision,
        base=args.base or None,
        head=args.head or None,
        merge_ref=args.merge_ref or None,
        tree=args.tree,
        pull_request=args.pull_request,
        producer=_producer(args, args.authority_revision),
        isolation=isolation,
        command=result,
        inventory=inventory,
        logs=log_entries,
    )
    out = Path(args.out)
    verdicts.write_json(out, manifest)
    print(
        json.dumps(
            {
                "execution": str(out),
                "digest": execution.sha256(verdicts.canonical(manifest)),
                "summary": result.get("summary"),
                "exit_code": result.get("exit_code"),
                "isolated": bool(isolation.get("unprivileged")),
            },
            indent=2,
        )
    )
    return 0 if result.get("exit_code") == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
