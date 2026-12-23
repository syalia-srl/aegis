"""Markdown cards via a real session, fake Claude and the real MCP endpoint."""

import json
import os
from pathlib import Path
import pytest
from playwright.sync_api import expect
from .test_browser import browser, page, server, spawn, turns_done  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def capture(pg, name):
    if folder := os.environ.get("AEGIS_MD_SHOTS"):
        pg.locator(".markdown-stage").evaluate(
            "el=>el.scrollIntoView({block:'center'})"
        )
        pg.locator(".acard").screenshot(path=Path(folder) / f"{name}.png")


def tool(pg, name, n, **args):
    pg.fill("#input", f"/mcp artifact_{name} {json.dumps(args)}")
    pg.press("#input", "Enter")
    turns_done(pg, n)
    return pg.locator(".row.prose .md").last.text_content()


def create(pg, srv, md="# Report", css="", js=""):
    pg.goto(srv.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg)
    draft = json.loads(
        tool(pg, "create", 1, title="Report", format="markdown").split("mcp ok: ")[1]
    )
    for key, text in dict(md=md, css=css, js=js).items():
        Path(draft["paths"][key]).write_bytes(text.encode())
    tool(pg, "send", 2, id=draft["id"], revision=0)
    expect(pg.locator(".markdown-stage [role=status]")).to_contain_text(
        "Saved r1", timeout=6000
    )
    return draft["id"]


def click(pg, label):
    pg.locator(".markdown-stage").get_by_role("button", name=label, exact=True).click(
        timeout=4000
    )


def replace(pg, key, text):
    click(pg, "artifact." + key)
    field = pg.locator(".markdown-stage .cm-content:visible")
    field.click()
    pg.keyboard.press("Control+a")
    pg.keyboard.insert_text(text)


def test_autosave(server, page):  # noqa: F811
    aid = create(page, server)
    click(page, "Source")
    for k, v in dict(md="Report", css="p{}", js="void 0").items():
        replace(page, k, v)
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r4")
    page.reload()
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r4")
    expect(page.locator(".row.user")).to_have_count(2)
    result = json.loads(tool(page, "read", 3, id=aid).split("mcp ok: ")[1])
    assert result == dict(
        id=aid,
        title="Report",
        closed=False,
        revision=4,
        md="Report",
        css="p{}",
        js="void 0",
    )
    assert not page.errors


def test_stale_draft_survives_reload(server, page):  # noqa: F811
    create(page, server)
    other = page.context.browser.new_page(storage_state=page.context.storage_state())
    other.goto(page.url)
    click(other, "Source")
    click(page, "Source")
    replace(page, "md", "First")
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
    replace(other, "md", "Second")
    for _ in range(2):
        expect(other.locator(".markdown-conflict")).to_contain_text("First")
        expect(other.locator(".markdown-conflict")).to_contain_text("Second")
        other.reload()
    expect(other.locator(".markdown-conflict")).to_contain_text("Second")
    capture(other, "conflict")
    click(other, "Keep mine")
    expect(other.locator(".markdown-stage [role=status]")).to_have_text("Saved r3")
    other.close()


def test_disconnect(server, page):  # noqa: F811
    create(page, server)
    click(page, "Source")
    page.evaluate("""() => {
      const send = WebSocket.prototype.send;
      WebSocket.prototype.send = function(data) {
        if (String(data).includes("markdown.save")) return this.close();
        send.call(this,data);
      };
    }""")
    replace(page, "md", "Offline")
    page.wait_for_function(
        "() => Object.values(sessionStorage).some(v => v.includes('Offline'))"
    )
    page.reload()
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
    expect(page.frame_locator(".markdown-run iframe").locator("body")).to_contain_text(
        "Offline"
    )
