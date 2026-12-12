"""Verify an extracted release with bundled pip and optional Chromium."""

import argparse
from contextlib import contextmanager
import ctypes
import errno
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import urlopen


def deny_sockets():
    seccomp = ctypes.CDLL("libseccomp.so.2")
    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]
    context = seccomp.seccomp_init(0x7FFF0000)  # Allow by default.
    if not context:
        raise RuntimeError("Could not initialize seccomp")
    try:
        # The installer requires no sockets. Block alternate socket entry points
        # and io_uring as well. subprocess closes inherited file descriptors.
        for name in (b"socket", b"socketpair", b"socketcall", b"io_uring_setup"):
            number = seccomp.seccomp_syscall_resolve_name(name)
            if seccomp.seccomp_rule_add(context, 0x00050000 | errno.EPERM, number, 0):
                raise RuntimeError(f"Could not install seccomp rule {name!r}")
        if seccomp.seccomp_load(context):
            raise RuntimeError("Could not load seccomp")
    finally:
        seccomp.seccomp_release(context)
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.socket(family)
        except PermissionError as error:
            if error.errno == errno.EPERM:
                continue
            raise
        raise RuntimeError("IP socket unexpectedly permitted")
    os.execv(sys.argv[2], sys.argv[2:])


@contextmanager
def process(args, **kwargs):
    proc = subprocess.Popen(args, **kwargs)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def until(check):
    for _ in range(100):
        try:
            result = check()
            if result:
                return result
        except OSError:
            pass
        time.sleep(0.1)
    raise RuntimeError("Smoke check timed out")


def smoke(browser, work, env, aegis, python):
    workspace = work / "workspace"
    workspace.mkdir()
    (workspace / ".aegis.yaml").write_text(
        "model_ranking: false\nnetwork:\n  enabled: false\n"
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    args = [
        aegis,
        "serve",
        "--root",
        workspace,
        "--port",
        str(port),
        "--claude",
        "/bin/false",
        "--codex",
        "/bin/false",
        "--opencode",
        "/bin/false",
        "--cursor",
        "/bin/false",
    ]
    with process(
        args,
        env=env,
        cwd=workspace,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as server:

        def entry():
            with urlopen(url, timeout=1) as response:
                return b"/static/js/app.js" in response.read()

        until(entry)
        auth_url = next(
            line[5:].strip() for line in server.stdout if line.startswith("open ")
        )
        with urlopen(f"{url}/static/js/app.js", timeout=3) as response:
            if response.status != 200 or len(response.read()) < 100:
                raise RuntimeError("Packaged JS did not load")
        print("Loopback HTTP: Aegis index and packaged app.js returned 200", flush=True)
        if browser:
            profile = work / "chromium"
            commands = [
                browser,
                "--headless",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-background-networking",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                "about:blank",
            ]
            # Chrome's launcher needs system utilities. The pip and CLI checks
            # still use the empty PATH and run under the socket filter.
            with (
                (work / "chromium.stderr").open("w+") as log,
                process(
                    commands,
                    env={**env, "PATH": "/usr/bin:/bin"},
                    stdout=subprocess.DEVNULL,
                    stderr=log,
                ) as chromium,
            ):
                port_file = profile / "DevToolsActivePort"

                def debug_port_file():
                    if chromium.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(
                            f"Chromium exited ({chromium.returncode}):\n{log.read()}"
                        )
                    return port_file.read_text().splitlines()

                debug_port = until(debug_port_file)[0]
                with urlopen(
                    f"http://127.0.0.1:{debug_port}/json/list", timeout=3
                ) as response:
                    target = next(
                        item for item in json.load(response) if item["type"] == "page"
                    )
                subprocess.run(
                    [python, "-c", BROWSER_CHECK],
                    check=True,
                    env=env,
                    input=json.dumps([target["webSocketDebuggerUrl"], auth_url]),
                    text=True,
                    timeout=30,
                )


BROWSER_CHECK = """
import json
import sys
import time
from websockets.sync.client import connect

endpoint, url = json.load(sys.stdin)
with connect(endpoint, proxy=None) as conn:
    count = 0

    def cdp(method, **params):
        global count
        count += 1
        conn.send(json.dumps(dict(id=count, method=method, params=params)))
        while True:
            result = json.loads(conn.recv(timeout=5))
            if result.get("id") == count:
                if "result" not in result:
                    raise RuntimeError("Chromium DevTools request failed")
                return result["result"]

    def evaluate(expression):
        response = cdp("Runtime.evaluate", expression=expression, returnByValue=True)
        return response["result"].get("value")

    def ready(expression):
        for _ in range(80):
            if evaluate(expression):
                return
            time.sleep(0.1)
        raise RuntimeError("Chromium UI did not reach expected state: " + str(evaluate(
            "JSON.stringify({title: document.title, fleet: !!document.querySelector('#tab-fleet'), "
            "view: document.querySelector('#a2')?.dataset.view, query: !!location.search, "
            "help: document.querySelector('#help')?.textContent.length})")))

    cdp("Page.navigate", url=url)
    ready("document.title === 'Fleet · aegis' && !location.search")
    cdp("Runtime.evaluate", expression="document.querySelector('#help-btn').click()")
    ready("document.querySelector('#a2')?.dataset.view === 'help' && "
          "document.querySelector('#help')?.textContent.trim().length > 100")
    print("Chromium: authenticated Fleet loaded and Help opened")
"""


def verify(archive, version, mode, browser, other_python):
    with tempfile.TemporaryDirectory(prefix=".verify-", dir=archive.parent) as temp:
        work = Path(temp)
        for directory in ("home", "tmp", "bin"):
            (work / directory).mkdir()
        # This PATH intentionally excludes uv, compilers and agent CLIs.
        env = {
            "HOME": str(work / "home"),
            "TMPDIR": str(work / "tmp"),
            "PATH": str(work / "bin"),
            "PIP_CONFIG_FILE": os.devnull,
            "LANG": "C.UTF-8",
        }
        subprocess.run(
            ["sha256sum", "-c", archive.name + ".sha256"],
            cwd=archive.parent,
            check=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(work, filter="data")
        bundle = work / archive.name.removesuffix(".tar.gz")
        deny = [sys.executable, str(Path(__file__).resolve()), "--deny-sockets"]
        subprocess.run(
            deny + [sys.executable, "-m", "venv", work / "venv"], check=True, env=env
        )
        python = work / "venv/bin/python"
        pip = [python, "-m", "pip", "--isolated", "--disable-pip-version-check"]
        install = [
            "install",
            "--no-index",
            "--no-cache-dir",
            "--find-links=./wheels",
            "--only-binary=:all:",
            "--require-hashes",
            "-r",
            "requirements.txt",
        ]

        def run(args):
            return subprocess.run(
                deny + args,
                env=env,
                cwd=bundle,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )

        def expect_failure(result, label, expected):
            if isinstance(expected, str):
                expected = (expected,)
            if result.returncode != 1 or not any(
                message in result.stdout for message in expected
            ):
                raise RuntimeError(
                    f"{label} failure check did not match:\n{result.stdout}"
                )
            matched = next(message for message in expected if message in result.stdout)
            print(f"{label}: exit {result.returncode}, {matched}")

        wheels = sorted((bundle / "wheels").glob("*.whl"))
        dependency = next(
            wheel for wheel in wheels if not wheel.name.startswith("aegis_harness-")
        )
        name = dependency.name.split("-", 1)[0].replace("_", "-")
        wheel_data = dependency.read_bytes()
        dependency.unlink()
        expect_failure(
            run(pip + install),
            "Missing wheel",
            f"No matching distribution found for {name}",
        )
        dependency.write_bytes(wheel_data + b"bad hash")
        expect_failure(run(pip + install), "Corrupt wheel", "DO NOT MATCH THE HASHES")
        dependency.write_bytes(wheel_data)

        for command in (
            pip + ["--version"],
            pip + install,
            pip + ["check"],
            [work / "venv/bin/aegis", "--version"],
        ):
            result = run(command)
            if result.returncode:
                raise RuntimeError(
                    f"Offline command failed ({result.returncode}):\n{result.stdout}"
                )
            last_line = result.stdout.strip().splitlines()[-1]
            if last_line.startswith("Successfully installed "):
                print(f"pip installed {len(last_line.split()[2:])} distributions")
            else:
                print(last_line)
        print(
            f"Installer used {platform.python_version()}, {platform.machine()}, "
            f"{' '.join(platform.libc_ver())}; socket filter verified AF_INET and AF_INET6 EPERM"
        )
        if other_python:
            subprocess.run(
                deny + [other_python, "-m", "venv", work / "other"], env=env, check=True
            )
            expect_failure(
                run([work / "other/bin/python", *pip[1:], *install]),
                "Unsupported Python",
                ("No matching distribution found", "requires a different Python"),
            )
        aegis = work / "venv/bin/aegis"
        if last_line != f"aegis {version}":
            raise RuntimeError(f"Expected aegis {version}, got {last_line}")
        if mode == "tui":
            workspace = work / "workspace"
            workspace.mkdir()
            config = [aegis, "config", "agent"]
            for args, expected in [
                (["list"], "no agents declared"),
                (
                    [
                        "add",
                        "offline",
                        "--provider",
                        "opencode",
                        "--model",
                        "local/test",
                    ],
                    "added agent",
                ),
                (["list"], "local/test"),
            ]:
                result = subprocess.run(
                    deny + config + args,
                    env=env,
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=15,
                )
                if expected not in result.stdout:
                    raise RuntimeError(f"TUI config command did not report {expected}")
            print(
                "TUI CLI: listed an empty workspace, added an agent, and read it back"
            )
        else:
            smoke(browser, work, env, aegis, python)
        print(f"{len(list((bundle / 'wheels').glob('*.whl')))} wheels verified")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--deny-sockets":
        deny_sockets()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("archive", type=Path)
        parser.add_argument("version")
        parser.add_argument("--mode", choices=("web", "tui"), default="web")
        parser.add_argument("--chromium", type=Path)
        parser.add_argument("--other-python", type=Path)
        args = parser.parse_args()
        verify(
            args.archive.resolve(),
            args.version,
            args.mode,
            args.chromium,
            args.other_python,
        )
