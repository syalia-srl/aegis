"""Canvas shared state and recovery in direct and linked Chromium windows."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from .test_browser import (  # noqa: F401
    PICK,
    _artifact,
    browser,
    historical_server,
    linked,
    page,
    spawn,
    turns_done,
)
from .test_canvas_document_browser import capture, host_call

pytestmark = [pytest.mark.browser, pytest.mark.slow]

MARKUP = """
<label>Draft <input id=draft></label>
<button id=save>Save draft</button>
<button id=reconcile>Reconcile and save</button>
<button id=no-base>Save without base</button>
<button id=invalid>Save invalid JSON</button>
<p><output id=current></output> <output id=result></output></p>
"""

SCRIPT = """
const draft = document.getElementById("draft");
const current = document.getElementById("current");
const result = document.getElementById("result");
let base, version, data;
const show = (value, number) => {
  data = value;
  version = number;
  current.textContent = JSON.stringify([number, value, "APP"]);
};
aegis.ready((data, theme, version) => {
  if (!Object.keys(theme).length) throw Error("Theme missing");
  show(data, version);
});
aegis.onState(show);
draft.oninput = () => { base ??= version; };
document.getElementById("save").onclick = async () => {
  const saved = await aegis.state(draft.value, { base });
  result.textContent = JSON.stringify(saved);
  if (saved.status === "ok") {
    show(draft.value, saved.version);
    base = undefined;
  }
};
document.getElementById("reconcile").onclick = async () => {
  const combined = data + "+" + draft.value;
  const saved = await aegis.state(combined, { base: version });
  result.textContent = JSON.stringify(saved);
  if (saved.status === "ok") show(combined, saved.version);
};
document.getElementById("no-base").onclick = async () => {
  try { await aegis.state(false); } catch { result.textContent = "Base required"; }
};
document.getElementById("invalid").onclick = async () => {
  try { await aegis.state({ value: NaN }, { base: version }); }
  catch { result.textContent = "Invalid JSON"; }
};
"""


INCOMPATIBLE_SCRIPT = SCRIPT.replace(
    "show(data, version);",
    'if (data !== false) return {status: "incompatible"}; show(data, version);',
)


def test_shared_state_deferred_reload_and_recovery(linked, browser):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    phone = browser.new_page(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    desktop.goto(linked.beta.url)
    desktop.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(desktop)

    def mcp(turn, op, args):
        desktop.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        desktop.locator("#input").press("Enter")
        turns_done(desktop, turn)
        return desktop.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(
            1, "artifact_create", {"title": "Shared state", "state": False}
        ).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    Path(draft["paths"]["artifact.md"]).write_text(MARKUP)
    Path(draft["paths"]["artifact.js"]).write_text(INCOMPATIBLE_SCRIPT)
    mcp(2, "artifact_send", {"id": aid})

    def host(op, **params):
        return host_call(linked.beta, op, {"log_id": lid, "artifact_id": aid, **params})

    def edit(base, suffix, old, new):
        return host(
            "canvas.source.edit",
            base=base,
            request_id=str(uuid4()),
            patches=[
                {
                    "file": "artifact." + suffix,
                    "start_byte": 0,
                    "end_byte": len(old.encode()),
                    "text": new,
                }
            ],
        )["revision"]

    def stage(window):
        return window.locator(f'.row[data-id="{aid}"] .canvas-v5')

    def frame(window):
        return stage(window).frame_locator("iframe[data-canvas-frame]")

    def current(window, version, value, app="APP"):
        expect(frame(window).locator("#current")).to_have_text(
            json.dumps([version, value, app], separators=(",", ":"))
        )

    def click(window, name, *, trusted=False):
        stage(window).scroll_into_view_if_needed()
        root = stage(window) if trusted else frame(window)
        control = root.get_by_role("button", name=name, exact=True)
        if window == phone:
            control.tap()
        else:
            control.click()

    def fill(window, value):
        stage(window).scroll_into_view_if_needed()
        frame(window).locator("#draft").fill(value, timeout=8000)

    def save(window, value):
        fill(window, value)
        click(window, "Save draft")

    def reopen(window, url, key):
        window.goto(url)
        tab = window.locator(f"#tablist .tab[data-id='{key}']")
        expect(tab).to_be_visible(timeout=15000)
        tab.click()

    def turns():
        return desktop.locator(".row.sys .body").filter(has_text="done in").count()

    current(desktop, 0, False)
    expect(stage(desktop)).to_have_attribute("data-revision", "1")
    assert edit(1, "js", INCOMPATIBLE_SCRIPT, SCRIPT) == 2
    expect(stage(desktop)).to_have_attribute("data-published-revision", "2")
    click(desktop, "Reload Canvas", trusted=True)
    expect(stage(desktop)).to_have_attribute("data-revision", "2")
    click(desktop, "Save without base")
    expect(frame(desktop).locator("#result")).to_have_text("Base required")
    click(desktop, "Save invalid JSON")
    expect(frame(desktop).locator("#result")).to_have_text("Invalid JSON")
    current(desktop, 0, False)
    for number in range(1, 6):
        save(desktop, str(number))
        current(desktop, number, str(number))
    reopen(phone, linked.alpha.url, "beta/" + lid)
    current(phone, 5, "5")
    fill(phone, "phone")
    save(desktop, "desktop")
    current(phone, 6, "desktop")
    click(phone, "Save draft")
    expect(frame(phone).locator("#result")).to_have_text(
        '{"status":"conflict","data":"desktop","version":6}'
    )
    expect(frame(phone).locator("#draft")).to_have_value("phone")
    click(phone, "Reconcile and save")
    for window in (desktop, phone):
        current(window, 7, "desktop+phone")
    assert turns() == 2
    assert len(host("canvas.source.read")["history"]) == 2
    print(
        "Both windows reached v7 after linked draft conflict at base 5 and reconciliation at v6"
    )
    frame(phone).locator("#current").scroll_into_view_if_needed()
    expect(frame(phone).locator("#current")).to_be_in_viewport()
    capture(phone, "shared-state-v7-phone")

    css = ""
    for base in range(2, 20):
        newer = f"p {{ padding-left: {base}px }}"
        assert edit(base, "css", css, newer) == base + 1
        css = newer
    for window in (desktop, phone):
        expect(stage(window)).to_have_attribute("data-revision", "20")
        current(window, 7, "desktop+phone")
    expect(frame(phone).locator("#draft")).to_have_value("phone")

    new_script = SCRIPT.replace('"APP"', '"NEW"')
    assert edit(20, "js", SCRIPT, new_script) == 21
    for window in (desktop, phone):
        expect(stage(window)).to_have_attribute("data-published-revision", "21")
        expect(stage(window)).to_have_attribute("data-revision", "20")
        current(window, 7, "desktop+phone")
    capture(desktop, "r20-running-r21-published")
    click(desktop, "Reload Canvas", trusted=True)
    current(desktop, 7, "desktop+phone", "NEW")
    expect(stage(desktop)).to_have_attribute("data-revision", "21")
    save(phone, "late proposal")
    expect(frame(phone).locator("#result")).to_have_text('{"status":"reload_required"}')
    assert turns() == 2
    print(
        "CSS adopted in place through r20; r21 required reload and the linked r20 write was rejected"
    )

    restored_source = host(
        "canvas.source.restore", base=21, revision=1, request_id=str(uuid4())
    )
    assert restored_source["revision"] == 22
    expect(stage(desktop)).to_have_attribute("data-published-revision", "22")
    click(desktop, "Reload Canvas", trusted=True)
    reset = "Reset to initial state"
    restore = "Restore previous code and state"
    expect(stage(desktop).get_by_role("button", name=reset)).to_be_visible()
    capture(desktop, "incompatible-desktop")
    # Keep the failure across a fresh owner process, then inspect it through the link.
    linked.stop()
    linked.beta.start()
    linked.alpha.start()
    reopen(phone, linked.alpha.url, "beta/" + lid)
    recovery_button = stage(phone).get_by_role("button", name=restore)
    recovery_button.scroll_into_view_if_needed()
    expect(recovery_button).to_be_in_viewport()
    capture(phone, "incompatible-phone-after-restart")
    click(phone, restore, trusted=True)
    current(phone, 8, "desktop+phone", "NEW")
    history = host("canvas.source.read")["history"]
    assert history[-1]["id"] == 23 and history[-1]["restored_from"] == 21
    assert history[-1]["author"]["kind"] == "person" and history[-1]["author"]["link"]
    assert [row["id"] for row in history] == list(range(1, 24))

    held = []

    def proxy(ws):
        upstream = ws.connect_to_server()

        def send(raw):
            message = json.loads(raw)
            if (
                message.get("op") == "canvas.runtime.recover"
                and message["params"]["action"] == "restore"
            ):
                held.append((upstream, raw))
                return
            upstream.send(raw)

        ws.on_message(send)

    desktop.route_web_socket("**/ws", proxy)
    reopen(desktop, linked.beta.url, lid)
    current(desktop, 8, "desktop+phone", "NEW")

    failed = "throw Error('Synthetic startup failure');"
    assert edit(23, "js", new_script, failed) == 24
    expect(stage(desktop)).to_have_attribute("data-published-revision", "24")
    click(desktop, "Reload Canvas", trusted=True)
    expect(stage(desktop).get_by_role("status")).to_contain_text(
        "Canvas could not start"
    )
    capture(desktop, "startup-failed-desktop")
    # The person chooses restore at r24, but a repair wins the race to the owner.
    click(desktop, restore, trusted=True)
    expect(stage(desktop).get_by_role("button", name=restore)).to_be_disabled()
    assert edit(24, "js", failed, INCOMPATIBLE_SCRIPT) == 25
    upstream, raw = held.pop()
    assert json.loads(raw)["params"]["expected_revision"] == 24
    upstream.send(raw)
    expect(stage(desktop).get_by_role("status")).to_contain_text(
        "Revision 25 was published after revision 24 failed. Reset keeps the newer code."
    )
    expect(
        stage(desktop).get_by_role(
            "button", name="Replace revision 25 with previous code and state"
        )
    ).to_be_visible()
    expect(stage(desktop).get_by_role("button", name=restore)).to_have_count(0)
    click(desktop, reset, trusted=True)
    current(desktop, 9, False)
    expect(stage(desktop)).to_have_attribute("data-revision", "25")
    assert turns() == 2
    ledger = linked.beta.root / ".aegis/state/canvas-v5" / lid / f"{aid}.json"
    stored = json.loads(ledger.read_text())
    assert any(
        snapshot["data"] == "desktop+phone"
        for snapshot in stored["runtime"]["recovery"]
    )
    assert len(stored["revisions"]) == 25
    assert stored["revisions"][21]["restored_from"] == 1
    expect(desktop.locator(".row.inbox")).to_have_count(0)
    expect(phone.locator(".row.inbox")).to_have_count(0)
    print(
        "Incompatible recovery survived restart, restoration recorded linked person at r23, and reset preserved the snapshot"
    )


def test_historical_bridge_reopens_after_serve_restart(historical_server, page):  # noqa: F811
    page.goto(historical_server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(page)
    aid, _ = _artifact(page, historical_server, PICK, 0)
    historical_server.stop()
    # Read the already-persisted historical record in the stock entry point.
    historical_server.historical = False
    historical_server.start()
    page.goto(f"{historical_server.url}#s={lid}")
    selector = f"iframe[data-artifact='{aid}']"
    expect(page.locator(selector)).to_have_attribute("sandbox", "allow-scripts")
    inner = page.frame_locator(selector)
    expect(inner.locator("#st")).to_have_text("{}")
    inner.locator("#b").click()
    expect(page.locator(".row.inbox .from")).to_contain_text(f"artifact:{aid} · submit")


@pytest.mark.parametrize("interactive", [False, True])
def test_canvas_adopts_prose_without_reload(linked, browser, interactive):  # noqa: F811
    desktop = browser.new_page(viewport={"width": 1280, "height": 900})
    desktop.goto(linked.beta.url)
    desktop.wait_for_selector("#a2[data-view=fleet]")
    lid = spawn(desktop)

    def mcp(turn, op, args):
        desktop.locator("#input").fill(f"/mcp {op} {json.dumps(args)}")
        desktop.locator("#input").press("Enter")
        turns_done(desktop, turn)
        return desktop.locator(".row.prose .md").last.text_content().strip()

    draft = json.loads(
        mcp(
            1, "artifact_create", {"title": "Proofreading", "state": False}
        ).removeprefix("mcp ok: ")
    )
    aid = draft["id"]
    prose = "# First heading\n\nOriginal paragraph.\n\n"
    Path(draft["paths"]["artifact.md"]).write_text(
        prose + (MARKUP if interactive else "")
    )
    if interactive:
        Path(draft["paths"]["artifact.js"]).write_text(
            SCRIPT
            + """
            const generated = document.createElement("p");
            generated.id = "generated";
            generated.textContent = "Original paragraph.";
            document.body.appendChild(generated);
            document.getElementById("reconcile").onclick = () => {
              document.querySelector("h1").textContent = "Live heading";
            };
            """
        )
    mcp(2, "artifact_send", {"id": aid})

    def stage(window):
        return window.locator(f'.row[data-id="{aid}"] .canvas-v5')

    windows = [desktop]
    if interactive:
        phone = browser.new_page(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
        )
        phone.goto(linked.alpha.url)
        phone.locator(f"#tablist .tab[data-id='beta/{lid}']").click(timeout=15000)
        windows.append(phone)
    for index, window in enumerate(windows):
        view = stage(window)
        expect(view).to_have_attribute("data-revision", "1")
        frame = view.frame_locator("iframe[data-canvas-frame]")
        if interactive:
            field = frame.locator("#draft")
            field.fill(f"draft {index}")
            field.evaluate("(node) => node.setSelectionRange(1, 4)")
            expect(frame.locator("#current")).to_have_text('[0,false,"APP"]')

    def edit(base, before, after, *, css=None):
        patches = [
            {
                "file": "artifact.md",
                "start_byte": 0,
                "end_byte": len(before),
                "text": after,
            }
        ]
        if css is not None:
            patches.append(
                {"file": "artifact.css", "start_byte": 0, "end_byte": 0, "text": css}
            )
        result = host_call(
            linked.beta,
            "canvas.source.edit",
            {
                "log_id": lid,
                "artifact_id": aid,
                "base": base,
                "request_id": str(uuid4()),
                "patches": patches,
            },
        )
        assert result["revision"] == base + 1

    phone_field = None
    if interactive:
        phone_field = (
            stage(phone).frame_locator("iframe[data-canvas-frame]").locator("#draft")
        )
        phone_field.dispatch_event("compositionstart")
    corrected = "# Corrected heading\n\nCorrected paragraph.\n\n"
    edit(1, prose, corrected)
    if phone_field is not None:
        expect(stage(phone).get_by_role("button", name="Reload Canvas")).to_be_visible()
        expect(stage(phone)).to_have_attribute("data-revision", "1")
        expect(phone_field).to_have_value("draft 1")
        phone_field.dispatch_event("compositionend")
    for index, window in enumerate(windows):
        view = stage(window)
        expect(view).to_have_attribute("data-published-revision", "2")
        frame = view.frame_locator("iframe[data-canvas-frame]")
        capture(window, f"prose-observed-{interactive}-{index}")
        expect(frame.get_by_role("heading")).to_have_text(
            "Corrected heading", timeout=2500
        )
        expect(frame.get_by_text("Corrected paragraph.")).to_be_visible()
        expect(view).to_have_attribute("data-revision", "2")
        expect(view).to_have_attribute("data-mode", "interact")
        if interactive:
            field = frame.locator("#draft")
            expect(field).to_have_value(f"draft {index}")
            expect(field).to_be_focused()
            assert field.evaluate(
                "(node) => [node.selectionStart, node.selectionEnd]"
            ) == [1, 4]
            expect(frame.locator("#current")).to_have_text('[0,false,"APP"]')
            expect(frame.locator("#generated")).to_have_text("Original paragraph.")
        capture(window, f"prose-adopted-{interactive}-{index}")
    if interactive:
        frame = stage(desktop).frame_locator("iframe[data-canvas-frame]")
        frame.locator("#reconcile").click()
        expect(frame.get_by_role("heading")).to_have_text("Live heading")
        edit(
            2,
            corrected,
            "# Another heading\n\nAnother paragraph.\n\n",
            css="h1 {color: rgb(255, 0, 0)}",
        )
        expect(
            stage(desktop).get_by_role("button", name="Reload Canvas")
        ).to_be_visible()
        expect(stage(desktop)).to_have_attribute("data-revision", "2")
        expect(frame.get_by_role("heading")).to_have_text("Live heading")
        expect(frame.get_by_role("heading")).not_to_have_css("color", "rgb(255, 0, 0)")
        expect(frame.get_by_text("Corrected paragraph.")).to_be_visible()
        expect(stage(phone)).to_have_attribute("data-revision", "3")
        capture(desktop, "prose-ambiguous-reload-desktop")
    assert desktop.locator(".row.sys .body").filter(has_text="done in").count() == 2
