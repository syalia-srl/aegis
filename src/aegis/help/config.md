---
title: Configuration
kind: concept
when: adding or changing agents, an agent's spending budget, settings that differ per server (hosts:), the default agent, queues, recaps, side notes, the per-session memory cap, notices about disk, memory, CPU and quota, an agent's status and stalled monitors, when aegis nudges a silent agent, parking idle sessions, untested harness versions, search embeddings for skills and memories, the disks the Host rows list or the network readings in .aegis.yaml, or picking a theme
hints:
  - Add an agent with its own harness, model and effort in .aegis.yaml. #add-an-agent
  - A cascade starts on a cheap model and moves up when the task needs it. #cascades
  - Idle sessions park to free memory and wake when a message arrives. #parking-idle-sessions
---

aegis reads one file, `.aegis.yaml`, at the root it serves: `--root` when
given, else the nearest directory at or above where you started `aegis` that
holds one, else that directory itself. The
file says which agents a session can start from and which queues run tasks.
Nothing in it is a default: every agent names its harness, model, effort and
permission, and one that leaves a field out is reported by name and cannot be
started.

## A complete file

```yaml
default_agent: opus
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  quick: {harness: claude-code, model: haiku, effort: low, permission: write}
  deepseek: {harness: opencode, model: opencode-go/deepseek-v4-pro, effort: high, permission: full}
  reviewer: {harness: claude-code, model: opus, effort: max, permission: read, priming: You review code and change nothing.}
max_workers: 4
queues:
  general: {agent: opus, priority: 2}
  research: {agent: deepseek}
recap: {agent: quick}
btw: {agent: opus}
group_names: {agent: quick}
context: {handoff_at: 300000, cold_after: 3600, cold_min: 100000}
notices: {disk: {on: 90, critical: 97, clear: 85}, cpu: false}
park: {claude-code: 1200}
```

## Add an agent

To add an agent to `.aegis.yaml`, map its name under `agents:` to a preset.
Each one has:

- `harness:` one of claude-code, opencode, codex, cursor, pi, web-gemini,
  web-deepseek, web-qwen or web-chatgpt. Web agents use your signed-in Chrome
  through the extension (web-harnesses), with `model: web` and effort chosen
  in Chrome. Each aegis release
  is tested with a range of versions of each harness; for OpenCode that is
  OpenCode 2 (`npm install -g @opencode/cli`), and for pi
  `npm install -g @earendil-works/pi-coding-agent` (the older
  `@mariozechner/pi-coding-agent` is the stale old name). A version outside
  the range is named, with the command that installs a tested one (below);
- `model:` the model to run, such as opus or haiku for Claude Code. OpenCode
  Codex and pi models are written provider/model, Cursor models by their
  catalog's plain id (an id's own bracketed overrides — effort, context,
  flags — come with it when it is set). `models:` instead names an
  ordered list, a cascade (below);
- `description:` (optional) explains when another agent or a person should choose
  this agent. It appears in `agents_list` and the agent picker. It is separate
  from `priming:`, which instructs the agent itself;
- `effort:` low, medium, high, xhigh or max; a Cursor model carries the effort
  inside its id, so a change while it runs is accepted only when it is that
  same effort, and any other is refused;
- `permission:` read, write, auto or full (the sessions page says what each
  allows). pi asks before nothing and fences no path, so it applies a level as
  the tools it may use: read keeps read, grep, find and ls, write adds edit
  and write, and auto is the same as full. A change takes effect between
  turns, when aegis restarts pi on the same conversation;
- `priming:` (optional) a system prompt every session from this agent gets;
- `keep_harness_tools:` (optional, Claude Code) a list of Claude Code tools
  this agent keeps although aegis replaces them (below);
- `harness_tools:`, `isolated:`, `primer:` and `notices:` (optional; set
  to false, true, false and false) make it a product agent: only its MCP tools,
  none of the machine's harness config, its priming as the whole prompt, and
  no nudges or notices. `help_read library#product-agents` says what each does.

- `base_url:`, `pool:`, `api_key_file:` and `env:` (optional, Claude Code) run
  this agent's sessions on an endpoint of its own — another account or a
  gateway that speaks Anthropic's API — instead of Anthropic. `pool:` is
  required with `base_url:` and names the account those sessions spend: one
  aegis meters (`claude`, `opencode-go`, `cursor`), or `none` for one it does
  not. With `opencode-go` the key is the one the Go gauge reads;
  `api_key_file:` names a 0600 file of your own. `env:` adds names to the
  process but may not carry a credential: the key travels in the file or from
  the pool. A session with a connection never gets the Claude sign-in token,
  and `isolated:` still decides whether it loads this machine's Claude Code
  config — `aegis doctor` warns when it does.

The harness can also be written as `provider:` with the harness's name, or as
a nested `provider:` map whose `name` is the harness and whose other keys are
the fields. aegis keeps whichever form the file uses.

A session starts from one agent and can override its harness, model, effort
and permission, from the chips on the new-tab page or in `session_spawn`, but
never its priming. To make an agent run on haiku, set its `model:`, or override
the model for one session.

## Cascades

`models:` gives an agent an ordered list of models, best first. A plain entry
is a model on the agent's own harness; an `agent: X` entry falls to another
agent's engine (see [Falling to another agent's engine](#falling-to-another-agents-engine)):

```yaml
agents:
  free:
    harness: opencode
    models: [opencode/kimi-k2.5-free, opencode/glm-5-free, opencode/big-pickle]
    effort: high
    permission: full
```

`model: x` is a cascade of one, and an agent gives `model` or `models`, never
both. A model listed twice is a warning, and the repeat is ignored.
`aegis doctor` warns when a cascade puts a model above one that scores
higher on [Artificial Analysis](https://artificialanalysis.ai)'s Intelligence Index, the Coding Index
breaking ties, naming the first such pair:
"b (50.1) is above a (54.0) in the ranking", or "x (unranked) is above a
(54.0) in the ranking" for a model with no Intelligence Index. The scores
are refreshed every night (see [Models](#models)), so a model is ranked
about a day after Artificial Analysis scores it. The order is still yours:
the warning changes nothing.

Every start from the agent (a new tab, `session_spawn`, a handoff, a queue
worker, a workflow node, a schedule) runs the first model that is not cooling
and whose quota gate is open. When none is, the start is refused or held as
for a closed gate, with the time the first model is free again. A spawn that
overrides the model runs that model alone, with no cascade.

When a turn fails because the model ran out of quota, hit a rate limit, timed
out, was overloaded, or is no longer served, the session falls to the next model below
it and continues the same turn: the transcript shows a line "cascade: <model>
failed (<error>); cools until HH:MM. Continuing on <next>.", and the new model
gets a message from aegis saying what failed. If the switch is refused, the
line says "could not switch to <next>" and the turn ends with the error; a Stop
or an interrupt while it switches ends the turn without continuing. An interrupt, a context-too-long or auth
error, and any error aegis does not recognize end the turn as before. When the
last model fails, the transcript says "cascade exhausted" and the turn ends with
the error. A session never climbs back up; the card's model line shows the
model and its place, such as "opencode/glm-5-free · 2 of 3".

A model that failed cools for its retry-after, or 10 minutes, and new sessions
skip it. Claude Code's usage limit cools every Claude model at once, since they
share one account. Cooling is kept in memory by the server: a restart clears it.
`/model` moves a session within its cascade; a model outside it turns falling
off for that session, and a handoff from it keeps that model. Codex errors never fall yet.

### Falling to another agent's engine

An entry `- agent: X` in `models:` lends the agent X's engine: X's harness,
plain models, connection (base URL, API key file and env), `pool` and
kept harness tools. Everything else stays the agent's own: its priming,
permission, effort, tools, quota guard, budget, MCP servers and name on the
record.

```yaml
agents:
  surgeon:
    harness: claude-code
    base_url: https://api.commandcode.ai/provider
    pool: commandcode
    effort: high
    permission: full
    models:
      - claude-sonnet-5-5        # a plain entry: this agent's engine
      - moonshotai/Kimi-K3
      - agent: go-sonnet         # go-sonnet's engine and models
      - agent: opencode          # the opencode harness, with its models
```

`models:` is split into legs in order: a run of plain entries is a leg on the
agent's own engine, and each `agent: X` is a leg on X's engine. A model listed
twice on the same engine keeps its first place, and two adjacent legs on the
same engine merge into one, so falling between them is a move in place.

Every start skips to the first leg with a free model, as it skips cooling
models inside a leg. When every model of a leg is cooling or gated, a turn that
fails falls to the next leg: a different harness or connection cannot switch
model in place, so the session hands off to a new session on the next engine.
The transcript says "cascade: <model> failed (<error>); cools until HH:MM. No
model left on <harness>: handing off to <harness> · <model> (agent <X>).", and
the handoff rows that follow name the new session. The failed model cannot
write a brief, so the new session gets the first message of the old one, its
last turns and an instruction to read the old session with
`peer_read target=<handle> last=200 tools=true` before it acts. A queue task
the old session ran follows the new session and completes with its turns. If
the new session cannot start, the task fails with that reason. A session falls
only down the list, so two sessions never hand a task back and forth. The
card's cascade shows the engines left in `next`.

A workflow node does not fall to another engine: when its leg is exhausted it
records "cascade exhausted" and the node fails as before.

An agent whose entries cannot be followed cannot be spawned, and its error says
why: X names no agent in the file; X has an error of its own or a model that
fails its harness; X is the agent itself; the first entry is an `agent:` entry
(the first entry is the model the agent starts on); an entry is a mapping with
keys other than `agent`. `aegis doctor` and Settings warn, without blocking,
when X has `agent:` entries of its own (they are not followed), when X runs on
the agent's own engine (name its models directly), and when a leg is dropped
because every model in it repeats an earlier one.


On the Settings page an agent's models are a list in the order they are
tried, each with its Intelligence Index or "unranked", and buttons to move it up or
down or remove it; the last model cannot be removed. An `agent:` entry is one row, "→ X", with its harness as the tooltip; it moves and is removed like a model but is not edited inside, and it cannot be first. "Add model" offers the
rest of the harness's models, and "Sort by ranking" puts them in the ranking's
order. Under the list a warning names the first pair out of that order, as
`aegis doctor` does, and a model that is cooling shows dimmed with "cooling
until HH:MM". Saving writes `models:` for two or more models and `model:` for
one, except that an agent the file already lists under `models:` stays a list.
Changing the agent's harness empties the list.

## Models

Every model pick (the new tab's model chip, the `/model` menu, "Add model" on
an agent in Settings) shows a short chip beside each model: its rank among the
models of its harness, its Intelligence Index, and its price per million tokens in
and out, such as "#1 · 57.6 · $4 / $20", or "free" when it costs nothing
through its harness. Rank follows the Intelligence Index, the Coding Index
breaking ties. A model with no Intelligence Index shows "unranked" and
its price. OpenCode's catalog gives its own prices; for Claude Code the price
is the ranking's list price.

The Settings page has a Models section that lists every model the installed
harnesses can run, one row each: name, harness, rank, Coding Index,
Intelligence Index ("unranked" when it has none), price in and out, and the agents that use it with its
place in each cascade, such as "free #2". Models in use are marked and come
first. Chips above the list filter it by harness and to free models only, and
sort it by any column. Under it is the ranking's date and its source.

An agent reads the same data with `models_list`: every model the installed
harnesses can run, with harness, rank, Coding and Intelligence Indexes, price
in and out, whether it is free, the agents that name it (`at` is its index in
the agent's models, 0 first) and the epoch it stops cooling, or
`"cooling_until": null` when it is not cooling. Models in use come first, then by Intelligence Index with the Coding Index breaking ties, unranked ones last. The
answer carries the ranking's date and its source,
[Artificial Analysis](https://artificialanalysis.ai).

The shared catalogue is published on the aegis repository's `model-ranking`
branch: Artificial Analysis scores refresh daily, while provider offers,
prices and free status from [models.dev](https://models.dev) refresh hourly.
Every aegis downloads the snapshot at startup and every 15 minutes, retrying
at the same interval on failure, into `models.json` in its state directory.
GitHub's scheduled jobs may start late; the timestamps describe the data's
age, not a guarantee that the provider still offers it at that price.

Agents can call `models_catalog` without any provider login. It returns public
advertised offers, not the models this machine has credentials or quota to run.
Use `provider` to filter a provider ID, `free: true` for zero input and output
token prices, and `offset`/`limit` (default 50, maximum 200) to paginate using
`next_offset: null`. Unknown prices give `free: null`; free token pricing does not
promise unlimited quota. `tool_call: true` says whether the model supports tools.
`rank` orders unique scored models by Intelligence Index, then Coding Index;
the same model offered by two providers has the same rank. Unmatched models
stay unranked. The answer includes `refreshed` for benchmarks and
`catalog_refreshed: timestamp` for provider offers, plus both source URLs. The existing
`models_list` and Settings pickers continue to show local harness catalogues
and their prices, because advertised availability does not grant local access.

A failed or invalid download keeps the last good snapshot. Offline instances
use their last good download or the ranking packaged with the installed version.
To read only the packaged ranking, and make no request, set:

```yaml
model_ranking: false
```

or turn off "model_ranking" under Model ranking in Settings.

## The Models page

Open **Models** from the header (the phone's menu) or the command palette.
It is a separate page from Settings. Browse provider offers with search,
provider, price and local-listing filters. Dates distinguish the benchmark,
provider snapshot and local discovery. Public offers can be selected for comparison. Creating an agent from a
fixed selection requires every offer to be listed locally and support agent
tools; connect an absent provider through its harness first. A local
listing is discovery metadata, not a successful inference check: the provider
can still require sign-in or reject a request. Authentication errors retain
the existing stop-and-sign-in behavior, rather than trying paid models.
Select rows across pages, compare them, and reorder the selection in the agent
builder. Creating an agent does not launch a session or change the default.

The builder supports a fixed selection or **Follow free providers**. The latter
requires OpenCode, the Free only filter, and at least one selected provider:

```yaml
agents:
  free-helper:
    harness: opencode
    models:
      providers: [opencode, openrouter]
      free: true
    effort: high
    permission: read
```

The rule uses providers and free status, never the search text. Each new
session resolves the rule to locally available tool-capable text models with
explicit zero input/output prices, ordered by Intelligence Index, then Coding
Index, then model ID. Unranked models come last. Provider order is not priority.
A public positive price conflicting with a local zero price excludes the offer.
Models not yet scored can still be eligible. Unknown prices are not free.

The concrete cascade and rule are kept with the session across restarts.
New offers join future sessions, without reshuffling a running conversation.
Before a turn, process start or model change, local metadata must be younger
than 60 seconds. An unsuccessful refresh does not extend that age. An offer
that became paid or unavailable is skipped in the existing cascade, or the
turn stops if none remains. Manual overrides must still satisfy the rule;
there is no automatic paid fallback. Provider billing can change after any
metadata check, so this is not a guarantee about a provider's billing system.

`models_preview` resolves a fixed selection or provider rule without saving
or starting anything and reports exclusions. The Models builder shows the
same review before saving. Saving is person-only, uses the existing
configuration writer and refuses stale edits. Choose an existing agent in
Models to edit its selection; its other fields are preserved. Settings links
a dynamic selection back to Models and retains the rule when saving.

## Claude Code tools aegis replaces

A Claude Code session starts without the Claude Code tools aegis has its own
version of, because each one's schema costs input tokens on every request
(about 5.9k a session): Agent, ListAgents, SendMessage, Workflow,
ScheduleWakeup, CronCreate, CronDelete, CronList, RemoteTrigger, Monitor,
TaskStop, PushNotification, TodoWrite, TaskCreate, TaskGet, TaskList and
TaskUpdate. The agent uses queues, session_spawn, peer_handoff, workflows,
schedules, monitors, toast and plan_update instead.

An agent whose work needs one of them, such as a skill that fans out
subagents with Agent, keeps it:

```yaml
agents:
  research: {harness: claude-code, model: opus, effort: high, permission: full, keep_harness_tools: [Agent]}
```

A name that is not on that list stops the agent with an error rather than
keeping nothing. Like the priming, the list is fixed when a session starts.

## Scope an agent

An agent may carry `tools:`, which fences what its sessions use of aegis.
Without it the agent gets every aegis tool, as before.

```yaml
agents:
  fair:
    harness: claude-code
    model: sonnet
    effort: low
    permission: full
    tools:
      deny: [spawn, workflows, schedules]
      queues: [fair-work]          # queue_enqueue only here
      agents: []                   # may start no session of any agent
  helper:
    harness: claude-code
    model: haiku
    effort: low
    permission: write
    tools:
      allow: [turn_end, plan_update, toast, file_send, queue_enqueue, task_status, help]
      queues: [helper]
```

`allow:` names the tools the agent keeps, `deny:` the ones it loses; give one
of them, not both. Each takes tool names and these groups:

| Group | Tools |
|---|---|
| `spawn` | session_spawn, session_handoff, peer_handoff, session_close |
| `queues` | queue_enqueue, task_status, task_cancel, task_resume |
| `workflows` | every workflow_* tool |
| `schedules` | every schedule_* tool |
| `browser` | every browser_* tool, signin_open |
| `secrets` | secret_send, secret_request |
| `config` | config_suggest, layout_set, skill_save, skill_delete, notice_announce |
| `help` | help_search, help_read, meta |

`turn_end` is always kept: a session without it cannot hand back its turn.
`queues:` lists the queues `queue_enqueue` may name, and `agents:` the agents
`session_spawn` and `session_handoff` may start and `peer_handoff` may reach;
leaving either out means any, and `[]` means none. A `session_handoff` that
continues on the session's own agent is always allowed, so a scoped agent can
still hand off when its context fills. A name aegis does not know
stops the agent with an error rather than leaving a tool open.

A session lists only the tools in its scope, and its workplace prompt leaves
out the paragraphs about the others. A call to a tool outside it, as a tool or
through `aegis call`, is refused with out_of_scope and what the scope
allows. The scope is fixed when the session starts, so editing the agent never
widens a running session. A session started by another one (a spawn, a
handoff, a queue worker, a workflow node, a schedule run made by an agent) gets
its own agent's scope met with its starter's: a worker of `fair-work` that
`fair` enqueued cannot start workflows even if its own agent can. `aegis
doctor` shows an agent's scope on its row.

## Guard an agent or a queue

An agent or a queue may carry `quota:`, which holds its work back while the
pool it draws on is over a line. Without it the agent or queue is never held,
as before.

```yaml
agents:
  fair:
    harness: claude-code
    model: sonnet
    effort: low
    permission: full
    quota:
      claude: {weekly_all: {used: 80, projected: 90, stop: 97}}
      on_closed: warn
      advice: Answer in the group in one short message and file the request as an issue.
queues:
  fair-work:
    agent: deepseek
    max_pending: 50
    quota:
      opencode-go: {monthly: {projected: 95, stop: 99}}
      on_closed: reject
```

`quota:` maps a pool to its windows, as a schedule's quota does (schedules,
[Quota lines](schedules#quota-lines)): the pool claude has session and
weekly_all, opencode-go has rolling, weekly and monthly. Each window takes a
line: a percent, the launch line on the percent used; `pace`, closed while
the window is projected to pass 100% by its reset; or a map of `used`,
`projected` and `stop`, naming used, projected or both. A map is closed when
either launch line is reached (`projected: 90` at 90%), and stopped at
`stop`, which is on the percent used. A stop cuts the running turns it covers,
and continues them once a fresh reading finds the guard open: a stale reading
or none keeps them cut. A stop never cuts a turn a person started, and a
person's message to a cut session runs. A pool aegis has never read sets no
line, and a reading older than 15 minutes closes the guard and never stops it.
A `quota:` with `on_closed:` or `advice:` and no pool is an error.

Beside the pools sit `on_closed:` and, for an agent, `advice`:

| | `on_closed:` | What happens while the guard is closed |
|---|---|---|
| agent | `warn` (default) | every turn starts with the notice below |
| agent | `refuse` | a wake no person started (a monitor, a task's result, a workflow step in its session) waits until the guard opens; a feed's batch stays in the feed, which delivers it when the guard opens; a schedule run is skipped, with why in its run log; a `peer_handoff` from an agent is refused with quota_closed. A person's message runs, with the notice, and the wakes held with it keep waiting |
| queue | `hold` (default) | `queue_enqueue` takes the task, which waits |
| queue | `warn` | the task is taken and waits; the reply carries a `warning` with why and when it opens |
| queue | `reject` | `queue_enqueue` is refused with queue_closed, why and when it opens |

`max_pending:` on a queue, a whole number from 1 up, refuses with queue_full
any task that would go past that many pending tasks, whatever the guard says.

The gate a turn or a worker passes is the most restrictive of its agent's
guard, its queue's for a worker, and the guards of the agents up its chain of
starters (the session that enqueued or spawned it, and so on). The agent's
and the queue's are read on the pool the session draws on, and each
starter's on the pool that starter's own model draws on. So a guarded agent
cannot spend through an open queue on any pool: while `fair`'s Claude line is
closed, a worker it enqueued on an OpenCode queue is closed too, and that
queue's `on_closed:` decides what `fair`'s enqueue gets. A handoff carries the
old session's guards only when the new session runs the same agent. A held
queue leaves its share of `max_workers:` to the others; a model that is
cooling only ever holds a task, whatever `on_closed:` says. Guards are read
from the file as it is now: a line tightened on disk applies to sessions
already running.

While its guard is closed, a session is told so by an aegis notice, its own
row in the transcript. It rides on the next prompt or, mid-turn, on the next
tool call:

```text
> from aegis:notice · guard:closed · warn · 2026-11-15T09:12:00Z
Your agent's quota guard is closed: agent fair: Claude weekly is at 86%, launch line 80%.
While it is closed: queue fair-work rejects new tasks. Start no long work.
Answer in the group in one short message and file the request as an issue.
It opens again when Claude weekly drops below 80% used (agent fair), at the latest at Mon 02:00.
```

The second line names the queues in the agent's scope that reject or hold its
tasks now, the third is `advice` or a default, and the last names every
window that holds the guard, with the part of its line that tripped, and the
latest of their resets. A stopped guard says `critical`. The notice comes
once per change: after the guard opens, `guard:closed · clear` says it is
open again. While it is closed the session is not also sent the pool's own
quota notice. `notices: {guard: false}` turns it off for every agent, and an
agent with `notices: false` gets no notice at all: under `on_closed: warn`
such an agent runs its turns as if unguarded, held back only by its queues
and the stop line. A wrong `quota:` or `max_pending:` stops the agent or
queue with the error `aegis doctor` shows, and Settings shows both read-only.

## Budget an agent

An agent may carry `budget:`, a list of spending caps. Unlike `quota:`, which
reads the pool's gauges, a budget counts what the agent's own sessions spent.
Without it the agent spends without limit, as before.

```yaml
agents:
  fair:
    harness: claude-code
    model: sonnet
    effort: low
    permission: full
    budget:
      - {usd: 2, per: session}
      - {usd: 25, per: 7d}
      - {tokens: 2000000, per: 24h}
  deepseek:
    harness: opencode
    model: opencode-go/deepseek-v4-pro
    effort: high
    permission: full
    budget: [{usd: 1, per: session}]   # bounds every task of a queue it runs
```

Each cap is `usd` or `tokens` and a `per:`. `usd` is each turn's cost as the
harness reports it, the API-equivalent cost on a subscription, a finite
number above 0; `tokens` is a whole number of input plus output tokens, not
cache reads or cache writes. `per: session` caps one session; a duration in
hours or days up to `366d` (`24h`, `7d`, `30d`) caps a rolling window that
ends now. A cap counts turns once they end, from the usage rows (usage,
[Split by any dimension](usage#split-by-any-dimension)): aegis estimates
nothing before a turn.

Spend is charged by lineage. A session's turns count for its own agent and
for every agent up its chain of starters: the session that enqueued it,
spawned it or handed off to it, and so on. Unlike a guard's chain, a handoff
onto another agent stays on the old line: the new session's turns count for
the old session's caps, so `session_handoff(agent=...)` does not escape a
cap. A starter that was archived long ago still counts: its usage rows name
its agent and its starter. So a worker that `fair` enqueued on a queue
of `deepseek` counts for `deepseek`'s caps and for `fair`'s: for the
per-session cap of the session that enqueued it, and for `fair`'s windows.

- A session cap sums the session and every session started from it. Once
  spent it never frees: an agent that keeps one session for weeks, such as a
  feed reader, fits a window better. An enqueue from its line is refused with
  queue_closed whatever the queue's `on_closed:` says, a task already
  pending from it fails with the why, and a schedule run into it is skipped
  with the why: none of them could ever start.
- A window sums every session of the agent, and every session started from
  one, over the window. It has room again when enough of its oldest spend
  ages out, and aegis names that time.

Past a cap, the session, and every running session whose chain holds the
agent, is told once by an aegis notice, its own row in the transcript. It
rides on the next prompt or, mid-turn, on the next tool call:

```text
> from aegis:notice · budget:spent:fair:7d · warn · 2026-11-15T09:12:00Z
agent fair has spent $25.40 of $25 in the last 7d. Finish what you are doing as soon as possible and end your turn. aegis starts no turn here that a person did not start until it has room again, at Fri 14:05.
```

A Claude Code session reads it mid-turn on any tool call. OpenCode, Codex,
Cursor and Pi sessions read it on their next aegis tool call, or with their
next prompt. When that turn ends, the session starts no turn that a person
did not start, as under a guard's `on_closed: refuse`, whatever its own
`on_closed:` says. A wake waits, a feed's batch stays in the feed, a schedule
run is skipped, and a `peer_handoff` from an agent is refused. A person's
message runs, with the notice. Its enqueues meet each queue's `on_closed:`, as
under a closed guard, past a window. Only a guard's stop line outranks a
budget. When a window has room again, `budget:spent:fair:7d · clear` says so
and what was held goes out; a session told of one cap is told again, with its
own time, when another one names the gate.

While usage is rebuilt or backfilled (`aegis journal rebuild`, an upgrade)
the rows are not all there: each cap keeps what it last read, a capped line
with nothing read yet stays closed with `usage is being rebuilt`, and no
notice, clear or held work moves until the rows are back. `notices: {budget: false}` turns the notice off and leaves the
caps. A wrong `budget:` stops the agent with the error `aegis doctor` shows,
whose row also lists the caps. Settings shows them read-only, a wrong cap as
invalid, and a save there writes `budget:` back as the file has it.

## The default agent

`default_agent:` names the agent `session_spawn` starts from when it is given
none, and the one the new-tab page picks first in a browser that has not
started a session yet.

## Queues

`queues:` maps a queue's name to `agent:` (the agent its workers start from)
and `priority:` (its share of the workers, a whole number from 0 up; 1 when
left out). A queue with no agent, or a priority that is not such a number, is
reported and takes no tasks. `description:` optionally explains which tasks belong on the queue; agents read
it with `queues_list`. Settings edits descriptions for both agents and queues,
and `hosts:` can override them per server. Empty descriptions are omitted.
`quiet:` is true unless set to false: a worker
then has no tab, only a dimmed card in the Fleet, unless it fails.

`max_workers:` is how many queue workers run at once on the server, every
queue together: a positive number, 4 when left out. A queue at priority 2
gets two of them for each one a queue at priority 1 gets, and priority 0
pauses a queue. Name queues by the goal their work serves (development,
research, a client) rather than by the model that runs it, and move the
priorities as the goals change: aegis reads the file again at once.

`quota:` and `max_pending:` hold a queue's work back on the quota and bound
its length; see [Guard an agent or a queue](#guard-an-agent-or-a-queue).

`max_parallel:`, each queue's own bound before `max_workers:` existed, is ignored: a queue that
still sets it runs, and `aegis doctor` warns. See the queues page for how
tasks run.

## Recaps

`recap:` with `agent:` names an agent that writes a short recap when a person
returns to a tab with a long unread stretch. The agent may use Claude Code,
OpenCode or Codex; the call is one-shot and read-only, with no tools or project
instructions. Without it, recaps are off. A cheap, fast agent is enough.

A recap is one quiet line in the transcript, the latest like the older ones,
with the model and its cost in its tooltip. It says what the session needs from
you only while the session waits on you. The sparkle in the transcript's
navigation pill asks for a fresh one.

The same agent writes the recap above an expanded workflow card. That one is
paid for only while a card intersects a visible tab, once per run at a time,
and its last successful text is kept per run across restarts. Without `recap:`
neither a session's recap nor a run's is written.

## Side notes

`btw:` with `agent:` names an agent that answers `/btw` side questions. It reads
up to the last ten turns of the session, about 32,000
tokens, and the side notes asked before. Without it, `/btw` says which line to
add. A side note may need more model than a recap, so the two keys are separate.

## Group names

`group_names:` with `agent:` names an agent that names each group of tabs from
what its members work on: two or three hyphenated words and a one-line title.
It runs once each time a member joins or leaves, 15 seconds after the last
change, so a queue batch costs one call, and it reads each member's handle,
title, open plan items and last report. A name you or an agent chose stays;
only its title changes. Without the key a group keeps its random name.

## Context size and the cache

`context:` sets three thresholds, and every one has a default. `handoff_at:`
(300000) is the context size, in tokens, from which `turn_end` tells an agent
how large its context is, so that it can write a brief for a fresh session at
a natural break. 0 turns that line off.

`cold_after:` (3600 seconds) and `cold_min:` (100000 tokens) decide when a
session's tab warns that its prompt cache has expired: idle at least
`cold_after:`, with a context of at least `cold_min:`. The next message then
rewrites the whole context, as much as about 20 warm turns read. The warning
covers Claude Code only, because only its cache lifetime was measured.

A `context:` block with a wrong key or value leaves all three defaults in
force, and `aegis doctor` names the mistake.

## Who owns a repo

`aegis usage` splits spend by the owner of each repo: the account or
organisation in its `origin` URL (`git@github.com:acme-co/atlas.git` is owned
by `acme-co`), or `local` when it has no remote. `usage:` names an owner for a
local repo, by the repo's directory name, and renames an owner for display:

```yaml
usage:
  owners:
    landing-page: acme-co      # a local-only repo, done for a client
  owner_names:
    acme-co: Acme              # how an owner is labelled
  subscriptions:
    a1b2: {name: claude-max, fee: 200, renews: 14}  # USD a month, billing day
```

`subscriptions` names a subscription by its account's hash, the part after the
colon in `aegis usage --split billing` (`claude:a1b2` is `a1b2`; Codex's plan is
`codex`), and gives it a `name` and a monthly `fee` in USD. With a fee,
`aegis usage --measure subscription` and the usage page share it over the work
that ran on it; without one, only the weekly limit used is shared. `renews`,
the billing day, is optional and kept for the record; the split does not use
it.

A repo's owner is read once and read again when its `.git/config` changes. A
`usage:` block with a wrong key or value leaves every default in force, and
`aegis doctor` names the mistake.

## Notices about the host

`notices:` sets when aegis tells agents that the host runs short (the
sessions page says what they are told). Every key is optional; these are the
defaults, in percent:

```yaml
notices:
  disk:   {on: 90, critical: 97, clear: 85}
  memory: {on: 90, critical: 95, clear: 85, psi_full: 5}
  cpu:    {on: 50, clear: 30}
  quota:  true
```

A notice starts at `on:`, is sent again at `critical:` and ends below
`clear:`. `psi_full:` also starts the memory notice when memory pressure
reaches it, whatever the percent. cpu has no critical. `false` in place of a
kind turns it off; announcements cannot be turned off. An `on:` given alone
moves `clear:` and `critical:` with it by the default gaps, so `disk: {on:
80}` reads as clear 75 and critical 87. A block with a wrong key, a number
outside 0 to 100, or levels out of order (clear below on, on at most
critical) leaves every default in force, and `aegis doctor` names the
mistake.

## Notices about an agent's own work

The same block sets what aegis tells an agent about its own work: its plan,
its monitors, its feeds and the queue tasks it has out (the sessions page shows the
status block they make). Each is a source that declares its keys; these are
the defaults:

```yaml
notices:
  plan:     {stale_min: 10}
  monitors: {stall_min: 15, broken_checks: 3, overdue_min: 10, wake: true}
  feeds:    {wake: true}
  queues:   true
  held:     true
  guard:    true
  silence:  {min: 15}
  status:   {lines: 5}
```

`plan.stale_min` is the minutes of work on a plan left untouched before the
agent is warned. `monitors.stall_min` is the minutes a monitor's progress may
sit still (and at least three intervals), `monitors.broken_checks` how many intervals a
check may fail to run, and `monitors.overdue_min` how far past its ETA a monitor may
run, before its owner is warned; with `wake: true` the warning wakes an idle
owner. `feeds` warns a busy agent that a feed's items wait for its turn's end, and an idle one, with `wake: true`, that a feed paused after three failed reads. `held` warns a busy agent of each message held for its turn's end. `guard` tells an agent its quota guard is closed ([Guard an agent or a queue](#guard-an-agent-or-a-queue)). `silence.min` is the minutes a running turn may go without writing anything the person can read; at the next tool call it is told to say where it is in four sentences and carry on, once per window. A session that writes to nobody, such as a queue worker or a workflow node, is never told. `status.lines` caps the status block. Minutes may be fractions.
`false` in place of a source turns it off; `status: false` drops the status
block and keeps the warnings. A name no installed source declares is ignored,
and `aegis doctor` warns about it.

## Nudges

`nudges:` sets when aegis asks an agent that drifted where it stands:

```yaml
nudges:
  silent_s: 2     # after a turn that ended without turn_end; false: never
  plan_min: 15    # minutes of work on a plan left untouched, at a turn's end
```

A wrong value leaves both defaults in force, and `aegis doctor` names it.

## Memory per session

`session_memory_max:` caps the memory one session may use: its agent and
everything the agent starts, such as test runs, browsers and builds. It reads
like systemd's `MemoryMax`: a size (`3G`, `512M`), a share of the host's RAM
(`40%`, the default), or `max` for no cap.

```yaml
session_memory_max: 3G
```

A session that goes past it hits an out-of-memory kill inside its own
cgroup, which takes its largest process, usually a runaway test worker, and
leaves the agent, the server and every other session running. A session
under a cap gets no swap, so it is killed at the cap instead of paging the
host into the ground. A new value applies to
the next process a session starts.

Everything aegis starts is capped together too: sessions, terminals and the
browsers it drives, at the service's lowest memory limit less 512 MiB that
stays the server's. When they fill the host under their own caps, the kernel
kills the largest process among them, and the server keeps answering. Each
of them may run at most 4096 tasks (processes and threads), and all of them
together leave the server 512, so a fork bomb dies in its own session. The
server also runs and reads the disk before any of them when the host is
busy; an idle CPU or disk is still theirs. None of this has a key.

What an agent starts outside aegis's processes is not covered: a container
from `docker run` lives under dockerd, and a unit from `systemd-run` under
systemd. Run heavy work in the session itself, where the caps hold it.

The cap needs a cgroup per session, which aegis makes only when it runs as a
systemd service with `Delegate=yes`. Anywhere else, every session shares the
server's cgroup, as before, and the key has no effect. A value that is not a
size leaves the default in force, and `aegis doctor` names the mistake.

## Parking idle sessions

`park:` maps a harness to the seconds an idle session of it must be safe to
end before aegis ends its process to free its memory. The session is then
asleep with the reason `idle`, and the next message wakes it. The sessions
page says what makes a session safe to end.

```yaml
park:
  claude-code: 1200   # 20 minutes
```

A harness the block does not name never parks, and without the block nothing
does. A block with a harness aegis does not know, or a value that is not a
positive whole number of seconds, parks nothing, and `aegis doctor` names the
mistake. Change it in the file or in the Parking section of the Settings
page, which takes minutes.

Only Claude Code's and Cursor's resumes have been measured — Cursor's runs
`session/load` on the same session id. Codex and OpenCode sessions park when
named, and `aegis doctor` warns that how they resume is unmeasured.

## Untested harness versions

Each aegis release names, per harness, the lowest and highest version it was
tested with. When the installed one is outside that range, aegis says so,
names the binary it found and gives the command that installs the newest
tested version. `harness_versions:` decides what happens then, and every
field has a default:

```yaml
harness_versions:
  person: ask       # ask | warn | off
  agent: warn       # warn | off
  startup: warn     # warn | off
  accepted:         # versions allowed for good, per harness
    opencode: ["2.0.33"]
```

- `person:` is for a session a person starts: `ask` (the default) pauses and
  asks whether to start once, allow that version for good, or cancel; `warn`
  starts it with a notice in its transcript; `off` says nothing.
- `agent:` is for a session started by an agent, a queue, a schedule, a
  workflow, or the wake of a parked session: `warn` starts it with the notice,
  and `off` says nothing. It cannot be `ask`, because nobody is there to answer.
- `startup:` is for `aegis serve`, which checks the harnesses its agents name
  when it starts and logs one line per version outside the range. It never
  delays or stops the server.
- `accepted:` lists versions a person allowed for good. "Always allow" in the
  dialog adds one; the next update asks again.

A block with a wrong key or value leaves every default in force, and
`aegis doctor` names the mistake. Only an admin can change it, in the file or
in the Untested versions section of the Settings page.

## Disks

The Host rows of the Fleet band and of a session's sidebar list every disk
the server mounts, one row each, named by its mount point when there is more
than one: the block devices in the mount table, less loop devices (snaps),
squashfs images, and the boot and EFI partitions. A filesystem
mounted twice (a bind mount, a btrfs subvolume) is listed once. The disk that
holds aegis is always listed. The sidebar's `disk` tile shows the fullest.

`host:` hides mount points, and adds ones that are not block devices, such as
a ZFS dataset or an NFS share:

```yaml
host:
  hide_mounts: [/srv/scratch]
  add_mounts: [/tank]
```

A block with a wrong key, or a mount point that is not an absolute path,
leaves both lists empty, and `aegis doctor` names the mistake. Only an admin
can change it, in the file or in the Host section of the Settings page.

## Network readings

Under CPU, RAM and disk, the Host rows of the Fleet band and of a session's
sidebar show three readings of the server's network:

- **Net**: the time a TCP handshake to 1.1.1.1 or 8.8.8.8 on port 443 takes,
  or `no internet` when neither answers.
- **Exit**: the address the server's traffic leaves from, with the Cloudflare
  location and country it reaches, from `cloudflare.com/cdn-cgi/trace`.
- **Speed**: the rate of a timed 1 MB download from `speed.cloudflare.com`, in
  megabits a second. Hover it for MB/s and the bytes it was measured on; click
  it to measure now.

They run only while a browser shows the server, and each linked server shows
its own. A reading that may no longer hold keeps its value, greyed, with its
age: the exit address after a failed lookup, everything after egress drops.
`network:` changes what they reach and how often, and every key is optional:

```yaml
network:
  enabled: true          # false: no readings and no rows
  interval: 20           # seconds between egress checks
  trace_interval: 300    # seconds between exit-address lookups
  speed_interval: 900    # seconds between speed tests; 0 turns them off
  speed_bytes: 1000000   # bytes each speed test downloads
  timeout: 3             # seconds for a handshake or a lookup
  speed_timeout: 30      # seconds for the whole download
  anchors: ["1.1.1.1:443", "8.8.8.8:443"]   # an IPv6 one as "[host]:port"
```

A block with an unknown key, or a value out of range, keeps every default,

## Workflows

`workflows:` bounds the node sessions every workflow on this server may have
open at once. `max_agents:` holds `total`, the bound for all agents together,
and a number for any agent alias that needs a bound of its own. An alias with
no number of its own is bound only by `total`. Without the block the bound is
`{total: 4}`, and a bare number is read as the total.

```yaml
workflows:
  max_agents: {total: 10, opus: 5, haiku: 2}
```

A workflow's own `limits`, of the same shape, can only lower these for that
run. Each session's memory is still capped by `session_memory_max:`, so the
most memory workflows can take is about `total` times that. A wrong block
keeps `{total: 4}`, and `aegis doctor` names the mistake, an alias that is not
an agent included.

Settings → Workflows edits it: a row for the total and one per agent; blank
keeps the default.

## Search embeddings

`knowledge:` turns on the optional embeddings for searching skills and
memories (help_read knowledge). Off, the default, ranks by keywords alone
(BM25). With a fastembed model named, search ranks by fusing the keyword
rank with the model's rank, so a Spanish message can find an English skill
that shares no word with it.

```yaml
knowledge:
  embeddings: minishlab/potion-multilingual-128M   # or off, or another fastembed model
```

It needs the extra: `uv tool install 'aegis-harness[embeddings]'`. The
model downloads on first use and stays in memory, about 1.2 GB for this one;
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` is the other
model worth it, about 1.1 GB and slower. Keep it off on a small host. The key
is read when aegis starts, so a change needs a restart. Without the extra,
`aegis doctor` warns and search goes on by keywords alone.

Settings → Search embeddings edits it.

`knowledge.know_how`, true by default, tells a session about a repository's
`know-how/` docs when it reaches that repository (help_read knowledge). Set it to
false to turn that off. It is read when aegis starts.

## Quota projection

`quota:` sets how far back "the current rate" of a quota gauge looks
(help_read usage#where-a-quota-gauge-says-it-will-land). Each window length
takes a half-life: a shorter one follows a stop or a burst sooner, a longer one
moves less with each pause.

```yaml
quota:
  projection:
    half_life:
      5h: 30m      # the default: the window's length / 28, at least 30m
      week: 6h
      month: 1d
```

A value is a number and `m`, `h` or `d`, from 10 minutes to the window's
length. `half_life: average` keeps the window's own average instead, for every
window. A wrong block keeps the defaults, and `aegis doctor` says what is wrong.
It is read on every reading, so a change takes effect without a restart.

## Exit through a link

`exit_via:` names a link: what aegis starts reaches the internet from that
server's address. `exit:` on an agent names another link, or `off` for the
machine's own route. See [links](links#exit-through-a-link).

## Per-host overrides

When several servers serve checkouts of one repository, they read one
`.aegis.yaml` from git. What differs per server goes under `hosts:`, in a block
named after the server: its `aegis serve --name`, else its hostname. Each server
applies the top level, then its own block, and ignores the others.

```yaml
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  fable: {harness: claude-code, model: fable, effort: high, permission: full}
max_workers: 4

hosts:
  laptop:
    exit_via: always-on
    agents:
      opus: {effort: medium}
      fable: null
  always-on:
    max_workers: 8
```

A mapping in a block merges into the shared one key by key, so
`opus: {effort: medium}` changes one field of one agent. Any other value,
a list included, replaces the shared one. A `null` removes the shared key on
that server: above, `laptop` has no `fable`. Commit the file as it is: nothing
per server is left as an edit git has to step around.

A block can set any key but `multi_user:`, which aegis reads before it knows the
server's name. `aegis doctor` says which block it applied, and refuses a block
that sets `multi_user:` or a `hosts:` that is not a mapping of mappings; such a
file applies no block at all. The Settings page edits the shared layer and keeps
the `hosts:` block as it is; Exit here, on a link's row, writes this server's
block.

## Terminals

`terminals:` maps a profile's name to `cmd:` and `cwd:`, with `restart:` and
`env:` when you need them. The + view offers each profile beside the built-in
shell. A profile with a mistake is offered with it and cannot be opened; the
others still can, and `aegis doctor` names the mistake. See the terminals page.

`terminal_memory_max:` caps the memory of each terminal's processes, as
`session_memory_max:` caps a session's, and takes the same values. Its default
is the session cap's, 40%.

## MCP servers

`mcp:` maps a server's name to an MCP server. An agent attaches servers by name
with its own `mcp:` list, and each session of that agent gets them beside
aegis's own, on every harness.

```yaml
mcp:
  notes:
    url: https://notes.example/mcp
    headers: {Authorization: "Bearer ${NOTES_TOKEN}"}
  phone:
    command: uv
    args: [run, phone-mcp]
    env: {PHONE_STATE: /var/lib/phone}
agents:
  clerk: {harness: claude-code, model: sonnet, effort: high, permission: write, mcp: [notes, phone]}
```

An entry is HTTP, a `url` with optional `headers`, or stdio, a `command` with
optional `args` and `env`. An entry with both or neither is an error on its row.
A name takes letters, digits, `-` and `_`; `aegis`, and the name Codex gives it, are
reserved for aegis's own server.

`${VAR}` in a header or env value is read from aegis's own environment when a
session starts, so a token stays out of the file. aegis never puts a header or
env value in a harness's command line or in a file: each harness gets it through
its environment or its stdin. A `${VAR}` in a `url`, `command` or argument is an
error on its row, since those reach a command line every user on the host can
read; pass a key as a header or an env value instead.

The harness's environment is also its shell's and its stdio servers', so the
agent can read every attached server's values, as it can read aegis's own
session token. Codex hides them from its shell. Attach a server holding a secret
only to an agent you trust with that secret. Codex gives a stdio server its env
under the keys you wrote, so it refuses a key that is `PATH`, `HOME`, an
`AEGIS_` variable, one aegis's environment holds with another value, or one two
servers set to different values.

A session's servers come in this order: aegis's own, then its agent's `mcp:`
list, then what the host policy's `mcp` adds (see
[library](library#host-policy)). aegis refuses to start the session, and the
transcript says why, when:

- a `${VAR}` is not set in aegis's environment;
- the agent names a server no source defines;
- two servers have one name, from the file, `Server(mcp=...)` or the policy, or
  two of their header or env values would travel in one variable;
- the harness cannot take a server's transport. Every harness aegis drives takes
  both today.

The list is read at each start, so an edit applies at a session's next start,
and a running session keeps its servers. A server's tools run without asking, at
every permission level, as aegis's own do. On Claude Code, `read` runs in plan
mode, which refuses a tool its server does not mark read-only.

Settings has an MCP servers section: add a server as a URL or a command, edit
its headers or env, and press Test, which connects to it as the form holds it
and lists its tools. An agent's card lists each server to attach. `aegis doctor`
checks that each stdio command exists and each URL answers, and warns about a
`${VAR}` that is not set.

## Editing it

The file is the configuration. A running server notices a change within a
second and uses it, whether you saved it in an editor or on the Settings page,
with no restart. A file that does not parse leaves the last one that did in
force, and says so, so a half-typed edit never stops a spawn. A deleted file
means no agents and no queues.

The Settings page edits the same file as a form, every key on this page
included: agents with their chips, models, priming and kept tools, which one
is the default, the queues, recaps and side notes, terminals, the memory
caps, the context thresholds, nudges, notices, parking, untested versions,
workflows, the search embeddings and the network readings. A field left blank is left out of the
file, so its default holds; the field shows the default. It keeps the file's
comments and key order, and keys it does not read, and refuses to save over a
change made on disk since you opened it. Only an admin can save.

`aegis init` writes a first file from the harnesses installed on this machine,
proposing agents and queues and asking about each (`aegis init --yes` takes
every proposal). With Claude Code it proposes `opus`. With OpenCode it
proposes `free`, a cascade of every free model in its catalog that can run an
agent, best first by the ranking and unranked ones last; a cascade is asked
as one comma-separated list. A paid model never joins the cascade; a
catalog with no free model gets its best model alone. With both,
`opus` is the default, the `general` queue runs it and a `light` queue runs
`free` for reviews and research; with OpenCode alone, `free` is the default
and runs `general`. The Settings page's Set up offer, on a server with no
file, makes the same proposal.
It refuses to overwrite an existing `.aegis.yaml`.

## Suggested changes, applied from a card

The file is never written by a session. `config_suggest` puts a card with
the whole new text and its diff in the transcript; Apply writes exactly that
text, Not now writes nothing, and either way the session is woken. Only an
admin applies, as only an admin saves Settings. A file changed since makes
the card stale, and nothing is written. `/setup` uses it (see the page
setup).

## The theme

The theme is not in the file: each browser keeps its own. The Settings page
starts with a row for this browser, where the Theme chip picks one of ten:
Ink, Logbook, Electric, Phosphor, Blueprint, Amphora, Riso, Solari, Aizome and
Poster. The whole page changes at once, the colours of code in the transcript
and the pages agents send included.

## Check it

`aegis doctor` checks the file against the harnesses actually installed: that
it parses, that it has no key aegis does not read, that each harness an agent
names is on the PATH with its version and models, that each agent's model and
effort are ones its harness offers, that `default_agent:` names a usable
agent, that each queue is complete, and that the state directory is
writable. It prints one line per finding and exits 1
when any is an error. An agent can run the same checks with `config_doctor`,
and the Settings page has a Run doctor button.

The server also runs these checks on its own: 10 seconds after it
starts, whenever `.aegis.yaml` changes, and every 6 hours, since a harness can
be upgraded outside aegis. While the last run found a warning or an error, an
admin's new tab shows a row under the chips: "This server's setup has 2 errors
and 1 warning", with a `/doctor` button that starts a session to fix them with
an agent, and a chevron that unfolds each finding. Other people never see it.
