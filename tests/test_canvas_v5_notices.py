"""Owner-bound human notices against a served Canvas and durable inbox."""

import json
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
from .test_canvas_document_browser import capture, host_call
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
        return host_call(server, "canvas.runtime_" + op, address | params)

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
        "message_settings",
        version=policy["version"],
        recipient=b,
        permission="disabled",
    )
    original = host("notice_send", **old)
    assert original["status"] == "accepted"
    assert original["receipt"]["recipient"] == a
    assert host("notice_send", **old) == original
    for changes in ({"recipient": b}, {"cutoff": 2}, {"local_unpublished": True}):
        assert host("notice_send", **(old | changes))["reason"] == "request_reused"

    phone.locator("#input").fill("/busy 3")
    phone.locator("#send").tap()
    expect(phone.locator(".row.tool.running")).to_be_visible()
    pending = intent(b, unpublished=True)
    delivered = host("notice_send", **pending)
    assert delivered["status"] == "accepted"
    second = host("notice_send", **intent(b))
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
        host("notice_receipt", request_id=pending["request_id"], recipient=b)
        == delivered
    )
    assert host("notice_send", **pending) == delivered
    phone.goto(f"{server.url}#s={b}")
    expect(
        phone.locator(".row.inbox").filter(has_text=pending["request_id"])
    ).to_have_count(1)

    assert host_call(server, "session.close", {"log_id": b}) is None
    failed = intent(b)
    refused = host("notice_send", **failed)
    assert (refused["status"], refused["reason"]) == (
        "undelivered",
        "recipient_unavailable",
    )
    route = dict(request_id=failed["request_id"], recipient=b, attempt=0)
    assert host("notice_retry", **route) == refused
    assert host("notice_redirect", **route, new_recipient="missing") == {
        "status": "rejected",
        "reason": "recipient_unavailable",
    }
    assert (
        host("notice_receipt", request_id=failed["request_id"], recipient=b) == refused
    )
    assert (
        host(
            "notice_redirect",
            request_id=pending["request_id"],
            recipient=b,
            attempt=0,
            new_recipient=a,
        )
        == delivered
    )
    redirected = host("notice_redirect", **route, new_recipient=a)
    assert redirected["status"] == "accepted"
    assert redirected["receipt"] == refused["receipt"] | {"recipient": a, "attempt": 1}
    assert (
        host("notice_redirect", **route, new_recipient=a)["reason"] == "route_changed"
    )
    assert host("notice_send", **failed) == redirected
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
        uncertain = value(await call(host, "notice_send", address, **params))
        assert uncertain["status"] == "uncertain"
        key = dict(request_id=params["request_id"], recipient=recipient.log_id)
        receipt = value(await call(host, "notice_receipt", address, **key))
        assert receipt == uncertain | {"status": "accepted"}
        assert (
            value(await call(host, "notice_retry", address, **key, attempt=0))
            == receipt
        )
        assert (
            value(
                await call(
                    host,
                    "notice_redirect",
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
            if message.get("op") == "canvas.runtime_notice_send":
                submitted.append(message["params"])
            if message.get("op") == "canvas.source_edit":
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
    policy = host_call(server, "canvas.runtime_messages", address)
    host_call(
        server,
        "canvas.runtime_message_settings",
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
            "canvas.runtime_notice_receipt",
            address
            | {
                "request_id": request_id,
                "recipient": owner,
            },
        )
        assert result["status"] == "accepted"
        assert result["receipt"]["cutoff"] == 1
        assert not result["receipt"]["local_unpublished"]
    saved = host_call(server, "canvas.source_read", address)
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
        return host_call(server, "canvas.source_read", address | params)

    gate["reply"] = True
    append(" α")
    expect(stage).to_have_attribute("data-published-revision", "2")
    assert len(held) == 1
    append(" β")
    textarea.press("Alt+Enter")
    expect(status).to_have_attribute("data-status", "pending")
    append(" γ")
    policy = host_call(server, "canvas.runtime_messages", address)
    host_call(
        server,
        "canvas.runtime_message_settings",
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
        "canvas.source_edit",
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
            if message.get("op") == "canvas.runtime_notice_send":
                attempts.append(message["params"])
                if drop_request:
                    return
                if drop_reply:
                    withheld.add(message["id"])
            if message.get("op") == "canvas.runtime_notice_receipt":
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
        policy = host_call(server, "canvas.runtime_messages", address)
        if changes:
            host_call(
                server,
                "canvas.runtime_message_settings",
                address | {"version": policy["version"]} | changes,
            )
        return policy

    def read(revision=None):
        params = {"revision": revision} if revision else {}
        return host_call(server, "canvas.source_read", address | params)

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
        "canvas.runtime_notice_receipt",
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
            if op == "canvas.runtime_notice_send":
                submissions.append(message["params"])
            if op in ("canvas.runtime_notice_retry", "canvas.runtime_notice_redirect"):
                actions.append((op, message["params"]))
            if op == "canvas.runtime_notice_redirect":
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
        return host_call(server, "canvas.runtime_" + op, address | params)

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    messages = stage.locator(".canvas-messages")
    summary = messages.locator("summary")
    select = messages.get_by_label("Recipient")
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
    expect(select).to_have_value(a)
    label_a = select.locator(f'option[value="{a}"]').inner_text()
    label_b = select.locator(f'option[value="{b}"]').inner_text()
    activate(source)
    expect(textarea).to_be_visible()
    context.set_offline(True)
    sockets[-1].close()
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    human()
    select.press("End")
    expect(select).to_have_value(b)
    expect(details).to_contain_text(label_a)
    expect(summary).to_contain_text(f"Recipient change pending · {label_b}")
    expect(summary).to_be_in_viewport()
    shot(details, "notice-pending-a-selected-b")
    expect(summary).to_be_in_viewport()

    context.set_offline(False)
    expect(summary).to_contain_text(f"{label_b} · Manual")
    expect(status).to_have_attribute("data-status", "accepted")
    human()
    expect(other.locator(".row.inbox").filter(has_text="canvas-human:")).to_have_count(
        1
    )
    expect(status).to_have_attribute("data-status", "accepted")
    activate(stage.get_by_role("button", name="Interact", exact=True))
    expect(stage).to_have_attribute("data-revision", "1")
    activate(frame.locator("#send"))
    expect(frame.locator("#result")).to_contain_text("accepted")
    script = json.loads(frame.locator("#result").inner_text())
    expect(
        other.locator(".row.inbox").filter(has_text=script["receipt"])
    ).to_have_count(1)

    context.set_offline(True)
    sockets[-1].close()
    expect(page.locator("#a2")).to_have_attribute("data-offline", "")
    select.press("Home")
    expect(summary).to_contain_text(f"Recipient change pending · {label_a}")
    policy = host("messages")
    host("message_settings", version=policy["version"], permission="disabled")
    context.set_offline(False)
    expect(summary).to_contain_text(f"{label_b} · Disabled")
    expect(messages.get_by_role("status")).to_contain_text("changed elsewhere")
    assert host("messages")["recipient"] == b

    assert host_call(server, "session.close", {"log_id": b}) is None
    activate(source)
    human()
    expect(status).to_have_attribute("data-status", "undelivered")
    failed = submissions[-1]
    assert [item["recipient"] for item in submissions] == [a, b, b]
    assert [item["cutoff"] for item in submissions] == [1, 1, 1]
    retry = details.get_by_role("button", name="Retry", exact=True)
    expect(details).to_contain_text(label_b)
    shot(retry, "notice-failed-b-actions")
    activate(retry)
    expect(retry).to_be_enabled()
    assert len(actions) == 1
    details.get_by_label("Redirect to").press("End")
    activate(details.get_by_role("button", name="Redirect notice"))
    expect(
        page.locator(".row.inbox").filter(has_text=failed["request_id"])
    ).to_have_count(1)
    page.reload(wait_until="domcontentloaded")
    expect(status).to_have_attribute("data-status", "accepted")
    shot(status, "notice-resolved-after-reload")

    assert withheld and len(actions) == 2 and len(submissions) == 3
    assert actions[0][1]["attempt"] == actions[1][1]["attempt"] == 0
    receipts = [
        host(
            "notice_receipt", request_id=item["request_id"], recipient=item["recipient"]
        )
        for item in submissions
    ]
    assert [item["status"] for item in receipts] == ["accepted"] * 3
    assert [item["receipt"]["recipient"] for item in receipts] == [a, b, a]
    assert [item["receipt"]["attempt"] for item in receipts] == [0, 0, 1]
    assert [item["receipt"]["original_recipient"] for item in receipts] == [a, b, b]
    assert [item["receipt"]["cutoff"] for item in receipts] == [1, 1, 1]
    assert [item["receipt"]["id"] for item in receipts] == [
        item["request_id"] for item in submissions
    ]
    assert host("messages")["recipient"] == b
    assert host("messages")["permission"] == "disabled"
    for target, indexes in ((a, [0, 2]), (b, [1])):
        store = server.root / ".aegis" / "state" / "transcripts" / (target + ".jsonl")
        records = [json.loads(line) for line in store.read_text().splitlines()]
        direct_turns = [
            record
            for record in records
            if record.get("kind") == "send" and not record.get("inbox")
        ]
        assert len(direct_turns) == (2 if target == a else 0)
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
        return host_call(server, "canvas.runtime_" + op, address | params)

    def edit(base, label):
        result = host_call(
            server,
            "canvas.source_edit",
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
            "notice_send",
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
    host("message_settings", version=policy["version"], recipient=b)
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
                    "canvas.source_edit",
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
        result = value(await call(host, "notice_send", address, **params))
        assert result["status"] == "uncertain"
        key = dict(request_id=params["request_id"], recipient=a.log_id)
        refused = value(await call(host, "notice_receipt", address, **key))
        assert refused["status"] == "undelivered"
        assert "revision_ids" not in refused["receipt"]
        await until(
            lambda: lost_feed and inbox(b), timeout=8, what="both batch acceptances"
        )

        # A's accepted batch remains in its durable inbox after the injected
        # lost acknowledgement. The retry must reconcile it before selecting.
        fail_human = False
        retried = value(await call(host, "notice_retry", address, **key, attempt=0))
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
            value(await call(host, "notice_send", address, **second))["status"]
            == "uncertain"
        )
        redirected = value(
            await call(
                host,
                "notice_redirect",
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
