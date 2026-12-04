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


def test_reconcile_directory_membership_and_symlink_without_following_it(tmp_path):
    git(tmp_path, "init")
    directory = tmp_path / "fixed"
    directory.mkdir()
    (directory / "empty").mkdir()
    (directory / "old").write_bytes(b"baseline")
    target = tmp_path / "outside"
    target.write_bytes(b"keep")
    pins.change(tmp_path, "fixed", "lock")
    admitted = pins.admit(tmp_path)
    (directory / "old").unlink()
    (directory / "old").symlink_to(target)
    (directory / "empty").rmdir()
    (directory / "unexpected").write_bytes(b"added")
    assert pins.reconcile(admitted) == [f"{directory}: restored"]
    assert sorted(p.name for p in directory.iterdir()) == ["empty", "old"]
    assert (directory / "empty").is_dir()
    assert not (directory / "old").is_symlink()
    assert (directory / "old").read_bytes() == b"baseline"
    assert target.read_bytes() == b"keep"
    assert not list(tmp_path.glob(".aegis-restore-*"))


def test_reconcile_preserves_admission_divergence_and_ignores_stale_generation(
    tmp_path,
):
    git(tmp_path, "init")
    pin = tmp_path / "pinned"
    pin.write_bytes(b"original")
    pins.change(tmp_path, "pinned", "lock")
    stale = pins.admit(tmp_path)
    pin.write_bytes(b"edit before admission")
    assert pins.admit(tmp_path).conflicts == [str(pin)]
    assert pins.reconcile(stale) == []
    assert pin.read_bytes() == b"edit before admission"
    pins.change(tmp_path, "pinned", "unlock")
    pins.change(tmp_path, "pinned", "lock")
    admitted = pins.admit(tmp_path)
    pin.unlink()
    assert pins.reconcile(stale) == []
    assert not pin.exists()
    assert pins.reconcile(admitted) == [f"{pin}: restored"]
    assert pin.read_bytes() == b"edit before admission"


def test_reconcile_retains_content_from_a_racing_replacement(tmp_path, monkeypatch):
    git(tmp_path, "init")
    pin = tmp_path / "pinned"
    pin.write_bytes(b"baseline")
    pins.change(tmp_path, "pinned", "lock")
    admitted = pins.admit(tmp_path)
    pin.write_bytes(b"changed")
    rename = pins._rename

    def race(*args):
        pin.write_bytes(b"later edit")
        rename(*args)

    monkeypatch.setattr(pins, "_rename", race)
    events = pins.reconcile(admitted)
    assert len(events) == 1
    assert "concurrent content retained" in events[0]
    assert pin.read_bytes() == b"baseline"
    assert [p.read_bytes() for p in tmp_path.glob(".aegis-restore-*/entry")] == [
        b"later edit"
    ]


def test_admission_without_pins_skips_git(tmp_path, monkeypatch):
    git(tmp_path, "init")

    def unexpected_git(*args):
        pytest.fail("admission ran Git without a pin manifest")

    monkeypatch.setattr(pins, "_git", unexpected_git)
    assert not pins.admit(tmp_path).roots
