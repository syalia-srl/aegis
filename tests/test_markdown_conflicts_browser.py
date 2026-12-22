"""Interleave real browser writes with MCP publication at the websocket."""

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .test_artifact_autosave_browser import capture, click, create, replace, tool
from .test_artifact_bridge_browser import FORM, PROGRAM, STYLE, form
from .test_artifact_delivery_browser import read_revision
from .test_browser import browser, page, server, turns_done  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]
STATUS = ".markdown-stage [role=status]"


class Hold:
    """Hold one human request until the agent has published the competing revision."""

    def __init__(self, pg):
        self.op = None
        self.release = None
        self.calls = []
        self.lose_receipt = False
        self.receipt = None
        pg.route_web_socket("**/ws", self.route)

    def route(self, ws):
        upstream = ws.connect_to_server()
        sending = None

        def reply(raw):
            m = json.loads(raw)
            if (
                self.lose_receipt
                and m.get("t") == "reply"
                and m.get("id") == sending
                and "result" in m
            ):
                self.receipt = m["result"]
                self.lose_receipt = False
                return
            ws.send(raw)

        upstream.on_message(reply)

        def request(raw):
            nonlocal sending
            m = json.loads(raw)
            if m.get("t") == "call":
                self.calls.append(m)
                if m["op"] == "markdown.send":
                    sending = m["id"]
                if self.op and m["op"] == self.op:
                    self.release = lambda: upstream.send(raw)
                    self.op = None
                    return
            upstream.send(raw)

        ws.on_message(request)

    def resume(self):
        assert self.release
        self.release()
        self.release = None


def publish(pg, srv, aid, key, text, base=1):
    next(srv.root.rglob("artifact." + key)).write_text(text)
    assert f'"revision": {base + 1}' in tool(
        pg, "update", base + 2, id=aid, revision=base
    )


def test_update_mounted_card(server, page):  # noqa: F811
    aid = create(page, server, FORM, STYLE, PROGRAM)
    expect(form(page)).to_have_id("qty")
    publish(page, server, aid, "md", FORM.replace("qty", "price"))
    expect(page.locator(STATUS)).to_have_text("Saved r2")
    expect(form(page)).to_have_id("price")
    form(page).fill("4")
    expect(page.frame_locator(".markdown-run iframe").locator("output")).to_have_text(
        "4"
    )
    publish(page, server, aid, "md", FORM, 2)
    expect(page.locator(".markdown-decision")).to_contain_text('"qty": 4')
    expect(page.locator(".markdown-run iframe")).to_have_count(0)
    capture(page, "mounted-review")


def test_gesture_keeps_earlier_files_through_conflict(server, page):  # noqa: F811
    wire = Hold(page)
    aid = create(page, server, FORM, STYLE, PROGRAM)
    wire.op = "markdown.state"
    field = form(page)
    field.fill("4")
    field.press("Alt+Enter")
    page.wait_for_function(
        "() => Object.values(sessionStorage).some(v=>v.includes('nonce'))"
    )
    publish(page, server, aid, "css", STYLE + " p{}")
    expect(field).to_have_value("4")
    wire.resume()
    expect(page.locator(".markdown-conflict")).to_contain_text("p{}")
    click(page, "Source")
    replace(page, "md", FORM.replace("Cafe", "Later"))
    page.reload()
    expect(page.locator(".markdown-conflict")).to_contain_text("Later")
    wire.lose_receipt = True
    click(page, "Keep mine")
    turns_done(page, 4)
    assert wire.receipt["response"] == {"qty": 4}
    page.reload()
    expect(page.locator(STATUS)).to_have_text("Saved r4")
    msg = page.locator(".row.user", has_text=f"Markdown {aid}")
    expect(msg).to_have_count(1)
    expect(msg).to_contain_text('"qty": 4')
    calls = [c["params"] for c in wire.calls if c["op"] == "markdown.send"]
    assert len(calls) == 2 and calls[0] == calls[1] and calls[0]["revision"] == 3
    expect(msg).to_contain_text("revision 3")
    capture(page, "after-conflict")
    sent = read_revision(server, page, aid, 3, n=5)
    assert sent["md"] == FORM and sent["css"] == STYLE and sent["js"] == PROGRAM
    later = read_revision(server, page, aid, 4, n=6)
    assert later["md"] == FORM.replace("Cafe", "Later")
    if folder := os.environ.get("AEGIS_MD_SHOTS"):
        proof = dict(sent=sent, later=later, receipt=wire.receipt)
        (Path(folder) / "conflict-replay.json").write_text(json.dumps(proof, indent=2))


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("Apply my answers", "9"), ("Reuse answers", "4"), ("Reset answers", "2")],
)
def test_review_stale_answers(server, page, choice, expected):  # noqa: F811
    wire = Hold(page)
    aid = create(page, server, FORM, STYLE, PROGRAM)
    field = form(page)
    field.fill("4")
    expect(page.frame_locator(".markdown-run iframe").locator("output")).to_have_text(
        "4"
    )
    wire.op = "markdown.state"
    field.fill("9")
    publish(page, server, aid, "md", FORM.replace("qty", "price"))
    expect(field).to_have_value("9")
    wire.resume()
    expect(page.locator(".markdown-conflict")).to_contain_text("price")
    click(page, "Keep mine")
    decision = page.locator(".markdown-decision")
    expect(decision).to_contain_text('"qty": 9')
    page.reload()
    expect(decision).to_contain_text('"qty": 4')
    expect(decision).to_contain_text('"qty": 9')
    capture(page, "two-answers")
    wire.op = "markdown.state"
    page.get_by_role("button", name=choice, exact=True).evaluate(
        "b=>{b.click(); b.click()}"
    )
    expect(page.locator(STATUS)).to_have_text("Saving…")
    expect(decision).to_have_count(0)
    wire.resume()
    expect(form(page)).to_have_value(expected)
    page.reload()
    expect(form(page)).to_have_value(expected)
    expect(page.locator(".row.user")).to_have_count(3)
    assert (
        len(
            [
                m
                for m in wire.calls
                if m["op"] == "markdown.state" and m["params"].get("decision")
            ]
        )
        == 1
    )
    assert not any(m["op"] == "markdown.send" for m in wire.calls)


def test_focused_source_waits_for_explicit_refresh(server, page):  # noqa: F811
    aid = create(page, server, FORM, STYLE, PROGRAM)
    click(page, "Source")
    editor = page.locator(".markdown-stage .cm-content:visible")
    editor.click()
    other = page.context.browser.new_page(storage_state=page.context.storage_state())
    try:
        other.goto(page.url)
        expect(form(other)).to_have_id("qty")
        publish(other, server, aid, "md", FORM.replace("qty", "price"))
        expect(page.locator(STATUS)).to_contain_text("Published r2")
        expect(editor).to_contain_text("qty")
        click(page, "Load published")
        expect(form(page)).to_have_id("price")
        click(page, "Source")
        editor.press("Alt+Enter")
        expect(page.locator(STATUS)).to_have_text("Accepted")
        turns_done(page, 4)
        expect(page.locator(".row.user", has_text=f"Markdown {aid}")).to_have_count(1)
    finally:
        other.close()


def test_answer_change_requires_a_fresh_send(server, page):  # noqa: F811
    wire = Hold(page)
    aid = create(page, server, FORM, STYLE, PROGRAM)
    form(page).fill("4")
    expect(page.frame_locator(".markdown-run iframe").locator("output")).to_have_text(
        "4"
    )
    other = page.context.browser.new_page(storage_state=page.context.storage_state())
    try:
        other.goto(page.url)
        expect(form(other)).to_have_value("4")
        wire.op = "markdown.save"
        click(page, "Source")
        replace(page, "css", "p{}")
        click(page, "Send to Agent")
        form(other).fill("7")
        expect(
            other.frame_locator(".markdown-run iframe").locator("output")
        ).to_have_text("7")
        wire.resume()
        expect(page.locator(".markdown-conflict")).to_contain_text('"qty": 7')
        click(page, "Keep mine")
        expect(page.locator(STATUS)).to_contain_text("Content changed")
        page.reload()
        expect(page.locator(STATUS)).to_contain_text("Content changed")
        assert not any(m["op"] == "markdown.send" for m in wire.calls)
        click(page, "Discard send")
        expect(form(page)).to_have_value("7")
        click(page, "Send to Agent")
        expect(page.locator(STATUS)).to_have_text("Accepted")
        expect(page.locator(".row.user", has_text=f"Markdown {aid}")).to_contain_text(
            '"qty": 7'
        )
    finally:
        other.close()
