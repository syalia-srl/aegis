# Session lineage env Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every process aegis starts for a session carries six documented lineage variables (`AEGIS_CONTINUES`, `AEGIS_SPAWNED_BY`, `AEGIS_SPAWNED_FROM`, `AEGIS_QUEUE_TASK`, `AEGIS_WORKFLOW_RUN`, `AEGIS_SCHEDULE_RUN`), set when they apply and absent otherwise.

**Architecture:** `Session._start_process` computes a lineage mapping from its own state (spec, `worker`, `workflow`, `schedule`) plus one Host lookup (a workflow run's schedule origin), and passes it in a new `Launch.lineage` field. `harness.session_env`, which every harness uses to build its child's environment, strips the six names from everything it inherits and adds the mapping last.

**Tech Stack:** Python 3.13, pytest (asyncio), the fake claude in `tests/fake_claude.py`, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-11-session-lineage-env-design.html` (reviewed: `docs/superpowers/specs/reviews/2026-12-11-session-lineage-env-design.html.review.md`)

## Global Constraints

- Values are log ids, never handles; `AEGIS_SPAWNED_FROM` is `handle@server` (or `person@server`) as `spec.spawned_from` holds it; `AEGIS_SCHEDULE_RUN` is `<name>#<run>`.
- A variable that does not apply is absent, never empty: `session_env` strips all six from the inherited base and from `launch.env`, also for a `Launch` without a log id.
- Values are read at every process start (no caching on the session).
- No node variable, no change to `session_list`, the meta's shape or the workflow tag.
- Every icon/help/changelog rule of AGENTS.md applies: help page under `src/aegis/help/`, fragment in `changelog.d/`, `make lint-docs` green.
- Commits: conventional, English, named paths only (`git commit -- <paths>`), never amend, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A server that itself runs inside an aegis session (its `os.environ` carries lineage): a person's session must get none of the six. → Task 2, `test_the_servers_own_lineage_does_not_leak`.
2. A probe `Launch` (no log id) under such a server: must not carry the outer lineage. → Task 1, `test_a_probe_launch_is_stripped_too`.
3. A host's spawn env (`launch.env`, #959) naming a lineage variable: must not forge or leak it. → Task 1, `test_a_hosts_env_cannot_forge_lineage`.
4. A node of a workflow a schedule launched: must carry `AEGIS_SCHEDULE_RUN` although the node has no `schedule`. → Task 2, `test_a_node_of_a_scheduled_workflow_names_the_schedule_run`.
5. A queue worker started by an enqueuer: must carry `AEGIS_QUEUE_TASK` and no `AEGIS_SPAWNED_BY` (`started_by` is not exported). → Task 2, `test_a_queue_worker_names_its_task`.

A reused workflow node needs no test of its own: reuse starts no process, so its environment is the one its first node's test already reads.

---

### Task 1: `session_env` applies and strips the lineage

**Files:**
- Modify: `src/aegis/harness.py` (`Launch` dataclass near line 89; constants near line 122; `session_env` at line 132)
- Test: `tests/test_lineage_env.py` (create)

**Interfaces:**
- Produces: `harness.LINEAGE_VARS: tuple[str, ...]` = `("AEGIS_CONTINUES", "AEGIS_SPAWNED_BY", "AEGIS_SPAWNED_FROM", "AEGIS_QUEUE_TASK", "AEGIS_WORKFLOW_RUN", "AEGIS_SCHEDULE_RUN")`, one constant per name beside `SESSION_VAR` (`CONTINUES_VAR`, `SPAWNED_BY_VAR`, `SPAWNED_FROM_VAR`, `QUEUE_TASK_VAR`, `WORKFLOW_RUN_VAR`, `SCHEDULE_RUN_VAR`); `Launch.lineage: Mapping[str, str] = field(default_factory=dict)`.

- [x] **Step 1: Write the failing unit tests** in `tests/test_lineage_env.py`, building a `Launch` the way an existing test does (copy the minimal construction from `tests/test_session_codex.py` or give every required field a dummy):

```python
def test_lineage_is_set_and_the_inherited_one_is_stripped():
    base = {"PATH": "/bin", "AEGIS_CONTINUES": "outer", "AEGIS_QUEUE_TASK": "t-outer"}
    env = session_env(launch(log_id="L1", lineage={"AEGIS_SPAWNED_BY": "P1"}), base)
    assert env["AEGIS_SESSION"] == "L1" and env["AEGIS_SPAWNED_BY"] == "P1"
    assert "AEGIS_CONTINUES" not in env and "AEGIS_QUEUE_TASK" not in env
    assert env["PATH"] == "/bin"

def test_a_hosts_env_cannot_forge_lineage():
    env = session_env(launch(log_id="L1", env={"AEGIS_CONTINUES": "forged", "X": "1"}), {})
    assert "AEGIS_CONTINUES" not in env and env["X"] == "1"
    env = session_env(launch(log_id="L1", env={"AEGIS_CONTINUES": "forged"},
                             lineage={"AEGIS_CONTINUES": "real"}), {})
    assert env["AEGIS_CONTINUES"] == "real"

def test_a_probe_launch_is_stripped_too(monkeypatch):
    assert session_env(launch(log_id=None), {"A": "1", "AEGIS_WORKFLOW_RUN": "r"}) == {"A": "1"}
    for k in LINEAGE_VARS:
        monkeypatch.delenv(k, raising=False)
    assert session_env(launch(log_id=None)) is None  # inherit, nothing to strip
    monkeypatch.setenv("AEGIS_SCHEDULE_RUN", "outer#1")
    env = session_env(launch(log_id=None))
    assert env is not None and "AEGIS_SCHEDULE_RUN" not in env
```

- [x] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_lineage_env.py -q`
Expected: FAIL (`ImportError: LINEAGE_VARS` / unexpected keyword `lineage`).

- [x] **Step 3: Implement** the constants, `Launch.lineage`, and `session_env(launch, base=None) -> dict[str, str] | None`: source = `os.environ` when `base` is None; without a log id return None when `base` is None and no lineage name is in `os.environ`, else the source minus the six; with a log id, `{**source minus six, **launch.env minus six, **launch.lineage, SESSION_VAR: log_id}` then the MCP pair as today. Update the docstring and the `log_id` field comment to say the lineage rides with it.

- [x] **Step 4: Run the tests and the harness neighbours**

Run: `uv run pytest tests/test_lineage_env.py tests/test_harness.py tests/test_session_codex.py tests/test_pi_process.py tests/test_web_process.py tests/test_opencode_sweep.py -q`
Expected: all pass.

- [x] **Step 5: Commit** `src/aegis/harness.py tests/test_lineage_env.py` as `feat(harness): session_env carries and strips the session lineage (#2)`.

### Task 2: a session computes its lineage at every start

**Files:**
- Modify: `src/aegis/session.py` (`Host` near line 139: new method; `Session`: new method; `_start_process` `Launch(...)` near line 1000)
- Modify: `src/aegis/registry.py` (Host implementation near line 214)
- Modify: `tests/fake_claude.py` (header doc near line 31; `main` near line 1149)
- Test: `tests/test_lineage_env.py` (append)

**Interfaces:**
- Consumes: `harness.LINEAGE_VARS` and the six constants, `Launch.lineage` (Task 1).
- Produces: `Host.run_schedule(self, run: str) -> str | None` (default None); `Registry.run_schedule(run)` returns `f"{o['name']}#{o['run']}"` when `self.workflows.runs[run].launch` has `by == "schedule"`, else None (also None when `self.workflows` is None or the run is unknown); `Session.lineage(self) -> dict[str, str]`.

- [x] **Step 1: Teach the fake claude to log its environment.** At the start of `main()`, when `FAKE_CLAUDE_ENV_LOG` is set, append one JSON line `{k: v for k, v in os.environ.items() if k == "AEGIS_SESSION" or k in LINEAGE}` (a literal tuple of the six names; the fake imports nothing from aegis). Document it in the header beside `/env NAME`.

- [x] **Step 2: Write the failing real-app tests**, appended to `tests/test_lineage_env.py`. Fixtures: `world` as in `tests/test_handoff_tool.py`; `env_log(tmp_path, monkeypatch)` sets `FAKE_CLAUDE_ENV_LOG` and returns the path; helper `envs(path, log_id) -> list[dict]` (records whose `AEGIS_SESSION == log_id`, waits with `until` for at least one); `LIN(rec) = {k: v for k, v in rec.items() if k != "AEGIS_SESSION"}`. Each test asserts the whole lineage dict of the session's first record:

| test | how | expected lineage |
|---|---|---|
| `test_a_persons_session_has_none` | `world.spawn()` | `{}` |
| `test_the_servers_own_lineage_does_not_leak` | `monkeypatch.setenv` all six to `"outer"`, then `world.spawn()` | `{}` |
| `test_an_agent_spawn_names_its_parent` | `turn(a, mcp("session_spawn", agent="opus"))`, child = the session whose `spec.spawned_by == a.log_id` | `{"AEGIS_SPAWNED_BY": a.log_id}` |
| `test_a_continuation_names_the_session_it_continues` | `turn(a, mcp("session_handoff", msg="go on"))`, `successor` as in `test_handoff_tool.py` | `{"AEGIS_CONTINUES": a.log_id}` |
| `test_a_queue_worker_names_its_task` | `turn(a, mcp("queue_enqueue", queue="general", payload="hello"))`, worker = `world.app.queues.tasks[id].worker` | `{"AEGIS_QUEUE_TASK": id}` |
| `test_a_workflow_node_names_its_run` | `flow(RESULT, RESULT)` from `test_workflows_e2e`, arm + `registry.call("workflow.approve")`, wait `done`, nodes `one` and `two` | `{"AEGIS_WORKFLOW_RUN": run, "AEGIS_SPAWNED_BY": main.log_id}` |
| `test_a_scheduled_session_and_its_child_name_the_schedule_run` | `create(world, "nightly", mcp("session_spawn", agent="opus"))`, `frozen`/`tick` from `test_schedules_e2e`, `ses` = the fired session, child = `spec.spawned_by == ses.log_id` | ses: `{"AEGIS_SCHEDULE_RUN": f"nightly#{ses.schedule['run']}"}`; child: that plus `AEGIS_SPAWNED_BY: ses.log_id` |
| `test_a_node_of_a_scheduled_workflow_names_the_schedule_run` | save `flow(RESULT, RESULT)` with `world.app.saved.save(text, world.app.workflows._agents(), BY)`, schedule prompt `"/workflow two-steps go [[slow]]"`, tick, `TOKEN` from the launch turn, `world.app.workflows.arm_launched(ses, "two-steps", {}, tok)`, wait `done`, node `one` | `{"AEGIS_WORKFLOW_RUN": st.run, "AEGIS_SPAWNED_BY": ses.log_id, "AEGIS_SCHEDULE_RUN": f"nightly#{ses.schedule['run']}"}` |
| `test_a_spawn_from_a_linked_server_names_its_asker` | `world.spawn()`, then `s.spec = dataclasses.replace(s.spec, spawned_from="calm-hopper@far")`, restart its process (`registry.call("session.restart", {"log_id": ...})` or the op the restart tests use), read its last record | `{"AEGIS_SPAWNED_FROM": "calm-hopper@far"}` |

- [x] **Step 3: Run them to see them fail**

Run: `uv run pytest tests/test_lineage_env.py -q`
Expected: the real-app tests FAIL on the expected dicts (lineage missing); the person and leak tests already pass after Task 1.

- [x] **Step 4: Implement** `Host.run_schedule`, `Registry.run_schedule`, and `Session.lineage()`: `spec.continues`, `spec.spawned_by`, `spec.spawned_from`, `(self.worker or {}).get("task_id")`, `(self.workflow or {}).get("run")`, and the schedule run from `self.schedule` (`f"{name}#{run}"`) or else `self._host.run_schedule(workflow run)`; drop falsy values. Pass `lineage=self.lineage()` to the `Launch` in `_start_process`. `worker`/`workflow`/`schedule` are set before the first start (they come in through `Registry.spawn`); if a test shows otherwise, compute at start anyway, as written.

- [x] **Step 5: Run the tests and their neighbours**

Run: `uv run pytest tests/test_lineage_env.py tests/test_handoff_tool.py tests/test_workflows_e2e.py tests/test_schedules_workflows.py tests/test_schedules_e2e.py tests/test_queues.py tests/test_claude_login.py -q`
Expected: all pass.

- [x] **Step 6: Commit** `src/aegis/session.py src/aegis/registry.py tests/fake_claude.py tests/test_lineage_env.py` as `feat(session): export the session lineage to its processes (#2)`.

### Task 3: document the interface

**Files:**
- Modify: `src/aegis/help/sessions.md` (new `## A session's environment`, before `## Context and the cache`)
- Modify: `src/aegis/help/commands.md:176` (one sentence linking that section)
- Modify: `DESIGN.md` (a paragraph after the one on `AEGIS_MCP_URL`, near line 478)
- Create: `changelog.d/1244-session-lineage-env.added.md`

- [x] **Step 1: Write the help section**: `AEGIS_SESSION` and the six in a table (value, when set, exactly as spec §03 with its review edits: schedule inheritance only through session_spawn and to a scheduled workflow's nodes; a worker or a continuation carries its own variable instead); then the rules: absent never empty, read at each process start (after a parent hands off, a child names the new parent from its next start), the workflow node is in the `> from workflow:… · node …` header of the message that starts each step, and the registry file stays private. One example of a hook reading them (`[ -n "$AEGIS_QUEUE_TASK" ] && …`). Codex: say the six reach its shell unless the person's own Codex `shell_environment_policy` (`inherit`, `include_only`) leaves them out.
- [x] **Step 2: DESIGN.md**: two or three sentences: `session_env` is the one place the child's environment is built; the lineage comes from `Session.lineage` at each start, and the six are stripped from everything inherited, so a server inside a session does not pass its own on.
- [x] **Step 3: Changelog fragment**, house style: `- **Sessions name their lineage in the environment.** …` (what a hook can now read, and that it replaces reading `sessions/<log_id>.json`).
- [x] **Step 4: Verify**

Run: `make lint-docs && make changelog-check`
Expected: both pass.

- [x] **Step 5: Commit** the four paths as `docs: document the session lineage environment (#2)`.

### Task 4: exercise it in a real server

- [x] **Step 1:** Start an `aegis serve` from the worktree (`uv run aegis serve`) on a free port with its own state and config roots (never the installed tool, never `udl/deploy`), open it in the browser, spawn a session and from it a child (`session_spawn`), enqueue one task, and in each run `env | grep '^AEGIS_' | grep -v TOKEN`.
- [x] **Step 2:** Save that terminal output and browser screenshots (desktop and 390 px) for the PR's `pr-shots` branch under `2/`.
- [x] **Step 3:** Codex is not installed on this host: state in the PR that the Codex pass-through was not run against a real Codex.
- [x] **Step 4:** Stop the server by its port (`fuser -k <port>/tcp`).

## Where this plan departs from the spec

From the worker's report (tasks 1–3) and the try-out (task 4):

- **Schedule names.** The plan's `nightly` is refused (`bad_name`: a schedule name is two or more hyphenated words). The tests use `nightly-run`, so the value reads `nightly-run#<run>`.
- **A spawn from a scheduled session** works only when the schedule fires with `{"agent": ..., "spawn": True}`; the test passes it.
- **`session_env` for a probe** returns the inherited environment stripped of the six names when it carries any of them, and still `None` when there is nothing to strip.
- **Test helpers** `lineage()` and `envs()` take a session or a log id: a queue worker may be archived by the time the test reads it.
- **Dropped assertion.** `st.nodes["one"].schedule is None` was removed: `NodeState` has no `schedule` attribute.
- **Help wording.** rift reads backticked `shell_environment_policy` and `include_only` as tool names, so the Codex bullet in `sessions.md` describes the policy in plain words.
- **Fake claude** logs its environment from a small `log_env()` that `main()` calls first: one JSON line per process start, with `AEGIS_SESSION` and the lineage names it has.
- **Try-out.** The server was driven with the worktree's Playwright rather than aegis's browser tools (the installed aegis lacks the `browser` extra), and its "Claude Code 2.1.339 is untested" dialog was answered "Always allow" in the try-out server's own state. The server ran with `AEGIS_CONTINUES` and `AEGIS_SPAWNED_BY` planted in its own environment; the person's session showed neither. Codex is not installed on this host, so the Codex pass-through was not run against a real Codex.
