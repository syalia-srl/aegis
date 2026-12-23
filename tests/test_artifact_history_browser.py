# ruff: noqa: F811
"""Exercise persisted formats through the linked and local clients."""

from urllib.parse import urljoin
import pytest
from playwright.sync_api import expect
from .test_browser import (  # noqa: F401
    browser,
    page,
    server,
    historical_linked,
    Linked,
    spawn,
    _artifact,
    PICK,
    PNG,
)
from .test_artifact_autosave_browser import create, click, replace, tool
from .test_viewer_browser import send

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def test_one_draft(server, page):
    aid = create(page, server)
    click(page, "Source")
    replace(page, "md", "Personal note")
    for action, target in [
        (".acard .view", "#viewer"),
        ("#viewer .vclose", ".acard"),
        (".acard .dock", f'#canvas [data-pane="{aid}"]'),
        ("#canvas .undock", ".acard"),
    ]:
        page.click(action)
        expect(page.locator(target + " .markdown-stage [role=status]")).to_have_text(
            "Saved r2"
        )
        field = page.locator(".markdown-stage .cm-content:visible")
        expect(field).to_have_text("Personal note")
        field.focus()
        expect(field).to_be_focused()
        expect(page.locator(".markdown-stage")).to_have_count(1)
    page.keyboard.press("Control+z")
    expect(field).to_have_text("# Report")
    tool(page, "close", 3, id=aid)
    page.locator(".acard .show").click()
    expect(page.locator(".acard pre")).to_contain_text("# Report")
    expect(page.locator(".acard a[download]")).to_have_count(3)
    assert not page.errors


@pytest.fixture
def linked(tmp_path, fake_claude, fake_opencode):
    pair = Linked(tmp_path, fake_claude, fake_opencode)
    pair.beta.canvas = True
    yield pair.start()
    pair.stop()


@pytest.mark.parametrize("fixture", ["historical_linked", "linked"])
def test_history(request, fixture, page):
    pair = request.getfixturevalue(fixture)
    remote = pair.beta
    page.goto(remote.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    canvas = fixture == "linked"
    for n in (0, 3 + canvas):
        aid, _ = _artifact(page, remote, PICK, n)
        if fixture == "linked":
            stage = page.locator(".canvas-stage").last
            stage.get_by_label("Markdown block intro").fill("Personal note")
            stage.get_by_role("button", name="Annotate component").click()
            stage.get_by_role("button", name="Mark a region of the component").press(
                "Enter"
            )
            stage.get_by_label("Anchored comment in Markdown").fill("Why?")
            expect(stage.locator(".canvas-comment-row")).to_contain_text("Why?")
            stage.locator("input[type=file]").set_input_files(
                dict(name="note.txt", mimeType="text/plain", buffer=b"note")
            )
            expect(stage.get_by_role("status")).to_contain_text("Attached")
            stage.get_by_role("button", name="Send to Agent").click()
            expect(stage.get_by_role("status")).to_have_text("Accepted")
        if not n:
            tool(page, "close", 3 + canvas, id=aid)
        else:
            if not canvas:
                tool(page, "update", 6, id=aid, state={"value": 42})
            else:
                tool(page, "read", n + 4, id=aid)
    remote.stop()
    remote.start()
    page.goto(pair.alpha.url)
    page.click(f"#tablist .tab[data-id='beta/{lid}']")
    closed = page.locator(".acard[data-status=closed]")
    expect(closed).to_have_count(1)
    url = closed.locator("a.open").get_attribute("href")
    assert url.startswith("/via/beta/")
    assert PICK[0] in page.request.get(urljoin(page.url, url) + "?download=1").text()
    frame = page.frame_locator(f"iframe[data-artifact={aid}]")
    expect(frame.locator("#st")).to_contain_text("{}" if canvas else "42")
    if fixture == "linked":
        closed.locator(".show").click()
        expect(closed.locator("pre")).to_contain_text("Personal note")
        expect(closed.locator("pre")).to_contain_text("Why?")
        expect(page.locator(".row.user", has_text="note.txt")).to_have_count(2)
        expect(page.get_by_label("Markdown block intro")).to_have_value("Personal note")
        expect(page.locator(".canvas-comment-row")).to_contain_text("Why?")
    assert not page.errors


def test_files_and_chat(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    paths = [
        "a." + suffix
        for suffix in ("png", "pdf", "html", "md", "txt", "mp3", "mp4", "zip")
    ]
    for name in paths:
        (server.root / name).write_bytes(PNG if name == "a.png" else name.encode())
    send(page, 1, paths)
    card = page.locator(".row.file")
    for name in paths:
        href = card.locator("a.dl").get_attribute("href")
        assert name in href
        assert (
            page.request.get(urljoin(page.url, href)).body()
            == (server.root / name).read_bytes()
        )
        card.locator(".pager button").last.click()
    assert page.evaluate("""async () => {
        const {markdown}=await import('/static/js/entries.js');
        const el=markdown('<img src=x>\\n\\n| x |\\n|---|\\n| 2 |');
        return !el.querySelector('img') && !!el.querySelector('.tblk .copy') && el.querySelector('td').textContent==='2';
    }""")


@pytest.mark.parametrize("action,target", [(".view", "#viewer"), (".dock", ".docked")])
def test_publication_reaches_focused_editor(server, page, action, target):
    aid = create(page, server)
    other = page.context.browser.new_page(storage_state=page.context.storage_state())
    other.goto(page.url)
    expect(other.locator(".markdown-stage [role=status]")).to_have_text("Saved r1")
    page.bring_to_front()
    page.click(".acard " + action)
    # The transcript is also inside #canvas. Wait for the destination
    # before focusing so the inline editor cannot receive the click.
    stage = page.locator(target + " .markdown-stage")
    stage.get_by_role("button", name="Source", exact=True).click()
    field = stage.locator(".cm-content:visible")
    field.focus()
    expect(field).to_be_focused()
    tool(other, "update", 3, id=aid, revision=1)
    expect(stage.locator("[role=status]")).to_contain_text("Published r2")
    expect(field).to_be_focused()
    other.close()
