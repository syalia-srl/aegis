"""Minimal trusted sandbox launcher for the protected execution job.

This file is the only authority code that runs as root, and it never runs
candidate code as root. It prepares directories owned by the unprivileged
user, creates a private mount and network namespace, drops to an unprivileged
uid/gid with no supplementary groups, no capabilities and no privilege
escalation, and only then execs the command the caller asked for.

The caller (``scripts/execute.py`` or ``scripts/sandbox_rehearsal.py``) is
unprivileged. On a GitHub-hosted runner it invokes this file through
``sudo -n``; in a root-local rehearsal it is already root. Every argument
crossing the boundary is validated here, so a bug in the caller cannot turn
into a privileged command: the command runs as the unprivileged user even
when the launcher was reached with root.

Usage::

    python sandbox.py setup --work DIR --dir home --dir tmp
    python sandbox.py run --work DIR --cwd TREE --network none \
        --env HOME=DIR/home -- /path/python -m pytest ...
    python sandbox.py cleanup --work DIR

Exit code 125 means the sandbox itself failed to start; the command did not
run. Any other code is the command's own exit code.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Iterable

NOBODY = 65534
EXIT_SETUP = 125
PRIV_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
FIXED_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}
ALLOWED_ENV = frozenset(
    {
        "PATH",
        "LANG",
        "LC_ALL",
        "HOME",
        "TMPDIR",
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "UV_CACHE_DIR",
        "UV_PROJECT_ENVIRONMENT",
        "UV_PYTHON",
        "UV_PYTHON_DOWNLOADS",
    }
)
WORK_PREFIX = "aegis-"
# `/home` carries the runner's checkout, caches and keys. `/run` is covered
# only where it carries credentials: hiding all of it would also hide
# systemd-resolved's stub resolv.conf and break dependency installation.
DEFAULT_HIDES = (
    "/home",
    "/run/secrets",
    "/run/credentials",
    "/run/user",
    "/run/docker.sock",
    "/run/containerd/containerd.sock",
    "/run/podman/podman.sock",
)
FLAG_ENV = frozenset({"PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED"})
SANDBOX_PATH = Path(__file__).resolve()


class SandboxError(RuntimeError):
    """The sandbox could not be prepared or launched."""


def _tool(name: str) -> str:
    found = shutil.which(name, path=PRIV_PATH)
    if found is None:
        raise SandboxError(f"the sandbox needs {name}")
    return found


def _plain_dir(path: str, label: str) -> Path:
    """An absolute directory whose path has no symlinked component."""
    raw = Path(path)
    if not raw.is_absolute():
        raise SandboxError(f"{label} is not absolute: {path}")
    real = Path(os.path.realpath(raw))
    if real != raw:
        raise SandboxError(f"{label} is not a plain path: {path}")
    if not real.is_dir():
        raise SandboxError(f"{label} is not a directory: {path}")
    return real


def _work(path: str) -> Path:
    root = _plain_dir(path, "work")
    if not root.name.startswith(WORK_PREFIX):
        raise SandboxError(f"work directory is not an aegis sandbox: {path}")
    return root


def _contains(parent: Path, child: Path) -> bool:
    return child == parent or parent in child.parents


def covers(parent: Path, child: Path) -> bool:
    """True when ``parent`` contains ``child``, both resolved."""
    return _contains(Path(os.path.realpath(parent)), Path(os.path.realpath(child)))


def _inside_work(work: Path, value: str, label: str) -> None:
    path = Path(value)
    if not path.is_absolute():
        raise SandboxError(f"{label} is not absolute: {value}")
    real = Path(os.path.realpath(path))
    if not _contains(work, real):
        raise SandboxError(
            f"{label} must stay inside the sandbox work directory: {value}"
        )


def clean_env(work: Path, env: dict[str, str] | None) -> dict[str, str]:
    """The child environment, rebuilt from a small allowlist."""
    child = dict(FIXED_ENV)
    for key, value in (env or {}).items():
        if key not in ALLOWED_ENV:
            raise SandboxError(f"refusing to pass {key} into the sandbox")
        if not isinstance(value, str) or "\x00" in value or "\n" in value:
            raise SandboxError(f"refusing a malformed value for {key}")
        if key in FIXED_ENV:
            continue
        if key in FLAG_ENV:
            if value not in ("0", "1"):
                raise SandboxError(f"{key} must be 0 or 1")
        elif key == "PYTHONPATH":
            for entry in value.split(os.pathsep):
                if entry:
                    _inside_work(work, entry, "PYTHONPATH entry")
        elif key == "UV_PYTHON":
            path = Path(value)
            if not path.is_absolute() or not path.exists():
                raise SandboxError(f"UV_PYTHON is not an absolute interpreter: {value}")
        elif key == "UV_PYTHON_DOWNLOADS":
            if value not in ("never", "automatic"):
                raise SandboxError(f"UV_PYTHON_DOWNLOADS is not a known mode: {value}")
        else:
            _inside_work(work, value, key)
        child[key] = value
    return child


def _hides(work: Path, target: Path, hide: Iterable[str]) -> list[Path]:
    """Canonical paths to cover with tmpfs before the command runs."""
    wanted: list[Path] = []
    for item in (*DEFAULT_HIDES, *hide):
        real = Path(os.path.realpath(item))
        if not real.is_absolute():
            raise SandboxError(f"hide path is not absolute: {item}")
        if real == Path("/"):
            raise SandboxError("refusing to hide the whole filesystem")
        if (
            _contains(real, work)
            or _contains(real, target)
            or real == work
            or real == target
        ):
            raise SandboxError(
                f"hide path would hide the candidate or its sandbox: {item}"
            )
        if real not in wanted:
            wanted.append(real)
    return wanted


def _setpriv_argv(setpriv: str, argv: list[str]) -> list[str]:
    return [
        setpriv,
        f"--reuid={NOBODY}",
        f"--regid={NOBODY}",
        "--clear-groups",
        "--no-new-privs",
        "--inh-caps=-all",
        "--ambient-caps=-all",
        "--bounding-set=-all",
        "--",
        *argv,
    ]


def setup(
    work: Path, directories: Iterable[str], uid: int = NOBODY, gid: int = NOBODY
) -> None:
    """Give the sandbox directories to the unprivileged user. Root only."""
    if os.geteuid() != 0:
        raise SandboxError("sandbox setup must run as root")
    root = _work(str(work))
    os.chmod(root, 0o755)
    for name in directories:
        if name in ("", ".", "..") or "/" in name:
            raise SandboxError(f"invalid sandbox directory name: {name!r}")
        path = root / name
        if path.is_symlink():
            raise SandboxError(f"sandbox directory is a symlink: {path}")
        if not path.exists():
            path.mkdir(mode=0o700)
        if not path.is_dir():
            raise SandboxError(f"sandbox directory is not a directory: {path}")
        os.chown(path, uid, gid)
        os.chmod(path, 0o700)


def cleanup(work: Path) -> None:
    """Remove a sandbox the unprivileged caller can no longer delete. Root only."""
    if os.geteuid() != 0:
        raise SandboxError("sandbox cleanup must run as root")
    root = _work(str(work))
    shutil.rmtree(root)


def run(
    work: Path,
    cwd: Path,
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    network: str = "none",
    hide: Iterable[str] = (),
    timeout: int = 1800,
) -> subprocess.CompletedProcess:
    """Run ``argv`` as the unprivileged user in a private sandbox."""
    if os.geteuid() != 0:
        raise SandboxError("sandbox run must be reached as root")
    root = _work(str(work))
    target = _plain_dir(str(cwd), "cwd")
    if not _contains(root, target):
        raise SandboxError(f"cwd is outside the sandbox work directory: {cwd}")
    if network not in ("none", "host"):
        raise SandboxError(f"unknown network mode: {network}")
    if not argv:
        raise SandboxError("the sandbox has no command")
    executable = Path(argv[0])
    if not executable.is_absolute():
        raise SandboxError(f"the sandbox command is not absolute: {argv[0]}")
    if not executable.exists() or not os.access(executable, os.X_OK):
        raise SandboxError(f"the sandbox command is not executable: {argv[0]}")
    child = clean_env(root, env)
    hides = _hides(root, target, hide)

    unshare = _tool("unshare")
    mount = _tool("mount")
    setpriv = _tool("setpriv")
    ip = _tool("ip") if network == "none" else None

    enter = [
        sys.executable,
        str(SANDBOX_PATH),
        "_enter",
        "--work",
        str(root),
        "--cwd",
        str(target),
        "--network",
        network,
        "--mount",
        mount,
        "--setpriv",
        setpriv,
    ]
    if ip is not None:
        enter += ["--ip", ip]
    for item in hides:
        enter += ["--hide", str(item)]
    for key, value in child.items():
        enter += ["--env", f"{key}={value}"]
    enter += ["--", *argv]

    unshare_argv = [unshare, "--mount", "--propagation", "private"]
    if network == "none":
        unshare_argv.append("--net")
    unshare_argv += ["--", *enter]
    marker = root / ".entered"
    marker.unlink(missing_ok=True)
    result = _execute(unshare_argv, timeout=timeout)
    if not marker.exists():
        detail = result.stderr.decode(errors="replace").strip()
        raise SandboxError(detail or "the sandbox never started the command")
    return result


def _enter(args: argparse.Namespace) -> int:
    """Inside the new namespaces, still root: cover credentials, then drop."""
    if os.geteuid() != 0:
        raise SandboxError("sandbox enter must run as root")
    root = _work(args.work)
    target = _plain_dir(args.cwd, "cwd")
    if not _contains(root, target):
        raise SandboxError("cwd is outside the sandbox work directory")
    child = clean_env(root, dict(item.split("=", 1) for item in args.env))
    hides = _hides(root, target, args.hide)

    def mount(*mount_args: str) -> None:
        result = subprocess.run(
            [args.mount, *mount_args], capture_output=True, text=True
        )
        if result.returncode != 0:
            raise SandboxError(
                f"mount {' '.join(mount_args)} failed: {result.stderr.strip()}"
            )

    mount("--make-rprivate", "/")
    # Trusted inputs and tests are immutable for the command, whatever their
    # ownership: the bind mount is private to this namespace.
    mount("--bind", str(target), str(target))
    mount("-o", "remount,ro,bind", str(target))
    covered: list[Path] = []
    for item in sorted(hides, key=lambda value: len(value.parts)):
        if any(_contains(done, item) for done in covered):
            continue
        if item.is_dir():
            mount("-t", "tmpfs", "-o", "mode=0755,size=1m", "tmpfs", str(item))
            covered.append(item)
        elif item.exists():
            mount("--bind", "/dev/null", str(item))
            covered.append(item)
    if args.network == "none":
        result = subprocess.run(
            [args.ip, "link", "set", "lo", "up"], capture_output=True, text=True
        )
        if result.returncode != 0:
            raise SandboxError(f"cannot bring loopback up: {result.stderr.strip()}")

    os.chdir(target)
    os.umask(0o077)
    marker = root / ".entered"
    marker.write_text("sandbox entered\n")
    marker.chmod(0o644)
    os.environ.clear()
    os.environ.update(child)
    os.execv(args.setpriv, _setpriv_argv(args.setpriv, args.argv))
    return EXIT_SETUP


def _execute(argv: list[str], *, timeout: int) -> subprocess.CompletedProcess:
    """Run the launcher with a new session, so a timeout kills the sandbox."""
    process = subprocess.Popen(
        argv,
        cwd="/",
        env={"PATH": PRIV_PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise SandboxError(f"the sandbox exceeded {timeout} seconds")
    result = subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
    if process.returncode == EXIT_SETUP and stderr.startswith(b"sandbox:"):
        raise SandboxError(stderr.decode(errors="replace").strip())
    return result


def _sudo() -> str:
    found = shutil.which("sudo", path=PRIV_PATH)
    if found is None:
        raise SandboxError(
            "passwordless sudo is required to prepare the isolated sandbox"
        )
    probe = subprocess.run(
        [found, "-n", "true"],
        env={"PATH": PRIV_PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        capture_output=True,
        timeout=30,
    )
    if probe.returncode != 0:
        raise SandboxError(
            "passwordless sudo is required to prepare the isolated sandbox; "
            "run locally with --no-isolate for a rehearsal"
        )
    return found


def invoke(args: list[str], *, timeout: int) -> subprocess.CompletedProcess:
    """Run this file as root, directly when already root and through sudo otherwise."""
    if os.geteuid() == 0:
        return _execute([sys.executable, str(SANDBOX_PATH), *args], timeout=timeout)
    return _execute(
        [_sudo(), "-n", "--", sys.executable, str(SANDBOX_PATH), *args], timeout=timeout
    )


def _prepare(work: Path, directories: Iterable[str]) -> None:
    args = ["setup", "--work", str(work)]
    for name in directories:
        args += ["--dir", name]
    result = invoke(args, timeout=120)
    if result.returncode != 0:
        raise SandboxError(
            result.stderr.decode(errors="replace").strip()
            or f"sandbox setup exited {result.returncode}"
        )


def prepare(work: Path, directories: Iterable[str]) -> None:
    """Public setup entry: direct root or passwordless sudo."""
    _prepare(work, directories)


def launch(
    work: Path,
    cwd: Path,
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    network: str = "none",
    hide: Iterable[str] = (),
    timeout: int = 1800,
) -> subprocess.CompletedProcess:
    """Public run entry: direct root or passwordless sudo."""
    args = ["run", "--work", str(work), "--cwd", str(cwd), "--network", network]
    for item in hide:
        args += ["--hide", str(item)]
    for key, value in (env or {}).items():
        args += ["--env", f"{key}={value}"]
    args += ["--", *argv]
    return invoke(args, timeout=timeout)


def discard(work: Path) -> None:
    """Remove a sandbox, best effort: root owns the directories it chowned."""
    try:
        result = invoke(["cleanup", "--work", str(work)], timeout=120)
    except (SandboxError, OSError):
        return
    if result.returncode != 0:
        shutil.rmtree(work, ignore_errors=True)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    setup_parser = sub.add_parser("setup")
    setup_parser.add_argument("--work", required=True)
    setup_parser.add_argument("--dir", action="append", default=[])
    setup_parser.add_argument("--uid", type=int, default=NOBODY)
    setup_parser.add_argument("--gid", type=int, default=NOBODY)

    run_parser = sub.add_parser("run")
    run_parser.add_argument("--work", required=True)
    run_parser.add_argument("--cwd", required=True)
    run_parser.add_argument("--network", choices=("none", "host"), default="none")
    run_parser.add_argument("--hide", action="append", default=[])
    run_parser.add_argument("--env", action="append", default=[])
    run_parser.add_argument("argv", nargs=argparse.REMAINDER)

    enter_parser = sub.add_parser("_enter")
    enter_parser.add_argument("--work", required=True)
    enter_parser.add_argument("--cwd", required=True)
    enter_parser.add_argument("--network", choices=("none", "host"), default="none")
    enter_parser.add_argument("--mount", required=True)
    enter_parser.add_argument("--setpriv", required=True)
    enter_parser.add_argument("--ip", default="")
    enter_parser.add_argument("--hide", action="append", default=[])
    enter_parser.add_argument("--env", action="append", default=[])
    enter_parser.add_argument("argv", nargs=argparse.REMAINDER)

    cleanup_parser = sub.add_parser("cleanup")
    cleanup_parser.add_argument("--work", required=True)

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse(argv)
        tail = getattr(args, "argv", [])
        if tail and tail[0] == "--":
            tail = tail[1:]
        args.argv = tail
        if args.command == "setup":
            setup(Path(args.work), args.dir, uid=args.uid, gid=args.gid)
            return 0
        if args.command == "cleanup":
            cleanup(Path(args.work))
            return 0
        if args.command == "run":
            if not args.argv:
                raise SandboxError("the sandbox has no command")
            result = run(
                Path(args.work),
                Path(args.cwd),
                args.argv,
                env=dict(item.split("=", 1) for item in args.env),
                network=args.network,
                hide=args.hide,
            )
            sys.stdout.buffer.write(result.stdout)
            sys.stdout.buffer.flush()
            sys.stderr.buffer.write(result.stderr)
            sys.stderr.buffer.flush()
            return result.returncode
        if args.command == "_enter":
            if not args.ip and args.network == "none":
                raise SandboxError("network isolation needs iproute2")
            return _enter(args)
        raise SandboxError(f"unknown command: {args.command}")
    except (SandboxError, OSError) as exc:
        print(f"sandbox: {exc}", file=sys.stderr)
        return EXIT_SETUP


if __name__ == "__main__":
    raise SystemExit(main())
