"""Canvas acceptance through public MCP and the installed browser client."""

import hashlib
import json
import os
import re
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_browser import browser, linked, server, spawn, turns_done  # noqa: F401
from .test_canvas_document_browser import assert_plot_paint, composed_pixels, host_call
from .test_canvas_v5_editor_browser import (
    contrast,
    exercise_canvas_draft_recovers_after_offline_reload,
    exercise_drag_authored_selection,
    exercise_generated_locations_and_source_navigation,
    exercise_resolve_overlapping_editor_publications,
    exercise_selection_formatting_and_clipboard,
    exercise_typed_completion_and_literal_undo,
)
from .test_canvas_v5_messages_browser import (
    exercise_automatic_renewal,
    exercise_joined_notices,
    exercise_permissions,
)
from .test_canvas_v5_network_browser import (  # noqa: F401
    exercise_network_grants,
    network,
)
from .test_canvas_v5_notices import (
    exercise_failed_notice_controls,
    exercise_notice_retry,
    world,  # noqa: F401
)
from .test_canvas_v5_runtime import exercise_script_message_fencing

pytestmark = [pytest.mark.browser, pytest.mark.slow]

GRAPH = """# Solar output

Adjust the cloud cover to see the effect on the daily output curve.

<label for="cover">Cloud cover</label>
<input id="cover" type="range" min="0" max="9" value="2">
<canvas id="plot" height="96" aria-label="Daily output curve"></canvas>
<output id="reading" aria-live="polite"></output>
"""
GRAPH_CSS = "#plot { display: block; width: 100%; height: 96px; }"
GRAPH_JS = """
const cover = document.querySelector('#cover');
const plot = document.querySelector('#plot');
const reading = document.querySelector('#reading');
const pen = plot.getContext('2d');
let inputs = 0;
function draw() {
  const value = cover.valueAsNumber;
  const width = Math.round(plot.getBoundingClientRect().width);
  plot.width = width;
  pen.strokeStyle = '#527fb0';
  pen.beginPath();
  pen.moveTo(6, 82);
  pen.lineTo(width - 6, 82);
  pen.stroke();
  pen.strokeStyle = value % 2 ? '#008060' : '#972260';
  pen.lineWidth = 3;
  pen.beginPath();
  for (let hour = 0; hour <= 24; hour++) {
    const x = 6 + (width - 12) * hour / 24;
    const y = 81 - Math.max(0, Math.sin(Math.PI * (hour - 5) / 14)) * (75 - value * 5);
    if (hour === 0) pen.moveTo(x, y);
    else pen.lineTo(x, y);
  }
  pen.stroke();
  pen.fillStyle = pen.strokeStyle;
  pen.fillRect(Math.floor(width / 2) - 6, 42, 12, 12);
  plot.setAttribute('data-painted', width + ':' + value);
  reading.textContent = 'Cloud cover: ' + value + ' / 9';
  reading.setAttribute('data-inputs', String(inputs));
}
cover.addEventListener('input', event => {
  reading.setAttribute('data-trusted-input', String(event.isTrusted));
  inputs++;
  draw();
});
window.addEventListener('resize', draw);
aegis.ready((data, theme, version) => {
  reading.setAttribute('data-state-version', String(version));
  draw();
});
"""


def activate(page, locator):
    if page.evaluate("navigator.maxTouchPoints"):
        locator.tap()
    else:
        locator.click()


def open_page(browser, server, mobile=False, theme="ink"):  # noqa: F811
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
        color_scheme="dark" if theme == "ink" else "light",
    )
    page.route(
        "http**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
            else route.abort()
        ),
    )
    page.add_init_script(f"localStorage.setItem('aegis.theme', {json.dumps(theme)})")
    page.goto(server.url)
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    return page


class Publisher:
    """Agent tool calls go through the fake harness's actual MCP transport."""

    def __init__(self, page, server):  # noqa: F811
        self.page = page
        self.server = server
        self.log_id = spawn(page)
        self.turn = 0

    def call(self, operation, args):
        replies = self.page.locator(".row.prose .md").filter(
            has_text=re.compile(r"^mcp (ok|error):")
        )
        before = replies.count()
        self.page.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        self.page.locator("#send").click()
        self.turn += 1
        turns_done(self.page, self.turn)
        expect(replies).to_have_count(before + 1, timeout=10000)
        # Rendered Markdown can decode entities and remove punctuation from JSON.
        entry_id = replies.last.evaluate("el => el.closest('.row').dataset.id")
        (entry,) = host_call(
            self.server, "transcript.detail", {"log_id": self.log_id, "ids": [entry_id]}
        )
        response = entry["md"].strip()
        assert response.startswith("mcp ok: "), response
        return response.removeprefix("mcp ok: ")

    def publish(self, files, *, dock=False, title="Solar output"):
        draft = json.loads(self.call("artifact_create", {"title": title}))
        assert set(draft["paths"]) == set(files)
        for file, text in files.items():
            Path(draft["paths"][file]).write_bytes(text.encode())
        params = {"id": draft["id"]}
        if dock:
            params["dock"] = "right"
        self.call("artifact_send", params)
        return draft["id"], draft["paths"]

    def revise(self, aid, paths, base, files):
        for file, text in files.items():
            Path(paths[file]).write_bytes(text.encode())
        result = json.loads(
            self.call(
                "artifact_update",
                {"id": aid, "base": base, "request_id": str(uuid4())},
            )
        )
        assert result["status"] == "ok" and result["revision"] == base + 1
        assert result["copy"]["base"] == base + 1
        return result["copy"]["paths"]


def observe(page, log_id, aid, mount):
    activate(page, page.locator(f'#tablist .tab[data-id="{log_id}"]'))
    if mount == "dock":
        tabs = page.locator(f'.ptabs button[data-pane="{aid}"]')
        if page.evaluate("navigator.maxTouchPoints"):
            activate(page, tabs)
        parent = page.locator(f'.pane[data-pane="{aid}"]')
    else:
        parent = page.locator(f'.row[data-id="{aid}"]')
    return parent.locator(".canvas-v5")


def control(stage, name):
    return stage.get_by_role("button", name=name, exact=True)


def assert_mode(stage, mode):
    expect(stage).to_have_attribute("data-mode", mode.lower())
    expect(control(stage, mode)).to_have_attribute("aria-pressed", "true")


def shot(locator, name):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        locator.screenshot(path=Path(folder) / f"{name}.png")


def save_server_log(request, instance):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        destination = Path(folder).parent / f"{request.node.name}.serve.log"
        request.addfinalizer(lambda: destination.write_text("".join(instance.lines)))


def assert_source(server, address, revision, files):  # noqa: F811
    source = host_call(server, "canvas.source_read", address)
    expected = {
        file: hashlib.sha256(text.encode()).hexdigest() for file, text in files.items()
    }
    assert source["files"] == files
    assert source["digests"] == expected
    assert source["revision"] == revision
    print(f"Published revision {revision} SHA256: {expected}")


@pytest.fixture(params=[False, True], ids=["desktop", "phone"])
def touch(request):
    return request.param


@pytest.fixture(params=["chat", "dock"])
def fresh_graph(server, browser, touch, request):  # noqa: F811
    files = {"artifact.md": GRAPH, "artifact.css": GRAPH_CSS, "artifact.js": GRAPH_JS}
    mount = request.param
    save_server_log(request, server)
    with (
        closing(open_page(browser, server)) as agent,
        closing(open_page(browser, server, touch)) as person,
    ):
        publisher = Publisher(agent, server)
        aid, paths = publisher.publish(files, dock=mount == "dock")
        stage = observe(person, publisher.log_id, aid, mount)
        address = {"log_id": publisher.log_id, "artifact_id": aid}
        yield person, publisher, aid, paths, stage, address, files, mount


def first_slider_gesture(person, stage):
    assert_mode(stage, "Interact")
    guest = stage.frame_locator("[data-canvas-frame]")
    reading = guest.locator("#reading")
    expect(reading).to_have_attribute("data-state-version", "0")
    expect(reading).to_have_attribute("data-inputs", "0")
    expect(reading).to_have_text("Cloud cover: 2 / 9")
    assert_plot_paint(person, guest, 2)
    slider = guest.get_by_role("slider", name="Cloud cover")
    expect(slider).to_have_value("2")
    slider.scroll_into_view_if_needed()
    width = slider.evaluate("element => element.clientWidth")
    # Count the curve outside its 12x12 marker in the actual page screenshot.
    plot_box = guest.locator("#plot").bounding_box()
    assert plot_box is not None
    _, curve_pixels = composed_pixels(person, plot_box, [151, 34, 96])
    assert curve_pixels > 200
    print(f"Startup curve: {curve_pixels} colored pixels including 144 marker pixels")
    position = {"x": round(width * 0.77), "y": 8}
    if person.evaluate("navigator.maxTouchPoints"):
        slider.tap(position=position)
    else:
        slider.click(position=position)
    expect(reading).to_have_attribute("data-inputs", "1")
    value = int(slider.input_value())
    assert value == 7
    expect(reading).to_have_attribute("data-trusted-input", "true")
    print(f"First trusted input: 2 -> {value}")
    expect(reading).to_have_text(f"Cloud cover: {value} / 9")
    assert_plot_paint(person, guest, value)
    assert_mode(stage, "Interact")
    expect(
        stage.locator("[data-canvas-editor]:visible, textarea:visible")
    ).to_have_count(0)
    return guest, value


def test_first_interaction(server, fresh_graph, touch):  # noqa: F811
    person, publisher, aid, paths, stage, address, files, mount = fresh_graph
    guest, value = first_slider_gesture(person, stage)
    shot(guest.owner, f"solar-output-{mount}-{'phone' if touch else 'desktop'}")
    assert_source(server, address, 1, files)
    turns = publisher.turn

    for number, mode in enumerate(("Interact", "Edit", "Source"), start=2):
        activate(person, control(stage, mode))
        assert_mode(stage, mode)
        files["artifact.md"] = GRAPH.replace(
            "# Solar output", f"# Solar output {number}"
        )
        paths = publisher.revise(aid, paths, number - 1, files)
        if mode == "Interact":
            expect(
                guest.get_by_role("heading", name=f"Solar output {number}")
            ).to_be_visible()
            expect(guest.get_by_role("slider")).to_have_value(str(value))
        else:
            expect(guest.owner).to_have_count(0)
            if mode == "Edit":
                editor = stage.frame_locator("[data-canvas-editor]")
                expect(
                    editor.get_by_role("heading", name=f"Solar output {number}")
                ).to_be_visible()
                expect(editor.locator("#reading")).to_be_empty()
            else:
                expect(stage.get_by_role("textbox", name="artifact.md")).to_have_value(
                    files["artifact.md"]
                )
        assert_mode(stage, mode)
        assert_source(server, address, number, files)
        print(f"Mode {mode} retained at published revision {number}")

    assert (
        publisher.page.locator(".row.sys .body")
        .filter(has_text=re.compile(r"^done in"))
        .count()
        == turns + 3
    )


def test_decision_d4(server, fresh_graph):  # noqa: F811
    person, publisher, _, _, stage, address, files, _ = fresh_graph

    def assert_permissions():
        assert host_call(server, "canvas.runtime_grants", address) == {"origins": []}
        assert (
            host_call(server, "canvas.runtime_messages", address)["permission"]
            == "manual"
        )

    assert_permissions()
    first_slider_gesture(person, stage)
    assert_permissions()
    print("Default and post-input permissions: Manual messaging; zero network origins")
    assert_source(server, address, 1, files)
    for mode in ("Edit", "Source", "Interact"):
        activate(person, control(stage, mode))
        assert_mode(stage, mode)
    expect(
        stage.frame_locator("[data-canvas-frame]").locator("#reading")
    ).to_have_attribute("data-state-version", "0")
    assert (
        publisher.page.locator(".row.sys .body")
        .filter(has_text=re.compile(r"^done in"))
        .count()
        == 2
    )


@pytest.mark.parametrize("theme", ["ink", "logbook"])
def test_style_precedence(server, browser, touch, theme, request):  # noqa: F811
    save_server_log(request, server)
    with (
        closing(open_page(browser, server)) as agent,
        closing(open_page(browser, server, touch, theme)) as person,
    ):
        publisher = Publisher(agent, server)
        observed = {}
        authored = (
            "html,body { color: rgb(25, 45, 70); background: rgb(236, 223, 194) }\n"
            "textarea, select, .canvas-v5-toolbar { display: none !important }"
        )
        for variant in ("baseline", "default", "extend", "replace"):
            header = (
                f"---\nstyles: {variant}\n---\n"
                if variant in ("extend", "replace")
                else ""
            )
            files = {
                "artifact.md": header + "# Solar output\n\nDaily forecast.\n",
                "artifact.css": "" if variant == "baseline" else authored,
                "artifact.js": "",
            }
            aid, _ = publisher.publish(files)
            stage = observe(person, publisher.log_id, aid, "chat")
            guest = stage.frame_locator("[data-canvas-frame]")
            body = guest.locator("body")
            expect(guest.get_by_role("heading", name="Solar output")).to_be_visible()
            if variant != "baseline":
                expect(body).to_have_css("color", "rgb(25, 45, 70)")
                expect(body).to_have_css("background-color", "rgb(236, 223, 194)")
            observed[variant] = body.evaluate("""node => {
                const s = getComputedStyle(node);
                return [s.color, s.backgroundColor, s.fontFamily, s.fontSize, s.lineHeight];
            }""")

            if variant in ("extend", "replace"):
                shot(
                    guest.owner,
                    f"guest-style-{theme}-{variant}-{'phone' if touch else 'desktop'}",
                )
            activate(person, control(stage, "Edit"))
            assert_mode(stage, "Edit")
            editor = stage.frame_locator("[data-canvas-editor]")
            heading = editor.get_by_role("heading", name="Solar output")
            heading.scroll_into_view_if_needed()
            expect(heading).to_be_in_viewport()
            activate(person, heading)
            activate(person, control(stage, "Source"))
            assert_mode(stage, "Source")
            picker = stage.get_by_role("combobox", name="Source file")
            picker.scroll_into_view_if_needed()
            expect(picker).to_be_in_viewport()
            picker.select_option("artifact.css")
            source = stage.get_by_role("textbox", name="artifact.css")
            source.scroll_into_view_if_needed()
            expect(source).to_be_in_viewport()
            expect(source).to_have_value(files["artifact.css"])
            activate(person, source)
            expect(source).to_be_focused()
            assert contrast(source) >= 4.5
            assert contrast(picker) >= 4.5
            shot(source, f"style-{theme}-{variant}-{'phone' if touch else 'desktop'}")
            assert_source(
                server, {"log_id": publisher.log_id, "artifact_id": aid}, 1, files
            )

        print(f"Computed guest styles for {theme}: {observed}")
        assert observed["baseline"][0] != observed["default"][0]
        assert observed["baseline"][1] != observed["default"][1]
        assert observed["baseline"][2:] == observed["default"][2:]
        assert observed["default"] == observed["extend"]
        assert observed["replace"][:2] == observed["extend"][:2]
        assert observed["replace"][2:] != observed["extend"][2:]
        assert observed["replace"][3:] == ["16px", "normal"]


def test_direct_editing(server, browser, touch, request):  # noqa: F811
    exercise_drag_authored_selection(server, browser, touch, request)


@pytest.mark.parametrize("input_kind", ["typing", "clipboard", "generated"])
def test_input_and_undo(server, browser, touch, input_kind, request):  # noqa: F811
    save_server_log(request, server)
    if input_kind == "typing":
        exercise_typed_completion_and_literal_undo(server, browser, touch)
    elif input_kind == "clipboard":
        exercise_selection_formatting_and_clipboard(server, browser, touch)
    else:
        exercise_generated_locations_and_source_navigation(
            server, browser, touch, request
        )


def test_decision_d1(server, browser, touch, request):  # noqa: F811
    save_server_log(request, server)
    exercise_typed_completion_and_literal_undo(server, browser, touch, html_only=True)


def test_offline_reopen(server, browser, touch, request):  # noqa: F811
    save_server_log(request, server)
    exercise_canvas_draft_recovers_after_offline_reload(server, browser, touch)


def test_concurrent_edits_agent_first(server, browser, touch, request):  # noqa: F811
    save_server_log(request, server)
    exercise_resolve_overlapping_editor_publications(server, browser, touch)


def test_concurrent_edits(server, browser, touch, request):  # noqa: F811
    """Play the two-agent r12 example with an IME edit confirmed by the owner."""
    save_server_log(request, server)
    files = {
        "artifact.md": "# Original\r\n\r\nCafé 🐈 &amp;\r\n<!-- keep  -->\r\n",
        "artifact.css": "p { color: gray; }\r\n\r\nh1 { margin: 0; }\r\n/* Seed 12 */\r\n",
        "artifact.js": "",
    }
    with (
        closing(open_page(browser, server)) as a_page,
        closing(open_page(browser, server)) as b_page,
        closing(open_page(browser, server, touch)) as person,
    ):
        a, b = Publisher(a_page, server), Publisher(b_page, server)
        aid, paths = a.publish(
            {
                **files,
                "artifact.css": files["artifact.css"].replace("Seed 12", "Seed 1"),
            },
            title="Shared draft",
        )
        address = {"owner": a.log_id, "id": aid}
        host = {"log_id": a.log_id, "artifact_id": aid}
        for revision in range(2, 13):
            paths = a.revise(
                aid,
                paths,
                revision - 1,
                {
                    "artifact.css": files["artifact.css"].replace(
                        "Seed 12", f"Seed {revision}"
                    )
                },
            )
        checkout = json.loads(
            b.call("artifact_checkout", {**address, "request_id": str(uuid4())})
        )["copy"]
        assert checkout["base"] == 12 and checkout["paths"] != paths
        assert_source(server, host, 12, files)
        stage = observe(person, a.log_id, aid, "chat")
        activate(person, control(stage, "Source"))
        source = stage.get_by_role("textbox", name="artifact.md", exact=True)
        status = stage.locator(".canvas-v5-editor [aria-live]")
        source.press("Control+Home")
        source.press("ArrowRight")
        source.press("ArrowRight")
        source.press("Shift+End")
        assert (
            source.evaluate("el => el.value.slice(el.selectionStart, el.selectionEnd)")
            == "Original"
        )
        person.bring_to_front()
        cdp = person.context.new_cdp_session(person)
        cdp.send(
            "Input.imeSetComposition",
            {"text": "日", "selectionStart": 1, "selectionEnd": 1},
        )
        expect(source).to_have_value(re.compile("^# 日\n"))
        assert_source(server, host, 12, files)
        cdp.send("Input.insertText", {"text": "日本"})
        cdp.detach()
        expect(status).to_have_attribute("data-save-state", "saved")
        human = {
            **files,
            "artifact.md": files["artifact.md"].replace("Original", "日本"),
        }
        assert_source(server, host, 13, human)
        expect(a_page.locator(".row.user")).to_have_count(a.turn)
        expect(b_page.locator(".row.user")).to_have_count(b.turn)
        shot(stage, f"concurrent-r13-{'phone' if touch else 'desktop'}")

        css = files["artifact.css"].replace("gray", "teal")
        Path(paths["artifact.css"]).write_bytes(css.encode())
        merged = json.loads(
            a.call(
                "artifact_update", {"id": aid, "base": 12, "request_id": str(uuid4())}
            )
        )
        assert merged["revision"] == 14 and merged["copy_sync"] == "synced"
        expected = {**human, "artifact.css": css}
        assert_source(server, host, 14, expected)
        assert {
            name: Path(path).read_bytes()
            for name, path in merged["copy"]["paths"].items()
        } == {name: value.encode() for name, value in expected.items()}

        proposal = {
            "artifact.md": files["artifact.md"].replace("Original", "Agent"),
            "artifact.css": files["artifact.css"].replace("margin: 0", "margin: 1em"),
            "artifact.js": "// B retains this too\r\n",
        }
        for name, value in proposal.items():
            Path(checkout["paths"][name]).write_bytes(value.encode())
        update = {**address, "base": 12, "request_id": str(uuid4())}
        rejected = json.loads(b.call("artifact_update", update))
        assert (rejected["status"], rejected["base"], rejected["current"]) == (
            "conflict",
            12,
            14,
        )
        assert rejected["proposal"] == proposal
        assert {item["file"] for item in rejected["conflicts"]} == {"artifact.md"}
        assert_source(server, host, 14, expected)
        assert (
            json.loads(
                b.call("artifact_refresh", {**address, "request_id": str(uuid4())})
            )["status"]
            == "conflict"
        )
        assert json.loads(b.call("artifact_update", update)) == rejected
        assert {
            name: Path(path).read_bytes() for name, path in checkout["paths"].items()
        } == {name: value.encode() for name, value in proposal.items()}

        # Refresh a clean copy, then reapply the explicitly combined proposal.
        for name, value in files.items():
            Path(checkout["paths"][name]).write_bytes(value.encode())
        refreshed = json.loads(
            b.call("artifact_refresh", {**address, "request_id": str(uuid4())})
        )
        assert refreshed["copy"]["base"] == 14 and refreshed["copy_sync"] == "synced"
        resolved = {
            **expected,
            "artifact.md": human["artifact.md"].replace("日本", "日本 + Agent"),
            "artifact.css": proposal["artifact.css"].replace("gray", "teal"),
            "artifact.js": proposal["artifact.js"],
        }
        for name, value in resolved.items():
            Path(refreshed["copy"]["paths"][name]).write_bytes(value.encode())
        retry = json.loads(
            b.call(
                "artifact_update", {**address, "base": 14, "request_id": str(uuid4())}
            )
        )
        assert retry["status"] == "ok" and retry["revision"] == 15
        assert_source(server, host, 15, resolved)
        history = json.loads(b.call("artifact_read", address))["history"]
        assert [row["id"] for row in history] == list(range(1, 16))
        assert history[12]["author"]["kind"] == "person"
        assert history[13]["author"]["session"] == a.log_id
        assert history[14]["author"]["session"] == b.log_id
        expect(a_page.locator(".row.user")).to_have_count(a.turn)
        expect(b_page.locator(".row.user")).to_have_count(b.turn)
        print(
            f"IME preview stayed at r12. Owner r13–r15: {human!r}, {expected!r}, {resolved!r}"
        )
        print(
            f"Public conflict r12 at r14: {rejected['conflicts']!r}; all three proposal files retained."
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("feed_first", [False, True], ids=["retry-first", "feed-first"])
@pytest.mark.parametrize("lost_ack", [False, True], ids=["rejected", "lost-ack"])
async def test_notice_retry(world, monkeypatch, feed_first, lost_ack):  # noqa: F811
    await exercise_notice_retry(world, monkeypatch, feed_first, lost_ack)


def test_notice_retry_focused_shortcut(linked, browser, touch):  # noqa: F811
    exercise_joined_notices(linked, browser, 390 if touch else 1280)


def test_recipient_change(server, browser, touch):  # noqa: F811
    exercise_failed_notice_controls(server, browser, 390 if touch else 1280)


def test_permissions(linked, browser):  # noqa: F811
    exercise_permissions(linked, browser)


@pytest.mark.parametrize("theme", ["ink", "logbook"])
def test_decision_d2(network, browser, theme):  # noqa: F811
    exercise_network_grants(network, browser, theme)


def test_decision_d3(linked, browser):  # noqa: F811
    exercise_automatic_renewal(linked, browser)


@pytest.mark.asyncio
async def test_decision_d3_rate_interval(world, monkeypatch):  # noqa: F811
    from aegis import canvas_messages

    clock = [1000.0]
    monkeypatch.setattr(canvas_messages, "time", SimpleNamespace(time=lambda: clock[0]))
    await exercise_script_message_fencing(world, clock=clock)
