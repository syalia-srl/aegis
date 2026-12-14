# ruff: noqa: F811  (pytest fixtures imported from other test modules)
"""The sign-in card in a browser (#946): a failed Claude turn opens it, the
official login runs in its terminal, the person answers it there, and the
waiting session restarts. aegis keeps no token and the card takes no secret."""

import pytest

from .test_browser import (  # noqa: F401
    CONFIG,
    Server,
    browser,
    online,
    page,
    settings_server,
    spawn,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]

CARD = ".row.sign_in .scard"


@pytest.fixture
def auth_server(tmp_path, fake_claude, fake_opencode):  # noqa: F811
    """A server whose fake Claude refuses every turn, so the card opens."""
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["FAKE_CLAUDE_AUTH_FAIL"] = "1"
    s.start()
    yield s
    s.stop()


def start_failing_turn(pg) -> None:
    """Spawn a session whose first turn fails to sign in; it never ends in
    "done in", so test_browser.spawn would wait for it."""
    online(pg)
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    pg.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    pg.fill("#sp-text", "hello")
    pg.click("#sp-go")
    pg.wait_for_selector("#a2[data-view=session]")


def test_the_card_hands_off_to_the_official_login_and_restarts_the_session(
    auth_server, page
):
    page.goto(auth_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    start_failing_turn(page)
    sid = page.evaluate("location.hash.slice(3)")
    page.wait_for_selector(f"{CARD} a:has-text('Open sign-in page')", timeout=15000)
    href = page.get_attribute(f"{CARD} a:has-text('Open sign-in page')", "href")
    assert href.startswith("https://claude.com/cai/oauth/authorize?")
    term = page.get_attribute(f"{CARD} a:has-text('Show terminal')", "href")
    assert term.startswith("#t=")
    # No field on the card takes a code or a token: the official login does.
    assert page.query_selector(f"{CARD} input[type=password]") is None
    assert "Paste a token" not in page.inner_text(CARD)
    assert "aegis never sees or keeps the token" in page.inner_text(CARD)

    page.set_viewport_size({"width": 390, "height": 800})
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 390, width
    page.set_viewport_size({"width": 1280, "height": 900})

    page.click(f"{CARD} a:has-text('Show terminal')")
    page.wait_for_selector("#a2[data-view=term]")
    page.click("#term-host")
    page.keyboard.type("FAKECODE")
    page.keyboard.press("Enter")
    page.goto(f"{auth_server.url}#s={sid}")
    page.wait_for_selector(f"{CARD}.gone:has-text('Signed in')", timeout=20000)
    assert "Restarted" in page.inner_text(CARD)
    assert "sk-ant-oat01" not in page.content()
    assert page.errors == []


def test_show_terminal_opens_the_official_login(auth_server, page):
    page.goto(auth_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    start_failing_turn(page)
    page.wait_for_selector(f"{CARD} a:has-text('Show terminal')", timeout=15000)
    page.click(f"{CARD} a:has-text('Show terminal')")
    page.wait_for_selector("#a2[data-view=term]")
    page.wait_for_function(
        "() => /Paste code here/.test(document.querySelector('#a2').innerText)",
        timeout=10000,
    )
    assert page.errors == []


def test_sign_in_in_settings_opens_the_card_in_the_last_session(settings_server, page):
    page.goto(settings_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page)
    page.keyboard.press("Alt+KeyS")
    page.wait_for_selector("#a2[data-view=settings]")
    row = '#set-harnesses .set-harness[data-harness="claude-code"]'
    page.wait_for_selector(f"{row} button:has-text('Sign in')")
    assert "its own sign-in" in page.inner_text(row)
    page.set_viewport_size({"width": 390, "height": 800})
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 390, width
    page.set_viewport_size({"width": 1280, "height": 900})
    page.click(f"{row} button:has-text('Sign in')")
    page.wait_for_selector("#a2[data-view=session]")
    assert page.evaluate("location.hash.slice(3)") == sid
    page.wait_for_selector(f"{CARD} a:has-text('Open sign-in page')", timeout=15000)
    assert page.errors == []


def test_opencode_go_is_picked_on_the_card_and_its_key_signs_in(settings_server, page):
    page.goto(settings_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.keyboard.press("Alt+KeyS")
    row = '#set-harnesses .set-harness[data-harness="opencode"]'
    page.wait_for_selector(f"{row} button:has-text('Sign in')")
    page.click(f"{row} button:has-text('Sign in')")
    chooser = page.locator(CARD).filter(has_text="Which OpenCode subscription")
    chooser.get_by_role("button", name="OpenCode Console", exact=True).wait_for(
        timeout=15000
    )
    chooser.get_by_role("button", name="OpenCode Go", exact=True).click()
    page.wait_for_selector(f"{CARD}:has-text('Paste your OpenCode Go API key')")
    assert page.query_selector(f"{CARD} a:has-text('Open sign-in page')") is None
    page.fill(f"{CARD} input[aria-label='sign-in code']", "sk-FAKEKEY")
    page.click(f"{CARD} button:has-text('Sign in')")
    page.wait_for_selector(f"{CARD}.gone:has-text('Signed in')", timeout=20000)
    assert "sk-FAKEKEY" not in page.content()
    assert page.errors == []
