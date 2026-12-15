"""Canvas script messages in the installed app's isolated browser runtime."""

import json
from pathlib import Path
from uuid import uuid4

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
        expect(messages(window).locator("summary")).to_contain_text(
            "Manual", timeout=15000
        )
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
    human = inbox.locator(".row.inbox").filter(has_text="canvas-human:")
    expect(human).to_have_count(1)
    frame(phone).locator("#send").press("Alt+Enter")
    expect(human).to_have_count(2)
    expect(inbox.locator(".row.inbox")).to_have_count(5)
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    print("Human notices through direct and linked views", human.all_text_contents())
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


def test_d3_automatic_renewal_follows_executing_behavior(linked, browser):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    inbox = browser.new_page()
    for window in (desktop, inbox):
        window.goto(linked.beta.url, wait_until="commit")
        window.wait_for_selector("#a2[data-view=fleet]")
    publisher, destination = spawn(desktop), spawn(inbox)

    def mcp(turn, op, args):
        desktop.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        desktop.locator("#input").press("Enter")
        turns_done(desktop, turn)
        reply = desktop.locator(".row.prose .md").last.text_content().strip()
        assert reply.startswith("mcp ok: "), reply
        return reply.removeprefix("mcp ok: ")

    draft = json.loads(mcp(1, "artifact_create", {"title": "Behavior renewal"}))
    aid = draft["id"]
    markup = (
        "A synthetic document.\n\n"
        "<button id=send>Send twice</button> <button id=timer>Send later</button> "
        "<button id=synthetic>Simulate</button> <output id=result></output>"
    )
    Path(draft["paths"]["artifact.md"]).write_text(markup)
    Path(draft["paths"]["artifact.js"]).write_text(SCRIPT)
    mcp(2, "artifact_send", {"id": aid})

    def host(op, **params):
        return host_call(
            linked.beta, op, {"log_id": publisher, "artifact_id": aid, **params}
        )

    def edit(base, suffix, old, new):
        assert (
            host(
                "canvas.source_edit",
                base=base,
                request_id=str(uuid4()),
                patches=[
                    {
                        "file": "artifact." + suffix,
                        "start_byte": 0,
                        "end_byte": len(old.encode()),
                        "text": new,
                    }
                ],
            )["revision"]
            == base + 1
        )

    def stage(window):
        return window.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def frame(window):
        return stage(window).frame_locator("iframe[data-canvas-frame]")

    def settings(window):
        return stage(window).locator(".canvas-messages")

    def mode(window, text):
        expect(settings(window).locator("summary")).to_contain_text(text)

    def permission(value):
        control = settings(desktop).get_by_label("Script messaging")
        control.press({"automatic": "ArrowDown", "disabled": "End"}[value])
        expect(control).to_have_value(value)
        mode(desktop, value.title())

    def identity(window, running, published):
        expect(stage(window)).to_have_attribute("data-revision", str(running))
        expect(stage(window)).to_have_attribute(
            "data-published-revision", str(published)
        )

    def reveal_card(window, revision):
        # Opening a session follows its latest transcript entry. Scroll back
        # to the artifact before checking that Interact starts on its own.
        stage(window).scroll_into_view_if_needed()
        expect(stage(window)).to_be_in_viewport()
        identity(window, revision, revision)

    def click_send(window, button, expected):
        result = frame(window).locator("#result")
        # Clear the last response so repeated rejections must come from a new call.
        result.evaluate("(node) => { node.textContent = ''; }")
        frame(window).locator("#" + button).click()
        expect(result).to_contain_text(expected)
        return json.loads(result.inner_text())

    def reload(window, revision):
        stage(window).get_by_role("button", name="Reload Canvas", exact=True).click()
        identity(window, revision, revision)

    def receipt(key, recipient):
        return host(
            "canvas.runtime_message_receipt", request_id=key, recipient=recipient
        )["receipt"]

    for base in range(1, 20):
        newer = (
            f"A synthetic document at revision {base + 1}.\n\n"
            + markup.split("\n\n", 1)[1]
        )
        edit(base, "md", markup, newer)
        markup = newer
    desktop.reload(wait_until="commit")
    phone.goto(f"{linked.alpha.url}#s=beta/{publisher}", wait_until="commit")
    for window in (desktop, phone):
        reveal_card(window, 20)
        mode(window, "Manual")

    settings(desktop).locator("summary").click()
    recipient = settings(desktop).get_by_label("Recipient")
    recipient.press("End")
    expect(recipient).to_have_value(destination)
    permission("automatic")
    mode(phone, "Automatic")

    script21 = SCRIPT.replace('source: "timer"', 'source: "r21 timer"')
    initial_source = host("canvas.source_read", revision=20)
    edit(20, "js", SCRIPT, script21)
    for window in (desktop, phone):
        identity(window, 20, 21)
        mode(window, "Manual")
        click_send(window, "timer", "gesture_required")
    expect(inbox.locator(".row.inbox")).to_have_count(0)
    capture(phone, "d3-r20-manual-before-renewal")
    reload(desktop, 21)
    mode(desktop, "Manual")
    click_send(desktop, "timer", "gesture_required")

    if not settings(desktop).evaluate("(node) => node.open"):
        settings(desktop).locator("summary").click()
    permission("automatic")
    identity(phone, 20, 21)
    mode(phone, "Manual until reload")
    click_send(phone, "timer", "gesture_required")
    old, denied = click_send(phone, "send", "gesture_required")
    assert old["status"] == "accepted" and denied["reason"] == "gesture_required"
    original = receipt(old["receipt"], destination)
    assert (original["executing_revision"], original["published_revision"]) == (20, 21)
    assert original["recipient"] == destination
    expect(inbox.locator(".row.inbox .from")).to_contain_text(original["id"])
    capture(phone, "d3-r20-manual-after-renewal")

    current = click_send(desktop, "timer", '"status":"accepted"')
    renewed = receipt(current["receipt"], destination)
    assert (renewed["executing_revision"], renewed["published_revision"]) == (21, 21)
    assert renewed["recipient"] == destination
    expect(inbox.locator(".row.inbox").last).to_contain_text("r21 timer")
    limited = click_send(desktop, "timer", "rate_limited")
    assert 0 < limited["retryAfter"] <= 60
    capture(desktop, "d3-r21-automatic")
    print("D3 accepted receipts", original, renewed, "rate rejection", limited)

    reload(phone, 21)
    mode(phone, "Automatic")
    click_send(phone, "timer", "rate_limited")
    prose = markup.replace("A synthetic document", "A corrected document")
    edit(21, "md", markup, prose)
    for window in (desktop, phone):
        identity(window, 22, 22)
        mode(window, "Automatic")

    active = prose.replace("id=synthetic", "id=synthetic disabled")
    edit(22, "md", prose, active)
    for window in (desktop, phone):
        mode(window, "Manual")
        click_send(window, "timer", "gesture_required")
    reload(desktop, 23)
    if not settings(desktop).evaluate("(node) => node.open"):
        settings(desktop).locator("summary").click()
    permission("automatic")

    edit(23, "css", "", "button { color: blue; }")
    for window in (desktop, phone):
        mode(window, "Manual")
        click_send(window, "timer", "gesture_required")
    permission("automatic")
    recipient.press("Home")
    expect(recipient).to_have_value(publisher)
    for window in (desktop, phone):
        expect(settings(window).get_by_label("Recipient")).to_have_value(publisher)
        mode(window, "Manual")
        click_send(window, "timer", "gesture_required")
    assert receipt(old["receipt"], destination) == original
    assert (
        host(
            "canvas.runtime_message_receipt",
            request_id=old["receipt"],
            recipient=publisher,
        )["reason"]
        == "no_receipt"
    )

    permission("disabled")
    edit(24, "js", script21, script21 + "\n// New behavior")
    for window in (desktop, phone):
        identity(window, 24 if window == desktop else 22, 25)
        mode(window, "Disabled")
        click_send(window, "send", '"reason":"disabled"')
    expect(inbox.locator(".row.inbox")).to_have_count(2)
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    capture(desktop, "d3-disabled-after-publication")

    linked.stop()
    linked.beta.start()
    assert receipt(old["receipt"], destination) == original
    assert receipt(current["receipt"], destination) == renewed
    restored = host("canvas.runtime_messages")
    assert (restored["recipient"], restored["permission"]) == (publisher, "disabled")
    historical = host("canvas.source_read", revision=20)
    assert historical == {**initial_source, "published_revision": 25}
    for window in (desktop, phone):
        window.goto(f"{linked.beta.url}#s={publisher}", wait_until="commit")
        reveal_card(window, 25)
        mode(window, "Disabled")
        click_send(window, "timer", "disabled")
    inbox.goto(f"{linked.beta.url}#s={destination}", wait_until="commit")
    expect(inbox.locator(".row.inbox")).to_have_count(2)
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    expect(desktop.locator(".row.user")).to_have_count(2)
    expect(inbox.locator(".row.user")).to_have_count(0)
    capture(phone, "d3-disabled-after-restart")
