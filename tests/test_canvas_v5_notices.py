"""Owner-bound human notices against a served Canvas and durable inbox."""

import json
import os
import time
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_agents import mcp, turn
from .test_artifacts_e2e import world  # noqa: F401
from .test_browser import (  # noqa: F401
    browser,
    server,
    spawn,
    turns_done,
    wait_for_device_copy,
)
from .test_canvas_document_browser import capture, host_call, pick, picker_label
from .test_canvas_v5_runtime import Browser, browser_node, call, publish, request, value

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def test_human_notice_recipient_and_restart(server, browser):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    for page in (desktop, phone):
        page.goto(server.url)
        page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(desktop), spawn(phone)

    def mcp(turn, op, args):
        desktop.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        desktop.locator("#input").press("Enter")
        turns_done(desktop, turn)
        return desktop.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Human notices"}).removeprefix("mcp ok: ")
    )
    Path(draft["paths"]["artifact.md"]).write_text("# Synthetic document")
    mcp(2, "artifact_send", {"id": draft["id"]})
    address = {"log_id": a, "artifact_id": draft["id"]}

    def host(op, **params):
        return host_call(server, "canvas.runtime." + op, address | params)

    def intent(recipient, unpublished=False):
        return dict(
            request_id=str(uuid4()),
            recipient=recipient,
            cutoff=1,
            local_unpublished=unpublished,
        )

    old = intent(a)
    policy = host("messages")
    host(
        "message.settings",
        version=policy["version"],
        recipient=b,
        permission="disabled",
    )
    original = host("notice.send", **old)
    assert original["status"] == "accepted"
    assert original["receipt"]["recipient"] == a
    assert host("notice.send", **old) == original
    for changes in ({"recipient": b}, {"cutoff": 2}, {"local_unpublished": True}):
        assert host("notice.send", **(old | changes))["reason"] == "request_reused"

    phone.locator("#input").fill("/busy 3")
    phone.locator("#send").tap()
    expect(phone.locator(".row.tool.running")).to_be_visible()
    pending = intent(b, unpublished=True)
    delivered = host("notice.send", **pending)
    assert delivered["status"] == "accepted"
    second = host("notice.send", **intent(b))
    assert second["status"] == "accepted"
    assert second["receipt"]["id"] != delivered["receipt"]["id"]
    for result in (delivered, second):
        expect(
            phone.locator(".row.inbox").filter(has_text=result["receipt"]["id"])
        ).to_have_count(1)
    expect(
        phone.locator(".row.inbox").filter(has_text=pending["request_id"])
    ).to_contain_text("unpublished local edit")
    capture(phone, "human-notices-phone")
    expect(
        desktop.locator(".row.inbox").filter(has_text=old["request_id"])
    ).to_have_count(1)
    capture(desktop, "human-notices-desktop")
    print("Durable human receipts", original, delivered, second)

    server.stop()
    # Simulate the publisher's last checkpoint getting lost after the real
    # recipient committed its inbox entry, before the next server starts.
    state = server.root / ".aegis" / "state"
    ledger = state / "canvas-v5" / a / (draft["id"] + ".json")
    stored = json.loads(ledger.read_text())
    stored["human_notices"][pending["request_id"]]["status"] = "pending"
    ledger.write_text(json.dumps(stored))
    server.start()
    assert (
        host("notice.receipt", request_id=pending["request_id"], recipient=b)
        == delivered
    )
    assert host("notice.send", **pending) == delivered
    phone.goto(f"{server.url}#s={b}")
    expect(
        phone.locator(".row.inbox").filter(has_text=pending["request_id"])
    ).to_have_count(1)

    assert host_call(server, "session.close", {"log_id": b}) is None
    failed = intent(b)
    refused = host("notice.send", **failed)
    assert (refused["status"], refused["reason"]) == (
        "undelivered",
        "recipient_unavailable",
    )
    route = dict(request_id=failed["request_id"], recipient=b, attempt=0)
    assert host("notice.retry", **route) == refused
    assert host("notice.redirect", **route, new_recipient="missing") == {
        "status": "rejected",
        "reason": "recipient_unavailable",
    }
    assert (
        host("notice.receipt", request_id=failed["request_id"], recipient=b) == refused
    )
    assert (
        host(
            "notice.redirect",
            request_id=pending["request_id"],
            recipient=b,
            attempt=0,
            new_recipient=a,
        )
        == delivered
    )
    redirected = host("notice.redirect", **route, new_recipient=a)
    assert redirected["status"] == "accepted"
    assert redirected["receipt"] == refused["receipt"] | {"recipient": a, "attempt": 1}
    assert (
        host("notice.redirect", **route, new_recipient=a)["reason"] == "route_changed"
    )
    assert host("notice.send", **failed) == redirected
    desktop.goto(f"{server.url}#s={a}")
    expect(desktop.locator(".row.inbox")).to_have_count(2)
    expect(
        desktop.locator(".row.inbox").filter(has_text=failed["request_id"])
    ).to_have_count(1)
    print("Closed, retried and explicitly redirected", refused, redirected)

    def sent_to(recipient):
        transcript = state / "transcripts" / (recipient + ".jsonl")
        return [
            (record.get("steered", False), message)
            for record in map(json.loads, transcript.read_text().splitlines())
            for message in record.get("inbox", [])
        ]

    sent_a, sent_b = sent_to(a), sent_to(b)
    assert [m["header"] for _, m in sent_a] == [
        original["receipt"]["inbox_id"],
        redirected["receipt"]["inbox_id"],
    ]
    assert [m["header"] for _, m in sent_b] == [
        delivered["receipt"]["inbox_id"],
        second["receipt"]["inbox_id"],
    ]
    assert all(steered for steered, _ in sent_b)
    assert all(m["by_person"] and m["durable"] for _, m in sent_a + sent_b)
    print("Durable transcript inbox", sent_a, sent_b)


async def test_uncertain_notice_resolves_original_inbox_before_redirect(
    world,  # noqa: F811
    monkeypatch,
):
    publisher = await world.spawn()
    recipient = await world.spawn()
    address, _ = await publish(publisher, "Interrupted acknowledgement")
    params = dict(
        request_id=request(),
        recipient=recipient.log_id,
        cutoff=1,
        local_unpublished=False,
    )
    reply = await turn(
        publisher, mcp("canvas_runtime_notice_send", **address, **params)
    )
    assert reply.startswith("mcp error: Unknown tool")
    accept = recipient.accept_durable_inbox

    def lose_acknowledgement(header, body, **kwargs):
        accept(header, body, **kwargs)
        raise OSError("synthetic acknowledgement loss after acceptance")

    monkeypatch.setattr(recipient, "accept_durable_inbox", lose_acknowledgement)
    async with Browser(browser_node(world)) as host:
        uncertain = value(await call(host, "notice.send", address, **params))
        assert uncertain["status"] == "uncertain"
        key = dict(request_id=params["request_id"], recipient=recipient.log_id)
        receipt = value(await call(host, "notice.receipt", address, **key))
        assert receipt == uncertain | {"status": "accepted"}
        assert (
            value(await call(host, "notice.retry", address, **key, attempt=0))
            == receipt
        )
        assert (
            value(
                await call(
                    host,
                    "notice.redirect",
                    address,
                    **key,
                    attempt=0,
                    new_recipient=publisher.log_id,
                )
            )
            == receipt
        )
        inbox = receipt["receipt"]["inbox_id"]
        assert [m["header"] for m in recipient.meta()["held"]] == [inbox]
        assert not publisher.durable_inbox_receipt(inbox)
        print("Interrupted acceptance", uncertain, "resolved", receipt)


@pytest.mark.parametrize("width", [1280, 390])
def test_trusted_human_shortcut(server, browser, width):  # noqa: F811
    page = browser.new_page(
        viewport={"width": width, "height": 900},
        has_touch=width == 390,
        is_mobile=width == 390,
    )

    def loopback(route):
        if route.request.url.startswith(f"http://127.0.0.1:{server.port}/"):
            route.continue_()
        else:
            route.abort()

    page.route("http**/*", loopback)
    saves, submitted, held, unsent = [], [], [], []
    gate = {"reply": False, "request": False}

    def proxy(ws):
        upstream = ws.connect_to_server()
        reply_ids = set()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.runtime.notice.send":
                submitted.append(message["params"])
            if message.get("op") == "canvas.source.edit":
                saves.append(message["params"])
                if gate["reply"]:
                    reply_ids.add(message["id"])
                    gate["reply"] = False
                if gate["request"]:
                    unsent.append((upstream, raw))
                    gate["request"] = False
                    return
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in reply_ids:
                held.append((ws, raw))
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    owner = spawn(page)
    other = browser.new_page()
    other.route("http**/*", loopback)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    destination = spawn(other)

    def mcp_command(number, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, number)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp_command(1, "artifact_create", {"title": "Shortcut"}).removeprefix(
            "mcp ok: "
        )
    )
    source = '<input id="guest" value="café">\n\nSynthetic prose.'
    Path(draft["paths"]["artifact.md"]).write_text(source, encoding="utf-8")
    mcp_command(2, "artifact_send", {"id": draft["id"]})
    address = {"log_id": owner, "artifact_id": draft["id"]}
    policy = host_call(server, "canvas.runtime.messages", address)
    host_call(
        server,
        "canvas.runtime.message.settings",
        address
        | {
            "version": policy["version"],
            "permission": "disabled",
        },
    )
    stage = page.locator(f'.row[data-id="{draft["id"]}"] .canvas-v5')
    expect(stage.locator(".canvas-messages summary")).to_contain_text("Disabled")
    guest = stage.frame_locator("[data-canvas-frame]").locator("#guest")
    page.locator("#input").fill("/busy 5")
    page.locator("#send").click()
    expect(page.locator(".row.tool.running")).to_be_visible()
    guest.focus()
    guest.dispatch_event("keydown", {"key": "Enter", "altKey": True})
    for count in (1, 2):
        page.keyboard.down("Alt")
        page.keyboard.down("Enter")
        page.keyboard.down("Enter")
        page.keyboard.up("Enter")
        page.keyboard.up("Alt")
        expect(
            page.locator(".row.inbox").filter(has_text="canvas-human:")
        ).to_have_count(count, timeout=3000)
        expect(guest).to_be_focused()
        expect(guest).to_have_value("café")

    stage.get_by_role("button", name="Edit", exact=True).click()
    rich = stage.frame_locator("[data-canvas-editor]").locator("body")
    rich.focus()
    page.keyboard.press("Alt+Enter")
    expect(rich).to_be_focused()
    stage.get_by_role("button", name="Source", exact=True).click()
    textarea = stage.get_by_role("textbox", name="artifact.md", exact=True)
    textarea.press("Alt+Enter")
    expect(textarea).to_be_focused()
    expect(textarea).to_have_value(source)
    rows = page.locator(".row.inbox").filter(has_text="canvas-human:")
    expect(rows).to_have_count(4)
    state = server.root / ".aegis" / "state"
    ledger = json.loads(
        (state / "canvas-v5" / owner / (draft["id"] + ".json")).read_text()
    )
    notices = ledger["human_notices"]
    assert len(notices) == 4
    for request_id in notices:
        result = host_call(
            server,
            "canvas.runtime.notice.receipt",
            address
            | {
                "request_id": request_id,
                "recipient": owner,
            },
        )
        assert result["status"] == "accepted"
        assert result["receipt"]["cutoff"] == 1
        assert not result["receipt"]["local_unpublished"]
    saved = host_call(server, "canvas.source.read", address)
    assert saved["revision"] == 1
    assert saved["files"]["artifact.md"].encode("utf-8") == source.encode("utf-8")
    card = page.locator(f'.row[data-id="{draft["id"]}"] .acard')
    card.locator(".view").click()
    viewer = page.locator("#viewer .canvas-v5")
    expect(viewer).to_have_attribute("data-mode", "source")
    viewer.get_by_role("textbox", name="artifact.md").press("Alt+Enter")
    expect(viewer.locator(".canvas-v5-notice-status")).to_have_attribute(
        "data-status", "accepted"
    )
    page.get_by_role("button", name="Close the viewer").click()
    expect(rows).to_have_count(5)
    card.locator(".dock").click()
    if width == 390:
        page.locator(f'.ptabs button[data-pane="{draft["id"]}"]').click()
    pane = page.locator(f'.pane[data-pane="{draft["id"]}"]')
    stage = pane.locator(".canvas-v5")
    textarea = stage.get_by_role("textbox", name="artifact.md")
    textarea.press("Alt+Enter")
    status = stage.locator(".canvas-v5-notice-status")
    expect(status).to_have_attribute("data-status", "accepted")
    assert len(submitted) == 6

    def append(text):
        textarea.press("Control+End")
        page.keyboard.insert_text(text)

    def read(revision=None):
        params = {"revision": revision} if revision else {}
        return host_call(server, "canvas.source.read", address | params)

    gate["reply"] = True
    append(" α")
    expect(stage).to_have_attribute("data-published-revision", "2")
    assert len(held) == 1
    append(" β")
    textarea.press("Alt+Enter")
    expect(status).to_have_attribute("data-status", "pending")
    append(" γ")
    policy = host_call(server, "canvas.runtime.messages", address)
    host_call(
        server,
        "canvas.runtime.message.settings",
        address
        | {
            "version": policy["version"],
            "recipient": destination,
        },
    )
    new_label = next(
        choice["label"]
        for choice in policy["recipients"]
        if choice["id"] == destination
    )
    expect(stage.locator(".canvas-messages summary")).to_contain_text(new_label)
    expect(textarea).to_have_value(source + " α β γ")
    assert len(submitted) == 6
    capture(page, f"trusted-shortcut-pending-{width}")
    ws, raw = held.pop()
    ws.send(raw)
    expect(status).to_have_attribute("data-status", "accepted")
    assert submitted[-1]["recipient"] == owner
    assert submitted[-1]["cutoff"] == 3
    assert read(3)["files"]["artifact.md"].encode() == (source + " α β").encode()
    expect(stage).to_have_attribute("data-published-revision", "4")
    assert read(4)["files"]["artifact.md"].encode() == (source + " α β γ").encode()

    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("revision 4")
    gate["request"] = True
    textarea.press("Control+End")
    textarea.press("Backspace")
    page.keyboard.insert_text("local")
    textarea.press("Alt+Enter")
    expect(status).to_have_attribute("data-status", "pending")
    assert len(unsent) == 1
    end = len((source + " α β γ").encode())
    result = host_call(
        server,
        "canvas.source.edit",
        address
        | {
            "base": 4,
            "request_id": str(uuid4()),
            "patches": [
                {
                    "file": "artifact.md",
                    "start_byte": end - len("γ".encode()),
                    "end_byte": end,
                    "text": "remote",
                }
            ],
        },
    )
    assert result["revision"] == 5
    upstream, raw = unsent.pop()
    upstream.send(raw)
    expect(status).to_have_attribute("data-status", "accepted")
    expect(
        stage.get_by_role("button", name="Compare edits", exact=True)
    ).to_be_visible()
    expect(textarea).to_have_value(source + " α β local")
    assert submitted[-1]["recipient"] == destination
    assert submitted[-1]["cutoff"] == 4 and submitted[-1]["local_unpublished"]
    assert read()["files"]["artifact.md"].encode() == (source + " α β remote").encode()
    expect(
        other.locator(".row.inbox").filter(has_text=submitted[-1]["request_id"])
    ).to_have_count(1)
    assert len({params["request_id"] for params in submitted}) == len(submitted) == 8
    for target in (owner, destination):
        transcript = state / "transcripts" / (target + ".jsonl")
        records = [json.loads(line) for line in transcript.read_text().splitlines()]
        plain_sends = [
            record["text"]
            for record in records
            if record.get("kind") == "send" and not record.get("inbox")
        ]
        assert len(plain_sends) == (3 if target == owner else 0)
        if target == owner:
            assert plain_sends[-1] == "/busy 5"
            steered = [
                message["header"]
                for record in records
                if record.get("steered")
                for message in record.get("inbox", [])
            ]
            assert all(
                any(params["request_id"] in header for header in steered)
                for params in submitted[:2]
            )
        delivered = [
            message["header"]
            for record in records
            for message in record.get("inbox", [])
        ]
        for params in submitted:
            assert sum(params["request_id"] in header for header in delivered) == int(
                params["recipient"] == target
            )
    print(
        "Shortcut requests",
        submitted,
        "save IDs",
        [item["request_id"] for item in saves],
    )
    capture(page, f"trusted-shortcut-{width}")


@pytest.mark.parametrize("width", [1280, 390])
def test_notice_outbox_survives_offline_reload(server, browser, width):  # noqa: F811
    mobile = width == 390
    context = browser.new_context(
        viewport={"width": width, "height": 844}, has_touch=mobile, is_mobile=mobile
    )
    context.add_init_script("""(() => {
      const Native = WebSocket;
      window.WebSocket = class extends Native {
        constructor(url, ...args) {
          const address = new URL(url, location.href);
          // Let Chromium reject offline handshakes outside the test proxy.
          if (!navigator.onLine) address.searchParams.set("offline-test", "1");
          super(address.href, ...args);
        }
      };
    })()""")
    page = context.new_page()
    sockets, attempts, receipts, dropped = [], [], [], []
    drop_reply = False
    drop_request = False

    def proxy(ws):
        sockets.append(ws)
        upstream = ws.connect_to_server()
        withheld = set()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.runtime.notice.send":
                attempts.append(message["params"])
                if drop_request:
                    return
                if drop_reply:
                    withheld.add(message["id"])
            if message.get("op") == "canvas.runtime.notice.receipt":
                receipts.append(message["params"])
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in withheld:
                dropped.append(message)
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    origin = f"http://127.0.0.1:{server.port}/"

    def loopback(route):
        if route.request.url.startswith(origin):
            route.continue_()
        else:
            route.abort()

    context.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    context.route("http**/*", loopback)
    owner = spawn(page)
    other = browser.new_page()
    other.route("http**/*", loopback)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    destination = spawn(other)

    def mcp_command(number, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, number)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp_command(
            1, "artifact_create", {"title": "Offline notice order"}
        ).removeprefix("mcp ok: ")
    )
    initial = "Synthetic café."
    Path(draft["paths"]["artifact.md"]).write_bytes(initial.encode())
    aid = draft["id"]
    mcp_command(2, "artifact_send", {"id": aid})
    address = {"log_id": owner, "artifact_id": aid}

    def settings(**changes):
        policy = host_call(server, "canvas.runtime.messages", address)
        if changes:
            host_call(
                server,
                "canvas.runtime.message.settings",
                address | {"version": policy["version"]} | changes,
            )
        return policy

    def read(revision=None):
        params = {"revision": revision} if revision else {}
        return host_call(server, "canvas.source.read", address | params)

    def pending():
        return page.evaluate(
            """aid => Object.keys(localStorage)
              .filter(key => key.startsWith("aegis.canvas-draft.v1:") && key.includes(aid))
              .flatMap(key => JSON.parse(localStorage.getItem(key)).snapshot.notices ?? [])""",
            aid,
        )

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    summary = stage.locator(".canvas-messages summary")
    status = stage.locator(".canvas-v5-notice-status")
    textarea = stage.get_by_role("textbox", name="artifact.md", exact=True)

    def source():
        stage.get_by_role("button", name="Source", exact=True).click()

    def append(text):
        textarea.press("Control+End")
        page.keyboard.insert_text(text)

    settings(permission="disabled")
    expect(summary).to_contain_text("Disabled")
    page.wait_for_function(
        """id => new Promise(resolve => {
          const open = indexedDB.open('aegis');
          open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction('transcripts');
            const req = tx.objectStore('transcripts').getAll();
            req.onsuccess = () => resolve(req.result.some(row =>
              JSON.stringify(row.entries).includes(id)));
            tx.oncomplete = () => db.close();
          };
        })""",
        arg=aid,
    )
    source()
    expect(textarea).to_have_value(initial)
    print(f"{width}: disconnect with source loaded", flush=True)
    context.set_offline(True)
    page.wait_for_function("!navigator.onLine")
    sockets[-1].close()
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    textarea.press("Alt+Enter")
    textarea.press("Alt+Enter")
    append(" α")
    textarea.press("Alt+Enter")
    append(" β")
    textarea.press("Alt+Enter")
    append(" γ")
    expect(status).to_have_text("Notice pending (4)")
    assert read()["revision"] == 1

    settings(recipient=destination)
    print(
        f"{width}: reload the cached app offline after changing the remote recipient",
        flush=True,
    )
    page.reload(wait_until="domcontentloaded")
    expect(stage).to_have_attribute("data-mode", "interact")
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    expect(status).to_have_text("Notice pending (4)")
    expect(summary).to_contain_text("Last visible destination")
    before = pending()
    assert [item["recipient"] for item in before] == [owner] * 4
    capture(page, f"notice-outbox-offline-{width}")

    context.set_offline(False)
    expect(page.locator("#a2")).not_to_have_attribute("data-offline", "")
    new_label = next(
        choice["label"]
        for choice in settings()["recipients"]
        if choice["id"] == destination
    )
    expect(summary).to_contain_text(new_label)
    expect(status).to_have_text("Notice pending (2)")
    assert read()["revision"] == 1
    source()
    expect(textarea).to_have_value(initial + " α β γ")
    expect(status).to_have_attribute("data-status", "accepted")
    expect(stage).to_have_attribute("data-published-revision", "4")
    assert [item["request_id"] for item in attempts] == [
        item["request_id"] for item in before
    ]
    assert [item["recipient"] for item in attempts] == [owner] * 4
    assert [item["cutoff"] for item in attempts] == [1, 1, 2, 3]
    assert not any(item["local_unpublished"] for item in attempts)
    for revision, text in enumerate(
        [initial, initial + " α", initial + " α β", initial + " α β γ"], 1
    ):
        assert read(revision)["files"]["artifact.md"].encode() == text.encode()

    drop_reply = True
    textarea.press("Alt+Enter")
    expect(other.locator(".row.inbox").filter(has_text="canvas-human:")).to_have_count(
        1
    )
    assert len(attempts) == 5
    lost = attempts[-1]
    assert lost["recipient"] == destination and lost["cutoff"] == 4
    assert pending()[0]["request_id"] == lost["request_id"]
    assert pending()[0]["attempts"] == 1
    print(f"{width}: reload after acceptance with the reply withheld", flush=True)
    page.reload(wait_until="domcontentloaded")
    expect(stage).to_have_attribute("data-mode", "interact")
    expect(status).to_have_attribute("data-status", "accepted")
    assert dropped
    assert [item["request_id"] for item in receipts] == [lost["request_id"]]
    assert len(attempts) == 5
    assert not pending()

    drop_reply = False
    drop_request = True
    source()
    expect(textarea).to_have_value(initial + " α β γ")
    textarea.press("Alt+Enter")
    page.wait_for_function(
        """aid => Object.keys(localStorage).some(key =>
          key.startsWith("aegis.canvas-draft.v1:") && key.includes(aid) &&
          JSON.parse(localStorage.getItem(key)).snapshot.notices?.[0]?.attempts === 1)""",
        arg=aid,
    )
    expect(status).to_have_attribute("data-status", "pending")
    assert len(attempts) == 6
    absent = attempts[-1]
    result = host_call(
        server,
        "canvas.runtime.notice.receipt",
        address | {key: absent[key] for key in ("request_id", "recipient")},
    )
    assert result == {"status": "rejected", "reason": "no_receipt"}
    drop_request = False
    print(f"{width}: reopen and replay only after definitive absence", flush=True)
    page.reload(wait_until="domcontentloaded")
    expect(status).to_have_attribute("data-status", "accepted")
    assert [item["request_id"] for item in receipts] == [
        lost["request_id"],
        absent["request_id"],
    ]
    assert len(attempts) == 7 and attempts[-1] == absent
    assert not pending()

    state = server.root / ".aegis" / "state"
    for target, expected in ((owner, attempts[:4]), (destination, [lost, absent])):
        transcript = state / "transcripts" / (target + ".jsonl")
        records = [json.loads(line) for line in transcript.read_text().splitlines()]
        headers = [
            message["header"]
            for record in records
            for message in record.get("inbox", [])
            if "canvas-human:" in message["header"]
        ]
        assert len(headers) == len(expected)
        assert all(
            item["request_id"] in header
            for item, header in zip(expected, headers, strict=True)
        )
        assert sum(
            record.get("kind") == "send" and not record.get("inbox")
            for record in records
        ) == (2 if target == owner else 0)
    print(
        "Offline notice attempts", attempts, "recovered receipts", receipts, flush=True
    )
    capture(page, f"notice-outbox-reconciled-{width}")
    context.close()
    other.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_offline_recipient_choice_and_failed_notice_controls(server, browser, width):  # noqa: F811
    exercise_failed_notice_controls(server, browser, width)


@pytest.mark.parametrize("width", [1280, 390])
def test_failed_notice_choice_survives_recipient_refresh(server, browser, width):  # noqa: F811
    exercise_failed_notice_controls(server, browser, width, refresh=True)


def exercise_failed_notice_controls(
    server,  # noqa: F811
    browser,  # noqa: F811
    width,
    *,
    refresh=False,
    check_feeds=False,  # noqa: F811
):
    mobile = width == 390
    context = browser.new_context(
        viewport={"width": width, "height": 844}, has_touch=mobile, is_mobile=mobile
    )
    sockets, submissions, actions, withheld = [], [], [], []

    def proxy(ws):
        sockets.append(ws)
        upstream = ws.connect_to_server()
        redirects = set()

        def send(raw):
            message = json.loads(raw)
            op = message.get("op")
            if op == "canvas.runtime.notice.send":
                submissions.append(message["params"])
            if op in ("canvas.runtime.notice.retry", "canvas.runtime.notice.redirect"):
                actions.append((op, message["params"]))
            if op == "canvas.runtime.notice.redirect":
                redirects.add(message["id"])
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in redirects:
                withheld.append(message)
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    context.route_web_socket("**/ws", proxy)
    page = context.new_page()
    other = browser.new_page()
    origin = f"http://127.0.0.1:{server.port}/"

    def loopback(route):
        if route.request.url.startswith(origin):
            route.continue_()
        else:
            route.abort()

    for window in (page, other):
        window.route("http**/*", loopback)
        window.goto(server.url)
        window.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(page), spawn(other)

    def mcp_command(number, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, number)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp_command(1, "artifact_create", {"title": "Notice recovery"}).removeprefix(
            "mcp ok: "
        )
    )
    Path(draft["paths"]["artifact.md"]).write_text(
        "<button id=send>Send script message</button><output id=result></output>"
    )
    Path(draft["paths"]["artifact.js"]).write_text(
        'document.querySelector("#send").onclick = async () => {'
        ' document.querySelector("#result").textContent = JSON.stringify('
        'await aegis.send({message: "synthetic script"})); };'
    )
    aid = draft["id"]
    mcp_command(2, "artifact_send", {"id": aid})
    address = {"log_id": a, "artifact_id": aid}

    def host(op, **params):
        return host_call(server, "canvas.runtime." + op, address | params)

    state = server.root / ".aegis" / "state"

    def cursors():
        return {
            entry["owner"]: entry["pos"]["revision"]
            for entry in json.loads((state / "feeds.json").read_text())
        }

    def coverage():
        doc = json.loads((state / "canvas-v5" / a / (aid + ".json")).read_text())
        return doc.get("revision_coverage", {})

    def edit(base):
        assert (
            host_call(
                server,
                "canvas.source.edit",
                address
                | dict(
                    base=base,
                    request_id=request(),
                    patches=[
                        dict(
                            file="artifact.md",
                            start_byte=0,
                            end_byte=0,
                            text="Sample edit.\n\n",
                        )
                    ],
                ),
            )["revision"]
            == base + 1
        )
        expect(stage).to_have_attribute("data-published-revision", str(base + 1))

    def wait_cursors(expected):
        deadline = time.monotonic() + 10
        while cursors() != expected and time.monotonic() < deadline:
            time.sleep(0.05)
        assert cursors() == expected

    if check_feeds:
        params = dict(
            name="edits",
            debounce_s=120,
            source={"canvas": {"owner": a, "id": aid}, "interval_s": 1},
        )
        for window, turn_count in ((page, 3), (other, 1)):
            window.locator("#input").fill(f"/mcp feed_start {json.dumps(params)}")
            window.locator("#send").click()
            turns_done(window, turn_count)
            reply = window.locator(".row.prose .md").last.text_content().strip()
            assert reply.startswith("mcp ok: "), reply
            assert json.loads(reply.removeprefix("mcp ok: "))["feed"]["cursor"] == 1
        assert cursors() == {a: 1, b: 1}

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    messages = stage.locator(".canvas-messages")
    summary = messages.locator("summary")
    select = messages.get_by_role("combobox", name="Recipient")
    details = stage.locator(".canvas-notice-details")
    status = stage.locator(".canvas-v5-notice-status")
    source = stage.get_by_role("button", name="Source", exact=True)
    textarea = stage.get_by_role("textbox", name="artifact.md")
    frame = stage.frame_locator("iframe[data-canvas-frame]")

    def human():
        textarea.press("Alt+Enter")

    def activate(locator):
        if mobile:
            locator.tap()
        else:
            locator.click()

    def shot(target, name):
        target.scroll_into_view_if_needed()
        expect(target).to_be_in_viewport()
        capture(page, f"{name}-{width}")

    activate(summary)
    expect(select).to_have_value(picker_label(select, a))
    label_a = picker_label(select, a)
    label_b = picker_label(select, b)
    activate(source)
    expect(textarea).to_be_visible()
    context.set_offline(True)
    sockets[-1].close()
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    human()
    pick(select, label_b, touch=mobile)
    expect(select).to_have_value(label_b)
    expect(details).to_contain_text(label_a)
    expect(summary).to_contain_text(f"Recipient change pending · {label_b}")
    expect(summary).to_be_in_viewport()
    shot(details, "notice-pending-a-selected-b")
    expect(summary).to_be_in_viewport()

    context.set_offline(False)
    expect(summary).to_contain_text(f"{label_b} · Manual")
    expect(status).to_have_attribute("data-status", "accepted")
    if check_feeds:
        edit(1)
    human()
    expect(other.locator(".row.inbox").filter(has_text="canvas-human:")).to_have_count(
        1
    )
    expect(status).to_have_attribute("data-status", "accepted")
    activate(stage.get_by_role("button", name="Interact", exact=True))
    expect(stage).to_have_attribute("data-revision", "2" if check_feeds else "1")
    activate(frame.locator("#send"))
    expect(frame.locator("#result")).to_contain_text("accepted")
    script = json.loads(frame.locator("#result").inner_text())
    expect(
        other.locator(".row.inbox").filter(has_text=script["receipt"])
    ).to_have_count(1)

    context.set_offline(True)
    sockets[-1].close()
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    pick(select, label_a, touch=mobile)
    expect(summary).to_contain_text(f"Recipient change pending · {label_a}")
    policy = host("messages")
    host("message.settings", version=policy["version"], permission="disabled")
    context.set_offline(False)
    expect(summary).to_contain_text(f"{label_b} · Disabled")
    expect(messages.get_by_role("status")).to_contain_text("changed elsewhere")
    assert host("messages")["recipient"] == b

    if check_feeds:
        # Leave r3 eligible for both feeds. The debounce keeps any scheduled
        # delivery from masking which recipient the explicit redirect covers.
        wait_cursors({a: 1, b: 2})
        edit(2)
        before_close = cursors()
        assert before_close == {a: 1, b: 2}
    assert host_call(server, "session.close", {"log_id": b}) is None
    activate(source)
    human()
    expect(status).to_have_attribute("data-status", "undelivered")
    failed = submissions[-1]
    assert [item["recipient"] for item in submissions] == [a, b, b]
    cutoffs = [1, 2, 3] if check_feeds else [1, 1, 1]
    assert [item["cutoff"] for item in submissions] == cutoffs
    retry = details.get_by_role("button", name="Retry", exact=True)
    expect(details).to_contain_text(label_b)
    shot(retry, "notice-failed-b-actions")
    activate(retry)
    expect(retry).to_be_enabled()
    assert len(actions) == 1
    destination = details.get_by_role("combobox", name="Redirect to")
    redirect = details.get_by_role("button", name="Redirect notice")
    pick(destination, label_a, touch=mobile)
    expect(destination).to_have_value(label_a)

    if refresh:
        original = destination.element_handle()
        third = context.new_page()
        third.route("http**/*", loopback)
        third.goto(server.url)
        third.wait_for_selector("#a2[data-view=fleet]")
        c = spawn(third)
        third.close()
        assert original.evaluate(
            "(node) => node.isConnected && node === document.activeElement"
        )
        expect(destination).to_have_value(label_a)
        expect(redirect).to_be_enabled()

        label_c = picker_label(destination, c)
        pick(destination, label_c, touch=mobile)
        expect(destination).to_have_value(label_c)
        assert host_call(server, "session.close", {"log_id": c}) is None
        expect(destination).to_have_value(picker_label(destination, ""))
        activate(destination)
        expect(details.get_by_role("option", name=label_c, exact=True)).to_have_count(0)
        destination.press("Escape")
        expect(redirect).to_be_disabled()
        assert len(actions) == 1
        shot(destination, "notice-redirect-choice-invalidated")

        pick(destination, label_a, touch=mobile)
        expect(destination).to_have_value(label_a)
        host_call(
            server, "session.rename", {"log_id": a, "handle": "renamed-recipient"}
        )
        expect(destination).to_have_value("renamed-recipient")
        expect(destination).to_be_focused()
        expect(redirect).to_be_enabled()
        shot(redirect, "notice-redirect-choice-retained")
        print(
            f"At {width}px: kept {a} through recipient refresh, cleared closed {c}, then kept renamed {a}"
        )

    if check_feeds:
        before_redirect = cursors()
        assert before_redirect == {a: 1}
        b_coverage = coverage().get(b, {})
        assert b_coverage == {"accepted": [2]}
        shot(redirect, "notice-explicit-destination-a")
    activate(redirect)
    expect(
        page.locator(".row.inbox").filter(has_text=failed["request_id"])
    ).to_have_count(1)
    page.reload(wait_until="domcontentloaded")
    expect(status).to_have_attribute("data-status", "accepted")
    # Capture the acknowledged status after the chat restores its scroll position.
    capture(status, f"notice-resolved-after-reload-{width}")

    assert withheld and len(actions) == 2 and len(submissions) == 3
    assert actions[0][1]["attempt"] == actions[1][1]["attempt"] == 0
    receipts = [
        host(
            "notice.receipt", request_id=item["request_id"], recipient=item["recipient"]
        )
        for item in submissions
    ]
    assert [item["status"] for item in receipts] == ["accepted"] * 3
    assert [item["receipt"]["recipient"] for item in receipts] == [a, b, a]
    assert [item["receipt"]["attempt"] for item in receipts] == [0, 0, 1]
    assert [item["receipt"]["original_recipient"] for item in receipts] == [a, b, b]
    assert [item["receipt"]["cutoff"] for item in receipts] == cutoffs
    assert [item["receipt"]["id"] for item in receipts] == [
        item["request_id"] for item in submissions
    ]
    assert host("messages")["recipient"] == b
    assert host("messages")["permission"] == "disabled"
    if check_feeds:
        assert receipts[1]["receipt"]["revision_ids"] == [2]
        assert receipts[2]["receipt"]["revision_ids"] == [2, 3]
        wait_cursors({a: 3})
        assert coverage().get(b, {}) == b_coverage
        assert coverage()[a]["accepted"] == [2, 3]
        print(
            "Persisted feed cursors before close, before redirect, after redirect",
            before_close,
            before_redirect,
            cursors(),
            "closed B coverage",
            b_coverage,
        )
    for target, indexes in ((a, [0, 2]), (b, [1])):
        store = server.root / ".aegis" / "state" / "transcripts" / (target + ".jsonl")
        records = [json.loads(line) for line in store.read_text().splitlines()]
        direct_turns = [
            record
            for record in records
            if record.get("kind") == "send" and not record.get("inbox")
        ]
        assert len(direct_turns) == (2 if target == a else 0) + int(check_feeds)
        headers = [
            message["header"]
            for record in records
            for message in record.get("inbox", [])
        ]
        for index, result in enumerate(receipts):
            assert headers.count(result["receipt"]["inbox_id"]) == int(index in indexes)
        assert sum(script["receipt"] in header for header in headers) == int(
            target == b
        )
        if check_feeds:
            assert not any(
                header.startswith("> from feed:edits ") for header in headers
            )
    print("Human receipts", receipts, "owner actions", actions, "script", script)


def test_canvas_revision_feeds_share_only_recipient_coverage(server, browser):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    for page in (desktop, phone):
        page.goto(server.url)
        page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(desktop), spawn(phone)

    def tool(page, op, **args):
        reply = page.locator(".row.prose .md").filter(has_text="mcp ")
        before = reply.count()
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        if page is phone:
            page.locator("#send").tap()
        else:
            page.locator("#input").press("Enter")
        expect(reply).to_have_count(before + 1, timeout=10000)
        result = reply.last.text_content().strip()
        assert result.startswith("mcp ok: "), result
        return json.loads(result.removeprefix("mcp ok: "))

    draft = tool(desktop, "artifact_create", title="Revision coverage")
    source = Path(draft["paths"]["artifact.md"])
    source.write_text("# Feed document")
    tool(desktop, "artifact_send", id=draft["id"])
    address = {"log_id": a, "artifact_id": draft["id"]}
    state = server.root / ".aegis" / "state"

    def host(op, **params):
        return host_call(server, "canvas.runtime." + op, address | params)

    def edit(base, label):
        result = host_call(
            server,
            "canvas.source.edit",
            address
            | {
                "base": base,
                "request_id": str(uuid4()),
                "patches": [
                    {
                        "file": "artifact.md",
                        "start_byte": 0,
                        "end_byte": 0,
                        "text": label + "\n\n",
                    }
                ],
            },
        )
        assert result["revision"] == base + 1

    def human(recipient, cutoff):
        result = host(
            "notice.send",
            request_id=str(uuid4()),
            recipient=recipient,
            cutoff=cutoff,
            local_unpublished=False,
        )
        assert result["status"] == "accepted"
        return result["receipt"]

    def sent(recipient):
        transcript = state / "transcripts" / (recipient + ".jsonl")
        return [
            message
            for record in map(json.loads, transcript.read_text().splitlines())
            for message in record.get("inbox", [])
        ]

    def revisions(messages):
        return [
            json.loads(line)
            for msg in messages
            for line in msg["body"].splitlines()
            if line.startswith('{"revision":')
        ]

    edit(1, "Saved without a feed")
    assert sent(a) == sent(b) == []
    ref = {"id": draft["id"], "owner": a}
    started = tool(
        desktop,
        "feed_start",
        name="edits",
        debounce_s=2,
        source={"canvas": ref, "interval_s": 1},
    )
    assert started["feed"]["cursor"] == 2
    assert started["feed"]["canvas"]["authors"] == ["person"]
    explicit = tool(
        phone,
        "feed_start",
        name="agent-edits",
        debounce_s=0,
        source={"canvas": ref | {"authors": [a]}, "interval_s": 1},
    )
    assert explicit["feed"]["cursor"] == 2

    policy = host("messages")
    host("message.settings", version=policy["version"], recipient=b)
    edit(2, "Human wins")
    first = human(a, 3)
    assert first["revision_ids"] == [3]
    turns_done(desktop, 4)
    assert human(a, 3).get("revision_ids", []) == []
    turns_done(desktop, 5)

    desktop.locator("#input").fill("/busy 60")
    desktop.locator("#input").press("Enter")
    expect(desktop.locator(".row.tool.running")).to_be_visible()
    edit(3, "Busy one")
    edit(4, "Busy two")
    expect(desktop.locator(".row.inbox").filter(has_text="feed:edits")).to_have_count(0)
    host_call(server, "session.interrupt", {"log_id": a})
    expect(desktop.locator(".row.inbox").filter(has_text="feed:edits")).to_have_count(
        1,
        timeout=10000,
    )
    assert [r["revision"] for r in revisions(sent(a))] == [3, 4, 5]
    assert human(a, 5).get("revision_ids", []) == []
    assert host("messages")["recipient"] == b

    refresh = tool(desktop, "artifact_refresh", id=draft["id"], request_id=str(uuid4()))
    assert refresh["copy"]["base"] == 5
    Path(refresh["copy"]["paths"]["artifact.md"]).write_text("# Agent correction")
    copy = tool(desktop, "artifact_read", id=draft["id"])
    assert (
        tool(
            desktop, "artifact_update", id=draft["id"], base=5, request_id=str(uuid4())
        )["revision"]
        == 6
    )
    expect(
        phone.locator(".row.inbox").filter(has_text="feed:agent-edits")
    ).to_have_count(
        1,
        timeout=10000,
    )
    assert [r["revision"] for r in revisions(sent(a))] == [3, 4, 5]
    assert revisions(sent(b)) == [
        {
            "revision": 6,
            "author": {
                "kind": "agent",
                "session": a,
                "handle": copy["history"][0]["author"]["handle"],
            },
        }
    ]
    capture(desktop, "revision-feed-desktop")
    capture(phone, "revision-feed-phone")
    server.stop()
    server.start()
    desktop.goto(f"{server.url}#s={a}")
    phone.goto(f"{server.url}#s={b}")
    for page in (desktop, phone):
        page.wait_for_selector("#conn-dot.ready", state="attached")
    assert tool(desktop, "feed_list")[0]["cursor"] == 6
    assert tool(phone, "feed_list")[0]["cursor"] == 6
    edit(6, "After restart")
    expect(desktop.locator(".row.inbox").filter(has_text="feed:edits")).to_have_count(
        2,
        timeout=10000,
    )
    assert [r["revision"] for r in revisions(sent(a))] == [3, 4, 5, 7]
    assert [r["revision"] for r in revisions(sent(b))] == [6]
    print("Canvas revision receipts A", sent(a))
    print("Canvas revision receipts B", sent(b))
    assert tool(desktop, "feed_cancel", name="edits") is not None
    assert tool(phone, "feed_cancel", name="agent-edits") is not None
    assert tool(desktop, "feed_list") == tool(phone, "feed_list") == []
    edit(7, "Saved after cancel")
    assert [r["revision"] for r in revisions(sent(a))] == [3, 4, 5, 7]


async def test_canvas_feed_recovers_accepted_batch_before_human_retry(
    world,  # noqa: F811
    monkeypatch,
):
    from .conftest import until
    from .test_agents import inbox

    a, b = await world.spawn(), await world.spawn()
    address, _ = await publish(a, "Revision receipt recovery")
    for session in (a, b):
        reply = await turn(
            session,
            mcp(
                "feed_start",
                name="edits",
                debounce_s=0,
                source={
                    "canvas": {"id": address["artifact_id"], "owner": a.log_id},
                    "interval_s": 1,
                },
            ),
        )
        assert reply.startswith("mcp ok: "), reply

    accept = a.accept_durable_inbox
    fail_human = True
    lost_feed = []

    def interrupted(header, body, **kwargs):
        if kwargs.get("by_person") and fail_human:
            raise OSError("synthetic inbox rejection")
        result = accept(header, body, **kwargs)
        if header.startswith("> from feed:") and not lost_feed:
            lost_feed.append(header)
            raise OSError("synthetic loss after durable acceptance")
        return result

    monkeypatch.setattr(a, "accept_durable_inbox", interrupted)
    async with Browser(browser_node(world)) as host:
        params = dict(
            request_id=request(),
            recipient=a.log_id,
            cutoff=2,
            local_unpublished=False,
        )

        async def edit(base):
            result = value(
                await host.call(
                    "canvas.source.edit",
                    **address,
                    base=base,
                    request_id=request(),
                    patches=[
                        {
                            "file": "artifact.md",
                            "start_byte": 0,
                            "end_byte": 0,
                            "text": f"Person edit {base}\n\n",
                        }
                    ],
                )
            )
            assert result["revision"] == base + 1

        await edit(1)
        result = value(await call(host, "notice.send", address, **params))
        assert result["status"] == "uncertain"
        key = dict(request_id=params["request_id"], recipient=a.log_id)
        refused = value(await call(host, "notice.receipt", address, **key))
        assert refused["status"] == "undelivered"
        assert "revision_ids" not in refused["receipt"]
        await until(
            lambda: lost_feed and inbox(b), timeout=8, what="both batch acceptances"
        )

        # A's accepted batch remains in its durable inbox after the injected
        # lost acknowledgement. The retry must reconcile it before selecting.
        fail_human = False
        retried = value(await call(host, "notice.retry", address, **key, attempt=0))
        assert retried["status"] == "accepted"
        assert retried["receipt"]["id"] == params["request_id"]
        assert retried["receipt"]["cutoff"] == 2
        assert "revision_ids" not in retried["receipt"]
        await until(lambda: len(inbox(a)) == 2, timeout=8, what="A's accepted notices")
        assert sum('"revision": 2' in item["md"] for item in inbox(a)) == 1
        assert sum('"revision": 2' in item["md"] for item in inbox(b)) == 1

        fail_human = True
        second = params | {"request_id": request()}
        assert (
            value(await call(host, "notice.send", address, **second))["status"]
            == "uncertain"
        )
        redirected = value(
            await call(
                host,
                "notice.redirect",
                address,
                request_id=second["request_id"],
                recipient=a.log_id,
                attempt=0,
                new_recipient=b.log_id,
            )
        )
        assert redirected["status"] == "accepted"
        assert redirected["receipt"]["id"] == second["request_id"]
        assert redirected["receipt"]["original_recipient"] == a.log_id
        assert redirected["receipt"]["recipient"] == b.log_id
        assert "revision_ids" not in redirected["receipt"]
        await edit(2)
        await until(
            lambda: len(inbox(a)) == len(inbox(b)) == 3,
            timeout=8,
            what="independent delivery after redirect",
        )
        for session in (a, b):
            assert sum('"revision": 2' in item["md"] for item in inbox(session)) == 1
            assert sum('"revision": 3' in item["md"] for item in inbox(session)) == 1
        print("Recovered retry and redirect", refused, lost_feed, retried, redirected)


def revision_ids(bodies):
    return [
        json.loads(line)["revision"]
        for body in bodies
        for line in body.splitlines()
        if line.startswith('{"revision":')
    ]


async def edit_notice_source(host, address, revision):
    result = value(
        await host.call(
            "canvas.source.edit",
            **address,
            base=revision - 1,
            request_id=request(),
            patches=[
                {
                    "file": "artifact.md",
                    "start_byte": 0,
                    "end_byte": 0,
                    "text": f"Person edit {revision}\n\n",
                }
            ],
        )
    )
    assert result["revision"] == revision


@pytest.mark.parametrize("feed_first", [False, True], ids=["retry-first", "feed-first"])
@pytest.mark.parametrize("lost_ack", [False, True], ids=["rejected", "lost-ack"])
async def test_canvas_notice_r18_r19(world, monkeypatch, feed_first, lost_ack):  # noqa: F811
    await exercise_notice_retry(world, monkeypatch, feed_first, lost_ack)


async def exercise_notice_retry(world, monkeypatch, feed_first, lost_ack):  # noqa: F811
    from .conftest import until
    from .test_agents import inbox
    from .test_artifacts_e2e import ok

    a, b = await world.spawn(), await world.spawn()
    address, _ = await publish(a, "Revision cutoff")
    scheduler = world.app.feeds
    tick = scheduler._tick
    enabled = False

    async def gated_tick(feed):
        if enabled:
            await tick(feed)

    monkeypatch.setattr(scheduler, "_tick", gated_tick)

    async def cursors():
        return [(ok(await turn(s, mcp("feed_list"))))[0]["cursor"] for s in (a, b)]

    def revisions(s):
        return revision_ids([item["md"] for item in inbox(s)])

    async with Browser(browser_node(world)) as host:
        for revision in range(2, 18):
            await edit_notice_source(host, address, revision)
        for s in (a, b):
            started = ok(
                await turn(
                    s,
                    mcp(
                        "feed_start",
                        name="edits",
                        debounce_s=0,
                        max_items=1,
                        source={
                            "canvas": {"id": address["artifact_id"], "owner": a.log_id},
                            "interval_s": 1,
                        },
                    ),
                )
            )
            assert started["feed"]["cursor"] == 17
        await edit_notice_source(host, address, 18)
        key = dict(request_id=request(), recipient=a.log_id)
        intent = key | dict(cutoff=18, local_unpublished=False)
        accept = a.accept_durable_inbox

        def reject(header, body, **kwargs):
            assert kwargs["by_person"]
            raise OSError("reject before inbox acceptance")

        if lost_ack:

            def accept_without_ack(header, body, **kwargs):
                accept(header, body, **kwargs)
                raise OSError("lose acknowledgement after inbox acceptance")

            with monkeypatch.context() as fault:
                fault.setattr(a, "accept_durable_inbox", accept_without_ack)
                uncertain = value(await call(host, "notice.send", address, **intent))
            assert uncertain["status"] == "uncertain"
            header = uncertain["receipt"]["inbox_id"]
            assert a.durable_inbox_receipt(header) == "held"
            assert revision_ids([item["body"] for item in a.held]) == [18]
            print("Accepted at inbox but uncertain at owner", uncertain)
        else:
            with monkeypatch.context() as fault:
                fault.setattr(a, "accept_durable_inbox", reject)
                assert (
                    value(await call(host, "notice.send", address, **intent))["status"]
                    == "uncertain"
                )
            assert not a.held and revisions(a) == revisions(b) == []
            before = value(await call(host, "notice.receipt", address, **key))
            assert before["status"] == "undelivered"
            assert "revision_ids" not in before["receipt"]
        assert a.accept_durable_inbox == accept
        assert await cursors() == [17, 17]
        print("Before r19", [17, 17], revisions(a), revisions(b))
        await edit_notice_source(host, address, 19)

        async def run_feeds():
            nonlocal enabled
            enabled = True
            await until(
                lambda: revisions(a) == revisions(b) == [18, 19],
                timeout=10,
                what="both recipients receive r18 and r19",
            )
            await until(lambda: a.status == b.status == "idle", what="feed turns end")
            assert await cursors() == [19, 19]

        if feed_first:
            await run_feeds()
        if lost_ack:
            actual = value(await call(host, "notice.receipt", address, **key))
            assert actual["status"] == "accepted"
            assert (
                value(await call(host, "notice.retry", address, **key, attempt=0))
                == actual
            )
            assert value(await call(host, "notice.send", address, **intent)) == actual
        else:
            actual = value(await call(host, "notice.retry", address, **key, attempt=0))
        assert actual["status"] == "accepted"
        receipt = actual["receipt"]
        assert receipt["id"] == key["request_id"]
        assert receipt["cutoff"] == 18
        assert receipt.get("revision_ids", []) == (
            [18] if lost_ack or not feed_first else []
        )
        if not feed_first:
            await run_feeds()

        def human():
            return [item for item in inbox(a) if item["detail"].get("durable_human")]

        await until(lambda: len(human()) == 1, what="original human notice")
        assert key["request_id"] in human()[0]["title"]
        assert "through confirmed revision 18." in human()[0]["md"]
        fresh = value(
            await call(
                host,
                "notice.send",
                address,
                **(intent | dict(request_id=request(), cutoff=19)),
            )
        )
        assert fresh["status"] == "accepted"
        assert not fresh["receipt"].get("revision_ids")
        assert fresh["receipt"]["cutoff"] == 19
        assert fresh["receipt"]["inbox_id"] != receipt["inbox_id"]
        assert fresh["receipt"]["id"] != receipt["id"]
        await until(lambda: len(human()) == 2, what="fresh human notice")
        assert revisions(a) == revisions(b) == [18, 19]

        def automatic(s):
            return [row for row in inbox(s) if row["detail"].get("durable_canvas_feed")]

        assert len(automatic(a)) == (1 if lost_ack or not feed_first else 2)
        assert len(automatic(b)) == 2
        print(
            "After retry and feed", [19, 19], revisions(a), revisions(b), receipt, fresh
        )

        for s in (a, b):
            ok(await turn(s, mcp("feed_cancel", name="edits")))
            assert ok(await turn(s, mcp("feed_list"))) == []


@pytest.mark.parametrize(
    ("channel", "accepted", "lose_checkpoint"),
    [
        pytest.param("human", False, False, id="human-before-inbox"),
        pytest.param("human", True, False, id="human-after-inbox"),
        pytest.param("feed", False, False, id="feed-before-inbox"),
        pytest.param("feed", True, False, id="feed-after-inbox"),
        pytest.param("feed", True, True, id="duplicate-negative-control"),
    ],
)
def test_canvas_revision_delivery_process_restart(
    tmp_path,
    fake_claude,
    browser,  # noqa: F811
    channel,
    accepted,
    lose_checkpoint,
):
    from websockets.exceptions import ConnectionClosed

    from .test_browser import CONFIG, Server

    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    armed = tmp_path / "fault-armed"
    hit = tmp_path / "fault-hit"
    # The child exits at the actual Session acceptance boundary. All other
    # calls, including the source save and boot recovery, are the wheel code.
    (hooks / "sitecustomize.py").write_text(
        f"""
import os
from pathlib import Path
from aegis.feeds import Feeds
from aegis.session import Session

armed = Path({str(armed)!r})
hit = Path({str(hit)!r})
accept = Session.accept_durable_inbox
tick = Feeds._tick

async def gated_tick(self, feed):
    if {channel!r} != "human" or hit.exists():
        await tick(self, feed)

def interrupted(self, header, body, **kwargs):
    if kwargs.get("by_person", False) != ({channel!r} == "human") or not armed.exists():
        return accept(self, header, body, **kwargs)
    if {accepted!r}:
        accept(self, header, body, **kwargs)
    hit.write_text(header)
    armed.unlink()
    os._exit(79)

Feeds._tick = gated_tick
Session.accept_durable_inbox = interrupted
"""
    )
    server = Server(tmp_path, fake_claude)  # noqa: F811
    server.env["PYTHONPATH"] = os.pathsep.join(
        (str(hooks), os.environ.get("PYTHONPATH", ""))
    )
    phone = channel == "feed"
    page = browser.new_page(
        viewport={"width": 390, "height": 844}
        if phone
        else {"width": 1280, "height": 900},
        has_touch=phone,
        is_mobile=phone,
    )

    def tool(op, **params):
        replies = page.locator(".row.prose .md").filter(has_text="mcp ")
        before = replies.count()
        page.locator("#input").fill(f"/mcp {op} {json.dumps(params)}")
        if phone:
            page.locator("#send").tap()
        else:
            page.locator("#input").press("Enter")
        expect(replies).to_have_count(before + 1, timeout=10000)
        answer = replies.last.text_content().strip()
        assert answer.startswith("mcp ok: "), answer
        return json.loads(answer.removeprefix("mcp ok: "))

    try:
        server.start()
        page.goto(server.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        owner = spawn(page)
        draft = tool("artifact_create", title="Restart at inbox acceptance")
        Path(draft["paths"]["artifact.md"]).write_text("# Synthetic restart")
        tool("artifact_send", id=draft["id"])
        address = dict(log_id=owner, artifact_id=draft["id"])
        started = tool(
            "feed_start",
            name="edits",
            debounce_s=0,
            source={"canvas": {"id": draft["id"]}, "interval_s": 1},
        )
        assert started["feed"]["cursor"] == 1

        def edit(base):
            assert (
                host_call(
                    server,
                    "canvas.source.edit",
                    address
                    | dict(
                        base=base,
                        request_id=request(),
                        patches=[
                            dict(
                                file="artifact.md",
                                start_byte=0,
                                end_byte=0,
                                text="Edit\n\n",
                            )
                        ],
                    ),
                )["revision"]
                == base + 1
            )

        def notice(op, **params):
            return host_call(server, "canvas.runtime.notice." + op, address | params)

        state = server.root / ".aegis" / "state"
        document = state / "canvas-v5" / owner / (draft["id"] + ".json")
        key = dict(request_id=request(), recipient=owner)
        armed.touch()
        edit(1)
        if channel == "human":
            with pytest.raises(ConnectionClosed):
                notice("send", **key, cutoff=2, local_unpublished=False)
        assert server.proc.wait(timeout=10) == 79
        server.drain.join(timeout=10)
        header = hit.read_text()
        coverage = json.loads(document.read_text())["revision_coverage"][owner]
        assert coverage.get("accepted", []) == []
        assert coverage["pending"] == {"header": header, "revision_ids": [2]}
        (saved_feed,) = json.loads((state / "feeds.json").read_text())
        assert saved_feed["pos"]["revision"] == 1
        print(
            "At process exit",
            channel,
            accepted,
            "cursor",
            saved_feed["pos"]["revision"],
            coverage,
        )

        if lose_checkpoint:
            # Remove the link between the accepted inbox row and the staged
            # revisions. The same scheduler should now deliver r2 twice.
            staged = json.loads(document.read_text())
            del staged["revision_coverage"][owner]["pending"]
            document.write_text(json.dumps(staged))

        server.start()
        page.goto(f"{server.url}#s={owner}")
        page.wait_for_selector("#conn-dot.ready", state="attached")
        if channel == "human":
            receipt = notice("receipt", **key)
            assert receipt["status"] == ("accepted" if accepted else "undelivered")
            result = notice("retry", **key, attempt=0)
            assert result["status"] == "accepted"
            assert result["receipt"]["inbox_id"] == header
            assert result["receipt"]["cutoff"] == 2

        rows = page.locator(".row.inbox").filter(has_text='"revision": 2')
        expect(rows).to_have_count(2 if lose_checkpoint else 1, timeout=10000)
        expect(page.locator(".row.tool.running")).to_have_count(0)
        edit(2)
        expect(
            page.locator(".row.inbox").filter(has_text='"revision": 3')
        ).to_have_count(1, timeout=10000)
        assert tool("feed_list")[0]["cursor"] == 3
        transcript = state / "transcripts" / (owner + ".jsonl")
        messages = [
            msg
            for record in map(json.loads, transcript.read_text().splitlines())
            for msg in record.get("inbox", [])
        ]
        observed = revision_ids([msg["body"] for msg in messages])

        def check(ids):
            assert ids == [2, 3], ids

        if lose_checkpoint:
            with pytest.raises(AssertionError, match=r"\[2, 2, 3\]"):
                check(observed)
        else:
            check(observed)
        assert sum(msg["header"] == header for msg in messages) == int(
            accepted or channel == "human"
        )
        assert json.loads(document.read_text())["revision_coverage"][owner] == {
            "accepted": [2, 3]
        }
        print("After process restart", channel, accepted, "cursor 3", observed)
        tool("feed_cancel", name="edits")
        assert tool("feed_list") == []
        if not lose_checkpoint:
            capture(page, f"revision-restart-{channel}-{accepted}")
    finally:
        server.stop()
        page.close()


async def test_canvas_notice_redirect_reselects_other_live_feed(
    world,  # noqa: F811
    monkeypatch,
):
    from aegis.canvas_v5_ops import document

    from .conftest import until
    from .test_agents import inbox
    from .test_artifacts_e2e import ok

    a, b = await world.spawn(), await world.spawn()
    address, _ = await publish(a, "Independent recipients")
    scheduler = world.app.feeds
    tick = scheduler._tick
    enabled = False

    async def gated_tick(feed):
        if enabled:
            await tick(feed)

    monkeypatch.setattr(scheduler, "_tick", gated_tick)

    async def cursor(s):
        return ok(await turn(s, mcp("feed_list")))[0]["cursor"]

    def batches(s):
        return [
            row["md"]
            for row in inbox(s)
            if row["detail"].get("durable_canvas_feed")
            or row["detail"].get("durable_human")
        ]

    def reject(*args, **kwargs):
        raise OSError("reject B before inbox acceptance")

    for s in (a, b):
        ok(
            await turn(
                s,
                mcp(
                    "feed_start",
                    name="edits",
                    debounce_s=0,
                    max_items=1,
                    source={
                        "canvas": {
                            "id": address["artifact_id"],
                            "owner": a.log_id,
                            "authors": ["person"],
                        },
                        "interval_s": 1,
                    },
                ),
            )
        )
    async with Browser(browser_node(world)) as host:
        await edit_notice_source(host, address, 2)
        first = value(
            await call(
                host,
                "notice.send",
                address,
                request_id=request(),
                recipient=a.log_id,
                cutoff=2,
                local_unpublished=False,
            )
        )
        assert first["receipt"]["revision_ids"] == [2]
        artifact = {"id": address["artifact_id"]}
        assert (
            ok(
                await turn(a, mcp("artifact_refresh", **artifact, request_id=request()))
            )["copy"]["base"]
            == 2
        )
        copy = ok(await turn(a, mcp("artifact_read", **artifact)))["copy"]
        Path(copy["paths"]["artifact.md"]).write_text("# Agent revision")
        assert (
            ok(
                await turn(
                    a, mcp("artifact_update", **artifact, base=2, request_id=request())
                )
            )["revision"]
            == 3
        )
        await edit_notice_source(host, address, 4)
        key = dict(request_id=request(), recipient=b.log_id)
        with monkeypatch.context() as fault:
            fault.setattr(b, "accept_durable_inbox", reject)
            failed = value(
                await call(
                    host,
                    "notice.send",
                    address,
                    **key,
                    cutoff=4,
                    local_unpublished=False,
                )
            )
        assert failed["status"] == "uncertain"
        assert failed["receipt"]["revision_ids"] == [2, 4]
        assert await cursor(b) == 1
        assert not batches(b)
        _, staged = document(a, address["artifact_id"])
        b_coverage = staged["revision_coverage"][b.log_id]
        assert b_coverage["pending"]["revision_ids"] == [2, 4]
        assert not b_coverage.get("accepted")
        redirected = value(
            await call(
                host,
                "notice.redirect",
                address,
                **key,
                attempt=0,
                new_recipient=a.log_id,
            )
        )
        assert redirected["status"] == "accepted"
        receipt = redirected["receipt"]
        assert receipt["id"] == key["request_id"]
        assert receipt["inbox_id"] == failed["receipt"]["inbox_id"]
        assert receipt["original_recipient"] == b.log_id
        assert receipt["recipient"] == a.log_id
        assert receipt["cutoff"] == 4 and receipt["attempt"] == 1
        assert receipt["revision_ids"] == [4]
        assert value(await call(host, "notice.receipt", address, **key)) == redirected
        assert await cursor(b) == 1
        assert not batches(b)
        _, staged = document(a, address["artifact_id"])
        assert staged["revision_coverage"][b.log_id] == b_coverage
        assert revision_ids(batches(a)) == [2, 4]
        print("Redirect", receipt, "B cursor 1 -> 1", revision_ids(batches(b)))

        enabled = True
        await until(
            lambda: revision_ids(batches(b)) == [2, 4], timeout=10, what="B's own feed"
        )
        await until(lambda: a.status == b.status == "idle", what="feed turns end")
        assert await cursor(a) == await cursor(b) == 4
        for s in (a, b):
            assert revision_ids(batches(s)) == [2, 4]
            assert len(batches(s)) == 2
            assert sum(key["request_id"] in body for body in batches(s)) == int(s is a)
            ok(await turn(s, mcp("feed_cancel", name="edits")))
        print(
            "Redirect final cursors",
            [4, 4],
            revision_ids(batches(a)),
            revision_ids(batches(b)),
        )


@pytest.mark.parametrize("order", ["queued", "confirmed", "recovered", "draft"])
def test_notice_cut_preserves_source_ranges(server, browser, order):  # noqa: F811
    with browser.new_context() as context:
        context.add_init_script("""(() => {
          const Native = WebSocket;
          window.WebSocket = class extends Native {
            constructor(url, ...args) {
              const address = new URL(url, location.href);
              // Playwright's proxy must not open a socket for an offline profile.
              if (!navigator.onLine) address.searchParams.set("offline-test", "1");
              super(address.href, ...args);
            }
          };
          window.sourceEvents = [];
          for (const type of ["beforeinput", "input"]) {
            document.addEventListener(type, event => {
              const el = event.target;
              if (el.getAttribute("aria-label") === "artifact.md") {
                window.sourceEvents.push([type, event.inputType, event.isTrusted,
                  el.selectionStart, el.selectionEnd, el.value]);
              }
            });
          }
        })()""")
        sockets, writes, notices = [], [], []

        def proxy(ws):
            sockets.append(ws)
            upstream = ws.connect_to_server()

            def send(raw):
                message = json.loads(raw)
                if message.get("op") == "canvas.source.edit":
                    writes.append(message["params"])
                if message.get("op") == "canvas.runtime.notice.send":
                    notices.append(message["params"])
                upstream.send(raw)

            ws.on_message(send)

        context.route_web_socket("**/ws", proxy)
        page = context.new_page()
        page.goto(server.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        wait_for_device_copy(page)
        owner = spawn(page)

        def command(number, op, args):
            page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
            page.locator("#send").click()
            turns_done(page, number)
            return page.locator(".row.prose .md").last.text_content().strip()

        draft = json.loads(
            command(
                1, "artifact_create", {"title": "Synthetic notice cuts"}
            ).removeprefix("mcp ok: ")
        )
        md, css, js = "artifact.md", "artifact.css", "artifact.js"
        original = {md: "Café Café Fin\r\n", css: "/* css */\r\n", js: "// 🐈\r\n"}
        for file, text in original.items():
            Path(draft["paths"][file]).write_bytes(text.encode())
        aid = draft["id"]
        command(2, "artifact_send", {"id": aid})
        address = {"log_id": owner, "artifact_id": aid}

        def call(op, **params):
            return host_call(server, "canvas.source." + op, address | params)

        def patch(file, start, end, text):
            return dict(file=file, start_byte=start, end_byte=end, text=text)

        def check(revision, text, stylesheet=original[css]):
            snapshot = call("read", revision=revision)
            assert snapshot["revision"] == revision
            assert {
                file: value.encode() for file, value in snapshot["files"].items()
            } == {
                md: text.encode(),
                css: stylesheet.encode(),
                js: original[js].encode(),
            }

        stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
        source = stage.get_by_role("button", name="Source", exact=True)
        field = stage.get_by_role("textbox", name=md, exact=True)
        status = stage.locator(".canvas-v5-notice-status")
        policy = host_call(server, "canvas.runtime.messages", address)
        host_call(
            server,
            "canvas.runtime.message.settings",
            address | {"version": policy["version"], "permission": "disabled"},
        )
        expect(stage.locator(".canvas-messages summary")).to_contain_text("Disabled")
        source.click()
        expect(field).to_have_value("Café Café Fin\n")

        if order != "confirmed":
            context.set_offline(True)
            page.wait_for_function("!navigator.onLine")
            sockets[-1].close()
            expect(page.locator("#a2")).to_have_attribute("data-offline", "")
        field.press("Control+Home")
        for _ in range(10):
            field.press("ArrowRight")
        for _ in range(3):
            field.press("Shift+ArrowRight")
        page.keyboard.insert_text("Done")
        field.press("Alt+Enter")
        if order == "confirmed":
            expect(status).to_have_attribute("data-status", "accepted")
            expect(stage).to_have_attribute("data-published-revision", "2")
            # Keep both edits in the second notice even on a slow driver.
            page.clock.install()
            page.clock.pause_at(
                page.evaluate("new Date(Date.now()+1000).toISOString()")
            )

        field.press("Control+Home")
        for _ in range(5):
            field.press("Shift+ArrowRight")
        field.press("Delete")
        expect(field).to_have_value("Café Done\n")
        for _ in range(4):
            field.press("Shift+ArrowRight")
        page.keyboard.type("Corrected")
        expect(field).to_have_value("Corrected Done\n")
        if order != "draft":
            field.press("Alt+Enter")
        if order == "confirmed":
            page.clock.resume()
        events = page.evaluate("window.sourceEvents")
        print("Source events", json.dumps(events, ensure_ascii=False))
        assert events[2:5] == [
            ["beforeinput", "deleteContentForward", True, 0, 5, "Café Café Done\n"],
            ["input", "deleteContentForward", True, 0, 0, "Café Done\n"],
            ["beforeinput", "insertText", True, 0, 4, "Café Done\n"],
        ]
        if order != "confirmed":
            expect(status).to_have_text(
                f"Notice pending ({1 if order == 'draft' else 2})"
            )
            assert call("read")["revision"] == 1
            assert not writes and not notices
            if order == "recovered":
                page.reload(wait_until="domcontentloaded")
                expect(stage).to_have_attribute("data-mode", "interact")
                expect(status).to_have_text("Notice pending (2)")
                source.click()
                expect(field).to_have_value("Corrected Done\n")
            context.set_offline(False)

        expect(status).to_have_attribute("data-status", "accepted")
        expect(stage).to_have_attribute("data-published-revision", "3")
        check(1, original[md])
        check(2, "Café Café Done\r\n")
        check(3, "Corrected Done\r\n")
        saved = call("read")
        stale = dict(
            base=2,
            request_id=str(uuid4()),
            patches=[patch(md, 0, 1, "Z"), patch(css, 0, 0, "/* stale */")],
        )
        result = call("edit", **stale)
        replay = call("edit", **stale)
        after = call("read")
        print(
            "Transactions",
            json.dumps(
                dict(
                    writes=writes,
                    notices=notices,
                    saved=saved,
                    stale=stale,
                    result=result,
                    replay=replay,
                    after=after,
                ),
                ensure_ascii=False,
            ),
        )
        assert [item["cutoff"] for item in notices] == (
            [2] if order == "draft" else [2, 3]
        )
        assert all(not item["local_unpublished"] for item in notices)
        assert len({item["request_id"] for item in notices}) == len(notices)
        assert [(item["base"], item["patches"]) for item in writes] == [
            (1, [patch(md, 12, 15, "Done")]),
            (2, [patch(md, 0, 6, ""), patch(md, 6, 11, "Corrected")]),
        ]
        assert (result["status"], result["base"], result["current"]) == (
            "conflict",
            2,
            3,
        )
        assert result["conflicts"][0]["base_range"] == [0, 6]
        other = call(
            "edit", base=2, request_id=str(uuid4()), patches=[patch(md, 6, 11, "Other")]
        )
        assert other["status"] == "conflict"
        assert other["conflicts"] == [
            dict(
                file=md,
                base_range=[6, 11],
                original="Café",
                published="Corrected",
                proposed="Other",
            )
        ]
        assert call("read") == saved
        assert replay == result
        assert after == saved

        disjoint = dict(
            base=2,
            request_id=str(uuid4()),
            patches=[patch(md, 12, 16, "End"), patch(css, 0, 0, "/* current */")],
        )
        accepted = call("edit", **disjoint)
        print("Disjoint", json.dumps(dict(request=disjoint, result=accepted)))
        assert accepted == {"status": "ok", "revision": 4}
        assert call("edit", **disjoint) == accepted
        check(4, "Corrected End\r\n", "/* current */" + original[css])
