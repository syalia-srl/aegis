"""Groups in the client (#1039): groups.js's blocks, and the bar that draws them."""

import re

import pytest

import os
from pathlib import Path

from .test_agents import mcp
from .test_tabbar_browser import session_tabs
from .test_browser import (  # noqa: F401
    beta_session,
    browser,
    linked,
    playwright,
    report,
    server,
    Server,
    spawn,
    turns_done,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]


@pytest.fixture
def page(browser):  # noqa: F811
    pg = browser.new_page(viewport={"width": 1280, "height": 800})
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    pg.close()


def m(key, created, group=None, at=None, handle=None, **kw):
    lid = key.split("/")[-1]
    return {
        "key": key,
        "log_id": lid,
        "created_at": created,
        "group": group,
        "server": at,
        "handle": handle or lid,
        **kw,
    }


def blocks(pg, metas) -> list:
    """[{key, head, members}] from groups.js's blocksOf, the head flattened."""
    return pg.evaluate(
        """async ([metas]) => {
          const g = await import('/static/js/groups.js');
          return g.blocksOf(metas, 'alpha').map((b) => ({
            key: b.key,
            head: {kind: b.head.kind || 'session', key: b.head.key,
                   name: b.head.name ?? null, mark: b.head.mark ?? null},
            members: b.members.map((x) => x.key),
          }));
        }""",
        [metas],
    )


def popped(pg, metas, key, folded=True, focus=None) -> list:
    """The member keys poppedOut() draws beside the block of `key`."""
    return pg.evaluate(
        """async ([metas, key, folded, focus]) => {
          const g = await import('/static/js/groups.js');
          const b = g.blocksOf(metas, 'alpha').find((x) => x.key === key);
          return g.poppedOut(b, folded, focus).map((m) => m.key);
        }""",
        [metas, key, folded, focus],
    )


def test_blocks_of_named_groups(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    g = "grp-3fa9c210"
    a = m("a", 1, g, group_name="brisk-backus", mark="working")
    b = m("b", 2, g, group_name="brisk-backus", mark="needs_you")
    one = m("c", 3, "grp-77777777", group_name="lonely-ones")
    lone = m("d", 4)
    term = m("t", 5, g, kind="term")
    web = m("x", 6, g, kind="browser")
    assert blocks(page, [a, b, one, lone, term, web]) == [
        {
            "key": f"{g}@alpha",
            "head": {
                "kind": "group",
                "key": f"{g}@alpha",
                "name": "brisk-backus",
                "mark": "needs_you",
            },
            "members": ["a", "b"],
        },
        {
            "key": "grp-77777777@alpha",
            "head": {"kind": "session", "key": "c", "name": None, "mark": None},
            "members": [],
        },
        {
            "key": "d@alpha",
            "head": {"kind": "session", "key": "d", "name": None, "mark": None},
            "members": [],
        },
        {
            "key": "t@alpha",
            "head": {"kind": "term", "key": "t", "name": None, "mark": None},
            "members": [],
        },
        {
            "key": "x@alpha",
            "head": {"kind": "browser", "key": "x", "name": None, "mark": None},
            "members": [],
        },
    ]
    # An offline member leaves the group a lone open tab, the group keeping
    # its place and its record.
    assert blocks(page, [dict(a, off=True), b, lone])[0] == {
        "key": f"{g}@alpha",
        "head": {"kind": "session", "key": "b", "name": None, "mark": "needs_you"},
        "members": ["a"],
    }
    assert page.errors == []


def test_a_far_log_id_key_is_named_by_its_session(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    boss = m("20261101-0f0a", 1, handle="tab-groups")
    kid = m("beta/e", 2, "20261101-0f0a", at="beta")
    kid2 = m("beta/f", 3, "20261101-0f0a", at="beta")
    got = blocks(page, [boss, kid, kid2])
    far = next(b for b in got if b["key"] == "20261101-0f0a@beta")
    assert far["head"]["kind"] == "group"
    assert far["head"]["name"] == "tab-groups"
    # Its server archived the session the key names: the key is the name.
    far = next(b for b in blocks(page, [kid, kid2]) if b["key"] == "20261101-0f0a@beta")
    assert far["head"]["name"] == "20261101-0f0a@beta"
    assert page.errors == []


def test_popped_out_members_per_mark(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    g = "grp-3fa9c210"

    def meta(key, mark):
        return m(key, 1, g, group_name="brisk-backus", mark=mark)

    # A folded block keeps every member inside, whatever its mark (#1076).
    for mark in ("needs_you", "review", "done", "error", "working", "waiting"):
        metas = [meta("a", "working"), meta("b", mark)]
        assert popped(page, metas, f"{g}@alpha") == [], mark
    # An unfolded block pops nothing, and a lone tab never does.
    metas = [meta("a", "working"), meta("b", "needs_you")]
    assert popped(page, metas, f"{g}@alpha", folded=False) == []
    assert popped(page, [m("d", 4)], "d@alpha") == []
    # Only the member in view pops out, whatever its mark.
    metas = [meta("a", "working"), meta("b", "needs_you"), meta("c", "working")]
    assert popped(page, metas, f"{g}@alpha", focus="c") == ["c"]
    assert popped(page, metas, f"{g}@alpha", focus="b") == ["b"]
    assert page.errors == []


def slash_spawn(pg, key: str) -> str:
    """A person's /spawn typed in session `key`: the new session's key."""
    pg.goto(pg.url.split("#")[0] + f"#s={key}")
    pg.wait_for_selector(f".tab.on[data-id='{key}']")
    before = set(
        pg.eval_on_selector_all(
            "#tablist .tab[data-id]", "ts => ts.map(t => t.dataset.id)"
        )
    )
    pg.fill("#input", "/spawn opus")
    pg.press("#input", "Enter")
    pg.wait_for_function(
        f"document.querySelectorAll('#tablist .tab[data-id]').length === {len(before) + 1}"
    )
    after = pg.eval_on_selector_all(
        "#tablist .tab[data-id]", "ts => ts.map(t => t.dataset.id)"
    )
    return next(k for k in after if k not in before)


def bar(pg) -> list:
    """The bar as [[head, [member keys]], ...]: a group's head is its key, and
    a popped-out member is a block of its own, `["out", [key]]`."""
    return pg.eval_on_selector_all(
        "#tablist .tblock",
        """bs => bs.map((b) => {
             const ts = [...b.querySelectorAll('.tab')];
             if (b.classList.contains('out')) return ['out', ts.map((t) => t.dataset.id)];
             const head = ts.find((t) => t.classList.contains('named'));
             const ids = ts.filter((t) => t.dataset.id).map((t) => t.dataset.id);
             return [head ? head.dataset.group : ids[0] ?? null, head ? ids : []];
           })""",
    )


def group_key(pg) -> str:
    """The key of the group the bar draws as one block."""
    return pg.get_attribute("#tablist .tab.named", "data-group")


def group_name(pg) -> str:
    return pg.inner_text("#tablist .tab.named .hn")


def three_and_one(pg, srv):
    pg.goto(srv.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    parent = spawn(pg, "hello")
    slash_spawn(pg, parent)
    slash_spawn(pg, parent)
    d = spawn(pg)
    # Two spawns in the same second share created_at, so the bar's order of
    # them is the server's: take it rather than the order they were asked for.
    pg.wait_for_selector(".tblock.grp .tab[data-id]")
    a, b, c = pg.eval_on_selector_all(
        "#tablist .tblock.grp .tab[data-id]",
        "ts => ts.slice(0, 3).map((t) => t.dataset.id)",
    )
    assert a == parent
    return a, b, c, d


def test_a_spawn_draws_a_named_block_that_folds(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "hello")
    child = slash_spawn(page, a)
    assert page.locator(".tblock.grp").count() == 1
    assert page.locator(".tab.named").count() == 1
    # The head is the group, not a session: it carries the group's name.
    assert page.get_attribute(".tab.named", "data-id") is None
    name = group_name(page)
    assert re.fullmatch(r"[a-z]+-[a-z]+(-\d+)?", name), name
    key = group_key(page)
    assert bar(page) == [[key, [a, child]]]
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 1")
    assert page.inner_text(".tab.named .cnt") == "+2"
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 3")
    assert page.errors == []


def test_a_session_spawned_from_another_joins_its_block(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    assert bar(page) == [[key, [a, b, c]], [d, []]]
    assert page.is_visible(".tblock.grp .tab.named")
    assert page.locator(".tblock.grp").count() == 1
    assert page.errors == []


def test_folding_hides_members_and_survives_a_reload(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 1")
    assert page.inner_text(".tab.named .cnt") == "+3"
    page.reload()
    page.wait_for_selector(".tab.named")
    assert bar(page)[0] == [key, []]
    assert [d, []] in bar(page)
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 4")
    assert page.errors == []


BAR_JS = """want => JSON.stringify([...document.querySelectorAll('#tablist .tblock')]
  .map((b) => {
    const ts = [...b.querySelectorAll('.tab')];
    const named = ts.find((t) => t.classList.contains('named'));
    const ids = ts.filter((t) => t.dataset.id).map((t) => t.dataset.id);
    return [named ? named.dataset.group : (ids[0] ?? null), named ? ids : []];
  })) === JSON.stringify(want)"""


def drop(pg, src: str, dst: str, side: str) -> None:
    """Drag the tab at selector `src` onto the tab at selector `dst`, through
    the app's own dragstart, dragover and drop handlers. A mouse drag is what
    a person does, but Chromium's synthetic one is swallowed whenever a
    session patch rebuilds the strip mid-gesture."""
    pg.evaluate(
        """([src, dst, side]) => {
          const from = document.querySelector(src), to = document.querySelector(dst);
          const dt = new DataTransfer();
          const at = () => {
            const r = to.getBoundingClientRect();
            return {bubbles: true, dataTransfer: dt,
                    clientX: side === 'left' ? r.left + 3 : r.right - 3,
                    clientY: r.top + r.height / 2};
          };
          from.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
          to.dispatchEvent(new DragEvent('dragover', at()));
          to.dispatchEvent(new DragEvent('drop', at()));
          from.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: dt}));
        }""",
        [src, dst, side],
    )


def dropped(pg, src: str, dst: str, side: str, want: list) -> None:
    """A drop whose outcome `want` the bar must show. A session patch can
    redraw the bar mid-drag and swallow the drop; a second try is harmless
    because these drops are idempotent."""
    for _ in range(2):
        drop(pg, src, dst, side)
        try:
            pg.wait_for_function(BAR_JS, arg=want, timeout=2500)
            return
        except playwright.TimeoutError:
            continue
    assert bar(pg) == want


def drop_until(pg, src: str, dst: str, side: str, want: str) -> None:
    """A drop whose outcome `want` (a JS expression) is not known before it
    lands, such as the key of a fresh group. Retried once, as `dropped` is."""
    for _ in range(2):
        drop(pg, src, dst, side)
        try:
            pg.wait_for_function(want, timeout=2500)
            return
        except playwright.TimeoutError:
            continue
    assert pg.evaluate(want), bar(pg)


def drag_over(pg, src: str, dst: str, side: str) -> str:
    """The classes a drag leaves on `dst` after a dragstart and a dragover,
    without dropping: `.nodrop` is a target that refuses the tab."""
    return pg.evaluate(
        """([src, dst, side]) => {
          const from = document.querySelector(src), to = document.querySelector(dst);
          const dt = new DataTransfer();
          const r = to.getBoundingClientRect();
          from.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
          to.dispatchEvent(new DragEvent('dragover', {bubbles: true, dataTransfer: dt,
            clientX: side === 'left' ? r.left + 3 : r.right - 3, clientY: r.top + r.height / 2}));
          return to.className;
        }""",
        [src, dst, side],
    )


def test_dropping_a_tab_on_a_lone_tab_makes_a_group(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page)
    b = spawn(page)
    drop_until(
        page,
        f"#tablist .tab[data-id='{b}']",
        f"#tablist .tab[data-id='{a}']",
        "left",
        "() => document.querySelectorAll('#tablist .tab.named').length === 1",
    )
    key = group_key(page)
    assert key.startswith("grp-")
    assert re.fullmatch(r"[a-z]+-[a-z]+(-\d+)?", group_name(page))
    assert bar(page) == [[key, [a, b]]]
    assert page.errors == []


def test_dropping_a_tab_on_a_block_joins_it(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    dropped(
        page,
        f"#tablist .tab[data-id='{d}']",
        f"#tablist .tab[data-id='{a}']",
        "left",
        [[key, [a, b, c, d]]],
    )
    assert page.errors == []


def test_dragging_a_member_to_the_gap_leaves(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    dropped(
        page,
        f"#tablist .tab[data-id='{b}']",
        "#tablist",
        "left",
        [[key, [a, c]], [b, []], [d, []]],
    )
    assert page.errors == []


@pytest.mark.parametrize("orientation", ["Horizontal", "Vertical"])
def test_far_tab_cannot_drop_into_a_group(linked, browser, page, orientation):  # noqa: F811
    page.goto(linked.alpha.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "hello")
    slash_spawn(page, a)
    lid = beta_session(linked, browser)
    far = f"#tablist .tab[data-id='beta/{lid}']"
    page.wait_for_selector(far)
    session_tabs(page, orientation)
    assert page.locator(far).locator(".where").inner_text() == "beta"
    before = bar(page)
    classes = drag_over(page, far, "#tablist .tab.named", "left")
    assert "nodrop" in classes.split(), classes
    assert "drop" not in classes.split(), classes
    drop(page, far, "#tablist .tab.named", "left")
    page.wait_for_timeout(400)
    assert bar(page) == before
    assert page.locator(far).count() == 1
    page.click(far)
    page.wait_for_selector(f"{far}.on")
    page.wait_for_selector(".row.user", state="visible")
    page.fill("#input", "sent through the linked tab")
    page.press("#input", "Enter")
    turns_done(page, 2)
    remote = browser.new_page()
    remote.goto(f"{linked.beta.url}#s={lid}")
    remote.locator(".row.user", has_text="sent through the linked tab").wait_for()
    remote.close()
    assert page.errors == []


def test_double_click_renames_the_group(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    before = group_name(page)
    page.dblclick("#tablist .tab.named .hn")
    field = page.wait_for_selector("#tablist .tab.named input")
    assert field.input_value() == before
    page.fill("#tablist .tab.named input", "night shift")
    page.press("#tablist .tab.named input", "Escape")
    page.wait_for_function("!document.querySelector('#tablist .tab.named input')")
    assert group_name(page) == before
    page.dblclick("#tablist .tab.named .hn")
    page.wait_for_selector("#tablist .tab.named input")
    page.fill("#tablist .tab.named input", "night shift")
    page.press("#tablist .tab.named input", "Enter")
    page.wait_for_function(
        "() => document.querySelector('#tablist .tab.named .hn')?.textContent === 'night shift'"
    )
    # A reload reads the name from the server, not from this browser.
    page.reload()
    page.wait_for_selector("#tablist .tab.named")
    assert group_name(page) == "night shift"
    assert page.errors == []


def test_the_tab_menu_moves_to_a_group_and_leaves(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    name = group_name(page)
    page.click(f"#tablist .tab[data-id='{d}']", button="right")
    page.wait_for_selector(".cmenu")
    labels = page.eval_on_selector_all(
        ".cmenu button", "bs => bs.map((b) => b.innerText)"
    )
    assert any(name in label for label in labels), labels
    assert any("New group" in label for label in labels), labels
    page.click(f".cmenu button:has-text('{name}')")
    page.wait_for_function(BAR_JS, arg=[[key, [a, b, c, d]]])
    page.click(f"#tablist .tab[data-id='{d}']", button="right")
    page.wait_for_selector(".cmenu [data-id=leavegroup]")
    page.click(".cmenu [data-id=leavegroup]")
    page.wait_for_function(BAR_JS, arg=[[key, [a, b, c]], [d, []]])
    assert page.errors == []


def test_ungroup_from_the_group_menu(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    page.click("#tablist .tab.named", button="right")
    page.wait_for_selector(".cmenu [data-id=ungroup]")
    page.click(".cmenu [data-id=ungroup]")
    page.wait_for_function("!document.querySelector('#tablist .tab.named')")
    assert bar(page) == [[a, []], [b, []], [c, []], [d, []]]
    assert page.errors == []


def test_the_named_head_drags_its_group_and_a_member_stays_inside(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    # A session patch mid-drag redraws the whole bar and swallows the drop:
    # drag once every tab is idle.
    page.wait_for_function(
        "() => !document.querySelector(\"#tablist .tab use[href='#g-work']\")"
    )
    key = group_key(page)
    # A lone tab dropped on a member joins the block (#1039).
    dropped(
        page,
        f"#tablist .tab[data-id='{d}']",
        f"#tablist .tab[data-id='{a}']",
        "left",
        [[key, [a, b, c, d]]],
    )
    # The group's own tab carries the whole block around a lone tab.
    e = spawn(page)
    page.wait_for_selector(f"#tablist .tab[data-id='{e}']")
    dropped(
        page,
        "#tablist .tab.named",
        f"#tablist .tab[data-id='{e}']",
        "right",
        [[e, []], [key, [a, b, c, d]]],
    )
    dropped(
        page,
        "#tablist .tab.named",
        f"#tablist .tab[data-id='{e}']",
        "left",
        [[key, [a, b, c, d]], [e, []]],
    )
    dropped(
        page,
        f"#tablist .tab[data-id='{c}']",
        f"#tablist .tab[data-id='{b}']",
        "left",
        [[key, [a, c, b, d]], [e, []]],
    )
    # A member may not be dropped on its own head: nothing changes.
    drop(page, f"#tablist .tab[data-id='{b}']", "#tablist .tab.named", "left")
    page.wait_for_timeout(400)
    assert bar(page) == [[key, [a, c, b, d]], [e, []]]
    assert page.errors == []


def test_alt_shift_brackets_move_the_tab_in_front_as_a_drag_does(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)

    def press(arrow: str, at: str, want: list) -> None:
        page.click(f"#tablist .tab[data-id='{at}']")
        page.wait_for_selector(f"#tablist .tab.on[data-id='{at}']")
        page.keyboard.press(f"Alt+Shift+{arrow}")
        page.wait_for_function(BAR_JS, arg=want)

    press(
        "BracketLeft", d, [[d, []], [key, [a, b, c]]]
    )  # a lone tab passes a whole group
    press("BracketLeft", d, [[d, []], [key, [a, b, c]]])  # the first stays
    press("BracketLeft", c, [[d, []], [key, [a, c, b]]])  # a member, within its group
    press("BracketLeft", c, [[d, []], [key, [c, a, b]]])
    press("BracketLeft", c, [[d, []], [key, [c, a, b]]])  # never past the group's tab
    press("BracketRight", c, [[d, []], [key, [a, c, b]]])
    press("BracketRight", c, [[d, []], [key, [a, b, c]]])
    press("BracketRight", c, [[d, []], [key, [a, b, c]]])  # nor out of its group
    assert page.input_value("#input") == ""  # the chord typed nothing
    page.reload()
    page.wait_for_selector("#tablist .tblock")
    assert bar(page) == [[d, []], [key, [a, b, c]]]
    assert page.errors == []


def test_the_member_in_view_stays_popped_out_and_the_group_folded(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    page.click(f"#tablist .tab[data-id='{c}']")
    page.evaluate("document.hasFocus = () => false")
    report(page, attention="needs_you", line="Which build?", replies=[])
    turns_done(page, 1)
    page.evaluate("delete document.hasFocus")
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 1")
    page.wait_for_selector(f".tab.out[data-id='{c}']")
    # Back to the member that needs you: it stays drawn beside the folded
    # block, the block itself stays folded.
    page.goto(page.url.split("#")[0] + f"#s={c}")
    page.wait_for_selector(f"#tablist .tab.out.on[data-id='{c}']")
    assert page.locator(".tblock.grp .tab").count() == 1
    assert bar(page)[0] == [key, []]
    assert ["out", [c]] in bar(page)
    assert page.errors == []


def test_a_folded_member_that_needs_you_stays_inside(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "hello")
    b = slash_spawn(page, a)
    key = group_key(page)
    page.goto(page.url.split("#")[0] + f"#s={b}")
    page.wait_for_selector(f"#tablist .tab.on[data-id='{b}']")
    page.evaluate("document.hasFocus = () => false")
    report(page, attention="needs_you", line="Which build?", replies=[])
    turns_done(page, 1)
    page.evaluate("delete document.hasFocus")
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 1")
    # In view, it is drawn beside the folded block.
    page.wait_for_selector(f".tab.out[data-id='{b}']")
    # Looking elsewhere, it goes back inside although it still needs you: the
    # group's tab carries its mark and the count chip turns alert (#1076).
    page.goto(page.url.split("#")[0] + "#fleet")
    page.wait_for_function(f"!document.querySelector(\".tab.out[data-id='{b}']\")")
    assert bar(page) == [[key, []]]
    page.wait_for_selector(".tab.named .cnt.alert")
    assert page.locator(".tab.named svg.ic.need").count() == 1
    assert page.errors == []


def test_a_members_menu_archives_its_group(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    # Archive group lives on the group's own tab, not on a member's (#1039).
    page.click(f"#tablist .tab[data-id='{a}']", button="right")
    page.wait_for_selector(".cmenu")
    assert page.locator(".cmenu [data-id=archivegroup]").count() == 0
    page.keyboard.press("Escape")
    page.click("#tablist .tab.named", button="right")
    page.click(".cmenu [data-id=archivegroup]")
    page.wait_for_selector("#dialog:not([hidden])")
    q = page.inner_text("#dialog .q")
    assert all(
        page.inner_text(f"#tablist .tab[data-id='{k}'] .hn") in q for k in (a, b, c)
    )
    page.click("#dialog .ok")
    page.wait_for_function(
        "document.querySelectorAll('#tablist .tab[data-id]').length === 1"
    )
    assert bar(page) == [[d, []]]
    assert page.errors == []


def test_a_new_session_from_a_selection_joins_its_sources_block(server, page):  # noqa: F811
    from .test_selection_browser import REPLY, select

    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    key = spawn(page, "/md alpha kiwi beta")
    select(page, REPLY, "kiwi")
    page.click(".sbar [data-id=new]")
    page.wait_for_selector("#a2[data-view=spawn]")
    page.click("#sp-go")
    page.wait_for_function(
        "document.querySelectorAll('#tablist .tab[data-id]').length === 2"
    )
    [[head, ids]] = bar(page)
    assert head.startswith("grp-") and ids[0] == key and len(ids) == 2
    # The + tab afterwards starts a session of its own.
    spawn(page)
    assert len(bar(page)) == 2
    assert page.errors == []


def test_a_form_left_unsent_forgets_its_source(server, page):  # noqa: F811
    from .test_selection_browser import REPLY, select

    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    key = spawn(page, "/md alpha kiwi beta")
    select(page, REPLY, "kiwi")
    page.click(".sbar [data-id=new]")
    page.wait_for_selector("#a2[data-view=spawn]")
    page.goto(page.url.split("#")[0] + f"#s={key}")
    page.wait_for_selector("#a2[data-view=session]")
    page.keyboard.press("Alt+N")
    page.wait_for_selector("#a2[data-view=spawn]")
    page.fill("#sp-text", "")
    page.click("#sp-go")
    page.wait_for_function(
        "document.querySelectorAll('#tablist .tab[data-id]').length === 2"
    )
    assert len(bar(page)) == 2
    assert page.errors == []


def test_the_group_tab_opens_its_page(server, page):  # noqa: F811
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    name = group_name(page)
    # A quiet member leaves the bar and stays on the group's page.
    page.goto(page.url.split("#")[0] + f"#s={c}")
    page.wait_for_selector("#quiet-session[aria-pressed=false]:not([disabled])")
    page.click("#quiet-session")
    page.wait_for_function(f"!document.querySelector(\".tab[data-id='{c}']\")")
    page.goto(page.url.split("#")[0] + "#fleet")
    page.wait_for_selector("#tablist .tab.named")
    # The quiet member has no tab, but it counts in the group's +N.
    page.click(".tab.named .cnt")
    assert page.inner_text(".tab.named .cnt") == "+3"
    page.click(".tab.named .cnt")
    page.wait_for_function("document.querySelectorAll('.tblock.grp .tab').length === 3")
    page.click("#tablist .tab.named .hn")
    page.wait_for_function(f"location.hash === '#g={key}'")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#cards .card")
    ids = page.eval_on_selector_all(
        "#cards .card[data-id]", "cs => cs.map((c) => c.dataset.id)"
    )
    assert sorted(ids) == sorted([a, b, c])
    assert page.locator(f"#cards .card[data-id='{d}']").count() == 0
    assert page.is_visible(f"#cards .card.quiet[data-id='{c}']")
    assert page.inner_text(".v-fleet .order h3") == name
    assert not page.is_visible("#band")
    assert page.errors == []


def test_a_handoff_keeps_the_group(server, page):  # noqa: F811
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    old = spawn(page, mcp("session_spawn", agent="opus", prompt="hello"))
    page.wait_for_function(
        "document.querySelectorAll('#tablist .tab[data-id]').length === 2"
    )
    key = group_key(page)
    [[head, ids]] = bar(page)
    assert head == key and old in ids
    kid = next(k for k in ids if k != old)
    page.fill("#input", "/ctx 342000")
    page.press("#input", "Enter")
    turns_done(page, 2)
    report(page, attention="done", line="Shipped.", handoff="Done: A. Next: B.")
    turns_done(page, 3)
    page.click("#replies .rp.hand >> text=continue fresh")
    page.wait_for_function("k => location.hash.slice(3) !== k", arg=old)
    new = page.evaluate("location.hash.slice(3)")
    page.wait_for_function(
        "k => !document.querySelector(`#tablist .tab[data-id='${k}']`)",
        arg=old,
        timeout=8000,
    )
    # The new session joins the old group, its child still inside, nothing
    # reordered: the block keeps its key and its name.
    assert group_key(page) == key
    [[head, ids]] = bar(page)
    assert head == key
    assert new in ids and set(ids) - {new} == {kid}
    assert page.errors == []


@pytest.fixture
def names_server(tmp_path, fake_claude, fake_opencode):
    from .test_browser import CONFIG

    (tmp_path / ".aegis.yaml").write_text(CONFIG + "group_names: {agent: opus}\n")
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def test_a_group_takes_its_generated_name_and_title(names_server, page):  # noqa: F811
    """#1047: a child joining names the group after the quiet, the title shows
    on hover and on the Fleet's group card."""
    page.goto(names_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, mcp("session_spawn", agent="opus", prompt="hello"))
    page.wait_for_function(
        "document.querySelectorAll('#tablist .tab[data-id]').length === 2"
    )
    page.wait_for_function(
        "document.querySelector('#tablist .tab.named .hn')?.textContent === 'crew-of-2'",
        timeout=40000,
    )
    tip = page.get_attribute("#tablist .tab.named", "title")
    assert "\ngroup of " in tip
    page.goto(names_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector(
        ".card.group .ttl:has-text('group of'), .gopen .gh .gt:has-text('group of')",
        timeout=8000,
    )
    if shots := os.environ.get("AEGIS_SHOTS"):
        out = Path(shots)
        out.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out / "desktop.png"))
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(out / "phone.png"))
    assert page.errors == []


def test_vertical_pointer_drags_keep_group_actions_and_cancel_on_layout_change(
    server,  # noqa: F811
    page,
):
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    session_tabs(page, "Vertical")
    page.wait_for_function(
        "!document.querySelector('#tablist .tab use[href=\"#g-work\"]')"
    )
    page.wait_for_function(BAR_JS, arg=[[key, [a, b, c]], [d, []]])

    def selector(sid):
        if sid == key:
            return "#tablist .tab.named"
        return f'#tablist [data-id="{sid}"]'

    def row(sid):
        return page.locator(selector(sid))

    row(a).hover()
    hover_card = page.locator(".tabcard:not([hidden])")
    hover_card.wait_for()
    tablist_box = page.locator("#tablist").bounding_box()
    assert hover_card.bounding_box()["x"] >= tablist_box["x"] + tablist_box["width"]

    def over(src, target, side):
        # A session patch can redraw the list between finding a node and
        # measuring it. Start the native gesture after the rows have settled.
        page.evaluate("window.dragRows = null")
        source_box, dest = page.wait_for_function(
            """selectors => {
              const rows = [...document.querySelectorAll('#tablist .tab')];
              const sample = window.dragRows;
              const now = performance.now();
              if (!sample || rows.length !== sample.rows.length ||
                  rows.some((row, i) => row !== sample.rows[i])) {
                window.dragRows = {rows, since: now};
                return false;
              }
              if (now - sample.since < 350) return false;
              // Resolve both rows and measure them in the same frame. A session
              // update can replace every tab between two bounding_box calls.
              const boxes = selectors.map(s => {
                const matches = document.querySelectorAll(s);
                if (matches.length !== 1) return false;
                const row = matches[0];
                return row.checkVisibility({visibilityProperty: true}) &&
                  row.getBoundingClientRect().toJSON();
              });
              return boxes.every(b => b && b.width && b.height) && boxes;
            }""",
            arg=[selector(src), selector(target)],
        ).json_value()
        page.mouse.move(
            source_box["x"] + 15, source_box["y"] + source_box["height"] / 2
        )
        page.mouse.down()
        page.mouse.move(
            source_box["x"] + 60, source_box["y"] + source_box["height"] / 2, steps=5
        )
        y = dest["y"] + (3 if side == "above" else dest["height"] - 3)
        page.mouse.move(dest["x"] + 30, y, steps=5)
        page.mouse.move(dest["x"] + 32, y)

    def move(src, target, side, expected):
        over(src, target, side)
        indicator = ".drop.drop-after" if side == "below" else ".drop:not(.drop-after)"
        row(target).and_(page.locator(indicator)).wait_for(timeout=3000)
        page.mouse.up()
        page.wait_for_function(BAR_JS, arg=expected)

    move(c, b, "above", [[key, [a, c, b]], [d, []]])
    move(c, b, "below", [[key, [a, b, c]], [d, []]])
    head = row(key)
    move(key, d, "below", [[d, []], [key, [a, b, c]]])
    move(key, d, "above", [[key, [a, b, c]], [d, []]])

    over(d, a, "above")
    row(a).and_(page.locator(".drop")).wait_for(timeout=3000)
    page.evaluate(
        """async (group) => {
          const { Connection } = await import('/static/js/protocol.js');
          const ready = Promise.withResolvers();
          const ws = new Connection(`ws://${location.host}/ws`, {
            onState: (state) => state === 'open' && ready.resolve(),
          });
          await ws.connect();
          await ready.promise;
          try { await ws.call('group.rename', { group, name: 'Renamed' }); }
          finally { ws.stop(); }
        }""",
        key.split("@", 1)[0],
    )
    playwright.expect(head).to_contain_text("Renamed")
    assert row(d).and_(page.locator(".dragging")).count() == 1
    next_box = row(b).bounding_box()
    target_box = row(a).bounding_box()
    page.mouse.move(next_box["x"] + 34, next_box["y"] + 8, steps=4)
    page.mouse.move(target_box["x"] + 34, target_box["y"] + 8, steps=4)
    row(a).and_(page.locator(".drop")).wait_for(timeout=3000)
    page.mouse.up()
    page.wait_for_function(BAR_JS, arg=[[key, [a, b, c, d]]])
    e = spawn(page)
    page.wait_for_function(BAR_JS, arg=[[key, [a, b, c, d]], [e, []]])
    group = page.locator("#tablist .tblock.grp").bounding_box()
    start = row(b).bounding_box()
    gap_y = (group["y"] + group["height"] + row(e).bounding_box()["y"]) / 2
    page.mouse.move(start["x"] + 15, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(start["x"] + 38, gap_y, steps=8)
    page.mouse.move(start["x"] + 40, gap_y)
    page.locator("#tablist.drop-gap").wait_for()
    page.mouse.up()
    page.wait_for_function(BAR_JS, arg=[[key, [a, c, d]], [b, []], [e, []]])

    over(c, c, "above")
    row(c).and_(page.locator(".nodrop")).wait_for(timeout=3000)
    page.mouse.up()
    expected = [[key, [a, c, d]], [b, []], [e, []]]
    assert bar(page) == expected
    over(d, c, "above")
    row(c).and_(page.locator(".drop")).wait_for(timeout=3000)
    page.locator("#sessions-toggle").evaluate("button => button.click()")
    assert page.locator("#tablist :is(.drop,.dragging,.nodrop)").count() == 0
    page.mouse.up()
    assert bar(page) == expected
    page.locator("#sessions-toggle").click()
    page.reload()
    page.wait_for_function(BAR_JS, arg=expected)
    page.set_viewport_size({"width": 1280, "height": 175})
    tablist = page.locator("#tablist")
    tablist.evaluate("list => list.scrollTop = 0")
    source = head.bounding_box()
    strip = tablist.bounding_box()
    assert row(e).bounding_box()["y"] > strip["y"] + strip["height"]
    page.mouse.move(source["x"] + 15, source["y"] + source["height"] / 2)
    page.mouse.down()
    page.mouse.move(source["x"] + 45, strip["y"] + strip["height"] - 5, steps=10)
    page.mouse.move(source["x"] + 47, strip["y"] + strip["height"] - 5)
    page.wait_for_function("document.querySelector('#tablist').scrollTop > 30")
    page.keyboard.press("Escape")
    page.mouse.up()
    assert bar(page) == expected
    assert page.errors == []


def test_folded_navigation_preserves_group_folds_and_reveals_the_selected_row(
    server,  # noqa: F811
    page,
):
    a, b, c, d = three_and_one(page, server)
    key = group_key(page)
    row_b = page.locator(f'#tablist [data-id="{b}"]')
    row_b.click(button="right")
    page.locator(".cmenu [data-id=quiet]").click()
    row_b.wait_for(state="detached")
    page.locator("#tablist .tab.named .cnt").click()
    fold = page.locator("#tablist .tab.named .cnt")
    assert fold.inner_text() == "+3"
    page.locator(f'#tablist [data-id="{a}"]').wait_for(state="detached")

    session_tabs(page, "Vertical")
    assert fold.inner_text() == "+3"
    page.locator("#tablist .tab.named").press("Enter")
    page.wait_for_function(f"location.hash === '#g={key}'")
    page.wait_for_selector("#a2[data-view=fleet] #cards .card")
    page.locator("#tab-fleet").click()
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.locator("#tablist.vertical").is_visible()
    target = [spawn(page) for _ in range(5)][-1]
    page.set_viewport_size({"width": 1280, "height": 225})
    page.locator("#sessions-toggle").click()
    page.click("#tab-more")
    page.locator(f'#switcher [data-id="{c}"]').click()
    page.wait_for_function(f"location.hash === '#s={c}'")
    assert page.locator("#tablist .tab.out.on").get_attribute("data-id") == c
    assert page.locator("#tablist").is_hidden()
    page.keyboard.press("Alt+p")
    page.locator(f'#switcher [data-id="{target}"]').click()
    page.wait_for_function(f"location.hash === '#s={target}'")
    page.evaluate("document.hasFocus = () => false")
    report(page, attention="needs_you", line="Which build?", replies=[])
    turns_done(page, 1)
    page.evaluate("delete document.hasFocus")
    page.locator(f'#tablist [data-id="{target}"] svg.ic.need').wait_for(
        state="attached"
    )
    assert page.locator("#tablist").is_hidden()
    reopen = page.get_by_role("button", name="Show sessions")
    reopen.press("Enter")
    page.wait_for_function("""() => {
      const list = document.querySelector('#tablist');
      const row = list.querySelector('.tab.on');
      return list.scrollTop > 0 && row.getBoundingClientRect().bottom <=
        list.getBoundingClientRect().bottom + 1;
    }""")
    assert page.evaluate("document.activeElement.id") == "sessions-toggle"
    assert fold.inner_text() == "+3"
    assert bar(page)[0] == [key, []]
    assert [d, []] in bar(page)
    assert page.errors == []
