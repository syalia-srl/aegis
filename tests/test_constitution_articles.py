"""The reviewer's per-article commands.

Each test runs ``python -m scripts.constitution verify-article`` the way the
independent reviewer does, from a real checkout, and reads its exit status and
JSON. The deliberate violations live in throwaway git repositories, so the
suite never touches the candidate's own tree.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT)}


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.constitution", *args],
        cwd=cwd or ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )


def article(
    article_id: str, root: Path, *, revision: str = "HEAD"
) -> subprocess.CompletedProcess[str]:
    return run(
        "verify-article",
        article_id,
        "--root",
        str(root),
        "--repository",
        "syalia-srl/aegis",
        "--revision",
        revision,
    )


def payload(process: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(process.stdout)


def repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "base",
        ],
        check=True,
    )
    return path


def test_harness2_passes_on_this_candidate() -> None:
    process = article("HARNESS-2", ROOT)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


def test_harness2_fails_on_a_provider_auth_flow(tmp_path: Path) -> None:
    candidate = repo(tmp_path / "repo")
    source = candidate / "src" / "aegis" / "oauth.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        'AUTHORIZE = "https://provider.example/oauth/authorize"\n'
        'CLIENT_SECRET = "not-a-real-secret"\n'
    )

    process = article("HARNESS-2", candidate)

    assert process.returncode == 1
    reported = payload(process)
    assert reported["status"] == "fail"
    assert "provider auth flow" in reported["reason"]


def scope2_repo(path: Path, *, violating: bool = False) -> Path:
    """A candidate with the three protected files and 49 test cases."""
    candidate = repo(path)
    counts = {
        "test_scope2_cascade.py": 17,
        "test_scope2_workflow.py": 16,
        "test_cascade.py": 16,
    }
    for name, count in counts.items():
        body = [
            "import pytest",
            "",
            '@pytest.mark.parametrize("case", range(' + str(count) + "))",
            "def test_case(case):",
            "    assert case >= 0",
            "",
        ]
        if violating and name == "test_scope2_cascade.py":
            body += [
                "def test_quota_failure_switches_model():",
                "    assert False, 'a quota failure continued on another quota'",
                "",
            ]
        test_file = candidate / "tests" / name
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("\n".join(body))
    return candidate


def test_scope2_passes_on_the_permitted_cases(tmp_path: Path) -> None:
    candidate = scope2_repo(tmp_path / "repo")

    process = article("SCOPE-2", candidate)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


def test_scope2_fails_on_a_deliberate_violation(tmp_path: Path) -> None:
    candidate = scope2_repo(tmp_path / "repo", violating=True)

    process = article("SCOPE-2", candidate)

    assert process.returncode == 1
    reported = payload(process)
    assert reported["status"] == "fail"
    assert "failed" in reported["reason"]


def test_verify2_finds_a_command_for_every_mechanical_article() -> None:
    process = article("VERIFY-2", ROOT)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


def test_a_judgment_article_has_no_mechanical_command() -> None:
    process = article("VERIFY-3", ROOT)

    assert process.returncode == 1
    assert "no mechanical command" in process.stdout
