"""Canvas acceptance through public MCP and the installed browser client."""

import hashlib
import json
import os
import re
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_browser import (  # noqa: F401
    CONFIG,
    PICK,
    Server,
    _artifact,
    browser,
    historical_linked,
    linked,
    server,
    spawn,
    turns_done,
)
from .test_canvas_document_browser import (
    assert_plot_paint,
    composed_pixels,
    host_call,
    pick,
)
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
    revision_ids,
    world,  # noqa: F401
)
from .test_canvas_v5_runtime import exercise_script_message_fencing
from .test_canvas_v5_state_browser import MARKUP, SCRIPT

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


def save_server_log(request, instance, suffix=""):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        destination = Path(folder).parent / f"{request.node.name}{suffix}.serve.log"
        request.addfinalizer(lambda: destination.write_text("".join(instance.lines)))


def assert_source(server, address, revision, files):  # noqa: F811
    source = host_call(server, "canvas.source.read", address)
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
        assert host_call(server, "canvas.runtime.grants", address) == {"origins": []}
        assert (
            host_call(server, "canvas.runtime.messages", address)["permission"]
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
    with closing(open_page(browser, server)) as agent:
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
            with closing(open_page(browser, server, touch, theme)) as person:
                stage = observe(person, publisher.log_id, aid, "chat")
                guest = stage.frame_locator("[data-canvas-frame]")
                body = guest.locator("body")
                expect(
                    guest.get_by_role("heading", name="Solar output")
                ).to_be_visible()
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
                edit = control(stage, "Edit")
                edit.evaluate("element => element.scrollIntoView({block: 'center'})")
                activate(person, edit)
                assert_mode(stage, "Edit")
                editor = stage.frame_locator("[data-canvas-editor]")
                heading = editor.get_by_role("heading", name="Solar output")
                heading.scroll_into_view_if_needed()
                expect(heading).to_be_in_viewport()
                if variant in ("extend", "replace"):
                    expect(heading).to_have_css("color", "rgb(25, 45, 70)")
                    expect(editor.locator("body")).to_have_css(
                        "background-color", "rgb(236, 223, 194)"
                    )
                    backdrop, text_pixels = composed_pixels(
                        person,
                        heading.bounding_box(),
                        (25, 45, 70),
                        f"editor-style-{theme}-{variant}-{'phone' if touch else 'desktop'}",
                    )
                    assert backdrop == [236, 223, 194]
                    assert text_pixels > 0
                activate(person, heading)
                activate(person, control(stage, "Source"))
                assert_mode(stage, "Source")
                picker = stage.get_by_role("combobox", name="Source file")
                picker.scroll_into_view_if_needed()
                expect(picker).to_be_in_viewport()
                pick(picker, "artifact.css", touch=touch)
                source = stage.get_by_role("textbox", name="artifact.css")
                source.scroll_into_view_if_needed()
                expect(source).to_be_in_viewport()
                expect(source).to_have_value(files["artifact.css"])
                activate(person, source)
                expect(source).to_be_focused()
                assert contrast(source) >= 4.5
                assert contrast(picker) >= 4.5
                shot(
                    source, f"style-{theme}-{variant}-{'phone' if touch else 'desktop'}"
                )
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


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("---\r\nstyles: extend\r\n---\r\n", id="crlf"),
        pytest.param(
            "--- \t\n# Café 🐈\n'styles': \"extend\" # theme\n--- \t\r\n", id="quoted"
        ),
        pytest.param("---\r\nstyles: extend\r\n# ambiguous\r\n---\r\n", id="ambiguous"),
    ],
)
def test_offline_yaml(server, browser, touch, request, header):  # noqa: F811
    save_server_log(request, server)
    exercise_canvas_draft_recovers_after_offline_reload(server, browser, touch, header)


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


@pytest.mark.parametrize("feed_first", [False, True], ids=["retry-first", "feed-first"])
@pytest.mark.parametrize("lost_ack", [False, True], ids=["rejected", "lost-ack"])
def test_notice_retry_in_chromium(
    browser,  # noqa: F811
    touch,
    tmp_path,
    fake_claude,
    request,
    feed_first,
    lost_ack,  # noqa: F811
):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    enable = tmp_path / "enable-feed"
    attempts = tmp_path / "human-attempts"
    # Reject the first human acceptance in the owner process for the
    # pre-inbox fault. The scheduler runs normally once released.
    (hooks / "sitecustomize.py").write_text(f"""
from pathlib import Path
from aegis.feeds import Feeds
from aegis.session import Session

enable = Path({str(enable)!r})
attempts = Path({str(attempts)!r})
tick = Feeds._tick
accept = Session.accept_durable_inbox

async def gated_tick(self, feed):
    if enable.exists():
        await tick(self, feed)

def fail_first(self, header, body, **kwargs):
    if not kwargs.get("by_person"):
        return accept(self, header, body, **kwargs)
    first = not attempts.exists()
    with attempts.open("a") as out:
        print(header, file=out)
    if first and not {lost_ack!r}:
        raise OSError("synthetic delivery fault")
    return accept(self, header, body, **kwargs)

Feeds._tick = gated_tick
Session.accept_durable_inbox = fail_first
""")
    instance = Server(tmp_path, fake_claude)
    instance.env["PYTHONPATH"] = os.pathsep.join(
        (str(hooks), os.environ.get("PYTHONPATH", ""))
    )
    instance.start()
    request.addfinalizer(instance.stop)
    save_server_log(request, instance)

    owner = open_page(browser, instance)
    agent = Publisher(owner, instance)
    aid, _ = agent.publish(
        {"artifact.md": "# Sample document", "artifact.css": "", "artifact.js": ""},
        title="Notice delivery",
    )
    address = {"log_id": agent.log_id, "artifact_id": aid}

    def host(op, **params):
        return host_call(instance, "canvas." + op, address | params)

    for base in range(1, 17):
        result = host(
            "source.edit",
            base=base,
            request_id=str(uuid4()),
            patches=[
                dict(file="artifact.md", start_byte=0, end_byte=0, text="Sample\n\n")
            ],
        )
        assert result["revision"] == base + 1
    feed = json.loads(
        agent.call(
            "feed_start",
            {
                "name": "edits",
                "debounce_s": 0,
                "max_items": 1,
                "source": {"canvas": {"id": aid}, "interval_s": 1},
            },
        )
    )["feed"]
    assert feed["cursor"] == 17

    submissions, retries, held, lost_replies = [], [], [], []
    gate_lookup = lost_ack

    def proxy(socket):
        upstream = socket.connect_to_server()
        drop_reply = None

        def send(raw):
            nonlocal drop_reply
            message = json.loads(raw)
            op = message.get("op")
            if op == "canvas.runtime.notice.send":
                if lost_ack and not submissions:
                    drop_reply = message["id"]
                submissions.append(message["params"])
            if op == "canvas.runtime.notice.retry":
                retries.append(message["params"])
            if op == "canvas.runtime.notice.receipt" and gate_lookup:
                held.append((upstream, raw))
            else:
                upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] == drop_reply:
                lost_replies.append(message["result"])
                # Surface a transport failure immediately instead of waiting
                # for the client's ten-second timeout. The owner sent success.
                socket.send(
                    json.dumps(
                        {
                            "t": "reply",
                            "id": drop_reply,
                            "error": {
                                "code": "transport",
                                "message": "Synthetic lost reply",
                            },
                        }
                    )
                )
            else:
                socket.send(raw)

        socket.on_message(send)
        upstream.on_message(reply)

    width = 390 if touch else 1280
    page = browser.new_page(
        viewport={"width": width, "height": 844}, has_touch=touch, is_mobile=touch
    )
    origin = f"http://127.0.0.1:{instance.port}/"
    page.route(
        "http**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin) else route.abort()
        ),
    )
    page.route_web_socket("**/ws", proxy)
    page.goto(f"{instance.url}#s={agent.log_id}")
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    expect(stage).to_have_attribute("data-published-revision", "17")
    expect(stage.locator(".canvas-messages summary")).to_contain_text("Manual")
    control(stage, "Source").press("Enter")
    assert_mode(stage, "Source")
    field = stage.get_by_role("textbox", name="artifact.md", exact=True)
    page.evaluate("""() => window.addEventListener('keydown', event => {
        if (event.altKey && event.key === 'Enter')
            window.trustedShortcut = event.isTrusted &&
                event.target.matches('textarea[aria-label="artifact.md"]') &&
                event.target === document.activeElement;
    }, {capture: true})""")

    def edit(revision):
        field.press("Control+End")
        page.keyboard.insert_text(f"\n\nPerson edit {revision}.")
        expect(stage).to_have_attribute("data-published-revision", str(revision))

    def cursor():
        (row,) = host_call(instance, "feed.list", {})
        return row["cursor"]

    rows = page.locator(".row.inbox")
    humans = rows.filter(has_text=f"canvas-human:{aid}")
    status = stage.locator(".canvas-v5-notice-status")
    edit(18)
    assert cursor() == 17
    field.press("Alt+Enter")
    expect(field).to_be_focused()
    assert page.evaluate("window.trustedShortcut") is True
    if lost_ack:
        expect(humans).to_have_count(1)
        assert lost_replies[0]["status"] == "accepted"
    else:
        expect(status).to_have_attribute("data-status", "undelivered")
        expect(humans).to_have_count(0)
    (original,) = submissions
    assert (original["cutoff"], original["recipient"]) == (18, agent.log_id)
    assert len(attempts.read_text().splitlines()) == 1
    print(
        "first inbox attempt",
        original,
        "accepted before fault",
        lost_ack,
        "cursor",
        cursor(),
    )
    shot(status, f"first-attempt-{request.node.callspec.id}")
    edit(19)

    def run_feed():
        enable.touch()
        deadline = time.monotonic() + 8
        while cursor() != 19 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert cursor() == 19
        print("scheduled delivery complete", cursor())

    if feed_first:
        run_feed()
    key = {name: original[name] for name in ("request_id", "recipient")}
    if lost_ack:
        gate_lookup = False
        ((upstream, raw),) = held
        upstream.send(raw)
        expect(status).to_have_attribute("data-status", "accepted")
        assert retries == [] and submissions == [original]
        # A reconciled browser has no Retry button. Probe the same owner
        # operation explicitly and check it does not call the inbox twice.
        found = host("runtime.notice.receipt", **key)
        assert lost_replies == [found]
        assert host("runtime.notice.retry", **key, attempt=0) == found
        assert len(attempts.read_text().splitlines()) == 1
    else:
        retry = stage.locator(".canvas-notice-details").get_by_role(
            "button", name="Retry", exact=True
        )
        activate(page, retry)
        expect(status).to_have_attribute("data-status", "accepted")
        assert retries == [address | key | {"attempt": 0}]
        assert submissions == [original]
        found = host("runtime.notice.receipt", **key)
    first = found["receipt"]
    assert found["status"] == "accepted"
    assert (first["id"], first["cutoff"], first["attempt"]) == (
        original["request_id"],
        18,
        0,
    )
    assert first.get("revision_ids", []) == ([18] if lost_ack or not feed_first else [])
    expect(humans).to_have_count(1)
    print("explicit retry or reconciliation complete", first)
    if not feed_first:
        run_feed()

    field.press("Alt+Enter")
    expect(humans).to_have_count(2)
    expect(status).to_have_attribute("data-status", "accepted")
    expect(field).to_be_focused()
    _, unchanged = submissions
    second = host(
        "runtime.notice.receipt",
        request_id=unchanged["request_id"],
        recipient=agent.log_id,
    )["receipt"]
    assert second["id"] != first["id"]
    assert second["cutoff"] == 19 and not second.get("revision_ids")

    transcript = tmp_path / ".aegis/state/transcripts" / (agent.log_id + ".jsonl")
    messages = [
        item
        for line in transcript.read_text().splitlines()
        for item in json.loads(line).get("inbox", [])
        if item["header"].startswith(
            (f"> from canvas-human:{aid} ", "> from feed:edits ")
        )
    ]
    headers = [item["header"] for item in messages]
    assert (
        len(headers) == len(set(headers)) == (4 if feed_first and not lost_ack else 3)
    )
    expected_order = (
        ["feed", "feed", "human", "human"]
        if feed_first and not lost_ack
        else ["human", "feed", "human"]
    )
    assert [
        "feed" if header.startswith("> from feed:edits ") else "human"
        for header in headers
    ] == expected_order
    assert [h for h in headers if h.startswith("> from canvas-human:")] == [
        first["inbox_id"],
        second["inbox_id"],
    ]
    assert "through confirmed revision 18." in next(
        item["body"] for item in messages if item["header"] == first["inbox_id"]
    )
    assert revision_ids([item["body"] for item in messages]) == [18, 19]
    assert cursor() == 19
    assert len(attempts.read_text().splitlines()) == (2 if lost_ack else 3)
    print(
        "ordered inbox",
        [(item["header"], revision_ids([item["body"]])) for item in messages],
    )
    shot(status, f"unchanged-press-{request.node.callspec.id}")


def test_recipient_change(server, browser, touch):  # noqa: F811
    exercise_failed_notice_controls(
        server, browser, 390 if touch else 1280, check_feeds=True
    )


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


# Keep the application's draft base independent of subscription updates, and
# expose the subscription calls separately from ready and local save results.
STATE_MARKUP = (
    MARKUP
    + """
<output id=events></output>
<button id=message>Send sample</button>
<output id=receipt></output>
"""
)
STATE_SCRIPT = (
    SCRIPT.replace(
        "aegis.onState(show);",
        """const events = [];
aegis.onState((value, number) => {
  events.push([number, value]);
  document.getElementById("events").textContent = JSON.stringify(events);
  show(value, number);
});""",
    )
    + """
document.getElementById("message").onclick = async () => {
  const receipt = await aegis.send({ sample: document.querySelector("h1").textContent });
  document.getElementById("receipt").textContent = JSON.stringify(receipt);
};
"""
)


def state_files(label, color, script=STATE_SCRIPT):
    return {
        "artifact.md": f"# {label}\n\n{STATE_MARKUP}",
        "artifact.css": f"h1 {{ color: {color}; }}",
        "artifact.js": script,
    }


class StateView:
    def __init__(self, chromium, instance, mobile, session):
        self.instance = instance
        self.session = session
        self.page = chromium.new_page(
            viewport={"width": 390 if mobile else 1280, "height": 844},
            has_touch=mobile,
            is_mobile=mobile,
        )
        self.page.route(
            "http**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(f"http://127.0.0.1:{instance.port}/")
                else route.abort()
            ),
        )
        self.mounts = []

        def receive(payload):
            result = json.loads(payload).get("result")
            if (
                isinstance(result, dict)
                and "mount_id" in result
                and "digests" in result
            ):
                self.mounts.append(result)

        self.page.on("websocket", lambda socket: socket.on("framereceived", receive))

    def reopen(self, aid):
        self.page.goto(f"{self.instance.url}#s={self.session}", wait_until="commit")
        self.stage = self.page.locator(f'.row[data-id="{aid}"] .canvas-v5')
        self.stage.scroll_into_view_if_needed()
        self.guest = self.stage.frame_locator("iframe[data-canvas-frame]")

    def click(self, name, *, host=False):
        self.stage.scroll_into_view_if_needed()
        root = self.stage if host else self.guest
        activate(self.page, root.get_by_role("button", name=name, exact=True))

    def draft(self, value):
        self.stage.scroll_into_view_if_needed()
        self.guest.get_by_label("Draft").fill(value, timeout=8000)

    def save(self, value, version):
        self.draft(value)
        self.click("Save draft")
        self.result({"status": "ok", "version": version})

    def result(self, value):
        expect(self.guest.locator("#result")).to_have_text(compact_json(value))

    def wait_until_mounted(self):
        # The host reveals the iframe after the runtime activation completes.
        self.stage.locator("iframe[data-canvas-frame]").wait_for(state="visible")

    def current(self, version, data, app="APP"):
        expect(self.guest.locator("#current")).to_have_text(
            compact_json([version, data, app])
        )

    def revision(self, executing, published):
        expect(self.stage).to_have_attribute("data-revision", str(executing))
        expect(self.stage).to_have_attribute("data-published-revision", str(published))

    def manifest(self, revision, files, heading, color):
        self.revision(revision, revision)
        expect(self.guest.get_by_role("heading")).to_have_text(heading)
        expect(self.guest.get_by_role("heading")).to_have_css("color", color)
        mount = self.mounts[-1]
        assert mount["executing_revision"] == mount["revision"] == revision
        assert mount["files"] == files
        digests = {
            name: hashlib.sha256(text.encode()).hexdigest()
            for name, text in files.items()
        }
        assert mount["digests"] == digests
        print("Mount", self.page.viewport_size["width"], revision, digests)


def compact_json(value):
    return json.dumps(value, separators=(",", ":"))


@pytest.fixture
def state_windows(linked, browser, request):  # noqa: F811
    save_server_log(request, linked.beta, "-owner")
    save_server_log(request, linked.alpha, "-link")
    with closing(open_page(browser, linked.beta)) as agent:
        publisher = Publisher(agent, linked.beta)
        direct = StateView(browser, linked.beta, False, publisher.log_id)
        phone = StateView(browser, linked.alpha, True, "beta/" + publisher.log_id)
        with closing(direct.page), closing(phone.page):
            yield publisher, direct, phone


def start_state(publisher, views, files):
    draft = json.loads(
        publisher.call("artifact_create", {"title": "Shared samples", "state": False})
    )
    for name, source in files.items():
        Path(draft["paths"][name]).write_text(source)
    aid = draft["id"]
    publisher.call("artifact_send", {"id": aid})
    for view in views:
        view.reopen(aid)
        view.wait_until_mounted()
        view.current(0, False)
        expect(view.stage.locator("iframe[data-canvas-frame]")).to_have_attribute(
            "sandbox", "allow-same-origin"
        )
    return aid, draft["paths"]


def state_ledger(publisher, aid):
    path = (
        publisher.server.root
        / ".aegis/state/canvas-v5"
        / publisher.log_id
        / f"{aid}.json"
    )
    return json.loads(path.read_text())


def no_state_delivery(publisher, views, turns, *, inbox=0):
    expect(
        publisher.page.locator(".row.sys .body").filter(has_text="done in")
    ).to_have_count(turns)
    for view in views:
        expect(view.page.locator(".row.inbox")).to_have_count(inbox)


def test_state_compare_and_swap(state_windows):
    publisher, desktop, phone = state_windows
    views = (desktop, phone)
    aid, _ = start_state(publisher, views, state_files("Shared samples", "navy"))
    initial = state_ledger(publisher, aid)
    for number in range(1, 6):
        desktop.save(str(number), number)
    phone.current(5, "5")
    phone.draft("phone")
    desktop.save("desktop", 6)
    phone.current(6, "desktop")
    phone.click("Save without base")
    expect(phone.guest.locator("#result")).to_have_text("Base required")
    phone.click("Save draft")
    phone.result({"status": "conflict", "data": "desktop", "version": 6})
    expect(phone.guest.get_by_label("Draft")).to_have_value("phone")
    phone.click("Reconcile and save")
    phone.result({"status": "ok", "version": 7})
    for view, expected in (
        (desktop, [[7, "desktop+phone"]]),
        (phone, [[1, "1"], [2, "2"], [3, "3"], [4, "4"], [5, "5"], [6, "desktop"]]),
    ):
        view.current(7, "desktop+phone")
        expect(view.guest.locator("#events")).to_have_text(compact_json(expected))
        print("onState", view.page.viewport_size["width"], expected)
        shot(view.stage, f"state-v7-{view.page.viewport_size['width']}")
        view.page.reload()
        view.wait_until_mounted()
        view.current(7, "desktop+phone")
    final = state_ledger(publisher, aid)
    assert final["runtime"]["version"] == 7
    assert final["runtime"]["data"] == "desktop+phone"
    assert final["revisions"] == initial["revisions"]
    no_state_delivery(publisher, views, 2)
    print(
        "Missing base rejected; stale base 5 returned v6 desktop; base 6 persisted combined v7"
    )


def test_deferred_reload(state_windows):
    publisher, desktop, phone = state_windows
    # Prepare the publication before opening the two measured runtime mounts.
    first = state_files("Earlier samples", "navy")
    aid, paths = start_state(publisher, (), first)
    for revision in range(1, 20):
        paths = publisher.revise(
            aid,
            paths,
            revision,
            {**first, "artifact.css": f"/* {revision + 1} */\n{first['artifact.css']}"},
        )
    first["artifact.css"] = "/* 20 */\n" + first["artifact.css"]
    second = state_files(
        "Later samples", "teal", STATE_SCRIPT.replace('"APP"', '"NEW"')
    )
    for view in (desktop, phone):
        view.reopen(aid)
        view.wait_until_mounted()
        view.current(0, False)
        view.manifest(20, first, "Earlier samples", "rgb(0, 0, 128)")
        view.draft("direct" if view is desktop else "linked")

    desktop.click("Save draft")
    desktop.result({"status": "ok", "version": 1})
    phone.current(1, "direct")
    phone.click("Save draft")
    phone.result({"status": "conflict", "data": "direct", "version": 1})
    publisher.revise(aid, paths, 20, second)

    addr = {"log_id": publisher.log_id, "artifact_id": aid}

    def send(view, expected, prior_receipt=None):
        view.click("Send sample")
        result = view.guest.locator("#receipt")
        expect(result).to_contain_text('"status":"accepted"')
        message = json.loads(result.inner_text())
        assert message["receipt"] != prior_receipt
        record = host_call(
            publisher.server,
            "canvas.runtime.message.receipt",
            {**addr, "request_id": message["receipt"], "recipient": publisher.log_id},
        )["receipt"]
        assert (record["executing_revision"], record["published_revision"]) == expected
        assert record["recipient"] == record["owner"] == publisher.log_id
        expect(
            publisher.page.locator(".row.inbox .from").filter(has_text=record["id"])
        ).to_have_count(1)
        print("Authorized script receipt", record)
        return message["receipt"]

    for view in (desktop, phone):
        view.revision(20, 21)
        reload_control = view.stage.get_by_role(
            "button", name="Reload Canvas", exact=True
        )
        expect(reload_control).to_be_visible()
        frame_rect = view.stage.locator("iframe[data-canvas-frame]").bounding_box()
        reload_rect = reload_control.bounding_box()
        assert reload_rect["y"] >= frame_rect["y"] + frame_rect["height"] - 1
        print("Deferred reload control below frame", view.page.viewport_size["width"])
        expect(view.guest.get_by_role("heading")).to_have_text("Earlier samples")
        expect(view.guest.get_by_role("heading")).to_have_css("color", "rgb(0, 0, 128)")
        view.current(1, "direct")
        expect(view.stage.locator(".canvas-messages summary")).to_contain_text("Manual")
        shot(view.stage, f"deferred-{view.page.viewport_size['width']}")
    old = send(phone, (20, 21))
    desktop.click("Reload Canvas", host=True)
    desktop.current(1, "direct", "NEW")
    desktop.manifest(21, second, "Later samples", "rgb(0, 128, 128)")
    # Reconciliation uses current v1, so only the old executing revision can
    # account for this refusal.
    phone.click("Reconcile and save")
    phone.result({"status": "reload_required"})
    phone.revision(20, 21)
    desktop.current(1, "direct", "NEW")
    assert state_ledger(publisher, aid)["runtime"]["data"] == "direct"
    new = send(desktop, (21, 21), old)
    phone.click("Reload Canvas", host=True)
    phone.current(1, "direct", "NEW")
    phone.manifest(21, second, "Later samples", "rgb(0, 128, 128)")
    expect(publisher.page.locator(".row.inbox")).to_have_count(2)
    for view in (desktop, phone):
        expect(view.page.locator(".row.inbox")).to_have_count(2)
        expect(view.stage.locator(".canvas-messages summary")).to_contain_text("Manual")
        shot(view.stage, f"reloaded-{view.page.viewport_size['width']}")
    ledger = state_ledger(publisher, aid)
    assert ledger["runtime"]["version"] == 1
    assert len(ledger["revisions"]) == 21
    assert set(ledger["script_messages"]) == {old, new}
    print(
        "Same base 0: first writer persisted v1, stale writer conflicted; compatible CAS base v1 on r20 then required reload"
    )


def test_restore_history(linked, state_windows):  # noqa: F811
    publisher, desktop, phone = state_windows
    incompatible = STATE_SCRIPT.replace(
        "  show(data, version);",
        """  if (data !== false) {
    aegis.state("unwanted replacement", { base: version }).catch(() => {});
    return { status: "incompatible" };
  }
  show(data, version);""",
        1,
    )
    old_files = state_files("Initial samples", "navy", incompatible)
    current_files = state_files("Current samples", "teal")
    aid, paths = start_state(publisher, (desktop, phone), old_files)
    publisher.revise(aid, paths, 1, current_files)
    desktop.click("Reload Canvas", host=True)
    desktop.current(0, False)
    desktop.save("saved samples", 1)
    addr = {"log_id": publisher.log_id, "artifact_id": aid}

    def restore(base):
        restored = json.loads(
            publisher.call(
                "artifact_restore",
                {"id": aid, "base": base, "revision": 1, "request_id": str(uuid4())},
            )
        )
        assert restored["status"] == "ok" and restored["revision"] == base + 1

    def awaiting(view):
        expect(
            view.stage.get_by_role("button", name="Reset to initial state")
        ).to_be_visible()
        expect(
            view.stage.get_by_role("button", name="Restore previous code and state")
        ).to_be_visible()
        ledger = state_ledger(publisher, aid)
        assert ledger["runtime"]["data"] == "saved samples"
        assert ledger["runtime"]["failure"]["reason"] == "incompatible"
        return ledger

    restore(2)
    desktop.click("Reload Canvas", host=True)
    before_restart = awaiting(desktop)
    assert before_restart["runtime"]["version"] == 1
    shot(desktop.stage, "recovery-desktop")
    # The earlier running instance cannot write while the owner awaits a decision.
    phone.draft("late writer")
    phone.click("Save draft")
    phone.result({"status": "reload_required"})
    assert state_ledger(publisher, aid) == before_restart
    linked.stop()
    linked.beta.start()
    linked.alpha.start()
    publisher.page.goto(f"{linked.beta.url}#s={publisher.log_id}")
    phone.reopen(aid)
    assert awaiting(phone) == before_restart
    shot(phone.stage, "recovery-phone")
    phone.click("Restore previous code and state", host=True)
    phone.current(2, "saved samples")
    phone.revision(4, 4)
    desktop.reopen(aid)
    desktop.current(2, "saved samples")

    restore(4)
    desktop.click("Reload Canvas", host=True)
    assert awaiting(desktop)["runtime"]["version"] == 2
    desktop.click("Reset to initial state", host=True)
    desktop.current(3, False)
    desktop.revision(5, 5)
    ledger = state_ledger(publisher, aid)
    assert any(
        item["data"] == "saved samples" and item["version"] == 2
        for item in ledger["runtime"]["recovery"]
    )
    assert ledger["runtime"]["data"] is False
    history = host_call(publisher.server, "canvas.source.read", addr)["history"]
    assert [row["id"] for row in history] == [1, 2, 3, 4, 5]
    assert [history[i].get("restored_from") for i in (2, 3, 4)] == [1, 2, 1]
    assert history[2]["author"]["kind"] == history[4]["author"]["kind"] == "agent"
    assert history[3]["author"]["kind"] == "person" and history[3]["author"]["link"]
    assert ledger["revisions"][:3] == before_restart["revisions"]
    for row, files in zip(
        history, (old_files, current_files, old_files, current_files, old_files)
    ):
        version = host_call(
            publisher.server, "canvas.source.read", {**addr, "revision": row["id"]}
        )
        assert version["files"] == files
        assert version["digests"] == row["digests"]
    no_state_delivery(publisher, (desktop, phone), 5)
    print("History", history, "state recovery", ledger["runtime"])


def test_restore_history_original_bridge(historical_linked, browser, request):  # noqa: F811
    pair = historical_linked
    save_server_log(request, pair.beta, "-owner")
    save_server_log(request, pair.alpha, "-link")
    with closing(open_page(browser, pair.beta)) as publisher:
        session = spawn(publisher)
        desktop_id, _ = _artifact(publisher, pair.beta, PICK, 0, title="Sample picker")
        phone_id, _ = _artifact(publisher, pair.beta, PICK, 2, title="Sample picker")
        pair.stop()
        pair.beta.historical = pair.alpha.historical = False
        pair.beta.start()
        pair.alpha.start()
        for mobile, instance, key, aid in (
            (False, pair.beta, session, desktop_id),
            (True, pair.alpha, "beta/" + session, phone_id),
        ):
            with closing(open_page(browser, instance, mobile)) as person:
                person.goto(f"{instance.url}#s={key}")
                selector = f"iframe[data-artifact='{aid}']"
                person.locator(selector).scroll_into_view_if_needed()
                expect(person.locator(selector)).to_have_attribute(
                    "sandbox", "allow-scripts"
                )
                guest = person.frame_locator(selector)
                expect(guest.locator("#st")).to_have_text("{}")
                shot(
                    person.locator(selector),
                    f"historical-clean-{390 if mobile else 1280}",
                )
                activate(person, guest.get_by_role("button", name="B"))
                expect(
                    person.locator(".row.inbox .from").filter(
                        has_text=f"artifact:{aid} · submit"
                    )
                ).to_have_count(1)
                print(
                    "Historical submit",
                    "linked phone" if mobile else "direct desktop",
                    aid,
                )
