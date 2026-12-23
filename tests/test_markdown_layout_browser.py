"""Full-size Markdown documents use the space below their own toolbars."""

import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .test_artifact_autosave_browser import create
from .test_browser import browser, page, server  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def test_document_fills_pane_and_viewer(server, page):  # noqa: F811
    page.set_viewport_size({"width": 1720, "height": 860})
    text = "Tea, coffee, fruit, bread and milk for the workshop. " * 6
    create(
        page,
        server,
        f"# Supplies\n\nBefore\n\n<table><tr><td>{text}</td></tr></table>\n\nAfter\n",
    )
    stage = page.locator(".markdown-stage")
    expect(stage.locator(".markdown-run iframe")).to_be_visible()
    assert stage.bounding_box()["height"] < 600
    for target in ("dock", "view"):
        page.locator(".acard ." + target).click()
        root = page.locator(".docked" if target == "dock" else "#viewer")
        stage = root.locator(".markdown-stage")
        expect(stage).to_be_visible()
        for mode in ("Interactive", "Source", "Rich Edit"):
            # A second click on Interactive captures state and replaces the
            # iframe asynchronously, even though the old frame is visible.
            button = stage.get_by_role("button", name=mode, exact=True)
            if button.get_attribute("aria-pressed") != "true":
                button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            doc = stage.locator(
                ".markdown-run iframe" if mode == "Interactive" else ".markdown-edit"
            )
            expect(doc).to_be_visible()
            for width, height in [
                (1720, 720),
                (390 if target == "view" else 1720, 1024),
            ]:
                page.set_viewport_size({"width": width, "height": height})
                expect(doc).to_be_visible()
                box, area = doc.bounding_box(), stage.bounding_box()
                assert abs(area["width"] - box["width"]) <= 1
                assert abs(area["y"] + area["height"] - box["y"] - box["height"]) <= 1
                if mode == "Rich Edit":
                    preview = doc.locator(".art-html iframe")
                    expect(preview.content_frame.locator("td")).to_have_text(
                        text.strip()
                    )
                    page.wait_for_function(
                        """f => Math.abs(f.clientHeight -
                            f.contentDocument.body.getBoundingClientRect().height) < 1""",
                        arg=preview.element_handle(),
                        timeout=3000,
                    )
                    if height == 720:
                        wide = preview.bounding_box()["height"]
                    elif target == "view":
                        assert preview.bounding_box()["height"] > wide
                if mode != "Interactive":
                    cm = stage.locator(".cm-editor:visible")
                    assert cm.bounding_box()["height"] >= box["height"] - 21
            if mode == "Rich Edit":
                if folder := os.getenv("AEGIS_MD_SHOTS"):
                    root.screenshot(path=Path(folder) / f"{target}.png")
        if target == "dock":
            page.locator(".docked .undock").click()
            expect(page.locator(".acard .markdown-stage")).to_be_visible()
        else:
            field = stage.locator(".cm-content:visible")
            doc.click(position={"x": 40, "y": box["height"] - 16})
            expect(field).to_be_focused()
            page.keyboard.press("Control+End")
            page.keyboard.insert_text("Line\n" * 100 + "End of document")
            expect(field.get_by_text("End of document")).to_be_in_viewport()
            assert doc.evaluate("e => e.scrollTop") > 0
            assert stage.evaluate("e => e.scrollTop") == 0
    assert not page.errors
