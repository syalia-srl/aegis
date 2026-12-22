"""Host theme variables pin into artifact iframes (#1210).

An author stylesheet that reassigns ``--ink`` with ``!important`` used to be
the mental model of "my page, my colours"; with the skeleton stylesheet kept,
the host must win so dark themes stay readable. Kept out of test_browser.py,
whose server and artifact helpers it borrows.
"""

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .test_browser import (  # noqa: F401
    _artifact,
    browser,
    page,
    canvas_server as server,
    set_theme,
    spawn,
)

pytestmark = [pytest.mark.browser, pytest.mark.slow]

# After ready, append a stylesheet that tries to force light-theme --ink with
# !important (the footgun check() refuses in the draft HTML). #ink / #scheme /
# #secfg report what the page actually paints; #host echoes theme['--ink'].
THEME_PIN = (
    '<button type="button" class="secondary" id="sec">Secondary</button>'
    '<button type="button" id="ok">ok</button>'
    '<span id="host"></span><span id="ink"></span>'
    '<span id="scheme"></span><span id="secfg"></span>',
    # Build the clobber CSS at runtime so artifacts.check does not see a
    # literal ``--ink:`` / ``--muted:`` in the draft (those are refused on send).
    "const tok = (k) => '--' + k;"
    "  host.textContent = (theme && theme[tok('ink')] || '').trim();"
    "  const root = document.documentElement;"
    "  const report = () => {"
    "    const cs = getComputedStyle(root);"
    "    ink.textContent = cs.getPropertyValue(tok('ink')).trim();"
    "    scheme.textContent = cs.colorScheme || '';"
    "    secfg.textContent = getComputedStyle(sec).color;"
    "  };"
    "  const s = document.createElement('style');"
    "  s.textContent = ':root{' + tok('ink') + ':#1a1a1a!important;' + tok('muted') + ':#111!important}';"
    "  document.head.append(s);"
    "  report(); setInterval(report, 50);"
    "  ok.onclick = () => aegis.submit({}, 'ok');",
)


@pytest.mark.parametrize("width", [1440, 390])
def test_host_theme_pins_into_the_frame_over_author_stylesheet_overrides(
    server,  # noqa: F811
    page,  # noqa: F811
    width,
):
    page.goto(server.url)
    page.wait_for_selector("#a2[data-view=fleet]")
    set_theme(page, "cobalt")
    page.set_viewport_size({"width": width, "height": 900})
    spawn(page)
    aid, said = _artifact(page, server, THEME_PIN, 0, title="Review wording")
    assert '"started": true' in said

    host_ink = page.evaluate(
        "getComputedStyle(document.getElementById('a2')).getPropertyValue('--ink').trim()"
    )
    assert host_ink.lower() == "#ededed", host_ink

    inner = page.frame_locator(f".canvas-stage iframe[data-artifact={aid}]")
    # ready saw the same token the host sent (opaque sandbox: read via the frame).
    expect(inner.locator("#host")).to_have_text(re.compile(re.escape(host_ink), re.I))
    # Computed --ink still matches the host after the author !important clobber.
    expect(inner.locator("#ink")).to_have_text(re.compile(re.escape(host_ink), re.I))
    assert inner.locator("#ink").inner_text().lower() != "#1a1a1a"
    expect(inner.locator("#scheme")).to_have_text("dark")

    # button.secondary paints with --ink, not the near-black --on-accent.
    expect(inner.locator("#secfg")).to_have_text("rgb(237, 237, 237)")
    if folder := os.environ.get("AEGIS_CANVAS_SCREENSHOTS"):
        page.screenshot(path=Path(folder) / f"cobalt-canvas-{width}.png")

    # A live theme change is pushed into the open frame.
    page.set_viewport_size({"width": 1440, "height": 900})
    set_theme(page, "ink")
    ink_host = page.evaluate(
        "getComputedStyle(document.getElementById('a2')).getPropertyValue('--ink').trim()"
    )
    assert ink_host.lower() != host_ink.lower()
    expect(inner.locator("#ink")).to_have_text(re.compile(re.escape(ink_host), re.I))
    assert page.errors == []
