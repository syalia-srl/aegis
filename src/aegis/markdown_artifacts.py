"""Immutable three-file snapshots. Only the server opens the database.

A session owns the card. The draft paths are the agent's working copy and
are never populated from a read, nor overwritten by a browser autosave.
"""

import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path
from pydantic import BaseModel, Field

from . import artifacts
from .ops import OpError

FILES = ("md", "css", "js")
LIMIT = 256 * 1024


class Ref(BaseModel, extra="forbid"):
    log_id: str
    artifact_id: str


class Save(Ref):
    revision: int = Field(ge=1)
    md: str
    css: str
    js: str


def draft(session, a):
    directory = artifacts.draft_dir(session.drafts, a.id)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key in FILES:
        path = directory / f"artifact.{key}"
        path.touch()
        paths[key] = str(path)
    return dict(id=a.id, title=a.title, revision=0, paths=paths)


def path_for(session, a):
    return session.state_root / "markdown" / session.log_id / f"{a.id}.db"


@contextmanager
def database(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sources
            (revision INTEGER PRIMARY KEY, md TEXT, css TEXT, js TEXT, author TEXT)""")
        yield db


def snapshot(db, a, revision=None):
    row = db.execute(
        "SELECT revision,md,css,js FROM sources WHERE ? IS NULL OR revision=? ORDER BY revision DESC LIMIT 1",
        (revision, revision),
    ).fetchone()
    if not row:
        raise OpError("bad_revision", "No such published revision")
    return dict(
        id=a.id,
        title=a.title,
        closed=a.status == "closed",
        revision=row[0],
        md=row[1],
        css=row[2],
        js=row[3],
    )


def publish(session, a, base, files=None):
    if base is None:
        raise OpError("bad_revision", "Specify the Markdown base revision")
    author = "person" if files is not None else "agent"
    if files is None:
        directory = artifacts.draft_dir(session.drafts, a.id)
        files = {}
        for key in FILES:
            path = directory / f"artifact.{key}"
            try:
                if not path.is_file() or path.is_symlink():
                    raise OpError("bad_file", f"Expected a regular file: {path.name}")
                with path.open("rb") as f:
                    files[key] = f.read(LIMIT + 1).decode()
            except (OSError, UnicodeError) as e:
                raise OpError("unreadable", f"Cannot read {path.name} as UTF-8") from e
    if sum(len(files[k].encode()) for k in FILES) > LIMIT:
        raise OpError("too_large", "Sources must fit in 256 KiB together")
    with database(path_for(session, a)) as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT coalesce(max(revision),0) FROM sources"
        ).fetchone()[0]
        if current != base:
            return dict(error="conflict", base=base, current=current)
        db.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?)",
            (base + 1, *[files[k] for k in FILES], author),
        )
    if a.status == "draft":
        session.artifacts.land(a, "", "artifact.md", a.caption, None)
    return dict(id=a.id, revision=base + 1)


def resolve(app, p):
    session = app.sessions.open(p.log_id)
    try:
        a = session.artifacts.live(p.artifact_id)
    except artifacts.ArtifactError as e:
        raise OpError(e.code, e.message) from e
    if not a.markdown:
        raise OpError("bad_format", "Expected a Markdown artifact")
    return session, a


def register(app):
    @app.registry.op("markdown.read", Ref, names=(("log_id", "session"),))
    async def read(p: Ref, caller):
        session, a = resolve(app, p)
        with database(path_for(session, a)) as db:
            return snapshot(db, a)

    @app.registry.op("markdown.save", Save, names=(("log_id", "session"),))
    async def save(p: Save, caller):
        session, a = resolve(app, p)
        return publish(session, a, p.revision, p.model_dump(include=set(FILES)))
