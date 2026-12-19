"""Canvas through a real browser, server, and fake harness MCP."""

import base64
import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from websockets.sync.client import connect
from websockets.typing import Origin

from aegis.links import PROTO

from .test_browser import (  # noqa: F401
    _artifact,
    browser,
    linked,
    page,
    server,
    spawn,
    turns_done,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def picker_label(control, value):
    """Read the display label for a known session ID or file."""
    return control.page.wait_for_function(
        "({input, value}) => input.closest('pick-chip')?.options.find(o => o.value === value)?.label",
        arg={"input": control.element_handle(), "value": value},
    ).json_value()


def pick(control, label, *, touch=False):
    """Choose a visible option using the actual host control."""
    if control.get_attribute("aria-expanded") != "true":
        control.tap() if touch else control.click()
    label = control.locator("..").get_by_role("option", name=label, exact=True)
    label.tap() if touch else label.click()


def activate_canvas_guest(window, frame_selector, control, *, touch):
    """Activate a mounted guest control after transcript and iframe scrolling settle."""
    window.locator(frame_selector).wait_for(state="visible")
    button_id = control.get_attribute("id")
    control.evaluate("node => node.scrollIntoView({block: 'center'})")
    # The floating transcript navigator is outside the scrollport.
    # Center in the unobstructed part. The locator action waits for a stable target.
    target = window.wait_for_function(
        """([selector, id, touch]) => {
            const frame = document.querySelector(selector);
            const button = frame?.contentDocument?.getElementById(id);
            if (!button) return false;
            const transcript = document.querySelector('#tr');
            const nav = document.querySelector('#nav');
            const position = () => {
                const bounds = transcript.getBoundingClientRect();
                const bottom = nav.hidden ? bounds.bottom :
                    Math.min(bounds.bottom, nav.getBoundingClientRect().top);
                const outer = frame.getBoundingClientRect();
                const inner = button.getBoundingClientRect();
                return [outer.left + inner.left, outer.top + inner.top,
                    inner.left + inner.width / 2, inner.top + inner.height / 2,
                    inner.width, inner.height, bounds.top, bottom,
                ];
            };
            const [left, top, innerX, innerY, width, height, upper, bottom] = position();
            const y = top + height / 2;
            if (top < upper + 24 || top + height > bottom - 48) {
                transcript.scrollBy(0, y - (upper + bottom) / 2);
                return false;
            }
            if (document.elementFromPoint(left + width / 2, y) !== frame
                || !button.contains(frame.contentDocument.elementFromPoint(innerX, innerY))) {
                return false;
            }
            // Keep the tap actionable if a later transcript scroll covers its center.
            const reveal = () => {
                if (!frame.isConnected || !button.isConnected) return;
                const [x, top, , , width, height, upper, bottom] = position();
                const y = top + height / 2;
                if (document.elementFromPoint(x + width / 2, y) !== frame) {
                    transcript.scrollBy({top: y - (upper + bottom) / 2, behavior: 'instant'});
                }
            };
            if (touch) transcript.addEventListener('scroll', reveal);
            return {y, bottom, stop: () => transcript.removeEventListener('scroll', reveal)};
        }""",
        arg=[frame_selector, button_id, touch],
    )
    try:
        geometry = target.evaluate("({y, bottom}) => ({y, bottom})")
        print(f"Canvas {button_id} hit target above navigation: {geometry}", flush=True)
        if touch:
            control.tap(timeout=10000)
        else:
            control.click()
    finally:
        target.evaluate("target => target.stop()")
        target.dispose()


def capture(pg, name):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        pg.screenshot(path=Path(folder) / f"{name}.png")


def host_call(instance, op, params):
    token = (instance.root / ".aegis" / "state" / "token").read_text().strip()
    origin = f"http://127.0.0.1:{instance.port}"
    with connect(f"ws://127.0.0.1:{instance.port}/ws", origin=Origin(origin)) as ws:
        ws.send(json.dumps({"t": "hello", "token": token, "proto": PROTO}))
        ws.recv(timeout=10)
        ws.send(json.dumps({"t": "call", "id": 1, "op": op, "params": params}))
        while True:
            answer = json.loads(ws.recv(timeout=10))
            if answer.get("t") == "reply" and answer.get("id") == 1:
                assert "error" not in answer, answer
                return answer["result"]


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
    source = (
        "---\nstyles: extend\n---\n# Before\n\n"
        "<label>Amplitude <input id=amp type=range min=1 max=10 value=2></label>\n"
        "<button id=step>Increase</button> <output id=count></output>\n"
        "<svg id=plot width=140 height=60></svg><canvas id=paint width=50 height=20></canvas>\n"
        "<img src='https://synthetic.invalid/image' onerror='window.bad=true'>"
        "<script>document.body.dataset.bad = 'native'</script>\n"
    )
    script = """
        const amp = document.querySelector('#amp');
        const plot = document.getElementById('plot');
        const pen = document.getElementById('paint').getContext('2d');
        const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
        line.setAttribute('fill', 'none');
        line.setAttribute('stroke', 'black');
        plot.append(line);
        function draw() {
          line.setAttribute('points', '0,40 70,' + (40 - 4 * amp.value) + ' 140,40');
          document.querySelector('#count').textContent = amp.value;
          pen.fillStyle = 'red';
          pen.fillRect(0, 0, amp.value * 5, 10);
        }
        amp.addEventListener('input', draw);
        document.getElementById('step').onclick = () => { amp.valueAsNumber += 1; draw(); };
        aegis.ready(draw);
        fetch('https://synthetic.invalid/script').catch(() => {});
    """
    css = "body { font-size: 19px; color: rgb(111, 22, 33) }"
    for name, value in (("md", source), ("css", css), ("js", script)):
        Path(draft["paths"][f"artifact.{name}"]).write_text(value, encoding="utf-8")
    external = []
    page.route("https://synthetic.invalid/**", lambda route: route.abort())
    page.on(
        "request",
        lambda request: (
            external.append(request.url) if "synthetic.invalid" in request.url else None
        ),
    )
    mcp_call(2, "artifact_send", {"id": aid})
    chat_stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    chat = chat_stage.frame_locator("iframe")
    expect(chat.locator("#count")).to_have_text("2")
    expect(chat.locator("polyline")).to_have_attribute("points", "0,40 70,32 140,40")
    chat.get_by_role("button", name="Increase").click()
    expect(chat.locator("#amp")).to_have_value("3")
    expect(chat.locator("body")).not_to_have_attribute("data-bad", "native")
    font = chat.locator("body").evaluate(
        "node => { const s = getComputedStyle(node); return [s.fontSize, s.fontFamily, s.color]; }"
    )
    assert font == ["19px", "system-ui, sans-serif", "rgb(111, 22, 33)"]
    capture(page, "v5-chat-desktop")
    page.locator(f'.row[data-id="{aid}"] .acard .dock').click()
    pane = page.locator(f'.pane[data-pane="{aid}"]')
    dock = pane.frame_locator("iframe")
    expect(dock.locator("#amp")).to_have_value("3")
    dock.get_by_role("button", name="Increase").click()
    expect(dock.locator("#amp")).to_have_value("4")
    capture(page, "v5-dock-desktop")
    preview = page.locator(f'.row[data-id="{aid}"] .acard .view')
    preview.click()
    expect(pane).to_have_class(re.compile("flash"))
    pane.locator(".undock").click()
    expect(pane).to_have_count(0)
    preview.click()
    viewer_stage = page.locator("#viewer .canvas-v5")
    expect(viewer_stage).to_have_attribute("data-mode", "interact")
    viewer = viewer_stage.frame_locator("iframe")
    expect(viewer.locator("#amp")).to_have_value("4")
    capture(page, "v5-viewer-restart")
    assert external == []
    print(json.dumps({"extend_typography": font, "unmanaged_requests": external}))
    address = {"log_id": lid, "artifact_id": aid}
    before_files = {"artifact.md": source, "artifact.css": css, "artifact.js": script}
    after_files = {
        "artifact.md": source.replace("Before", "After"),
        "artifact.css": css.replace("19px", "21px"),
        "artifact.js": script.replace(
            "aegis.ready(draw);", "aegis.ready(() => { amp.value = 6; draw(); });"
        ),
    }
    patch = {
        **address,
        "base": 1,
        "request_id": str(uuid4()),
        "patches": [
            {
                "file": name,
                "start_byte": 0,
                "end_byte": len(before.encode()),
                "text": after_files[name],
            }
            for name, before in before_files.items()
        ],
    }

    origin = "https://synthetic.invalid"
    view = {**address, "view_id": str(uuid4())}
    running = host_call(server, "canvas.runtime.mount", view)
    assert running["executing_revision"] == 1
    assert running["network_origins"] == []
    assert (
        host_call(server, "canvas.runtime.messages", address)["permission"] == "manual"
    )
    assert running["files"] == before_files
    assert host_call(
        server, "canvas.runtime.grant", {**address, "origin": origin, "enabled": True}
    ) == {"origins": [origin]}
    assert host_call(server, "canvas.source.edit", patch)["revision"] == 2
    expect(viewer_stage.get_by_role("status")).to_contain_text("New version available")
    expect(viewer.locator("h1")).to_have_text("Before")
    expect(viewer.locator("#amp")).to_have_value("4")
    viewer_stage.get_by_role("button", name="Reload").click()
    expect(viewer.locator("h1")).to_have_text("After")
    expect(viewer.locator("#amp")).to_have_value("6")
    assert (
        viewer.locator("body").evaluate("node => getComputedStyle(node).fontSize")
        == "21px"
    )
    old_pid = server.proc.pid
    server.stop()
    server.start()
    assert server.proc.pid != old_pid
    current_mount = host_call(server, "canvas.runtime.mount", view)
    assert (
        current_mount["executing_revision"] == current_mount["published_revision"] == 2
    )
    assert current_mount["mount_id"] != running["mount_id"]
    assert current_mount["network_origins"] == [origin]
    latest = host_call(server, "canvas.source.read", address)
    assert latest["files"] == after_files
    assert (
        latest["revision"] == 2 and latest["history"][-1]["author"]["kind"] == "person"
    )
    assert host_call(server, "canvas.source.edit", patch)["revision"] == 2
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


def composed_pixels(pg, box, foreground, name=None, *, tolerance=0):
    screenshot = {}
    if name and (folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS")):
        screenshot["path"] = Path(folder) / f"{name}.png"
    png = base64.b64encode(pg.screenshot(clip=box, **screenshot)).decode("ascii")
    return pg.evaluate(
        """async ([png, foreground, tolerance]) => {
            const bytes = Uint8Array.from(atob(png), char => char.charCodeAt(0));
            const bitmap = await createImageBitmap(new Blob([bytes], {type: "image/png"}));
            const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
            const context = canvas.getContext("2d");
            context.drawImage(bitmap, 0, 0);
            const { data } = context.getImageData(0, 0, bitmap.width, bitmap.height);
            let count = 0;
            for (let i = 0; i < data.length; i += 4) {
                if (foreground.every((channel, j) =>
                    Math.abs(data[i + j] - channel) <= tolerance)) count++;
            }
            return [Array.from(data.slice(0, 3)), count];
        }""",
        [png, foreground, tolerance],
    )


def assert_graph_paint(pg, frame, background, foreground):
    # Screenshots include both the projected document and the host frame backdrop.
    for locator in (frame.get_by_role("heading", name="Graph"), frame.locator("svg")):
        box = locator.bounding_box()
        assert box is not None
        sample, foreground_pixels = composed_pixels(pg, box, foreground)
        print(
            f"Composed graph paint: background={sample}, foreground pixels={foreground_pixels}"
        )
        assert sample == background
        assert foreground_pixels > 10


def assert_plot_paint(pg, frame, value):
    plot = frame.locator("#plot")
    # Reveal the host row before asking Chromium to lay out its frame contents.
    frame.owner.scroll_into_view_if_needed()
    plot.evaluate("node => node.scrollIntoView({block: 'nearest', inline: 'nearest'})")
    expect(plot).to_be_visible()
    # Width can change before artifact.js finishes painting the bitmap.
    element = plot.element_handle()
    assert element is not None
    document = element.owner_frame()
    assert document is not None
    document.wait_for_function(
        """value => {
            const plot = document.querySelector('#plot');
            const width = Math.round(plot.getBoundingClientRect().width);
            return width > 24 && plot.width === width &&
                plot.getAttribute('data-painted') === width + ':' + value;
        }""",
        arg=value,
        timeout=5000,
    )
    box = plot.bounding_box()
    assert box is not None
    region = {
        "x": round(box["x"] + box["width"] / 2) - 4,
        "y": round(box["y"] + box["height"] / 2) - 4,
        "width": 8,
        "height": 8,
    }
    viewport = pg.viewport_size
    assert 0 <= region["x"] <= viewport["width"] - 8
    assert 0 <= region["y"] <= viewport["height"] - 8
    color = [0, 128, 96] if value % 2 else [151, 34, 96]
    # Chromium compositing can shift the patch by one RGB level per channel.
    # Every screenshot pixel must still match, and the backing bitmap stays exact.
    # The host encodes and loads a local image after the guest drawing turn.
    deadline = time.monotonic() + 2
    while True:
        sample, count = composed_pixels(
            pg, region, color, f"plot-{value}-{round(box['width'])}", tolerance=1
        )
        if count == 64 or time.monotonic() >= deadline:
            break
    bitmap = plot.evaluate("""node => {
        const { width, height } = node;
        const pixel = node.getContext('2d').getImageData(width >> 1, height >> 1, 1, 1);
        const rect = node.getBoundingClientRect();
        const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
        return { width, height, rgba: Array.from(pixel.data), hit: hit === node,
            transparentEdge: node.getContext('2d').getImageData(0, 0, 1, 1).data[3] === 0,
            display: getComputedStyle(node).display };
    }""")
    print(
        f"Composed Canvas 2D: box={box}, region={region}, RGB={sample}, "
        f"matching pixels={count}/64, bitmap={bitmap}"
    )
    assert count == 64, (
        f"Canvas 2D patch matched {count}/64 composed pixels in {region}; "
        f"expected RGB {color} within 1 per channel, first pixel {sample}"
    )
    assert bitmap["rgba"] == [*color, 255]
    assert bitmap["hit"] and bitmap["transparentEdge"]


@pytest.mark.parametrize(
    ("variation", "matches"),
    [("rounding", 64), ("missing", 0), ("replacement", 0), ("out-of-range", 63)],
)
def test_v5_composed_plot_patch_measurement(page, variation, matches):  # noqa: F811
    page.set_content('<iframe id="preview"></iframe>')
    frame = page.frame_locator("#preview")
    frame.locator("body").evaluate(
        """(body, variation) => {
            body.style.margin = '0';
            body.innerHTML = '<canvas id="plot" width="40" height="40" data-painted="40:5">'
                + '</canvas><canvas id="overlay" width="8" height="8"></canvas>';
            const plot = body.querySelector('#plot');
            const bitmap = plot.getContext('2d');
            bitmap.fillStyle = '#008060';
            bitmap.fillRect(8, 8, 24, 24);
            plot.style.opacity = '0';

            const overlay = body.querySelector('#overlay');
            overlay.style.cssText = 'position:absolute;left:16px;top:16px;pointer-events:none';
            const patch = overlay.getContext('2d');
            if (variation === 'missing') return;
            patch.fillStyle = variation === 'replacement' ? '#972260' : '#008060';
            patch.fillRect(0, 0, 8, 8);
            if (variation === 'rounding') {
                patch.fillStyle = '#007f5f';
                patch.fillRect(0, 0, 3, 3);
            }
            if (variation === 'out-of-range') {
                patch.fillStyle = '#00805e';
                patch.fillRect(7, 7, 1, 1);
            }
        }""",
        variation,
    )
    if matches == 64:
        assert_plot_paint(page, frame, 5)
    else:
        with pytest.raises(
            AssertionError, match=f"matched {matches}/64 composed pixels"
        ):
            assert_plot_paint(page, frame, 5)


@pytest.mark.parametrize(
    ("mobile", "theme", "styles"),
    [
        (True, "ink", "replace"),
        (True, "logbook", "replace"),
        (False, "ink", "replace"),
        (False, "logbook", "replace"),
        (False, "ink", "extend"),
    ],
)
def test_v5_first_phone_tap_and_replace_styles(server, browser, mobile, theme, styles):  # noqa: F811
    graph = browser.new_page(
        viewport={"width": 390, "height": 844}
        if mobile
        else {"width": 1280, "height": 800},
        has_touch=mobile,
        is_mobile=mobile,
        color_scheme="dark" if theme == "ink" else "light",
    )
    graph.add_init_script(f"localStorage.setItem('aegis.theme', '{theme}')")
    variant = f"{'phone' if mobile else 'desktop'}-{theme}-{styles}"
    background, ink = (
        ([255, 255, 255], [0, 0, 0])
        if styles == "replace"
        else ([17, 16, 14], [220, 217, 207])
    )

    def activate(locator):
        if mobile:
            locator.tap()
        else:
            locator.click()

    lifecycle = []

    def sent(payload):
        if isinstance(payload, str):
            request = json.loads(payload)
            op = request.get("op")
            if op in {
                "canvas.runtime.mount",
                "canvas.runtime.activate",
                "canvas.runtime.unmount",
            }:
                lifecycle.append((op, request["params"].get("mount_id")))

    graph.on("websocket", lambda socket: socket.on("framesent", sent))
    graph.goto(server.url)
    graph.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(graph)

    def mcp(turn, name, args):
        graph.locator("#input").fill(f"/mcp {name} {json.dumps(args)}")
        activate(graph.locator("#send"))
        turns_done(graph, turn)

    mcp(1, "artifact_create", {"title": "Interactive graph"})
    line = graph.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(line.removeprefix("mcp ok: "))
    aid = draft["id"]
    source = (
        f'---\nstyles: "{styles}" # cascade mode\n---\n# Graph\n\n'
        "<form><button type=button>Increase</button> <input type=range value=2 max=9>"
        "<svg width=130 height=40></svg></form><input id=draft aria-label=Draft>"
        "<canvas id=plot height=40></canvas><output id=resize-result hidden></output>"
    )
    files = {
        "artifact.md": source,
        "artifact.css": (
            "button { color: rgb(111, 22, 33) }"
            if styles == "replace"
            else "button { color: var(--ink); background: var(--surface) }"
        )
        + " svg, canvas { display: block; width: 100%; height: 40px } body.custom { background: rgb(238, 224, 192) }",
        "artifact.js": """
          const slider = document.querySelector('input');
          const svg = document.querySelector('svg');
          const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
          svg.appendChild(line);
          line.setAttribute('stroke', 'currentColor');
          line.setAttribute('stroke-width', '3');
          line.setAttribute('fill', 'none');
          let width = Math.round(svg.getBoundingClientRect().width);
          const draw = (value) => {
            line.setAttribute('points', '0,32 ' + Math.floor(width / 2) + ','
              + (32 - value * 3) + ' ' + width + ',32');
          };
          const plot = document.querySelector('#plot');
          const context = plot.getContext('2d');
          function drawPlot(value) {
            plot.width = width;
            const label = String(value);
            const textWidth = context.measureText(label).width;
            context.fillStyle = value % 2 ? '#008060' : '#972260';
            context.fillRect(Math.floor(plot.width / 2) - 12, 8, 24, 24);
            context.fillText(label, Math.floor(plot.width / 2) - 16 - textWidth, 24);
            plot.setAttribute('data-painted', width + ':' + value);
          }
          window.addEventListener('resize', async () => {
            const value = slider.valueAsNumber;
            width = Math.round(svg.getBoundingClientRect().width);
            draw(value);
            drawPlot(value);
            const result = await aegis.send({ resize: window.innerWidth });
            document.querySelector('#resize-result').textContent = result.reason;
          });
          draw(slider.valueAsNumber);
          drawPlot(slider.valueAsNumber);
          slider.addEventListener('input', () => {
            draw(slider.valueAsNumber);
            drawPlot(slider.valueAsNumber);
          });
          document.querySelector('button').addEventListener('click', () => {
            const value = slider.valueAsNumber + 1;
            slider.valueAsNumber = value;
            if (value === 5) document.body.className = 'custom';
            draw(value);
            drawPlot(value);
          });
        """,
    }
    for name, value in files.items():
        Path(draft["paths"][name]).write_text(value, encoding="utf-8")
    # Exercise a full transcript resync in the event turn that starts Dock.
    # The socket still supplies the live entries and the actual layout change.
    graph.evaluate("""async () => {
        const { Transcript } = await import('/static/js/transcript.js');
        const apply = Transcript.prototype.apply;
        Transcript.prototype.apply = function (...args) {
            Transcript.prototype.apply = apply;
            window.redrawGraphTranscript = () => this.snapshot({
                entries: [...this.entries.values()], rev: this.rev
            });
            return apply.apply(this, args);
        };
    }""")
    mcp(2, "artifact_send", {"id": aid})

    row = graph.locator(f'.row[data-id="{aid}"]')
    chat = row.frame_locator("iframe[data-canvas-frame]")
    expect(chat.locator("polyline")).to_have_attribute(
        "points", re.compile(r"^0,32 \d+,26 \d+,32$"), timeout=20000
    )
    expect(row.locator(".canvas-v5")).to_have_attribute("data-revision", "1")
    expect(chat.owner).to_have_attribute("sandbox", "allow-same-origin")
    assert "script-src 'none'" in chat.locator(
        'meta[http-equiv="Content-Security-Policy"]'
    ).get_attribute("content").split("; ")
    # Insert through the trusted driver, independently of the HTML allowlist.
    blocked = chat.locator("body").evaluate(
        """body => {
            const script = body.ownerDocument.createElement('script');
            script.textContent = "document.body.dataset.nativeScript = 'ran'";
            body.append(script);
            script.remove();
            return !body.hasAttribute('data-native-script');
        }"""
    )
    assert blocked
    assert_plot_paint(graph, chat, 2)
    activate(chat.get_by_role("button", name="Increase"))
    expect(chat.locator("[type=range]")).to_have_value("3")
    body = chat.locator("body").evaluate(
        "node => [getComputedStyle(node).margin, getComputedStyle(node).lineHeight]"
    )
    assert body == (["8px", "normal"] if styles == "replace" else ["0px", "24.8px"])
    guest_color = chat.get_by_role("button").evaluate(
        "node => getComputedStyle(node).color"
    )
    dock_button = row.locator(".dock")
    host_color = dock_button.evaluate("node => getComputedStyle(node).color")
    if styles == "replace":
        assert guest_color == "rgb(111, 22, 33)" and host_color != guest_color
    else:
        assert guest_color == host_color == "rgb(220, 217, 207)"
    assert_plot_paint(graph, chat, 3)
    capture(graph, f"v5-chat-{variant}")
    assert_graph_paint(graph, chat, background, ink)

    chat.locator("#draft").fill("Unsaved form text")
    chat.locator("#draft").evaluate("node => node.setSelectionRange(2, 8)")
    guest = chat.locator("body").element_handle()
    assert guest is not None
    local_input = chat.locator("#draft").element_handle()
    assert local_input is not None
    dock_button.evaluate("""button => button.addEventListener('click', () => {
        queueMicrotask(window.redrawGraphTranscript);
    }, { once: true })""")
    activate(dock_button)
    pane = graph.locator(f'.pane[data-pane="{aid}"]')
    dock = pane.frame_locator("iframe[data-canvas-frame]")
    if mobile:
        tab = graph.locator(f'.ptabs button[data-pane="{aid}"]')
        expect(tab).to_be_visible()
        activate(tab)
        expect(pane).to_have_class(re.compile(r"\bon\b"))
    expect(pane).to_be_visible()
    expect(pane.locator(".canvas-v5")).to_have_attribute("data-revision", "1")
    expect(dock.locator("[type=range]")).to_have_value("3")
    expect(dock.locator("#draft")).to_have_value("Unsaved form text")
    assert guest.evaluate(
        "node => node === node.ownerDocument.body && node.isConnected"
    )
    assert local_input.evaluate("node => [node.selectionStart, node.selectionEnd]") == [
        2,
        8,
    ]

    def expect_graph(frame, value):
        svg = frame.locator("svg").element_handle()
        assert svg is not None
        document = svg.owner_frame()
        assert document is not None
        # The transcript is briefly still hidden after the phone pane goes.
        # Compare dimensions and the painted points in the same layout frame.
        document.wait_for_function(
            """value => {
                const svg = document.querySelector('svg');
                const width = Math.round(svg.getBoundingClientRect().width);
                const points = svg.querySelector('polyline')?.getAttribute('points');
                return width > 0 && points ===
                    `0,32 ${Math.floor(width / 2)},${32 - value * 3} ${width},32`;
            }""",
            arg=value,
            timeout=5000,
        )
        expect(frame.locator("[type=range]")).to_have_value(str(value))

    expect_graph(dock, 3)
    activate(dock.get_by_role("button", name="Increase"))
    expect(dock.locator("[type=range]")).to_have_value("4")
    expect(dock.locator("polyline")).to_have_attribute(
        "points", re.compile(r"^0,32 \d+,20 \d+,32$")
    )
    expect(pane.locator(".canvas-v5")).to_have_attribute("data-mode", "interact")
    expect(graph.locator(".canvas-editor")).to_have_count(0)
    assert_plot_paint(graph, dock, 4)
    capture(graph, f"v5-dock-{variant}")
    assert_graph_paint(graph, dock, background, ink)
    if styles == "replace":
        activate(dock.get_by_role("button", name="Increase"))
        expect(dock.locator("[type=range]")).to_have_value("5")
        capture(graph, f"v5-dock-{variant}-authored-background")
        assert_graph_paint(graph, dock, [238, 224, 192], ink)
    activate(pane.locator(".undock"))
    expect(pane).to_have_count(0)
    value = 5 if styles == "replace" else 4
    expect(chat.locator("#draft")).to_have_value("Unsaved form text")
    # Offscreen transcript rows skip layout until the reader reaches them.
    row.locator("iframe[data-canvas-frame]").scroll_into_view_if_needed()
    expect_graph(chat, value)
    activate(chat.get_by_role("button", name="Increase"))
    value += 1
    expect_graph(chat, value)
    chat.locator("#draft").focus()
    chat.locator("#draft").evaluate("node => node.setSelectionRange(2, 8)")
    graph.evaluate("window.redrawGraphTranscript()")
    expect(chat.locator("#draft")).to_be_focused()
    assert local_input.evaluate("node => [node.selectionStart, node.selectionEnd]") == [
        2,
        8,
    ]
    expect_graph(chat, value)
    capture(graph, f"v5-chat-return-{variant}")
    activate(row.locator(".view"))
    viewer = graph.locator("#viewer .canvas-v5").frame_locator("iframe")
    expect(viewer.locator("#draft")).to_have_value("Unsaved form text")
    expect_graph(viewer, value)
    plot = viewer.locator("#plot")
    assert_plot_paint(graph, viewer, value)
    before = plot.evaluate("node => node.width")
    graph.set_viewport_size({"width": 320 if mobile else 980, "height": 800})
    expect(plot).not_to_have_attribute("width", str(before))
    width = viewer.locator("svg").evaluate(
        "node => Math.round(node.getBoundingClientRect().width)"
    )
    expect(viewer.locator("polyline")).to_have_attribute(
        "points", f"0,32 {width // 2},{32 - value * 3} {width},32"
    )
    assert_plot_paint(graph, viewer, value)
    expect(viewer.locator("#resize-result")).to_have_text("gesture_required")
    assert_graph_paint(
        graph, viewer, [238, 224, 192] if value >= 5 else background, ink
    )
    capture(graph, f"v5-viewer-resized-{variant}")
    print(f"SVG and Canvas backing width {before} -> {width}")
    current = host_call(
        server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
    )
    assert current["files"] == files
    assert current["revision"] == 1
    assert [op for op, _ in lifecycle] == [
        "canvas.runtime.mount",
        "canvas.runtime.activate",
    ]
    assert (
        graph.locator(".row.sys .body").filter(has_text=re.compile(r"^done in")).count()
        == 2
    )
    print(f"Transfer lifecycle: {lifecycle}")
    address = {"log_id": lid, "artifact_id": aid}
    assert host_call(server, "canvas.runtime.grants", address) == {"origins": []}
    assert (
        host_call(server, "canvas.runtime.messages", address)["permission"] == "manual"
    )
    print(
        json.dumps(
            {
                "document_body": body,
                "guest_button": guest_color,
                "host_button": host_color,
            }
        )
    )


def test_v5_peer_dock_uses_the_publishing_server(linked, browser, page):  # noqa: F811
    origin = browser.new_page()
    origin.goto(linked.beta.url)
    origin.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(origin)
    origin.locator("#input").fill('/mcp artifact_create {"title":"Peer graph"}')
    origin.locator("#input").press("Enter")
    turns_done(origin, 1)
    line = origin.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(line.removeprefix("mcp ok: "))
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text("<button id=change>Before</button>")
    Path(draft["paths"]["artifact.js"]).write_text(
        "const button = document.getElementById('change');"
        "button.onclick = () => { button.textContent += '!'; };"
    )
    origin.locator("#input").fill(
        f"/mcp artifact_send {json.dumps({'id': aid, 'dock': 'right'})}"
    )
    origin.locator("#input").press("Enter")
    turns_done(origin, 2)
    origin.close()

    page.goto(linked.alpha.url)
    page.locator(f"#tablist .tab[data-id='beta/{lid}']").click()
    pane_selector = f'.pane[data-pane="{aid}"]'
    pane = page.locator(pane_selector)
    frame = pane.locator("iframe[data-canvas-frame]")
    peer = frame.content_frame
    before = peer.get_by_role("button", name="Before", exact=True)

    def ready_button_point():
        # Activation exposes the frame and the executed revision together.
        expect(before).to_be_visible(timeout=20_000)
        return page.wait_for_function(
            """selector => {
                const stage = document.querySelector(selector)?.querySelector('.canvas-v5');
                const status = stage?.querySelector('.canvas-v5-runtime-status');
                if (stage?.dataset.revision !== '1' || !status?.hidden) return false;
                const frame = stage.querySelector('iframe[data-canvas-frame]');
                const doc = frame?.contentDocument;
                const button = doc?.getElementById('change');
                if (button?.textContent !== 'Before') return false;
                const box = button.getBoundingClientRect();
                const outer = frame.getBoundingClientRect();
                const innerX = box.x + box.width / 2;
                const innerY = box.y + box.height / 2;
                const x = outer.x + frame.clientLeft + innerX;
                const y = outer.y + frame.clientTop + innerY;
                return document.elementFromPoint(x, y) === frame &&
                    doc.elementFromPoint(innerX, innerY) === button && {x, y};
            }""",
            arg=pane_selector,
            timeout=20_000,
        ).json_value()

    page.mouse.click(**ready_button_point())
    expect(peer.locator("#change")).to_have_text("Before!")
    capture(page, "v5-peer-dock")
    disconnected_frame = frame.element_handle()
    linked.beta.stop()
    expect(pane.get_by_role("status")).to_have_text(
        "Canvas disconnected", timeout=15_000
    )
    peer.locator("#change").click()
    expect(peer.locator("#change")).to_have_text("Before!")
    linked.beta.start()
    point = ready_button_point()
    assert not disconnected_frame.evaluate("node => node.isConnected")
    page.mouse.click(**point)
    expect(peer.locator("#change")).to_have_text("Before!")


def test_v5_interrupt_preserves_the_document_and_host(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.locator("#input").fill('/mcp artifact_create {"title":"Bounded app"}')
    page.locator("#input").press("Enter")
    turns_done(page, 1)
    line = page.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(line.removeprefix("mcp ok: "))
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text("# Still readable")
    Path(draft["paths"]["artifact.js"]).write_text("while (true) {}")
    page.locator("#input").fill(f"/mcp artifact_send {json.dumps({'id': aid})}")
    page.locator("#input").press("Enter")
    turns_done(page, 2)
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    expect(stage.get_by_role("status")).to_contain_text("Canvas could not start")
    expect(stage.get_by_role("button", name="Reset to initial state")).to_be_visible()
    expect(stage.frame_locator("iframe").get_by_role("heading")).to_have_text(
        "Still readable"
    )
    expect(page.locator("#input")).to_be_editable()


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
