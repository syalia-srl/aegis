"""The client as a person uses it: headless Chromium against ``aegis serve``
started as a real process, with the fake claude behind it."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import pytest
from ruamel.yaml import YAML

from aegis.host import HostSampler

from .conftest import browser_slot

pytestmark = [pytest.mark.browser, pytest.mark.slow]

playwright = pytest.importorskip("playwright.sync_api")

# The browser logs the refused reconnects while a test restarts the server.
EXPECTED_CONSOLE = ("ERR_CONNECTION_REFUSED",)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Some browser cases assert the historical bridge contract. Their isolated
# server writes the old artifact record shape, while the shipped client and
# websocket handlers still do the rendering and delivery.
HISTORICAL_ARTIFACTS = """
import runpy
from aegis.artifacts import Board

land = Board.land

def historical(self, artifact, *args, **kwargs):
    artifact.canvas_version = 0
    return land(self, artifact, *args, **kwargs)

Board.land = historical
runpy.run_module("aegis", run_name="__main__")
"""


class Server:
    def __init__(
        self, root: Path, claude: str, opencode: str | None = None, *, historical=False
    ):
        self.root, self.claude, self.port = root, claude, _free_port()
        self.opencode = opencode
        self.historical = historical
        self.module = "aegis"
        self.releases = root / "pypi.json"
        self.env: dict[str, str] = {}
        self.args: list[str] = []
        self.proc = None
        self.url = ""

    def environ(self) -> dict[str, str]:
        # Off the network: the latest release is whatever this file says. Off
        # the desktop: a click on Open natively must not launch real apps.
        hidden = ("DISPLAY", "WAYLAND_DISPLAY", "AEGIS_OPENER")
        # The push tests' fake endpoint is https://127.0.0.1:9, a closed port,
        # let through as a self-hosted push service would be (push.py).
        env = {k: v for k, v in os.environ.items() if k not in hidden}
        return (
            env
            | {
                "AEGIS_RELEASES_URL": self.releases.as_uri(),
                "AEGIS_PUSH_HOSTS": "127.0.0.1",
            }
            | self.env
        )

    def start(self) -> "Server":
        self.proc = subprocess.Popen(
            [
                sys.executable,
                *(
                    ["-c", HISTORICAL_ARTIFACTS]
                    if self.historical
                    else ["-m", self.module]
                ),
                "serve",
                "--root",
                str(self.root),
                "--port",
                str(self.port),
                "--claude",
                self.claude,
                *(["--opencode", self.opencode] if self.opencode else []),
                "--log-level",
                "info",
                *self.args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=self.environ(),
        )
        deadline = time.monotonic() + 45
        self.url = ""
        while not self.url and time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if line == "" and self.proc.poll() is not None:
                break
            if m := re.search(r"open (http://\S+)", line):
                self.url = m.group(1)
        if not self.url and self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        assert self.url, "aegis serve printed no URL"
        # Read the rest of the log from here on: a pipe nobody reads fills at
        # 64 KB, and the server's next log line (a long prompt is logged
        # whole) then blocks its event loop.
        self.lines: list[str] = []
        self.drain = threading.Thread(
            target=self.lines.extend, args=(self.proc.stdout,), daemon=True
        )
        self.drain.start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.1).close()
                return self
            except OSError:
                time.sleep(0.05)
        raise AssertionError("aegis serve is not listening")

    output = ""

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
            self.drain.join(timeout=10)
            self.output += "".join(self.lines)


AGENTS = (
    "default_agent: opus\nagents:\n  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    "  deepseek: {provider: opencode, model: opencode-go/fake-pro, effort: high, permission: full}\n"
)
# `aegis serve` reads the machine running the tests: on a loaded host every
# session would be told about it, so no notice fires unless a test asks. The
# same holds for a session's own status and for the silent-turn nudge: the
# fake ends its turns without turn_end, and either would add rows (#522).
CONFIG = (
    "notices: {disk: false, memory: false, cpu: false, quota: false,"
    " plan: false, monitors: false, queues: false, status: false}\n"
    "nudges: {silent_s: false}\n" + AGENTS
)


@pytest.fixture
def server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


@pytest.fixture
def historical_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode, historical=True).start()
    yield s
    s.stop()


class Linked:
    """Two servers, alpha linked to beta through `aegis link add`."""

    def __init__(self, root: Path, claude: str, opencode: str, *, historical=False):
        self.beta = Server(root / "beta", claude, opencode, historical=historical)
        self.alpha = Server(root / "alpha", claude, opencode, historical=historical)
        for s, name in ((self.beta, "beta"), (self.alpha, "alpha")):
            s.root.mkdir()
            (s.root / ".aegis.yaml").write_text(CONFIG)
            s.args = ["--name", name]

    def start(self) -> "Linked":
        self.beta.start()
        token = (self.beta.root / ".aegis" / "state" / "token").read_text().strip()
        base = f"http://127.0.0.1:{self.beta.port}"
        link = subprocess.run(
            [sys.executable, "-m", "aegis", "link", "add", "beta", base,
             "--root", str(self.alpha.root), "--as", "alpha"],
            input=token + "\n", capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        assert link.returncode == 0, link.stdout + link.stderr
        self.alpha.start()
        return self

    def stop(self) -> None:
        self.alpha.stop()
        self.beta.stop()


@pytest.fixture
def linked(tmp_path: Path, fake_claude: str, fake_opencode: str):
    pair = Linked(tmp_path, fake_claude, fake_opencode).start()
    yield pair
    pair.stop()


@pytest.fixture
def historical_linked(tmp_path: Path, fake_claude: str, fake_opencode: str):
    pair = Linked(tmp_path, fake_claude, fake_opencode, historical=True).start()
    yield pair
    pair.stop()


@pytest.fixture
def recap_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "recap: {agent: opus}\n")
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


@pytest.fixture
def btw_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: {agent: opus}\n")
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


@pytest.fixture
def quota_server(tmp_path: Path, fake_claude: str):
    (tmp_path / ".aegis.yaml").write_text(
        "default_agent: opus\nagents:\n  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    )
    s = Server(tmp_path, fake_claude)
    s.module = "tests.quota_browser_server"
    s.start()
    yield s
    s.stop()


@pytest.fixture
def browser():
    with browser_slot(), playwright.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def new_page(browser, errors: list):
    pg = browser.new_page(viewport={"width": 1280, "height": 800})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on(
        "console",
        lambda m: (
            m.type == "error"
            and not any(x in m.text for x in EXPECTED_CONSOLE)
            and errors.append(m.text)
        ),
    )
    pg.on("dialog", lambda d: d.accept())
    return pg


@pytest.fixture
def page(browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.errors = errors
    yield pg


def turns_done(pg, n: int) -> None:
    pg.wait_for_function(
        "n => [...document.querySelectorAll('.row.sys .body, .row.error .body')]"
        ".filter(b => /^(done in|interrupted)/.test(b.textContent)).length >= n",
        arg=n,
        timeout=8000,
    )


def online(pg) -> None:
    """Wait until the page's socket is open. Until then + does nothing, and
    goto returns at the load event, before it opens (#809)."""
    pg.wait_for_selector("#conn-dot.ready", state="attached")


def spawn(pg, prompt: str | None = None) -> str:
    online(pg)
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    pg.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    if prompt:
        pg.fill("#sp-text", prompt)
    # The button, not Enter: on a touch screen Enter adds a line.
    pg.click("#sp-go")
    pg.wait_for_selector("#a2[data-view=session]")
    if prompt:
        turns_done(pg, 1)
    return pg.evaluate("location.hash.slice(3)")


def test_spawn_waits_for_the_socket(server, page):
    # #809: goto returns at the load event; a click on + before the socket is
    # open does nothing. The client's first send, its hello, is held 2 s here.
    page.add_init_script(
        """(() => { const send = WebSocket.prototype.send; let first = true;
        WebSocket.prototype.send = function (d) { if (first) { first = false;
          setTimeout(() => send.call(this, d), 2000); } else send.call(this, d); }; })()"""
    )
    page.goto(server.url)
    page.set_default_timeout(8000)
    assert spawn(page)


def pick(pg, sel: str, text: str) -> None:
    """Type into a pick-chip and take its first match."""
    pg.click(f"{sel} input")
    pg.fill(f"{sel} input", text)
    pg.press(f"{sel} input", "Enter")


def picked(pg, sel: str) -> str:
    return pg.evaluate(f"document.querySelector('{sel}').value")


def test_spawn_web_provider_shows_the_terms_refusal(server, page):
    page.goto(server.url)
    online(page)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    choices = page.eval_on_selector("#sp-harness", "el => el.options.map(o => o.value)")
    assert {"web-gemini", "web-deepseek", "web-qwen", "web-chatgpt"} <= set(choices)
    pick(page, "#sp-harness", "Qwen")
    assert picked(page, "#sp-harness") == "web-qwen"
    assert picked(page, "#sp-model") == "web"
    assert page.is_hidden("#sp-model")
    assert page.is_hidden("#sp-effort")
    pick(page, "#sp-harness", "Claude Code")
    assert picked(page, "#sp-model") == "opus"
    assert page.is_visible("#sp-effort")
    pick(page, "#sp-harness", "Qwen")
    page.fill("#sp-text", "Find a source for this research task")
    page.click("#sp-go")
    page.wait_for_selector('.toast.error .msg:has-text("Qwen web is unavailable")')
    assert page.eval_on_selector("#a2", "el => el.dataset.view") == "spawn"
    assert not page.errors


def set_theme(pg, name: str) -> None:
    """Pick a theme in Settings' "This browser" section, then go back to the
    view the page was on."""
    back = pg.evaluate("location.hash")
    pg.click("#settings-btn")
    # Settings redraws, chip and all, once config.detect answers: pick after.
    pg.wait_for_selector("#a2[data-view=settings] .set-harness")
    pick(pg, "#set-theme", name)
    pg.wait_for_function("t => document.documentElement.dataset.theme === t", arg=name)
    pg.evaluate("h => { location.hash = h; }", back)
    pg.wait_for_function("h => location.hash === h", arg=back)


def test_the_composer_overrides_a_chip_resets_it_and_spawns_with_the_first_message(
    server, page
):
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    assert picked(page, "#sp-model") == "opus"
    assert page.is_hidden("#sp-reset")
    assert page.is_hidden("#sp-server")  # no linked server, no server chip
    # As in a session (#315): the chips on one line under the box, the
    # buttons inside it.
    tops = page.eval_on_selector_all(
        "#spawn .pick", "els => els.map(e => e.getBoundingClientRect().top)"
    )
    assert max(tops) - min(tops) < 4, tops
    assert page.locator("#spawn .box .pick").count() == 0
    assert page.locator("#spawn .box #sp-go").count() == 1
    assert (
        min(tops)
        >= page.locator("#spawn .box").bounding_box()["y"]
        + page.locator("#spawn .box").bounding_box()["height"]
    )

    pick(page, "#sp-model", "sonnet")
    assert page.input_value("#sp-agent input") == "opus*"
    assert "diff" in page.get_attribute("#sp-model", "class")
    page.click("#sp-reset")
    assert picked(page, "#sp-model") == "opus"
    assert page.input_value("#sp-agent input") == "opus"
    assert page.is_hidden("#sp-reset")

    page.fill("#sp-text", "/argv")
    page.press("#sp-text", "Shift+Enter")
    assert page.evaluate("document.querySelector('#a2').dataset.view") == "spawn"
    page.fill("#sp-text", "/argv")
    pick(page, "#sp-effort", "max")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    # textContent, not innerText: rows far from the viewport skip rendering
    # (content-visibility:auto), and innerText leaves skipped rows out.
    text = page.text_content("#entries")
    assert "/argv" in text and '"--effort", "max"' in text

    page.click("#tab-fleet")
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.inner_text(".card .ln b") == "opus*"
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    assert picked(page, "#sp-effort") == "high", "a spawn clears the overrides"
    assert page.input_value("#sp-text") == ""
    assert page.errors == []


def test_the_chips_filter_as_you_type_and_a_long_model_keeps_the_send_button_in_the_corner(
    server, page
):
    (server.root / ".aegis.yaml").write_text(
        CONFIG
        + "  fable: {harness: claude-code, model: claude-fable-5-1, effort: high, permission: full}\n"
    )
    page.set_viewport_size({"width": 560, "height": 720})
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function(
        "document.querySelector('#sp-agent').options.some(o => o.value === 'fable')"
    )
    assert page.evaluate("document.querySelectorAll('select, datalist').length") == 0

    pick(page, "#sp-agent", "fab")
    assert picked(page, "#sp-agent") == "fable"
    assert picked(page, "#sp-model") == "claude-fable-5-1"
    # The send button keeps the box's bottom-right corner (#207), and the
    # chips stay under the box, inside its width, however long the model.
    send = page.evaluate(
        "document.querySelector('#sp-go').getBoundingClientRect().toJSON()"
    )
    box = page.evaluate(
        "document.querySelector('#spawn .box').getBoundingClientRect().toJSON()"
    )
    chips = page.evaluate(
        "[...document.querySelectorAll('#spawn .pick')].map(e => e.getBoundingClientRect().toJSON())"
    )
    assert all(c["top"] >= box["bottom"] for c in chips), (box, chips)
    assert all(c["right"] <= box["right"] + 1 for c in chips), (box, chips)
    assert box["right"] - send["right"] < 20, (box, send)
    assert box["bottom"] - send["bottom"] < 20, (box, send)

    # Esc keeps the value; the arrows walk the list; a click takes a row.
    page.click("#sp-effort input")
    page.fill("#sp-effort input", "max")
    page.press("#sp-effort input", "Escape")
    assert picked(page, "#sp-effort") == "high"
    assert page.input_value("#sp-effort input") == "effort high"
    page.press("#sp-permission input", "ArrowDown")
    page.press("#sp-permission input", "ArrowDown")
    page.press("#sp-permission input", "Enter")
    assert picked(page, "#sp-permission") == "read"
    page.click("#sp-effort input")
    page.click("#sp-effort .opt:has-text('effort low')")
    assert picked(page, "#sp-effort") == "low"
    # The model chip takes an id no option names.
    pick(page, "#sp-model", "claude-opus-5-5")
    assert picked(page, "#sp-model") == "claude-opus-5-5"
    assert page.input_value("#sp-agent input") == "fable*"
    assert page.errors == []


def test_enter_in_the_model_or_cwd_field_moves_to_the_message_and_spawns_nothing(
    server, page
):
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    page.fill("#sp-text", "half written")
    for field in ("#sp-model input", "#sp-cwd"):
        page.focus(field)
        page.press(field, "Enter")
        assert page.evaluate("document.activeElement.id") == "sp-text"
    page.wait_for_timeout(300)  # a spawn would have switched the view by now
    assert page.evaluate("document.querySelector('#a2').dataset.view") == "spawn"
    assert page.evaluate("document.querySelectorAll('#tablist .tab').length") == 0


@pytest.fixture
def catalog_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    """A server whose Claude catalog lists a model no alias or agent names."""
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["FAKE_CLAUDE_EXTRA_MODEL"] = "claude-fable-5-1"
    s.start()
    yield s
    s.stop()


def model_rows(pg) -> list[str]:
    return pg.eval_on_selector_all(
        "#sp-model .opt .lbl", "els => els.map(e => e.textContent)"
    )


def test_the_model_chip_offers_every_model_claude_can_run_and_nothing_it_cannot(
    catalog_server, page
):
    """#172: the list is Claude's own catalog, not a fixed set of aliases."""
    page.goto(catalog_server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    page.wait_for_function(
        "document.querySelector('#sp-model').options.some(o => o.value === 'claude-fable-5-1')"
    )
    page.click("#sp-model input")
    # `fable` is an alias the CLI no longer lists, and `retired` is disabled.
    assert model_rows(page) == ["opus", "sonnet", "haiku", "claude-fable-5-1"]
    assert page.inner_text("#sp-model .opt.on .lbl") == "opus", (
        "the agent's model is current"
    )
    page.click("#sp-model .opt:has-text('claude-fable-5-1')")
    assert picked(page, "#sp-model") == "claude-fable-5-1"
    assert "diff" in page.get_attribute("#sp-model", "class")
    assert page.input_value("#sp-agent input") == "opus*"
    page.fill("#sp-text", "/argv")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    assert '"--model", "claude-fable-5-1"' in page.inner_text("#entries")
    assert page.errors == []


def test_the_model_chip_lists_what_opencode_can_reach_and_filters_it(server, page):
    """#241: an OpenCode agent's chip lists the models its catalog holds."""
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    pick(page, "#sp-agent", "deepseek")
    assert picked(page, "#sp-model") == "opencode-go/fake-pro"
    page.wait_for_function(
        "document.querySelector('#sp-model').options.some(o => o.value === 'opencode-go/fake-plain')"
    )
    page.click("#sp-model input")
    assert sorted(model_rows(page)) == [
        "opencode-go/fake-flash",
        "opencode-go/fake-plain",
        "opencode-go/fake-pro",
        "opencode-go/fake-video",
    ]
    assert page.inner_text("#sp-model .opt.on .lbl") == "opencode-go/fake-pro"
    page.fill("#sp-model input", "fake flash")
    assert model_rows(page)[-1] == "opencode-go/fake-flash", model_rows(page)
    page.fill("#sp-model input", "flash")
    assert model_rows(page)[-1] == "opencode-go/fake-flash"
    page.press("#sp-model input", "Enter")
    assert picked(page, "#sp-model") == "opencode-go/fake-flash"
    assert "diff" in page.get_attribute("#sp-model", "class")
    assert page.input_value("#sp-agent input") == "deepseek*"
    page.fill("#sp-text", "hello")
    page.click("#sp-go")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    for prefix in ("/model ", "/spawn deepseek --model ", "/handoff --model "):
        page.fill("#input", prefix + "fake flash")
        page.wait_for_function(
            "[...document.querySelectorAll('#cmd-menu .cmd-row .nm')]"
            ".some(n => n.textContent === 'opencode-go/fake-flash')",
            timeout=5000,
        )
        assert menu_rows(page) == ["opencode-go/fake-flash"]
        page.press("#input", "Tab")
        assert page.input_value("#input") == prefix + "opencode-go/fake-flash "
    page.fill("#input", "/spawn deepseek --model opencode-go/fake-flash fake plain")
    assert menu_rows(page) == []
    assert page.errors == []


# Sample scores, not Artificial Analysis data: the packaged file changes with each refresh.
RANKING = {
    "source": "Artificial Analysis",
    "url": "https://artificialanalysis.ai",
    "refreshed": "2026-10-18",
    "models": {
        "opus": {"coding": 72.0, "intelligence": 75.3,
                 "price_in": 15.0, "price_out": 75.0},
        "sonnet": {"coding": 64.1, "intelligence": 68.0,
                   "price_in": 3.0, "price_out": 15.0},
        # The Coding Index disagrees with the Intelligence Index, which orders.
        "opencode-go/fake-flash": {"coding": 30.0, "intelligence": 54.0,
                                   "price_in": 0.6, "price_out": 2.5},
        "opencode-go/fake-pro": {"coding": 45.0, "intelligence": 50.1},
        "opencode-go/fake-plain": {"coding": 60.0, "intelligence": None},
    },
}  # fmt: skip


@pytest.fixture
def ranked_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    """A server that reads RANKING in place of the packaged models.json."""
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    (tmp_path / "models.json").write_text(json.dumps(RANKING))
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["AEGIS_MODELS_FILE"] = str(tmp_path / "models.json")
    # Both fake CLIs are passed explicitly. Hide any other locally installed CLIs.
    s.env["PATH"] = str(tmp_path)
    s.start()
    yield s
    s.stop()


def chips(pg, sel: str) -> dict[str, str]:
    """Each open option's label and the chip beside it."""
    return dict(
        pg.eval_on_selector_all(
            f"{sel} .opt",
            "els => els.map(e => [e.querySelector('.lbl').textContent,"
            " e.querySelector('.meta')?.textContent ?? ''])",
        )
    )


def test_model_options_show_rank_score_and_price(ranked_server, page):
    page.goto(ranked_server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    page.wait_for_function(
        "document.querySelector('#sp-model').options.some(o => o.meta)"
    )
    page.click("#sp-model input")
    assert chips(page, "#sp-model")["opus"] == "#1 · 75.3 · $15 / $75"
    assert chips(page, "#sp-model")["haiku"] == "unranked"  # no score, no price
    page.press("#sp-model input", "Escape")
    pick(page, "#sp-agent", "deepseek")
    page.wait_for_function(
        "document.querySelector('#sp-model').options.some(o => o.meta)"
    )
    page.click("#sp-model input")
    got = chips(page, "#sp-model")
    assert got["opencode-go/fake-flash"] == "#1 · 54.0 · free"
    assert got["opencode-go/fake-pro"] == "#2 · 50.1 · $1 / $4"
    assert got["opencode-go/fake-video"] == "unranked · free"  # costs nothing
    # A Coding Index without an Intelligence Index is unranked.
    assert got["opencode-go/fake-plain"] == "unranked · $1 / $4"
    page.press("#sp-model input", "Escape")

    page.keyboard.press("Alt+KeyS")
    row = '.set-agent[data-row="agents.deepseek"] pick-chip[name=add-model]'
    page.wait_for_selector(row)
    page.wait_for_function(f"document.querySelector('{row}').options.some(o => o.meta)")
    page.click(f"{row} input")
    got = chips(page, row)
    assert got["Fake Flash"] == "#1 · 54.0 · free"
    assert got["Fake Video"] == "unranked · free"
    opus = '.set-agent[data-row="agents.opus"] pick-chip[name=add-model]'
    page.click(f"{opus} input")
    assert chips(page, opus)["Sonnet"] == "#2 · 68.0 · $3 / $15"
    assert page.errors == []


def model_view_rows(pg) -> list[str]:
    return pg.eval_on_selector_all(
        "#set-models .set-mrow[data-model]",
        "els => els.map(e => e.dataset.model === 'web' ? e.title : e.dataset.model)",
    )


def test_models_view_filters_and_sorts(ranked_server, page):
    page.goto(ranked_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.keyboard.press("Alt+KeyS")
    page.wait_for_selector("#set-models .set-mrow[data-model]")
    web_models = ["Gemini web", "DeepSeek web", "Qwen web", "ChatGPT web"]
    # In use first, then by Intelligence Index; unranked ones last, in catalog
    # order, fake-plain too though it has a Coding Index.
    assert model_view_rows(page) == [
        "opus",
        "opencode-go/fake-pro",
        "sonnet",
        "opencode-go/fake-flash",
        "haiku",
        "opencode-go/fake-video",
        "opencode-go/fake-plain",
        *web_models,
    ]
    assert page.eval_on_selector_all(
        "#set-models .set-mrow.use", "els => els.map(e => e.dataset.model)"
    ) == ["opus", "opencode-go/fake-pro"]
    opus = '#set-models .set-mrow[data-model="opus"]'
    assert page.inner_text(f"{opus} .by") == "opus #1"
    assert page.inner_text(f"{opus} .pr") == "$15 / $75"
    pro = '#set-models .set-mrow[data-model="opencode-go/fake-pro"]'
    assert page.inner_text(f"{pro} .rk") == "#2"
    plain = '#set-models .set-mrow[data-model="opencode-go/fake-plain"]'
    assert page.inner_text(f"{plain} .ci") == "60.0"
    assert page.inner_text(f"{plain} .ii") == "unranked"

    web_rows = page.locator('#set-models .set-mrow[data-model="web"]')
    assert web_rows.locator(".h").all_text_contents() == web_models
    assert web_rows.locator(".pr").all_text_contents() == ["—"] * 4
    pick(page, "#set-models pick-chip[name=models-harness]", "Gemini web")
    assert model_view_rows(page) == ["Gemini web"]
    pick(page, "#set-models pick-chip[name=models-harness]", "OpenCode")
    assert model_view_rows(page) == [
        "opencode-go/fake-pro",
        "opencode-go/fake-flash",
        "opencode-go/fake-video",
        "opencode-go/fake-plain",
    ]
    pick(page, "#set-models pick-chip[name=models-harness]", "all")
    pick(page, "#set-models pick-chip[name=models-price]", "free only")
    assert model_view_rows(page) == ["opencode-go/fake-flash", "opencode-go/fake-video"]
    pick(page, "#set-models pick-chip[name=models-price]", "any price")

    pick(page, "#set-models pick-chip[name=models-sort]", "Coding Index")
    assert model_view_rows(page)[:4] == [
        "opus",
        "sonnet",
        "opencode-go/fake-plain",
        "opencode-go/fake-pro",
    ]
    pick(page, "#set-models pick-chip[name=models-sort]", "price")
    assert model_view_rows(page) == [
        "opencode-go/fake-flash",
        "opencode-go/fake-video",
        "opencode-go/fake-pro",
        "opencode-go/fake-plain",
        "sonnet",
        "opus",
        "haiku",
        *web_models,
    ]

    attr = page.locator("#set-models .set-attr")
    assert attr.inner_text() == "Scores by Artificial Analysis, refreshed 2026-10-18"
    assert attr.locator("a").get_attribute("href") == "https://artificialanalysis.ai"

    # On a phone each row stacks and nothing scrolls sideways.
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate(
        "(() => { const b = document.querySelector('#set-models');"
        " return b.scrollWidth <= b.clientWidth; })()"
    )
    assert page.is_hidden("#set-models .set-mrow.hd")
    assert page.errors == []


CASCADE_EDIT = (
    "notices: {disk: false, memory: false, cpu: false, quota: false}\n"
    "default_agent: cheap\nagents:\n"
    "  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    "  cheap:  # kept across a save\n"
    "    harness: opencode\n"
    "    models: [opencode-go/fake-pro, opencode-go/fake-flash, opencode-go/fake-plain]\n"
    "    effort: high\n    permission: full\n"
)


@pytest.fixture
def cascade_edit_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    """RANKING's scores, and fake-pro exhausted so a turn on it cools it."""
    (tmp_path / ".aegis.yaml").write_text(CASCADE_EDIT)
    (tmp_path / "models.json").write_text(json.dumps(RANKING))
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["AEGIS_MODELS_FILE"] = str(tmp_path / "models.json")
    s.env["FAKE_OPENCODE_EXHAUSTED"] = "opencode-go/fake-pro"
    yield s.start()
    s.stop()


def cascade_rows(pg, card: str) -> list[str]:
    return pg.eval_on_selector_all(
        f"{card} .set-casc li", "els => els.map(e => e.dataset.model)"
    )


def test_cascade_editor_reorders_adds_sorts_and_saves(cascade_edit_server, page):
    srv = cascade_edit_server
    page.goto(srv.url)
    spawn(page, "hello")  # fake-pro answers 429: it cools, flash takes the turn
    assert "Continuing on opencode-go/fake-flash." in page.text_content("#entries")
    page.keyboard.press("Alt+KeyS")
    card = '.set-agent[data-row="agents.cheap"]'
    page.wait_for_selector(f"{card} .set-casc .set-attr")
    pro, flash, plain = (f"opencode-go/fake-{m}" for m in ("pro", "flash", "plain"))
    assert cascade_rows(page, card) == [pro, flash, plain]
    warn = f"{card} .set-casc-warn"
    assert page.inner_text(warn) == f"{pro} (50.1) is above {flash} (54.0)"
    row = f'{card} .set-casc li[data-model="{pro}"]'
    assert "cool" in page.get_attribute(row, "class")
    assert re.search(r"cooling until \d\d:\d\d", page.inner_text(row))
    assert (
        page.inner_text(f'{card} .set-casc li[data-model="{plain}"] .sc') == "unranked"
    )
    attr = page.locator(f"{card} .set-attr")
    assert attr.inner_text() == "Scores by Artificial Analysis, refreshed 2026-10-18"
    assert attr.locator("a").get_attribute("href") == "https://artificialanalysis.ai"

    page.click(f'{card} .set-casc li[data-model="{flash}"] button[data-a=up]')
    assert cascade_rows(page, card) == [flash, pro, plain]
    assert page.inner_text(warn) == ""
    page.click(f'{card} .set-casc li[data-model="{pro}"] button[data-a=rm]')
    assert cascade_rows(page, card) == [flash, plain]

    # "Add model" offers the rest of the catalog, each with its chip.
    add = f"{card} pick-chip[name=add-model]"
    page.click(f"{add} input")
    got = chips(page, add)
    assert got["Fake Pro"] == "#2 · 50.1 · $1 / $4"
    assert "Fake Flash" not in got and "Fake Plain" not in got
    page.press(f"{add} input", "Escape")
    pick(page, add, "Fake Pro")
    assert cascade_rows(page, card) == [flash, plain, pro]
    assert page.inner_text(warn) == f"{plain} (unranked) is above {pro} (50.1)"
    page.click(f"{card} .set-casc-sort")
    assert cascade_rows(page, card) == [flash, pro, plain]
    assert page.inner_text(warn) == ""

    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    text = (srv.root / ".aegis.yaml").read_text()
    assert YAML(typ="safe").load(text)["agents"]["cheap"]["models"] == [
        flash,
        pro,
        plain,
    ]
    assert "# kept across a save" in text

    # Down to one model: the last one cannot be removed.
    for m in (pro, plain):
        page.click(f'{card} .set-casc li[data-model="{m}"] button[data-a=rm]')
    assert cascade_rows(page, card) == [flash]
    assert page.is_disabled(f"{card} .set-casc li button[data-a=rm]")
    # A one-model agent that names a model with model: gains a list.
    opus = '.set-agent[data-row="agents.opus"]'
    pick(page, f"{opus} pick-chip[name=add-model]", "Sonnet")
    assert cascade_rows(page, opus) == ["opus", "sonnet"]
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    data = YAML(typ="safe").load((srv.root / ".aegis.yaml").read_text())
    # A file that wrote the agent as models: keeps it a list (config.py's
    # _set_agent); one that wrote model: is written models: from two on.
    assert data["agents"]["cheap"]["models"] == [flash]
    assert "model" not in data["agents"]["opus"]
    assert data["agents"]["opus"]["models"] == ["opus", "sonnet"]

    # A new harness clears the list to one empty pick.
    pick(page, f"{opus} pick-chip[name=harness]", "OpenCode")
    assert cascade_rows(page, opus) == []
    page.click(f"{opus} pick-chip[name=add-model] input")
    assert "Fake Flash" in chips(page, f"{opus} pick-chip[name=add-model]")
    page.press(f"{opus} pick-chip[name=add-model] input", "Escape")

    # On a phone the rows stack and nothing scrolls sideways.
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate(
        "(() => { const b = document.querySelector('.set-agent[data-row=\"agents.cheap\"]');"
        " return b.scrollWidth <= b.clientWidth; })()"
    )
    assert page.errors == []


def test_the_first_message_grows_until_the_form_fills_the_view(server, page):
    # #384: the box was three lines tall whatever was typed, so the fourth
    # scrolled inside it with the view mostly empty around the form.
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_selector("#a2[data-view=spawn]")
    box = "document.querySelector('#sp-text')"
    empty = page.evaluate(f"{box}.clientHeight")
    page.fill("#sp-text", "\n".join(f"line {i}" for i in range(8)))
    assert page.evaluate(f"{box}.clientHeight") > empty
    assert page.evaluate(f"{box}.scrollHeight <= {box}.clientHeight")
    page.fill("#sp-text", "\n".join(f"line {i}" for i in range(200)))
    # Now it scrolls inside, and the form fills the view without overflowing it.
    assert page.evaluate(f"{box}.scrollHeight > {box}.clientHeight")
    view = "document.querySelector('.v-spawn')"
    # Hint rows arrive asynchronously; ResizeObserver updates the available room.
    page.wait_for_function(f"{view}.scrollHeight <= {view}.clientHeight")
    wide = page.viewport_size
    # The text and, under it, its buttons (#575).
    assert page.evaluate(f"{box}.closest('.box').clientHeight") > wide["height"] * 0.6
    # A phone, or a keyboard coming up: the box shrinks to the new room.
    page.set_viewport_size({"width": 390, "height": 600})
    page.wait_for_function(f"{view}.scrollHeight <= {view}.clientHeight")
    # 271 px of 600: the header's two rows (#631) take the rest.
    assert page.evaluate(f"{box}.clientHeight") > 260
    page.set_viewport_size(wide)
    page.fill("#sp-text", "")
    assert page.evaluate(f"{box}.clientHeight") == empty


def test_text_past_one_line_takes_the_whole_width_and_the_buttons_drop_under_it(
    server, page
):
    # #575: the buttons sat beside the text, so every line of it lost their width.
    rect = lambda sel: page.locator(sel).bounding_box()  # noqa: E731
    stacked = "(sel) => document.querySelector(sel).closest('.box').classList.contains('stacked')"
    page.goto(server.url)
    spawn(page)
    for text, go in (("#input", "#send"), ("#sp-text", "#sp-go")):
        if text == "#sp-text":
            page.click("#tab-add")
            page.wait_for_selector("#a2[data-view=spawn]")
        page.fill(text, "one line")
        assert not page.evaluate(stacked, text)
        assert rect(go)["x"] > rect(text)["x"] + rect(text)["width"] - 1
        # A text that fits the whole width but not the width beside the buttons
        # stacks, and stays stacked when measured again: no flip back and forth.
        page.fill(text, "")
        words = ""
        while not page.evaluate(stacked, text):
            words += "word "
            page.fill(text, words)
            assert len(words) < 2000
        assert page.evaluate(stacked, text)
        page.evaluate("window.dispatchEvent(new Event('resize'))")
        page.dispatch_event(text, "input")
        assert page.evaluate(stacked, text)
        t, b = rect(text), rect(go)
        whole = page.evaluate(
            "(sel) => document.querySelector(sel).closest('.box').clientWidth", text
        )
        assert t["width"] >= whole - 1, (t, whole)
        assert b["y"] >= t["y"] + t["height"] - 1, "the buttons sit under the text"
        page.fill(text, "")
        assert not page.evaluate(stacked, text)


def test_on_a_phone_the_focused_box_opens_two_lines_wide(server, browser):
    """#707: on a phone the empty box was one row beside five buttons, about
    130 px wide; its placeholder wrapped under the edge, a scroll bar showed,
    and a tap into it changed nothing."""
    errors: list = []
    page = phone(browser, errors)
    page.goto(server.url)
    spawn(page, "first")
    turns_done(page, 1)
    stacked = (
        "document.querySelector('#input').closest('.box').classList.contains('stacked')"
    )
    box = "document.querySelector('#input')"
    rect = lambda sel: page.locator(sel).bounding_box()  # noqa: E731
    assert page.get_attribute("#input", "placeholder") == ""
    assert not page.evaluate(stacked)
    page.tap("#input")
    page.wait_for_function(stacked)
    t, b = rect("#input"), rect("#send")
    assert t["height"] >= 64, t
    assert b["y"] >= t["y"] + t["height"] - 1, (t, b)
    assert page.evaluate(f"getComputedStyle({box}).overflowY") == "hidden"
    # A tap on a button keeps the focus, so the box stays open under the finger.
    page.tap("#send")
    assert page.evaluate(f"document.activeElement === {box}")
    assert page.evaluate(stacked)
    # Away from the box, an empty one closes back to a row.
    page.evaluate(f"{box}.blur()")
    page.wait_for_function(f"!{stacked}")
    # Only text taller than its room scrolls.
    page.fill("#input", "\n".join(f"line {i}" for i in range(80)))
    assert page.evaluate(f"getComputedStyle({box}).overflowY") == "auto"
    assert errors == []


def test_a_failed_spawn_keeps_the_text_and_says_why(server, page):
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value === 'opus'")
    page.fill("#sp-cwd", "/")
    page.fill("#sp-text", "keep me")
    page.press("#sp-text", "Enter")
    page.wait_for_selector(".toast.error .msg >> text=outside")
    assert page.input_value("#sp-text") == "keep me"
    assert page.evaluate("document.querySelector('#a2').dataset.view") == "spawn"


def tab_ids(pg) -> list[str]:
    return pg.evaluate(
        "[...document.querySelectorAll('#tablist .tab')].map(t => t.dataset.id)"
    )


def close_session(pg) -> None:
    """Close the shown session: through the aegis dialog, which a done session
    skips (#268). The client decides from its state at the click, which a slow
    runner paints into #s-status later, so wait for whichever outcome comes:
    the dialog, or the view leaving the tab, for the next one or the Fleet."""
    was = pg.evaluate("location.hash")
    pg.click("#close")
    pg.wait_for_function(
        "h => !!document.querySelector('#dialog .ok')?.checkVisibility()"
        " || location.hash !== h",
        arg=was,
    )
    if pg.is_visible("#dialog .ok"):
        pg.click("#dialog .ok")


def test_a_session_from_spawn_to_close(server, page):
    page.goto(server.url)
    assert "token=" not in page.url, "the token stays out of the address bar"
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)

    page.fill("#input", "Hello **there**")
    page.press("#input", "Enter")
    turns_done(page, 1)
    assert "<strong>there</strong>" in page.inner_html(".row.prose .body")

    page.fill("#input", "/fail")
    page.press("#input", "Enter")
    turns_done(page, 2)
    assert page.is_visible(".row.tool.err") and not page.is_visible(
        ".row.tool.err pre.out"
    )
    page.click(".row.tool.err summary")
    page.wait_for_selector(".row.tool.err pre.out", state="visible")

    page.fill("#input", "/busy 5")
    page.press("#input", "Enter")
    busy = page.locator(".row.tool.running").get_attribute("data-id")
    page.keyboard.press("Escape")
    # One Esc only arms the interrupt (#912): the turn runs on and says so.
    page.wait_for_selector("#working .wesc >> text=Esc again to interrupt")
    assert page.is_visible(".row.tool.running"), "one Esc interrupted"
    page.keyboard.press("Escape")
    turns_done(page, 3)
    # textContent, not inner_text: a row below the fold is skipped by
    # content-visibility:auto, and Chromium's innerText reads it as '' (#693).
    tr2 = page.locator(f'.row.tool.err[data-id="{busy}"] .tr2')
    tr2.wait_for(state="attached", timeout=8000)
    assert tr2.text_content() == "interrupted"

    ids = page.evaluate(
        "[...document.querySelectorAll('#entries .row')].map(r => r.dataset.id)"
    )
    page.reload()
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function(
        "n => document.querySelectorAll('#entries .row').length === n", arg=len(ids)
    )
    assert (
        page.evaluate(
            "[...document.querySelectorAll('#entries .row')].map(r => r.dataset.id)"
        )
        == ids
    )

    bg = "getComputedStyle(document.getElementById('a2')).getPropertyValue('--bg').trim()"
    before = page.evaluate(bg)
    set_theme(page, "logbook")
    assert page.evaluate(bg) != before == "#11100e"

    close_session(page)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#arch-list tr[data-id]")
    assert tab_ids(page) == []
    assert page.errors == []


def test_claude_codes_task_notices_draw_as_inbox_rows(server, page):
    # Claude Code wakes the agent with this prompt when a background command
    # ends (#699); the fake echoes it as Claude does.
    notice = (
        "<task-notification>\n<task-id>b1</task-id>\n"
        "<tool-use-id>toolu_01abc</tool-use-id>\n"
        "<output-file>/tmp/tasks/b1.output</output-file>\n"
        "<status>failed</status>\n"
        '<summary>Background command "# Smoke the build\nmake smoke &amp;&amp; '
        'git push" failed with exit code 1</summary>\n</task-notification>'
    )
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", notice)
    page.press("#input", "Enter")
    turns_done(page, 1)
    row = page.locator(".row.inbox.err")
    assert row.locator(".from").inner_text() == "background · failed · exit 1"
    assert row.locator(".body > .md").inner_text() == "Smoke the build"
    assert not page.is_visible(".row.user") and "toolu_01abc" not in row.inner_text()
    row.locator("summary").click()
    assert "make smoke && git push" in row.locator(".args").inner_text()
    assert row.locator(".outfile").inner_text() == "/tmp/tasks/b1.output"
    assert page.errors == []


def test_a_prompt_sent_mid_turn_shows_pending_until_read(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.fill("#input", "steer")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.user.pending")
    turns_done(page, 1)
    users = page.evaluate(
        "[...document.querySelectorAll('.row.user')].map(r => [r.className, r.querySelector('.md').textContent.trim()])"
    )
    assert [u[0] for u in users] == ["row user ok", "row user ok"]
    assert users[1][1].endswith("steer")
    assert page.errors == []


@pytest.mark.quarantine("#507")
def test_tabs_reorder_per_browser_and_survive_a_reload(server, browser, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b, c = spawn(page, "alpha"), spawn(page, "beta"), spawn(page, "gamma")
    assert tab_ids(page) == [a, b, c]
    page.locator(f"#tablist .tab[data-id='{c}']").drag_to(
        page.locator(f"#tablist .tab[data-id='{a}']")
    )
    assert tab_ids(page) == [c, a, b]
    page.reload()
    page.wait_for_selector("#tablist .tab")
    assert tab_ids(page) == [c, a, b]
    page.keyboard.press("Alt+1")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=c)

    # A second browser has its own order: the server's.
    errors: list = []
    other = new_page(browser, errors)
    other.goto(server.url)
    other.wait_for_selector("#tablist .tab")
    assert tab_ids(other) == [a, b, c]

    # A stale order naming gone sessions, missing a new one.
    page.evaluate(
        "ids => localStorage.setItem('aegis.tabs', JSON.stringify(ids))",
        ["gone-1", b, "gone-2"],
    )
    page.reload()
    page.wait_for_selector("#tablist .tab")
    assert tab_ids(page) == [b, a, c]
    assert json.loads(page.evaluate("localStorage.getItem('aegis.tabs')")) == [b, a, c]
    assert page.errors == [] and errors == []


def test_a_restart_brings_tabs_back_stopped_and_a_prompt_resumes(server, page):
    frames: list[str] = []

    def watch(ws):
        ws.on("framesent", lambda f: frames.append(f"> {f}"[:300]))
        ws.on("framereceived", lambda f: frames.append(f"< {f}"[:300]))
        ws.on("close", lambda _: frames.append("closed"))

    page.on("websocket", watch)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "remember PELICAN")
    b = spawn(page)
    page.fill("#input", "/busy 30")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")

    server.stop()
    server.start()
    page.wait_for_function(
        "document.getElementById('conn-dot').className.includes('ready')", timeout=15000
    )
    # The idle tab comes back asleep; the one the restart cut continues on its
    # own, after the row that says the server stopped (#312).
    page.wait_for_function(
        "id => document.querySelector(`#tablist .tab[data-id='${id}']`)?.classList.contains('asleep')",
        arg=a,
        timeout=5000,
    )
    assert set(tab_ids(page)) == {a, b}
    page.wait_for_selector(".row.sys .body >> text=the server stopped during a turn")
    page.wait_for_selector(".row.inbox .from >> text=aegis:restart", timeout=10000)

    page.click(f"#tablist .tab[data-id='{a}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert "wakes it" in page.get_attribute("#input", "placeholder")
    page.fill("#input", "/recall")
    page.press("#input", "Enter")
    try:
        page.wait_for_selector(
            ".row.prose .body >> text=earlier: remember PELICAN", timeout=8000
        )
    except Exception:
        server.stop()
        metas = {
            p.name: p.read_text()
            for p in (server.root / ".aegis" / "state" / "sessions").glob("*.json")
        }
        raise AssertionError(
            "no recall after the restart.\n"
            f"transcript tail: {page.inner_text('#entries')[-1500:]}\n"
            f"send error: {page.inner_text('#send-error')!r} side error: {page.inner_text('#side-error')!r}\n"
            f"page errors: {page.errors}\nmetas: {metas}\nserver output: {server.output[-4000:]}\n"
            + "last frames:\n"
            + "\n".join(frames[-40:])
        ) from None
    assert page.errors == []


def test_close_in_one_browser_removes_the_tab_in_another(server, browser, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "shared one")
    errors: list = []
    other = new_page(browser, errors)
    other.goto(server.url + f"#s={a}")
    other.wait_for_selector("#a2[data-view=session]")
    close_session(page)
    other.wait_for_selector("#a2[data-view=fleet]", timeout=5000)
    assert tab_ids(other) == []
    assert errors == [] and page.errors == []


def test_archiving_the_open_tab_opens_the_next_one_as_quiet_does(server, browser, page):
    """Archiving the tab in front, here or in another browser, leaves it for
    the next tab, as a quiet does, not for the Fleet; the last one left goes
    back to the one before it."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b, c = spawn(page, "one"), spawn(page, "two"), spawn(page, "three")
    errors: list = []
    other = new_page(browser, errors)
    other.goto(server.url + f"#s={b}")
    other.wait_for_selector("#a2[data-view=session]")
    page.click(f"#tablist .tab[data-id='{b}']")
    hash_is(page, f"#s={b}")
    close_session(page)
    hash_is(page, f"#s={c}")
    other.wait_for_function("id => location.hash === '#s=' + id", arg=c)
    assert tab_ids(page) == [a, c] and tab_ids(other) == [a, c]
    close_session(page)
    hash_is(page, f"#s={a}")
    close_session(page)
    page.wait_for_selector("#a2[data-view=fleet]")
    assert errors == [] and page.errors == []


HOLD = (
    '/mcp monitor_start {"description": "hold", "done": "false", '
    '"progress": null, "source": null, "interval_s": 60}'
)


def test_quiet_hides_the_tab_and_a_click_on_its_card_brings_it_back(server, page):
    """#386: a quiet session leaves the tab bar, sits last in the Fleet, and
    a click on its card brings it back."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "stays")
    b = spawn(page, HOLD)
    page.wait_for_function("!document.querySelector('#quiet-session').disabled")
    page.click("#quiet-session")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert tab_ids(page) == [a]
    page.click("#tab-fleet")
    page.wait_for_selector(f".card.quiet[data-id='{b}']")
    heads = page.eval_on_selector_all(".grp-h", "hs => hs.map(h => h.textContent)")
    assert heads[-1] == "Quiet"
    page.click(f".card.quiet[data-id='{b}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=b)
    assert tab_ids(page) == [a, b]
    assert page.errors == []


def test_quiet_takes_an_idle_session_and_a_click_on_its_card_ends_it(server, page):
    """#1025: quiet works in any state; the card's click ends the mode."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    b = spawn(page, "hello")
    page.wait_for_selector("#s-status.at-done")
    page.wait_for_selector("#quiet-session[aria-pressed=false]:not([disabled])")
    page.click("#quiet-session")
    page.wait_for_selector(f".card.quiet[data-id='{b}']")
    assert tab_ids(page) == []
    page.click(f".card.quiet[data-id='{b}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=b)
    page.wait_for_selector("#quiet-session[aria-pressed=false]")
    assert tab_ids(page) == [b]
    assert page.errors == []


def test_the_autoclose_button_toggles_and_the_agent_must_then_close(server, page):
    """#691: Autoclose is pressed while on, and a done without close is then
    refused, so the agent's answer is the refusal."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.wait_for_selector("#s-status.at-done")
    page.click("#autoclose-session")
    page.wait_for_selector("#autoclose-session[aria-pressed=true]")
    page.fill("#input", '/mcp turn_end {"attention": "done", "line": "over"}')
    page.click("#send")
    page.wait_for_selector("text=this session is in autoclose")
    page.click("#autoclose-session")
    page.wait_for_selector("#autoclose-session[aria-pressed=false]")
    assert page.errors == []


def test_alt_q_quiets_an_idle_session_and_a_working_one(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "stays")
    page.wait_for_selector("#s-status.at-done")
    b = spawn(page, HOLD)
    page.wait_for_function("!document.querySelector('#quiet-session').disabled")
    page.focus("#input")
    page.keyboard.press("Alt+q")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert tab_ids(page) == [a]
    page.keyboard.press("Alt+q")
    page.wait_for_function("() => !location.hash.startsWith('#s=')")
    assert tab_ids(page) == []
    page.click("#tab-fleet")
    page.wait_for_selector(f".card.quiet[data-id='{a}']")
    page.wait_for_selector(f".card.quiet[data-id='{b}']")
    assert page.errors == []


def test_alt_a_archives_the_session_in_front(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "stays")
    b = spawn(page, "goes")
    page.wait_for_selector("#s-status.at-done")
    page.focus("#input")
    page.keyboard.press("Alt+a")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert tab_ids(page) == [a]
    assert b not in tab_ids(page)
    assert page.errors == []


def test_a_closed_session_is_in_the_archive_without_a_reload(server, page):
    """#160: the Fleet's archive was read before the Close and nothing read it
    again, so the closed session appeared only after a reload."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#arch-list .empty")  # the archive is loaded, empty
    spawn(page, "stays")
    b = spawn(page, "goes")
    close_session(page)
    page.click("#tab-fleet")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector(f"#arch-list tr[data-id='{b}']", timeout=5000)
    assert page.errors == []


def test_a_close_adds_its_row_to_the_archive_without_reading_a_page(server, page):
    """#525: every close read the archive's first page again, 50 whole metas,
    to add one row. The close's remove carries the row, and it lands where it
    sorts, newest first, with the count."""
    sent: list[str] = []
    page.on("websocket", lambda ws: ws.on("framesent", lambda f: sent.append(f)))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#arch-list .empty")
    first = spawn(page, "first")
    close_session(page)
    page.wait_for_selector(f"#arch-list tr[data-id='{first}']")
    second = spawn(page, "second")
    close_session(page)
    page.wait_for_selector(f"#arch-list tr[data-id='{second}']")
    rows = page.eval_on_selector_all(
        "#arch-list tr[data-id]", "rs => rs.map(r => r.dataset.id)"
    )
    assert rows == [second, first]
    assert page.text_content("#arch-count") == "Showing 2 of 2"
    reads = [f for f in sent if '"archive.list"' in f]
    assert len(reads) == 1, reads  # the first load only
    assert page.errors == []


# A slow runner paints late: a frame 300 ms out makes any redraw left to the
# next frame visible to the test (#161's CI failure).
SLOW_FRAMES = "const raf = window.requestAnimationFrame; window.requestAnimationFrame = (f) => setTimeout(() => raf(f), 300);"


def test_the_archive_pages_past_fifty(tmp_path, fake_claude, fake_opencode, page):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    store = tmp_path / ".aegis" / "state" / "sessions"
    store.mkdir(parents=True)
    for i in range(120):
        meta = {
            "log_id": f"20261001-000000-{i:06x}",
            "handle": f"old-{i}",
            "archived": True,
            "last_activity": 1_700_000_000.0 + i // 3,
            "title": f"old talk {i}",
            "cwd": str(tmp_path),
        }
        (store / f"{meta['log_id']}.json").write_text(json.dumps(meta))
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    try:
        page.goto(s.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        page.wait_for_selector("#arch-count >> text=Showing 50 of 120")
        assert page.locator("#arch-list tr[data-id]").count() == 50
        page.click("#arch-next")
        page.wait_for_selector("#arch-count >> text=Showing 100 of 120")
        page.click("#arch-next")
        page.wait_for_selector("#arch-count >> text=Showing 120 of 120")
        assert not page.is_visible("#arch-next")
        rows = page.eval_on_selector_all(
            "#arch-list tr[data-id]", "rs => rs.map(r => r.dataset.id)"
        )
        assert len(rows) == len(set(rows)) == 120
    finally:
        s.stop()


@pytest.mark.parametrize("frames", ["normal", "slow"])
def test_reopen_from_the_archive_and_rename(server, page, frames):
    if frames == "slow":
        page.add_init_script(SLOW_FRAMES)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "an old conversation")
    page.click("#s-title")
    page.fill("#s-title input", "Old talk")
    page.press("#s-title input", "Enter")
    page.wait_for_selector("#tablist .tab .tt >> text=Old talk")
    page.click("#s-handle")
    page.fill("#s-handle input", "old-talk")
    page.press("#s-handle input", "Enter")
    page.wait_for_selector("#tablist .tab .hn >> text=old-talk")
    close_session(page)
    page.wait_for_selector(f"#arch-list tr[data-id='{a}']")
    page.fill("#arch-q", "nothing like it")
    page.wait_for_selector("#arch-list .empty")
    page.fill("#arch-q", "old")
    page.click(f"#arch-list tr[data-id='{a}'] .btn.read")
    page.wait_for_selector("#a2[data-mode=read]")
    assert not page.is_visible(".composer") and not page.is_visible("#close")
    # An archived meta carries no attention: the state alone, no glyph.
    assert page.inner_text("#s-status").strip() == "archived"
    assert page.locator("#s-status svg").count() == 0
    assert not any(
        c.startswith("at-") for c in page.get_attribute("#s-status", "class").split()
    )
    page.click("#reopen")
    page.wait_for_selector("#a2[data-view=session][data-mode=live]")
    assert tab_ids(page) == [a]
    assert page.errors == []


def test_a_wrong_token_says_so_and_offers_the_login(server, page):
    page.goto(re.sub(r"token=[^&]+", "token=wrong", server.url))
    page.wait_for_selector("#login", state="visible")
    assert "refused" in page.inner_text("#login-error")
    assert "token=" not in page.url


def test_text_typed_right_after_switching_tabs_is_kept(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "first")
    spawn(page, "second")
    kept = page.evaluate(
        """async (a) => {
            document.querySelector(`#tablist .tab[data-id='${a}']`).click();
            document.getElementById('input').value = 'typed at once';
            await new Promise((r) => setTimeout(r, 100));
            return document.getElementById('input').value;
        }""",
        a,
    )
    assert kept == "typed at once"
    assert page.errors == []


def box_fits(pg) -> bool:
    """The message box shows its whole content: it was measured while visible."""
    return pg.evaluate(
        "(() => { const i = document.getElementById('input');"
        " return i.clientHeight > 0 && i.clientHeight >= i.scrollHeight; })()"
    )


def test_the_message_box_opens_at_full_height(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page)
    assert box_fits(page), "opened from the new-tab form"
    page.click("#tab-fleet")
    page.click(f".card[data-id='{a}']")
    page.wait_for_selector("#a2[data-view=session]")
    assert box_fits(page), "opened from the Fleet"
    page.reload()
    page.wait_for_selector("#a2[data-view=session]")
    assert box_fits(page), "booted straight into the session"
    assert page.errors == []


def test_send_sits_inside_the_message_box_and_sends(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    box = page.locator(".composer .box").bounding_box()
    btn = page.locator("#send").bounding_box()
    assert box["x"] <= btn["x"] and btn["x"] + btn["width"] <= box["x"] + box["width"]
    assert box["y"] <= btn["y"] and btn["y"] + btn["height"] <= box["y"] + box["height"]
    page.fill("#input", "via the button")
    page.click("#send")
    turns_done(page, 1)
    assert page.input_value("#input") == ""
    assert page.errors == []


def test_a_monitor_shows_in_the_sidebar_and_its_wake_arrives_as_an_inbox_row(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    flag = tmp_path / "browser-flag"
    args = json.dumps(
        {
            "description": "wait for the flag",
            "done": f"test -f {flag}",
            "progress": None,
            "source": None,
            "interval_s": 1,
        }
    )
    page.fill("#input", f"/mcp monitor_start {args}")
    page.press("#input", "Enter")
    page.wait_for_selector("#s-mon-sec:not([hidden]) .mon >> text=wait for the flag")
    # textContent: a new content-visibility:auto row reads '' through innerText
    # until a frame has drawn it (#238).
    assert page.text_content(".row.tool .tn") == "monitor_start"
    page.click("#tab-fleet")
    page.wait_for_selector(".card .mons >> text=1 monitor")
    page.locator(".card").first.click()
    flag.touch()
    page.wait_for_selector(".row.inbox .from >> text=monitor:", timeout=10000)
    page.wait_for_selector("#s-mon-sec[hidden]", state="attached")
    assert page.errors == []


@pytest.fixture
def notice_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    # A disk line of 1% fires on any host, and a critical of 100% never toasts.
    (tmp_path / ".aegis.yaml").write_text(
        AGENTS + "notices: {disk: {on: 1, critical: 100, clear: 0}, memory: false,"
        " cpu: false, quota: false}\n"
    )
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def test_a_notice_is_an_inbox_row_under_what_the_person_typed(notice_server, page):
    page.goto(notice_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "add the retry")
    page.wait_for_selector(".row.inbox .from >> text=aegis:notice · disk")
    assert page.text_content(".row.user .md").strip() == "add the retry"
    follows = page.evaluate(
        "document.querySelector('.row.user').compareDocumentPosition("
        "document.querySelector('.row.inbox')) & Node.DOCUMENT_POSITION_FOLLOWING"
    )
    assert follows
    assert page.errors == []


def test_a_monitor_with_no_reading_animates_and_one_with_a_reading_fills(
    server, page, tmp_path
):
    pct = tmp_path / "pct"
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    for args in (
        {
            "description": "no command",
            "done": "false",
            "progress": None,
            "source": None,
        },
        {
            "description": "a pct file",
            "done": "false",
            "progress": f"cat {pct}",
            "source": None,
            "interval_s": 1,
        },
    ):
        page.fill("#input", f"/mcp monitor_start {json.dumps(args)}")
        page.press("#input", "Enter")
        page.wait_for_selector(f"#s-monitors .mon >> text={args['description']}")
    mons = page.locator("#s-monitors .mon")
    # no command, and a command with no reading yet: both running, amount unknown
    assert mons.nth(0).locator(".bar.indet").count() == 1
    assert mons.nth(1).locator(".bar.indet").count() == 1
    pct.write_text("42\n")
    page.wait_for_selector("#s-monitors .mon:nth-child(2) .kv >> text=42%")
    measured = mons.nth(1)
    assert measured.locator(".bar.indet").count() == 0
    assert measured.locator(".bar i").get_attribute("style") == "width: 42%;"
    assert mons.nth(0).locator(".bar.indet").count() == 1
    assert page.errors == []


def arm(page, **args):
    args.setdefault("source", None)
    page.fill("#input", f"/mcp monitor_start {json.dumps(args)}")
    page.press("#input", "Enter")
    page.wait_for_selector(f"#s-monitors .mon >> text={args['description']}")


def test_hovering_a_monitor_opens_its_card_and_it_stays_open_as_readings_arrive(
    server, page, tmp_path
):
    """The sidebar redraws on every session patch; the card must not close, or
    lose its place, each time one of its monitor's readings arrives (#174)."""
    pct = tmp_path / "pct"
    pct.write_text("0\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    arm(
        page,
        description="a pct file",
        done="false",
        progress=f"cat {pct}",
        interval_s=1,
    )
    page.hover("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    card = page.inner_text("#mcard")
    assert "a pct file" in card and f"cat {pct}" in card
    assert "not yet" in card and "no progress" not in card
    # Count every close: a card that closes and reopens on each redraw ends in the
    # same state as one that stayed open, and flickers in between.
    page.evaluate(
        """() => { window.closes = 0; const c = document.getElementById("mcard");
        new MutationObserver(() => { if (!c.classList.contains("show")) window.closes++; })
          .observe(c, {attributes: true, attributeFilter: ["class"]}); }"""
    )
    page.wait_for_selector("#mcard.show .big .p >> text=0")
    pct.write_text("20\n")
    page.wait_for_selector("#mcard.show .big .p >> text=20")
    pct.write_text("40\n")
    page.wait_for_selector("#mcard.show .big .p >> text=40")
    assert page.locator("#mcard .chart svg .dot").count() == 2
    assert "ETA" in page.inner_text("#mcard .big .e")
    assert "since progress first moved" in page.inner_text("#mcard .chart .basis")
    assert "40% · ~" in page.inner_text("#s-monitors .mon .kv")
    assert page.evaluate("window.closes") == 0
    page.keyboard.press("Escape")
    page.wait_for_selector("#mcard:not(.show)", state="attached")
    assert page.errors == []


def test_clicking_a_monitor_goes_to_the_tool_call_it_waits_on(server, page):
    """The row selected and open, and the card out of its way (#870)."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/bash run the tests => 12 passed")
    page.wait_for_selector(".row.tool .tn >> text=Bash")
    page.fill("#input", "/many 40")
    page.press("#input", "Enter")
    page.wait_for_selector(".row >> text=step 39", state="attached")
    arm(page, description="tests", done="false", progress=None, source="run the tests")
    page.click("#s-monitors .mon")
    row = page.locator(".row.tool.sel")
    row.wait_for()
    assert "run the tests" in row.inner_text()
    assert row.locator("details[open]").count() == 1
    assert page.locator("#mcard.show").count() == 0
    assert page.evaluate(
        """() => {
          const r = document.querySelector(".row.tool.sel").getBoundingClientRect();
          const s = document.querySelector("#tr").getBoundingClientRect();
          return r.top >= s.top && r.top <= s.bottom;
        }"""
    )
    assert page.errors == []


def test_a_monitor_with_no_source_still_opens_its_card_on_click(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    arm(page, description="plain", done="false", progress=None)
    page.click("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    assert "Waits on" not in page.inner_text("#mcard")
    assert page.errors == []


def test_on_a_phone_a_monitors_card_holds_the_link_to_its_tool_call(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/bash run the tests => 12 passed")
    page.wait_for_selector(".row.tool .tn >> text=Bash")
    arm(page, description="tests", done="false", progress=None, source="run the tests")
    page.set_viewport_size({"width": 390, "height": 800})
    page.wait_for_selector("#nav:not([hidden])")
    page.click("#nav-side")
    page.wait_for_function("document.getElementById('a2').dataset.side === 'open'")
    page.click("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    page.click("#mcard .src")
    page.wait_for_selector(".row.tool.sel")
    assert page.locator("#mcard.show").count() == 0
    page.wait_for_function("document.getElementById('a2').dataset.side !== 'open'")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.errors == []


def test_a_long_waits_on_line_stays_inside_the_monitor_card(server, page):
    """It is cut with an ellipsis instead of widening the card's facts (#909)."""
    long = "run the tests " + "--with-a-very-long-flag " * 12
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, f"/bash {long.strip()} => 12 passed")
    page.wait_for_selector(".row.tool .tn >> text=Bash")
    arm(page, description="tests", done="false", progress=None, source="run the tests")
    page.hover("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    fit = """() => {
      const card = document.getElementById("mcard");
      const src = card.querySelector(".src");
      return {
        cardFits: card.scrollWidth <= card.clientWidth,
        srcInside: src.getBoundingClientRect().right <= card.getBoundingClientRect().right,
        cut: src.scrollWidth > src.clientWidth,
      };
    }"""
    assert page.evaluate(fit) == {"cardFits": True, "srcInside": True, "cut": True}
    assert page.errors == []


def test_a_monitor_whose_check_cannot_run_is_marked_and_its_card_says_why(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    arm(
        page,
        description="never passes",
        done="no-such-aegis-cmd --status",
        progress=None,
        interval_s=1,
    )
    page.wait_for_selector("#s-monitors .mon.bad >> text=check fails")
    page.hover("#s-monitors .mon")
    page.wait_for_selector("#mcard.show .ck.bad")
    bad = page.inner_text("#mcard .ck.bad")
    assert "exit 127" in bad and "command not found" in bad
    assert "no-such-aegis-cmd" in page.inner_text("#mcard .ck.bad .err")
    assert "no progress command" in page.inner_text("#mcard .big")
    assert page.errors == []


def test_a_monitor_on_sessions_counts_them_in_its_row_and_card(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    busy = spawn(page)
    page.fill("#input", "/busy 30")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool")
    idle = spawn(page)
    done = {"attention": "done", "line": "Done."}
    page.fill("#input", f"/mcp turn_end {json.dumps(done)}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    spawn(page)
    args = {
        "description": "wait for the others",
        "sessions": [busy, idle],
        "interval_s": 1,
    }
    page.fill("#input", f"/mcp monitor_sessions {json.dumps(args)}")
    page.press("#input", "Enter")
    page.wait_for_selector("#s-monitors .mon >> text=1 of 2")
    page.hover("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    card = page.inner_text("#mcard")
    # "Checks" still names the interval in the facts; the section is Sessions.
    assert page.inner_text("#mcard .checks h5").lower() == "sessions"
    assert "working" in card and "done" in card
    assert "1 of 2" in page.inner_text("#mcard .big")
    assert page.errors == []


def test_the_running_build_and_the_latest_release_show_in_the_top_bar_and_sidebar(
    server, page
):
    from aegis.version import running

    run = running()
    server.releases.write_text('{"info": {"version": "99.0.0"}}')
    page.goto(server.url)
    page.wait_for_selector("#ver-top:not([hidden])")
    shown = run["commit"][:7] if run["dev"] and run["commit"] else run["version"]
    top = page.inner_text("#ver-top")
    assert top.startswith(shown)
    assert ("dev" in top) == run["dev"]
    assert "99.0.0" in page.get_attribute("#ver-top", "title")

    spawn(page)
    page.wait_for_selector("#ver-sec:not([hidden])")
    assert page.text_content("#ver-line").startswith(f"aegis{shown}")
    page.hover("#p-ver")  # the details are the line's card
    page.wait_for_selector("#p-ver .pcard", state="visible")
    assert page.inner_text("#ver-head") == f"aegis on {socket.gethostname()}"
    assert page.inner_text("#ver-run").startswith(shown)
    assert page.inner_text("#ver-latest").startswith("99.0.0")
    if not run["dev"]:
        assert "update" in page.inner_text("#ver-latest")
        # #801: the line's gap and the marker's own margin added up to 12 px.
        gap = page.evaluate(
            """() => { const v = document.querySelector('#ver-line .v').getBoundingClientRect();
              return document.querySelector('#ver-line .upd').getBoundingClientRect().x - v.right; }"""
        )
        assert abs(gap - 6) <= 1, gap
    assert page.errors == []


def test_the_fleet_band_and_the_sidebar_show_quota_and_the_host(quota_server, page):
    page.goto(quota_server.url)
    five = page.locator("#band .gauge[data-kind=session]")
    five.wait_for()
    # 71% with 38% of the window gone: 71 spent, then the time left at a rate the
    # prior pulls below the 1.87 seen so far (#829), for about 156%, so a warning.
    assert "warning" in five.get_attribute("class")
    assert "71%" in five.inner_text()
    assert re.search(r"15\d%", five.locator(".proj").inner_text())
    assert five.locator(".proj svg.ic").count() == 1
    assert five.locator(".tick").count() == 1
    week = page.locator("#band .gauge[data-kind=weekly_all]")
    assert (
        "normal" in week.get_attribute("class") and week.locator(".proj").count() == 0
    )
    stale = page.locator("#band .gauge[data-kind=rolling]")
    assert "stale" in stale.get_attribute("class")
    assert stale.locator(".tick").count() == 0
    assert "retrying in" in page.inner_text("#band-quota-age")
    page.wait_for_selector("#band-host .gauge")
    assert "CPU" in page.inner_text("#band-host")
    # Every disk this machine mounts, each its own row (#541).
    disks = HostSampler(lambda c, o: None, lambda c: 0, quota_server.root).disks()
    labels = [d["mount"] for d in disks] if len(disks) > 1 else ["Disk"]
    band = page.locator("#band-host .gauge > span:first-child").all_inner_texts()
    assert [x for x in band if x in labels] == labels

    spawn(page)
    # At a glance: the Claude session's 5-hour window, amber, with its projection.
    five = page.locator("#s-tiles .tile[data-kind=session]")
    five.wait_for()
    assert "warning" in five.get_attribute("class")
    assert re.search(r"71%15\d", five.inner_text().replace("\n", ""))
    assert five.locator("small svg.ic").count() == 1
    page.wait_for_selector("#s-host-sec:not([hidden]) #s-host-tiles .tile")
    assert "CPU" in page.inner_text("#s-host-tiles")
    card = page.locator("#s-host-rows .gauge > span:first-child").all_inner_texts()
    assert [x for x in card if x in labels] == labels
    # The details are the row's card.
    page.hover("#p-usage")
    page.wait_for_selector("#s-quota .qrow.warning", state="visible")
    assert page.inner_text("#s-quota-head") == "Quota · Claude"
    assert "5 hours" in page.inner_text("#s-quota")
    assert "OpenCode" not in page.inner_text("#p-usage")
    assert page.errors == []


def test_the_host_column_shows_the_network_and_measures_speed_on_a_click(
    tmp_path: Path, fake_claude: str, fake_opencode: str, page
):
    """Sample readings (net/service.py), so nothing leaves the machine. The
    speed cadence is off here, so the only speed reading is the click's."""
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "network: {speed_interval: 0}\n")
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["AEGIS_NET_PROBES"] = "sample"
    s.start()
    try:
        page.goto(s.url)
        rows = page.locator("#band-host .gauge.net")
        rows.nth(2).wait_for()
        assert rows.nth(0).inner_text().split() == ["Net", "24", "ms", "1.1.1.1"]
        assert "203.0.113.7" in rows.nth(1).inner_text()
        assert "MIA · US" in rows.nth(1).inner_text()
        speed = rows.nth(2)
        assert "not measured" in speed.inner_text()
        speed.click()
        page.wait_for_function(
            "document.querySelector('#band-host').innerText.includes('measuring')"
        )
        page.wait_for_function(
            "document.querySelector('#band-host').innerText.includes('8.3 Mbps')"
        )
        assert "1 MB in 0.96 s" in rows.nth(2).get_attribute("title")

        spawn(page)
        page.wait_for_selector("#s-host-sec:not([hidden]) #s-host-tiles .tile")
        tiles = page.inner_text("#s-host-tiles")
        assert "24 ms" in tiles and "8.3" in tiles
        assert page.locator("#s-host-rows .gauge.net").count() == 3
        assert page.errors == []
    finally:
        s.stop()


def test_quota_rows_survive_session_updates_so_their_tooltip_stays(
    quota_server, browser, page
):
    """A rebuilt row loses its hover tooltip. Sessions patch up to four times a
    second per working agent and quota about once a minute, so a sessions
    patch must not rebuild the quota rows (final review of #146)."""
    page.goto(quota_server.url)
    row = "#band .gauge[data-kind=session]"
    page.wait_for_selector(row)
    page.evaluate(f"document.querySelector('{row}').__kept = true")
    other = new_page(browser, [])
    other.goto(quota_server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    spawn(other, "hello")
    page.wait_for_selector("#cards .card")
    assert page.evaluate(f"document.querySelector('{row}').__kept === true")

    page.click("#cards .card")
    page.wait_for_selector("#s-quota .qrow", state="attached")
    page.evaluate("document.querySelector('#s-quota .qrow').__kept = true")
    page.fill("#input", "again")
    page.press("#input", "Enter")
    turns_done(page, 2)
    assert page.evaluate("document.querySelector('#s-quota .qrow').__kept === true")
    assert page.errors == []


ROUTER = "  router: {provider: opencode, model: openrouter/fake-qwen, effort: high, permission: full}\n"


@pytest.fixture
def harness_quota_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + ROUTER)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.module = "tests.quota_browser_server"
    s.start()
    yield s
    s.stop()


def spawn_agent(pg, agent: str, prompt: str = "hello") -> None:
    online(pg)
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    pg.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    pick(pg, "#sp-agent", agent)
    pg.fill("#sp-text", prompt)
    pg.press("#sp-text", "Enter")
    pg.wait_for_selector("#a2[data-view=session]")
    turns_done(pg, 1)


TILES = (
    "[...document.querySelectorAll('#s-tiles .tile')]"
    ".map(t => t.dataset.kind || t.querySelector('.k').textContent)"
)


def test_usage_shows_the_quota_the_session_spends(harness_quota_server, page):
    """The panel used to show Claude's quota for every session (#227). A
    session spends its harness's provider, and for OpenCode the one its model
    names; a model aegis reads no quota for says so."""
    page.goto(harness_quota_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn_agent(page, "opus")
    page.wait_for_function(f"{TILES}.join() === 'context,session,weekly_all'")

    spawn_agent(page, "deepseek")
    page.wait_for_function(f"{TILES}.join() === 'context,rolling'")
    page.hover("#p-usage")
    page.wait_for_selector("#p-usage .pcard", state="visible")
    assert page.inner_text("#s-quota-head") == "Quota · OpenCode Go"
    assert "this reading is" in page.inner_text("#s-quota")  # the stale seed
    page.mouse.move(5, 300)

    spawn_agent(page, "router")
    page.wait_for_function(f"{TILES}.join() === 'context,cost,quota'")
    assert page.inner_text("#s-tiles .tile:last-child .v") == "none"
    page.hover("#p-usage")
    page.wait_for_selector("#p-usage .pcard", state="visible")
    assert page.inner_text("#s-quota") == "aegis reads no quota for openrouter."
    assert page.errors == []


def side_width(pg) -> int:
    return pg.evaluate(
        "Math.round(document.getElementById('side').getBoundingClientRect().width)"
    )


def drag_panel(pg, width: int) -> None:
    """Drag the panel's left edge until the panel is `width` px wide."""
    g = pg.locator("#side-grip").bounding_box()
    side = pg.locator("#side").bounding_box()
    y = g["y"] + 100
    pg.mouse.move(g["x"] + g["width"] / 2, y)
    pg.mouse.down()
    pg.mouse.move(side["x"] + side["width"] - width, y, steps=4)
    pg.mouse.up()
    pg.wait_for_function(
        "w => Math.round(document.getElementById('side').getBoundingClientRect().width) === w",
        arg=width,
    )


ACTS = """bs => bs.map(b => {
  const r = b.getBoundingClientRect();
  return {left: r.left, right: r.right, width: r.width, icon: !!b.querySelector('svg'),
          label: getComputedStyle(b.querySelector('span')).display};
})"""


def test_the_actions_are_one_row_of_equal_icon_cells(server, page):
    """#1022: the live actions are icons only, one row edge to edge, at any
    panel width; each button's title names it."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    # Sleep, Quiet (#386), Autoclose (#691), Autohandoff (#1019); Continue,
    # Restart, Archive.
    for width in (None, 205):
        if width:
            drag_panel(page, width)
        box = page.locator(".side-acts.live-only").bounding_box()
        cells = page.eval_on_selector_all(".side-acts.live-only .act", ACTS)
        assert [c["icon"] for c in cells] == [True] * 7
        assert all(c["label"] == "none" for c in cells)
        widths = [c["width"] for c in cells]
        assert max(widths) - min(widths) < 1, widths
        assert abs(cells[0]["left"] - box["x"]) < 1
        assert abs(cells[-1]["right"] - (box["x"] + box["width"])) < 1, (cells, box)
    assert page.errors == []


def test_a_rows_card_opens_beside_the_panel_and_closes(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    card = page.locator("#p-session .pcard")
    assert card.is_hidden()
    page.hover("#p-session")
    card.wait_for(state="visible")
    # The card slides in from 6px to the right (@starting-style), and its box
    # carries the transform: read it once the slide has ended (#255).
    card.evaluate("c => Promise.all(c.getAnimations().map(a => a.finished))")
    box = card.bounding_box()
    side = page.locator("#side").bounding_box()
    row = page.locator("#p-session").bounding_box()
    assert box["x"] + box["width"] <= side["x"] - 8, "left of the panel"
    assert abs(box["y"] - max(12, row["y"] - 8)) < 2, "level with its row"
    assert "permission" in card.inner_text() and "full" in card.inner_text()
    # The pointer crosses the gap into the card, and the card stays.
    page.mouse.move(box["x"] + box["width"] - 10, box["y"] + 20, steps=5)
    page.wait_for_timeout(300)
    assert card.is_visible()
    page.mouse.move(5, 500)
    card.wait_for(state="hidden")
    # The keyboard: focus opens a card, Esc closes it before it interrupts.
    page.evaluate("document.getElementById('p-usage').focus({focusVisible: true})")
    page.wait_for_selector("#p-usage .pcard", state="visible")
    page.keyboard.press("Escape")
    page.wait_for_selector("#p-usage .pcard", state="hidden")
    assert page.errors == []


def test_the_panel_collapses_and_resizes_and_the_browser_keeps_both(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "first")
    spawn(page, "second")
    drag_panel(page, 380)
    page.reload()
    page.wait_for_selector("#a2[data-view=session]")
    assert side_width(page) == 380
    page.dblclick("#side-grip")
    page.wait_for_function(
        "document.getElementById('side').getBoundingClientRect().width === 260"
    )
    wide = page.locator(".v-session .col").bounding_box()["width"]
    page.keyboard.press("Alt+b")
    page.wait_for_selector("#side", state="hidden")
    assert page.locator(".v-session .col").bounding_box()["width"] >= wide + 255
    # Another tab keeps it collapsed, and so does a reload.
    page.click(f"#tablist .tab[data-id='{a}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert page.is_hidden("#side")
    page.reload()
    page.wait_for_selector("#a2[data-view=session]")
    assert page.is_hidden("#side")
    page.click("#nav-side")
    page.wait_for_selector("#side", state="visible")
    assert side_width(page) == 260
    assert page.errors == []


def test_the_plan_keeps_what_is_left_and_its_card_holds_the_rest(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    plan = [{"text": f"step {i}", "state": "done"} for i in range(1, 6)]
    plan += [
        {"text": "step 6", "state": "doing"},
        {"text": "step 7", "state": "pending"},
    ]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_selector("#s-plan-sec:not([hidden]) >> text=step 7")
    texts = "ds => ds.map(d => d.querySelector('span').textContent)"
    assert page.eval_on_selector_all("#s-plan > div", texts) == [
        "step 4",
        "step 5",
        "step 6",
        "step 7",
    ]
    assert page.inner_text("#s-plan-more") == "+ 3 done above"
    assert page.inner_text("#s-plan-h").startswith("Plan 5/7")
    page.hover("#p-plan")
    page.wait_for_selector("#p-plan .pcard", state="visible")
    assert page.eval_on_selector_all("#s-plan-all > div", texts) == [
        f"step {i}" for i in range(1, 8)
    ]  # Each row's clock finds its own item in either list: the pending step has
    # no time, and the panel's rows match the card's last four.
    times = "ds => ds.map(d => d.querySelector('.t').textContent)"
    page.wait_for_function(
        "document.querySelector('#s-plan-all > div .t').textContent !== ''"
    )
    full = page.eval_on_selector_all("#s-plan-all > div", times)
    assert full[-1] == "" and all(full[:-1])
    assert page.eval_on_selector_all("#s-plan > div", times) == full[3:]

    assert page.errors == []


# A 1x1 PNG, so the preview has a real image to decode.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8ffff3f0005fe02fea7d6a4"
    "f50000000049454e44ae426082"
)


def test_a_sent_file_previews_in_the_transcript_with_open_and_download(server, page):
    (server.root / "dot.png").write_bytes(PNG)
    # The report's script reports whether it can reach the client's storage.
    (server.root / "report.html").write_text(
        '<p id="s">no script</p><script>let r;'
        'try { sessionStorage.length; r = "storage open"; }'
        'catch (e) { r = "storage refused"; }'
        'document.getElementById("s").textContent = r;</script>'
    )
    (server.root / "notes.md").write_text("# Notes\n\n- one\n- two\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    sends = (("dot.png", "The **chart**"), ("report.html", None), ("notes.md", None))
    for n, (path, caption) in enumerate(sends, 1):
        args = {"paths": [path]} | ({"caption": caption} if caption else {})
        page.fill("#input", f"/mcp file_send {json.dumps(args)}")
        page.press("#input", "Enter")
        turns_done(page, n)  # one at a time: prompts sent mid-turn share a turn

    img = page.locator(".row.file img")
    img.wait_for()
    page.wait_for_function("document.querySelector('.row.file img').naturalWidth > 0")
    first = page.locator(".row.file").first
    assert "chart" in first.locator(".cap strong").inner_text()
    href = first.locator("a.open").get_attribute("href")
    assert first.locator("a.open").get_attribute("target") == "_blank"
    assert first.locator("a.dl").get_attribute("href") == href + "?download=1"
    assert page.request.get(server.url.split("/?")[0] + href).body() == PNG

    frame = page.locator(".row.file iframe")
    assert frame.get_attribute("sandbox") == "allow-scripts"
    report = page.frame_locator(".row.file iframe").locator("#s")
    report.filter(has_text="storage").wait_for()
    assert report.inner_text() == "storage refused"
    assert page.locator(".row.file .md h1").inner_text() == "Notes"
    assert page.errors == []


def test_a_set_of_files_is_one_card_that_pages_between_them(server, page):
    (server.root / "dot.png").write_bytes(PNG)
    (server.root / "notes.md").write_text("# Notes\n")
    (server.root / "log.txt").write_text("line one\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    args = {"paths": ["dot.png", "notes.md", "log.txt"], "caption": "Three"}
    page.fill("#input", f"/mcp file_send {json.dumps(args)}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    card = page.locator(".row.file")
    assert card.count() == 1 and card.locator(".cap").inner_text() == "Three"
    bar = card.locator(".fbar")
    assert bar.locator(".count").inner_text() == "1 / 3"
    assert bar.locator(".fn").inner_text() == "dot.png"
    # The pager goes round: neither end disables a button.
    assert (
        not bar.locator(".prev").is_disabled()
        and not bar.locator(".next").is_disabled()
    )
    first = bar.locator("a.open").get_attribute("href")
    assert card.locator(".stage").count() == 1 and card.locator("img").count() == 1

    bar.locator(".next").click()
    assert bar.locator(".count").inner_text() == "2 / 3"
    assert bar.locator(".fn").inner_text() == "notes.md"
    assert card.locator(".stage").count() == 1 and card.locator("img").count() == 0
    assert card.locator(".stage .md h1").inner_text() == "Notes"
    second = bar.locator("a.open").get_attribute("href")
    assert second != first and second.endswith("/notes.md")
    assert bar.locator("a.dl").get_attribute("href") == second + "?download=1"
    assert bar.locator(".native").get_attribute("data-name") == "notes.md"

    bar.locator(".next").click()
    assert bar.locator(".fn").inner_text() == "log.txt"
    assert card.locator(".stage pre").inner_text() == "line one"
    bar.locator(".next").click()
    assert bar.locator(".count").inner_text() == "1 / 3"
    assert bar.locator("a.open").get_attribute("href") == first
    bar.locator(".prev").click()
    assert bar.locator(".fn").inner_text() == "log.txt"
    bar.locator(".next").click()
    assert page.request.get(server.url.split("/?")[0] + first).body() == PNG

    # A single file keeps the card it always had: no pager.
    page.fill("#input", f"/mcp file_send {json.dumps({'paths': ['dot.png']})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    assert page.locator(".row.file").nth(1).locator(".pager").count() == 0
    assert page.errors == []


def mark_size(pg, sel: str) -> float:
    return pg.locator(f"{sel} svg.gorgon").bounding_box()["width"]


def pupil_at(pg, sel: str, ms: int) -> tuple[float, float, float]:
    """The pupil's centre, from the mark's corner, and its height, with the
    eye's CSS cycle frozen at ms. From the corner, in the same frame: the mark
    itself moves while the spawn view settles (the title's serif face swaps in
    and re-centres it by 4.66 px), and a page position caught on either side of
    that read as the eye looking the wrong way (#359)."""
    x, y, h = pg.evaluate(
        """([sel, ms]) => {
          const svg = document.querySelector(sel);
          svg.getAnimations({subtree: true}).forEach(a => { a.pause(); a.currentTime = ms; });
          const s = svg.getBoundingClientRect(), p = svg.querySelector('.pupil').getBoundingClientRect();
          return [p.x + p.width / 2 - s.x, p.y + p.height / 2 - s.y, p.height];
        }""",
        [f"{sel} svg.gorgon", ms],
    )
    return x, y, h


def tip_x_at(pg, sel: str, s: float) -> float:
    """The top serpent's highest point, with the serpents' clock frozen at s."""
    return pg.evaluate(
        """([sel, s]) => {
          const svg = document.querySelector(sel);
          svg.pauseAnimations(); svg.setCurrentTime(s);
          const p = svg.querySelector('.serpent'), l = p.getTotalLength();
          let top = null;
          for (let i = 0; i <= 200; i++) {
            const q = p.getPointAtLength(l * i / 200);
            if (!top || q.y < top.y) top = q;
          }
          return top.x;
        }""",
        [f"{sel} svg.gorgon", s],
    )


def test_the_gorgoneion_looks_blinks_and_writhes_wherever_it_shows(server, page):
    # The boot screen: a browser not signed in stays on it, under the mark.
    page.goto(re.sub(r"token=[^&]+", "token=wrong", server.url))
    page.wait_for_selector("#login", state="visible")
    assert page.locator(".boot svg.gorgon").is_visible()
    assert mark_size(page, ".boot") == 96

    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    assert mark_size(page, "#band") == 44
    # Six serpents, each bending through its own frames.
    assert page.locator("#band .serpent").count() == 6
    assert page.locator("#band .serpent > animate").count() == 6
    # The tip crosses from one side of the serpent's axis (x=32) to the other.
    sides = [tip_x_at(page, "#band", s) - 32 for s in (1.0, 3.3)]
    assert sides[0] > 3 and sides[1] < -3, sides

    page.click("#tab-add")
    page.wait_for_selector("#a2[data-view=spawn]")
    assert mark_size(page, "#sp-mark") == 50
    # The eye looks left, then right, then blinks about its own centre: the
    # pupil flattens where it stood instead of drifting toward the top.
    x0, y0, h0 = pupil_at(page, "#sp-mark", 0)
    xl, _, _ = pupil_at(page, "#sp-mark", 1200)
    xr, _, _ = pupil_at(page, "#sp-mark", 2500)
    xb, yb, hb = pupil_at(page, "#sp-mark", 3850)
    assert xl < x0 - 2 and xr > x0 + 2
    assert abs(xb - x0) < 0.5 and abs(yb - y0) < 0.5
    assert hb < h0 / 5
    assert page.errors == []


def test_the_gorgoneion_holds_still_for_reduced_motion(server, browser):
    errors: list = []
    ctx = browser.new_context(
        reduced_motion="reduce", viewport={"width": 1280, "height": 800}
    )
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert pg.locator("#band .serpent").count() == 6
    assert pg.locator("svg.gorgon animate").count() == 0
    running = pg.evaluate(
        "[...document.querySelectorAll('svg.gorgon')]"
        ".flatMap(s => s.getAnimations({subtree: true})).length"
    )
    assert running == 0
    assert errors == []
    ctx.close()


def test_a_read_rows_file_opens_inside_the_row_on_request(server, page):
    notes = server.root / "notes.md"
    notes.write_text("# Notes\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", f"/read {notes}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    row = page.locator(".row.tool")
    row.locator("summary").click()
    row.locator(".peek").click()
    card = row.locator(".fcard")
    card.wait_for()
    # textContent: the peek redraws the row as a new node, which reads '' through
    # innerText until a frame has drawn it (#238).
    assert card.locator(".fn").text_content() == "notes.md"
    assert card.locator(".stage .md h1").text_content() == "Notes"
    assert "as of" in row.locator(".peekcap").text_content()
    assert row.locator("details").get_attribute("open") is not None

    notes.write_text("# Changed\n")
    row.locator(".peek").click()
    row.locator(".stage .md h1", has_text="Changed").wait_for()
    assert row.locator(".fcard").count() == 1
    assert page.locator(".row.file").count() == 0
    assert page.errors == []


# The marks the UI once drew as characters, which render in whatever font the
# system falls back to, and the emoji, which ignore the theme (#296).
GLYPH_CHARS = "↵■❯✻▾▸↗⧉‹›↻▤▣⇄✎⌬✗✦⏺●📖🔎🌐"


def test_the_ui_draws_its_marks_as_sprite_svg_not_characters(server, page):
    (server.root / "notes.md").write_text("# Notes\n")
    (server.root / "log.txt").write_text("line one\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.click("#tab-add")
    page.wait_for_selector("#a2[data-view=spawn]")
    # The new tab's title: the themed Gorgoneion, then the ligature.
    assert page.locator("#sp-mark svg.gorgon").count() == 1
    assert page.inner_text("#sp-mark") == "ægis"
    assert page.locator("#sp-go svg.ic").count() == 1
    page.fill("#sp-text", "/bash Count the files => 3")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    page.fill("#input", f"/read {server.root / 'notes.md'}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    args = {"paths": ["notes.md", "log.txt"], "caption": "Two"}
    page.fill("#input", f"/mcp file_send {json.dumps(args)}")
    page.press("#input", "Enter")
    turns_done(page, 3)
    page.fill("#input", "/fail")
    page.press("#input", "Enter")
    turns_done(page, 4)
    read = page.locator(".row.tool").nth(1)
    read.locator("summary").click()
    read.locator(".peek").click()
    read.locator(".fcard").wait_for()

    for sel in ("#send", "#interrupt", "#working-g", "#replies-g"):
        assert page.locator(f"{sel} svg.ic").count() == 1, sel
    card = page.locator(".row.file .fbar")
    for sel in ("a.open", "a.dl", ".prev", ".next"):
        assert card.locator(f"{sel} svg.ic").count() == 1, sel
    assert read.locator(".peek svg.ic").count() == 1
    gutter = page.eval_on_selector_all(
        ".row > .g", "gs => gs.map(g => g.querySelector('use')?.getAttribute('href'))"
    )
    assert gutter and None not in gutter
    for href in ("#g-terminal", "#g-book", "#g-file", "#g-prompt"):
        assert href in gutter, href
    page.click("#nav-fold")
    assert page.locator(".runline .g svg.ic").count() >= 2

    # No mark is left as text anywhere in the page, and every icon names a symbol.
    text = page.evaluate("document.getElementById('a2').innerText")
    assert [c for c in GLYPH_CHARS if c in text] == []
    assert not any(c in page.title() for c in GLYPH_CHARS)
    missing = page.evaluate(
        "[...document.querySelectorAll('#a2 use')].map(u => u.getAttribute('href'))"
        ".filter(h => !document.querySelector(h))"
    )
    assert missing == []
    assert page.errors == []


def test_open_natively_shows_only_on_the_servers_desktop_and_opens_the_copy(
    server, browser, page
):
    (server.root / "dot.png").write_bytes(PNG)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page)
    page.fill("#input", f"/mcp file_send {json.dumps({'paths': ['dot.png']})}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    native = page.locator(".row.file .fbar .native")
    assert native.count() == 1 and not native.is_visible(), "a headless server"

    # The same server with an opener: the button shows and opens the copy.
    marker = server.root / "opened"
    opener = server.root / "opener.sh"
    opener.write_text(f'#!/bin/sh\nprintf "%s" "$1" > "{marker}"\n')
    opener.chmod(0o755)
    server.stop()
    server.env = {"AEGIS_OPENER": str(opener)}
    server.start()
    page.goto(f"{server.url}#s={sid}")
    page.wait_for_selector(".row.file .fbar .native", state="visible")
    page.click(".row.file .fbar .native")
    for _ in range(100):
        if marker.exists():
            break
        time.sleep(0.02)
    assert marker.read_text().endswith("/dot.png")
    assert (server.root / ".aegis") in Path(marker.read_text()).parents
    assert page.errors == []


CONTROLS = "<!-- controls go here -->"
WIRING = "// wire the controls; answer with aegis.submit / aegis.emit / aegis.state"


def _artifact(page, server, body, n, title="Pick", caption=None):
    """Create a draft through the fake claude, fill it, send it. ``body`` is
    ``(markup, ready_body)``: the markup replaces the skeleton's controls
    placeholder and the ready body its wiring comment, so the skeleton
    artifact_create really writes is the one these tests run. ``n`` is how many
    turns the page has seen done; two more happen here. Returns the artifact id
    and the send's last prose line."""
    args = {"title": title, "format": "legacy_html"} | (
        {"caption": caption} if caption else {}
    )
    page.fill("#input", f"/mcp artifact_create {json.dumps(args)}")
    page.press("#input", "Enter")
    turns_done(page, n + 1)
    # Markdown eats the backslash of the skeleton's \" so the prose is no longer JSON.
    # textContent: a row appended this frame has not been rendered yet, and
    # innerText reads a content-visibility row that skips rendering as "" (#359).
    said = page.locator(".row.prose .md").last.text_content()
    made = dict(
        zip(
            ("id", "path"),
            re.search(r'"id": "(art-[^"]+)", "path": "([^"]+)"', said).groups(),
        )
    )
    markup, ready = body
    draft = Path(made["path"])
    text = draft.read_text()
    assert CONTROLS in text and WIRING in text, "the skeleton lost a placeholder"
    draft.write_text(text.replace(CONTROLS, markup).replace(WIRING, ready))
    page.fill("#input", f"/mcp artifact_send {json.dumps({'id': made['id']})}")
    page.press("#input", "Enter")
    turns_done(page, n + 2)
    return made["id"], page.locator(".row.prose .md").last.text_content()


PICK = (
    '<button id="b">B</button><span id="st"></span><span id="ac"></span>',
    "st.textContent = JSON.stringify(state);"
    "  const accent = () => (ac.textContent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim());"
    "  accent(); setInterval(accent, 100);"
    '  b.onclick = () => aegis.submit({pick: "b"}, "Picked B");'
    "  aegis.onState((s) => (st.textContent = JSON.stringify(s)));",
)


def test_an_artifact_lands_when_its_page_starts_and_a_click_reaches_the_agent(
    historical_server, page
):
    page.goto(historical_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, said = _artifact(page, historical_server, PICK, 0, caption="Pick **one**")
    assert '"started": true' in said
    card = page.locator(".row.artifact .acard")
    assert card.get_attribute("data-status") == "live"
    assert "one" in page.locator(".row.artifact .cap strong").inner_text()
    frame = page.locator(f".row.artifact iframe[data-artifact={aid}]")
    assert frame.get_attribute("sandbox") == "allow-scripts"
    inner = page.frame_locator(f"iframe[data-artifact={aid}]")
    inner.locator("#st").filter(
        has_text="{}"
    ).wait_for()  # ready fired with the empty state
    assert (
        inner.locator("#ac").inner_text().startswith("#")
    )  # the theme reached the frame
    page.locator("#probes iframe").wait_for(state="detached")  # the probe frame is gone

    inner.locator("#b").click()
    page.wait_for_selector(
        f".row.inbox .from >> text=artifact:{aid} · submit", timeout=10000
    )
    page.wait_for_selector(
        ".row.artifact .acard[data-status=submitted] .done >> text=Picked B"
    )
    assert page.locator(".row.artifact iframe").count() == 0
    page.locator(".row.artifact button.show").click()
    page.frame_locator(".row.artifact iframe").locator(
        "html[data-status=submitted]"
    ).wait_for()

    page.reload()
    page.wait_for_selector(
        ".row.artifact .acard[data-status=submitted] .done >> text=Picked B"
    )
    assert page.errors == []


def test_a_page_that_throws_fails_the_send_and_shows_no_card(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    # An inline script's error, raised before the handshake.
    _, said = _artifact(
        page, server, ("<script>nope();</script>", "aegis.state({});"), 0
    )
    assert said.startswith("mcp error: page_error") and "nope is not defined" in said
    assert page.locator(".row.artifact").count() == 0
    page.locator("#probes iframe").wait_for(state="detached")
    # An error inside ready(), after the handshake, is caught by the grace window.
    _, said = _artifact(page, server, ("", "aegis.state({}); later();"), 2)
    assert said.startswith("mcp error: page_error") and "later is not defined" in said
    assert page.locator(".row.artifact").count() == 0
    assert [
        e for e in page.errors if "nope" not in str(e) and "later" not in str(e)
    ] == []


def test_agent_state_is_pushed_without_reloading_the_frame_and_a_remounted_frame_starts_in_the_new_theme(
    server, page
):
    """The theme is picked in Settings, which unmounts the transcript, so the
    frame comes back remounted in the new theme; artifacts.theme(), which
    pushes a theme into a live frame, has no path from the page today."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(page, server, PICK, 0)
    inner = page.frame_locator(f"iframe[data-artifact={aid}]")
    inner.locator("#st").filter(has_text="{}").wait_for()
    page.evaluate(
        f"document.querySelector('iframe[data-artifact={aid}]').dataset.mark = 'same'"
    )
    page.fill(
        "#input",
        f"/mcp artifact_update {json.dumps({'id': aid, 'state': {'n': 7}, 'revision': 0})}",
    )
    page.press("#input", "Enter")
    inner.locator("#st").filter(has_text='{"n":7}').wait_for()
    assert (
        page.get_attribute(f"iframe[data-artifact={aid}]", "data-mark") == "same"
    )  # not remounted
    before = inner.locator("#ac").inner_text()
    set_theme(page, "logbook")
    inner.locator("#ac").filter(has_not_text=before).wait_for()
    assert page.get_attribute(f"iframe[data-artifact={aid}]", "data-mark") is None
    assert page.errors == []


def test_a_resend_swaps_the_frame_in_place(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    aid, _ = _artifact(page, server, PICK, 0)
    frame = f"iframe[data-artifact={aid}]"
    page.frame_locator(frame).locator("#st").filter(has_text="{}").wait_for()
    before = page.get_attribute(frame, "src")
    made = page.locator(".row.prose .md", has_text='"path"').last.inner_text()
    path = re.search(r'"path": "([^"]+)"', made).group(1)
    Path(path).write_text(Path(path).read_text().replace("B</button>", "C</button>"))
    page.fill(
        "#input", f"/mcp artifact_update {json.dumps({'id': aid, 'resend': True})}"
    )
    page.press("#input", "Enter")
    turns_done(page, 3)
    page.wait_for_function(
        "([sel, old]) => { const f = document.querySelector(sel); return f && f.getAttribute('src') !== old; }",
        arg=[frame, before],
    )
    assert page.frame_locator(frame).locator("#b").inner_text() == "C"
    assert page.errors == []


def test_a_page_that_names_another_artifact_acts_on_its_own(historical_server, page):
    # The bridge sets the frame's id after the page's params, so a forged
    # artifact_id in a submit never reaches another card.
    page.goto(historical_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    forging = (
        '<button id="b">B</button>',
        "aegis.state({});"
        '  b.onclick = () => parent.postMessage({jsonrpc: "2.0", id: 99, method: "aegis/submit",'
        '    params: {artifact_id: "art-00000000", data: {p: 1}, label: "Forged"}}, "*");',
    )
    aid, said = _artifact(page, historical_server, forging, 0)
    assert '"started": true' in said
    page.frame_locator(f"iframe[data-artifact={aid}]").locator("#b").click()
    page.wait_for_selector(
        f".row.inbox .from >> text=artifact:{aid} · submit", timeout=10000
    )
    page.wait_for_selector(
        ".row.artifact .acard[data-status=submitted] .done >> text=Forged"
    )
    assert page.errors == []


def test_an_emit_never_echoes_the_agents_state(historical_server, page):
    # Every page record patches the card; only a state the agent set anew is
    # pushed into the frame, so a page's own emit does not hand it back.
    page.goto(historical_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    counting = (
        '<button id="e">E</button><span id="n">0</span>',
        "let k = 0;"
        "  aegis.onState(() => (n.textContent = String(++k)));"
        '  e.onclick = () => aegis.emit("poke", {});',
    )
    aid, said = _artifact(page, historical_server, counting, 0)
    assert '"started": true' in said
    inner = page.frame_locator(f"iframe[data-artifact={aid}]")
    inner.locator("#e").click()
    inner.locator("#e").click()
    page.locator(f".row.inbox .from >> text=artifact:{aid} · poke").nth(1).wait_for(
        timeout=10000
    )
    page.wait_for_timeout(300)  # a push the second patch caused has had time to land
    assert inner.locator("#n").inner_text() == "0"
    page.fill(
        "#input", f"/mcp artifact_update {json.dumps({'id': aid, 'state': {'k': 1}})}"
    )
    page.press("#input", "Enter")
    inner.locator("#n").filter(has_text="1").wait_for()
    assert page.errors == []


VERDICT_BOX = """sel => {
  const r = [...document.querySelectorAll('.row.tool')].pop();
  const box = q => r.querySelector(q).getBoundingClientRect().width;
  const v = r.querySelector('.tr2');
  return {line: box('.line'), verdict: box('.tr2'), cut: v.scrollWidth > v.clientWidth};
}"""


def test_a_bash_verdict_takes_the_room_its_description_leaves(server, page):
    """A long verdict is cut only when the row is full: beside a short
    description it shows whole, and against a long one it keeps most of it."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    verdict = "7 of 12 logs hold ERROR: " + ", ".join(f"node-{i}.log" for i in range(5))
    page.fill("#input", f"/bash Scan logs => {verdict}")
    page.press("#input", "Enter")
    turns_done(page, 1)
    short = page.evaluate(VERDICT_BOX)
    assert len(verdict) > 46 and not short["cut"], short

    long_desc = "Scan every log under the release tree for errors " * 6
    page.fill("#input", f"/bash {long_desc} => {verdict * 3}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    full = page.evaluate(VERDICT_BOX)
    assert full["cut"] and full["verdict"] > 0.6 * full["line"], full
    assert page.errors == []


# -- cost that must not grow with the transcript or the tab count (#157, #158) --

FIXTURE = Path(__file__).parent / "fixtures" / "session.jsonl"
ROWS = "#entries > .row"
BOTTOM_GAP = (
    "(() => { const s = document.getElementById('tr');"
    " return s.scrollHeight - s.scrollTop - s.clientHeight; })()"
)


@pytest.fixture
def replay_server(tmp_path: Path, fake_claude: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude)
    s.env = {"FAKE_CLAUDE_REPLAY": str(FIXTURE), "FAKE_CLAUDE_REPEAT": "16"}
    s.start()
    yield s
    s.stop()


def test_a_long_transcript_mounts_its_tail_and_the_rest_as_the_reader_scrolls_up(
    replay_server, page
):
    page.goto(replay_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "replay")
    page.press("#input", "Enter")
    page.wait_for_function(
        "document.getElementById('s-status').textContent.trim() === 'done'",
        timeout=60_000,
    )
    page.reload()
    page.wait_for_function("window.__a2snapshot && window.__a2snapshot.painted")
    total = page.evaluate("window.__a2snapshot.count")
    assert total > 300

    # Only the tail is in the DOM, and the view follows it to the bottom once
    # the rows have taken their real heights.
    assert page.locator(ROWS).count() <= 200
    page.wait_for_function(f"{BOTTOM_GAP} < 48", timeout=3000)
    page.wait_for_timeout(500)
    assert page.evaluate(BOTTOM_GAP) < 48

    # Scrolling to the top mounts the earlier rows above, and the row that was
    # first stays where the reader saw it.
    while (n := page.locator(ROWS).count()) < total:
        first = page.evaluate(f"document.querySelector('{ROWS}').dataset.id")
        page.evaluate("document.getElementById('tr').scrollTop = 0")
        page.wait_for_function(
            f"n => document.querySelectorAll('{ROWS}').length > n", arg=n, timeout=3000
        )
        drift = page.evaluate(
            """id => {
              const row = document.querySelector(`#entries > .row[data-id="${id}"]`);
              return row.getBoundingClientRect().top - document.getElementById('tr').getBoundingClientRect().top;
            }""",
            first,
        )
        assert abs(drift) < 60, drift
    ids = page.evaluate(
        f"[...document.querySelectorAll('{ROWS}')].map(r => r.dataset.id)"
    )
    assert len(ids) == len(set(ids)) == total
    assert page.errors == []


def test_a_sessions_patch_redraws_only_its_own_tab_and_card(server, browser, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(page, "alpha"), spawn(page, "beta")
    keep = (
        "id => document.querySelector(`#tablist .tab[data-id='${id}']`).__kept = true"
    )
    kept = (
        "id => document.querySelector(`#tablist .tab[data-id='${id}']`).__kept === true"
    )
    page.evaluate(keep, a)
    page.fill("#input", "again")
    page.press("#input", "Enter")
    turns_done(page, 2)
    assert page.evaluate(kept, a), "a patch for b rebuilt a's tab"

    page.click("#tab-fleet")
    page.wait_for_selector(f"#cards .card[data-id='{a}']")
    for id_ in (a, b):
        page.evaluate(
            "id => document.querySelector(`#cards .card[data-id='${id}']`).__kept = true",
            id_,
        )
    other = new_page(browser, [])
    other.goto(f"{server.url.split('#')[0]}#s={b}")
    other.wait_for_selector("#a2[data-view=session]")
    other.fill("#input", "once more")
    other.press("#input", "Enter")
    turns_done(other, 3)
    page.wait_for_function(
        "id => { const c = document.querySelector(`#cards .card[data-id='${id}']`);"
        " return c.__kept !== true && c.textContent.includes('done') }",
        arg=b,
    )
    assert page.evaluate(
        "id => document.querySelector(`#cards .card[data-id='${id}']`).__kept === true",
        a,
    ), "a patch for b rebuilt a's card"
    assert tab_ids(page) == [a, b]
    assert page.errors == []


# -- the keyboard (#159) ------------------------------------------------------


def focused_id(pg) -> str:
    return pg.evaluate("document.activeElement.id")


def hash_is(pg, h: str) -> None:
    pg.wait_for_function("h => location.hash === h", arg=h, timeout=3000)


def test_alt_period_and_alt_comma_move_focus_between_composer_and_transcript(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.keyboard.press("Alt+,")
    assert focused_id(page) == "tr"
    page.keyboard.press("Alt+.")
    assert focused_id(page) == "input"
    page.keyboard.type("jk")  # in a text field, plain keys are text
    assert page.input_value("#input") == "jk"
    for back in ("i", "/"):
        page.keyboard.press("Alt+,")
        page.keyboard.press(back)
        assert focused_id(page) == "input"
    assert page.input_value("#input") == "jk"
    assert page.errors == []


def test_alt_brackets_cycle_fleet_and_tabs_and_digits_pick_a_tab(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(page, "alpha"), spawn(page, "beta")
    steps = (("Alt+]", "#fleet"), ("Alt+]", f"#s={a}"), ("Alt+[", "#fleet"))
    for key, want in (*steps, ("Alt+[", f"#s={b}")):
        page.keyboard.press(key)
        hash_is(page, want)
    page.keyboard.press("Alt+,")
    for key, want in (("1", f"#s={a}"), ("0", "#fleet"), ("2", f"#s={b}")):
        page.keyboard.press(key)
        hash_is(page, want)
    page.keyboard.press("Alt+KeyN")
    hash_is(page, "#new")
    page.keyboard.press("Alt+.")
    assert focused_id(page) == "sp-text"
    page.keyboard.press("Enter")  # spawns from the composer
    page.wait_for_selector("#a2[data-view=session]")
    assert page.errors == []


def selected(pg) -> str | None:
    return pg.evaluate(
        "document.querySelector('#entries .row.sel')?.dataset.id ?? null"
    )


def row_ids(pg, cls: str = "") -> list[str]:
    return pg.evaluate(
        f"[...document.querySelectorAll('#entries .row{cls}')].map(r => r.dataset.id)"
    )


def test_j_k_and_the_turn_keys_walk_the_transcript(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "one")
    page.fill("#input", "two")
    page.press("#input", "Enter")
    turns_done(page, 2)
    rows, users = row_ids(page), row_ids(page, ".user")
    page.keyboard.press("Alt+,")  # nothing selected: the last row on screen
    assert selected(page) == rows[-1]
    walk = (
        ("k", rows[-2]),
        ("j", rows[-1]),
        ("j", rows[-1]),
        ("g", rows[0]),
        ("K", rows[0]),  # the first row is the spawn's, not a message
        ("J", users[0]),
        ("J", users[1]),
        ("K", users[0]),
        ("ArrowDown", rows[rows.index(users[0]) + 1]),
        ("ArrowUp", users[0]),
        ("G", rows[-1]),
    )
    for key, want in walk:
        page.keyboard.press(key)
        assert selected(page) == want, key
    assert page.errors == []


def test_a_selected_row_keeps_its_selection_when_it_updates_and_enter_opens_it(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    tid = page.get_attribute(".row.tool", "data-id")
    page.keyboard.press("Alt+,")
    page.keyboard.press("G")
    for _ in range(len(row_ids(page))):
        if selected(page) == tid:
            break
        page.keyboard.press("k")
    assert selected(page) == tid
    turns_done(page, 1)  # the result replaced the tool row's node
    assert selected(page) == tid
    is_open = f"document.querySelector('.row[data-id=\"{tid}\"] details').open"
    page.keyboard.press("Enter")
    assert page.evaluate(is_open) is True
    page.keyboard.press(" ")
    assert page.evaluate(is_open) is False

    # Tab is native: the row holding focus becomes the selection, and Enter on
    # its summary toggles its details once, not twice.
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.tagName") == "SUMMARY"
    holder = page.evaluate("document.activeElement.closest('.row').dataset.id")
    assert selected(page) == holder
    was = page.evaluate("document.activeElement.parentElement.open")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.parentElement.open") is not was
    assert page.errors == []


def test_a_row_redrawn_under_the_keyboard_keeps_its_focus(server, page):
    """A running tool row with focus on its summary is redrawn when the tool
    ends; the focus moves to the summary of the new node, not to the page."""
    page.goto(server.url)
    spawn(page)
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.focus(".row.tool.running summary")
    old = page.evaluate_handle("document.activeElement")
    turns_done(page, 1)
    assert page.evaluate("o => !o.isConnected", old), "the row was redrawn"
    assert page.evaluate("document.activeElement.matches('.row.tool.ok summary')")
    assert page.errors == []


def test_fleet_cards_and_archive_rows_walk_with_j_and_open_with_enter(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(page, "alpha"), spawn(page, "beta")
    close_session(page)  # b goes to the archive
    page.click("#tab-fleet")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector(f"#arch-list tr[data-id='{b}']")
    sel = "document.querySelector('#cards .sel, #arch-list .sel')?.dataset.id ?? null"
    page.keyboard.press("Alt+,")
    assert page.evaluate(sel) == a
    page.keyboard.press("j")
    assert page.evaluate(sel) == b
    page.keyboard.press("Enter")
    hash_is(page, f"#read={b}")
    page.keyboard.press("Alt+0")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.keyboard.press("k")
    assert page.evaluate(sel) == a
    page.keyboard.press("Enter")
    hash_is(page, f"#s={a}")
    page.keyboard.press("Alt+0")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.keyboard.press("/")
    assert focused_id(page) == "arch-q"
    assert page.errors == []


def test_question_mark_lists_every_key_and_escape_closes_it(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    n = page.evaluate("import('/static/js/keys.js').then(m => m.KEYS.length)")
    page.keyboard.press("?")
    page.wait_for_selector("#keymap", state="visible")
    assert page.locator("#keymap tr.k").count() == n
    page.keyboard.press("Escape")
    page.wait_for_selector("#keymap", state="hidden")
    # The ? button opens the Help tab now; the list is its "Every key".
    page.click("#help-btn")
    page.click(".helpv .hkeys")
    page.wait_for_selector("#keymap", state="visible")
    page.keyboard.press("?")
    page.wait_for_selector("#keymap", state="hidden")
    assert page.errors == []


def test_the_help_list_arriving_late_leaves_the_focus_where_it_went(server, page):
    """#433: Help focused its search box once the page list arrived, so a
    click made before then (Every key, under CI load) lost its focus to the
    box, and the ? that should close the list was typed into the search."""
    held = []

    def route(ws):
        far = ws.connect_to_server()

        def from_page(msg):
            if '"help.pages"' in msg and not held:
                held.append(lambda: far.send(msg))
            else:
                far.send(msg)

        ws.on_message(from_page)

    page.route_web_socket(re.compile(r"/ws"), route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.click("#help-btn")
    page.click(".helpv .hkeys")
    page.wait_for_selector("#keymap", state="visible")
    assert held, "the page list was not asked for"
    held[0]()  # the list arrives now, after the click
    page.wait_for_selector(".helpv .hrows > *")
    page.keyboard.press("?")
    page.wait_for_selector("#keymap", state="hidden", timeout=5000)
    assert page.input_value(".helpv input") == ""
    assert page.errors == []


@pytest.mark.parametrize("how", ["composer", "button", "hash"])
def test_help_opened_first_focuses_its_box_once_the_list_arrives(server, page, how):
    """#433's other side: the composer Help hides, or a hash route, leaves
    the focus on the page's body while the list loads. That is no click
    of the person's, so the box still takes the focus when the list comes."""
    held = []

    def route(ws):
        far = ws.connect_to_server()

        def from_page(msg):
            if '"help.pages"' in msg and not held:
                held.append(lambda: far.send(msg))
            else:
                far.send(msg)

        ws.on_message(from_page)

    page.route_web_socket(re.compile(r"/ws"), route)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.click("#input")
    if how == "composer":
        page.fill("#input", "/help workflows")
        page.keyboard.press("Enter")
    elif how == "button":
        page.click("#help-btn")
    else:
        page.evaluate("location.hash = '#help'")
    page.wait_for_selector("#a2[data-view=help]")
    page.wait_for_timeout(300)  # the composer, hidden, has let the focus go
    assert held, "the page list was not asked for"
    held[0]()
    page.wait_for_selector(".helpv .hrows > *")
    page.wait_for_function("document.activeElement.matches('.helpv input')")
    assert page.errors == []


def palette_rows(pg) -> list[str]:
    return pg.eval_on_selector_all(
        "#palette-rows [role=option]", "rs => rs.map(r => r.dataset.action)"
    )


def palette_on(pg) -> str | None:
    return pg.get_attribute("#palette .cmd-row.on", "data-action")


def test_ctrl_k_opens_the_palette_which_filters_runs_and_closes(server, page):
    """#248: the palette lists the registry's actions for this view with their
    keys, narrows them as you type, runs the chosen one with Enter and closes
    with Esc, handing focus back to where it was."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#palette", state="visible")
    assert focused_id(page) == "palette-q"
    want = page.evaluate(
        "import('/static/js/keys.js').then(m => m.ACTIONS.filter(a => m.applies(a, 'fleet')).map(a => a.id))"
    )
    assert palette_rows(page) == want
    assert page.locator("#palette [data-action=spawn] kbd").all_inner_texts() == [
        "Alt+N",
        "n",
    ]
    # The Fleet has no transcript: its row keys are not offered there.
    assert "next" not in want and "fleetNext" in want

    page.keyboard.type("new sess")
    assert palette_rows(page)[0] == "spawn"
    assert page.locator("#palette .cmd-row.on .nm b").count() == len("new sess")
    page.keyboard.press("Enter")
    page.wait_for_selector("#palette", state="hidden")
    hash_is(page, "#new")

    # Typing in the new tab's message box: the chord still opens it, Esc closes
    # it without the Esc action, and the box has its focus back.
    page.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    page.focus("#sp-text")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#palette", state="visible")
    page.keyboard.type("zzqx")
    page.wait_for_selector("#palette-rows .empty")
    page.keyboard.press("Escape")
    page.wait_for_selector("#palette", state="hidden")
    assert focused_id(page) == "sp-text"

    # Arrows walk the list and wrap; the chord again closes it.
    page.keyboard.press("Control+k")
    rows = palette_rows(page)
    assert palette_on(page) == rows[0]
    page.keyboard.press("ArrowDown")
    assert palette_on(page) == rows[1]
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    assert palette_on(page) == rows[-1]
    page.keyboard.press("Control+k")
    page.wait_for_selector("#palette", state="hidden")
    page.keyboard.press("Control+k")
    page.keyboard.type("previous tab")
    assert palette_rows(page) == ["tabPrev"]
    page.keyboard.press("Enter")
    hash_is(
        page, "#fleet"
    )  # no sessions and #new is not in the cycle: either way, the Fleet
    assert page.errors == []


def test_every_key_and_every_action_reach_the_list_and_the_palette(server, page):
    """#248: the ? list shows every key of the registry with its action's
    title, and the palette offers every action not kept out of it in some view.
    That every key the client answers is in the registry is
    test_only_keys_js_listens_for_keys_on_the_page."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    keys = page.evaluate(
        "import('/static/js/keys.js').then(m => m.KEYS.map(k => [k.label, k.action.title]))"
    )
    page.keyboard.press("?")
    page.wait_for_selector("#keymap", state="visible")
    shown = page.eval_on_selector_all(
        "#keymap tr.k", "rs => rs.map(r => [...r.cells].map(c => c.textContent))"
    )
    assert sorted(shown) == sorted(keys)
    page.keyboard.press("Escape")

    offered = set()

    def files():
        page.evaluate("location.hash = '#files'")
        page.wait_for_selector("#a2[data-view=files]")

    for go in (lambda: None, lambda: spawn(page, "hello"), files):
        go()
        page.keyboard.press("Control+k")
        page.wait_for_selector("#palette", state="visible")
        offered |= set(palette_rows(page))
        page.keyboard.press("Escape")
        page.wait_for_selector("#palette", state="hidden")
    want = page.evaluate(
        "import('/static/js/keys.js').then(m => m.ACTIONS.filter(a => a.palette !== false).map(a => a.id))"
    )
    assert offered == set(want)
    assert page.errors == []


def test_g_in_a_long_transcript_mounts_and_selects_the_first_entry(replay_server, page):
    page.goto(replay_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "replay")
    page.press("#input", "Enter")
    page.wait_for_function(
        "document.getElementById('s-status').textContent.trim() === 'done'",
        timeout=60_000,
    )
    page.reload()
    page.wait_for_function("window.__a2snapshot && window.__a2snapshot.painted")
    total = page.evaluate("window.__a2snapshot.count")
    assert page.locator(ROWS).count() < total
    page.keyboard.press("Alt+,")
    page.keyboard.press("g")
    assert page.locator(ROWS).count() == total
    assert selected(page) == row_ids(page)[0]


def menu_rows(pg) -> list[str]:
    return pg.evaluate(
        "[...document.querySelectorAll('#cmd-menu .cmd-row .nm')].map(n => n.textContent)"
    )


def test_the_menu_completes_a_model_and_esc_closes_it_without_interrupting(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.fill("#input", "/busy 3")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.click("#input")
    page.keyboard.type("/mo")
    page.wait_for_selector("#cmd-menu:not([hidden])")
    assert menu_rows(page)[0] == "/model"
    page.keyboard.press("Tab")
    assert page.input_value("#input") == "/model "
    page.keyboard.type("son")
    page.keyboard.press("Enter")  # accepts the highlighted model
    assert page.input_value("#input") == "/model sonnet "
    page.keyboard.press("Escape")
    assert page.is_hidden("#cmd-menu")
    assert page.is_visible(".row.tool.running"), "Esc on the menu does not interrupt"
    page.press("#input", "Enter")
    page.wait_for_function(
        "() => document.getElementById('chip-model').textContent === 'sonnet'"
    )
    assert page.input_value("#input") == ""
    assert page.errors == []


def test_spawn_completes_agents_here_and_on_a_link_then_flags_and_their_values(
    linked, browser, page
):
    """/spawn offers this server's agents, the default first, then each
    linked server's as agent@server, then its flags and their values; the
    prompt completes nothing. /announce offers its flags (#352)."""
    beta_session(linked, browser)
    page.goto(linked.alpha.url)
    page.wait_for_selector(
        "#remotes .remote[data-server=beta] .band-link:has-text('linked')"
    )
    spawn(page)
    page.click("#input")
    page.keyboard.type("/spawn ")
    page.wait_for_function(
        "[...document.querySelectorAll('#cmd-menu .cmd-row .nm')]"
        ".some(n => n.textContent === 'opus@beta')"
    )
    assert menu_rows(page) == ["opus", "deepseek", "opus@beta", "deepseek@beta"]
    page.keyboard.type("op@b")
    page.keyboard.press("Tab")
    assert page.input_value("#input") == "/spawn opus@beta "
    page.keyboard.type("--mo")
    page.keyboard.press("Enter")  # accepts the flag, sends nothing
    assert page.input_value("#input") == "/spawn opus@beta --model "
    page.keyboard.type("son")
    page.keyboard.press("Enter")
    assert page.input_value("#input") == "/spawn opus@beta --model sonnet "
    page.keyboard.type("-")
    flags = menu_rows(page)
    assert "--effort" in flags and "--quiet" in flags and "--model" not in flags
    page.keyboard.type("-effort ")
    assert "high" in menu_rows(page)
    page.keyboard.type("high fix the ")
    assert menu_rows(page) == []
    page.fill("#input", "")
    page.keyboard.type("/announce deploy at five --cr")
    assert menu_rows(page) == ["--critical"]
    page.keyboard.type(" --until ")
    assert menu_rows(page) == []
    assert page.errors == []


def test_the_menu_shows_nothing_inside_spawns_prompt_and_comes_back(server, page):
    """#764: once /spawn's prompt began, the menu stayed open with no rows,
    an empty strip over the box. It hides, lets keys through, and shows again
    when the line has something to offer."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.click("#input")
    page.keyboard.type("/spawn o")
    page.wait_for_selector("#cmd-menu .cmd-row", state="visible")
    page.keyboard.press("Tab")
    page.keyboard.type("fix the flaky test")
    assert page.input_value("#input") == "/spawn opus fix the flaky test"
    assert not page.is_visible("#cmd-menu")
    page.keyboard.press("Tab")  # nothing to accept: the text stays as typed
    assert page.input_value("#input") == "/spawn opus fix the flaky test"
    page.fill("#input", "")
    page.keyboard.type("/spawn ")
    page.wait_for_selector("#cmd-menu .cmd-row", state="visible")
    assert page.errors == []


def test_the_chip_keeps_the_configured_model_and_the_panel_adds_the_resolved_id(
    server, page
):
    """The id the harness names after its first init is not what the chip
    flips to (#243)."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    turns_done(page, 1)
    page.hover("#p-session")
    page.wait_for_selector("#p-session .pcard", state="visible")
    page.wait_for_function(
        "document.getElementById('s-model').textContent.includes(' → ')"
    )
    configured, resolved = page.inner_text("#s-model").split(" → ")
    assert page.inner_text("#chip-model") == configured != resolved
    assert page.get_attribute("#chip-model", "title") == resolved
    assert page.errors == []


def test_alt_slash_with_a_draft_runs_a_command_and_keeps_the_draft(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.fill("#input", "half a thought")
    page.keyboard.press("Alt+/")
    page.wait_for_selector("#cmd-filter")  # prefilled with "/"
    page.keyboard.type("effort lo")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.wait_for_function(
        "() => document.getElementById('chip-effort').textContent === 'low effort'"
    )
    assert page.input_value("#input") == "half a thought"
    assert page.errors == []


def test_an_unknown_command_is_flagged_and_claudes_commands_render(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.fill("#input", "/bogus x")
    page.wait_for_selector(".composer.bad")
    page.press("#input", "Enter")
    page.wait_for_selector('.toast.error .msg:has-text("// to send it as text")')
    page.fill("#input", "/context")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.command .cmd")
    # textContent: rows use content-visibility:auto, so innerText of a row not
    # yet painted reads empty (#161).
    assert page.text_content(".row.command .cmd") == "/context"
    assert page.errors == []


def test_clicking_the_model_chip_opens_the_menu_on_models(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.click("#chip-model")
    page.wait_for_selector("#cmd-menu:not([hidden])")
    assert page.input_value("#input") == "/model "
    assert menu_rows(page)[:3] == ["opus", "sonnet", "haiku"]
    assert page.errors == []


def test_a_chip_click_over_a_draft_keeps_the_draft(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.fill("#input", "keep me")
    page.click("#chip-effort")
    page.wait_for_selector("#cmd-filter")
    assert page.input_value("#cmd-filter") == "/effort "
    page.keyboard.type("lo")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.wait_for_function(
        "() => document.getElementById('chip-effort').textContent === 'low effort'"
    )
    assert page.input_value("#input") == "keep me"
    assert page.errors == []


def test_help_opens_the_menu_and_sends_nothing(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.fill("#input", "/help")
    page.press("#input", "Enter")
    page.wait_for_selector("#cmd-menu:not([hidden])")
    assert page.input_value("#input") == "/"
    assert menu_rows(page)[0] == "/model"
    assert page.evaluate("document.querySelectorAll('.row.user').length") == 1
    assert page.errors == []


def test_an_opencode_session_streams_and_calls_aegis(server, page):
    page.goto(server.url)
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    pick(page, "#sp-agent", "deepseek")
    page.click("#sp-go")
    page.wait_for_selector("#a2[data-view=session]")
    # Subscribed before the stream starts: the text can only arrive as patches.
    page.fill("#input", "/stream 6")
    page.press("#input", "Enter")
    # The text as it stood when chunk1 landed, read in the same call: innerText
    # of an undrawn row is '', which has no chunk6 in it either (#238).
    prose = page.wait_for_function(
        "[...document.querySelectorAll('.row.prose .body')]"
        ".map(b => b.textContent).find(t => t.includes('chunk1'))"
    ).json_value()
    assert "chunk6" not in prose, "the text is drawn while it streams"
    turns_done(page, 1)
    page.hover("#p-session")
    page.wait_for_selector("#p-session .pcard", state="visible")
    assert page.inner_text("#s-harness") == "OpenCode"
    assert page.inner_text("#s-model") == "opencode-go/fake-pro"
    page.wait_for_function(
        "document.querySelector('#s-cost').textContent === '$0.0020'"
    )

    page.fill("#input", "/mcp meta {}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    assert "meta" in page.locator(".row.tool.ok").last.inner_text()
    assert "OpenCode 2.0.28" in page.inner_text("#entries")


# -- attention (#171) -----------------------------------------------------------


def report(pg, **args) -> None:
    pg.fill("#input", f"/mcp turn_end {json.dumps(args)}")
    pg.press("#input", "Enter")


def test_a_question_marks_the_tab_card_and_band_and_the_fleet_groups_it(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    first = page.evaluate("location.hash.slice(3)")
    spawn(page, "hello")
    report(page, attention="needs_you", line="Rebase or merge?", replies=[])
    turns_done(page, 2)
    page.wait_for_selector(".tab.on svg.ic use[href='#g-need']", state="attached")
    page.click("#tab-fleet")
    page.wait_for_selector(".card .ask >> text=Rebase or merge?")
    assert page.inner_text(".grp-h >> nth=0") == "Needs you"
    cards = page.eval_on_selector_all(".card", "cs => cs.map(c => c.dataset.id)")
    assert cards[-1] == first  # the done session sits below the one that needs you
    assert "need you" in page.inner_text("#band-counts")
    page.click(".seg button[data-order=tabs]")
    page.reload()
    page.wait_for_selector("#a2[data-view=fleet]")
    assert (
        page.eval_on_selector_all(".card", "cs => cs.map(c => c.dataset.id)")[0]
        == first
    )
    assert page.locator(".grp-h").count() == 0
    assert page.errors == []


@pytest.fixture
def queue_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "queues:\n  q: {agent: opus}\n")
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def enqueue(pg, payload: str) -> None:
    args = {"queue": "q", "payload": payload, "callback": False}
    pg.fill("#input", f"/mcp queue_enqueue {json.dumps(args)}")
    pg.press("#input", "Enter")


def fleet_unfolded(pg, until: str, timeout: float = 30) -> None:
    """The Fleet, opening groups until `until` shows: a worker joins the group
    of the session that enqueued it a moment after the enqueue, and a group is
    one folded stack until clicked."""
    pg.click("#tab-fleet")
    pg.wait_for_selector("#a2[data-view=fleet]")
    end = time.monotonic() + timeout
    while not pg.locator(until).first.is_visible():
        assert time.monotonic() < end, f"no {until} in the Fleet"
        if pg.locator("#cards .stack").count():
            pg.click("#cards .stack >> nth=0")
        pg.wait_for_timeout(200)


def test_a_session_waiting_on_a_worker_names_it_and_opens_it(queue_server, page):
    """#420: a session waiting on its queue task read a bare "waiting"."""
    page.goto(queue_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    boss = spawn(page)
    args = {"queue": "q", "payload": "/busy 20"}
    page.fill("#input", f"/mcp queue_enqueue {json.dumps(args)}")
    page.press("#input", "Enter")
    row = page.wait_for_selector("#s-wait-sec:not([hidden]) .kv.wait.go")
    handle = row.query_selector("span").text_content()
    assert row.query_selector(".r").text_content() == "queue q · running"
    fleet_unfolded(
        page, f"#cards .card[data-id='{boss}'] .s >> text=waiting · {handle}"
    )
    page.click(f"#cards .card[data-id='{boss}']")
    page.click("#s-waiting .kv.wait.go")
    page.wait_for_function(
        "h => document.getElementById('s-handle').textContent === h", arg=handle
    )
    assert page.locator("#s-worker >> text=worker · q").count() == 1
    assert page.errors == []


def card_ids(pg) -> list[str]:
    return pg.eval_on_selector_all("#cards .card", "cs => cs.map(c => c.dataset.id)")


def card_opacity(pg, sid: str) -> str:
    return pg.evaluate(
        "id => getComputedStyle(document.querySelector(`#cards .card[data-id='${id}']`)).opacity",
        sid,
    )


def test_a_finished_worker_fades_and_sinks_below_the_live_cards_and_an_errored_one_does_not(
    queue_server, page
):
    """#249: a worker whose task is over kept a card identical to a live
    session's, in the group of whatever it last reported."""
    page.goto(queue_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    boss = spawn(page, "hello")
    enqueue(page, "/exit 4")
    turns_done(page, 2)
    fleet_unfolded(page, "#cards .card.at-error .badge >> text=worker · q")
    failed = page.get_attribute("#cards .card.at-error", "data-id")
    page.click("#tab-fleet")
    page.click(f"#tablist .tab[data-id='{boss}']")
    enqueue(page, "/busy 4")
    fleet_unfolded(page, "#cards .card:not(.at-error) .badge >> text=worker · q")
    worker = page.get_attribute("#cards .card:not(.at-error):has(.badge)", "data-id")
    # Live: not finished, but quiet (#386): dimmed, last, with no tab.
    assert page.locator(f"#cards .card[data-id='{worker}'].finished").count() == 0
    assert page.locator(f"#cards .card[data-id='{worker}'].quiet").count() == 1
    assert card_opacity(page, worker) == "0.55"
    # Done, the task archives the worker, out of sight until the chip shows
    # workers (#331); reopened, its task is still over.
    page.wait_for_selector("#arch-workers:not([hidden]) b >> text=1", timeout=20000)
    assert page.locator(f"#cards .card[data-id='{worker}']").count() == 0
    assert page.locator(f"#arch-list tr[data-id='{worker}']").count() == 0
    page.click("#arch-workers")
    page.wait_for_selector("#arch-workers.on[aria-pressed=true]")
    page.click(f"#arch-list tr[data-id='{worker}'] .btn.reopen")
    page.wait_for_selector("#a2[data-view=session][data-mode=live]")
    live = spawn(page, "still going")
    fleet_unfolded(page, f"#cards .card[data-id='{worker}'].finished")
    # A live card above it, whatever the order the tabs are in. The worker is
    # in its enqueuer's group, which keeps its members together: it sinks to
    # the bottom of the group, below the boss and the errored worker.
    ids = card_ids(page)
    assert sorted(ids) == sorted([failed, boss, live, worker])
    assert ids.index(worker) > max(ids.index(boss), ids.index(failed))
    assert page.locator(f"#cards .card[data-id='{failed}'].finished").count() == 0
    assert card_opacity(page, failed) == "1"
    assert card_opacity(page, worker) == "0.5"
    assert card_opacity(page, live) == "1"
    # Still reachable, and in full view under the pointer.
    page.hover(f"#cards .card[data-id='{worker}']")
    assert card_opacity(page, worker) == "1"
    page.mouse.move(0, 0)
    assert card_opacity(page, worker) == "0.5"
    page.click(f"#cards .card[data-id='{worker}']")
    page.wait_for_selector("#a2[data-view=session]")
    assert page.evaluate("location.hash.slice(3)") == worker
    # An errored turn is not faded, though the task behind it is over.
    page.fill("#input", "/exit 4")
    page.press("#input", "Enter")
    fleet_unfolded(page, f"#cards .card[data-id='{worker}'].at-error")
    assert page.locator(f"#cards .card[data-id='{worker}'].finished").count() == 0
    assert card_opacity(page, worker) == "1"
    assert page.errors == []


def test_the_session_panel_names_the_server_and_marks_a_queue_worker(
    queue_server, page
):
    """The panel said neither which server a session runs on (only in the
    hover card) nor that it was a queue worker, which the Fleet card says."""
    page.goto(queue_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    server = page.evaluate("localStorage.getItem('aegis.server')")
    assert server
    page.wait_for_selector(f"#s-at >> text=@{server}")
    assert page.is_hidden("#s-worker")
    # A worker that outlives the test: one done with its task is archived and
    # its open panel goes back to the Fleet, which a slow runner reached
    # before the badge was checked when the task took 4 s.
    enqueue(page, "/busy 60")
    fleet_unfolded(page, "#cards .card .badge >> text=worker · q")
    page.click("#cards .card:has(.badge)")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_selector("#s-worker:visible >> text=worker · q")
    assert page.text_content("#s-at") == f"@{server}"
    assert page.errors == []


def test_a_click_on_a_quiet_card_opens_it_when_a_patch_overtakes_the_unquiet(
    queue_server, page
):
    """A working session's card patch that the server sent before it took the
    click's unquiet replaced the session the click had read, so the reply
    unquieted a copy and the page, seeing the session still quiet, left it
    for the next tab: the session panel test's CI failure."""
    gate = {"worker": None, "held": None}

    def route(ws):
        far = ws.connect_to_server()

        def from_page(msg):
            if gate["worker"] and '"session.unquiet"' in msg:
                gate["held"] = msg
            else:
                far.send(msg)

        def from_server(msg):
            ws.send(msg)
            # The unquiet goes out behind a patch of the still-quiet worker. A
            # merge carries only what changed, so it may not name `quiet` at
            # all; any patch of the worker replaces the meta the click read.
            if gate["held"] and gate["worker"] in msg and '"patch"' in msg:
                far.send(gate.pop("held"))
                gate["held"] = None

        ws.on_message(from_page)
        far.on_message(from_server)

    page.route_web_socket(re.compile(r"/ws"), route)
    page.goto(queue_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    enqueue(page, "/stream 400")  # a card patch every few hundred ms
    fleet_unfolded(page, "#cards .card.quiet .badge >> text=worker · q")
    worker = page.get_attribute("#cards .card:has(.badge)", "data-id")
    gate["worker"] = worker
    page.click(f"#cards .card[data-id='{worker}']")
    page.wait_for_selector(f"#tablist .tab[data-id='{worker}']")
    page.wait_for_selector("#s-worker:visible >> text=worker · q")
    assert page.evaluate("location.hash.slice(3)") == worker
    assert page.errors == []


def test_a_patch_that_changes_a_cards_group_regroups_the_open_fleet(
    server, browser, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a, b = spawn(page, "alpha"), spawn(page, "beta")
    page.click("#tab-fleet")
    page.wait_for_selector(f"#cards .card[data-id='{b}']")
    assert page.locator(".grp-h").count() == 0  # the order bar's heading names the list
    other = new_page(browser, [])
    other.goto(f"{server.url.split('#')[0]}#s={b}")
    other.wait_for_selector("#a2[data-view=session]")
    report(other, attention="needs_you", line="Which branch?", replies=[])
    page.wait_for_selector(".card .ask >> text=Which branch?")
    assert page.locator(".grp-h").all_inner_texts() == ["Needs you", "Everything else"]
    assert page.eval_on_selector_all(".card", "cs => cs.map(c => c.dataset.id)") == [
        b,
        a,
    ]
    assert page.errors == []


def test_a_read_review_leaves_the_fleets_needs_you_group(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    report(page, attention="review", line="Read the spec", replies=[])
    turns_done(page, 2)
    page.wait_for_selector(".tab.on .dot.ready", timeout=6000)  # read: idle dot
    page.click("#tab-fleet")
    page.wait_for_selector(f"#cards .card.at-review[data-id='{sid}']")
    assert page.locator(".grp-h").count() == 0  # not under "Needs you"
    assert "review" in page.inner_text("#band-counts")  # the band counts attention
    assert page.errors == []


def test_reply_pills_send_their_text_and_all_disappear(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    plan = [{"text": "read", "state": "done"}, {"text": "fix", "state": "doing"}]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_selector("#s-plan-sec:not([hidden]) >> text=fix")
    marks = page.eval_on_selector_all(
        "#s-plan > div > svg.ic",
        """ms => ms.map(m => {
          const s = getComputedStyle(m);
          return [m.getAttribute('class'), s.width, s.animationName, s.color];
        })""",
    )
    ok = page.evaluate(
        "getComputedStyle(document.getElementById('a2')).getPropertyValue('--ok').trim()"
    )
    probe = page.evaluate(
        f"(() => {{ const d = document.createElement('i'); d.style.color = '{ok}';"
        " document.body.append(d); const c = getComputedStyle(d).color; d.remove(); return c; })()"
    )
    assert [(c, w, a) for c, w, a, _ in marks] == [
        ("ic done", "12px", "none"),
        ("ic work", "12px", "none"),
    ]
    assert marks[0][3] == probe
    report(
        page,
        attention="needs_you",
        line="Rebase or merge?",
        replies=["rebase onto main", "merge main into it"],
    )
    turns_done(page, 3)
    page.wait_for_selector("#s-ask:not([hidden]) >> text=Rebase or merge?")
    page.wait_for_selector("#replies:not([hidden]) .rp >> text=merge main into it")
    page.click("#replies .rp >> text=rebase onto main")
    page.wait_for_selector("#replies", state="hidden")
    turns_done(page, 4)
    # textContent: the echo's row is new, and a content-visibility:auto row
    # reads empty through innerText until a frame has drawn it (#238, #161).
    assert "rebase onto main" in page.text_content(".row.user >> nth=-1")
    assert page.locator("#replies .rp").count() == 0 or page.is_hidden("#replies")
    assert "at-done" in page.get_attribute("#s-status", "class").split()
    assert page.errors == []


SETTINGS_CONFIG = (
    "# kept across a save\n"
    "default_agent: opus\nagents:\n  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    "  bad.one: {harness: claude-code, model: nope, effort: high, permission: full}\n"
)


@pytest.fixture
def settings_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(SETTINGS_CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def open_settings(pg, url: str) -> None:
    pg.goto(url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.keyboard.press("Alt+KeyS")
    pg.wait_for_selector("#a2[data-view=settings]")
    pg.wait_for_selector('.set-agent[data-row="agents.opus"]')


def test_settings_saves_an_edit_to_the_file_and_the_composer_follows(
    settings_server, page
):
    open_settings(page, settings_server.url)
    pick(page, '.set-agent[data-row="agents.opus"] pick-chip[name=effort]', "max")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "# kept across a save" in text and "effort: max" in text
    page.click("#tab-add")
    page.wait_for_function("document.querySelector('#sp-effort').value === 'max'")
    assert page.errors == []


def test_settings_parks_a_harness_after_minutes_written_as_seconds(
    settings_server, page
):
    open_settings(page, settings_server.url)
    page.fill('#set-park [data-row="park.claude-code"] input', "20")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "# kept across a save" in text and "claude-code: 1200" in text
    page.wait_for_function(
        "document.querySelector('#set-park [data-row=\"park.claude-code\"] input').value === '20'"
    )
    page.fill('#set-park [data-row="park.claude-code"] input', "")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    assert "park" not in (settings_server.root / ".aegis.yaml").read_text()
    assert page.errors == []


NAP_YAML = (
    "id: nap\ntitle: Nap\nsay: Nap a while.\nroot:\n  seq:\n"
    "    - {wait: 1s, id: rest, say: Rest a second.}\n  id: all\n  say: Rest.\n"
)


def test_settings_imports_lists_and_exports_saved_workflows(
    settings_server, page, tmp_path
):
    open_settings(page, settings_server.url)
    page.wait_for_selector('#set-wf-list .set-wf[data-wf="loop"]')
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: bad\ntitle: Bad\nsay: Bad.\nroot: {seq: [{wait: 1s}]}\n")
    page.set_input_files("#set-wf-import", str(bad))
    page.wait_for_selector("#set-wf-status >> text=does not lint")
    assert not (settings_server.root / ".aegis/workflows/bad.yaml").exists()
    good = tmp_path / "nap.yaml"
    good.write_text(NAP_YAML)
    page.set_input_files("#set-wf-import", str(good))
    page.wait_for_selector('#set-wf-list .set-wf[data-wf="nap"]')
    saved = settings_server.root / ".aegis/workflows/nap.yaml"
    assert saved.read_text() == NAP_YAML
    # The person's own save: the history names them, not an agent or a hand edit.
    page.wait_for_selector('.set-wf[data-wf="nap"] >> text=saved by')
    assert "saved by hand" not in page.inner_text('.set-wf[data-wf="nap"]')
    page.click('.set-wf[data-wf="nap"] button >> text=Steps')
    page.wait_for_selector(
        '.set-wf[data-wf="nap"] .set-wf-steps >> text=Rest a second.'
    )
    with page.expect_download() as dl:
        page.click('.set-wf[data-wf="nap"] button >> text=Export')
    assert dl.value.suggested_filename == "nap.yaml"
    assert Path(dl.value.path()).read_text() == NAP_YAML
    # The same id again asks before replacing the project's file.
    again = tmp_path / "again" / "nap.yaml"
    again.parent.mkdir()
    again.write_text(NAP_YAML.replace("Nap a while.", "Nap longer."))
    page.set_input_files("#set-wf-import", str(again))
    page.wait_for_selector(
        "#dialog:not([hidden]) >> text=Replace the saved workflow nap?"
    )
    page.click("#dialog .ok")
    # The status already reads "Imported nap." from the first import, so wait
    # on the file the replacing save writes, not on the status line.
    deadline = time.monotonic() + 10
    while "Nap longer." not in saved.read_text() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "Nap longer." in saved.read_text()
    page.wait_for_selector("#set-wf-status >> text=Imported nap.")
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.errors == []


def test_settings_sets_the_workflow_pool(settings_server, page):
    open_settings(page, settings_server.url)
    page.fill('#set-wf-pool [data-row="workflows.total"] input', "6")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "# kept across a save" in text and "total: 6" in text
    assert page.errors == []


def saved_ok(page) -> None:
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )


def test_a_settings_redraw_keeps_the_import_status(settings_server, page, tmp_path):
    open_settings(page, settings_server.url)
    page.wait_for_selector('#set-wf-list .set-wf[data-wf="loop"]')
    good = tmp_path / "nap.yaml"
    good.write_text(NAP_YAML)
    page.set_input_files("#set-wf-import", str(good))
    page.wait_for_selector("#set-wf-status >> text=Imported nap.")
    # The file changes on disk: the config channel sends it and Settings redraws.
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG
        + "  extra: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    )
    page.wait_for_selector('.set-agent[data-row="agents.extra"]')
    assert page.inner_text("#set-wf-status") == "Imported nap."
    assert page.errors == []


def test_a_rename_or_removal_carries_to_the_workflow_pool(settings_server, page):
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG + "workflows: {max_agents: {total: 4, opus: 2, bad.one: 1}}\n"
    )
    open_settings(page, settings_server.url)
    page.wait_for_selector('#set-wf-pool [data-row="workflows.opus"]')
    page.fill('.set-agent[data-row="agents.opus"] input[name=name]', "big")
    page.click('.set-agent[data-row="agents.bad.one"] button >> text=Remove')
    saved_ok(page)
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "big: 2" in text and "opus: 2" not in text and "bad.one" not in text
    page.wait_for_selector('#set-wf-pool [data-row="workflows.big"]')
    assert page.errors == []


def test_a_renamed_agents_pool_row_edits_its_new_name(settings_server, page):
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG + "workflows: {max_agents: {total: 4, opus: 2, bad.one: 1}}\n"
    )
    open_settings(page, settings_server.url)
    page.wait_for_selector('#set-wf-pool [data-row="workflows.opus"]')
    page.fill('.set-agent[data-row="agents.opus"] input[name=name]', "big")
    # Straight into its pool row: the click ends the rename, and the row
    # it lands on is renamed where it stands.
    page.fill('#set-wf-pool [data-row="workflows.opus"] input', "3")
    page.wait_for_selector('#set-wf-pool [data-row="workflows.big"]')
    assert not page.query_selector('#set-wf-pool [data-row="workflows.opus"]')
    big = '#set-wf-pool [data-row="workflows.big"] input'
    assert page.eval_on_selector(big, "n => n.value") == "3"
    # Typed a key at a time, a name passes through "big" on its way to
    # "big2": the pool moves on the change, so big keeps its own number.
    name = page.query_selector('.set-agent[data-row="agents.bad.one"] input[name=name]')
    name.fill("")
    name.type("big2")
    page.keyboard.press("Tab")
    page.wait_for_selector('#set-wf-pool [data-row="workflows.big2"]')
    saved_ok(page)
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "big: 3" in text and "big2: 1" in text and "total: 4" in text
    assert "opus: 2" not in text
    assert page.errors == []


def test_a_pool_entry_for_no_agent_is_shown_and_cleared(settings_server, page):
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG + "workflows: {max_agents: {total: 4, ghost: 2}}\n"
    )
    open_settings(page, settings_server.url)
    row = '#set-wf-pool [data-row="workflows.ghost"]'
    page.wait_for_selector(row + " >> text=not an agent")
    page.click(row + " button >> text=Clear")
    page.wait_for_selector(row, state="detached")
    saved_ok(page)
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "ghost" not in text and "total: 4" in text
    assert page.errors == []


def frame_with(pg, frames: list[str], text: str) -> None:
    """Wait until the page has received a websocket frame carrying `text`."""
    deadline = time.monotonic() + 10
    while not any(text in f for f in frames):
        assert time.monotonic() < deadline, f"no frame carried {text!r}"
        pg.wait_for_timeout(50)


def test_a_config_push_under_a_choice_being_typed_keeps_it(settings_server, page):
    """A chip's typed filter is not an edit until Enter takes it, so a config
    that arrives in between must not redraw the form under it: Enter would land
    on a fresh chip and Save stay disabled (#284). The form catches up once the
    focus leaves, as an edited form does: it keeps the edit and says the file
    moved."""
    frames = frames_on(page)
    open_settings(page, settings_server.url)
    chip = '.set-agent[data-row="agents.opus"] pick-chip[name=effort]'
    page.click(chip + " input")
    page.fill(chip + " input", "max")
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG
        + "  extra: {harness: claude-code, model: sonnet, effort: low, permission: read}\n"
    )
    frame_with(page, frames, "extra")
    page.press(chip + " input", "Enter")
    page.wait_for_selector("#set-save:not([disabled])", timeout=2000)
    assert picked(page, chip) == "max"
    page.click("#set-status")  # the focus leaves the field
    page.wait_for_selector("#set-stale", timeout=5000)
    assert picked(page, chip) == "max"
    assert page.errors == []


def test_a_links_push_under_a_choice_being_typed_keeps_it(linked, page):
    """The same for the links channel: a link going offline redraws Servers,
    and must not take the chip being typed in with it (#284)."""
    frames = frames_on(page)
    open_settings(page, linked.alpha.url)
    page.wait_for_selector("#set-servers .link-beta")
    chip = '.set-agent[data-row="agents.opus"] pick-chip[name=effort]'
    page.click(chip + " input")
    page.fill(chip + " input", "max")
    linked.beta.stop()
    frame_with(page, frames, '"offline"')
    page.press(chip + " input", "Enter")
    page.wait_for_selector("#set-save:not([disabled])", timeout=2000)
    assert picked(page, chip) == "max"
    page.click("#set-status")
    page.wait_for_function(
        "document.querySelector('#set-servers .link-beta')?.textContent.includes('offline')"
    )
    assert picked(page, chip) == "max"
    assert not [e for e in page.errors if "server_offline" not in e]


def test_an_edit_on_disk_reloads_the_open_settings_page(settings_server, page):
    open_settings(page, settings_server.url)
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG
        + "  extra: {harness: claude-code, model: sonnet, effort: low, permission: read}\n"
    )
    page.wait_for_selector('.set-agent[data-row="agents.extra"]', timeout=5000)


def test_an_edit_on_disk_under_unsaved_edits_offers_reload(settings_server, page):
    open_settings(page, settings_server.url)
    effort = '.set-agent[data-row="agents.opus"] pick-chip[name=effort]'
    pick(page, effort, "max")
    (settings_server.root / ".aegis.yaml").write_text(SETTINGS_CONFIG + "# changed\n")
    page.wait_for_selector("#set-stale", timeout=5000)
    assert picked(page, effort) == "max"
    page.click("#set-reload")
    page.wait_for_function(
        "document.querySelector('.set-agent[data-row=\"agents.opus\"] pick-chip[name=effort]').value === 'high'"
    )


def test_run_doctor_marks_the_row(settings_server, page):
    open_settings(page, settings_server.url)
    page.click("#set-doctor")
    card = '.set-agent[data-row="agents.bad.one"]'
    page.wait_for_selector(card + ".warn", timeout=15000)
    assert "does not list 'nope'" in page.text_content(card)
    assert "1 warning" in page.text_content("#set-summary")


def test_typing_in_settings_survives_session_patches(settings_server, page):
    open_settings(page, settings_server.url)
    box = "#set-agents .set-agent:first-child input[name=name]"  # opus, renamed
    page.click(box)
    page.keyboard.press("End")
    page.keyboard.type("-x")
    page.evaluate(
        "window.dispatchEvent(new HashChangeEvent('hashchange'))"
    )  # a render() with no view change
    page.keyboard.type("y")
    assert page.input_value(box) == "opus-xy"
    assert page.evaluate("document.activeElement.name") == "name"


@pytest.fixture
def empty_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def test_an_empty_root_offers_set_up_and_saving_creates_the_file(empty_server, page):
    page.goto(empty_server.url + "#settings")
    page.wait_for_selector("#set-setup")
    page.click("#set-setup")
    page.wait_for_selector('.set-agent[data-row="agents.opus"]', timeout=15000)
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    assert "default_agent: opus" in (empty_server.root / ".aegis.yaml").read_text()


def test_renaming_the_default_agent_carries_to_the_default(settings_server, page):
    open_settings(page, settings_server.url)
    page.fill('.set-agent[data-row="agents.opus"] input[name=name]', "big")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    text = (settings_server.root / ".aegis.yaml").read_text()
    assert "default_agent: big" in text and "  big:" in text


def test_renaming_an_agent_carries_to_the_queues_that_run_it(settings_server, page):
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG + "queues:\n  q: {agent: opus}\n"
    )
    open_settings(page, settings_server.url)
    page.wait_for_selector('.set-queue[data-row="queues.q"]')
    page.fill('.set-agent[data-row="agents.opus"] input[name=name]', "big")
    assert (
        picked(page, '.set-queue[data-row="queues.q"] pick-chip[name=agent]') == "big"
    )
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    assert "agent: big" in (settings_server.root / ".aegis.yaml").read_text()


def test_settings_sets_a_queue_priority_and_the_worker_limit(settings_server, page):
    (settings_server.root / ".aegis.yaml").write_text(
        SETTINGS_CONFIG + "queues:\n  q: {agent: opus}\n"
    )
    open_settings(page, settings_server.url)
    page.wait_for_selector('.set-queue[data-row="queues.q"]')
    page.fill('.set-queue[data-row="queues.q"] input[name=priority]', "0")
    page.fill("#set-max-workers input[name=max_workers]", "6")
    page.click("#set-save")
    page.wait_for_function(
        "document.querySelector('#set-status').textContent === 'Saved'"
    )
    data = YAML(typ="safe").load((settings_server.root / ".aegis.yaml").read_text())
    assert data["queues"]["q"] == {"agent": "opus", "priority": 0}
    assert data["max_workers"] == 6
    assert page.errors == []


def test_a_reply_read_on_screen_turns_its_mark_and_clears_the_done_badge(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    report(page, attention="done", line="did it", replies=[])
    turns_done(page, 2)
    # On screen and focused for a second: both replies become read.
    page.wait_for_function(
        "() => document.querySelectorAll('.row.prose .rm .ic.i-read').length >= 2"
        " && !document.querySelector('.row.prose .rm .ic.i-unread')",
        timeout=6000,
    )
    page.wait_for_selector(".tab.on .dot.ready")  # done, read: the plain idle dot
    assert page.errors == []


@pytest.mark.parametrize("width", [1280, 390])
def test_a_one_line_reply_is_as_tall_as_its_line(server, browser, width):
    """#743: the gutter stacked the read mark over the read-aloud chip, 45 px
    beside a 26 px line, so each one-line reply left a band under it. The two
    sit side by side on the line, and the row is as tall as its text."""
    errors: list = []
    if width < 760:
        page = phone(browser, errors)
    else:
        page = browser.new_context(viewport={"width": width, "height": 800}).new_page()
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.wait_for_selector(".row.prose .rm .speak", state="attached")
    got = page.evaluate(
        """() => {
          const row = document.querySelector('.row.prose'), body = row.querySelector('.body');
          const mark = row.querySelector('.rm > .ic').getBoundingClientRect();
          const chip = row.querySelector('.rm .speak').getBoundingClientRect();
          const first = body.firstElementChild.getBoundingClientRect(), last = body.lastElementChild.getBoundingClientRect();
          const b = { top: first.top, bottom: last.bottom, height: last.bottom - first.top };
          return { row: row.getBoundingClientRect().height, body: b.height, top: b.top, bottom: b.bottom,
                   mark: [mark.top, mark.bottom], chip: [chip.top, chip.bottom, chip.left, mark.right] };
        }"""
    )
    assert got["row"] <= got["body"] + 0.5, got
    # Both marks sit beside the line, inside its height, the chip after the mark.
    for top, bottom in (got["mark"], got["chip"][:2]):
        assert top >= got["top"] - 0.5 and bottom <= got["bottom"] + 0.5, got
    assert got["chip"][2] >= got["chip"][3], got
    assert errors == []
    page.context.close()


def test_a_reply_that_turns_read_keeps_its_row(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    assert page.evaluate(
        "(window.__row = document.querySelector('.row.prose')).classList.contains('unread')"
    )
    page.wait_for_selector(".row.prose .rm .ic.i-read", timeout=6000)
    # Only the mark flips: a remount dropped the hover and any selection in the
    # row, and a test holding one of its buttons waited on a detached node (#359).
    assert page.evaluate("window.__row === document.querySelector('.row.prose')")
    assert page.errors == []


def test_the_transcript_follows_when_it_grows_under_its_own_scroll(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "\n\n".join(f"line {i}" for i in range(120)))
    page.evaluate("document.querySelector('#tr').scrollTop = 0")
    page.wait_for_timeout(100)  # the reader's scroll lets go of the bottom
    # Back to the bottom, and the rows grow before that scroll's event fires,
    # as a card's frame sizing itself or a row leaving its placeholder height
    # does. The event then reads "not at the bottom", but the reader never
    # moved: the transcript keeps following, and new rows land in view (#359).
    page.evaluate(
        """() => {
          document.querySelector('#jump').click();
          const d = document.createElement('div');
          d.style.height = '600px';
          document.querySelector('#entries').append(d);
        }"""
    )
    page.wait_for_function(
        "() => { const t = document.querySelector('#tr');"
        " return t.scrollHeight - t.scrollTop - t.clientHeight < 2; }",
        timeout=2000,
    )
    assert page.errors == []


def test_a_reply_streaming_at_the_bottom_never_jumps_the_view_up(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "\n\n".join(f"line {i}" for i in range(60)))
    # Every frame while the reply streams, how far the view moved up. Each delta replaces the row;
    # a new row skips layout at its 40 px placeholder until it is drawn, so
    # the list shrank for a frame and the view jumped up, then back (#668).
    page.evaluate(
        """() => {
          window.worst = 0;
          const t = document.querySelector('#tr');
          let last = t.scrollTop;
          const tick = () => {
            window.worst = Math.max(window.worst, last - t.scrollTop);
            last = t.scrollTop;
            requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
        }"""
    )
    page.fill("#input", "/stream 30 tall")
    page.press("#input", "Enter")
    page.wait_for_function(
        "[...document.querySelectorAll('.row.prose .body')]"
        ".some(b => b.textContent.includes('para12'))",
        timeout=15000,
    )
    turns_done(page, 2)
    assert page.evaluate(
        "[...document.querySelectorAll('.row.prose')].at(-1).offsetHeight"
        " > document.querySelector('#tr').clientHeight"
    ), "the reply grew taller than the view"
    # A row that ends shorter than its placeholder (the turn's 21 px footer
    # under a 40 px one) still pulls the view a few pixels: never a screen.
    assert page.evaluate("window.worst") < 64
    assert page.errors == []


def test_selecting_the_row_under_the_new_divider_keeps_the_divider(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    # Opened afresh with the reply unread: the divider sits on the prompt's row.
    page.goto("about:blank")
    page.goto(f"{server.url}#s={sid}")
    row = page.locator(".row.user.since")
    row.wait_for()
    button = row.locator(":scope > .body > .copy")
    before = button.bounding_box()["y"]
    # Pressing a button in the row focuses it, and focus selects the row. The
    # selection's bar took the divider's ::before, the row shrank under the
    # pointer between press and release, and the click was lost (#359).
    button.focus()
    page.wait_for_selector(".row.user.since.sel")
    assert button.bounding_box()["y"] == before
    assert page.errors == []


def test_a_reply_taller_than_the_view_becomes_read(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    # The fake claude quotes the prompt, so a tall prompt makes a tall reply.
    spawn(page, "\n\n".join(f"line {i}" for i in range(120)))
    # Never half visible: the row is more than twice the transcript's height.
    assert page.evaluate(
        "() => [...document.querySelectorAll('.row.prose')].at(-1).offsetHeight"
        " > 2 * document.querySelector('#tr').clientHeight"
    )
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    assert page.errors == []


def test_a_tall_reply_that_lands_off_screen_becomes_read_when_you_scroll_into_it(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    # A prompt sent mid-turn is answered when the tool call ends, with text that
    # quotes it: the tall reply lands two seconds from now, with the reader at
    # the top.
    page.fill("#input", "/busy 2")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.fill("#input", "\n\n".join(f"line {i}" for i in range(200)))
    page.press("#input", "Enter")
    # A send scrolls to the bottom once it is accepted, and so does its pending
    # row while the reader follows; the reader goes up after both.
    page.wait_for_function("() => document.querySelector('#input').value === ''")
    page.wait_for_selector(".row.user.pending")
    # Until the scroll event lands, the transcript still follows and an update
    # takes it back down, so scroll up until it stays. A top with nothing below
    # it is still the bottom: the pending row lays out at its placeholder height
    # first, and when its real height lands the transcript, still following,
    # goes down to it (#229). So up means at the top and not at the bottom.
    page.wait_for_function(
        """() => {
            const tr = document.querySelector('#tr');
            const up = tr.scrollTop === 0 && tr.scrollHeight - tr.clientHeight >= 48;
            tr.scrollTop = 0;
            return up;
        }""",
        polling=100,
    )
    tall = "[...document.querySelectorAll('.row.prose')].at(-1)"
    page.wait_for_function(
        f"() => {tall}.textContent.includes('line 199')", timeout=8000
    )
    page.wait_for_timeout(1500)
    assert page.evaluate("() => document.querySelector('#tr').scrollTop") == 0
    assert "new" in page.get_attribute("#jump", "class").split()  # lit, not followed
    assert page.evaluate(f"() => !!{tall}.querySelector('.rm .ic.i-unread')")
    # The top edge comes in first, then the row covers the view in steps, as
    # a reader scrolling down meets it.
    page.evaluate(
        f"""() => {{
            const tr = document.querySelector('#tr');
            const top = {tall}.getBoundingClientRect().top - tr.getBoundingClientRect().top;
            tr.scrollTop += top - tr.clientHeight + 40;
        }}"""
    )
    for _ in range(3):
        page.wait_for_timeout(200)
        page.evaluate(
            "() => { const tr = document.querySelector('#tr'); tr.scrollTop += tr.clientHeight / 2; }"
        )
    assert page.evaluate(
        f"""() => {{
            const v = document.querySelector('#tr').getBoundingClientRect();
            const r = {tall}.getBoundingClientRect();
            return r.top <= v.top && r.bottom >= v.bottom;
        }}"""
    ), "the row covers the view"
    # More than five times the view: its ratio never reaches 0.25. Off screen
    # it has no real height (content-visibility), so this is measured here.
    assert page.evaluate(
        f"() => {tall}.offsetHeight > 5 * document.querySelector('#tr').clientHeight"
    )
    page.wait_for_function(
        f"() => !!{tall}.querySelector('.rm .ic.i-read')", timeout=6000
    )
    assert page.errors == []


def test_a_reply_that_lands_while_you_are_away_stays_unread_until_you_look(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    sid = page.evaluate("location.hash.slice(3)")
    # The first reply is on screen: it becomes read before we leave.
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")  # away while the reply arrives
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=1 unread", timeout=8000)
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector(".row.prose .rm .ic.i-unread", state="attached")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    assert page.errors == []


def test_landing_after_two_replies_shows_a_recap_last_and_the_sparkle_makes_one(
    recap_server, page
):
    frames = frames_on(page)
    page.goto(recap_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "first")
    sid = page.evaluate("location.hash.slice(3)")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=1 unread", timeout=8000)
    # one unread is under the threshold: make a second one land while away
    page.click(f".tab[data-id='{sid}']")
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=2 unread", timeout=8000)
    frames.clear()
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector(".row.recap .ctx >> text=recap of", timeout=8000)
    # The tab came back from the client's cache: its first frame was a delta,
    # and that delta is what asked for the recap.
    snaps = [f for f in frames if '"t": "snapshot"' in f and f"transcript:{sid}" in f]
    assert snaps and '"since"' in snaps[0], snaps
    assert page.eval_on_selector(
        "#entries", "n => n.lastElementChild.classList.contains('recap')"
    )
    page.fill("#input", "thanks")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.recap.folded")
    turns_done(page, 4)  # mid-turn, recap.request answers busy even when forced
    page.click("#nav-recap")
    page.wait_for_function(
        "() => document.querySelectorAll('.row.recap').length === 2", timeout=8000
    )
    assert page.locator(".row.recap:not(.folded)").count() == 1
    # a refresh with no send between folds the earlier recap: one full box
    page.click("#nav-recap")
    page.wait_for_function(
        "() => document.querySelectorAll('.row.recap').length === 3", timeout=8000
    )
    assert page.locator(".row.recap:not(.folded)").count() == 1
    assert page.errors == []


def test_the_latest_recap_shows_at_every_fold_level_and_the_older_ones_fold(
    recap_server, page
):
    page.goto(recap_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "first")
    turns_done(page, 1)
    for n in (1, 2):
        page.click("#nav-recap")
        page.wait_for_function(
            f"() => document.querySelectorAll('.row.recap').length === {n}",
            timeout=8000,
        )
    old, new = row_ids(page, ".recap")
    page.click("#nav-fold")
    page.click("#nav-fold")
    assert page.get_attribute("#nav-fold", "data-level") == "2"
    assert page.is_visible(f'.row[data-id="{new}"] .ctx')
    assert not page.is_visible(f'.row[data-id="{new}"] .runline')
    assert not page.is_visible(f'.row[data-id="{old}"]')
    assert page.errors == []


def test_the_landing_recap_request_shows_no_hint_and_the_sparkle_does(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "one")
    sid = page.evaluate("location.hash.slice(3)")
    turns_done(page, 1)
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}']")
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_timeout(1000)  # the landing request's answer has come back
    assert page.locator(".toast").count() == 0
    page.click("#nav-recap")
    page.wait_for_selector(".toast.error .msg >> text=recap: {agent:", timeout=4000)
    assert page.errors == []


def test_coming_back_to_the_page_asks_for_a_recap_and_hiding_it_does_not(
    recap_server, page
):
    page.goto(recap_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "first")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    # The person leaves the page: nothing on it is read while it is hidden.
    page.evaluate(
        """() => {
            window.__vis = 'hidden';
            Object.defineProperty(document, 'visibilityState',
                { configurable: true, get: () => window.__vis });
            document.dispatchEvent(new Event('visibilitychange'));
        }"""
    )
    for n in (2, 3):
        page.fill("#input", "/busy 1")
        page.press("#input", "Enter")
        turns_done(page, n)
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(1500)  # a request fired while hidden would have landed
    assert page.locator(".row.recap").count() == 0
    page.evaluate(
        """() => {
            window.__vis = 'visible';
            document.dispatchEvent(new Event('visibilitychange'));
        }"""
    )
    page.wait_for_selector(".row.recap .ctx >> text=recap of", timeout=8000)
    assert page.errors == []


def test_the_divider_and_navigator_walk_agent_messages(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "one")
    sid = page.evaluate("location.hash.slice(3)")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    # A reply lands while away: a one-second turn, and the Fleet before it ends.
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=1 unread", timeout=8000)
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector(".row.since")
    since = page.eval_on_selector(
        ".row.since", "n => getComputedStyle(n, '::before').content"
    )
    assert "new since you left" in since
    # On screen, it is read within a second; the divider stays where it was.
    page.wait_for_function(
        "() => document.querySelector('#nav-pos').ariaLabel.startsWith('message ')",
        timeout=6000,
    )
    assert page.locator(".row.since").count() == 1
    page.click(".nav .up")
    assert page.eval_on_selector(".row.sel", "n => n.classList.contains('prose')")
    page.keyboard.press("Alt+ArrowDown")
    assert page.eval_on_selector(".row.sel", "n => n.classList.contains('prose')")
    # The divider is a style, never a row of its own: from the row above it,
    # j lands on the row it decorates.
    page.click(".nav .up")
    page.keyboard.press("j")  # the turn's end, the row just above the divider
    assert page.eval_on_selector(
        ".row.sel", "n => n.nextElementSibling.classList.contains('since')"
    )
    page.keyboard.press("j")
    assert page.eval_on_selector(".row.sel", "n => n.classList.contains('since')")
    # A selection by focus moves the position too, not only the keys.
    # The navigator is drawn on the next frame.
    page.keyboard.press("Alt+ArrowUp")
    pos = "document.getElementById('nav-pos').textContent"
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => r()))")
    before = page.evaluate(pos)
    page.focus(".row.tool summary")
    assert page.eval_on_selector(".row.sel", "n => n.classList.contains('tool')")
    page.wait_for_function(f"b => {pos} !== b", arg=before, timeout=2000)
    # Switching sessions drops the navigator with the old rows, before the new
    # session's snapshot arrives.
    other = spawn(page)
    page.goto(f"{server.url}#s={sid}")
    page.wait_for_selector("#nav:not([hidden])")
    hidden = page.evaluate(
        """id => new Promise((done) => {
          addEventListener("hashchange", () => done(document.getElementById("nav").hidden), { once: true });
          location.hash = `#s=${id}`;
        })""",
        other,
    )
    assert hidden
    assert page.errors == []


def test_the_navigator_counts_the_unread_and_jumps_to_the_first(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "one")
    sid = page.evaluate("location.hash.slice(3)")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    # A reply lands while away, and the page is not focused when we return,
    # so it stays unread.
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=1 unread", timeout=8000)
    page.evaluate("document.hasFocus = () => false")
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector(".row.prose .rm .ic.i-unread", state="attached")
    page.wait_for_function(
        "() => document.getElementById('nav-pos').ariaLabel"
        ".startsWith('1 unread · message ')"
    )
    unread = page.eval_on_selector(
        ".row.prose:has(.rm .ic.i-unread)", "n => n.dataset.id"
    )
    sel = "document.querySelector('.row.sel')?.dataset.id"
    page.keyboard.press("Alt+KeyU")
    assert page.evaluate(sel) == unread
    page.keyboard.press("Alt+ArrowUp")
    assert page.evaluate(sel) != unread
    page.click("#nav-pos")
    assert page.evaluate(sel) == unread
    page.wait_for_timeout(1500)  # still unfocused: nothing was read
    assert page.get_attribute("#nav-pos", "aria-label").startswith("1 unread · ")
    assert page.errors == []


def test_alt_j_walks_the_sessions_that_need_you_longest_waiting_first(server, page):
    """#199: Alt+J goes to the session that has waited longest for you, lands on
    the start of its last message (#1095), and cycles; the Fleet's needs-you
    group agrees."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate("document.hasFocus = () => false")  # nothing gets read
    a, b = spawn(page, "alpha"), spawn(page, "beta")
    report(page, attention="needs_you", line="Rebase or merge?", replies=[])
    turns_done(page, 2)
    page.click(f".tab[data-id='{a}']")
    page.wait_for_selector("#a2[data-view=session]")
    report(page, attention="needs_you", line="Which branch?", replies=[])
    turns_done(page, 2)
    # b asked first, so b has waited longest, against the tab order a, b.
    page.click("#tab-fleet")
    page.wait_for_selector(".card .ask >> text=Which branch?")
    assert page.eval_on_selector_all(".card", "cs => cs.map(c => c.dataset.id)") == [
        b,
        a,
    ]
    hash_ = "location.hash.slice(3)"
    page.keyboard.press("Alt+KeyJ")
    page.wait_for_function(f"{hash_} === '{b}'")
    # Two unread replies: the last one, not the first unread, is selected.
    last = "[...document.querySelectorAll('.row.prose')].at(-1)?.dataset.id"
    first = "document.querySelector('.row.prose:has(.rm .ic.i-unread)')?.dataset.id"
    page.wait_for_function(f"document.querySelector('.row.sel')?.dataset.id === {last}")
    assert page.evaluate(f"{last} !== {first}")
    page.keyboard.press("Alt+KeyJ")
    page.wait_for_function(f"{hash_} === '{a}'")
    page.keyboard.press("Alt+KeyJ")
    page.wait_for_function(f"{hash_} === '{b}'")
    assert page.errors == []


def test_alt_j_with_nobody_waiting_says_so_and_stays(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    page.wait_for_selector(".tab.on .dot.ready", timeout=6000)  # read: idle dot
    page.keyboard.press("Alt+KeyJ")
    page.wait_for_selector(".toast.info .msg >> text=Nobody needs you")
    assert page.evaluate("location.hash.slice(3)") == sid
    assert page.errors == []


def test_a_needs_you_tab_blinks_until_its_last_message_is_read(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "hello")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    b = spawn(page, "hello")
    page.click(f".tab[data-id='{a}']")
    page.wait_for_selector(f".tab.on[data-id='{a}']")
    page.evaluate("document.hasFocus = () => false")  # the question lands unseen
    report(page, attention="needs_you", line="Rebase or merge?", replies=[])
    turns_done(page, 2)
    page.click(f".tab[data-id='{b}']")
    page.evaluate("delete document.hasFocus")
    page.wait_for_selector(
        f".tab.blink[data-id='{a}'] .ic.need", state="attached", timeout=6000
    )
    page.click(f".tab[data-id='{a}']")
    page.wait_for_selector(
        f".tab:not(.blink)[data-id='{a}'] .ic.need", state="attached", timeout=6000
    )
    assert page.errors == []


def test_the_latest_button_shows_before_any_agent_message(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/bash list => a.txt")  # a turn with no agent message
    assert page.locator(".row.prose").count() == 0
    page.wait_for_selector("#nav:not([hidden])")
    assert page.is_visible("#jump")
    assert page.inner_text("#nav-pos") == ""
    assert page.is_disabled("#nav-up") and page.is_disabled("#nav-down")
    page.fill("#input", "hello")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_function(
        "() => document.getElementById('nav-pos').ariaLabel.includes('message ')"
    )
    assert page.is_enabled("#nav-up") and page.is_enabled("#nav-down")
    assert page.errors == []


def test_the_divider_stays_where_it_was_across_a_reconnect(server, page):
    page.add_init_script("""
      window.__sockets = [];
      const WS = window.WebSocket;
      window.WebSocket = class extends WS {
        constructor(...a) { super(...a); window.__sockets.push(this); }
      };
    """)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "one")
    sid = page.evaluate("location.hash.slice(3)")
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}'] .ft >> text=1 unread", timeout=8000)
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_selector(".row.since")
    at = page.eval_on_selector(".row.since", "n => n.dataset.id")
    # Read on screen: a fresh placement now would find nothing unread.
    page.wait_for_function(
        "() => !document.querySelector('.row.prose .rm .ic.i-unread')", timeout=6000
    )
    # A reconnect resubscribes and takes a fresh snapshot of the same session.
    page.evaluate("delete window.__a2snapshot")
    page.evaluate("window.__sockets.at(-1).close()")
    page.wait_for_function(
        "window.__a2snapshot && window.__a2snapshot.painted", timeout=8000
    )
    assert page.eval_on_selector_all(
        ".row.since", "ns => ns.map(n => n.dataset.id)"
    ) == [at]
    assert page.errors == []


def test_more_than_500_messages_read_at_once_go_out_in_batches(
    tmp_path, fake_claude, browser
):
    # 600 one-line replies in one turn, read in one tick: more than one
    # session.read may carry (its ids are capped at 500).
    text = [
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": f"m{i}"}]},
        }
        for i in range(600)
    ]
    end = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1}
    store = tmp_path / "many.jsonl"
    store.write_text(
        "".join(
            json.dumps({"src": "claude", "line": json.dumps(x)}) + "\n"
            for x in [*text, end]
        )
    )
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude)
    s.env = {"FAKE_CLAUDE_REPLAY": str(store)}
    s.start()
    try:
        pg = new_page(browser, errors := [])
        pg.add_init_script("""
          window.__reads = [];
          const send = WebSocket.prototype.send;
          WebSocket.prototype.send = function (data) {
            const m = JSON.parse(data);
            if (m.op === "session.read") window.__reads.push(m.params.ids.length);
            return send.call(this, data);
          };
        """)
        # Tall enough that every row is on screen at once.
        pg.set_viewport_size({"width": 1280, "height": 40000})
        pg.goto(s.url)
        pg.wait_for_selector("#a2[data-view=fleet]")
        spawn(pg)
        pg.evaluate("document.hasFocus = () => false")  # nothing is read yet
        pg.fill("#input", "replay")
        pg.press("#input", "Enter")
        pg.wait_for_function(
            "() => document.getElementById('nav-pos').ariaLabel"
            ".startsWith('600 unread')",
            timeout=30_000,
        )
        turns_done(pg, 1)  # no patch comes later to trim the mounted rows
        pg.click("#nav-pos")  # the first unread: mounts every row down from it
        assert pg.locator(".row.prose .rm .ic.i-unread").count() == 600
        # Every row on screen for over a second before the page is focused, so
        # the first tick takes all 600: a read's patch trims the mounted rows.
        pg.wait_for_timeout(2000)
        pg.evaluate("delete document.hasFocus")
        pg.wait_for_function(
            "() => !document.querySelector('.row.prose .rm .ic.i-unread')",
            timeout=10_000,
        )
        reads = pg.evaluate("window.__reads")
        assert reads == [500, 100]
        assert errors == []
    finally:
        s.stop()


@pytest.mark.quarantine("#650")
def test_the_divider_is_drawn_on_its_row_when_scrolling_up_mounts_it(
    replay_server, page
):
    page.goto(replay_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page)
    # The whole replay lands while away, so the divider sits above its first
    # entry, far above the mounted tail.
    page.fill("#input", "replay")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    card = f".card[data-id='{sid}']"
    page.wait_for_selector(f"{card} .unr", timeout=60_000)
    page.wait_for_selector(f"{card}:not(.at-working)", timeout=60_000)
    page.evaluate("delete window.__a2snapshot")  # the empty session's, from spawn
    page.click(f".tab[data-id='{sid}']")
    page.wait_for_function("window.__a2snapshot && window.__a2snapshot.painted")
    total = page.evaluate("window.__a2snapshot.count")
    assert page.locator(ROWS).count() < total
    assert page.locator(".row.since").count() == 0
    # Each row records whether it carried the divider when it was mounted: a
    # later update would redraw it, so the moment of mounting is what counts.
    page.evaluate(
        """() => {
          window.__mountedSince = [];
          new MutationObserver((ms) => {
            for (const m of ms) for (const n of m.addedNodes)
              if (n.classList?.contains("since")) window.__mountedSince.push(n.dataset.id);
          }).observe(document.getElementById("entries"), { childList: true });
        }"""
    )
    while (n := page.locator(ROWS).count()) < total:
        page.evaluate("document.getElementById('tr').scrollTop = 0")
        page.wait_for_function(
            f"n => document.querySelectorAll('{ROWS}').length > n", arg=n, timeout=3000
        )
    assert len(page.evaluate("window.__mountedSince")) == 1
    assert page.locator(".row.since").count() == 1
    assert page.errors == []


def favicon_dot(pg) -> str | None:
    """The fill of the favicon's dot, or None when it has none. The mark itself
    is amber, so a colour found anywhere in the SVG says nothing about the dot."""
    svg = unquote(pg.get_attribute("#favicon", "href").split(",", 1)[1])
    m = re.search(r'<circle id="dot"[^>]*fill="([^"]+)"', svg)
    return m.group(1) if m else None


def test_the_page_registers_the_service_worker(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    url = page.evaluate("navigator.serviceWorker.ready.then(r => r.active.scriptURL)")
    # server.url carries the sign-in token: the worker sits at its origin.
    origin = re.match(r"https?://[^/]+", server.url).group(0)
    assert url == origin + "/sw.js"
    assert page.errors == []


@pytest.mark.parametrize("workers", ["allow", "block"])
def test_an_open_tab_takes_the_new_build_after_an_upgrade(server, browser, workers):
    """#499: after an upgrade an open tab kept the old client, and new features
    did nothing until a hard refresh. The welcome names the build the server
    serves; a page of another build takes it by itself, once, with a service
    worker or without one."""
    import aegis.web

    errors: list = []
    ctx = browser.new_context(service_workers=workers)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    if workers == "allow":
        page.wait_for_function("!!navigator.serviceWorker.controller")
    old = page.get_attribute("meta[name=aegis-build]", "content")
    assert re.fullmatch(r"[0-9a-f]{12}", old)
    page.evaluate("window.__before = true")
    # An upgrade: the server restarts serving another client. The build id
    # hashes each file's mtime, so a newer mtime is a new build.
    css = aegis.web.CLIENT_DIR / "css" / "client.css"
    st = css.stat()
    server.stop()
    try:
        os.utime(css, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        server.start()
        page.wait_for_function(
            "old => !window.__before && document.querySelector('meta[name=aegis-build]').content !== old",
            arg=old,
            timeout=20000,
        )
    finally:
        os.utime(css, ns=(st.st_atime_ns, st.st_mtime_ns))
    page.wait_for_selector("#a2[data-view=fleet]")
    assert errors == []
    ctx.close()


def test_the_title_favicon_and_a_notification_ping_when_a_session_needs_you(
    server, browser
):
    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.grant_permissions(["notifications"])
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    # A hidden tab, as browsers make it: document.hidden is true and animation
    # frames do not run. The flag survives a reload through sessionStorage.
    pg.add_init_script("""
      window.__notes = [];
      window.__hidden = sessionStorage.getItem('hidden') === '1';
      // As on Chrome for Android: the constructor is refused, and a notification
      // can only come from a service worker's registration.
      window.Notification = class {
        constructor() { throw new TypeError("Illegal constructor"); }
        static get permission() { return 'granted'; }
        static requestPermission() { return Promise.resolve('granted'); } };
      ServiceWorkerRegistration.prototype.showNotification = function (t, o) {
        window.__notes.push([t, o]); return Promise.resolve(); };
      Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
      const raf = window.requestAnimationFrame.bind(window);
      window.requestAnimationFrame = (cb) => (window.__hidden ? 0 : raf(cb));
    """)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    first = spawn(pg, "hello")
    sid = spawn(pg, "hello")
    assert not pg.title().startswith("(")
    assert favicon_dot(pg) is None
    # While the page is visible, a session that needs you counts but sends no
    # notification.
    report(pg, attention="needs_you", line="Seen here?", replies=[])
    pg.wait_for_function(
        "() => document.title.startsWith('(1) ')", polling=100, timeout=8000
    )
    report(pg, attention="done", line="Done.", replies=[])
    pg.wait_for_function("() => !document.title.startsWith('(')", timeout=8000)
    assert pg.evaluate("window.__notes.length") == 0
    pg.evaluate("window.__hidden = true")
    report(pg, attention="needs_you", line="Merge or rebase?", replies=[])
    pg.wait_for_function(
        "() => document.title.startsWith('(1) ')", polling=100, timeout=8000
    )
    assert favicon_dot(pg) is not None
    pg.wait_for_function("() => window.__notes.length === 1", polling=100, timeout=8000)
    title, opts = pg.evaluate("window.__notes[0]")
    assert title.endswith(": needs you")
    assert opts["body"] == "Merge or rebase?"
    assert opts["tag"] == f"{sid}:needs_you"
    assert opts["data"] == {"key": sid}
    # Another session's turn, still hidden: the one that needs you has not
    # changed, so it does not notify again.
    pg.evaluate("id => (location.hash = '#s=' + id)", first)
    report(pg, attention="done", line="Done.", replies=[])
    pg.wait_for_function(
        "() => [...document.querySelectorAll('.row.sys .body')]"
        ".filter(b => /^done in/.test(b.textContent)).length >= 2",
        polling=100,
        timeout=8000,
    )
    assert pg.title().startswith("(1) ")
    assert pg.evaluate("window.__notes.length") == 1
    # A page opened hidden while the session already needs you counts it but
    # does not notify: nothing changed while the page was there.
    pg.evaluate("sessionStorage.setItem('hidden', '1')")
    pg.reload()
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    pg.wait_for_function(
        "() => document.title.startsWith('(1) ')", polling=100, timeout=8000
    )
    assert pg.evaluate("window.__notes.length") == 0
    pg.evaluate("sessionStorage.removeItem('hidden'); window.__hidden = false")
    # The dot takes the theme's accent.
    assert favicon_dot(pg) == "#e0a872"
    set_theme(pg, "logbook")
    assert favicon_dot(pg) == "#2f5ba8"
    pg.click("#tab-fleet")
    assert pg.title().startswith("(1) Fleet")
    assert errors == []
    ctx.close()


ANDROID_NOTIFICATIONS = """
  window.__notes = [];
  window.__calls = 0;
  window.__hidden = false;
  window.Notification = class {
    constructor() { throw new TypeError("Illegal constructor"); }
    static get permission() { return 'granted'; }
    static requestPermission() { return Promise.resolve('granted'); } };
  // The first notification is refused, as a browser may; the rest are shown.
  ServiceWorkerRegistration.prototype.showNotification = function (t, o) {
    window.__calls++;
    if (window.__calls === 1) return Promise.reject(new TypeError("refused"));
    window.__notes.push([t, o]); return Promise.resolve(); };
  Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
"""


def test_a_refused_notification_does_not_block_the_next_one(server, browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script(ANDROID_NOTIFICATIONS)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    first = spawn(pg, "hello")
    second = spawn(pg, "hello")
    pg.evaluate("window.__hidden = true")
    report(pg, attention="needs_you", line="Refused", replies=[])
    pg.wait_for_function("() => window.__calls === 1", timeout=8000)
    pg.evaluate("id => (location.hash = '#s=' + id)", first)
    pg.wait_for_selector(f"#tablist .tab.on[data-id='{first}']")
    # A turn that fails puts the session in error (turn_end cannot say error).
    pg.fill("#input", "/exit 4")
    pg.press("#input", "Enter")
    pg.wait_for_function("() => window.__notes.length === 1", timeout=8000)
    title, opts = pg.evaluate("window.__notes[0]")
    assert title.endswith(": error") and opts["tag"] == f"{first}:error"
    # Another update does not try the refused notification again: its
    # transition was seen.
    pg.fill("#input", "hello")
    pg.press("#input", "Enter")
    turns_done(pg, 2)
    assert pg.evaluate("window.__calls") == 2
    assert second != first
    assert errors == []


def test_without_a_service_worker_a_desktop_still_notifies(server, browser):
    # Plain http on a host other than localhost: no navigator.serviceWorker.
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script("""
      window.__notes = [];
      window.__hidden = false;
      Object.defineProperty(Navigator.prototype, 'serviceWorker', { get: () => undefined });
      window.Notification = class { constructor(t, o) { window.__notes.push([t, o]); }
        static get permission() { return 'granted'; }
        static requestPermission() { return Promise.resolve('granted'); } };
      Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
    """)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg, "hello")
    pg.evaluate("window.__hidden = true")
    report(pg, attention="needs_you", line="No worker here", replies=[])
    pg.wait_for_function("() => window.__notes.length === 1", timeout=8000)
    assert pg.evaluate("window.__notes[0][1].body") == "No worker here"
    assert errors == []


def test_the_workers_open_message_opens_the_session(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    page.click("#tab-fleet")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate(
        "key => navigator.serviceWorker.dispatchEvent("
        "new MessageEvent('message', {data: {t: 'open', key}}))",
        sid,
    )
    page.wait_for_selector("#a2[data-view=session]")
    assert page.evaluate("location.hash.slice(3)") == sid
    assert page.errors == []


@pytest.fixture
def full_browser():
    """The full Chromium build in headless mode. The default headless shell
    denies notification permission whatever the context grants, so a real
    notification needs this one."""
    with browser_slot(), playwright.sync_playwright() as p:
        b = p.chromium.launch(channel="chromium")
        yield b
        b.close()


def test_a_real_notification_shows_and_its_click_opens_the_session(
    server, full_browser
):
    errors: list = []
    ctx = full_browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.grant_permissions(["notifications"])
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("""
      window.__hidden = false;
      Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
    """)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert pg.evaluate("Notification.permission") == "granted"
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    sid = spawn(pg, "hello")
    pg.evaluate("window.__hidden = true")
    report(pg, attention="needs_you", line="Ship it?", replies=[])
    shown = "navigator.serviceWorker.ready.then(r => r.getNotifications()).then(ns => ns.map(n => [n.title, n.body, n.tag]))"
    # wait_for_function does not await a promise: poll it instead.
    deadline = time.monotonic() + 8
    while not pg.evaluate(shown) and time.monotonic() < deadline:
        time.sleep(0.1)
    [[title, body, tag]] = pg.evaluate(shown)
    assert (
        title.endswith(": needs you")
        and body == "Ship it?"
        and tag == f"{sid}:needs_you"
    )
    # The click: the worker's handler closes the notification and runs
    # openSession with the key the notification carries. A scripted
    # NotificationEvent is untrusted (its waitUntil throws), so the test runs
    # openSession itself, with a non-aegis tab of the same scope in front: a
    # file an agent sent, which has nobody listening.
    pg.click("#tab-fleet")
    pg.wait_for_selector("#a2[data-view=fleet]")
    origin = re.match(r"https?://[^/]+", server.url).group(0)
    other = ctx.new_page()
    other.goto(f"{origin}/static/icons/aegis-192.png")
    other.bring_to_front()
    [sw] = ctx.service_workers
    key = sw.evaluate(
        "async () => (await self.registration.getNotifications())[0].data.key"
    )
    assert key == sid
    sw.evaluate("key => openSession(key)", key)
    pg.wait_for_selector("#a2[data-view=session]")
    assert pg.evaluate("location.hash.slice(3)") == sid
    # Answered: the notification goes, since it would open a question nobody
    # asks any more.
    report(pg, attention="done", line="Shipped.", replies=[])
    deadline = time.monotonic() + 8
    while pg.evaluate(shown) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert pg.evaluate(shown) == []
    assert errors == []
    ctx.close()


def push_ready(ctx, pg, url: str) -> callable:
    """Open ``url`` with a CDP session watching the worker; return a function
    that delivers a push with ``data`` (a dict) to it."""
    cdp = ctx.new_cdp_session(pg)
    regs: list = []
    cdp.on(
        "ServiceWorker.workerRegistrationUpdated",
        lambda e: regs.extend(e["registrations"]),
    )
    cdp.send("ServiceWorker.enable")
    pg.goto(url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    deadline = time.monotonic() + 5
    while not regs and time.monotonic() < deadline:
        pg.wait_for_timeout(100)
    rid = regs[-1]["registrationId"]
    origin = re.match(r"https?://[^/]+", url).group(0)
    return lambda data: cdp.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": origin, "registrationId": rid, "data": json.dumps(data)},
    )


SHOWN = "navigator.serviceWorker.ready.then(r => r.getNotifications()).then(ns => ns.map(n => [n.title, n.tag]))"


def test_a_push_shows_a_notification(server, full_browser):
    ctx = full_browser.new_context()
    ctx.grant_permissions(["notifications"])
    pg = ctx.new_page()
    deliver = push_ready(ctx, pg, server.url)
    deliver(
        {
            "title": "build: needs you",
            "body": "Ship it?",
            "key": "abc",
            "kind": "needs_you",
            "tag": "abc:needs_you",
        }
    )
    deadline = time.monotonic() + 5
    while not pg.evaluate(SHOWN) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert pg.evaluate(SHOWN) == [["build: needs you", "abc:needs_you"]]
    ctx.close()


@pytest.mark.quarantine("#776")
def test_a_push_for_the_session_in_front_stays_quiet(server, full_browser):
    ctx = full_browser.new_context()
    ctx.grant_permissions(["notifications"])
    pg = ctx.new_page()
    deliver = push_ready(ctx, pg, server.url)
    sid = spawn(pg, "hello")  # the page now shows it, focused and visible
    pg.wait_for_timeout(300)  # the page tells the worker what it shows
    deliver(
        {
            "title": "x: needs you",
            "body": "",
            "key": sid,
            "kind": "needs_you",
            "tag": f"{sid}:needs_you",
        }
    )
    deliver(
        {
            "title": "y: needs you",
            "body": "",
            "key": "other",
            "kind": "needs_you",
            "tag": "other:needs_you",
        }
    )
    deadline = time.monotonic() + 5
    while not pg.evaluate(SHOWN) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert pg.evaluate(SHOWN) == [["y: needs you", "other:needs_you"]]
    ctx.close()


@pytest.mark.quarantine("#547")
def test_the_worker_forgets_the_views_of_closed_windows(server, full_browser):
    ctx = full_browser.new_context()
    ctx.grant_permissions(["notifications"])
    pg = ctx.new_page()
    deliver = push_ready(ctx, pg, server.url)
    other = ctx.new_page()
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    other.evaluate("window.dispatchEvent(new Event('focus'))")  # it tells the worker
    [worker] = ctx.service_workers
    deadline = time.monotonic() + 5
    while worker.evaluate("views.size") < 2 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert worker.evaluate("views.size") == 2
    other.close()
    deliver({"title": "x", "body": "", "key": "k", "kind": "needs_you", "tag": "t"})
    deadline = time.monotonic() + 5
    while not pg.evaluate(SHOWN) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert pg.evaluate(SHOWN) == [["x", "t"]]
    assert worker.evaluate("views.size") == 1
    ctx.close()


# A browser that subscribes to push, without a push service: the headless
# shell has none, and denies notifications, so both are stood in for. The
# endpoint is a closed port here, so the server's sender (a real one) reaches
# nothing outside this machine. The subscription survives a reload, as a
# browser's does, and ``fake.endpoint`` stands in for one the browser rotated.
# ``fake.perm`` sets the permission, and ``fake.asked`` counts the prompts.
FAKE_PUSH = """
  const fake = { endpoint: localStorage.getItem('fake.endpoint') || 'https://127.0.0.1:9/abc', options: {},
    toJSON() { return { endpoint: this.endpoint, expirationTime: null, keys: { p256dh: 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4', auth: 'BTBZMqHH6r4Tts7J_aSIgg' } }; },
    unsubscribe() { localStorage.removeItem('fake.sub'); return Promise.resolve(true); } };
  PushManager.prototype.subscribe = function () { localStorage.setItem('fake.sub', '1'); return Promise.resolve(fake); };
  PushManager.prototype.getSubscription = function () { return Promise.resolve(localStorage.getItem('fake.sub') ? fake : null); };
  window.__notes = [];
  window.__hidden = false;
  window.Notification = class {
    constructor() { throw new TypeError("Illegal constructor"); }
    static get permission() { return localStorage.getItem('fake.perm') || 'granted'; }
    static requestPermission() {
      localStorage.setItem('fake.asked', String(Number(localStorage.getItem('fake.asked')) + 1));
      return Promise.resolve(this.permission); } };
  ServiceWorkerRegistration.prototype.showNotification = function (t, o) {
    window.__notes.push([t, o]); return Promise.resolve(); };
  Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
"""
MINE = "import('/static/js/pushpanel.js').then(p => p.listMine())"


def push_page(browser, server, errors: list, init: str = FAKE_PUSH):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script(init)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    return ctx, pg


def poll(pg, expr: str, pred, timeout: float = 5):
    """``expr``'s value once ``pred`` holds for it, or the last one. A promise
    is awaited each time, which wait_for_function would not do."""
    deadline = time.monotonic() + timeout
    while not pred(value := pg.evaluate(expr)) and time.monotonic() < deadline:
        time.sleep(0.1)
    return value


def test_the_bell_subscribes_this_device_with_the_default_sources(server, browser):
    errors: list = []
    ctx, pg = push_page(browser, server, errors)
    pg.click("#bell")
    pg.wait_for_selector("#push-panel", state="visible")
    assert pg.is_disabled("#push-panel input[data-src=needs_you]")
    pg.click("#push-panel [data-act=on]")
    pg.wait_for_selector("#push-panel input[data-src=needs_you]:checked")
    listed = pg.evaluate(MINE)
    assert len(listed) == 1 and sorted(listed[0]["sources"]) == [
        "error",
        "needs_you",
        "toast",
    ]
    assert listed[0]["endpoint"] == "https://127.0.0.1:9/abc" and listed[0]["device"]
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") == listed[0]["id"]
    pg.click("#push-panel input[data-src=done]")
    mine = poll(pg, MINE, lambda v: "done" in v[0]["sources"])
    assert "done" in mine[0]["sources"]
    # The test button reaches the server, which tries the endpoint: closed.
    pg.click("#push-panel [data-act=test]")
    pg.wait_for_function(
        "() => /push service|no answer/.test(document.querySelector('#push-panel .st').textContent)",
        timeout=15000,
    )
    # Off: the row goes from the server and this browser forgets it.
    pg.click("#push-panel [data-act=off]")
    assert poll(pg, MINE, lambda v: v == []) == []
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") is None
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#push-panel", state="hidden")
    assert errors == []
    ctx.close()


def test_a_device_with_push_leaves_its_sources_to_it(server, browser):
    errors: list = []
    ctx, pg = push_page(browser, server, errors)
    other_ctx, other = push_page(browser, server, errors)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    assert poll(pg, MINE, lambda v: len(v) == 1)
    spawn(pg, "hello")
    for p in (pg, other):
        p.evaluate("window.__hidden = true")
    report(pg, attention="needs_you", line="Merge or rebase?", replies=[])
    # The browser without push notifies; by then the other saw the same patch.
    other.wait_for_function("() => window.__notes.length === 1", timeout=8000)
    pg.wait_for_function("() => document.title.startsWith('(1) ')", timeout=8000)
    pg.wait_for_timeout(300)
    assert pg.evaluate("window.__notes") == []
    assert other.evaluate("window.__notes[0][1].body") == "Merge or rebase?"
    assert errors == []
    ctx.close()
    other_ctx.close()


def test_a_linked_servers_session_still_notifies_on_a_device_with_push(linked, browser):
    # Push carries this server's sessions only; a far session's question
    # reaches this device through the page's own notification.
    errors: list = []
    ctx, pg = push_page(browser, linked.alpha, errors)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    assert poll(pg, MINE, lambda v: len(v) == 1)
    far = new_page(browser, errors)
    far.goto(linked.beta.url)
    far.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(far, "hello")
    pg.wait_for_selector(
        f"#remotes .remote[data-server=beta] .card[data-id='beta/{lid}']"
    )
    pg.evaluate("window.__hidden = true")
    report(far, attention="needs_you", line="Merge or rebase?", replies=[])
    pg.wait_for_function("() => window.__notes.length === 1", timeout=8000)
    assert pg.evaluate("window.__notes[0][1].body") == "Merge or rebase?"
    assert errors == []
    far.close()
    ctx.close()


def test_a_rotated_subscription_is_sent_again_under_the_same_id(server, browser):
    errors: list = []
    ctx, pg = push_page(browser, server, errors)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    [row] = poll(pg, MINE, lambda v: len(v) == 1)
    pg.evaluate("localStorage.setItem('fake.endpoint', 'https://127.0.0.1:9/rotated')")
    pg.reload()
    pg.wait_for_selector("#a2[data-view=fleet]")
    rows = poll(pg, MINE, lambda v: v and v[0]["endpoint"].endswith("/rotated"))
    assert [(r["id"], r["endpoint"]) for r in rows] == [
        (row["id"], "https://127.0.0.1:9/rotated")
    ]
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") == row["id"]
    assert errors == []
    ctx.close()


SOCKETS = """
  window.__sockets = [];
  const WS = window.WebSocket;
  window.WebSocket = class extends WS {
    constructor(...a) { super(...a); window.__sockets.push(this); }
  };
"""


@pytest.mark.parametrize("trigger", ["reconnect", "visible"])
def test_a_row_removed_elsewhere_turns_push_off_here_without_a_reload(
    server, browser, trigger
):
    errors: list = []
    ctx, pg = push_page(browser, server, errors, FAKE_PUSH + SOCKETS)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    [row] = poll(pg, MINE, lambda v: len(v) == 1)
    # Another device removes it from Settings.
    other_ctx, other = push_page(browser, server, errors)
    other.click("#settings-btn")
    other.click(f"#set-push .set-push-row[data-id={row['id']}] button")
    assert poll(other, MINE, lambda v: v == []) == []
    if trigger == "reconnect":
        pg.evaluate("window.__sockets.at(-1).close()")
    else:
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    got = poll(pg, "localStorage.getItem('aegis.push.id')", lambda v: v is None)
    assert got is None
    assert pg.get_attribute("#bell", "data-push") == "off"
    # Forgotten, not subscribed again: a row removed elsewhere stays removed.
    pg.wait_for_timeout(500)
    assert pg.evaluate(MINE) == []
    assert errors == []
    ctx.close()
    other_ctx.close()


def test_a_rotation_never_asks_for_permission_without_a_click(server, browser):
    errors: list = []
    ctx, pg = push_page(browser, server, errors)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    [row] = poll(pg, MINE, lambda v: len(v) == 1)
    pg.evaluate(
        "localStorage.setItem('fake.endpoint', 'https://127.0.0.1:9/rotated');"
        "localStorage.setItem('fake.perm', 'default')"
    )
    pg.reload()
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.wait_for_timeout(1500)  # the check on open has run
    assert pg.evaluate("localStorage.getItem('fake.asked')") is None
    assert [r["endpoint"] for r in pg.evaluate(MINE)] == [row["endpoint"]]
    assert errors == []
    ctx.close()


def test_turning_push_off_offline_stays_off(server, browser):
    errors: list = []
    ctx, pg = push_page(browser, server, errors)
    pg.evaluate("import('/static/js/pushpanel.js').then(p => p.subscribePush())")
    [row] = poll(pg, MINE, lambda v: len(v) == 1)
    server.stop()
    pg.wait_for_function(
        "document.getElementById('conn-text').textContent === 'disconnected, retrying'"
    )
    off = (
        "import('/static/js/pushpanel.js')"
        ".then(p => p.unsubscribePush()).then(() => 'off', (e) => e.message)"
    )
    assert pg.evaluate(off) == "off"
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") is None
    assert pg.evaluate("localStorage.getItem('fake.sub')") is None
    server.start()
    pg.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )
    pg.wait_for_timeout(1000)  # the check on open has run
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") is None
    assert pg.evaluate("localStorage.getItem('fake.sub')") is None
    # The server's row stays until its next push comes back 404 or 410.
    assert [r["id"] for r in pg.evaluate(MINE)] == [row["id"]]
    assert errors == []
    ctx.close()


def test_the_install_row_turns_push_on_and_settings_lists_and_removes_it(
    server, browser
):
    errors: list = []
    ctx, pg = push_page(browser, server, errors, FAKE_PUSH + INSTALLABLE)
    pg.evaluate("window.__installable('accepted')")
    pg.click("#install-offer [data-act=install]")
    pg.click("#install-dialog .irow[data-step=notify] button")
    pg.wait_for_selector("#install-dialog .irow[data-step=notify].done")
    assert "push on" in pg.text_content("#install-dialog .irow[data-step=notify] .sub")
    [row] = poll(pg, MINE, lambda v: len(v) == 1)
    assert sorted(row["sources"]) == ["error", "needs_you", "toast"]
    pg.click("#install-dialog [data-act=done]")
    pg.click("#settings-btn")
    pg.wait_for_selector(f"#set-push .set-push-row[data-id={row['id']}]")
    text = pg.text_content(f"#set-push .set-push-row[data-id={row['id']}]")
    assert "this device" in text and "needs_you" in text
    assert "push on" in pg.text_content("#set-app")
    pg.click(f"#set-push .set-push-row[data-id={row['id']}] button")
    pg.wait_for_selector(
        f"#set-push .set-push-row[data-id={row['id']}]", state="detached"
    )
    assert poll(pg, MINE, lambda v: v == []) == []
    assert pg.evaluate("localStorage.getItem('aegis.push.id')") is None
    assert errors == []
    ctx.close()


def test_the_url_the_worker_opens_boots_straight_into_the_session(server, browser):
    # With no aegis window open, a click on a notification opens /#s=<key>:
    # no token in it, only the cookie an earlier sign-in left.
    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(pg, "hello")
    pg.close()
    fresh = ctx.new_page()
    fresh.on("pageerror", lambda e: errors.append(str(e)))
    origin = re.match(r"https?://[^/]+", server.url).group(0)
    fresh.goto(f"{origin}/#s={sid}")
    fresh.wait_for_selector("#a2[data-view=session]")
    assert fresh.evaluate("location.hash.slice(3)") == sid
    assert errors == []
    ctx.close()


def wait_for_device_copy(pg) -> dict:
    """The build the worker finished keeping, read from its marker entry. It
    polls the caches rather than awaiting ``serviceWorker.ready``, which never
    resolves when the install fails and would hang the test."""
    expr = """caches.keys().then(async names => {
      for (const n of names.filter(n => n.startsWith('aegis-'))) {
        const hit = await (await caches.open(n)).match('/__aegis/build.json');
        if (hit) return hit.json();
      }
      return null;
    })"""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if done := pg.evaluate(expr):
            return done
        time.sleep(0.2)
    raise AssertionError("the worker never finished keeping the client")


def test_the_worker_keeps_every_file_of_the_build(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    done = wait_for_device_copy(page)
    listed = page.evaluate("fetch('/client-files.json').then(r => r.json())")
    assert done["build"] == listed["build"] and done["files"] == len(listed["files"])
    kept = page.evaluate(
        "b => caches.open('aegis-' + b).then(c => c.keys())"
        ".then(ks => ks.map(k => new URL(k.url).pathname))",
        done["build"],
    )
    assert sorted(kept) == sorted(
        [f["url"] for f in listed["files"]] + ["/__aegis/build.json"]
    )
    assert not any("token" in k for k in kept)
    assert page.errors == []


def test_the_client_opens_with_the_server_down(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    server.stop()
    page.reload()
    # The page and its scripts came from the device: app.js ran and is
    # trying to reach the server.
    page.wait_for_function(
        "document.getElementById('conn-text').textContent === 'disconnected, retrying'",
        timeout=10000,
    )
    server.start()
    page.wait_for_selector("#a2[data-view=fleet]", timeout=20000)


def test_the_token_url_still_reaches_the_server_with_the_worker_on(server, browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(pg)
    pg.context.clear_cookies()
    # The worker answers / from the device, but /?token= must still set the
    # cookie: with it cleared, only the server can sign this page in again.
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert any(c["name"].startswith("aegis_") for c in pg.context.cookies())
    assert errors == []


def test_a_new_build_downloads_beside_the_old_and_offers_a_reload(server, browser):
    from aegis.web import CLIENT_DIR

    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    first = wait_for_device_copy(page)["build"]
    # A second tab of the same browser: when the first takes the new build,
    # the new worker serves this one too, so it must reload as well.
    other = ctx.new_page()
    other.on("pageerror", lambda e: errors.append(str(e)))
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    for pg in (page, other):
        pg.evaluate("window.__oldPage = true")
    # A new build, as a deploy or an edit to the client makes one: only the
    # mtime of a theme file moves, and moves back afterwards.
    css = CLIENT_DIR / "themes" / "ink.css"
    st = css.stat()
    try:
        os.utime(css, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        page.evaluate("import('/static/js/appworker.js').then(m => m.checkForUpdate())")
        page.wait_for_selector(".toast .act", timeout=20000)
        assert "ready" in page.text_content(".toast .msg")
        page.click(".toast .act")
        for pg in (page, other):
            pg.wait_for_function("!window.__oldPage", timeout=20000)
            pg.wait_for_selector("#a2[data-view=fleet]", timeout=20000)
        now = page.evaluate(
            "import('/static/js/appworker.js').then(m => m.deviceCopy())"
        )
        assert now["complete"] and now["build"] != first
        names = page.evaluate("caches.keys()")
        assert [n for n in names if n.startswith("aegis-")] == [f"aegis-{now['build']}"]
    finally:
        os.utime(css, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert errors == []
    ctx.close()


def test_a_lost_copy_is_downloaded_again(server, page):
    # Another build's activation, storage pressure or a failed download can
    # leave the active worker without its copy: it serves from the network and
    # downloads again when a page asks.
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    build = wait_for_device_copy(page)["build"]
    page.evaluate("b => caches.delete('aegis-' + b)", build)
    page.reload()  # from the network now: the worker no longer has the page
    page.wait_for_selector("#a2[data-view=fleet]")
    assert wait_for_device_copy(page)["build"] == build
    assert page.errors == []


def test_an_action_toast_stays_until_it_is_used(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate("""() => import('/static/js/toast.js').then(m => m.toast('Sticky', {
      ms: Infinity, action: { label: 'Do it', run: () => { window.__ran = 1; } } }))""")
    page.wait_for_selector(".toast .act >> text=Do it")
    time.sleep(5)  # longer than an info toast lives
    assert page.locator(".toast:not(.out) .msg >> text=Sticky").count() == 1
    page.click(".toast .act")
    assert page.evaluate("window.__ran") == 1
    page.wait_for_selector(".toast .msg >> text=Sticky", state="detached")


def test_a_connection_down_for_three_seconds_shows_the_banner(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.is_hidden("#netbanner")
    server.stop()
    page.wait_for_selector("#netbanner", state="visible", timeout=10000)
    assert "retrying" in page.text_content("#netbanner-t")
    server.start()
    page.click("#netbanner-retry")
    page.wait_for_selector("#netbanner", state="hidden", timeout=10000)
    assert page.errors == []


def test_the_device_store_keeps_the_twenty_latest_transcripts(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    got = page.evaluate("""async () => {
      const s = await import('/static/js/devicestore.js');
      for (let i = 0; i < 21; i++) await s.saveTranscript('k' + i, { entries: [{ id: 'e' + i }], rev: i });
      const first = await s.loadTranscript('k0');
      const last = await s.loadTranscript('k20');
      await s.saveFleet([{ key: 'a' }]);
      const fleet = await s.loadFleet();
      await s.clearDevice();
      return { first, last, fleet, after: await s.loadFleet(), gone: await s.loadTranscript('k20') };
    }""")
    assert got["first"] is None
    assert got["last"]["rev"] == 20 and got["last"]["entries"] == [{"id": "e20"}]
    assert got["fleet"]["metas"] == [{"key": "a"}] and got["fleet"]["saved_at"] > 0
    assert got["after"] is None and got["gone"] is None
    assert page.errors == []


@pytest.mark.parametrize(
    "mode",
    ["native", "available", "existing", "persistent-absent", "persistent-existing"],
)
def test_clear_device_invalidates_canvas_drafts(server, page, mode):
    # Import the served modules without a live Fleet writer in the same page.
    page.route(
        "**/synthetic-device-store-test",
        lambda route: route.fulfill(content_type="text/html", body="<!doctype html>"),
    )
    page.goto(f"http://127.0.0.1:{server.port}/synthetic-device-store-test")
    result = page.evaluate(
        """async (mode) => {
        const store = await import('/static/js/devicestore.js');
        const { CanvasDraft } = await import('/static/js/canvas-v5-drafts.js');
        const namespace = 'aegis.canvas-draft.v1:';
        const generation = namespace + 'generation';
        const scope = ['synthetic-server', 'synthetic-owner', 'synthetic-artifact'];
        const draftKeys = () => Object.keys(localStorage)
          .filter(key => key.startsWith(namespace + '['));
        if (mode.endsWith('existing')) localStorage.setItem(generation, 'previous');
        const previous = localStorage.getItem(generation);
        const snapshot = {base: 1, draft: {'artifact.md': 'Synthetic pending edit'}};
        const released = new CanvasDraft(scope, 'released');
        const active = new CanvasDraft(scope, 'active');
        await released.open();
        await active.open();
        if (!released.write(snapshot) || !active.write(snapshot) || draftKeys().length !== 2) {
          throw new Error('Expected two independently locked drafts');
        }
        released.release();
        await navigator.locks.request(released.key, () => {});
        active.destination({recipient: 'synthetic-recipient'});
        if (active.destination()?.recipient !== 'synthetic-recipient') {
          throw new Error('Expected a cached destination before cleanup');
        }
        await store.saveFleet([{key: 'synthetic-fleet'}]);
        await store.saveTranscript('synthetic', {entries: [{id: 'synthetic-entry'}], rev: 1});
        await store.outboxAppend('synthetic', 'Synthetic message', 1);
        if (!(await store.loadFleet())?.metas.length ||
            !(await store.loadTranscript('synthetic')) || !(await store.outboxAll()).length) {
          throw new Error('Expected three populated IndexedDB stores');
        }
        localStorage.setItem('synthetic-unrelated', 'keep');
        sessionStorage.setItem('synthetic-unrelated', 'also keep');
        let fillerLength = null;
        if (mode === 'native') {
          // Find the real Chromium limit while keeping both existing drafts.
          let low = 0, high = 8 * 1024 * 1024;
          while (high - low > 1) {
            const size = Math.floor((high + low) / 2);
            try {
              localStorage.setItem('synthetic-filler', 'x'.repeat(size));
              low = size;
            } catch (error) {
              if (error.name !== 'QuotaExceededError') throw error;
              high = size;
            }
          }
          fillerLength = localStorage.getItem('synthetic-filler').length;
          if (previous !== null || !fillerLength) throw new Error('Expected fresh generation at quota');
          try {
            localStorage.setItem(generation, 'first');
            throw new Error('Expected native quota to reject the first generation write');
          } catch (error) {
            if (error.name !== 'QuotaExceededError') throw error;
          }
        }
        const setItem = Storage.prototype.setItem;
        if (mode.startsWith('persistent')) {
          Storage.prototype.setItem = function (key, value) {
            if (this === localStorage && key === generation) {
              throw new DOMException('Synthetic persistent quota', 'QuotaExceededError');
            }
            return setItem.call(this, key, value);
          };
        }
        let complete;
        try {
          complete = await store.clearDevice();
        } finally {
          Storage.prototype.setItem = setItem;
        }
        const remaining = draftKeys().length;
        const next = localStorage.getItem(generation);
        const keptFiller = localStorage.getItem('synthetic-filler')?.length ?? null;
        localStorage.removeItem('synthetic-filler');
        const reader = new CanvasDraft(scope, 'reader');
        const recovered = (await reader.open()) ?? null;
        const oldDestination = reader.destination() ?? null;
        active.destination({recipient: 'synthetic-stale-recipient'});
        const staleDestination = reader.destination() ?? null;
        const staleWrite = active.write(snapshot);
        const remainingAfterWrite = draftKeys().length;
        const freshWrite = reader.write(snapshot);
        const freshRecord = reader.read(reader.key)?.snapshot ?? null;
        reader.remove();
        reader.release?.();
        active.release();
        return {
          complete: complete ?? null, remaining, changed: next !== null && next !== previous,
          recovered, oldDestination, staleDestination, staleWrite, remainingAfterWrite,
          freshWrite, freshRecord,
          fillerPreserved: keptFiller === fillerLength,
          foreign: localStorage.getItem('synthetic-unrelated'),
          foreignSession: sessionStorage.getItem('synthetic-unrelated'),
          fleet: await store.loadFleet(), transcript: await store.loadTranscript('synthetic'),
          outbox: await store.outboxAll(),
        };
        }""",
        mode,
    )
    print(f"{mode}: {result}")
    assert (result["fleet"], result["transcript"], result["outbox"]) == (None, None, [])
    assert (result["foreign"], result["foreignSession"]) == ("keep", "also keep")
    assert result["fillerPreserved"]
    assert (result["remaining"], result["recovered"]) == (0, None)
    assert (result["staleWrite"], result["remainingAfterWrite"]) == (False, 0)
    assert (result["oldDestination"], result["staleDestination"]) == (None, None)
    failed = mode.startswith("persistent")
    assert result["changed"] is not failed
    assert result["complete"] is not failed
    assert result["freshWrite"] is True
    assert result["freshRecord"] == {
        "base": 1,
        "draft": {"artifact.md": "Synthetic pending edit"},
    }
    assert page.errors == []


def test_without_indexeddb_the_store_answers_nothing(server, browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script(
        "Object.defineProperty(window, 'indexedDB', { get: () => undefined });"
    )
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    got = pg.evaluate("""async () => {
      const s = await import('/static/js/devicestore.js');
      await s.saveFleet([{ key: 'a' }]);
      return [await s.loadFleet(), await s.loadTranscript('x')];
    }""")
    assert got == [None, None]
    assert errors == []


def tab_strip_height(pg) -> float:
    return pg.evaluate(
        "document.querySelector('#a2 > .tabs').getBoundingClientRect().height"
    )


def test_offline_the_fleet_draws_from_the_device(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    sid = spawn(page, "hello")
    turns_done(page, 1)
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{sid}']")
    page.set_viewport_size({"width": 390, "height": 844})
    online = tab_strip_height(page)
    time.sleep(2.5)  # the debounced save
    server.stop()
    page.reload()
    page.wait_for_selector(f".card[data-id='{sid}']", timeout=10000)
    assert page.get_attribute("#a2", "data-offline") is not None
    page.wait_for_selector("#netbanner", state="visible", timeout=10000)
    # The band names the server even with no welcome to say it.
    assert page.text_content("#band-server") not in ("", "server")
    assert "seen" in page.text_content("#netbanner-t")
    assert "seen" in page.text_content("#band .band-link")
    # The banner says it: the connection's words would wrap the phone's tab bar.
    assert tab_strip_height(page) == online
    server.start()
    page.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )
    page.wait_for_selector(f".card[data-id='{sid}']")
    assert "seen" not in page.text_content("#band .band-link")
    assert page.errors == []


def test_offline_an_opened_transcript_reads_as_it_was(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    sid = spawn(page, "hello")
    turns_done(page, 1)
    live = page.text_content("#entries")
    time.sleep(2.5)  # the debounced save
    server.stop()
    page.reload()
    page.wait_for_selector("#a2[data-view=session]", timeout=10000)
    assert page.evaluate("location.hash.slice(3)") == sid
    page.wait_for_function(
        "document.querySelectorAll('#entries .row').length > 0", timeout=10000
    )
    assert page.text_content("#entries") == live
    assert page.is_hidden("#tr-offline")
    server.start()
    page.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )
    assert page.errors == []


def test_a_reload_into_a_kept_session_asks_only_for_what_changed(server, page):
    # The copy is read while the socket connects, before the Fleet's snapshot
    # (#345); the subscription still waits for it and says its revision.
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    spawn(page, "hello")
    turns_done(page, 1)
    live = page.text_content("#entries")
    time.sleep(2.5)  # the debounced save
    sent = []
    page.on("websocket", lambda ws: ws.on("framesent", lambda f: sent.append(f)))
    page.reload()
    page.wait_for_function(
        "window.__a2snapshot && window.__a2snapshot.painted", timeout=10000
    )
    subs = [json.loads(f) for f in sent if '"transcript:' in f and '"sub"' in f]
    assert subs and isinstance(subs[0].get("since"), int), subs
    assert page.text_content("#entries") == live
    assert page.errors == []


def test_offline_a_session_never_opened_here_says_so(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    first = spawn(page, "hello")
    turns_done(page, 1)
    page.click("#tab-fleet")
    time.sleep(2.5)  # the Fleet's and the transcript's saves
    # Its transcript is gone from the device, its card is not: a session
    # another browser opened, that this one only saw on the Fleet.
    page.evaluate(
        """key => new Promise(r => { const q = indexedDB.open('aegis');
          q.onsuccess = () => { const tx = q.result.transaction('transcripts', 'readwrite');
            tx.objectStore('transcripts').delete(key); tx.oncomplete = () => r(); }; })""",
        first,
    )
    assert (
        page.evaluate(
            "k => import('/static/js/devicestore.js').then(s => s.loadTranscript(k))",
            first,
        )
        is None
    )
    server.stop()
    page.reload()
    page.wait_for_selector(f".card[data-id='{first}']", timeout=10000)
    page.evaluate("id => (location.hash = '#s=' + id)", first)
    page.wait_for_selector("#tr-offline", state="visible", timeout=10000)
    assert "not saved on this device" in page.text_content("#tr-offline").lower()
    server.start()
    page.wait_for_selector("#tr-offline", state="hidden", timeout=20000)
    page.wait_for_function(
        "document.querySelectorAll('#entries .row').length > 0", timeout=10000
    )
    assert page.errors == []


def test_offline_a_rows_detail_needs_the_connection(server, page, tmp_path):
    (tmp_path / "notes.txt").write_text("one\ntwo\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    spawn(page, f"/read {tmp_path / 'notes.txt'}")
    turns_done(page, 1)
    time.sleep(2.5)  # the debounced save
    server.stop()
    page.reload()
    tool = page.locator(".row.tool").first
    tool.locator("summary").first.click(timeout=10000)
    page.wait_for_function(
        "document.querySelector('.row.tool .loading')?.textContent === 'Needs the connection.'",
        timeout=10000,
    )
    server.start()
    page.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )
    # Not cached: closed and opened again online, the row fetches.
    tool = page.locator(".row.tool").first
    tool.locator("summary").first.click()
    tool.locator("summary").first.click()
    page.wait_for_selector(".row.tool .loading", state="detached", timeout=10000)
    assert page.errors == []


def test_a_link_to_a_session_the_saved_fleet_predates_opens_it(server, browser):
    # A notification's tap opens /#s=<key> with no window open; the device's
    # saved Fleet may be older than the session. The page must wait for the
    # live list instead of sending the person to the Fleet.
    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = ctx.new_page()
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(pg, "hello")
    turns_done(pg, 1)
    pg.close()  # going hidden saves the Fleet; the older one is written after
    origin = re.match(r"https?://[^/]+", server.url).group(0)
    side = ctx.new_page()  # same origin, not the app: it saves nothing itself
    side.goto(f"{origin}/static/icons/aegis-192.png")
    side.evaluate("import('/static/js/devicestore.js').then(s => s.saveFleet([]))")
    side.close()
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{origin}/#s={sid}")
    pg.wait_for_selector("#a2[data-view=session]", timeout=10000)
    pg.wait_for_timeout(500)
    assert pg.evaluate("location.hash.slice(3)") == sid
    assert errors == []
    ctx.close()


def test_a_link_to_a_quiet_session_the_saved_fleet_predates_opens_it(server, browser):
    """#386: only a session seen visible and then quiet moves the view; one
    the saved Fleet never had arrives quiet and must stay open."""
    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = ctx.new_page()
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg, "hello")
    sid = spawn(pg, HOLD)
    pg.wait_for_function("!document.querySelector('#quiet-session').disabled")
    pg.click("#quiet-session")
    pg.wait_for_function("id => location.hash !== '#s=' + id", arg=sid)
    pg.close()
    origin = re.match(r"https?://[^/]+", server.url).group(0)
    side = ctx.new_page()
    side.goto(f"{origin}/static/icons/aegis-192.png")
    side.evaluate("import('/static/js/devicestore.js').then(s => s.saveFleet([]))")
    side.close()
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{origin}/#s={sid}")
    pg.wait_for_selector("#a2[data-view=session]", timeout=10000)
    pg.wait_for_timeout(800)
    assert pg.evaluate("location.hash.slice(3)") == sid
    assert errors == []
    ctx.close()


def test_offline_what_needs_the_server_is_disabled(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    spawn(page, "hello")
    turns_done(page, 1)
    server.stop()
    page.wait_for_selector("#a2[data-offline]", state="attached", timeout=10000)
    for sel in ["#tab-add", "#attach", "#mic", "#close", "#stop-session"]:
        assert page.get_attribute(sel, "aria-disabled") == "true", sel
        assert "connection" in (page.get_attribute(sel, "title") or "").lower(), sel
    page.click("#tab-add", force=True)
    page.keyboard.press("Alt+KeyN")  # the key takes the same way round
    page.wait_for_timeout(300)
    assert page.get_attribute("#a2", "data-view") == "session"  # no spawn panel opened
    server.start()
    page.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )
    assert page.get_attribute("#tab-add", "aria-disabled") in (None, "false")
    assert page.get_attribute("#tab-add", "title") == "New session (Alt+N)"
    assert page.errors == []


def test_new_session_is_a_labelled_button_on_a_desktop_and_a_plus_on_a_phone(
    server, browser
):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pg = ctx.new_page()
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert pg.get_attribute("#tab-add", "aria-label") == "New session"
    assert pg.is_visible("#tab-add .lbl")
    assert pg.inner_text("#tab-add .lbl") == "New session"
    pg.focus("#tab-add")
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#a2[data-view=spawn]")
    ctx.close()

    ctx = browser.new_context(viewport={"width": 390, "height": 800})
    pg = ctx.new_page()
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert not pg.is_visible("#tab-add .lbl")
    box = pg.locator("#tab-add").bounding_box()
    assert box["width"] >= 40 and box["height"] >= 38
    assert box["x"] + box["width"] <= 390
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    ctx.close()


def test_a_message_written_offline_is_queued_and_goes_out_on_reconnect(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    spawn(page, "hello")
    turns_done(page, 1)
    server.stop()
    page.wait_for_selector("#a2[data-offline]", state="attached", timeout=10000)
    page.fill("#input", "ship it")
    page.press("#input", "Enter")
    page.wait_for_selector("#queued", state="visible")
    assert "ship it" in page.text_content("#queued")
    # Queuing writes the device store first, then clears and redraws: wait.
    page.wait_for_function("document.getElementById('input').value === ''")
    page.fill("#input", "and tag it")
    page.press("#input", "Enter")
    page.wait_for_function(
        "t => document.querySelector('#queued .text').textContent.includes(t)",
        arg="ship it\n\nand tag it",
    )
    page.reload()  # the draft lives on the device, not in the page
    page.wait_for_selector("#queued", state="visible", timeout=10000)
    server.start()
    page.wait_for_selector("#queued", state="hidden", timeout=20000)
    page.wait_for_selector(".toast .msg >> text=queued message sent")
    turns_done(page, 2)
    assert "and tag it" in page.text_content("#entries")
    assert page.errors == []


# The outbox with a fake sender in the page: what the send answers, and when.
# `delay` ms, then reject with `code` (or resolve without one); `calls` counts.
FAKE_SENDER = """([code, delay]) => import('/static/js/outbox.js').then(o => {
  window.__calls = [];
  o.setSender((key, params) => new Promise((ok, no) => {
    window.__calls.push(params);
    setTimeout(() => code ? no(Object.assign(new Error('refused: ' + code), { code })) : ok({}), delay);
  }));
  return true;
})"""


def drafts(pg) -> dict:
    return pg.evaluate(
        "import('/static/js/devicestore.js').then(s => s.outboxAll())"
        ".then(all => Object.fromEntries(all))"
    )


def outbox_page(server, page) -> str:
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    turns_done(page, 1)
    return sid


def test_a_refusal_keeps_the_draft_says_why_and_the_next_still_goes(server, page):
    sid = outbox_page(server, page)
    page.evaluate(FAKE_SENDER, ["quota_closed", 0])
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', 1e9))", sid
    )
    page.evaluate(
        "import('/static/js/outbox.js').then(o => o.queue('other', 'and this', 1e9))"
    )
    page.evaluate("import('/static/js/outbox.js').then(o => o.flushNow())")
    page.wait_for_selector("#queued.error", timeout=10000)
    assert "Not sent: refused: quota_closed" in page.text_content("#queued")
    # The walk went on to the next draft instead of stopping at the refusal.
    assert len(page.evaluate("window.__calls")) == 2
    assert drafts(page)[sid]["state"] == "error"
    assert page.errors == []


def test_send_anyway_tapped_twice_sends_once(server, page):
    sid = outbox_page(server, page)
    page.evaluate(FAKE_SENDER, ["", 600])
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', 1e9))", sid
    )
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => Promise.all([o.sendAnyway(k), o.sendAnyway(k)]))",
        sid,
    )
    assert len(page.evaluate("window.__calls")) == 1
    assert drafts(page) == {}
    assert page.errors == []


def test_a_draft_discarded_while_it_is_sent_stays_gone(server, page):
    sid = outbox_page(server, page)
    page.evaluate(FAKE_SENDER, ["offline", 600])
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', 1e9))", sid
    )
    page.evaluate(
        "import('/static/js/outbox.js').then(o => { window.__round = o.flushNow(); })"
    )
    page.wait_for_selector("#queued.sending", timeout=5000)
    assert page.is_hidden("#queued [data-act=discard]")  # nothing to tap mid-send
    page.evaluate("k => import('/static/js/outbox.js').then(o => o.discard(k))", sid)
    page.evaluate("window.__round")
    assert drafts(page) == {}
    page.wait_for_selector("#queued", state="hidden")


def test_text_written_while_a_draft_is_sent_becomes_the_next_draft(server, page):
    sid = outbox_page(server, page)
    page.evaluate(FAKE_SENDER, ["", 600])
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', 1e9))", sid
    )
    page.evaluate(
        "import('/static/js/outbox.js').then(o => { window.__round = o.flushNow(); })"
    )
    page.wait_for_selector("#queued.sending", timeout=5000)
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'and tag it', 1e9))",
        sid,
    )
    page.evaluate("window.__round")
    assert [c["text"] for c in page.evaluate("window.__calls")] == ["ship it"]
    left = drafts(page)[sid]
    assert left["text"] == "and tag it" and left["state"] == "queued"


def test_a_send_its_page_never_heard_back_from_goes_again(server, page):
    # A page closed mid-send leaves the draft "sending" on the device: the next
    # flush takes it once it is old enough, and sends it with its revision.
    sid = outbox_page(server, page)
    page.evaluate(
        """k => new Promise(r => { const q = indexedDB.open('aegis'); q.onsuccess = () => {
          const tx = q.result.transaction('outbox', 'readwrite');
          tx.objectStore('outbox').put({ text: 'ship it', rev: 1e9, written_at: 0, state: 'sending', sent_at: 0 }, k);
          tx.oncomplete = () => r(true); }; })""",
        sid,
    )
    page.evaluate(FAKE_SENDER, ["", 0])
    page.evaluate("import('/static/js/outbox.js').then(o => o.flushNow())")
    assert page.evaluate("window.__calls") == [{"text": "ship it", "expect_rev": 1e9}]
    assert drafts(page) == {}


def test_a_draft_the_session_moved_past_asks_before_it_is_sent(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    turns_done(page, 1)
    # A draft written before anything a person reads, as from a page that held
    # no transcript (rev -1): the session has content now, so it moved on.
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', -1))", sid
    )
    page.evaluate("import('/static/js/outbox.js').then(o => o.flushNow())")
    page.wait_for_selector("#queued.stale", timeout=10000)
    assert "moved on" in page.text_content("#queued")
    page.wait_for_selector(".toast .msg >> text=need")
    page.click("#queued [data-act=send]")
    page.wait_for_selector("#queued", state="hidden")
    turns_done(page, 2)
    assert "ship it" in page.text_content("#entries")
    assert page.errors == []


def test_two_tabs_flushing_at_once_send_a_draft_once(server, browser):
    # Two tabs of one browser share the device store, and both flush when the
    # connection is back: the draft must reach the agent once.
    errors: list = []
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    page, other = ctx.new_page(), ctx.new_page()
    for pg in (page, other):
        pg.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    turns_done(page, 1)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate(
        "k => import('/static/js/outbox.js').then(o => o.queue(k, 'ship it', 1e9))",
        sid,
    )
    # Both at the same wall-clock instant, as two reconnects would.
    at = page.evaluate("Date.now() + 500")
    for pg in (page, other):
        pg.evaluate(
            "at => import('/static/js/outbox.js').then(o =>"
            " setTimeout(() => o.flushNow(), at - Date.now()))",
            at,
        )
    turns_done(page, 2)
    page.wait_for_timeout(2000)
    said = page.evaluate(
        "[...document.querySelectorAll('#entries .row.user')]"
        ".filter(r => r.textContent.includes('ship it')).length"
    )
    assert said == 1
    assert errors == []
    ctx.close()


OUTBOX = "import('/static/js/outbox.js')"
STORED = "import('/static/js/devicestore.js').then(s => s.outboxAll())"


def outbox_empties(pg) -> None:
    # Polled through evaluate, which awaits: wait_for_function takes a returned
    # Promise as truthy and would pass at once.
    deadline = time.monotonic() + 5
    while pg.evaluate(STORED):
        assert time.monotonic() < deadline, "the draft stayed on the device"
        time.sleep(0.1)


def test_discard_drops_a_stale_draft_from_the_screen_and_the_device(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    page.evaluate(f"k => {OUTBOX}.then(o => o.queue(k, 'ship it', -1))", sid)
    page.evaluate(f"{OUTBOX}.then(o => o.flushNow())")
    page.wait_for_selector("#queued.stale", timeout=10000)
    assert page.is_hidden("#queued [data-act=edit]")
    page.click("#queued [data-act=discard]")
    page.wait_for_selector("#queued", state="hidden")
    outbox_empties(page)
    assert page.errors == []


def test_edit_puts_a_queued_draft_back_in_the_message_box(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    page.evaluate(f"k => {OUTBOX}.then(o => o.queue(k, 'ship it', 1e9))", sid)
    page.wait_for_selector("#queued", state="visible")
    assert page.is_hidden("#queued [data-act=send]")
    page.click("#queued [data-act=edit]")
    page.wait_for_selector("#queued", state="hidden")
    assert page.input_value("#input") == "ship it"
    outbox_empties(page)
    assert page.errors == []


def test_a_draft_for_a_closed_session_offers_copy_and_discard(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    page.evaluate(f"k => {OUTBOX}.then(o => o.queue(k, 'ship it', 1e9))", sid)
    close_session(page)
    page.wait_for_selector("#a2:not([data-view=session])")
    page.evaluate(f"{OUTBOX}.then(o => o.flushNow())")
    page.wait_for_selector(".toast .msg >> text=needs a look")
    page.evaluate("id => (location.hash = '#read=' + id)", sid)
    page.wait_for_selector("#queued.gone", timeout=10000)
    assert "closed" in page.text_content("#queued")
    assert page.is_visible("#queued [data-act=copy]")
    assert page.is_hidden("#queued [data-act=send]")
    page.click("#queued [data-act=discard]")
    page.wait_for_selector("#queued", state="hidden")
    assert page.errors == []


def test_a_command_typed_offline_is_not_queued(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    server.stop()
    page.wait_for_selector("#a2[data-offline]", state="attached", timeout=10000)
    page.fill("#input", "/model x")
    page.press("#input", "Enter")
    page.wait_for_selector(".toast.error .msg >> text=offline")
    assert page.is_hidden("#queued")
    assert page.evaluate(STORED) == []
    server.start()
    page.wait_for_function(
        "!document.getElementById('a2').hasAttribute('data-offline')", timeout=20000
    )


def test_a_refused_token_empties_the_device(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    wait_for_device_copy(page)
    spawn(page, "hello")
    turns_done(page, 1)
    time.sleep(2.5)  # the debounced save
    has = "import('/static/js/devicestore.js').then(s => s.loadFleet())"
    assert page.evaluate(has)
    page.context.clear_cookies()
    page.reload()  # the page comes from the device; the socket is refused
    page.wait_for_selector("#login", state="visible", timeout=10000)
    assert page.get_attribute("#a2", "data-view") == "boot"
    deadline = time.monotonic() + 8
    while page.evaluate(has) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert page.evaluate(has) is None
    assert page.locator("#tablist .tab").count() == 0


def test_a_cold_start_asks_only_for_what_changed(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    turns_done(page, 1)
    time.sleep(2.5)  # the debounced save
    subs: list = []
    page.on(
        "websocket",
        lambda ws: ws.on(
            "framesent", lambda f: subs.append(f) if '"t":"sub"' in f else None
        ),
    )
    page.reload()
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function("document.querySelectorAll('#entries .row').length > 0")
    page.wait_for_function("window.__a2snapshot !== undefined")
    mine = [json.loads(f) for f in subs if f"transcript:{sid}" in f]
    assert mine and isinstance(mine[0].get("since"), int) and mine[0]["since"] >= 0
    assert page.errors == []


INSTALLABLE = """
  window.__prompted = 0;
  window.__installable = (outcome) => {
    const e = new Event('beforeinstallprompt', { cancelable: true });
    e.prompt = () => { window.__prompted++; return Promise.resolve(); };
    e.userChoice = Promise.resolve({ outcome, platform: 'web' });
    window.dispatchEvent(e);
  };
"""


def test_the_install_dialog_downloads_installs_and_offers_notifications(
    server, browser
):
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script(INSTALLABLE)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    assert pg.is_hidden("#install-offer")
    pg.evaluate("window.__installable('accepted')")
    pg.wait_for_selector("#install-offer", state="visible")
    pg.click("#install-offer [data-act=install]")
    pg.wait_for_selector("#install-dialog .irow[data-step=files].done", timeout=20000)
    assert "build" in pg.text_content("#install-dialog .irow[data-step=files] .sub")
    # The bar spans its row and is full: the Fleet's plan segments are a .pbar
    # too, 48 px wide, and must not shape this one.
    # The fill's width moves through a short transition: wait it out, as a
    # slow runner may measure it half-way.
    widths = """() => { const b = document.querySelector('#install-dialog .irow[data-step=files] .pbar');
          return [b.getBoundingClientRect().width, b.querySelector('i').getBoundingClientRect().width]; }"""
    deadline = time.monotonic() + 5
    while (w := pg.evaluate(widths))[1] != w[0] and time.monotonic() < deadline:
        time.sleep(0.05)
    bar, fill = pg.evaluate(widths)
    assert bar > 150 and fill == bar
    pg.click("#install-dialog .irow[data-step=app] button")
    assert pg.evaluate("window.__prompted") == 1
    pg.wait_for_selector(
        "#install-dialog .irow[data-step=app] .pbar.ind", state="visible"
    )
    pg.evaluate("window.dispatchEvent(new Event('appinstalled'))")
    pg.wait_for_selector("#install-dialog .irow[data-step=app].done")
    pg.click("#install-dialog [data-act=done]")
    assert pg.is_hidden("#install-dialog") and pg.is_hidden("#install-offer")
    assert errors == []


def test_a_dismissed_prompt_leaves_no_dead_button(server, browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script(INSTALLABLE)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("window.__installable('dismissed')")
    pg.click("#install-offer [data-act=install]")
    pg.click("#install-dialog .irow[data-step=app] button")
    # An event prompts once: the button goes, and so does the Fleet's offer.
    pg.wait_for_selector(
        "#install-dialog .irow[data-step=app] button", state="detached"
    )
    assert "menu" in pg.text_content("#install-dialog .irow[data-step=app] .sub")
    pg.click("#install-dialog [data-act=done]")
    assert pg.is_hidden("#install-offer")
    assert pg.evaluate("window.__prompted") == 1
    assert errors == []


def test_not_now_hides_the_offer_for_thirty_days(server, browser):
    errors: list = []
    pg = new_page(browser, errors)
    pg.add_init_script(INSTALLABLE)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("window.__installable('dismissed')")
    pg.click("#install-offer [data-act=later]")
    assert pg.is_hidden("#install-offer")
    pg.reload()
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("window.__installable('dismissed')")
    assert pg.is_hidden("#install-offer")
    # Settings still offers it.
    pg.click("#settings-btn")
    pg.wait_for_selector("#set-app [data-act=install]")
    assert errors == []


def test_the_install_dialog_fits_a_phone(server, browser):
    errors: list = []
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script(INSTALLABLE)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.evaluate("window.__installable('accepted')")
    pg.click("#install-offer [data-act=install]")
    pg.wait_for_selector("#install-dialog", state="visible")
    assert pg.evaluate("document.documentElement.scrollWidth") <= 390
    box = pg.locator("#install-dialog .panel").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert errors == []
    ctx.close()


@pytest.mark.parametrize("width", [1000, 1100, 1366])
def test_each_quota_bar_shares_a_row_with_its_label_and_value(
    quota_server, browser, width
):
    errors: list = []
    page = new_page(browser, errors)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(quota_server.url)
    page.wait_for_selector("#band-quota .gauge")
    rows = page.evaluate(
        """[...document.querySelectorAll('#band-quota .gauge')]
            .filter(g => g.children.length === 3)
            .map(g => [...g.children].map(c => Math.round(c.getBoundingClientRect().top)))"""
    )
    assert rows, "no quota gauges drawn"
    for tops in rows:
        assert max(tops) - min(tops) < 12, tops
    assert errors == []


def test_close_asks_in_an_aegis_dialog_and_esc_cancels_without_interrupting(
    server, page
):
    native: list = []
    page.on("dialog", lambda d: native.append(d.message))
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page)
    page.fill("#input", "/busy 3")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.click("#close")
    page.wait_for_selector("#dialog .ok", state="visible")
    assert "Archive" in page.inner_text("#dialog .q")
    page.keyboard.press("Escape")
    page.wait_for_selector("#dialog", state="hidden")
    assert page.is_visible(".row.tool.running"), "Esc on the dialog interrupted"
    assert tab_ids(page) == [a]
    page.fill("#input", "/close")
    page.press("#input", "Enter")
    page.click("#dialog .cancel")
    assert tab_ids(page) == [a]
    close_session(page)
    page.wait_for_selector("#a2[data-view=fleet]")
    assert tab_ids(page) == [] and native == [] and page.errors == []


def test_close_on_a_done_session_asks_nothing_and_on_any_other_it_asks(server, page):
    """#268: a done session has nothing left to lose, so Close and /close skip
    the dialog; review, needs_you and working still ask."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    page.click("#close")  # a plain turn ends done
    page.wait_for_selector("#a2[data-view=fleet]")
    assert tab_ids(page) == [] and page.is_hidden("#dialog")
    b = spawn(page, "hello")
    page.fill("#input", "/close")
    page.press("#input", "Enter")
    page.wait_for_selector("#a2[data-view=fleet]")
    assert b not in tab_ids(page) and page.is_hidden("#dialog")
    for attention in ("review", "needs_you"):
        c = spawn(page, "hello")
        report(page, attention=attention, line="Look.", replies=[])
        turns_done(page, 2)
        page.click("#close")
        page.wait_for_selector("#dialog .ok", state="visible")
        page.click("#dialog .cancel")
        page.fill("#input", "/close")
        page.press("#input", "Enter")
        page.wait_for_selector("#dialog .ok", state="visible")
        page.click("#dialog .cancel")
        assert c in tab_ids(page), attention
    assert page.errors == []


OPENED = "__hashes.filter(u => u && u.startsWith('#s='))"


def test_a_done_session_on_a_phone_ends_with_an_archive_button(server, browser, page):
    """#333: in the phone layout a done session's transcript ends with an
    Archive button that closes it in one tap; a session still asking has none,
    and the desktop layout never shows it."""
    errors: list = []
    pg = browser.new_page(viewport={"width": 390, "height": 844})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(pg, "hello")
    report(pg, attention="needs_you", line="Which?", replies=["this one"])
    turns_done(pg, 2)
    pg.wait_for_selector("#replies:not([hidden])")
    assert pg.is_hidden("#closing-btn")
    report(pg, attention="done", line="Done.", replies=[])
    turns_done(pg, 3)
    pg.wait_for_selector("#closing-btn", state="visible")
    # After the transcript's last row, and a full tap target.
    last = pg.locator("#entries > .row").last.bounding_box()
    btn = pg.locator("#closing-btn").bounding_box()
    assert btn["y"] >= last["y"] + last["height"] - 0.5
    assert btn["height"] >= 44

    page.goto(f"{server.url}#s={sid}")
    page.wait_for_selector("#s-status.at-done")
    assert page.is_hidden("#closing-btn")

    pg.click("#closing-btn")
    pg.wait_for_selector(f"#arch-list tr[data-id='{sid}']", timeout=5000)
    assert pg.is_hidden("#dialog") and sid not in tab_ids(pg)
    assert errors == [] and page.errors == []


def test_the_archive_button_shows_on_done_cards_only_and_closes_without_opening(
    server, page
):
    """#268: the Fleet card of a done session has an Archive button; the other
    states have none. It closes the session like Close, and the click does not
    open it."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#arch-list .empty")  # the archive is loaded, empty
    done, done2 = spawn(page, "hello"), spawn(page, "hello")
    review = spawn(page, "hello")
    report(page, attention="review", line="Read this.", replies=[])
    turns_done(page, 2)
    asks = spawn(page, "hello")
    report(page, attention="needs_you", line="Which?", replies=[])
    turns_done(page, 2)
    busy = spawn(page)
    page.fill("#input", "/busy 30")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    broken = spawn(page)
    page.fill("#input", "/exit 3")
    page.press("#input", "Enter")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{broken}'].at-error", timeout=8000)

    def attention(sid: str) -> str:
        return page.get_attribute(f".card[data-id='{sid}']", "class")

    assert "at-done" in attention(done) and "at-review" in attention(review)
    assert "at-needs_you" in attention(asks) and "at-working" in attention(busy)
    have = page.eval_on_selector_all(
        ".card",
        "cs => cs.filter(c => c.querySelector('.archive')).map(c => c.dataset.id)",
    )
    assert sorted(have) == sorted([done, done2])

    # The mouse: archived, still on the Fleet, no dialog, and in the archive.
    # Closing the session shown would route back to the Fleet, so what proves
    # the click opened nothing is that the address never named a session.
    page.evaluate(
        "window.__hashes = [];"
        "const push = history.pushState.bind(history);"
        "history.pushState = (s, t, u) => { __hashes.push(u); push(s, t, u); }"
    )
    page.click(f".card[data-id='{done}'] .archive")
    page.wait_for_selector(f"#arch-list tr[data-id='{done}']", timeout=5000)
    assert page.locator(f".card[data-id='{done}']").count() == 0
    assert page.evaluate("document.getElementById('a2').dataset.view") == "fleet"
    assert page.evaluate(OPENED) == []
    assert page.is_hidden("#dialog") and done not in tab_ids(page)

    # The keyboard: Tab reaches the button and Enter presses it, opening nothing.
    page.focus(f".card[data-id='{done2}'] .archive")
    page.keyboard.press("Enter")
    page.wait_for_selector(f"#arch-list tr[data-id='{done2}']", timeout=5000)
    assert page.evaluate(OPENED) == []
    assert page.evaluate("document.getElementById('a2').dataset.view") == "fleet"
    assert page.locator(".card .archive").count() == 0
    assert page.errors == []


def test_a_middle_click_on_a_card_or_a_tab_closes_it_and_asks_unless_done(server, page):
    """#268: a middle click is Close, through the same path as the button: at
    once for a done session, with the dialog for any other."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.wait_for_selector("#arch-list .empty")  # the archive is loaded, empty
    a, b = spawn(page, "hello"), spawn(page, "hello")
    busy = spawn(page)
    page.fill("#input", "/busy 30")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.click("#tab-fleet")
    page.wait_for_selector(f".card[data-id='{a}'] .archive")
    # The press itself is claimed, or Linux pastes and other systems autoscroll.
    pressed = (
        "sel => document.querySelector(sel).dispatchEvent("
        "new MouseEvent('mousedown', {button: 1, bubbles: true, cancelable: true}))"
    )
    assert page.evaluate(pressed, f".card[data-id='{a}']") is False
    assert page.evaluate(pressed, f".tab[data-id='{a}']") is False
    page.evaluate(
        "window.__hashes = [];"
        "const push = history.pushState.bind(history);"
        "history.pushState = (s, t, u) => { __hashes.push(u); push(s, t, u); }"
    )

    page.click(f".card[data-id='{a}']", button="middle")
    page.wait_for_selector(f"#arch-list tr[data-id='{a}']", timeout=5000)
    assert page.evaluate(OPENED) == [] and page.is_hidden("#dialog")
    assert page.evaluate("document.getElementById('a2').dataset.view") == "fleet"

    page.click(f".tab[data-id='{b}']", button="middle")
    page.wait_for_selector(f"#arch-list tr[data-id='{b}']", timeout=5000)
    assert page.evaluate(OPENED) == [] and page.is_hidden("#dialog")
    assert tab_ids(page) == [busy]

    # Not done: the dialog, on a tab and on a card, and Cancel keeps it open.
    page.click(f".tab[data-id='{busy}']", button="middle")
    page.wait_for_selector("#dialog .ok", state="visible")
    page.click("#dialog .cancel")
    assert tab_ids(page) == [busy]
    page.click(f".card[data-id='{busy}']", button="middle")
    page.wait_for_selector("#dialog .ok", state="visible")
    page.click("#dialog .ok")
    page.wait_for_selector(f"#arch-list tr[data-id='{busy}']", timeout=5000)
    assert tab_ids(page) == [] and page.evaluate(OPENED) == []
    assert page.errors == []


def test_the_interrupt_sits_beside_send_and_continue_sends_continue(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    assert page.locator("#stop").count() == 0, "the text Stop under the box is gone"
    assert page.is_hidden("#interrupt")
    page.fill("#input", "/busy 5")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    # The card's state is drawn on the next frame (#158), so the row can land
    # a frame before the button shows: wait for what a person sees.
    page.wait_for_selector("#interrupt", state="visible")
    box = page.locator(".composer .box").bounding_box()
    btn = page.locator("#interrupt").bounding_box()
    assert box["y"] <= btn["y"] and btn["y"] + btn["height"] <= box["y"] + box["height"]
    assert page.is_disabled("#continue")
    page.click("#interrupt")
    turns_done(page, 1)
    # The server sends the "interrupted" row before the idle state, and the
    # card draws that state on the frame after it lands (#158): wait for it.
    page.wait_for_selector("#interrupt", state="hidden", timeout=5000)
    page.click("#continue")
    page.wait_for_selector(".row.user >> text=Continue")
    turns_done(page, 2)
    assert page.errors == []


def phone(browser, errors: list, landscape: bool = False):
    size = {"width": 844, "height": 390} if landscape else {"width": 390, "height": 844}
    pg = browser.new_context(viewport=size, has_touch=True, is_mobile=True).new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    return pg


WIDER = """[...document.querySelectorAll('#a2 *')].filter(e => {
  const r = e.getBoundingClientRect();
  return r.width > 0 && (r.left < -1 || r.right > innerWidth + 1) && !e.closest('.tablist, .side, pre, .diff');
}).map(e => e.className || e.tagName).slice(0, 5)"""


def test_the_navigator_fits_a_phone_and_keeps_its_touch_targets(server, browser):
    """#299: at 390 px with touch the pill was 376 x 46, the whole width. It is
    now 299 x 36 with recap and fold first, put back from the drawer (#306), and
    its buttons still take a tap 44 px tall."""
    errors: list = []
    page = phone(browser, errors)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    other = spawn(page, "other")
    turns_done(page, 1)
    spawn(page, "first")
    turns_done(page, 1)
    page.fill("#input", "again")
    page.tap("#send")
    turns_done(page, 2)
    page.wait_for_function("document.getElementById('nav-needs-n').textContent === '1'")
    page.wait_for_function(
        "/^\\d+\\/\\d+$/.test(document.getElementById('nav-pos').textContent)"
    )
    box = page.locator("#nav").bounding_box()
    # 335 px since it holds the panel's toggle too (#631), clear of the turn
    # markers' column on the left.
    assert box["width"] <= 340 and box["height"] <= 40, box
    assert box["x"] >= 36 and box["x"] + box["width"] <= 390, box
    # A tap 4 px above the pill still lands on each button.
    hits = page.evaluate(
        """() => [...document.querySelectorAll('#nav button')].filter(b => b.offsetWidth).map(b => {
          const r = b.getBoundingClientRect();
          const at = document.elementFromPoint(r.x + r.width / 2, r.top - 4);
          return [b.id, at?.closest('button') === b];
        })"""
    )
    assert all(ok for _, ok in hits), hits
    assert [b for b, _ in hits][:2] == ["nav-recap", "nav-fold"]
    assert page.locator(".side #nav-recap, .side #nav-fold").count() == 0
    page.tap("#nav-fold")
    assert page.get_attribute("#nav-fold", "data-level") == "1"
    page.tap("#nav-last")
    last = page.evaluate(
        "[...document.querySelectorAll('.row.prose')].at(-1).dataset.id"
    )
    assert page.evaluate("document.querySelector('.row.sel')?.dataset.id") == last
    # The needs button is Alt+J: the other session, which has waited for you.
    page.tap("#nav-needs")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=other)
    assert errors == []


def test_a_phone_reaches_tabs_the_drawer_and_the_chips(server, browser):
    errors: list = []
    page = phone(browser, errors)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "first")
    b = spawn(page, "second")
    assert page.evaluate(WIDER) == []
    page.tap(f"#tablist .tab[data-id='{a}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    assert page.locator(".side").bounding_box()["x"] >= 389, "the drawer starts closed"
    page.tap("#nav-side")
    page.wait_for_function("document.getElementById('a2').dataset.side === 'open'")
    page.wait_for_timeout(250)  # the slide
    assert page.locator(".side").bounding_box()["x"] < 390 - 300
    assert page.is_visible("#restart") and page.is_visible("#close")
    # No hover here: a tap opens a row's card under the row, inside the drawer.
    page.tap("#p-usage .tiles")
    card = page.locator("#p-usage .pcard")
    card.wait_for(state="visible")
    cb, row = card.bounding_box(), page.locator("#p-usage .tiles").bounding_box()
    assert cb["y"] > row["y"] and cb["x"] >= page.locator(".side").bounding_box()["x"]
    page.tap("#p-usage .tiles")
    card.wait_for(state="hidden")
    page.mouse.click(20, 400)  # the dimmed transcript
    page.wait_for_function("document.getElementById('a2').dataset.side !== 'open'")
    # The header stays above the dimmed page: a tab switches session with the
    # drawer open, and closes it.
    page.tap("#nav-side")
    page.wait_for_function("document.getElementById('a2').dataset.side === 'open'")
    page.tap(f"#tablist .tab[data-id='{b}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=b)
    page.wait_for_function("document.getElementById('a2').dataset.side !== 'open'")
    # Enter adds a line on a touch screen; the button sends.
    page.tap("#input")
    page.keyboard.type("one")
    page.keyboard.press("Enter")
    page.keyboard.type("two")
    assert page.input_value("#input") == "one\ntwo"
    page.tap("#send")
    turns_done(page, 2)
    # Reply chips: 44 px or taller, short ones share a line, a long one wraps.
    page.evaluate(
        """(() => { document.getElementById('replies').hidden = false;
        document.getElementById('replies-pills').innerHTML = ['Yes', 'No', 'x '.repeat(80)]
          .map(t => '<button class=rp>' + t + '</button>').join(''); })()"""
    )
    chips = page.eval_on_selector_all(
        ".rp", "bs => bs.map(b => b.getBoundingClientRect().toJSON())"
    )
    assert all(c["height"] >= 44 for c in chips)
    assert round(chips[0]["y"]) == round(chips[1]["y"]) and chips[2]["width"] > 300
    assert page.evaluate(WIDER) == []
    assert errors == []


HEADER_ROWS = """() => {
  const kids = [...document.querySelector('#a2 .tabs').children].filter(e => e.offsetWidth && !e.classList.contains('gap'));
  const rows = [];
  for (const e of kids) {
    const r = e.getBoundingClientRect(), row = rows.find((x) => r.top < x.bottom && r.bottom > x.top);
    if (row) row.ids.push(e.id || e.className); else rows.push({ top: r.top, bottom: r.bottom, ids: [e.id || e.className] });
  }
  return rows.sort((a, b) => a.top - b.top).map((x) => x.ids);
}"""


@pytest.mark.parametrize("width", [360, 390])
def test_a_phone_header_is_one_row_with_the_tabs_beside_the_menu(
    server, browser, width
):
    """#896: Fleet, the server and the buttons took a row above the tabs (#631,
    #752). They wait behind the menu button, and the row holds the sessions."""
    errors: list = []
    page = phone(browser, errors)
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    for n in range(3):
        spawn(page, f"session {n}")
    rows = page.evaluate(HEADER_ROWS)
    assert rows == [["hdr-burger", "tablist", "tab-more", "tab-add"]], rows
    header = page.locator("#a2 > .tabs").bounding_box()
    assert header["height"] <= 52, header
    # The tabs take the whole row the menu, the count (its "3 ▾") and + leave.
    tabs = page.locator("#tablist").bounding_box()
    burger = page.locator("#hdr-burger").bounding_box()
    more = page.locator("#tab-more").bounding_box()
    assert tabs["x"] - (burger["x"] + burger["width"]) < 8, (burger, tabs)
    assert more["x"] - (tabs["x"] + tabs["width"]) < 12, (tabs, more)
    assert tabs["width"] > width - 160, tabs
    assert page.evaluate(WIDER) == []
    assert errors == []


def test_a_long_tip_does_not_widen_the_new_tab_on_a_phone(server, browser):
    """#711: the tip is one nowrap line, and the spawn grid's auto column took
    its full width, pushing the composer, chips and hints past a 390 px screen."""
    errs: list = []
    page = phone(browser, errs)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.tap("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    page.wait_for_selector("#sp-hints[data-ready]", state="attached")
    # A help repaint can replace the injected text between browser calls.
    layout = page.evaluate(
        f"""() => {{
          document.getElementById('hint-tip').hidden = false;
          const go = document.getElementById('hint-tip-go');
          go.textContent = 'Coordinate several agents with a workflow you approve as a plan, and the server runs it';
          return {{ wider: {WIDER}, clipped: go.scrollWidth > go.clientWidth }};
        }}"""
    )
    assert layout == {"wider": [], "clipped": True}, layout
    assert errs == []


def test_the_new_tab_on_a_phone_adds_a_line_on_enter_like_a_session(server, browser):
    """#315: Enter spawned here, while in a session's composer it adds a line."""
    errs: list = []
    page = phone(browser, errs)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.tap("#tab-add")
    page.wait_for_function("document.querySelector('#sp-agent').value !== ''")
    page.tap("#sp-text")
    page.keyboard.type("one")
    page.keyboard.press("Enter")
    page.keyboard.type("two")
    assert page.input_value("#sp-text") == "one\ntwo"
    assert page.evaluate("document.querySelector('#a2').dataset.view") == "spawn"
    assert page.get_attribute("#sp-text", "placeholder") == "What should the agent do?"
    box = page.locator("#spawn .box").bounding_box()
    chip = page.locator("#sp-agent").bounding_box()
    assert chip["y"] >= box["y"] + box["height"], (box, chip)
    assert page.locator("#sp-go").bounding_box()["height"] >= 44
    assert page.evaluate(WIDER) == []
    page.tap("#sp-go")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    assert "two" in page.text_content("#entries")  # innerText skips offscreen rows
    assert errs == []


def archived(root: Path, n: int) -> list[str]:
    """Seed `n` archived sessions with phone-length titles; newest first."""
    store = root / ".aegis" / "state" / "sessions"
    store.mkdir(parents=True)
    ids = []
    for i in range(n):
        meta = {
            "log_id": f"20261001-000000-{i:06x}",
            "handle": f"fleet-archive-{i}",
            "archived": True,
            "last_activity": 1_790_000_000.0 + i,
            "title": f"Fix the archive overflow on a phone, attempt {i}",
            "cwd": str(root / "repos" / "aegis"),
            "cost_usd": 3.4 + i,
        }
        (store / f"{meta['log_id']}.json").write_text(json.dumps(meta))
        ids.append(meta["log_id"])
    return ids[::-1]


# What the row measures, all in one task: a locator's bounding_box() resolves
# the node and then measures it, and a redraw between the two returns None.
ARCHIVE_ROW_LAYOUT = """id => {
  const row = document.querySelector(`#arch-list tr[data-id='${id}']`);
  const box = (n) => {
    const { x, width, height } = n.getBoundingClientRect();
    return { x, width, height };
  };
  return {
    row: box(row),
    read: getComputedStyle(row.querySelector('.btn.read')).display,
    reopen: box(row.querySelector('.btn.reopen')),
  };
}"""
# The server filter's All reads the page again, through the same loadArchive.
ARCHIVE_REDRAWS = """() => {
  window.archiveRedraws = setInterval(
    () => document.querySelector('#arch-servers button').click(), 5);
}"""
# Stops those and waits out the replies still coming, for a tap to land on a row
# that stays: 300 ms without a redraw.
ARCHIVE_QUIET = """() => new Promise((done) => {
  clearInterval(window.archiveRedraws);
  let timer;
  const wait = () => {
    clearTimeout(timer);
    timer = setTimeout(done, 300);
  };
  new MutationObserver(wait).observe(
    document.getElementById('arch-list'), { childList: true });
  wait();
})"""


def test_a_phone_fits_the_archive_and_a_tap_on_a_row_reads_it(
    tmp_path, fake_claude, fake_opencode, browser
):
    """#295: the archive's six-column table made the Fleet 507 px wide at 390,
    with Reopen off screen, and squeezed the server filter to its first button."""
    linked = Linked(tmp_path, fake_claude, fake_opencode)
    ids = archived(linked.alpha.root, 6)
    linked.start()
    try:
        errors: list = []
        page = phone(browser, errors)
        page.goto(linked.alpha.url)
        page.wait_for_selector("#arch-servers:not([hidden])")
        page.wait_for_selector(f"#arch-list tr[data-id='{ids[0]}']")
        fleet = page.eval_on_selector(".v-fleet", "v => [v.scrollWidth, v.clientWidth]")
        assert fleet[0] <= fleet[1], f"the Fleet scrolls sideways: {fleet}"
        assert page.evaluate(WIDER) == []
        servers = page.eval_on_selector(
            "#arch-servers", "s => [s.scrollWidth, s.clientWidth]"
        )
        assert servers[0] <= servers[1], f"the server filter is cut: {servers}"
        row = page.locator(f"#arch-list tr[data-id='{ids[0]}']")
        # A link's state change reads the page again and rebuilds every row
        # (#774), so the layout is read in one task, here under such redraws.
        page.evaluate(ARCHIVE_REDRAWS)
        layout = page.evaluate(ARCHIVE_ROW_LAYOUT, ids[0])
        assert layout["row"]["height"] <= 64, "a row is two lines and a button"
        assert layout["read"] == "none"
        reopen = layout["reopen"]
        assert reopen["x"] + reopen["width"] <= 390 and reopen["height"] >= 44
        assert reopen["width"] >= 44
        page.evaluate(ARCHIVE_QUIET)
        row.locator("td").first.tap()
        page.wait_for_function("id => location.hash === '#read=' + id", arg=ids[0])
        assert errors == []
    finally:
        linked.stop()


def test_a_click_on_an_archive_row_reads_it(tmp_path, fake_claude, fake_opencode, page):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    ids = archived(tmp_path, 2)
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    try:
        page.goto(s.url)
        page.click(f"#arch-list tr[data-id='{ids[1]}'] td.m >> nth=1")
        page.wait_for_function("id => location.hash === '#read=' + id", arg=ids[1])
        assert page.errors == []
    finally:
        s.stop()


def test_a_phone_sees_the_monitor_card_every_reply_and_a_one_line_composer(
    server, browser
):
    """#280: on a phone the navigator rode over the replies, the composer opened
    two lines tall, the monitor card opened under the drawer, and Settings had
    no button."""
    errors: list = []
    page = phone(browser, errors)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    rect = lambda sel: page.locator(sel).bounding_box()  # noqa: E731
    # One line, centred on the buttons, at a size iOS does not zoom into.
    box, send = rect(".composer .box"), rect("#send")
    assert box["height"] <= 58, box
    text = page.evaluate("""(() => { const t = document.getElementById('input');
      const r = t.getBoundingClientRect(), s = getComputedStyle(t);
      return { mid: r.top + parseFloat(s.paddingTop) + parseFloat(s.lineHeight) / 2,
               size: parseFloat(s.fontSize) }; })()""")
    assert abs(text["mid"] - (send["y"] + send["height"] / 2)) <= 2, text
    assert text["size"] >= 16
    # Scrolled to the end, the last row clears the navigator floating over the
    # transcript's foot (the smoke test of 2.5.0: it hid the last line).
    page.fill("#input", "long " * 400)
    page.tap("#send")
    turns_done(page, 1)
    assert page.evaluate(
        "(() => { const t = document.getElementById('tr'); return t.scrollHeight > 2 * t.clientHeight; })()"
    )
    page.wait_for_selector("#nav:not([hidden])")
    page.tap("#jump")
    page.wait_for_function(
        "(() => { const t = document.getElementById('tr'); return t.scrollHeight - t.clientHeight - t.scrollTop < 2; })()"
    )
    last = page.evaluate(
        "document.querySelector('#entries > .row:last-of-type').getBoundingClientRect().bottom"
    )
    assert last <= rect("#nav")["y"], "the navigator covers the last row"
    # Replies end the transcript, not the composer (#286): the composer keeps
    # its height, and scrolled to the end the last one clears the navigator.
    composer = rect("#composer")["height"]
    page.evaluate(
        """(() => { document.getElementById('replies').hidden = false;
        document.getElementById('replies-pills').innerHTML = ['Yes', 'No', 'Later']
          .map(t => '<button class=rp>' + t + '</button>').join(''); })()"""
    )
    assert page.locator("#tr #replies .rp").count() == 3
    assert rect("#composer")["height"] == composer
    page.wait_for_selector("#nav:not([hidden])")
    page.tap("#jump")
    page.wait_for_function(
        """() => document.querySelector('#replies .rp:last-child').getBoundingClientRect().bottom
             <= document.getElementById('nav').getBoundingClientRect().top"""
    )
    # The monitor card opens over the drawer, on screen, and stays open.
    args = {
        "description": "a phone monitor",
        "done": "false",
        "progress": "echo 30",
        "source": None,
        "interval_s": 1,
    }
    page.fill("#input", f"/mcp monitor_start {json.dumps(args)}")
    page.tap("#send")
    page.wait_for_selector("#s-monitors .mon >> text=a phone monitor")
    page.tap("#nav-side")
    page.wait_for_function("document.getElementById('a2').dataset.side === 'open'")
    page.tap("#s-monitors .mon")
    page.wait_for_selector("#mcard.show")
    page.wait_for_timeout(600)  # longer than the hover close's delay
    card = rect("#mcard")
    assert page.is_visible("#mcard.show")
    assert card["x"] >= 0 and card["x"] + card["width"] <= 390, card
    assert card["y"] + card["height"] >= 844 - 20, "a sheet on the bottom edge"
    on_top = page.evaluate(
        "([x, y]) => !!document.elementFromPoint(x, y)?.closest('#mcard')",
        [card["x"] + card["width"] / 2, card["y"] + card["height"] / 2],
    )
    assert on_top, "the card is under the drawer"
    page.mouse.click(5, 300)
    page.wait_for_selector("#mcard:not(.show)", state="attached")
    # The menu's icons are icons: the bell's svg shares its button's class.
    page.tap("#hdr-burger")
    assert rect("#bell svg")["width"] <= 20 and rect("#settings-btn svg")["width"] <= 20
    # Settings has a button on a phone.
    page.tap("#settings-btn")
    page.wait_for_selector("#a2[data-view=settings]")
    page.tap("#hdr-burger")
    page.tap("#menu-fleet")
    page.wait_for_selector(".card .mons >> text=1 monitor")
    assert page.evaluate(WIDER) == []
    # A card's footer wraps whole items, never inside one.
    heights = page.eval_on_selector_all(
        ".card .ft > *", "es => es.map(e => e.getBoundingClientRect().height)"
    )
    assert max(heights) < 2 * min(heights), heights
    assert errors == []


def test_a_phone_in_landscape_gets_the_desktop_layout_with_touch_targets(
    server, browser
):
    errors: list = []
    page = phone(browser, errors, landscape=True)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    # The pill, which holds the panel button, shows with the first row.
    page.wait_for_selector("#nav-side", state="visible")
    assert page.is_visible(".side")
    assert page.locator("#send").bounding_box()["height"] >= 44
    assert errors == []


def frames_on(pg) -> list[str]:
    got: list[str] = []
    # A lambda: Playwright marks its handlers, and a builtin takes no attribute.
    pg.on("websocket", lambda ws: ws.on("framereceived", lambda f: got.append(f)))
    return got


def test_a_tool_row_loads_its_output_when_opened(server, page):
    frames = frames_on(page)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/bash list it => SECRET-OUT")
    assert page.locator(".row.tool pre.out").count() == 0, "the tail came unasked"
    assert not any('"tail"' in f for f in frames if '"kind": "tool"' in f)
    page.click(".row.tool summary")
    page.wait_for_selector(".row.tool pre.out >> text=SECRET-OUT")
    page.reload()
    page.wait_for_selector(".row.tool")
    page.click(".row.tool summary")
    page.wait_for_selector(".row.tool pre.out >> text=SECRET-OUT")
    assert page.errors == []


def test_an_open_row_refetches_when_its_result_lands(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "/busy 2")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.click(".row.tool.running summary")
    turns_done(page, 1)
    page.wait_for_selector(".row.tool.ok pre.out", state="visible")
    assert page.errors == []


def test_returning_to_a_tab_receives_only_what_changed(server, page):
    frames = frames_on(page)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page, "alpha " + "x" * 3000)
    spawn(page, "beta")
    rows = page.evaluate("document.querySelectorAll('#entries .row').length")
    frames.clear()
    t0 = page.evaluate("performance.now()")
    page.click(f"#tablist .tab[data-id='{a}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    # The cached rows show before the delta arrives: wait for the delta itself.
    page.wait_for_function("t => (window.__a2snapshot?.at ?? 0) > t", arg=t0)
    for _ in range(40):  # Playwright reports the frame on its own schedule
        snaps = [f for f in frames if '"t": "snapshot"' in f and f"transcript:{a}" in f]
        if snaps:
            break
        page.wait_for_timeout(50)
    page.wait_for_selector(".row.user >> text=alpha")
    assert snaps and all('"since"' in f for f in snaps), snaps
    assert sum(map(len, snaps)) < 1500, [len(f) for f in snaps]
    assert page.evaluate("document.querySelectorAll('#entries .row').length") >= 3
    assert rows >= 3 and page.errors == []


# -- dictation ----------------------------------------------------------------
# The stub engine in tests/fixtures/dictation answers each chunk with its length
# and keyword count, so the client's cutting, ordering and insertion can be
# checked without the 17.8 MB model.


def _dict_server(
    tmp_path: Path, fake_claude: str, fake_opencode: str, *, historical: bool
):
    from aegis.dictation import PINS, pin_id

    d = tmp_path / "dictation" / pin_id()
    d.mkdir(parents=True)
    stub = (Path(__file__).parent / "fixtures" / "dictation" / "needle.js").read_bytes()
    for p in PINS:
        (d / p.name).write_bytes(stub if p.name == "needle.js" else b"stub")
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode, historical=historical)
    s.env["AEGIS_DICTATION_DIR"] = str(d.parent)
    s.args = ["--name", "demo"]
    s.start()
    yield s
    s.stop()


@pytest.fixture
def dict_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    yield from _dict_server(tmp_path, fake_claude, fake_opencode, historical=False)


@pytest.fixture
def historical_dict_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    yield from _dict_server(tmp_path, fake_claude, fake_opencode, historical=True)


def run_dictation(pg, body: str):
    """Run ``body`` with the dictation module as ``m``, sine ``tone(s)`` and
    silent ``gap(s)`` arrays, a ``source`` whose ``feed`` pushes samples in
    100 ms blocks, and ``prepare`` answering the server's pinned base."""
    from aegis.dictation import pin_id

    return pg.evaluate(
        """async ([base, body]) => {
            const m = await import('/static/js/dictation.js');
            const tone = (s) => Float32Array.from({ length: Math.round(s * 16000) }, (_, i) => 0.3 * Math.sin(i / 5));
            const gap = (s) => new Float32Array(Math.round(s * 16000));
            const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
            const until = async (f, ms = 15000) => { const t = Date.now(); while (!f()) { if (Date.now() - t > ms) throw new Error('timed out waiting for ' + f); await sleep(20); } };
            let push = null, ended = null;
            const source = async (on, end) => { push = on; ended = end; return async () => {}; };
            const endCapture = (why) => ended(why);
            const feed = (...parts) => { for (const p of parts) for (let i = 0; i < p.length; i += 1600) push(p.subarray(i, i + 1600)); };
            const prepare = async () => ({ base, keywords: ['aegis', 'pull request'] });
            return await new (Object.getPrototypeOf(async function () {}).constructor)(
                'm', 'tone', 'gap', 'sleep', 'until', 'source', 'feed', 'prepare', 'endCapture', body,
            )(m, tone, gap, sleep, until, source, feed, prepare, endCapture);
        }""",
        [f"/dictation/{pin_id()}/", body],
    )


def test_dictation_cuts_provisional_pieces_at_4_to_8s_and_a_final_past_20s(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const out = []; const port = new MessageChannel().port1;
        // Emitted parts are handed to a worker, which detaches their buffers.
        const c = new m.Chunker((p) => { out.push({ final: p.final, secs: p.parts.map((a) => +(a.length / 16000).toFixed(2)) }); port.postMessage(p.parts, p.parts.map((a) => a.buffer)); });
        for (const p of [tone(5), gap(0.5), tone(17), gap(0.5), tone(3)])
            for (let i = 0; i < p.length; i += 1600) c.push(p.subarray(i, i + 1600));
        return out;""",
    )
    prov = [p for p in got if not p["final"]]
    fin = [p for p in got if p["final"]]
    assert 5.0 <= prov[0]["secs"][0] <= 5.4, "the pause after 5 s cuts the first piece"
    # A pure tone has no quiet point, so the cut inside [4 s, 8 s] is wherever
    # rounding puts it: assert the range, not the place.
    assert all(4.0 <= p["secs"][0] <= 8.0 for p in prov[1:]), prov
    assert len(fin) == 1 and len(fin[0]["secs"]) == 1
    idx = got.index(fin[0])
    before = [p["secs"][0] for p in got[:idx]]
    assert 20 <= fin[0]["secs"][0] <= 28 and sum(before[:-1]) < 20, (
        "closed at the first boundary past 20 s"
    )
    assert abs(fin[0]["secs"][0] - sum(before)) < 0.05, (
        "the final is exactly the joined provisional pieces"
    )


def test_dictation_voice_gate_skips_quiet_pieces_but_the_final_spans_them(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const out = []; const c = new m.Chunker((p) => out.push({ final: p.final, secs: +(p.parts[0].length / 16000).toFixed(1) }));
        const quiet = [tone(0.5), gap(3.5)];
        for (let k = 0; k < 6; k++) for (const p of quiet) for (let i = 0; i < p.length; i += 1600) c.push(p.subarray(i, i + 1600));
        return { out, voiced: m.voiceSecs(tone(2)), quiet: m.voiceSecs(gap(2)), sliver: m.voiceSecs(tone(0.5)) };""",
    )
    assert got["voiced"] >= 1.8 and got["quiet"] == 0 and 0.3 <= got["sliver"] <= 0.6
    assert [p for p in got["out"] if not p["final"]] == [], (
        "no provisional piece had a second of voice"
    )
    fin = [p for p in got["out"] if p["final"]]
    assert len(fin) == 1 and fin[0]["secs"] >= 20, (
        "the final still spans the quiet pieces"
    )


def test_dictation_finish_returns_the_pending_piece_then_the_tail_in_halves(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const fin = (only, ...parts) => { const c = new m.Chunker(() => {}); for (const p of parts) c.push(p); return c.finish(only).map((p) => ({ final: p.final, secs: p.parts.map((a) => +(a.length / 16000).toFixed(1)) })); };
        return { long: fin(false, tone(6), gap(0.3), tone(8)), short: fin(false, tone(4)),
                 silent: fin(false, gap(5)), sliver: fin(false, tone(0.5)), only: fin(true, tone(0.5)) };""",
    )
    long = got["long"]
    assert all(not p["final"] for p in long[:-1]) and long[-1]["final"]
    assert len(long[-1]["secs"]) == 2 and 14.1 <= sum(long[-1]["secs"]) <= 14.4, (
        "the 14.3 s stretch splits in two"
    )
    assert got["short"] == [
        {"final": False, "secs": [4.0]},
        {"final": True, "secs": [4.0]},
    ]
    assert got["silent"] == [] and got["sliver"] == []
    assert got["only"] == [{"final": True, "secs": [0.5]}], (
        "a one-word recording is still transcribed"
    )


def test_dictation_shows_provisional_text_and_replaces_it_with_the_final(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        el.value = 'Before. After.'; el.setSelectionRange(7, 7);
        const errors = [], seen = [];
        el.addEventListener('input', () => seen.push(el.value));
        const d = new m.Dictation({ prepare, onError: (e) => errors.push(e) });
        await d.start({ el, key: null, current: () => null }, source);
        // Four 5 s phrases with pauses: pieces of 5.15 and 5.5 s, a final at 21.65 s.
        for (let k = 0; k < 4; k++) feed(tone(5), gap(0.5));
        await until(() => (/\\[2\\d\\.\\ds/.test(el.value)));
        const afterFinal = el.value;
        el.value += ' typed';
        // Two phrases and 3 s pending at stop: an 11 s stretch plus the 3 s tail.
        for (let k = 0; k < 2; k++) feed(tone(5), gap(0.5));
        feed(tone(3));
        await d.stop();
        await until(() => !(d.state !== 'idle'));
        if (errors.length) throw new Error(errors.join('; '));
        return { seen, afterFinal, end: el.value };""",
    )
    prov = [
        v
        for v in got["seen"]
        if re.search(r"\[5\.\ds kw=2\]", v) and not re.search(r"\[2\d\.", v)
    ]
    assert len(prov) >= 4, got["seen"]
    assert re.fullmatch(r"Before\. \[2\d\.\ds kw=2\] After\.", got["afterFinal"]), got[
        "afterFinal"
    ]
    # At stop the 3 s pending piece showed first, then the 14 s stretch came back
    # as two halves that replaced the provisional pieces together.
    assert any(re.search(r"\[3\.[0-4]s kw=2\]", v) for v in got["seen"]), (
        "the pending piece showed first"
    )
    assert re.fullmatch(
        r"Before\. \[2\d\.\ds kw=2\] \[\d+\.\ds kw=2\] \[\d+\.\ds kw=2\] After\. typed",
        got["end"],
    ), got["end"]


def test_dictation_keeps_an_edit_inside_provisional_text_and_drops_the_final(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        const d = new m.Dictation({ prepare });
        await d.start({ el, key: null, current: () => null }, source);
        feed(tone(4.5), gap(0.5));
        await until(() => (el.value.includes('kw=')));
        el.value = el.value.replace('kw=2', 'EDITED');
        for (let k = 0; k < 3; k++) feed(tone(5), gap(0.5));
        await until(() => !(d.queue.length || d.workers.some((w) => w.job)));
        await sleep(100);
        await d.stop();
        await until(() => !(d.state !== 'idle'));
        return el.value;""",
    )
    assert got.startswith("[4.7s EDITED] [5.5s kw=2]"), got
    assert not re.search(r"\[2\d\.", got), "the final over the edited span was dropped"


def test_dictation_replaces_the_span_after_typing_before_it(dict_server, page):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        const d = new m.Dictation({ prepare });
        await d.start({ el, key: null, current: () => null }, source);
        feed(tone(4.5), gap(0.5));
        await until(() => (el.value.includes('kw=')));
        el.value = 'Typed first. ' + el.value;
        for (let k = 0; k < 3; k++) feed(tone(5), gap(0.5));
        await until(() => (/\\[2\\d\\.\\ds/.test(el.value)));
        await d.stop();
        await until(() => !(d.state !== 'idle'));
        return el.value;""",
    )
    assert re.fullmatch(r"Typed first\. \[2\d\.\ds kw=2\]", got), got


def test_dictation_keeps_provisional_text_when_the_final_cannot_be_transcribed(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        const errors = [];
        const failing = async () => ({ ...(await prepare()), keywords: ['FAIL'] });
        const d = new m.Dictation({ prepare: failing, onError: (e) => errors.push(e) });
        await d.start({ el, key: null, current: () => null }, source);
        for (let k = 0; k < 4; k++) feed(tone(5), gap(0.5));
        await until(() => errors.length > 0);
        await until(() => !d.queue.length && !d.workers.some((w) => w.job));
        await d.stop();
        await until(() => d.state === 'idle');
        return { value: el.value, errors };""",
    )
    assert re.fullmatch(r"(\[5\.\ds kw=1\] ){3}\[5\.\ds kw=1\]", got["value"]), got[
        "value"
    ]
    assert len(got["errors"]) == 1 and re.match(
        r"A piece of 2\d\.\d s could not be transcribed", got["errors"][0]
    ), got["errors"]


def test_dictation_goes_on_at_the_edit_when_a_deletion_covers_its_place(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        el.value = 'Before. After.'; el.setSelectionRange(7, 7);
        const d = new m.Dictation({ prepare });
        await d.start({ el, key: null, current: () => null }, source);
        feed(tone(4.5), gap(0.5));
        await until(() => el.value.includes('kw='));
        // A selection from inside "Before." to the end, deleted.
        el.value = 'Bef';
        feed(tone(5), gap(0.5));
        await until(() => el.value.includes('[5.'));
        const after = el.value;
        el.value = '';
        feed(tone(5), gap(0.5));
        await until(() => /\\[5\\.\\ds kw=2\\]$/.test(el.value) && el.value.length < 20);
        await d.stop();
        await until(() => d.state === 'idle');
        return { after, cleared: el.value };""",
    )
    assert got["after"] == "Bef [5.5s kw=2]", got["after"]
    assert got["cleared"] == "[5.5s kw=2]", got["cleared"]


def test_dictation_does_not_hold_provisional_text_behind_a_final_in_flight(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        const seen = [];
        el.addEventListener('input', () => seen.push(el.value));
        const d = new m.Dictation({ prepare });
        await d.start({ el, key: null, current: () => null }, source);
        // The final (400 ms in the stub) and a fifth piece (50 ms) go out together.
        for (let k = 0; k < 5; k++) feed(tone(5), gap(0.5));
        await until(() => /\\[2\\d\\.\\ds/.test(el.value) && (el.value.match(/kw=2/g) || []).length === 2);
        await d.stop();
        await until(() => d.state === 'idle');
        return seen;""",
    )
    fifth = next(
        i for i, v in enumerate(got) if len(re.findall(r"\[5\.\ds kw=2\]", v)) == 5
    )
    final = next(i for i, v in enumerate(got) if re.search(r"\[2\d\.\ds kw=2\]", v))
    assert fifth < final, got
    assert re.fullmatch(r"\[2\d\.\ds kw=2\] \[5\.5s kw=2\]", got[final]), got[final]


def test_dictation_picks_provisional_jobs_before_final_ones(dict_server, page):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """return [m.pick([{ final: true }, { final: true }, { final: false }]),
                m.pick([{ final: true }]), m.pick([{ final: false }, { final: true }])];""",
    )
    assert got == [2, 0, 0]


def test_dictation_puts_late_text_in_the_draft_the_textarea_no_longer_shows(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        let showing = 'aegis.draft.a';
        localStorage.setItem('aegis.draft.a', 'draft of a');
        const d = new m.Dictation({ prepare });
        await d.start({ el, key: 'aegis.draft.a', current: () => showing }, source);
        feed(tone(3));
        showing = 'aegis.draft.b'; el.value = 'b is shown';
        await d.stop();
        while (d.state !== 'idle') await sleep(20);
        return [el.value, localStorage.getItem('aegis.draft.a')];""",
    )
    assert got[0] == "b is shown"
    assert got[1].startswith("draft of a [3.0s kw=2]")


def test_dictation_downloads_the_model_once_and_boots_from_the_cache(dict_server, page):
    """#751: a phone downloaded the 17.8 MB model on every use, because its
    HTTP cache did not keep it. The files go to Cache Storage under their pin,
    once for both workers; a later boot fetches nothing, and an older pin's
    cache is dropped."""
    from aegis.dictation import pin_id

    fetched = []
    page.on("request", lambda r: "/dictation/" in r.url and fetched.append(r.url))
    page.goto(dict_server.url)
    page.evaluate("caches.open('dictation:/dictation/old/')")
    boot = """const d = new m.Dictation({ prepare });
        await d.boot((await prepare()).base);
        for (const w of d.workers) w.w.terminate();
        return await caches.keys();"""
    first = run_dictation(page, boot)
    assert sorted(u.rsplit("/", 1)[1] for u in fetched) == [
        "needle.js",
        "needle.wasm",
        "whistle.cact",
    ], "each file downloaded once, not once per worker"
    assert "dictation:/dictation/old/" not in first
    assert f"dictation:/dictation/{pin_id()}/" in first
    fetched.clear()
    for f in (Path(dict_server.env["AEGIS_DICTATION_DIR"]) / pin_id()).iterdir():
        f.unlink()  # the server has nothing left to give
    page.reload()
    run_dictation(page, boot)
    assert fetched == [], "the second use downloads nothing"


def test_dictation_says_why_when_the_browser_ends_the_capture(dict_server, page):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """const el = document.createElement('textarea'); document.body.append(el);
        const errors = [], states = [];
        const d = new m.Dictation({ prepare, onError: (e) => errors.push(e), onState: (s) => states.push(s) });
        await d.start({ el, key: null, current: () => null }, source);
        feed(tone(3));
        endCapture('track');
        await until(() => d.state === 'idle');
        const first = { errors: [...errors], text: el.value };
        await d.start({ el, key: null, current: () => null }, source);
        feed(tone(2));
        await d.stop('button');
        await until(() => d.state === 'idle');
        return { first, errors, states };""",
    )
    assert got["first"]["errors"] == [
        "Microphone stopped: the browser ended the microphone"
    ]
    assert "[3.0s" in got["first"]["text"], (
        "what was said before the track ended still lands"
    )
    assert len(got["errors"]) == 1, "a stop the person asked for says nothing"
    assert got["states"][-1] == "idle"


@pytest.fixture
def mic_page(tmp_path: Path):
    """A page whose microphone is Chromium's fake device playing 4 s of tone
    and 1 s of silence, on a loop, with the permission already granted."""
    import math
    import wave

    wav = tmp_path / "speech.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(
            b"".join(
                (int(9000 * math.sin(i / 5)) if i < 4 * 16000 else 0).to_bytes(
                    2, "little", signed=True
                )
                for i in range(5 * 16000)
            )
        )
    with browser_slot(), playwright.sync_playwright() as p:
        b = p.chromium.launch(
            args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={wav}",
            ]
        )
        ctx = b.new_context(
            viewport={"width": 1280, "height": 800}, permissions=["microphone"]
        )
        errors: list = []
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.errors = errors
        yield pg
        b.close()


def dictate_for(pg, mic: str, seconds: float, press=None) -> None:
    (press or (lambda: pg.click(mic)))()
    pg.wait_for_selector(f"{mic}[data-state=listening]", timeout=10000)
    pg.wait_for_timeout(int(seconds * 1000))


def test_the_mic_button_inserts_dictated_text_and_sends_nothing(dict_server, mic_page):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg)
    pg.fill("#input", "Look at")
    dictate_for(pg, "#mic", 2.5)
    pg.click("#mic")
    pg.wait_for_selector("#mic[data-state=idle]", timeout=10000)
    v = pg.input_value("#input")
    assert re.fullmatch(r"Look at \[\d\.\ds kw=\d+\]", v), v
    assert pg.locator(".row.sys .body", has_text="done in").count() == 0
    assert pg.errors == []


def test_enter_while_dictating_sends_what_was_said(dict_server, mic_page):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg)
    dictate_for(pg, "#mic", 2.5)
    pg.press("#input", "Enter")
    turns_done(pg, 1)
    assert pg.get_attribute("#mic", "data-state") == "idle"
    assert pg.input_value("#input") == ""
    assert pg.locator(".row", has_text="kw=").count() >= 1, "the dictated text was sent"
    # The agent read the note (#579); the person's row shows a mark instead.
    row = pg.locator(".row.user", has_text="kw=")
    assert row.locator(".dictated").count() == 1
    assert "dictated by voice" not in row.inner_text()
    pg.fill("#input", "typed")
    pg.press("#input", "Enter")
    turns_done(pg, 2)
    assert pg.locator(".row.user", has_text="typed").locator(".dictated").count() == 0


def test_alt_m_dictates_and_a_tab_switch_sends_late_text_to_its_own_draft(
    dict_server, mic_page
):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(pg)
    spawn(pg)
    pg.click(f"#tablist .tab[data-id='{a}']")
    pg.wait_for_function("(a) => location.hash === `#s=${a}`", arg=a)
    pg.focus("#input")
    dictate_for(pg, "#mic", 2.5, press=lambda: pg.keyboard.press("Alt+KeyM"))
    pg.click(f"#tablist .tab:not([data-id='{a}'])")
    pg.wait_for_selector("#mic[data-state=idle]", timeout=10000)
    assert "kw=" not in pg.input_value("#input")
    draft = pg.evaluate("(a) => localStorage.getItem(`aegis.draft.${a}`) || ''", a)
    assert "kw=" in draft
    pg.click(f"#tablist .tab[data-id='{a}']")
    pg.wait_for_function("() => document.getElementById('input').value.includes('kw=')")
    assert pg.errors == []


def test_the_new_tab_box_dictates_too(dict_server, mic_page):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    dictate_for(pg, "#sp-mic", 2.5)
    pg.click("#sp-mic")
    pg.wait_for_selector("#sp-mic[data-state=idle]", timeout=10000)
    assert "kw=" in pg.input_value("#sp-text")
    assert pg.get_attribute("#mic", "data-state") == "idle"
    pg.click("#sp-go")
    turns_done(pg, 1)
    assert pg.locator(".row.user", has_text="kw=").locator(".dictated").count() == 1
    assert pg.errors == []


def test_the_mic_is_disabled_without_a_microphone_api(dict_server, page):
    page.add_init_script(
        "Object.defineProperty(Navigator.prototype, 'mediaDevices', { get: () => undefined })"
    )
    page.goto(dict_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    assert page.locator("#mic").is_disabled()
    assert "https" in page.get_attribute("#mic", "title")
    page.focus("#input")
    page.keyboard.press("Alt+KeyM")
    assert page.get_attribute("#mic", "data-state") == "idle"


def test_a_model_that_cannot_be_had_says_so_and_stops(
    tmp_path, fake_claude, fake_opencode, mic_page
):
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("a file where the cache directory goes")
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["AEGIS_DICTATION_DIR"] = str(blocked)
    s.start()
    try:
        pg = mic_page
        pg.goto(s.url)
        pg.wait_for_selector("#a2[data-view=fleet]")
        spawn(pg)
        pg.click("#mic")
        pg.wait_for_selector(".toast.error .msg >> text=Dictation model unavailable")
        pg.wait_for_selector("#mic[data-state=idle]")
        assert pg.input_value("#input") == ""
    finally:
        s.stop()


# LibriSpeech test-clean (CC BY 4.0), row 1 of the openslr/librispeech_asr split.
LIBRISPEECH_REF = (
    "THE ENGLISH FORWARDED TO THE FRENCH BASKETS OF FLOWERS OF WHICH THEY HAD MADE"
    " A PLENTIFUL PROVISION TO GREET THE ARRIVAL OF THE YOUNG PRINCESS THE FRENCH IN"
    " RETURN INVITED THE ENGLISH TO A SUPPER WHICH WAS TO BE GIVEN THE NEXT DAY"
)


def word_error_rate(ref: str, hyp: str) -> float:
    def words(s: str) -> list[str]:
        return re.sub(r"[^\w\s]", " ", s.lower()).split()

    r, h = words(ref), words(hyp)
    prev = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        cur = [i]
        for j in range(1, len(h) + 1):
            cur.append(
                min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r[i - 1] != h[j - 1]))
            )
        prev = cur
    return prev[-1] / len(r)


@pytest.mark.live
@pytest.mark.parametrize("mode", ["dictation", "realtime"])
def test_live_dictation_transcribes_a_librispeech_clip(
    tmp_path, fake_claude, fake_opencode, mode
):
    """The real model, downloaded through the server from Hugging Face into the
    real cache (so a second run downloads nothing), and the clip played into
    Chromium's fake microphone in real time. Its 14.2 s go out as a split tail."""
    clip = (
        Path(__file__).parent
        / "fixtures"
        / "dictation"
        / "librispeech-test-clean-row1.wav"
    )
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["AEGIS_DICTATION_DIR"] = str(cache / "aegis" / "dictation")
    s.start()
    try:
        with browser_slot(), playwright.sync_playwright() as p:
            b = p.chromium.launch(
                args=[
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    f"--use-file-for-fake-audio-capture={clip}%noloop",
                ]
            )
            pg = b.new_context(permissions=["microphone"]).new_page()
            pg.goto(s.url)
            pg.wait_for_selector("#a2[data-view=fleet]")
            spawn(pg)
            if mode == "realtime":
                press_mic(pg)
                move_to_target(pg, "realtime")
                pg.mouse.up()
                pg.wait_for_selector("#realtime-status:not([hidden])")
                pg.wait_for_timeout(15500)
                pg.click("#realtime-stop")
                pg.wait_for_selector(".row.voice-ended", timeout=300_000)
                text = pg.locator(".voice-text").inner_text()
            else:
                pg.click("#mic")
                pg.wait_for_timeout(15500)
                pg.click("#mic")
                pg.wait_for_selector("#mic[data-state=idle]", timeout=300_000)
                text = pg.input_value("#input")
            b.close()
    finally:
        s.stop()
    wer = word_error_rate(LIBRISPEECH_REF, text)
    print(f"live dictation WER {wer:.1%}: {text}")
    assert wer < 0.15, text


def test_pasting_the_token_signs_this_browser_in_and_it_stays(server, browser):
    errors: list = []
    page = new_page(browser, errors)
    bare = server.url.split("?")[0]
    page.goto(bare)
    page.wait_for_selector("#login", state="visible")
    page.fill("#login-token", "wrong")
    page.press("#login-token", "Enter")
    page.wait_for_function("document.getElementById('login-error').textContent !== ''")
    errors.clear()  # Chrome logs the refused login's 401; it is the one expected
    token = server.url.split("token=")[1]
    page.fill("#login-token", token)
    page.press("#login-token", "Enter")
    page.wait_for_selector("#a2[data-view=fleet]")
    page.reload()
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.evaluate("document.cookie") == "", "HttpOnly: no script sees it"
    # Opened from another site, as a link in a chat app would.
    page.goto(f"data:text/html,<a id=go href='{bare}'>aegis</a>")
    page.click("#go")
    page.wait_for_selector("#a2[data-view=fleet]")
    assert errors == []


def test_two_servers_on_one_host_keep_their_own_sign_in(
    server, browser, tmp_path, fake_claude
):
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / ".aegis.yaml").write_text(CONFIG)
    other = Server(tmp_path / "other", fake_claude).start()
    try:
        errors: list = []
        page = new_page(browser, errors)
        page.goto(server.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        page.goto(other.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        page.goto(server.url.split("?")[0])
        page.wait_for_selector("#a2[data-view=fleet]")
        assert errors == []
    finally:
        other.stop()


def test_a_rotated_token_shows_the_login_instead_of_retrying(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    server.stop()
    (server.root / ".aegis" / "state" / "token").unlink()
    server.start()
    page.wait_for_selector("#login", state="visible", timeout=15000)


# -- links: alpha shows and drives beta's sessions (links.py) ---------------------
def beta_session(linked, browser, prompt: str = "from beta") -> str:
    """A session started on beta from beta's own page; its log id."""
    errors: list = []
    pg = new_page(browser, errors)
    pg.goto(linked.beta.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg, prompt)
    pg.close()
    return lid


def test_a_linked_session_closed_during_a_recap_leaves_no_tab_behind(
    tmp_path, fake_claude, fake_opencode, browser, page
):
    pair = Linked(tmp_path, fake_claude, fake_opencode)
    (pair.beta.root / ".aegis.yaml").write_text(CONFIG + "recap: {agent: opus}\n")
    # The one-shot answers nothing usable, and is paid, a while after the close.
    pair.beta.env |= {"FAKE_CLAUDE_ONESHOT": "empty", "FAKE_CLAUDE_ONESHOT_SLEEP": "2"}
    pair.start()
    try:
        lid = beta_session(pair, browser)
        page.goto(pair.alpha.url)
        tab = f"#tablist .tab[data-id='beta/{lid}']"
        page.click(tab)
        page.wait_for_selector("#nav-recap")
        page.click("#nav-recap")
        close_session(page)
        page.wait_for_selector(tab, state="detached", timeout=8000)
        page.wait_for_timeout(3000)  # the one-shot ends and its card change is out
        assert page.locator(tab).count() == 0
    finally:
        pair.stop()


def test_a_linked_servers_sessions_show_under_its_band(linked, browser, page):
    lid = beta_session(linked, browser)
    page.goto(linked.alpha.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    box = "#remotes .remote[data-server=beta]"
    page.wait_for_selector(f"{box} .card[data-id='beta/{lid}']")
    assert page.inner_text(f"{box} .band-server") == "beta"
    assert "linked" in page.inner_text(f"{box} .band-link")
    assert page.locator("#cards .card").count() == 0  # alpha holds none itself
    # The Gorgoneion marks this server's band only, not a copy per link (#348).
    assert page.locator("#band svg.gorgon").count() == 1
    assert page.locator(f"{box} svg.gorgon").count() == 0
    tab = page.locator(f"#tablist .tab[data-id='beta/{lid}']")
    assert tab.locator(".where").inner_text() == "beta"
    assert not page.errors


def test_a_remote_tab_takes_prompts_and_the_far_store_has_them(linked, browser, page):
    lid = beta_session(linked, browser)
    page.goto(linked.alpha.url)
    page.click(f"#tablist .tab[data-id='beta/{lid}']")
    page.wait_for_selector("#a2[data-view=session]")
    assert page.evaluate("location.hash") == f"#s=beta/{lid}"
    turns_done(page, 1)  # the first turn, folded on beta, drawn on alpha
    page.fill("#input", "hello across")
    page.press("#input", "Enter")
    turns_done(page, 2)
    store = linked.beta.root / ".aegis" / "state" / "transcripts" / f"{lid}.jsonl"
    assert "hello across" in store.read_text()
    assert not (
        linked.alpha.root / ".aegis" / "state" / "transcripts" / f"{lid}.jsonl"
    ).exists()
    page.reload()  # the hash names a far session: it must come back, not bounce to the Fleet
    page.wait_for_selector("#a2[data-view=session]")
    assert page.evaluate("location.hash") == f"#s=beta/{lid}"
    assert not page.errors


def test_a_dropped_link_greys_the_far_server_and_comes_back(linked, browser, page):
    lid = beta_session(linked, browser)
    page.goto(linked.alpha.url)
    box = "#remotes .remote[data-server=beta]"
    page.wait_for_selector(f"{box} .card[data-id='beta/{lid}']")
    linked.beta.stop()
    page.wait_for_selector(f"{box} .band.off")
    page.wait_for_selector(f"{box} .card.off")
    assert "offline since" in page.inner_text(f"{box} .band-link")
    page.click(f"{box} .card")
    page.wait_for_selector("#a2[data-view=session]")
    assert page.is_disabled("#input")
    linked.beta.start()
    page.wait_for_selector("#input:not([disabled])", timeout=20000)
    page.fill("#input", "after the drop")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.click("#tab-fleet")
    page.wait_for_selector(f"{box} .card:not(.off)")
    assert not [e for e in page.errors if "server_offline" not in e]


def test_spawn_on_a_linked_server_from_the_new_tab(linked, page):
    page.goto(linked.alpha.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.click("#tab-add")
    page.wait_for_selector("#sp-server:not([hidden])")
    pick(page, "#sp-server", "beta")
    page.wait_for_function(
        "document.querySelector('#sp-agent').value === 'opus'"
        " && document.querySelector('#sp-cwd').value.includes('beta')"
    )
    page.fill("#sp-text", "born on beta")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    key = page.evaluate("location.hash.slice(3)")
    assert key.startswith("beta/")
    turns_done(page, 1)
    store = linked.beta.root / ".aegis" / "state" / "transcripts" / f"{key[5:]}.jsonl"
    assert "born on beta" in store.read_text()
    page.wait_for_selector(f"#tablist .tab[data-id='{key}'] .where")
    assert not page.errors


def test_settings_shows_a_link_on_both_servers(
    tmp_path: Path, fake_claude: str, fake_opencode: str, page
):
    """A link is linked on the server that holds it, with no trust box and an
    exit button, and the far server lists it under the servers that link it,
    at desktop and phone width."""
    pair = Linked(tmp_path, fake_claude, fake_opencode).start()
    try:
        open_settings(page, pair.alpha.url)
        page.wait_for_function(
            "document.querySelector('#set-servers .link-beta')"
            "?.textContent.includes('Exit here')",
            timeout=10000,
        )
        assert page.locator("#set-link-trusted").count() == 0
        assert "trust" not in page.inner_text("#set-servers").lower()
        open_settings(page, pair.beta.url)
        page.wait_for_selector("#set-servers .set-incoming.link-alpha", timeout=10000)
        row = page.inner_text("#set-servers .set-incoming.link-alpha")
        assert "links here" in row and "linked" in row
        page.set_viewport_size({"width": 390, "height": 844})
        wide = page.evaluate(
            "[...document.querySelectorAll('#set-servers *')]"
            ".filter(e => e.getBoundingClientRect().right > 391).length"
        )
        assert wide == 0
        assert page.errors == []
    finally:
        pair.stop()


def test_a_far_server_shows_and_drives_the_near_servers_sessions(
    tmp_path: Path, fake_claude: str, fake_opencode: str, browser, page
):
    """Over a link the far server's page shows the near server's
    sessions under its band and drives them (#969), at desktop and phone width."""
    pair = Linked(tmp_path, fake_claude, fake_opencode).start()
    try:
        errors: list = []
        pg = new_page(browser, errors)
        pg.goto(pair.alpha.url)
        pg.wait_for_selector("#a2[data-view=fleet]")
        lid = spawn(pg, "from alpha")
        pg.close()
        page.goto(pair.beta.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        box = "#remotes .remote[data-server=alpha]"
        page.wait_for_selector(f"{box} .card[data-id='alpha/{lid}']", timeout=10000)
        assert page.inner_text(f"{box} .band-server") == "alpha"
        shots = os.environ.get("AEGIS_SHOTS")
        if shots:
            page.screenshot(path=f"{shots}/fleet-desktop.png")
        page.click(f"#tablist .tab[data-id='alpha/{lid}']")
        page.wait_for_selector("#a2[data-view=session]")
        turns_done(page, 1)
        page.fill("#input", "hello from beta")
        page.press("#input", "Enter")
        turns_done(page, 2)
        store = pair.alpha.root / ".aegis" / "state" / "transcripts" / f"{lid}.jsonl"
        assert "hello from beta" in store.read_text()
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(pair.beta.url)
        page.wait_for_selector(f"{box} .card[data-id='alpha/{lid}']", timeout=10000)
        if shots:
            page.screenshot(path=f"{shots}/fleet-phone.png", full_page=True)
        # Settings lists alpha under the servers that link here, not as a link.
        open_settings(page, pair.beta.url)
        page.wait_for_selector("#set-servers .set-incoming.link-alpha", timeout=10000)
        assert page.locator("#set-servers .set-link:not(.set-incoming)").count() == 0
        assert page.errors == [] and errors == []
    finally:
        pair.stop()


def test_settings_lists_the_link_and_edits_the_far_config(linked, page):
    page.goto(linked.alpha.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.click("#settings-btn")
    page.wait_for_selector("#set-servers .link-beta")
    assert "linked" in page.inner_text("#set-servers .link-beta")
    assert "alpha" in page.inner_text("#set-path")
    page.click("#set-srvpick button[data-server=beta]")
    page.wait_for_function(
        "document.querySelector('#set-path')?.textContent.includes('beta')"
    )
    page.click("#set-srvpick button[data-server='']")
    page.wait_for_function(
        "document.querySelector('#set-path')?.textContent.includes('alpha')"
    )
    assert not page.errors


def test_a_far_file_card_links_only_through_via(linked, browser, page):
    f = linked.beta.root / "report.html"
    f.write_text("<h1>from beta</h1>")
    lid = beta_session(
        linked, browser, f"/mcp file_send {json.dumps({'paths': [str(f)]})}"
    )
    page.goto(linked.alpha.url)
    page.click(f"#tablist .tab[data-id='beta/{lid}']")
    page.wait_for_selector(".fcard .fbar .dl")
    dl = page.get_attribute(".fcard .dl", "href")
    assert dl.startswith("/via/beta/files/") and dl.endswith(
        "/report.html?download=1"
    ), dl
    assert page.get_attribute(".fcard .open", "href") == dl.removesuffix("?download=1")
    assert page.get_attribute(".fcard iframe", "sandbox") == "allow-scripts"
    assert page.locator(".fcard .native").count() == 0
    got = page.request.get(f"http://127.0.0.1:{linked.alpha.port}{dl}")
    assert got.status == 200 and "attachment" in got.headers["content-disposition"]
    assert not page.errors


def test_a_kept_tab_draws_its_cards_with_its_own_servers_file_base(
    linked, browser, page
):
    """Back to a tab kept from earlier, its rows are drawn again at once: with
    its own server's file base, not the tab just left's (#425)."""
    far = linked.beta.root / "far.html"
    far.write_text("<h1>from beta</h1>")
    blid = beta_session(
        linked, browser, f"/mcp file_send {json.dumps({'paths': [str(far)]})}"
    )
    near = linked.alpha.root / "near.html"
    near.write_text("<h1>from alpha</h1>")
    page.goto(linked.alpha.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    alid = spawn(page, f"/mcp file_send {json.dumps({'paths': [str(near)]})}")

    def href(name):
        sel = f".fcard:has(.fn:text-is('{name}')) .open"
        page.wait_for_selector(sel)
        return page.get_attribute(sel, "href")

    assert href("near.html").startswith("/files/")
    page.click(f"#tablist .tab[data-id='beta/{blid}']")
    assert href("far.html").startswith("/via/beta/files/")
    page.click(f"#tablist .tab[data-id='{alid}']")  # kept: restored, not fetched
    assert href("near.html").startswith("/files/")
    page.click(f"#tablist .tab[data-id='beta/{blid}']")
    assert href("far.html").startswith("/via/beta/files/")
    assert not page.errors


def test_the_archive_filters_by_server_and_names_one_that_is_down(
    linked, browser, page
):
    errors: list = []
    pg = new_page(browser, errors)
    pg.goto(linked.beta.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg, "to be archived on beta")
    close_session(pg)
    pg.close()
    page.goto(linked.alpha.url)
    page.wait_for_selector(f"#arch-list tr[data-id='beta/{lid}'] .where >> text=beta")
    page.wait_for_selector("#arch-servers button[data-server=beta] >> text=1")
    page.click("#arch-servers button[data-server=beta]")
    page.wait_for_selector("#arch-servers button.on[data-server=beta]")
    assert page.locator("#arch-list tr[data-id]").count() == 1
    linked.beta.stop()
    page.wait_for_selector("#arch-servers .off >> text=beta offline", timeout=20000)


def test_plan_times_add_the_running_clock_and_extrapolate_the_pace(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    got = page.evaluate(
        """async () => {
          const { dur, planTimes } = await import('/static/js/plantime.js');
          const plan = [
            { text: "a", state: "done", work_s: 300 },
            { text: "b", state: "doing", work_s: 60 },
            { text: "c", state: "pending", work_s: 0 },
          ];
          const at = 10000;
          const clock = (running) => ({ work_s: 400, idle_s: 50, at, running });
          const work = planTimes({ plan, plan_clock: clock("work") }, at + 120);
          const idle = planTimes({ plan, plan_clock: clock("idle") }, at + 120);
          const skew = planTimes({ plan, plan_clock: clock("work") }, at - 30);
          const none = planTimes(
            { plan: [{ text: "a", state: "doing" }], plan_clock: { work_s: 0, idle_s: 0, at, running: "work" } },
            at + 10,
          );
          return {
            durs: [dur(0), dur(59), dur(60), dur(359), dur(3600), dur(4320)],
            work, idle, skew, none,
            old: planTimes({ plan }),
          };
        }"""
    )
    assert got["durs"] == ["<1m", "<1m", "1m", "5m", "1h0m", "1h12m"]
    # Working: 120 s more on the plan and on "b". Pace 520/1 = 520 s; 2 not done;
    # minus b's 180 s: 860 s left.
    assert got["work"] == {"work": 520, "idle": 50, "items": [300, 180, 0], "left": 860}
    # Idle: the work clock stands still, so the ETA does not move: 400 × 2 − 60.
    assert got["idle"] == {"work": 400, "idle": 170, "items": [300, 60, 0], "left": 740}
    # The browser's clock behind the server's: nothing negative.
    assert got["skew"] == {"work": 400, "idle": 50, "items": [300, 60, 0], "left": 740}
    assert got["none"]["left"] is None and got["none"]["items"] == [10]
    assert got["old"] is None
    assert page.errors == []


def test_the_card_shows_the_plan_bar_count_eta_and_the_current_items_time(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    plan = [
        {"text": "read", "state": "done"},
        {"text": "fix", "state": "doing"},
        {"text": "ship", "state": "pending"},
    ]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.click("#tab-fleet")
    card = f"#cards .card[data-id='{sid}']"
    page.wait_for_selector(f"{card} .ft .prog .pbar")
    classes = page.eval_on_selector_all(
        f"{card} .pbar i", "is => is.map(i => i.className)"
    )
    assert classes == ["done", "doing", ""]
    text = "e => e.textContent"  # inner_text would trim the leading space
    assert page.eval_on_selector(f"{card} .ft .prog .pt", text) == "1/3 · ~<1m"
    assert page.eval_on_selector(f"{card} .pl .now .t", text) == " · <1m"
    # Not working: the doing segment holds still.
    anim = "i => getComputedStyle(i).animationName"
    assert page.eval_on_selector(f"{card} .pbar i.doing", anim) == "none"
    assert page.errors == []


def test_a_card_from_before_plan_times_draws_the_bar_without_times(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    got = page.evaluate(
        """async () => {
          const { tickPlan } = await import('/static/js/fleet.js');
          const c = document.createElement('div');
          c.innerHTML = '<div class="pl"><div class="now"><span class="t"></span></div></div>'
            + '<div class="ft"><span class="prog"><span class="pt"></span></span></div>';
          tickPlan(c, {
            plan: [{ text: 'a', state: 'done' }, { text: 'b', state: 'doing' }],
            plan_done: 1,
            plan_total: 2,
          });
          return [c.querySelector('.pt').textContent, c.querySelector('.t').textContent];
        }"""
    )
    assert got == ["1/2", ""]
    assert page.errors == []


def test_the_sidebar_shows_plan_totals_and_each_items_time(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    plan = [
        {"text": "read", "state": "done"},
        {"text": "fix", "state": "doing"},
        {"text": "ship", "state": "pending"},
    ]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_selector("#s-plan-sec:not([hidden]) >> text=ship")
    head = page.inner_text("#s-plan-h")
    assert head == "Plan 1/3 · <1m work · <1m idle · ~<1m left"
    cells = page.eval_on_selector_all(
        "#s-plan > div .t", "ts => ts.map(t => t.textContent)"
    )
    assert cells == ["<1m", "<1m", ""]
    assert page.errors == []


def test_the_doing_spinner_turns_only_while_the_agent_works(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    plan = [{"text": "read", "state": "done"}, {"text": "fix", "state": "doing"}]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    spin = "#s-plan > div.doing svg.ic"
    anim = "m => getComputedStyle(m).animationName"
    page.wait_for_selector(spin)
    assert page.eval_on_selector(spin, anim) == "none"
    page.fill("#input", "/busy 3")
    page.press("#input", "Enter")
    page.wait_for_selector("#s-plan.live")
    assert page.eval_on_selector(spin, anim) == "a2spin"
    turns_done(page, 3)
    page.wait_for_selector("#s-plan:not(.live)")
    assert page.eval_on_selector(spin, anim) == "none"
    assert page.errors == []


def test_a_finished_plan_has_no_eta_and_a_stopped_clock_adds_nothing(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    got = page.evaluate(
        """async () => {
          const { planTimes } = await import('/static/js/plantime.js');
          const plan = [{ text: "a", state: "done", work_s: 300 }];
          const plan_clock = { work_s: 300, idle_s: 20, at: 10000, running: "" };
          return planTimes({ plan, plan_clock }, 99999);
        }"""
    )
    assert got == {"work": 300, "idle": 20, "items": [300], "left": None}
    assert page.errors == []


def test_the_sidebar_spinner_is_not_redrawn_when_the_session_publishes(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    plan = [{"text": "read", "state": "done"}, {"text": "fix", "state": "doing"}]
    page.fill("#input", f"/mcp plan_update {json.dumps({'items': plan})}")
    page.press("#input", "Enter")
    turns_done(page, 2)
    spin = "#s-plan > div.doing svg.ic"
    page.wait_for_selector(spin)
    page.eval_on_selector(spin, "m => { m.dataset.tag = 'kept'; }")
    page.fill("#input", "/busy 1")
    page.press("#input", "Enter")
    turns_done(page, 3)  # status, activity and cost all published meanwhile
    assert page.eval_on_selector(spin, "m => m.dataset.tag || ''") == "kept"


def run_lines(pg) -> list[str]:
    return pg.evaluate(
        "[...document.querySelectorAll('#entries .runline .rs')].map(s => s.textContent)"
    )


def test_the_fold_levels_fold_the_work_then_all_but_the_messages(server, page):
    (server.root / "notes.md").write_text("# Notes\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/bash Count the files => 3")
    page.fill("#input", "/fail")
    page.press("#input", "Enter")
    turns_done(page, 2)
    first, second = row_ids(page, ".tool")
    # spawned, the init line, then the first turn's "done in", right after its tool
    note = row_ids(page, ".sys")[2]
    assert run_lines(page) == []

    page.click("#nav-fold")
    assert page.get_attribute("#nav-fold", "data-level") == "1"
    # A run draws one line on its first row; what was said stays as it was.
    assert run_lines(page) == [
        "1 tool call · Bash · 1 note",
        "1 tool call · Bash · 1 failed",
    ]
    for tid in (first, second):
        assert page.is_visible(f'.row[data-id="{tid}"] .runline')
        assert not page.is_visible(f'.row[data-id="{tid}"] .body')
    assert not page.is_visible(f'.row[data-id="{note}"]')
    assert page.is_visible(".row.prose")
    assert page.locator(".row.user").count() == 2
    assert all(page.is_visible(f'.row[data-id="{u}"]') for u in row_ids(page, ".user"))

    # Clicking the line opens that run alone, and clicking it again folds it.
    page.click(f'.row[data-id="{first}"] .runline')
    assert page.is_visible(f'.row[data-id="{first}"] .body')
    assert page.is_visible(f'.row[data-id="{note}"]')
    assert not page.is_visible(f'.row[data-id="{second}"] .body')
    page.click(f'.row[data-id="{first}"] .runline')
    assert not page.is_visible(f'.row[data-id="{note}"]')

    # j/k walk what is shown, and Enter on a line opens its run.
    rows = row_ids(page)
    page.keyboard.press("Alt+,")
    page.keyboard.press("G")
    assert selected(page) == rows[-1]
    walk = (
        ("k", row_ids(page, ".prose")[0]),
        ("k", second),
        ("k", row_ids(page, ".user")[1]),
        ("k", first),  # past the hidden note
        ("j", row_ids(page, ".user")[1]),  # and past it going down
        ("k", first),
    )
    for key, want in walk:
        page.keyboard.press(key)
        assert selected(page) == want, key
    page.keyboard.press("Enter")
    assert page.is_visible(f'.row[data-id="{note}"]')
    page.keyboard.press("j")
    assert selected(page) == note

    # z goes on to level 2, where only the messages stay, and what the agent
    # showed: a sent file never folds, so its call's run ends before it.
    page.keyboard.press("z")
    assert page.get_attribute("#nav-fold", "data-level") == "2"
    page.fill("#input", '/mcp file_send {"paths": ["notes.md"]}')
    page.press("#input", "Enter")
    turns_done(page, 3)
    page.wait_for_selector(".row.file", state="attached")
    assert page.is_visible(".row.file")
    assert run_lines(page)[-1] == "1 tool call · file_send"
    assert page.is_visible(".row.prose")
    assert page.locator(".row.user:visible").count() == 3

    # Then everything is shown; Alt+Z from the message box goes back to level
    # 1, where the file stays; the level survives a reload.
    page.keyboard.press("Alt+,")
    page.keyboard.press("z")
    assert page.get_attribute("#nav-fold", "data-level") == "0"
    assert run_lines(page) == []
    assert page.is_visible(f'.row[data-id="{second}"] .body')
    page.focus("#input")
    page.keyboard.press("Alt+z")
    assert page.input_value("#input") == ""
    assert page.get_attribute("#nav-fold", "data-level") == "1"
    assert page.is_visible(".row.file")
    assert run_lines(page)[-1] == "1 tool call · file_send"
    page.reload()
    page.wait_for_selector(f'.row[data-id="{second}"] .runline')
    assert page.get_attribute("#nav-fold", "data-level") == "1"
    assert page.errors == []


def test_the_prose_view_counts_what_each_run_holds_and_mounts_as_you_scroll_up(
    replay_server, page
):
    page.goto(replay_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate("localStorage.setItem('aegis.foldLevel', '1')")
    spawn(page)
    page.fill("#input", "replay")
    page.press("#input", "Enter")
    page.wait_for_function(
        "document.getElementById('s-status').textContent.trim() === 'done'",
        timeout=60_000,
    )
    page.reload()
    page.wait_for_function("window.__a2snapshot && window.__a2snapshot.painted")
    total = page.evaluate("window.__a2snapshot.count")
    # Scrolling up mounts pages until every entry is a row, even though most
    # of each page is hidden.
    for _ in range(50):
        if page.locator(ROWS).count() >= total:
            break
        page.evaluate("document.getElementById('tr').scrollTop = 0")
        page.wait_for_timeout(50)
    assert page.locator(ROWS).count() == total
    # Every line counts exactly the rows its run holds: the line's row and the
    # hidden rows after it, up to the next row shown.
    runs = page.evaluate(
        """[...document.querySelectorAll('#entries > .row[data-fold=head]')].map(h => {
             let n = 1, r = h.nextElementSibling;
             while (r && r.dataset.fold === 'in') { n++; r = r.nextElementSibling; }
             return [h.querySelector('.runline .rs').textContent, n];
           })"""
    )
    assert len(runs) > 20
    for text, n in runs:
        counted = sum(
            int(m) for m in re.findall(r"(\d+) (?:tool calls?|thoughts?|notes?)", text)
        )
        assert counted == n, (text, n)
    shown = page.evaluate(
        "[...document.querySelectorAll('#entries > .row')].filter(r => r.offsetParent).length"
    )
    # Each run is one row on screen.
    assert shown == total - sum(n - 1 for _, n in runs)
    assert page.errors == []


def test_the_smoke_script_spawns_a_session_and_reads_its_question(server):
    """scripts/smoke.py creates the tour's session over the websocket, as a
    browser does, and `read --asked` waits on aegis's own turn_end record.
    The prompt names turn_end too, so a check that greps the transcript for the
    word passes before the agent has asked anything."""
    script = Path(__file__).parents[1] / "scripts" / "smoke.py"
    prompt = server.root / "tour.md"
    prompt.write_text(
        '/mcp turn_end {"attention": "needs_you", "line": "Does it work?"}'
    )
    out = subprocess.run(
        [
            sys.executable,
            str(script),
            "spawn",
            "--port",
            str(server.port),
            "--root",
            str(server.root),
            "--prompt-file",
            str(prompt),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    log_id = json.loads(out.stdout)["log_id"]
    transcript = server.root / ".aegis" / "state" / "transcripts" / f"{log_id}.jsonl"
    asked = [sys.executable, str(script), "read", "--asked", str(transcript)]
    deadline = time.monotonic() + 15
    while subprocess.run(asked).returncode != 0:
        assert time.monotonic() < deadline, "the agent never asked"
        time.sleep(0.2)
    text = subprocess.run(
        [sys.executable, str(script), "read", str(transcript)],
        capture_output=True,
        text=True,
    ).stdout
    assert "### PERSON: /mcp turn_end" in text
    assert "[turn_end needs_you] Does it work?" in text


def test_the_journal_lists_a_turn_and_opens_its_transcript_at_it(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    f = tmp_path / "notes.md"
    spawn(page, f"/write {f} => hi")
    page.keyboard.press("Alt+KeyL")
    page.wait_for_selector("#a2[data-view=journal]")
    row = page.locator(".journal .jrow", has_text="notes.md").first
    row.wait_for()
    # Each entry's mark and the box's glass are the sprite's, not characters (#296).
    marks = page.eval_on_selector_all(
        ".journal .jent .g",
        "gs => gs.map(g => g.querySelector('use')?.getAttribute('href'))",
    )
    assert None not in marks and {"#g-prompt", "#g-window"} <= set(marks), marks
    assert page.evaluate(f"{marks}.every(h => document.querySelector(h))")
    assert page.locator(".journal .jsearch svg.ic").count() == 1
    text = page.inner_text(".journal")
    assert [c for c in GLYPH_CHARS + "◆⇡○✓" if c in text] == []
    row.click()
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_selector(".row.sel")
    assert page.errors == []


def write_many(pg, root: Path, n: int) -> None:
    """One session, n turns, each of which writes its own file."""
    spawn(pg, f"/write {root}/w0.md => 0")
    for i in range(1, n):
        pg.fill("#input", f"/write {root}/w{i}.md => {i}")
        pg.press("#input", "Enter")
        # The transcript mounts a window of rows, so count nothing: wait for
        # a finished turn after this turn's message.
        pg.wait_for_function(
            "f => { const r = [...document.querySelectorAll('.row')];"
            " const at = r.findIndex(x => x.classList.contains('user') && x.textContent.includes(f));"
            " return at >= 0 && r.slice(at).some(x => /done in/.test(x.textContent)); }",
            arg=f"w{i}.md",
        )


JROWS = "[...document.querySelectorAll('.journal .jrow .x')].map(x => x.textContent)"


def test_the_journal_pages_once_when_show_more_is_pressed_twice(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    write_many(page, tmp_path, 105)
    page.keyboard.press("Alt+KeyL")
    page.wait_for_selector(".journal .jrow")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 50")
    page.evaluate(
        "() => { const b = document.querySelector('#journal .btn'); b.click(); b.click(); }"
    )
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length >= 100")
    page.wait_for_timeout(500)
    rows = page.evaluate(JROWS)
    assert len(rows) == 100, len(rows)
    assert len(set(rows)) == len(rows), "a page was appended twice"
    assert page.errors == []


def test_the_journal_keeps_its_length_and_focus_when_an_entry_lands(
    server, browser, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    write_many(page, tmp_path, 105)
    page.keyboard.press("Alt+KeyL")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 50")
    page.click("#journal .btn")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 100")
    focused = page.evaluate(
        "() => { const r = document.querySelectorAll('.journal .jrow')[20]; r.focus(); return r.dataset.id; }"
    )
    assert focused
    other_errors: list = []
    other = new_page(browser, other_errors)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    spawn(other, f"/write {tmp_path}/later.md => x")
    page.wait_for_function(
        "() => [...document.querySelectorAll('.journal .jrow .x')].some(x => x.textContent.includes('later.md'))"
    )
    assert page.locator(".journal .jrow").count() >= 100
    assert page.evaluate("document.activeElement.dataset.id") == focused
    assert page.errors == [] and other_errors == []
    other.close()


def test_the_sidebar_journal_row_counts_today_and_its_card_lists_entries(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    f = tmp_path / "side.md"
    spawn(page, f"/write {f} => hi")
    turns_done(page, 1)
    # The spawn lands first; the turn's entry arrives as a journal patch and
    # the row refetches without a reload.
    page.wait_for_function(
        "document.querySelector('#s-journal-all').textContent.includes('side.md')"
    )
    page.wait_for_function(
        "/\\d+ entr/.test(document.querySelector('#s-journal').textContent)"
    )
    assert "side.md" in page.inner_text("#s-journal-peek")
    # Each peek row draws its glyph as an icon, never the glyph's name as text.
    peek = page.locator("#s-journal-peek > div")
    assert peek.count() > 0
    for i in range(peek.count()):
        g = peek.nth(i).locator(".g")
        assert g.locator("svg.ic").count() == 1 and g.inner_text().strip() == ""
    page.hover("#p-journal")
    page.wait_for_selector("#p-journal .pcard", state="visible")
    assert "side.md" in page.inner_text("#s-journal-all")
    # The card draws the view's timeline: time, glyph, text, path chips.
    entry = page.locator("#s-journal-all .le", has_text="side.md").first
    assert entry.locator(".t").inner_text() and entry.locator(".g svg.ic").count() == 1
    assert entry.locator(".pchip", has_text="side.md").count() == 1
    page.evaluate("document.querySelector('.row.sel')?.classList.remove('sel')")
    page.click("#s-journal-all .le >> text=side.md")
    page.wait_for_selector(".row.sel")
    assert page.url.count("#s=") == 1
    assert page.errors == []


def test_a_card_entry_opens_by_keyboard_without_toggling_a_transcript_row(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, f"/write {tmp_path / 'kb.md'} => hi")
    page.wait_for_function(
        "document.querySelector('#s-journal-all').textContent.includes('kb.md')"
    )
    rows = "[...document.querySelectorAll('#entries .row')].map(r => r.className.replace(/\\bsel\\b/, '').trim())"
    # Another row is selected, so a toggle would land on it and not on the entry's.
    page.click("#entries .row.user")
    before = page.evaluate(rows)
    page.hover("#p-journal")
    page.wait_for_selector("#p-journal .pcard", state="visible")
    entry = page.locator("#s-journal-all .le", has_text="kb.md")
    assert entry.get_attribute("role") == "button"
    entry.focus()
    page.evaluate("document.querySelector('.row.sel')?.classList.remove('sel')")
    page.keyboard.press("Enter")
    page.wait_for_selector(".row.sel")
    assert page.evaluate(rows) == before
    assert page.errors == []


def test_the_sidebar_journal_row_is_current_after_time_on_the_fleet(
    server, browser, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    key = spawn(page, f"/write {tmp_path / 'one.md'} => hi")
    page.wait_for_function(
        "document.querySelector('#s-journal').textContent.includes('2 entries')"
    )
    page.click(".tab.home")
    page.wait_for_selector("#a2[data-view=fleet]")
    errors: list = []
    other = new_page(browser, errors)
    other.goto(f"{server.url}#s={key}")
    other.wait_for_selector("#a2[data-view=session]")
    other.fill("#input", f"/write {tmp_path / 'two.md'} => again")
    other.press("#input", "Enter")
    other.wait_for_function(
        "document.querySelector('#s-journal-all').textContent.includes('two.md')"
    )
    page.wait_for_timeout(500)  # the patch reaches the Fleet page
    page.evaluate(f"location.hash = '#s={key}'")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function(
        "document.querySelector('#s-journal').textContent.includes('3 entries')"
    )
    assert page.errors == [] and errors == []
    other.close()


def _journal_entries(server, n: int, ts: float, text: str, first: int = 0) -> None:
    """n notes straight into the server's journal.db, as if journaled at ts;
    ``first`` numbers their ids past an earlier call's."""
    from aegis.journal import db

    con, _ = db.connect(server.root / ".aegis" / "state" / "journal.db")
    for k in range(first, first + n):
        e = db.Entry(f"20260101-000000-{k:06d}", 0, 0, ts, "old-hand", None,
                     "note", "decision", f"{text} {k}", None, False, [])  # fmt: skip
        db.insert(con, e)
    con.close()


def test_the_journal_searches_every_day_once_a_filter_is_set_and_today_is_the_servers(
    server, browser, tmp_path
):
    """The browser's timezone puts it on another date than the server: the
    view still opens on the server's today, and a pattern searches every day."""
    from zoneinfo import ZoneInfo

    today = time.strftime("%Y-%m-%d")
    tz = next(
        z
        for z in ("Pacific/Kiritimati", "Etc/GMT+12")
        if datetime.now(ZoneInfo(z)).strftime("%Y-%m-%d") != today
    )
    errors: list = []
    pg = browser.new_page(viewport={"width": 1280, "height": 800}, timezone_id=tz)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg, f"/write {tmp_path / 'today.md'} => hi")
    turns_done(pg, 1)
    _journal_entries(server, 1, time.time() - 3 * 86400, "chose the zebra layout")
    pg.keyboard.press("Alt+KeyL")
    pg.locator(".journal .jrow", has_text="today.md").first.wait_for()
    assert pg.inner_text(".journal .jwhen") == "today"
    assert pg.inner_text(".journal .jday-h").startswith(today)
    assert "zebra" not in pg.inner_text(".journal .jlist")
    pg.fill(".journal .jq", "zebra")
    pg.locator(".journal .jrow", has_text="chose the zebra layout").wait_for()
    assert pg.inner_text(".journal .jwhen") == "any day"
    pg.fill(".journal .jq", "nothingmatchesthis")
    pg.wait_for_selector(".journal .jlist .empty")
    assert "any day" in pg.inner_text(".journal .jlist .empty")
    # The box empty again: back to the server's today.
    pg.fill(".journal .jq", "")
    pg.locator(".journal .jrow", has_text="today.md").first.wait_for()
    assert pg.inner_text(".journal .jwhen") == "today"
    assert errors == []
    pg.close()


def test_the_journal_day_chip_toggles_today_and_any_day(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    _journal_entries(server, 1, time.time() - 3 * 86400, "chose the zebra layout")
    _journal_entries(server, 1, time.time(), "a fresh call", first=1)
    page.keyboard.press("Alt+KeyL")
    page.locator(".journal .jrow", has_text="a fresh call").wait_for()
    assert "zebra" not in page.inner_text(".journal .jlist")
    page.click(".journal .jwhen")
    page.locator(".journal .jrow", has_text="chose the zebra layout").wait_for()
    assert page.inner_text(".journal .jwhen") == "any day"
    # A day the person picks holds once they type.
    page.click(".journal .jwhen")
    page.wait_for_function(
        "!document.querySelector('.journal .jlist').textContent.includes('zebra')"
    )
    page.fill(".journal .jq", "zebra")
    page.wait_for_selector(".journal .jlist .empty")
    assert page.inner_text(".journal .jwhen") == "today"
    assert "today" in page.inner_text(".journal .jlist .empty")
    assert page.errors == []


def test_the_journal_box_finds_a_path_fuzzily_and_marks_what_matched(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    (tmp_path / "scratch").mkdir()
    spawn(page, f"/write {tmp_path / 'scratch' / 'notes.md'} => hi")
    _journal_entries(server, 1, time.time(), "chose the zebra layout")
    page.keyboard.press("Alt+KeyL")
    page.locator(".journal .jrow", has_text="zebra").wait_for()
    page.fill(".journal .jq", "scra")
    page.wait_for_selector(".journal .jcount >> text=matching “scra”")
    assert "zebra" not in page.inner_text(".journal .jlist")
    assert page.locator(".journal .jrow .pchip", has_text="scratch").count() >= 1
    page.fill(".journal .jq", "zebr")
    row = page.locator(".journal .jrow", has_text="zebra")
    row.wait_for()
    assert page.locator(".journal .jrow").count() == 1
    assert row.locator("mark").all_inner_texts() == ["zebr"]
    assert "matching “zebr”" in page.inner_text(".journal .jcount")
    assert page.errors == []


def test_the_journal_box_finds_a_renamed_sessions_entries_by_an_old_handle(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, f"/write {tmp_path / 'before.md'} => hi")
    old = page.inner_text("#s-handle")
    page.click("#s-handle")
    page.fill("#s-handle input", "fresh-name")
    page.press("#s-handle input", "Enter")
    page.wait_for_function(
        "document.querySelector('#s-handle').textContent === 'fresh-name'"
    )
    _journal_entries(server, 1, time.time(), "chose the zebra layout")
    page.keyboard.press("Alt+KeyL")
    page.locator(".journal .jrow", has_text="zebra").wait_for()
    page.fill(".journal .jq", old.upper())
    page.wait_for_selector(f".journal .jcount >> text=matching “{old.upper()}”")
    assert "zebra" not in page.inner_text(".journal .jlist")
    assert page.locator(".journal .jrow", has_text="before.md").count() >= 1
    assert page.errors == []


def test_a_journal_kind_chip_narrows_to_that_kind(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, f"/write {tmp_path / 'kinds.md'} => hi")
    _journal_entries(server, 1, time.time(), "chose the zebra layout")
    page.keyboard.press("Alt+KeyL")
    page.locator(".journal .jrow", has_text="kinds.md").first.wait_for()
    page.click(".journal .jkind[data-kind=note]")
    page.wait_for_function(
        "!document.querySelector('.journal .jlist').textContent.includes('kinds.md')"
    )
    kinds = "[...document.querySelectorAll('.journal .jrow')].map(r => r.className)"
    assert all("k-note" in c for c in page.evaluate(kinds))
    assert (
        page.get_attribute(".journal .jkind[data-kind=note]", "aria-pressed") == "true"
    )
    page.click(".journal .jkind[data-kind='']")
    page.locator(".journal .jrow", has_text="kinds.md").first.wait_for()
    assert page.errors == []


def test_the_header_opens_the_journal_from_a_book_icon(server, browser, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    btn = page.locator("#journal-btn")
    assert btn.get_attribute("aria-label") == "Journal"
    assert btn.get_attribute("title") == "Journal (Alt+L)"
    # The book is the sprite's, drawn in the theme like every other mark (#296).
    assert btn.locator("svg.ic use").get_attribute("href") == "#g-book"
    assert btn.inner_text().strip() == ""
    btn.click()
    page.wait_for_selector("#a2[data-view=journal]")
    assert "on" in btn.get_attribute("class").split()
    assert page.errors == []
    errors: list = []
    pg = phone(browser, errors)
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    pg.tap("#hdr-burger")
    pg.wait_for_timeout(250)  # the slide
    box = pg.locator("#journal-btn").bounding_box()
    # A whole row of the phone's menu (#896).
    assert box and box["x"] == 0 and box["width"] >= 200 and box["height"] >= 44
    assert pg.evaluate(WIDER) == []
    pg.tap("#journal-btn")
    pg.wait_for_selector("#a2[data-view=journal]")
    assert errors == []
    pg.close()


def test_settings_keeps_the_theme_for_this_browser(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.locator("#a2 .tabs #theme, #a2 .tabs .theme-pick").count() == 0
    page.click("#settings-btn")
    page.wait_for_selector("#a2[data-view=settings] .set-harness")
    first = page.locator("#settings section").first
    assert first.get_attribute("id") == "set-browser"
    assert first.locator("h3").inner_text() == "This browser"
    assert "this browser only" in first.inner_text()
    assert picked(page, "#set-theme") == "ink"
    # A pick from a fixed list raises no phone keyboard (#340).
    assert page.get_attribute("#set-theme input", "inputmode") == "none"
    pick(page, "#set-theme", "electric")
    page.wait_for_function("document.documentElement.dataset.theme === 'electric'")
    page.reload()
    page.wait_for_selector("#a2[data-view=settings] #set-theme")
    assert page.evaluate("document.documentElement.dataset.theme") == "electric"
    assert picked(page, "#set-theme") == "electric"
    assert page.errors == []


def test_a_browser_that_saved_syalia_opens_in_electric(server, page):
    """The navy theme was renamed (#340); a browser that kept its old name
    would otherwise open in no theme at all."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate("localStorage.setItem('aegis.theme', 'syalia')")
    page.reload()
    page.wait_for_selector("#a2[data-view=fleet]")
    assert page.evaluate("document.documentElement.dataset.theme") == "electric"
    assert page.evaluate("localStorage.getItem('aegis.theme')") == "electric"
    assert page.errors == []


SECTIONS = "[...document.querySelectorAll('#settings .set-page > *')].map(e => e.className || e.tagName)"


def test_settings_opens_on_its_title_then_this_browser_then_servers(server, page):
    page.goto(server.url + "#settings")
    page.wait_for_selector("#a2[data-view=settings] .set-harness")
    order = page.evaluate(SECTIONS)
    assert order[:4] == ["set-head", "set-browser", "set-knowledge", "set-servers"], (
        order
    )


def test_settings_without_a_config_keeps_the_page_width(empty_server, page):
    page.goto(empty_server.url + "#settings")
    page.wait_for_selector("#set-setup")
    order = page.evaluate(SECTIONS)
    assert order[:4] == ["set-empty", "set-browser", "set-knowledge", "set-servers"], (
        order
    )


def test_a_settings_redraw_leaves_the_theme_list_open(server, page):
    page.goto(server.url + "#settings")
    page.wait_for_selector("#a2[data-view=settings] .set-harness")
    page.click("#set-theme input")
    page.wait_for_selector("#set-theme .menu:not([hidden])")
    # The file changes on disk: the config channel sends it and Settings redraws.
    (server.root / ".aegis.yaml").write_text(
        CONFIG
        + "  extra: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    )
    page.wait_for_timeout(1500)
    assert page.is_visible("#set-theme .menu")
    assert page.evaluate("!!document.activeElement.closest('#set-theme')")
    page.keyboard.press("Escape")
    page.mouse.click(5, 300)
    page.wait_for_selector('.set-agent[data-row="agents.extra"]')
    assert page.errors == []


def test_the_journal_count_line_is_the_servers_total_not_the_page(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    _journal_entries(server, 60, time.time(), "bulk entry")
    page.keyboard.press("Alt+KeyL")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 50")
    page.wait_for_selector(".journal .jcount >> text=60 entries today")
    page.fill(".journal .jq", "bulk")
    page.wait_for_selector(".journal .jcount >> text=60 entries matching “bulk”")
    page.click("#journal .jmore")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 60")
    assert page.inner_text(".journal .jcount") == "60 entries matching “bulk”"
    assert page.errors == []


def test_a_phone_gets_a_journal_placeholder_that_fits(server, browser):
    errors: list = []
    pg = phone(browser, errors)
    pg.goto(server.url + "#journal")
    pg.wait_for_selector(".journal .jq")
    q = ".journal .jq"
    assert pg.get_attribute(q, "placeholder") == "Search: words, paths, sessions"
    fits = "e => e.scrollWidth <= e.clientWidth"
    assert pg.eval_on_selector(q, "e => getComputedStyle(e).textOverflow") == "ellipsis"
    pg.set_viewport_size({"width": 1000, "height": 800})
    pg.wait_for_function(
        "document.querySelector('.journal .jq').placeholder.startsWith('Search the journal')"
    )
    assert pg.eval_on_selector(q, fits)
    assert errors == []
    pg.close()


def test_the_journal_reloads_a_list_paged_past_500_rows(
    server, browser, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    _journal_entries(server, 560, time.time(), "bulk entry")
    page.keyboard.press("Alt+KeyL")
    page.wait_for_function("document.querySelectorAll('.journal .jrow').length === 50")
    for n in range(100, 600, 50):
        page.click("#journal .btn")
        page.wait_for_function(
            "n => document.querySelectorAll('.journal .jrow').length >= n",
            arg=min(n, 561),
        )
    other_errors: list = []
    other = new_page(browser, other_errors)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    spawn(other, f"/write {tmp_path}/later.md => x")
    page.wait_for_function(
        "() => [...document.querySelectorAll('.journal .jrow .x')].some(x => x.textContent.includes('later.md'))"
    )
    assert page.locator(".journal .jrow").count() >= 500
    assert page.errors == [] and other_errors == []
    other.close()


def inbox_of(server, lid):
    return server.root / ".aegis" / "state" / "inbox" / lid


def test_attached_files_upload_as_chips_and_land_as_one_card(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    notes = tmp_path / "notes.txt"
    notes.write_text("line one\n" * 50000)  # 450 KB: two chunks
    page.set_input_files("#attach-pick", [str(shot), str(notes)])
    page.wait_for_function(
        "document.querySelectorAll('#atts .chip.att.done').length === 2", timeout=8000
    )
    page.fill("#input", "look at these")
    page.click("#send")
    turns_done(page, 1)
    row = page.locator(".row.user").last
    assert row.locator(".fcard").count() == 1
    assert row.locator(".fcard .count").inner_text() == "1 / 2"
    assert "look at these" in row.inner_text()
    assert "Attached files:" not in row.inner_text()
    assert page.locator("#atts .chip").count() == 0
    dock = row.locator(".fcard .dock")
    assert dock.is_visible()
    key = dock.get_attribute("data-dock")
    dock.click()
    pane = page.locator(f'#canvas .pane[data-pane="{key}"]')
    pane.wait_for()
    assert pane.locator(".fn").inner_text() == "shot.png"
    assert row.locator(".fcard .held").inner_text() == "docked · show"
    (got,) = inbox_of(server, lid).glob("*-notes.txt")
    assert got.read_text() == "line one\n" * 50000
    assert page.errors == []


def test_a_local_file_link_opens_in_the_viewer_and_docks(server, page):
    (server.root / "docs").mkdir()
    notes = server.root / "docs" / "notes.md"
    notes.write_text("# Notes\n\nKeep this beside the chat.\n")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.fill("#input", "/md Open `docs/notes.md:3`.")
    page.click("#send")
    turns_done(page, 1)
    # The path is clickable before the lazy path.stat decoration lands.
    ref = page.locator(".row.prose code.ref")
    ref.wait_for()
    ref.click()
    viewer = page.locator("#viewer")
    viewer.wait_for(state="visible")
    dock = viewer.locator(".fbar .dock")
    assert dock.is_visible()
    key = dock.get_attribute("data-dock")
    dock.click()
    pane = page.locator(f'#canvas .pane[data-pane="{key}"]')
    pane.wait_for()
    assert pane.locator(".fn").inner_text() == "notes.md"
    assert pane.locator(".ver").inner_text() == "v1"
    notes.write_text("# Notes, revised\n\nStill beside the chat.\n")
    ref.click()
    pane.locator(".ver", has_text="v2").wait_for()
    page.reload()
    kept = page.locator(f'#canvas .pane[data-pane="{key}"]')
    kept.locator(".fn").wait_for()
    assert kept.locator(".ver").inner_text() == "v2"
    assert page.errors == []


def test_enter_during_an_upload_waits_for_it(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    big = tmp_path / "big.bin"
    big.write_bytes(bytes(20 * 1024 * 1024))  # 80 chunks
    page.set_input_files("#attach-pick", [str(big)])
    page.fill("#input", "and this")
    page.press("#input", "Enter")
    turns_done(page, 1)
    assert page.locator(".row.user").last.locator(".fcard").count() == 1
    assert page.errors == []


def test_a_pasted_image_and_a_dropped_file_attach_and_a_message_of_files_alone_sends(
    server, page
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    page.evaluate(
        """() => {
          const paste = new DataTransfer();
          paste.items.add(new File([new Uint8Array([137, 80, 78, 71])], 'image.png', {type: 'image/png'}));
          document.querySelector('#input').dispatchEvent(
            new ClipboardEvent('paste', {clipboardData: paste, bubbles: true, cancelable: true}));
          const drop = new DataTransfer();
          drop.items.add(new File(['hello'], 'dropped.txt', {type: 'text/plain'}));
          document.querySelector('#composer').dispatchEvent(
            new DragEvent('drop', {dataTransfer: drop, bubbles: true, cancelable: true}));
        }"""
    )
    page.wait_for_function(
        "document.querySelectorAll('#atts .chip.att.done').length === 2", timeout=8000
    )
    names = page.locator("#atts .chip .an").all_inner_texts()
    assert re.fullmatch(r"pasted-\d{6}\.png", names[0]) and names[1] == "dropped.txt"
    page.click("#send")
    turns_done(page, 1)
    row = page.locator(".row.user").last
    assert row.locator(".fcard .count").inner_text() == "1 / 2"
    assert page.errors == []


def test_a_file_whose_provider_reports_size_0_arrives_whole(server, page):
    """#697: an Android document provider reported File.size 0 for a 148 KB
    file, slicing by that size read nothing, and an empty file reached the
    inbox. Here a .trm file reports 0 and slices empty, as on that phone, while
    reading it whole gives its bytes."""
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    page.evaluate(
        """() => {
          const size = Object.getOwnPropertyDescriptor(Blob.prototype, 'size').get;
          const slice = Blob.prototype.slice;
          const android = (b) => b instanceof File && b.name.endsWith('.trm');
          Object.defineProperty(Blob.prototype, 'size', { get() { return android(this) ? 0 : size.call(this); } });
          Blob.prototype.slice = function (...a) { return android(this) ? new Blob([]) : slice.apply(this, a); };
          const drop = new DataTransfer();
          drop.items.add(new File([new Uint8Array(150000).fill(7)], 'backup.trm'));
          document.querySelector('#composer').dispatchEvent(
            new DragEvent('drop', {dataTransfer: drop, bubbles: true, cancelable: true}));
        }"""
    )
    page.wait_for_selector("#atts .chip.att.done", timeout=8000)
    page.click("#send")
    turns_done(page, 1)
    (got,) = inbox_of(server, lid).glob("*-backup.trm")
    assert got.read_bytes() == bytes([7]) * 150000
    assert page.errors == []


def test_removing_a_chip_forgets_its_upload(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    f = tmp_path / "a.txt"
    f.write_text("x")
    page.set_input_files("#attach-pick", [str(f)])
    page.wait_for_selector("#atts .chip.att.done")
    page.click("#atts .chip .ax")
    assert page.locator("#atts .chip").count() == 0
    staged = inbox_of(server, lid) / ".staged"
    deadline = time.monotonic() + 3
    while staged.exists() and any(staged.iterdir()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not staged.exists() or not any(staged.iterdir())
    assert page.errors == []


def test_an_attached_card_fits_a_phone(server, browser, tmp_path):
    errors: list = []
    pg = browser.new_page(viewport={"width": 390, "height": 844})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    spawn(pg)
    names = []
    for n in ("screenshot.png", "voice-note.m4a"):
        f = tmp_path / n
        f.write_bytes(PNG)
        names.append(str(f))
    pg.set_input_files("#attach-pick", names)
    pg.wait_for_function(
        "document.querySelectorAll('#atts .chip.att.done').length === 2", timeout=8000
    )
    pg.click("#send")
    turns_done(pg, 1)
    card = pg.locator(".row.user").last.locator(".fcard")
    box = card.bounding_box()
    dl = card.locator("a.dl").bounding_box()
    assert dl["x"] + dl["width"] <= box["x"] + box["width"] + 0.5
    assert card.locator(".fn").bounding_box()["width"] >= 40
    assert errors == []


def test_a_waiting_send_goes_to_its_own_session_after_a_tab_switch(
    server, page, tmp_path
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    a = spawn(page)
    b = spawn(page)
    page.click(f"#tablist .tab[data-id='{a}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=a)
    big = tmp_path / "big.bin"
    big.write_bytes(bytes(20 * 1024 * 1024))
    page.set_input_files("#attach-pick", [str(big)])
    page.fill("#input", "for a")
    page.press("#input", "Enter")
    page.click(f"#tablist .tab[data-id='{b}']")
    page.wait_for_function("id => location.hash === '#s=' + id", arg=b)
    deadline = time.monotonic() + 20
    while (
        not list(inbox_of(server, a).glob("*-big.bin")) and time.monotonic() < deadline
    ):
        time.sleep(0.1)
    assert list(inbox_of(server, a).glob("*-big.bin"))
    assert not inbox_of(server, b).exists() or not list(
        inbox_of(server, b).glob("*-big.bin")
    )
    assert page.locator(".row.user").count() == 0  # B's transcript got nothing
    assert page.locator(".toast.error").count() == 0
    assert page.errors == []


def held_sends(pg):
    """Route the page's socket through a gate that, while shut, holds every
    session.send the page writes, as a stalled connection does (#350)."""
    gate = {"shut": False, "held": []}

    def route(ws):
        far = ws.connect_to_server()

        def from_page(msg):
            if gate["shut"] and '"session.send"' in msg:
                gate["held"].append(msg)
            else:
                far.send(msg)

        ws.on_message(from_page)
        gate["far"] = far

    pg.route_web_socket(re.compile(r"/ws"), route)

    def release():
        gate["shut"] = False
        for msg in gate["held"]:
            gate["far"].send(msg)

    gate["release"] = release
    return gate


def test_a_stalled_send_is_queued_in_seconds_and_lands_once(server, page):
    # A weak connection stalls without closing (#350): with no answer in 5 s
    # the message becomes the session's queued draft, the socket is dropped,
    # and the draft goes out under the same nonce, arriving once (#429).
    gate = held_sends(page)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    gate["shut"] = True
    page.fill("#input", "only once")
    page.click("#send")
    # Sending: the box and the button are locked, and the button spins.
    page.wait_for_selector("#composer.sending")
    assert page.evaluate("document.getElementById('input').readOnly")
    assert page.is_disabled("#send")
    page.press("#input", "Enter")  # a second press while it is out does nothing
    page.wait_for_timeout(300)
    assert len(gate["held"]) == 1
    # No answer within seconds: queued, the box empty and free.
    page.wait_for_selector("#queued", state="visible", timeout=8000)
    assert "only once" in page.text_content("#queued")
    assert page.input_value("#input") == ""
    page.wait_for_selector("#composer:not(.sending)")
    assert page.text_content("#send-error") == ""
    # The page reconnects and the draft tries again, under the same nonce.
    deadline = time.monotonic() + 15
    while len(gate["held"]) < 2 and time.monotonic() < deadline:
        page.wait_for_timeout(200)
    assert len(gate["held"]) >= 2
    nonces = {json.loads(m)["params"].get("nonce") for m in gate["held"]}
    assert len(nonces) == 1 and None not in nonces
    # The connection recovers and every copy arrives: one message, no draft.
    gate["release"]()
    turns_done(page, 1)
    page.wait_for_selector("#queued", state="hidden", timeout=20000)
    page.wait_for_timeout(500)
    assert page.locator(".row.user").count() == 1
    store = server.root / ".aegis" / "state" / "transcripts" / f"{lid}.jsonl"
    sends = [
        r
        for r in map(json.loads, store.read_text().splitlines())
        if r.get("kind") == "send" and r.get("text") == "only once"
    ]
    assert len(sends) == 1
    assert drafts(page) == {}
    assert page.errors == []


def test_a_stalled_command_goes_back_in_the_box(server, page):
    # Only plain text waits on the device: a / line with no answer in 5 s is
    # the person's again, and sending it again reuses its nonce (#350).
    gate = held_sends(page)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    gate["shut"] = True
    page.fill("#input", "/foo bar")
    page.click("#send")
    page.wait_for_selector("#composer.sending")
    page.wait_for_selector("#composer:not(.sending)", timeout=8000)
    assert page.input_value("#input") == "/foo bar"
    assert "No answer in 5 s" in page.text_content("#send-error")
    assert page.is_hidden("#queued")
    page.click("#send")
    page.wait_for_timeout(300)
    assert len(gate["held"]) == 2
    nonces = {json.loads(m)["params"].get("nonce") for m in gate["held"]}
    assert len(nonces) == 1 and None not in nonces
    assert page.errors == []


def test_enter_twice_during_an_upload_sends_once(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page)
    big = tmp_path / "big.bin"
    big.write_bytes(bytes(20 * 1024 * 1024))
    page.set_input_files("#attach-pick", [str(big)])
    page.fill("#input", "once")
    page.press("#input", "Enter")
    page.press("#input", "Enter")
    turns_done(page, 1)
    page.wait_for_timeout(500)
    assert page.locator(".row.user").count() == 1
    assert page.locator(".toast.error").count() == 0
    assert page.errors == []


def open_new_tab(pg):
    pg.click("#tab-add")
    pg.wait_for_selector("#a2[data-view=spawn]")
    pg.wait_for_function("document.querySelector('#sp-agent').value !== ''")


def test_a_new_tab_sends_its_attachments_with_the_first_message(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    open_new_tab(page)
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    notes = tmp_path / "notes.txt"
    notes.write_text("hello\n")
    page.set_input_files("#sp-attach-pick", [str(shot), str(notes)])
    assert page.locator("#sp-atts .chip.att").count() == 2
    page.fill("#sp-text", "look at these")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    row = page.locator(".row.user").last
    assert row.locator(".fcard .count").inner_text() == "1 / 2"
    assert "look at these" in row.inner_text()
    lid = page.evaluate("location.hash.slice(3)")
    (got,) = inbox_of(server, lid).glob("*-notes.txt")
    assert got.read_text() == "hello\n"
    assert page.locator(".row.user").count() == 1  # the text went once, with the files
    assert page.errors == []


def test_a_new_tab_with_files_and_no_text_starts_and_sends_them(server, page, tmp_path):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    open_new_tab(page)
    f = tmp_path / "a.txt"
    f.write_text("x")
    page.set_input_files("#sp-attach-pick", [str(f)])
    page.click("#sp-go")
    page.wait_for_selector("#a2[data-view=session]")
    turns_done(page, 1)
    assert page.locator(".row.user").last.locator(".fcard").count() == 1
    assert page.errors == []


def test_a_new_tabs_slash_line_runs_as_a_command_in_the_new_session(server, page):
    # As spawn's prompt it reached the harness as plain text (#570).
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    open_new_tab(page)
    page.fill("#sp-text", "/effort low")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function(
        "document.querySelector('#chip-effort').textContent === 'low effort'"
    )
    assert page.locator(".row.user").count() == 0
    assert page.errors == []


def test_a_slash_in_the_new_tab_opens_the_command_list(server, page):
    # #632: the commands were there to run (#570) but not to find.
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    open_new_tab(page)
    page.type("#sp-text", "/")
    page.wait_for_selector("#sp-cmd-menu:not([hidden]) .cmd-row >> text=effort")
    page.type("#sp-text", "eff")
    assert (
        page.locator("#sp-cmd-rows .cmd-row.on .nm").inner_text().startswith("/effort")
    )
    page.press("#sp-text", "Tab")
    assert page.input_value("#sp-text").startswith("/effort")
    page.press("#sp-text", "Escape")
    page.wait_for_selector("#sp-cmd-menu", state="hidden")
    assert page.get_attribute("#a2", "data-view") == "spawn"
    page.fill("#sp-text", "/effort low")
    page.press("#sp-text", "Enter")
    page.wait_for_selector("#a2[data-view=session]")
    page.wait_for_function(
        "document.querySelector('#chip-effort').textContent === 'low effort'"
    )
    assert page.errors == []


def toast_texts(pg) -> list[str]:
    return pg.evaluate(
        "[...document.querySelectorAll('.toasts .toast:not(.out) .msg')].map(m => m.textContent)"
    )


def test_toasts_stack_three_merge_repeats_hold_on_hover_and_dismiss(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    page.evaluate(
        """async () => {
          const { toast } = await import('/static/js/toast.js');
          for (const t of ['one', 'two', 'three', 'four', 'four']) toast(t, { ms: 1500 });
        }"""
    )
    # A fourth pushes out the oldest; the same text again keeps one toast.
    assert toast_texts(page) == ["two", "three", "four"]
    page.hover(".toast:has-text('three')")
    page.wait_for_timeout(1900)
    assert toast_texts(page) == ["three"]  # held while hovered; the others left
    page.click(".toast:has-text('three') .x")
    page.wait_for_function("!document.querySelector('.toasts .toast')")
    assert page.errors == []


def test_the_recap_button_mid_turn_says_busy_in_a_toast(recap_server, page):
    page.goto(recap_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "first")
    page.fill("#input", "/busy 2")
    page.press("#input", "Enter")
    page.wait_for_function(
        "() => (document.querySelector('.tab.on')?.getAttribute('aria-label') || '').includes('working')",
        timeout=4000,
    )
    page.click("#nav-recap")
    page.wait_for_selector(".toast.info .msg >> text=the agent is still working")
    assert page.text_content("#send-error") == ""
    assert page.errors == []


def test_an_agent_toast_reaches_every_browser_and_its_click_opens_the_tab(
    server, page, browser
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    errors: list = []
    other = new_page(browser, errors)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    page.fill("#input", '/mcp toast {"text": "Spec is ready"}')
    page.press("#input", "Enter")
    for pg in (page, other):
        pg.wait_for_selector(".toast.from .msg >> text=Spec is ready")
    handle = page.inner_text(".tab.on .hn")
    assert other.text_content(".toast.from .hd .nm") == handle
    other.click(".toast.from")
    other.wait_for_selector("#a2[data-view=session]")
    assert other.evaluate("location.hash.slice(3)") == sid
    assert errors == [] and page.errors == []


def test_an_agent_toast_goes_to_the_desktop_only_while_the_page_is_hidden(
    server, page, browser
):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    errors: list = []
    other = ctx.new_page()
    other.on("pageerror", lambda e: errors.append(str(e)))
    other.add_init_script("""
      window.__notes = [];
      window.__hidden = false;
      // As on Chrome for Android: the constructor is refused, and a notification
      // can only come from a service worker's registration.
      window.Notification = class {
        constructor() { throw new TypeError("Illegal constructor"); }
        static get permission() { return 'granted'; }
        static requestPermission() { return Promise.resolve('granted'); } };
      ServiceWorkerRegistration.prototype.showNotification = function (t, o) {
        window.__notes.push([t, o]); return Promise.resolve(); };
      Object.defineProperty(document, 'hidden', { get: () => window.__hidden === true });
    """)
    other.goto(server.url)
    other.wait_for_selector("#a2[data-view=fleet]")
    other.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    sid = spawn(page, "hello")
    handle = page.inner_text(".tab.on .hn")
    page.fill("#input", '/mcp toast {"text": "Seen while visible"}')
    page.press("#input", "Enter")
    other.wait_for_selector(".toast.from .msg >> text=Seen while visible")
    assert other.evaluate("window.__notes.length") == 0
    other.evaluate("window.__hidden = true")
    page.fill("#input", '/mcp toast {"text": "Build failed", "kind": "error"}')
    page.press("#input", "Enter")
    other.wait_for_function("() => window.__notes.length === 1", timeout=8000)
    title, opts = other.evaluate("window.__notes[0]")
    assert title == f"{handle}: error"
    assert opts["body"] == "Build failed"
    assert opts["data"]["key"] == sid
    # aegis's own toasts answer something done on the page: never on the desktop.
    other.evaluate(
        "async () => (await import('/static/js/toast.js')).toast('Nobody needs you')"
    )
    assert other.evaluate("window.__notes.length") == 1
    assert errors == [] and page.errors == []
    ctx.close()


@pytest.fixture
def cold_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(
        CONFIG + "context: {cold_after: 1, cold_min: 100000}\n"
    )
    s = Server(tmp_path, fake_claude, fake_opencode).start()
    yield s
    s.stop()


def test_counters_show_under_the_context_gauge(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/ctx 200000 dup")
    page.hover("#p-usage")  # the context gauge is in the Usage row's card
    page.wait_for_selector("#p-usage .pcard", state="visible")
    page.wait_for_selector("#s-counters:not([hidden]) >> text=tools 1")
    page.wait_for_selector("#s-counters >> text=cache 100%")
    page.fill("#input", "/ctx 200000 miss")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_selector("#s-counters .bad >> text=cache 50%")


def test_the_cold_notice_appears_for_a_large_idle_context_only(cold_server, page):
    page.goto(cold_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/ctx 50000")
    page.wait_for_timeout(1500)
    assert page.is_hidden("#coldnote")
    page.fill("#input", "/ctx 150000")
    page.press("#input", "Enter")
    turns_done(page, 2)
    page.wait_for_selector("#coldnote:not([hidden]) >> text=150k tokens", timeout=4000)


def test_a_device_clock_ahead_does_not_show_the_cold_notice(server, browser):
    """#924: a phone whose clock ran an hour ahead after a daylight saving
    change showed the cold notice the moment a turn ended. The client measures
    idle time on the server's clock, not the device's."""
    errors: list = []
    page = new_page(browser, errors)
    page.add_init_script(
        "const real = Date.now; Date.now = () => real() + 2 * 3600 * 1000;"
    )
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "/ctx 150000")
    turns_done(page, 1)
    page.wait_for_timeout(1500)
    assert page.is_hidden("#coldnote")
    assert errors == []


def test_the_handoff_chip_continues_fresh_at_once(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    old = spawn(page, "/ctx 342000")
    report(page, attention="done", line="Shipped.", handoff="Done: A. Next: B.")
    turns_done(page, 2)
    page.click("#replies .rp.hand >> text=continue fresh")
    page.wait_for_function("k => location.hash.slice(3) !== k", arg=old)
    page.wait_for_selector(".row >> text=Its brief for you")
    turns_done(page, 1)
    # The old tab is gone from the strip once the new session has answered.
    page.wait_for_function(
        "k => !document.querySelector(`#tablist .tab[data-id='${k}']`)",
        arg=old,
        timeout=8000,
    )


def test_the_handoff_chip_shows_and_taps_on_a_phone(server, browser):
    """#428: on a phone the first tap on the handoff chip did nothing. The
    focused message box is taller, and the tap's blur shrank it and moved the
    chip from under the finger before the click."""
    errors: list = []
    page = phone(browser, errors)
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    old = spawn(page, "/ctx 342000")
    args = {"attention": "done", "line": "Shipped.", "handoff": "Done: A. Next: B."}
    page.fill("#input", f"/mcp turn_end {json.dumps(args)}")
    page.tap("#send")  # Enter adds a line on a touch screen
    turns_done(page, 2)
    chip = page.locator("#replies .rp.hand")
    chip.wait_for(state="visible")
    box = chip.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390, box
    assert box["y"] >= 0 and box["y"] + box["height"] <= 844, box
    # Nothing covers it: the tap lands on the chip itself.
    hit = page.evaluate(
        """([x, y]) => document.elementFromPoint(x, y)?.closest('.rp.hand') !== null""",
        [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
    )
    assert hit
    # The box still has the focus from the send, as it would with the keyboard
    # up: the first tap hands off.
    assert page.evaluate("document.activeElement.id") == "input"
    page.tap("#replies .rp.hand")
    page.wait_for_function("k => location.hash.slice(3) !== k", arg=old)
    assert errors == []


@pytest.mark.quarantine("#411")
def test_btw_mid_turn_answers_in_a_block_that_folds_locally(btw_server, page):
    page.goto(btw_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "first")
    turns_done(page, 1)
    page.fill("#input", "/busy 2")
    page.press("#input", "Enter")
    page.fill("#input", "/btw what did I ask first?")
    page.press("#input", "Enter")
    page.wait_for_selector(
        ".row.btw .ans >> text=btw of: what did I ask first?", timeout=8000
    )
    assert page.locator(".row.btw .hd .q").inner_text() == "what did I ask first?"
    assert page.locator(".row.btw .ft").inner_text().count("$") == 1
    # A click on the header folds it here, and the fold survives the next upsert.
    page.click(".row.btw .hd")
    page.wait_for_selector(".row.btw.folded .sum >> text=what did I ask first?")
    turns_done(page, 2)
    assert page.locator(".row.btw.folded").count() == 1
    # A second question folds the first and opens its own.
    page.fill("#input", "/btw and then?")
    page.press("#input", "Enter")
    page.wait_for_function(
        "() => document.querySelectorAll('.row.btw').length === 2", timeout=8000
    )
    page.wait_for_selector(".row.btw:not(.folded) .ans >> text=btw of: and then?")
    assert page.locator(".row.btw:not(.folded)").count() == 1
    assert page.errors == []


def test_btw_keeps_the_reply_pills_and_cancel_folds_the_block(
    tmp_path, fake_claude, fake_opencode, page
):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: {agent: opus}\n")
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["FAKE_CLAUDE_ONESHOT"] = "slow"
    s.start()
    try:
        page.goto(s.url)
        page.wait_for_selector("#a2[data-view=fleet]")
        spawn(page, "hello")
        report(
            page,
            attention="needs_you",
            line="Rebase or merge?",
            replies=["rebase onto main", "merge main into it"],
        )
        turns_done(page, 2)
        page.wait_for_selector("#replies:not([hidden]) .rp >> text=merge main into it")
        page.fill("#input", "/btw what are the options?")
        page.press("#input", "Enter")
        page.wait_for_selector(".row.btw .ans.wait", timeout=8000)
        assert page.locator("#replies:not([hidden])").count() == 1
        page.click(".row.btw [data-btw-cancel]")
        page.wait_for_selector(".row.btw.folded .sum >> text=cancelled", timeout=8000)
        assert page.locator("#replies:not([hidden])").count() == 1
        assert page.errors == []
    finally:
        s.stop()


def test_folding_a_side_note_leaves_another_sessions_alone(btw_server, page):
    page.goto(btw_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    ids = []
    for _ in range(2):
        spawn(page, "same start")
        ids.append(page.evaluate("location.hash.slice(3)"))
        turns_done(page, 1)
        page.fill("#input", "/btw same question")
        page.press("#input", "Enter")
        page.wait_for_selector(".row.btw .ans:not(.wait)", timeout=8000)
    rows = page.eval_on_selector(".row.btw", "r => r.dataset.id")
    page.click(".row.btw .hd")  # fold it in the second session
    page.wait_for_selector(".row.btw.folded")
    page.click(f".tab[data-id='{ids[0]}']")
    page.wait_for_selector(f".row.btw[data-id='{rows}']")
    assert page.locator(".row.btw:not(.folded)").count() == 1
    assert page.errors == []


CASCADE = (
    "default_agent: free\nagents:\n"
    "  free: {harness: opencode, models: [opencode-go/a, opencode-go/b, opencode-go/c], effort: high, permission: full}\n"
)


@pytest.fixture
def cascade_server(tmp_path: Path, fake_claude: str, fake_opencode: str):
    (tmp_path / ".aegis.yaml").write_text(CASCADE)
    s = Server(tmp_path, fake_claude, fake_opencode)
    s.env["FAKE_OPENCODE_EXHAUSTED"] = "opencode-go/a"
    yield s.start()
    s.stop()


def test_card_shows_the_cascade_position(cascade_server, page):
    page.goto(cascade_server.url)
    spawn(page, "hello")
    text = page.text_content("#entries")
    assert "cascade: opencode-go/a failed (APIError: 429 FreeUsageLimitError" in text
    assert "Continuing on opencode-go/b." in text
    page.hover("#p-session")
    page.wait_for_selector("#p-session .pcard", state="visible")
    assert page.inner_text("#s-model") == "opencode-go/b · 2 of 3"
    page.click("#tab-fleet")
    page.wait_for_selector("#a2[data-view=fleet]")
    assert "opencode-go/b · 2 of 3" in page.inner_text(".card .ln")
    assert page.errors == []


def test_an_urgent_handoff_shows_steered_in_on_the_row_it_makes(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    b = spawn(page, '/mcp session_rename {"handle": "steer-target"}')
    page.fill("#input", "/busy 8")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    args = {"target": "steer-target", "context": "stop now", "urgent": True}
    spawn(page, f"/mcp peer_handoff {json.dumps(args)}")
    page.wait_for_selector(".row >> text=steered into steer-target")
    page.click(f"#tablist .tab[data-id='{b}']")
    pill = page.wait_for_selector(".row.inbox .from .steered", timeout=10000)
    assert pill.inner_text() == "steered in"


def test_the_sidebar_shows_the_sessions_load(server, page):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    spawn(page, "hello")
    # The sampler reads every 5 s; the first reading after the spawn shows it.
    page.wait_for_selector("#s-load:not([hidden])", timeout=15000)
    assert re.fullmatch(r"\d+\.\d cores · \d+\.\d GB", page.inner_text("#s-load-v"))
    assert page.errors == []


# -- hold the mic to record (record.js, #932) --------------------------------


def sends_of(server, lid) -> list[dict]:
    store = server.root / ".aegis" / "state" / "transcripts" / f"{lid}.jsonl"
    recs = [json.loads(line) for line in store.read_text().splitlines()]
    return [r for r in recs if r.get("kind") == "send"]


def press_mic(pg, mic="#mic"):
    box = pg.locator(mic).bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    pg.mouse.move(x, y)
    pg.mouse.down()
    return x, y


def move_to_target(pg, mode):
    target = pg.locator(f'.mic-targets [data-mode="{mode}"]')
    target.wait_for()
    r = target.bounding_box()
    pg.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    assert "on" in target.get_attribute("class").split()


def test_sliding_to_audio_sends_the_draft_and_one_take(dict_server, mic_page, tmp_path):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg)
    pg.fill("#input", "scene one")
    press_mic(pg)
    move_to_target(pg, "realtime")
    move_to_target(pg, "audio")
    pg.wait_for_timeout(1100)
    pg.screenshot(path=tmp_path / "desktop-mic-chooser.png")
    pg.mouse.up()
    turns_done(pg, 1)
    assert pg.locator(".mic-targets").is_hidden()
    (got,) = inbox_of(dict_server, lid).glob("*-recording.*")
    assert got.suffix == ".ogg" or not shutil.which("ffmpeg")
    (sent,) = sends_of(dict_server, lid)
    assert sent["typed"] == "scene one"
    line = sent["text"].split("Attached files:\n")[1].splitlines()[0]
    assert line.startswith(f"- {got} (an audio recording the person made")
    row = pg.locator(".row.user").last
    assert row.locator(".fcard").count() == 1 and "scene one" in row.inner_text()
    assert pg.input_value("#input") == ""
    assert pg.errors == []


def test_audio_chooser_reports_the_recorder_error(dict_server, mic_page):
    pg = mic_page
    pg.add_init_script("""window.MediaRecorder = class extends MediaRecorder {
      start(...args) {
        super.start(...args);
        this.dispatchEvent(Object.assign(new Event("error"), {
          error: new DOMException("Test encoder stopped", "EncodingError"),
        }));
      }
    }""")
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg)
    pg.fill("#input", "keep this draft")
    press_mic(pg)
    move_to_target(pg, "audio")
    pg.mouse.up()
    pg.get_by_text("Cannot record: Test encoder stopped", exact=True).wait_for(
        timeout=5000
    )
    assert pg.input_value("#input") == "keep this draft"
    assert sends_of(dict_server, lid) == []
    assert pg.errors == []


def test_sliding_back_to_the_mic_dictates_and_escape_cancels(dict_server, mic_page):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg)
    x, y = press_mic(pg)
    move_to_target(pg, "audio")
    pg.mouse.move(x, y)
    pg.wait_for_timeout(850)
    pg.mouse.up()
    pg.wait_for_selector("#mic[data-state=listening]")
    pg.click("#mic")
    pg.wait_for_selector("#mic[data-state=idle]")
    assert "kw=" in pg.input_value("#input")
    press_mic(pg)
    move_to_target(pg, "realtime")
    pg.keyboard.press("Escape")
    pg.mouse.up()
    assert pg.locator(".mic-targets").is_hidden()
    assert pg.locator("#realtime-status").is_hidden()
    assert sends_of(dict_server, lid) == []
    assert pg.errors == []


def test_realtime_touch_capture_stays_bound_to_its_origin(
    dict_server, mic_page, tmp_path
):
    pg = mic_page
    pg.set_viewport_size({"width": 390, "height": 844})
    gate = held_sends(pg)
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    other = spawn(pg)
    origin = spawn(pg)
    label = pg.locator(f"#tablist .tab[data-id='{origin}']").inner_text().strip()
    cdp = pg.context.new_cdp_session(pg)
    cdp.send(
        "Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5}
    )
    pg.wait_for_function("matchMedia('(pointer: coarse)').matches")
    r = pg.locator("#mic").bounding_box()
    cdp.send(
        "Input.dispatchTouchEvent",
        {
            "type": "touchStart",
            "touchPoints": [{"x": r["x"] + 6, "y": r["y"] + 6}],
        },
    )
    target = pg.locator('.mic-targets [data-mode="realtime"]')
    target.wait_for()
    r = target.bounding_box()
    cdp.send(
        "Input.dispatchTouchEvent",
        {
            "type": "touchMove",
            "touchPoints": [{"x": r["x"] + 10, "y": r["y"] + 10}],
        },
    )
    pg.wait_for_selector('.mic-targets [data-mode="realtime"].on')
    pg.wait_for_timeout(1300)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    pg.wait_for_selector("#realtime-status:not([hidden])")
    assert label in pg.inner_text("#realtime-source")
    pg.click(f"#tablist .tab[data-id='{other}']")
    pg.wait_for_function("(id) => location.hash === '#s=' + id", arg=other)
    pg.fill("#input", "typed in another session")
    pg.click("#send")
    turns_done(pg, 1)
    assert label in pg.inner_text("#realtime-source")
    assert pg.locator("#realtime-source").evaluate(
        "(node) => node.scrollWidth <= node.clientWidth"
    )
    pg.screenshot(path=tmp_path / "phone-realtime-away.png")
    gate["shut"] = True
    pg.click("#realtime-stop")
    deadline = time.monotonic() + 15
    while len(gate["held"]) < 2 and time.monotonic() < deadline:
        pg.wait_for_timeout(100)
    assert len(gate["held"]) >= 2, "the unsettled block is retried after reconnect"
    attempts = [json.loads(message)["params"] for message in gate["held"]]
    assert len({message["nonce"] for message in attempts}) == 1
    assert all(message["log_id"] == origin for message in attempts)
    assert all(message["realtime"]["state"] == "closing" for message in attempts)
    gate["release"]()
    pg.wait_for_selector("#realtime-status", state="hidden")
    pg.click(f"#tablist .tab[data-id='{origin}']")
    pg.wait_for_selector(".row.voice-ended")
    (block, ended) = sends_of(dict_server, origin)
    assert block["inbox"][0]["realtime"]["state"] == "closing"
    assert "kw=" in block["inbox"][0]["realtime"]["text"]
    assert ended["inbox"][0]["realtime"]["state"] == "ended"
    assert "files" not in block and "files" not in ended
    assert pg.locator(".row.voice-block").count() == 1
    assert [r["text"] for r in sends_of(dict_server, other)] == [
        "typed in another session"
    ]
    assert pg.errors == []


def test_realtime_keyboard_and_steering_in_the_running_turn(dict_server, mic_page):
    pg = mic_page
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(pg)
    pg.fill("#input", "/busy 8")
    pg.press("#input", "Enter")
    pg.wait_for_selector(".row.tool.running")
    pg.focus("#mic")
    pg.keyboard.press("ArrowUp")
    pg.keyboard.press("ArrowUp")
    pg.wait_for_timeout(1250)
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#realtime-status:not([hidden])")
    pg.click("#realtime-stop")
    pg.wait_for_selector("#realtime-status", state="hidden")
    assert pg.locator(".row.tool.running").count() == 1
    _, block, ended = sends_of(dict_server, lid)
    assert block["steered"] and ended["steered"]
    text = block["inbox"][0]["realtime"]["text"]
    # The tone precedes selection. Stopping immediately after selection still
    # yields the first second in the real capture path.
    assert float(re.match(r"\[(\d+\.\d)s", text)[1]) >= 1.0
    assert "realtime capture ended" in ended["text"]
    assert pg.errors == []


def test_realtime_transcript_folds_only_consecutive_blocks(dict_server, page, tmp_path):
    page.goto(dict_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    page.fill("#input", "/busy 5")
    page.press("#input", "Enter")
    page.wait_for_selector(".row.tool.running")
    page.evaluate(
        """async (id) => {
          const { Connection } = await import('/static/js/protocol.js');
          const ready = Promise.withResolvers();
          const ws = new Connection(`ws://${location.host}/ws`, {
            onState: (state) => state === 'open' && ready.resolve(),
          });
          await ws.connect();
          await ready.promise;
          const send = (params) => ws.call('session.send', {log_id: id, ...params});
          const voice = (text, n) => send({
            text, realtime: { id: 'fold-test', state: 'open' }, nonce: `fold-test:${n}`,
          });
          try {
            await voice('First phrase', 1);
            await voice('Latest phrase', 2);
            await send({text: 'Typed intervention'});
            await voice('Separate phrase', 3);
          } finally { ws.stop(); }
        }""",
        lid,
    )
    entries = page.locator("#entries")
    group = entries.get_by_role(
        "button", name=re.compile("Latest phrase.*2 voice blocks")
    )
    group.wait_for()
    assert entries.get_by_text("First phrase", exact=True).is_hidden()
    assert entries.get_by_text("Typed intervention", exact=True).is_visible()
    assert entries.get_by_text("Separate phrase", exact=True).is_visible()
    page.screenshot(path=tmp_path / "desktop-realtime-transcript.png")
    group.click()
    assert entries.get_by_text("First phrase", exact=True).is_visible()
    assert group.get_attribute("aria-expanded") == "true"
    assert page.errors == []


def test_realtime_sample_boundaries_and_out_of_order_final_results(dict_server, page):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """
        const { Realtime } = await import('/static/js/realtime.js');
        const jobs = [], sent = [], errors = [];
        const r = new Realtime({
          engine: {
            recognition: async () => 'keywords',
            recognize: (parts) => new Promise(resolve => jobs.push({
              length: parts.reduce((n, p) => n + p.length, 0) / 16000,
              resolve,
            })),
          },
          onState() {},
          onError: (e) => errors.push(String(e)),
          deliver: async (origin, p) => sent.push([origin.key, p.text ?? null, p.realtime.state, p.nonce]),
        });
        r.start({key: 'origin'}, source);
        feed(gap(15), tone(1), gap(9.98));
        await sleep(0);
        if (jobs.length) throw new Error('closed before 10 seconds of silence');
        feed(gap(0.02), tone(20), gap(8), tone(31.98));
        await until(() => jobs.length === 1);
        feed(tone(0.02), tone(1.5));
        await until(() => jobs.length === 2);
        jobs[1].resolve('second');
        await sleep(0);
        if (sent.length) throw new Error('second block overtook first');
        const stop = r.stop();
        await until(() => jobs.length === 3);
        jobs[2].resolve('tail');
        jobs[0].resolve('first');
        await stop;
        r.start({key: 'quiet'}, source);
        feed(gap(20));
        await r.stop();
        return { lengths: jobs.map(j => j.length), sent, errors };
        """,
    )
    assert got["lengths"] == [1, 60, 1.5]
    assert [m[:3] for m in got["sent"]] == [
        ["origin", "first", "closing"],
        ["origin", "second", "closing"],
        ["origin", "tail", "closing"],
        ["origin", None, "ended"],
        ["quiet", None, "ended"],
    ]
    assert len({m[3] for m in got["sent"]}) == 5
    assert got["errors"] == []


def test_realtime_retains_repeatedly_failed_audio_and_recovers_in_order(
    dict_server, page
):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """
        const { Realtime } = await import('/static/js/realtime.js');
        const calls = [], sent = [], errors = [];
        let attempts = 0, stopped = false, finished = false;
        const r = new Realtime({
          engine: {
            recognition: async () => '',
            recognize: (parts) => {
              const length = parts[0].length / 16000;
              calls.push(length);
              // A real worker takes the input buffers from its caller.
              structuredClone(parts, {transfer: parts.map(p => p.buffer)});
              if (length === 1 && ++attempts <= 3) throw new Error('recognition failed');
              return Promise.resolve({1: 'recovered', 2: 'next block', 3: 'tail'}[length]);
            },
          },
          deliver: async (_, p) => sent.push([p.text ?? null, p.realtime.state, p.nonce]),
          onState() {},
          onError: (e) => errors.push(e.message),
        });
        r.start({key: 'origin'}, async (...args) => {
          await source(...args);
          return async () => { stopped = true; };
        });
        feed(tone(1), gap(10), tone(2), gap(10), tone(3));
        await until(() => r.capture.retry);
        const stop = r.stop().then(() => { finished = true; });
        await until(() => stopped && calls.includes(3));
        if (sent.length || finished) throw new Error('delivery advanced past the failed block');
        r.retry();
        await until(() => r.capture.retry && errors.length === 2);
        if (sent.length || finished) throw new Error('the first manual retry lost the queue position');
        r.retry();
        await stop;
        return { calls, sent, errors };
        """,
    )
    assert got["calls"] == [1, 2, 1, 3, 1, 1]
    assert [m[:2] for m in got["sent"]] == [
        ["recovered", "closing"],
        ["next block", "closing"],
        ["tail", "closing"],
        [None, "ended"],
    ]
    assert len({m[2] for m in got["sent"]}) == 4
    assert got["errors"] == ["recognition failed", "recognition failed"]


def watch_mic_track(pg):
    pg.add_init_script("""
        const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        navigator.mediaDevices.getUserMedia = async (constraints) => {
          const stream = await capture(constraints);
          window.testMicTrack = stream.getAudioTracks()[0];
          return stream;
        };
    """)


def test_realtime_retry_recovers_retained_mic_audio_from_another_session(
    dict_server, mic_page, tmp_path
):
    pg = mic_page
    pg.set_viewport_size({"width": 390, "height": 844})
    watch_mic_track(pg)
    blocked = True

    def route(ws):
        server = ws.connect_to_server()

        def from_page(message):
            data = json.loads(message)
            if blocked and data.get("op") == "dictation.prepare":
                ws.send(
                    json.dumps(
                        {
                            "t": "reply",
                            "id": data["id"],
                            "error": {
                                "code": "unavailable",
                                "message": "test model unavailable",
                            },
                        }
                    )
                )
            else:
                server.send(message)

        ws.on_message(from_page)

    pg.route_web_socket(re.compile(r"/ws"), route)
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    other = spawn(pg)
    origin = spawn(pg)
    label = pg.locator(f"#tablist .tab[data-id='{origin}']").inner_text().strip()
    press_mic(pg)
    move_to_target(pg, "realtime")
    pg.wait_for_timeout(1100)
    pg.mouse.up()
    pg.wait_for_selector("#realtime-status:not([hidden])")
    pg.click("#realtime-stop")
    pg.wait_for_function("window.testMicTrack.readyState === 'ended'")
    pg.get_by_role("button", name="Retry speech").wait_for()
    pg.wait_for_function("() => document.getElementById('realtime-stop').disabled")
    pg.click(f"#tablist .tab[data-id='{other}']")
    pg.wait_for_function("(id) => location.hash === '#s=' + id", arg=other)
    assert label in pg.inner_text("#realtime-source")
    assert sends_of(dict_server, origin) == []
    pg.screenshot(path=tmp_path / "phone-realtime-retry.png")

    blocked = False
    pg.get_by_role("button", name="Retry speech").click()
    pg.wait_for_selector("#realtime-status", state="hidden")
    block, ended = sends_of(dict_server, origin)
    assert "kw=" in block["inbox"][0]["realtime"]["text"]
    assert ended["inbox"][0]["realtime"]["state"] == "ended"
    assert not sends_of(dict_server, other)
    assert pg.errors == []


def test_realtime_rejected_delivery_keeps_text_receipt_and_order(dict_server, page):
    page.goto(dict_server.url)
    got = run_dictation(
        page,
        """
        const { Realtime } = await import('/static/js/realtime.js');
        const attempts = [], sent = [], errors = [];
        let stopped = false;
        const r = new Realtime({
          engine: {
            recognition: async () => '',
            recognize: async ([part]) => ({1: 'first', 2: 'second', 3: 'tail'}[part.length / 16000]),
          },
          deliver: async (_, params) => {
            attempts.push(params);
            if (attempts.length <= 2) throw new Error(attempts.length === 1 ? 'locked' : 'archived');
            sent.push(params);
          },
          onState() {},
          onError: (error) => errors.push(error.message),
        });
        r.start({key: 'origin'}, async (...args) => {
          await source(...args);
          return async () => { stopped = true; };
        });
        feed(tone(1), gap(10), tone(2), gap(10), tone(3));
        await until(() => r.capture.retry?.kind === 'delivery');
        const stop = r.stop();
        await until(() => stopped && r.pendingText().endsWith('tail'));
        const beforeRetry = r.pendingText();
        r.retry();
        await until(() => r.capture.retry?.kind === 'delivery' && errors.length === 2);
        const afterRefusal = r.pendingText();
        if (sent.length !== 0) throw new Error('later speech passed the refused delivery');
        r.retry();
        await stop;
        return { attempts, sent, errors, beforeRetry, afterRefusal };
        """,
    )
    assert got["beforeRetry"] == got["afterRefusal"] == "first\n\nsecond\n\ntail"
    assert got["errors"] == ["locked", "archived"]
    assert got["attempts"][0] == got["attempts"][1] == got["attempts"][2]
    assert [m.get("text") for m in got["sent"]] == ["first", "second", "tail", None]
    assert [m["realtime"]["state"] for m in got["sent"]] == [
        "open",
        "closing",
        "closing",
        "ended",
    ]
    assert len({m["nonce"] for m in got["sent"]}) == 4


def test_realtime_delivery_retry_keeps_unsent_text_accessible(
    dict_server, mic_page, tmp_path
):
    pg = mic_page
    pg.set_viewport_size({"width": 390, "height": 844})
    watch_mic_track(pg)
    rejection = "in_workflow"
    attempts = []

    def route(ws):
        server = ws.connect_to_server()

        def from_page(message):
            data = json.loads(message)
            params = data.get("params", {})
            if data.get("op") == "session.send" and params.get("realtime"):
                attempts.append(params)
                if rejection and params["realtime"]["state"] != "ended":
                    ws.send(
                        json.dumps(
                            {
                                "t": "reply",
                                "id": data["id"],
                                "error": {
                                    "code": rejection,
                                    "message": "test destination refused speech",
                                },
                            }
                        )
                    )
                    return
            server.send(message)

        ws.on_message(from_page)

    pg.route_web_socket(re.compile(r"/ws"), route)
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    other = spawn(pg)
    origin = spawn(pg)
    press_mic(pg)
    move_to_target(pg, "realtime")
    pg.wait_for_timeout(1100)
    pg.mouse.up()
    pg.wait_for_selector("#realtime-status:not([hidden])")
    pg.click("#realtime-stop")
    pg.wait_for_function("window.testMicTrack.readyState === 'ended'")
    pg.get_by_role("button", name="Retry delivery").wait_for()
    pg.click(f"#tablist .tab[data-id='{other}']")
    pg.wait_for_function("(id) => location.hash === '#s=' + id", arg=other)
    assert len(attempts) == 1 and sends_of(dict_server, origin) == []
    first = attempts[0]
    assert first["log_id"] == origin and "kw=" in first["text"]

    rejection = "archived"
    pg.get_by_role("button", name="Retry delivery").click()
    pg.get_by_text(re.compile("archived: test destination refused speech")).wait_for()
    pg.get_by_role("button", name="View unsent speech").click()
    text = pg.get_by_role("textbox", name="Unsent speech")
    assert text.input_value() == first["text"]
    assert text.get_attribute("readonly") is not None
    pg.screenshot(path=tmp_path / "phone-realtime-unsent.png")
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    assert attempts == [first, first] and sends_of(dict_server, origin) == []

    rejection = None
    pg.get_by_role("button", name="Retry delivery").click()
    pg.wait_for_selector("#realtime-status", state="hidden")
    assert attempts[:3] == [first, first, first]
    assert [a["realtime"]["state"] for a in attempts] == ["closing"] * 3 + ["ended"]
    block, ended = sends_of(dict_server, origin)
    assert block["inbox"][0]["realtime"]["text"] == first["text"]
    assert ended["inbox"][0]["realtime"]["state"] == "ended"
    assert sends_of(dict_server, other) == [] and pg.errors == []


def test_realtime_recovers_speech_refused_while_the_mic_is_live(
    dict_server, page, tmp_path
):
    from .test_workflows_e2e import RESULT, flow

    pg = page
    pg.set_viewport_size({"width": 390, "height": 844})
    # Use a continuous Web Audio track instead of hardware. The real composer
    # still opens the stream and feeds its worklet, segmenter and workers.
    pg.add_init_script("""
        window.testFinalCount = 0;
        const BrowserWorker = window.Worker;
        window.Worker = class extends BrowserWorker {
          constructor(url, ...args) {
            super(url, ...args);
            if (String(url).endsWith('/dictation.worker.js')) {
              this.addEventListener('message', ({ data }) => {
                if (data.type === 'text') window.testFinalCount++;
              });
            }
          }
        };
        navigator.mediaDevices.getUserMedia = async () => {
          const context = new AudioContext();
          const oscillator = context.createOscillator();
          const gain = context.createGain();
          const output = context.createMediaStreamDestination();
          oscillator.connect(gain).connect(output);
          gain.gain.value = 0;
          oscillator.start();
          await context.resume();
          const track = output.stream.getAudioTracks()[0];
          const phrase = (frequency, seconds, delay = 0) => {
            const start = context.currentTime + delay;
            oscillator.frequency.setValueAtTime(frequency, start);
            gain.gain.setValueAtTime(0.3, start);
            gain.gain.setValueAtTime(0, start + seconds);
            return start + seconds;
          };
          window.testMicTrack = track;
          phrase(380, 1.5, 0.55);
          window.testSecondPhrase = () => { window.testPhraseEnd = phrase(590, 2.6); };
          window.testSecondPhraseDone = () => context.currentTime >= window.testPhraseEnd;
          return output.stream;
        };
    """)
    attempts = []

    def sent(frame):
        message = json.loads(frame)
        params = message.get("params", {})
        if message.get("op") == "session.send" and params.get("realtime"):
            attempts.append(params)

    pg.on("websocket", lambda socket: socket.on("framesent", sent))
    pg.goto(dict_server.url)
    pg.wait_for_selector("#a2[data-view=fleet]")
    owner = spawn(
        pg,
        "/mcp workflow_arm " + json.dumps({"definition": flow("/busy 90", RESULT)}),
    )
    card = pg.locator("#entries .wfcard")
    card.get_by_role("button", name="Approve and run").click()
    node_link = card.locator(
        '.wfrow[data-node="one"][data-state="running"] a[href^="#s="]'
    )
    node_link.wait_for()
    origin = node_link.get_attribute("href").removeprefix("#s=")
    node_link.click()
    pg.wait_for_function("(id) => location.hash === '#s=' + id", arg=origin)

    press_mic(pg)
    move_to_target(pg, "realtime")
    pg.mouse.up()
    retry = pg.get_by_role("button", name="Retry delivery")
    retry.wait_for(timeout=22000)
    assert pg.evaluate("window.testMicTrack.readyState") == "live"
    pg.get_by_text(re.compile(r"in_workflow:.*workflow")).wait_for()
    (first,) = attempts
    assert first["log_id"] == origin and first["realtime"]["state"] == "open"
    assert 1.0 <= float(re.match(r"\[(\d+\.\d)s", first["text"])[1]) <= 1.6
    assert not any(r.get("inbox") for r in sends_of(dict_server, origin))
    pg.screenshot(path=tmp_path / "phone-realtime-live-lock.png")

    pg.evaluate("window.testSecondPhrase()")
    pg.wait_for_function("window.testSecondPhraseDone()")
    pg.click("#realtime-stop")
    pg.wait_for_function("window.testMicTrack.readyState === 'ended'", timeout=3000)
    pg.wait_for_function("window.testFinalCount === 2", timeout=5000)
    assert retry.is_visible() and attempts == [first]
    pg.get_by_role("button", name="View unsent speech").click()
    pending = pg.get_by_role("textbox", name="Unsent speech")
    pg.wait_for_function(
        "() => document.querySelector('.realtime-unsent').value.includes('\\n\\n')",
        timeout=5000,
    )
    retained = pending.input_value().split("\n\n")
    assert retained[0] == first["text"]
    assert len(retained) == 2 and retained[1] != retained[0]
    assert 2.4 <= float(re.match(r"\[(\d+\.\d)s", retained[1])[1]) <= 2.7
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()

    pg.click(f"#tablist .tab[data-id='{owner}']")
    card.get_by_role("button", name="Stop", exact=True).click()
    pg.wait_for_selector("#entries .wfcard[data-status=stopped]")
    retry.click()
    pg.wait_for_selector("#realtime-status", state="hidden")
    assert len(attempts) == 4 and attempts[0] == attempts[1]
    assert [a.get("text") for a in attempts[1:]] == retained + [None]
    assert len({a["nonce"] for a in attempts[1:]}) == 3
    delivered = [
        r["inbox"][0]["realtime"]
        for r in sends_of(dict_server, origin)
        if r.get("inbox") and r["inbox"][0].get("realtime")
    ]
    assert [m["text"] for m in delivered] == retained + [""]
    assert [m["state"] for m in delivered] == ["open", "closing", "ended"]
    assert pg.errors == []


def test_the_working_row_types_its_verb_and_counts_the_turns_tokens(server, page):
    """#938: while a turn runs the verb types out letter by letter and the
    counters show the turn's new input and output tokens; they start at zero
    on the next turn. The verb types while no tool runs (#1012)."""
    page.goto(server.url)
    spawn(page)
    # Observe the first turn before it starts. A completed verb stays on
    # screen for several seconds, including across consecutive turns.
    page.evaluate("""() => {
      const row = document.getElementById("working");
      const verb = document.getElementById("working-verb");
      const prefixes = new Set();
      window.workingPrefixes = prefixes;
      new MutationObserver(() => {
        const text = verb.textContent;
        if (!row.hidden && text && text !== "Working…" && "Working…".startsWith(text)) {
          prefixes.add(text);
        }
      }).observe(verb, {childList: true, subtree: true, characterData: true});
    }""")
    page.fill("#input", '/script [["sleep", 2]]')
    page.press("#input", "Enter")
    page.wait_for_function("window.workingPrefixes.size >= 4", timeout=8000)
    turns_done(page, 1)
    page.fill("#input", "/busy 4")
    page.press("#input", "Enter")
    page.wait_for_selector("#working", state="visible")
    page.wait_for_function(
        "document.getElementById('working-out').textContent === '20'"
    )
    assert page.text_content("#working-in") == "10"
    shots = os.environ.get("AEGIS_SHOTS")
    if shots:
        page.locator("#working").screenshot(path=f"{shots}/working-desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.5)
        page.screenshot(path=f"{shots}/working-phone.png")


def test_the_working_row_takes_the_running_calls_glyph_and_verb(server, page):
    """#1012: while a call runs, the working row's title is that call's glyph
    and a verb of what it does, with the counters kept and no call name nor
    parentheses (#1017); a
    call that ends at once keeps the title about two pulses, then the star
    and the general verbs come back."""
    page.goto(server.url)
    spawn(page, "hello")
    page.fill("#input", "/busy 4")
    page.press("#input", "Enter")
    page.wait_for_selector("#working.calling", timeout=5000)
    assert page.query_selector("#working .wcall") is None
    meta = page.text_content("#working .meta")
    assert "(" not in meta and ")" not in meta, meta
    assert page.is_visible("#working-s")
    seen = set()
    for _ in range(25):
        seen.add(page.text_content("#working-verb"))
        time.sleep(0.04)
    assert len(seen) > 3, seen  # it types, not one word drawn at once
    verbs = "Reading Studying Scanning Digesting Exploring Untangling".split()
    assert any(v.startswith(s.rstrip("…")) for s in seen if s for v in verbs), seen
    shots = os.environ.get("AEGIS_SHOTS")
    if shots:
        time.sleep(0.6)
        page.locator("#tr").screenshot(path=f"{shots}/call-title-desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.6)
        page.screenshot(path=f"{shots}/call-title-phone.png")
        page.set_viewport_size({"width": 1280, "height": 800})
    turns_done(page, 2)  # hello's, then busy's

    page.fill("#input", '/script [["toast", {"line": "hi"}], ["sleep", 5]]')
    page.press("#input", "Enter")
    page.wait_for_selector("#working.calling", timeout=5000)
    t0 = time.monotonic()
    page.wait_for_selector("#working:not(.calling)", timeout=6000)
    held = time.monotonic() - t0
    assert 1.5 < held < 4, held  # the quick call held the title, then let go
    assert page.is_visible("#working")
    assert page.errors == []


def test_the_working_row_names_esc_only_where_there_is_a_keyboard(server, browser):
    """#974: a phone has no Esc, so the working row leaves the hint out there;
    a desktop still shows it."""
    for touch, shown in ((False, True), (True, False)):
        ctx = browser.new_context(
            viewport={"width": 390 if touch else 1280, "height": 844},
            has_touch=touch,
            is_mobile=touch,
        )
        pg = ctx.new_page()
        pg.goto(server.url)
        spawn(pg, "hello")
        pg.fill("#input", "/busy 4")
        pg.click("#send")  # Enter is a newline on a phone
        pg.wait_for_selector("#working", state="visible")
        assert pg.is_visible("#working .wesc") is shown
        shots = os.environ.get("AEGIS_SHOTS")
        if shots:
            name = "phone" if touch else "desktop"
            pg.screenshot(path=f"{shots}/esc-hint-{name}.png")
        ctx.close()
