"""The session lineage in a child's environment (#2): ``session_env`` applies and
strips the six names; a session computes them at every start."""

from __future__ import annotations

from pathlib import Path

from aegis.harness import LINEAGE_VARS, Launch, session_env


def launch(**kw) -> Launch:
    defaults = dict(
        cwd=Path("."),
        model="m",
        effort="low",
        permission="full",
        resume_id=None,
        mcp=None,
        system_prompt=None,
        stderr_path=Path("stderr.log"),
        on_line=lambda line: None,
        on_exit=lambda code, tail: None,
    )
    return Launch(**(defaults | kw))


def test_lineage_is_set_and_the_inherited_one_is_stripped():
    base = {"PATH": "/bin", "AEGIS_CONTINUES": "outer", "AEGIS_QUEUE_TASK": "t-outer"}
    env = session_env(launch(log_id="L1", lineage={"AEGIS_SPAWNED_BY": "P1"}), base)
    assert env["AEGIS_SESSION"] == "L1" and env["AEGIS_SPAWNED_BY"] == "P1"
    assert "AEGIS_CONTINUES" not in env and "AEGIS_QUEUE_TASK" not in env
    assert env["PATH"] == "/bin"


def test_a_hosts_env_cannot_forge_lineage():
    env = session_env(
        launch(log_id="L1", env={"AEGIS_CONTINUES": "forged", "X": "1"}), {}
    )
    assert "AEGIS_CONTINUES" not in env and env["X"] == "1"
    env = session_env(
        launch(
            log_id="L1",
            env={"AEGIS_CONTINUES": "forged"},
            lineage={"AEGIS_CONTINUES": "real"},
        ),
        {},
    )
    assert env["AEGIS_CONTINUES"] == "real"


def test_a_probe_launch_is_stripped_too(monkeypatch):
    assert session_env(launch(log_id=None), {"A": "1", "AEGIS_WORKFLOW_RUN": "r"}) == {
        "A": "1"
    }
    for k in LINEAGE_VARS:
        monkeypatch.delenv(k, raising=False)
    assert session_env(launch(log_id=None)) is None  # inherit, nothing to strip
    monkeypatch.setenv("AEGIS_SCHEDULE_RUN", "outer#1")
    env = session_env(launch(log_id=None))
    assert env is not None and "AEGIS_SCHEDULE_RUN" not in env
