"""The canary's workflow, script and version modes agree (#501).

The issues step was skipped on every run for days because its condition looked
for ``.canary/junit.xml`` while canary.sh writes ``junit-1.xml`` and
``junit-2.xml``: no canary issue was ever opened.
"""

from __future__ import annotations

import io
import re
import sys
import urllib.request
from fnmatch import fnmatch
from pathlib import Path

import pytest
from ruamel.yaml import YAML

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import canary_versions  # noqa: E402

from aegis.harness_versions import ranges  # noqa: E402


def _step(name: str) -> dict:
    wf = YAML(typ="safe").load((REPO / ".github/workflows/canary.yml").read_text())
    return next(s for s in wf["jobs"]["canary"]["steps"] if s.get("name") == name)


def test_the_issues_step_runs_on_the_junit_files_the_script_writes():
    written = re.findall(
        r'\$AEGIS_CANARY_REPORT/(junit[^"]*\.xml)',
        (REPO / "scripts/canary.sh").read_text(),
    )
    assert written, "canary.sh writes no junit file"
    globs = re.findall(r"hashFiles\('\.canary/([^']+)'\)", _step("issues")["if"])
    assert globs
    for name in written:
        assert any(fnmatch(name, g) for g in globs), (name, globs)


def test_the_issues_step_runs_on_a_schedule_and_on_latest_only():
    cond = _step("issues")["if"]
    assert "(inputs.versions || 'latest') == 'latest'" in cond


def test_specs_install_latest_or_an_end_of_the_tested_range():
    # Cursor's range is in the toml, but cursor-agent is not an npm package:
    # npm 404s on its version and the min and max runs died installing it.
    rs = [r for r in ranges().values() if r.harness in canary_versions.CANARY]
    assert {r.harness for r in rs} == {"claude-code", "codex", "opencode", "pi"}
    assert canary_versions.specs("latest") == [f"{r.package}@latest" for r in rs]
    assert canary_versions.specs("max") == [f"{r.package}@{r.max_s}" for r in rs]
    assert canary_versions.specs("min") == [f"{r.package}@{r.min_s}" for r in rs]


def test_cursor_latest_uses_the_official_installer(monkeypatch, capsys):
    def installer(url, *, timeout):
        assert url == "https://cursor.com/install"
        return io.BytesIO(
            b'DOWNLOAD_URL="https://downloads.cursor.com/lab/2026.12.23-045d656/${OS}/${ARCH}/agent-cli-package.tar.gz"'
        )

    monkeypatch.setattr(urllib.request, "urlopen", installer)
    canary_versions.main(["cursor-build", "latest"])
    assert capsys.readouterr().out == "2026.12.23-045d656\n"


def test_cursor_bounds_work_offline_but_latest_requires_a_build(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("a pinned build must not fetch the installer")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected)
    cursor = ranges()["cursor"]
    for mode, build in (("min", cursor.min_s), ("max", cursor.max_s)):
        canary_versions.main(["cursor-build", mode])
        assert capsys.readouterr().out == build + "\n"

    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b"no build")
    )
    with pytest.raises(ValueError, match="Cursor installer"):
        canary_versions.main(["cursor-build", "latest"])
