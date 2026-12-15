"""Exercise Canvas D2 with Chromium and two loopback TLS destinations."""

import base64
import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from collections import Counter
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest
from playwright.sync_api import expect

from .test_browser import Linked, browser, spawn, turns_done  # noqa: F401
from .test_canvas_document_browser import capture, host_call, pick

pytestmark = [pytest.mark.browser, pytest.mark.slow]

PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+a0uoAAAAASUVORK5CYII="
)
NAMES = ("first.invalid", "second.invalid")


@pytest.fixture
def network(tmp_path, fake_claude, fake_opencode):
    import aegis

    font = (
        Path(aegis.__file__).parent / "client/fonts/barlowcond-700.woff2"
    ).read_bytes()
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=first.invalid", "-addext",
            "subjectAltName=DNS:first.invalid,DNS:second.invalid",
            "-keyout", str(key), "-out", str(cert),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    requests = []
    waiting = threading.Event()
    cancelled = threading.Event()

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            requests.append(
                (
                    self.connection.getsockname()[1],
                    self.command,
                    self.path,
                    dict(self.headers),
                    body,
                )
            )
            if self.path == "/waiting":
                # Observe TCP teardown without asking OpenSSL to write while
                # reading a TLS alert from a peer that is already closing.
                transport = socket.socket(fileno=self.connection.fileno())
                try:
                    transport.settimeout(8)
                    waiting.set()
                    while transport.recv(4096):
                        pass
                except ConnectionResetError:
                    print("Waiting TLS transport reset by peer", flush=True)
                    cancelled.set()
                else:
                    print("Waiting TLS transport reached TCP EOF", flush=True)
                    cancelled.set()
                finally:
                    transport.detach()
                return
            status, mime, body_out = 200, "application/json", b'{"value":"caf\xc3\xa9"}'
            if self.path in {"/redirect", "/theme"}:
                self.send_response(307)
                self.send_header(
                    "Location",
                    second + "/land" if self.path == "/redirect" else "/css/main.css",
                )
                self.send_header("Set-Cookie", "synthetic=1")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/css/main.css":
                mime, body_out = (
                    "text/css",
                    (
                        b'@import "nested.css"; #tile { background-image: url("tile.png"); }'
                    ),
                )
            if self.path == "/css/nested.css":
                mime, body_out = (
                    "text/css",
                    (
                        b"@font-face { font-family: Fixture; font-weight: 700;"
                        b' /* bundled fixture font */ src: url("fixture.woff2") format("woff2"); }'
                        b"#tile { color: rgb(20, 40, 60); }"
                    ),
                )
            if self.path == "/css/fixture.woff2":
                mime, body_out = "font/woff2", font
            if self.path.endswith(".png"):
                mime, body_out = "image/png", PIXEL
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body_out)))
            self.send_header("Set-Cookie", "synthetic=1")
            self.end_headers()
            self.wfile.write(body_out)

        do_POST = do_GET

    with ExitStack() as stack:
        servers = [
            stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Origin))
            for _ in NAMES
        ]
        for server in servers:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
        addresses = dict(
            zip(NAMES, (server.server_port for server in servers), strict=True)
        )
        first, second = (f"https://{name}:{addresses[name]}" for name in NAMES)
        pair = Linked(tmp_path, fake_claude, fake_opencode)
        # Only the publishing server may dial the fixture. The forwarding
        # server uses the ordinary package entry point and production resolver.
        pair.beta.module = __name__
        pair.beta.env["CANVAS_TEST_TLS"] = json.dumps([str(cert), addresses])
        stack.callback(pair.stop)
        pair.start()
        yield pair, first, second, requests, waiting, cancelled


def fixture_main():
    from aegis.canvas_runtime import CanvasRuntime
    from aegis.cli import main

    cert, addresses = json.loads(os.environ["CANVAS_TEST_TLS"])
    original = CanvasRuntime.__init__

    async def resolve(name, port):
        if addresses.get(name) != port:
            raise ValueError("outside the synthetic origins")
        return ["127.0.0.1"]

    def inject(runtime, app):
        original(runtime, app)
        runtime.https.resolve = resolve
        runtime.https.verify = ssl.create_default_context(cafile=cert)

    with patch.object(CanvasRuntime, "__init__", inject):
        main()


def publish(page, title, first, second, turn):
    def mcp(number, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#input").press("Enter")
        turns_done(page, number)

    mcp(turn, "artifact_create", {"title": title})
    line = page.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(line.removeprefix("mcp ok: "))
    md = f"""
<link rel="stylesheet" href="{first}/theme">
<iframe src="{first}/nested"></iframe>
<img id="photo" src="{first}/photo.png" alt="Photo">
<img id="dynamic" alt="Dynamic">
<img id="wrong" src="{second}/wrong.png" alt="Wrong origin">
<svg width="8" height="8"><image href="{first}/svg.png" width="8" height="8"/></svg>
<p id="tile">Result <output id="result">Ready</output></p>
<span id="font" style="font: 700 28px Fixture, monospace">MMMMMMMM</span>
<form id="lookup"><label>Lookup <input id="query" value="café"></label>
<button id="get" type="button">GET fixture</button></form>
<button id="post">POST fixture</button>
<button id="redirect">Redirect</button> <button id="waiting">Wait</button>
"""
    script = f"""
const result = document.getElementById('result');
const call = async (path, method, body, origin = {json.dumps(first)}) => {{
  result.textContent = 'Pending';
  try {{
    const response = await fetch(origin + path, {{
      method, body, credentials: 'include',
      headers: {{'Content-Type': 'text/plain', 'Authorization': 'synthetic', 'Cookie': 'synthetic'}}
    }});
    const payload = await response.json();
    result.textContent = response.status + ' ' + payload.value;
  }} catch (error) {{ result.textContent = 'Denied: ' + error.message; }}
}};
document.getElementById('get').onclick = () => {{
  if (document.getElementById('query').value === 'café') return call('/get', 'GET');
  result.textContent = 'Edit the lookup';
}};
document.getElementById('post').onclick = () => {{
  document.getElementById('dynamic').src = {json.dumps(first + "/dynamic.png")};
  document.getElementById('dynamic').style.backgroundImage = 'url({first}/dynamic-style.png)';
  return call('/post', 'POST', 'synthetic café');
}};
document.getElementById('redirect').onclick = () => call('/redirect', 'POST', 'redirect data');
document.getElementById('waiting').onclick = () => call('/waiting', 'GET', null, {json.dumps(second)});
"""
    Path(draft["paths"]["artifact.md"]).write_text(md)
    Path(draft["paths"]["artifact.js"]).write_text(script)
    mcp(turn + 1, "artifact_send", {"id": draft["id"]})
    expect(page.locator(".row.prose .md").last).to_contain_text("mcp ok:")
    return draft["id"]


@pytest.mark.parametrize("theme", ["ink", "logbook"])
def test_decision_d2_owner_grants_across_windows(network, browser, theme):  # noqa: F811
    exercise_network_grants(network, browser, theme)


def exercise_network_grants(network, browser, theme):  # noqa: F811
    pair, first, second, requests, waiting, cancelled = network
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    native = []

    def setup(page):
        page.add_init_script(f"localStorage.setItem('aegis.theme', '{theme}')")
        page.on(
            "request",
            lambda request: (
                native.append(request.url) if ".invalid:" in request.url else None
            ),
        )

    setup(desktop)
    setup(phone)
    desktop.goto(pair.beta.url)
    desktop.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(desktop)
    aid = publish(desktop, "Connected", first, second, 1)
    other = publish(desktop, "Independent", first, second, 3)
    phone.goto(pair.alpha.url)
    phone.locator(f"#tablist .tab[data-id='beta/{lid}']").click()

    def stage(page, artifact=aid):
        return page.locator(f'.row[data-id="{artifact}"] .canvas-v5')

    def frame(page, artifact=aid):
        return stage(page, artifact).frame_locator("iframe[data-canvas-frame]")

    def click(page, button, artifact=aid):
        stage(page, artifact).scroll_into_view_if_needed()
        control = frame(page, artifact).get_by_role("button", name=button, exact=True)
        if page == desktop:
            control.click(timeout=10000)
        else:
            control.evaluate("node => node.scrollIntoView({block: 'center'})")
            # The floating transcript navigator is outside the scrollport.
            # Center in the unobstructed part with a regular transcript scroll.
            frame_selector = f'.row[data-id="{artifact}"] iframe[data-canvas-frame]'
            geometry = page.wait_for_function(
                """([selector, id]) => {
                    const frame = document.querySelector(selector);
                    const button = frame?.contentDocument?.getElementById(id);
                    if (!button) return false;
                    const transcript = document.querySelector('#tr');
                    const nav = document.querySelector('#nav');
                    const bounds = transcript.getBoundingClientRect();
                    const navTop = nav.hidden ? bounds.bottom : nav.getBoundingClientRect().top;
                    const outer = frame.getBoundingClientRect();
                    const inner = button.getBoundingClientRect();
                    const x = outer.left + inner.left + inner.width / 2;
                    const y = outer.top + inner.top + inner.height / 2;
                    const bottom = Math.min(bounds.bottom, navTop);
                    if (y < bounds.top + 24 || y > bottom - 48) {
                        transcript.scrollBy(0, y - (bounds.top + bottom) / 2);
                        return false;
                    }
                    return document.elementFromPoint(x, y) === frame && {y, bottom};
                }""",
                arg=[frame_selector, control.get_attribute("id")],
            ).json_value()
            print(f"Phone {button} hit target above navigation: {geometry}", flush=True)
            control.tap(timeout=10000)

    def result(page, text, artifact=aid):
        expect(frame(page, artifact).locator("#result")).to_contain_text(text)

    def toggle(page):
        stage(page).locator(".canvas-network summary").click()

    def grant(page, origin):
        controls = stage(page).locator(".canvas-network")
        controls.get_by_role("textbox", name="HTTPS origin").fill(origin)
        controls.get_by_role("button", name="Grant access").click()
        expect(controls.locator("code", has_text=origin)).to_be_visible()

    def counts():
        return Counter((port, method, route) for port, method, route, _, _ in requests)

    def font_width(page):
        return (
            frame(page)
            .locator("#font")
            .evaluate("""async node => {
            await node.ownerDocument.fonts.ready;
            const range = node.ownerDocument.createRange();
            range.selectNodeContents(node);
            return range.getBoundingClientRect().width;
        }""")
        )

    for page, artifact in ((desktop, aid), (desktop, other), (phone, aid)):
        print(
            "Checking initial denial:",
            "direct" if page == desktop else "linked",
            artifact,
            flush=True,
        )
        try:
            click(page, "GET fixture", artifact)
        except Exception:
            capture(page, f"d2-{theme}-initial-failure")
            raise
        result(page, "Denied:", artifact)
        expect(frame(page, artifact).locator("#photo")).not_to_have_attribute(
            "src", re.compile(r"^blob:")
        )
        expect(frame(page, artifact).locator("iframe")).to_have_count(0)
    fallback = {page: font_width(page) for page in (desktop, phone)}
    query = frame(desktop).locator("#query")
    query.fill("other")
    click(desktop, "GET fixture")
    result(desktop, "Edit the lookup")
    query.fill("café")

    def messaging(artifact):
        return host_call(
            pair.beta,
            "canvas.runtime.messages",
            {"log_id": lid, "artifact_id": artifact},
        )

    def assert_independent_permissions():
        assert messaging(aid)["permission"] == "manual"
        assert messaging(other)["permission"] == "disabled"

    other_controls = stage(desktop, other).locator(".canvas-messages")
    other_controls.locator("summary").click()
    pick(other_controls.get_by_role("combobox", name="Script messaging"), "Disabled")
    expect(other_controls.locator("summary")).to_contain_text("Disabled")
    assert_independent_permissions()
    assert not counts()
    print("Blocked initially: 0 origin requests, direct and linked")
    toggle(phone)
    grant(phone, first)
    toggle(desktop)
    expect(stage(desktop).locator(".canvas-network code")).to_have_text(first)
    capture(phone, f"d2-{theme}-phone-granted")
    capture(desktop, f"d2-{theme}-desktop-granted")
    toggle(phone)
    toggle(desktop)

    for page in (desktop, phone):
        photo = frame(page).locator("#photo")
        expect(photo).to_have_js_property("naturalWidth", 1)
        expect(frame(page).locator("#tile")).to_have_css("color", "rgb(20, 40, 60)")
        expect(frame(page).locator("#tile")).to_have_css(
            "background-image", re.compile(r"^url\(\"blob:")
        )
        expect(frame(page).locator("svg image")).to_have_attribute(
            "href", re.compile(r"^blob:")
        )
        font_frame = frame(page).locator("#font").element_handle().owner_frame()
        assert font_frame is not None
        font_frame.wait_for_function(
            """() => Array.from(document.fonts).some(
                font => font.family === 'Fixture' && font.status === 'loaded'
            )""",
            timeout=10000,
        )
        assert abs(font_width(page) - fallback[page]) > 10
        print(f"Rendered font width: {fallback[page]} -> {font_width(page)} px")
        frame(page).locator("#font").scroll_into_view_if_needed()
        capture(
            frame(page).locator("#font"),
            f"d2-{theme}-font-{'desktop' if page == desktop else 'phone'}",
        )
        click(page, "GET fixture")
        result(page, "200 café")
    click(desktop, "POST fixture")
    result(desktop, "200 café")
    expect(frame(desktop).locator("#dynamic")).to_have_js_property("naturalWidth", 1)
    expect(frame(desktop).locator("#dynamic")).to_have_css(
        "background-image", re.compile(r"^url\(\"blob:")
    )
    first_port = int(first.rsplit(":", 1)[1])
    second_port = int(second.rsplit(":", 1)[1])
    assert counts()[first_port, "GET", "/get"] == 2
    for route in (
        "/theme",
        "/css/main.css",
        "/css/nested.css",
        "/css/tile.png",
        "/css/fixture.woff2",
        "/photo.png",
        "/svg.png",
    ):
        assert counts()[first_port, "GET", route] == 2
    before = counts()
    click(desktop, "GET fixture", other)
    result(desktop, "Denied:", other)
    assert counts() == before
    click(phone, "Redirect")
    result(phone, "Denied:")
    assert counts()[first_port, "POST", "/redirect"] == 1
    assert not any(port == second_port for port, _, _ in counts())
    toggle(phone)
    grant(phone, second)
    toggle(phone)
    click(phone, "Redirect")
    result(phone, "200 café")
    assert counts()[second_port, "POST", "/land"] == 1

    toggle(phone)
    controls = stage(phone).locator(".canvas-network")
    controls.get_by_role("button", name=f"Revoke access to {first}").click()
    toggle(desktop)
    expect(stage(desktop).locator(".canvas-network code")).to_have_text([second])
    capture(phone, f"d2-{theme}-phone-revoked")
    capture(desktop, f"d2-{theme}-desktop-revoked")
    toggle(phone)
    toggle(desktop)
    for page in (desktop, phone):
        expect(frame(page).locator("#photo")).not_to_have_attribute(
            "src", re.compile(r"^blob:")
        )
    for page in (desktop, phone):
        assert font_width(page) == fallback[page]
        expect(frame(page).locator("#wrong")).to_have_js_property("naturalWidth", 1)
    before = counts()
    for page in (desktop, phone):
        click(page, "GET fixture")
        result(page, "Denied:")
    assert counts() == before
    click(phone, "Wait")
    result(phone, "Pending")
    assert waiting.wait(5)
    assert not cancelled.is_set()
    closed_at = time.monotonic()
    phone.close()
    assert cancelled.wait(5), [
        line.strip()
        for line in pair.beta.lines
        if "runtime_https done" in line or "connection closed" in line
    ][-15:]
    assert time.monotonic() - closed_at < 5
    print("Linked phone close released the waiting TCP connection", flush=True)

    row = desktop.locator(f'.row[data-id="{aid}"] .acard')
    guest_result = frame(desktop).locator("#result").element_handle()
    row.locator(".dock").click()
    pane = desktop.locator(f'.pane[data-pane="{aid}"]')
    dock_result = pane.frame_locator("iframe").locator("#result")
    expect(dock_result).to_contain_text("Denied:")
    assert dock_result.evaluate("(node, original) => node === original", guest_result)
    if not pane.locator(".canvas-network").evaluate("panel => panel.open"):
        pane.locator(".canvas-network summary").click()
    expect(pane.locator(".canvas-network code")).to_have_text(second)
    capture(desktop, f"d2-{theme}-dock")
    pane.locator(".undock").click()
    expect(pane).to_have_count(0)
    row.locator(".view").click()
    viewer = desktop.locator("#viewer .canvas-v5")
    viewer_result = viewer.frame_locator("iframe").locator("#result")
    expect(viewer_result).to_contain_text("Denied:")
    assert viewer_result.evaluate("(node, original) => node === original", guest_result)
    if not viewer.locator(".canvas-network").evaluate("panel => panel.open"):
        viewer.locator(".canvas-network summary").click()
    expect(viewer.locator(".canvas-network code")).to_have_text(second)
    capture(desktop, f"d2-{theme}-viewer")
    assert_independent_permissions()
    assert not native
    assert not any(route == "/nested" for _, _, route in counts())
    assert any(body == "synthetic café".encode() for *_, body in requests)
    assert any(
        port == second_port and body == b"redirect data"
        for port, _, _, _, body in requests
    )
    for _, _, _, headers, _ in requests:
        assert not {key.lower() for key in headers} & {
            "cookie",
            "authorization",
            "origin",
            "referer",
        }
    print("Final origin counts:", sorted(counts().items()))
    print(
        "POST body, redirect body, TLS cancellation and absence of native/credential headers verified"
    )


if __name__ == "__main__":
    fixture_main()
