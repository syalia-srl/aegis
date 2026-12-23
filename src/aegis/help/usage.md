---
title: Usage
kind: howto
when: asking what the agents' work cost, on which repos and owners, for what kind of work, by whom and when
hints:
  - aegis usage --since 4w: four weeks' cost by model, purpose and repo; --split any. #the-dashboard
  - The usage page: the bar chart in the top bar, or Usage in the command palette. #the-usage-page
  - usage_read answers an agent's cost question in one call. #ask-from-an-agent-usage-read
---

aegis counts every turn as it ends. The journal's writer thread reads each
record a session stores and turns each finished turn into usage rows in
`journal.db`: the turn's cost, split over the tool calls it made, each with an
activity, a purpose and a repo. `aegis usage` reads those rows, so it answers
in well under a second and never rereads a transcript.

## The dashboard

```bash
aegis usage --since 4w
```

prints the window's cost at API prices, how much of it is estimated from
tokens, agent hours and hours waiting between turns, tool calls and errors
(non-zero shell exits apart), and the cost by model, harness, what woke each
turn, purpose, activity, owner and repo, the costliest sessions, the outcomes
the journal recorded (commits, pull requests opened and merged, issues closed)
with the cost per merged pull request, and a sparkline of the daily cost.

`--since` and `--until` take a date (`2026-10-01`) or a span back from now
(`6h`, `30d`, `4w`, `3m`). `--tz` buckets days and hours in another zone than
the system's.

## Split by any dimension

```bash
aegis usage --since 12w --by week --split owner --measure cost
aegis usage --split repo,purpose --json
aegis usage --split mode --where harness=claude-code --where person=ana
```

`--split` takes one or more of `person`, `owner`, `repo`, `harness`, `model`,
`mode`, `kind`, `purpose`, `activity`, `billing`, `context`, `session`,
`agent` (the session's agent preset) and `queue` (a worker's queue; none for
any other session). The Usage page splits its trend by `agent` and `queue`
too. Each turn also records the session that started it, which per-agent
budgets charge (config, [Budget an agent](config#budget-an-agent)).
`--by` buckets by `hour`, `day`, `week`, `month`, `dow` (weekday) or
`--by dow_hour`; `--by hour` alone shows the hour of the day. `--measure` is one of
`cost`, `tokens`, `secs`, `turns`, `sessions`, `calls`, `errors`, `exits`,
`waits`, `subscription` (or `sub`), `limit` or `whatif`. `--where
dimension=value` filters, and may repeat. `--json` prints the rows, the totals,
the outcomes, each subscription's split and, split by context, the context
facts.

## Subscriptions and context

```bash
aegis usage --since 4w --measure subscription --split owner
aegis usage --since 4w --split context --whatif 200k
```

A turn run on a subscription (Claude Code signed in, OpenCode Go, Cursor's
plan, Codex's plan) bills it; a turn on an API key bills `api`. `--split
billing` names each subscription, as `claude:<hash>` for Claude Code's
account. Name it and give
it a fee in the config's `usage.subscriptions` ([config](config.md)), and two
measures appear:

- **subscription** (`sub`): the fee's share. A week of the fee is the monthly
  fee times 12 / 52, and each rise of the weekly limit between two quota
  readings goes to what ran on the subscription in those hours, by its cost at
  API prices. A rise with nothing behind it is *elsewhere* (the provider's own
  apps, a machine aegis does not run on); what a week left at its reset is
  *unused*. The slices, elsewhere and unused add up to the fee. Before the
  earliest reading, or with no quota provider, the fee is *apportioned* by cost.
- **limit**: the points of the weekly limit used.

`--split context` groups by the context a turn peaked at, in bands of 0, 50k,
100k, 200k, 300k, 400k and 600k tokens. `--whatif` (100k, 150k, 200k, 300k or
400k) replays every session as if it had handed off whenever its context
passed that size: later calls carry less context, priced at cache read; each
handoff pays one cache write of a successor's start and the measured cost of
rereading, the median reading cost of real successors' opening five turns. The
`whatif` measure is that net saving, and the last line sums it.

The older views still work: `--sessions` lists the costliest sessions,
`--tools` the cost and calls by activity, `--session <handle>` one session and
`--model <id>` one model.

## Where a quota reading comes from

Claude Code supplies its five-hour and weekly windows on turns and through
its own usage command. Aegis asks for usage without sending a model prompt.
If the client supplies no windows, the card shows the last observation as stale,
or unknown until one arrives. Cursor shows unknown until it supplies a reading.

OpenCode Go shows five-hour, weekly and monthly usage. Aegis first asks the
installed CLI for the selected Console workspace. When that supplies no Go
reading, it asks the [documented Go usage API](https://opencode.ai/docs/console/go#usage)
with the existing Go key. Hover over a window to see the source and observation time.

## ChatGPT quota through Codex

A Codex login backed by ChatGPT shows a **ChatGPT** quota gauge in the Fleet
and beside Codex sessions. aegis asks Codex's own app-server for
`account/read` (without refreshing the token) and
`account/rateLimits/read` through a short probe, without opening a thread or
calling a model. It refreshes every minute and after turns, at most once per
30 seconds. Codex owns authentication, token refresh and the account file;
aegis reads no credential or login file. API-key-only logins have no
subscription gauge.

The account that identifies a reading is the email Codex reports for a
ChatGPT login, hashed before it reaches the screen or the shared cache. When
Codex reports no email, the reading is still shown but its account stays
unknown, and a cached reading from another login is never reused for it.
The allowance's actual duration determines whether it is the five-hour or
weekly window: some plans return the week as the primary window. Other
lengths keep the primary or secondary label and their own reset and span.
With multiple buckets, aegis shows the `codex` bucket rather than combining
separate model allowances. A failed fetch shows an explicit failure note or
marks the last reading stale, like the other quota providers. The `codex`
pool can also take quota lines for schedules, agents, queues and token
policies; the five-hour and weekly windows offer pace lines.

## Where a quota gauge says it will land

A gauge's arrow is where the window ends at its reset if you keep spending at
the current rate. What is spent is the vendor's reading, so only what remains
of the window is estimated:

```text
landing = spent + rate × hours left
```

The rate is how fast the percent has been rising lately, in points per hour: an
average that halves the weight of each hour every half-life. For a week the
half-life is 6 hours, for a 5-hour window 30 minutes, for a month about a day
(the window's length divided by 28). When agents stop spending, the arrow falls
toward what is spent within a few half-lives; when they start, it rises. The
rate carries across a reset, so a new window starts from the current rate rather
than from nothing. Hovering a gauge shows the rate.

Until this server has kept readings for one half-life, the gauge uses the
window's own average, blended with what your last finished windows spent:
`spent + remaining × (0.5 × usual + spent) / (0.5 + elapsed)`, with remaining
and elapsed as fractions of the window. `quota_read` says which one it used in
each window's `projection`, `rate` or `average`.

A window warns when it lands over 100% with half of it spent, and a `pace` line
holds new work while it lands over 100%. `quota.projection.half_life` in
`.aegis.yaml` changes the half-lives (help_read config#quota-projection).

## The usage page

Open it with the Usage button in the top bar (a small bar chart), with
**Usage** in the command palette (Ctrl+K), or by clicking the **Quota** label
above the quota gauges, on the Fleet or beside a session. One
row of controls changes every panel: the window (1, 4, 12 or 26 weeks, ending
this week, in your browser's time zone), what the trend is split by, and the
measure (spend at API prices, subscription dollars, tokens or agent hours).

- **Tiles**: the window's total and its change on the same span a window
  earlier, agent hours against hours waiting on the person, the share that ran
  without a person (agent, queue, workflow, scheduled run, monitor), the cost per
  merged pull request, and what subscriptions bought at API prices.
- **Trend**: the measure per week, stacked by the split.
- **Who the money goes to**: the measure by repo owner, split by server.
- **Repo by purpose**: each repo's measure as shares of its purposes.
- **When**: the measure by weekday and hour.
- **Driven by** and **Harness and model**: what woke each turn and what ran
  it; a model with no price shows its tokens.
- **Outcomes**: commits, pull requests and closed issues per repo, with the
  repo's measure and its cost per merged pull request.
- **Subscriptions**: per subscription, its fee for the window split over
  owners, elsewhere and unused, what it ran at API prices against the fee, and
  how much of it was apportioned without readings.
- **Context length**: the share of calls against the share of cost per
  context band with a call's mean cost, the peaks of sessions that handed off
  and of those that did not with `context.handoff_at` marked, and the replay's
  saving at every threshold, net of rewriting and rereading.

Any cell, bar or row lists the sessions behind it, costliest on top, and a
session opens its transcript. The page refreshes within 2 seconds of a turn
ending anywhere on the server. The footer says how much of the cost is
estimated from tokens, how many tokens have no price, and whether the
background count of older sessions is still running.

## Across linked servers

With linked servers (see Links), the page counts every server at once: each
panel adds up their rows, and a **servers** chip per server takes it out of
the panels or puts it back. A subscription that two servers run on counts its
fee once: its weekly limit is split over both servers' costs with this
server's quota readings. The footer says when each linked server last
answered ("beta answered 40 s ago"); the page asks them again every minute,
so their numbers are at most a minute old. A server that stops answering
keeps its last numbers, and one never reached, or running an aegis without
the usage page, is named as not reached. A session list behind a cell lists
this server's sessions.

## Ask from an agent: usage_read

An agent asks the same question with one call to `usage_read`. It takes the
CLI's parameters: `since` and `until` (`2026-10-01`, `today`, `yesterday`,
`7d`, `4w`), `by`, `split`, `measure` (rows are sorted by it), `where`, and
`tz`, and `whatif`. It returns the rows, their totals, the journal's outcomes,
the share of cost estimated from tokens, the count of tokens with no price,
each subscription's split (`subs`) and, split by context, the bands, peaks and
replay (`context`).

What did background work cost this week, per repo? Background work is every
turn no person woke: ask once per mode, or split by mode and repo at once.

```json
{"since": "7d", "split": ["mode", "repo"]}
```

and add the rows whose `mode` is `queue`, `workflow`, `schedule`, `monitor`
or `agent`. For one mode alone:

```json
{"since": "7d", "split": ["repo"], "where": {"mode": "queue"}}
```

A person's call counts every linked server and merges their rows, each
naming its `server`, with `servers` saying when each answered and whether it
is `live`, `cached` (its last answer) or `missing`. An agent's call, and one
with `server` naming this server, counts this server only; `server: "all"`
asks every linked server from an agent too.

## Import older work

aegis counts from the day it was upgraded. To count earlier work too, import
it once, on each server:

```bash
aegis usage import --claude-projects
aegis usage import --legacy ~/old-aegis/state
```

`--claude-projects` reads Claude Code's own session files in
`~/.claude/projects`, sessions run with or without aegis. Each file becomes a
session named `cc-<id>` whose turns have mode `outside`, with its repo from
its working directory; the mode filter on the page takes them out in one
click. A message aegis already counted is skipped, and so is a whole file
whose session aegis ran itself. Claude Code deletes these files after 30
days, so run the import soon after upgrading. An agent does the same with the
`usage_import` tool (or `aegis call usage_import` from its shell).

`--legacy` imports the logs of aegis before 2.0, as `aegis import-legacy`
does, then derives the journal and the usage tables again from every store.

Running either again adds nothing: each file imported is recorded with its
size and time, and one that grew since is read again in full. A rebuild of
the journal keeps imported sessions. The page shows them once it next
refreshes.

## What the numbers mean

- **Cost** is at API list prices: Claude's own running total where it reports
  one (on a subscription too), else the turn's tokens priced for its model.
  Cursor turns use an estimated token count (ACP sends none) priced the same
  way for the underlying model. This estimates the API value of observed
  turn activity. Cursor plan billing is unavailable. Devin turns report real
  tokens and context from the agent, but Devin has no list prices in aegis,
  so their cost stays unknown rather than estimated or priced. OpenCode turns
  and Cursor models without known API rates are recorded as unpriced.
- **Activity** is what a tool call's hands did: reading, testing, editing,
  committing, bookkeeping, server, web, other agents, showing; a turn with no
  tool call is talking.
- **Purpose** is what the work served: build, fix, refactor, review, docs,
  writing, planning, research, ops, coordinate or chat. A code edit takes the
  type of the commit that lands it (`fix:` is fix, `feat:` build); reading,
  testing and bookkeeping take the purpose of the next call that has one.
- **Repo** is the repository a call touched, named by its main checkout, so a
  worktree counts as its repo. Its **owner** is the account or organisation in
  its `origin` URL, or `local`; the config page says how to name owners
  ([config](config.md)).
- **Mode** is what woke the turn: a person, an agent, a queue task's result, a
  workflow, a scheduled run, a monitor, a page's answer, or other.

After an upgrade the server derives the rows of every older session once, in
the background. Until that finishes, `aegis usage` says how far it has come
and its answer is partial.

`aegis usage repo <path>` and `aegis usage repos <dir>` answer another
question, the cost of one repository against every transcript store, sessions
run outside aegis included; see [commands](commands.md).
