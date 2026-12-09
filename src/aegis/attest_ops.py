"""The ``attest`` operation: the server runs the alias and signs the document.

The CLI calls it over the server's websocket as a person, or over ``/mcp`` as
the agent whose session token it carries. The caller's agent is read from the
session, never from an argument. The journal lookup is the real one: a commit
row's ``log_id`` is the session that wrote it, so independence is decided
against the journal and never guessed.

Refusals happen before signing: an agent outside the alias, a required
independence whose author is the caller or unknown, and a subject that moved
between resolution and signing. A command that runs and fails is not a
refusal: its exit code is attested, and the CLI exits non-zero after writing
the document.
"""

from __future__ import annotations

import asyncio
import json
import socket
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from . import attest
from .ops import OpError

if TYPE_CHECKING:
    from .app import App
    from .ops import Caller


class AttestParams(BaseModel):
    model_config = {"extra": "forbid", "populate_by_name": True}

    alias: str = Field(description="The alias under attest.commands in .aegis.yaml.")
    cwd: str | None = Field(
        None, description="The shell's directory; the repository is found from it."
    )
    ref: str | None = Field(
        None, description="A SHA, branch or tag, fixed to its commit."
    )
    pr: int | None = Field(None, description="A GitHub pull request number.")
    tag: str | None = Field(
        None, description="A tag's object and the commit it points to."
    )
    file: str | None = Field(None, description="A file inside the repository.")
    verdict: str = Field(
        "pass", description="pass or fail, signed as the reviewer's word."
    )
    note: str | None = Field(None, description="The reviewer's reasoning, signed.")
    out: str | None = Field(
        None, description="Where to write the document and its .sig."
    )
    evidence: list[str] = Field(
        default_factory=list, description="Files to hash at the subject, signed."
    )
    timeout_s: int | None = Field(
        None, description="Override the alias's timeout, in seconds."
    )
    expires_hours: int = Field(
        attest.DEFAULT_EXPIRES_HOURS, description="How long the document is valid."
    )


async def _author_of(app: "App", subject: attest.Subject):
    """The (log_id, handle) the journal recorded for this commit, or None."""
    if not subject.commit:
        return None

    def lookup(con):
        return con.execute(
            "SELECT log_id, handle FROM entries"
            " WHERE kind = 'commit' AND sha = ? ORDER BY ts ASC LIMIT 1",
            (subject.commit,),
        ).fetchone()

    try:
        future = app.journal.run(lookup)
    except Exception:
        return None
    try:
        return await asyncio.wrap_future(future)
    except Exception:
        return None


def _agent_of(app: "App", log_id: str | None) -> str | None:
    """A session's agent, live or from its meta; None when neither says."""
    if not log_id:
        return None
    session = app.sessions.sessions.get(log_id)
    if session is not None:
        return session.spec.agent
    try:
        path = app.sessions.metas.path(log_id)
        meta = json.loads(path.read_text(encoding="utf-8"))
        return meta.get("agent") if isinstance(meta, dict) else None
    except (OSError, ValueError):
        return None


def _at_subject(path: str, subject: attest.Subject, worktree: Path | None) -> Path:
    """A repository-relative path read at the subject, not in the caller's tree."""
    rel = Path(path)
    if rel.is_absolute():
        try:
            rel = rel.relative_to(subject.root)
        except ValueError:
            raise OpError(
                "attest_outside", f"{path} is outside the repository at {subject.root}"
            ) from None
    base = worktree if worktree is not None else subject.root
    return base / rel


def register_attest_ops(app: "App") -> None:
    r = app.registry

    @r.op(
        "attest",
        AttestParams,
        agent=True,
        local=True,
        work=True,
        doc=(
            "Run one alias from attest.commands at one fixed subject and sign a "
            "canonical aegis-attestation/v1 document with the server's key. Resolve "
            "--ref, --pr, --tag or --file once; run the command in a detached worktree "
            "with a whitelisted environment; record its exit, duration and output hash. "
            "Refuse before signing when the caller's agent is not on the alias, when "
            "independence is required and the journal's author is the caller's session "
            "or unknown, and when the subject moved. A failed command is still an "
            "attestation with a non-zero result. Writes --out and --out.sig."
        ),
    )
    async def attest_op(p: AttestParams, caller: "Caller"):
        try:
            return await _attest(p, caller)
        except attest.AttestError as e:
            raise OpError(e.code, e.message) from e

    async def _attest(p: AttestParams, caller: "Caller"):
        snapshot = app.config.current()
        cfg = snapshot.attest
        if cfg.get("error"):
            raise OpError("attest_config", str(cfg["error"]))
        if p.verdict not in ("pass", "fail"):
            raise OpError("bad_params", "--verdict is pass or fail")
        if not 1 <= p.expires_hours <= 24 * 365:
            raise OpError("bad_params", "--expires-hours is 1 to 8760")
        if p.timeout_s is not None and not 1 <= p.timeout_s <= 14400:
            raise OpError("bad_params", "timeout must be from 1 to 14400 seconds")
        alias = cfg.get("commands", {}).get(p.alias)
        if alias is None:
            raise OpError("attest_alias", f"no attest alias {p.alias!r}")

        cwd = Path(p.cwd).resolve() if p.cwd else app.roots.harness_cwd
        root = attest.repo_root(cwd)
        subject = attest.resolve(root, cwd, ref=p.ref, pr=p.pr, tag=p.tag, file=p.file)

        session = (
            app.sessions.sessions.get(caller.log_id)
            if caller.is_agent and caller.log_id
            else None
        )
        if caller.is_agent and session is None:
            raise OpError("no_session", f"no session {caller.log_id!r}")
        agent = session.spec.agent if session is not None else None
        checks = ["subject-resolved"]
        if caller.is_agent:
            if agent not in alias.get("agents", []):
                raise OpError(
                    "attest_agent",
                    f"{agent} is not on attest.commands.{p.alias}.agents",
                )
            checks.append("agent-allowed")

        author = None
        if app.journal is not None:
            author = await _author_of(app, subject)
        author_agent = _agent_of(app, author[0]) if author else None
        if alias.get("independence"):
            if author is None:
                raise OpError(
                    "attest_no_author",
                    f"the journal has no author for {subject.commit or subject.sha256}; "
                    "unknown is not independent",
                )
            if caller.is_agent and author[0] == caller.log_id:
                raise OpError(
                    "attest_self", "a session cannot attest the commit it wrote"
                )
            if caller.is_agent and author_agent and author_agent == agent:
                raise OpError(
                    "attest_self_agent",
                    f"{agent} wrote this commit in another session; its agent cannot "
                    "review it",
                )
            checks.append("independent-session")

        server = cfg.get("server") or f"aegis@{socket.gethostname()}"
        key_file = attest.ensure_key(
            attest.key_path(app.roots.state_root, cfg.get("key")), server
        )
        fingerprint = attest.fingerprint(key_file, server)
        timeout = p.timeout_s or int(alias.get("timeout") or attest.DEFAULT_TIMEOUT)
        worktree: Path | None = None
        try:
            if subject.commit:
                attest.sweep_worktrees(root, app.roots.state_root)
                worktree = attest.add_worktree(
                    root, app.roots.state_root, subject.commit
                )
                run_cwd = worktree
            else:
                run_cwd = root
            command = attest.expand(str(alias["run"]), subject)
            result = attest.run_command(command, run_cwd, timeout)
            if not attest.unchanged(subject):
                raise OpError(
                    "attest_moved",
                    "the subject changed between resolution and signing",
                )
            checks.append("subject-unchanged")

            log = None
            if alias.get("keep_log") or result["exit"] != 0:
                log = attest.write_log(app.roots.state_root, subject, p.alias, result)

            evidence = []
            for name in p.evidence:
                path = Path(name).expanduser()
                if not path.is_absolute():
                    path = cwd / path
                try:
                    rel = path.resolve(strict=True).relative_to(root)
                except (OSError, ValueError) as e:
                    raise OpError(
                        "attest_outside", f"{name}: not a file inside {root}: {e}"
                    ) from e
                target = _at_subject(str(rel), subject, worktree)
                if not target.is_file():
                    raise OpError("attest_no_evidence", f"{name} is not at the subject")
                digest, _ = attest.hash_file(target)
                evidence.append({"path": str(rel), "sha256": digest})

            schema = None
            if alias.get("schema"):
                target = _at_subject(str(alias["schema"]), subject, worktree)
                if not target.is_file():
                    raise OpError(
                        "attest_schema", f"{alias['schema']} is not at the subject"
                    )
                digest, _ = attest.hash_file(target)
                schema = {"path": str(alias["schema"]), "sha256": digest}

            issued, expires = attest.now_stamp(p.expires_hours)
            body = {
                "kind": attest.KIND,
                "server": server,
                "key": {
                    "principal": server,
                    "fingerprint": fingerprint,
                    "namespace": attest.NAMESPACE,
                },
                "claim": p.alias,
                "subject": subject.data,
                "author": (
                    {"agent": author_agent, "session": author[0]} if author else None
                ),
                "issuer": {
                    "agent": agent,
                    "session": caller.log_id if caller.is_agent else None,
                },
                "verdict": p.verdict,
                "note": p.note,
                "result": {
                    "exit": result["exit"],
                    "duration_ms": result["duration_ms"],
                    "output_sha256": result["output_sha256"],
                    **({"log": log} if log else {}),
                    **({"timed_out": True} if result["timed_out"] else {}),
                },
                "evidence": evidence,
                "schema": schema,
                "checks": checks,
                "issued_at": issued,
                "expires_at": expires,
            }
            document, raw = attest.finalize(body)
            out = Path(p.out).expanduser() if p.out else cwd / "attestation.json"
            if not out.is_absolute():
                out = cwd / out
            out.parent.mkdir(parents=True, exist_ok=True)
            temp = out.with_name(f"{out.name}.{uuid.uuid4().hex[:8]}.tmp")
            temp.write_bytes(raw)
            try:
                signed = attest.sign(temp, key_file)
                temp.replace(out)
                signed.replace(out.with_name(out.name + ".sig"))
            finally:
                temp.unlink(missing_ok=True)
            signature = out.with_name(out.name + ".sig")
            return {
                "document": document,
                "path": str(out),
                "signature": str(signature),
                "public": attest.public_line(key_file, server),
                "fingerprint": fingerprint,
                "exit": result["exit"],
                "tail": result["tail"],
            }
        finally:
            if worktree is not None:
                attest.remove_worktree(root, worktree)
