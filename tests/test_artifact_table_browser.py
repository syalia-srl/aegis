# ruff: noqa: F811
"""Generated tables share the normal revision and receipt path."""

import json
import os
from pathlib import Path
import pytest
from playwright.sync_api import expect
from .test_browser import browser, page, server, spawn, turns_done  # noqa: F401
from .test_artifact_autosave_browser import click, replace, tool, create
from .test_artifact_delivery_browser import Interrupt, read_revision

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def table(pg, srv):
    pg.goto(srv.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg)
    args = dict(
        title="Cafe",
        columns=["Product", dict(id="qty", label="Quantity", input="number")],
        rows=[["Tea", 2], ["Coffee", 8]],
        edit=dict(cells=["qty"]),
    )
    pg.fill("#input", "/mcp table_send " + json.dumps(args))
    pg.press("#input", "Enter")
    turns_done(pg, 1)
    result = json.loads(
        pg.locator(".row.prose .md").last.text_content().split("mcp ok: ")[1]
    )
    assert result["revision"] == 1
    return result


def test_table_retry(server, page):
    fault = Interrupt(page, "markdown.send")
    result = table(page, server)
    aid = result["id"]
    sources = {k: Path(v).read_text() for k, v in result["paths"].items()}
    assert "<th>Quantity</th>" in sources["md"] and "<td>2</td>" in sources["md"]
    frame = page.frame_locator(".markdown-run iframe")
    qty = frame.get_by_label("Quantity, row 1")
    expect(qty).to_have_value("2")
    expect(frame.locator(".tbl-cell")).to_have_count(2)
    frame.locator(".tbl-search").fill("Tea")
    expect(frame.locator(".tbl-cell")).to_have_count(1)
    qty.fill("4")
    click(page, "Source")
    status = page.locator(".markdown-stage [role=status]")
    expect(status).to_have_text("Saved r1")
    page.reload()
    expect(qty).to_have_value("4")
    expect(frame.locator(".tbl-search")).to_have_value("Tea")
    expect(page.locator(".row.user")).to_have_count(1)
    got = read_revision(server, page, aid, 1, 2)
    assert {k: got[k] for k in sources} == sources
    click(page, "Source")
    replace(page, "md", sources["md"].replace("Cafe", "Café"))
    replace(page, "css", sources["css"] + "\nh1{color:teal}")
    expect(status).to_have_text("Saved r3")
    page.reload()
    expect(qty).to_have_value("4")
    frame.locator(".tbl-search").fill("")
    frame.locator(".tbl-sort").first.click()
    expect(frame.locator("tbody tr").first).to_contain_text("Coffee")
    frame.get_by_text("Filters", exact=True).click()
    frame.locator(".tbl-filters input").last.fill(">5")
    expect(frame.locator("tbody tr")).to_have_count(1)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    frame.get_by_text("Copy", exact=False).first.click()
    frame.get_by_text("CSV", exact=True).click()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.splitlines() == ["Product,Quantity", "Coffee,8"]
    frame.get_by_text("Filters", exact=True).click()
    frame.locator(".tbl-sort").first.click()
    click(page, "Source")
    expect(page.locator(".cm-content:visible")).to_have_count(1)
    expect(status).to_have_text("Saved r3")
    for width in (1440, 390):
        page.set_viewport_size(dict(width=width, height=950))
        page.reload()
        expect(qty).to_have_value("4")
        page.locator(".acard .view").click()
        expect(page.locator("#viewer .markdown-stage")).to_be_visible()
        expect(qty).to_have_value("4")
        if folder := os.getenv("AEGIS_MD_SHOTS"):
            viewer = page.locator("#viewer")
            viewer.screenshot(path=Path(folder) / f"table-{width}.png")
            click(page, "Rich Edit")
            preview = viewer.locator(".markdown-edit iframe")
            expect(preview).to_have_count(1)
            expect(preview.content_frame.locator("tbody td").nth(1)).to_have_text("2")
            viewer.screenshot(path=Path(folder) / f"rich-{width}.png")
            click(page, "Interactive")
            expect(qty).to_have_value("4")
    click(page, "Send to Agent")
    expect(status).to_contain_text("test interrupted")
    click(page, "Retry")
    expect(status).to_have_text("Accepted")
    turns_done(page, 3)
    assert fault.calls == [fault.calls[0]] * 2
    (receipt,) = fault.receipts
    assert receipt["revision"] == 3
    assert receipt["response"] == dict(
        columns=[
            dict(id="product", label="Product"),
            dict(id="qty", label="Quantity", input="number"),
        ],
        rows=[["Tea", "4"], ["Coffee", "8"]],
    )
    expect(page.locator(".row.user", has_text=f"Markdown {aid}")).to_have_count(1)
    assert not page.errors


def test_source_and_rich(server, page):
    result = table(page, server)
    aid = result["id"]
    source = Path(result["paths"]["md"]).read_text()
    status = page.locator(".markdown-stage [role=status]")
    for n, mode in enumerate(("Source", "Rich Edit"), 2):
        click(page, mode)
        if mode == "Rich Edit":
            page.locator(".markdown-edit iframe").first.locator("..").click()
        field = page.locator(".markdown-edit .cm-content:visible")
        field.focus()
        page.keyboard.press("Control+a")
        page.keyboard.insert_text(source.replace("<td>2</td>", f"<td>{n + 1}</td>"))
        expect(status).to_have_text(f"Saved r{n}")
        assert f"<td>{n + 1}</td>" in read_revision(server, page, aid, n, n)["md"]
    tool(page, "update", 4, id=aid, revision=3)
    tool(page, "close", 5, id=aid)
    assert read_revision(server, page, aid, 4, 6)["closed"]


def test_annotation_and_attachment(server, page):
    aid = create(
        page,
        server,
        "<label>Note on figure A <input></label>",
        "",
        """document.querySelector("input").oninput=e=>aegis.state({response:{anchor:"figure A",note:e.target.value}})""",
    )
    page.frame_locator(".markdown-run iframe").locator("input").fill("Check this")
    page.get_by_label("Attach to next send").set_input_files(
        dict(name="figure.txt", mimeType="text/plain", buffer=b"data")
    )
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("figure.txt")
    click(page, "Send to Agent")
    turns_done(page, 3)
    msg = page.locator(".row.user", has_text=f"Markdown {aid}")
    expect(msg).to_have_count(1)
    for text in ("figure A", "Check this", "figure.txt"):
        expect(msg).to_contain_text(text)
