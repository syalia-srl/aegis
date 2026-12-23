# PR 1289 constitutional review

I independently reviewed b11904f4 (upstream/main) through 2a5a473c (HEAD on
`feat/acp-driver-devin`). This is the independent review the change has not yet
had; the PR body marks it a draft pending browser exercise, screenshots, CI and
this review. I reviewed the diff only; I did not run the real `devin` binary
and did not touch source, tests, git state or config.

## Findings by article

- **HARNESS-1 (source of provider information).** No provider metadata or
  quota is read from Devin. `src/aegis/usage/turns.py` records Devin's cost as
  `None` with `cost_kind = "unpriced"` (turns.py:~696-703): "No price at all.
  Devin has no list prices in aegis, so its cost stays unknown (None) rather
  than zero; other unpriced harnesses record Decimal(0)." Real token usage and
  context come from the agent's own ACP stream (`session/prompt` answer and the
  session's own `usage_update`, the subagent copy ignored), which is observed
  data, not a provider quota API. Gauges stay unknown, as Cursor's do, matching
  the PR body's stated decision. No discrepancy.

- **HARNESS-2 (authentication).** The code never reads, copies or forwards a
  Devin credential or token and implements no login flow. `acp/process.py`
  relays only aegis's own session token as the `X-Aegis-Session` header on the
  HTTP `mcpServers` entry (`acp/config.py:52-60`) so Devin can call aegis's
  tools back — that is aegis's token, not Devin's. On an `auth_required` error
  the start ends with the profile's login line:
  `process.py:79-81` `_auth_required` matches `"auth_required"` and
  `process.py:153-154` raises `ConnectionError(self._profile.login)`, i.e.
  `Run 'devin auth login' first` (`profile.py:61`). HARNESS-2 satisfied.

- **HARNESS-3 (terms of use).** No OAuth flow and no impersonation of the
  official client. `clientInfo.name` is always `aegis`
  (`process.py:188`), which the spec (2026-11-05-generic-acp-harness-design.html
  line 182) notes deliberately avoids posing as another product. The only
  provider contact is the local `devin acp` child the person installs
  themselves (`tested-harnesses.toml` hint, config.md install line).

- **HARNESS-4 (release compatibility).** `data/tested-harnesses.toml` declares
  `[devin]` min/max `3000.14.30821`, measured by hand against that release
  (toml:29-37). No compatibility bounds changed for other harnesses. Release
  verification remains a release gate, not this PR.

- **SCOPE-1 (users).** No user model, identity or registration is added.

- **SCOPE-2 (quotas).** No quota pooling, allocation or switching; Devin's
  quota stays unknown (turns.py, cost `None`). Satisfied.

## Evidence on the seven specific checks

**(1) No Devin credential/token, no login flow, only status relayed.**
Confirmed. `acp/process.py`, `acp/profile.py`, `acp/config.py` contain no
Devin credential read. `start()` (`process.py:147-155`) and `_spawn()`
(`process.py:157-206`) only translate `auth_required` into the login line.
The process environment is passed wholesale (`session_env`, `process.py:166`)
so Devin finds its own login/tools, but aegis extracts nothing from it.

**(2) `session/request_permission` answered by level, never `allow_always`.**
Confirmed. `process.py:404-430` `_permission`: `allow = allows(self.permission,
kind)` then `want = "allow_once" if allow else "reject_once"`, and the
selected option is matched against `want` only — `allow_always` is offered by
the fake (`fake_acp.py:174-176`) but never chosen by aegis. `config.py:79-90`
`allows()` gates only `execute` between write and auto. Tests confirm:
`test_acp_process.py` `test_permission_requests_are_answered_by_the_level`
(write → execute rejected, edit allowed; read → edit rejected; auto → execute
allowed).

**(3) No personal data, home paths, emails, user ids or secrets in additions.**
Confirmed, with one sanitizing note. `git diff ... | grep '^+'` shows no
emails, real secrets (`sk-`, `ghp_`, `AKIA`, `-----BEGIN`), or real personal
paths. The fixtures use clearly fake values: `sessionId: "sess-1"`,
`toolCallId: "call-1"`, and placeholder paths
`/home/user/.config/devin/mcp_config.json` and `/home/user/.devin/plans/plan-x.md`
(`tests/fixtures/devin/acp-turn.jsonl:1-2`) — `/home/user/` is a literal
generic username, not a real home path. `tests/conftest.py` uses the fake
token `tok-secret` (`return ("http://127.0.0.1:9/mcp", "tok-secret"),
"primer"`), not a real credential. No real personal data anywhere in the
fixtures, tests, docs or comments.

**(4) `src/aegis/cursor/` and every Cursor test byte-identical to upstream/main.**
Confirmed: `git diff upstream/main...HEAD -- src/aegis/cursor
tests/test_cursor_stream.py tests/test_session_cursor.py tests/fake_cursor.py
tests/fixtures/cursor` is empty (0 lines). Cursor is untouched, as the PR
body states ("Cursor is untouched and moves onto it in a later PR").

**(5) Claims the PR does not make (quota, tool_prefix, mid-turn) match code;
the `tool_prefix` TODO is real.**
Confirmed.
- Quota: no Devin quota reader; cost stays `None`/unknown (turns.py:~696-703),
  exactly as the PR body's "Deliberately not in this PR" section says.
- `tool_prefix`: `profile.py:59-60` — `tool_prefix=f"mcp__{SERVER}__"` with
  the comment `# TODO: measure the prefix aegis's MCP tools get under a real
  Devin session.` The TODO is real and the prefix is the generic
  `mcp__aegis__`, unmeasured, as the PR body states.
- Mid-turn: `process.py:512-514` keeps the Cursor queue (`mid_turn="queue"`);
  Devin's mid-turn behaviour is explicitly unmeasured.

**(6) Changelog fragment ends with `help:`; help page present; DESIGN.md not
made false.**
Confirmed, with one spec-reconciliation note.
- `changelog.d/939-devin-harness.added.md` ends with `help:
  config#add-an-agent`, so the user-visible change has both a fragment and its
  help page (`help/config.md` documents Devin's login line, `configOptions`
  model/mode, and that aegis never implements the login flow;
  `help/usage.md` documents real tokens with unknown cost).
- `help/icons.md` adds the `g-h-devin` row and `client/js/glyphs.js` adds the
  `g-h-devin` symbol; `client/js/model_catalog.js` adds Devin to the picker.
- `DESIGN.md`: it describes Cursor's own driver
  (`cursor/process.py`, one `cursor-agent acp --trust` per session,
  DESIGN.md:551-570) and that text is unchanged (cursor/ is byte-identical).
  DESIGN.md has no exhaustive supported-harness list, so adding Devin does not
  make it false. The generic `Process` interface it describes
  (DESIGN.md:535) still holds.
- Spec note: the approved spec
  `docs/superpowers/specs/2026-11-05-generic-acp-harness-design.html`
  (approved 2026-11-05) describes the generic driver landing with **Cursor as
  its first profile** (spec:152, :164, its section-06 profile table lists
  Cursor/Kiro/Kimi/Copilot but not Devin, and its delivery step 1 is "Move
  Cursor into acp/"). This PR deliberately takes **option B** of issue #939's
  scope note (per the PR body): the generic driver lands with **Devin as its
  only profile**, Cursor untouched, moving onto it later. The code layout
  matches the spec's section 07 exactly (`acp/profile.py`, `process.py`,
  `stream.py`, `config.py`, `harness.py`, `harness_for`, `transcript/entries.py`),
  but the profile ordering and Devin's absence from the spec's profile table
  are not what the approved spec describes. Reconcile the spec with option B
  (or document the deviation) before merge.

**(7) `acp/process.py`: hang, child leak, cancel, `auth_required`,
http-less initialize, line over 64 KiB.**
- No child leak: `terminate()` → `_end_child()` (`process.py:331-362`)
  terminates with SIGTERM then SIGKILL fallbacks and cancels all tasks;
  `probe()` ends the child in a `finally` (`process.py:717-718`); auth/http
  failures end the child before raising (`process.py:152, 193, 203`).
- `auth_required`: ends the start with the login line (`process.py:153-154,
  195-196`).
- http-less `initialize`: refused with a clear line
  (`process.py:198-206`, "devin does not advertise HTTP MCP...").
- Line over 64 KiB: `LINE_LIMIT = 64 * 1024 * 1024` (`process.py:60`) passed to
  `launch.child`, so `stdout.readline()` handles long lines.
- Cancel: `cancel="rpc"` sends `session/cancel` naming the session
  (`process.py:582-584`), waits `CANCEL_S = 5.0` (`process.py:53, 588`); if
  Devin never answers, the child is ended like a kill profile
  (`process.py:591-596`), exactly as the PR body states.
- Hang observation (not a violation): `session/prompt` is awaited with no
  timeout (`process.py:544`, `_await(rid, fut, None)`), so if Devin stops
  answering mid-turn the turn blocks until `interrupt()` cancels the task.
  That is inherent to the "prompt answers at end of turn" model and interrupt
  is the escape; worth knowing, not a required fix.

## Verification and limits

`uv run pytest -q tests/test_acp_*.py`: 20 passed.
Neighbors: `test_agent_config.py`, `test_glyphs.py`, `test_imports.py`: 30
passed. I was permitted to run only `tests/test_acp_*.py`; I did not run the
full suite, rift, lint, typecheck, `make lint-docs`, `make changelog-check`,
CI, the browser exercise, or screenshots, all of which the PR body itself
lists as not-yet-done. The PR body reports 369 passed across the named files
on the branch. Green tests against a pre-change server prove nothing about the
change (AGENTS.md).

## Required fixes

1. `docs/superpowers/specs/2026-11-05-generic-acp-harness-design.html`:
   reconcile the approved spec (Cursor as first profile; delivery: move Cursor
   into acp/; no Devin in the profile table) with this PR's option B (Devin as
   the only built-in profile, Cursor moves in a later PR), per the scope note
   on #939 cited in the PR body. Sections :152, :164, :295, :323.

Nothing else is a constitutional violation: HARNESS-1/2/3/4, SCOPE-1/2, the
no-credential rule, the permission-by-level rule, the no-personal-data rule,
the Cursor byte-identity, the changelog/help requirement, and DESIGN.md all
hold.

Verdict: pass with notes

Replies: none needed unless you want me to re-check after the spec is
reconciled.

## Update after 2a5a473c

Three commits follow the head I reviewed (2a5a473c): `4e679839` (spec note reconciling option B), `960e8c63` (this review's own commit), and `327e15a4` (the code commit). `git diff 2a5a473c..HEAD -- . ':!reviews'` touches only `src/aegis/acp/stream.py`, `src/aegis/acp/profile.py`, the spec, and `tests/test_acp_stream.py`; nothing outside `reviews/` changed except this update.

### Articles that apply to the delta

- **HARNESS-1 / HARNESS-2 / HARNESS-3.** The new parser helper reads exactly one field of the agent's own ACP stream — `p.get("_meta")` → `meta.get("cognition.ai/inferenceToolName")` — and returns `None` unless that name starts with the profile's `tool_prefix`. It reads nothing from Devin's provider, no quota, no credential, and forwards nothing: `src/aegis/acp/stream.py:348-361`. HARNESS-1/2/3 still hold; the diff adds no provider contact and no auth flow.

- **`tool_prefix` is now measured.** `profile.py:60` keeps `tool_prefix=f"mcp__{SERVER}__"` and the TODO line that used to sit above it ("# TODO: measure the prefix...") is gone; the comment at `profile.py:47-50` says the prefix was confirmed in a real aegis session. The spec note at `docs/superpowers/specs/2026-11-05-generic-acp-harness-design.html:323` records Devin as the first profile under option B, measured on 3000.14.30821.

- **Non-aegis tools keep their title-derived name.** `_aegis_name` returns `None` when the inferred name does not start with `tool_prefix`, so `_u_tool_call` (`stream.py:373`, `name = self._aegis_name(p) or name`) and `_u_tool_call_update` (`stream.py:399-402`) fall back to the title-derived name. The two new tests at `tests/test_acp_stream.py:248-302` pin this: `test_an_aegis_mcp_call_is_named_by_devins_own_tool_name` names `mcp__aegis__quota_read` from `_meta["cognition.ai/inferenceToolName"]` on both `tool_call` and `tool_call_update`, and `test_a_tool_that_is_not_aegis_keeps_the_name_from_its_title` feeds `inferenceToolName: "grep"` with title "Grep" and asserts `not call.name.startswith("mcp__")`.

### PR body vs code

`gh pr view 1289 -R syalia-srl/aegis --json body --jq .body` still matches the code: the tool prefix is now measured (real aegis session; TODO removed from `profile.py`), matching the "Measured in a real aegis session" paragraph; quota remains unmeasured — gauges stay unknown under HARNESS-1 ("Deliberately not in this PR: Quota"); mid-turn remains unmeasured — the Cursor queue is kept (`mid_turn="queue"` at `profile.py:59`). No discrepancy.

### Verification

`uv run pytest -q tests/test_acp_stream.py tests/test_acp_process.py`: 22 passed.

### Fixes needed

none.

Verdict: pass with notes