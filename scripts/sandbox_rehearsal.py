"""Negative rehearsal for the isolated execution sandbox.

Prepared by an unprivileged caller, run through ``scripts/sandbox.py``, and
checked by ``scripts/sandbox_probe.py`` inside the sandbox. It proves the
guarantees the execution attestation claims before the positive protected run:

* an unprivileged uid/gid, no supplementary groups and no capabilities,
* no new privileges, no usable sudo and no way back to root,
* loopback networking only, with no route off the host,
* no credential environment, and credential-bearing host paths covered,
* a read-only candidate tree and a private HOME and TMPDIR,
* the evidence file written by the parent only after the child exits.

It never contacts GitHub and uses no secret.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from scripts import sandbox

HERE = Path(__file__).resolve().parent


def _absent_candidates(work: Path) -> list[str]:
    values = [
        os.environ.get("GITHUB_WORKSPACE"),
        os.environ.get("RUNNER_TEMP"),
        os.environ.get("HOME"),
        str(HERE.parent),
        "/home/runner",
    ]
    chosen: list[str] = []
    for value in values:
        if not value:
            continue
        real = os.path.realpath(value)
        if sandbox.covers(work, Path(real)):
            continue
        if Path(real).exists() and real not in chosen:
            chosen.append(real)
    return chosen


def run(out: Path) -> dict:
    work = Path(tempfile.mkdtemp(prefix="aegis-sandbox-", dir="/tmp"))
    try:
        work.chmod(0o755)
        tree = work / "tree"
        tree.mkdir()
        (tree / "sandbox-canary.txt").write_text("immutable\n")
        (tree / "README").write_text("probe tree\n")
        for path in tree.rglob("*"):
            if path.is_file():
                path.chmod(0o444)
        tree.chmod(0o555)
        for name in ("home", "tmp", "probe"):
            (work / name).mkdir()
        probe = work / "probe" / "sandbox_probe.py"
        shutil.copyfile(HERE / "sandbox_probe.py", probe)
        probe.chmod(0o444)
        sandbox.prepare(work, ("home", "tmp"))

        argv = [
            sys.executable,
            str(probe),
            "--expect-cwd",
            str(tree),
            "--expect-home",
            str(work / "home"),
            "--expect-tmp",
            str(work / "tmp"),
        ]
        absent = _absent_candidates(work)
        for value in absent:
            argv += ["--absent", value]
        result = sandbox.launch(
            work,
            tree,
            argv,
            env={
                "HOME": str(work / "home"),
                "TMPDIR": str(work / "tmp"),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            network="none",
        )
        stdout = result.stdout.decode(errors="replace")
        stderr = result.stderr.decode(errors="replace")
        try:
            probe_result = json.loads(stdout)
        except json.JSONDecodeError:
            probe_result = {}
        record = {
            "kind": "aegis-sandbox-rehearsal/v1",
            "ok": result.returncode == 0 and bool(probe_result.get("ok")),
            "exit_code": result.returncode,
            "probe": probe_result,
            "absent": absent,
            "stdout": stdout,
            "stderr": stderr,
        }
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=2) + "\n")
        return record
    finally:
        sandbox.discard(work)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        record = run(Path(args.out))
    except sandbox.SandboxError as exc:
        print(f"sandbox_rehearsal: {exc}", file=sys.stderr)
        return 1
    failed = [
        item["name"] for item in record["probe"].get("checks", []) if not item["ok"]
    ]
    print(
        json.dumps(
            {
                "ok": record["ok"],
                "exit_code": record["exit_code"],
                "checks": len(record["probe"].get("checks", [])),
                "failed": failed,
                "out": str(Path(args.out)),
            }
        )
    )
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
