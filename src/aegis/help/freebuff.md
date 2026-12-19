---
title: Freebuff sessions
kind: howto
when: running Freebuff from New session, or understanding its consent dialog, human-only limits, isolated config and diagnostics
hints:
  - Freebuff asks for your acceptance on Enter; cancel keeps the draft. #consent
  - Freebuff runs only in human-directed main sessions; queues and agents cannot start it. #limits
  - Each session keeps its own Freebuff config, chat and copy of the sign-in. #config-and-conversation
---

Freebuff is an ad-supported coding CLI that runs interactively in a terminal.
aegis runs it on a private PTY behind the `freebuff` harness: choose
**Freebuff** on the Harness chip in a New session tab, press Enter, accept the
conditions, and each message you send is typed into the CLI as a paste and
one Enter. The assistant text, reasoning and tool calls come back from the
CLI's saved conversation as ordinary transcript rows.

## Consent

The first Enter with Freebuff selected opens a dialog that says Freebuff runs
under its own conditions: it is a free, ad-supported service; send each
message yourself; do not use it for autonomous or background work. **I accept
and continue** starts the session; **Cancel** (or Esc, or a tap outside)
leaves the draft in the form and starts nothing. Every new Freebuff session
asks again.

## Limits

Only a person in a main session can start or drive Freebuff. The server
refuses Freebuff from queues, workflows, schedules, agents, peer spawns and
handoffs, linked servers and automatic wakes. Its permission is `full` only;
the permission chip offers nothing else. The model and effort are chosen in
the Freebuff CLI, so the New session form hides those chips and the session's
catalog exposes only its fixed `freebuff` model.

aegis passes no Aegis MCP credentials or host prompt to the child in this
slice, so Freebuff uses its own tools and does not call `aegis` tools. The
transcript and archive stay in aegis even if the provider later removes its
files.

## Config and conversation

Each session gets its own Freebuff config directory under
`<state>/freebuff/<log_id>/config` and the child runs with
`FREEBUFF_CONFIG_DIR` pointing there. On first start aegis copies only the
sign-in and settings files from the person's `FREEBUFF_CONFIG_DIR` (default
`~/.config/manicode`) into it, never projects or run state. The session binds
to the exact conversation id under that directory and resumes with
`--continue <id>`; it never picks the newest chat from a shared home. A resume
replays nothing the transcript already holds.

Freebuff writes user, text, reasoning and tool blocks to `chat-messages.json`.
aegis folds each block once, updates a growing text part in place, marks a
`[response interrupted]` reply as an interrupted turn, and names an unknown
block type without its content. Esc sends Freebuff's own cancel gesture once.
A changed or blocked turn still ends with a result row.

Freebuff sign-in is its own: run `freebuff login` on the machine if startup
says `Press ENTER to login`, then start the session again. If Freebuff says
another session is active, finish or take over that session in the Freebuff
CLI; if it reports no hours left for the chosen model, choose another model or
plan in the CLI. aegis stops the session with that message instead of typing
your prompt into a prompt it does not recognise.
