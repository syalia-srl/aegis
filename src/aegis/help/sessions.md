---
title: Sessions
kind: concept
when: starting, steering, renaming, sleeping, waking, restarting, parking, archiving and reopening agent sessions
hints:
  - Put a session to sleep to free its process; a message wakes it. #sleep-wake-restart-archive-and-reopen
  - Steer a running agent by typing while it works. #steer-a-running-session
  - A quiet session works without marking its tab for your attention. #quiet-sessions
---

A session is one agent's conversation, run by its harness (Claude Code,
OpenCode or Codex) on this server, with a tab in every browser. It outlives
its process: a session is live while its harness runs, asleep when it has
no process and keeps its conversation, and archived once you archive it.
Closing the browser leaves every session running.

## Start a session

Open a new tab with the New session button at the end of the tab bar, or Alt+N. Type what the
agent should do and press Enter; Shift+Enter adds a line. The session starts
and its tab opens. On a touch screen Enter adds a line and the send button
starts the session, so a mistap does not start one with half a message. The
line above the box is the working directory, inside the server's root; click
it to change it. The box works like a session's: attach, mic and send sit
inside it.

The chips on the line under the box say what runs the session: the agent,
then its harness, model, effort and permission. Picking an agent fills the
other four from its preset. Change any chip to override it for this session
only; the agent chip gets a star, and a reset button appears that puts the
preset back. An agent is a named preset from
`.aegis.yaml` (see the configuration page). Files dropped, pasted or attached
with the paperclip go out with the first message.

An agent starts a session with `session_spawn`, and a person can type
`/spawn <agent> <prompt>` in any session's box (see the commands page). A
first message that starts with `/` runs as if typed in the new session's box,
so `/feedback <words>` runs aegis's command instead of reaching the harness as
text; start it with `//` to send a leading `/`.

## An untested harness version

Each aegis release is tested with a range of versions of each harness. When
the installed one is outside it, a session you start pauses on a dialog that
names the version, the range, the binary aegis found (its real path, past any
symlink) and the command that installs the newest tested version with the
installer that put it there, with a copy button. Start once starts it, and a
later message to that session does not ask again while the version stays the
same. Always allow adds that exact version to `harness_versions.accepted` in
`.aegis.yaml`, so it never asks for it again; the next update asks. Cancel
starts nothing and keeps what you typed. Only an admin sees Always allow.

A session started by an agent, a queue, a schedule or a workflow, or a parked
session that wakes, starts without asking. Its transcript gets one notice with
the same version, path and command, and an agent's `session_spawn` result
carries it too. aegis does not install anything: run the command, and the next
session starts on the tested version. The configuration page says how to turn
the question or the notice off.

While a session runs on an untested version, the harness row of its panel names
that version in the warning colour; hovering it shows the tested range.

## From the Help tab

Every help page has a Guided tour button. On a tutorial it starts the
tutorial's guide; on any other page it starts a guide that turns the page into
steps you try. To ask an agent a question about aegis, type the question in
the Help tab's search box: an Ask an agent row appears above the results, and
it starts a session whose first message is your question and, when a page
is open, the page you were reading. Both open a new tab from the default agent and
spend quota; Enter in the box still opens the best result.

## Permission

Permission says what the agent may do, from least to most. aegis has no
approval prompt, so what a level does not allow is refused, not asked:

| permission | Claude Code runs in | in short |
|---|---|---|
| read | plan mode | reads and plans; changes nothing |
| write | accept-edits mode | edits files; a command that needs approval is refused |
| auto | auto mode | edits, and runs the commands Claude Code's checks allow |
| full | bypass-permissions mode | runs anything without asking |

OpenCode and Codex map the same four levels onto their own rules. A session
with read permission can still call aegis's tools that read or report (its
plan, its card, `session_list`, `peer_read`, `help_search`, `journal_note`,
`file_send`, `monitor_sessions` and the like), but none that starts, messages
or closes a session, enqueues, cancels or resumes a task, arms a monitor, or
works with artifacts. An agent can start sessions only at its own permission
or below. `/permission` changes a live session's permission from its next
turn, and an asleep session's when it wakes.

## Steer a running session

Type in the session's box and press Enter. A message you send while the
agent works reaches it during the turn: Claude Code reads it at its next tool
call. Messages from other sessions and from aegis are held until the turn
ends, unless an agent sent a handoff as urgent: that one reaches the turn the
same way yours does, and its row shows `steered in`. Esc Esc interrupts the turn: press Esc twice within a second. One Esc closes a dialog or a menu and leaves the turn running.
`/model`, `/effort` and `/permission` switch those for this session; clicking
the chips under the box does the same.

## Dictate a message

The mic button in a session's box and in the new-tab box, or Alt+M, records
you and writes what you say into the box. Speech is transcribed in your
browser, and nothing is sent until you press Enter, which first finishes the
words still being transcribed.

Dictation mishears words, names and terms. A message whose box got dictated
text since your last send tells the agent so: after your text it reads a line
saying that part of the message was dictated and may contain transcription
errors, so it reads by context and asks about what it cannot make sense of.
Your row in the transcript shows "🎙 dictated" in place of that line. Emptying
the box forgets the mark. A message to a session on a linked server, or one
queued while offline, goes without the line.

## Record an audio message

In a session, press and hold the mic until the two choices appear. Slide to
**Send audio** and release to send the take with your draft. The target under
your pointer lights up as you move. Release over the mic for dictation, or
press Esc to discard the take. You can use the same gesture with a mouse.
With a keyboard, open Microphone modes, focus Send audio, and press Enter
when you finish speaking. Capture starts when you open the choices.

The new-tab box offers audio before you have a session. Hold its mic and
release to send the take with the first message. Sliding up locks that
recording until you press stop.

The recording is an attachment, nothing is transcribed. aegis saves it in
the session's inbox as Ogg Opus, mono, 16 kHz, about 200 KB a minute, and the
agent reads its path and its duration after your text. The conversion needs
`ffmpeg` on the server; without it the file keeps the format the browser
recorded (WebM or MP4) and the duration is the browser's own measure. A take
under a second is not sent.

An agent that needs your voice itself, a narration to cut a video to for
example, asks you to hold the mic rather than record in another app.

## Speak in realtime

In a session, hold the mic and slide past Send audio to **Realtime**. Release
to select it. With a keyboard, open Microphone modes and select Realtime.
Your speech from the start of the gesture goes to the session where you
pressed the mic. You can visit other sessions and keep typing while the
status bar shows where the mic is listening.

The browser sends a block of text after 10 seconds of continuous silence or
60 seconds from the block's first speech, whichever comes first. Speech
recognition runs in the browser. Each block arrives as a message from you,
and Codex and Claude Code can read it during a running turn. Consecutive
blocks fold together with the latest phrase showing. Expand the row to read
the earlier phrases.

If recognition fails twice, the browser keeps the audio and pauses delivery.
Choose **Retry speech** in the status bar to send the recovered block and the
ones behind it in order. You can retry from another session or after you
stop the mic.

If the session refuses a finalized block, **Retry delivery** resends it in
place with the same receipt. **View unsent speech** opens selectable text
for the finalized blocks still waiting. You can copy the text if the
destination can no longer accept it. Keep the page open until you recover
or copy the speech.

Choose **Stop mic** in the status bar from any view. It closes the microphone
immediately. The browser sends any remaining words in order and then tells
the session that capture ended, even if you said nothing. Microphone
permission and HTTPS or localhost are required.

## Rename it

A session has a handle, two or three lowercase words joined by hyphens, unique
among the open sessions on this server, and an optional title of one line. An
archived session's handle is free to take: reopening that session then gives it
the handle with a number added (`docs-sweep-2`) when an open session holds it. Click either at the top of
the session panel (Alt+B) to edit it, or type `/rename <handle>` or
`/title <text>`. An agent renames its own session with `session_rename`, setting
both a handle and a title in one call; until it has set both, `turn_end`
reminds it.

Under the title the panel shows the handle as peers address it,
`handle@server`, so a session on a linked server says where it runs. A queue
worker also carries the `worker · <queue>` badge its Fleet card has.

## The repos a session works in

The session panel's Repos row lists each repository the session has written
a file in or committed to, newest first, one line per repo: the repo's name,
its branch (or `⑂` and the directory of a linked worktree, or `n checkouts`
when the session worked in several of the repo's checkouts), then `~n` for
files the session wrote and has not committed, `↑n` for its commits no remote
has yet, its open pull requests as links to GitHub, or `✓` when nothing is
pending. A dot marks a repo another open session also wrote in. A repo stays
listed once clean, so the row also records where the session worked.

Hover the row, or tap it on a phone, for its card: one section per repo, and
in it one block per checkout (the main checkout first, then the worktrees)
with the branch and upstream, the uncommitted files, the unpushed commits, the commits the session
left there and its PRs with their state and CI, files other sessions left
dirty in the same checkout. Below them each other session working in the repo
is named once, with the checkouts it wrote in. A commit
counts as pushed once a remote has it or an equivalent patch, so a PR merged
by rebase with its branch deleted reads as clean. A write shows within
seconds, mid-turn; git is asked at most every 10 seconds per worktree, and
only for sessions a browser shows. PR state and CI come from `gh`; without it
the card lists the PRs the journal saw and says their state is unknown.

## What the agent reports

Two calls keep the person informed without reading the transcript:

- `plan_update` sends the whole plan each time, each item pending, doing or
  done. It shows in the session panel, with the time each item took, and on
  the session's card in the Fleet.
- `turn_end` labels the turn the agent hands back: needs_you when the
  message asks something, review when it gives something to read or reports
  a step while work remains, done only when the whole task is over, with a
  one-line summary and up to three replies
  the person can click to answer (see [Reply chips](#reply-chips)). Its answer says what the person has
  seen from the agent this turn: nothing yet, and the agent writes its whole
  message after the call; or how many messages and how the last begins, so
  the agent closes in a line when its answer is already there. Past 300k tokens of context its answer
  names the size, and at a break the agent calls it again with `handoff`: a
  brief that lets a fresh session continue the work. A done card offers an
  Archive button, so aegis refuses done while the plan has items not done,
  or while a monitor, queue task, background task or workflow will still
  wake the agent: it finishes or trims the plan, cancels what it no longer
  waits on, or passes review. A done it accepts also lists what the session
  left in the repos it worked in, as the Repos row counts it but probed again
  that moment: a worktree still there, uncommitted files it wrote, unpushed
  commits, a branch with its commits and no pull request, an open pull
  request. The agent resolves what is its work and calls done again, and
  ignores the rest; done is never refused for it.

The mark on the tab and the card comes from `turn_end`, except working,
waiting and error, which aegis sees for itself; a turn with no `turn_end`
reads as done. A session that drifts gets one nudge from aegis: when its plan
has gone stale after a stretch of work, or two seconds after a turn ended
without `turn_end` when nothing explains the silence (a live monitor or queue
task does). The `nudges:` block in `.aegis.yaml` sets both (see the config
page).

## Reply chips

When `turn_end` offers replies, they appear in a row at the end of the transcript:

- Click or tap a chip to send that text in the current session, as before.
- Right-click the chip (or long-press on a phone) opens a menu with **Insert
  into composer** and **Spawn with this prompt**. Insert puts the chip text at
  the caret (or replaces a selection) without sending; the draft that was
  already there stays. Spawn opens New session with the chip text as the
  starting prompt, so you can amplify it, pick model/agent, and start. An
  embedded chat offers Insert and uses its own composer.
- From the keyboard: with the transcript focused, **j** down to the chip row
  (or **Shift+G** for the last row — plain **g** is the first row). **Tab** /
  **Shift+Tab** then walk only that row's chips, not the rest of the UI. Menu
  or Shift+F10 on a focused chip opens the same menu (arrows and Enter pick an
  item). The chips stay until the next send.

## When a background task ends

Claude Code wakes the agent with a message of its own when a background
command or a subagent it started ends. The transcript draws it as an inbox
row, not as your message: a header such as `background · failed · exit 1`
(red when the task failed or was stopped), the command's
opening comment or the subagent's name under it, and the command, or the
subagent's report, and the file its output went to, folded below. Click the
fold to open it.

## Toasts

Refusals and failures, and the "Nobody needs you" note, show as cards in the
corner, above the message box in a session and across the screen on a phone.
They leave on their own after a few seconds, stack up to three and hold while
you hover them; × dismisses one.

An agent shows one line in every open browser with `toast`, without ending
its turn: a heads-up you should see while it keeps working. The card names
its session, and a click opens the session's tab. While the page is hidden
it also arrives as a desktop notification, if the browser allows them. A
session can send six a minute at most, and one with read permission can send
them too.

## Notices

aegis tells every live session when the host runs short: the disk is full,
memory is short, the CPU is saturated or the quota runs ahead of pace.
These four kinds wait until the session finishes its first turn, including
for workers. If still active, they ride on the next eligible message or tool
result. Announcements and notices about the session itself can arrive during
the first turn. A notice never starts a turn or goes into the system prompt. It rides
on the session's next message. During a turn, Claude Code reads it right after
the agent's next tool call of any kind. Codex, OpenCode, Cursor and pi read it on
the result of their next aegis tool call, and a call made with `aegis call`
carries none, so its output still parses. An agent reads a block headed like
an inbox message:

```text
> from aegis:notice · disk · warn · 2026-10-18T09:12:04
The disk holding aegis is 94% full: 4.8 GB free of 75.0 GB. Use this reading when choosing how to run the assigned task.
```

The transcript shows it as an aegis row under the message or the tool call
that carried it; your own row shows only what you typed.

Disk, memory and CPU notices give sessions and workers a short reading they
can use to adapt the task already assigned. The disk notice also names a
writable alternative with more free space if it is below the disk's
`clear:` level. Only disks shown in the host meters can be named.

Each session is told once per episode. An episode starts when a reading
reaches `on:`, is told again when it reaches `critical:`, and ends only when
the reading falls below `clear:`, so a disk hovering at the line is not
announced twice. When it ends, every session that was told gets a one-line
clear. A notice at critical also shows you a toast, once per episode.

| kind | reading | on, critical, clear |
|---|---|---|
| disk | the fullest filesystem holding the config root or the temporary directory | 90, 97, 85 |
| memory | percent of RAM not available, or memory pressure (PSI full avg60) at 5 or more | 90, 95, 85 |
| cpu | CPU pressure (PSI some avg60), or the load over the CPU count times 25 | 50, none, 30 |
| quota | the account's quota windows, for sessions that draw on that account: warning when a window is on pace to run out before its reset with half of it spent, critical at 90% spent | warning, critical, normal |
| announce | what a person or an admin's agent wrote | as written |

Memory and CPU notices also say what the reading session itself holds and
which session holds the most (see [Load](#load)). The memory notice includes
the pressure reading when available. For quota, one person-opened session per
account and owner can ask you what to do. If it closes, another person-opened
session can take over. Spawned sessions and workers report back to whoever
started them.

The `notices:` block in `.aegis.yaml` moves the lines or turns a kind off
(see the config page).

### Notices about the agent's own work

The same channel tells an agent about its own work, so it does not have to
ask. Its next message carries a status block when what it tracks changed:

```text
> from aegis:notice · status · info · 2026-10-20T07:41:12
plan 3/7 · doing: write the stall check
monitor mon-5e1f tests 40%
queue tasks out: 2 running (review-a, review-b)
```

The status block rides only on messages, never on a tool result. Warnings
ride on both, once, and say when they end: a plan untouched for ten minutes
of work, a monitor that has stalled, cannot run its check or has overrun
its ETA (see the monitors page), and each message held for the turn's end:

```text
> from aegis:notice · held:m1792684879882 · warn · 2026-10-22T12:04:11
agent:director waits for your turn to end: "Scope changed: do #47 only, then end with done." End your turn early if it changes your work.
```

`notices: {held: false}` turns the held warnings off. After the context is
compacted, the next message tells it all again.

## Announcements

`/announce aegis restarts at 14:00 --until 14:10` tells every agent on the
server something, once, the same way. `--until HH:MM` ends it by itself
(today, or tomorrow when that minute has passed) and `--critical` also shows
a toast. An agent calls `notice_announce` with `text=`, `level=` and
`until=`; `clear=` with an id ends one early, and a call with neither lists
those in force. Each agent gets the text and one line more, "This was
written by ops-agent, not measured by aegis.", naming the agent's handle or
your name as the author; the agent that wrote it is not told its own.

## Order the tabs

The session tabs' order is this browser's own, and a reload keeps it. Sessions can
also sit in a group: one block in the bar, drawn under the group's name, with
a group name at its head. Click the count chip to fold the block to one tab and
`+N`, and again to unfold it. Click the group's name to open its page: the
Fleet over just its members, in the same order, quiet sessions and workers
included, where a card opens that session.

A group fills by itself. What a session spawns or enqueues joins that
session's group, and a session in no group that starts its first child makes a
group holding both, with a generated name such as `brisk-backus` (`-2` when
the name is taken). With `group_names:` set (config#group-names), an agent
renames it from what its members work on each time one joins or leaves, and
gives it a one-line title, shown when you hover its name and on its Fleet
card; a name you or an agent chose stays. A person's `/spawn` joins the group of the tab it was
typed in, making one if that tab has none. A group with one open member is
drawn as that member's plain tab; its record stays, so a later spawn rejoins
the same name.

To edit a group by hand:

- Drag a tab onto another lone tab to put both in a new group, or onto a block
  to join it. Drag a member to the gap between blocks to leave its group; what
  it spawned stays behind.
- The tab menu (right-click, or a long press) has Move to group, with New
  group and this server's groups by name, and Leave group.
- Double click the group's name, or choose Rename group in its menu, and type
  the new name in place: Enter saves, Escape cancels.
- Ungroup, in the group's own menu, leaves every member where it is. Archive
  group… in the same menu closes them all, after one question.
- A group on this server holds this server's sessions only: a tab from a
  linked server cannot be dropped into one, and the menu says why.
- An agent groups sessions with `session_group`: handles and a name put them
  in that group, handles alone make them leave, and a group and name with no
  handles rename it.

While a block is folded, its members stay inside it, whatever their mark: the
group's tab shows the most urgent mark among them, and its `+N` chip turns
alert while one needs you. Unfold the block to see which. The member you are
looking at is the one exception: it stays drawn beside the block, in the
group's colour, and the block stays folded.

Alt+Shift+[ and Alt+Shift+] move the tab in front one place earlier or later, by
the same rules, from the message box too: a member within its group, a lone
tab around its neighbours. Dragging the group's name carries its whole block.
Drop to the left or right in the top strip, or above or below in the left list.

## Switch between sessions

To put session tabs down the left, open **Settings → This browser** and
choose **Vertical** under **Session tabs**. Choose **Horizontal** to put
them back across the top. The choice takes effect immediately. Use **Sessions**
in the header to collapse or reopen the left list. Its fold is independent
of the session details panel. The browser remembers both choices for new and
reloaded windows. At 760 px or less, the horizontal strip takes over until
the window is wide enough for the saved layout.

Alt+P lists every open session: this server's at the top, then each linked
server's in the Fleet's order, then the quiet ones from all of them, each
named with its server. A row shows the session's mark, handle and title, its
state and when it last changed, and the line it is on: what it asks you, its
plan item, or what it is doing.

- Within a server, the sessions that need you lead, then errors, then
  results to review, the longest waiting on top, as Alt+J walks them. The
  rest follow, the most recent on top.
- Type to narrow the list by handle, title, that line or the server's name.
  Arrows, Tab or Alt+P move; Alt+Shift+P moves back; Page Down and Page Up go
  to the next or previous server. Enter opens the session; Esc closes the list.
- Opening a quiet session brings its tab back, as a click on its Fleet card
  does.
- The "N ▾" button at the end of the tab bar opens the same list. It shows
  while the horizontal tabs overflow, on a phone, and whenever the desktop
  list is vertical, even with the left list collapsed. On a phone the
  switcher fills the screen, and the close button beside its field takes you back.

Alt+J opens the next session that needs you, in that same order, and lands
with the start of its last message at the top of the transcript, where its
reading starts. Alt+U goes from there to its first unread message.

## Quiet sessions

A quiet session runs in the background, with no tab. Its card stays in the
Fleet, dimmed and marked quiet with a crossed-out eye, inside its group's
stack; a quiet session in no group sits in the last group of "Needs you
first". Its tab comes back by itself when a turn ends done, review,
needs_you or error, so you see what it has for you. A quiet member counts in
its group's `+N` and appears on the group's page. Quiet is a mode, not one
turn: when the next turn starts, because you answered or because a monitor, a
task or a schedule woke it, the tab goes away again. It stays quiet until you
unquiet it. A queue worker comes back only on an error.

- The Quiet button in the session panel, beside Sleep, quiets a session in
  any state, and pressed again unquiets it. Alt+Q does the same for the
  session in front, from the message box too.
- `/quiet` in a session's box quiets that session or unquiets it, as Alt+Q
  does.
- An agent calls `session_quiet` with a handle, its own included.
- The tab menu offers Quiet, or Unquiet on a quiet session.
- Clicking a quiet card in the Fleet unquiets the session and opens it.
- Opening it from the Alt+P list does the same (see
  [Switch between sessions](#switch-between-sessions)).

A session spawned with `--quiet`, or `quiet` on `session_spawn`, is quiet for
its first turn only.

Quiet is about the tab, not the process: a quiet session keeps working, and
sleeping one keeps it quiet. Wake, Continue and Restart leave it quiet too;
Reopen clears it.

## Autoclose

Autoclose is your word, given ahead of time, that a session should close
once its agent finishes. While it is on, the agent can end a turn in three
ways only: done with `close`, which archives the session as soon as nothing
it started still runs; review; or needs_you. A `turn_end` with done and no
`close` is refused with a message that says so, and the agent picks one of
the three. You no longer have to tell it "close when you are done".

- The Autoclose button in the session panel turns it on and off; it shows
  in the accent colour while on.
- The menu of a session's card or tab has Autoclose on and Autoclose off.
- `/autoclose` in a session's box toggles it; `/autoclose on` and
  `/autoclose off` set it.

Only a person turns it on or off: no agent tool does. It stays on across a
sleep, a restart and a reopen. Everything that refuses `close` still
refuses it: a live monitor, a queue task, a workflow run, or a session it
started that has not ended done. The agent waits for those, or cancels
them, before it ends done.

## Menus

A session's card in the Fleet and its tab carry the same menu. Open it with a
right-click, a long press on a touch screen, or the ContextMenu key or
Shift+F10 on a selected card; Shift with a right-click keeps the browser's own
menu. Arrows move through it, Enter runs an item, Esc closes it.

It shows only what applies to that session now: Open, Open in new tab, and
Quiet or Unquiet; then Interrupt while it works, Wake while it is asleep,
Continue while it is not working, Sleep while it is not asleep, Restart, and
Hand off; then Rename…, which
opens the session with its handle ready to edit; then Archive. Each acts on
that session, not on the one shown. A step of a running workflow shows the rest
disabled, with the reason as the item's tooltip. A terminal's card has Open,
Open in new tab and Archive.

The tree in the Files view has a menu opened the same way, and so do the
Journal's entries (Open commit or Open PR, when the entry has one on GitHub,
and Go to session) and the archive's rows (Read and Reopen).

## Sleep, wake, restart, archive and reopen

| verb | where | what it does |
|---|---|---|
| Interrupt | the menu, Esc Esc, the button beside Send | ends the turn the agent is working on. One Esc closes a dialog or a menu; Esc again within a second interrupts |
| Sleep | the menu, the panel, `/sleep` (`/stop` is an alias) | ends the process and keeps the conversation; the session is asleep until a message wakes it. When ending it would also end a background task, a harness timer or a process it left running (a `nohup` command, a dev server), the menu and the panel ask first and name them; when aegis cannot check, they ask anyway |
| Wake | the menu, on an asleep session | starts the process and sends nothing. Like a message, it is refused while the quota gate is closed, and it asks before starting a harness version outside the tested range |
| Continue | the menu and the panel, on a session that is not working | sends "Continue" to the agent, which wakes an asleep one |
| Restart | the menu, the panel, `/restart` | ends the process and starts a fresh one on the same conversation; nothing is sent. On a working session it asks first, typed or clicked, since it cuts the turn. Use it after a change to the agent's MCP config or when the harness hangs |
| Archive | the menu, the panel, `/archive` (`/close` is an alias), a middle click on the tab or card, Alt+A in a session | archives the session, and its tab goes away in every browser. A session that is not done asks first |
| Reopen | the archive, an archived session's panel | gives the session a tab again, asleep, ready for the next message |

An asleep session's card is marked `zz` with the reason it has no process:

- `slept`: someone slept it (Sleep, `/sleep`, or an agent through
  `session.stop`);
- `idle`: aegis parked it (see below);
- `exited`: the harness ended on its own. Mid-turn or with a non-zero code
  the card also shows the error; between turns with code 0 it does not;
- `server`: the server restarted under it.

- The archive is the list at the bottom of the Fleet. Filter it by title,
  handle, directory or agent; Read opens a transcript without starting anything, and
  Reopen gives the session a tab again, asleep, ready for the next message.
  Read and Reopen are icon buttons on each row, and in an archived session's
  panel Reopen is a tile like Sleep, Restart and Archive.
- The archive leaves out queue workers, because a worker's result already
  went to whoever enqueued its task. When some match, the Queue workers chip
  in the archive's header says how many, and a click adds them to the list.
- On a phone, a session marked done ends its transcript with an Archive
  button that archives it in one tap.

## Parked sessions

A Claude Code harness holds about 300 MB while it waits for the next
message. When an admin turns parking on for a harness (the configuration page
says how), aegis ends the process of an idle session of that harness that
nothing needs, and the next message resumes it with its context. aegis checks
every 30 seconds. A session parks once all of these have held for the
harness's idle time without a break, and none of the cases in the next list
applies:

- its harness is idle, with a process;
- its last turn ended with `turn_end` (done, needs_you or review), or it
  waits on a monitor, a queue task or a session. A turn that ended without
  `turn_end`, a person's slash command and no turn yet do not qualify;
- it holds no message for the harness.

These sessions do not park:

- a queue worker;
- a session whose transcript is open in a visible page, in this browser or
  in one on a linked server. A hidden tab, a transcript docked beside
  another, and the Fleet do not count;
- a session with an open background task, such as a background Bash call, a
  Monitor or a background subagent, which wakes the session when it ends;
- a session whose harness has called ScheduleWakeup or CronCreate. Those
  timers live inside the harness, so the call keeps the session up until its
  process ends for another reason, even after the timer fired or was deleted;
- a session with a process left running, such as a `nohup` command or a dev
  server. For Claude Code, a process the harness started directly that is
  not a shell, such as a stdio MCP server or a plugin's helper, does not
  count: it ends and starts again with the harness. An MCP server started
  through `sh -c` does count. For Codex and OpenCode every child process
  counts, so a session of theirs with any MCP server never parks.

A parked session is asleep with the reason `idle`. It keeps its tab, its mark
and its place in the attention counts, and leaves the live count and the
context average. Its Fleet card carries a chip such as `zz idle 20 min`, its
composer reads "Asleep after 20 min idle. Typing wakes it.", and its
transcript gets a row such as "asleep after 20 min idle". The Fleet's header counts every asleep session,
as in `3 asleep · ~0.9 GB idle`: the memory each parked harness held when it
parked, without the processes it had started.

Any message wakes a parked session: one you send, a monitor's or queue's
callback, a handoff from another session, or one of aegis's nudges. Opening
its transcript does not. The first keystroke in its composer starts the
harness while you type, and a "Waking · resuming the harness" row shows in
the transcript until it is back. A wake costs one harness start, about 3 s
for Claude Code; slow SessionStart hooks in the checkout add their own time.

Sleep on a parked session changes its reason to `slept`: typing no longer
wakes it, and it stays asleep until someone sends it a message.

## When the server restarts

A restart of `aegis serve` continues the turns it cut, each with a note that
the server restarted, and then sends the messages sessions were holding,
instead of leaving each session for you to start again. A turn continues up
to twice in a row after clean restarts and once after a crash; the next cut
leaves it waiting for you, with a note saying so. After a crash, a harness
the dead server left running is ended first. A harness that failed on its own
is not restarted.

## Pause every session

When the sessions together overload the host, a restart alone brings the
load back: it continues every turn it cut. Pause every session instead.

- **Settings, Sessions, Pause all**, on a running server. Every session's
  process ends, and with it whatever its agent left running: builds, test
  suites, browsers. A turn this cuts shows `paused: the person paused every
  session` in its transcript.
- **`aegis serve --paused`** starts or restarts with every session paused:
  the turns the stop cut stay cut, in a one-off run or a systemd drop-in.

While the pause lasts, nothing new starts. Messages from agents and monitors
wait in each session's held list, queued tasks stay pending, and spawns
wait, each saying why: `the person paused every session`. The pause lasts
across a restart, until you lift it:

- **Resume all**, in the same place, continues each cut turn with a note
  that the pause cut it, sends what each session held, and starts what
  waited.
- **A message you write to one session** resumes that session alone, with
  its cut turn. The others stay paused. An agent's message cannot resume one.

## Load

aegis measures every session's CPU and RAM every 5 seconds: what its agent
and everything the agent started use, test runs and builds included. The
CPU is in cores over the last minute, so 2.0 means two cores busy; the RAM
is the resident memory, in GB.

- The sidebar's Usage row shows a `load` line, `2.0 cores · 3.1 GB`.
- A Fleet card shows the same in its footer while the session holds at least
  one core or 1 GB, so an idle session's card stays quiet.
- `session_list` gives each session here its `load`, `{"cpu": 2.0,
  "rss_gb": 3.1}`, or null while it has no process, so an agent can see who
  loads the host before it starts a build.
- The memory and cpu notices name the reading session's own figure and the
  session that holds the most, when that one holds at least a core, or a
  tenth of the RAM.

With a cgroup per session (see the config page's Memory per session), the
kernel counts each session's processes. Without one, aegis follows each
process up to the agent that started it, and a process that left that tree,
such as a background test run whose shell ended, is counted by the
`AEGIS_SESSION` it inherited. Memory shared between processes is counted
once per process, so the figure ranks sessions; it does not add up to the
host's.

## A session's environment

Every process aegis starts for a session, and every command or hook that
process runs, inherits `AEGIS_SESSION`, the session's log id, and up to six
variables that say where the session came from. They are a stable interface: a
hook reads them instead of reading aegis's registry files, which stay private.

| Variable | Value | Set when |
|---|---|---|
| `AEGIS_CONTINUES` | log id of the session this one continues | it is the fresh session of a handoff: `/handoff`, an autohandoff or `session_handoff` |
| `AEGIS_SPAWNED_BY` | log id of the agent session that started it | an agent on this server spawned it with `session_spawn`; a workflow node carries the session that armed the workflow |
| `AEGIS_SPAWNED_FROM` | `handle@server` (or `person@server`) | a spawn arrived over a link from that server |
| `AEGIS_QUEUE_TASK` | the queue task id | it is a queue worker |
| `AEGIS_WORKFLOW_RUN` | the workflow run id | it is the session of a workflow node, or of a judge that grades one |
| `AEGIS_SCHEDULE_RUN` | `<name>#<run>` | a schedule started it, or it was started with `session_spawn` by a session a schedule started, or it is a node of a workflow a schedule launched |

A session you open from the interface has none of the six. A session can
carry several: a node of a scheduled workflow has `AEGIS_WORKFLOW_RUN`,
`AEGIS_SPAWNED_BY` and `AEGIS_SCHEDULE_RUN`. A queue worker an agent enqueued
and the continuation of a scheduled session do not carry
`AEGIS_SCHEDULE_RUN`: they carry `AEGIS_QUEUE_TASK` or `AEGIS_CONTINUES`
instead, and a worker does not name the session that enqueued it.

- **Absent, never empty.** A variable that does not apply is not in the
  environment, so one test, `[ -n "$AEGIS_QUEUE_TASK" ]`, tells the cases
  apart. aegis removes all six from what it inherits, so a server that itself
  runs inside a session does not pass its own on, and a host's spawn
  environment cannot set them.
- **As of the process's last start.** The values are read each time a process
  starts: first start, wake or restart. After a parent hands off, its children
  name the new parent from their next start; until then they name the old one.
- **Values are ids, not handles.** A handle can be renamed; the log id is the
  key every aegis record uses.
- **The workflow node is not a variable.** A run may reuse one node's session
  for a later node, and a running process's environment cannot change. The node
  is in the `> from workflow:… · node <id>` header of the message that starts
  each step.
- **Codex.** The six reach its shell unless your own Codex configuration
  narrows the environment its shell inherits (the shell environment policy's
  inherit and include-only settings) and leaves them out; aegis only adds
  excludes there.

A hook that tags the spend of a queue worker:

```bash
if [ -n "$AEGIS_QUEUE_TASK" ]; then
  echo "session $AEGIS_SESSION works task $AEGIS_QUEUE_TASK" >> "$HOME/spend.log"
fi
```

## Context and the cache

The Usage row's card shows the session's context and, under it, three
counters: tool calls, the share of the last ten calls' input read from the
prompt cache, and compactions. A healthy session reads nearly all of its input
from the cache. The share turns red below 80% while the session is warm,
which means something broke the cache: a model switch, an MCP server added
mid-session, a changed prefix.

A Claude Code session that has sat idle for an hour has lost its cache. When
its context is over 100k tokens, its tab says so at the end of the transcript: the next
message rewrites the whole context, as much as about 20 warm turns read.
`context:` in `.aegis.yaml` moves both thresholds (the config page says how).

## Aegis tools first

The primer tells every agent to use aegis's tool wherever its harness has one
for the same job, because only aegis's shows on the person's screen:

- to wait, `monitor_start`, not a background command the harness wakes it from;
- for its plan, `plan_update`, not the harness's todo list;
- for work it would hand a subagent, a queue task with `queue_enqueue`, whose
  result comes back as a message; `session_spawn` is for an agent the person
  may talk to.

It also asks for documents meant for the person (a spec, a plan, a report) as
one self-contained HTML page sent with `file_send`, and keeps Markdown for
files agents read.

## The journal, quota and the rest

- `journal_search` asks what was done on this server, by day, words, path,
  session, repo or kind; commits, pull requests, closed issues, finished plan
  items and turns that changed files are recorded without anyone writing them
  down. A pull request merged with `gh pr merge --repo owner/name` is filed
  under the local checkout whose `origin` is that repo, and a merge closes the
  issues its `gh pr create --body` named with Closes, Fixes or Resolves #N.
  `journal_note` records a decision, a blocker or a milestone aegis cannot
  see. People open the Journal with Alt+L; its search box matches an entry's
  text, session, kind, paths and repo.
- `quota_read` returns how much of each subscription window is left, from the
  last reading, at no cost.
- `meta` returns the primer every agent gets at spawn and the list of aegis's
  tools.
