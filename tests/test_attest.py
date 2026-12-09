"""``aegis attest``: a real subject, a real signature, and the refusals.

The app runs under uvicorn in the test's loop, as ``run``'s tests do. The
repository is a real git checkout, the command runs through ``sh -c``, the key
is a real Ed25519 key and the signature is checked with plain ``ssh-keygen -Y
verify``, not only through the convenience wrapper.
"""

import asyncio
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis import attest, cli
from aegis.journal import db
from aegis.ops import Caller, OpError

from .test_agents import World

CONFIG = """\
default_agent: opus
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  narrow: {harness: claude-code, model: opus, effort: high, permission: full}
attest:
  server: aegis@test
  commands:
    sha:
      run: "git rev-parse HEAD"
      agents: [opus]
    fail:
      run: "exit 3"
      agents: [opus]
    touch:
      run: "printf x >> target.txt"
      agents: [opus]
    move:
      run: "git update-ref refs/heads/moving HEAD~1"
      agents: [opus]
    independent:
      run: "git rev-parse HEAD"
      agents: [opus]
      independence: true
    inject:
      run: "echo {ref}"
      agents: [opus]
      keep_log: true
    plain:
      run: 'echo "{ref}"'
      agents: [opus]
      keep_log: true
    at:
      run: "git rev-parse {sha}"
      agents: [opus]
      keep_log: true
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "target.txt").write_text("one\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "target.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "second")
    git(repo, "branch", "moving")
    git(repo, "remote", "add", "origin", "https://github.com/syalia-srl/aegis.git")
    return repo


@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


def params(repo: Path, out: Path, alias: str = "sha", **more) -> dict:
    return {
        "alias": alias,
        "cwd": str(repo),
        "out": str(out),
        "verdict": "pass",
        **more,
    }


async def call(world, repo: Path, out: Path, alias: str = "sha", **more):
    return await world.app.registry.call(
        "attest", params(repo, out, alias, **more), Caller("user")
    )


def signers(tmp_path: Path, line: str) -> Path:
    path = tmp_path / "aegis.pub"
    path.write_text(line + "\n")
    return path


def ssh_verify(tmp_path: Path, out: Path, line: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(signers(tmp_path, line)),
            "-I",
            "aegis@test",
            "-n",
            "aegis-attestation",
            "-s",
            str(out) + ".sig",
        ],
        input=out.read_bytes(),
        capture_output=True,
    )


def kept_log(root: Path, document: dict) -> str:
    """The log the document points at, relative to the state root of ``root``."""
    return (root / ".aegis/state" / document["result"]["log"]).read_text()


async def test_a_branch_name_cannot_run_code(world, tmp_path):
    """The value is data: a shell in a branch name reaches no shell."""
    repo = make_repo(tmp_path)
    pwned = tmp_path / "pwned"
    name = f"x$(touch$IFS{pwned})"
    git(repo, "branch", name)
    result = await call(world, repo, tmp_path / "inject.json", alias="inject", ref=name)
    document = result["document"]
    assert document["result"]["exit"] == 0
    assert not pwned.exists()
    assert kept_log(tmp_path, document).strip() == f"refs/heads/{name}"


async def test_a_placeholder_is_expanded_once(world, tmp_path):
    """A branch literally named {sha} must not be replaced by the commit."""
    repo = make_repo(tmp_path)
    git(repo, "branch", "{sha}")
    result = await call(
        world, repo, tmp_path / "twice.json", alias="inject", ref="{sha}"
    )
    document = result["document"]
    assert kept_log(tmp_path, document).strip() == "refs/heads/{sha}"
    assert git(repo, "rev-parse", "HEAD") not in kept_log(tmp_path, document)


async def test_an_ordinary_value_expands_unbroken_by_quoting(world, tmp_path):
    """Quoting a safe value is a no-op, so echo and double quotes still read it."""
    repo = make_repo(tmp_path)
    commit = git(repo, "rev-parse", "HEAD")

    plain = await call(world, repo, tmp_path / "plain.json", alias="plain", ref="HEAD")
    assert plain["document"]["result"]["exit"] == 0
    assert kept_log(tmp_path, plain["document"]).strip() == "refs/heads/main"

    at = await call(world, repo, tmp_path / "at.json", alias="at", ref="HEAD")
    assert at["document"]["result"]["exit"] == 0
    assert kept_log(tmp_path, at["document"]).strip() == commit


async def test_a_valid_attestation_verifies_with_plain_ssh_keygen(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    result = await call(world, repo, out, ref="HEAD")
    document = result["document"]
    commit = git(repo, "rev-parse", "HEAD")
    assert document["kind"] == attest.KIND
    assert document["subject"]["commit"] == commit
    assert document["subject"]["repository"] == "syalia-srl/aegis"
    assert document["result"]["exit"] == 0
    assert document["issuer"]["session"] is None
    assert out.read_bytes() == attest.canonical(document)
    assert out.with_name(out.name + ".sig").is_file()

    checked = ssh_verify(tmp_path, out, result["public"])
    assert checked.returncode == 0, checked.stderr
    assert b"Good" in checked.stdout

    report = attest.verify(
        out,
        signers=signers(tmp_path, result["public"]),
        expect={
            "claim": "sha",
            "repository": "syalia-srl/aegis",
            "commit": commit,
        },
    )
    assert report["verdict"] == "pass"
    assert "subject-unchanged" in report["checks"]


async def test_the_key_export_matches_the_signature(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    await call(world, repo, out, ref="HEAD")
    exported = CliRunner().invoke(
        cli.app, ["attest", "key", "export", "--root", str(tmp_path)]
    )
    assert exported.exit_code == 0, exported.output
    line = exported.stdout.strip()
    assert line.startswith("aegis@test ssh-ed25519 ")
    assert ssh_verify(tmp_path, out, line).returncode == 0


async def test_a_forged_signature_fails(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    result = await call(world, repo, out, ref="HEAD")
    Path(str(out) + ".sig").write_text("not a signature\n")
    with pytest.raises(attest.AttestError) as e:
        attest.verify(out, signers=signers(tmp_path, result["public"]))
    assert e.value.code == "attest_signature"


async def test_an_expired_document_is_refused_and_its_window_is_signed(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "expiring.json"
    result = await call(world, repo, out, ref="HEAD", expires_hours=1)
    document = result["document"]
    issued = datetime.strptime(document["issued_at"], "%Y-%m-%dT%H:%M:%SZ")
    expires = datetime.strptime(document["expires_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert expires - issued == timedelta(hours=1)

    signers_file = signers(tmp_path, result["public"])
    assert (
        attest.verify(
            out, signers=signers_file, now=issued.replace(tzinfo=timezone.utc)
        )["verdict"]
        == "pass"
    )
    with pytest.raises(attest.AttestError) as e:
        attest.verify(
            out,
            signers=signers_file,
            now=expires.replace(tzinfo=timezone.utc) + timedelta(seconds=1),
        )
    assert e.value.code == "attest_expired"
    assert expires.strftime("%Y-%m-%dT%H:%M:%SZ") in e.value.message


async def test_another_subject_fails(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    result = await call(world, repo, out, ref="HEAD")
    with pytest.raises(attest.AttestError) as e:
        attest.verify(
            out,
            signers=signers(tmp_path, result["public"]),
            expect={"commit": "0" * 40},
        )
    assert e.value.code == "attest_expect"


async def test_the_tag_object_is_recorded_and_a_retag_moves_it(world, tmp_path):
    repo = make_repo(tmp_path)
    git(repo, "tag", "-a", "v1", "-m", "one")
    commit = git(repo, "rev-parse", "HEAD")
    first = await call(world, repo, tmp_path / "tag.json", alias="sha", tag="v1")
    subject = first["document"]["subject"]
    assert subject["kind"] == "tag"
    assert subject["commit"] == commit
    assert subject["tag_object"] == git(repo, "rev-parse", "refs/tags/v1")

    # Re-tagging the same commit makes a new tag object; the document keeps the
    # one it signed, and a second attestation records the new one.
    git(repo, "tag", "-f", "-a", "v1", "-m", "two")
    assert git(repo, "rev-parse", "refs/tags/v1^{commit}") == commit
    assert git(repo, "rev-parse", "refs/tags/v1") != subject["tag_object"]
    second = await call(world, repo, tmp_path / "tag2.json", alias="sha", tag="v1")
    assert second["document"]["subject"]["tag_object"] != subject["tag_object"]


async def test_a_file_that_changed_is_refused(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    with pytest.raises(OpError) as e:
        await call(world, repo, out, alias="touch", file="target.txt")
    assert e.value.code == "attest_moved"
    assert not out.exists()


async def test_a_branch_that_moved_is_refused(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "review.json"
    with pytest.raises(OpError) as e:
        await call(world, repo, out, alias="move", ref="moving")
    assert e.value.code == "attest_moved"
    assert not out.exists()


async def test_an_agent_outside_the_alias_is_refused(world, tmp_path):
    repo = make_repo(tmp_path)
    spawned = await world.app.registry.call("session.spawn", {"agent": "narrow"})
    caller = Caller("agent", spawned["log_id"])
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "attest", params(repo, tmp_path / "review.json", ref="HEAD"), caller
        )
    assert e.value.code == "attest_agent"


async def test_the_authors_session_cannot_attest_its_own_commit(world, tmp_path):
    repo = make_repo(tmp_path)
    commit = git(repo, "rev-parse", "HEAD")
    spawned = await world.app.registry.call("session.spawn", {"agent": "opus"})
    log_id = spawned["log_id"]

    def insert(con):
        db.insert(
            con,
            db.Entry(
                log_id=log_id,
                rec=1,
                n=0,
                ts=time.time(),
                handle="author",
                repo="syalia-srl/aegis",
                kind="commit",
                tag="",
                text=commit[:7],
                source=None,
                files_unknown=False,
                touches=[],
                top=None,
                sha=commit,
            ),
        )

    await asyncio.wrap_future(world.app.journal.run(insert))
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "attest",
            params(repo, tmp_path / "review.json", alias="independent", ref="HEAD"),
            Caller("agent", log_id),
        )
    assert e.value.code == "attest_self"


async def test_rotation_keeps_the_old_line_until_it_is_removed(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "before-rotation.json"
    result = await call(world, repo, out, ref="HEAD")
    old_line = result["public"]

    rotated = CliRunner().invoke(
        cli.app, ["attest", "key", "rotate", "--root", str(tmp_path)]
    )
    assert rotated.exit_code == 0, rotated.output
    new_line = rotated.stdout.splitlines()[0]
    assert new_line != old_line

    exported = CliRunner().invoke(
        cli.app, ["attest", "key", "export", "--all", "--root", str(tmp_path)]
    )
    assert exported.exit_code == 0, exported.output
    lines = exported.stdout.splitlines()
    assert len(lines) == 2
    assert lines[0] == new_line and lines[1] == old_line

    # Both lines in the signers file: the document the old key signed still
    # verifies. Only the new line: nothing verifies it, so rotation invalidated
    # nothing until the old line is removed.
    report = attest.verify(out, signers=signers(tmp_path, "\n".join(lines)))
    assert report["verdict"] == "pass"
    with pytest.raises(attest.AttestError) as e:
        attest.verify(out, signers=signers(tmp_path, new_line))
    assert e.value.code == "attest_signature"


async def test_independence_without_a_journal_author_is_refused(world, tmp_path):
    repo = make_repo(tmp_path)
    with pytest.raises(OpError) as e:
        await call(
            world, repo, tmp_path / "review.json", alias="independent", ref="HEAD"
        )
    assert e.value.code == "attest_no_author"


async def test_a_failed_command_is_attested_and_the_worktree_is_gone(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "failed.json"
    result = await call(world, repo, out, alias="fail", ref="HEAD")
    document = result["document"]
    assert document["result"]["exit"] == 3
    assert out.is_file()
    assert document["result"]["log"]
    assert (tmp_path / ".aegis/state" / document["result"]["log"]).is_file()
    assert ssh_verify(tmp_path, out, result["public"]).returncode == 0
    worktrees = tmp_path / ".aegis/state/attest/worktrees"
    assert not list(worktrees.glob("*"))


async def test_a_stale_orphan_worktree_is_swept(world, tmp_path):
    repo = make_repo(tmp_path)
    base = tmp_path / ".aegis/state/attest/worktrees"
    base.mkdir(parents=True)
    stale = base / "deadbeef-00000000"
    stale.mkdir()
    (stale / "left").write_text("a server died here\n")
    subprocess.run(["touch", "-d", "2 hours ago", str(stale)], check=True)
    fresh = base / "justmade-11111111"
    fresh.mkdir()

    result = await call(world, repo, tmp_path / "swept.json", ref="HEAD")
    assert result["document"]["result"]["exit"] == 0
    assert not stale.exists()
    assert fresh.exists()


async def test_a_failed_verdict_still_records_the_command(world, tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "failed-verdict.json"
    result = await call(world, repo, out, ref="HEAD", verdict="fail", note="no")
    assert result["document"]["verdict"] == "fail"
    assert result["document"]["result"]["exit"] == 0
    assert result["document"]["note"] == "no"


def test_a_malformed_alias_is_reported_by_config_and_doctor():
    from aegis import config, doctor

    cfg = config.attest_from(
        {
            "server": "aegis@test",
            "commands": {
                "bad": {"run": "", "agents": ["ghost"], "timeout": 0},
            },
        }
    )
    assert "error" in cfg
    findings = doctor._attest(cfg, ("opus",))
    assert any(f.level == "error" and "ghost" in f.message for f in findings)


async def test_list_prints_the_configured_aliases(tmp_path):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    result = CliRunner().invoke(cli.app, ["attest", "list", "--root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "sha" in result.output and "independent" in result.output


def test_a_refusal_prints_the_code_and_message(tmp_path, monkeypatch):
    from aegis.ops import OpError

    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    token = tmp_path / ".aegis/state/token"
    token.parent.mkdir(parents=True)
    token.write_text("token\n")
    monkeypatch.delenv("AEGIS_MCP_URL", raising=False)
    monkeypatch.delenv("AEGIS_SESSION_TOKEN", raising=False)

    def refuse(*args, **kwargs):
        raise OpError("attest_moved", "the subject changed between resolution")

    monkeypatch.setattr(cli, "_attest_ws", refuse)
    result = CliRunner().invoke(
        cli.app, ["attest", "sha", "--ref", "HEAD", "--root", str(tmp_path)]
    )
    assert result.exit_code == 15
    assert "attest_moved: the subject changed" in result.output
