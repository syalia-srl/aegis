"""Canvas script messages in the installed app's isolated browser runtime."""

import json
import re
import time
from pathlib import Path
from uuid import uuid4

import pytest
from aegis.ops import Caller
from playwright.async_api import async_playwright
from playwright.async_api import expect as expect_async
from playwright.sync_api import expect

from .conftest import browser_slot
from .test_artifacts_e2e import world  # noqa: F401
from .test_browser import browser, linked, spawn, turns_done  # noqa: F401
from .test_canvas_document_browser import (
    activate_canvas_guest,
    capture,
    host_call,
    pick,
    picker_label,
)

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
    exercise_permissions(linked, browser)


def exercise_permissions(linked, browser):  # noqa: F811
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
    for window in (desktop, phone):
        frame(window).locator("#timer").dispatch_event("click")
        expect(result(window)).to_contain_text("gesture_required")
        expect(stage(window).locator("iframe[data-canvas-frame]")).to_have_attribute(
            "sandbox", "allow-same-origin"
        )
        expect(frame(window).get_by_label("Recipient")).to_have_count(0)
        expect(frame(window).get_by_label("Script messaging")).to_have_count(0)
        expect(
            frame(window).get_by_role("button", name="Source", exact=True)
        ).to_have_count(0)
    expect(inbox.locator(".row.inbox")).to_have_count(0)
    messages(desktop).locator("summary").click()
    recipient_select = messages(desktop).get_by_role("combobox", name="Recipient")
    pick(recipient_select, picker_label(recipient_select, destination))
    expect(recipient_select).to_have_value(picker_label(recipient_select, destination))
    expected_recipient = picker_label(recipient_select, destination)
    expect(messages(phone).locator("summary")).to_contain_text(expected_recipient)

    frame(desktop).locator("#send").click()
    # The earlier timer rejection is an object. Only this click writes a pair.
    expect(result(desktop)).to_have_text(re.compile(r"^\["))
    delivered, denied = json.loads(result(desktop).inner_text())
    assert delivered["status"] == "accepted"
    assert denied == {"status": "rejected", "reason": "gesture_required"}
    receipt = host_call(
        linked.beta,
        "canvas.runtime.message.receipt",
        {
            "log_id": publisher,
            "artifact_id": aid,
            "recipient": destination,
            "request_id": delivered["receipt"],
        },
    )["receipt"]
    assert receipt["recipient"] == destination and receipt["owner"] == publisher
    assert receipt["executing_revision"] == receipt["published_revision"] == 1
    assert receipt["id"] == delivered["receipt"] and receipt["artifact_id"] == aid
    expect(inbox.locator(".row.inbox")).to_have_count(1)
    expect(inbox.locator(".row.inbox .from")).to_have_text(
        f"canvas:{aid} · {delivered['receipt']} · script"
    )
    print("Chromium receipt", receipt)
    for button in ("timer", "synthetic"):
        result(desktop).evaluate("node => { node.textContent = ''; }")
        frame(desktop).locator("#" + button).click()
        expect(result(desktop)).to_have_text(
            '{"status":"rejected","reason":"gesture_required"}'
        )

    frame(desktop).locator("#send").press("Enter")
    confirm = messages(desktop).get_by_role("button", name="Send message", exact=True)
    expect(confirm).to_be_visible()
    expect(inbox.locator(".row.inbox")).to_have_count(1)
    capture(confirm, "canvas-confirmation-control")
    confirm.click()
    expect(inbox.locator(".row.inbox")).to_have_count(2)

    permission = messages(desktop).get_by_role("combobox", name="Script messaging")
    permission.click()
    automatic = messages(desktop).get_by_role("option", name="Automatic", exact=True)
    automatic.dispatch_event("mousedown")
    expect(permission).to_have_attribute("aria-expanded", "true")
    expect(messages(desktop).locator("summary")).to_contain_text("Manual")
    capture(permission.locator(".."), "canvas-permission-picker")
    pick(permission, "Automatic")
    expect(messages(phone).locator("summary")).to_contain_text("Automatic")
    stop = stage(phone).get_by_role("button", name="Stop automatic messages")
    stop.scroll_into_view_if_needed()
    expect(stop).to_be_in_viewport()
    capture(stop, "canvas-messaging-phone-automatic-control")
    frame(phone).locator("#timer").tap()
    expect(result(phone)).to_contain_text('"status":"accepted"')
    frame(desktop).locator("#timer").click()
    expect(result(desktop)).to_contain_text("rate_limited")
    stop.tap()
    expect(messages(desktop).locator("summary")).to_contain_text("Manual")
    pick(messages(desktop).get_by_role("combobox", name="Script messaging"), "Disabled")
    expect(messages(phone).locator("summary")).to_contain_text("Disabled")
    frame(desktop).locator("#send").press("Alt+Enter")
    assert "rate_limited" in result(desktop).inner_text()
    frame(desktop).locator("#send").click()
    expect(result(desktop)).to_contain_text("disabled")
    for window in (desktop, phone):
        for button in ("send", "timer", "synthetic"):
            result(window).evaluate("node => { node.textContent = ''; }")
            frame(window).locator("#" + button).click()
            expect(result(window)).to_contain_text('"reason":"disabled"')
    human = inbox.locator(".row.inbox").filter(has_text="canvas-human:")
    expect(human).to_have_count(1)
    frame(phone).locator("#send").press("Alt+Enter")
    expect(human).to_have_count(2)
    expect(inbox.locator(".row.inbox")).to_have_count(5)
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    print("Human notices through direct and linked views", human.all_text_contents())
    for window, size in ((desktop, "desktop"), (phone, "phone")):
        capture(result(window), f"canvas-messaging-{size}-disabled-result")
    print(
        "Both windows denied timer/synthetic/duplicate calls while Disabled; 2 human notices, 5 total inbox entries"
    )

    linked.stop()
    linked.beta.start()
    assert (
        host_call(
            linked.beta,
            "canvas.runtime.message.receipt",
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
    exercise_automatic_renewal(linked, browser)


def exercise_automatic_renewal(linked, browser):  # noqa: F811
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
    header = "---\r\nstyles: extend\r\n---\r\n"
    markup = (
        header + "A synthetic document.\n\n"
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
                "canvas.source.edit",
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
        control = settings(desktop).get_by_role("combobox", name="Script messaging")
        # A proposed recipient is displayed while the owner confirms the change.
        expect(control).to_be_enabled()
        pick(control, value.title())
        expect(control).to_have_value(value.title())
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
        control = frame(window).locator("#" + button)
        control.evaluate("node => node.scrollIntoView({block: 'center'})")
        control.tap() if window == phone else control.click()
        expect(result).to_contain_text(expected)
        return json.loads(result.inner_text())

    def reload(window, revision):
        stage(window).get_by_role("button", name="Reload Canvas", exact=True).click()
        identity(window, revision, revision)

    def receipt(key, recipient):
        return host(
            "canvas.runtime.message.receipt", request_id=key, recipient=recipient
        )["receipt"]

    for base in range(1, 20):
        newer = (
            f"{header}A synthetic document at revision {base + 1}.\n\n"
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
    recipient = settings(desktop).get_by_role("combobox", name="Recipient")
    pick(recipient, picker_label(recipient, destination))
    expect(recipient).to_have_value(picker_label(recipient, destination))
    permission("automatic")
    mode(phone, "Automatic")

    script21 = SCRIPT.replace('source: "timer"', 'source: "r21 timer"')
    initial_source = host("canvas.source.read", revision=20)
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
    assert receipt(old["receipt"], destination) == original
    assert receipt(current["receipt"], destination) == renewed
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
    publisher_label = picker_label(recipient, publisher)
    pick(recipient, publisher_label)
    expect(recipient).to_have_value(publisher_label)
    for window in (desktop, phone):
        expect(settings(window).locator("summary")).to_contain_text(publisher_label)
        mode(window, "Manual")
        click_send(window, "timer", "gesture_required")
    assert receipt(old["receipt"], destination) == original
    assert (
        host(
            "canvas.runtime.message.receipt",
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
    restored = host("canvas.runtime.messages")
    assert (restored["recipient"], restored["permission"]) == (publisher, "disabled")
    historical = host("canvas.source.read", revision=20)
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


@pytest.mark.parametrize("width", [1280, 390])
def test_joined_canvas_notices(linked, browser, width):  # noqa: F811
    exercise_joined_notices(linked, browser, width)


def exercise_joined_notices(linked, browser, width):  # noqa: F811
    owner = browser.new_page(viewport={"width": 1280, "height": 900})
    recipient = browser.new_page()
    for window in (owner, recipient):
        window.goto(linked.beta.url)
        window.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(owner), spawn(recipient)
    view = browser.new_page(
        viewport={"width": width, "height": 900},
        has_touch=width == 390,
        is_mobile=width == 390,
    )
    pending = []

    def hold_first_notice(socket):
        upstream = socket.connect_to_server()

        def forward(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.runtime.notice.send" and not pending:
                pending.append((upstream, raw, message["params"]))
            else:
                upstream.send(raw)

        socket.on_message(forward)

    view.route_web_socket("**/ws", hold_first_notice)

    def mcp(window, op, **args):
        replies = window.locator(".row.prose .md").filter(has_text="mcp ")
        before = replies.count()
        window.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        window.locator("#send").click()
        expect(replies).to_have_count(before + 1, timeout=10000)
        result = replies.last.text_content().strip()
        assert result.startswith("mcp ok: "), result
        if op != "artifact_send":
            return json.loads(result.removeprefix("mcp ok: "))

    draft = mcp(owner, "artifact_create", title="Three notification channels")
    aid = draft["id"]
    source = Path(draft["paths"]["artifact.md"])
    source.write_text(
        "A synthetic document.\n\n"
        "<button id=send>Send script message</button> "
        "<button id=state>Save application state</button> <output id=result></output>\n"
    )
    Path(draft["paths"]["artifact.js"]).write_text("""
let version;
const result = document.getElementById("result");
aegis.ready((data, theme, base) => { version = base; });
document.getElementById("state").onclick = async () => {
    result.textContent = JSON.stringify(await aegis.state({sample: 1}, {base: version}));
};
document.getElementById("send").onclick = async () => {
    result.textContent = JSON.stringify(await aegis.send({sample: "script"}));
};
""")
    mcp(owner, "artifact_send", id=aid)
    address = {"log_id": a, "artifact_id": aid}
    for window, name in ((owner, "owner-edits"), (recipient, "changes")):
        feed = mcp(
            window,
            "feed_start",
            name=name,
            debounce_s=120 if window is owner else 0,
            source={"canvas": {"owner": a, "id": aid}, "interval_s": 1},
        )["feed"]
        assert feed["cursor"] == 1
        assert feed["canvas"]["authors"] == ["person"]

    direct = f"{linked.beta.url}#s={a}"
    remote = f"{linked.alpha.url}#s=beta/{a}"
    view.goto(remote if width == 390 else direct, wait_until="commit")
    stage = view.locator(f'.row[data-id="{aid}"] .canvas-v5')
    stage.wait_for(state="visible")
    controls = stage.locator(".canvas-messages")
    summary = controls.locator("summary")
    expect(summary).to_contain_text("Manual", timeout=15000)
    summary.click()
    target = controls.get_by_role("combobox", name="Recipient")
    expect(target).to_have_value(picker_label(target, a))
    pick(target, picker_label(target, b), touch=width == 390)
    expect(target).to_have_value(picker_label(target, b))
    target_name = picker_label(target, b)
    expect(summary).to_contain_text(target_name)
    frame_selector = f'.row[data-id="{aid}"] iframe[data-canvas-frame]'
    guest = view.frame_locator(frame_selector)

    def guest_action(selector):
        activate_canvas_guest(
            view, frame_selector, guest.locator(selector), touch=width == 390
        )

    def ready(op):
        return stage.get_by_role("button", name=op, exact=True)

    def edit(revision, paragraph):
        if stage.get_attribute("data-mode") != "source":
            ready("Source").click()
        field = stage.get_by_role("textbox", name="artifact.md", exact=True)
        field.press("Control+End")
        view.keyboard.insert_text("\n" + paragraph + "\n")
        expect(stage).to_have_attribute("data-published-revision", str(revision))
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
            f"revision {revision}"
        )
        return field

    headers_for_canvas = (
        "feed:changes",
        "feed:owner-edits",
        f"canvas:{aid}",
        f"canvas-human:{aid}",
    )

    def transcript(session):
        path = (
            linked.beta.root / ".aegis" / "state" / "transcripts" / (session + ".jsonl")
        )
        return [json.loads(line) for line in path.read_text().splitlines()]

    def inbox(session):
        return [
            item
            for record in transcript(session)
            for item in record.get("inbox", [])
            if item["header"].startswith(
                tuple(f"> from {prefix} " for prefix in headers_for_canvas)
            )
        ]

    def wait_inbox(count):
        deadline = time.monotonic() + 12
        messages = inbox(b)
        while len(messages) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # The sync Playwright loop dispatches the proxy's WebSocket callbacks.
            view.wait_for_timeout(min(50, remaining * 1000))
            messages = inbox(b)
        assert len(messages) == count, messages
        return messages

    def cursors():
        return {
            row["name"]: row["cursor"]
            for row in host_call(linked.beta, "feed.list", {})
        }

    before_state = (transcript(a), transcript(b))
    guest_action("#state")
    expect(guest.locator("#result")).to_contain_text('"status":"ok"')
    assert (transcript(a), transcript(b)) == before_state
    expect(stage).to_have_attribute("data-published-revision", "1")

    edit(2, "First person edit.")
    wait_inbox(1)
    assert cursors()["changes"] == 2

    recipient.locator("#input").fill("/busy 60")
    recipient.locator("#send").click()
    expect(recipient.locator(".row.tool.running")).to_be_visible()
    edit(3, "The confirmed cutoff.")
    ready("Interact").click()
    guest_action("#send")
    expect(guest.locator("#result")).to_contain_text('"status":"accepted"')
    script_id = json.loads(guest.locator("#result").inner_text())["receipt"]
    assert cursors()["changes"] == 2

    if not controls.evaluate("node => node.open"):
        summary.click()
    permission = controls.get_by_role("combobox", name="Script messaging")
    pick(permission, "Disabled", touch=width == 390)
    expect(summary).to_contain_text("Disabled")
    permission.scroll_into_view_if_needed()
    expect(permission).to_be_in_viewport()
    expect(target).to_be_in_viewport()
    capture(view, f"joined-notice-recipient-{width}")

    guest_action("#send")
    expect(guest.locator("#result")).to_contain_text('"reason":"disabled"')
    ready("Source").click()
    field = stage.get_by_role("textbox", name="artifact.md", exact=True)
    field.press("Alt+Enter")
    status = stage.locator(".canvas-v5-notice-status")
    deadline = time.monotonic() + 5
    while not pending:
        remaining = deadline - time.monotonic()
        assert remaining > 0, "Alt+Enter did not send a notice"
        # Pump sync Playwright so the WebSocket route can dispatch the held frame.
        view.wait_for_timeout(min(50, remaining * 1000))
    expect(field).to_be_focused()
    upstream, raw, submitted = pending[0]
    assert (submitted["recipient"], submitted["cutoff"]) == (b, 3)
    assert submitted["request_id"]
    edit(4, "A later person edit.")
    upstream.send(raw)
    expect(status).to_have_attribute("data-status", "accepted")
    first = host_call(
        linked.beta,
        "canvas.runtime.notice.receipt",
        address | {"request_id": submitted["request_id"], "recipient": b},
    )["receipt"]
    assert first["revision_ids"] == [3]
    assert cursors()["owner-edits"] == 1
    host_call(linked.beta, "session.interrupt", {"log_id": b})
    wait_inbox(4)

    field.press("Alt+Enter")
    wait_inbox(5)
    field.press("Alt+Enter")
    wait_inbox(6)
    expect(field).to_be_focused()
    status.scroll_into_view_if_needed()
    expect(status).to_be_in_viewport()
    capture(status, f"joined-notice-confirmed-control-{width}")

    checked_out = mcp(
        recipient, "artifact_checkout", owner=a, id=aid, request_id=str(uuid4())
    )
    copy = Path(checked_out["copy"]["paths"]["artifact.md"])
    assert checked_out["copy"]["base"] == 4
    copy.write_text(copy.read_text() + "\nAgent correction.\n")
    assert (
        mcp(
            recipient,
            "artifact_update",
            owner=a,
            id=aid,
            base=4,
            request_id=str(uuid4()),
        )["revision"]
        == 5
    )
    expect(stage).to_have_attribute("data-published-revision", "5")
    edit(6, "Final person edit.")
    wait_inbox(7)
    assert mcp(recipient, "feed_list")[0]["cursor"] == 6
    assert cursors() == {"owner-edits": 1, "changes": 6}
    wait_inbox(7)
    assert inbox(a) == []
    received = wait_inbox(7)
    headers = [item["header"] for item in received]
    assert len(set(headers)) == len(headers) == 7
    feeds = [
        item for item in received if item["header"].startswith("> from feed:changes ")
    ]
    humans = [
        item
        for item in received
        if item["header"].startswith(f"> from canvas-human:{aid} ")
    ]
    (script_message,) = [
        item
        for item in received
        if item["header"] == f"> from canvas:{aid} · {script_id} · script"
    ]
    script = json.loads(script_message["body"].splitlines()[0])
    assert (
        script["recipient"],
        script["executing_revision"],
        script["published_revision"],
    ) == (b, 3, 3)

    def revisions(message):
        return [
            json.loads(line)
            for line in message["body"].splitlines()
            if line.startswith('{"revision":')
        ]

    ordered = [revisions(item) for item in received]
    assert [rev["revision"] for batch in ordered for rev in batch] == [2, 3, 4, 6]
    assert all(rev["author"]["kind"] == "person" for batch in ordered for rev in batch)
    assert [[rev["revision"] for rev in revisions(item)] for item in feeds] == [
        [2],
        [4],
        [6],
    ]
    assert len(humans) == 3
    for message, cutoff, covered in zip(humans, (3, 4, 4), ([3], [], []), strict=True):
        header = message["header"]
        receipt = host_call(
            linked.beta,
            "canvas.runtime.notice.receipt",
            address | {"request_id": header.split(" · ")[1], "recipient": b},
        )["receipt"]
        assert (receipt["cutoff"], receipt["inbox_id"]) == (cutoff, header)
        assert [item["revision"] for item in revisions(message)] == covered
    print(
        "Joined Canvas evidence",
        json.dumps(
            {
                "width": width,
                "owner": a,
                "recipient": b,
                "canvas": aid,
                "cursors": {a: 1, b: 6},
                "messages": received,
            }
        ),
    )


@pytest.mark.asyncio
async def test_script_send_distinguishes_capacity_from_invalid_json(world):  # noqa: F811
    owner = await world.spawn()
    caller = Caller("agent", owner.log_id)
    draft = await world.app.registry.call(
        "artifact.create", {"title": "Script send limits"}, caller
    )
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text(
        "<button id=send>Send</button> <output id=result></output>"
    )
    Path(draft["paths"]["artifact.js"]).write_text("""
        const result = document.getElementById("result");
        aegis.ready(() => { result.textContent = "ready"; });
        document.getElementById("send").onclick = async () => {
          const value = {message: "valid JSON"};
          const batch = await Promise.all(Array.from({length: 9}, () => aegis.send(value)));
          const solo = await aegis.send(value);
          const invalid = await aegis.send(undefined);
          const large = await aegis.send("x".repeat(70000));
          result.textContent = JSON.stringify({batch, solo, invalid, large});
        };
    """)
    await world.app.registry.call("artifact.send", {"id": aid}, caller)

    sends = []

    def sent(raw):
        message = json.loads(raw)
        if message.get("op") == "canvas.runtime.message.send":
            sends.append(message["params"]["data"])

    with browser_slot():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("websocket", lambda socket: socket.on("framesent", sent))
            login = await page.context.request.post(
                world.base + "/login", data={"token": "tok"}
            )
            assert login.status == 204
            await page.goto(f"{world.base}/#s={owner.log_id}")
            stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
            frame = stage.frame_locator("iframe[data-canvas-frame]")
            result = frame.locator("#result")
            await expect_async(result).to_have_text("ready")
            settings = stage.locator(".canvas-messages")
            await settings.locator("summary").click()
            await settings.get_by_role("combobox", name="Script messaging").click()
            await settings.get_by_role("option", name="Disabled", exact=True).click()
            await expect_async(settings.locator("summary")).to_contain_text("Disabled")
            await frame.locator("#send").click()
            await expect_async(result).to_contain_text('"large":')
            results = json.loads(await result.inner_text())
            await expect_async(stage).to_have_attribute("data-revision", "1")
            await expect_async(page.locator(".row.inbox")).to_have_count(0)
            await browser.close()

    disabled = {"status": "rejected", "reason": "disabled"}
    assert sends == [{"message": "valid JSON"}] * 9
    assert results == {
        "batch": [disabled] * 8
        + [{"status": "rejected", "reason": "too_many_requests"}],
        "solo": disabled,
        "invalid": {"status": "rejected", "reason": "invalid_json"},
        "large": {"status": "rejected", "reason": "message_too_large"},
    }
