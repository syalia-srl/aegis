"""``aegis attest``: one command run by the server at one fixed subject, signed.

An attestation is what a reviewer says about an exact revision, made by the
server rather than by the session that asked for it. The server resolves the
subject once, runs the alias's command in a detached worktree, checks the
policy and independence rules, and signs a canonical JSON document with its own
Ed25519 key. The session never reads the private key; it only receives the
document, its signature, and the public line.

Canonical bytes are UTF-8 JSON with sorted keys, ``(',', ':')`` separators and
one trailing newline. ``id`` is the SHA-256 of those bytes with the ``id``
field left out, so a verifier can recompute it from the document alone.

The signature is detached and lives in ``FILE.sig``, made with
``ssh-keygen -Y sign -n aegis-attestation``. Anyone verifies it with
``ssh-keygen -Y verify`` and the public line ``aegis attest key export``
prints. ``aegis attest verify`` is a convenience over the same check.

The key is generated on first use in ``<state>/keys/attestation`` (mode 0600).
``rotate`` moves the old pair aside as ``attestation.previous`` and the old
public line stays available through ``key export --all`` for the overlap.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import launch

KIND = "aegis-attestation/v1"
NAMESPACE = "aegis-attestation"
DEFAULT_TIMEOUT = 1800
DEFAULT_EXPIRES_HOURS = 72
KEY_REL = Path("keys") / "attestation"
PREVIOUS = ".previous"
LOG_CAP = 1 << 20  # one mebibyte per stream, then the log says it was cut

# The placeholders an alias's command may name, all filled from the subject the
# server resolved once.
PLACEHOLDERS = ("repository", "ref", "sha", "base", "tree", "pull_request")

# One pass, so a value that itself holds ``{sha}`` is never expanded again.
PLACEHOLDER = re.compile(r"\{(?P<name>" + "|".join(PLACEHOLDERS) + r")\}")


class AttestError(Exception):
    """A refusal or an execution error, with a stable code for the CLI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# -- canonical JSON and identity ------------------------------------------


def canonical(document: dict) -> bytes:
    """The signed bytes: sorted keys, compact separators, one trailing newline."""
    text = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return (text + "\n").encode("utf-8")


def identity(body: dict) -> str:
    """``sha256:<hex>`` of the canonical body, with no ``id`` field."""
    return "sha256:" + hashlib.sha256(canonical(body)).hexdigest()


def finalize(body: dict) -> tuple[dict, bytes]:
    """The document with its ``id``, and the canonical bytes to write and sign."""
    document = {**body, "id": identity(body)}
    return document, canonical(document)


# -- the key ---------------------------------------------------------------


def principal(server: str | None) -> str:
    return server or f"aegis@{socket.gethostname()}"


def key_path(state_root: Path, configured: str | None) -> Path:
    """The key file: the configured path, or ``<state>/keys/attestation``."""
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else state_root / path
    return state_root / KEY_REL


def _env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home),
    }


def _ssh_keygen(args: list[str], *, home: Path, input: bytes | str | None = None):
    try:
        return launch.run(
            ["ssh-keygen", *args], env=_env(home), input=input, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AttestError("attest_key", f"ssh-keygen did not run: {e}") from e


def _pub(path: Path) -> Path:
    return path.with_name(path.name + ".pub")


def _key_fields(path: Path) -> tuple[str, str]:
    """(key type, base64) for a key's public half, deriving one if needed."""
    pub = _pub(path)
    text = pub.read_text(encoding="utf-8").strip() if pub.is_file() else ""
    if not text:
        r = _ssh_keygen(["-y", "-f", str(path)], home=path.parent)
        if r.returncode != 0:
            raise AttestError(
                "attest_key", (r.stderr or r.stdout).decode(errors="replace").strip()
            )
        text = r.stdout.decode(errors="replace").strip()
    parts = text.split()
    if len(parts) < 2:
        raise AttestError("attest_key", f"{path}: no public half")
    return parts[0], parts[1]


def public_line(path: Path, server: str | None) -> str:
    """The line ``.constitution/trust/aegis.pub`` holds: principal key type base64."""
    keytype, b64 = _key_fields(path)
    return f"{principal(server)} {keytype} {b64}"


def fingerprint(path: Path, server: str | None) -> str:
    """``SHA256:...`` of the key, read by ssh-keygen itself."""
    pub = _pub(path)
    if not pub.is_file():
        keytype, b64 = _key_fields(path)
        pub.write_text(f"{keytype} {b64} {principal(server)}\n", encoding="utf-8")
    r = _ssh_keygen(["-lf", str(pub)], home=path.parent)
    if r.returncode != 0:
        raise AttestError(
            "attest_key", (r.stderr or r.stdout).decode(errors="replace").strip()
        )
    for word in r.stdout.decode(errors="replace").split():
        if word.startswith("SHA256:"):
            return word
    raise AttestError("attest_key", f"{path}: ssh-keygen printed no fingerprint")


def ensure_key(path: Path, server: str | None) -> Path:
    """Generate the Ed25519 key on first use; never print the private half."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    if path.is_file():
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path
    if shutil.which("ssh-keygen") is None:
        raise AttestError("attest_key", "ssh-keygen is not installed")
    r = _ssh_keygen(
        ["-q", "-t", "ed25519", "-N", "", "-C", principal(server), "-f", str(path)],
        home=path.parent,
    )
    if r.returncode != 0 or not path.is_file():
        raise AttestError(
            "attest_key", (r.stderr or r.stdout).decode(errors="replace").strip()
        )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def export_lines(
    state_root: Path, configured: str | None, server: str | None, previous: bool = False
) -> list[str]:
    """The current public line, and with ``previous`` the one rotation kept."""
    path = ensure_key(key_path(state_root, configured), server)
    out = [public_line(path, server)]
    old = path.with_name(path.name + PREVIOUS)
    if previous and old.is_file():
        out.append(public_line(old, server))
    return out


def rotate_key(
    state_root: Path, configured: str | None, server: str | None
) -> tuple[list[str], str | None]:
    """A fresh key; the old public line stays usable for the overlap."""
    path = key_path(state_root, configured)
    if not path.is_file():
        ensure_key(path, server)
        return [public_line(path, server)], None
    old_line = public_line(path, server)
    old = path.with_name(path.name + PREVIOUS)
    old.unlink(missing_ok=True)
    _pub(old).unlink(missing_ok=True)
    path.replace(old)
    if _pub(path).is_file():
        _pub(path).replace(_pub(old))
    ensure_key(path, server)
    return [public_line(path, server), old_line], old_line


def sign(path: Path, key: Path) -> Path:
    """Write ``path.sig`` with ``ssh-keygen -Y sign``; the key never leaves the server."""
    sig = path.with_name(path.name + ".sig")
    sig.unlink(missing_ok=True)
    r = _ssh_keygen(
        ["-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(path)], home=key.parent
    )
    if r.returncode != 0 or not sig.is_file():
        raise AttestError(
            "attest_sign", (r.stderr or r.stdout).decode(errors="replace").strip()
        )
    return sig


# -- git subjects ----------------------------------------------------------


def _run(
    argv: list[str],
    cwd: Path,
    *,
    env: dict[str, str] | None = None,
    timeout: float = 60,
    input: bytes | None = None,
) -> subprocess.CompletedProcess:
    try:
        return launch.run(
            argv, cwd=str(cwd), env=env, timeout=timeout, input=input, text=False
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AttestError("attest_exec", f"{argv[0]} did not run: {e}") from e


def git(root: Path, *args: str, timeout: float = 60) -> str:
    r = _run(["git", *args], root, timeout=timeout)
    if r.returncode != 0:
        message = r.stderr.decode(errors="replace").strip() or "git failed"
        raise AttestError("attest_git", message)
    return r.stdout.decode(errors="replace").strip()


def repo_root(cwd: str | Path) -> Path:
    """The repository holding ``cwd``; a path outside git is refused."""
    path = Path(cwd).resolve()
    r = _run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], path)
    if r.returncode != 0:
        raise AttestError("attest_no_repo", f"{path} is not inside a git repository")
    return Path(r.stdout.decode(errors="replace").strip()).resolve()


def repository(root: Path) -> str:
    from .journal.paths import remote_slug

    return remote_slug(str(root)) or root.name


@dataclass
class Subject:
    """What was resolved, once, and the values the command's placeholders take."""

    data: dict
    root: Path
    commit: str | None = None
    tree: str | None = None
    tag_object: str | None = None
    path: str | None = None
    abs_path: Path | None = None
    sha256: str | None = None
    size: int | None = None
    ref: str | None = None
    # Internal values a re-resolution needs; never part of the document.
    internal: dict = field(default_factory=dict)


def _tree(root: Path, commit: str) -> str:
    return git(root, "rev-parse", "--verify", f"{commit}^{{tree}}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve(
    root: Path,
    cwd: Path,
    *,
    ref: str | None = None,
    pr: int | None = None,
    tag: str | None = None,
    file: str | None = None,
) -> Subject:
    """Resolve exactly one subject to the document's subject object."""
    given = [
        name
        for name, value in (("ref", ref), ("pr", pr), ("tag", tag), ("file", file))
        if value is not None
    ]
    if len(given) != 1:
        raise AttestError(
            "bad_params", "name exactly one of --ref, --pr, --tag or --file"
        )
    repo = repository(root)
    if ref is not None:
        commit = git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
        symbolic = ""
        r = _run(
            ["git", "-C", str(root), "rev-parse", "--symbolic-full-name", ref], root
        )
        if r.returncode == 0:
            symbolic = r.stdout.decode(errors="replace").strip()
        name = symbolic or ref
        tree = _tree(root, commit)
        return Subject(
            {
                "kind": "commit",
                "repository": repo,
                "ref": name,
                "commit": commit,
                "tree": tree,
            },
            root,
            commit=commit,
            tree=tree,
            ref=name,
            internal={"ref": ref},
        )
    if pr is not None:
        if shutil.which("gh") is None:
            raise AttestError("attest_no_gh", "gh is not installed; --pr needs it")
        r = _run(
            [
                "gh",
                "pr",
                "view",
                str(pr),
                "--json",
                "number,headRefOid,baseRefOid,headRefName,baseRefName,state",
            ],
            root,
            timeout=30,
        )
        if r.returncode != 0:
            message = r.stderr.decode(errors="replace").strip() or "gh failed"
            raise AttestError("attest_no_pr", f"no pull request {pr}: {message}")
        try:
            found = json.loads(r.stdout.decode() or "{}")
        except ValueError as e:
            raise AttestError(
                "attest_no_pr", f"gh returned no pull request: {e}"
            ) from e
        commit = str(found.get("headRefOid") or "")
        base = str(found.get("baseRefOid") or "")
        if not commit or not base:
            raise AttestError(
                "attest_no_pr", f"pull request {pr} names no head or base"
            )
        r = _run(
            ["git", "-C", str(root), "cat-file", "-e", f"{commit}^{{commit}}"], root
        )
        if r.returncode != 0:
            raise AttestError(
                "attest_commit_missing",
                f"this checkout does not hold {commit}; fetch the pull request",
            )
        head = str(found.get("headRefName") or "")
        name = head if head.startswith("refs/") else f"refs/heads/{head}"
        tree = _tree(root, commit)
        return Subject(
            {
                "kind": "pull-request",
                "repository": repo,
                "pull_request": int(found.get("number") or pr),
                "ref": name,
                "commit": commit,
                "base": base,
                "tree": tree,
            },
            root,
            commit=commit,
            tree=tree,
            ref=name,
            internal={"pr": int(found.get("number") or pr)},
        )
    if tag is not None:
        name = f"refs/tags/{tag}"
        obj = git(root, "rev-parse", "--verify", name)
        commit = git(root, "rev-parse", "--verify", f"{name}^{{commit}}")
        tree = _tree(root, commit)
        return Subject(
            {
                "kind": "tag",
                "repository": repo,
                "tag": tag,
                "ref": name,
                "tag_object": obj,
                "commit": commit,
                "tree": tree,
            },
            root,
            commit=commit,
            tree=tree,
            tag_object=obj,
            ref=name,
            internal={"tag": tag},
        )
    assert file is not None
    path = Path(file).expanduser()
    if not path.is_absolute():
        path = cwd / path
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError) as e:
        raise AttestError("attest_no_file", f"{path}: {e}") from e
    if not real.is_file():
        raise AttestError("attest_no_file", f"{path} is not a file")
    try:
        if os.path.commonpath((str(root), str(real))) != str(root):
            raise AttestError(
                "attest_outside", f"{path} is outside the repository at {root}"
            )
    except ValueError as e:
        raise AttestError("attest_outside", f"{path} is outside {root}") from e
    rel = os.path.relpath(real, root)
    digest = _sha256(real)
    size = real.stat().st_size
    return Subject(
        {
            "kind": "file",
            "repository": repo,
            "path": rel,
            "sha256": digest,
            "size": size,
        },
        root,
        path=rel,
        abs_path=real,
        sha256=digest,
        size=size,
    )


def unchanged(subject: Subject) -> bool:
    """Whether the subject still means what it meant when it was resolved."""
    try:
        if subject.data["kind"] == "file":
            path = subject.abs_path
            return (
                path is not None
                and path.is_file()
                and path.stat().st_size == subject.size
                and _sha256(path) == subject.sha256
            )
        if subject.data["kind"] == "pull-request":
            r = _run(
                [
                    "gh",
                    "pr",
                    "view",
                    str(subject.internal["pr"]),
                    "--json",
                    "headRefOid,baseRefOid",
                ],
                subject.root,
                timeout=30,
            )
            if r.returncode != 0:
                return False
            found = json.loads(r.stdout.decode() or "{}")
            return str(found.get("headRefOid") or "") == subject.commit and str(
                found.get("baseRefOid") or ""
            ) == subject.data.get("base")
        if subject.data["kind"] == "tag":
            # The document's tag object, not a fresh read of the tag: re-tagging
            # the same commit makes a new object and must move the subject.
            name = f"refs/tags/{subject.internal['tag']}"
            return (
                git(subject.root, "rev-parse", "--verify", name)
                == subject.data.get("tag_object")
                and git(subject.root, "rev-parse", "--verify", f"{name}^{{commit}}")
                == subject.commit
            )
        # A ref was resolved to a commit once; the ref must still name it.
        ref = subject.internal["ref"]
        return (
            git(subject.root, "rev-parse", "--verify", f"{ref}^{{commit}}")
            == subject.commit
        )
    except (AttestError, KeyError, ValueError, OSError):
        return False


def expand(command: str, subject: Subject) -> str:
    """One expansion, in the server, from the values the server resolved.

    The command stays a shell string the admin authored; each value is data and
    is quoted for the shell. Git ref names may hold ``$``, ``;``, backticks and
    ``(``, so an unquoted value would run as code as the server's user. A single
    pass keeps a value that holds a placeholder from being expanded twice.
    """
    values = {
        "repository": subject.data.get("repository", ""),
        "ref": subject.data.get("ref", ""),
        "sha": subject.commit or subject.sha256 or "",
        "base": subject.data.get("base", ""),
        "tree": subject.tree or "",
        "pull_request": subject.data.get("pull_request", ""),
    }
    return PLACEHOLDER.sub(
        lambda found: shlex.quote(str(values[found.group("name")])), command
    )


def add_worktree(root: Path, state_root: Path, commit: str) -> Path:
    """A detached checkout at ``commit``, under the state root and never the caller's tree."""
    base = state_root / "attest" / "worktrees"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = base / f"{commit[:12]}-{uuid.uuid4().hex[:8]}"
    r = _run(
        ["git", "-C", str(root), "worktree", "add", "--detach", str(path), commit],
        root,
        timeout=120,
    )
    if r.returncode != 0:
        message = r.stderr.decode(errors="replace").strip() or "git worktree add failed"
        raise AttestError("attest_worktree", message)
    return path


def remove_worktree(root: Path, path: Path) -> None:
    """Remove the checkout even when the command failed; never raise from cleanup."""
    if path.exists():
        try:
            _run(
                ["git", "-C", str(root), "worktree", "remove", "--force", str(path)],
                root,
                timeout=60,
            )
        except AttestError:
            pass
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    try:
        _run(["git", "-C", str(root), "worktree", "prune"], root, timeout=60)
    except AttestError:
        pass


ORPHAN_SECONDS = 3600  # a checkout no run owns is swept only once it is this old


def sweep_worktrees(
    root: Path, state_root: Path, *, older_than: float = ORPHAN_SECONDS
) -> list[Path]:
    """Remove old checkouts git no longer references.

    A server killed between ``git worktree add`` and the cleanup leaves one
    behind. Only directories older than an hour that ``git worktree list`` does
    not name are removed, so a command still running under its own checkout is
    never touched.
    """
    base = state_root / "attest" / "worktrees"
    if not base.is_dir():
        return []
    known: set[Path] = set()
    r = _run(["git", "-C", str(root), "worktree", "list", "--porcelain"], root)
    if r.returncode == 0:
        for line in r.stdout.decode(errors="replace").splitlines():
            if line.startswith("worktree "):
                known.add(Path(line[len("worktree ") :]).resolve())
    cutoff = time.time() - older_than
    removed = []
    for entry in base.iterdir():
        try:
            if entry.resolve() in known or entry.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        removed.append(entry)
    if removed:
        try:
            _run(["git", "-C", str(root), "worktree", "prune"], root)
        except AttestError:
            pass
    return removed


# -- execution -------------------------------------------------------------


def run_command(command: str, cwd: Path, timeout_s: int) -> dict:
    """Run one shell command with a whitelisted environment and capture it all.

    The child gets its own process group, so a timeout kills what it started
    instead of leaving a grandchild holding the worktree.
    """
    home = Path(tempfile.mkdtemp(prefix="attest-home-"))
    started = time.monotonic()
    timed_out = False
    stdout = b""
    stderr = b""
    code = 127
    try:
        r, timed_out = launch.run_group(
            ["sh", "-c", command],
            cwd=str(cwd),
            env=_env(home),
            timeout=max(1, int(timeout_s)),
        )
        stdout, stderr = r.stdout or b"", r.stderr or b""
        code = r.returncode
    except OSError as e:
        stderr = str(e).encode()
    finally:
        shutil.rmtree(home, ignore_errors=True)
    duration = int((time.monotonic() - started) * 1000)
    return {
        "exit": code,
        "duration_ms": duration,
        "timed_out": timed_out,
        "stdout": stdout,
        "stderr": stderr,
        "output_sha256": hashlib.sha256(stdout + stderr).hexdigest(),
        "tail": (stdout + stderr).decode(errors="replace")[-4000:],
    }


def write_log(state_root: Path, subject: Subject, alias: str, result: dict) -> str:
    """Keep the output, at most a mebibyte per stream, under the state root."""
    base = state_root / "attest" / "logs"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    tag = (subject.commit or subject.sha256 or "subject")[:12]
    path = base / f"{tag}-{alias}-{uuid.uuid4().hex[:8]}.log"
    out, err = result["stdout"], result["stderr"]
    cut = False
    if len(out) > LOG_CAP:
        out, cut = out[:LOG_CAP], True
    if len(err) > LOG_CAP:
        err, cut = err[:LOG_CAP], True
    body = out + (b"\n[stdout truncated]\n" if cut else b"") + err
    path.write_bytes(body)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return str(path.relative_to(state_root))


def hash_file(path: Path) -> tuple[str, int]:
    return _sha256(path), path.stat().st_size


# -- verification ----------------------------------------------------------


def _lookup(document: dict, key: str) -> Any:
    """A value by dotted path, or the subject's own field (``commit``, ``repository``)."""
    if "." in key:
        node: Any = document
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(key)
            node = node[part]
        return node
    if key in document:
        return document[key]
    subject = document.get("subject")
    if isinstance(subject, dict) and key in subject:
        return subject[key]
    raise KeyError(key)


def _same(actual: Any, expected: str) -> bool:
    if actual is None:
        return expected in ("", "null", "None")
    if isinstance(actual, bool):
        return expected.lower() == ("true" if actual else "false")
    return str(actual) == expected


def verify(
    path: Path,
    *,
    sig_path: Path | None = None,
    signers: Path,
    expect: dict[str, str] | None = None,
    now: datetime | None = None,
) -> dict:
    """Authenticate a document, require its fields, refuse an expired one."""
    try:
        raw = path.read_bytes()
        document = json.loads(raw)
    except (OSError, ValueError) as e:
        raise AttestError("attest_document", f"{path}: {e}") from e
    if not isinstance(document, dict):
        raise AttestError("attest_document", f"{path}: not a JSON object")
    if document.get("kind") != KIND:
        raise AttestError("attest_kind", f"{path}: kind is not {KIND!r}")
    body = {k: v for k, v in document.items() if k != "id"}
    if document.get("id") != identity(body):
        raise AttestError("attest_id", f"{path}: id does not match its bytes")
    key = document.get("key")
    if not isinstance(key, dict) or not key.get("principal"):
        raise AttestError("attest_document", f"{path}: it names no signing principal")
    for name, value in (expect or {}).items():
        try:
            actual = _lookup(document, name)
        except KeyError:
            raise AttestError(
                "attest_expect", f"{path}: it has no field {name!r}"
            ) from None
        if not _same(actual, value):
            raise AttestError(
                "attest_expect", f"{path}: {name} is {actual!r}, not {value!r}"
            )
    expires = document.get("expires_at")
    try:
        expiry = datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError) as e:
        raise AttestError("attest_document", f"{path}: bad expires_at: {e}") from e
    when = now or datetime.now(timezone.utc)
    if expiry < when:
        raise AttestError("attest_expired", f"{path}: expired at {expires}")
    sig = sig_path or path.with_name(path.name + ".sig")
    if not sig.is_file():
        raise AttestError("attest_signature", f"{sig}: no signature")
    if not signers.is_file():
        raise AttestError("attest_signature", f"{signers}: no allowed signers")
    r = launch.run(
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(signers),
            "-I",
            str(key["principal"]),
            "-n",
            str(key.get("namespace") or NAMESPACE),
            "-s",
            str(sig),
        ],
        input=raw,
        timeout=120,
    )
    if r.returncode != 0:
        message = (r.stderr or r.stdout).decode(errors="replace").strip()
        raise AttestError(
            "attest_signature", message or "the signature does not verify"
        )
    found = re.search(r"SHA256:[A-Za-z0-9+/=]+", r.stdout.decode(errors="replace"))
    if found and key.get("fingerprint") and found.group(0) != key["fingerprint"]:
        raise AttestError(
            "attest_signature",
            f"the signature is under {found.group(0)}, not {key['fingerprint']}",
        )
    return {
        "issuer": document.get("issuer"),
        "subject": document.get("subject"),
        "checks": document.get("checks") or [],
        "verdict": document.get("verdict"),
        "claim": document.get("claim"),
        "fingerprint": key.get("fingerprint"),
        "issued_at": document.get("issued_at"),
        "expires_at": document.get("expires_at"),
    }


def now_stamp(hours: int = DEFAULT_EXPIRES_HOURS) -> tuple[str, str]:
    issued = datetime.now(timezone.utc).replace(microsecond=0)
    expires = issued + timedelta(hours=hours)
    return (
        issued.strftime("%Y-%m-%dT%H:%M:%SZ"),
        expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
