"""Canonical Canvas v5 source and per-session work copies."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from difflib import SequenceMatcher
from html.parser import HTMLParser
from itertools import chain
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from ruamel.yaml import YAML, YAMLError

from . import canvas
from .ops import OpError

FileName = Literal["artifact.md", "artifact.css", "artifact.js"]
NAMES = ("artifact.md", "artifact.css", "artifact.js")
MAX_FILE_BYTES = 256 * 1024


class Patch(BaseModel):
    model_config = {"extra": "forbid"}

    file: FileName
    start_byte: int = Field(ge=0, strict=True)
    end_byte: int = Field(ge=0, strict=True)
    text: str
    # Keep existing request identities unchanged for ordinary anchored edits.
    inferred: bool = Field(False, strict=True, exclude_if=lambda value: not value)


# Large editor batches encode each file in source order. Each nonempty
# deletion or replacement consumes at least one original byte. At most one
# point insertion fits between them or at either outer edge.
Offset = Annotated[int, Field(ge=0, strict=True)]
Width = Annotated[int, Field(gt=0, strict=True)]
CompactRange = (
    tuple[Offset, Offset, str]
    | tuple[Offset, Offset, str, Literal["inferred"]]
    | tuple[Offset, Width, Literal[""], Width]
)
CompactFile = Annotated[
    list[CompactRange], Field(min_length=1, max_length=2 * MAX_FILE_BYTES + 1)
]
Patches = (
    Annotated[list[Patch], Field(min_length=1, max_length=1024)]
    | Annotated[dict[FileName, CompactFile], Field(min_length=1)]
)


def path_for(root: Path, owner: str, artifact_id: str) -> Path:
    return root / "canvas-v5" / owner / f"{artifact_id}.json"


def work_path(root: Path, actor: str, owner: str, artifact_id: str, generation: str):
    return root / "canvas-v5-copies" / actor / owner / artifact_id / generation


def encoded(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeError as e:
        raise OpError("invalid_encoding", "Source must be valid UTF-8") from e


def digests(source: dict[str, str]) -> dict[str, str]:
    return {
        name: hashlib.sha256(encoded(text)).hexdigest() for name, text in source.items()
    }


def validate(source: dict[str, str]) -> None:
    if set(source) != set(NAMES):
        raise OpError(
            "invalid_files", "A document requires exactly the three source files"
        )
    if any(len(encoded(text)) > MAX_FILE_BYTES for text in source.values()):
        raise OpError("too_large", "A source file may contain up to 256 KiB")


@contextmanager
def work_directory(root: Path, path: Path, *, create=False):
    """Walk below the server's state root without following draft symlinks."""
    directory = os.open(root, os.O_DIRECTORY)
    try:
        for part in path.relative_to(root).parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass
                os.fsync(directory)
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


def capture(root: Path, path: Path) -> dict[str, str]:
    source = {}
    stats = {}
    try:
        with work_directory(root, path) as directory:
            if set(os.listdir(directory)) != set(NAMES):
                raise OpError(
                    "invalid_files",
                    "The copy must contain exactly the three source files",
                )
            for name in NAMES:
                fd = os.open(name, os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as f:
                    before = os.fstat(f.fileno())
                    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                        raise OpError(
                            "invalid_files",
                            f"{name} must be a regular file without hard links",
                        )
                    data = f.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    raise OpError("too_large", f"{name} may contain up to 256 KiB")
                stats[name] = before
                source[name] = data.decode("utf-8")
            for name, before in stats.items():
                after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if _content_stat(before) != _content_stat(after):
                    raise OpError(
                        "copy_changed", "The work copy changed during capture"
                    )
    except UnicodeError as e:
        raise OpError("invalid_encoding", "Source must be valid UTF-8") from e
    except OSError as e:
        raise OpError(
            "invalid_files", f"Cannot read the working copy: {e.strerror}"
        ) from e
    return source


def _content_stat(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path: Path, doc: dict) -> None:
    canvas.save(path, doc)
    sync_directory(path.parent)
    sync_directory(path.parent.parent)
    sync_directory(path.parents[2])


def copy_path(root: Path, doc: dict, actor: str) -> Path:
    copy = doc["copies"][actor]
    return work_path(root, actor, doc["owner"], doc["id"], copy["generation"])


def write_copy(
    root: Path, doc: dict, actor: str, base: int, source: dict[str, str]
) -> dict:
    old = copy_path(root, doc, actor) if actor in doc["copies"] else None
    doc["copies"][actor] = {
        "base": base,
        "generation": uuid4().hex,
        "digests": digests(source),
        "recovery_path": str(old) if old else None,
    }
    path = copy_path(root, doc, actor)
    with work_directory(root, path, create=True) as directory:
        for name in NAMES:
            fd = os.open(
                name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
            )
            with os.fdopen(fd, "wb") as f:
                f.write(encoded(source[name]))
                f.flush()
                os.fsync(f.fileno())
        os.fsync(directory)
    # Paths already handed to writers remain valid even if they write during
    # or after publication. The newly issued copy has its own directory.
    return copy_info(root, doc, actor)


def copy_info(root: Path, doc: dict, actor: str) -> dict:
    path = copy_path(root, doc, actor)
    copy = doc["copies"][actor]
    return {
        "owner": actor,
        "base": copy["base"],
        "paths": {name: str(path / name) for name in NAMES},
        "digests": copy["digests"],
        "recovery_path": copy["recovery_path"],
    }


def revision(doc: dict, number: int | None = None) -> dict:
    number = len(doc["revisions"]) if number is None else number
    if number < 1 or number > len(doc["revisions"]):
        raise OpError("bad_revision", "This source revision does not exist")
    return doc["revisions"][number - 1]


def markdown_header(markdown: str) -> tuple[str, dict[object, object]]:
    """Return the exact header consumed by presentation and its YAML fields."""
    header = re.match(
        r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", markdown, re.M | re.S
    )
    if header is None:
        return "", {}
    try:
        # The base loader reads scalars as strings and avoids arbitrary tags.
        fields = YAML(typ="base", pure=True).load(header[1])
    except (YAMLError, AssertionError, ValueError, RecursionError, TypeError):
        # The base loader can reject version directives, Unicode escapes,
        # deep nesting and unhashable mapping keys outside its YAML errors.
        return "", {}
    return header[0], fields if isinstance(fields, dict) else {}


# Prove only plain text and simple, unchanged inline emphasis. Requiring
# a space before an opener and a clear boundary after a closer avoids
# interpreting punctuation or adjacent delimiter runs as editable prose.
_PROSE_TEXT = r"[^\W\d_](?:[^\W_]|[ .,!?;:'’“”()–—-])*"
_EMPHASIS = re.compile(
    r" (?P<mark>\*{1,2})[^\W\d_](?:(?:[^\W_]| )*[^\W_])?(?P=mark)(?=$|[ .,!?;:])"
)
_PROSE_LINE = re.compile(r"(#{1,6} )?" + _PROSE_TEXT)
_LINE_BREAK = re.compile(r"( *\r?\n)")
_BLOCK_BREAK = re.compile(r"(\r?\n[ \t]*\r?\n)")
_LEADING_BLANK_LINES = re.compile(r"\A(?:[ \t]*\r?\n)+")


class _ClosedMarkup(HTMLParser):
    """Recognize standalone, balanced HTML blocks before a prose correction."""

    containers = frozenset(
        "div section article figure figcaption form label button p output span".split()
    )
    void = frozenset("input img br hr".split())

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.valid = True

    def handle_starttag(self, tag, attrs):
        if tag in self.containers:
            self.stack.append(tag)
        elif tag not in self.void:
            self.valid = False

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.valid = False

    def handle_startendtag(self, tag, attrs):
        self.valid &= tag in self.void

    def handle_data(self, data):
        if "<" in data or (not self.stack and data.strip()):
            self.valid = False


def _prose_shape(block: str) -> list[object] | None:
    """Keep exact line breaks, heading prefixes and verified emphasis spans."""
    shape: list[object] = []
    for index, line in enumerate(_LINE_BREAK.split(block)):
        if index % 2 or not line:
            shape.append(line)
            continue
        # Match the entire line after recognizing only bounded emphasis spans.
        # The replacement is a word, so the remaining text must still satisfy
        # the same conservative grammar as an ordinary paragraph or heading.
        plain = _PROSE_LINE.fullmatch(_EMPHASIS.sub(" word", line))
        if plain is None:
            return None
        shape.append((plain[1], tuple(match[0] for match in _EMPHASIS.finditer(line))))
    return shape


def prose_correction(before: str, after: str) -> bool:
    """Prove a text-only Markdown edit from persisted source, or defer."""
    old_header, _ = markdown_header(before)
    new_header, _ = markdown_header(after)
    if old_header != new_header:
        return False
    if old_header:
        before, after = before[len(old_header) :], after[len(new_header) :]
        # A blank line after the closing fence is a body prefix, not prose.
        old_blank, new_blank = (
            _LEADING_BLANK_LINES.match(body) for body in (before, after)
        )
        if old_blank and new_blank and old_blank[0] == new_blank[0]:
            before, after = before[old_blank.end() :], after[new_blank.end() :]
    old, new = (_BLOCK_BREAK.split(source) for source in (before, after))
    if len(old) != len(new):
        return False
    pairs = list(zip(old, new))
    last_change = max((i for i, (a, b) in enumerate(pairs) if a != b), default=-1)
    for index, (a, b) in enumerate(pairs[: last_change + 1]):
        if index % 2:
            if a != b:
                return False
            continue
        left, right = (_prose_shape(block) for block in (a, b))
        if left is not None and left == right:
            continue
        if a != b:
            return False
        if a.strip():
            if not a.startswith("<") or "<!" in a or "<?" in a:
                return False
            markup = _ClosedMarkup()
            markup.feed(a)
            markup.close()
            if not markup.valid or markup.stack:
                return False
    return True


def behavior_changed(before: dict[str, str], after: dict[str, str]) -> bool:
    """Whether a publication needs Automatic permission renewed under D3.

    Call with the persisted before/after source files. CSS can affect controls
    or load resources, so its effect on permission is conservatively uncertain.
    """
    return (
        before["artifact.js"] != after["artifact.js"]
        or before["artifact.css"] != after["artifact.css"]
        or not prose_correction(before["artifact.md"], after["artifact.md"])
    )


def messaging(doc: dict) -> dict:
    return doc.setdefault(
        "messaging",
        {
            "recipient": doc["owner"],
            "permission": "manual",
            "version": 0,
            "behavior": len(doc["revisions"]) or 1,
        },
    )


def manifest(doc: dict, item: dict) -> dict:
    """Describe a source snapshot and its position in published history."""
    return {
        "format": "canvas_v5",
        "owner": doc["owner"],
        "id": doc["id"],
        "revision": item["id"],
        "published_revision": len(doc["revisions"]),
        "files": item["files"],
        "digests": item["digests"],
        "initial_mode": "interact",
    }


def history(doc: dict) -> list[dict]:
    return [
        {k: v for k, v in item.items() if k not in {"files", "source_changes"}}
        for item in doc["revisions"]
    ]


def append(
    doc: dict,
    source: dict[str, str],
    actor: dict,
    request_id,
    restored_from=None,
    *,
    source_changes: dict[str, list[Hunk]] | None = None,
) -> dict:
    validate(source)
    parent = len(doc["revisions"])
    item = {
        "id": parent + 1,
        "parent": parent or None,
        "files": source,
        "digests": digests(source),
        "author": actor,
        "committed_at": time.time(),
        "request_id": str(request_id) if request_id else None,
        "restored_from": restored_from,
    }
    if source_changes is not None:
        item["source_changes"] = source_changes
    policy = messaging(doc)
    if parent and behavior_changed(doc["revisions"][-1]["files"], source):
        policy["behavior"] = item["id"]
        policy["version"] += 1
        if policy["permission"] == "automatic":
            policy["permission"] = "manual"
    doc["revisions"].append(item)
    return item


def replay(doc: dict, key: str, identity: dict) -> dict | None:
    prior = doc["requests"].get(key)
    if prior is None:
        return None
    if prior["identity"] != identity:
        raise OpError(
            "request_reused", "This request ID already names a different operation"
        )
    result = prior["result"]
    if "changes" in result:
        # Older receipts can contain separate insertions at a collapsed gap.
        return {
            **result,
            "changes": {
                name: _coalesce_insertions(hunks)
                for name, hunks in result["changes"].items()
            },
        }
    return result


def remember(doc: dict, key: str, identity: dict, result: dict) -> None:
    doc["requests"][key] = {
        "identity": identity,
        "result": result,
    }


def request_identity(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# The optional fourth field travels with a snapshot insertion in the ledger
# and on the wire. An explicit patch has two known edges, even at a point.
Span = tuple[int, int, str]
Hunk = Span | tuple[int, int, str, Literal["inferred"]]


def _byte_ranges(
    patches: Patches, name: FileName, size: int
) -> Iterator[tuple[int, int, str, bool]]:
    if isinstance(patches, list):
        for patch in sorted(
            (p for p in patches if p.file == name),
            key=lambda p: (p.start_byte, p.end_byte),
        ):
            yield patch.start_byte, patch.end_byte, patch.text, patch.inferred
        return

    end = 0
    for entry in patches.get(name, []):
        gap, width, text = entry[:3]
        marker = entry[-1] if len(entry) == 4 else None
        count = marker if isinstance(marker, int) else 1
        end += gap
        if end + width * count > size:
            raise OpError("invalid_range", f"Invalid byte range in {name}")
        for _ in range(count):
            yield end, end + width, text, marker == "inferred"
            end += width


def patch_source(
    source: dict[str, str], patches: Patches
) -> tuple[dict[str, str], dict[str, list[Hunk]]]:
    result = {}
    changes: dict[str, list[Hunk]] = {}
    for name in NAMES:
        original = encoded(source[name])
        end = offset = 0
        hunks = changes[name] = []
        spans = set()
        for start, stop, text, inferred in _byte_ranges(patches, name, len(original)):
            if not end <= start <= stop <= len(original) or (start, stop) in spans:
                raise OpError(
                    "invalid_range", f"Invalid or overlapping byte range in {name}"
                )
            spans.add((start, stop))
            try:
                offset += len(original[end:start].decode("utf-8"))
                prior = original[start:stop].decode("utf-8")
            except UnicodeError as e:
                raise OpError(
                    "invalid_range", f"A range splits a UTF-8 character in {name}"
                ) from e
            stop_offset = offset + len(prior)
            if text != prior:
                if inferred:
                    hunks.append((offset, stop_offset, text, "inferred"))
                else:
                    hunks.append((offset, stop_offset, text))
            end, offset = stop, stop_offset
        result[name] = apply(source[name], hunks, 0, len(source[name]))
    validate(result)
    return result, changes


def _sparse_diff(left: str, right: str) -> list[Span] | None:
    """Find a short Myers edit script, or give up on a dense rewrite.

    Callers trim equal edges first. Each frontier stores the furthest old
    offset on a diagonal (old offset minus new offset) and its predecessor.
    Bound both the trace size and the work extending equal runs.
    """
    trace: list[dict[int, tuple[int, int]]] = [{0: (0, 0)}]
    comparisons = 4_000_000
    for distance in range(1, 257):
        previous = trace[-1]
        frontier = {}
        for diagonal in range(-distance, distance + 1, 2):
            insert, delete = diagonal + 1, diagonal - 1
            old = previous.get(insert, (-1, 0))[0]
            removed = previous.get(delete, (-1, 0))[0]
            can_insert = old >= 0 and old - insert < len(right)
            can_delete = 0 <= removed < len(left)
            if can_insert and (not can_delete or old > removed):
                x, parent = old, insert
            elif can_delete:
                x, parent = removed + 1, delete
            else:
                continue
            y = x - diagonal
            while x < len(left) and y < len(right) and left[x] == right[y]:
                comparisons -= 1
                if comparisons == 0:
                    return None
                x += 1
                y += 1
            frontier[diagonal] = (x, parent)
            if x == len(left) and y == len(right):
                return _trace_hunks(right, trace, diagonal, parent)
        if not frontier:
            break
        trace.append(frontier)
    return None


def _trace_hunks(
    right: str, trace: list[dict[int, tuple[int, int]]], diagonal: int, parent: int
) -> list[Span]:
    # Walk back one edit at a time, joining consecutive edits into a hunk.
    ranges: list[tuple[int, int, int, int]] = []
    for frontier in reversed(trace):
        x, previous_parent = frontier[parent]
        y = x - parent
        end_x = x + (parent < diagonal)
        end_y = y + (parent > diagonal)
        if ranges and ranges[-1][:2] == (end_x, end_y):
            _, _, end_x, end_y = ranges.pop()
        ranges.append((x, y, end_x, end_y))
        diagonal, parent = parent, previous_parent
    return [(x, end_x, right[y:end_y]) for x, y, end_x, end_y in reversed(ranges)]


def _ordered_shared_matches(
    left: Sequence[str], right: Sequence[str]
) -> list[tuple[int, int]] | None:
    """Prove stable matches from the shared tokens in linear space and time."""
    shared = set(left).intersection(right)
    left_indices = [i for i, token in enumerate(left) if token in shared]
    right_indices = [j for j, token in enumerate(right) if token in shared]

    # Equal projections attain the upper bound on subsequence length:
    # every shared occurrence can be matched, so every shortest alignment
    # must pair those occurrences in order, even when tokens repeat.
    if len(left_indices) != len(right_indices) or any(
        left[i] != right[j] for i, j in zip(left_indices, right_indices)
    ):
        return None
    return list(zip(left_indices, right_indices))


def _stable_matches(
    left: Sequence[str], right: Sequence[str], budget: int
) -> Iterator[tuple[int, int]]:
    """Yield the pairs shared by all shortest insertion/deletion alignments."""
    n, m = len(left), len(right)
    width = 2 * budget + 1
    cells = (n + 1) * width
    if abs(n - m) > budget:
        return
    beyond_band = budget > 128 or cells > 2_000_000
    ordered = _ordered_shared_matches(left, right)
    if ordered is not None:
        if beyond_band or n + m - 2 * len(ordered) <= budget:
            yield from ordered
        return
    if beyond_band:
        return

    # As in the editor, keep a diagonal band in each direction. A path
    # within the budget cannot leave that band.
    outside = budget + 1
    forward = bytearray([outside]) * cells
    backward = forward[:]

    def distance(grid, i, j):
        if 0 <= i <= n and 0 <= j <= m and abs(j - i) <= budget:
            return grid[i * width + j - i + budget]
        return outside

    for grid, step in ((forward, 1), (backward, -1)):
        origin = (0, 0) if step == 1 else (n, m)
        for i in range(origin[0], n + 1 if step == 1 else -1, step):
            first, last = max(0, i - budget), min(m, i + budget)
            columns = (
                range(first, last + 1) if step == 1 else range(last, first - 1, -1)
            )
            for j in columns:
                index = i * width + j - i + budget
                if (i, j) == origin:
                    grid[index] = 0
                    continue
                a, b = i - step, j - step
                best = min(outside, distance(grid, a, j) + 1, distance(grid, i, b) + 1)
                if 0 <= a <= n and 0 <= b <= m and left[min(i, a)] == right[min(j, b)]:
                    best = min(best, distance(grid, a, b))
                grid[index] = best

    cost = distance(forward, n, m)
    if cost > budget:
        return
    matches: list[tuple[int, int] | None] = [None] * ((n + m - cost) // 2)
    ambiguous = set()
    for i in range(n):
        for j in range(max(0, i - budget), min(m, i + budget + 1)):
            prefix = distance(forward, i, j)
            if (
                left[i] == right[j]
                and prefix + distance(backward, i + 1, j + 1) == cost
            ):
                rank = (i + j - prefix) // 2
                if matches[rank] is not None:
                    ambiguous.add(rank)
                matches[rank] = (i, j)
    for rank, match in enumerate(matches):
        if match is not None and rank not in ambiguous:
            yield match


def _character_budget(left: str, right: str) -> int:
    # Equal edges reduce the cost of finding an upper bound. Alignment still
    # has to consider those edges, since repeated text can slide across them.
    prefix = len(os.path.commonprefix((left, right)))
    suffix = len(os.path.commonprefix((left[prefix:][::-1], right[prefix:][::-1])))
    left = left[prefix : len(left) - suffix]
    right = right[prefix : len(right) - suffix]
    sparse = _sparse_diff(left, right) if left and right else None
    if sparse is None:
        return len(left) + len(right)
    return sum(end - start + len(text) for start, end, text in sparse)


def diff(base: str, value: str) -> list[Span]:
    """Infer snapshot changes, leaving ambiguous alignment gaps intact."""
    if base == value:
        return []
    old, new = base.splitlines(keepends=True), value.splitlines(keepends=True)
    offsets = [0]
    for line in old:
        offsets.append(offsets[-1] + len(line))
    budget = sum(
        j - i + y - x
        for tag, i, j, x, y in SequenceMatcher(None, old, new).get_opcodes()
        if tag != "equal"
    )
    hunks = []
    i = j = 0
    for a, b in chain(_stable_matches(old, new, budget), [(len(old), len(new))]):
        start, end = offsets[i], offsets[a]
        left, right = base[start:end], "".join(new[j:b])
        if left != right:
            # Shared lines inside the gap have ambiguous positions. Character
            # matching there could assign those lines to a guessed occurrence.
            if not left or not right or not set(old[i:a]).isdisjoint(new[j:b]):
                hunks.append((start, end, right))
            else:
                x = y = 0
                chars = _stable_matches(left, right, _character_budget(left, right))
                for u, v in chain(chars, [(len(left), len(right))]):
                    if left[x:u] != right[y:v]:
                        hunks.append((start + x, start + u, right[y:v]))
                    x, y = u + 1, v + 1
        i, j = a + 1, b + 1
    return hunks


def _snapshot_changes(base: str, value: str) -> list[Hunk]:
    changes: list[Hunk] = []
    for start, end, text in diff(base, value):
        # A repeated phrase can make an insertion appear as a replacement
        # of the whole repeat. Both outer points remain possible locations.
        prior = base[start:end]
        if len(text) > len(prior) and (text.startswith(prior) or text.endswith(prior)):
            changes.append((start, end, text, "inferred"))
        else:
            changes.append((start, end, text))
    return changes


def overlaps(a: Hunk, b: Hunk, *, concurrent: bool) -> bool:
    i, j = a[:2]
    x, y = b[:2]
    # A snapshot suffix or prefix can be part of a competing replacement.
    # Sequential edits in _compose already have a known publication order.
    if concurrent and (i == j or x == y) and (len(a) == 4 or len(b) == 4):
        return i <= y and x <= j
    if i == j == x == y:
        return True
    return i < y and x < j


def apply(base: str, hunks: list[Hunk], start: int, end: int) -> str:
    pieces = []
    for i, j, text, *_ in sorted(hunks, key=lambda h: (h[0], h[1])):
        pieces.extend((base[start:i], text))
        start = j
    pieces.append(base[start:end])
    return "".join(pieces)


def _groups(left: list[Hunk], right: list[Hunk], *, concurrent: bool):
    """Group competing ranges in a shared coordinate space."""
    group: list[tuple[Hunk, int]] = []
    for hunk, side in sorted(
        [(h, 0) for h in left] + [(h, 1) for h in right],
        key=lambda item: (item[0][0], item[0][1], -len(item[0])),
    ):
        if group and not any(
            s != side and overlaps(hunk, h, concurrent=concurrent) for h, s in group
        ):
            yield group
            group = []
        group.append((hunk, side))
    if group:
        yield group


def _shift(hunks: list[Hunk]) -> int:
    return sum(len(text) - (end - start) for start, end, text, *_ in hunks)


def _move(hunk: Hunk, offset: int) -> Hunk:
    start, end, text = hunk[:3]
    if len(hunk) == 4:
        return start + offset, end + offset, text, "inferred"
    return start + offset, end + offset, text


def _compose(
    original: str, parent: str, previous: list[Hunk], changes: list[Hunk]
) -> list[Hunk]:
    """Express a revision's changes back in the original coordinates."""
    inverse = []
    offset = 0
    for hunk in previous:
        start, end, text = hunk[:3]
        at = start + offset
        inverse.append((at, at + len(text), original[start:end], *hunk[3:]))
        offset += len(text) - (end - start)
    # Inverse ranges locate previously modified text in the parent. A change
    # inside that text replaces part of the same original range.
    result = []
    offset = 0
    for group in _groups(inverse, changes, concurrent=False):
        start = min(h[0] for h, _ in group)
        end = max(h[1] for h, _ in group)
        next_offset = offset + _shift([h for h, side in group if side == 0])
        text = apply(parent, [h for h, side in group if side == 1], start, end)
        span = (start + offset, end + next_offset, text)
        if any(len(h) == 4 for h, _ in group):
            result.append((*span, "inferred"))
        else:
            result.append(span)
        offset = next_offset
    return _coalesce_insertions(result)


def _coalesce_insertions(hunks: list[Hunk]) -> list[Hunk]:
    """Keep document order when several inserts map to the same point."""
    result: list[Hunk] = []
    for hunk in hunks:
        start, end, text = hunk[:3]
        inferred = len(hunk) == 4
        if result and start == end == result[-1][0] == result[-1][1]:
            prior = result.pop()
            text = prior[2] + text
            inferred = inferred or len(prior) == 4
        if inferred:
            result.append((start, end, text, "inferred"))
        else:
            result.append((start, end, text))
    return result


def published_changes(doc: dict, base: int, name: str) -> list[Hunk]:
    parent = original = revision(doc, base)["files"][name]
    changes: list[Hunk] = []
    for item in doc["revisions"][base:]:
        value = item["files"][name]
        stored = item.get("source_changes")
        step = (
            _snapshot_changes(parent, value)
            if stored is None
            else _coalesce_insertions(stored[name])
        )
        if step:
            changes = _compose(original, parent, changes, step) if changes else step
        parent = value
    return changes


def _new_crlfs(
    source: str, changes: list[Hunk], merged: str
) -> dict[int, tuple[int, bool]]:
    """Locate CR/LF joins in result coordinates and the hunk edge at each."""
    joins = {}
    offset = 0
    for index, hunk in enumerate(changes):
        start, end, text = hunk[:3]
        before = start + offset
        offset += len(text) - (end - start)
        for edge, at, prepend in ((start, before, True), (end, end + offset, False)):
            if (
                at
                and merged.startswith("\r\n", at - 1)
                and not (edge and source.startswith("\r\n", edge - 1))
            ):
                joins[at] = index, prepend
    return joins


def _separate_breaks(
    changes: list[Hunk], joins: dict[int, tuple[int, bool]], positions: set[int]
) -> None:
    for at in positions:
        index, prepend = joins[at]
        hunk = changes[index]
        start, end, text = hunk[:3]
        text = "\r" + text if prepend else text + "\r"
        changes[index] = (
            (start, end, text, "inferred") if len(hunk) == 4 else (start, end, text)
        )


def merge(
    doc: dict,
    base: int,
    proposed: dict,
    proposal_hunks: dict | None = None,
    *,
    intervening: dict[str, list[Hunk]] | None = None,
) -> tuple[dict, list[dict], dict[str, list[Hunk]] | None]:
    """Record accepted edits relative to the head and, if requested, the proposal."""
    original_files = revision(doc, base)["files"]
    current = revision(doc)
    if current["id"] == base:
        return proposed, [], proposal_hunks

    merged, conflicts, effective = {}, [], {}
    for name in NAMES:
        original, published, proposal = (
            original_files[name],
            current["files"][name],
            proposed[name],
        )
        effective[name] = []
        if intervening is not None:
            intervening[name] = []
        if original == proposal and (
            proposal_hunks is None or not proposal_hunks[name]
        ):
            merged[name] = published
            if intervening is not None:
                intervening[name] = published_changes(doc, base, name)
            continue
        left = published_changes(doc, base, name)
        right = (
            _snapshot_changes(original, proposal)
            if proposal_hunks is None
            else proposal_hunks[name]
        )
        offset = proposal_offset = 0
        incoming: list[Hunk] = []
        for group in _groups(left, right, concurrent=True):
            published_hunks = [h for h, side in group if side == 0]
            accepted = _reconcile(conflicts, name, original, group)
            # A shared replacement already appears in the frozen proposal.
            # Only published-only ranges need to be applied on that side.
            local = [h for h, side in group if side == 1]
            if local:
                proposal_offset += _shift(local)
            else:
                incoming.extend(_move(h, proposal_offset) for h in published_hunks)
            if published_hunks:
                offset += _shift(published_hunks)
            else:
                effective[name].extend(_move(h, offset) for h in accepted)
        # A deletion on either side can collapse opposite-edge insertions.
        changes = effective[name] = _coalesce_insertions(effective[name])
        incoming = _coalesce_insertions(incoming)
        value = apply(published, changes, 0, len(published))
        if changes and incoming and "\r\n" in value and not conflicts:
            # Only joins new on BOTH sides were formed by the merge itself.
            # Keep each writer's intentional CRLFs and original edit anchors.
            head_edges = _new_crlfs(published, changes, value)
            proposal_edges = _new_crlfs(proposal, incoming, value)
            positions = head_edges.keys() & proposal_edges.keys()
            if positions:
                _separate_breaks(changes, head_edges, positions)
                _separate_breaks(incoming, proposal_edges, positions)
                value = apply(published, changes, 0, len(published))
        if intervening is not None:
            intervening[name] = incoming
        merged[name] = value
    return merged, conflicts, effective


def _reconcile(
    out: list[dict], name: str, original: str, group: list[tuple[Hunk, int]]
) -> list[Hunk]:
    left = [hunk for hunk, side in group if side == 0]
    right = [hunk for hunk, side in group if side == 1]
    if not left or not right:
        return left or right
    start = min(h[0] for h in left + right)
    end = max(h[1] for h in left + right)
    published = apply(original, left, start, end)
    proposed = apply(original, right, start, end)
    if proposed != published:
        offset = len(encoded(original[:start]))
        out.append(
            {
                "file": name,
                "base_range": [offset, offset + len(encoded(original[start:end]))],
                "original": original[start:end],
                "published": published,
                "proposed": proposed,
            }
        )
    return left
