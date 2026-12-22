"""Run from this worktree with PYTHONPATH=. uv run python .scratch/phone.py."""
import tempfile
from pathlib import Path
from tests.conftest import fake_claude
from tests.test_browser import CONFIG, Server, browser_slot, playwright
from tests.test_artifact_autosave_browser import create
from tests.test_artifact_bridge_browser import FORM, STYLE, PROGRAM
import os

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    (root / ".aegis.yaml").write_text(CONFIG)
    srv = Server(root, fake_claude.__wrapped__(root)).start()
    try:
        with browser_slot(), playwright.sync_playwright() as pw:
            browser = pw.chromium.launch()
            pg = browser.new_page()
            aid = create(pg, srv, FORM, STYLE, PROGRAM)
            browser.close()
        print(f"Forward 127.0.0.1:{srv.port} to the same loopback port on the phone.",flush=True)
        print(f"Send via secret_send only: {root}/.aegis/state/token",flush=True)
        print(f"Select the Report session, artifact {aid}",flush=True)
        if not os.environ.get("CHECK_FIXTURE"):
            input("Press Enter after the physical test to remove this fixture.")
    finally:
        srv.stop()
