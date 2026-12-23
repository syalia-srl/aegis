"""One-off diagnostics. Instrument test calls, leaving application files unchanged."""
from time import perf_counter
from functools import wraps
import os
import pytest


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_call(item):
    with pytest.MonkeyPatch.context() as mp:
        if item.name == "test_document_fills_pane_and_viewer":
            pg = item.funcargs["page"]
            from playwright.sync_api import Locator
            if os.environ.get("RC_UNDOCK"):
                pg.add_init_script("""
                    const send = WebSocket.prototype.send;
                    WebSocket.prototype.send = function(data) {
                        if (typeof data === "string" && data.includes("layout.undock")) {
                            window.delayedUndock = true;
                            setTimeout(() => send.call(this, data), 500);
                            return;
                        }
                        return send.call(this, data);
                    };
                """)
                yield
                assert pg.evaluate("!!window.delayedUndock")
                return
            pg.add_init_script("""
                window.addEventListener("message", e => {
                    if (e.data?.action !== "captured" || !window.holdActive) return;
                    e.stopImmediatePropagation();
                    window.holdActive = false;
                    window.releaseCapture = () => {
                        window.releaseCapture = null;
                        dispatchEvent(new MessageEvent("message", {
                            source:e.source, data:e.data, origin:e.origin
                        }));
                    };
                }, true);
                document.addEventListener("click", e => {
                    if (e.target.closest(".markdown-stage button") &&
                        e.target.textContent === "Interactive" &&
                        e.target.getAttribute("aria-pressed") === "true")
                        window.holdActive = true;
                }, true);
            """)
            old = Locator.bounding_box
            def measured(doc, *args, **kw):
                if ".markdown-run iframe" in str(doc) and pg.evaluate("!!window.releaseCapture"):
                    handle = doc.element_handle()
                    print("Releasing same-mode capture after element resolution", flush=True)
                    pg.evaluate("window.releaseCapture()")
                    print("Old iframe connected:", handle.evaluate("e => e.isConnected"),
                          "new iframe count:", doc.count(), flush=True)
                    return handle.bounding_box()
                return old(doc, *args, **kw)
            mp.setattr(Locator, "bounding_box", measured)
        if item.name.startswith("test_mcp_only_proposes"):
            from aegis import repo_gc
            started = perf_counter()
            def trace(fn):
                @wraps(fn)
                def logged(*args, **kw):
                    t = perf_counter()
                    print(f"{fn.__name__} start {t-started:.3f}s", flush=True)
                    result = fn(*args, **kw)
                    counts = f" refs={len(result[0])} scripts={len(result[1])}" if fn is users else ""
                    print(f"{fn.__name__} end {perf_counter()-started:.3f}s duration={perf_counter()-t:.3f}s{counts}", flush=True)
                    return result
                return logged
            users = repo_gc.users
            mp.setattr(repo_gc, "users", trace(users))
            mp.setattr(repo_gc, "scan", trace(repo_gc.scan))
            orig = item.module.turn
            async def timed_turn(s, text, *args, **kwargs):
                t = perf_counter()
                try:
                    return await orig(s, text, *args, **kwargs)
                finally:
                    print(f"{text.split()[1]} total {perf_counter()-t:.3f}s status={s.status}", flush=True)
            mp.setattr(item.module, "turn", timed_turn)
        yield
