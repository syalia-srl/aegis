"""Diagnostic-only browser probe for release tabs."""
from pathlib import Path
import pytest
import os

RENAME = """async head => {
    const { Connection } = await import('/static/js/protocol.js');
    const ready = Promise.withResolvers();
    const ws = new Connection('ws://' + location.host + '/ws', {
        onState: (state) => state === 'open' && ready.resolve(),
    });
    const group = head.dataset.group.split('@')[0];
    await ws.connect();
    await ready.promise;
    try { await ws.call('group.rename', {group, name:'Refresh'}); }
    finally { ws.stop(); }
}"""


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_call(item):
    with pytest.MonkeyPatch.context() as mp:
        from playwright.sync_api import Locator, Page
        if item.name.startswith('test_vertical_pointer_drags'):
            pg = item.funcargs["page"]
            old = Locator.bounding_box
            calls = 0
            def measured(loc, *args, **kw):
                nonlocal calls
                if "#tablist .tab.named" in str(loc):
                    calls += 1
                    if calls == 2:
                        prev = loc.element_handle()
                        prev.evaluate(RENAME)
                        pg.wait_for_function('e => !e.isConnected', arg=prev)
                        print('Redraw during geometry read. Old box:', prev.bounding_box(),
                              'new box exists:', bool(old(loc)), flush=True)
                        return prev.bounding_box()
                return old(loc, *args, **kw)
            mp.setattr(Locator, "bounding_box", measured)
            old_wait = Page.wait_for_function
            measures = 0
            def snapshot(page, expr, *args, **kw):
                nonlocal measures
                result = old_wait(page, expr, *args, **kw)
                if "window.dragRows" in expr and "getBoundingClientRect" in expr:
                    measures += 1
                    if measures == 4:
                        loc = pg.locator("#tablist .tab.named")
                        prev = loc.element_handle()
                        prev.evaluate(RENAME)
                        old_wait(page, "e => !e.isConnected", arg=prev)
                        print("Redraw after same-frame snapshot. Old box:", prev.bounding_box(),
                              "new box exists:", bool(old(loc)), flush=True)
                return result
            mp.setattr(Page, "wait_for_function", snapshot)
        if item.name.startswith('test_session_tab_focus_follows'):
            orig = Page.wait_for_function
            def inspect(pg, expr, *args, **kw):
                result = orig(pg, expr, *args, **kw)
                if "document.activeElement.id" in expr:
                    print("Zoom state:", pg.evaluate("[innerWidth,devicePixelRatio,document.activeElement.id]"), flush=True)
                    if os.getenv("RC_TAB_SHOTS"):
                        pg.screenshot(clip={"x":0,"y":0,"width":200,"height":60},path=Path(os.environ["RC_TAB_SHOTS"]) / f"zoom-{pg.evaluate('devicePixelRatio')}.png")
                return result
            mp.setattr(Page, "wait_for_function", inspect)
        yield
