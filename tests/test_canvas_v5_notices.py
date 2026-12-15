"""Owner-bound human notices against a served Canvas and durable inbox."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_agents import mcp, turn
from .test_artifacts_e2e import world  # noqa: F401
from .test_browser import browser, server, spawn, turns_done  # noqa: F401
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
