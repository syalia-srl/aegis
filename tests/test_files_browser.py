"""The Files view (#458) as a person uses it: Alt+O, the editor, saving, and a
file an agent changed under the buffer. Kept out of test_browser.py, whose
server fixture it borrows."""

import os

import pytest

from .test_browser import browser, page, server, spawn  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]

EDITOR = ".v-files .cm-content"
BUFFER = "[...document.querySelectorAll('.v-files .cm-line')].map(l => l.textContent).join('\\n')"


def write(path, text: str, mtime: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (mtime, mtime))


def open_file(pg, srv, rel: str) -> None:
    pg.goto(f"{srv.url.split('#')[0]}#files={rel}")
    pg.wait_for_selector(EDITOR)


def test_alt_o_from_a_session_opens_the_newest_file_and_ctrl_s_saves(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    write(tmp_path / "src" / "old.py", "old = 1\n", 1_000_000_000)
    write(tmp_path / "src" / "app.py", "x = 1\n", 2_000_000_000)
    page.goto(server.url)
    spawn(page)

    page.keyboard.press("Alt+o")
    page.wait_for_selector("#fpick:not([hidden]) .file-row")
    first = page.locator("#fpick .file-row").first
    assert first.get_attribute("data-path") == "src/app.py"

    page.keyboard.type("old")
    page.wait_for_function(
        "document.querySelector('#fpick .file-row')?.dataset.path === 'src/old.py'"
    )
    page.keyboard.press("Enter")
    page.wait_for_selector(EDITOR)
    assert page.evaluate("location.hash") == "#files=src/old.py"
    assert page.locator("#fpick").is_hidden()

    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("new = 2\n")
    page.wait_for_selector(".fbar .dirty:not([hidden])")
    page.keyboard.press("Control+s")
    page.wait_for_selector(".fbar .dirty[hidden]", state="attached")
    assert (tmp_path / "src" / "old.py").read_text() == "old = 1\nnew = 2\n"
    assert page.errors == []


def test_a_change_on_disk_before_a_save_shows_the_banner_and_reload_takes_it(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    target = tmp_path / "notes.txt"
    target.write_text("one\ntwo\n")
    open_file(page, server, "notes.txt")
    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("mine\n")
    target.write_text("one\nagent\ntwo\n")  # an agent writes under the buffer
    page.click(".fbar .save")
    page.wait_for_selector(".fbanner:not([hidden])")
    assert target.read_text() == "one\nagent\ntwo\n"  # nothing was written

    page.click(".fbanner [data-act=diff]")
    page.wait_for_selector(".fbanner .fdiff .diff")
    page.click(".fbanner [data-act=reload]")
    page.wait_for_selector(".fbanner", state="hidden")
    assert page.evaluate(BUFFER) == "one\nagent\ntwo\n"
    assert page.locator(".fbar .dirty").is_hidden()
    assert page.errors == []


def test_keep_mine_overwrites_the_disk_on_purpose(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    target = tmp_path / "a.txt"
    target.write_text("base\n")
    open_file(page, server, "a.txt")
    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("mine\n")
    target.write_text("theirs\n")
    page.keyboard.press("Control+s")
    page.wait_for_selector(".fbanner:not([hidden])")
    page.click(".fbanner [data-act=keep]")
    page.keyboard.press("Control+s")
    page.wait_for_selector(".fbar .dirty[hidden]", state="attached")
    assert target.read_text() == "base\nmine\n"
    assert page.errors == []


def test_leaving_unsaved_edits_asks_first(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    (tmp_path / "a.txt").write_text("base\n")
    open_file(page, server, "a.txt")
    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("x")
    page.click("#tab-fleet")
    page.wait_for_selector("#chooser:not([hidden])")
    page.click("#chooser [data-value=cancel]")
    assert page.evaluate("location.hash") == "#files=a.txt"
    page.click("#tab-fleet")
    page.click("#chooser [data-value=save]")
    page.wait_for_selector("#a2[data-view=fleet]")
    assert (tmp_path / "a.txt").read_text() == "base\nx"
    assert page.errors == []


def test_the_view_fits_a_phone(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    (tmp_path / "deep" / "er" / "folder").mkdir(parents=True)
    (
        tmp_path / "deep" / "er" / "folder" / "a_long_file_name_for_a_phone.py"
    ).write_text("x = 1\n" * 40)
    page.set_viewport_size({"width": 390, "height": 800})
    open_file(page, server, "deep/er/folder/a_long_file_name_for_a_phone.py")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.locator(".fbar .save").is_visible()
    page.keyboard.press("Alt+o")
    page.wait_for_selector("#fpick:not([hidden]) .file-row")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.errors == []


def test_a_double_ctrl_s_saves_once_and_the_picker_field_saves_too(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    target = tmp_path / "a.txt"
    target.write_text("base\n")
    open_file(page, server, "a.txt")
    assert page.locator(".fbar .save").is_disabled()  # nothing to save yet
    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("one\n")
    page.keyboard.press("Control+s")
    page.keyboard.press("Control+s")
    page.wait_for_selector(".fbar .dirty[hidden]", state="attached")
    assert target.read_text() == "base\none\n"
    assert page.locator(".fbanner").is_hidden()
    log = tmp_path / ".aegis" / "state" / "fs-log.jsonl"
    assert len(log.read_text().splitlines()) == 1

    page.keyboard.type("two\n")
    page.keyboard.press("Alt+o")
    page.wait_for_selector("#fpick:not([hidden])")
    prevented = page.evaluate(
        """() => {
          const ev = new KeyboardEvent('keydown', {key: 's', code: 'KeyS', ctrlKey: true, bubbles: true, cancelable: true});
          document.querySelector('#fpick-q').dispatchEvent(ev);
          return ev.defaultPrevented;
        }"""
    )
    assert prevented  # the browser's Save page does not open
    page.wait_for_function("document.querySelector('.fbar .dirty').hidden")
    assert target.read_text() == "base\none\ntwo\n"
    assert page.errors == []


def test_a_redraw_does_not_move_the_cursor_back_to_the_urls_line(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    (tmp_path / "a.py").write_text("".join(f"x{n} = {n}\n" for n in range(1, 41)))
    open_file(page, server, "a.py:2")
    line = "document.querySelector('.v-files .cm-activeLineGutter').textContent"
    page.wait_for_function(f"{line} === '2'")
    page.keyboard.press("Control+End")
    page.wait_for_function(f"{line} === '41'")
    # What a session added or a reconnect does: render() again, same URL.
    page.evaluate("window.dispatchEvent(new HashChangeEvent('hashchange'))")
    page.keyboard.type("y = 0")
    assert page.evaluate(line) == "41"
    assert page.errors == []


def row(path: str) -> str:
    return f".ftree .trow[data-path='{path}']"


def menu(pg, path: str, item: str) -> None:
    pg.click(row(path), button="right")
    pg.click(f".cmenu button:has-text('{item}')")


def test_the_tree_expands_creates_renames_and_deletes_with_undo(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    write(tmp_path / "src" / "a.py", "a = 1\n", 1_000_000_000)
    (tmp_path / "docs").mkdir()
    page.goto(f"{server.url.split('#')[0]}#files")
    page.wait_for_selector(row("src"))
    assert page.locator(row("src/a.py")).count() == 0
    page.click(row("src"))
    page.wait_for_selector(row("src/a.py"))

    menu(page, "src", "New file")
    page.fill(".ftree .tname", "b.py")
    page.keyboard.press("Enter")
    page.wait_for_selector(EDITOR)
    assert (tmp_path / "src" / "b.py").read_text() == ""
    assert page.evaluate("location.hash") == "#files=src/b.py"
    page.wait_for_selector(row("src/b.py") + ".on")

    menu(page, "src/b.py", "Rename")
    page.fill(".ftree .tname", "c.py")
    page.keyboard.press("Enter")
    page.wait_for_selector(row("src/c.py"))
    assert (tmp_path / "src" / "c.py").exists()
    assert not (tmp_path / "src" / "b.py").exists()
    assert page.evaluate("location.hash") == "#files=src/c.py"  # still open

    page.drag_and_drop(row("src/a.py"), row("docs"))
    page.wait_for_selector(row("src/a.py"), state="detached")
    assert (tmp_path / "docs" / "a.py").read_text() == "a = 1\n"

    menu(page, "src", "Delete")
    page.wait_for_selector("#dialog:not([hidden])")
    assert "1 file" in page.text_content("#dialog .q")
    page.click("#dialog .ok")
    page.wait_for_selector(row("src"), state="detached")
    assert not (tmp_path / "src").exists()
    assert page.evaluate("location.hash") == "#files"  # the open file went too
    page.click(".toast .act")
    page.wait_for_selector(row("src"))
    assert (tmp_path / "src" / "c.py").exists()
    assert page.errors == []


def test_an_agents_write_reloads_an_untouched_buffer(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    target = tmp_path / "notes.txt"
    target.write_text("before\n")
    open_file(page, server, "notes.txt")
    spawn(page, f"/write {target} => after")
    assert target.read_text() == "after"
    page.click("#files-btn")  # back to the view, whose poll finds the change
    page.wait_for_function(f"({BUFFER}) === 'after'", timeout=6000)
    assert page.locator(".fbanner").is_hidden()
    assert page.errors == []


def test_on_a_phone_the_tree_waits_behind_its_button(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    write(tmp_path / "src" / "a.py", "a = 1\n", 1_000_000_000)
    page.set_viewport_size({"width": 390, "height": 800})
    open_file(page, server, "src/a.py")
    assert page.locator(".ftree").is_hidden()
    page.click(".fbar .tbtn")
    page.wait_for_selector(row("src/a.py") + ".on")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    page.click(row("src/a.py"))
    assert page.locator(".ftree").is_hidden()
    assert page.errors == []


def test_on_a_phone_files_is_reached_from_the_journal_view(
    server,  # noqa: F811
    page,  # noqa: F811
):
    """The Journal view carries a way into Files on a phone, beside the
    Files button in the header's menu (#586, #896); on a desktop the link stays
    hidden."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.click("#journal-btn")
    page.wait_for_selector("#a2[data-view=journal]")
    assert page.locator(".jfiles").is_hidden()
    page.set_viewport_size({"width": 390, "height": 800})
    link = page.locator(".jfiles")
    box = link.bounding_box()
    assert box and box["height"] >= 44, box
    link.click()
    page.wait_for_selector("#a2[data-view=files]")
    assert page.evaluate("location.hash") == "#files"
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.errors == []


def test_a_file_written_after_its_folder_was_listed_is_revealed(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    write(tmp_path / "src" / "a.py", "a = 1\n", 1_000_000_000)
    open_file(page, server, "src/a.py")
    page.wait_for_selector(row("src/a.py") + ".on")
    (tmp_path / "src" / "new.py").write_text("new = 1\n")  # an agent writes it
    page.evaluate("location.hash = '#files=src/new.py'")
    page.wait_for_selector(row("src/new.py") + ".on")
    assert page.errors == []


def test_renaming_an_open_folder_lists_it_at_its_new_place(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    write(tmp_path / "src" / "a.py", "a = 1\n", 1_000_000_000)
    open_file(page, server, "src/a.py")
    page.wait_for_selector(row("src/a.py"))
    menu(page, "src", "Rename")
    page.fill(".ftree .tname", "lib")
    page.keyboard.press("Enter")
    page.wait_for_selector(row("lib/a.py") + ".on")
    assert page.evaluate("location.hash") == "#files=lib/a.py"
    page.wait_for_timeout(2500)  # a poll after the move finds the file
    assert page.locator(".fbanner").is_hidden()
    assert page.errors == []


def test_a_markdown_file_renders_with_its_relative_image(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    from .test_browser import PNG

    (tmp_path / "docs" / "img").mkdir(parents=True)
    (tmp_path / "docs" / "img" / "dot.png").write_bytes(PNG)
    (tmp_path / "docs" / "guide.md").write_text(
        "# Guide\n\n[To the end](#the-end)\n\n![dot](img/dot.png)\n\n"
        "[up](../src/a.py) and ![out](../../x.png)\n\n"
        + "filler\n\n" * 120
        + "## The end!\n"
    )
    page.goto(f"{server.url.split('#')[0]}#files=docs/guide.md")
    page.wait_for_selector(".v-files .fview .md h1")
    assert page.locator(".v-files .fview .md h1").inner_text() == "Guide"
    page.wait_for_function(
        "document.querySelector('.v-files .fview img[alt=dot]')?.naturalWidth > 0"
    )
    assert (
        page.locator(".v-files .fview img[alt=dot]")
        .get_attribute("src")
        .startswith("/fs/")
    )
    assert page.locator(".v-files .fview img[alt=out]").get_attribute("src") is None
    assert (
        page.locator(".v-files .fview a", has_text="up").get_attribute("href")
        == "#files=src/a.py"
    )
    toc = page.locator(".v-files .fview a", has_text="To the end")
    assert toc.get_attribute("target") is None
    toc.click()
    page.wait_for_function(
        "document.querySelector('.v-files .fview h2').getBoundingClientRect().top"
        " < document.querySelector('.v-files .fview').getBoundingClientRect().bottom"
    )
    assert len(page.context.pages) == 1
    assert page.evaluate("location.hash") == "#files=docs/guide.md"
    page.click(".fstrip [data-mode=src]")
    page.wait_for_selector(EDITOR)
    assert page.locator(".v-files .fview").is_hidden()
    assert page.errors == []


def test_an_html_file_runs_in_a_sandbox(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    # The page reports whether it has an origin of its own and the client's
    # storage: a sandboxed frame has neither, so it cannot open the websocket
    # signed in with the client's cookie.
    (tmp_path / "report.html").write_text(
        '<p id="s">no script</p><script>let r;'
        'try { sessionStorage.length; r = "storage open"; }'
        'catch (e) { r = "storage refused"; }'
        'document.getElementById("s").textContent = r + " " + self.origin;</script>'
    )
    page.goto(f"{server.url.split('#')[0]}#files=report.html")
    frame = page.locator(".v-files .fview iframe")
    frame.wait_for()
    assert frame.get_attribute("sandbox") == "allow-scripts"
    report = page.frame_locator(".v-files .fview iframe").locator("#s")
    report.filter(has_text="storage").wait_for()
    assert report.inner_text() == "storage refused null"
    page.click(".fstrip [data-mode=src]")
    page.wait_for_selector(EDITOR)
    assert page.errors == []


def test_a_png_renders_and_an_unknown_file_offers_a_download(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    from .test_browser import PNG

    (tmp_path / "dot.png").write_bytes(PNG)
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02" * 100)
    page.goto(f"{server.url.split('#')[0]}#files=dot.png")
    page.wait_for_function(
        "document.querySelector('.v-files .fstage img')?.naturalWidth > 0"
    )
    page.goto(f"{server.url.split('#')[0]}#files=blob.bin")
    dl = page.locator(".v-files .fother a.btn")
    dl.wait_for()
    href = dl.get_attribute("href")
    assert href.startswith("/fs/") and href.endswith("/blob.bin?download=1")
    origin = server.url.split("/?")[0].split("#")[0]
    assert page.request.get(origin + href).body() == b"\x00\x01\x02" * 100
    with page.expect_download() as got:
        dl.click()  # asks for a fresh ticket first
    assert got.value.suggested_filename == "blob.bin"
    assert page.errors == []


def test_open_in_files_from_a_peeked_path_opens_the_view_on_it(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    from .test_browser import turns_done

    write(tmp_path / "src" / "app.py", "x = 1\ny = 2\n", 2_000_000_000)
    page.goto(server.url)
    spawn(page)
    page.fill("#input", "/md See `src/app.py:2`.")
    page.press("#input", "Enter")
    turns_done(page, 1)
    page.click(".md code.ref")
    link = page.locator("#viewer .openfiles")
    link.wait_for()
    assert link.get_attribute("href") == "#files=src/app.py:2"
    link.click()
    page.wait_for_selector(EDITOR)
    assert page.evaluate("location.hash") == "#files=src/app.py:2"
    assert page.evaluate(BUFFER) == "x = 1\ny = 2\n"
    assert page.errors == []


def test_open_in_files_from_a_read_rows_peek(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    from .test_browser import turns_done

    write(tmp_path / "notes.txt", "one\ntwo\n", 2_000_000_000)
    page.goto(server.url)
    spawn(page)
    page.fill("#input", f"/read {tmp_path / 'notes.txt'}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    row = page.locator(".row.tool")
    row.locator("summary").click()
    row.locator(".peek").click()
    row.locator(".fcard").wait_for()
    row.locator(".fcard .view").click()
    link = page.locator("#viewer .openfiles")
    link.wait_for()
    assert link.get_attribute("href") == "#files=notes.txt"
    link.click()
    page.wait_for_selector(EDITOR)
    assert page.evaluate(BUFFER) == "one\ntwo\n"
    assert page.errors == []


def test_a_file_deleted_then_written_again_moves_the_banner_to_changed(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    target = tmp_path / "notes.txt"
    target.write_text("one\n")
    open_file(page, server, "notes.txt")
    target.unlink()
    page.wait_for_selector(".fbanner[data-kind=deleted]:not([hidden])")
    target.write_text("agent\n")  # an agent writes it again
    page.wait_for_selector(".fbanner[data-kind=changed]:not([hidden])")
    page.click(".fbanner [data-act=reload]")
    page.wait_for_function(f"{BUFFER} === 'agent\\n'")
    assert page.errors == []


KINDS = {
    "notes.md": "f-md",
    "app.py": "f-code",
    "conf.yaml": "f-config",
    "pic.png": "f-image",
    "paper.pdf": "f-pdf",
    "song.mp3": "f-audio",
    "clip.mp4": "f-video",
    "bundle.zip": "f-archive",
    "LICENSE": "file",
}


def glyph_of(pg, selector: str) -> str:
    return pg.eval_on_selector(
        selector, "r => r.querySelector(':scope > svg.ic use').getAttribute('href')"
    )


def test_rows_carry_a_glyph_for_folders_and_each_file_kind(
    server,  # noqa: F811
    page,  # noqa: F811
    tmp_path,
):
    """A folder glyph, open or closed, and one per file kind, in the tree and
    in the Alt+O picker (#500)."""
    for i, name in enumerate(KINDS):
        write(tmp_path / "kinds" / name, "x\n", 1_000_000_000 + i)
    page.goto(f"{server.url.split('#')[0]}#files")
    page.wait_for_selector(row("kinds"))
    assert glyph_of(page, row("kinds")) == "#g-folder"
    page.click(row("kinds"))
    page.wait_for_selector(row("kinds/LICENSE"))
    assert glyph_of(page, row("kinds")) == "#g-folder-open"
    for name, want in KINDS.items():
        assert glyph_of(page, row(f"kinds/{name}")) == f"#g-{want}", name
        # The symbol exists, so the glyph draws instead of an empty box.
        assert page.locator(f"#g-{want}").count() == 1, want

    page.keyboard.press("Alt+o")
    page.wait_for_selector("#fpick:not([hidden]) .file-row")
    for name, want in KINDS.items():
        sel = f"#fpick .file-row[data-path='kinds/{name}']"
        assert glyph_of(page, sel) == f"#g-{want}", name
    assert page.errors == []


def test_file_lock_editor_and_shell(server, page, tmp_path):  # noqa: F811
    import subprocess
    import sys

    from aegis.web import cookie_name

    from .test_file_locks import git

    git(tmp_path, "init")
    path = tmp_path / "file.txt"
    path.write_text("uncommitted\n")
    state = tmp_path / ".aegis" / "state"
    token = state / "token"
    url = f"http://127.0.0.1:{server.port}/"
    page.context.add_cookies(
        [{"name": cookie_name(state), "value": token.read_text().strip(), "url": url}]
    )
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#conn-dot.ready", state="attached")
    page.evaluate("location.hash = '#files=file.txt'")
    page.wait_for_selector(EDITOR)
    lock = page.get_by_role("button", name="Lock", exact=True)
    unlock = page.get_by_role("button", name="Unlock", exact=True)
    lock.wait_for()
    lock.click()
    unlock.wait_for()
    shots = os.environ.get("AEGIS_LOCK_SHOTS")
    if shots:
        page.screenshot(path=f"{shots}/editor-desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=f"{shots}/editor-phone.png")
        page.set_viewport_size({"width": 1280, "height": 800})
    page.click(EDITOR)
    page.keyboard.press("Control+End")
    page.keyboard.type("edited")
    assert page.locator(".fbar .save").is_disabled()
    assert path.read_text() == "uncommitted\n"

    def cli(verb, credential):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "aegis",
                verb,
                "file.txt",
                "--port",
                str(server.port),
                "--token-file",
                str(credential),
            ],
            cwd=tmp_path,
            env=server.environ(),
            capture_output=True,
            text=True,
            timeout=15,
        )

    bad = tmp_path / "wrong-token"
    bad.write_text("not-the-browser-token")
    assert cli("unlock", bad).returncode == 1
    assert cli("unlock", token).stdout == "Unlocked file.txt\n"
    lock.wait_for()
    assert cli("lock", token).stdout == "Locked file.txt\n"
    unlock.wait_for()
    unlock.click()
    lock.wait_for()
    page.click(".fbar .save")
    page.wait_for_function("document.querySelector('.fbar .dirty').hidden")
    assert path.read_text() == "uncommitted\nedited"
    assert page.errors == []


def test_latest_file_lock_status_wins(server, page):  # noqa: F811
    page.goto(server.url)
    label = page.evaluate("""async () => {
      const {Files} = await import('/static/js/files.js');
      const replies = [];
      const box = document.createElement('section');
      const files = new Files({call: () => new Promise(r => replies.push(r))}, box, {});
      files.path = "notes.md";
      const before = files.refreshPin(files.path);
      const after = files.refreshPin(files.path);
      replies[1]({available: true, direct: true, locks: ["notes.md"], conflicts: []});
      await after;
      replies[0]({available: true, direct: false, locks: [], conflicts: []});
      await before;
      return box.querySelector('.pin-file').textContent;
    }""")
    assert label == "Unlock"
