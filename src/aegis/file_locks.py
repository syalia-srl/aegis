"""Git-common file pins and non-destructive conflict checks."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import launch
from .ops import OpError

LIMIT = 16 * 1024 * 1024
DIRECTORY = "aegis-file-locks"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        return launch.run(["git", "-C", str(cwd), *args], env=env, timeout=30)
    except subprocess.TimeoutExpired as e:
        raise OpError("git_timeout", f"Git did not respond for {cwd}") from e


def repository(cwd: Path) -> tuple[Path, Path] | None:
    if not any((parent / ".git").exists() for parent in (cwd, *cwd.parents)):
        return None
    result = _git(
        cwd,
        "rev-parse",
        "--path-format=absolute",
        "--show-toplevel",
        "--git-common-dir",
    )
    if result.returncode:
        raise OpError("git_metadata_unavailable", f"Git could not resolve {cwd}")
    root, common = os.fsdecode(result.stdout).rstrip("\n").rsplit("\n", 1)
    return Path(root), Path(common)


def _parts(rel: Path) -> tuple[str, ...]:
    if not rel.parts or rel.is_absolute() or {".git", ".."}.intersection(rel.parts):
        raise OpError("bad_lock_path", f"{rel} is outside the lockable tree")
    return rel.parts


def _snapshot(root: Path, rel: Path, *, tree: bool) -> dict[str, str | None]:
    entries: dict[str, str | None] = {}
    remaining = LIMIT
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC

    def visit(parent: int, name: str, path: Path) -> None:
        nonlocal remaining
        if name == ".git":
            raise OpError("bad_lock_path", f"{path} contains Git metadata")
        with _open(parent, name, flags) as fd:
            before = os.fstat(fd)
            if stat.S_ISDIR(before.st_mode) and tree:
                entries[str(path)] = None
                for child in sorted(os.listdir(fd)):
                    visit(fd, child, path / child)
            elif stat.S_ISREG(before.st_mode) and before.st_nlink == 1:
                if before.st_size > remaining:
                    raise OpError(
                        "lock_too_large", "a single pin may hold up to 16 MiB"
                    )
                with os.fdopen(os.dup(fd), "rb") as stream:
                    data = stream.read(before.st_size + 1)
                if len(data) != before.st_size:
                    raise OpError("lock_conflict", f"{path} changed while being read")
                remaining -= len(data)
                entries[str(path)] = base64.b64encode(data).decode("ascii")
            else:
                raise OpError("bad_lock_path", f"{path} is linked or a special entry")
            after = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if _signature(before) != _signature(after):
                raise OpError("lock_conflict", f"{path} changed while being read")

    def descend(fd: int, parts: tuple[str, ...]) -> None:
        if len(parts) == 1:
            visit(fd, parts[0], rel)
        else:
            with _open(fd, parts[0], flags | os.O_DIRECTORY) as child:
                descend(child, parts[1:])

    with _open(None, str(root), flags | os.O_DIRECTORY) as fd:
        descend(fd, _parts(rel))
    return entries


def _signature(st: os.stat_result) -> tuple[int, ...]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink


@contextmanager
def _open(parent: int | None, name: str, flags: int) -> Iterator[int]:
    fd = os.open(name, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _within(child: Path, parent: Path) -> bool:
    return child == parent or child.is_relative_to(parent)


class Pins:
    def __init__(self, common: Path) -> None:
        self.directory = common / DIRECTORY
        self.manifest = self.directory / "pins.json"

    @contextmanager
    def transaction(self, *, create: bool = False) -> Iterator[dict[str, Any]]:
        if create:
            self.directory.mkdir(mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.directory, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        except FileNotFoundError:
            yield {}
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                with _open(fd, self.manifest.name, os.O_RDONLY | os.O_NOFOLLOW) as m:
                    with os.fdopen(os.dup(m), encoding="utf-8") as stream:
                        pins = json.load(stream)
            except FileNotFoundError:
                pins = {}
            yield pins
        finally:
            os.close(fd)

    def save(self, pins: dict[str, Any]) -> None:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.directory, delete=False
        ) as stream:
            tmp = Path(stream.name)
            try:
                json.dump(pins, stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(tmp, self.manifest)
                fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                tmp.unlink(missing_ok=True)


def _overlap(path: Path, member: Path, tree: bool, subtree: bool) -> bool:
    return (
        path == member
        or (tree and _within(path, member))
        or (subtree and _within(member, path))
    )


def _matches(pins: dict[str, Any], path: Path, *, subtree: bool = False) -> list[str]:
    return [
        selector
        for selector, rule in pins.items()
        if any(
            _overlap(path, Path(member), entries[member] is None, subtree)
            for member, entries in rule.items()
        )
    ]


def _diverges(root: Path, rule: dict[str, Any]) -> bool:
    for member, saved in rule.items():
        try:
            if _snapshot(root, Path(member), tree=saved[member] is None) != saved:
                return True
        except (OSError, OpError):
            return True
    return False


def conflicts(cwd: Path) -> list[str]:
    repo = repository(cwd)
    if repo is None:
        return []
    root, common = repo
    with Pins(common).transaction() as pins:
        return [selector for selector, rule in pins.items() if _diverges(root, rule)]


def change(
    cwd: Path,
    selector: str,
    action: str,
    *,
    literal: bool = False,
    guard: Path | None = None,
) -> dict:
    repo = repository(cwd)
    if repo is None:
        if action == "status":
            return {"available": False, "locks": [], "conflicts": []}
        raise OpError("not_a_repository", "file locks require a Git worktree")
    root, common = repo
    _parts(Path(selector))
    relative = cwd.relative_to(root) / selector
    _parts(relative)
    key = str(relative)
    store = Pins(common)
    with store.transaction(create=action == "lock") as pins:
        if action == "status":
            matching = _matches(pins, relative)
            return {
                "available": True,
                "locks": matching,
                "conflicts": [item for item in matching if _diverges(root, pins[item])],
                "direct": key in matching,
            }
        if action == "unlock":
            if key not in pins:
                raise OpError("unknown_lock", f"no lock for selector {key}")
            del pins[key]
            store.save(pins)
            return {"selector": key, "conflicts": []}
        if key in pins:
            raise OpError("already_locked", f"{key} is already pinned")
        expand = not literal and any(symbol in selector for symbol in "*?[")
        paths = (
            sorted(p.relative_to(root) for p in root.glob(key) if p.is_file())
            if expand
            else [relative]
        )
        if not paths:
            raise OpError("no_lock_matches", f"{key} matched no files")
        rule = {}
        encoded_size = 0
        for path in paths:
            if guard and (
                guard.is_relative_to(root / path) or (root / path).is_relative_to(guard)
            ):
                raise OpError("bad_lock_path", f"{path} overlaps Aegis state")
            if _matches(pins, path, subtree=True):
                raise OpError("already_locked", f"{path} overlaps an existing pin")
            entries = _snapshot(root, path, tree=not expand)
            rule[str(path)] = entries
            # Base64 adds one third; bound aggregate glob size too.
            encoded_size += sum(
                len(data) for data in entries.values() if data is not None
            )
            if encoded_size > 4 * ((LIMIT + 2) // 3):
                raise OpError("lock_too_large", "a single pin may hold up to 16 MiB")
        listing = _git(root, "worktree", "list", "--porcelain", "-z")
        if listing.returncode:
            raise OpError(
                "worktrees_unavailable", "Git could not enumerate linked worktrees"
            )
        worktrees = [
            Path(os.fsdecode(field.removeprefix(b"worktree ")))
            for field in listing.stdout.split(b"\0")
            if field.startswith(b"worktree ")
        ]
        divergent = [str(path) for path in worktrees if _diverges(path, rule)]
        pins[key] = rule
        store.save(pins)
        return {"selector": key, "conflicts": divergent}


def guard_write(path: Path, *, subtree: bool = False) -> None:
    """Check every Git root containing this path, including outer repositories."""
    cwd = path if subtree and path.is_dir() else path.parent
    while not cwd.is_dir() and cwd != cwd.parent:
        cwd = cwd.parent
    while (repo := repository(cwd)) is not None:
        root, common = repo
        if not path.is_relative_to(root):
            break
        with Pins(common).transaction() as pins:
            if matched := _matches(pins, path.relative_to(root), subtree=subtree):
                raise OpError(
                    "file_locked", f"{path.name} is protected by {matched[0]}"
                )
        if root == root.parent:
            break
        cwd = root.parent
