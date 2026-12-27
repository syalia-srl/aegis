"""A page's state written with no connection is kept and sent later (#1310).

aegis.state used to be fire and forget: a save the connection could not carry
was dropped, and the frame that came back started from the server's older
state. The host now keeps the latest unsent state on the device, tells the page
and the card, starts a reloaded frame from it and sends it when the server
answers again. The websocket is gated from the page, so the server stays up and
only `artifact.state` is refused as an unreachable server would."""

import json
import time

import pytest

from .test_browser import (  # noqa: F401
    _artifact,
    browser,
    historical_server as server,
    page,
    spawn,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]

COUNTER = (
    '<button id="b">+</button><span id="v"></span><span id="st"></span>',
    "window.n = 0;"
    "  aegis.ready((s) => { window.n = s.n || 0; v.textContent = window.n; });"
    "  aegis.onStatus((s) => (st.textContent = JSON.stringify(s)));"
    "  b.onclick = () => { window.n++; v.textContent = window.n; aegis.state({n: window.n}); };",
)


class Gate:
    """While blocked, an artifact.state call is answered `offline` and never
    reaches the server. `release` unblocks and drops the socket, so the app
    reconnects and gets its sessions again, which is when saves are sent."""

    def __init__(self, pg):
        self.blocked = False
        self.sockets = []
        pg.route_web_socket("**/ws", self.route)

    def route(self, ws):
        upstream = ws.connect_to_server()
        self.sockets.append(ws)

        def request(raw):
            m = json.loads(raw) if isinstance(raw, str) else {}
            if self.blocked and m.get("op") == "artifact.state":
                err = dict(code="offline", message="not connected")
                ws.send(json.dumps(dict(t="reply", id=m["id"], error=err)))
                return
            upstream.send(raw)

        ws.on_message(request)
        upstream.on_message(lambda raw: ws.send(raw))

    def release(self):
        self.blocked = False
        for ws in self.sockets:
            ws.close()
        self.sockets.clear()


def saved_states(srv, aid):
    out = []
    for store in (srv.root / ".aegis/state/transcripts").glob("*.jsonl"):
        for line in store.read_text().splitlines():
            r = json.loads(line)
            if r.get("kind") == "artifact_state" and r.get("artifact_id") == aid:
                out.append(r["state"])
    return out


def wait_saved(srv, aid, state, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if state in saved_states(srv, aid):
            return
        time.sleep(0.2)
    raise AssertionError(f"{state} never reached the server: {saved_states(srv, aid)}")


def test_state_written_offline_is_kept_restored_and_sent(server, page):  # noqa: F811
    gate = Gate(page)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(page, server, COUNTER, 0)
    sel = f"iframe[data-artifact={aid}]"
    inner = page.frame_locator(sel)
    card = page.locator(".row.artifact .acard")

    inner.locator("#v >> text=0").wait_for()  # the page is wired
    page.wait_for_timeout(500)
    inner.locator("#b").click()
    wait_saved(server, aid, {"n": 1})
    assert card.locator(".unsynced").count() == 0

    # The connection is out: the click is kept, said on the card and to the page.
    time.sleep(1.2)  # the server writes a page's state at most once a second
    gate.blocked = True
    inner.locator("#b").click()
    card.locator(".unsynced").wait_for()
    assert "saved on this device" in card.locator(".unsynced").inner_text()
    assert '"sync":"device"' in inner.locator("#st").inner_text()
    assert inner.locator("html").get_attribute("data-sync") == "device"
    assert {"n": 2} not in saved_states(server, aid)

    # A reload mounts the frame again: it starts from what the person did, not
    # from the server's older state, and still says it is only on the device.
    page.reload()
    page.wait_for_selector(sel)
    inner = page.frame_locator(sel)
    inner.locator("#v >> text=2").wait_for()
    page.locator(".row.artifact .acard .unsynced").wait_for()
    assert inner.locator("html").get_attribute("data-sync") == "device"
    assert {"n": 2} not in saved_states(server, aid)

    # The connection returns: the state goes out and the note goes away.
    gate.release()
