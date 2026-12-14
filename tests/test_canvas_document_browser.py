"""Canvas through a real browser, server, and fake harness MCP."""

import json
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from websockets.sync.client import connect

from aegis.links import PROTO

from .test_browser import (  # noqa: F401
    _artifact,
    browser,
    page,
    server,
    spawn,
    turns_done,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def capture(pg, name):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        pg.screenshot(path=Path(folder) / f"{name}.png")


def test_table_canvas_saves_markdown_on_phone_and_sends_from_the_host(server, page):  # noqa: F811
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    params = json.dumps({"title": "Scores", "columns": ["Name"], "rows": [["Ada"]]})
    page.locator("#input").fill(f"/mcp table_send {params}")
    page.locator("#input").press("Enter")
    turns_done(page, 1)
    stage = page.locator(".canvas-stage")
    intro = stage.get_by_role("textbox", name="Markdown block intro")
    outro = stage.get_by_role("textbox", name="Markdown block outro")
    intro.fill("# Scores\n\n- Review")
    code = "Next\n\n```python\nprint(12)\n```"
    outro.fill(code)
    expect(stage.locator(".canvas-preview h1")).to_have_text("Scores")
    expect(stage.locator(".canvas-preview pre")).to_contain_text("print(12)")
    expect(stage.get_by_role("button", name="Send to Agent")).to_be_in_viewport()
    capture(page, "canvas-phone")
    outro.press("Alt+Enter")
    expect(stage.get_by_role("status")).to_have_text("Accepted")
    turns_done(page, 2)
    page.reload()
    expect(intro).to_have_value("# Scores\n\n- Review")
    expect(outro).to_have_value(code)


def test_v5_card_and_manifest_survive_a_serve_process_restart(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp_call(turn, name, args):
        page.locator("#input").fill(f"/mcp {name} {json.dumps(args)}")
        page.locator("#input").press("Enter")
        turns_done(page, turn)

    mcp_call(1, "artifact_create", {"title": "Restart"})
    line = page.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(line.removeprefix("mcp ok: "))
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text("# Before\n", encoding="utf-8")
    Path(draft["paths"]["artifact.js"]).write_text(
        "parent.postMessage({type: 'legacy-artifact'}, '*');", encoding="utf-8"
    )
    mcp_call(2, "artifact_send", {"id": aid, "dock": "right"})
    expect(page.locator(f'.pane[data-pane="{aid}"] .stage')).to_have_attribute(
        "data-mode", "interact"
    )
    expect(page.locator(f'.pane[data-pane="{aid}"] iframe')).to_have_count(0)
    preview = page.locator(f'.row[data-id="{aid}"] .acard .view')
    preview.click()
    expect(page.locator(f'.pane[data-pane="{aid}"].flash')).to_be_visible()
    page.locator(f'.pane[data-pane="{aid}"] .undock').click()
    expect(page.locator(f'.pane[data-pane="{aid}"]')).to_have_count(0)
    preview.click()
    expect(page.locator("#viewer .stage")).to_have_attribute("data-mode", "interact")
    expect(page.locator("#viewer iframe")).to_have_count(0)

    capture(page, "v5-viewer-restart")
    address = {"log_id": lid, "artifact_id": aid}
    patch = {
        **address,
        "base": 1,
        "request_id": str(uuid4()),
        "patches": [
            {"file": "artifact.md", "start_byte": 2, "end_byte": 8, "text": "After"}
        ],
    }

    def call(op, params):
        token = (server.root / ".aegis" / "state" / "token").read_text().strip()
        origin = f"http://127.0.0.1:{server.port}"
        with connect(f"ws://127.0.0.1:{server.port}/ws", origin=origin) as ws:
            ws.send(json.dumps({"t": "hello", "token": token, "proto": PROTO}))
            ws.recv(timeout=10)
            ws.send(json.dumps({"t": "call", "id": 1, "op": op, "params": params}))
            while True:
                answer = json.loads(ws.recv(timeout=10))
                if answer.get("t") == "reply" and answer.get("id") == 1:
                    assert "error" not in answer, answer
                    return answer["result"]

    origin = "https://synthetic.invalid"
    view = {**address, "view_id": str(uuid4())}
    running = call("canvas.runtime_mount", view)
    assert running["executing_revision"] == 1
    assert running["network_origins"] == []
    assert call(
        "canvas.runtime_grant", {**address, "origin": origin, "enabled": True}
    ) == {"origins": [origin]}
    assert call("canvas.source_edit", patch)["revision"] == 2
    old_pid = server.proc.pid
    server.stop()
    server.start()
    assert server.proc.pid != old_pid
    current_mount = call("canvas.runtime_mount", view)
    assert (
        current_mount["executing_revision"] == current_mount["published_revision"] == 2
    )
    assert current_mount["mount_id"] != running["mount_id"]
    assert current_mount["network_origins"] == [origin]
    latest = call("canvas.source_read", address)
    assert latest["files"]["artifact.md"] == "# After\n"
    assert (
        latest["revision"] == 2 and latest["history"][-1]["author"]["kind"] == "person"
    )
    assert call("canvas.source_edit", patch)["revision"] == 2
    print(
        json.dumps(
            {
                "before_pid": old_pid,
                "after_pid": server.proc.pid,
                "published_revision": latest["revision"],
                "digests": latest["digests"],
            }
        )
    )


def test_forged_iframe_send_cannot_start_a_human_turn(server, page):  # noqa: F811
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(
        page,
        server,
        (
            '<button id="forge">Forge</button>'
            '<iframe sandbox="allow-scripts" srcdoc="<input aria-label=Nested>"></iframe>',
            """forge.onclick = () => {
                aegis.emit("fake", {filter: "forged"});
                parent.postMessage({jsonrpc: "2.0", method: "canvas/send"}, "*");
                parent.postMessage({jsonrpc: "2.0", method: "canvas/shortcut"}, "*");
                const capability = "a".repeat(48);
                for (const method of ["canvas/keyboard-ready", "canvas/keyboard"]) {
                    parent.postMessage({jsonrpc: "2.0", method, capability}, "*");
                }
                forge.dispatchEvent(new KeyboardEvent("keydown", {
                    key: "Enter", altKey: true, bubbles: true,
                }));
                parent.postMessage("forgery delivered", "*");
            };""",
        ),
        0,
    )
    frame = page.frame_locator(f"iframe[data-artifact={aid}]")
    page.evaluate("""() => window.addEventListener("message", event => {
        if (typeof event.data === "string" && event.data.endsWith("forgery delivered")) {
            document.body.dataset.forgery = event.data;
        }
    })""")
    frame.locator("#forge").click()
    stage = page.locator(".canvas-stage")
    expect(page.locator("body")).to_have_attribute("data-forgery", "forgery delivered")
    nested = frame.frame_locator("iframe").get_by_role("textbox", name="Nested")
    nested.click()
    expect(nested).to_be_focused()
    expect(frame.locator("iframe")).to_be_focused()
    # The nested keyboard event does not reach either ancestor document.
    nested.evaluate("""node => node.addEventListener("keydown", event => {
        if (event.altKey && event.key === "Enter") node.value = String(event.isTrusted);
    })""")
    frame.locator(
        "body"
    ).evaluate("""body => window.addEventListener("keydown", event => {
        if (event.altKey && event.key === "Enter") body.dataset.chord = "seen";
    })""")
    page.evaluate("""() => {
        const button = document.createElement("button");
        button.accessKey = "Enter";
        button.onclick = () => { document.body.dataset.accessKey = "seen"; };
        document.body.append(button);
        window.addEventListener("keydown", event => {
            if (event.altKey && event.key === "Enter") document.body.dataset.chord = "seen";
        }, true);
    }""")
    page.keyboard.press("Alt+Enter")
    expect(nested).to_have_value("true")
    assert page.locator("body").get_attribute("data-access-key") is None
    assert page.locator("body").get_attribute("data-chord") is None
    assert frame.locator("iframe").evaluate("node => node.contentDocument === null")
    assert frame.locator("body").get_attribute("data-chord") is None
    message = page.locator(".row.user", has_text=f"Canvas {aid}, revision")
    expect(message).to_have_count(0)
    frame.locator("body").evaluate("""() => {
        const html = `<button id="again">Try again</button><script>
            again.onclick = () => {
                const capability = "b".repeat(48);
                for (const method of ["canvas/keyboard-ready", "canvas/keyboard"]) {
                    parent.postMessage({jsonrpc: "2.0", method, capability}, "*");
                }
                parent.postMessage("navigation forgery delivered", "*");
            };
        </script>`;
        location.href = "data:text/html," + encodeURIComponent(html);
    }""")
    frame.locator("#again").click()
    expect(page.locator("body")).to_have_attribute(
        "data-forgery", "navigation forgery delivered"
    )
    expect(message).to_have_count(0)
    stage.get_by_role("button", name="Annotate component").click()
    stage.get_by_role("button", name="Mark a region of the component").press("Enter")
    stage.get_by_role("textbox", name="Anchored comment in Markdown").fill(
        "**Explain** the plot."
    )
    capture(page, "canvas-desktop")
    stage.get_by_role("button", name="Send to Agent").click()
    expect(stage.get_by_role("status")).to_have_text("Accepted")
    turns_done(page, 3)


def test_remote_insert_keeps_the_later_selection_and_focus(server, page, browser):  # noqa: F811
    dropped = []

    def route(ws):
        upstream = ws.connect_to_server()

        def reply(raw):
            message = json.loads(raw)
            if (
                not dropped
                and message.get("t") == "patch"
                and '"canvas_revision": 2' in json.dumps(message.get("ops"))
            ):
                dropped.append(True)
            else:
                ws.send(raw)

        upstream.on_message(reply)

    page.route_web_socket("**/ws", route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(page, server, ("<div>Component</div>", ""), 0)
    outro = page.get_by_role("textbox", name="Markdown block outro")
    outro.fill("alpha beta gamma")
    other = browser.new_page(storage_state=page.context.storage_state())
    try:
        other.goto(page.url)
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "alpha beta gamma", timeout=15000
        )
        outro.focus()
        outro.evaluate("el => el.setSelectionRange(6, 10)")
        args = {
            "id": aid,
            "revision": 1,
            "edit": {
                "kind": "insert",
                "block": "intro",
                "text": "```python\nprint(12)\n```",
            },
        }
        other.locator("#input").fill(f"/mcp artifact_update {json.dumps(args)}")
        other.locator("#input").press("Enter")
        expect(page.locator(".canvas-preview pre")).to_contain_text("print(12)")
        assert dropped, "the revision notification was intercepted"
        assert outro.evaluate("el => document.activeElement === el")
        assert outro.evaluate("el => [el.selectionStart, el.selectionEnd]") == [6, 10]
        outro.press("X")
        expect(outro).to_have_value("alpha X gamma")
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "alpha X gamma"
        )
        page.bring_to_front()
        outro.focus()
        outro.evaluate("el => el.setSelectionRange(el.value.length, el.value.length)")
        input_protocol = page.context.new_cdp_session(page)
        input_protocol.send(
            "Input.imeSetComposition",
            {"text": "日", "selectionStart": 1, "selectionEnd": 1},
        )
        expect(outro).to_have_value("alpha X gamma日")
        args = {
            "id": aid,
            "revision": 3,
            "edit": {
                "kind": "text",
                "block": "outro",
                "start": 0,
                "end": 5,
                "text": "beta",
            },
        }
        # Dispatch on the background tab without transferring the browser's
        # active focus away from the real IME composition.
        other.locator("#input").evaluate(
            """(element, prompt) => {
              element.value = prompt;
              element.dispatchEvent(new Event("input", {bubbles: true}));
              element.dispatchEvent(new KeyboardEvent("keydown", {
                key: "Enter", bubbles: true, cancelable: true,
              }));
            }""",
            f"/mcp artifact_update {json.dumps(args)}",
        )
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "beta X gamma"
        )
        expect(outro).to_have_value("alpha X gamma日")
        input_protocol.send("Input.insertText", {"text": "日"})
        expect(outro).to_have_value("beta X gamma日")
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "beta X gamma日"
        )
    finally:
        other.close()


def test_file_send_keeps_html_presentation_controls(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    deck = server.root / "deck.html"
    deck.write_text(
        "<button onclick=\"this.textContent='Next slide'\">First slide</button>"
    )
    args = json.dumps({"paths": [str(deck)]})
    page.locator("#input").fill(f"/mcp file_send {args}")
    page.locator("#input").press("Enter")
    turns_done(page, 1)
    frame = page.frame_locator(".row.file iframe")
    frame.get_by_role("button", name="First slide").click()
    expect(frame.get_by_role("button", name="Next slide")).to_be_visible()
    assert page.get_by_role("button", name="Send to Agent").count() == 0


def test_reconnect_retries_a_captured_send_once(server, page):  # noqa: F811
    first = {}
    retries = []

    def route(ws):
        upstream = ws.connect_to_server()

        def request(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.send":
                params = message["params"]
                if not first:
                    first.update(id=message["id"], params=params, socket=ws)
                else:
                    retries.append(params)
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if (
                first.get("socket") is ws
                and message.get("t") == "reply"
                and message.get("id") == first.get("id")
            ):
                first["dropped"] = True
                return
            ws.send(raw)

        ws.on_message(request)
        upstream.on_message(reply)

    page.route_web_socket("**/ws", route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(page, server, ("<div>Component</div>", ""), 0)
    outro = page.get_by_role("textbox", name="Markdown block outro")
    outro.fill("Send this revision")
    stage = page.locator(".canvas-stage")
    stage.get_by_role("button", name="Send to Agent").click()
    message = page.locator(".row.user", has_text=f"Canvas {aid}, revision")
    expect(message).to_have_count(1)
    outro.fill("Later typing stays pending")
    assert first["dropped"]
    first["socket"].close(code=1011)
    expect(stage.get_by_role("status")).to_have_text("Accepted", timeout=15000)
    assert retries and retries[0] == first["params"]
    expect(message).to_have_count(1)
    expect(message).to_contain_text("Send this revision")
    expect(message).not_to_contain_text("Later typing")
    page.reload()
    expect(outro).to_have_value("Later typing stays pending")
    expect(message).to_have_count(1)


def test_chart_filter_and_caption_send_from_focused_component(server, page):  # noqa: F811
    sends = []

    def request(raw):
        message = json.loads(raw)
        if message.get("op") == "canvas.send":
            sends.append(message["params"])

    page.on("websocket", lambda ws: ws.on("framesent", request))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(
        page,
        server,
        (
            '<script>window.addEventListener("keydown", event => {'
            'if (event.altKey && event.key === "Enter") event.stopImmediatePropagation();'
            "}, true);</script>"
            '<figure><figcaption id="caption">Initial caption</figcaption>'
            '<select id="filter"><option>All</option><option>First</option>'
            '<option>Last</option></select><button id="bar">Bar A</button></figure>',
            """filter.onchange = () => aegis.state({filter: filter.value});
               aegis.onState((state) => { filter.value = state.filter || "All"; });""",
        ),
        0,
    )
    frame = page.frame_locator(f"iframe[data-artifact={aid}]")
    stage = page.locator(".canvas-stage")
    frame.locator("#filter").select_option("First")
    stage.get_by_role("textbox", name="Markdown block caption").fill("Revised caption")
    expect(frame.locator("#caption")).to_have_text("Revised caption")
    caption_block = stage.get_by_role(
        "textbox",
        name="Markdown block caption",
    ).locator("xpath=..")
    caption_block.get_by_role("button", name="Insert Markdown below").click()
    inserted = stage.get_by_role(
        "textbox", name=re.compile(r"^Markdown block [a-f0-9-]{36}$")
    )
    inserted.fill("**Between caption and chart**")
    expect(frame.locator("#caption + div strong")).to_have_text(
        "Between caption and chart"
    )
    stage.get_by_role("button", name="Annotate component").click()
    stage.get_by_role("button", name="Mark a region of the component").press("Enter")
    note = stage.get_by_role("textbox", name="Anchored comment in Markdown")
    note.fill("What explains **Bar A**?")
    message = page.locator(".row.user", has_text=f"Canvas {aid}, revision")
    expect(message).to_have_count(0)
    control = frame.locator("#filter")
    control.focus()
    expect(control).to_be_focused()
    expect(page.locator(f"iframe[data-artifact={aid}]")).to_be_focused()
    # Exercise the ordering when the browser paints only after the send chord.
    control.evaluate("""() => {
        const frame = window.requestAnimationFrame.bind(window);
        window.requestAnimationFrame = (cb) => {
            window.addEventListener("keyup", function release(e) {
                if (e.key !== "Alt") return;
                window.removeEventListener("keyup", release);
                frame(cb);
            });
            return 1;
        };
        window.addEventListener("keyup", (e) => {
            if (e.key === "Alt") window.requestAnimationFrame = frame;
        });
    }""")
    page.keyboard.press("End")  # Native select change immediately before the chord.
    page.keyboard.down("Alt")
    page.keyboard.down("Enter")
    page.keyboard.down("Enter")  # Chromium marks the second keydown as a repeat.
    page.keyboard.up("Enter")
    page.keyboard.up("Alt")
    expect(stage.get_by_role("status")).to_have_text("Accepted")
    expect(control).to_be_focused()
    capture(page, "canvas-focused-shortcut-desktop")
    expect(message).to_have_count(1)
    expect(message).to_contain_text("Last")
    expect(message).not_to_contain_text("First")
    expect(message).to_contain_text("Revised caption")
    expect(message).to_contain_text("Bar A")
    turns_done(page, 3)
    assert len(sends) == 1
    frame.locator("#filter").select_option("First")
    note.fill("A later edit")
    expect(stage.locator(".canvas-comment-row")).to_contain_text("A later edit")
    expect(message).not_to_contain_text("A later edit")
    expect(message).to_have_count(1)

    created = page.locator(".row.prose .md", has_text='"path"').first.text_content()
    draft = Path(re.search(r'"path": "([^"]+)"', created)[1])
    draft.write_text(
        draft.read_text().replace('<button id="bar">Bar A</button>', "New plot")
    )
    update = json.dumps({"id": aid, "resend": True})
    page.locator("#input").fill(f"/mcp artifact_update {update}")
    page.locator("#input").press("Enter")
    expect(frame.get_by_text("New plot")).to_be_visible(timeout=15000)
    expect(stage.locator(".canvas-comment-row")).to_contain_text("A later edit")
    page.set_viewport_size({"width": 390, "height": 844})
    frame.locator("#filter").focus()
    page.keyboard.press("Alt+Enter")
    expect(message).to_have_count(2)
    expect(stage.get_by_role("status")).to_have_text("Accepted")
    expect(control).to_be_focused()
    capture(page, "canvas-focused-shortcut-phone")
    assert len(sends) == 2
