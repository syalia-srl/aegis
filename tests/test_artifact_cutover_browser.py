# ruff: noqa: F811
"""Run against the source tree or installed interpreters supplied by the release check."""

import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit
import pytest
from playwright.sync_api import expect
from .test_browser import (  # noqa: F401
    CONFIG,
    PICK,
    Server,
    _artifact,
    browser,
    page,
    spawn,
    turns_done,
)  # noqa: F401
from .test_artifact_autosave_browser import tool, click
from .test_artifact_bridge_browser import FORM, PROGRAM, STYLE, form

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def start(pg, srv):
    pg.goto(srv.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    return spawn(pg)


def candidate(root, claude):
    root.mkdir(exist_ok=True)
    (root / ".aegis.yaml").write_text(CONFIG)
    srv = Server(root, claude)
    if path := os.getenv("AEGIS_WHEEL_PYTHON"):
        srv.executable = path
    return srv


@pytest.mark.parametrize("width", [1440, 390])
def test_local_only(page, tmp_path, fake_claude, width):
    pg = page
    pg.set_viewport_size(dict(width=width, height=920))
    external = []

    def intercept(route):
        if urlsplit(route.request.url).hostname not in ("127.0.0.1", "localhost"):
            external.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    pg.route("**/*", intercept)
    srv = candidate(tmp_path, fake_claude).start()
    try:
        start(pg, srv)
        result = json.loads(tool(pg, "create", 1, title="Cafe").split("mcp ok: ")[1])
        aid = result["id"]
        assert result["revision"] == 0
        paths = result["paths"]
        for key, text in dict(md=FORM, css=STYLE, js=PROGRAM).items():
            Path(paths[key]).write_bytes(text.encode())
        n = 1
        for fields in ({}, {"markdown": "old", "revision": 0}):
            n += 1
            assert "Upgrade" in tool(pg, "send", n, id=aid, **fields)
            assert Path(paths["md"]).read_text() == FORM
            expect(pg.locator(".acard")).to_have_count(0)
        tool(pg, "send", n + 1, id=aid, revision=0)
        expect(form(pg)).to_have_value("2")
        form(pg).fill("4")
        click(pg, "Rich Edit")
        field = pg.locator(".markdown-stage .cm-content:visible")
        field.focus()
        pg.keyboard.press("Control+Home")
        pg.keyboard.press("End")
        pg.keyboard.insert_text(" report")
        expect(pg.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
        click(pg, "Interactive")
        expect(form(pg)).to_have_value("4")
        click(pg, "Send to Agent")
        turns_done(pg, n + 2)
        srv.stop()
        srv.start()
        pg.reload()
        expect(form(pg)).to_have_value("4")
        expect(pg.frame_locator(".markdown-run iframe").locator("h1")).to_have_text(
            "Cafe report"
        )
        msg = pg.locator(".row.user", has_text=f"Markdown {aid}")
        expect(msg).to_have_count(1)
        expect(msg).to_contain_text('"qty": 4')
        assert not external
    finally:
        srv.stop()


@pytest.mark.skipif(
    not os.getenv("AEGIS_ROLLBACK_PYTHON"), reason="requires previous wheel"
)
def test_rollback(page, tmp_path, fake_claude):
    root = tmp_path / "original"
    prior = os.environ["AEGIS_ROLLBACK_PYTHON"]
    srv = candidate(root, fake_claude)
    srv.executable = prior
    ids = []
    for historical in (True, False):
        srv.historical = historical
        srv.start()
        try:
            lid = start(page, srv)
            aid, _ = _artifact(page, srv, PICK, 0)
            ids.append((lid, aid))
            if not historical:
                page.get_by_label("Markdown block intro").fill("Saved before upgrade")
                tool(page, "read", 3, id=aid)
        finally:
            srv.stop()
    current = candidate(root, fake_claude).start()
    try:
        lid = start(page, current)
        draft = json.loads(
            tool(page, "create", 1, title="New", format="markdown").split("mcp ok: ")[1]
        )
        Path(draft["paths"]["md"]).write_bytes(b"# New\r\n")
        tool(page, "send", 2, id=draft["id"], revision=0)
        expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r1")
        for session, aid in ids:
            page.goto(current.url + f"#s={session}")
            expect(
                page.frame_locator(f"iframe[data-artifact={aid}]").locator("#st")
            ).to_have_text("{}")
        expect(page.get_by_label("Markdown block intro")).to_have_value(
            "Saved before upgrade"
        )
    finally:
        current.stop()
    copy = tmp_path / "copy"
    shutil.copytree(root, copy, symlinks=True)
    backup = Server(copy, fake_claude)
    backup.executable = prior
    backup.start()
    try:
        page.goto(backup.url + f"#s={lid}")
        expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r1")
        old_id, _ = _artifact(page, backup, PICK, 2)
        expect(
            page.locator(f".canvas-stage iframe[data-artifact={old_id}]")
        ).to_have_count(1)
        for session, aid in ids:
            page.goto(backup.url + f"#s={session}")
            expect(
                page.frame_locator(f"iframe[data-artifact={aid}]").locator("#st")
            ).to_have_text("{}")
        expect(page.get_by_label("Markdown block intro")).to_have_value(
            "Saved before upgrade"
        )
    finally:
        backup.stop()
    for path in (root / ".aegis/state/markdown").rglob("*.db"):
        assert path.read_bytes() == (copy / path.relative_to(root)).read_bytes()
