"""Canvas script messages in the installed app's isolated browser runtime."""

import json
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .test_browser import browser, linked, spawn, turns_done  # noqa: F401
from .test_canvas_document_browser import capture, host_call

pytestmark = [pytest.mark.browser, pytest.mark.slow]

SCRIPT = """
const result = document.getElementById("result");
const send = document.getElementById("send");
const timer = document.getElementById("timer");
send.onclick = () => Promise.all([
  aegis.send({source: "click", active: false}),
  aegis.send({source: "second"}),
]).then((values) => { result.textContent = JSON.stringify(values); });
timer.onclick = () => setTimeout(async () => {
  result.textContent = JSON.stringify(await aegis.send({source: "timer"}));
}, 30);
document.getElementById("synthetic").onclick = () => {
  timer.dispatchEvent(new Event("click"));
};
"""


def test_script_delivery_and_controls_in_direct_and_linked_chromium(linked, browser):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    inbox = browser.new_page()
    desktop.goto(linked.beta.url)
    desktop.wait_for_selector("#a2[data-view=fleet]")
    publisher = spawn(desktop)
    inbox.goto(linked.beta.url)
    inbox.wait_for_selector("#a2[data-view=fleet]")
    destination = spawn(inbox)

    def mcp(turn, op, args):
        desktop.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        desktop.locator("#input").press("Enter")
        turns_done(desktop, turn)
        return desktop.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Script messages"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text(
        "<button id=send>Send twice</button> <button id=timer>Send later</button> "
        "<button id=synthetic>Simulate</button> <output id=result></output>"
    )
    Path(draft["paths"]["artifact.js"]).write_text(SCRIPT)
    mcp(2, "artifact_send", {"id": aid})

    def stage(window):
        return window.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def frame(window):
        return stage(window).frame_locator("iframe[data-canvas-frame]")

    def messages(window):
        return stage(window).locator(".canvas-messages")

    def result(window):
        return frame(window).locator("#result")

    phone.goto(f"{linked.alpha.url}#s=beta/{publisher}")
    for window in (desktop, phone):
        expect(messages(window).locator("summary")).to_contain_text("Manual")
        expect(stage(window)).to_have_attribute("data-revision", "1")
    messages(desktop).locator("summary").click()
    recipient_select = messages(desktop).get_by_label("Recipient")
    recipient_select.press("End")
    expect(recipient_select).to_have_value(destination)
    expected_recipient = recipient_select.locator("option:checked").inner_text()
    expect(messages(phone).locator("summary")).to_contain_text(expected_recipient)

    frame(desktop).locator("#send").click()
    expect(result(desktop)).to_contain_text("gesture_required")
    delivered, denied = json.loads(result(desktop).inner_text())
    assert delivered["status"] == "accepted" and denied["reason"] == "gesture_required"
    receipt = host_call(
        linked.beta,
        "canvas.runtime_message_receipt",
        {
            "log_id": publisher,
            "artifact_id": aid,
            "recipient": destination,
            "request_id": delivered["receipt"],
        },
    )["receipt"]
    assert receipt["recipient"] == destination and receipt["owner"] == publisher
    assert receipt["executing_revision"] == receipt["published_revision"] == 1
    expect(inbox.locator(".row.inbox .from")).to_contain_text(receipt["id"])
    print("Chromium receipt", receipt)
    for button in ("timer", "synthetic"):
        frame(desktop).locator("#" + button).click()
        expect(result(desktop)).to_have_text(
            '{"status":"rejected","reason":"gesture_required"}'
        )

    frame(desktop).locator("#send").press("Enter")
    confirm = messages(desktop).get_by_role("button", name="Send message", exact=True)
    expect(confirm).to_be_visible()
    confirm.click()
    expect(inbox.locator(".row.inbox")).to_have_count(2)

    messages(desktop).get_by_label("Script messaging").press("ArrowDown")
    expect(messages(phone).locator("summary")).to_contain_text("Automatic")
    stop = stage(phone).get_by_role("button", name="Stop automatic messages")
    stop.scroll_into_view_if_needed()
    expect(stop).to_be_in_viewport()
    capture(phone, "canvas-messaging-phone-automatic")
    frame(phone).locator("#timer").tap()
    expect(result(phone)).to_contain_text('"status":"accepted"')
    frame(desktop).locator("#timer").click()
    expect(result(desktop)).to_contain_text("rate_limited")
    stop.tap()
    expect(messages(desktop).locator("summary")).to_contain_text("Manual")
    messages(desktop).get_by_label("Script messaging").press("End")
    expect(messages(phone).locator("summary")).to_contain_text("Disabled")
    frame(desktop).locator("#send").press("Alt+Enter")
    assert "rate_limited" in result(desktop).inner_text()
    frame(desktop).locator("#send").click()
    expect(result(desktop)).to_contain_text("disabled")
    expect(inbox.locator(".row.inbox")).to_have_count(3)
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    capture(desktop, "canvas-messaging-desktop-disabled")

    linked.stop()
    linked.beta.start()
    assert (
        host_call(
            linked.beta,
            "canvas.runtime_message_receipt",
            {
                "log_id": publisher,
                "artifact_id": aid,
                "recipient": destination,
                "request_id": delivered["receipt"],
            },
        )["receipt"]
        == receipt
    )
