"""One interactive Freebuff CLI child per session, on a private PTY.

Freebuff 0.2.38 has no non-interactive protocol: the official CLI is a terminal
UI. This adapter runs it on a PTY with a session-scoped config directory
(``FREEBUFF_CONFIG_DIR``) so concurrent sessions cannot share a conversation
list, waits for the ready prompt, enters a prompt as a bracketed paste followed
by one Enter, and reads the saved conversation in ``chat-messages.json`` as the
source of transcript records. See ``docs/superpowers/specs/2026-12-07-freebuff-
driver-design.html`` for the measured contract.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import fcntl
import json
import logging
import os
import re
import shutil
import signal
import struct
import termios
import time
from collections import deque
from pathlib import Path
import pyte

from .. import launch
from ..claude.control import Catalog, Model
from ..claude.process import ControlError
from ..harness import TOKEN_VAR, URL_VAR, Launch
from .snapshot import normalize_text, parse_snapshot

log = logging.getLogger("aegis.freebuff")

COLS, ROWS = 140, 42
POLL_S = 0.15
READ_MAX = 65536
START_S = 60.0
READY_S = 15.0
BIND_S = 15.0
ACK_S = 20.0
PASTE_SETTLE_S = 0.15
INTERRUPT_S = 10.0
TERM_GRACE_S = 5.0
RESTORE_RECONCILE_S = 4.0

READY_MARK = "Enter a coding task"
LOGIN_MARK = "Press ENTER to login"
TAKEOVER_MARK = "Enter: take over"
DRAFT_MARK = "Esc: back to draft"
CONTROL_CODES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# Files copied from the person's own Freebuff config into a session's private
# one so the CLI keeps its sign-in without sharing its projects or run state.
SEED_FILES = (
    "credentials.json",
    "device-key.json",
    "settings.json",
    "analytics-id.json",
    "freebuff-metadata.json",
    "message-history.json",
)


def _winsize(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class FreebuffProcess:
    def __init__(self, bin: str, launch: Launch) -> None:
        self._bin = bin
        self._launch = launch
        self.permission = launch.permission
        self._root = (
            launch.stderr_path.parent.parent / "freebuff" / (launch.log_id or "probe")
        )
        self._config_dir = self._root / "config"
        self._ledger_path = self._root / "ledger.json"
        self._proc: asyncio.subprocess.Process | None = None
        self._fd: int | None = None
        self._exited = asyncio.Event()
        self._exited.set()
        self._quiet = False
        self._closing = False
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._screen = pyte.Screen(COLS, ROWS)
        self._stream = pyte.Stream(self._screen)
        self._session_id: str | None = launch.resume_id
        self._chat_dir: Path | None = None
        self._seen: dict = {}
        self._pending: dict | None = None
        self._queue: deque[str] = deque()
        self._ack_event: asyncio.Event | None = None
        self._wait_task: asyncio.Task | None = None
        self._poll_task: asyncio.Task | None = None
        self._interrupt_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    # -- what Session reads ------------------------------------------------
    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def running(self) -> bool:
        return (
            self._proc is not None
            and not self._exited.is_set()
            and self._proc.returncode is None
        )

    @property
    def session_id(self) -> str | None:
        return self._session_id

    async def catalog(self) -> Catalog:
        return _catalog()

    # -- lifecycle ---------------------------------------------------------
    async def start(self) -> None:
        if self._proc is not None and self.running:
            return
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._seed_config()
        self._quiet = False
        self._closing = False
        self._exited = asyncio.Event()
        await self._spawn()
        try:
            await self._wait_screen(
                lambda text: READY_MARK in text,
                START_S,
                "Freebuff did not reach its prompt",
            )
            chat = await self._bind_chat()
        except BaseException:
            await self.terminate()
            raise
        self._chat_dir = chat
        self._session_id = chat.name
        self._load_ledger()
        self._poll_task = asyncio.create_task(self._poll())
        self._emit(
            {
                "type": "init",
                "session_id": self._session_id,
                "model": "freebuff",
                "harness": "Freebuff",
                "cwd": str(self._launch.cwd),
            }
        )

    def _seed_config(self) -> None:
        self._config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        source = Path(
            os.environ.get("FREEBUFF_CONFIG_DIR")
            or (Path.home() / ".config" / "manicode")
        )
        if source.resolve() == self._config_dir.resolve():
            return
        for name in SEED_FILES:
            src, dst = source / name, self._config_dir / name
            if src.is_file() and not dst.exists():
                try:
                    shutil.copyfile(src, dst)
                    os.chmod(dst, 0o600)
                except OSError:
                    log.warning("freebuff: could not seed %s", name)

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(self._launch.env)
        for key in list(env):
            if key.startswith("AEGIS_") or key in (TOKEN_VAR, URL_VAR):
                env.pop(key, None)
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["FREEBUFF_CONFIG_DIR"] = str(self._config_dir)
        env.pop("NO_COLOR", None)
        return env

    async def _spawn(self) -> None:
        argv = [self._bin]
        if self._launch.resume_id:
            argv += ["--continue", self._launch.resume_id]
        master, slave = os.openpty()
        _winsize(master, COLS, ROWS)
        os.set_blocking(master, False)
        try:
            self._proc = await launch.pty(
                argv,
                tty=slave,
                cwd=self._launch.cwd,
                env=self._env(),
                cgroup=self._launch.cgroup,
                via=self._launch.via,
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self._fd = master
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._screen = pyte.Screen(COLS, ROWS)
        self._stream = pyte.Stream(self._screen)
        asyncio.get_running_loop().add_reader(master, self._readable, master)
        self._wait_task = asyncio.create_task(self._wait())

    def _readable(self, fd: int) -> None:
        if fd != self._fd:
            asyncio.get_running_loop().remove_reader(fd)
            return
        try:
            data = os.read(fd, READ_MAX)
        except BlockingIOError:
            return
        except OSError:
            self._stop_reader()
            return
        if not data:
            self._stop_reader()
            return
        text = self._decoder.decode(data)
        if not text:
            return
        try:
            self._stream.feed(text)
        except Exception:  # a glyph pyte cannot draw must not stop the reader
            log.debug("freebuff: pyte could not draw a chunk", exc_info=True)

    def _stop_reader(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().remove_reader(fd)
            with contextlib.suppress(OSError):
                os.close(fd)

    def _screen_text(self) -> str:
        return "\n".join(line.rstrip() for line in self._screen.display)

    def _blocking_reason(self, text: str | None = None) -> str | None:
        text = self._screen_text() if text is None else text
        if LOGIN_MARK in text:
            return (
                "Freebuff is not signed in on this machine; run `freebuff login`, "
                "then start the session again"
            )
        flat = " ".join(line.strip() for line in text.splitlines() if line.strip())
        if TAKEOVER_MARK in flat and DRAFT_MARK in flat:
            return (
                "Freebuff says another session is active; finish or take over that "
                "session in the Freebuff CLI, then try again"
            )
        if "Not enough hours" in flat and DRAFT_MARK in flat:
            start = flat.index("Not enough hours")
            return "Freebuff: " + flat[start : start + 240]
        if DRAFT_MARK in flat:
            # "Starting your model session…" is the normal brief wait after a
            # send. Any other draft prompt is one aegis cannot answer (a model
            # choice, a plan or another app option): report its words instead
            # of typing the prompt into it.
            if "Starting your model session" in flat:
                return None
            clean = [ln.strip(" │╭╮╰╯─") for ln in text.splitlines()]
            clean = [ln for ln in clean if ln]
            at = next(
                (i for i, ln in enumerate(clean) if DRAFT_MARK in ln), len(clean) - 1
            )
            words = " ".join(clean[max(0, at - 1) : at]).strip()
            return "Freebuff is waiting on a prompt this session cannot answer: " + (
                words[:240] or "see the Freebuff CLI"
            )
        return None

    def _is_ready(self) -> bool:
        if not self.running:
            return False
        text = self._screen_text()
        return READY_MARK in text and self._blocking_reason(text) is None

    def _tail(self, lines: int = 12) -> list[str]:
        text = self._screen_text()
        return [ln for ln in text.splitlines() if ln.strip()][-lines:]

    async def _wait_screen(self, want, timeout: float, what: str) -> None:
        end = time.monotonic() + timeout
        last = ""
        while time.monotonic() < end:
            if not self.running:
                raise ConnectionError(f"{what}: Freebuff exited")
            text = self._screen_text()
            last = text
            if reason := self._blocking_reason(text):
                raise ConnectionError(reason)
            if want(text):
                return
            await asyncio.sleep(0.05)
        tail = "; ".join(ln.strip() for ln in last.splitlines() if ln.strip())[-300:]
        raise TimeoutError(f"{what} within {timeout:.0f}s: {tail or 'no output'}")

    async def _write(self, data: bytes) -> None:
        fd = self._fd
        if fd is None or not self.running:
            raise ConnectionError("Freebuff is not running")
        view = memoryview(data)
        while view:
            try:
                n = os.write(fd, view[:4096])
            except BlockingIOError:
                await asyncio.sleep(0.005)
                continue
            except OSError as error:
                raise ConnectionError(f"Freebuff's terminal closed: {error}") from error
            view = view[n:]

    async def _wait(self) -> None:
        proc = self._proc
        if proc is None:
            return
        code = await proc.wait()
        self._exited.set()
        self._closing = True
        self._stop_reader()
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
        if self._interrupt_task is not None and not self._interrupt_task.done():
            self._interrupt_task.cancel()
        if self._quiet:
            return
        self._launch.on_exit(code, self._tail())

    async def _signal_end(self) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(OSError):
            await launch.signal_process_async(proc.pid, signal.SIGTERM, group=True)
        try:
            await asyncio.wait_for(proc.wait(), TERM_GRACE_S)
        except TimeoutError:
            with contextlib.suppress(OSError):
                await launch.signal_process_async(proc.pid, signal.SIGKILL, group=True)
            with contextlib.suppress(Exception):
                await proc.wait()

    async def terminate(self) -> None:
        self._quiet = True
        self._closing = True
        for task in (
            self._poll_task,
            self._interrupt_task,
            *(list(self._tasks)),
        ):
            if task is not None and not task.done():
                task.cancel()
        await self._signal_end()
        self._stop_reader()
        self._exited.set()
        if self._wait_task is not None and not self._wait_task.done():
            self._wait_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._wait_task
        self._proc = None

    # -- conversation binding and ledger ------------------------------------
    def _chats(self) -> list[Path]:
        projects = self._config_dir / "projects"
        if not projects.is_dir():
            return []
        return sorted(
            (p for p in projects.glob("*/chats/*") if p.is_dir()),
            key=lambda p: p.name,
        )

    async def _bind_chat(self) -> Path:
        end = time.monotonic() + BIND_S
        while time.monotonic() < end:
            chats = self._chats()
            if self._launch.resume_id:
                hit = [p for p in chats if p.name == self._launch.resume_id]
                if len(hit) == 1:
                    return hit[0]
                if len(hit) > 1:
                    raise ConnectionError(
                        "Freebuff had several conversations with the saved id"
                    )
            else:
                if len(chats) == 1:
                    return chats[0]
                if len(chats) > 1:
                    raise ConnectionError(
                        "Freebuff created several conversations; refusing to guess"
                    )
            if not self.running:
                raise ConnectionError("Freebuff exited before opening a conversation")
            await asyncio.sleep(0.05)
        raise TimeoutError("Freebuff did not open a conversation in time")

    def _ledger_load(self) -> dict:
        if not self._ledger_path.exists():
            return {}
        try:
            data = json.loads(self._ledger_path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _load_ledger(self) -> None:
        data = self._ledger_load()
        from_ledger = data.get("chat") == self._session_id
        if from_ledger:
            seen = data.get("seen")
            pending = data.get("pending")
            self._seen = seen if isinstance(seen, dict) else {}
            self._pending = pending if isinstance(pending, dict) else None
            if self._pending is not None:
                if self._pending.get("phase") == "prepared":
                    self._pending = None
                else:
                    self._pending["restored"] = True
        else:
            self._seen = {}
            self._pending = None
            if self._launch.resume_id:
                msgs = self._read_messages()
                if msgs:
                    _, self._seen, _, _ = parse_snapshot(msgs, {}, None)
        self._save_ledger()

    def _save_ledger(self) -> None:
        try:
            self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self._ledger_path.with_suffix(".tmp")
            body = json.dumps(
                {
                    "chat": self._session_id,
                    "seen": self._seen,
                    "pending": self._pending,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
            os.replace(tmp, self._ledger_path)
        except OSError:
            log.exception("freebuff: could not save the turn ledger")

    # -- reading the provider's conversation -------------------------------
    def _read_messages(self) -> list[dict] | None:
        if self._chat_dir is None:
            return None
        path = self._chat_dir / "chat-messages.json"
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return None  # missing or a partial write; keep the last good rows
        return data if isinstance(data, list) else None

    def _emit(self, record: dict) -> None:
        self._launch.on_line(json.dumps(record, ensure_ascii=False))

    async def _poll(self) -> None:
        while not self._closing:
            try:
                self._poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("freebuff: reading the conversation failed")
            await asyncio.sleep(POLL_S)

    def _poll_once(self) -> None:
        messages = self._read_messages()
        if messages is None:
            # No saved conversation yet: a rejection overlay (hours, sign-in,
            # another session) can still stop the prompt before anything saves.
            if self._pending and not self._pending.get("blocked_reported"):
                if reason := self._blocking_reason(self._screen_text()):
                    self._pending["blocked_reported"] = True
                    line = str(self._pending.get("text") or "")
                    self._pending = None
                    self._queue.clear()
                    self._cancel_interrupt()
                    self._save_ledger()
                    self._launch.on_error(reason, True, line)
                    if self._ack_event is not None:
                        self._ack_event.set()
            return
        pending_before = self._pending
        was_acked = bool(pending_before and pending_before.get("phase") == "acked")
        records, seen, pending, reply = parse_snapshot(
            messages, self._seen, self._pending
        )
        changed = bool(records) or seen != self._seen or pending != self._pending
        self._seen = seen
        self._pending = pending
        for record in records:
            self._emit(record)
        if pending and not pending.get("blocked_reported"):
            if reason := self._blocking_reason(self._screen_text()):
                pending["blocked_reported"] = True
                line = str(pending.get("text") or "")
                self._pending = None
                pending = None
                self._queue.clear()
                changed = True
                self._cancel_interrupt()
                self._launch.on_error(reason, True, line)
                if self._ack_event is not None:
                    self._ack_event.set()
        if pending and pending.get("mismatch") and not pending.get("mismatch_reported"):
            pending["mismatch_reported"] = True
            line = str(pending.get("text") or "")
            self._pending = None
            pending = None
            self._queue.clear()
            changed = True
            self._launch.on_error(
                "Freebuff recorded a different message than the one Aegis sent; "
                "delivery is unknown.",
                True,
                line,
            )
            if self._ack_event is not None:
                self._ack_event.set()
        if pending and pending.get("phase") == "acked" and not was_acked:
            if self._ack_event is not None:
                self._ack_event.set()
        if (
            pending
            and pending.get("phase") == "acked"
            and reply
            and reply["complete"]
            and self._is_ready()
        ):
            started = float(
                pending.get("submitted_at")
                or pending.get("started")
                or time.monotonic()
            )
            duration_ms = max(0, int((time.monotonic() - started) * 1000))
            if reply["interrupted"] or pending.get("interrupted"):
                self._emit(
                    {
                        "type": "result",
                        "error": True,
                        "subtype": "interrupted",
                        "stop_reason": None,
                        "duration_ms": duration_ms,
                    }
                )
            else:
                self._emit(
                    {
                        "type": "result",
                        "error": False,
                        "subtype": "success",
                        "stop_reason": "end_turn",
                        "duration_ms": duration_ms,
                    }
                )
            self._pending = None
            self._cancel_interrupt()
            changed = True
            self._dispatch_queued()
        elif (
            pending
            and pending.get("restored")
            and pending.get("phase") in ("submitted", "unknown")
            and self._is_ready()
            and time.monotonic() - float(pending.get("started") or 0)
            > RESTORE_RECONCILE_S
        ):
            self._emit(
                {
                    "type": "result",
                    "error": True,
                    "subtype": "delivery_unknown",
                    "stop_reason": "error",
                    "text": "Freebuff has no record of the previous prompt; "
                    "delivery is unknown.",
                }
            )
            self._pending = None
            changed = True
            self._dispatch_queued()
        if changed:
            self._save_ledger()

    def _dispatch_queued(self) -> None:
        if self._queue and self._pending is None and self._is_ready():
            text = self._queue.popleft()
            task = asyncio.create_task(self._send_queued(text))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _send_queued(self, text: str) -> None:
        try:
            await self._prepare_and_enter(text)
        except Exception as error:
            if self._pending is not None and self._pending.get("phase") == "prepared":
                self._pending = None
                self._save_ledger()
            self._launch.on_error(
                f"the message did not reach the agent: {error}", True, text
            )

    # -- sending -----------------------------------------------------------
    def _validate(self, text: str) -> str:
        text = normalize_text(text)
        if CONTROL_CODES.search(text):
            raise ValueError(
                "Freebuff cannot receive terminal control characters in a prompt"
            )
        if not text.strip():
            raise ValueError("a prompt cannot be empty")
        return text

    async def _prepare_and_enter(self, text: str) -> None:
        await self._wait_screen(
            lambda screen: READY_MARK in screen, READY_S, "Freebuff is not ready"
        )
        messages = self._read_messages() or []
        baseline = [
            str(m.get("id"))
            for m in messages
            if isinstance(m, dict) and isinstance(m.get("id"), str)
        ]
        now = time.monotonic()
        self._pending = {
            "id": f"{time.time_ns()}",
            "text": text,
            "baseline": baseline,
            "phase": "prepared",
            "started": now,
            "submitted_at": None,
            "interrupted": False,
        }
        self._ack_event = asyncio.Event()
        self._cancel_interrupt()
        self._save_ledger()
        try:
            await self._write(b"\x1b[200~" + text.encode("utf-8") + b"\x1b[201~")
            await asyncio.sleep(PASTE_SETTLE_S)
            if self._pending is None:
                return
            await self._write(b"\r")
            self._pending["phase"] = "submitted"
            self._pending["submitted_at"] = time.monotonic()
            self._save_ledger()
        except BaseException:
            if self._pending is not None and self._pending.get("phase") == "prepared":
                self._pending = None
                self._save_ledger()
            raise

    async def send(self, text: str) -> None:
        if not self.running:
            raise ConnectionError("Freebuff is not running")
        text = self._validate(text)
        if self._pending is not None:
            self._queue.append(text)
            return
        await self._prepare_and_enter(text)
        ack = self._ack_event
        if ack is None:
            raise ConnectionError("Freebuff was stopped before the prompt went out")
        waiters = [
            asyncio.create_task(ack.wait()),
            asyncio.create_task(self._exited.wait()),
        ]
        try:
            _, not_done = await asyncio.wait(
                waiters, timeout=ACK_S, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for task in waiters:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)
        if not ack.is_set():
            if self._exited.is_set():
                raise ConnectionError("Freebuff exited before acknowledging the prompt")
            if self._pending is not None and self._pending.get("phase") != "acked":
                self._pending = None
                self._save_ledger()
            raise TimeoutError(
                "Freebuff did not acknowledge the prompt; delivery is unknown"
            )

    async def interrupt(self) -> None:
        if not self.running or self._pending is None:
            return
        self._pending["interrupted"] = True
        self._save_ledger()
        await self._write(b"\x1b")
        self._cancel_interrupt()
        self._interrupt_task = asyncio.create_task(
            self._interrupt_expire(str(self._pending.get("id") or ""))
        )

    def _cancel_interrupt(self) -> None:
        if self._interrupt_task is not None and not self._interrupt_task.done():
            self._interrupt_task.cancel()
        self._interrupt_task = None

    async def _interrupt_expire(self, turn_id: str) -> None:
        await asyncio.sleep(INTERRUPT_S)
        if (
            self._pending is not None
            and str(self._pending.get("id") or "") == turn_id
            and self.running
        ):
            log.warning("freebuff: interrupt did not end the turn; stopping the CLI")
            self._closing = True
            await self._signal_end()

    async def set(self, kind: str, value: str) -> None:
        if kind == "permission":
            if value != "full":
                raise ControlError("Freebuff only runs with full access")
            return
        if kind == "model" and value in ("freebuff", ""):
            return
        if kind == "effort" and value == "high":
            return
        raise ControlError(
            f"Choose Freebuff's {kind} in the Freebuff CLI; aegis cannot set it"
        )


def _catalog() -> Catalog:
    return Catalog(
        (),
        (
            Model(
                "freebuff",
                "freebuff",
                "Freebuff",
                "Model and effort are chosen in the Freebuff CLI",
                ("high",),
                free=True,
            ),
        ),
    )
