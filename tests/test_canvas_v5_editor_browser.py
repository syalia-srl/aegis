"""Exact authored edits in the installed Canvas host, at desktop and phone widths."""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_browser import browser, server, spawn, turns_done  # noqa: F401
from .test_canvas_document_browser import capture, host_call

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
    "document.querySelector('#guest').onclick = () => {\r\n"
    "  document.querySelector('#result').textContent = 'Generated 🐈';\r\n"
    "};\r\n"
)


def contrast(locator):
    foreground, background = locator.evaluate(
        """element => {
          const style = getComputedStyle(element);
          return [style.color, style.backgroundColor];
        }"""
    )

    def luminance(rgb):
        assert rgb.startswith("rgb("), rgb
        channels = [int(value) / 255 for value in rgb[4:-1].split(", ")]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

    dark, light = sorted(map(luminance, (foreground, background)))
    ratio = (light + 0.05) / (dark + 0.05)
    print(f"{locator}: {foreground} on {background}, {ratio:.2f}:1")
    return ratio


@pytest.mark.parametrize(
    ("mobile", "theme"),
    [
        pytest.param(False, "ink", id="desktop"),
        pytest.param(True, "ink", id="phone"),
        pytest.param(False, "logbook", id="desktop-logbook"),
        pytest.param(True, "logbook", id="phone-logbook"),
        pytest.param(False, "cobalt", id="desktop-cobalt"),
        pytest.param(True, "cobalt", id="phone-cobalt"),
    ],
)
def test_person_edits_exact_sources_and_reopens(
    server,  # noqa: F811
    browser,  # noqa: F811
    mobile,
    theme,
    request,
):
    name = f"{'phone' if mobile else 'desktop'}-{theme}"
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

    def read():
        return host_call(
            server, "canvas.source_read", {"log_id": lid, "artifact_id": aid}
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
        click(control("Save edits"))
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text("Saved")

    expect(control("Interact")).to_have_attribute("aria-pressed", "true")
    guest = stage.frame_locator("[data-canvas-frame]")

    def first_gesture():
        stage.locator("[data-canvas-frame]").evaluate(
            "frame => frame.scrollIntoView({block: 'center'})"
        )
        if mobile:
            guest.locator("#guest").tap()
        else:
            guest.locator("#guest").click()
        expect(guest.locator("#result")).to_have_text("Generated 🐈")

    first_gesture()
    shot("interact")
    assert_bytes(read()["files"], expected)

    click(control("Edit"))
    expect(stage.locator("[data-canvas-frame]")).to_be_hidden()
    edit = stage.frame_locator("[data-canvas-editor]")
    paragraph = edit.locator("p:not(:has(button))").first
    caption = edit.locator("figcaption")
    expect(caption).to_have_css("color", "rgb(20, 90, 50)")
    expect(edit.locator("#result")).to_be_empty()
    expect(edit.locator("script")).to_have_count(0)
    expect(edit.locator("img")).not_to_have_attribute("src", "/unused-image")
    heading = edit.get_by_role("heading", name="Café 🐈")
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
        picker.select_option(file)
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
    click(picker)
    page.keyboard.press("Home")
    page.keyboard.press("Enter")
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
    if not mobile:
        click(control("Source"))
        stage.get_by_role("combobox", name="Source file").select_option("artifact.css")
        css = stage.get_by_role("textbox", name="artifact.css", exact=True)
        css.press("Control+Home")
        page.keyboard.press("Delete")
        page.keyboard.insert_text("L")
        base = read()["revision"]
        external = host_call(
            server,
            "canvas.source_edit",
            {
                "log_id": lid,
                "artifact_id": aid,
                "request_id": str(uuid4()),
                "base": base,
                "patches": [
                    {
                        "file": "artifact.css",
                        "start_byte": 0,
                        "end_byte": 1,
                        "text": "R",
                    }
                ],
            },
        )
        assert external["status"] == "ok"
        expect(control("Source")).to_have_attribute("aria-pressed", "true")
        click(control("Save edits"))
        expect(stage.locator(".canvas-v5-editor [aria-live]")).to_contain_text(
            "Edit rejected"
        )
        assert css.input_value().startswith("L* exact")
        click(control("Edit"))
        click(control("Source"))
        assert css.input_value().startswith("L* exact")
        expected["artifact.css"] = "R" + expected["artifact.css"][1:]
        assert_bytes(read()["files"], expected)
        capture(page, "editor-desktop-rejected")
    assert page.locator(".row.prose .md").count() == replies
    assert not outside
