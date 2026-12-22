"""Rich Edit on a static origin, without an agent or Aegis server."""

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from .test_browser import browser  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]


@pytest.fixture
def origin():
    with ThreadingHTTPServer(("127.0.0.1", 0), SimpleHTTPRequestHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


TABLE = "<table><tr><td>2</td></tr></table>"
DOC = f"""# Report

- **Total** *today* [notes](#notes) `qty`

![Plot](plot.png)

Before
{TABLE}
After
"""


def mount(page, origin, doc):
    page.set_default_timeout(3000)
    page.goto(origin)
    page.evaluate(
        """async md => {
      document.body.replaceChildren();
      const {artifactEditor} = await import('/src/aegis/client/js/artifact-editor.js');
      const {livePreview} = await import('/src/aegis/client/js/artifact-preview.js');
      window.editor = await artifactEditor(document.body, {md});
      window.view = editor.show("md", livePreview("td{color: red}"));
      view.dispatch({selection:{anchor:md.length}});
      view.focus();
    }""",
        doc,
    )


def caret(page, offset):
    page.evaluate("anchor => view.dispatch({selection:{anchor}})", offset)


def test_preview(browser, origin):  # noqa: F811
    page = browser.new_page(has_touch=True)
    mount(page, origin, DOC)
    content = page.locator(".cm-content")
    visible = content.inner_text()
    assert "Report" in visible and "#" not in visible
    assert "Total" in visible and "*" not in visible
    for selector in ("strong", "em", "code", "link", "bullet"):
        assert content.locator(".art-" + selector).is_visible()
    assert content.locator("img[alt=Plot]").is_visible()
    for word, span in [
        ("Total", "**Total**"),
        ("notes", "[notes](#notes)"),
        ("Plot", "![Plot](plot.png)"),
        ("#", "# Report"),
        ("-", "- Total"),
    ]:
        caret(page, DOC.index(word) + 1)
        assert span in content.inner_text()
    start = DOC.index(TABLE)
    end = start + len(TABLE)
    block = page.locator(".art-html")
    for action in (block.tap, block.click):
        caret(page, 0)
        action()
        assert TABLE in content.inner_text()
        assert page.evaluate("view.hasFocus")
    for key, pos, target in [
        ("ArrowRight", start - 1, start),
        ("ArrowLeft", end + 1, end),
        ("ArrowDown", start - 2, start),
        ("ArrowUp", end + 2, end),
    ]:
        caret(page, pos)
        page.keyboard.press(key)
        assert page.evaluate("view.state.selection.main.head") == target
        assert TABLE in content.inner_text()
    caret(page, start - 1)
    page.keyboard.press("Shift+ArrowDown")
    assert page.evaluate("view.state.selection.main.anchor") == start - 1
    assert TABLE in content.inner_text()
    caret(page, DOC.index("2"))
    page.keyboard.type("1")
    caret(page, 0)
    cell = page.frame_locator(".art-html iframe").locator("td")
    assert cell.inner_text() == "12"
    assert cell.evaluate("e=>getComputedStyle(e).color") == "rgb(255, 0, 0)"
    assert page.evaluate("editor.files().md") == DOC.replace("2", "12")
    page.keyboard.press("Control+z")
    assert page.evaluate("editor.files().md") == DOC


def test_selection_and_composition(browser, origin):  # noqa: F811
    page = browser.new_page()
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    doc = "One\n" + TABLE + "\nTwo\n"
    mount(page, origin, doc)
    page.evaluate(
        """() => view.dispatch({selection:{anchor:2, head:view.state.doc.length-2}})"""
    )
    assert TABLE in page.locator(".cm-content").inner_text()
    page.keyboard.press("Control+x")
    page.wait_for_function("editor.files().md === 'Ono\\n'")
    caret(page, 0)
    page.keyboard.press("Control+v")
    page.wait_for_function("s=>editor.files().md === s", arg=doc[2:-2] + "Ono\n")
    for expected in ["Ono\n", doc]:
        page.keyboard.press("Control+z")
        assert page.evaluate("editor.files().md") == expected
    caret(page, doc.index("2"))
    session = page.context.new_cdp_session(page)
    session.send(
        "Input.imeSetComposition",
        {"text": "に", "selectionStart": 1, "selectionEnd": 1},
    )
    session.send("Input.insertText", {"text": "日"})
    page.wait_for_function("s=>editor.files().md === s", arg=doc.replace("2", "日2"))
    caret(page, 0)
    assert page.frame_locator(".art-html iframe").locator("td").inner_text() == "日2"


def test_inert_html(browser, origin):  # noqa: F811
    page = browser.new_page()
    doc = """Before <b>inline</b> after

<div><script>parent.ran=true</script><button>OK</button></div>

```html
<div>literal</div>
```
"""
    mount(page, origin, doc)
    assert page.locator(".art-html").count() == 2
    assert page.frame_locator("div.art-html iframe").locator("button").is_visible()
    assert not page.evaluate("window.ran")
    text = page.locator(".cm-content").inner_text()
    assert all(t in text for t in ["Before", "after", "<div>literal</div>"])
    assert page.evaluate("editor.files().md") == doc


@pytest.mark.parametrize(
    ("doc", "prose", "tag", "value"),
    [
        (TABLE + "\nAfter\n" + TABLE + "\n\nend", "After", "td", "2"),
        ("<div>one</div> after <b>two</b>\n\nend", "after", "b", "two"),
    ],
)
def test_html_after_prose(browser, origin, doc, prose, tag, value):  # noqa: F811
    page = browser.new_page(has_touch=True)
    mount(page, origin, doc)
    previews = page.locator(".art-html")
    assert previews.count() == 2
    assert prose in page.locator(".cm-content").inner_text()
    second = page.frame_locator(".art-html iframe").nth(1).locator(tag)
    assert second.inner_text() == value
    previews.nth(1).tap()
    assert page.evaluate("view.state.selection.main.head") == doc.rindex(
        "<table>" if tag == "td" else "<b>"
    )
    caret(page, doc.rindex(value))
    page.keyboard.type("X")
    caret(page, len(doc) + 1)
    assert second.inner_text() == "X" + value
    assert (
        page.evaluate("editor.files().md")
        == doc[: doc.rindex(value)] + "X" + doc[doc.rindex(value) :]
    )
    page.keyboard.press("Control+z")
    assert page.evaluate("editor.files().md") == doc


@pytest.mark.parametrize(
    ("body", "value"),
    [
        ("> <div>\n> abc\n> </div>", "abc"),
        ("> > <div>\n> > > **literal**\n> > </div>", "> **literal**"),
        ("> <div>\n> <table>\n> <tr><td>2</td></tr>\n> </table>\n> </div>", "2"),
    ],
)
def test_multiline_quote(browser, origin, body, value):  # noqa: F811
    doc = body + "\n\nend"
    page = browser.new_page()
    mount(page, origin, doc)
    fragment = page.frame_locator(".art-html iframe").locator("body")
    assert fragment.inner_text().strip() == value
    page.locator(".art-html").click()
    assert page.evaluate("view.state.selection.main.head") == doc.index("<div>")
    assert page.evaluate("editor.files().md") == doc
    caret(page, doc.index(value))
    page.keyboard.type("X")
    caret(page, len(doc) + 1)
    assert fragment.inner_text().strip() == "X" + value
    assert page.evaluate("editor.files().md") == doc.replace(value, "X" + value)
    page.keyboard.press("Control+z")
    assert page.evaluate("editor.files().md") == doc
