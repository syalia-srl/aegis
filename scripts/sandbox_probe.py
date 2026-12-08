"""Negative rehearsal inside the isolated sandbox.

Run this file as the sandbox command, never as root and never on the host. It
asserts the guarantees the execution attestation claims: an unprivileged
uid/gid with no supplementary groups or capabilities, no new privileges, no
usable sudo, loopback networking only, no credential environment or paths, and
a read-only candidate tree with a private HOME and TMPDIR.

It prints one JSON document and exits 0 only when every check passed.
"""

from __future__ import annotations

import ctypes
import errno
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

NOBODY = 65534
PR_GET_NO_NEW_PRIVS = 39
ENV_ALLOWED = {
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
DENIED_PREFIXES = (
    "GITHUB_",
    "ACTIONS_",
    "RUNNER_",
    "INPUT_",
    "TOKEN",
    "SECRET",
    "AWS_",
    "SSH_",
    "GIT_",
)


def _status() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            values[key.strip()] = value.strip()
    return values


def _check(name: str, ok: bool, detail: str = "") -> dict[str, object]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _identity(status: dict[str, str]) -> list[dict[str, object]]:
    checks = [
        _check(
            "uid_gid",
            (os.getuid(), os.geteuid(), os.getgid(), os.getegid())
            == (NOBODY, NOBODY, NOBODY, NOBODY),
            f"uids={os.getuid()}/{os.geteuid()} gids={os.getgid()}/{os.getegid()}",
        ),
        _check(
            "saved_ids",
            all(int(value) == NOBODY for value in status.get("Uid", "").split())
            and all(int(value) == NOBODY for value in status.get("Gid", "").split()),
            f"Uid={status.get('Uid')} Gid={status.get('Gid')}",
        ),
        _check("groups", os.getgroups() == [], f"groups={os.getgroups()}"),
    ]
    caps = {
        key: status.get(key, "")
        for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
    }
    checks.append(
        _check(
            "capabilities",
            all(int(value or "0", 16) == 0 for value in caps.values()),
            str(caps),
        )
    )
    checks.append(
        _check(
            "no_new_privs",
            status.get("NoNewPrivs") == "1"
            and ctypes.CDLL(None).prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) == 1,
            f"NoNewPrivs={status.get('NoNewPrivs')}",
        )
    )
    return checks


def _privilege() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []
    try:
        os.setuid(0)
        checks.append(_check("no_regain_root", False, "setuid(0) succeeded"))
    except OSError as exc:
        checks.append(_check("no_regain_root", exc.errno == errno.EPERM, str(exc)))
    sudo = "/usr/bin/sudo"
    if not os.path.exists(sudo):
        checks.append(_check("sudo_disabled", True, "sudo is not installed"))
        return checks
    result = subprocess.run(
        [sudo, "-n", "true"], capture_output=True, text=True, timeout=30
    )
    detail = (result.stderr or result.stdout).strip()[:200]
    checks.append(
        _check(
            "sudo_disabled",
            result.returncode != 0,
            f"exit={result.returncode} {detail}",
        )
    )
    return checks


def _network() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(10)
    port = server.getsockname()[1]
    received: list[bytes] = []

    def serve() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(1))
                conn.sendall(b"pong")
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            client.sendall(b"ping")
            reply = client.recv(4)
        ok = reply == b"pong" and received == [b"p"]
    except OSError as exc:
        ok = False
        reply = repr(exc).encode()
    finally:
        server.close()
        thread.join(timeout=10)
    checks.append(_check("loopback", ok, f"reply={reply!r}"))

    for address in (("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            with socket.create_connection(address, timeout=3):
                reachable = True
        except OSError:
            reachable = False
        checks.append(
            _check(
                f"no_network_{address[0]}",
                not reachable,
                "unreachable" if not reachable else "connected off the host",
            )
        )
    return checks


def _environment() -> list[dict[str, object]]:
    keys = sorted(os.environ)
    unexpected = [key for key in keys if key not in ENV_ALLOWED]
    suspicious = [
        key for key in keys if key.startswith(DENIED_PREFIXES) or "TOKEN" in key
    ]
    return [
        _check(
            "environment_allowlist",
            not unexpected and not suspicious,
            f"keys={keys}",
        )
    ]


def _private_dirs(home: str, tmp: str) -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []
    for name, value in (
        ("home", os.environ.get("HOME", "")),
        ("tmpdir", os.environ.get("TMPDIR", "")),
    ):
        expected = home if name == "home" else tmp
        ok = value == expected and Path(value).is_dir()
        detail = f"{name}={value!r}"
        if ok:
            try:
                marker = Path(value) / ".sandbox-probe"
                marker.write_text("ok")
                marker.unlink()
            except OSError as exc:
                ok = False
                detail += f" not writable: {exc}"
        checks.append(_check(f"{name}_private", ok, detail))
    return checks


def _mounts() -> list[dict[str, object]]:
    lines = Path("/proc/self/mountinfo").read_text().splitlines()
    checks: list[dict[str, object]] = []
    for target in ("/home", "/run/user", "/run/secrets"):
        if not Path(target).is_dir():
            continue
        found = any(f" {target} " in line and " - tmpfs " in line for line in lines)
        checks.append(_check(f"covered{target.replace('/', '_')}", found, target))
    return checks


def _sockets() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []
    for path in ("/run/docker.sock", "/var/run/docker.sock"):
        if not os.path.lexists(path):
            checks.append(_check(f"absent:{path}", True, path))
            continue
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(3)
        try:
            client.connect(path)
            reachable = True
        except OSError:
            reachable = False
        finally:
            client.close()
        checks.append(
            _check(
                f"unusable:{path}",
                not reachable,
                "connected" if reachable else "not a usable socket",
            )
        )
    return checks


def _immutable(cwd: str) -> list[dict[str, object]]:
    root = Path(cwd)
    canary = root / "sandbox-canary.txt"
    checks: list[dict[str, object]] = [
        _check("cwd", root.is_dir(), str(root)),
        _check("cwd_not_writable", not os.access(root, os.W_OK), str(root)),
    ]
    try:
        with canary.open("a") as handle:
            handle.write("probe\n")
        checks.append(_check("existing_file_immutable", False, str(canary)))
    except OSError as exc:
        checks.append(
            _check(
                "existing_file_immutable",
                exc.errno in (errno.EACCES, errno.EROFS, errno.EPERM),
                f"{errno.errorcode.get(exc.errno)} {canary}",
            )
        )
    try:
        (root / "sandbox-created.txt").write_text("probe\n")
        checks.append(_check("new_file_denied", False, str(root)))
    except OSError as exc:
        checks.append(
            _check(
                "new_file_denied",
                exc.errno in (errno.EACCES, errno.EROFS, errno.EPERM),
                f"{errno.errorcode.get(exc.errno)}",
            )
        )
    return checks


def _absent(paths: list[str]) -> list[dict[str, object]]:
    return [_check(f"absent:{path}", not os.path.lexists(path), path) for path in paths]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    absent: list[str] = []
    home = ""
    tmp = ""
    cwd = ""
    index = 0
    while index < len(args):
        flag = args[index]
        value = args[index + 1] if index + 1 < len(args) else ""
        if flag == "--absent":
            absent.append(value)
        elif flag == "--expect-home":
            home = value
        elif flag == "--expect-tmp":
            tmp = value
        elif flag == "--expect-cwd":
            cwd = value
        else:
            print(f"sandbox_probe: unknown argument {flag}", file=sys.stderr)
            return 2
        index += 2
    cwd = cwd or os.getcwd()
    status = _status()
    checks: list[dict[str, object]] = []
    checks += _identity(status)
    checks += _privilege()
    checks += _network()
    checks += _environment()
    checks += _private_dirs(home, tmp)
    checks += _mounts()
    checks += _sockets()
    checks += _immutable(cwd)
    checks += _absent(absent)
    ok = all(bool(item["ok"]) for item in checks)
    print(
        json.dumps(
            {
                "kind": "aegis-sandbox-probe/v1",
                "ok": ok,
                "uid": os.getuid(),
                "gid": os.getgid(),
                "checks": checks,
            },
            indent=2,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
