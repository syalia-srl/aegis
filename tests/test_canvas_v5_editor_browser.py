"""Exact authored edits in the installed Canvas host, at desktop and phone widths."""

import json
import os
import re
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_browser import (  # noqa: F401
    browser,
    server,
    spawn,
    turns_done,
    wait_for_device_copy,
)
from .test_canvas_document_browser import capture, composed_pixels, host_call, pick

pytestmark = [pytest.mark.browser, pytest.mark.slow]

MARKUP = (
    "---\r\nstyles: extend\r\n---\r\n"
    "# Café 🐈\r\n\r\n"
    "<button id='guest'>First gesture</button><output id='result'></output>\r\n\r\n"
    "Repeat 🐈  \r\n\r\n"
    "<!-- Repeat &amp; with  spaces -->\r\n\r\n"
    "Repeat <i>inline</i> &amp;\r\n\r\n"
    "<figure data-note=' x '>\r\n"
    "<img src='/unused-image' alt='Figure'>\r\n"
    "<figcaption class='caption'>Repeat 🐈</figcaption>\r\n"
    "</figure>\r\n\r\n"
    "<script>document.body.dataset.nativeRan = 'yes';</script>\r\n"
)
CSS = ".caption { color: rgb(20, 90, 50); }\r\n/* untouched */\r\n"
SCRIPT = (
    "document.querySelector('#guest').onclick = event => {\r\n"
    "  const result = document.querySelector('#result');\r\n"
    "  result.dataset.trusted = String(event.isTrusted);\r\n"
    "  result.textContent += 'Generated 🐈';\r\n"
    "};\r\n"
)


def contrast(locator):
    foreground, background = locator.evaluate(
        """element => {
          const style = getComputedStyle(element);
          return [style.color, style.backgroundColor];
        }"""
    )

    ratio = contrast_ratio(rgb_channels(foreground), rgb_channels(background))
    print(f"{locator}: {foreground} on {background}, {ratio:.2f}:1")
    return ratio


def rgb_channels(rgb):
    assert rgb.startswith("rgb("), rgb
    return tuple(int(value) for value in rgb[4:-1].split(", "))


def contrast_ratio(foreground, background):
    def luminance(rgb):
        channels = [value / 255 for value in rgb]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

    dark, light = sorted(map(luminance, (foreground, background)))
    return (light + 0.05) / (dark + 0.05)


def painted_text_contrast(page, locator, name):
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    assert box is not None
    foreground = rgb_channels(locator.evaluate("el => getComputedStyle(el).color"))
    background, ink_pixels = composed_pixels(page, box, foreground, name)
    assert ink_pixels > 0, (name, foreground, background)
    ratio = contrast_ratio(foreground, background)
    print(
        f"{name}: {foreground} on {tuple(background)}, {ratio:.3f}:1 ({ink_pixels} ink pixels)"
    )
    return ratio


@pytest.mark.parametrize(
    ("mobile", "theme", "source_order"),
    [
        pytest.param(False, "ink", "adopted", id="desktop"),
        pytest.param(True, "ink", "adopted", id="phone"),
        pytest.param(False, "ink", "stale", id="desktop-stale"),
        pytest.param(True, "ink", "stale", id="phone-stale"),
        pytest.param(False, "logbook", "adopted", id="desktop-logbook"),
        pytest.param(True, "logbook", "adopted", id="phone-logbook"),
        pytest.param(False, "cobalt", "adopted", id="desktop-cobalt"),
        pytest.param(True, "cobalt", "adopted", id="phone-cobalt"),
    ],
)
def test_person_edits_exact_sources_and_reopens(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    theme,
    source_order,
    request,
):
    name = f"{'phone' if mobile else 'desktop'}-{theme}"
    if source_order == "stale":
        name += "-stale"
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):

        def save_server_log():
            (Path(folder) / "serve.log").write_text("".join(server.lines))

        request.addfinalizer(save_server_log)
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    outside = []

    def route(request_route):
        url = request_route.request.url
        if (
            url.startswith(f"http://127.0.0.1:{server.port}/")
            and "/unused-image" not in url
        ):
            request_route.continue_()
        else:
            outside.append(url)
            request_route.abort()

    page.route("http**/*", route)
    watching_source = False
    writes, responses, held = [], [], []

    def proxy(ws):
        upstream = ws.connect_to_server()
        write_ids = set()

        def send(raw):
            message = json.loads(raw)
            if watching_source and message.get("op") == "canvas.source.edit":
                write_ids.add(message["id"])
                writes.append(message["params"])
                if source_order == "stale" and len(writes) == 1:
                    held.append((upstream, raw))
                    return
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in write_ids:
                responses.append(message["result"])
            ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    page.route_web_socket("**/ws", proxy)
    page.add_init_script(f"localStorage.setItem('aegis.theme', {json.dumps(theme)})")
    page.goto(server.url)
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Editor proof"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    markup = (
        MARKUP
        if theme == "ink"
        else MARKUP.replace("styles: extend", "styles: replace")
    )
    expected = {"artifact.md": markup, "artifact.css": CSS, "artifact.js": SCRIPT}
    for file, text in expected.items():
        Path(draft["paths"][file]).write_bytes(text.encode())
    mcp(2, "artifact_send", {"id": aid})
    replies = page.locator(".row.prose .md").count()
    user_rows = page.locator(".row.user").count()

    def read():
        return host_call(
            server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
        )

    def assert_bytes(actual, wanted):
        assert {file: value.encode() for file, value in actual.items()} == {
            file: value.encode() for file, value in wanted.items()
        }

    with pytest.raises(AssertionError):
        assert_bytes(
            {**expected, "artifact.md": markup.replace("\r\n", "\n")}, expected
        )

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def click(locator):
        if mobile:
            locator.evaluate("element => element.scrollIntoView({block: 'center'})")
            locator.tap()
        else:
            locator.click()

    def control(label):
        return stage.get_by_role("button", name=label, exact=True)

    def shot(suffix):
        stage.get_by_role("group", name="Canvas mode").evaluate(
            "element => element.scrollIntoView({block: 'center'})"
        )
        capture(page, f"editor-{name}-{suffix}")

    def save():
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")

    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    guest = stage.frame_locator("[data-canvas-frame]")

    def first_gesture():
        frame = stage.locator("[data-canvas-frame]")
        frame.evaluate("frame => frame.scrollIntoView({block: 'center'})")
        # The guest document can contain the button before the host reveals
        # the activated frame. Measure the point a person can actually see.
        expect(frame).to_be_visible()
        button = guest.locator("#guest")
        bounds = button.bounding_box()
        assert bounds is not None
        x = bounds["x"] + bounds["width"] / 2
        y = bounds["y"] + bounds["height"] / 2
        assert frame.evaluate(
            "(el, [x, y]) => document.elementFromPoint(x, y) === el", [x, y]
        )
        assert button.evaluate(
            """el => {
              const {x, y, width, height} = el.getBoundingClientRect();
              return el.ownerDocument.elementFromPoint(x + width / 2, y + height / 2) === el;
            }"""
        )
        print(f"First gesture at ({x:.1f}, {y:.1f}): host iframe and guest button")
        if mobile:
            page.touchscreen.tap(x, y)
        else:
            page.mouse.click(x, y)
        result = guest.locator("#result")
        expect(result).to_have_text("Generated 🐈")
        expect(result).to_have_attribute("data-trusted", "true")

    first_gesture()
    shot("interact")
    assert_bytes(read()["files"], expected)

    click(control("Edit"))
    expect(stage.locator("[data-canvas-frame]")).to_be_hidden()
    edit = stage.frame_locator("[data-canvas-editor]")
    paragraph = edit.locator("p").filter(has_text=re.compile(r"^Repeat")).first
    caption = edit.locator("figcaption")
    expect(caption).to_have_css("color", "rgb(20, 90, 50)")
    expect(edit.locator("#result")).to_be_empty()
    expect(edit.locator("script")).to_have_count(0)
    expect(edit.locator("img")).not_to_have_attribute("src", "/unused-image")
    heading = edit.get_by_role("heading", name="Café 🐈")
    stage.locator("[data-canvas-editor]").evaluate(
        "frame => frame.scrollIntoView({block: 'center'})"
    )
    expect(heading).to_be_in_viewport()
    assert heading.evaluate("el => el.getBoundingClientRect().top") >= 0

    def caret(locator, offset):
        click(locator)
        locator.evaluate(
            "(element, offset) => element.ownerDocument.getSelection().collapse(element.firstChild, offset)",
            offset,
        )

    caret(paragraph, 6)
    page.keyboard.insert_text(" café")
    caret(caption, 6)
    page.keyboard.press("Backspace")
    page.keyboard.insert_text("ted")
    expect(paragraph).to_have_text("Repeat café 🐈")
    expect(caption).to_have_text("Repeated 🐈")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Pending")
    position = heading.evaluate(
        "el => ({ headingTop: el.getBoundingClientRect().top, "
        "scrollY: el.ownerDocument.defaultView.scrollY })"
    )
    print("Edit frame after caption editing:", position)
    shot("edit")
    # Editing a low caption can scroll the heading past the iframe edge.
    # Scroll back inside Edit to distinguish clipping from an unreachable heading.
    if position["headingTop"] < 0:
        frame = stage.locator("[data-canvas-editor]")
        frame.evaluate("el => el.scrollIntoView({block: 'center'})")
        frame.hover()
        page.mouse.wheel(0, -600)
        page.wait_for_function(
            """frame => frame.contentDocument.querySelector('h1').getBoundingClientRect().top >= 0""",
            arg=frame.element_handle(),
        )
        expect(heading).to_be_in_viewport()
        capture(page, f"editor-{name}-heading")
    save()
    expected["artifact.md"] = markup.replace("Repeat 🐈  ", "Repeat café 🐈  ").replace(
        ">Repeat 🐈</figcaption>", ">Repeated 🐈</figcaption>"
    )
    assert_bytes(read()["files"], expected)

    caret(paragraph, 2)
    paragraph.evaluate(
        """element => {
          const doc = element.ownerDocument;
          doc.getSelection().setBaseAndExtent(element.firstChild, 2,
            doc.querySelector('figcaption').firstChild, 4);
        }"""
    )
    selection = edit.locator("body").evaluate(
        "body => body.ownerDocument.getSelection().toString()"
    )
    page.keyboard.press("Backspace")
    expect(control("Open Source")).to_be_visible()
    assert (
        edit.locator("body").evaluate(
            "body => body.ownerDocument.getSelection().toString()"
        )
        == selection
    )
    assert_bytes(read()["files"], expected)
    shot("refused")
    click(control("Open Source"))
    picker = stage.get_by_role("combobox", name="Source file")
    for file in expected:
        pick(picker, file, touch=mobile)
        textarea = stage.get_by_role("textbox", name=file, exact=True)
        textarea.press("Control+Home")
        page.keyboard.insert_text(
            "/* exact */" if file != "artifact.md" else "<!-- exact -->"
        )
        expected[file] = (
            "/* exact */" if file != "artifact.md" else "<!-- exact -->"
        ) + expected[file]
        save()
        assert_bytes(read()["files"], expected)
    shot("source")
    # Use the actual picker and the textarea's keyboard selection, including
    # a final line beyond the initially visible portion of the source.
    picker.press("ArrowDown")
    picker.press("ArrowDown")
    picker.press("Enter")
    expect(picker).to_have_value("artifact.md")
    textarea = stage.get_by_role("textbox", name="artifact.md", exact=True)
    click(textarea)
    page.keyboard.press("Control+End")
    last_line = "<!-- final editable line -->"
    page.keyboard.insert_text(last_line)
    # Home stops at a visual line boundary in a wrapped textarea.
    for _ in last_line:
        page.keyboard.press("Shift+ArrowLeft")
    assert (
        textarea.evaluate("el => el.value.slice(el.selectionStart, el.selectionEnd)")
        == last_line
    )
    textarea.evaluate("el => el.scrollIntoView({block: 'end'})")
    capture(page, f"editor-{name}-final-line")
    hit = textarea.evaluate(
        """el => {
          const rect = el.getBoundingClientRect();
          const target = document.elementFromPoint(rect.right - 32, rect.bottom - 12);
          return target === el ? 'textarea' : target?.closest('#nav') ? 'navigator' : target?.tagName;
        }"""
    )
    print(f"Source bottom edge hit target: {hit}")
    ratios = [contrast(picker), contrast(textarea)]
    expected["artifact.md"] += last_line
    save()
    assert_bytes(read()["files"], expected)
    assert min(ratios) >= 4.5, ratios
    assert hit == "textarea", hit
    expect(page.locator("#nav")).to_be_visible()

    click(control("Interact"))
    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    first_gesture()
    page.reload()
    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    click(control("Edit"))
    expect(edit.locator("figcaption")).to_have_text("Repeated 🐈")
    assert_bytes(read()["files"], expected)
    assert "Generated" not in read()["files"]["artifact.md"]
    click(control("Source"))
    pick(picker, "artifact.css")
    css = stage.get_by_role("textbox", name="artifact.css", exact=True)
    status = stage.locator(".canvas-v5-editor [aria-live]")
    base = read()["revision"]
    original = expected["artifact.css"]
    remote = {**expected, "artifact.css": "R" + original[1:]}
    local = {**expected, "artifact.css": "L" + original[1:]}
    watching_source = True

    def patch(text):
        return {"file": "artifact.css", "start_byte": 0, "end_byte": 1, "text": text}

    def publish_remote():
        external = host_call(
            server,
            "canvas.source.edit",
            {
                "log_id": lid,
                "artifact_id": aid,
                "request_id": str(uuid4()),
                "base": base,
                "patches": [patch("R")],
            },
        )
        assert external == {"status": "ok", "revision": base + 1}
        published = read()
        assert published["revision"] == base + 1
        assert published["history"][-1]["author"]["kind"] == "person"
        assert_bytes(published["files"], remote)
        print(f"Owner r{base + 1}: {published['files']['artifact.css'].encode()!r}")

    def type_local(visible_revision, visible_css):
        expect(status).to_have_text(f"Base revision {visible_revision}")
        expect(css).to_have_value(visible_css.replace("\r\n", "\n"))
        css.press("Control+Home")
        css.press("Shift+ArrowRight")
        expect(status).to_have_text(f"Base revision {visible_revision}")
        expect(css).to_have_value(visible_css.replace("\r\n", "\n"))
        print(f"Before input r{visible_revision}: {css.input_value()!r}")
        page.keyboard.insert_text("L")
        expect(css).to_have_value(local["artifact.css"].replace("\r\n", "\n"))
        expect(status).to_have_attribute("data-save-state", "pending")

    if source_order == "adopted":
        publish_remote()
        type_local(base + 1, remote["artifact.css"])
        expect(status).to_have_text(f"Base revision {base + 2} · Saved")
        assert responses == [{"status": "ok", "revision": base + 2}]
        assert [(w["base"], w["patches"]) for w in writes] == [(base + 1, [patch("L")])]
        saved = read()
        assert saved["revision"] == base + 2
        assert saved["history"][-1]["author"]["kind"] == "person"
        assert_bytes(saved["files"], local)
        print(f"Owner r{base + 2}: {saved['files']['artifact.css'].encode()!r}")
        shot("source-adopted")
        assert page.locator(".row.prose .md").count() == replies
        page.reload()
        expect(control("Interact")).to_have_attribute("aria-pressed", "true")
        click(control("Source"))
        pick(picker, "artifact.css")
        expect(css).to_have_value(local["artifact.css"].replace("\r\n", "\n"))
        assert_bytes(read()["files"], local)
    else:
        # Freeze the autosave at the socket so the owner can publish R first.
        type_local(base, original)
        expect(control("Save edits")).to_be_disabled()
        assert len(held) == 1 and not responses
        assert_bytes(read()["files"], expected)
        publish_remote()
        expect(stage).to_have_attribute("data-published-revision", str(base + 1))
        upstream, request_bytes = held.pop()
        upstream.send(request_bytes)
        compare = control("Compare edits")
        expect(compare).to_be_visible()
        expect(compare).to_be_enabled()
        expect(status).to_have_text(
            f"Base revision {base} · Pending · New revision available"
        )
        assert [(w["base"], w["patches"]) for w in writes] == [(base, [patch("L")])]
        assert [(r["status"], r["current"]) for r in responses] == [
            ("conflict", base + 1)
        ]
        assert responses[0]["conflicts"] == [
            {
                "file": "artifact.css",
                "base_range": [0, 1],
                "original": "/",
                "published": "R",
                "proposed": "L",
            }
        ]
        assert_bytes(responses[0]["proposal"], local)
        expect(css).to_have_value(local["artifact.css"].replace("\r\n", "\n"))
        click(control("Edit"))
        click(control("Source"))
        expect(css).to_have_value(local["artifact.css"].replace("\r\n", "\n"))
        click(compare)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("fieldset legend")).to_have_text("artifact.css")
        expect(dialog.locator("pre")).to_have_text(["/", "L", "R"])
        capture(page, f"editor-{name}-source-conflict")
        final = read()
        assert final["revision"] == base + 1
        assert_bytes(final["files"], remote)
        original_snapshot = host_call(
            server,
            "canvas.source.read",
            {"log_id": lid, "artifact_id": aid, "revision": base},
        )
        assert_bytes(original_snapshot["files"], expected)
    expect(control("Source")).to_have_attribute("aria-pressed", "true")
    print(f"Source writes: {writes!r}; owner responses: {responses!r}")
    assert page.locator(".row.prose .md").count() == replies
    assert page.locator(".row.user").count() == user_rows
    assert not outside


@pytest.mark.parametrize("gesture", ["keyboard", "click", "tap"])
@pytest.mark.parametrize(
    "wrapper, selector, label",
    [
        ("{}", "td", "Cell"),
        ("  <figure>{}</figure>", "td", "Cell"),
        ("   <div data-note=' keep '>\r\n{}\r\n</div>  ", "td", "Cell"),
        ('<button id="run">Run</button>', "button", "Run"),
        ('<canvas width="250" height="90">Chart</canvas>', "canvas", "Chart"),
        ("<button><span>Run</span> **now**</button>", "button", "Run now"),
        ("<button>Yes</button> <button>No</button>", "button", ["Yes", "No"]),
        (
            "<button id='guest'>First gesture</button><output id='result'></output>",
            "button",
            "First gesture",
        ),
        ("<button>Yes</button>\r\n<button>No</button>", "button", ["Yes", "No"]),
        ("<input type='range'>\r\n<output>42</output>", "output", "42"),
        ("<p><button>Run</button></p>", "button", "Run"),
        ("<p><button>Run</button></p><p>Next</p>", "button", "Run"),
        ('<label>Volume <input type="range"></label>', "label", "Volume"),
        (
            "<span><strong><button>Yes</button></strong> <button>No</button></span>",
            "button",
            ["Yes", "No"],
        ),
    ],
    ids=[
        "table",
        "indented-figure",
        "indented-div",
        "button",
        "canvas",
        "formatted-label",
        "control-row",
        "control-output",
        "multiline-controls",
        "range-output",
        "control-paragraph",
        "leading-control-paragraph",
        "slider-label",
        "control-span",
    ],
)
def test_write_around_standalone_html(
    server,  # noqa: F811
    browser,  # noqa: F811
    gesture,
    wrapper,
    selector,
    label,
):
    original = wrapper.format("<table><tbody><tr><td>Cell</td></tr></tbody></table>")
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False, mobile=gesture == "tap"
    )
    edit = stage.get_by_role("button", name="Edit", exact=True)
    source = stage.get_by_role("button", name="Source", exact=True)
    body = stage.frame_locator("iframe[data-canvas-editor]").locator("body")
    before = body.locator(":scope > p:first-child")
    after = body.locator(":scope > p:last-child")

    def place(paragraph, key):
        if gesture == "keyboard":
            body.focus()
            page.keyboard.press(key)
        elif gesture == "tap":
            paragraph.tap()
        else:
            paragraph.click()

    edit.click()
    expect(body).to_be_editable()
    expect(body.locator(selector)).to_have_text(label)
    gaps = body.locator(":scope > p > br:only-child")
    if original.endswith("<p>Next</p>"):
        expect(gaps).to_have_count(3)
        expect(body.locator("p:has(button) + p:has(> br:only-child) + p")).to_have_text(
            "Next"
        )
    else:
        expect(gaps).to_have_count(2)
    if selector == "button":
        expect(body.locator(":scope > p:has(button)")).to_have_count(1)
    if selector == "output":
        expect(body.locator("input + output")).to_have_count(1)
    place(before, "Control+Home")
    place(after, "Control+End")
    source.click()
    expect(field).to_have_value(original.replace("\r\n", "\n"))
    assert not writes
    assert host_call(server, "canvas.source.read", address)["revision"] == 1

    edit.click()
    place(before, "Control+Home")
    page.keyboard.type("Intro")
    expect(before).to_have_text("Intro")
    place(after, "Control+End")
    page.keyboard.type("After")
    expect(after).to_have_text("After")
    expected = "Intro\n\n" + original + "\n\nAfter"
    source.click()
    expect(field).to_have_value(expected.replace("\r\n", "\n"))
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("· Saved")
    current = host_call(server, "canvas.source.read", address)
    assert current["files"]["artifact.md"].encode() == expected.encode()
    page.reload()
    edit.click()
    expect(before).to_have_text("Intro")
    expect(body.locator(selector)).to_have_text(label)
    expect(after).to_have_text("After")
    source.click()
    expect(field).to_have_value(expected.replace("\r\n", "\n"))


def test_edit_opens_before_reloaded_socket_is_ready(server, browser):  # noqa: F811
    original = 'Intro\n\n<canvas width="250" height="90">Chart</canvas>\n\nAfter'
    page, stage, field, address, _, _ = open_source_race(
        server, browser, original, False
    )
    held = []

    def delay_welcome(ws):
        upstream = ws.connect_to_server()

        def reply(raw):
            if json.loads(raw).get("t") == "welcome":
                held.append((ws, raw))
            else:
                ws.send(raw)

        upstream.on_message(reply)

    page.wait_for_function(
        """({log_id, artifact_id}) => {
          if (window.canvasCached) return true;
          const open = indexedDB.open('aegis');
          open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction(['fleet', 'transcripts']);
            const fleet = tx.objectStore('fleet').get('home');
            const transcript = tx.objectStore('transcripts').get(log_id);
            tx.oncomplete = () => {
              db.close();
              window.canvasCached = fleet.result?.metas.some(m => m.key === log_id) &&
                transcript.result?.entries.some(entry => entry.id === artifact_id);
            };
          };
        }""",
        arg=address,
        polling=100,
        timeout=9000,
    )
    page.route_web_socket("**/ws", delay_welcome)
    page.reload()
    stage.get_by_role("button", name="Edit", exact=True).click(timeout=5000)
    status = stage.locator(".canvas-v5-editor [aria-live]")
    expect(status).to_contain_text("Could not read source")
    assert len(held) == 1
    ws, raw = held.pop()
    ws.send(raw)
    body = stage.frame_locator("iframe[data-canvas-editor]").locator("body")
    expect(body).to_be_editable()
    expect(body.locator("canvas")).to_have_text("Chart")
    stage.get_by_role("button", name="Source", exact=True).click()
    expect(field).to_have_value(original)
    assert host_call(server, "canvas.source.read", address)["revision"] == 1


@pytest.mark.parametrize(
    "wrapper",
    ["{}", "<span>{}</span>", "<p>{}</p>", "<h1>Title</h1><p>{}</p><p>Next</p>"],
)
def test_inline_components_stay_in_one_sentence(
    server,  # noqa: F811
    browser,  # noqa: F811
    wrapper,
):
    original = wrapper.format("<button>Run</button> then <button>Stop</button>")
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False
    )
    stage.get_by_role("button", name="Edit", exact=True).click()
    body = stage.frame_locator("iframe[data-canvas-editor]").locator("body")
    if wrapper.startswith("<h1>"):
        sentence = body.locator("h1 + p:has(button)")
        expect(body.locator("p:has(button) + p")).to_have_text("Next")
    else:
        if wrapper != "<p>{}</p>":
            expect(body.locator(":scope > p")).to_have_count(1)
        sentence = body.locator(":scope > p:first-child")
        expect(body).to_have_text("Run then Stop")
    expect(sentence.locator("button")).to_have_text(["Run", "Stop"])
    expect(sentence).to_have_text("Run then Stop")
    stage.get_by_role("button", name="Source", exact=True).click()
    expect(field).to_have_value(original)
    assert not writes
    assert host_call(server, "canvas.source.read", address)["revision"] == 1


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize(
    "first,last,layout",
    [
        ("# Title", "", "html"),
        ("# Title", "## Next", "html"),
        ("First", "Last", "html"),
        ("<h1>Title</h1>", "<h2>Next</h2>", "adjacent"),
        ("<h1 data-note='x > y'>Title</h1>", "<p>Next</p>", "compact"),
        ("# Title", "## Next", "markdown"),
        ("<h1>Title</h1>", "<p>Next</p>", "chart"),
        ("<h1>Title</h1>", "<p>Next</p>", "canvas"),
        ("<h1>Title</h1>", "<p>Next</p>", "textarea"),
        ("<h1>Title</h1>", "<p>Next</p>", "button"),
        ("<h1>Title</h1>", "<p>Next</p>", "slider"),
        ("<section><h1>Title</h1>", "<p>Next</p></section>", "controls"),
        (
            "<h1><svg width='16' height='16'><circle cx='8' cy='8' r='6'/></svg>Title</h1>",
            "<h2>Next</h2>",
            "compact",
        ),
        ("<section><h1>Title</h1>", "<h2>Next</h2></section>", "section"),
        (
            "<article><div><h1><svg width='16' height='16'><title>Icon</title><path d='M1 1'/></svg>Title</h1>",
            "<p>Next</p></div></article>",
            "nested",
        ),
    ],
    ids=[
        "title",
        "headings",
        "prose",
        "adjacent-html",
        "compact-html",
        "markdown-table",
        "chart",
        "canvas",
        "textarea",
        "wrapped-button",
        "wrapped-slider",
        "nested-controls",
        "svg-heading",
        "section",
        "nested-icon",
    ],
)
def test_write_between_table_and_text(server, browser, mobile, first, last, layout):  # noqa: F811
    markup = "<table><tbody><tr><td>Cell</td></tr></tbody></table>"
    if layout == "markdown":
        markup = "| Foo |\n| --- |\n| Cell |"
    elif layout == "nested":
        markup = markup.replace("Cell", "<div><h3>Cell</h3><figure></figure></div>")
    elif layout == "chart":
        markup = '<div id="chart" style="height:80px">Chart</div>'
    elif layout == "canvas":
        markup = '<canvas width="250" height="90"></canvas>'
    elif layout == "button":
        markup = "<p><button>Run</button></p>"
    elif layout == "slider":
        markup = '<label>Volume <input type="range"></label>'
    elif layout == "controls":
        markup = "<p><span><button>Yes</button> <button>No</button></span></p>"
    elif layout == "textarea":
        markup = markup.replace(
            "Cell", "<textarea>Notes &amp; <p>literal</p> < 5</textarea>"
        )
    separator = {"html": "\n\n", "markdown": "\n\n", "adjacent": "\n"}.get(layout, "")
    original = first + separator + markup + (separator + last if last else "")
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False, mobile=mobile
    )
    edit = stage.get_by_role("button", name="Edit", exact=True)
    source = stage.get_by_role("button", name="Source", exact=True)
    frame = stage.locator("iframe[data-canvas-editor]")
    body = frame.content_frame.locator("body")
    component = body.locator("table, #chart, canvas, button, input").first
    top = (
        body.get_by_text("First", exact=True)
        if first == "First"
        else body.locator("h1")
    )
    bottom = body.get_by_text("Next" if last != "Last" else last, exact=True)

    def place(above):
        # Keep both gaps inside the frame even after typing shifts the
        # component, and keep the frame above the conversation controls.
        component.evaluate("el => el.scrollIntoView({block: 'center'})")
        frame.evaluate("el => el.scrollIntoView({block: 'center'})")
        box = component.bounding_box()
        neighbor = (top if above else bottom).bounding_box()
        start, end = (neighbor, box) if above else (box, neighbor)
        assert start["y"] + start["height"] < end["y"]
        x = box["x"] + 16
        y = (start["y"] + start["height"] + end["y"]) / 2
        if mobile:
            page.touchscreen.tap(x, y)
        else:
            page.mouse.click(x, y)
        assert body.evaluate("""body => {
            const doc = body.ownerDocument;
            const node = doc.getSelection().anchorNode;
            return doc.hasFocus() && node?.nodeName === "P" && !node.textContent;
        }""")

    edit.click()
    expect(body).to_be_editable()
    expect(component.locator("p")).to_have_count(0)
    expect(body.locator("svg p")).to_have_count(0)
    place(True)
    if last:
        place(False)
    source.click()
    expect(field).to_have_value(original)
    assert not writes
    assert host_call(server, "canvas.source.read", address)["revision"] == 1

    edit.click()
    place(True)
    page.keyboard.type("Intro")
    expect(body.get_by_text("Intro", exact=True)).to_be_visible()
    if last:
        place(False)
        if layout == "nested":
            page.context.grant_permissions(["clipboard-read", "clipboard-write"])
            page.evaluate("navigator.clipboard.writeText('After')")
            page.keyboard.press("Control+v")
        else:
            page.keyboard.type("After")
        expect(body.get_by_text("After", exact=True)).to_be_visible()
    expected = (
        first + "\n\nIntro\n\n" + markup + ("\n\nAfter\n\n" + last if last else "")
    )
    if layout in {"section", "nested", "controls"}:
        expected = first + "<p>Intro</p>" + markup + "<p>After</p>" + last
    source.click()
    expect(field).to_have_value(expected)
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("· Saved")
    assert (
        host_call(server, "canvas.source.read", address)["files"]["artifact.md"]
        == expected
    )
    page.reload()
    edit.click()
    expect(body.get_by_text("Intro", exact=True)).to_be_visible()
    expect(component).to_be_visible()
    if layout == "button":
        expect(component).to_have_text("Run")
    elif layout == "slider":
        expect(body.locator("label")).to_have_text("Volume")
        expect(component).to_have_attribute("type", "range")
    elif layout == "controls":
        expect(body.locator("p > span > button")).to_have_text(["Yes", "No"])
    elif layout == "chart":
        expect(component).to_have_text("Chart")
    elif layout == "textarea":
        expect(component.locator("textarea")).to_have_value(
            "Notes & <p>literal</p> < 5"
        )
    elif layout == "canvas":
        box = component.bounding_box()
        assert (box["width"], box["height"]) == (250, 90)
    else:
        expect(component.locator("td")).to_have_text("Cell")
    expect(component.locator("p")).to_have_count(0)
    if layout in {"section", "nested", "controls"}:
        expect(body.locator("section > p, article > div > p").first).to_have_text(
            "Intro"
        )
    if last:
        expect(body.get_by_text("After", exact=True)).to_be_visible()
    source.click()
    expect(field).to_have_value(expected)


def test_tap_moves_stale_caret_across_component(server, browser):  # noqa: F811
    original = "Before\n\n<figure><figcaption>Title</figcaption></figure>\n\nAfter"
    page, stage, _, address, _, _ = open_source_race(
        server, browser, original, False, mobile=True
    )
    stage.get_by_role("button", name="Edit", exact=True).tap()
    frame = stage.locator("iframe[data-canvas-editor]")
    body = frame.content_frame.locator("body")
    before = body.get_by_text("Before", exact=True)
    after = body.get_by_text("After", exact=True)
    after.tap()
    # Chromium sometimes dispatches the tap but leaves the collapsed
    # selection in the previous paragraph. Reproduce that at click capture.
    frame.evaluate("""frame => {
        const doc = frame.contentDocument;
        const old = doc.querySelector("p:last-child").lastChild;
        doc.addEventListener("click", () => doc.getSelection().collapse(old, old.length),
            {capture: true, once: true});
    }""")
    before.tap()
    page.keyboard.press("End")
    page.keyboard.type(" again")
    expect(body.get_by_text("Before again", exact=True)).to_be_visible()
    expect(after).to_have_text("After")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("· Saved")
    current = host_call(server, "canvas.source.read", address)
    assert current["files"]["artifact.md"] == original.replace("Before", "Before again")


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
def test_continuous_authored_writing(server, browser, mobile):  # noqa: F811
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.set_default_timeout(60_000)
    outside = []

    def route(request_route):
        if request_route.request.url.startswith(f"http://127.0.0.1:{server.port}/"):
            request_route.continue_()
        else:
            outside.append(request_route.request.url)
            request_route.abort()

    page.route("http**/*", route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    def gesture(locator):
        locator.evaluate("el => el.scrollIntoView({block: 'center'})")
        if mobile:
            locator.tap()
        else:
            locator.click()

    header = "---\r\nstyles: extend\r\n---\r\n"
    figure = (
        "<figure data-note=' x > y '>\r\n"
        "<div><figcaption><strong>Repeat</strong> &amp; 🐈</figcaption></div>\r\n"
        "</figure>"
    )
    rich = "Repeat **Repeat** and *Repeat*.\r\nSecond line &amp; 🐈."
    sources = [
        "",
        header,
        header + rich + "\n\n" + figure + "\r\n\r\n<!-- keep -->\r\n",
    ]
    for index, markup in enumerate(sources):
        draft = json.loads(
            mcp(
                index * 2 + 1, "artifact_create", {"title": "Writing proof"}
            ).removeprefix("mcp ok: ")
        )
        aid = draft["id"]
        expected = {
            "artifact.md": markup,
            "artifact.css": "/* keep */\r\n",
            "artifact.js": "",
        }
        for file, value in expected.items():
            Path(draft["paths"][file]).write_bytes(value.encode())
        mcp(index * 2 + 2, "artifact_send", {"id": aid})
        stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
        edit = stage.frame_locator("[data-canvas-editor]")

        def control(name):
            return stage.get_by_role("button", name=name, exact=True)

        def read():
            return host_call(
                server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
            )

        turns = page.locator(".row.prose .md").count()
        gesture(control("Edit"))
        if index < 2:
            gesture(edit.locator("body"))
            page.keyboard.type("One two!")
            expect(edit.locator("body")).to_contain_text("One two!")
            if index == 0 and not mobile:
                cdp = page.context.new_cdp_session(page)
                cdp.send(
                    "Input.imeSetComposition",
                    {"text": "é", "selectionStart": 1, "selectionEnd": 1},
                )
                cdp.send("Input.insertText", {"text": "é"})
                expect(edit.locator("p").first).to_have_text("One two!é")
                page.keyboard.press("Backspace")
                expect(edit.locator("p").first).to_have_text("One two!")
                cdp.detach()
            page.keyboard.press("Home")
            for _ in "One ":
                page.keyboard.press("ArrowRight")
            page.keyboard.press("Enter")
            expect(edit.locator("p").first).to_have_text("One")
            page.keyboard.press("Backspace")
            expect(edit.locator("p").first).to_have_text("One two!")
            page.keyboard.press("Enter")
            page.keyboard.press("ArrowLeft")
            page.keyboard.press("Delete")
            expect(edit.locator("p").first).to_have_text("One two!")
            page.keyboard.press("Home")
            page.keyboard.press("Enter")
            page.keyboard.press("End")
            page.keyboard.press("Enter")
            page.keyboard.type("Next")
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")
            page.keyboard.type("Last")
            expect(edit.locator("p").last).to_have_text("Last")
            page.keyboard.press("Home")
            page.keyboard.press("Shift+End")
            page.keyboard.type("L")
            page.keyboard.press("Backspace")
            page.keyboard.type("Final")
            expect(edit.locator("p").last).to_have_text("Final")
            expected["artifact.md"] += "\n\nOne two!\n\nNext\n\n\n\nFinal"
        else:
            bold = edit.locator("p strong")
            gesture(bold)
            page.keyboard.press("ArrowRight")
            page.keyboard.type("x")
            expect(bold).to_contain_text("x")
            emphasis = edit.locator("p em")
            gesture(emphasis)
            page.keyboard.type("y")
            expect(emphasis).to_contain_text("y")
            caption = edit.locator("figcaption strong")
            gesture(caption)
            page.keyboard.type("z")
            expect(caption).to_contain_text("z")
            first = edit.locator("p").first
            gesture(first)
            page.keyboard.press("Control+Home")
            for _ in range(90):
                if first.evaluate(
                    """el => {
                      const selection = el.ownerDocument.getSelection();
                      return selection.anchorNode === el.lastChild &&
                        selection.anchorOffset === el.lastChild.length;
                    }"""
                ):
                    break
                page.keyboard.press("ArrowRight")
            else:
                pytest.fail("The caret did not reach the end of the paragraph")
            page.keyboard.press("Enter")
            page.keyboard.type("Before")
            # The caret paragraphs stay between the authored prose and the figure.
            expect(edit.locator("p:has(+ figure) > br")).to_have_count(1)
            expect(edit.locator("p:has(+ p + figure)")).to_have_text("Before")
            gesture(edit.locator("figure + p").first)
            page.keyboard.type("After")
            expect(edit.locator("figure + p > br")).to_have_count(1)
            expect(edit.locator("figure + p + p")).to_have_text("After")
            expected["artifact.md"] = (
                header
                + rich.replace("**Repeat**", f"**{bold.text_content()}**").replace(
                    "*Repeat*.", f"*{emphasis.text_content()}*."
                )
                + "\n\nBefore\n\n"
                + figure.replace(
                    ">Repeat</strong>", f">{caption.text_content()}</strong>"
                )
                + "\r\n\r\nAfter\n\n<!-- keep -->\r\n"
            )
        capture(page, f"writing-{'phone' if mobile else 'desktop'}-{index}")
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
        assert read()["files"] == expected
        if index == 2:
            before = edit.locator("p:has(+ p + figure)")
            gesture(before)
            page.keyboard.press("End")
            page.keyboard.type(" again")
            expect(before).to_have_text("Before again")
            expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
                "Saved"
            )
            expected["artifact.md"] = expected["artifact.md"].replace(
                "\n\nBefore\n\n", "\n\nBefore again\n\n"
            )
            assert read()["files"] == expected
            page.reload()
        else:
            gesture(control("Interact"))
        expect(control("Interact")).to_have_attribute("aria-pressed", "true")
        gesture(control("Edit"))
        if index == 2:
            expect(edit.locator("p:has(+ p + figure)")).to_have_text("Before again")
            expect(edit.locator("figure + p > br")).to_have_count(1)
            expect(edit.locator("figure + p + p")).to_have_text("After")
        else:
            expect(edit.locator("p").last).to_have_text("Final")
        assert read()["files"] == expected
        assert page.locator(".row.prose .md").count() == turns
        assert not outside


def exercise_typed_completion_and_literal_undo(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    *,
    html_only=False,  # noqa: F811
):
    def profile():
        page = browser.new_page(
            viewport={"width": 390 if mobile else 1280, "height": 844},
            has_touch=mobile,
            is_mobile=mobile,
        )

        def route(request_route):
            url = request_route.request.url
            if (
                url.startswith(f"http://127.0.0.1:{server.port}/")
                and "/unused-image" not in url
            ):
                request_route.continue_()
            else:
                outside.append(url)
                request_route.abort()

        page.route("http**/*", route)
        return page

    def gesture(locator):
        locator.evaluate("el => el.scrollIntoView({block: 'center'})")
        if mobile:
            locator.tap()
        else:
            locator.click()

    outside = []
    page = profile()
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    session_url = page.url

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Typing proof"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    owner = {"log_id": lid, "artifact_id": aid}
    before = "---\r\nstyles: extend\r\n---\r\nRepeat 🐈: "
    after = "\r\n\r\n<!-- Repeat 🐈  -->\r\n\r\nKeep `**literal**`."
    expected = {
        "artifact.md": before + "start" + after,
        "artifact.css": CSS,
        "artifact.js": "",
    }
    for file, value in expected.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    mcp(2, "artifact_send", {"id": aid})

    def stage(p):
        return p.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def control(p, name):
        return stage(p).get_by_role("button", name=name, exact=True)

    def body(p):
        return stage(p).frame_locator("iframe[data-canvas-editor]").locator("body")

    def read(wanted):
        result = host_call(server, "canvas.source.read", owner)
        assert result["files"] == {**expected, "artifact.md": before + wanted + after}
        return result["revision"]

    def save(wanted):
        expect(stage(page).locator(".canvas-v5-editor [aria-live]")).to_contain_text(
            "Saved"
        )
        return read(wanted)

    def reopen(wanted, formatted, literal=None):
        other = profile()
        try:
            other.goto(server.url)
            other.goto(session_url)
            gesture(control(other, "Edit"))
            paragraph = body(other).locator("p").first
            if formatted:
                expect(paragraph.locator("strong")).to_have_text("hola")
            else:
                expect(paragraph).to_have_text("Repeat 🐈: start" + literal)
            expect(body(other).locator("code")).to_have_text("**literal**")
            gesture(control(other, "Source"))
            actual = stage(other).get_by_role("textbox", name="artifact.md", exact=True)
            expect(actual).to_have_value(
                (before + "start" + wanted + after).replace("\r\n", "\n")
            )
        finally:
            other.context.close()

    gesture(control(page, "Edit"))
    name = "phone" if mobile else "desktop"
    for index, (typed, escaped) in enumerate(
        [
            (" **hola**", " &#42;&#42;hola&#42;&#42;"),
            (" <strong>hola</strong>", " &lt;strong&gt;hola&lt;/strong&gt;"),
            (
                " <strong title='a > b' onclick='void 0'><em>hola</em></strong>",
                " &lt;strong title='a &gt; b' onclick='void 0'&gt;&lt;em&gt;hola&lt;/em&gt;&lt;/strong&gt;",
            ),
        ]
    ):
        if html_only and index != 1:
            continue
        paragraph = body(page).locator("p").first
        gesture(paragraph)
        page.keyboard.press("End")
        page.keyboard.type(typed[:-1])
        expect(paragraph).to_have_text("Repeat 🐈: start" + typed[:-1])
        capture(page, f"completion-{name}-{index}-incomplete")
        page.keyboard.type(typed[-1])
        expect(paragraph.locator("strong")).to_have_text("hola", timeout=2500)
        if index == 2:
            expect(paragraph.locator("strong")).to_have_attribute("title", "a > b")
            assert paragraph.locator("strong").get_attribute("onclick") is None
            expect(paragraph.locator("strong em")).to_have_text("hola")
        capture(page, f"completion-{name}-{index}-formatted")
        formatted = save("start" + typed)
        reopen(typed, formatted=True)
        for mode in ("Source", "Interact", "Edit"):
            gesture(control(page, mode))
        if mobile:
            gesture(control(page, "Undo interpretation"))
        else:
            gesture(paragraph)
            page.keyboard.press("Control+z")
        expect(paragraph).to_have_text("Repeat 🐈: start" + typed)
        expect(paragraph.locator("strong")).to_have_count(0)
        capture(page, f"completion-{name}-{index}-literal")
        literal = save("start" + escaped)
        reopen(escaped, formatted=False, literal=typed)
        print(
            f"{name} case {index}: independently reopened revisions {formatted} and {literal}; "
            f"owner Markdown {before + 'start' + typed + after!r} and "
            f"{before + 'start' + escaped + after!r}"
        )
        page.reload()
        gesture(control(page, "Edit"))
        expect(body(page).locator("p").first).to_have_text("Repeat 🐈: start" + typed)
        if html_only:
            assert not outside
            return
        if index < 2:
            # Remove the literal fragment with ordinary keystrokes to repeat at the same offset.
            paragraph = body(page).locator("p").first
            gesture(paragraph)
            page.keyboard.press("End")
            for _ in typed:
                page.keyboard.press("Backspace")
            save("start")

    paragraph.evaluate("""el => {
        el.ownerDocument.body.focus();
        const text = el.lastChild;
        el.ownerDocument.getSelection().collapse(text, text.length);
    }""")
    page.keyboard.type(". _tail_")
    expect(paragraph.locator("em")).to_have_text("tail")
    page.keyboard.type(", next!")
    expect(paragraph.locator("em")).to_have_text("tail")
    expect(paragraph).to_have_text("Repeat 🐈: start" + typed + ". tail, next!")
    expect(control(page, "Undo interpretation")).to_be_hidden()
    page.keyboard.press("Control+z")
    expect(paragraph).to_have_text("Repeat 🐈: start" + typed + ". tail, next!")
    save("start" + escaped + ". _tail_, next!")
    code = body(page).locator("code")
    code.evaluate("""el => {
        el.ownerDocument.body.focus();
        const text = el.firstChild;
        el.ownerDocument.getSelection().collapse(text, text.length);
    }""")
    literal_code = " **code** <em>code</em>"
    page.keyboard.type(literal_code)
    expect(code).to_have_text("**literal**" + literal_code)
    expect(code.locator("strong, em")).to_have_count(0)
    for _ in literal_code:
        page.keyboard.press("Backspace")
    expect(stage(page).locator(".canvas-v5-editor [aria-live]")).not_to_contain_text(
        "Pending"
    )

    paragraph.evaluate("""el => {
        el.ownerDocument.body.focus();
        const text = el.lastChild;
        el.ownerDocument.getSelection().collapse(text, text.length);
    }""")
    page.keyboard.type(" **stale**")
    expect(paragraph.locator("strong")).to_have_text("stale")
    base = save("start" + escaped + ". _tail_, next! **stale**")
    result = host_call(
        server,
        "canvas.source.edit",
        {
            **owner,
            "base": base,
            "request_id": str(uuid4()),
            "patches": [
                {
                    "file": "artifact.css",
                    "start_byte": 0,
                    "end_byte": 0,
                    "text": "/* newer */",
                }
            ],
        },
    )
    assert result["status"] == "ok"
    expect(stage(page).locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        f"Base revision {result['revision']}"
    )
    expect(control(page, "Undo interpretation")).to_be_hidden()
    page.keyboard.press("Control+z")
    expect(paragraph.locator("strong")).to_have_text("stale")
    assert host_call(server, "canvas.source.read", owner)["files"][
        "artifact.css"
    ].startswith("/* newer */")
    assert not outside


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize("case", ["emphasis", "inline", "block", "between", "continue"])
def test_standalone_typed_completion(server, browser, mobile, case):  # noqa: F811
    outside = []

    def profile():
        page = browser.new_page(
            viewport={"width": 390 if mobile else 1280, "height": 844},
            has_touch=mobile,
            is_mobile=mobile,
        )

        def route(request_route):
            url = request_route.request.url
            if (
                url.startswith(f"http://127.0.0.1:{server.port}/")
                and "/unused-image" not in url
            ):
                request_route.continue_()
            else:
                outside.append(url)
                request_route.abort()

        page.route("http**/*", route)
        return page

    def gesture(locator):
        locator.scroll_into_view_if_needed()
        if mobile:
            locator.tap()
        else:
            locator.click()

    page = profile()
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    session_url = page.url

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Standalone typing"}).removeprefix(
            "mcp ok: "
        )
    )
    aid = draft["id"]
    owner = {"log_id": lid, "artifact_id": aid}
    before = "Before\r\n\n" if case == "between" else ""
    after = "\r\n\r<!-- untouched -->\n\nAfter" if before else ""
    Path(draft["paths"]["artifact.md"]).write_bytes((before + after).encode())
    mcp(2, "artifact_send", {"id": aid})
    original = host_call(server, "canvas.source.read", owner)["files"]

    def stage(p):
        return p.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def control(p, name):
        return stage(p).get_by_role("button", name=name, exact=True)

    def body(p):
        return stage(p).frame_locator("iframe[data-canvas-editor]").locator("body")

    def read(text):
        result = host_call(server, "canvas.source.read", owner)
        assert result["files"] == {**original, "artifact.md": before + text + after}
        return result["revision"]

    def save(text):
        expect(stage(page).locator(".canvas-v5-editor [aria-live]")).to_contain_text(
            "Saved"
        )
        return read(text)

    def open_edit(p):
        gesture(control(p, "Edit"))
        return body(p)

    def reopen(text, formatted):
        other = profile()
        try:
            other.goto(server.url)
            other.goto(session_url)
            editor = open_edit(other)
            if formatted:
                expect(editor.locator(selector)).to_have_text("hola")
            else:
                expect(editor.locator(selector)).to_have_count(0)
                expect(editor).to_contain_text(raw)
            if before:
                expect(editor.locator("p").first).to_have_text("Before")
                expect(editor.locator("p").last).to_have_text("After")
            gesture(control(other, "Source"))
            expect(
                stage(other).get_by_role("textbox", name="artifact.md")
            ).to_have_value(
                (before + text + after).replace("\r\n", "\n").replace("\r", "\n")
            )
        finally:
            other.context.close()

    raw, literal, selector = {
        "emphasis": ("**hola**", "&#42;&#42;hola&#42;&#42;", "strong"),
        "inline": (
            "<strong>hola</strong>",
            "&lt;strong&gt;hola&lt;/strong&gt;",
            "strong",
        ),
        "block": ("<H2  title='a < b > c'>hola</H2>", None, "h2"),
        "continue": ("<p title='paragraph'>hola</p>", None, "p[title]"),
        "between": (
            "<Figure data-note='<em>hidden</em>' title='a > b' onclick='throw 1' "
            "style='background-image:url(/unused-image)'>"
            "<!-- <i>hidden</i> --><figcaption><strong>hola</strong></figcaption><p>Text</p></Figure>",
            None,
            "figure figcaption strong",
        ),
    }[case]
    if literal is None:
        literal = raw.replace("<", "&lt;").replace(">", "&gt;")
    editor = open_edit(page)
    gesture(editor.locator("p").nth(1 if before else 0))
    shot = f"standalone-{case}-{'phone' if mobile else 'desktop'}"
    remaining = raw
    if case == "between":
        end = raw.index("</em>") + len("</em>")
        page.keyboard.type(raw[:end])
        expect(editor).to_contain_text(raw[:end])
        expect(editor.locator("em")).to_have_count(0)
        comment_end = raw.index("</i>") + len("</i>")
        page.keyboard.type(raw[end:comment_end])
        expect(editor).to_contain_text(raw[:comment_end])
        expect(editor.locator("i")).to_have_count(0)
        remaining = raw[comment_end:]
    page.keyboard.type(remaining[:-1])
    expect(editor).to_contain_text(raw[:-1])
    expect(editor.locator(selector)).to_have_count(0)
    capture(page, shot + "-incomplete")
    page.keyboard.type(raw[-1])
    expect(editor.locator(selector)).to_have_text("hola", timeout=2500)
    if case == "between":
        figure = editor.locator("figure")
        expect(figure).to_have_attribute("title", "a > b")
        expect(figure).to_have_attribute("data-note", "<em>hidden</em>")
        assert figure.get_attribute("onclick") is None
        expect(figure.locator("p")).to_have_text("Text")
    if case == "block":
        expect(editor.locator("h2")).to_have_attribute("title", "a < b > c")
    capture(page, shot + "-formatted")
    if case == "continue":
        page.keyboard.press("Enter")
        page.keyboard.type("Next paragraph")
        expect(editor.locator("p").nth(1)).to_have_text("Next paragraph")
        capture(page, shot + "-continued")
        save(raw + "\n\nNext paragraph")
        assert page.locator(".row.prose .md").count() == 2
        assert not outside
        return
    formatted = save(raw)
    reopen(raw, True)
    if mobile:
        gesture(control(page, "Undo interpretation"))
    else:
        gesture(editor.locator(selector))
        page.keyboard.press("Control+z")
    expect(editor).to_contain_text(raw)
    expect(editor.locator(selector)).to_have_count(0)
    capture(page, shot + "-literal")
    escaped = save(literal)
    reopen(literal, False)
    paragraph = editor.locator("p").nth(1 if before else 0)
    gesture(paragraph)
    for _ in range(len(raw) + 1):
        if paragraph.evaluate("""el => {
            const selection = el.ownerDocument.getSelection();
            return selection.anchorNode === el.lastChild &&
                selection.anchorOffset === el.lastChild.length;
        }"""):
            break
        page.keyboard.press("ArrowRight")
    page.keyboard.type(" next")
    expect(editor).to_contain_text(raw + " next")
    save(literal + " next")
    print(f"{shot}: independently reopened revisions {formatted} and {escaped}")
    assert page.locator(".row.prose .md").count() == 2
    assert not outside


def exercise_selection_formatting_and_clipboard(server, browser, mobile):  # noqa: F811
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    outside = []

    def route(request_route):
        url = request_route.request.url
        if url.startswith(f"http://127.0.0.1:{server.port}/"):
            request_route.continue_()
        else:
            outside.append(url)
            request_route.abort()

    page.route("http**/*", route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    session_url = page.url

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Selection proof"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    owner = {"log_id": lid, "artifact_id": aid}
    before = "---\r\nstyles: extend\r\n---\r\n<!-- keep &amp; 🐈 -->\n\n"
    after = "\r\n\n<figure data-note=' keep '><figcaption>Café &amp; tail</figcaption></figure>\r\n"
    Path(draft["paths"]["artifact.md"]).write_bytes(
        (before + "Start word tail" + after).encode()
    )
    mcp(2, "artifact_send", {"id": aid})

    def control(name):
        return page.locator(f'.row[data-id="{aid}"] .canvas-v5').get_by_role(
            "button", name=name, exact=True
        )

    def gesture(locator):
        locator.scroll_into_view_if_needed()
        if mobile:
            locator.tap()
        else:
            locator.click()

    def select(locator, start, end):
        locator.evaluate(
            """(el, [start, end]) => {
                const doc = el.ownerDocument;
                doc.body.focus();
                doc.getSelection().setBaseAndExtent(el.firstChild, start, el.firstChild, end);
            }""",
            [start, end],
        )

    gesture(control("Edit"))
    body = page.frame_locator("iframe[data-canvas-editor]").locator("body")
    paragraph = body.locator("p").first
    select(paragraph, 6, 10)
    if mobile:
        gesture(control("Bold"))
    else:
        page.keyboard.press("Control+b")
    expect(paragraph.locator("strong")).to_have_text("word", timeout=2500)
    capture(page, f"selection-{'phone' if mobile else 'desktop'}")
    if mobile:
        gesture(control("Bold"))
    else:
        page.keyboard.press("Control+b")
    expect(paragraph.locator("strong")).to_have_count(0)
    select(paragraph, 6, 10)
    page.evaluate("navigator.clipboard.writeText('**literal** <em>text</em>')")
    if mobile:
        gesture(control("Paste literal"))
    else:
        page.keyboard.press("Control+Shift+v")
    expect(paragraph).to_have_text("Start **literal** <em>text</em> tail")
    expect(paragraph.locator("em,strong")).to_have_count(0)
    page.keyboard.type("!")
    wanted = (
        before
        + "Start &#42;&#42;literal&#42;&#42; &#60;em&#62;text&#60;&#47;em&#62;! tail"
        + after
    )
    expect(page.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    assert (
        host_call(server, "canvas.source.read", owner)["files"]["artifact.md"] == wanted
    )
    page.goto(session_url)
    gesture(control("Edit"))
    expect(paragraph).to_have_text("Start **literal** <em>text</em>! tail")
    caption = body.locator("figcaption")
    select(caption, 0, 4)
    if mobile:
        gesture(control("Emphasis"))
    else:
        page.keyboard.press("Control+i")
    expect(caption.locator("em")).to_have_text("Café")
    select(paragraph, 0, 5)
    if mobile:
        gesture(control("Inline code"))
    else:
        page.keyboard.press("Control+`")
    expect(paragraph.locator("code")).to_have_text("Start")
    if mobile:
        gesture(control("Inline code"))
    else:
        page.keyboard.press("Control+`")
    expect(paragraph.locator("code")).to_have_count(0)
    select(paragraph, 0, 5)
    page.evaluate(r"""() => navigator.clipboard.write([new ClipboardItem({
        'text/plain': new Blob(['Rich\n\nNext'], {type: 'text/plain'}),
        'text/html': new Blob([
          '<p><span style="font-weight: 700">Rich</span></p><p><i>Next</i></p>'
        ], {type: 'text/html'})
    })])""")
    page.keyboard.press("Control+v")
    expect(body.locator("p").first.locator("strong")).to_have_text("Rich")
    expect(body.locator("p").nth(1).locator("em")).to_have_text("Next")
    page.keyboard.type("?")
    expect(body.locator("p").nth(1)).to_contain_text("Next?")
    capture(page, f"clipboard-{'phone' if mobile else 'desktop'}")
    expect(page.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    wanted = wanted.replace("Start", "<strong>Rich</strong>\n\n<em>Next</em>?").replace(
        "figcaption>Café", "figcaption><em>Café</em>"
    )
    actual = host_call(server, "canvas.source.read", owner)["files"]["artifact.md"]
    assert actual == wanted, (repr(actual), repr(wanted))
    page.goto(session_url)
    gesture(control("Edit"))
    expect(body.locator("p").nth(1)).to_contain_text(
        "Next? **literal** <em>text</em>! tail"
    )
    expect(caption.locator("em")).to_have_text("Café")
    mixed = body.evaluate(
        """el => {
            const doc = el.ownerDocument;
            doc.body.focus();
            const start = el.querySelector('p strong').firstChild;
            const end = el.querySelector('figcaption em').firstChild;
            const selection = doc.getSelection();
            selection.setBaseAndExtent(start, 0, end, end.length);
            return selection.toString();
        }"""
    )
    gesture(control("Bold"))
    expect(control("Open Source")).to_be_visible()
    expect(page.locator(".canvas-v5-editor [aria-live]")).not_to_contain_text("Pending")
    assert body.evaluate("el => el.ownerDocument.getSelection().toString()") == mixed
    assert (
        host_call(server, "canvas.source.read", owner)["files"]["artifact.md"] == wanted
    )
    next_paragraph = body.locator("p").nth(1)
    select(next_paragraph.locator("em"), 0, 4)
    gesture(control("Inline code"))
    code = next_paragraph.locator("code")
    expect(code).to_have_text("Next")
    page.evaluate("navigator.clipboard.writeText('**x** <b>')")
    page.keyboard.press("Control+v")
    expect(code).to_have_text("**x** <b>")
    expect(code.locator("b,strong")).to_have_count(0)
    next_paragraph.evaluate("""el => {
        const doc = el.ownerDocument;
        doc.body.focus();
        const text = el.lastChild;
        doc.getSelection().collapse(text, text.length);
    }""")
    page.evaluate(r"navigator.clipboard.writeText(' one\n\ntwo')")
    page.keyboard.press("Control+v")
    expect(next_paragraph).to_contain_text("tail one")
    expect(body.locator("p").nth(2)).to_have_text("two")
    expect(page.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    wanted = wanted.replace("<em>Next</em>?", "<em>`**x** <b>`</em>?").replace(
        "&#62;! tail", "&#62;! tail one\n\ntwo"
    )
    actual = host_call(server, "canvas.source.read", owner)["files"]["artifact.md"]
    assert actual == wanted, (repr(actual), repr(wanted))
    assert not outside


def exercise_generated_locations_and_source_navigation(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    request,
):
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        request.addfinalizer(
            lambda: (Path(folder) / f"generated-{mobile}.serve.log").write_text(
                "".join(server.lines)
            )
        )
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.route(
        "http**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
            else route.abort()
        ),
    )
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Generated output"}).removeprefix(
            "mcp ok: "
        )
    )
    aid = draft["id"]
    expected = {
        "artifact.md": (
            "Neighboring prose.\n\n"
            "<input id='person' aria-label='Personal entry'>\n\n"
            "<p id='panel'><button id='run'>Run</button> "
            "<output id='value'>Authored value</output></p>\n\n"
            "<canvas id='drawing' width='40' height='20'></canvas>\n\n"
            "Another paragraph.\n"
        ),
        "artifact.js": """document.querySelector('#run').onclick = () => {
  document.querySelector('#value').textContent = '73129';
  const extra = document.createElement('span');
  extra.textContent = 'Runtime insertion';
  document.querySelector('#panel').appendChild(extra);
  document.querySelector('#drawing').getContext('2d').fillRect(0, 0, 40, 20);
  document.body.appendChild(document.createTextNode('Unanchored runtime text'));
};\n""",
        "artifact.css": "output { font-weight: bold; }\n",
    }
    for file, value in expected.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    mcp(2, "artifact_send", {"id": aid})

    def activate(locator):
        locator.scroll_into_view_if_needed()
        (locator.tap if mobile else locator.click)()

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def control(name):
        return stage.get_by_role("button", name=name, exact=True)

    def verify_bytes():
        result = host_call(
            server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
        )
        assert {k: v.encode() for k, v in result["files"].items()} == {
            k: v.encode() for k, v in expected.items()
        }

    frame = stage.locator("[data-canvas-frame]")
    frame.evaluate("node => node.scrollIntoView({block: 'center'})")
    live = stage.frame_locator("[data-canvas-frame]")
    live.locator("#person").fill("Private input", timeout=10_000)
    activate(live.locator("#run"))
    expect(live.locator("#value")).to_have_text("73129")
    expect(live.locator("#panel")).to_contain_text("Runtime insertion")
    expect(live.locator("body")).to_contain_text("Unanchored runtime text")
    expect(live.locator("#drawing")).to_have_attribute(
        "style", re.compile(r"content: url")
    )
    capture(page, f"generated-{mobile}-interact")
    activate(control("Edit"))
    edit = stage.frame_locator("[data-canvas-editor]")
    expect(edit.locator("#value")).to_have_text("Authored value")
    expect(edit.locator("#run")).to_have_attribute("inert", "")
    expect(edit.locator("body")).not_to_contain_text("Runtime")
    expect(edit.locator("body")).not_to_contain_text("73129")
    expect(edit.locator("#person")).to_have_value("")
    known = edit.get_by_role("button", name="Generated · Open artifact.js", exact=True)
    unknown = edit.get_by_role(
        "button", name="Generated · Choose source file", exact=True
    )
    expect(known).to_have_count(2)
    expect(known.first).to_be_visible()
    assert (
        known.first.evaluate("node => getComputedStyle(node, '::before').content")
        == '"Generated · Open artifact.js"'
    )
    expect(stage.locator("[data-canvas-frame]")).to_have_count(0)
    expect(unknown).to_have_count(1)
    expect(edit.locator("#panel + button")).to_have_attribute(
        "aria-label", "Generated · Open artifact.js"
    )
    expect(edit.locator(":is(#drawing, p:has(> #drawing)) + button")).to_have_attribute(
        "aria-label", "Generated · Open artifact.js"
    )
    stage.locator("[data-canvas-editor]").evaluate(
        "node => node.scrollIntoView({block: 'center'})"
    )
    known.first.evaluate("node => node.scrollIntoView({block: 'center'})")
    capture(page, f"generated-{mobile}-edit")

    activate(known.first)
    expect(control("Source")).to_have_attribute("aria-pressed", "true")
    selector = stage.get_by_role("combobox", name="Source file")
    expect(selector).to_have_value("artifact.js")
    script = stage.get_by_role("textbox", name="artifact.js")
    expect(script).to_be_focused()
    expect(script).to_have_value(expected["artifact.js"])
    selector.evaluate("node => node.scrollIntoView({block: 'center'})")
    capture(page, f"generated-{mobile}-source")
    activate(control("Edit"))
    unknown.evaluate("node => node.click()")
    expect(control("Edit")).to_have_attribute("aria-pressed", "true")
    activate(unknown)
    expect(control("Source")).to_have_attribute("aria-pressed", "true")
    expect(selector).to_be_focused()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    expect(selector).to_be_focused()
    expect(selector).to_have_value("artifact.css")
    expect(stage.get_by_role("textbox", name="artifact.css")).to_have_value(
        expected["artifact.css"]
    )
    verify_bytes()

    activate(control("Edit"))
    prose = edit.get_by_text("Neighboring prose.", exact=True)
    activate(prose)
    page.keyboard.press("End")
    page.keyboard.insert_text(" Updated")
    expected["artifact.md"] = expected["artifact.md"].replace(
        "Neighboring prose.", "Neighboring prose. Updated"
    )
    expect(edit.get_by_text("Neighboring prose. Updated", exact=True)).to_be_visible()
    activate(known.first)
    expect(selector).to_have_value("artifact.js")
    activate(control("Edit"))
    expect(edit.get_by_text("Neighboring prose. Updated", exact=True)).to_be_visible()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    expect(known).to_have_count(0)
    expect(unknown).to_have_count(1)
    verify_bytes()
    print(
        f"Guest displayed 73129; owner Markdown after authored edit: {expected['artifact.md']!r}"
    )

    page.reload()
    stage.wait_for()
    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    activate(control("Edit"))
    expect(edit.get_by_text("Neighboring prose. Updated", exact=True)).to_be_visible()
    expect(edit.get_by_role("button", name=re.compile("^Generated"))).to_have_count(0)
    verify_bytes()


def exercise_drag_authored_selection(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    request,
    *,
    save_order=None,
    ack_order=None,
    outside_host=False,
):
    name = "phone" if mobile else "desktop"
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        request.addfinalizer(
            lambda: (
                Path(folder) / f"drag-{name}-{save_order or 'direct'}.serve.log"
            ).write_text("".join(server.lines))
        )
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.route(
        "http**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
            else route.abort()
        ),
    )
    sent = []
    page.on(
        "websocket",
        lambda socket: socket.on("framesent", lambda data: sent.append(data)),
    )
    held, writes, replies = [], [], []
    held_ack = []
    after_byte = 150
    last_patch = {
        "file": "artifact.md",
        "start_byte": after_byte,
        "end_byte": after_byte,
        "text": " new",
    }
    if save_order or ack_order:

        def proxy(ws):
            upstream = ws.connect_to_server()
            write_ids = set()
            last_ids = set()

            def send(raw):
                message = json.loads(raw)
                if message.get("op") == "canvas.source.edit":
                    write_ids.add(message["id"])
                    writes.append(message["params"])
                    if ack_order and last_patch in message["params"]["patches"]:
                        last_ids.add(message["id"])
                    if save_order and len(writes) == 1:
                        held.append((upstream, raw))
                        return
                upstream.send(raw)

            def reply(raw):
                message = json.loads(raw)
                if message.get("t") == "reply" and message["id"] in write_ids:
                    replies.append(message)
                    if (
                        message["id"] in last_ids
                        and message.get("result", {}).get("status") == "ok"
                    ):
                        held_ack.append((ws, raw))
                        return
                ws.send(raw)

            ws.on_message(send)
            upstream.on_message(reply)

        page.route_web_socket("**/ws", proxy)
        page.expose_function("hasHeldWrite", lambda: bool(held))
        page.expose_function("hasHeldAck", lambda: bool(held_ack))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, operation, args):
        page.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Authored drag"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    initial = {
        "artifact.md": (
            "Move **café** &amp; 🐈\r\n\r\n"
            "<!-- keep  &amp; -->\r\n\n"
            "Before.\n\n"
            "<figure data-note=' x > y '><figcaption>Title here</figcaption></figure>\r\n\r\n"
            "After.\n\nTail café.\r\n"
        ),
        "artifact.css": "figure { margin: 0; }\r\n",
        "artifact.js": "// preserved\r\n",
    }
    wanted = {
        **initial,
        "artifact.md": (
            "<!-- keep  &amp; -->\r\n\n"
            "New Before.\n\n"
            "<figure data-note=' x > y '><figcaption>New Title here</figcaption></figure>\r\n\r\n"
            "After new.\r\n\r\nMove **café** &amp; 🐈\n\nTail café.\r\n"
        ),
    }
    if save_order == "invalid":
        initial["artifact.md"] += '\r\n<div id="invalid-drop"></div>\r\n'
        initial["artifact.css"] += "#invalid-drop { height: 32px; }\r\n"
    for file, value in initial.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    mcp(2, "artifact_send", {"id": aid})

    address = {"log_id": lid, "artifact_id": aid}

    def snapshot():
        return host_call(server, "canvas.source.read", address)

    def read():
        return snapshot()["files"]

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def control(label):
        return stage.get_by_role("button", name=label, exact=True)

    def activate(locator):
        locator.scroll_into_view_if_needed()
        (locator.tap if mobile else locator.click)()

    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    activate(control("Edit"))
    frame = stage.locator("[data-canvas-editor]")
    edit = stage.frame_locator("[data-canvas-editor]")
    before = edit.locator("p").filter(has_text="Before.")
    after = edit.locator("p").filter(has_text="After")
    moved = edit.locator("p").filter(has_text="Move café")
    caption = edit.locator("figcaption")
    frame.evaluate("el => el.scrollIntoView({block: 'center'})")

    def caret(locator, offset):
        activate(locator)
        locator.evaluate(
            "(el, offset) => el.ownerDocument.getSelection().collapse(el.firstChild, offset)",
            offset,
        )

    status = stage.locator(".canvas-v5-editor [aria-live]")
    edited_once = {
        **initial,
        "artifact.md": initial["artifact.md"].replace("Before.", "New Before."),
    }

    def release_save():
        upstream, raw = held.pop()
        upstream.send(raw)
        expect(status).to_have_text("Base revision 2 · Saved")
        published = snapshot()
        assert (published["revision"], published["files"]) == (2, edited_once)

    if save_order or ack_order:
        module_url = page.evaluate("""() => performance.getEntriesByType("resource")
          .find(entry => new URL(entry.name).pathname.endsWith("/canvas-v5-editor.js")).name""")
        served = page.request.get(module_url)
        assert served.ok
        served_hash = sha256(served.body()).hexdigest()
        print(f"Chromium loaded {module_url}; served SHA256 {served_hash}")
        if expected_hash := os.environ.get("AEGIS_TEST_CANVAS_EDITOR_SHA256"):
            assert served_hash == expected_hash
    if save_order:
        caret(before, 0)
        page.keyboard.insert_text("New ")
        page.evaluate("""async () => {
          const until = performance.now() + 5000;
          while (!(await window.hasHeldWrite())) {
            if (performance.now() > until) throw Error("No held autosave");
            await new Promise(requestAnimationFrame);
          }
        }""")
        assert snapshot()["revision"] == 1
        assert read() == initial
        if save_order in {"before", "outside"}:
            release_save()
    else:
        for locator, offset, text in [
            (caption, 0, "New "),
            (before, 0, "New "),
            (after, 5, " new"),
        ]:
            if ack_order and locator is after:
                # The final insertion must have its own reply to retain.
                expect(status).to_contain_text("Saved")
            caret(locator, offset)
            page.keyboard.insert_text(text)
        expect(caption).to_have_text("New Title here")
        expect(before).to_have_text("New Before.")
        expect(after).to_have_text("After new.")
        capture(page, f"drag-{name}-before")

    cdp = page.context.new_cdp_session(page)
    if not mobile:
        cdp.send("Input.setInterceptDrags", {"enabled": True})

    mouse_payloads = []

    def mouse(kind, x, y, **details):
        if kind == "mouseMoved" and details.get("buttons") == 1:
            # Chromium needs the active button as well as the buttons mask.
            # Omitting it after a pause can release capture before pointermove.
            details["button"] = "left"
        payload = {"type": kind, "x": x, "y": y, **details}
        cdp.send("Input.dispatchMouseEvent", payload)
        mouse_payloads.append(payload)

    def select(start, end):
        start.evaluate(
            """(el, end) => el.ownerDocument.getSelection().setBaseAndExtent(
              el.firstChild, 0, end.lastChild, end.lastChild.length)""",
            end.element_handle(),
        )

    def gesture(target, suffix, *, cancel=False, lower=True, offset=None, stale=False):
        frame.evaluate("el => el.scrollIntoView({block: 'center'})")
        target.scroll_into_view_if_needed()
        if mobile:
            handle = edit.get_by_role("button", name="Drag selection")
            expect(handle).to_be_visible()
            rect = handle.bounding_box()
            x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
        else:
            local = frame.evaluate(
                """frame => {
                  const r = frame.contentDocument.getSelection().getRangeAt(0).getClientRects()[0];
                  return [r.x + Math.min(5, r.width / 2), r.y + r.height / 2];
                }"""
            )
            rect = frame.bounding_box()
            x, y = rect["x"] + local[0], rect["y"] + local[1]
        rect = target.bounding_box()
        tx = rect["x"] + min(12, rect["width"] / 2)
        ty = rect["y"] + rect["height"] * (0.8 if lower else 0.2)
        if offset is not None:
            left, top = target.evaluate(
                """(el, offset) => {
                  const range = el.ownerDocument.createRange();
                  range.setStart(el.firstChild, offset);
                  range.collapse(true);
                  const r = range.getBoundingClientRect();
                  return [r.left + 2, r.top + r.height / 2];
                }""",
                offset,
            )
            frame_rect = frame.bounding_box()
            tx, ty = frame_rect["x"] + left, frame_rect["y"] + top
        for hit in [(x, y), (tx, ty)]:
            assert frame.evaluate(
                "(frame, [x, y]) => document.elementFromPoint(x, y) === frame", hit
            ), hit
        paused_drag = (
            not mobile and not ack_order and not save_order and suffix == "cancel"
        )
        if paused_drag:
            frame.evaluate("""frame => {
              const doc = frame.contentDocument;
              window.pausedDrag = [];
              for (const type of ["pointerdown", "gotpointercapture", "pointermove",
                                  "lostpointercapture", "pointerup", "pointercancel"]) {
                doc.addEventListener(type, event => {
                  if (event.isTrusted && event.pointerType === "mouse") {
                    window.pausedDrag.push([type, event.pointerId, event.buttons]);
                  }
                }, true);
              }
            }""")
        if mobile:
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]},
            )
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": "touchMove", "touchPoints": [{"x": tx, "y": ty}]},
            )
        else:
            mouse("mouseMoved", x, y)
            if suffix == "outside":
                frame.evaluate(
                    """(frame, hostFallback) => {
                  const doc = frame.contentDocument;
                  window.outsideCapture = [];
                  for (const type of ["gotpointercapture", "lostpointercapture",
                                      "pointercancel"]) {
                    doc.addEventListener(type, e => {
                      window.outsideCapture.push([type, e.isTrusted, e.pointerId]);
                    }, true);
                  }
                  if (hostFallback) {
                    // Simulate a capture request which the browser does not grant.
                    doc.documentElement.setPointerCapture = id => {
                      window.outsideCaptureRequest = id;
                    };
                  }
                }""",
                    outside_host,
                )
            mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
            if suffix == "outside" and outside_host:
                frame.evaluate("""frame => {
                  delete frame.contentDocument.documentElement.setPointerCapture;
                }""")
            if suffix == "ack":
                if ack_order in {"before-move", "before-move-drop"}:
                    release_ack()
                elif ack_order in {"held", "before-press"}:
                    page.wait_for_timeout(350)
                events = page.evaluate("window.ackDrag")
                assert any(event[0] == "pointerdown" for event in events)
                assert not any(
                    event[0] == "pointermove" and event[3] == 1 for event in events
                )
            if paused_drag:
                first_move = len(mouse_payloads)
                page.wait_for_timeout(350)
            for step in range(1, 9):
                mouse(
                    "mouseMoved",
                    x + (tx - x) * step / 8,
                    y + (ty - y) * step / 8,
                    buttons=1,
                )
        if paused_drag:
            dispatched = mouse_payloads[first_move:]
            events = page.evaluate("window.pausedDrag")
            print(f"paused drag: dispatched={dispatched!r}; events={events!r}")
            assert [
                (payload["type"], payload.get("button"), payload["buttons"])
                for payload in dispatched
            ] == [("mouseMoved", "left", 1)] * 8
            down = next(event for event in events if event[0] == "pointerdown")
            pointer = down[1]
            captured = events.index(["gotpointercapture", pointer, 1])
            moved_with_button = events.index(["pointermove", pointer, 1])
            assert events.index(down) < captured < moved_with_button
            assert not any(event[0] == "lostpointercapture" for event in events)
            assert (
                frame.evaluate("el => String(el.contentDocument.getSelection())")
                == "Move café & 🐈"
            )
        assert frame.evaluate(
            'el => !!el.contentDocument.querySelector("[data-canvas-drop]")'
        ), "The drag has no placement indicator"
        indicator = edit.locator("[data-canvas-drop]")
        if suffix == "ack":
            print(f"{ack_order}: first movement {page.evaluate('window.ackDrag')!r}")
            events = page.evaluate("window.ackDrag")
            down = next(
                i for i, event in enumerate(events) if event[0] == "pointerdown"
            )
            got = next(
                i for i, event in enumerate(events) if event[0] == "gotpointercapture"
            )
            move = next(
                i
                for i, event in enumerate(events)
                if event[0] == "pointermove" and event[3] == 1
            )
            assert down < got < move
            assert all(event[0] != "lostpointercapture" for event in events)
            if ack_order in {"before-move", "before-move-drop"}:
                assert (
                    down
                    < events.index(["ack", ack_id])
                    < events.index(["saved", ack_id])
                    < move
                )
            elif ack_order == "before-press":
                assert events.index(["saved", ack_id]) < down
            expect(indicator).to_be_visible()
            if ack_order in {"held", "during-move"}:
                release_ack()
                mouse("mouseMoved", tx + 1, ty, buttons=1)
                expect(indicator).to_be_visible()
            assert frame.evaluate(ack_selection) == "Move café & 🐈"
        expect(indicator).to_be_visible()
        capture(page, f"drag-{name}-{suffix}-destination")
        if save_order:
            if save_order == "conflict":
                request_params = json.loads(held[0][1])["params"]
                remote = host_call(
                    server,
                    "canvas.source.edit",
                    {
                        **address,
                        "base": 1,
                        "request_id": str(uuid4()),
                        "patches": [{**request_params["patches"][0], "text": "Other "}],
                    },
                )
                assert remote == {"status": "ok", "revision": 2}
                upstream, raw = held.pop()
                upstream.send(raw)
                expect(control("Compare edits")).to_be_visible()
            elif save_order not in {"before", "outside"}:
                release_save()
            visible_before_nudge = indicator.is_visible()
            event_count = page.evaluate("window.dragEvents.length")
            if mobile:
                cdp.send(
                    "Input.dispatchTouchEvent",
                    {"type": "touchMove", "touchPoints": [{"x": tx + 8, "y": ty}]},
                )
            else:
                mouse("mouseMoved", tx + 1, ty, buttons=1)
            page.wait_for_function(
                "count => window.dragEvents.length > count", arg=event_count
            )
            visible = indicator.is_visible()
            print(
                f"{name} {save_order}: indicator before nudge={visible_before_nudge}, after={visible}"
            )
            if save_order == "invalid":
                invalid = edit.locator("#invalid-drop")
                invalid.scroll_into_view_if_needed()
                box = invalid.bounding_box()
                tx = box["x"] + box["width"] / 2
                ty = box["y"] + box["height"] / 2
                assert (
                    frame.evaluate(
                        """(frame, [x, y]) => {
                      const box = frame.getBoundingClientRect();
                      return frame.contentDocument.elementFromPoint(x - box.x, y - box.y)?.id;
                    }""",
                        [tx, ty],
                    )
                    == "invalid-drop"
                )
                if mobile:
                    cdp.send(
                        "Input.dispatchTouchEvent",
                        {
                            "type": "touchMove",
                            "touchPoints": [{"x": tx, "y": ty}],
                        },
                    )
                else:
                    mouse("mouseMoved", tx, ty, buttons=1)
                expect(indicator).to_be_hidden()
        if suffix == "outside":
            box = frame.bounding_box()
            tx = box["x"] - 8
            assert frame.evaluate(
                """(frame, [x, y]) => {
                  const box = frame.getBoundingClientRect();
                  const hit = document.elementFromPoint(x, y);
                  return x > 0 && x < box.left && y >= box.top && y < box.bottom &&
                    y >= 0 && y < innerHeight && !!hit &&
                    !hit.closest("iframe, button, input, a, [contenteditable]");
                }""",
                [tx, ty],
            ), (box, tx, ty)
            pointer = page.evaluate(
                'window.dragEvents.find(event => event[0] === "pointerdown").at(-2)'
            )
            captured = [["gotpointercapture", True, pointer]]
            assert page.evaluate("window.outsideCapture") == (
                [] if outside_host else captured
            )
            assert frame.evaluate(
                "(frame, id) => frame.contentDocument.documentElement.hasPointerCapture(id)",
                pointer,
            ) is (not outside_host)
            if outside_host:
                assert page.evaluate("window.outsideCaptureRequest") == pointer
            page.evaluate("""() => {
              window.hostDropEvents = [];
              for (const type of ["pointermove", "pointerup"]) {
                document.addEventListener(type, e => {
                  window.hostDropEvents.push([type, e.isTrusted, e.pointerType,
                    e.buttons, e.clientX, e.clientY, e.pointerId]);
                }, {once: true, capture: true});
              }
            }""")
            before_exit = page.evaluate("window.dragEvents.length")
            if outside_host:
                # The legacy CDP payload routes across the iframe boundary in
                # this simulated no-capture gesture.
                cdp.send(
                    "Input.dispatchMouseEvent",
                    {"type": "mouseMoved", "x": tx, "y": ty, "buttons": 1},
                )
                assert page.evaluate("window.outsideCapture") == []
                expect(indicator).to_be_visible()
            else:
                mouse("mouseMoved", tx, ty, buttons=1)
                expect(indicator).to_be_hidden()
                assert page.evaluate("window.outsideCapture") == captured
            mouse("mouseReleased", tx, ty, button="left", clickCount=1)
            routing = page.evaluate(
                """start => ({
                  host: window.hostDropEvents,
                  editor: window.dragEvents.slice(start),
                  capture: window.outsideCapture,
                })""",
                before_exit,
            )
            print(f"outside: frame={box}, release={(tx, ty)}, routing={routing!r}")
            target, other = ("host", "editor") if outside_host else ("editor", "host")
            assert routing[other] == []
            events = routing[target]
            assert len(events) == 2
            for event, kind, buttons in zip(
                events, ("pointermove", "pointerup"), (1, 0), strict=True
            ):
                assert event[:4] == [kind, True, "mouse", buttons]
                assert event[6] == pointer
                x, y = (tx, ty) if outside_host else (tx - box["x"], ty - box["y"])
                assert abs(event[4] - x) <= 1 and abs(event[5] - y) <= 1
            if outside_host:
                assert routing["capture"] == []
            page.wait_for_timeout(1200)
            selection = "el => String(el.contentDocument.getSelection())"
            published = snapshot()
            residual = indicator.is_visible()
            print(
                f"outside stabilized: indicator={residual}; selection={frame.evaluate(selection)!r}; snapshot={published!r}; writes={writes!r}; replies={replies!r}"
            )
            assert frame.evaluate(selection) == "Move café & 🐈"
            assert (
                published["revision"],
                published["published_revision"],
                published["files"],
            ) == (2, 2, edited_once)
            assert len(writes) == len(replies) == 1
            assert not residual, "The placement indicator survived the outside release"
            mouse("mouseMoved", box["x"] + 12, ty, buttons=0)
            returned = page.evaluate("window.dragEvents.at(-1)")
            assert returned[:4] == ["pointermove", True, "mouse", 0]
            assert abs(returned[4] - 12) <= 1
            assert abs(returned[5] - (ty - box["y"])) <= 1
            assert returned[6] == pointer
            page.wait_for_timeout(1200)
            expect(indicator).to_be_hidden()
            assert frame.evaluate(selection) == "Move café & 🐈"
            assert len(writes) == len(replies) == 1
            assert snapshot() == published
            return visible
        if suffix == "lost-capture":
            frame.evaluate("""frame => {
              const pointer = window.ackDrag.findLast(event => event[0] === "pointerdown")[2];
              frame.contentDocument.documentElement.releasePointerCapture(pointer);
            }""")
            mouse("mouseMoved", tx + 1, ty, buttons=1)
            expect(indicator).to_be_hidden()
            assert any(
                event[0] == "lostpointercapture"
                for event in page.evaluate("window.ackDrag")
            )
        if stale:
            frame.evaluate("el => el.contentDocument.getSelection().collapseToStart()")
        if mobile:
            cdp.send(
                "Input.dispatchTouchEvent",
                {
                    "type": "touchCancel" if cancel else "touchEnd",
                    "touchPoints": [],
                },
            )
        else:
            if cancel:
                page.keyboard.press("Escape")
                if ack_order or paused_drag:
                    expect(indicator).to_be_hidden()
            mouse("mouseReleased", tx, ty, button="left", clickCount=1)
            if paused_drag:
                events = page.evaluate("window.pausedDrag")
                print(f"paused drag: completed events={events!r}")
                assert ["pointerup", pointer, 0] in events
                expect(indicator).to_be_hidden()
                assert (
                    frame.evaluate("el => String(el.contentDocument.getSelection())")
                    == "Move café & 🐈"
                )

        if save_order:
            expect(indicator).to_be_hidden()
            return visible

    if ack_order:
        ack_selection = "frame => String(frame.contentDocument.getSelection())"
        frame.evaluate("""frame => {
          const doc = frame.contentDocument;
          window.ackDrag = [];
          for (const type of ["pointerdown", "gotpointercapture", "pointermove",
                              "lostpointercapture", "pointerup", "pointercancel"]) {
            doc.addEventListener(type, event => {
              window.ackDrag.push([type, event.isTrusted, event.pointerId, event.buttons,
                event.clientX, event.clientY, String(doc.getSelection())]);
            }, true);
          }
        }""")
        try:
            page.evaluate("""async () => {
              const until = performance.now() + 5000;
              while (!(await window.hasHeldAck())) {
                if (performance.now() > until) throw Error("No held save acknowledgement");
                await new Promise(requestAnimationFrame);
              }
            }""")
        finally:
            print(
                f"{ack_order}: held={len(held_ack)}; requests={writes!r}; replies={replies!r}"
            )
        assert len(held_ack) == 1
        _, raw = held_ack[0]
        reply = json.loads(raw)
        ack_id, revision = reply["id"], reply["result"]["revision"]
        edited = {
            **initial,
            "artifact.md": initial["artifact.md"]
            .replace("Title here", "New Title here")
            .replace("Before.", "New Before.")
            .replace("After.", "After new."),
        }
        published = snapshot()
        assert (published["revision"], published["files"]) == (revision, edited)
        expect(status).to_contain_text("Pending")
        local_writes = len(writes)

        def release_ack():
            socket, message = held_ack.pop()
            page.evaluate("id => window.ackDrag.push(['ack', id])", ack_id)
            socket.send(message)
            expect(status).to_have_text(f"Base revision {revision} · Saved")
            page.evaluate("id => window.ackDrag.push(['saved', id])", ack_id)

        if ack_order == "before-press":
            release_ack()
        cancel = ack_order != "before-move-drop"
        select(moved, moved)
        gesture(after, "ack", cancel=cancel)
        if cancel:
            assert frame.evaluate(ack_selection) == "Move café & 🐈"
            print(f"{ack_order}: cancelled {page.evaluate('window.ackDrag')!r}")
            if ack_order == "before-move":
                page.evaluate("window.ackDrag.length = 0")
                gesture(after, "lost-capture")
                assert frame.evaluate(ack_selection) == "Move café & 🐈"
                print(f"{ack_order}: lost capture {page.evaluate('window.ackDrag')!r}")
            page.wait_for_timeout(1200)
            assert snapshot() == published
            assert len(writes) == local_writes
            select(moved, moved)
            gesture(after, "move")
        expect(status).to_have_text(f"Base revision {revision + 1} · Saved")
        expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
            "Move café & 🐈"
        )
        assert frame.evaluate(ack_selection) == "Move café & 🐈"
        page.wait_for_timeout(1200)
        assert len(writes) == local_writes + 1
        final = snapshot()
        assert (final["revision"], final["published_revision"], final["files"]) == (
            revision + 1,
            revision + 1,
            wanted,
        )
        print(
            f"{ack_order}: acknowledgement={reply!r}; requests={writes!r}; final={final!r}"
        )
        page.reload()
        activate(control("Edit"))
        expect(caption).to_have_text("New Title here")
        expect(before).to_have_text("New Before.")
        expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
            "Move café & 🐈"
        )
        assert snapshot() == final
        page.close()
        return

    if save_order:
        frame.evaluate("""frame => {
          const doc = frame.contentDocument;
          window.dragEvents = [];
          for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) {
            doc.addEventListener(type, event => {
              window.dragEvents.push([type, event.isTrusted, event.pointerType, event.buttons,
                event.clientX, event.clientY, event.pointerId, String(doc.getSelection())]);
            }, true);
          }
        }""")
        select(moved, moved)
        visible = gesture(
            after,
            save_order,
            cancel=save_order == "cancel",
            stale=save_order == "stale",
        )
        if save_order == "outside":
            page.evaluate("window.dragEvents.length = 0")
            visible = gesture(after, "retry")
        events = page.evaluate("window.dragEvents")
        down = next(event for event in events if event[0] == "pointerdown")
        assert down[:4] == ["pointerdown", True, "touch" if mobile else "mouse", 1]
        assert down[-1] == "Move café & 🐈"
        assert all(event[1] for event in events)
        assert events[-1][0] == (
            "pointercancel" if mobile and save_order == "cancel" else "pointerup"
        )
        moved_once = save_order in {"before", "during", "outside"}
        # Give a mistaken or duplicate drop time to reach the debounced writer.
        page.wait_for_timeout(1200)
        published = snapshot()
        print(f"{name} {save_order}: indicator={visible}, events={events!r}")
        print(f"requests={writes!r}; replies={replies!r}")
        print(f"revision={published['revision']}; files={published['files']!r}")
        if save_order == "conflict":
            assert not visible
            assert len(writes) == 1
            assert (published["revision"], published["files"]) == (
                2,
                {
                    **initial,
                    "artifact.md": initial["artifact.md"].replace(
                        "Before.", "Other Before."
                    ),
                },
            )
            page.close()
            return
        expected = edited_once
        if moved_once:
            expected = {
                **expected,
                "artifact.md": expected["artifact.md"]
                .removeprefix("Move **café** &amp; 🐈\r\n\r\n")
                .replace("After.", "After.\r\n\r\nMove **café** &amp; 🐈"),
            }
        revision = 3 if moved_once else 2
        assert (published["revision"], published["files"]) == (revision, expected)
        assert published["published_revision"] == revision
        assert visible
        expect(status).to_have_text(f"Base revision {revision} · Saved")
        assert [(write["base"], len(write["patches"])) for write in writes] == (
            [(1, 1), (2, 2)] if moved_once else [(1, 1)]
        )
        assert writes[0]["patches"] == [
            {"file": "artifact.md", "start_byte": 52, "end_byte": 52, "text": "New "}
        ]
        assert [reply["result"] for reply in replies] == [
            {"status": "ok", "revision": number} for number in range(2, revision + 1)
        ]
        if moved_once:
            assert writes[1]["patches"] == [
                {"file": "artifact.md", "start_byte": 0, "end_byte": 29, "text": ""},
                {
                    "file": "artifact.md",
                    "start_byte": 147,
                    "end_byte": 147,
                    "text": "\r\n\r\nMove **café** &amp; 🐈",
                },
            ]
            expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
                "Move café & 🐈"
            )
        page.reload()
        activate(control("Edit"))
        expect(before).to_have_text("New Before.")
        if moved_once:
            expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
                "Move café & 🐈"
            )
        reopened = snapshot()
        assert (reopened["revision"], reopened["files"]) == (revision, expected)
        print(f"reopened revision={reopened['revision']}; files={reopened['files']!r}")
        page.close()
        return

    select(moved, moved)
    gesture(after, "cancel", cancel=True)
    expect(moved).to_have_text("Move café & 🐈")
    gesture(moved, "inside-selection")
    expect(moved).to_have_text("Move café & 🐈")
    gesture(after, "stale", stale=True)
    expect(after.locator("xpath=preceding-sibling::figure[1]")).to_have_count(1)
    expect(moved.locator("xpath=following-sibling::p[1]")).to_have_text("New Before.")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    edited = {
        **initial,
        "artifact.md": initial["artifact.md"]
        .replace("Before.", "New Before.")
        .replace("Title here", "New Title here")
        .replace("After.", "After new."),
    }
    assert read() == edited
    sent.clear()
    select(moved, moved)
    gesture(after, "move")
    expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
        "Move café & 🐈"
    )
    capture(page, f"drag-{name}-after")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    assert read() == wanted
    requests = [
        json.loads(data)
        for data in sent
        if isinstance(data, str) and "canvas.source.edit" in data
    ]
    assert len(requests) == 1
    print("Outgoing owner operation:", requests[0])
    payload = requests[0]["params"]
    patches = payload["patches"]
    assert [
        (p["file"], p["start_byte"], p["end_byte"], p["text"]) for p in patches
    ] == [
        ("artifact.md", 0, 29, ""),
        ("artifact.md", 155, 155, "\r\n\r\nMove **café** &amp; 🐈"),
    ]

    select(before, caption)
    selected = frame.evaluate("el => el.contentDocument.getSelection().toString()")
    gesture(after, "refusal")
    expect(control("Open Source")).to_be_visible()
    expect(control("Edit")).to_have_attribute("aria-pressed", "true")
    assert (
        frame.evaluate("el => el.contentDocument.getSelection().toString()") == selected
    )
    expect(stage.locator(".canvas-v5-editor [aria-live]")).not_to_contain_text(
        "Pending"
    )
    assert read() == wanted
    capture(page, f"drag-{name}-refusal")

    page.reload()
    activate(control("Edit"))
    expect(caption).to_have_text("New Title here")
    expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
        "Move café & 🐈"
    )
    assert read() == wanted
    print(f"Unsafe move retained selection {selected!r}; owner reopened {wanted!r}")

    # The same Markdown-to-HTML selection can travel when it encloses the
    # whole figure and the two boundary paragraphs.
    tail = edit.locator("p").filter(has_text="Tail café.")
    select(before, after)
    gesture(tail, "mixed-down")
    expect(tail.locator("xpath=following-sibling::p[1]")).to_have_text("New Before.")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    assert read() == {
        **initial,
        "artifact.md": (
            "<!-- keep  &amp; -->\r\n\n"
            "Move **café** &amp; 🐈\n\nTail café.\r\n\r\n"
            "New Before.\n\n"
            "<figure data-note=' x > y '><figcaption>New Title here</figcaption></figure>\r\n\r\n"
            "After new.\r\n"
        ),
    }
    select(before, after)
    gesture(moved, "mixed-up", lower=False)
    expect(after.locator("xpath=following-sibling::p[1]")).to_have_text(
        "Move café & 🐈"
    )
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    assert read() == wanted

    tail.evaluate(
        """el => el.ownerDocument.getSelection().setBaseAndExtent(
          el.firstChild, 4, el.firstChild, 9)"""
    )
    gesture(tail, "inline", offset=10)
    expect(edit.get_by_text("Tail. café", exact=True)).to_be_visible()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")
    assert read() == {
        **wanted,
        "artifact.md": wanted["artifact.md"].removesuffix("Tail café.\r\n")
        + "Tail. café\r\n",
    }


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize(
    "save_order", ["before", "during", "cancel", "stale", "invalid", "conflict"]
)
def test_drag_across_autosave(server, browser, mobile, request, save_order):  # noqa: F811
    exercise_drag_authored_selection(
        server, browser, mobile, request, save_order=save_order
    )


@pytest.mark.parametrize(
    "ack_order",
    ["before-move", "before-move-drop", "held", "before-press", "during-move"],
)
def test_drag_waiting_for_own_acknowledgement(server, browser, request, ack_order):  # noqa: F811
    exercise_drag_authored_selection(
        server, browser, False, request, ack_order=ack_order
    )


@pytest.mark.parametrize("outside_host", [False, True], ids=["captured", "host"])
def test_drag_released_outside_editor(server, browser, request, outside_host):  # noqa: F811
    exercise_drag_authored_selection(
        server, browser, False, request, save_order="outside", outside_host=outside_host
    )


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
def test_autosave_acknowledges_frozen_changes(server, browser, mobile):  # noqa: F811
    name = "phone" if mobile else "desktop"
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.route(
        "http**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
            else route.abort()
        ),
    )
    requests = []
    held = []

    def proxy(ws):
        upstream = ws.connect_to_server()
        writes = set()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.add(message["id"])
                requests.append(message["params"])
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if (
                message.get("t") == "reply"
                and message["id"] in writes
                and len(requests) <= 3
            ):
                held.append((ws, raw))
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, operation, args):
        page.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Acknowledged writing"}).removeprefix(
            "mcp ok: "
        )
    )
    initial = {
        "artifact.md": "Start\r\n",
        "artifact.css": "/* a */\r\n",
        "artifact.js": "",
    }
    for file, value in initial.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    aid = draft["id"]
    mcp(2, "artifact_send", {"id": aid})
    reply_count = page.locator(".row.prose .md").count()
    owner = {"log_id": lid, "artifact_id": aid}
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    status = stage.locator(".canvas-v5-editor [aria-live]")

    def read():
        return host_call(server, "canvas.source.read", owner)

    def mode(label):
        control = stage.get_by_role("button", name=label, exact=True)
        control.evaluate("element => element.scrollIntoView({block: 'center'})")
        control.tap() if mobile else control.click()

    def release():
        ws, raw = held.pop(0)
        ws.send(raw)

    mode("Edit")
    rich = stage.frame_locator("[data-canvas-editor]").locator("p")
    rich.evaluate("""el => {
        el.ownerDocument.body.focus();
        el.ownerDocument.getSelection().collapse(el.firstChild, el.firstChild.length);
    }""")
    page.keyboard.type(" **one**")
    expect(status).to_contain_text("Pending")
    expect(status).to_contain_text("New revision available")
    assert read()["files"] == {**initial, "artifact.md": "Start **one**\r\n"}
    capture(page, f"autosave-{name}-rich-pending")
    page.keyboard.type(" two")
    expect(rich).to_have_text("Start one two")
    expect(status).not_to_contain_text("Saved")

    mode("Source")
    select = stage.get_by_role("combobox", name="Source file")
    pick(select, "artifact.css")
    css = stage.get_by_role("textbox", name="artifact.css")
    css.press("Control+Home")
    page.keyboard.insert_text("/* first */ ")
    release()
    expect(status).to_contain_text("revision 2")
    expect(status).to_contain_text("New revision available")
    assert read()["files"] == {
        **initial,
        "artifact.md": "Start **one**&#32;two\r\n",
        "artifact.css": "/* first */ /* a */\r\n",
    }
    css.press("Control+Home")
    page.keyboard.insert_text("/* second */ ")
    expect(css).to_be_focused()
    expect(status).not_to_contain_text("Saved")
    pick(select, "artifact.js")
    stage.get_by_role("textbox", name="artifact.js").fill("// still typing")
    capture(page, f"autosave-{name}-source-pending")
    release()
    expect(status).to_contain_text("revision 3")
    expect(status).to_contain_text("New revision available")
    published = read()
    assert published["files"] == {
        "artifact.md": "Start **one**&#32;two\r\n",
        "artifact.css": "/* second */ /* first */ /* a */\r\n",
        "artifact.js": "// still typing",
    }
    assert len(requests) == 3
    socket, _ = held.pop(0)
    socket.close()
    expect(status).to_contain_text("Save unconfirmed")
    expect(status).to_contain_text("Saved")
    assert len(requests) == 4
    assert requests[3] == requests[2]
    assert read()["revision"] == published["revision"]
    assert page.locator(".row.prose .md").count() == reply_count
    capture(page, f"autosave-{name}-saved")

    # Chromium sends real composition events. Holding the intermediate text
    # beyond the coalescing interval must leave the published revision alone.
    script = stage.get_by_role("textbox", name="artifact.js")
    script.press("End")
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.imeSetComposition",
        {
            "text": "中",
            "selectionStart": 1,
            "selectionEnd": 1,
        },
    )
    expect(script).to_have_value("// still typing中")
    expect(status).to_contain_text("Pending")
    page.wait_for_timeout(500)
    assert len(requests) == 4
    assert read()["revision"] == published["revision"]
    cdp.send("Input.insertText", {"text": "中文"})
    expect(script).to_have_value("// still typing中文")
    expect(status).to_contain_text("Saved")
    assert read()["files"] == {
        **published["files"],
        "artifact.js": "// still typing中文",
    }
    assert page.locator(".row.prose .md").count() == reply_count

    page.reload()
    mode("Source")
    expect(stage.get_by_role("textbox", name="artifact.md")).to_have_value(
        "Start **one**&#32;two\n"
    )
    assert read()["files"] == {
        **published["files"],
        "artifact.js": "// still typing中文",
    }


def exercise_canvas_draft_recovers_after_offline_reload(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    header=None,
):
    name = "phone" if mobile else "desktop"
    context = browser.new_context(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
        color_scheme="dark",
        permissions=["clipboard-read", "clipboard-write"],
    )
    context.add_init_script("""(() => {
      const Native = WebSocket;
      window.WebSocket = class extends Native {
        constructor(url, ...args) {
          const address = new URL(url, location.href);
          // Keep the offline handshake out of Playwright's acknowledgement proxy.
          // Chromium attempts the real loopback socket with its network disabled.
          if (!navigator.onLine) address.searchParams.set("offline-test", "1");
          super(address.href, ...args);
        }
      };
    })()""")
    context.add_init_script("localStorage.setItem('aegis.theme', 'ink')")
    page = context.new_page()
    page.set_default_timeout(12000)
    origin = f"http://127.0.0.1:{server.port}/"
    requests = []
    dropped = []
    routed = []

    def proxy(ws):
        routed.append(ws)
        upstream = ws.connect_to_server()
        writes = set()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                requests.append(message["params"])
                if len(requests) == 2:
                    writes.add(message["id"])
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in writes:
                dropped.append(message)
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    context.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    expect(page.locator("html")).to_have_attribute("data-theme", "ink")
    page.wait_for_selector("#a2[data-view=fleet]")
    try:
        wait_for_device_copy(page)
    except AssertionError:
        print(
            page.evaluate("""async () => ({
          secure: isSecureContext,
          registrations: (await navigator.serviceWorker.getRegistrations()).map(r =>
            [r.installing?.state, r.waiting?.state, r.active?.state]),
          caches: await caches.keys(),
          control: !!navigator.serviceWorker.controller,
        })"""),
            flush=True,
        )
        raise
    context.route(
        "http**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin) else route.abort()
        ),
    )
    print("Offline cache complete", flush=True)
    lid = spawn(page)

    def mcp(turn, operation, args):
        page.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Offline writing"}).removeprefix("mcp ok: ")
    )
    initial = {
        "artifact.md": "Start 🐈\r\n"
        if header is None
        else header + "# Solar\r\n\r\nFrase original 🐈",
        "artifact.css": "/* a */\r\n",
        "artifact.js": "",
    }
    for file, value in initial.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    aid = draft["id"]
    mcp(2, "artifact_send", {"id": aid})
    unrelated = json.loads(
        mcp(3, "artifact_create", {"title": "Separate Canvas"}).removeprefix("mcp ok: ")
    )
    Path(unrelated["paths"]["artifact.md"]).write_text(
        "Separate document", encoding="utf-8"
    )
    mcp(4, "artifact_send", {"id": unrelated["id"]})
    unrelated_stage = page.locator(f'.row[data-id="{unrelated["id"]}"] .canvas-v5')
    reply_count = page.locator(".row.prose .md").count()
    owner = {"log_id": lid, "artifact_id": aid}
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    status = stage.locator(".canvas-v5-editor [aria-live]")
    badge = stage.locator(".canvas-v5-toolbar > [role=status]")
    rich = stage.frame_locator("[data-canvas-editor]").locator("p")
    select = stage.get_by_role("combobox", name="Source file")

    def read():
        return host_call(server, "canvas.source.read", owner)

    def click(label):
        control = stage.get_by_role("button", name=label, exact=True)
        control.evaluate("element => element.scrollIntoView({block: 'center'})")
        control.tap() if mobile else control.click()

    def offline():
        print("Disconnect browser", flush=True)
        context.set_offline(True)
        page.wait_for_function("!navigator.onLine")
        routed[-1].close()
        expect(page.locator("#a2")).to_have_attribute("data-offline", "", timeout=12000)

    def reconnect():
        context.set_offline(False)

    def reopen_offline():
        print("Reload cached app", flush=True)
        page.reload(wait_until="domcontentloaded")
        expect(stage).to_have_attribute("data-mode", "interact")
        expect(badge).to_have_text("Pending")
        expect(page.locator("#a2")).to_have_attribute("data-offline", "")
        assert page.evaluate(
            "!navigator.onLine && !!navigator.serviceWorker.controller"
        )

    page.wait_for_function(
        """id => new Promise(resolve => {
          const open = indexedDB.open('aegis');
          open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction('transcripts');
            const req = tx.objectStore('transcripts').getAll();
            req.onsuccess = () => resolve(req.result.some(row =>
              id.every(key => JSON.stringify(row.entries).includes(key))));
            tx.oncomplete = () => db.close();
          };
        })""",
        arg=[aid, unrelated["id"]],
    )
    print("Artifact cached", flush=True)
    if header is not None:
        click("Source")
        source = stage.get_by_role("textbox", name="artifact.md")
        expect(source).to_have_value(initial["artifact.md"].replace("\r\n", "\n"))
        offline()
        ambiguous = "# ambiguous" in header
        changed = initial["artifact.md"].replace(
            "extend", "[" if ambiguous else "replace", 1
        )
        display = changed.replace("\r\n", "\n")
        source.fill(display)
        expect(status).to_have_attribute("data-save-state", "pending")
        source.evaluate("""el => {
            const start = el.value.indexOf('original');
            el.setSelectionRange(start, start + 'original'.length);
        }""")
        click("Edit")
        if ambiguous:
            expect(stage.get_by_role("button", name="Open Source")).to_be_visible()
            assert (
                not stage.frame_locator("[data-canvas-editor]")
                .locator('[contenteditable="true"]')
                .count()
            )
            page.keyboard.insert_text("BLIND")
            click("Open Source")
            expect(source).to_have_value(display)
            assert (
                source.evaluate(
                    "el => el.value.slice(el.selectionStart, el.selectionEnd)"
                )
                == "original"
            )
        else:
            expect(rich).to_have_text("Frase original 🐈")
            expect(stage.locator("[data-canvas-editor]")).to_have_attribute(
                "data-canvas-editor", "replace"
            )
            assert (
                rich.evaluate("el => el.ownerDocument.getSelection().toString()")
                == "original"
            )
        reopen_offline()
        click("Edit")
        expect(status).to_have_attribute("data-save-state", "pending")
        if ambiguous:
            expect(stage.get_by_role("button", name="Open Source")).to_be_visible()
        else:
            expect(rich).to_have_text("Frase original 🐈")
            rich.evaluate("""el => {
                el.ownerDocument.body.focus();
                el.ownerDocument.getSelection().collapse(el.firstChild, 'Frase '.length);
            }""")
            page.keyboard.insert_text("NUEVO ")
            expect(rich).to_have_text("Frase NUEVO original 🐈")
            changed = changed.replace("Frase original", "Frase NUEVO original")
        shot_name = f"offline-yaml-{name}-{len(header)}"
        capture(page, shot_name)
        if not ambiguous:
            frame = stage.frame_locator("[data-canvas-editor]")
            heading = frame.get_by_role("heading", name="Solar", exact=True)
            print(
                frame.owner.evaluate("""el => {
                const doc = el.contentDocument;
                return {
                    backdrop: getComputedStyle(el).backgroundColor,
                    root: doc.defaultView.getComputedStyle(doc.documentElement).backgroundColor,
                    body: doc.defaultView.getComputedStyle(doc.body).backgroundColor,
                    rules: [...document.styleSheets].flatMap(sheet => [...sheet.cssRules])
                        .filter(rule => rule.selectorText && el.matches(rule.selectorText)
                            && (rule.style.background || rule.style.backgroundColor))
                        .map(rule => [rule.selectorText, rule.style.background])
                };
            }""")
            )
            ratios = {
                "heading": painted_text_contrast(page, heading, f"{shot_name}-heading"),
                "prose": painted_text_contrast(page, rich, f"{shot_name}-prose"),
            }
        assert read()["files"] == initial
        reconnect()
        expect(status).to_have_attribute("data-save-state", "saved", timeout=20000)
        assert read()["files"] == {**initial, "artifact.md": changed}
        assert read()["revision"] == 2
        expect(page.locator(".row.prose .md")).to_have_count(reply_count)
        expect(unrelated_stage).to_have_attribute("data-mode", "interact")
        context.close()
        if not ambiguous:
            assert min(ratios.values()) >= 4.5, ratios
        return

    click("Edit")
    expect(rich).to_have_text("Start 🐈")
    offline()
    rich.evaluate("""el => {
        el.ownerDocument.body.focus();
        el.ownerDocument.getSelection().collapse(el.firstChild, el.firstChild.length);
    }""")
    page.keyboard.insert_text(" recovered")
    expect(status).to_contain_text("Pending")
    assert read()["revision"] == 1
    reopen_offline()
    badge.evaluate("el => el.scrollIntoView({block: 'center'})")
    expect(badge).to_be_in_viewport()
    capture(page, f"recovery-{name}-interact-pending")
    expect(unrelated_stage).to_have_attribute("data-mode", "interact")
    expect(unrelated_stage.locator(".canvas-v5-toolbar > [role=status]")).to_be_hidden()
    click("Edit")
    expect(rich).to_have_text("Start 🐈 recovered")
    capture(page, f"recovery-{name}-edit-offline")
    print("Recovered Edit offline", flush=True)
    other = browser.new_page()
    other.route(
        "http**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin) else route.abort()
        ),
    )
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    other.evaluate("id => { location.hash = '#s=' + id; }", lid)
    other_stage = other.locator(f'.row[data-id="{aid}"] .canvas-v5')
    expect(other_stage).to_have_attribute("data-mode", "interact")
    # The slot starts in Interact before its document mounts. Verify isolation
    # in the rendered document as well as in Source.
    other_frame = other_stage.frame_locator("[data-canvas-frame]")
    expect(other_frame.locator("p")).to_have_text("Start 🐈")
    source_button = other_stage.get_by_role("button", name="Source", exact=True)
    source_button.evaluate("el => el.scrollIntoView({block: 'center'})")
    source_button.click()
    expect(other_stage.get_by_role("textbox", name="artifact.md")).to_have_value(
        "Start 🐈\n"
    )
    other.close()
    reconnect()
    expect(status).to_contain_text("Saved", timeout=20000)
    expected = {**initial, "artifact.md": "Start 🐈 recovered\r\n"}
    assert read()["files"] == expected
    assert read()["revision"] == 2
    status.evaluate("el => el.scrollIntoView({block: 'center'})")
    capture(page, f"recovery-{name}-saved")
    print(f"Owner acknowledged revision 2: {expected!r}")

    click("Source")
    pick(select, "artifact.css")
    css = stage.get_by_role("textbox", name="artifact.css")
    css.press("Control+Home")
    page.keyboard.insert_text("/* offline proof */ ")
    expect(status).to_contain_text("New revision available")
    assert len(dropped) == 1
    assert read()["revision"] == 3
    offline()
    pick(select, "artifact.js")
    stage.get_by_role("textbox", name="artifact.js").fill("// later 🐈")
    expect(status).to_contain_text("Pending")
    reopen_offline()
    click("Source")
    pick(select, "artifact.js")
    expect(stage.get_by_role("textbox", name="artifact.js")).to_have_value(
        "// later 🐈"
    )
    reconnect()
    expect(status).to_contain_text("Saved", timeout=20000)
    assert len(requests) == 4 and requests[1] == requests[2]
    expected.update(
        {
            "artifact.css": "/* offline proof */ /* a */\r\n",
            "artifact.js": "// later 🐈",
        }
    )
    assert read()["files"] == expected
    assert read()["revision"] == 4
    print(f"Lost acknowledgement replayed an identical payload; owner r4: {expected!r}")

    offline()
    page.evaluate("""() => {
      const set = Storage.prototype.setItem;
      window.restoreCanvasTestStorage = () => { Storage.prototype.setItem = set; };
      Storage.prototype.setItem = function(key, value) {
        if (key.startsWith('aegis.canvas-draft.v1:')) throw new DOMException('Full', 'QuotaExceededError');
        return set.call(this, key, value);
      };
    }""")
    stage.get_by_role("textbox", name="artifact.js").fill("// only in memory")
    expect(status).to_contain_text("Unsaved")
    click("Copy draft")
    expected["artifact.js"] = "// only in memory"
    assert json.loads(page.evaluate("navigator.clipboard.readText()")) == expected
    capture(page, f"recovery-{name}-unsaved")
    print("Clipboard copy verified", flush=True)
    with page.expect_event("dialog") as prompted:
        page.evaluate("setTimeout(() => location.reload(), 0)")
    dialog = prompted.value
    assert dialog.type == "beforeunload"
    dialog.dismiss()
    reconnect()
    expect(status).to_contain_text("Saved", timeout=20000)
    assert read()["revision"] == 5
    assert read()["files"] == expected
    assert page.locator(".row.prose .md").count() == reply_count
    page.evaluate("window.restoreCanvasTestStorage()")
    # A recovered stale draft keeps its visible base on a conflict.
    offline()
    stage.get_by_role("textbox", name="artifact.js").fill("// stale local 🐈")
    expect(status).to_contain_text("Pending")
    external = host_call(
        server,
        "canvas.source.edit",
        {
            **owner,
            "base": 5,
            "request_id": str(uuid4()),
            "patches": [
                {
                    "file": "artifact.js",
                    "start_byte": 0,
                    "end_byte": len(expected["artifact.js"].encode()),
                    "text": "// newer owner",
                }
            ],
        },
    )
    assert external["status"] == "ok" and external["revision"] == 6
    reopen_offline()
    click("Source")
    pick(select, "artifact.js")
    script = stage.get_by_role("textbox", name="artifact.js")
    expect(script).to_have_value("// stale local 🐈")
    reconnect()
    expect(status).to_contain_text("New revision available", timeout=20000)
    expect(status).to_contain_text("Base revision 5")
    expect(status).to_contain_text("Pending")
    assert read()["revision"] == 6
    assert read()["files"] == {**expected, "artifact.js": "// newer owner"}
    assert page.locator(".row.prose .md").count() == reply_count
    capture(page, f"recovery-{name}-stale")
    context.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
def test_mode_switch_keeps_authored_position(server, browser, mobile, request):  # noqa: F811
    name = "phone" if mobile else "desktop"
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        request.addfinalizer(
            lambda: (Path(folder) / "serve.log").write_text("".join(server.lines))
        )
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    page.route(
        "http**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
            else route.abort()
        ),
    )
    held = []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            if json.loads(raw).get("op") == "canvas.source.edit":
                held.append(raw)
            else:
                upstream.send(raw)

        ws.on_message(send)
        upstream.on_message(ws.send)

    page.route_web_socket("**/ws", proxy)
    theme = "logbook" if mobile else "ink"
    page.add_init_script(f"localStorage.setItem('aegis.theme', {json.dumps(theme)})")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return json.loads(
            page.locator(".row.prose .md")
            .last.text_content()
            .strip()
            .removeprefix("mcp ok: ")
        )

    draft = mcp(1, "artifact_create", {"title": "Reading position"})
    aid = draft["id"]
    marker = "Repeated café 🐈"
    line = marker + "\r\n\r\n"
    markup = (
        "---\r\nstyles: " + ("replace" if mobile else "extend") + "\r\n---\r\n"
        "<div><button id='guest'>Add</button> <output id='result'></output></div>\n\n"
        + (line + marker + "\n\n") * 33
        + "Checkpoint 68 · "
        + line
        + marker
        + "\r\r"
        + (line + marker + "\n\n") * 21
    )
    Path(draft["paths"]["artifact.md"]).write_bytes(markup.encode())
    Path(draft["paths"]["artifact.css"]).write_text("p { margin-block: 34px; }")
    Path(draft["paths"]["artifact.js"]).write_text("""
        let value, version;
        const output = document.querySelector('#result');
        aegis.ready((data, theme, base) => {
          version = base;
          value = data || 0;
          output.textContent = String(value);
        });
        document.querySelector('#guest').onclick = async () => {
          const result = await aegis.state(value + 1, {base: version});
          if (result.status === 'ok') {
            version = result.version;
            output.textContent = String(++value);
          }
        };
    """)
    published = mcp(2, "artifact_send", {"id": aid})
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    interact = stage.frame_locator("[data-canvas-frame]")
    edit = stage.frame_locator("[data-canvas-editor]")

    def click(locator):
        locator.evaluate("el => el.scrollIntoView({block: 'center'})")
        locator.tap() if mobile else locator.click()

    def mode(label):
        control = stage.get_by_role("button", name=label, exact=True)
        click(control)
        expect(control).to_have_attribute("aria-pressed", "true")

    expect(stage).to_have_attribute("data-mode", "interact")
    expect(interact.locator("#result")).to_have_text("0")
    expect(stage).to_have_attribute("data-revision", "1")
    stage.locator("[data-canvas-frame]").evaluate(
        "el => el.scrollIntoView({block: 'center'})"
    )
    guest = interact.locator("#guest")
    expect(guest).to_be_in_viewport()
    hit = guest.evaluate("""el => {
        const rect = el.getBoundingClientRect();
        const frame = el.ownerDocument.defaultView.frameElement;
        const outer = frame.getBoundingClientRect();
        const hit = frame.ownerDocument.elementFromPoint(
            outer.left + rect.left + rect.width / 2, outer.top + rect.top + rect.height / 2
        );
        return {outerHit: hit?.tagName, classes: hit?.className, top: outer.top, width: outer.width};
    }""")
    print(f"{name} first-gesture hit: {hit}", flush=True)
    assert hit["outerHit"] == "IFRAME"
    owner = {"log_id": lid, "artifact_id": aid}
    assert host_call(server, "canvas.runtime.messages", owner)["permission"] == "manual"
    assert host_call(server, "canvas.runtime.grants", owner)["origins"] == []
    click(guest)
    expect(interact.locator("#result")).to_have_text("1")
    anchor = 67
    paragraph = interact.locator("p").nth(anchor)
    paragraph.evaluate("""el => {
        el.scrollIntoView({block: 'center'});
        el.ownerDocument.getSelection().setBaseAndExtent(el.firstChild, 0, el.firstChild, 8);
    }""")

    def measure(locator, *, selected=True):
        expect(locator).to_be_visible()
        result = locator.evaluate("""el => {
            const doc = el.ownerDocument;
            const win = doc.defaultView;
            const rect = el.getBoundingClientRect();
            const selection = doc.getSelection();
            return {
                top: rect.top, bottom: rect.bottom, height: win.innerHeight, scroll: win.scrollY,
                anchored: el.contains(selection.anchorNode), text: selection.toString()
            };
        }""")
        print(f"{name} paragraph {anchor}: {result}", flush=True)
        assert result["scroll"] > 500 and 0 <= result["top"] < result["height"], result
        if selected:
            assert result["anchored"] and result["text"] == "Repeated", result
        return result["top"] / result["height"]

    initial_fraction = measure(paragraph)
    mode("Edit")
    rich = edit.locator("p").filter(has_text=marker).nth(anchor)
    assert abs(measure(rich) - initial_fraction) < 0.1
    stage.locator("[data-canvas-editor]").evaluate(
        "el => el.scrollIntoView({block: 'center'})"
    )
    capture(page, f"position-{name}-edit")
    mode("Source")
    source = stage.get_by_role("textbox", name="artifact.md")
    normalized = re.sub(r"\r\n?", "\n", markup)
    start = [match.start() for match in re.finditer(marker, normalized)][anchor]
    start = len(normalized[:start].encode("utf-16-le")) // 2
    expect(source).to_have_value(normalized)
    assert contrast(source) >= 4.5
    position = source.evaluate(
        "el => [el.selectionStart, el.selectionEnd, el.scrollTop, el.clientHeight]"
    )
    print(f"{name} source: {position}", flush=True)
    assert position[:2] == [start, start + 8]
    selection_top = source.evaluate(
        r"""el => el.value.slice(0, el.selectionStart).split('\n').length *
            parseFloat(getComputedStyle(el).lineHeight) - el.scrollTop"""
    )
    print(f"{name} source selected line bottom relative to scrollport: {selection_top}")
    assert position[2] > 500 and 0 < selection_top < position[3]
    source.evaluate("el => el.scrollIntoView({block: 'center'})")
    capture(page, f"position-{name}-source")
    file = stage.get_by_role("combobox", name="Source file")
    pick(file, "artifact.css")
    css = stage.get_by_role("textbox", name="artifact.css")
    css.evaluate("el => el.setSelectionRange(4, 10, 'backward')")
    mode("Interact")
    expect(interact.locator("#result")).to_have_text("1")
    assert abs(measure(interact.locator("p").nth(anchor)) - initial_fraction) < 0.1
    stage.locator("[data-canvas-frame]").evaluate(
        "el => el.scrollIntoView({block: 'center'})"
    )
    capture(page, f"position-{name}-interact")
    mode("Source")
    expect(file).to_have_value("artifact.css")
    assert css.evaluate(
        "el => [el.selectionStart, el.selectionEnd, el.selectionDirection]"
    ) == [4, 10, "backward"]
    assert (
        host_call(server, "canvas.source.read", {"log_id": lid, "artifact_id": aid})[
            "files"
        ]["artifact.md"]
        == markup
    )
    assert page.locator(".row.prose .md").count() == 2

    card = page.locator(f'.row[data-id="{aid}"] .acard')
    mode("Edit")
    click(card.locator(".view"))
    viewer = page.locator("#viewer .canvas-v5")
    expect(viewer).to_have_attribute("data-mode", "edit")
    viewer_rich = (
        viewer.frame_locator("[data-canvas-editor]")
        .locator("p")
        .filter(has_text=marker)
    )
    assert abs(measure(viewer_rich.nth(anchor)) - initial_fraction) < 0.1
    capture(page, f"position-{name}-viewer")
    click(page.get_by_role("button", name="Close the viewer"))
    expect(viewer).to_have_count(0)
    expect(stage).to_have_attribute("data-mode", "edit")
    measure(rich)
    click(card.locator(".dock"))
    pane = page.locator(f'.pane[data-pane="{aid}"]')
    if mobile:
        click(page.locator(f'.ptabs button[data-pane="{aid}"]'))
    dock = pane.locator(".canvas-v5")
    expect(dock).to_have_attribute("data-mode", "edit")
    dock_rich = (
        dock.frame_locator("[data-canvas-editor]").locator("p").filter(has_text=marker)
    )
    assert abs(measure(dock_rich.nth(anchor)) - initial_fraction) < 0.1
    capture(page, f"position-{name}-dock")
    click(pane.locator(".undock"))
    expect(stage).to_have_attribute("data-mode", "edit")
    measure(rich)

    def publish_in(label, turn):
        nonlocal published
        copy = published["copy"]
        css_path = Path(copy["paths"]["artifact.css"])
        css_path.write_text(css_path.read_text() + f"\n/* {label} */")
        published = mcp(
            turn,
            "artifact_update",
            {"id": aid, "base": published["revision"], "request_id": str(uuid4())},
        )
        assert published["status"] == "ok" and published["revision"] == turn - 1
        expect(stage).to_have_attribute("data-mode", label.lower())
        assert (
            host_call(
                server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
            )["revision"]
            == turn - 1
        )

    mode("Interact")
    expect(interact.locator("#result")).to_have_text("1")
    paragraph.evaluate("el => el.ownerDocument.getSelection().removeAllRanges()")
    publish_in("Interact", 3)
    measure(paragraph, selected=False)
    mode("Edit")
    measure(rich, selected=False)
    status = stage.locator(".canvas-v5-editor [aria-live]")
    rich.evaluate("""el => {
        el.ownerDocument.body.focus({preventScroll: true});
        el.ownerDocument.getSelection().collapse(el.lastChild, el.lastChild.length);
    }""")
    page.keyboard.insert_text(" retained")
    expect(status).to_contain_text("Pending")
    measure(rich, selected=False)
    publish_in("Edit", 4)
    expect(rich).to_contain_text("retained")
    expect(status).to_contain_text("Pending")
    measure(rich, selected=False)
    mode("Source")
    pick(file, "artifact.md")
    expect(source).to_have_value(re.compile("retained"))
    publish_in("Source", 5)
    expect(source).to_have_value(re.compile("retained"))
    expect(status).to_contain_text("Pending")
    assert held
    assert page.locator(".row.prose .md").count() == 5
    assert (
        host_call(server, "canvas.source.read", {"log_id": lid, "artifact_id": aid})[
            "files"
        ]["artifact.md"]
        == markup
    )


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
def test_editor_adopts_compatible_publications(server, browser, mobile, request):  # noqa: F811
    name = "phone" if mobile else "desktop"
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        request.addfinalizer(
            lambda: (Path(folder) / "serve.log").write_text("".join(server.lines))
        )
    agent = browser.new_page()
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    for tab in (agent, page):
        tab.route(
            "http**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
                else route.abort()
            ),
        )
    held = []
    writes = []
    delay = [True]

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
                if delay[0]:
                    held.append((upstream, raw))
                    return
            upstream.send(raw)

        ws.on_message(send)
        upstream.on_message(ws.send)

    page.route_web_socket("**/ws", proxy)
    agent.goto(server.url)
    lid = spawn(agent)

    def mcp(turn, op, args):
        agent.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        agent.locator("#send").click()
        turns_done(agent, turn)
        return json.loads(
            agent.locator(".row.prose .md")
            .last.text_content()
            .strip()
            .removeprefix("mcp ok: ")
        )

    draft = mcp(1, "artifact_create", {"title": "Concurrent writing"})
    aid = draft["id"]
    marker = "Repeated café 🐈"
    initial = "Intro\r\n\r\n" + (marker + "\r\n\r\n") * 45 + "End Ω\r\n"
    Path(draft["paths"]["artifact.md"]).write_bytes(initial.encode())
    published = mcp(2, "artifact_send", {"id": aid})
    owner = {"log_id": lid, "artifact_id": aid}

    def read():
        return host_call(server, "canvas.source.read", owner)

    def update(turn, file, value):
        nonlocal published
        copy = published["copy"]
        Path(copy["paths"][file]).write_bytes(value.encode())
        published = mcp(
            turn,
            "artifact_update",
            {"id": aid, "base": published["revision"], "request_id": str(uuid4())},
        )
        assert published["status"] == "ok"

    page.goto(server.url)
    page.locator(f"#tablist .tab[data-id='{lid}']").click()
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    status = stage.locator(".canvas-v5-editor [aria-live]")
    edit = stage.frame_locator("[data-canvas-editor]")

    def mode(label):
        button = stage.get_by_role("button", name=label, exact=True)
        button.tap() if mobile else button.click()

    mode("Edit")
    paragraph = edit.locator("p").filter(has_text=marker).nth(26)
    before = paragraph.evaluate("""el => {
        el.scrollIntoView({block: 'center'});
        const doc = el.ownerDocument;
        doc.body.focus({preventScroll: true});
        doc.getSelection().setBaseAndExtent(el.firstChild, 8, el.firstChild, 0);
        return el.getBoundingClientRect().top;
    }""")
    revised = "Agent heading\r\n\r\n" + initial
    update(3, "artifact.md", revised)
    expect(edit.get_by_text("Agent heading")).to_be_visible(timeout=5000)
    position = paragraph.evaluate("""el => {
        const doc = el.ownerDocument, sel = doc.getSelection();
        return [sel.anchorNode === el.firstChild, sel.anchorOffset, sel.focusOffset,
                doc.activeElement === doc.body, el.getBoundingClientRect().top];
    }""")
    assert position[:4] == [True, 8, 0, True]
    assert abs(position[4] - before) < 3
    capture(page, f"sync-{name}-edit")

    mode("Source")
    source = stage.get_by_role("textbox", name="artifact.md")
    source.press("Control+End")
    page.keyboard.insert_text("local")
    expect(status).to_have_attribute("data-save-state", "pending")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    raced = revised.replace("Intro", "Intro from agent", 1)
    Path(published["copy"]["paths"]["artifact.md"]).write_bytes(raced.encode())
    update(4, "artifact.css", "/* untouched Ω */\r\n")
    expect(status).to_contain_text("New revision available")
    page.keyboard.insert_text(" later")
    assert len(held) == 1
    upstream, raw = held.pop()
    delay[0] = False
    upstream.send(raw)
    expect(status).to_have_attribute("data-save-state", "saved", timeout=10000)
    assert source.input_value() == raced.replace("\r\n", "\n") + "local later"
    expect(source).to_be_focused()
    result = read()
    assert result["files"]["artifact.md"].encode() == (raced + "local later").encode()
    assert result["files"]["artifact.css"].encode() == "/* untouched Ω */\r\n".encode()
    assert [write["base"] for write in writes] == [2, 4]
    page.bring_to_front()
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.imeSetComposition",
        {
            "text": "日",
            "selectionStart": 1,
            "selectionEnd": 1,
        },
    )
    expect(source).to_have_value(re.compile("later日$"))
    update(5, "artifact.css", "/* during composition */\r\n")
    expect(status).to_contain_text("New revision available")
    expect(source).to_have_value(re.compile("later日$"))
    assert len(writes) == 2
    cdp.send("Input.insertText", {"text": "日本"})
    expect(status).to_have_attribute("data-save-state", "saved", timeout=10000)
    assert read()["files"]["artifact.md"] == raced + "local later日本"
    assert read()["files"]["artifact.css"] == "/* during composition */\r\n"

    source.evaluate("""el => {
        const start = el.value.indexOf('Intro');
        el.setSelectionRange(start, start + 5, 'backward');
    }""")
    remote = raced.replace("Intro", "Opening", 1)
    update(6, "artifact.md", remote + "local later日本")
    expect(status).to_contain_text("New revision available")
    expect(source).to_have_value(re.compile("Intro from agent"))
    assert source.evaluate("el => el.selectionDirection") == "backward"
    assert read()["files"]["artifact.md"] == remote + "local later日本"
    source.press("Control+End")
    expected = remote.replace("\r\n", "\n") + "local later日本"
    expect(source).to_have_value(expected)
    assert agent.locator(".row.prose .md").count() == 6
    capture(page, f"sync-{name}-source")
    page.reload()
    expect(stage).to_have_attribute("data-mode", "interact")
    mode("Source")
    expect(source).to_have_value(expected)
    page.close()
    agent.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
def test_separated_editor_publications(server, browser, mobile, request):  # noqa: F811
    name = "phone" if mobile else "desktop"
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        request.addfinalizer(
            lambda: (Path(folder) / "serve.log").write_text("".join(server.lines))
        )
    agent = browser.new_page()
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    for tab in (agent, page):
        tab.route(
            "http**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
                else route.abort()
            ),
        )

    writes = []
    held = []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message)
                if len(writes) == 1:
                    held.append((upstream, raw))
                    return
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if (
                writes
                and message.get("t") == "reply"
                and message["id"] == writes[0]["id"]
            ):
                held.append((ws, raw))
                return
            ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    page.route_web_socket("**/ws", proxy)
    agent.goto(server.url)
    lid = spawn(agent)

    def mcp(turn, op, args):
        agent.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        agent.locator("#send").click()
        turns_done(agent, turn)
        return json.loads(
            agent.locator(".row.prose .md")
            .last.text_content()
            .strip()
            .removeprefix("mcp ok: ")
        )

    draft = mcp(1, "artifact_create", {"title": "Concurrent writing"})
    aid = draft["id"]
    marker = "Middle uniquely marked café 🐈"
    initial = f"First\r\n\r\n{marker}\r\n\r\nLast"
    Path(draft["paths"]["artifact.md"]).write_bytes(initial.encode())
    published = mcp(2, "artifact_send", {"id": aid})

    def read():
        return host_call(
            server, "canvas.source.read", {"log_id": lid, "artifact_id": aid}
        )

    def update(turn, value):
        nonlocal published
        Path(published["copy"]["paths"]["artifact.md"]).write_bytes(value.encode())
        published = mcp(
            turn,
            "artifact_update",
            {"id": aid, "base": published["revision"], "request_id": str(uuid4())},
        )
        assert published["status"] == "ok"

    page.goto(server.url)
    page.locator(f"#tablist .tab[data-id='{lid}']").click()
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    status = stage.locator(".canvas-v5-editor [aria-live]")
    edit = stage.frame_locator("[data-canvas-editor]")

    def mode(label):
        button = stage.get_by_role("button", name=label, exact=True)
        button.evaluate("el => el.scrollIntoView({block: 'center'})")
        button.tap() if mobile else button.click()

    mode("Edit")
    paragraph = edit.get_by_text(marker, exact=True)
    top = paragraph.evaluate("""el => {
        const doc = el.ownerDocument;
        doc.body.focus({preventScroll: true});
        doc.getSelection().setBaseAndExtent(el.firstChild, 15, el.firstChild, 7);
        return el.getBoundingClientRect().top;
    }""")
    revised = initial.replace("First", "Longer title").replace("Last", "Conclusion")
    update(3, revised)
    expect(edit.get_by_text("Longer title", exact=True)).to_be_visible(timeout=5000)
    expect(edit.get_by_text("Conclusion", exact=True)).to_be_visible()
    position = paragraph.evaluate("""el => {
        const doc = el.ownerDocument, sel = doc.getSelection();
        return [sel.anchorNode === el.firstChild, sel.anchorOffset, sel.focusOffset,
                sel.toString(), doc.activeElement === doc.body, el.getBoundingClientRect().top];
    }""")
    print(f"Edit position before={top}, after={position}")
    assert position[:5] == [True, 15, 7, "uniquely", True]
    assert abs(position[5] - top) < 3
    assert read()["files"]["artifact.md"].encode() == revised.encode()
    capture(page, f"separated-{name}-edit")

    mode("Source")
    source = stage.get_by_role("textbox", name="artifact.md")
    source.focus()
    source.evaluate("""el => {
        const start = el.value.indexOf('uniquely');
        el.setSelectionRange(start, start + 8, 'backward');
    }""")
    same_line = revised.replace("Middle", "Central").replace(
        "marked café 🐈", "labeled tea Ω"
    )
    update(4, same_line)
    expect(source).to_have_value(same_line.replace("\r\n", "\n"))
    start = same_line.replace("\r\n", "\n").index("uniquely")
    position = source.evaluate(
        "el => [el.selectionStart, el.selectionEnd, el.selectionDirection, el.scrollTop]"
    )
    print(f"Source position after same-line publication={position}")
    assert position[:3] == [start, start + 8, "backward"]
    expect(source).to_be_focused()

    source.evaluate(
        "el => el.setSelectionRange(el.selectionStart + 3, el.selectionStart + 3)"
    )
    page.keyboard.insert_text("human")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert len(held) == 1
    raced = same_line.replace("Longer title", "Opening note").replace(
        "Conclusion", "Closing"
    )
    update(5, raced)
    expect(status).to_contain_text("New revision available")
    upstream, raw = held.pop()
    upstream.send(raw)
    # Let the owner commit the frozen proposal, but withhold its reply.
    expect(stage).to_have_attribute("data-published-revision", "5")
    assert (
        read()["files"]["artifact.md"].encode()
        == raced.replace("uniquely", "unihumanquely").encode()
    )
    page.keyboard.insert_text(" later")
    expect(source).to_have_value(re.compile("unihuman laterquely"))
    assert len(held) == 1
    downstream, raw = held.pop()
    assert json.loads(raw).get("t") == "reply"
    downstream.send(raw)
    expect(status).to_have_attribute("data-save-state", "saved", timeout=10000)
    expected = raced.replace("uniquely", "unihuman laterquely")
    expect(source).to_have_value(expected.replace("\r\n", "\n"))
    expect(source).to_be_focused()
    result = read()
    print(
        f"Owner r{result['revision']} bytes={result['files']['artifact.md'].encode()!r}"
    )
    assert result["files"]["artifact.md"].encode() == expected.encode()
    assert [write["params"]["base"] for write in writes] == [3, 5]
    for write, base, inserted in zip(
        writes,
        (same_line, raced.replace("uniquely", "unihumanquely")),
        ("human", " later"),
        strict=True,
    ):
        offset = len(base.split("quely")[0].encode())
        assert write["params"]["patches"] == [
            {
                "file": "artifact.md",
                "start_byte": offset,
                "end_byte": offset,
                "text": inserted,
            }
        ]
    capture(page, f"separated-{name}-source")

    page.reload()
    expect(stage).to_have_attribute("data-mode", "interact")
    mode("Source")
    expect(source).to_have_value(expected.replace("\r\n", "\n"))
    source.evaluate("""el => {
        const start = el.value.indexOf('Closing');
        el.setSelectionRange(start + 1, start + 5, 'backward');
    }""")
    # Either copy can account for the original selection, so leave it alone.
    update(6, raced.replace("Closing", "Closing Closing"))
    expect(status).to_contain_text("New revision available")
    expect(source).to_have_value(expected.replace("\r\n", "\n"))
    assert source.evaluate("el => el.selectionDirection") == "backward"
    assert (
        read()["files"]["artifact.md"].encode()
        == expected.replace("Closing", "Closing Closing").encode()
    )
    capture(page, f"separated-{name}-ambiguous")
    assert agent.locator(".row.prose .md").count() == 6
    page.close()
    agent.close()


def exercise_resolve_overlapping_editor_publications(server, browser, mobile):  # noqa: F811
    agent = browser.new_page()
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    for tab in (agent, page):
        tab.route(
            "http**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(f"http://127.0.0.1:{server.port}/")
                else route.abort()
            ),
        )
    held, writes = [], []
    hold = [True]
    delay_ack = [False]
    held_replies = []

    def proxy(ws):
        upstream = ws.connect_to_server()
        requests = set()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
                requests.add(message["id"])
                if hold[0]:
                    held.append((upstream, raw))
                    return
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if (
                delay_ack[0]
                and message.get("t") == "reply"
                and message["id"] in requests
            ):
                held_replies.append((ws, raw))
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    def release():
        upstream, raw = held.pop(0)
        upstream.send(raw)

    page.route_web_socket("**/ws", proxy)
    agent.goto(server.url)
    lid = spawn(agent)

    def mcp(turn, operation, args):
        agent.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        agent.locator("#send").click()
        turns_done(agent, turn)
        return json.loads(
            agent.locator(".row.prose .md")
            .last.text_content()
            .strip()
            .removeprefix("mcp ok: ")
        )

    draft = mcp(1, "artifact_create", {"title": "Concurrent title"})
    aid = draft["id"]
    owner = {"log_id": lid, "artifact_id": aid}
    original = "# OOO\r\n\r\nMiddle café 🐈\r\n\r\nFooter Ω\r\n"
    Path(draft["paths"]["artifact.md"]).write_bytes(original.encode())
    published = mcp(2, "artifact_send", {"id": aid})

    def update(turn, text, css):
        nonlocal published
        copy = published["copy"]
        Path(copy["paths"]["artifact.md"]).write_bytes(text.encode())
        Path(copy["paths"]["artifact.css"]).write_bytes(css.encode())
        published = mcp(
            turn,
            "artifact_update",
            {"id": aid, "base": published["revision"], "request_id": str(uuid4())},
        )
        assert published["status"] == "ok"

    page.goto(server.url)
    page.locator(f"#tablist .tab[data-id='{lid}']").click()
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    status = stage.locator(".canvas-v5-editor [aria-live]")
    source = stage.get_by_role("textbox", name="artifact.md")
    edit = stage.frame_locator("[data-canvas-editor]")

    def click(container, name):
        button = container.get_by_role("button", name=name, exact=True)
        button.scroll_into_view_if_needed()
        button.tap() if mobile else button.click()

    click(stage, "Source" if mobile else "Edit")
    if mobile:
        source.press("Control+Home")
        source.press("ArrowRight")
        source.press("ArrowRight")
        source.press("Shift+End")
    else:
        heading = edit.get_by_role("heading", name="OOO")
        heading.click()
        page.keyboard.press("Home")
        page.keyboard.press("Shift+End")
        assert (
            heading.evaluate("el => el.ownerDocument.getSelection().toString()")
            == "OOO"
        )
    page.bring_to_front()
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.imeSetComposition",
        {"text": "日", "selectionStart": 1, "selectionEnd": 1},
    )
    if mobile:
        expect(source).to_have_value(re.compile("^# 日"))
    else:
        expect(edit.get_by_role("heading", name="日")).to_be_visible()
    assert not held
    css = "/* agent café */\r\n"
    remote = original.replace("OOO", "PPP").replace("Footer", "Published footer")
    update(3, remote, css)
    assert (
        host_call(server, "canvas.source.read", owner)["files"]["artifact.md"] == remote
    )
    if mobile:
        expect(source).to_have_value(re.compile("^# 日"))
    else:
        expect(edit.get_by_role("heading", name="日")).to_be_visible()
    cdp.send("Input.insertText", {"text": "LLL"})
    if mobile:
        expect(source).to_have_value(re.compile("^# LLL"))
    else:
        expect(edit.get_by_role("heading", name="LLL")).to_be_visible()
    expect(status).to_have_attribute("data-save-state", "pending")
    expect(stage.get_by_role("button", name="Compare edits")).to_be_visible()
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert not held
    if not mobile:
        click(stage, "Source")
    source.press("Control+End")
    cdp.send(
        "Input.imeSetComposition",
        {"text": "日", "selectionStart": 1, "selectionEnd": 1},
    )
    expect(source).to_have_value(re.compile("日$"))
    cdp.send("Input.insertText", {"text": "日本"})
    cdp.detach()
    expect(status).to_have_attribute("data-save-state", "pending")
    if not mobile:
        click(stage, "Edit")
    click(stage, "Compare edits")
    dialog = page.get_by_role("dialog", name="Compare edits")
    expect(dialog.locator("pre")).to_have_text(["OOO", "LLL", "PPP"])
    print(
        "Agent published the selected title at r2 during IME; comparison retained OOO, LLL and PPP."
    )
    expect(dialog.get_by_role("button", name="Apply resolution")).to_be_disabled()
    for locator in [
        *dialog.locator("pre").all(),
        dialog.get_by_role("button", name="Apply resolution"),
    ]:
        expect(locator).to_be_in_viewport()
    capture(page, f"conflict-{'phone' if mobile else 'desktop'}-r2")
    click(dialog, "Keep my edit")
    combination = dialog.get_by_role("textbox", name="Combined text")
    expect(combination).to_have_value("LLL")
    combination.fill("XXX 🐈")
    click(dialog, "Cancel")
    expect(dialog).to_be_hidden()
    assert host_call(server, "canvas.source.read", owner)["revision"] == 2
    click(stage, "Compare edits")
    expect(combination).to_have_value("XXX 🐈")
    click(dialog, "Apply resolution")
    assert len(held) == 1 and writes[-1]["require_current"]
    remote = remote.replace("PPP", "QQQ")
    update(4, remote, css)
    release()
    click(stage, "Compare edits")
    expect(dialog.locator("pre")).to_have_text(["PPP", "XXX 🐈", "QQQ"])
    capture(page, f"conflict-{'phone' if mobile else 'desktop'}-r3")
    if mobile:
        click(dialog, "Keep published")
        final = remote + "日本"
    else:
        combination.fill("QQQ and XXX 🐈")
        final = remote.replace("QQQ", "QQQ and XXX 🐈") + "日本"
    hold[0] = False
    click(dialog, "Apply resolution")
    expect(status).to_have_attribute("data-save-state", "saved")
    result = host_call(server, "canvas.source.read", owner)
    assert result["revision"] == 4
    assert result["files"] == {
        "artifact.md": final,
        "artifact.css": css,
        "artifact.js": "",
    }
    assert [write["base"] for write in writes] == [2, 3]
    assert agent.locator(".row.prose .md").count() == 4
    expect(stage).to_have_attribute("data-mode", "source" if mobile else "edit")
    page.reload()
    expect(stage).to_have_attribute("data-mode", "interact")
    stage.scroll_into_view_if_needed()
    expect(
        stage.frame_locator("iframe").get_by_role(
            "heading", name=final.splitlines()[0][2:]
        )
    ).to_be_visible(timeout=15000)
    click(stage, "Source")
    expect(stage).to_have_attribute("data-mode", "source")
    expect(source).to_have_value(final.replace("\r\n", "\n"))
    print(
        f"Owner revisions 1–4, guarded requests based on 2 and 3, final {final.encode()!r}"
    )

    # An agent changes the footer before the frozen human title publishes.
    # After the owner accepts the title, a later local footer edit competes
    # with the footer already included in that accepted revision.
    hold[0] = True
    source.press("Control+Home")
    source.press("ArrowRight")
    source.press("ArrowRight")
    source.press("Shift+End")
    page.keyboard.insert_text("Human title")
    expect(source).to_have_value(re.compile("^# Human title"))
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert len(held) == 1
    agent_footer = remote.replace("Ω", "AGENT")
    update(5, agent_footer, css)
    assert published["revision"] == 5
    delay_ack[0] = True
    release()
    expect(stage).to_have_attribute("data-published-revision", "6")
    current = host_call(server, "canvas.source.read", owner)
    assert (
        current["revision"] == 6 and "# Human title" in current["files"]["artifact.md"]
    )
    assert current["files"]["artifact.md"].endswith("AGENT\r\n日本")

    source.evaluate("""el => {
        const at = el.value.indexOf('Ω');
        el.focus();
        el.setSelectionRange(at, at + 1);
    }""")
    page.keyboard.insert_text("LOCAL")
    expect(source).to_have_value(re.compile("Published footer LOCAL"))
    expect(status).to_have_attribute("data-save-state", "pending")
    expect(stage.get_by_role("button", name="Compare edits")).to_be_hidden()
    assert len(held_replies) == 1
    delay_ack[0] = hold[0] = False
    ws, raw = held_replies.pop()
    ws.send(raw)
    click(stage, "Compare edits")
    expect(dialog.locator("pre")).to_have_text(["Ω", "LOCAL", "AGENT"])
    capture(page, f"conflict-{'phone' if mobile else 'desktop'}-r6")
    click(dialog, "Keep my edit")
    click(dialog, "Apply resolution")
    expect(status).to_have_attribute("data-save-state", "saved")
    resolved = host_call(server, "canvas.source.read", owner)
    expected = "# Human title" + final[final.index("\r\n") :].replace("Ω", "LOCAL")
    assert resolved["revision"] == 7
    assert resolved["files"] == {
        "artifact.md": expected,
        "artifact.css": css,
        "artifact.js": "",
    }
    assert [write["base"] for write in writes] == [2, 3, 4, 6]
    print(
        f"Accepted r6 reconciled into r7 with later local input {expected.encode()!r}"
    )
    page.close()
    agent.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize("gesture", ["caret", "fill", "paste", "changed"])
def test_same_profile_recovers_independent_canvas_drafts(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    gesture,
    request,
):
    origin = f"http://127.0.0.1:{server.port}/"
    name = f"{'phone' if mobile else 'desktop'}-{gesture}"
    changed = gesture == "changed"
    title = "DDD" if changed else "AAA"
    replacement = f"# {title}\n\nTail Ω later\n"
    context = browser.new_context(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        has_touch=mobile,
        is_mobile=mobile,
    )
    request.addfinalizer(context.close)
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        context.tracing.start(screenshots=True, snapshots=True)
        request.addfinalizer(
            lambda: context.tracing.stop(path=Path(folder) / f"{name}.zip")
        )
    context.route(
        "http**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin) else route.abort()
        ),
    )
    context.add_init_script("""(() => {
      const Native = WebSocket;
      window.WebSocket = class extends Native {
        constructor(url, ...args) {
          const address = new URL(url, location.href);
          // Let Chromium reject the offline connection itself.
          if (!navigator.onLine) address.searchParams.set("offline-test", "1");
          super(address.href, ...args);
        }
      };
    })()""")
    writes, dropped, sockets = [], [], []
    drop_next_css = True

    def proxy(ws):
        nonlocal drop_next_css
        sockets.append(ws)
        upstream = ws.connect_to_server()
        suppressed = set()

        def send(raw):
            nonlocal drop_next_css
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                params = message["params"]
                writes.append(params)
                if drop_next_css and params["patches"][0]["file"] == "artifact.css":
                    drop_next_css = False
                    suppressed.add(message["id"])
            upstream.send(raw)

        def reply(raw):
            message = json.loads(raw)
            if message.get("t") == "reply" and message["id"] in suppressed:
                dropped.append(message)
            else:
                ws.send(raw)

        ws.on_message(send)
        upstream.on_message(reply)

    context.route_web_socket("**/ws", proxy)
    a = context.new_page()
    a.goto(server.url)
    a.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(a)
    lid = spawn(a)

    def mcp(turn, operation, args):
        a.locator("#input").fill(f"/mcp {operation} {json.dumps(args)}")
        a.locator("#send").click()
        turns_done(a, turn)
        return json.loads(
            a.locator(".row.prose .md")
            .last.text_content()
            .strip()
            .removeprefix("mcp ok: ")
        )

    created = mcp(1, "artifact_create", {"title": "Two pending drafts"})
    aid = created["id"]
    owner = {"log_id": lid, "artifact_id": aid}
    original = "# OOO\r\n\r\nTail Ω\r\n"
    Path(created["paths"]["artifact.md"]).write_bytes(original.encode())
    mcp(2, "artifact_send", {"id": aid})
    address = a.url
    replies = a.locator(".row.prose .md").count()

    def stage(page):
        return page.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def control(page, label):
        button = stage(page).get_by_role("button", name=label, exact=True)
        button.evaluate("el => el.scrollIntoView({block: 'center'})")
        button.tap() if mobile else button.click()

    def status(page):
        return stage(page).locator(".canvas-v5-editor [aria-live]")

    def badge(page):
        return stage(page).locator(".canvas-v5-toolbar > [role=status]")

    def source(page, file="artifact.md"):
        pick(stage(page).get_by_role("combobox", name="Source file"), file)
        return stage(page).get_by_role("textbox", name=file)

    def read():
        return host_call(server, "canvas.source.read", owner)

    def publish_title(base, title):
        result = host_call(
            server,
            "canvas.source.edit",
            {
                **owner,
                "base": base,
                "request_id": str(uuid4()),
                "patches": [
                    {
                        "file": "artifact.md",
                        "start_byte": 2,
                        "end_byte": 5,
                        "text": title,
                    }
                ],
            },
        )
        assert (result["status"], result["revision"]) == ("ok", base + 1)

    def offline(*pages):
        context.set_offline(True)
        for ws in sockets:
            ws.close()
        sockets.clear()
        for page in pages:
            expect(page.locator("#a2")).to_have_attribute(
                "data-offline", "", timeout=12000
            )

    def pending(page, shot):
        expect(stage(page)).to_have_attribute("data-mode", "interact")
        expect(badge(page)).to_have_text("Pending")
        badge(page).evaluate("el => el.scrollIntoView({block: 'center'})")
        expect(badge(page)).to_be_in_viewport()
        assert page.evaluate(
            "!navigator.onLine && !!navigator.serviceWorker.controller"
        )
        capture(page, f"concurrent-{name}-{shot}")

    a.wait_for_function(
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
    control(a, "Source")
    expected_source = original.replace("\r\n", "\n")
    expect(source(a)).to_have_value(expected_source)
    offline(a)
    expect(source(a)).to_have_value(expected_source)
    source(a).fill("# AAA\n\nTail Ω\n")
    expect(status(a)).to_contain_text("Pending")
    publish_title(1, "BBB")
    context.set_offline(False)
    expect(stage(a).get_by_role("button", name="Compare edits")).to_be_visible(
        timeout=20000
    )
    control(a, "Compare edits")
    dialog = a.get_by_role("dialog", name="Compare edits")
    combination = dialog.get_by_role("textbox")
    combination.fill("Joined 🐈")
    control(a, "Cancel")
    expect(dialog).to_be_hidden()

    b = context.new_page()
    b.goto(address)
    expect(stage(b)).to_have_attribute("data-mode", "interact")
    expect(badge(b)).to_be_hidden()
    control(b, "Source")
    expect(source(b)).to_have_value("# BBB\n\nTail Ω\n")
    publish_title(2, "CCC")
    source(b, "artifact.css").fill("/* second tab café */")
    expect(status(b)).to_contain_text("New revision available", timeout=20000)
    expect(status(b)).to_contain_text("Save unconfirmed", timeout=20000)
    assert len(dropped) == 1
    assert read()["revision"] == 4
    offline(a, b)
    later = source(a)
    later.focus()
    if changed:
        later.fill("# DDD\n\nTail Ω\n")
    if gesture == "caret" or changed:
        later.evaluate(
            "el => el.setSelectionRange(el.value.length - 1, el.value.length - 1)"
        )
        a.keyboard.insert_text(" later")
    elif gesture == "paste":
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
        a.evaluate("text => navigator.clipboard.writeText(text)", replacement)
        later.press("ControlOrMeta+a")
        assert later.evaluate(
            "el => el.selectionStart === 0 && el.selectionEnd === el.value.length"
        )
        later.press("ControlOrMeta+v")
    else:
        later.fill(replacement)
    expect(later).to_have_value(replacement)
    source(b, "artifact.js").fill("// later input 中文")
    expect(status(a)).to_contain_text("Base revision 1")
    expect(status(b)).to_contain_text("Pending")

    # Reload A while B still holds its newer record. A must recover its own.
    a.reload(wait_until="domcontentloaded")
    pending(a, "live-tab-reload")
    control(a, "Source")
    expect(source(a)).to_have_value(replacement)
    expect(source(b, "artifact.js")).to_have_value("// later input 中文")
    a.close()
    b.close()

    # With both records abandoned, two fresh tabs can claim and recover each.
    b = context.new_page()
    b.goto(address, wait_until="domcontentloaded")
    pending(b, "first-recovery")
    control(b, "Source")
    expect(source(b, "artifact.js")).to_have_value("// later input 中文")
    a = context.new_page()
    a.goto(address, wait_until="domcontentloaded")
    pending(a, "second-recovery")
    control(a, "Source")
    expect(source(a)).to_have_value(replacement)
    context.set_offline(False)
    expect(status(b)).to_contain_text("Saved", timeout=20000)
    css_writes = [p for p in writes if p["patches"][0]["file"] == "artifact.css"]
    assert len(css_writes) == 2 and css_writes[0] == css_writes[1]

    control(a, "Compare edits")
    dialog = a.get_by_role("dialog", name="Compare edits")
    capture(a, f"concurrent-{name}-recovered-comparison")
    expect(dialog.locator("pre")).to_have_text(["OOO", title, "BBB"])
    combination = dialog.get_by_role("textbox")
    expect(combination).to_have_value("" if changed else "Joined 🐈")
    if changed:
        expect(dialog.get_by_role("button", name="Apply resolution")).to_be_disabled()
        combination.fill("Joined 🐈")
    control(a, "Apply resolution")
    expect(stage(a).get_by_role("button", name="Compare edits")).to_be_visible(
        timeout=20000
    )
    control(a, "Compare edits")
    dialog = a.get_by_role("dialog", name="Compare edits")
    expect(dialog.get_by_text("Joined 🐈", exact=True)).to_be_visible()
    control(a, "Keep my edit")
    control(a, "Apply resolution")
    expect(status(a)).to_contain_text("Saved", timeout=20000)
    final = read()
    assert final["files"] == {
        "artifact.md": "# Joined 🐈\r\n\r\nTail Ω later\r\n",
        "artifact.css": "/* second tab café */",
        "artifact.js": "// later input 中文",
    }
    assert [write["base"] for write in writes] == [3, 3, 4, 2, 5]
    assert [write["base"] for write in writes if write.get("require_current")] == [2, 5]
    assert final["revision"] == 6
    assert [r["id"] for r in final["history"]] == list(range(1, 7))
    assert [r["author"]["kind"] for r in final["history"][1:]] == ["person"] * 5
    assert a.locator(".row.prose .md").count() == replies
    print(
        json.dumps(
            {"writes": writes, "history": final["history"], "files": final["files"]},
            ensure_ascii=False,
        )
    )


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize(
    ("source", "arrows", "keys", "kind", "selection", "caret", "deleted"),
    [
        pytest.param(
            "Café Café Fin",
            5,
            ("Control+Backspace",),
            "deleteWordBackward",
            (5, 5),
            0,
            (0, 5),
            id="word-first",
        ),
        pytest.param(
            "Café Café Fin",
            10,
            ("Control+Backspace",),
            "deleteWordBackward",
            (10, 10),
            5,
            (5, 10),
            id="word-second",
        ),
        pytest.param(
            "Café Café Fin",
            5,
            ("Shift+ArrowLeft",) * 5 + ("Delete",),
            "deleteContentForward",
            (0, 5),
            0,
            (0, 5),
            id="selected-first",
        ),
        pytest.param(
            "Café Café Fin",
            10,
            ("Shift+ArrowLeft",) * 5 + ("Delete",),
            "deleteContentForward",
            (5, 10),
            5,
            (5, 10),
            id="selected-second",
        ),
        pytest.param(
            "e\u0301e\u0301Fin",
            1,
            ("Backspace",),
            "deleteContentBackward",
            (2, 2),
            1,
            (1, 2),
            id="combining-mark",
        ),
        pytest.param(
            "👩‍💻👩‍💻Fin",
            1,
            ("Backspace",),
            "deleteContentBackward",
            (5, 5),
            0,
            (0, 3),
            id="grapheme",
        ),
        pytest.param(
            "X\r\n🐈🐈Fin",
            3,
            ("Delete",),
            "deleteContentForward",
            (4, 4),
            4,
            (4, 5),
            id="forward",
        ),
        pytest.param(
            "Café Autre Fin",
            5,
            ("Control+Backspace",),
            "deleteWordBackward",
            (5, 5),
            0,
            (0, 5),
            id="distinct",
        ),
    ],
)
def test_source_keyboard_delete_ranges(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    source,
    arrows,
    keys,
    kind,
    selection,
    caret,
    deleted,
):
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        is_mobile=mobile,
        has_touch=mobile,
    )
    writes = []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
            upstream.send(raw)

        ws.on_message(send)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Source ranges"}).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    md, css, js = "artifact.md", "artifact.css", "artifact.js"
    original = {md: source + "\r\n", css: "/* css */\r\n", js: "// js\r\n"}
    for file, value in original.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    mcp(2, "artifact_send", {"id": aid})

    address = {"log_id": lid, "artifact_id": aid}

    def read():
        return host_call(server, "canvas.source.read", address)

    def file_bytes(files):
        return {file: value.encode() for file, value in files.items()}

    at_base = read()
    assert at_base["revision"] == 1
    assert file_bytes(at_base["files"]) == file_bytes(original)
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    stage.get_by_role("button", name="Source", exact=True).click()
    textarea = stage.get_by_role("textbox", name=md, exact=True)
    textarea.evaluate(
        """el => {
          window.deletions = [];
          for (const type of ["beforeinput", "input"]) {
            el.addEventListener(type, event => {
              window.deletions.push([type, event.inputType, event.isTrusted,
                el.selectionStart, el.selectionEnd, el.value]);
            });
          }
        }"""
    )
    textarea.press("Control+Home")
    for _ in range(arrows):
        textarea.press("ArrowRight")
    for key in keys:
        textarea.press(key)

    start, end = deleted
    expected = {**original, md: source[:start] + source[end:] + "\r\n"}
    events = page.evaluate("window.deletions")
    assert events == [
        ["beforeinput", kind, True, *selection, original[md].replace("\r\n", "\n")],
        ["input", kind, True, caret, caret, expected[md].replace("\r\n", "\n")],
    ]
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 2 · Saved"
    )
    saved = read()
    assert saved["revision"] == 2
    assert file_bytes(saved["files"]) == file_bytes(expected)

    def splice(file, start_byte, end_byte, text):
        return dict(file=file, start_byte=start_byte, end_byte=end_byte, text=text)

    lo, hi = len(source[:start].encode()), len(source[:end].encode())
    assert len(writes) == 1
    assert writes[0]["base"] == 1

    if source == "Café Café Fin":
        css_prefix = "/* stale */"
        stale = {
            **address,
            "base": 1,
            "request_id": str(uuid4()),
            "patches": [
                splice(md, lo, lo + 5, "Corrected"),
                splice(css, 0, 0, css_prefix),
            ],
        }
        result = host_call(server, "canvas.source.edit", stale)
        replay = host_call(server, "canvas.source.edit", stale)
        after = read()
        print(events, writes[0]["patches"], result, file_bytes(after["files"]))
        assert writes[0]["patches"] == [splice(md, lo, hi, "")]
        assert replay == result
        assert (result["status"], result["base"], result["current"]) == (
            "conflict",
            1,
            2,
        )
        assert result["conflicts"] == [
            dict(
                file=md,
                base_range=[lo, hi],
                original="Café ",
                published="",
                proposed="Corrected ",
            )
        ]
        assert file_bytes(result["proposal"]) == file_bytes(
            {
                **original,
                md: source[:start] + "Corrected" + source[start + 4 :] + "\r\n",
                css: css_prefix + original[css],
            }
        )
        assert after == saved

        survivor = 6 - lo
        stale["request_id"] = str(uuid4())
        stale["patches"][0] = splice(md, survivor, survivor + 5, "Corrected")
        combined = host_call(server, "canvas.source.edit", stale)
        assert combined == {"status": "ok", "revision": 3}
        assert host_call(server, "canvas.source.edit", stale) == combined
        after = read()
        print(stale["patches"], combined, file_bytes(after["files"]))
        assert [revision["id"] for revision in after["history"]] == [1, 2, 3]
        assert file_bytes(after["files"]) == file_bytes(
            {
                **original,
                md: "Corrected Fin\r\n",
                css: css_prefix + original[css],
            }
        )
    else:
        print(events, writes[0]["patches"], file_bytes(saved["files"]))
        assert writes[0]["patches"] == [splice(md, lo, hi, "")]
    if source == "Café Autre Fin":
        # A select-all replacement keeps equal outer text and its exact CRLF.
        textarea.press("Control+a")
        page.keyboard.insert_text("Autre HTML Fin\n")
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_have_text(
            "Base revision 3 · Saved"
        )
        assert len(writes) == 2
        assert writes[1]["base"] == 2
        assert writes[1]["patches"] == [dict(splice(md, 5, 6, " HTML "), inferred=True)]
        assert file_bytes(read()["files"]) == file_bytes(
            {
                **original,
                md: "Autre HTML Fin\r\n",
            }
        )
    page.close()


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "phone"])
@pytest.mark.parametrize("gesture", ["word", "selection"])
@pytest.mark.parametrize("copy", [1, 2], ids=["first", "second"])
@pytest.mark.parametrize(
    ("replacement", "byte"),
    [("Corrected", 0), ("Réécritfé", 2)],
    ids=["prefix", "suffix"],
)
def test_source_rewrites_adjacent_repeat(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    gesture,
    copy,
    replacement,
    byte,
):
    page = browser.new_page(
        viewport={"width": 390 if mobile else 1280, "height": 844},
        is_mobile=mobile,
        has_touch=mobile,
    )
    writes = []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
            upstream.send(raw)

        ws.on_message(send)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(1, "artifact_create", {"title": "Adjacent Source edits"}).removeprefix(
            "mcp ok: "
        )
    )
    aid = draft["id"]
    md, css, js = "artifact.md", "artifact.css", "artifact.js"
    original = {md: "Café Café Fin\r\n", css: "/* css */\r\n", js: "// 🐈\r\n"}
    for file, value in original.items():
        Path(draft["paths"][file]).write_bytes(value.encode())
    mcp(2, "artifact_send", {"id": aid})
    address = {"log_id": lid, "artifact_id": aid}

    def read():
        return host_call(server, "canvas.source.read", address)

    def splice(file, start_byte, end_byte, text):
        return dict(file=file, start_byte=start_byte, end_byte=end_byte, text=text)

    def proposal(patches):
        return {**address, "base": 1, "request_id": str(uuid4()), "patches": patches}

    def check(snapshot, revision, files):
        assert snapshot["revision"] == revision
        assert [entry["id"] for entry in snapshot["history"]] == list(
            range(1, revision + 1)
        )
        assert {file: value.encode() for file, value in snapshot["files"].items()} == {
            file: value.encode() for file, value in files.items()
        }

    check(read(), 1, original)
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    stage.get_by_role("button", name="Source", exact=True).click()
    textarea = stage.get_by_role("textbox", name=md, exact=True)
    textarea.evaluate(
        """el => {
          window.sourceEvents = [];
          for (const type of ["beforeinput", "input"]) {
            el.addEventListener(type, event => {
              window.sourceEvents.push([type, event.inputType, event.isTrusted,
                el.selectionStart, el.selectionEnd, el.value]);
            });
          }
        }"""
    )
    # Hold the autosave clock so a slow driver cannot split the two gestures.
    page.clock.install()
    pause_ms = page.evaluate("Date.now()") + 1000
    page.clock.pause_at(page.evaluate("ms => new Date(ms).toISOString()", pause_ms))
    assert page.evaluate("Date.now()") == pause_ms
    textarea.press("Control+Home")
    for _ in range(5 * copy):
        textarea.press("ArrowRight")
    if gesture == "selection":
        for _ in range(5):
            textarea.press("Shift+ArrowLeft")
        textarea.press("Delete")
    else:
        textarea.press("Control+Backspace")
    textarea.press("Control+Home")
    for _ in range(4):
        textarea.press("Shift+ArrowRight")
    if replacement == "Corrected":
        page.keyboard.type(replacement)
    else:
        page.keyboard.insert_text(replacement)
    assert not writes
    page.clock.resume()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_have_text(
        "Base revision 2 · Saved"
    )

    events = page.evaluate("window.sourceEvents")
    saved = read()
    expected = {**original, md: f"{replacement} Fin\r\n"}
    stale = proposal(
        [splice(md, byte, byte + 1, "Z"), splice(css, 0, 0, "/* stale */")]
    )
    result = host_call(server, "canvas.source.edit", stale)
    replay = host_call(server, "canvas.source.edit", stale)
    after = read()
    print(events, writes, saved, stale, result, replay, after)
    assert len(writes) == 1
    assert writes[0]["base"] == 1
    check(saved, 2, expected)
    kind = "deleteWordBackward" if gesture == "word" else "deleteContentForward"
    end = 5 * copy
    start = end - 5
    assert events[:3] == [
        [
            "beforeinput",
            kind,
            True,
            end if gesture == "word" else start,
            end,
            "Café Café Fin\n",
        ],
        ["input", kind, True, start, start, "Café Fin\n"],
        ["beforeinput", "insertText", True, 0, 4, "Café Fin\n"],
    ]
    assert all(event[2] for event in events)
    patches = (
        [splice(md, 0, 6, ""), splice(md, 6, 11, replacement)]
        if copy == 1
        else [splice(md, 0, 5, replacement), splice(md, 6, 12, "")]
    )
    assert writes[0]["patches"] == patches
    assert (result["status"], result["base"], result["current"]) == ("conflict", 1, 2)
    assert result["conflicts"][0]["base_range"] == [0, patches[0]["end_byte"]]
    if copy == 1:
        # The second word was replaced separately, even with no gap left.
        other = host_call(
            server, "canvas.source.edit", proposal([splice(md, 6, 11, "Other")])
        )
        assert other["status"] == "conflict"
        assert other["conflicts"] == [
            dict(
                file=md,
                base_range=[6, 11],
                original="Café",
                published=replacement,
                proposed="Other",
            )
        ]
        assert read() == saved
    assert replay == result
    assert after == saved

    disjoint = proposal([splice(md, 12, 15, "End"), splice(css, 0, 0, "/* current */")])
    accepted = host_call(server, "canvas.source.edit", disjoint)
    assert accepted == {"status": "ok", "revision": 3}
    assert host_call(server, "canvas.source.edit", disjoint) == accepted
    current = read()
    print(disjoint, accepted, current)
    check(
        current,
        3,
        {
            **expected,
            md: f"{replacement} End\r\n",
            css: "/* current */" + original[css],
        },
    )
    assert host_call(server, "canvas.source.edit", {**address, **writes[0]}) == {
        "status": "ok",
        "revision": 2,
    }
    assert read() == current
    page.close()


@pytest.mark.parametrize(
    "mode", ["available", "persistent-absent", "persistent-existing"]
)
def test_open_canvas_editor_cannot_restore_a_cleared_draft(server, browser, mode):  # noqa: F811
    origin = f"http://127.0.0.1:{server.port}"
    generation = "aegis.canvas-draft.v1:generation"
    failed = mode.startswith("persistent")
    with browser.new_context(
        permissions=["clipboard-read", "clipboard-write"]
    ) as context:
        context.route(
            "http**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(origin + "/")
                else route.abort()
            ),
        )
        context.add_init_script("""(() => {
          const Native = WebSocket;
          window.WebSocket = class extends Native {
            constructor(url, ...args) {
              const address = new URL(url, location.href);
              if (!navigator.onLine) address.searchParams.set("offline-test", "1");
              super(address.href, ...args);
            }
          };
        })()""")

        def route_socket(page):
            sockets = []

            def connect(socket):
                socket.connect_to_server()
                sockets.append(socket)

            page.route_web_socket("**/ws", connect)
            return sockets

        a = context.new_page()
        signals = []
        a.on(
            "console",
            lambda message: (
                signals.append(message.text) if message.type == "warning" else None
            ),
        )
        a_sockets = route_socket(a)
        a.goto(server.url)
        a.wait_for_selector("#a2[data-view=fleet]")
        owner = spawn(a)

        def mcp(turn, op, args):
            a.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
            a.locator("#send").click()
            turns_done(a, turn)
            return json.loads(
                a.locator(".row.prose .md").last.inner_text().removeprefix("mcp ok: ")
            )

        source = "# Synthetic draft\r\n\r\nEditable paragraph.\r\n"
        created = mcp(1, "artifact_create", {"title": "Synthetic draft"})
        aid = created["id"]
        Path(created["paths"]["artifact.md"]).write_bytes(source.encode())
        mcp(2, "artifact_send", {"id": aid})
        scope = {"log_id": owner, "artifact_id": aid}
        initial = host_call(server, "canvas.source.read", scope)
        assert initial["files"]["artifact.md"] == source

        previous = "1700000000000" if mode.endswith("existing") else None
        if previous is not None:
            a.evaluate(
                "([key, value]) => localStorage.setItem(key, value)",
                [generation, previous],
            )
        with a.expect_popup() as popup:
            a.evaluate(
                "() => { window.open('about:blank', 'writer', 'popup,width=1000,height=800'); }"
            )
        b = popup.value
        b_sockets = route_socket(b)
        b.goto(origin + "/#" + a.url.split("#", 1)[1])
        stage = b.locator(f'.row[data-id="{aid}"] .canvas-v5')
        stage.get_by_role("button", name="Edit", exact=True).click()
        paragraph = (
            stage.frame_locator("iframe[data-canvas-editor]").locator("body p").first
        )
        status = stage.locator(".canvas-v5-editor [aria-live]")
        expect(paragraph).to_have_text("Editable paragraph.")
        assert a_sockets and b_sockets
        context.set_offline(True)
        for socket in b_sockets:
            socket.close()
        expect(b.locator("#a2")).to_have_attribute("data-offline", "")
        b.wait_for_function("!navigator.onLine")

        def append(text):
            paragraph.click()
            b.keyboard.press("End")
            b.keyboard.insert_text(text)

        def drafts(page):
            return page.evaluate("""Object.fromEntries(Object.entries(localStorage)
              .filter(([key]) => key.startsWith('aegis.canvas-draft.v1:[')))""")

        append(" Before")
        expect(status).to_have_attribute("data-save-state", "pending")
        ((record_key, record),) = drafts(b).items()
        assert drafts(a) == {record_key: record}
        assert json.loads(record)["snapshot"]["draft"]["artifact.md"] == source.replace(
            "paragraph.", "paragraph. Before"
        )
        assert a.evaluate("key => localStorage.getItem(key)", generation) == previous
        if failed:
            a.evaluate(
                """key => {
              const setItem = Storage.prototype.setItem;
              Storage.prototype.setItem = function (name, value) {
                if (this === localStorage && name === key) {
                  throw new DOMException('Synthetic quota failure', 'QuotaExceededError');
                }
                return setItem.call(this, name, value);
              };
            }""",
                generation,
            )

        a_sockets[-1].close(code=4401, reason="synthetic refusal")
        expect(a.locator("#login")).to_be_visible()
        assert drafts(a) == drafts(b) == {}
        current = a.evaluate("key => localStorage.getItem(key)", generation)
        assert (current == previous) is failed
        assert (
            "aegis: could not clear all device storage on sign-out" in signals
        ) is failed
        expect(paragraph).to_have_text("Editable paragraph. Before")

        append(" After")
        expect(paragraph).to_have_text("Editable paragraph. Before After")
        assert drafts(b) == {}, "The old writer restored a record after device clearing"
        expect(status).to_have_attribute("data-save-state", "unsaved")
        stage.get_by_role("button", name="Copy draft").click()
        copied = json.loads(b.evaluate("navigator.clipboard.readText()"))
        assert copied["artifact.md"] == source.replace(
            "paragraph.", "paragraph. Before After"
        )
        assert host_call(server, "canvas.source.read", scope) == initial


def test_source_recovers_after_rejected_autosave(server, browser):  # noqa: F811
    page = browser.new_page()
    writes, notices, held = [], [], []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
                if len(writes) == 3:
                    held.append((upstream, raw))
                    return
            if message.get("op") == "canvas.runtime.notice.send":
                notices.append(message["params"])
            upstream.send(raw)

        ws.on_message(send)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)

    def mcp(turn, op, args):
        page.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, turn)
        return page.locator(".row.prose .md").last.text_content().strip()

    aid = json.loads(
        mcp(1, "artifact_create", {"title": "Rejected save"}).removeprefix("mcp ok: ")
    )["id"]
    mcp(2, "artifact_send", {"id": aid})

    def read(**params):
        return host_call(
            server, "canvas.source.read", dict(log_id=lid, artifact_id=aid, **params)
        )

    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    source = stage.get_by_role("button", name="Source", exact=True)
    field = stage.get_by_role("textbox", name="artifact.md", exact=True)
    status = stage.locator(".canvas-v5-editor [aria-live]")
    source.click()
    oversized = "x" * 262145
    field.fill(oversized)
    expect(status).to_contain_text("Edit rejected")
    assert read()["revision"] == 1
    field.fill("corrected")
    page.reload()
    source.click()
    expect(field).to_have_value("corrected")
    expect(status).to_contain_text("Saved")
    assert read()["files"]["artifact.md"] == "corrected"
    assert [w["base"] for w in writes] == [1, 1]
    assert writes[0]["request_id"] != writes[1]["request_id"]

    # A rejected notice cut cannot consume later cuts or the remaining typing.
    field.fill(oversized)
    field.press("Alt+Enter")
    expect(stage.locator(".canvas-v5-notice-status")).to_have_text("Notice pending (1)")
    field.evaluate("el => el.setSelectionRange(1, el.value.length)")
    field.press("Backspace")
    expect(field).to_have_value("x")
    field.press("Alt+Enter")
    expect(stage.locator(".canvas-v5-notice-status")).to_have_text("Notice pending (2)")
    page.keyboard.type("y")
    upstream, raw = held.pop()
    upstream.send(raw)
    expect(status).to_contain_text("Saved")
    expect(stage.locator(".canvas-v5-notice-status")).to_have_attribute(
        "data-status", "accepted"
    )
    assert [(n["cutoff"], n["local_unpublished"]) for n in notices] == [
        (2, True),
        (3, False),
    ]
    assert read(revision=3)["files"]["artifact.md"] == "x"
    assert read()["files"]["artifact.md"] == "xy"
    assert [w["base"] for w in writes] == [1, 1, 2, 2, 3]
    assert len({w["request_id"] for w in writes}) == 5


def open_source_race(
    server,  # noqa: F811
    browser,  # noqa: F811
    original,
    hold,
    *,
    hold_comparison=False,
    notices=None,
    mobile=False,
):
    page = browser.new_page(
        viewport={"width": 390, "height": 844} if mobile else None,
        is_mobile=mobile,
        has_touch=mobile,
    )
    writes, held = [], []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if (
                notices is not None
                and message.get("op") == "canvas.runtime.notice.send"
            ):
                notices.append(message["params"])
            if message.get("op") == "canvas.source.edit":
                writes.append(message["params"])
                if hold == "all" or (hold and len(writes) == 1):
                    held.append((upstream, raw))
                    return
            if (
                hold_comparison
                and writes
                and message.get("op") == "canvas.source.read"
                and "changes_since" in message["params"]
            ):
                held.append((upstream, raw))
                return
            upstream.send(raw)

        ws.on_message(send)

    page.route_web_socket("**/ws", proxy)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    page.locator("#input").fill(
        '/mcp artifact_create {"title":"Concurrent Source edits"}'
    )
    page.locator("#send").click()
    turns_done(page, 1)
    reply = page.locator(".row.prose .md").last.text_content().strip()
    draft = json.loads(reply.removeprefix("mcp ok: "))
    md = "artifact.md"
    Path(draft["paths"][md]).write_text(original)
    Path(draft["paths"]["artifact.css"]).write_text("cat {}")
    aid = draft["id"]
    page.locator("#input").fill(f"/mcp artifact_send {json.dumps({'id': aid})}")
    page.locator("#send").click()
    turns_done(page, 2)
    stage = page.locator(f'.row[data-id="{aid}"] .canvas-v5')
    stage.get_by_role("button", name="Source", exact=True).click()
    field = stage.get_by_role("textbox", name=md, exact=True)
    expect(field).to_have_value(original.replace("\r\n", "\n").replace("\r", "\n"))
    address = {"log_id": lid, "artifact_id": aid}

    return page, stage, field, address, writes, held


@pytest.mark.parametrize(
    "original, local, remote_start, remote_text, expected, held_edit",
    [
        pytest.param("Café Café Fin", "", 6, "", "Fin", None, id="distinct-deletions"),
        pytest.param("Café Café Fin", "", 0, "", "Café Fin", None, id="same-deletion"),
        pytest.param(
            "cat Fin", "cats", 0, "cats", "cats Fin", None, id="same-replacement"
        ),
        pytest.param(
            "cat Fin", "dog", 0, "cats", None, None, id="conflicting-replacement"
        ),
        pytest.param(
            "🐈 cat Fin", "dog", 5, "cats", None, "replacement", id="owner-conflict"
        ),
        pytest.param(
            "cat Fin", "cats", 0, "cats", "cats Fin!", "append", id="merged-same"
        ),
        pytest.param("cat Fin", "dog", 0, "cats", None, "append", id="merged-conflict"),
        pytest.param(
            "cat Fin", "cats", 0, "cats", "cats Fin!", "snapshot", id="snapshot-same"
        ),
        pytest.param(
            "cat Fin", "dog", 0, "cats", None, "snapshot", id="snapshot-conflict"
        ),
    ],
)
def test_source_publication_before_autosave(
    server,  # noqa: F811
    browser,  # noqa: F811
    original,
    local,
    remote_start,
    remote_text,
    expected,
    held_edit,
):
    page, stage, field, address, writes, held = open_source_race(
        server, browser, original, held_edit
    )
    md = "artifact.md"
    suffix = "!" if held_edit in {"append", "snapshot"} else ""
    selected = "cat" if local else "Café "

    def patch(start, text):
        return dict(
            file=md,
            start_byte=start,
            end_byte=start + len(selected.encode()),
            text=text,
        )

    # Deliver r2 before autosave or before the owner receives the frozen edit.
    prefix = original[: original.index(selected)]
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    if suffix:
        field.press("End")
        page.keyboard.insert_text(suffix)
        page.clock.run_for(400)
        expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    field.evaluate(
        """(el, text) => {
        const start = el.value.indexOf(text);
        el.setSelectionRange(start, start + text.length);
    }""",
        selected,
    )
    if local:
        page.keyboard.insert_text(local)
    else:
        field.press("Delete")
    field.press("End")
    expect(field).to_have_value(original.replace(selected, local, 1) + suffix)
    if held_edit == "replacement":
        page.clock.run_for(400)
        expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    if held_edit == "snapshot":
        page.clock.resume()
        rows = page.locator(".row.prose .md")
        sent = json.loads(rows.last.text_content().strip().removeprefix("mcp ok: "))
        Path(sent["copy"]["paths"][md]).write_text("cats Fin")
        args = dict(id=address["artifact_id"], base=1, request_id=str(uuid4()))
        page.locator("#input").fill(f"/mcp artifact_update {json.dumps(args)}")
        page.locator("#send").click()
        turns_done(page, 3)
        remote = json.loads(rows.last.text_content().strip().removeprefix("mcp ok: "))
    else:
        remote = host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[patch(remote_start, remote_text)],
            ),
        )
    assert remote["revision"] == 2
    expect(stage).to_have_attribute("data-published-revision", "2")
    if held_edit:
        assert writes[0]["base"] == 1
        upstream, raw = held.pop()
        upstream.send(raw)
    else:
        assert not writes
    if held_edit != "snapshot":
        page.clock.resume()
    published_changes = (
        [[3, 3, "s", "inferred"]]
        if held_edit == "snapshot"
        else [[len(prefix), len(prefix) + 3, "cats"]]
    )
    status = stage.locator(".canvas-v5-editor [aria-live]")
    if expected is None:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text([selected, local, remote_text])
        current = host_call(server, "canvas.source.read", address)
        assert current["revision"] == (3 if suffix else 2)
        assert current["files"][md] == prefix + "cats Fin" + suffix
        dialog.get_by_role("button", name="Keep my edit").click()
        if held_edit:
            page.reload()
            stage.get_by_role("button", name="Source", exact=True).click()
            stage.get_by_role("button", name="Compare edits").click(timeout=5000)
            expect(dialog.locator("pre")).to_have_text([selected, local, remote_text])
            expect(dialog.get_by_role("textbox", name="Combined text")).to_have_value(
                local
            )
        dialog.get_by_role("button", name="Apply resolution").click()
        expect(status).to_contain_text(f"Base revision {4 if suffix else 3} · Saved")
        assert (
            host_call(server, "canvas.source.read", address)["files"][md]
            == prefix + "dog Fin" + suffix
        )
        previous = host_call(
            server, "canvas.source.read", dict(**address, revision=2, changes_since=1)
        )
        assert previous["changes"][md] == published_changes
        return
    expect(status).to_contain_text("Base revision 3 · Saved")
    if suffix:
        assert len(writes) == 1
        replay = host_call(server, "canvas.source.edit", writes[0])
        assert replay["revision"] == 3 and replay["changes"][md] == published_changes
    else:
        assert [(w["base"], w["patches"]) for w in writes] == [(1, [patch(0, local)])]
    expect(field).to_have_value(expected)
    assert host_call(server, "canvas.source.read", address)["files"][md] == expected


@pytest.mark.parametrize("published", ["y", "z", "longer"])
def test_source_preserves_independent_replacements(server, browser, published):  # noqa: F811
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "x cat Fin", True
    )
    md, css = "artifact.md", "artifact.css"

    def patch(file, start, end, text):
        return dict(file=file, start_byte=start, end_byte=end, text=text)

    def replace(target, start, end, text):
        target.focus()
        target.evaluate("(el, range) => el.setSelectionRange(...range)", [start, end])
        page.keyboard.insert_text(text)
        target.press("End")

    # Publish an append, then replace words while its acknowledgement is pending.
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    replace(field, 9, 9, "!")
    page.clock.run_for(400)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    replace(field, 2, 5, "cats")
    replace(field, 0, 1, "y")
    expect(field).to_have_value("y cats Fin!")
    picker = stage.get_by_role("combobox", name="Source file")
    pick(picker, css)
    replace(stage.get_by_role("textbox", name=css), 0, 3, "cats")
    pick(picker, md)
    remote = host_call(
        server,
        "canvas.source.edit",
        dict(
            **address,
            base=1,
            request_id=str(uuid4()),
            patches=[patch(md, 0, 1, published)],
        ),
    )
    assert remote["revision"] == 2
    expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    page.clock.resume()
    if published != "y":
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["x", "y", published])
        dialog.get_by_role("button", name="Keep my edit").click()
        dialog.get_by_role("button", name="Apply resolution").click()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 4 · Saved"
    )
    start = len(published) + 1
    assert len(writes) == 2 and writes[1]["base"] == 3
    assert writes[1]["patches"] == (
        ([patch(md, 0, len(published), "y")] if published != "y" else [])
        + [patch(md, start, start + 3, "cats"), patch(css, 0, 3, "cats")]
    )
    for file, at in [(md, start), (css, 0)]:
        other = host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=3,
                request_id=str(uuid4()),
                patches=[patch(file, at, at + 3, "dog")],
            ),
        )
        assert other["status"] == "conflict"
    current = host_call(server, "canvas.source.read", address)
    assert current["revision"] == 4
    assert current["files"][md] == "y cats Fin!"
    assert current["files"][css] == "cats {}"


@pytest.mark.parametrize("compare", [False, True])
def test_source_insertions_across_remote_deletion(server, browser, compare):  # noqa: F811
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "XFin", True
    )
    md = "artifact.md"

    def patch(start, end, text):
        return dict(file=md, start_byte=start, end_byte=end, text=text)

    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    field.press("End")
    page.keyboard.insert_text("!")
    page.clock.run_for(400)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    field.press("Home")
    page.keyboard.insert_text("one ")
    field.press("ArrowRight")
    page.keyboard.insert_text("two ")
    expect(field).to_have_value("one Xtwo Fin!")
    remote = [patch(0, 1, "")]
    expected = [patch(0, 0, "one two ")]
    if compare:
        # Keep a separate replacement when resolving an independent conflict.
        field.press("ArrowRight")
        field.press("Shift+ArrowRight")
        page.keyboard.insert_text("I")
        remote.append(patch(2, 3, "j"))
        expected.append(patch(1, 2, "I"))
    field.press("End")
    host_call(
        server,
        "canvas.source.edit",
        dict(**address, base=1, request_id=str(uuid4()), patches=remote),
    )
    expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    page.clock.resume()
    if compare:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["i", "I", "j"])
        dialog.get_by_role("button", name="Keep my edit").click()
        dialog.get_by_role("button", name="Apply resolution").click()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 4 · Saved"
    )
    assert len(writes) == 2 and writes[1]["base"] == 3
    assert writes[1]["patches"] == expected
    final = "one two FIn!" if compare else "one two Fin!"
    expect(field).to_have_value(final)
    assert host_call(server, "canvas.source.read", address)["files"][md] == final


def test_source_combinations_at_one_published_point(server, browser):  # noqa: F811
    page, stage, field, address, _, _ = open_source_race(
        server, browser, "a b Fin", False
    )
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    for i in [0, 2]:
        field.evaluate("(el,i) => el.setSelectionRange(i, i + 1)", i)
        page.keyboard.insert_text("x")
    field.press("End")
    expect(field).to_have_value("x x Fin")
    md = "artifact.md"
    host_call(
        server,
        "canvas.source.edit",
        dict(
            **address,
            base=1,
            request_id=str(uuid4()),
            patches=[
                dict(file=md, start_byte=i, end_byte=i + 1, text="") for i in range(3)
            ],
        ),
    )
    expect(stage).to_have_attribute("data-published-revision", "2")
    page.clock.resume()
    compare = stage.get_by_role("button", name="Compare edits")
    compare.click()
    dialog = page.get_by_role("dialog", name="Compare edits")
    fields = dialog.get_by_role("textbox", name="Combined text")
    expect(fields).to_have_count(2)
    fields.nth(0).fill("first")
    fields.nth(1).fill("second")
    page.reload()
    stage.get_by_role("button", name="Source", exact=True).click()
    compare.click()
    expect(fields.nth(0)).to_have_value("first")
    expect(fields.nth(1)).to_have_value("second")
    dialog.get_by_role("button", name="Apply resolution").click()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 3 · Saved"
    )
    assert (
        host_call(server, "canvas.source.read", address)["files"][md]
        == "firstsecond Fin"
    )


@pytest.mark.parametrize("at", [0, 4], ids=["first", "second"])
@pytest.mark.parametrize("action", ["undo-insert", "undo-typing", "redo-delete"])
def test_source_native_history_deletes_authored_copy(server, browser, at, action):  # noqa: F811
    redo = action == "redo-delete"
    repeated = "cat cat Fin"
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, repeated if redo else "cat Fin", False
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    field.focus()
    field.evaluate(
        "(el, [a,b]) => el.setSelectionRange(a,b)", [at, at + 4 if redo else at]
    )
    if redo:
        field.press("Delete")
    elif action == "undo-typing":
        field.press_sequentially("cat ")
    else:
        page.keyboard.insert_text("cat ")
    expect(status).to_contain_text("Base revision 2 · Saved")
    assert writes[0]["patches"][0]["start_byte"] == at
    if redo:
        field.press("End")
        field.press("Control+z")
        expect(status).to_contain_text("Base revision 3 · Saved")
        assert writes[1]["patches"] == [
            dict(file=md, start_byte=at, end_byte=at, text="cat ")
        ]
    expect(field).to_have_value(repeated)
    base = 3 if redo else 2
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.press("End")
    # Chromium may split sequential keystrokes into separate undo units.
    for _ in range(len("cat ") if action == "undo-typing" else 1):
        field.press("Control+Shift+z" if redo else "Control+z")
        if field.input_value() == "cat Fin":
            break
    expect(field).to_have_value("cat Fin")
    field.press("End")

    def delete(start):
        return dict(file=md, start_byte=start, end_byte=start + 4, text="")

    host_call(
        server,
        "canvas.source.edit",
        dict(**address, base=base, request_id=str(uuid4()), patches=[delete(4 - at)]),
    )
    expect(stage).to_have_attribute("data-published-revision", str(base + 1))
    page.clock.resume()
    expect(status).to_contain_text(f"Base revision {base + 2} · Saved")
    assert writes[-1]["base"] == base and writes[-1]["patches"] == [delete(at)]
    assert host_call(server, "canvas.source.read", address)["files"][md] == "Fin"


@pytest.mark.parametrize("order", ["local-first", "remote-first", "moved-caret"])
def test_source_ime_replaces_the_whole_selection(server, browser, order):  # noqa: F811
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "本 Fin", True
    )
    md = "artifact.md"

    def patch(text):
        return dict(file=md, start_byte=0, end_byte=3, text=text)

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(**address, base=1, request_id=str(uuid4()), patches=[patch("紙")]),
        )

    field.focus()
    field.evaluate("el => el.setSelectionRange(0, 1)")
    if order == "moved-caret":
        # The observed caret cannot verify the composition range in this case.
        field.evaluate("""el => el.addEventListener("compositionend", () => {
            el.setSelectionRange(el.value.length, el.value.length);
        }, {capture: true, once: true})""")
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.imeSetComposition", dict(text="にほん", selectionStart=3, selectionEnd=3)
    )
    expect(field).to_have_value("にほん Fin")
    assert not writes
    cdp.send("Input.insertText", dict(text="日本"))
    cdp.detach()
    expect(field).to_have_value("日本 Fin")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert writes[0]["base"] == 1 and writes[0]["patches"] == [patch("日本")]
    if order != "local-first":
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    if order == "local-first":
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
            "Base revision 2 · Saved"
        )
        other = publish()
        assert other["status"] == "conflict"
        assert other["conflicts"][0]["published"] == "日本"
    else:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["本", "日本", "紙"])
    current = host_call(server, "canvas.source.read", address)
    assert current["revision"] == 2
    assert current["files"][md] == ("日本 Fin" if order == "local-first" else "紙 Fin")


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize("pending", ["none", "append", "in-flight"])
def test_source_unsaved_undo_preserves_occurrences(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    pending,
):
    original = "cat cat Fin"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, original, "all"
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    suffix = "" if pending == "none" else "!"
    if suffix:
        field.press("End")
        page.keyboard.insert_text(suffix)
    if pending == "in-flight":
        page.clock.run_for(400)
        expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()

    def remove(at):
        field.evaluate("(el, i) => el.setSelectionRange(i, i + 4)", at)
        field.press("Backspace")
        expect(field).to_have_value("cat Fin" + suffix)

    remove(0)
    if pending == "in-flight":
        # Acknowledging the append leaves the deletion in the same coordinates.
        upstream, raw = held.pop()
        upstream.send(raw)
        expect(status).to_contain_text("Base revision 2")
    field.press("Control+z")
    expect(field).to_have_value(original + suffix)
    if pending == "append":
        field.press("Control+Shift+z")
        expect(field).to_have_value("cat Fin!")
        field.press("Control+z")
        expect(field).to_have_value(original + suffix)
    remove(4)
    field.press("End")
    page.clock.resume()
    base = 2 if pending == "in-flight" else 1

    def patch(start, end, text):
        return dict(file=md, start_byte=start, end_byte=end, text=text)

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address, base=base, request_id=str(uuid4()), patches=[patch(0, 4, "")]
            ),
        )

    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    upstream, raw = held.pop()
    if not local_first:
        assert publish()["revision"] == base + 1
        expect(stage).to_have_attribute("data-published-revision", str(base + 1))
    upstream.send(raw)
    if local_first:
        expect(status).to_contain_text(f"Base revision {base + 1} · Saved")
        assert publish()["revision"] == base + 2
    expected = [patch(4, 8, "")]
    if pending == "append":
        expected.append(patch(len(original), len(original), "!"))
    expect(stage).to_have_attribute("data-published-revision", str(base + 2))
    assert writes[-1]["base"] == base and writes[-1]["patches"] == expected
    assert (
        host_call(server, "canvas.source.read", address)["files"][md] == "Fin" + suffix
    )


@pytest.mark.parametrize("remote", ["X", "Z"], ids=["shared", "competing"])
@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
def test_source_adjacent_replacements_keep_their_ranges(
    server,  # noqa: F811
    browser,  # noqa: F811
    reverse,
    remote,
):
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "AB Fin", "all"
    )
    md = "artifact.md"

    def patch(i, text):
        return dict(file=md, start_byte=i, end_byte=i + 1, text=text)

    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    for i in [1, 0] if reverse else [0, 1]:
        field.evaluate("(el,i) => el.setSelectionRange(i, i + 1)", i)
        page.keyboard.insert_text("XY"[i])
    expect(field).to_have_value("XY Fin")
    field.press("End")
    page.clock.run_for(400)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert writes[0]["patches"] == [patch(0, "X"), patch(1, "Y")]
    other = host_call(
        server,
        "canvas.source.edit",
        dict(**address, base=1, request_id=str(uuid4()), patches=[patch(0, remote)]),
    )
    assert other["revision"] == 2
    expect(stage).to_have_attribute("data-published-revision", "2")
    page.clock.resume()
    upstream, raw = held.pop()
    upstream.send(raw)
    if remote != "X":
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["A", "X", remote])
        dialog.get_by_role("button", name="Keep published").click()
        dialog.get_by_role("button", name="Apply resolution").click()
        expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
        assert writes[-1]["base"] == 2 and writes[-1]["patches"] == [patch(1, "Y")]
        upstream, raw = held.pop()
        upstream.send(raw)
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 3 · Saved"
    )
    expected = remote + "Y Fin"
    expect(field).to_have_value(expected)
    assert host_call(server, "canvas.source.read", address)["files"][md] == expected


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize("other", ["dog", "fox"], ids=["same", "different"])
@pytest.mark.parametrize("at_end", [False, True], ids=["start", "end-adjacent"])
def test_source_retyped_replacement_keeps_its_range(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    other,
    at_end,
):
    original = "Acat" if at_end else "cat Fin"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, original, True
    )
    md = "artifact.md"
    at = original.index("cat")
    status = stage.locator(".canvas-v5-editor [aria-live]")

    def patch(start, end, text):
        return dict(file=md, start_byte=start, end_byte=end, text=text)

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[patch(at, at + 3, other)],
            ),
        )

    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.focus()
    expected = []
    if at_end:
        field.evaluate("el => el.setSelectionRange(0, 1)")
        page.keyboard.insert_text("X")
        expected.append(patch(0, 1, "X"))
    field.evaluate("(el, i) => el.setSelectionRange(i, i + 3)", at)
    page.keyboard.insert_text("d")
    field.press("Backspace")
    expect(field).to_have_value("X" if at_end else " Fin")
    page.keyboard.insert_text("dog")
    field.press("End")
    page.clock.run_for(400)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert writes[0]["patches"] == expected + [patch(at, at + 3, "dog")]
    if not local_first:
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    page.clock.resume()
    upstream, raw = held.pop()
    upstream.send(raw)
    if local_first:
        expect(status).to_contain_text("Base revision 2 · Saved")
        result = publish()
        if other == "dog":
            assert result["revision"] == 3
        else:
            assert result["status"] == "conflict"
            assert result["conflicts"] == [
                dict(
                    file=md,
                    base_range=[at, at + 3],
                    original="cat",
                    published="dog",
                    proposed="fox",
                )
            ]
    elif other != "dog":
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["cat", "dog", "fox"])
        dialog.get_by_role("button", name="Keep published").click()
        dialog.get_by_role("button", name="Apply resolution").click()
        expect(status).to_contain_text("Saved")
    else:
        expect(status).to_contain_text("Base revision 3 · Saved")
        assert len(writes) == 1
    final = "dog" if local_first else other
    current = host_call(server, "canvas.source.read", address)
    assert current["files"][md] == ("X" + final if at_end else final + " Fin")


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize(
    "local,remote,at,caret",
    [
        pytest.param("cats", "cats", 3, False, id="same"),
        pytest.param("cats", "dog", 3, False, id="conflict"),
        pytest.param("scat", "dog", 0, False, id="prefix"),
        pytest.param("cats", "dog", 3, True, id="caret"),
    ],
)
def test_source_select_all_and_caret_insertions(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    local,
    remote,
    at,
    caret,
):
    delay_read = not local_first and at == 0
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "cat", "all", hold_comparison=delay_read
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    field.press("End" if caret else "Control+a")
    page.keyboard.insert_text("s" if caret else local)
    expect(field).to_have_value(local)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    patch = dict(file=md, start_byte=at, end_byte=at, text="s")
    if not caret:
        patch["inferred"] = True
    assert writes[0]["patches"] == [patch]

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[dict(file=md, start_byte=0, end_byte=3, text=remote)],
            ),
        )

    if not local_first:
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    conflict = not caret and local != remote
    if local_first:
        expect(status).to_contain_text("Base revision 2 · Saved")
        result = publish()
        if conflict:
            assert result["status"] == "conflict"
            assert result["conflicts"] == [
                dict(
                    file=md,
                    base_range=[0, 3],
                    original="cat",
                    published=local,
                    proposed=remote,
                )
            ]
        else:
            assert result["revision"] == 3
    elif conflict:
        compare = stage.get_by_role("button", name="Compare edits")
        if delay_read:
            expect(compare).to_be_disabled()
            upstream, raw = held.pop()
            upstream.send(raw)
        compare.click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text(["cat", local, remote])
    else:
        expect(status).to_contain_text("Base revision 3 · Saved")
    current = host_call(server, "canvas.source.read", address)
    assert current["revision"] == (2 if conflict else 3)
    assert current["files"][md] == (
        "dogs" if caret else local if local_first else remote
    )
    assert len(writes) == 1


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize(
    "initial,suffix,local,start,end,text",
    [
        pytest.param("x", " = 0", "xy", 0, 1, "z", id="conflict-selection"),
        pytest.param("x", " = 0", "xy", 0, 1, "xy", id="same-selection"),
        pytest.param("a", "", "ab", 0, 1, "z", id="conflict-select-all"),
        pytest.param("a", "", "ab", 0, 1, "ab", id="same-select-all"),
        pytest.param("cat", "", "tiger", 2, 3, "b", id="last-letter"),
        pytest.param("cat", "", "tiger", 0, 3, "t", id="first-keystroke"),
        pytest.param("cat", "", "tiger", 0, 3, "tiger", id="same-suffix"),
        pytest.param("cat", "", "car", 0, 1, "b", id="first-letter"),
        pytest.param("cat", "", "car", 0, 3, "car", id="same-prefix"),
        pytest.param("cat", "", "cats", 1, 2, "u", id="inside-selection"),
    ],
)
def test_source_typing_over_selection(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    initial,
    suffix,
    local,
    start,
    end,
    text,
):
    other = initial[:start] + text + initial[end:]
    same = local == other
    page, stage, field, address, writes, held = open_source_race(
        server, browser, initial + suffix, "all"
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")

    def patch(text):
        return dict(file=md, start_byte=0, end_byte=len(initial), text=text)

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[dict(file=md, start_byte=start, end_byte=end, text=text)],
            ),
        )

    field.focus()
    if not suffix:
        field.press("Control+a")
    else:
        field.evaluate("el => el.setSelectionRange(0, 1)")
    page.keyboard.type(local)
    expect(field).to_have_value(local + suffix)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    if not local_first:
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    if local_first:
        expect(status).to_contain_text("Base revision 2 · Saved")
        result = publish()
        if same:
            assert result["revision"] == 3
        else:
            assert result["status"] == "conflict"
            assert result["conflicts"] == [
                dict(
                    file=md,
                    base_range=[0, len(initial)],
                    original=initial,
                    published=local,
                    proposed=other,
                )
            ]
    elif same:
        expect(status).to_contain_text("Base revision 3 · Saved")
    else:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text([initial, local, other])
    current = host_call(server, "canvas.source.read", address)
    assert current["files"][md] == (local if local_first else other) + suffix
    assert current["revision"] == (3 if same else 2)
    assert [(w["base"], w["patches"]) for w in writes] == [(1, [patch(local)])]


def test_source_unchanged_selection_and_later_caret_append(server, browser):  # noqa: F811
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "x", "all"
    )
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.press("Control+a")
    page.keyboard.type("x")
    page.clock.run_for(500)
    assert not writes
    assert host_call(server, "canvas.source.read", address)["revision"] == 1
    field.press("Home")
    field.press("End")
    page.keyboard.type("y")
    page.clock.run_for(400)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert writes[0]["patches"] == [
        dict(file="artifact.md", start_byte=1, end_byte=1, text="y")
    ]
    page.clock.resume()
    upstream, raw = held.pop()
    upstream.send(raw)
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 2 · Saved"
    )


def paste_source(page, field, text):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    field.focus()
    page.evaluate("text => navigator.clipboard.writeText(text)", text)
    field.press("Control+a")
    field.press("Control+v")
    expect(field).to_have_value(text)


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize(
    "insert,at,diverge",
    [
        pytest.param(False, 0, False, id="delete-first"),
        pytest.param(False, 4, False, id="delete-last"),
        pytest.param(True, 0, False, id="insert-first"),
        pytest.param(True, 4, False, id="insert-last"),
        pytest.param(True, 0, True, id="competing-prefix"),
        pytest.param(True, 4, True, id="competing-suffix"),
    ],
)
def test_source_paste_repeated_phrase(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    insert,
    at,
    diverge,
):
    old, new = ("cat ", "cat cat ") if insert else ("cat cat ", "cat ")
    tail = "Fin\r\n"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, old + tail, "all"
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    paste_source(page, field, new + "Fin\n")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    expected = dict(file=md, start_byte=0, end_byte=len(old), text=new)
    if insert:
        expected["inferred"] = True
    assert writes[0]["patches"] == [expected]
    other_text = "dog " if diverge else "cat " if insert else ""
    end = at if insert else at + 4
    other = old[:at] + other_text + old[end:]

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[dict(file=md, start_byte=at, end_byte=end, text=other_text)],
            ),
        )

    if not local_first:
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    if local_first:
        expect(status).to_contain_text("Base revision 2 · Saved")
        result = publish()
        if diverge:
            assert result["status"] == "conflict"
            assert result["conflicts"] == [
                dict(
                    file=md,
                    base_range=[0, len(old)],
                    original=old,
                    published=new,
                    proposed=other,
                )
            ]
        else:
            assert result["revision"] == 3
    elif diverge:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text([old, new, other])
    else:
        expect(status).to_contain_text("Base revision 3 · Saved")
    current = host_call(server, "canvas.source.read", address)
    assert current["files"][md] == (new if local_first else other) + tail
    assert current["revision"] == (2 if diverge else 3)
    assert len(writes) == 1
    replay = host_call(server, "canvas.source.edit", writes[0])
    if local_first:
        assert replay == {"status": "ok", "revision": 2}
    elif diverge:
        assert replay["status"] == "conflict" and replay["current"] == 2
    else:
        assert replay["revision"] == 3 and replay["changes"][md] == []


@pytest.mark.parametrize("notice", [False, True], ids=["autosave", "notice"])
def test_large_source_deletion_preserves_cut(server, browser, notice):  # noqa: F811
    notices = []
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "a" * 1030, True, notices=notices
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.press("End")
    for _ in range(1025):
        page.keyboard.press("Backspace")
    expect(field).to_have_value("aaaaa")
    if notice:
        field.press("Alt+Enter")
    page.clock.run_for(420)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert len(writes) == 1 and writes[0]["patches"] == {md: [[5, 1, "", 1025]]}
    if notice:
        page.keyboard.type("b")
    page.clock.resume()
    upstream, raw = held.pop()
    upstream.send(raw)
    if not notice:
        expect(status).to_contain_text("Base revision 2 · Saved")
        page.keyboard.type("b")
    else:
        expect(stage.locator(".canvas-v5-notice-status")).to_have_attribute(
            "data-status", "accepted"
        )
    expect(status).to_contain_text("Base revision 3 · Saved")
    assert len(writes) == 2 and writes[1]["base"] == 2
    assert [item["cutoff"] for item in notices] == ([2] if notice else [])
    assert all(not item["local_unpublished"] for item in notices)
    for revision, text in [(2, "aaaaa"), (3, "aaaaab")]:
        result = host_call(
            server, "canvas.source.read", dict(**address, revision=revision)
        )
        assert result["files"][md] == text
    assert host_call(server, "canvas.source.edit", writes[0]) == {
        "status": "ok",
        "revision": 2,
    }
    # As with separate deletions, this earlier gap precedes the later append.
    inserted = host_call(
        server,
        "canvas.source.edit",
        dict(
            **address,
            base=1,
            request_id=str(uuid4()),
            patches=[dict(file=md, start_byte=100, end_byte=100, text="!")],
        ),
    )
    assert inserted["status"] == "ok"
    assert host_call(server, "canvas.source.read", address)["files"][md] == "aaaaa!b"


def test_large_source_save_preserves_independent_gaps(server, browser):  # noqa: F811
    md = "artifact.md"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "éx" * 1025, True
    )
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    field.press("End")
    for _ in range(1025):
        page.keyboard.press("Backspace")
        page.keyboard.press("ArrowLeft")
    expect(field).to_have_value("é" * 1025)
    page.clock.run_for(420)
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    assert len(writes) == 1 and writes[0]["patches"] == {md: [[2, 1, ""]] * 1025}
    remote = host_call(
        server,
        "canvas.source.edit",
        dict(
            **address,
            base=1,
            request_id=str(uuid4()),
            patches=[dict(file=md, start_byte=1500, end_byte=1502, text="ü")],
        ),
    )
    assert remote["revision"] == 2
    expect(stage).to_have_attribute("data-published-revision", "2")
    page.clock.resume()
    upstream, raw = held.pop()
    upstream.send(raw)
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 3 · Saved"
    )
    current = host_call(server, "canvas.source.read", address)
    assert current["files"][md] == "é" * 500 + "ü" + "é" * 524
    expect(field).to_have_value(current["files"][md])
    assert len(writes) == 1


@pytest.mark.parametrize(
    "local_first", [False, True], ids=["remote-first", "local-first"]
)
@pytest.mark.parametrize("insert", [False, True], ids=["remove", "duplicate"])
def test_source_paste_repeated_phrase_with_another_change(
    server,  # noqa: F811
    browser,  # noqa: F811
    local_first,
    insert,
):
    original, local, other = (
        ("cat Fin", "cat cat End", "cat cat Fin")
        if insert
        else ("cat cat Fin", "cat End", "cat Fin")
    )
    page, stage, field, address, writes, held = open_source_race(
        server, browser, original + "\r\n", True
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    paste_source(page, field, local + "\n")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    expected = dict(file=md, start_byte=0, end_byte=len(original), text=local)
    if insert:
        expected["inferred"] = True
    assert writes[0]["patches"] == [expected]

    def publish():
        return host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[
                    dict(
                        file=md,
                        start_byte=0,
                        end_byte=0 if insert else 4,
                        text="cat " if insert else "",
                    )
                ],
            ),
        )

    if not local_first:
        assert publish()["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    if local_first:
        expect(status).to_contain_text("Base revision 2 · Saved")
        result = publish()
        assert result["status"] == "conflict"
        assert result["conflicts"] == [
            dict(
                file=md,
                base_range=[0, len(original)],
                original=original,
                published=local,
                proposed=other,
            )
        ]
    else:
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        expect(dialog.locator("pre")).to_have_text([original, local, other])
        current = host_call(server, "canvas.source.read", address)
        assert current["revision"] == 2 and current["files"][md] == other + "\r\n"
        dialog.get_by_role("button", name="Keep my edit").click()
        dialog.get_by_role("button", name="Apply resolution").click()
        expect(status).to_contain_text("Base revision 3 · Saved")
    current = host_call(server, "canvas.source.read", address)
    assert current["revision"] == (2 if local_first else 3)
    assert current["files"][md] == local + "\r\n"


@pytest.mark.parametrize("concurrent", [False, True], ids=["exact", "concurrent"])
def test_source_paste_preserves_internal_line_endings(
    server,  # noqa: F811
    browser,  # noqa: F811
    concurrent,
):
    middle = "keep 🐈" if concurrent else "keep"
    original = f"cat\r\n{middle}\r\nfin\r\n"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, original, "all"
    )
    md = "artifact.md"
    paste_source(page, field, f"dog\n{middle}\nend\n")
    expect(stage.get_by_role("button", name="Save edits")).to_be_disabled()
    at = len(f"cat\r\n{middle}\r\n".encode())
    assert writes[0]["patches"] == [
        dict(file=md, start_byte=0, end_byte=3, text="dog"),
        dict(file=md, start_byte=at, end_byte=at + 3, text="end"),
    ]
    if concurrent:
        remote = host_call(
            server,
            "canvas.source.edit",
            dict(
                **address,
                base=1,
                request_id=str(uuid4()),
                patches=[dict(file=md, start_byte=5, end_byte=9, text="kept")],
            ),
        )
        assert remote["revision"] == 2
        expect(stage).to_have_attribute("data-published-revision", "2")
        middle = "kept 🐈"
    upstream, raw = held.pop()
    upstream.send(raw)
    revision = 3 if concurrent else 2
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        f"Base revision {revision} · Saved"
    )
    current = host_call(server, "canvas.source.read", address)
    assert current["revision"] == revision
    assert current["files"][md].encode() == f"dog\r\n{middle}\r\nend\r\n".encode()
    expect(field).to_have_value(f"dog\n{middle}\nend\n")
    assert len(writes) == 1


def test_dense_paste_undo_restores_source_spans(server, browser):  # noqa: F811
    original = "cat " * 150 + "start\r\nkeep\r\nfinish\r\n"
    pasted = "dog " * 150 + "begin\nkeep\nend\n"
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False
    )
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now()+1000).toISOString()"))
    paste_source(page, field, pasted)
    for _ in range(2):
        field.press("Control+z")
        expect(field).to_have_value(original.replace("\r\n", "\n"))
        page.clock.run_for(420)
        assert not writes
        field.press("Control+Shift+z")
        expect(field).to_have_value(pasted)
    page.clock.resume()
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 2 · Saved"
    )
    current = host_call(server, "canvas.source.read", address)
    assert current["files"]["artifact.md"] == pasted.replace("\n", "\r\n")
    assert len(writes) == 1 and len(writes[0]["patches"]) == 2


@pytest.mark.parametrize(
    "original,pasted,expected",
    [
        pytest.param("☃\r\n\r🐈", "☃\n\n\n", "☃\r\n\r\r\n", id="new-break"),
        pytest.param("a\rX\nb", "a\n\nb", "a\r\r\nb", id="joined-breaks"),
    ],
)
def test_source_paste_keeps_separate_line_breaks(
    server,  # noqa: F811
    browser,  # noqa: F811
    original,
    pasted,
    expected,
):
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False
    )
    paste_source(page, field, pasted)
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 2 · Saved"
    )
    current = host_call(server, "canvas.source.read", address)
    assert current["files"]["artifact.md"].encode() == expected.encode()
    assert len(writes) == 1
    page.reload()
    stage.get_by_role("button", name="Source", exact=True).click()
    expect(field).to_have_value(pasted)


@pytest.mark.parametrize(
    "original,caret,key,end,text",
    [
        pytest.param("a\rX\nb", 2, "Delete", 3, "\r", id="delete"),
        pytest.param("a\rX\nb", 3, "Backspace", 3, "\r", id="backspace"),
        pytest.param("a\rb", 2, "Enter", 2, "\r\n", id="enter"),
        pytest.param("a\rb", 2, "Control+v", 2, "\r\n", id="paste"),
    ],
)
def test_source_input_keeps_separate_line_breaks(
    server,  # noqa: F811
    browser,  # noqa: F811
    original,
    caret,
    key,
    end,
    text,
):
    page, stage, field, address, writes, _ = open_source_race(
        server, browser, original, False
    )
    md = "artifact.md"
    field.focus()
    if key == "Control+v":
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        page.evaluate("text => navigator.clipboard.writeText(text)", "\n")
    field.evaluate("(el, caret) => el.setSelectionRange(caret,caret)", caret)
    field.press(key)
    expect(field).to_have_value("a\n\nb")
    expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
        "Base revision 2 · Saved"
    )
    current = host_call(server, "canvas.source.read", address)
    assert current["files"][md].encode() == b"a\r\r\nb"
    assert len(writes) == 1 and writes[0]["patches"] == [
        dict(file=md, start_byte=2, end_byte=end, text=text)
    ]
    page.reload()
    stage.get_by_role("button", name="Source", exact=True).click()
    expect(field).to_have_value("a\n\nb")


@pytest.mark.parametrize("at", [2, 3], ids=["delete-x", "delete-y"])
@pytest.mark.parametrize("mode", ["direct", "in-flight", "shared", "comparison"])
def test_source_concurrent_deletions_keep_both_breaks(
    server,  # noqa: F811
    browser,  # noqa: F811
    at,
    mode,
):
    pending = mode != "direct"
    page, stage, field, address, writes, held = open_source_race(
        server, browser, "a\rXY\nb", True
    )
    md = "artifact.md"
    status = stage.locator(".canvas-v5-editor [aria-live]")
    disabled = stage.get_by_role("button", name="Save edits")
    field.focus()
    if pending:
        field.press("Control+End")
        page.keyboard.insert_text("!")
        expect(disabled).to_be_disabled()
    field.evaluate("(el,i)=>el.setSelectionRange(i,i)", at)
    field.press("Delete")
    shared = mode in {"shared", "comparison"}
    if shared:
        field.evaluate("(el) => el.setSelectionRange(0,1)")
        page.keyboard.insert_text("A")
    field.press("Control+End")
    suffix = "!" if pending else ""
    prefix = "A" if shared else "a"
    expect(field).to_have_value(prefix + ("\nX\nb" if at == 3 else "\nY\nb") + suffix)
    expect(disabled).to_be_disabled()
    assert len(held) == 1
    other = 5 - at
    patches = [dict(file=md, start_byte=other, end_byte=other + 1, text="")]
    if shared:
        remote_prefix = "A" if mode == "shared" else "longer"
        patches.insert(0, dict(file=md, start_byte=0, end_byte=1, text=remote_prefix))
    remote = host_call(
        server,
        "canvas.source.edit",
        dict(
            **address,
            base=1,
            request_id=str(uuid4()),
            patches=patches,
        ),
    )
    assert remote["revision"] == 2
    expect(stage).to_have_attribute("data-published-revision", "2")
    upstream, raw = held.pop()
    upstream.send(raw)
    if mode == "comparison":
        stage.get_by_role("button", name="Compare edits").click(timeout=5000)
        dialog = page.get_by_role("dialog", name="Compare edits")
        dialog.get_by_role("button", name="Keep my edit").click()
        dialog.get_by_role("button", name="Apply resolution").click()
    revision = 4 if pending else 3
    expect(status).to_contain_text(f"Base revision {revision} · Saved")
    current = host_call(
        server, "canvas.source.read", dict(**address, changes_since=revision - 1)
    )
    assert current["files"][md] == prefix + "\r\r\nb" + suffix
    assert current["changes"][md] == (
        [[0, 6, "A"], [7, 8, "\r"]] if mode == "comparison" else [[2, 3, "\r"]]
    )
    expect(field).to_have_value(prefix + "\n\nb" + suffix)
    page.reload()
    stage.get_by_role("button", name="Source", exact=True).click()
    expect(field).to_have_value(prefix + "\n\nb" + suffix)
    field.press("Control+End")
    page.keyboard.insert_text("?")
    expect(status).to_contain_text(f"Base revision {revision + 1} · Saved")
    assert (
        host_call(server, "canvas.source.read", address)["files"][md]
        == prefix + "\r\r\nb" + suffix + "?"
    )
    replay = host_call(server, "canvas.source.edit", writes[0])
    assert replay["revision"] == 3
    assert replay["changes"][md] == (
        [[p["start_byte"], p["end_byte"], p["text"]] for p in patches]
        if pending
        else [[2, 3, "\r"]]
    )
