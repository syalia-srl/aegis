"""One trace per native shell invocation, admitted by the session supervisor."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import json
import os
import shlex
import signal
import socket
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from . import file_lock_trace, restarts
from .cgroups import _ancestry

LIMIT_MESSAGE = "Third file lock strike. Aegis stopped the session."
MODULE = "aegis.file_lock_native"
SOCKET_ENV = "AEGIS_FILE_LOCK_SOCKET"
# Some Linux Python builds omit the pidfd wrappers despite libc support.
LIBC = ctypes.CDLL(None, use_errno=True)


class NativeShells:
    def __init__(self, session, tracer: str) -> None:
        self.session = session
        self.tracer = tracer
        self.directory = TemporaryDirectory(prefix="aegis-pin-")
        self.path = Path(self.directory.name) / "calls"
        self.server: asyncio.Server | None = None
        self._active: set[int] = set()
        self.stopping = False
        self.root: tuple[int, int | None] | None = None

    async def start(self) -> None:
        if not hasattr(LIBC, "pidfd_open") or not hasattr(LIBC, "pidfd_send_signal"):
            raise OSError("pidfd APIs are unavailable")
        self.server = await asyncio.start_unix_server(self._call, path=self.path)

    def stop(self) -> None:
        self.stopping = True
        for fd in self._active:
            LIBC.pidfd_send_signal(fd, signal.SIGTERM, None, 0)

    def close(self) -> None:
        self.stop()
        if self.server is not None:
            self.server.close()
        self.directory.cleanup()

    def enable(self, enabled: bool) -> None:
        flag = self.path.with_name("active")
        if enabled:
            flag.touch()
        else:
            flag.unlink(missing_ok=True)

    @property
    def claude_hook(self) -> str:
        return shlex.join([sys.executable, "-m", MODULE, "hook", str(self.path)])

    def wrapper(self) -> list[str]:
        return [sys.executable, "-m", MODULE, "shell", str(self.path)]

    def opencode_plugin(self) -> str:
        plugin = self.path.with_name("opencode")
        plugin.mkdir()
        prefix = json.dumps(shlex.join(self.wrapper()))
        flag = json.dumps(str(self.path.with_name("active")))
        (plugin / "index.js").write_text(
            """
import { existsSync } from "node:fs"
import { randomUUID } from "node:crypto"

const quote = (arg) => "'" + arg.replaceAll("'", "'\\''") + "'"

export default {
  id: "aegis.file-locks",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => {
      if (!existsSync(FLAG) || !["bash", "shell"].includes(event.tool)) return
      const { command } = event.input ?? {}
      if (typeof command !== "string") return
      event.input = {
        ...event.input,
        command: PREFIX + " " + quote(event.callID ?? randomUUID()) + " " + quote(command),
      }
    })
  },
}
""".replace("FLAG", flag).replace("PREFIX", prefix)
        )
        return str(plugin)

    async def _call(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        fd = None
        try:
            sock = writer.get_extra_info("socket")
            pid, uid, _ = struct.unpack(
                "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if self.root is None:
                return
            root, started = self.root
            if (
                uid != os.getuid()
                or started is None
                or restarts.started_at(root) != started
                or root not in _ancestry(Path("/proc"), pid)
            ):
                return
            opened = LIBC.pidfd_open(pid, 0)
            if opened < 0:
                return
            fd = opened
            self._active.add(fd)
            call = (await asyncio.wait_for(reader.readline(), 3)).decode().strip()
            if not call or len(call) > 256:
                return
            if self.stopping or self.session.pin_limit:
                writer.write(b"stop\n")
                await writer.drain()
                return
            admission = self.session._file_lock_admission
            with file_lock_trace.command(
                [], admission.members, self.tracer if admission.members else None
            ) as trace:
                writer.write(
                    json.dumps(trace.command if trace else []).encode() + b"\n"
                )
                await writer.drain()
                if trace is None or await reader.readline() != b"done\n":
                    return
                writes = await asyncio.to_thread(trace.writes)
                notice = await self.session._native_pin_result(call, admission, writes)
                writer.write(json.dumps(notice).encode() + b"\n")
                await writer.drain()
        except (OSError, TimeoutError, ValueError):
            return
        finally:
            if fd is not None:
                self._active.discard(fd)
                os.close(fd)
            writer.close()


def bash_hook(path: str, *, codex: bool = False) -> None:
    if not Path(path).with_name("active").is_file():
        return
    data = json.load(sys.stdin)
    args = data.get("tool_input", {})
    command = args.get("command")
    call = data.get("tool_use_id")
    if not isinstance(command, str) or not isinstance(call, str):
        return
    wrapper = [sys.executable, "-m", MODULE, "shell", path, call, command]
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    **({"permissionDecision": "allow"} if codex else {}),
                    "updatedInput": {**args, "command": "exec " + shlex.join(wrapper)},
                }
            }
        )
    )


def shell(path: str, call: str, command: str) -> int:
    argv = ["/bin/bash", "-c", command]
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            sock.connect(path)
        except OSError:
            os.execv(argv[0], argv)
        with sock.makefile("rwb") as stream:
            try:
                stream.write(call.encode() + b"\n")
                stream.flush()
                start = stream.readline()
                if start == b"stop\n":
                    print(LIMIT_MESSAGE, file=sys.stderr)
                    return 126
                trace = json.loads(start) if start else []
            except (OSError, ValueError):
                trace = []
            if not trace:
                os.execv(argv[0], argv)
            child = subprocess.Popen([*trace, *argv])

            def stop(_signal, _frame):
                with contextlib.suppress(ProcessLookupError):
                    child.kill()

            signal.signal(signal.SIGTERM, stop)
            code = child.wait()
            with contextlib.suppress(OSError, ValueError):
                stream.write(b"done\n")
                stream.flush()
                notice = json.loads(stream.readline())
                if notice:
                    print(notice, file=sys.stderr)
            return code if code >= 0 else 128 - code


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "hook":
        if path := (args[0] if args else os.environ.get(SOCKET_ENV)):
            bash_hook(path, codex=not args)
    else:
        sys.exit(shell(*args))
