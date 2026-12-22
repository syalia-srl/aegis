"""The workplace primer follows the session's scope (#1066)."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis.mcp import primer
from aegis.scopes import ANY, GROUPS, TOOLS, Scope

# SHA-256 of the unscoped primer for this session, without and with the
# browsers paragraph. The baseline includes guidance on file pins.
BASELINE = {
    False: "700ef9d8f279db9aa8e769a6b7369d9a6f0a5aa241935e38657611cea4e26c85",
    True: "4a65b3501f141521b1ad8dd819e46d42552820817954bed7372f513e89af73b3",
}


def text(scope: Scope, browsers: bool = True) -> str:
    s = SimpleNamespace(
        handle="calm-turing-1",
        harness=SimpleNamespace(tool_prefix="mcp__aegis__"),
        spec=SimpleNamespace(scope=scope),
    )
    return primer(s, "vps", Path("/w"), browsers=browsers)


@pytest.mark.parametrize("browsers", [False, True])
def test_the_unscoped_primer_matches_its_baseline(browsers):
    got = hashlib.sha256(
        text(ANY, browsers).split("\n\nDelegation discovery:")[0].encode()
    ).hexdigest()
    assert got == BASELINE[browsers]


def test_a_primer_without_workflows_never_names_them():
    t = text(Scope(TOOLS - GROUPS["workflows"]))
    assert "workflow" not in t.lower()
    assert "queue_enqueue" in t and "\n\n\n" not in t


def test_a_narrow_primer_keeps_only_the_parts_about_its_tools():
    t = text(Scope(frozenset({"turn_end", "plan_update", "toast"})))
    for tool in ("monitor_start", "feed_start", "session_spawn", "queue_enqueue"):
        assert tool not in t
    for tool in ("artifact_create", "browser_open", "secret_send", "help_search"):
        assert tool not in t
    assert "turn_end" in t and "plan_update" in t and "toast" in t
    assert "a live background task, which will" in t
    assert " \n" not in t and "\n\n\n" not in t


def test_discovery_guidance_only_names_available_delegation_tools():
    assert "Read queues_list" in text(ANY)
    assert "Read agents_list" in text(ANY)
    narrow = text(Scope(frozenset({"turn_end", "queue_enqueue"})))
    assert "queues_list" not in narrow and "agents_list" not in narrow


def test_artifact_choice_and_delivery():
    t = text(ANY)
    for phrase in (
        "static Markdown table",
        "file_send",
        "standalone HTML",
        "shared editing",
        "artifact.md",
        "artifact.css",
        "artifact.js",
        "revision=0",
        "Send to Agent",
    ):
        assert phrase in t
    assert "aegis.submit" not in t
