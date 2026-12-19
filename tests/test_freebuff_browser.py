"""The Freebuff consent gate in a real browser, against a fake PTY CLI."""

import pytest

from .conftest import browser_slot
from .test_browser import CONFIG, Server, new_page, online, pick, picked

pytestmark = [pytest.mark.browser, pytest.mark.slow]

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def browser():
    with browser_slot(), playwright.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.errors = errors
    yield pg


@pytest.fixture
def freebuff_server(tmp_path, fake_claude, fake_opencode, fake_freebuff):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode, freebuff=fake_freebuff).start()
    yield s
    s.stop()


def test_freebuff_asks_on_the_first_enter_and_runs_after_accepting(
    freebuff_server, page
):
    page.goto(freebuff_server.url)
    online(page)
    page.set_default_timeout(10000)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    pick(page, "#sp-harness", "Freebuff")
    assert picked(page, "#sp-harness") == "freebuff"
    assert page.is_hidden("#sp-model")
    assert page.is_hidden("#sp-effort")
    assert picked(page, "#sp-permission") == "full"
    assert page.eval_on_selector(
        "#sp-permission", "el => el.options.map(o => o.value)"
    ) == ["full"]

    page.fill("#sp-text", "hello freebuff")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#chooser:not([hidden])")
    assert page.eval_on_selector("#chooser .q", "el => el.textContent") == (
        "Freebuff runs under Freebuff's conditions"
    )
    body = page.eval_on_selector("#chooser .b", "el => el.textContent")
    assert "autonomous" in body and "ad-supported" in body
    assert page.eval_on_selector("#a2", "el => el.dataset.view") == "spawn"

    # Cancel keeps the draft and starts nothing; accepting runs the prompt.
    page.click("#chooser .acts button[data-value=cancel]")
    page.wait_for_function("document.querySelector('#chooser').hidden")
    assert page.eval_on_selector("#a2", "el => el.dataset.view") == "spawn"
    assert page.input_value("#sp-text") == "hello freebuff"

    page.press("#sp-text", "Enter")
    page.wait_for_selector("#chooser:not([hidden])")
    page.click("#chooser .acts button[data-value=accept]")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function(
        "document.body.innerText.includes('answer: hello freebuff')", timeout=20000
    )
    assert not page.errors
