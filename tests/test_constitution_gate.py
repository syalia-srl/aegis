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

from scripts.constitution import authority, gate, signatures  # noqa: E402

REPOSITORY = "syalia-srl/aegis"
PRINCIPAL = "aegis@vps"
AEGIS = [sys.executable, "-m", "aegis"]

MAINTAINER_KEY: Path | None = None
PIN = ""


@pytest.fixture(autouse=True)
def maintainer(tmp_path: Path) -> Path:
    """A throwaway maintainer key, and the fingerprint the gate pins in tests."""
    global MAINTAINER_KEY, PIN
    MAINTAINER_KEY = keypair(tmp_path / "maintainer-key")
    PIN = fingerprint_of(MAINTAINER_KEY)
    return MAINTAINER_KEY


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


def fingerprint_of(key: Path) -> str:
    return run("ssh-keygen", "-lf", f"{key}.pub").split()[1]


def write_trust(repo: Path, key: Path) -> None:
    """Write the aegis key and the maintainer's enrollment of its exact bytes."""
    path = repo / gate.TRUST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(attest.public_line(key, PRINCIPAL) + "\n")
    assert MAINTAINER_KEY is not None
    write_signers(repo, MAINTAINER_KEY)
    write_authority(repo, MAINTAINER_KEY)
    enroll(repo, MAINTAINER_KEY)


def write_signers(repo: Path, key: Path, identity: str = "maintainer") -> None:
    path = repo / gate.SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{identity} {public_key(key)}\n")


def write_authority(repo: Path, key: Path) -> None:
    path = repo / authority.SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{authority.PRINCIPAL} {public_key(key)}\n")


def enroll(repo: Path, key: Path) -> Path:
    """Sign the exact bytes of the key file, as the maintainer does."""
    data = (repo / gate.TRUST).read_bytes()
    return signatures.sign(
        data,
        key,
        repo / authority.SIGNATURE,
        namespace=authority.NAMESPACE,
    )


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
    review_fields: dict | None = None,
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
        "checks": ["subject-resolved", "agent-allowed", "independent-session"],
        "issued_at": issued,
        "expires_at": expires,
    }
    if review_fields:
        body.update(review_fields)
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
    kwargs.setdefault("maintainer_fingerprint", PIN)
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


@pytest.mark.parametrize(
    ("review_fields", "reason"),
    [
        ({"checks": []}, "independent-session"),
        ({"author": None}, "identified author"),
        ({"author": {"session": "ses_author"}}, "identified author agent"),
        (
            {"author": {"session": "ses_author", "agent": " "}},
            "identified author agent",
        ),
        (
            {"author": {"session": "ses_reviewer", "agent": "coder"}},
            "issued by the author",
        ),
        (
            {"author": {"session": "ses_other", "agent": "reviewer"}},
            "issued by the author",
        ),
    ],
)
def test_independence_evidence_is_required(tmp_path, key, review_fields, reason):
    repo = new_repo(tmp_path / "repo")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("change")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key, review_fields=review_fields)
    head = commit(repo, "artifact")
    with pytest.raises(gate.GateError, match=reason):
        merge(base, repo, head)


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
    assert "authority-enrollment" in report["checks"]
    assert "subject-parent" in report["checks"]


def test_a_valid_enrollment_passes(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    report = merge(base, repo, head)

    assert "authority-enrollment" in report["checks"]
    assert report["authority"]["fingerprint"] == PIN


def test_missing_enrollment_fails(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    (repo / authority.SIGNATURE).unlink()
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="no signature at"):
        merge(base, repo, head)


def test_enrollment_by_another_key_fails(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    enroll(repo, keypair(tmp_path / "forger"))
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="does not verify"):
        merge(base, repo, head)


def test_enrollment_of_a_different_key_line_fails(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    # The signature covers one line; replace the file with another key's line.
    (repo / gate.TRUST).write_text(
        attest.public_line(keypair(tmp_path / "other"), PRINCIPAL) + "\n"
    )
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="does not verify"):
        merge(base, repo, head)


def test_bootstrap_requires_the_enrollment(tmp_path: Path, key: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    (repo / "code.txt").write_text("two\n")
    write_trust(repo, key)
    (repo / authority.SIGNATURE).unlink()
    parent = commit(repo, "change")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="no signature at"):
        merge(base, repo, head)


def test_bootstrap_requires_the_pinned_transition(tmp_path: Path, key: Path) -> None:
    attacker = keypair(tmp_path / "attacker")
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    base = base_at(repo, commit(repo, "base"), tmp_path / "base")
    text = b"# Constitution\n\nAUTH-1. A test.\n"
    (repo / "CONSTITUTION.md").write_bytes(text)
    write_trust(repo, key)
    # The enrollment is the maintainer's, but the transition is the attacker's.
    write_signers(repo, attacker)
    signatures.sign(
        signatures.payload(REPOSITORY, None, text),
        attacker,
        repo / ".constitution" / "approval.sig",
    )
    parent = commit(repo, "constitution")
    write_artifact(repo, parent, key)
    head = commit(repo, "artifact")

    with pytest.raises(gate.GateError, match="pinned maintainer"):
        merge(base, repo, head)


@pytest.mark.parametrize("identified_author", [True, False])
def test_release_requires_an_identified_author_at_a_tag(
    tmp_path: Path, key: Path, identified_author: bool
) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "code.txt").write_text("one\n")
    write_trust(repo, key)
    commit(repo, "base")
    (repo / "code.txt").write_text("two\n")
    parent = commit(repo, "release")
    fields = None if identified_author else {"author": {"session": "ses_author"}}
    write_artifact(
        repo, parent, key, claim="constitution-release", review_fields=fields
    )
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

    if not identified_author:
        with pytest.raises(gate.GateError, match="identified author agent"):
            gate.release(
                candidate=repo, repository=REPOSITORY, tag="v2.23.0", aegis=AEGIS
            )
        return
    report = gate.release(
        candidate=repo,
        repository=REPOSITORY,
        tag="v2.23.0",
        aegis=AEGIS,
    )

    assert report["status"] == "pass"
    assert report["subject"] == parent
    assert "subject-parent" in report["checks"]
