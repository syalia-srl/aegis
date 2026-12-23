import pytest
from playwright.sync_api import expect
from .test_browser import browser, page, server  # noqa: F401
from .test_artifact_autosave_browser import create, click, replace

pytestmark = [pytest.mark.browser, pytest.mark.slow]

FORM = """# Cafe

<label>Quantity <input id="qty" value="2"></label>
<output></output>"""
STYLE = """body{padding:1em;font:18px system-ui;color:#234849;background:#f5fbf8}
input{font:inherit;width:4em;padding:.35em;border:1px solid #599870;border-radius:6px}"""
PROGRAM = """
const input = document.querySelector("input");
aegis.ready(({state,theme}) => {
  if (!theme) throw Error("missing theme");
  input.value = state?.response?.qty ?? 2;
  input.oninput = () => aegis.state({response:{qty:Number(input.value)}, view:{sort:"qty"}});
  document.body.dataset.ready = "yes";
});
aegis.onState(s => document.querySelector("output").value = String(s?.response?.qty));
"""


def form(pg):
    frame = pg.frame_locator(".markdown-run iframe")
    expect(frame.locator("body")).to_have_attribute("data-ready", "yes")
    return frame.locator("input")


def test_state_versions_and_compatibility(server, page):  # noqa: F811
    create(page, server, FORM, STYLE, PROGRAM)
    field = form(page)
    assert field.evaluate("() => Object.keys(aegis).sort()") == [
        "onState",
        "ready",
        "state",
    ]
    assert page.locator(".markdown-run iframe").evaluate("f=>f.contentDocument===null")
    other = page.context.browser.new_page(storage_state=page.context.storage_state())
    other.goto(page.url)
    stale = form(other)
    field.fill("4")
    expect(page.frame_locator(".markdown-run iframe").locator("output")).to_have_text(
        "4"
    )
    stale.fill("9")
    expect(other.locator(".markdown-conflict")).to_contain_text('"qty": 9')
    other.reload()
    expect(other.locator(".markdown-conflict")).to_contain_text('"qty": 4')
    other.close()
    page.evaluate(
        """() => window.retired=document.querySelector('.markdown-run iframe').contentWindow"""
    )
    click(page, "Source")
    page.evaluate("""() => {
        for (const action of ["ready", "state"]) window.dispatchEvent(new MessageEvent("message", {
          source:window.retired, data:{action,capability:"retired",value:{response:{qty:999}}}
        }));
    }""")
    replace(page, "md", FORM.replace("Cafe", "Café"))
    replace(page, "css", STYLE + "\np{}")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("Saved r3")
    page.reload()
    expect(form(page)).to_have_value("4")
    click(page, "Source")
    replace(page, "md", FORM.replace("qty", "price"))
    click(page, "Interactive")
    expect(form(page)).to_have_id("price")
    expect(form(page)).to_have_value("2")
    page.reload()
    expect(form(page)).to_have_value("2")
    expect(page.locator(".row.user")).to_have_count(2)


def test_compatibility_requires_stable_fields():
    from aegis.markdown_artifacts import compatible

    old = dict(md=FORM, css=STYLE, js=PROGRAM)
    assert compatible(old, old | dict(css="p{}"))
    assert compatible(old, old | dict(md=FORM + "\n\nTrailing text."))
    for changes in (
        dict(md=FORM.replace("Quantity", "Price")),
        dict(js=""),
        dict(md=FORM.replace("qty", "price")),
        dict(md=FORM.replace("<input", '<input type="number"')),
        dict(md=FORM.replace("#", "##")),
    ):
        assert not compatible(old, old | changes)
