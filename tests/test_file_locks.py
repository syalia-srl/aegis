"""A repository pin is shared without overwriting checkout differences."""

import base64
import os
import subprocess

import pytest

from aegis import file_locks as pins
from aegis.ops import OpError


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_pins_preserve_divergence_and_freeze_selectors(tmp_path):
    root = tmp_path / "main"
    root.mkdir()
    git(root, "init")
    (root / "test_a.py").write_bytes(b"commit")
    (root / "fixed").mkdir()
    (root / "fixed" / "member").write_bytes(b"member")
    git(root, "add", "test_a.py", "fixed")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.test",
        "commit",
        "-m",
        "fixture",
    )
    peer = tmp_path / "peer"
    git(root, "worktree", "add", "--detach", str(peer))
    (peer / "test_a.py").write_bytes(b"existing edit")
    (root / "test_a.py").write_bytes(b"uncommitted pin")
    assert pins.change(root, "test_*.py", "lock")["conflicts"] == [str(peer)]
    with pins.Pins(root / ".git").transaction() as store:
        assert (
            base64.b64decode(store["test_*.py"]["test_a.py"]["test_a.py"])
            == b"uncommitted pin"
        )
    assert (peer / "test_a.py").read_bytes() == b"existing edit"
    (root / "fixed" / "empty").mkdir()
    pins.change(root, "fixed", "lock")
    new = tmp_path / "future"
    git(root, "worktree", "add", "--detach", str(new))
    assert set(pins.conflicts(new)) == {"test_*.py", "fixed"}
    assert (new / "test_a.py").read_bytes() == b"commit"
    pins.guard_write(new / "test_b.py")
    with pytest.raises(OpError, match="protected"):
        pins.guard_write(new / "test_a.py")
    with pytest.raises(OpError, match="protected"):
        pins.guard_write(new / "fixed" / "new")
    (new / "fixed" / "extra").write_bytes(b"keep")
    pins.change(new, "fixed", "unlock")
    assert (new / "fixed" / "extra").read_bytes() == b"keep"
    assert pins.conflicts(new) == ["test_*.py"]


def test_snapshot_rejects_links_and_keeps_target(tmp_path):
    git(tmp_path, "init")
    target = tmp_path / "target"
    target.write_bytes(b"keep")
    (tmp_path / "link").symlink_to(target)
    os.link(target, tmp_path / "hardlink")
    with pytest.raises(OSError):
        pins.change(tmp_path, "link", "lock")
    with pytest.raises(OpError, match="linked"):
        pins.change(tmp_path, "hardlink", "lock")
    assert target.read_bytes() == b"keep"
