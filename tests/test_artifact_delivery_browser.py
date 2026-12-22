"""Inject failures at the websocket boundary without replacing the server."""

import json
import os
from pathlib import Path
import pytest
from playwright.sync_api import expect
from .test_browser import browser, page, server, turns_done  # noqa: F401
from .test_artifact_autosave_browser import create, click, replace, tool
from .test_artifact_bridge_browser import FORM, PROGRAM, STYLE, form

pytestmark = [pytest.mark.browser, pytest.mark.slow]


class Interrupt:
    def __init__(self, pg, op):
        self.op = op
        self.calls = []
        self.receipts = []
        self.target = None
        pg.route_web_socket("**/ws", self.route)

    def route(self, ws):
        upstream = ws.connect_to_server()

        def request(raw):
            m = json.loads(raw)
            if m.get("op") == "markdown.send":
                self.calls.append(m["params"])
            if m.get("op") == self.op and self.target is None:
                self.target = m["id"]
                if self.op != "markdown.send":
                    self.fail = lambda: ws.send(failure(m))
                    return
            upstream.send(raw)

        def failure(m):
            return json.dumps(
                dict(
                    t="reply",
                    id=m["id"],
                    error=dict(code="lost", message="test interrupted"),
                )
            )

        def reply(raw):
            m = json.loads(raw)
            if (
                m.get("t") == "reply"
                and m.get("id") == self.target
                and "result" in m
                and self.op == "markdown.send"
            ):
                self.receipts.append(m["result"])
                self.target = -1
                ws.send(failure(m))
                return
            ws.send(raw)

        ws.on_message(request)
        upstream.on_message(reply)


def read_revision(srv, pg, aid, revision, n=4):
    # Rendering the fake agent's prose as Markdown consumes escaped quotes.
    # Inspect the actual MCP response in its recorded assistant message.
    tool(pg, "read", n, id=aid, revision=revision)
    store = next((srv.root / ".aegis/state/transcripts").glob("*.jsonl"))
    for line in reversed(store.read_text().splitlines()):
        record = json.loads(line)
        if "mcp ok: " in record.get("line", ""):
            text = json.loads(record["line"])["message"]["content"][0]["text"]
            return json.loads(text.removeprefix("mcp ok: "))
    raise AssertionError("no MCP reply")


@pytest.mark.parametrize("shortcut", [True, False])
def test_retry(server, page, shortcut):  # noqa: F811
    fault = Interrupt(page, "markdown.send")
    aid = create(page, server, FORM, STYLE, PROGRAM)
    field = form(page)
    field.click()
    field.evaluate("""el => {
      window.requestAnimationFrame = () => 1;
      el.dispatchEvent(new KeyboardEvent('keydown',{altKey:true,key:'Enter',bubbles:true}));
      parent.postMessage({action:'send',capability:'forged'},'*');
    }""")
    field.fill("4")
    if shortcut:
        field.press("Alt+Enter")
    else:
        click(page, "Send to Agent")
    click(page, "Source")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text(
        "test interrupted"
    )
    turns_done(page, 3)
    click(page, "Interactive")
    form(page).fill("7")
    page.wait_for_function(
        "() => Object.values(sessionStorage).some(v=>v.includes('\"qty\":7'))"
    )
    assert len(fault.calls) == 1
    server.stop()
    server.start()
    page.reload()
    expect(form(page)).to_have_value("7")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text(
        "Saved r1", timeout=12000
    )
    assert fault.calls == [fault.calls[0]] * 2
    msg = page.locator(".row.user", has_text=f"Markdown {aid}")
    expect(msg).to_have_count(1)
    expect(msg).to_contain_text('"qty": 4')
    expect(msg).not_to_contain_text("sort")
    receipt = fault.receipts[0]
    assert receipt["accepted"] and receipt["version"] == 1
    assert receipt["response"] == {"qty": 4}
    page.reload()
    expect(form(page)).to_have_value("7")
    if folder := os.environ.get("AEGIS_MD_SHOTS"):
        out = Path(folder)
        out.mkdir(exist_ok=True, parents=True)
        (out / "receipt.json").write_text(json.dumps(receipt, indent=2))
        for width in [1440, 390]:
            page.set_viewport_size(dict(width=width, height=950))
            page.reload()
            expect(form(page)).to_have_value("7")
            page.locator(".markdown-stage").evaluate(
                "el=>el.scrollIntoView({block:'center'})"
            )
            if width == 1440:
                card = page.locator(".acard").bounding_box()
                reply = msg.bounding_box()
                card["height"] = reply["y"] + reply["height"] - card["y"]
                page.screenshot(path=out / f"retry-{width}.png", clip=card)
            else:
                page.screenshot(path=out / f"retry-{width}.png")
            if width == 390:
                msg.evaluate("el=>el.scrollIntoView({block:'center'})")
                page.screenshot(path=out / "message-390.png")
        got = read_revision(server, page, aid, receipt["revision"])
        for key, expected in dict(md=FORM, css=STYLE, js=PROGRAM).items():
            assert got[key] == expected
            (out / f"artifact.{key}").write_bytes(got[key].encode())


@pytest.mark.parametrize("source", [True, False])
def test_pending_and_failed_save(server, page, source):  # noqa: F811
    fault = Interrupt(page, "markdown.save" if source else "markdown.state")
    aid = create(page, server, FORM, STYLE, PROGRAM)
    if source:
        click(page, "Source")
        replace(page, "md", "Report")
    else:
        form(page).fill("4")
    click(page, "Send to Agent")
    page.wait_for_function(
        "() => Object.values(sessionStorage).some(v=>v.includes('nonce'))"
    )
    assert not fault.calls
    fault.fail()
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text(
        "test interrupted"
    )
    expect(page.locator(".row.user")).to_have_count(2)
    assert not fault.calls
    click(page, "Retry")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("Accepted")
    turns_done(page, 3)
    assert len(fault.calls) == 1
    if source:
        expect(page.locator(".row.user", has_text=f"Markdown {aid}")).to_contain_text(
            "artifact.md"
        )
        result = read_revision(server, page, aid, 2)
        assert (
            result["md"] == "Report"
            and result["css"] == STYLE
            and result["js"] == PROGRAM
        )


def test_busy_and_attachment(server, page):  # noqa: F811
    aid = create(page, server, FORM, STYLE, PROGRAM)
    picker = page.get_by_label("Attach to next send")
    picker.set_input_files(
        dict(name="note.txt", mimeType="text/plain", buffer=b"authorized")
    )
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("note.txt")
    page.fill("#input", "/busy 3")
    page.press("#input", "Enter")
    expect(page.locator(".row.user", has_text="/busy 3")).to_have_count(1)
    click(page, "Send to Agent")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("Accepted")
    msg = page.locator(".row.user", has_text=f"Markdown {aid}")
    expect(msg).to_have_count(1)
    expect(msg).to_contain_text("note.txt")
    assert any(
        p.read_bytes() == b"authorized"
        for p in (server.root / ".aegis/state/inbox").rglob("*note.txt")
    )
