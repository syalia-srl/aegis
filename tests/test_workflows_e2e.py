"""A workflow from arm to done against a real server and fake agents."""

import json

import pytest

from aegis.ops import Caller, OpError

from .conftest import until
from .test_agents import CONFIG, World, mcp, turn


def flow(first: str, second: str) -> str:
    return f"""
id: two-steps
title: Two steps
say: Do one thing, then another.
root:
  seq:
    - agent: {{agent: opus, prompt: {json.dumps(first)},
              result: {{type: object, properties: {{n: {{type: integer}}}}, required: [n]}}}}
      id: one
      say: Do the first thing.
    - agent: {{agent: opus, prompt: {json.dumps(second)}}}
      id: two
      say: Do the second thing.
  say: Both things.
"""


RESULT = mcp("workflow_result", value={"n": 7}, summary="Did it, n is 7.")


@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


async def approve(world, run: str) -> None:
    """Approve as a person does, then let the main agent's approval turn
    (#474) end, so the test's next turn is not read as its answer."""
    await world.app.registry.call("workflow.approve", {"run": run})
    main = world.app.workflows.owner(world.app.workflows.runs[run])

    def told() -> bool:
        return any(
            e["kind"] == "inbox" and "· approved ·" in (e.get("md") or "")
            for e in main.entries()
        )

    await until(lambda: told() and main.status == "idle", timeout=10)


def ok(said: str):
    assert said.startswith("mcp ok: "), said
    return json.loads(said.removeprefix("mcp ok: "))


async def give_up(world, run: str, timeout: float = 30):
    """End a run the way slices 1-3 ended it on a failure: wait until it
    ends or waits on a failure, and answer each failure with fail as its
    main agent would. Returns the ended run."""
    from aegis.ops import Caller

    wf = world.app.workflows

    def failing():
        st = wf.runs[run]
        return [k for k, o in st.open.items() if o["kind"] == "failed"]

    await until(
        lambda: wf.runs[run].status not in ("armed", "running") or failing(),
        timeout=timeout,
    )
    if wf.runs[run].status == "running":
        owner = wf.owner(wf.runs[run])
        await world.app.registry.call(
            "workflow.answer",
            {"run": run, "to": failing()[0], "choice": "fail"},
            Caller("agent", owner.log_id),
        )
    return wf.runs[run]


async def test_a_workflow_runs_after_a_person_approves_it(world):
    main = await world.spawn()
    armed = ok(
        await turn(main, mcp("workflow_arm", definition=flow(RESULT, RESULT), args={}))
    )
    run = armed["run"]
    assert armed["status"] == "armed"
    assert [e["kind"] for e in main.entries()].count("workflow") == 1
    said = await turn(main, mcp("workflow_approve", run=run))
    assert said.startswith("mcp error"), said  # the tool is not served to agents
    await world.app.registry.call("workflow.approve", {"run": run})
    wf = world.app.workflows
    await until(lambda: wf.runs[run].status == "done", timeout=20)
    st = wf.runs[run]
    assert st.nodes["one"].result == {"n": 7}
    assert [r["state"] for r in wf.wire(run)["tree"]] == ["done", "done", "done"]
    assert [s["mark"] for s in st.story] == ["ok", "ok", "ok"]
    for n in st.nodes.values():
        assert n.log_id not in world.app.sessions.sessions  # archived
    await until(
        lambda: any(
            "> from workflow:two-steps · done" in e.get("md", "")
            for e in main.entries()
            if e["kind"] == "inbox"
        ),
        timeout=10,
    )


async def test_a_node_that_ends_without_a_result_is_nudged_then_fails_the_run(world):
    main = await world.spawn()
    armed = ok(
        await turn(
            main,
            mcp("workflow_arm", definition=flow("no result here", RESULT), args={}),
        )
    )
    await world.app.registry.call("workflow.approve", {"run": armed["run"]})
    wf = world.app.workflows
    await give_up(world, armed["run"], 20)
    assert wf.runs[armed["run"]].status == "failed"
    one = wf.runs[armed["run"]].nodes["one"]
    assert one.nudged and "no workflow_result" in one.error
    assert (
        wf.runs[armed["run"]].nodes.get("two") is None
        or wf.runs[armed["run"]].nodes["two"].status == "pending"
    )


async def test_a_result_that_breaks_its_schema_is_refused(world):
    main = await world.spawn()
    bad = mcp("workflow_result", value={"n": "seven"}, summary="Did it.")
    armed = ok(
        await turn(main, mcp("workflow_arm", definition=flow(bad, RESULT), args={}))
    )
    await world.app.registry.call("workflow.approve", {"run": armed["run"]})
    wf = world.app.workflows
    await until(
        lambda: (
            wf.runs[armed["run"]].nodes.get("one")
            and wf.runs[armed["run"]].nodes["one"].log_id
        ),
        timeout=10,
    )
    node = world.app.sessions.sessions[wf.runs[armed["run"]].nodes["one"].log_id]
    await until(
        lambda: any(
            "$.n: expected integer"
            in (e.get("md") or "") + json.dumps(e.get("detail") or {})
            for e in node.entries()
        ),
        timeout=10,
    )


@pytest.mark.quarantine("#778")
async def test_a_restart_mid_run_finishes_the_run(world):
    main = await world.spawn()
    armed = ok(
        await turn(
            main, mcp("workflow_arm", definition=flow("/busy 2", RESULT), args={})
        )
    )
    await world.app.registry.call("workflow.approve", {"run": armed["run"]})
    await until(
        lambda: world.app.workflows.runs[armed["run"]].nodes.get("one"), timeout=10
    )
    await world.restart()
    wf = world.app.workflows
    run = armed["run"]
    assert wf.runs[run].status == "running"
    one = world.app.sessions.sessions[wf.runs[run].nodes["one"].log_id]
    wf.result(one, {"n": 7}, "Did it after the restart.")
    wf.changed()
    await until(lambda: wf.runs[run].status != "running", timeout=30)
    assert wf.runs[run].status == "done", {
        k: (v.status, v.error) for k, v in wf.runs[run].nodes.items()
    }


async def test_a_node_whose_agent_runs_with_read_permission_reports_its_result(world):
    """Reporting a node's result is like turn_end: a read-permission agent
    calls it too, or a review node could never finish."""
    main = await world.spawn()
    definition = flow(RESULT, RESULT).replace("agent: opus", "agent: reviewer", 1)
    armed = ok(await turn(main, mcp("workflow_arm", definition=definition, args={})))
    await world.app.registry.call("workflow.approve", {"run": armed["run"]})
    wf = world.app.workflows
    await until(lambda: wf.runs[armed["run"]].status != "running", timeout=20)
    one = wf.runs[armed["run"]].nodes["one"]
    assert (wf.runs[armed["run"]].status, one.error) == ("done", "")
    assert one.result == {"n": 7}


async def test_a_stop_mid_node_shows_the_node_and_its_seq_stopped(world):
    main = await world.spawn()
    armed = ok(
        await turn(
            main, mcp("workflow_arm", definition=flow("/busy 10", RESULT), args={})
        )
    )
    run = armed["run"]
    await world.app.registry.call("workflow.approve", {"run": run})
    wf = world.app.workflows
    await until(lambda: run in wf.runs and wf.runs[run].nodes.get("one"), timeout=10)
    one = world.app.sessions.sessions[wf.runs[run].nodes["one"].log_id]
    await until(lambda: one.status == "working", timeout=10)
    stopped = await world.app.registry.call("workflow.stop", {"run": run})

    def states(w: dict) -> list:
        return [(r["kind"], r["state"]) for r in w["tree"]]

    want = [("seq", "stopped"), ("agent", "stopped"), ("agent", "pending")]
    assert stopped["status"] == "stopped"
    assert states(stopped) == want
    assert wf.runs[run].nodes["one"].ended is not None
    await until(lambda: one.status != "working", timeout=5)  # interrupted
    with pytest.raises(OpError) as late:  # a result after the stop is refused
        await world.app.registry.call(
            "workflow.result",
            {"value": {"n": 7}, "summary": "Too late."},
            Caller("agent", one.log_id),
        )
    assert late.value.code == "not_a_node"
    await world.restart()
    assert states(world.app.workflows.wire(run)) == want


async def test_file_lock_reports_a_failed_agent_tool_without_attribution(
    world, tmp_path
):
    from .test_file_locks import git

    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    main = await world.spawn()
    locked = await world.app.registry.call(
        "session.send", {"log_id": main.log_id, "text": "/lock pinned.txt"}
    )
    assert locked["selector"] == "pinned.txt"
    await turn(main, "/sh printf changed > pinned.txt; exit 7")
    await until(
        lambda: any(
            "restored. Writer unknown." in (e.get("summary") or "")
            for e in main.entries()
        ),
        timeout=10,
    )
    assert pin.read_text() == "before"
    assert (
        await world.app.registry.call(
            "session.send", {"log_id": main.log_id, "text": "/unlock pinned.txt"}
        )
    )["selector"] == "pinned.txt"


@pytest.mark.parametrize("linked", [False, True])
async def test_file_lock_conflict_is_a_workflow_shell_error(world, tmp_path, linked):
    from .test_file_locks import git

    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    if linked:
        git(tmp_path, "add", "pinned.txt")
        git(
            tmp_path,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "-m",
            "fixture",
        )
        peer = tmp_path / "linked"
        git(tmp_path, "worktree", "add", "--detach", str(peer))
        target = "linked/pinned.txt"
    else:
        target = "pinned.txt"
    await world.app.registry.call("fs.lock", {"path": "pinned.txt", "action": "lock"})
    main = await world.spawn()
    definition = f"""
id: lock-check
title: Lock check
say: Check a changed pin.
root:
  id: change
  say: Change the pinned file.
  sh: printf changed > {target}; exit 7
"""
    run = ok(await turn(main, mcp("workflow_arm", definition=definition, args={})))[
        "run"
    ]
    await world.app.registry.call("workflow.approve", {"run": run})
    result = await give_up(world, run)
    assert result.status == "failed"
    assert any(
        "Shell exited 7. File lock conflict" in str(row) for row in result.story
    ), result.story
    assert pin.read_text() == "before"
    assert (tmp_path / target).read_text() == "before"


async def test_workflow_traces_background_child_that_restores_bytes_and_mtime(
    world, tmp_path
):
    from aegis.file_lock_trace import executable

    from .test_file_locks import git

    if executable() is None:
        pytest.skip("local strace could not trace a child")
    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    baseline_mtime = pin.stat().st_mtime_ns
    await world.app.registry.call("fs.lock", {"path": "pinned.txt", "action": "lock"})
    main = await world.spawn()
    definition = """
id: lock-check
title: Lock check
say: Check a changed pin.
root:
  id: change
  say: Change and restore a pinned file.
  sh: touch -r pinned.txt clock; (printf changed > pinned.txt; printf before > pinned.txt; touch -r clock pinned.txt) & wait
"""
    run = ok(await turn(main, mcp("workflow_arm", definition=definition, args={})))[
        "run"
    ]
    await world.app.registry.call("workflow.approve", {"run": run})
    result = await give_up(world, run)
    assert result.status == "failed"
    assert any(
        "Workflow command wrote" in str(row) and str(pin) in str(row)
        for row in result.story
    )
    assert pin.read_text() == "before"
    assert pin.stat().st_mtime_ns == baseline_mtime


@pytest.mark.slow
async def test_workflow_third_pin_strike_ends_only_its_run(world, tmp_path):
    from aegis.file_lock_trace import executable

    from .test_file_locks import git

    if executable() is None:
        pytest.skip("local strace could not trace a child")
    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    await world.app.registry.call("fs.lock", {"path": "pinned.txt", "action": "lock"})
    main = await world.spawn()
    reader = await world.spawn()
    writer_definition = """
id: lock-writer
title: Lock writer
say: Check and report progress.
root:
  id: check
  say: Try a traced check.
  check:
    sh: touch -r pinned.txt clock; printf edited > pinned.txt; printf before > pinned.txt; touch -r clock pinned.txt; exit 1
    every: 5s
  progress: printf edited > pinned.txt; echo 50
"""
    reader_definition = """
id: lock-reader
title: Lock reader
say: Read while the other run writes.
root:
  id: read
  say: Read the pinned path.
  sh: cat pinned.txt; sleep 6; touch reader-finished
"""
    reader_run = ok(
        await turn(reader, mcp("workflow_arm", definition=reader_definition, args={}))
    )["run"]
    writer_run = ok(
        await turn(main, mcp("workflow_arm", definition=writer_definition, args={}))
    )["run"]
    await world.app.registry.call("workflow.approve", {"run": reader_run})
    await world.app.registry.call("workflow.approve", {"run": writer_run})
    result = await give_up(world, writer_run)
    assert result.status == "failed"
    assert result.pin_strikes == 3
    assert "Third file lock strike" in str(result.story)
    peer = await give_up(world, reader_run)
    assert peer.status == "done"
    assert peer.pin_strikes == 0
    assert (tmp_path / "reader-finished").exists()
    assert pin.read_text() == "before"


async def test_queue_worker_reconciles_before_its_completion_callback(world, tmp_path):
    from .test_file_locks import git

    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    await world.app.registry.call("fs.lock", {"path": "pinned.txt", "action": "lock"})
    owner = await world.spawn()
    result = ok(
        await turn(
            owner,
            mcp(
                "queue_enqueue",
                queue="general",
                payload="/sh printf changed > pinned.txt; exit 7",
            ),
        )
    )
    task = world.app.queues.tasks[result["task_id"]]
    await until(lambda: task.status == "completed", timeout=12)
    assert pin.read_text() == "before"
    entries = world.app.sessions.transcript(task.worker)()["entries"]
    assert any(
        "restored. Writer unknown." in (entry.get("summary") or "") for entry in entries
    )


async def test_workflow_observer_does_not_get_credit_for_external_write(
    world, tmp_path
):
    from .test_file_locks import git

    git(tmp_path, "init")
    pin = tmp_path / "pinned.txt"
    pin.write_text("before")
    await world.app.registry.call("fs.lock", {"path": "pinned.txt", "action": "lock"})
    main = await world.spawn()
    definition = """
id: lock-check
title: Lock check
say: Check for a pin change.
root:
  id: observe
  say: Wait for an external writer before reading the pin.
  sh: touch ready; until test -f observed; do sleep .02; done; cat pinned.txt
"""
    run = ok(await turn(main, mcp("workflow_arm", definition=definition, args={})))[
        "run"
    ]
    await world.app.registry.call("workflow.approve", {"run": run})
    await until((tmp_path / "ready").exists, timeout=5)
    pin.write_text("external")
    (tmp_path / "observed").touch()
    result = await give_up(world, run)
    assert result.status == "failed"
    assert any("restored" in str(row) for row in result.story)
    assert all("Workflow command wrote" not in str(row) for row in result.story)
    assert pin.read_text() == "before"
