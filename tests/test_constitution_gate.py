"""The merge and release gate: signatures, subjects and the bootstrap path.

Each test builds two small git checkouts and signs a real attestation with a
throwaway Ed25519 key, so the signature, the id and the fingerprint are checked
by the same ``ssh-keygen`` a runner uses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import attest  # noqa: E402

from scripts.constitution import gate, signatures  # noqa: E402

REPOSITORY = "syalia-srl/aegis"
PRINCIPAL = "aegis@vps"
AEGIS = [sys.executable, "-m", "aegis"]


def run(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run([*args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f"{args}: {result.stderr or result.stdout}")
    return result.stdout.strip()


def git(repo: Path, *args: str) -> str:
    return run("git", "-C", str(repo), *args)


def new_repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    return path


def commit(repo: Path, message: str = "change") -> str:
    git(repo, "add", "-A")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        message,
    )
    return git(repo, "rev-parse", "HEAD")


def keypair(path: Path) -> Path:
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", PRINCIPAL, "-f", str(path))
    return path


def public_key(key: Path) -> str:
    fields = run("ssh-keygen", "-y", "-f", str(key)).split()
    return f"{fields[0]} {fields[1]}"


def write_trust(repo: Path, key: Path) -> None:
    path = repo / gate.TRUST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(attest.public_line(key, PRINCIPAL) + "\n")


def write_signers(repo: Path, key: Path, identity: str = "maintainer") -> None:
    path = repo / gate.SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{identity} {public_key(key)}\n")


def write_artifact(
    repo: Path,
    subject: str,
    key: Path,
    *,
    pull_request: int = 1223,
    verdict: str = "pass",
    issuer: str = "reviewer",
    claim: str = "constitution-check",
    exit_code: int = 0,
) -> Path:
    issued, expires = attest.now_stamp(72)
    body = {
        "kind": attest.KIND,
        "server": PRINCIPAL,
        "key": {
            "principal": PRINCIPAL,
            "fingerprint": attest.fingerprint(key, PRINCIPAL),
            "namespace": attest.NAMESPACE,
        },
        "claim": claim,
        "subject": {
            "kind": "pull-request",
            "repository": REPOSITORY,
            "pull_request": pull_request,
            "ref": "refs/heads/topic",
            "commit": subject,
            "tree": git(repo, "rev-parse", f"{subject}^{{tree}}"),
        },
        "author": {"agent": "coder", "session": "ses_author"},
        "issuer": {"agent": issuer, "session": "ses_reviewer"},
        "verdict": verdict,
        "note": "A test signed this document.",
        "result": {
            "exit": exit_code,
            "duration_ms": 1,
            "output_sha256": "0" * 64,
        },
        "evidence": [],
        "schema": None,
        "checks": ["subject-resolved", "agent-allowed"],
        "issued_at": issued,
        "expires_at": expires,
    }
    path = repo / ".constitution" / "review.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document, raw = attest.finalize(body)
    path.write_bytes(raw)
    attest.sign(path, key)
    return path


def base_at(repo: Path, sha: str, path: Path) -> Path:
    run("git", "-C", str(repo), "worktree", "add", "--detach", str(path), sha)
    return path


def merge(base: Path, candidate: Path, head: str, **kwargs) -> dict:
    return gate.merge(
        base=base,
        candidate=candidate,
        repository=REPOSITORY,
        pull_request=kwargs.pop("pull_request", 1223),
        head=head,
        aegis=AEGIS,
        **kwargs,
    )


@pytest.fixture
def key(tmp_path: Path) -> Path:
    return keypair(tmp_path / "aegis")


def test_valid_artifact_passes(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    report = merge(base, repo, head)

    assert report["status"] == "pass"
    assert report["bootstrap"] is False
    assert "artifact" in report["checks"]
    assert "subject-parent" in report["checks"]
    assert report["subject"] == parent != report["head"]


def test_forged_artifact_fails(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, keypair(tmp_path / "forger"))
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="does not verify"):
        merge(base, repo, head)


def test_a_failed_command_cannot_pass(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key, exit_code=1)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="result.exit"):
        merge(base, repo, head)


def test_artifact_for_another_head_fails(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base_sha = commit(repo, "base")
    base = base_at(repo, base_sha, tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    commit(repo, "change")
    write_artifact(repo, base_sha, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="not the head"):
        merge(base, repo, head)


def test_constitution_change_without_maintainer_fails(
    tmp_path: Path, key: Path
) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    write_signers(repo, keypair(tmp_path / "maintainer"))
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "CONSTITUTION.md").write_text("# Constitution\n\nAUTH-1. A test.\n")
    parent = commit(repo, "constitution")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="maintainer's transition"):
        merge(base, repo, head)


def test_signed_constitution_change_passes(tmp_path: Path, key: Path) -> None:
    maintainer = keypair(tmp_path / "maintainer")
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    write_signers(repo, maintainer)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    text = b"# Constitution\n\nAUTH-1. A test.\n"
    (repo / "CONSTITUTION.md").write_bytes(text)
    signatures.sign(
        signatures.payload(REPOSITORY, None, text),
        maintainer,
        repo / ".constitution" / "approval.sig",
    )
    parent = commit(repo, "constitution")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    report = merge(base, repo, head)

    assert "maintainer-chain" in report["checks"]
    assert report["maintainer"]["transitions"] == 1


def test_last_commit_with_code_fails_the_artifact_rule(
    tmp_path: Path, key: Path
) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    (repo / "code.txt").write_text("three\n")
    head = commit(repo, "artifact and code")

    with pytest.raises(gate.GateError, match="changes more than the artifact"):
        merge(base, repo, head)


def test_bootstrap_passes_with_a_valid_artifact(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    write_trust(repo, key)
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    report = merge(base, repo, head)

    assert report["status"] == "pass"
    assert report["bootstrap"] is True
    assert "subject-parent" in report["checks"]


def test_release_passes_at_a_tag(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    commit(repo, "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "release")
    write_artifact(repo, parent, key, claim="constitution-release")
    (repo / ".constitution" / "review.json").replace(
        repo / ".constitution" / "release.json"
    )
    (repo / ".constitution" / "review.json.sig").replace(
        repo / ".constitution" / "release.json.sig"
    )
    head = commit(repo, "artifact")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "tag",
        "-a",
        "v2.23.0",
        "-m",
        "v2.23.0",
        head,
    )

    report = gate.release(
        candidate=repo,
        repository=REPOSITORY,
        tag="v2.23.0",
        aegis=AEGIS,
    )

    assert report["status"] == "pass"
    assert report["subject"] == parent
    assert "subject-parent" in report["checks"]
