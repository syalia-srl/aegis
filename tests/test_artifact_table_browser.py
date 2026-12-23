# ruff: noqa: F811
"""Generated tables share the normal revision and receipt path."""

import json
import os
import sqlite3
from contextlib import closing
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


def edit_grid(pg, srv, mode, change):
    result = table(pg, srv)
    expect(
        pg.frame_locator(".markdown-run iframe").get_by_label("Quantity, row 1")
    ).to_have_value("2")
    click(pg, mode)
    original = Path(result["paths"]["md"]).read_text()
    source = change(original)
    if mode == "Source":
        replace(pg, "md", source)
    else:
        pg.locator(".markdown-edit iframe").locator("..").click()
        pg.locator(".markdown-edit .cm-content:visible").focus()
        pg.keyboard.press("Control+a")
        pg.keyboard.insert_text(source)
    expect(pg.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
    expect(pg.locator(".markdown-decision")).to_have_count(0)
    return original


@pytest.mark.parametrize("mode", ["Source", "Rich Edit"])
def test_switch_with_save_pending(server, page, mode):
    from .test_markdown_conflicts_browser import Hold

    wire = Hold(page)
    result = table(page, server)
    frame = page.frame_locator(".markdown-run iframe")
    qty = frame.get_by_label("Quantity, row 1")
    expect(qty).to_have_value("2")
    qty.fill("6")
    frame.get_by_label("Quantity, row 2").fill("9")
    click(page, mode)
    wire.op = "markdown.save"
    source = Path(result["paths"]["md"]).read_text().replace("<td>2</td>", "<td>3</td>")
    if mode == "Rich Edit":
        page.locator(".markdown-edit iframe").locator("..").click()
        page.locator(".markdown-edit .cm-content:visible").focus()
        page.keyboard.press("Control+a")
        page.keyboard.insert_text(source)
    else:
        replace(page, "md", source)
    click(page, "Interactive")
    wire.resume()
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
    expect(page.locator(".markdown-decision")).to_have_count(0)
    expect(qty).to_have_value("3")
    expect(frame.get_by_label("Quantity, row 2")).to_have_value("9")
    if mode == "Rich Edit" and (folder := os.getenv("AEGIS_MD_SHOTS")):
        for width in (1440, 390):
            page.set_viewport_size(dict(width=width, height=920))
            page.locator(".markdown-stage").screenshot(
                path=Path(folder) / f"sync-{width}.png"
            )
    page.reload()
    expect(qty).to_have_value("3")
    expect(page.locator(".row.user")).to_have_count(1)
    check_grid_send(page, server, coffee="9")


def check_grid_send(pg, srv, qty="3", label="Quantity", coffee="8"):
    click(pg, "Send to Agent")
    expect(pg.locator(".markdown-stage [role=status]")).to_have_text("Accepted")
    verify_grid_delivery(pg, srv, qty, label, coffee)


def verify_grid_delivery(pg, srv, qty, label, coffee):
    turns_done(pg, 2)
    msg = pg.locator(".row.user", has_text="Markdown art-")
    expect(msg).to_have_count(1)
    expected = dict(
        columns=[
            dict(id="product", label="Product"),
            dict(id="qty", label=label, input="number"),
        ],
        rows=[["Tea", qty], ["Coffee", coffee]],
    )
    changes = []
    if label != "Quantity":
        changes.append(dict(path=["columns", 1, "label"], value=label))
    for n, (old, value) in enumerate([("2", qty), ("8", coffee)]):
        if old != value:
            changes.append(dict(path=["rows", n, 1], value=value))
    (prompts,) = (srv.root / "fake-home").glob("*.prompts")
    delivered = [json.loads(line) for line in prompts.read_text().splitlines()]
    assert len(delivered) == 2
    for text in (msg.inner_text(), delivered[-1]):
        assert "Response: " not in text
        if changes:
            assert (
                json.loads(
                    text.split("Response changes (original paths, zero-based): ")[1]
                )
                == changes
            )
        else:
            assert "No changes." in text
    (path,) = (srv.root / ".aegis/state/markdown").glob("*/receipts.db")
    with closing(sqlite3.connect(path)) as db:
        (receipt,) = db.execute("SELECT receipt FROM sends WHERE accepted=1").fetchall()
    assert json.loads(receipt[0])["response"] == expected


@pytest.mark.parametrize("mode", ["Source", "Rich Edit"])
def test_send_after_save_without_interactive(server, page, mode):
    edit_grid(page, server, mode, lambda s: s.replace("<td>2</td>", "<td>3</td>"))
    check_grid_send(page, server)


def test_other_tables_and_fenced_grid(server, page):
    extra = "<table><tr><th>Note</th></tr><tr><td>Other</td></tr></table>\n\n"
    edit_grid(
        page,
        server,
        "Source",
        lambda s: (
            extra
            + "\n```html\n"
            + s
            + "\n```\n\n"
            + s.replace("<td>2</td>", "<td>3</td>")
            + extra
        ),
    )
    click(page, "Interactive")
    qty = page.frame_locator(".markdown-run iframe").get_by_label("Quantity, row 1")
    expect(qty).to_have_value("3")
    qty.fill("4")
    check_grid_send(page, server, "4")


def test_source_header_and_receipt(server, page):
    edit_grid(page, server, "Source", lambda s: s.replace(">Quantity<", ">Units<"))
    click(page, "Interactive")
    frame = page.frame_locator(".markdown-run iframe")
    expect(frame.locator("thead")).to_contain_text("Units")
    expect(frame.get_by_label("Units, row 1")).to_have_value("2")
    check_grid_send(page, server, "2", "Units")


def test_invalid_grid_recovery(server, page):
    original = edit_grid(page, server, "Source", lambda s: s.replace("<td>2</td>", ""))
    click(page, "Interactive")
    expect(page.frame_locator(".markdown-run iframe").locator("body")).to_contain_text(
        "Source"
    )
    click(page, "Send to Agent")
    expect(page.locator(".markdown-stage [role=status]")).to_contain_text("Source")
    expect(page.locator(".row.user")).to_have_count(1)
    click(page, "Discard send")
    click(page, "Source")
    replace(page, "md", original)
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r3")
    check_grid_send(page, server, "2")


def test_open_legacy_pending_grid(server, page):
    result = table(page, server)
    frame = page.frame_locator(".markdown-run iframe")
    frame.get_by_label("Quantity, row 2").fill("9")
    click(page, "Source")
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r1")
    (path,) = (server.root / ".aegis/state/markdown").glob(f"*/{result['id']}.db")
    with closing(sqlite3.connect(path)) as db, db:
        md, css, js = db.execute("SELECT md,css,js FROM sources").fetchone()
        # A previous build stored the program in the source snapshot.
        js += "\n// legacy grid"
        db.execute("UPDATE sources SET js=?", (js,))
        for revision in (2, 3):
            md = md.replace("<td>2</td>", "<td>3</td>") + "\nMore prose\n"
            db.execute(
                "INSERT INTO sources VALUES (?,?,?,?, 'person')",
                (revision, md, css, js),
            )
            db.execute(
                "INSERT INTO interactions (revision,value,review) SELECT ?,value,1 FROM interactions ORDER BY version DESC LIMIT 1",
                (revision,),
            )
        history = db.execute("SELECT * FROM interactions").fetchall()
    page.reload()
    expect(frame.get_by_label("Quantity, row 1")).to_have_value("3")
    expect(frame.get_by_label("Quantity, row 2")).to_have_value("9")
    page.reload()
    expect(frame.get_by_label("Quantity, row 1")).to_have_value("3")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM interactions").fetchall()[:-1] == history
        assert db.execute("SELECT DISTINCT js FROM sources").fetchall() == [(js,)]
    check_grid_send(page, server, coffee="9")


@pytest.mark.parametrize("partial", ["", "<td>-</td>"])
def test_repair_after_partial_autosave(server, page, partial):
    result = table(page, server)
    source = Path(result["paths"]["md"]).read_text()
    frame = page.frame_locator(".markdown-run iframe")
    tea = frame.get_by_label("Quantity, row 1")
    coffee = frame.get_by_label("Quantity, row 2")
    tea.fill("6")
    coffee.fill("9")
    frame.locator(".tbl-search").fill("e")
    status = page.locator(".markdown-stage [role=status]")

    def rich_save(cell, revision):
        click(page, "Rich Edit")
        page.locator(".markdown-edit iframe").locator("..").click()
        page.locator(".markdown-edit .cm-content:visible").focus()
        page.keyboard.press("Control+a")
        page.keyboard.insert_text(source.replace("<td>2</td>", cell))
        expect(status).to_have_text(f"Saved r{revision}")

    rich_save(partial, 2)
    page.reload()
    if partial:
        expect(tea).to_have_value("-")
        expect(coffee).to_have_value("8")
    else:
        expect(frame.locator("body")).to_contain_text("Source")
    click(page, "Send to Agent")
    expect(status).to_contain_text("Source")
    click(page, "Discard send")
    rich_save("<td>3</td>", 3)
    click(page, "Interactive")
    expect(page.locator(".markdown-decision")).to_have_count(0)
    expect(tea).to_have_value("3")
    expect(coffee).to_have_value("9")
    expect(frame.locator(".tbl-search")).to_have_value("e")
    if not partial and (folder := os.getenv("AEGIS_MD_SHOTS")):
        for width in (1440, 390):
            page.set_viewport_size(dict(width=width, height=920))
            page.locator(".markdown-stage").screenshot(
                path=Path(folder) / f"repair-{width}.png", animations="disabled"
            )
    expect(page.locator(".row.user")).to_have_count(1)
    check_grid_send(page, server, coffee="9")


@pytest.mark.parametrize("partial", [False, True])
def test_send_during_grid_save(server, page, partial):
    from .test_markdown_conflicts_browser import Hold

    wire = Hold(page)
    result = table(page, server)
    source = Path(result["paths"]["md"]).read_text()
    frame = page.frame_locator(".markdown-run iframe")
    frame.get_by_label("Quantity, row 2").fill("9")
    click(page, "Rich Edit")
    status = page.locator(".markdown-stage [role=status]")
    expect(status).to_have_text("Saved r1")
    wire.op = "markdown.save"
    page.locator(".markdown-edit iframe").locator("..").click()

    def edit(n):
        page.locator(".markdown-edit .cm-content:visible").focus()
        page.keyboard.press("Control+a")
        page.keyboard.insert_text(source.replace("<td>2</td>", f"<td>{n}</td>"))

    if partial:
        edit("-")
        expect(status).to_have_text("Saving…")
    edit(3)
    expect(status).to_have_text("Saving…")
    click(page, "Send to Agent")
    nonce = page.evaluate("""() => Object.values(sessionStorage)
        .filter(v => v.includes('"nonce"')).map(v => JSON.parse(v))
        .find(v => v.pending).pending.find(p => p.nonce).nonce""")
    edit(5)
    wire.resume()
    revision = 3 if partial else 2
    expect(status).to_have_text(f"Saved r{revision + 1}")
    verify_grid_delivery(page, server, "3", "Quantity", "9")
    (sent,) = [m["params"] for m in wire.calls if m["op"] == "markdown.send"]
    assert sent["nonce"] == nonce and sent["revision"] == revision
    click(page, "Interactive")
    expect(frame.get_by_label("Quantity, row 1")).to_have_value("5")


def test_grid_send_cannot_follow_conflict(server, page):
    from .test_markdown_conflicts_browser import Hold

    wire = Hold(page)
    result = table(page, server)
    source = Path(result["paths"]["md"]).read_text()
    frame = page.frame_locator(".markdown-run iframe")
    frame.get_by_label("Quantity, row 2").fill("9")
    click(page, "Source")
    status = page.locator(".markdown-stage [role=status]")
    expect(status).to_have_text("Saved r1")
    wire.op = "markdown.save"
    replace(page, "md", source.replace(">2<", ">3<"))
    click(page, "Send to Agent")
    Path(result["paths"]["css"]).write_text("p{}")
    tool(page, "update", 2, id=result["id"], revision=1)
    wire.resume()
    expect(page.locator(".markdown-conflict")).to_be_visible()
    click(page, "Keep mine")
    expect(status).to_contain_text("Content changed")
    page.reload()
    expect(status).to_contain_text("Content changed")
    assert not any(m["op"] == "markdown.send" for m in wire.calls)


def test_only_changes_reach_agent(server, page):
    result = table(page, server)
    source = Path(result["paths"]["md"]).read_text()
    click(page, "Source")
    replace(page, "md", source.replace("# Cafe", "# Cafe today") + "here")
    status = page.locator(".markdown-stage [role=status]")
    expect(status).to_have_text("Saved r2")
    click(page, "Send to Agent")
    turns_done(page, 2)
    (log,) = (server.root / "fake-home").glob("*.prompts")
    first = json.loads(log.read_text().splitlines()[-1])
    assert " today" in first and "here" in first
    assert not any(
        word in first
        for word in ("Coffee", "Tea", "Quantity", "Response", "artifact_read")
    )
    if folder := os.getenv("AEGIS_MD_SHOTS"):
        for width in (1440, 390):
            page.set_viewport_size(dict(width=width, height=920))
            page.locator(".row.user", has_text="Markdown art-").screenshot(
                path=Path(folder) / f"changes-{width}.png"
            )
    click(page, "Interactive")
    frame = page.frame_locator(".markdown-run iframe")
    frame.get_by_label("Quantity, row 1").fill("4")
    click(page, "Send to Agent")
    turns_done(page, 3)
    frame.get_by_label("Quantity, row 2").fill("9")
    click(page, "Send to Agent")
    turns_done(page, 4)
    _, _, second, third = map(json.loads, log.read_text().splitlines())
    for i, (text, value) in enumerate([(second, "4"), (third, "9")]):
        assert "artifact.md" not in text and "Coffee" not in text
        assert json.loads(
            text.split("Response changes (original paths, zero-based): ")[1]
        ) == [dict(path=["rows", i, 1], value=value)]


@pytest.mark.parametrize("remove_column", [False, True])
def test_structural_changes_without_resending_survivors(server, page, remove_column):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    args = dict(
        title="Cafe",
        columns=["Product", "Qty"],
        rows=[[f"Product {i:04d}", str(i)] for i in range(100)],
        edit=dict(cells=True, add_rows=True, remove_rows=True, remove_columns=True),
    )
    page.fill("#input", "/mcp table_send " + json.dumps(args))
    page.press("#input", "Enter")
    turns_done(page, 1)
    frame = page.frame_locator(".markdown-run iframe")
    if remove_column:
        frame.get_by_title("Remove row 100", exact=True).click()
        frame.get_by_title("Remove column Qty", exact=True).click()
        expected = [
            dict(path=["columns"], splice=[1, 1, []]),
            dict(path=["rows"], splice=[99, 1, []]),
        ]
    else:
        frame.get_by_title("Remove row 1", exact=True).click()
        frame.get_by_text("+ Row", exact=True).click()
        frame.get_by_label("Product, row 100", exact=True).fill("New")
        expected = [
            dict(path=["rows"], splice=[0, 1, []]),
            dict(path=["rows"], splice=[100, 0, [["New", ""]]]),
        ]
    click(page, "Send to Agent")
    turns_done(page, 2)
    (log,) = (server.root / "fake-home").glob("*.prompts")
    text = json.loads(log.read_text().splitlines()[-1])
    assert "Product " not in text
    assert len(text.encode()) < 400
    assert (
        json.loads(text.split("Response changes (original paths, zero-based): ")[1])
        == expected
    )


@pytest.mark.parametrize("structural", [False, True])
def test_swap_qty(server, page, structural):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    args = dict(
        title="Cafe",
        columns=["Qty", "Product"],
        rows=[["2", "Tea"], ["8", "Coffee"]],
        edit=dict(cells=["qty"], add_rows=structural, remove_rows=structural),
    )
    page.fill("#input", "/mcp table_send " + json.dumps(args))
    page.press("#input", "Enter")
    turns_done(page, 1)
    frame = page.frame_locator(".markdown-run iframe")
    frame.get_by_label("Qty, row 1", exact=True).fill("8", timeout=4000)
    frame.get_by_label("Qty, row 2", exact=True).fill("2", timeout=4000)
    click(page, "Send to Agent")
    turns_done(page, 2)
    (log,) = (server.root / "fake-home").glob("*.prompts")
    text = json.loads(log.read_text().splitlines()[-1])
    assert "Tea" not in text and "Coffee" not in text
    assert json.loads(text.split("zero-based): ")[-1]) == [
        dict(path=["rows", 0, 0], value="8"),
        dict(path=["rows", 1, 0], value="2"),
    ]


@pytest.mark.parametrize("mode", ["Source", "Rich Edit"])
def test_source_rows(server, page, mode):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    args = dict(
        title="Cafe",
        columns=["Product", "Qty"],
        rows=[[f"Product {i:04d}", str(i)] for i in range(100)],
        edit=dict(cells=["qty"]),
    )
    page.fill("#input", "/mcp table_send " + json.dumps(args))
    page.press("#input", "Enter")
    turns_done(page, 1)
    result = json.loads(
        page.locator(".row.prose .md").last.text_content().split("mcp ok: ")[1]
    )
    old = Path(result["paths"]["md"]).read_text()
    new = old.replace("<tr><td>Product 0000</td><td>0</td></tr>\n", "").replace(
        "</tbody>", "\n<tr><td>New</td><td>1</td></tr></tbody>"
    )
    assert new.count("<tr>") == old.count("<tr>") and "Product 0000" not in new

    click(page, mode)
    if mode == "Source":
        replace(page, "md", new)
    else:
        page.locator(".markdown-edit iframe").locator("..").click()
        page.locator(".markdown-edit .cm-content:visible").focus()
        page.keyboard.press("Control+a")
        page.keyboard.insert_text(new)
    expect(page.locator(".markdown-stage [role=status]")).to_have_text("Saved r2")
    click(page, "Send to Agent")
    turns_done(page, 2)
    (log,) = (server.root / "fake-home").glob("*.prompts")
    text = json.loads(log.read_text().splitlines()[-1])
    assert "Product " not in text
    assert "artifact.md" in text
    assert json.loads(
        text.split("Response changes (original paths, zero-based): ")[1]
    ) == [
        dict(path=["rows"], splice=[0, 1, []]),
        dict(path=["rows"], splice=[100, 0, [["New", "1"]]]),
    ]
