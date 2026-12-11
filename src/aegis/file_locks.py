"""Git-common file pins and reconciliation of admitted worktrees."""

from __future__ import annotations

import base64
import ctypes
import errno
import fcntl
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import launch
from .ops import OpError

LIMIT = 16 * 1024 * 1024
DIRECTORY = "aegis-file-locks"
# Access while holding the corresponding manifest transaction.
_workflow_claims: dict[Path, int] = {}

DIR_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC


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


def _snapshot(
    root: Path,
    rel: Path,
    *,
    tree: bool,
    root_fd: int | None = None,
    observed: dict[str, os.stat_result] | None = None,
) -> dict[str, str | None]:
    entries: dict[str, str | None] = {}
    remaining = LIMIT
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC

    def visit(parent: int, name: str, path: Path) -> None:
        nonlocal remaining
        if name == ".git":
            raise OpError("bad_lock_path", f"{path} contains Git metadata")
        if observed is not None:
            link = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISLNK(link.st_mode):
                observed[str(path)] = link
                entries[str(path)] = "link:" + os.readlink(name, dir_fd=parent)
                if _signature(link) != _signature(
                    os.stat(name, dir_fd=parent, follow_symlinks=False)
                ):
                    raise OpError("lock_conflict", f"{path} changed while being read")
                return
        with _open(parent, name, flags) as fd:
            before = os.fstat(fd)
            if observed is not None:
                observed[str(path)] = before
            if stat.S_ISDIR(before.st_mode) and tree:
                if observed is not None and _mount_id(fd) != _mount_id(parent):
                    raise OpError(
                        "lock_conflict", f"{path} contains a mount; preserved"
                    )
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

    if root_fd is not None:
        descend(root_fd, _parts(rel))
    else:
        with _open_root(root) as fd:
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


@contextmanager
def _open_root(root: Path) -> Iterator[int]:
    with ExitStack() as stack:
        fd = stack.enter_context(_open(None, root.anchor, DIR_FLAGS))
        for part in root.parts[1:]:
            fd = stack.enter_context(_open(fd, part, DIR_FLAGS))
        yield fd


def _mount_id(fd: int) -> str:
    with Path(f"/proc/self/fdinfo/{fd}").open() as info:
        for line in info:
            if line.startswith("mnt_id:"):
                return line
    raise OSError(errno.ENOTSUP, "cannot verify the pin's mount")


def _within(child: Path, parent: Path) -> bool:
    return child == parent or child.is_relative_to(parent)


class Pins:
    def __init__(self, common: Path) -> None:
        self.directory = common / DIRECTORY
        self.manifest = self.directory / "pins.json"
        self.generations: dict[str, str] = {}
        self.worktrees: dict[str, dict[str, list[str]]] = {}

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
                        data = json.load(stream)
                if data.get("version") == 1:
                    pins = data["pins"]
                    self.generations = data["generations"]
                    self.worktrees = data["worktrees"]
                else:
                    pins = data
            except FileNotFoundError:
                pins = {}
            yield pins
        finally:
            os.close(fd)

    def save(self, pins: dict[str, Any]) -> None:
        if not pins:
            self.manifest.unlink(missing_ok=True)
            with _open(None, str(self.directory), DIR_FLAGS) as fd:
                os.fsync(fd)
            return
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.directory, delete=False
        ) as stream:
            tmp = Path(stream.name)
            try:
                json.dump(
                    {
                        "version": 1,
                        "pins": pins,
                        "generations": self.generations,
                        "worktrees": self.worktrees,
                    },
                    stream,
                )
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


def _matches_disk(root: Path, member: str, saved: dict[str, str | None]) -> bool:
    try:
        return _snapshot(root, Path(member), tree=saved[member] is None) == saved
    except (OSError, OpError):
        return False


def _diverges(root: Path, rule: dict[str, Any]) -> bool:
    return any(not _matches_disk(root, name, saved) for name, saved in rule.items())


def _worktrees(root: Path) -> list[Path]:
    listing = _git(root, "worktree", "list", "--porcelain", "-z")
    if listing.returncode:
        raise OpError(
            "worktrees_unavailable", "Git could not enumerate linked worktrees"
        )
    return [
        Path(os.fsdecode(field.removeprefix(b"worktree ")))
        for field in listing.stdout.split(b"\0")
        if field.startswith(b"worktree ")
    ]


def _identity(root: Path) -> str:
    with _open_root(root) as fd:
        info = os.fstat(fd)
    return f"{root}:{info.st_dev}:{info.st_ino}"


def _common_hint(marker: Path) -> Path:
    if marker.is_dir():
        return marker
    line = marker.read_text(errors="surrogateescape").rstrip("\n")
    if not line.startswith("gitdir: "):
        return marker
    gitdir = marker.parent / line.removeprefix("gitdir: ")
    try:
        return gitdir / (gitdir / "commondir").read_text(
            errors="surrogateescape"
        ).rstrip("\n")
    except FileNotFoundError:
        return gitdir


def _pin_roots(cwd: Path) -> Iterator[Path]:
    for parent in (cwd, *cwd.parents):
        marker = parent / ".git"
        try:
            if (
                not marker.exists()
                or not (_common_hint(marker) / DIRECTORY / "pins.json").exists()
            ):
                continue
        except FileNotFoundError:
            continue
        yield parent


def has_pins(cwd: Path) -> bool:
    return next(_pin_roots(cwd), None) is not None


@dataclass
class Admission:
    # common directory -> worktree -> (worktree identity, admitted generations)
    roots: dict[Path, dict[Path, tuple[str, set[str]]]] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    members: dict[Path, bool] = field(default_factory=dict)
    controlled: bool = False


def admit(cwd: Path, *, controlled: bool = False) -> Admission:
    admitted = Admission(controlled=controlled)
    try:
        _admit(cwd, admitted)
    except BaseException:
        release(admitted)
        raise
    return admitted


def _admit(cwd: Path, admitted: Admission) -> None:
    """Record divergences before dispatch, including in linked worktrees."""
    for parent in _pin_roots(cwd):
        repo = repository(parent)
        if repo is None:
            continue
        root, common = repo
        if common in admitted.roots:
            continue
        store = Pins(common)
        with store.transaction() as pins:
            if not pins:
                continue
            overlapping = common in _workflow_claims
            if overlapping and not admitted.controlled:
                continue
            if admitted.controlled:
                _workflow_claims[common] = _workflow_claims.get(common, 0) + 1
            roots = admitted.roots[common] = {}
            dirty = False
            for key in pins:
                if key not in store.generations:
                    store.generations[key] = secrets.token_hex(16)
                    dirty = True
            for worktree in _worktrees(root):
                try:
                    identity = _identity(worktree)
                except OSError:
                    continue
                states = store.worktrees.setdefault(identity, {})
                for key, rule in pins.items():
                    generation = store.generations[key]
                    previous = states.get(generation)
                    # Another traced invocation may have changed the bytes
                    # temporarily. Use the clean baseline it admitted.
                    if overlapping and previous is None:
                        continue
                    blocked = sorted(
                        set(previous or ())
                        | {
                            name
                            for name, saved in rule.items()
                            if not overlapping
                            and not _matches_disk(worktree, name, saved)
                        }
                    )
                    admitted.members.update(
                        (worktree / name, rule[name] is None)
                        for name in rule
                        if name not in blocked
                    )
                    if blocked != previous:
                        states[generation] = blocked
                        dirty = True
                    if blocked and worktree == root:
                        admitted.conflicts.append(f"{worktree / key}")
                roots[worktree] = (identity, set(states))
            if dirty:
                store.save(pins)


def release(admitted: Admission) -> None:
    if admitted.controlled:
        for common in admitted.roots:
            with Pins(common).transaction():
                remaining = _workflow_claims[common] - 1
                if remaining:
                    _workflow_claims[common] = remaining
                else:
                    del _workflow_claims[common]


def _rename(stage: int, parent: int, dest: str, flag: int) -> None:
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "atomic pin replacement is unavailable")
    if rename(stage, b"entry", parent, os.fsencode(dest), flag):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), dest)


def _parent(root: Path, rel: Path, stack: ExitStack) -> int:
    fd = stack.enter_context(_open_root(root))
    for part in _parts(rel)[:-1]:
        fd = stack.enter_context(_open(fd, part, DIR_FLAGS))
    return fd


def _restore(root: Path, member: str, saved: dict[str, str | None]) -> bool:
    rel = Path(member)
    with ExitStack() as stack:
        parent = _parent(root, rel, stack)
        try:
            before = os.stat(rel.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            before = None
        observed: dict[str, os.stat_result] = {}
        current = (
            _snapshot(root, rel, tree=True, observed=observed)
            if before is not None
            else None
        )
        if current == saved:
            return False
        if current is not None and (current[member] is None) != (saved[member] is None):
            raise OpError("lock_conflict", "pin changed entry type; preserved")
        stage = f".aegis-restore-{secrets.token_hex(12)}"
        os.mkdir(stage, mode=0o700, dir_fd=parent)
        stage_fd = stack.enter_context(_open(parent, stage, DIR_FLAGS))
        staging = Path(f"/proc/self/fd/{stage_fd}")
        keep = False
        try:
            for name, data in saved.items():
                target = staging / "entry" / Path(name).relative_to(rel)
                if data is None:
                    target.mkdir()
                else:
                    target.write_bytes(base64.b64decode(data))
            for name in reversed(list(saved)):
                info = observed.get(name)
                if info is not None and not stat.S_ISLNK(info.st_mode):
                    target = staging / "entry" / Path(name).relative_to(rel)
                    target.chmod(stat.S_IMODE(info.st_mode) & 0o777)
            with ExitStack() as check:
                live_parent = _parent(root, rel, check)
                if not os.path.samestat(os.fstat(parent), os.fstat(live_parent)):
                    raise OpError("lock_conflict", "pin parent moved; preserved")
            latest: dict[str, os.stat_result] = {}
            if before is not None and (
                _snapshot(root, rel, tree=True, observed=latest) != current
                or {k: _signature(v) for k, v in latest.items()}
                != {k: _signature(v) for k, v in observed.items()}
            ):
                raise OpError(
                    "lock_conflict", "pin changed during reconciliation; preserved"
                )
            # NOREPLACE creates a missing pin. EXCHANGE keeps the displaced entry
            # available in case a writer won the race after the last check.
            _rename(stage_fd, parent, rel.name, 1 if before is None else 2)
            if before is not None:
                keep = True
                displaced: dict[str, os.stat_result] = {}
                try:
                    recovered = _snapshot(
                        root,
                        Path("entry"),
                        tree=True,
                        root_fd=stage_fd,
                        observed=displaced,
                    )

                    def original(name: str) -> str:
                        return str(rel / Path(name).relative_to("entry"))

                    remapped = {original(k): v for k, v in recovered.items()}
                    keep = remapped != current or any(
                        not os.path.samestat(v, observed[original(k)])
                        for k, v in displaced.items()
                    )
                except (OSError, OpError):
                    pass
                if keep:
                    raise OpError(
                        "lock_conflict",
                        f"concurrent content retained at {root / rel.parent / stage / 'entry'}",
                    )
            return True
        finally:
            if not keep and os.path.samestat(
                os.fstat(stage_fd), os.stat(stage, dir_fd=parent, follow_symlinks=False)
            ):
                shutil.rmtree(stage, dir_fd=parent)


def reconcile(admitted: Admission) -> list[str]:
    """Restore members known clean at admission; report events, not writers."""
    events = []
    for common, roots in admitted.roots.items():
        store = Pins(common)
        with store.transaction() as pins:
            if common in _workflow_claims and not admitted.controlled:
                continue
            dirty = False
            for root, (identity, generations) in roots.items():
                try:
                    if _identity(root) != identity:
                        continue
                except OSError:
                    continue
                states = store.worktrees.get(identity, {})
                for key, rule in pins.items():
                    generation = store.generations.get(key)
                    if (
                        generation is None
                        or generation not in generations
                        or generation not in states
                    ):
                        continue
                    blocked = states[generation]
                    for name, saved in rule.items():
                        if name in blocked:
                            continue
                        try:
                            if _restore(root, name, saved):
                                events.append(f"{root / name}: restored")
                        except (OSError, OpError) as error:
                            blocked.append(name)
                            dirty = True
                            events.append(f"{root / name}: {error}")
            if dirty:
                store.save(pins)
    return events


def active_writes(admitted: Admission, writes: list[str]) -> list[str]:
    """Retain evidence only for a still-pinned, clean admission generation."""
    found: set[str] = set()
    for common, roots in admitted.roots.items():
        store = Pins(common)
        with store.transaction() as pins:
            for root, (identity, generations) in roots.items():
                try:
                    if _identity(root) != identity:
                        continue
                except OSError:
                    continue
                states = store.worktrees.get(identity, {})
                for key, rule in pins.items():
                    generation = store.generations.get(key)
                    if (
                        generation is None
                        or generation not in generations
                        or generation not in states
                    ):
                        continue
                    for target in writes:
                        path = Path(target)
                        if not path.is_relative_to(root):
                            continue
                        for candidate in (path, *path.parents):
                            if not candidate.is_relative_to(root):
                                break
                            name = candidate.relative_to(root).as_posix()
                            if name in states[generation] or name not in rule:
                                continue
                            if candidate == path or rule[name] is None:
                                found.add(target)
                                break
    return sorted(found)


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
            if generation := store.generations.pop(key, None):
                for states in store.worktrees.values():
                    states.pop(generation, None)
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
        generation = secrets.token_hex(16)
        divergent = []
        for worktree in _worktrees(root):
            blocked = [
                name
                for name, saved in rule.items()
                if not _matches_disk(worktree, name, saved)
            ]
            if blocked:
                divergent.append(str(worktree))
            try:
                identity = _identity(worktree)
            except OSError:
                continue
            store.worktrees.setdefault(identity, {})[generation] = blocked
        pins[key] = rule
        store.generations[key] = generation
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
