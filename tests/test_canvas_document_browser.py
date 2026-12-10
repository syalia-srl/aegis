"""Canvas through a real browser, server, and fake harness MCP."""

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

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
    capture(page, "canvas-phone")
    outro.press("Alt+Enter")
    expect(stage.get_by_role("status")).to_have_text("Accepted")
    turns_done(page, 2)
    page.reload()
    expect(intro).to_have_value("# Scores\n\n- Review")
    expect(outro).to_have_value(code)


def test_forged_iframe_send_cannot_start_a_human_turn(server, page):  # noqa: F811
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(
        page,
        server,
        (
            '<button id="forge">Forge</button><iframe srcdoc="<p>Nested</p>"></iframe>',
            """forge.onclick = () => {
                aegis.emit("fake", {filter: "forged"});
                parent.postMessage({jsonrpc: "2.0", method: "canvas/send"}, "*");
                parent.postMessage({jsonrpc: "2.0", method: "canvas/shortcut"}, "*");
            };""",
        ),
        0,
    )
    frame = page.frame_locator(f"iframe[data-artifact={aid}]")
    frame.locator("#forge").click()
    stage = page.locator(".canvas-stage")
    expect(stage.get_by_role("status")).to_contain_text("Focus the Canvas editor")
    assert page.locator(".row").filter(has_text=f"Canvas {aid}, revision").count() == 0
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
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page)
    aid, _ = _artifact(page, server, ("<div>Component</div>", ""), 0)
    outro = page.get_by_role("textbox", name="Markdown block outro")
    outro.fill("alpha beta gamma")
    other = browser.new_page()
    try:
        other.goto(f"{server.url}#s={sid}")
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "alpha beta gamma"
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
        assert outro.evaluate("el => document.activeElement === el")
        assert outro.evaluate("el => [el.selectionStart, el.selectionEnd]") == [6, 10]
        outro.press("X")
        expect(outro).to_have_value("alpha X gamma")
        expect(other.get_by_role("textbox", name="Markdown block outro")).to_have_value(
            "alpha X gamma"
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
