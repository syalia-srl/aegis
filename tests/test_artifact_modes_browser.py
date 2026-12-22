"""Drive the standalone demo and compare every saved file after each step."""

import os
from pathlib import Path

import pytest

from .test_artifact_preview_browser import origin  # noqa: F401
from .test_browser import browser  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]

URL = "/scripts/demo/markdown-artifact.html"
STORAGE = "aegis.markdownArtifact.demo"


def select(page, start, end=None):
    page.evaluate(
        """async ([anchor,head])=>{
      const {EditorView} = await import('/src/aegis/client/vendor/codemirror/core.mjs');
      const view = EditorView.findFromDOM(document.querySelector('#edit .cm-editor:not([hidden])'));
      view.focus();
      view.dispatch({selection:{anchor, head:head??anchor}, scrollIntoView:true});
    }""",
        [start, end],
    )


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("touch", [True, False])
def test_modes(browser, origin, width, touch):  # noqa: F811
    page = browser.new_page(viewport={"width": width, "height": 900}, has_touch=touch)
    page.set_default_timeout(4000)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(origin + URL)
    page.wait_for_selector("#run iframe")
    key = page.keyboard.press
    frame = page.frame_locator("#run iframe")

    def press(locator):
        if touch:
            locator.tap()
        else:
            locator.focus()
            key("Enter")

    def save():
        press(page.locator("#save"))
        return page.evaluate("k=>JSON.parse(localStorage[k])", STORAGE)

    files = save()
    md = files["md"]
    table = md[md.index("<table>") : md.index("</table>") + 8]

    def check():
        assert save() == files
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    def mode(label):
        press(page.get_by_role("button", name=label, exact=True))
        check()

    def replace(name, old, new):
        start = files[name].index(old)
        select(page, start, start + len(old))
        page.keyboard.insert_text(new)
        files[name] = files[name].replace(old, new, 1)
        check()

    def shot(mode):
        if touch and (folder := os.getenv("ARTIFACT_SHOTS")):
            page.screenshot(path=Path(folder) / f"{mode}-{width}.png")

    assert (
        frame.locator("td").first.evaluate("e=>getComputedStyle(e).paddingLeft")
        == "16px"
    )
    press(frame.locator("#add"))
    assert frame.locator("meter").evaluate("e=>e.value") == 8
    assert frame.locator("body").evaluate("()=>window.origin") == "null"
    check()
    shot("interactive")
    mode("Rich Edit")
    block = page.locator(".art-html").first
    block.locator("iframe").wait_for()
    assert page.frame_locator(".art-html iframe").first.locator("td").first.is_visible()
    for i, selector in enumerate(["table", "#add", "#chart"]):
        fragment = page.frame_locator(".art-html iframe").nth(i)
        assert fragment.locator(selector).evaluate(
            "e=>e.getBoundingClientRect().bottom <= innerHeight"
        ), selector
    shot("rich")
    for _ in range(5):
        mode("Source")
        mode("Rich Edit")
    replace("md", "waterline.", "waterline. Before")
    replace("md", "The next", "After. The next")
    if touch:
        block.tap()
    else:
        select(page, files["md"].index(table) - 1)
        key("ArrowRight")
    assert page.locator(".cm-content:visible").evaluate("e=>e===document.activeElement")
    assert "<table>" in page.locator(".cm-content:visible").inner_text()
    shot("entry")
    check()
    replace("md", "<table>", "<table")
    select(page, 0)
    assert "<table" in page.locator(".cm-content:visible").inner_text()
    replace("md", "<table", "<table>")
    replace("md", "<td>2", "<td>9")
    select(page, 0)
    assert (
        page.frame_locator(".art-html iframe").first.locator("td").nth(1).inner_text()
        == "9"
    )
    check()
    table = table.replace(">2<", ">9<")
    start = files["md"].index(table)
    before = files["md"]
    select(page, start, start + len(table))
    key("Control+x")
    files["md"] = before.replace(table, "")
    check()
    select(page, 0)
    key("Control+v")
    page.wait_for_function(
        "document.querySelector('.cm-content').innerText.includes('<table>')"
    )
    files["md"] = table + files["md"]
    check()
    for expected in [before.replace(table, ""), before]:
        page.locator(".cm-content:visible").focus()
        key("Control+z")
        files["md"] = expected
        check()
    mode("Source")
    shot("source")
    details = "<details><summary>More</summary>Birds</details>"
    replace("md", table, details)
    mode("Rich Edit")
    select(page, 0)
    if touch:
        block.tap()
    else:
        select(page, files["md"].index(details) - 1)
        key("ArrowRight")
    assert details in page.locator(".cm-content:visible").inner_text()
    check()
    replace("md", "Birds", "Herons")
    select(page, 0)
    assert (
        page.frame_locator(".art-html iframe").first.locator("summary").inner_text()
        == "More"
    )
    mode("Source")
    mode("artifact.css")
    replace("css", "16px", "19px")
    mode("artifact.js")
    replace("js", "meter.value++;", "meter.value += 3;")
    mode("Interactive")
    press(frame.locator("#add"))
    assert frame.locator("meter").evaluate("e=>e.value") == 10
    check()
    page.reload()
    page.wait_for_selector("#run iframe")
    assert frame.locator("meter").evaluate("e=>e.value") == 7
    check()
    mode("Source")
    mode("artifact.js")
    replace("js", "const meter", "throw Error('test'); const meter")
    mode("Interactive")
    frame.locator("#add").wait_for()
    mode("Rich Edit")
    replace("md", "Herons", "Birds")


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("touch", [True, False])
def test_mixed_html(browser, origin, width, touch):  # noqa: F811
    page = browser.new_page(viewport={"width": width, "height": 900}, has_touch=touch)
    page.set_default_timeout(4000)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    nested = "<div>\n\n<div>Nested</div>\n\n</div>"
    inline = "<b>Inline</b>"
    literal = "<i>literal</i>"
    md = f"Start\n\n{nested}\n\nLeft {inline} right\n\n```html\n{literal}\n```\n"
    files = {"md": md, "css": "p {}\r\n", "js": "// hello\r\n// end\n"}
    page.goto(origin)
    page.evaluate(
        "([key,f])=>localStorage.setItem(key,JSON.stringify(f))", [STORAGE, files]
    )
    page.goto(origin + URL)
    page.wait_for_selector("#run iframe")
    rich = page.locator("[data-mode=rich]")
    rich.tap() if touch else rich.click()
    content = page.locator(".cm-content:visible")
    key = page.keyboard.press

    def check(expected):
        page.locator("#save").click()
        assert page.evaluate("k=>JSON.parse(localStorage[k])", STORAGE) == {
            **files,
            "md": expected,
        }

    check(md)
    for i, html in enumerate([nested, inline, literal]):
        select(page, 0)
        assert page.locator(".art-html").count() == 2
        text = content.inner_text()
        assert all(t in text for t in ["Left", "right", literal])
        start = md.index(html)
        if i < 2:
            if touch:
                page.locator(".art-html").nth(i).tap()
            else:
                select(page, start - 1)
                key("ArrowRight")
            assert html.splitlines()[0] in content.inner_text()
            check(md)
        select(page, start, start + len(html))
        key("Control+x")
        cut = md.replace(html, "")
        check(cut)
        select(page, 0)
        key("Control+v")
        page.wait_for_function(
            "() => document.querySelector('.cm-content').innerText.startsWith('<')"
        )
        check(html + cut)
        for expected in [cut, md]:
            content.focus()
            key("Control+z")
            check(expected)


def test_pending_composition(browser, origin):  # noqa: F811
    page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
    page.set_default_timeout(3000)
    page.goto(os.environ.get("ARTIFACT_ORIGIN", origin) + URL)
    page.wait_for_selector("#run iframe")
    page.locator("#save").tap()
    old = page.evaluate("k=>JSON.parse(localStorage[k])", STORAGE)
    page.locator("[data-mode=rich]").tap()
    page.locator(".art-html").first.tap()
    ime = page.context.new_cdp_session(page)
    ime.send(
        "Input.imeSetComposition", {"text": "e", "selectionStart": 1, "selectionEnd": 1}
    )
    page.evaluate("document.querySelector('[data-mode=source]').click()")
    ime.send("Input.insertText", {"text": "é"})
    page.wait_for_selector("[data-file=md]")
    page.locator("#save").tap()
    new = page.evaluate("k=>JSON.parse(localStorage[k])", STORAGE)
    assert new == dict(old, md=old["md"].replace("<table>", "é<table>"))
