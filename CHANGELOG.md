# Changelog

All notable changes to Aegis are documented here.
The format follows Keep a Changelog; this project uses SemVer (0.x).

## [Unreleased]

## [2.23.0] - 2026-12-12

This release removes standalone multi-user mode and requires aegis 2.23.0 or
newer on both ends of a server link. Hosts that need several users can use the
host policy and embed the client.

### Harness compatibility

- Anthropic models in Pi require a Claude Console developer API key. Use
  Claude Code for a Claude subscription. See `config` in the help.

- The release candidate targets Claude Code 2.1.296–2.1.346, Codex 0.163.0–0.177.4,
  OpenCode 2.4.2–2.5.1, Cursor 2026.10.14-0f9edde–2026.12.10-bbb5732,
  and Pi 1.5.0–1.10.0.
- The Claude Code sign-in card recognizes both authorization URLs from
  `claude auth login`. OpenCode's prompt startup reconciles the MCP tool registry
  before choosing tools (#540).
  The sign-in card recognizes the consolidated OpenCode account and service
  key menu alongside the older Go and Console menus (#1118).

### Performance

- PR benchmarks measured slower cold file picking in #949 (837 to 1,095 ms),
  #1036 (377 to 599 ms), #1069 (599 to 811 ms), and #1106 (580 to 831 ms).
  #1027 measured a slower Files open (303 to 1,016 ms), #1071 a slower
  browser entry median (2.08 to 2.61 ms), and #1100 a slower cold key
  (3.07 to 3.72 ms). These are per-PR comparisons on GitHub runners. The
  comparisons for #1073, #1077 and #1080 had failed samples, leaving those
  measurements incomplete.

### Added

`aegis gc` reclaims the disk old sessions hold. For every session archived more than 7 days ago (`--days`), it packs the transcript (base64 images emptied, the rest gzipped; `peer_read`, the archive and the journal still read it) and deletes its uploads, sent files, stderr log, browser folders and the harness's own transcript, and it deletes every browser profile unused for as long. It lists what would go until you pass `--apply`. The disk notice now tells agents about it.
  help: commands#the-aegis-program

`/autohandoff [N]` continues a long session on its own. Past `N` tokens of context (the configured `handoff_at:` by default), `turn_end` asks the agent for a brief, and the `turn_end` that carries one continues the session in a fresh one when the turn ends, with no click. A sidebar button toggles it.
  help: handoffs#autohandoff

- **Model scores refresh every night, without a release.** A workflow rebuilds the Artificial Analysis ranking nightly and publishes it on the `model-ranking` branch; every aegis downloads it at start and then daily, reads it while it is newer than the packaged one, and keeps the last good copy when a download fails. `model_ranking: false` turns the download off.
  help: config#models

- **Share tabs of your own browser with agents.** The extension's popup has a
  switch per tab that shares it with the agent sessions you tick; a shared
  tab joins the browser's aegis tab group. An agent asks for a tab with
  `browser_request`, or to open a page with `browser_open(where="person")`;
  a card with Give and Refuse appears in its transcript and in the popup, and
  the agent is woken with granted or denied. `browser_list` shows the tabs
  granted to it. The session's side panel lists them; its card shows each
  tab in full with Disconnect and Stop sharing, and the requests waiting
  with Give and Refuse. The popup's chips revoke one agent. Give in aegis
  hands over only a tab that matches the request, from one browser. Agents driving those tabs comes next
  (#1034).
  help: chrome#sharing-a-tab

- **Agents drive the tabs you give them.** On a tab of your own browser
  shared with it, an agent uses `browser_snapshot`, `browser_click`,
  `browser_type`, `browser_press`, `browser_goto`, `browser_screenshot` and
  `browser_events` with the tab's `chrome:<name>` id, as on a server
  browser, and its clicks and keys reach the page as yours would. A ribbon at
  the top of the page names the agents that have it, says what one is doing
  and rings the element it touches. The session's side panel shows each
  tab's last action. The extension, now 0.3.0, asks for the debugger
  permission and access to the sites you share (#1034).
  help: chrome#an-agent-at-work

- **Hand a tab back and forth with agents.** Pause in a shared tab's ribbon
  makes it yours until Resume: agents can read it, and their clicks, typing
  and navigation wait. An agent that needs you calls `browser_handover` on
  the tab: the ribbon turns red with its reason and a Done button, the
  browser shows a notification and aegis a toast, and Done, in the ribbon
  or on the tab in the session's side panel, wakes it with what happened.
  Several agents on one tab act one at a time. Extension 0.4.0 (#1034).
  help: chrome#pausing-and-handing-over

- **Pair your own Chrome with aegis.** A Chromium extension (Chrome, Edge,
  Brave), downloaded from Settings → Chrome, pairs with the server through a
  one-time code and keeps a connection open with a device token that opens
  nothing else. Settings lists the paired browser with its state and an
  Unpair, the Fleet shows it as a card, and the popup draws the aegis mark in
  the person's theme. Sharing tabs with agents comes in the next slices
  (#1034).
  help: chrome#pairing

- **Let agents run scripts in a tab you share, when you say so.** Each shared
  tab has a Scripts switch, off by default, in the extension's popup and on
  the tab in the session's side panel. While it is on, an agent can call
  `browser_eval` on the tab. A tab an agent asked to open is now named after
  its site, and the snapshot of a page whose accessibility tree comes back
  empty shows an outline of its elements instead. Extension 0.5.0 (#1042).
  help: chrome#letting-agents-run-scripts

- **A linked server's file rows can show their file.** A Read, Write or Edit
  row on a session of a linked server now has a Fetch the file from <server>
  button, and its menu an Open file entry: that server copies the file as it
  is now and the card shows it through the link. Before, the button was
  hidden there, and seeing the file meant asking the far agent to send it.
  help: transcript#tool-rows

- **Groups name themselves from their work.** With `group_names: {agent: <name>}`, each time a member joins or leaves a group, one one-shot call (the path recaps and `/btw` use) gives it a two-or-three-word name and a one-line title from its members' titles, plans and reports. The title shows on hover and on the group's Fleet card. A name a person or an agent chose stays; only its title changes.
  help: config#group-names

- **ChatGPT subscription quota appears beside Codex sessions.** aegis reads the Codex allowance without a model call and displays the actual window duration and reset, including plans whose primary window is weekly.
  help: usage#chatgpt-quota-through-codex

- **An agent preset can fence the aegis tools, queues and agents its sessions
  use.** `tools:` in `.aegis.yaml` takes `allow` or `deny` over tool names and
  groups (spawn, queues, workflows, schedules, browser, secrets, config, help),
  plus `queues:` and `agents:` lists. A scoped session lists only its tools,
  its workplace prompt leaves out the rest, and a call outside the scope, as a
  tool or through `aegis call`, is refused with out_of_scope. The scope is
  fixed at spawn and met with the starter's, so a worker or a spawned session
  never gets more than the session that started it. Before, every session got
  every aegis tool.
  help: config#scope-an-agent

- **Agents and queues can carry a quota guard.** `quota:` in `.aegis.yaml`
  takes the lines a schedule's quota takes, now also as a map of `used`,
  `projected` and `stop`, which schedules accept too. The gate a turn or a
  worker passes is the most restrictive of its agent's, its queue's and the
  guards of the agents that started it, and a stop line cuts running turns
  until the window is back under it. A queue's `on_closed` rejects with
  queue_closed, warns or holds, and `max_pending:` refuses with queue_full.
  An agent's `on_closed: refuse` holds wakes, skips schedule runs and refuses
  handoffs; under `warn`, and for a person's message, the session gets an
  aegis notice (`guard:closed`) saying what is closed, which queues reject,
  and when it opens. A stop line never cuts a turn a person started.
  Before, only schedules were ever held on the quota.
  help: config#guard-an-agent-or-a-queue

- **Agents can carry a spending budget.** `budget:` in `.aegis.yaml` takes
  caps in dollars or tokens, per session or per rolling window (`24h`, `7d`,
  `30d`). A session's spend counts for its own agent and for every agent up
  its chain of starters, a handoff onto another agent included, so a capped
  agent cannot spend through a queue, a child or a handoff. Past a cap the
  session gets an aegis notice (`budget:spent:<agent>:<per>`) telling it to
  finish. After that turn it starts no turn a person did not start until the
  window has room, which the notice names. A session cap never frees: the
  queues refuse its line's enqueues and its pending tasks fail. Usage rows now carry the agent, the queue and the starter, and
  `aegis usage --split agent` or `--split queue` groups by them.
  help: config#budget-an-agent

- **A line that starts with @ goes to another session or agent.** Telling
  another session something meant switching tabs, and asking another model
  meant starting a session. `@handle text` sends that session a note, held
  while it is busy, and the tab you typed in keeps working. `@agent text` runs
  the line once with that agent and shows the answer in your tab. Two or more
  names make a committee whose answers your tab's agent merges in one turn.
  In the middle of a line, `@` completes a session's handle.
  help: handoffs

- **Agents and queues describe when to use them.** Edit optional descriptions in Settings, read agent guidance with `agents_list` and discover queue purposes with `queues_list` before delegating.
  help: queues#choose-a-queue

- Streamed replies fade in letter by letter, with a short bounded delay that catches up during bursts. Existing transcripts appear immediately, and reduced motion disables the animation.
  help: transcript#replies

- **Review rebuildable repository files before deleting them.** `/gc` and the
  `gc_propose` MCP tool show the same selection card with activity, space estimates,
  rebuild instructions and exclusions. Only the person can approve deletion;
  execution skips files that changed or started being used. The CLI adds an
  explicit `aegis gc --repos` scope with interactive selection and confirmation.
  help: gc

- Browse a dedicated Models page, compare provider offers, and create or edit
  agents from a fixed model selection or a rule following free providers.
  Free-only sessions revalidate availability and prices before each use.
  help: config#the-models-page

- **Run Gemini, DeepSeek, Qwen and ChatGPT as native aegis sessions.** Choose a web provider in the composer and grant its fresh Chrome tab through the extension. Completed responses can request explicitly marked Bash with real local output and session-scoped aegis tools; durable execution state prevents blind replay. Model modes remain in Chrome.
  help: web-harnesses

- **Images and PDFs can be annotated for an agent.** Point, area, and off
  are icons on the preview, with the name on hover. A click marks a point, a
  drag outlines a region, and the note takes more than one line. Send stable
  normalized coordinates with the file and PDF page instead of describing a
  visual area by hand.
  help: files#annotating-images-and-pdfs

- **Cursor's two quota pools show on the gauges.** Auto and API, both resetting with the billing month, read from the account `cursor-agent` is signed in to. The dollar included-usage figure is not a third pool.
  help: schedules#quota-lines

- **Left and right page a card that holds several files.** With that row selected, and the message box not focused, ← and → move through the files and wrap from the last to the first, as the ‹ › buttons do. The same keys do it while the set is open in the viewer, and both are in the ? list.
  help: transcript#files-and-the-viewer

- **`aegis completions install` sets up tab completion.** Typing `aegis`
  and Tab completed nothing: there was no script for the shell to load.
  The command installs completions for bash, fish, zsh and nushell, and
  `aegis completions show` prints the script.
  help: commands#shell-completions

- **Images and PDFs can be drawn on, highlighted, and marked with an arrow.** Point and area were the only marks. Draw stores the stroke and an arrow stores its two ends, both as normalized points. A highlight is a translucent region. Each tool is an icon, and its name shows on hover.
  help: files#annotating-images-and-pdfs

- **A docked image or PDF can be annotated.** The tools existed in Files and in the viewer, so a file beside the transcript had to be opened again before a mark could be made. The docked pane now has the same tools, and Send writes the message into the session's composer.
  help: files#annotating-images-and-pdfs

- **A PDF highlight names the words it covers.** The browser's own viewer could not report the page or the text under a mark. With Mozilla's viewer installed (`aegis pdfjs install`, about 6 MB, not shipped in the package), a PDF opens in it, and selecting text with Highlight sends those words with the page.
  help: files#annotating-images-and-pdfs

- **Agents can send an interactive table with `table_send`.** Markdown tables in a reply only scrolled; there was no built-in page for filter, search, sort, or controlled edits. `table_send` lands a themed artifact from columns/rows (or Markdown/HTML) and an edit policy the agent chooses, so the same tool covers view-only output and editable input. The page has a search box, per-column filters (numeric columns take comparisons and ranges, any column takes text or a regular expression), a column show/hide menu, numeric columns aligned in the mono face, a copy menu (Markdown, CSV, LaTeX, JSON, YAML, TOML), and editable cells that wrap, with keyboard navigation and undo. Columns can be typed: number, or select with a fuzzy-search list of options; rows the person adds are editable in every column.
  help: artifacts#send-a-table

- **pi runs as a harness.** Set `harness: pi` on an agent to run
  [pi](https://pi.dev) 1.5.0 over its RPC mode, with any provider/model pi knows.
  aegis's tools reach it through pi's own MCP client under the same names as in
  Claude Code; a message sent mid-turn is steered into the running turn, a stop
  aborts it (a running command included), and the card shows cost and context.
  help: config#add-an-agent

- **OpenCode signs in from the same card.** A turn whose key the provider refuses opens it, and Settings → Harnesses lists OpenCode with a Sign in button. Pick OpenCode Go and paste your key (aegis tries it with one short turn), or OpenCode Console and approve the code it shows.
  help: sign-in#when-sign-in-fails

- **Settings lists your harnesses and signs them in.** Each row shows the version and, when aegis keeps a token, until when it lasts; Sign in opens the sign-in card in the session you last looked at, without waiting for a turn to fail. Agents can open the card with `signin_open`, to renew before a token expires; only you can answer it.
  help: sign-in#renew-from-settings-or-by-an-agent

- **Per-host overrides in one tracked `.aegis.yaml`.** A `hosts:` section holds
  what differs per server, in a block named after each server: its exit, an
  agent's effort, its worker count. Each server applies the shared settings,
  then its own block, so the file is committed and synced through git like any
  other, with no uncommitted edits to step around. Exit here now writes this
  server's block. Before, a git command that reset the file for a moment could
  drop an uncommitted `exit_via:`, and a session started then went out
  directly.
  help: config#per-host-overrides

- **Update aegis from the browser.** When a newer release is out, an admin gets an Update button beside the version, in the top bar and in the session panel's version card. It upgrades aegis with the installer that owns it (uv tool, pipx, or pip or uv in a venv), checks that the new build answers `--version` with a new number, and restarts the server in the same process, so a systemd unit sees no restart. The page reloads on the new version and interrupted turns continue. A failed install leaves the old server running and shows the installer's output in the card. Before, the tooltip named `uv tool upgrade` whatever the install was, and applying it took a shell, a restart and a reload (#955).
  help: updating#update-from-the-browser

- **A program that embeds aegis decides who may do what.** `Server(root,
  policy=...)` takes a `HostPolicy`, and aegis asks it who a token is, what to
  store as an owner, whether an operation may run, which sessions a caller may
  list, read or change, what a start runs, which aegis tools a harness gets,
  and what happened. `srv.token_for(who)` mints signed tokens for the host's
  page, and `srv.as_who(who)` acts as one of its callers. `aegis serve` runs
  the standalone policy and behaves as before.
  help: library#host-policy

- **An agent's sessions get the MCP servers it names.** `.aegis.yaml` takes an
  `mcp:` map of HTTP and stdio servers, and an agent attaches them with its own
  `mcp:` list. Every harness gets them beside aegis's own, with `${VAR}` read
  from aegis's environment and no header or env value in a command line or a
  file. A program adds servers with `Server(mcp=...)` and the host policy's
  `mcp`. Settings adds, edits and tests them, and `aegis doctor` checks them.
  help: config#mcp-servers

- **The client mounts into a host page.** aegis's chat is no longer only the
  standalone page: a Python host mounts `srv.asgi` under its own prefix, mints
  a token with `srv.token_for(who)`, and `mount()` draws one session's
  transcript and composer inside any element it names, with `connection`,
  `entry`, `turnEnd` and `error` events and `send` and `destroy`. With
  `theme: "host"` the mount paints in the page's own CSS variables, and its
  CSS is scoped to `.aegis`, so it does not touch the host's styles; the
  mount's own nodes keep ids (`#composer`, `#input`), so a host styles its own
  boxes by class. One socket serves every mount on the page.
  The chat's command menu and dictation are opt-in: `commands: true` builds
  the `/` menu under the box and `dictation: true` its mic and hold-to-record.
  `/aegis/manifest.json` lists the client's files with a hash each for the
  host's own service worker.
  help: library#the-chat-in-your-page

- **A page embeds the whole client, not only its chat.** `mount()` draws all
  three layouts — one session's chat, a tab strip, or the standalone client —
  into an element the host owns, with `sidebar` and `page` deciding whether a
  full mount brings the session panel or owns the document. A host's own tool
  draws its card with `renderers`, its own speech service replaces the
  browser's with `transcribe`, and the handle gains `sessionChanged`,
  `turnStart` and `fileSent` plus `open`, `spawn` and `focus`, so a page
  follows a session, starts one and reacts to a turn without folding aegis's
  events by hand. The options, events, calls, stable classes, prefix, token and
  manifest are on one page, with a Python host and a reverse proxy as examples.
  help: embedding

- **A link shows sessions both ways.** The far server's browser now lists the
  linking server's sessions in its tab bar and Fleet, live while the link is
  up, and drives them as through a link of its own. Before, only agents reached
  back; the browser saw nothing.
  help: links#what-people-can-do-across-a-link

- **`turn_end` done names what the session left in its repos.** A done is still accepted, and its answer now lists the worktrees still there, the uncommitted files the session wrote, its unpushed commits, its branches without a pull request and its open pull requests, probed at that moment. The agent finishes what is its work and calls done again, or ignores the rest. Before, the person found the leftovers after archiving the session (#977).
  help: sessions#what-the-agent-reports

- **Product agents.** A host policy's `spawn` (or an agent in `.aegis.yaml`) can turn off the harness's own tools, isolate it from the machine's config, drop aegis's prompt and stop aegis's notices, so an agent a program runs sees only the MCP servers it is given. Claude Code and OpenCode support it; `meta` now lists only the tools a session has.
  help: library#product-agents

- **A mount can hide the composer's operator chips.** `controls: false` leaves
  the model, effort and permission chips off the box in that mount, while the
  full layout keeps them.
  help: library#the-chat-in-your-page

- **A feed has a card.** A feed's row in the sidebar shows what waits and a bar
  per 5 minutes of the last hour, and its card shows items over the last hour,
  day or week, the wait per item and where it went, what a batch costs in turn
  time and tokens, the latest items and the source's last read. Send now,
  Pause, Resume and Cancel act on it from the card, and the Fleet card counts
  a session's feeds.
  help: feeds#the-card

- **Feeds wake a session with each batch of new items.** A session that had to
  act on a growing source, a chat log appended to a file or a command's new
  output, kept its own count of what it had read and re-armed a one-shot
  monitor after every wake; a turn that forgot missed items, and a line written
  between its read and its count was lost. `feed_start` binds a file (with an
  optional `jq` filter for jsonl) or a command with a cursor to the session;
  aegis keeps the cursor, debounces bursts, sends what came during a turn as
  one block when it ends, and keeps the feed until it is cancelled or the
  session closes.
  help: feeds

- **Reply chips can go into the composer or a new session, not only send.** Click still sends; the chip's menu offers Insert into composer and Spawn with this prompt (right-click, long-press on a phone, or Menu / Shift+F10 on a focused chip). From the keyboard, j (or Shift+G) selects the chip row and Tab walks only those chips.
  help: sessions#reply-chips

- **`annotation_view` renders a marked place as a PNG at a fixed size.** The
  annotation message stayed address-only, so an agent that needed to see the
  region had to open the person's pane-sized preview. The tool takes the file
  and the region, PDF page or CSS from the JSON and returns a path that does
  not depend on how the person resized the pane.
  help: files#annotating-images-and-pdfs

- **HTML pages can be annotated with Element and the same drawing tools as
  images.** An agent got a prose locator from Comment, or a description of a
  layout, and had to guess the node. Element pins a CSS path and styles;
  Point, Area, Draw, Highlight and Arrow mark the page the same way they mark
  an image.
  help: files#annotating-images-and-pdfs

- **Cursor sessions show a context gauge from an estimate.** ACP still sends no token counts, so the card had neither ↑/↓ nor a fill; aegis now estimates from the streamed text and tools (`chars // 4`) and reads `context=` on the model id as the window.
  help: transcript#while-the-agent-works

- **Cursor usage is priced at API list rates (counterfactual).** Estimated tokens from the turn are valued like Claude/Codex for the underlying model, so the usage page can compare harnesses. That figure is not what the Cursor plan billed, and the session card still shows no dollar amount.
  help: usage#what-the-numbers-mean

- **Put session tabs down the left.** Choose Vertical in Settings → This browser,
  then use Sessions to collapse or reopen the list. Narrow windows use the
  horizontal strip, and both layouts share tab order and group folds.
  help: sessions#switch-between-sessions

- **Speak to a session in realtime.** Hold the mic and slide to Realtime to send blocks of transcribed speech while you talk. The status bar keeps the source session and Stop mic visible as you move around. If speech recognition fails, Retry speech recovers the retained audio. Refused sends retain selectable text and can be retried. Tap the mic for an editable draft, or slide to Send audio for a recording.
  help: sessions#speak-in-realtime

- **Personal knowledge entries have stable IDs.** Read by source-qualified
  ID or by the existing name, with a revision that identifies the exact file read.
  Know-how documents can also be read by ID within an authorized session's worktree.
  help: knowledge#entry-ids-and-revisions

- The read-only knowledge catalog lists personal entries, worktree know-how,
  and workspace Claude and Codex skills by default. It can include other
  Markdown and skill directories and picks up changes while the server runs.
  help: knowledge#read-only-source-catalog

- **Search visible knowledge sources by full text.** The catalog ranks personal entries, worktree procedures and configured sources with BM25 and reads results by ID.
  help: knowledge#read-only-source-catalog

- **Wiki links and backlinks in the knowledge catalog.** Read a page by ID to see its resolved, ambiguous, and pending links and the visible pages that link back.
  help: knowledge#wiki-links-and-backlinks

- **Browse the Knowledge wiki.** Search visible sources in a session context and follow wiki links, incoming references and the local graph.
  help: knowledge#the-knowledge-view

- **Edit the Knowledge page in its source.** Agents can update a worktree procedure or an opted-in workspace skill by its catalog ID and revision. Personal reminders retain their expiry and Undo, and saves return the written path.
  help: knowledge#write-in-the-selected-source

- **Synthesize a task from Knowledge.** Generate steps, contradictions and
  gaps from visible pages, and open the exact revisions cited by the guide.
  help: knowledge#synthesize-a-task

- **A workflow run now explains itself above its steps.** An expanded card in
  the transcript, the viewer or a docked pane carries a short recap of what
  finished, what is running, what remains and what the run waits on, written by
  the agent `recap:` names. It refreshes only while a card intersects a visible
  tab; folding a long map, a clock tick or a second tab on the same state costs
  nothing, and reopening shows the saved text while one catch-up call runs.
  help: workflows#what-the-person-sees

- **The latest request stays over the transcript while you read the reply.**
  Once your last message scrolls out above the transcript, its text returns at
  the top of the pane, two lines at a time and expandable in place, and leaves
  when the original row comes back into view. Reading a long reply no longer
  costs your place to check what you asked, and a reopened long transcript pins
  the request even before its row is mounted.
  help: transcript#the-request-above-the-transcript

- **Cobalt is a neutral dark theme with blue highlights and readable thinking.**
  Its graphite background keeps the colour on links, focus and actions, while
  the thinking summary rises from 3.58:1 to 7.49:1 and the expanded text to
  16.13:1; the expanded text is no longer italic.
  help: config#the-theme

- **A running turn that writes nothing the person can read is asked where it
  is.** aegis noticed a silent turn but never a silent hour inside one: a
  session could work through tool calls for an hour with no sentence saying
  where it stood. `notices.silence.min`, 15 by default, warns the agent at its
  next tool call, once per window, to say in four sentences where it is and
  carry on. Queue workers, workflow nodes and product agents are never told,
  and OpenCode now takes a notice mid-turn as Claude Code does.
  help: config#notices-about-an-agent-s-own-work

- **Pin files across linked Git worktrees.** Lock current bytes from Files, the composer or a local shell. Files guards pinned paths, and checkout checks report divergences while preserving the bytes on disk. Aegis counts traced writes from workflow shells and supported native shells, and stops the run or session on its third strike.
  help: file-locks

- **One agent, one prompt, one value.** `aegis run` starts a fresh session, waits
  for its turn and prints the final message, validating a JSON Schema and
  retrying in the same session with the error when the value does not match.
  The session is closed when the run ends unless `--keep` is given, and its
  permission is the lowest of the agent's, the flag and the caller's. The tool
  `run` does the same for an agent, and the exit code says whether the value was
  valid, missing, not JSON, off the schema, too slow, refused before it started
  or the harness failed.
  help: run

- **`aegis attest` signs a reviewer's verdict about one exact revision.** A
  command from the config runs in a detached worktree under the server's state
  directory, its exit and output are recorded, and the server signs a canonical
  `aegis-attestation/v1` document with an Ed25519 key the session never reads.
  Journal-backed independence refuses a reviewer who wrote the commit, plain
  `ssh-keygen -Y verify` checks the result, and a failed command is still
  attested instead of vanishing.
  help: attest

- **Edit artifacts together in Canvas.** Add Markdown to an artifact or table, edit component prose and annotate a region. Use Send to Agent to send your changes into the session while you keep editing.
  help: artifacts

### Changed

`peer_read` reads any archived session the caller can see, by handle or id, including one `aegis gc` packed. Before, it read only the archived session the caller continued after a handoff.
  help: handoffs#read-a-peer

- **The working row says what the running tool call does.** While a call runs,
  the row shows that call's icon, pulsing, a verb of its kind of work
  (reading, editing, testing, debugging, deploying, committing, searching,
  coordinating, showing, planning), even when its run of rows is folded; a quick call stays about three seconds. Before, the verb
  rotated through ten words that said nothing about the work.
  help: transcript#while-the-agent-works

- **The working row's counters lose their parentheses.** The seconds, token
  counts and the Esc hint read as `12s · ↑ 3k · ↓ 1k tokens · esc to
  interrupt`; the muted colour already sets them apart from the verb.
  help: transcript#while-the-agent-works

A handoff carries what the session waits on. The "continue fresh" chip, `/handoff` and `session_handoff` used to be refused while a monitor, a feed or a queue task would wake the session, so the work had to be cancelled and armed again by hand. Now the monitors, feeds, queue tasks, the schedules that fire into the session and its workflow follow the new session, its first message lists them, and they go back if it fails before answering. Only a background task of the harness still refuses.
  help: handoffs#continue-in-a-fresh-session

- **A handoff shows in both tabs, and the session's settings go with it.** The old tab reads "continued in" and the new handle, and the new one reads "continued from" and the old handle. Both list what moved: monitors, feeds, queue tasks, schedules, and the `/autohandoff`, `/autoclose` and quiet settings, which now follow the new session. Before this, the only trace was inside the new session's first message, and the new session dropped those settings. When autohandoff fires, the old tab shows a line with the context size. The sidebar's session buttons are icons in one row, with their names in the tooltips, and Autoclose and Autohandoff have icons of their own.
  help: handoffs#continue-in-a-fresh-session

- **Quiet is a mode, and works on a session in any state.** A quiet session's tab comes back when a turn ends with something for you, and goes away again when the next turn starts, whether you answered or a monitor, task or schedule woke it. The Quiet button, Alt+Q and `/quiet` now toggle, and an idle or waiting-for-you session can be quieted. Before, quiet lasted one turn and only a working session could take it.
  help: sessions#quiet-sessions

- **One kind of tab group, with no head.** A group is a named set of sessions
  now: what a session spawns or enqueues joins it, and you can drag tabs in
  and out, rename it in place, ungroup it, fold it, and open a page of just
  its sessions. No session heads the group it started any more, so archiving
  or handing off a member changes nothing about who leads.
- **Quiet sessions and queue workers sit in their group.** Their cards are
  drawn inside the group's stack in the Fleet and on the group's page, not
  apart at the end of "Needs you first".
  help: sessions#order-the-tabs

- **A quota gauge projects at the current rate.** The arrow was the window's
  average since it opened, so an early burst kept it over 100%, and a `pace`
  line shut, for days after the agents had stopped. It is now what is spent plus
  the recent rate times the hours left, with a half-life per window length (6 h
  for a week) set in `quota.projection.half_life`, and the rate shows on hover
  and in `quota_read`.
  help: usage#where-a-quota-gauge-says-it-will-land

- **A folded tab group keeps its members inside.** A member whose turn ended
  needs you, review, done or error used to pop out beside the folded block, so
  a few busy groups filled the bar again. Now only the tab you are looking at
  is drawn beside it; the group's tab still shows the most urgent mark and its
  `+N` chip turns alert while a member needs you.
  help: sessions#order-the-tabs

Alt+J lands with the start of the session's last message at the top of the transcript. Before, it stopped on the first unread row, which after several unread turns sat in the middle. Alt+U still goes to the first unread message.
  help: sessions#switch-between-sessions

- Shared model data now includes hourly provider offers, prices and free status,
  with daily benchmark scores and refreshes every 15 minutes on each instance.
  Agents can query advertised offers with `models_catalog`, filtered by provider
  or free status, without provider logins.
  help: config#models

- Starting a web session opens and assigns its provider tab with Scripts enabled automatically. Later manual pause, Scripts disabling and revocation remain effective.
  help: web-harnesses#start-a-session

- Web sessions start with a compact dedicated bridge brief instead of the full coding-agent primer and ancestor instruction files. Context is discovered on demand and the task is sent separately.
  help: web-harnesses#local-commands

- Web sessions no longer receive automatic operational notices, knowledge hints or idle reminders. Normal replies finish without calling `turn_end`; explicitly requested Bash and Aegis calls remain available, including queues. Existing web sessions adopt the same behavior when resumed.
  help: web-harnesses#simple-conversations

- **In the full client, interrupt is Esc Esc.** One Esc while typing interrupted the turn by accident. The second Esc within a second interrupts; one Esc still closes a dialog or a menu. Embedded chat and tabs use the composer’s Interrupt button.
  help: sessions#steer-a-running-session

- **The working row moves and counts.** While a turn runs, its verb types,
  blinks and backspaces into the next one, the asterisk pulses, and the row
  counts the turn's new input and output tokens as they arrive. Before, it
  was a static "Working" and a timer.
  help: transcript#while-the-agent-works

- **A failed harness sign-in opens a card that runs the harness's own login.** For Claude Code that is `claude auth login`: approve in the browser and type any code into the sign-in terminal. The login runs in a terminal that keeps nothing on disk, and aegis never sees or keeps the Claude token. The waiting sessions continue when the CLI reports success.
  help: sign-in#when-sign-in-fails

- **The client is built from mounts, and its parts are labelled.** The
  standalone page is one mount adopting the page's empty root, and a host's
  chat is another; each builds its own parts, and the parts take their words
  from a label table rather than carrying English in their markup or code. aegis
  ships `en` and `es`: `lang` picks one, `labels` replaces single keys, a
  missing key falls back to English and is logged once, and the standalone
  page takes `?lang=es`. The full layout, a chat, the session panel, the tab
  strip, the Fleet, the New session form, the command menu, dictation and the
  terminal and browser views read Spanish from the same tables. Counts and
  dates stay in code; their nouns come from the table.
  help: library#the-chat-in-your-page

- **Every link goes both ways, and agents act across it as at home.** A link
  now joins two servers: the far server reaches back over the same socket, and
  agents on each start, read, hand off to, wait on and close the other's
  sessions, enqueue on its queues and use its schedules, as only a trusted link
  allowed before. A far server's error text reaches the agent, and any link can
  be an exit. Both servers need aegis 2.23.0, and a pair of servers keeps one
  link: a second one is refused and says why.
  help: links#what-agents-can-do-across-a-link

- **A workflow recap can be regenerated on demand and reads live worker
  activity.** An icon-only reload button in the quote's lower-right corner
  forces a fresh reading from the current state and the last visible rows of
  every running, paused or failed worker's session; the old paragraph stays
  readable while it loads. The recap now says where a worker actually got to,
  or falls back to its recorded state when no activity is readable.
  help: workflows#what-the-person-sees

- **Pinned messages match the transcript.** The header aligns with the message column, uses the transcript serif type, and puts a pin in the margin. It renders Markdown like the original request.
  help: transcript

- **Artifact pages that keep the skeleton stylesheet stay readable on dark themes.** Author `:root` overrides and a non-existent `--fg` token used to leave muted copy and secondary buttons nearly invisible under Cobalt; the host now pins theme variables, `button.secondary` uses `--ink`, and `artifact_send` refuses those footguns.
  help: artifacts#theme-tokens

- **Claude Code signs in through the official CLI, and aegis keeps no Claude credential.** The sign-in card now runs `claude auth login`; approve in the browser and type any code into the sign-in terminal. aegis no longer collects, stores, reads or injects Claude.ai credentials or session tokens: the old `~/.config/aegis/claude-oauth-token` file is neither read nor written, and the paste-a-token field is gone. An `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` already in the server's environment is inherited by sessions unchanged.
  help: sign-in#official-claude-code-sign-in

- **The four consumer web adapters refuse to start or resume.** OpenAI, Qwen,
  DeepSeek and Google prohibit automated extraction of a chat's output in their
  own terms, so driving their consumer pages with the `web-*` harnesses was not
  an authorized route. Launching or resuming one now records an actionable
  refusal that names the instrument, its date and its source, and the Chrome
  bridge refuses before it reads a page. aegis does not substitute another
  harness or a paid API. Saved transcripts and stored sessions stay readable;
  nothing is deleted. Use the official Codex CLI or a provider API instead.
  help: web-harnesses

- Codex reads account identity and quota from its app-server. Claude Code uses the installed client for subscription usage. OpenCode Go uses its CLI and can fall back to the documented Go usage API. Cursor reports unknown when its client supplies no quota.
  help: usage#where-a-quota-reading-comes-from

### Removed

- **Multi-user mode is gone.** A server has one token and one person, who may do everything. Tokens with roles, quota lines per member, a Linux user per member, the member view, the `/multiuser` command and the multi-user, tokens and running-a-server-for-others help pages are removed, and `aegis token add` and `aegis token list` with them. A server whose state still holds member tokens, or whose `.aegis.yaml` has a `multi_user` block, refuses to start and says what to delete.

- **Trust on links.** `aegis link add --trusted`, `aegis link trust`, the
  `link.trust` operation and the Trusted box in Settings are gone, since every
  link is what a trusted one was. A `trusted` field in an older `links.json` is
  ignored.

### Fixed

- Copy link stays available when a transcript row is right-clicked immediately after scrolling to it.

- **A session resumed by a restart keeps aegis's tools.** aegis bound its port
  only after boot, and boot is where it resumes the turns the restart cut, so
  a resumed Claude Code session reached `/mcp` while the port refused
  connections and lost every aegis tool for the rest of its process. The
  server now listens before it boots: that first connection waits until boot
  ends and is then served.

- **Codex shell commands can call aegis tools.** `aegis call` and `aegis tools` use a private temporary credentials file while the session token stays out of the shell environment. The file is removed when the Codex process ends.
  help: commands#tools-from-an-agent-s-shell

- **An outdated Chrome extension now says so.** A call the person's extension does not know, such as `browser_eval` on an extension older than 0.5.0, failed with not_supported, which an agent read as "this cannot be done". It now fails with extension_outdated and asks the agent to have the person update it. `browser_list`, `browser_request` and `browser_open` also name aegis's own extension, so an agent with no tabs no longer goes looking for another one.

- **The session panel's actions stay on one row in a narrow panel.** With
  Autohandoff the panel has seven action icons, and below about 220 px they
  wrapped onto a second row. They now share one row at any width.
- **Settings no longer draws two sections with one id.** The Model ranking
  switch and the models table were both `set-models`, so a redraw of one could
  replace the other.

- **The tab strip stays where you scrolled it.** With more tabs than fit, any other session's tab redrawing (a state dot, a mark) scrolled the strip back to the open tab, so the tabs out of view could not be reached by scrolling. The strip now scrolls to the open tab only when the open tab changes or the strip's width does (#1094).

- **Host notices wait until after the first turn.** New sessions and workers start their task without automatic disk, memory, CPU or quota notices. Later turns get active resource readings in a short form they can use to adapt their work.

- **A worker stopped by an API error fails its task, and `task_resume` continues
  it.** The task was marked ok with the `API Error:` line as its result and the
  worker archived, so it could not be resumed.

- **A linked server's files and artifacts open on the way back.** On a server that another server linked, every file and artifact sent in that server's sessions showed "Not Found", because there is no route back to it. The bytes now come down the link's own socket.

- **An @ mention answer reaches the asking agent whole.** It was cut at 2,000 characters and pointed at a mention block the agent cannot read, so a long answer arrived without its second half.

- **Models has a navigation icon.** The top bar now shows a model chip symbol, with the Models label beside it in the phone menu.

- Web sessions no longer import nested Gemini prompt wrappers as person messages. Existing internal bridge copies render once as collapsed notices instead of repeated From Chrome messages.

- Qwen and ChatGPT submit through their enabled Send button instead of leaving the prompt in the editor. DeepSeek recognizes its completed answer toolbar even when Copy has no accessibility label. Qwen recognizes the matching answer’s explicit finished state when its toolbar is absent. ChatGPT pins the definitive conversation URL rather than its temporary local route.

- Chrome extension 0.5.2 processes storage-backed control messages in order, so automatic web-session launch cannot accept a request before it is saved. Browser calls remain concurrent.

- Chrome extension 0.5.3 activates native web pages in the background without switching the visible tab. Native input waits for composer readiness and uses trusted clicks. DeepSeek and ChatGPT accept virtualized older history while exact executable sources remain validated; newly opened blank documents wait for navigation. Qwen preserves original Markdown from its rendered message instead of reading Monaco line numbers and display whitespace. Send clicks wait for stable positions, and DeepSeek sign-in pages ask for the person. Qwen sends with a settled Enter action after composer readiness.

- **Esc stops a Cursor agent.** Closing its stdin left the turn running, and the lines it kept sending put the session back to work, so the interrupt showed and the agent did not stop. An interrupt now kills the process group at once and drops those lines.

- **The list of marks sits beside the picture.** It used to grow under the preview and shrink it as marks were added.

- **A PDF still scrolls while a tool is on.** The drawing layer was taking the wheel, so the viewer could not move until Annotate was turned off.

- **A stroke shows while you draw it.** The draft had no width, so the line was drawn in a box of zero and appeared only when you let go.

- **A long press on text on Android gets the selection bar.** Android fires its context menu before aegis's long-press timer and then cancels the touch, so the row's whole menu opened instead, kept the first word it saw, and its Copy copied only that word while Android's own text menu popped in on top. The menu now knows the press is a touch's, the bar takes its place, and the bar follows the handles.

- **A streaming reply no longer disappears when a snapshot lands beside it.**
  A whole transcript snapshot at the revision a tab already held could replace
  what that tab had drawn, taking away a live reply that had grown without
  moving its revision. A snapshot at that revision now keeps a live entry it
  is missing or holds less of; one from a later record, a reconnect or a
  session switch still replaces the view.

- **A linked server's docked images and browsers draw on the home server.**
  A docked file pane took the far server's `/files/…` URL as it was, so an
  image the far session docked showed a broken icon on this server; it now
  goes through `/via/<server>` like the file's card. A docked browser was
  looked up by its bare id among this server's sessions, so the pane never
  mounted; it is now found on the shown session's server and streams
  through the link.

- **The working row no longer tells a phone to press Esc.** "Esc to interrupt" named a key a touch screen does not have; on one the row now leaves it out, and the stop button beside the message box is the way to interrupt.

- **OpenCode calls to an agent's own MCP servers show by name.** Extra servers ran in Code Mode, so the transcript showed one script call instead of the tool.

- **turn_end no longer lists landed work as pending.** A commit made with `git commit -q`, or in a loop whose message the journal read from the command line, was listed as `branch <commit subject> ... has your commits and no pull request`, even on a pushed default branch: a commit row with no branch read its subject as the branch name. And a pull request the journal saw opened stayed `is open` after it was merged elsewhere; aegis now asks gh for that PR's state by number.

- **A model is found by typing its name in words.** The session chip and the
  command menu's `--model` matched the query as one string, and a model id has
  no spaces, so `mimo flash` dropped every row. Each word now has to match the
  label, as the Journal's search does.

- **A workflow recap reads as a paragraph again.** Codex and OpenCode deliver
  the model's answer in their own `text` field, so a recap that obeyed the JSON
  request was saved and shown with its `{"text": "…"}` wrapper. The one-shot
  parse now prefers the object that field serializes, and recaps saved before
  the fix lose the wrapper when they load.

- **The request over the transcript is the one you are reading under.** The
  header added in #1196 only ever held the newest message, so reading history
  between two messages showed no header at all: the newest one was below you.
  It now pins the nearest message whose whole row has passed above the top,
  follows you back up through earlier ones, and leaves a message that arrives
  below the reading area alone until its row takes its turn.

- **A quota or rate-limit failure no longer continues a turn on another
  quota.** A cascade used to move the same turn to the next model even when the
  failure was an exhausted usage cap, so an `opencode/zen-free` limit could
  continue on `anthropic/claude-sonnet` and draw on another provider's quota.
  The turn now ends on the model that failed, with a `cascade held` line; only
  a model provably in the same quota pool may take it, and an ambiguous
  OpenCode free quota stays. Provider unavailability (5xx, overload, timeout, a
  model no longer served) still falls, and `/model` or a spawn that names a
  model still chooses explicitly. Addresses CONSTITUTION.md SCOPE-2.
  help: config#cascades

- **A workflow retry after a quota failure stays on the same quota.** A
  workflow node with `retries` used to send the same step back to pending and
  start the next attempt from the agent's cascade; once the failed model was
  cooling, the automatic retry picked the next model, so the same task
  continued on another provider's quota. The retry is now pinned to the model
  whose quota failed, recorded with the failure and folded from the persisted
  run, so a restart keeps it too. A judge retried after a quota failure is
  pinned the same way. A non-quota failure may still fall across providers, and
  a new task, a manual retry or an edit are still explicit choices.
  Addresses CONSTITUTION.md SCOPE-2.
  help: config#cascades

- **`aegis map` works again on a fresh install.** The wayfind dependency
  allowed tree-sitter-language-pack 2.x, where the calls wayfind makes moved
  onto `Pack` and tag queries stop matching, so `aegis map repo` exited 1 on
  its first grammar fetch. wayfind 0.1.2 bounds the pack below 2 until the API
  port lands (syalia-srl/wayfind#8).

- Alt+Enter sends the current Canvas revision while keyboard focus is inside the HTML component. The component retains focus for continued editing.

- Fleet and session gauges read OpenCode Go limits from the CLI or the documented Go usage API. Claude Code can report subscription usage before a model turn.

- **A workflow run stuck waiting for room now tells its main agent.** A step could wait for a slot for good, with no agent working and nobody told, when the slot was held by a session a later step still needs. The main agent is now woken once, with the sessions holding the slots named, and can raise the limits or stop the run.

Keep the declared sources of model prices, scores and offers, and leave unsourced values unknown. See `help config`.

### Security

- **A host's policy decides session-less work, and `/mcp` stays off its public
  mount.** A token minted for a person could spawn sessions as them without
  `can()` ever being asked, and a host that mounted `srv.asgi` served the MCP
  tools on its public prefix. Every session-less operation that starts work now
  asks `can(who, "spawn", None)`, the rest ask `can(who, "read"|"write", None)`,
  and only the loopback listener serves `/mcp`.
  A host's `can()` must now accept `session=None` and the `"spawn"` action:
  return true for what its callers may start, or they are refused.

- **A revision or an artifact now needs a constitutional verdict.** Admission
  inventories all eleven articles, verifies the maintainer's signed transition
  under a key obtained outside the candidate, evaluates the two-parent GitHub
  merge candidate, authenticates independent review certificates against
  author, committer, coauthor and signed-commit identities, and blocks on an
  unresolved applicability decision. Publication
  binds wheel, sdist and Pages bytes to a signed verdict before the credential
  is used. The workflows stay dormant until a maintainer enables enforcement.

---
"security": patch
---

Move the constitutional verifier, trust root and protected admission/promotion
path into this repository. The authority is the protected `authority` ref; the
trusted workflows live on `main` and hold the issuer and deploy credentials in
separate protected environments. No external authority repository or runtime
is required.

## [2.22.0] - 2026-11-04

### Added

- **Hold the microphone to send an audio recording.** A short tap on the
  composer's mic still dictates; pressing and holding it records audio from
  the browser's microphone, with a timer, and releasing sends the take with
  the typed text. Sliding up while holding locks a long take, and stop sends
  it. The server saves it in the session's inbox as mono 16 kHz Opus, about
  200 KB a minute, and the agent reads its path and duration, untranscribed.
  help: sessions#record-an-audio-message

### Changed

- **On a phone the header is one row, with its controls behind a menu button.** Fleet, the server and the top bar's buttons took a row of their own above the session tabs, about half of the 94 px header. They now sit in a drawer, and a red mark on the menu button says when the connection or a schedule needs you.
  help: phone#the-header-on-a-phone

- **New session is a visible button.** The header's small text + is now an
  outlined `+ New session` button in the theme's accent, and on a phone a 40 px
  + button, so it reads as an action and not as one more tab.
  help: sessions

- **Queues share one worker limit by priority.** `max_workers:` bounds the
  queue workers on the server, every queue together (4 when left out), and
  each queue's `priority:` sets its share: a queue at 2 runs two workers for
  each one at 1, and 0 pauses it while its tasks wait. A queue's own
  `max_parallel:` is ignored and `aegis doctor` warns about it, so the total
  is one number instead of a sum kept in step by hand.
  help: queues#priorities-and-the-worker-limit

### Fixed

- **The header keeps its shape with many tabs open.** The header icons keep their width and spacing, and the version stays on one line, however many tabs are open.

- **The session switcher can be closed on a phone.** It filled the screen with nothing to tap, so with no session open, or a filter that matched none, you could not leave it. It now has a close button beside its field.

- **A long "Waits on" line stays inside the monitor card.** The line that names the command a monitor follows widened the card's facts past its edge; it is now cut with an ellipsis, and a click still opens the full call.

- **The OpenCode Go quota shows again on OpenCode 2.x.** OpenCode 2.x keeps its keys in the `credential` table of its `opencode.db` and no longer writes `auth.json`, the only place aegis looked, so the OpenCode Go gauges and quota notices vanished without a note. aegis now reads the key from the database, read-only, and falls back to `auth.json` for OpenCode 1.x (#921).

- **A device with a wrong clock no longer shows the cache-expired notice early.** The browser measured idle time with its own clock against the server's timestamps, so a phone an hour ahead after a daylight saving change showed the notice as soon as a turn ended. Ages in the client (idle time, monitors, plan times, "new since you left") are now measured on the server's clock, which the server sends when the browser connects.

## [2.21.0] - 2026-10-31

### Added

- **A click on a monitor goes to the tool call it waits on.** `monitor_start` takes a required, nullable `source`: text from the call that started the work, which aegis resolves to that call's row. The monitor's card has the same link under Waits on, for a phone and for the keyboard. A monitor with no linked call opens its card, as before.
  help: monitors#link-the-call-you-wait-on

- **A handoff can continue on a linked server.** `/handoff --agent name@server` and `session_handoff` with `host` start the new session there, under the same policy as a spawn, and archive the old one once the far side has its first message.
  help: handoffs#continue-in-a-fresh-session

- **An agent can hand off its own session.** `session_handoff` closes the session to messages at once, and starts a new one when the agent's turn ends, on the same agent or another, with `msg` as what to do next.
  help: handoffs#continue-in-a-fresh-session

- **`/handoff` continues your work in a new session and closes this one to messages.** Type `/handoff implement this plan` at any break: a new session starts with that text, the brief if there is one and the last turns, optionally on another agent with `--agent`.
  help: handoffs#continue-in-a-fresh-session

- **An agent's schedule tools reach a server linked with trust.** Every `schedule_*` tool takes `name@server`, as `queue_enqueue` takes `queue@server`, and `schedule_list` adds each trusted server's schedules. The schedule lives and ticks on that server and its runs start there, so the clock keeps going while the near machine sleeps. It waits for a person as at home: the card shows under the agent's call, Unpause acts on the far server, and no agent can unpause or fire one that is waiting. A plain link stays refused.
  help: schedules#an-agent-s-schedule-waits-for-you

- **A session is told about a repository's `know-how/` docs when it first touches it.** It gets each doc's `when:` line once, on Claude Code right after the tool call that reached the repository, so a rule telling agents to print that menu by hand is no longer needed there, and `/setup` offers to remove it. `/setup` no longer offers to import such docs as skills.
  help: knowledge#know-how-in-a-repository

### Changed

- **A session that was continued in a new one no longer takes messages.** Writing to it used to cancel its archive, so two sessions could carry one task. Its box now links to the new session, messages are refused, and an archived one cannot be reopened; a new session that fails before it answers gives the old one back. "Continue fresh" is also refused while a monitor, a background task or a queue task would wake the session, where the archive used to cancel them.
  help: handoffs#continue-in-a-fresh-session

- **On Claude Code, a notice reaches the agent at its next tool call of any kind.** It used to wait for the next prompt or aegis tool result, and aegis tools were about one call in nine. The write joins the turn's next model request, so it adds no request and no measurable time. Other harnesses keep the old route for now.
  help: sessions#notices

### Fixed

- **A `git commit -q` now counts as a commit in the journal and in usage.** aegis read a commit only from the line git prints for it, which `-q` removes, so of 1,027 commits agents made, 8 were read: the rest were missing from the journal, and their work counted as `build` whatever their type. A commit that printed no line now takes its subject from the command's `-m` or heredoc and its hash from the repository. The journal and the usage rows rebuild once on upgrade, so history is corrected too.

## [2.20.0] - 2026-10-30

### Fixed

A session on a linked server shows its workflow's cards: the plan, Approve and run, gates, proposed changes and `see` chips all work from the linking server, instead of saying "workflow not found" or showing no way to approve. The same for schedules: a far agent's schedule card can be approved from the linking server, and the Schedules view has a server picker.

## [2.19.0] - 2026-10-30

### Added

A trusted link can be an exit: with `exit_via: <link>` in `.aegis.yaml`, or Exit here in Settings, sessions, workers, workflow steps, monitors, terminals, browsers and `git` over SSH reach the internet from the far server's address, with no VPN. It covers programs that honour the proxy variables. A dead exit fails with a 502 and never falls back to this machine's address, and the Host rows gain a Via row. See the links help page. (#862)
  help: links#exit-through-a-trusted-link

## [2.18.0] - 2026-10-30

The tested harness range does not move: the canary fails on codex-cli 0.166.0 and opencode v2.2.3, both newer than this release's range (#831 to #855), so aegis asks before a session starts on either.

### Added

- **Claude sessions stay signed in for a year, and a failed sign-in shows a card that fixes it.** Several Claude Code sessions on one stored sign-in raced to refresh its single-use token, and the losers were logged out, often all of them. aegis now gives every Claude Code process it starts the token from `claude setup-token`, kept in `~/.config/aegis/claude-oauth-token` at mode 0600, which is never refreshed. When a turn fails to sign in, the session's transcript shows a card with the steps and a field: it refuses the browser's code with what to do instead, checks the token with one request on haiku, keeps it and restarts every session that failed. The Claude gauges read the five-hour and weekly windows from the sessions' own stream when the usage endpoint refuses that token, and `aegis doctor` warns before it expires.
  help: claude-sign-in

- **Attached files and local file links can stay beside the chat.** Their cards
  and viewers now offer Dock, with the same movable, resizable, persistent pane
  as files sent by an agent.
  help: transcript#the-canvas

- **Each session's CPU and RAM, for the agents and for you.** aegis measures what every session and everything it started uses, every 5 seconds. The sidebar shows it as a `load` line, a Fleet card shows it while the session holds a core or a GB, and `session_list` gives each session's `load`. The memory and cpu notices now tell a session what it holds and which session holds the most, and tell the heaviest one to slow its own work first: before, every session got the same advice and none could tell whether it was the cause. On a server without a cgroup per session it follows each process to the agent that started it, or to the `AEGIS_SESSION` it inherited (#762).
  help: sessions#load

- **Alt+P lists every open session and jumps to one.** One list holds this server's sessions and each linked server's, grouped by server, with each session's mark, title, state and the line it is on; quiet sessions come last, so they are reachable without the Fleet. Typing narrows it by handle, title, status or server, and Enter opens the session, bringing a quiet one's tab back. The tab bar's "N ▾" button opens the same list, and on a phone it always shows: before, it opened a menu of handles only, and nothing reached a quiet session or a session on another server from the keyboard (#781).
  help: sessions#switch-between-sessions

- **Pause every session at once, and start paused.** Settings has Pause
  all: every session's process ends, with what its agent left running, and
  nothing new starts until Resume all, or a message you write to one
  session resumes it alone. `aegis serve --paused` starts or restarts with
  the cut turns held instead of continued. A restart after an overload no
  longer brings the overload straight back.
  help: sessions#pause-every-session

- **Artifacts can take dictation and files.** `aegis.dictate(field, fn)` dictates into a field of a page, one per question, and `aegis.upload(file)` sends a file of up to 100 MB to the session's inbox and wakes the agent with its path. The microphone and the engine stay in aegis's page, the microphone starts only from a click in the page, and aegis draws the bar that says it is on.
  help: artifacts#take-dictation-or-a-file

### Changed

- **`artifact_send` says whether anyone was watching.** Its reply has a new `watching` field, so a `started: null` no longer reads the same when the person is on another tab as when their browser did not answer within 3 s. The feedback help page no longer asks agents to paste the draft again under the card; it was a duplicate whenever the person opened the tab later (#763).
  help: artifacts

- **A quota gauge's landing no longer starts low and then jumps.** The projection divided what was spent by the time gone, with a floor of 15% of the window, so a week could read 67% one day and 253% the next. It now keeps what is spent and runs the time left at a rate between the window's own and what your last finished windows usually spent, so a new window reads your usual and the number moves smoothly. A window that usually spends a lot can read near 100% from the start, which a `pace` line sees too.
  help: usage#where-a-quota-gauge-says-it-will-land

### Fixed

- **On a phone the first tap on a reply chip or on "continue fresh" works.**
  With the message box focused, as it is right after a send, the tap's blur
  shrank the box and moved the chip from under the finger, so the tap did
  nothing and the handoff looked out of reach.

- **An open tab takes the new client by itself after an upgrade.** A tab
  that stayed open through an upgrade, or a browser that kept an old copy,
  ran the old client, and new features did nothing until a hard refresh. The
  page now knows its build and the server names its own when the tab
  reconnects. When they differ, the page takes the new build once, with or
  without a service worker.

- **A queue task completes when its worker's held-message turn ends fast.**
  When the turn that delivers held messages ended before the send that
  started it returned, the worker sat idle and its task stayed `running`
  forever; a schedule's run or a workflow step waiting on it could hang the
  same way. The end of the flush now checks again.

- **A `session_spawn` prompt that starts with an aegis command runs it.**
  `prompt: "/feedback <words>"` reached the harness as text, and Claude Code
  answered with its own `/feedback`. A `/` first message now runs as if typed
  in the new session's box, as the new tab already did.

- **`aegis map` no longer hangs when a grammar download stalls.** On a
  network that accepted the connection and never answered, the first run
  printed nothing and never ended. aegis now needs wayfind 0.1.1, which
  fetches missing grammars first, gives up on one after 120 s, names it, and
  skips its files until a later run can download it.

- **On a phone a secret card's title stays beside its icon.** A title wider
  than the rest of the icon's line dropped below the icon. It now wraps
  beside it, and the size and Reveal take the next line.

- **An agent's answer no longer goes missing when the model wrote it in its thinking.** `turn_end` now answers with what the person has seen from the agent this turn: nothing, and it asks for the whole message now, since the agent's thinking is not shown; or how many messages and how the last begins, so the agent closes in a line when its answer is already there and writes it in full when it only wrote status lines. A model that worked its answer out in its thinking believed it had been shown, called `turn_end` and closed with one line about options the person never saw (#679).

- **A file picked on Android arrives with its bytes when the phone reports
  its size as 0.** Some document providers report no size for a file that
  has content, and the upload sent an empty file. The browser now reads such
  a file once and uploads what it holds.

- **Stopping a member's session ends its processes.** When Linux denies the server's signal, aegis retries as the process's recorded owner so session close, terminal stop and command cleanup do not leave member work running.

- **A spent loop no longer holds its session and deadlocks the run.** A `loop`
  with `at_max: done` whose rounds ran out without `until` passing kept showing
  `running`, so a session its steps reused stayed open and counted against
  `limits`. A later fresh step could then sit `queued` for good with no agent
  working. The loop now shows `done` and its session closes.

- **A one-line agent message no longer leaves an empty band under it.** The
  read mark and the read-aloud chip were stacked beside the text, taller
  than one line, so each short reply took twice its height. They now sit
  side by side on the first line.

- **Codex recaps and side notes use the model identifier its CLI accepts.**
  Their one-shot command no longer passes Aegis's `provider/` prefix to Codex,
  which rejected every configured model for ChatGPT accounts.

- **Dictation downloads its model once per browser, not on every use.** The
  17.8 MB engine and model now stay in the browser's Cache Storage under their
  version, and both transcription workers read them from there, so a phone on
  mobile data no longer downloads them again each time.

- **On a phone the session tabs have their own row again.** Fleet had moved
  onto the tab row, beside two-line tabs, the session menu and +, so only
  about one and a half sessions showed at 390 px. Fleet now shares the first
  row with the server and the buttons, which give up a few pixels each on a
  360 px screen, and the second row holds only the sessions.

- **Workflow messages are stamped in UTC.** Their headers carried local time
  with no zone while every other header is UTC with `Z`, so on a host off UTC
  an agent read a workflow message hours before the notice that followed it.

- **`help_read` opens a `###` subsection.** A ref or section name that is a
  `###` heading inside a section, such as `knowledge#skills-as-commands`,
  returns that subsection instead of `unknown_section`.

- **The command menu shows nothing once `/spawn`'s prompt begins.** After
  the agent and its flags, the menu stayed open as an empty strip over the
  box while the prompt was typed. It now hides while it has nothing to
  offer, lets Esc and Tab through, and shows again when the line does.

- **Many busy sessions no longer stall the server.** Each session had its own
  memory cap, but together they could fill the service up to its
  `MemoryHigh`, and the kernel then throttled the server with them: aegis
  stayed up but stopped answering. The sessions are now capped together below
  the service's limit, the server keeps 512 MiB they cannot reclaim, and it
  runs before them when every CPU is busy.

- **Nothing aegis starts can starve the server any more.** Terminals and
  browsers now share the memory cap the sessions got in this release, so a
  build in a terminal or a heavy page counts against it too. Each session,
  terminal and browser may run at most 4096 tasks, and all of them together
  leave the server 512, so a fork bomb dies in its own session instead of
  leaving the server unable to start a thread. The server's disk requests
  now go first too. Chromium no longer runs in the server's own cgroup.

- **The top bar's icon buttons are one size, on one line with the server's
  name and version.** On a desktop, the schedule count widened Schedules to
  42 px beside 30 px buttons, and the name, the version and its update arrow
  sat 3 px below the icons. On a phone, the count dropped to a second row
  under the clock, and in a narrow window without touch the bell was 10 px
  narrower than the rest. The count
  is now a badge on the clock's corner. In the session panel, the update
  marker no longer sits 12 px after the version, twice the line's gap.

- **A narrow window keeps the header's buttons on one row.** Below 760 px
  with a mouse, `?` dropped onto a row of its own, and the header took three
  rows. The header buttons now narrow the same way they do on a phone.

- **A side note right after a failed one no longer hits `btw_busy`.** The block
  read failed a moment before its slot was freed, so asking again at once could
  be refused with a side note "already running". The slot is now free before
  the block changes.

- **A closed session no longer comes back as a tab that can be neither closed nor reopened.** A card update waiting at the close, or a recap paid after it, published the session's row again after its removal, so every browser watching that server, on the server itself or through a link, showed an archived session as an open tab until a reload (#856).

- **Text typed before the first dictated piece no longer moves where dictation lands.** The piece went to the old position, inside what had been typed.

## [2.17.1] - 2026-10-29

### Changed

- **aegis now lives at github.com/syalia-srl/aegis, with its site at aegis.syalia.com.** The old GitHub address redirects. The package metadata, the landing page and the issue link that `/feedback` falls back to point at the new home (#768).
  help: feedback

## [2.17.0] - 2026-10-27

### Added

- **The slash menu completes `/spawn`'s agent, its flags and their values.** `/spawn ` lists this server's agents, then each linked server's as `agent@server`; `-` lists the flags, and `--model`, `--effort` and `--permission` list their values. `/announce` completes its flags too. Before, every one of them had to be typed from memory, and a typo showed only as an error after sending.
  help: commands#slash-commands

- **A Waiting on row shows its session's tab card.** Hovering a row in the session panel's Waiting on section, or a long press on a phone, opens the card a hover on that session's tab opens: its Fleet card with the tab menu's actions, beside the panel. Before, the row named the session and nothing more, and a quiet worker had no tab to hover.
  help: queues#while-you-wait

- **A workflow step shows how far along its wait is.** An `sh` step, or a `check` whose probe is `sh`, takes a `progress:` command that prints 0 to 100, as a monitor's does, and the workflow card draws its bar and percentage in Now and on the step's row. Before, a waiting step showed only its command and how long it had run, so a check nearly done looked the same as one that was stuck.
  help: workflows#commands-checks-and-pauses

- **Agents act across a trusted link as at home.** `queue_enqueue` with `queue@server` enqueues on the other server and the result comes back to the inbox; `task_status`, `task_cancel` and `task_resume` take `task-id@server`; `monitor_sessions` waits on `handle@server`; and `session_close` closes `handle@server` under the same two-step rule as at home.
  help: links#trusted-links

- **Agents read across a trusted link.** Over a link both servers trust, `session_list` gives the other server's sessions in full (title, attention, plan, cwd), `peer_read` reads `handle@server`, and the other server's errors reach the agent in its own words. A plain link still gives handles and states only.
  help: links#trusted-links

- **Trusted links join two servers you alone use, both ways.** `aegis link add <name> <url> --trusted`, `aegis link trust <name>` or the "Trusted (both ways)" box in Settings asks for it, and the far server grants it only to its admin token while no other token exists there. Its agents then spawn and hand off to this server's sessions over the same socket, so a laptop behind NAT is reached without a connection of its own, and `session_list` there lists this server's sessions. Settings shows the trust on both servers, or why it was refused.
  help: links#trusted-links

- **Autoclose: a session closes itself once its agent finishes.** Turn it on with the Autoclose button in the session panel, the card or tab menu, or `/autoclose`; while it is on, `turn_end` refuses done without `close`, so the agent ends done and closes, or ends with review or needs_you. Before, a session closed only when you remembered to tell its agent to close when done.
  help: sessions#autoclose

- **`/consolidate` reviews your skills and memories with the agent.** It reads `knowledge_stats` and shows one page with a row per proposal: merge two duplicates, renew or drop an expired memory, fix a stale one, retire a skill nobody uses, mend a broken link. Each row has its evidence and a checkbox, and the agent applies only the rows you tick, each a commit with Undo on its card. A monthly schedule can start the review; you still tick the rows. Agents gain `skill_delete`.
  help: consolidate

- **Optional embeddings for searching skills and memories.** With the `aegis-harness[embeddings]` extra installed and `knowledge.embeddings` naming a fastembed model in `.aegis.yaml` (or in Settings → Search embeddings), `memory_search` and `skill_search` fuse the keyword rank with the model's, so a message in one language finds an item written in another. Off by default; the vectors are cached on disk, the block under a message never waits for the model, and `aegis doctor` warns when the key is set without the extra.
  help: config#search-embeddings

- **Memories that every session finds.** aegis keeps each person's memories on the server, one Markdown file per fact with a git history, and every message to a session carries a short block naming the three memories that may matter, which the agent reads with `memory_read`. Agents search, save and delete them with `memory_search`, `memory_save` and `memory_delete`, `knowledge_stats` says which are used, and `/remember` saves one you ask for. A member's agents never see another member's memories.
  help: knowledge

- **`knowledge_stats` finds duplicates and items never recalled.** `duplicates=true` adds the pairs of skills or memories that are likely the same item, each the other's best match both ways, and each item says whether it is `never_recalled`: hinted 10 times or more and never read or invoked. `flag=never_recalled` lists only those.
  help: knowledge#tools-for-agents

- **Skills that every session finds.** aegis keeps each person's skills beside their memories, one SKILL.md folder each, and the block under a message now names the three skills that may matter too. Agents of every harness find them with `skill_search`, load them with `skill_read` and save them with `skill_save`, and a session's card and sidebar list the skills it loaded. Each skill is also a command in the composer, `/<name> args`, in every harness, `skill_run` runs the Python scripts a loaded skill declares, and `skill_tool` calls the tools of an MCP server a skill brings, each as your Linux user on a shared server.
  help: knowledge#skills

- **Approve what an agent remembers.** A memory or skill an agent saves without being asked is now a proposal: a card in the transcript shows it with Approve and Discard, and it is not named under messages, nor offered as a command, until you approve it. What you ask for in your own message is saved at once, and its card offers Undo; a request that reaches the agent from another agent, a queue task or a wake is a proposal. When an agent changes or deletes one you already approved, the change applies at once, asked or not, and its card offers Undo, which reverts that commit. The cards keep working after a restart.
  help: knowledge#approving-what-an-agent-saves

- **Expired and stale memories are flagged.** A temporary memory past its day is flagged expired and leaves the block under messages. When a memory is saved, and once a day, aegis looks for the paths it quotes in backticks, as your Linux user on a shared server, and flags it stale with each path it cannot find; a stale memory stays in the block. Search results and `knowledge_stats` carry the flags, and `knowledge_stats flag=stale` lists only those.
  help: knowledge#expired-and-stale-memories

- **Moving skills and memories in.** The `/setup` agent can move the skill folders, auto-memory files and procedure docs you tick into aegis with `knowledge_import`. Each is read as your own user, copied whole with its scripts and binaries (20 MiB at most per folder), saved approved as one commit when your own submit of the `/setup` page began the turn (a proposal with its own card otherwise), and a name aegis already holds is refused rather than overwritten. One card lists what came in, with an Undo per item. Your setup record keeps what was imported, so a later `/setup` proposes only what is new.
  help: knowledge#moving-in-what-a-harness-kept

- **Only aegis's skills and memory, if you want.** A switch in Settings, under Skills and memory, starts your own sessions without the harness's own skills and memory: Claude Code without its Skill tool and its auto-memory, Codex without its skills catalog and memories, OpenCode without its skills. A skill in your store then also takes a harness command's name. It is per person and off by default, `/setup` offers it as a row, and a session keeps the setting it started with, so turning it off again restores the harness's own in the sessions you start after.
  help: knowledge#turning-the-harness-s-own-off

- **The Knowledge view.** The Knowledge button in the top bar, or Alt+I, lists your own memories and skills with a search box and an all, skills, memories and flagged filter, proposals first. Open one to edit its file, which saves it approved as one commit and refuses an edit of a file that changed since you opened it, to see its history and restore an earlier version, or to delete it. A proposal's card has an Edit button that opens it there. It works at phone width.
  help: knowledge#the-knowledge-view

- **A workflow card folds its inputs and shows time and cost.** Each arg folds to its name and a preview until opened, and a list or an object opens as coloured JSON instead of one wrapped line, so the progress is no longer a long scroll away on a phone. Under the progress bar the card says how long the run has gone and what its steps cost, and while it runs, an estimate of the time left and of the total cost.
  help: workflows#what-the-person-sees

- **Share into aegis, and links that open a new session with a prompt.** On
  Android, the installed app is now a share target: text, links and files
  shared from another app open the New session form with the text in the box
  and the files attached, unsent. A link to `/#new?prompt=…&server=…&cwd=…`
  opens the same form filled, so a tool or an agent can hand you a ready prompt
  to tap.
  help: phone#open-a-new-session-from-a-link

- **Older work counts too.** `aegis usage import --claude-projects` adds the sessions Claude Code ran outside aegis, from its own files, as mode `outside`; `--legacy DIR` adds the logs of aegis before 2.0. Running it again adds nothing, and a message aegis already counted counts once. On a shared server an admin's `usage_import` reads each member's files as their Linux user. Claude Code deletes its files after 30 days, so import soon after upgrading.
  help: usage

- **The usage page counts every linked server.** Its panels add up the rows of each server this one links, a chip per server takes one out, a subscription two servers share counts its fee once, and the footer says when each server last answered; a server that stops answering keeps its last numbers. `usage_read` with `server: "all"` merges them the same way.
  help: usage

- **aegis counts usage as each turn ends, and `aegis usage` answers from it in under a second.** The journal's writer thread now splits every finished turn's cost over its tool calls and records each share with its activity (reading, testing, editing...), its purpose (build, fix, review, docs...), its repo and the repo's owner, read from its `origin`. `aegis usage` reads those rows instead of rereading every transcript: `--split` any dimension, `--by` day, week, month or weekday and hour, `--measure` cost, tokens, hours or counts, `--where` to filter, `--json` for scripts. A `usage:` block in `.aegis.yaml` names the owners of local repos. The server derives older sessions once after the upgrade.
  help: usage

- **A usage page shows what the agents' work cost, live.** Open Usage from the command palette or click Quota above the quota gauges: tiles for the window's spend and its change, agent hours against time waiting on you, the share run without a person and the cost per merged pull request; the spend per week stacked by purpose, repo, owner, mode or model; who the money goes to; each repo's spend by purpose; a weekday-by-hour grid; what woke each turn; the harnesses and models; and the commits, pull requests and closed issues per repo. Every control changes every panel, any cell lists the sessions behind it, and the page follows each turn within 2 seconds. Agents ask the same questions with the new `usage_read` tool.
  help: usage

- **Usage counts subscriptions and context length.** Each turn bills its subscription or `api`, and quota readings are kept as they change. Give a subscription a fee in `usage.subscriptions` and its fee and weekly limit are shared over what ran on it (`aegis usage --measure subscription`, `--measure limit`), with what ran elsewhere and what went unused; before the first reading the fee is apportioned by cost. Each call's context is banded, and `aegis usage --split context --whatif 200k` (or `usage_read`'s `whatif`) replays what handing off earlier would have saved, net of rereading. The usage page gains a Subscriptions and a Context length panel.
  help: usage#subscriptions-and-context

- **A Usage button in the top bar.** A small bar chart beside the Knowledge button opens the usage page, and lights while it is open. Before, the page opened only from the command palette or by clicking the Quota label, which on a phone meant finding it through the palette.
  help: usage#the-usage-page

### Changed

- **A rename can take an archived session's handle.** Handles had to be unique across every session the server ever ran, so a finished session kept its name reserved and `session_rename` refused it with `handle_taken`. Now only open sessions hold their handles. Reopening an archived session whose handle an open one took gives it a numbered form (`docs-sweep-2`). New handles aegis picks itself still avoid archived ones.
  help: sessions#rename-it

- **Claude Code's background-task notices draw as inbox rows.** When a background command or a subagent ends, Claude Code wakes the agent with a `<task-notification>` prompt, which the transcript drew as the person's own message, tag by tag, with the whole command repeated in it. It is now a row like a monitor's wake: a header such as `background · failed · exit 1`, in red when the task failed or was killed, the command's opening comment as its label, and the command, or the subagent's report, and the output file folded under it.
  help: sessions#when-a-background-task-ends

- **The disk notice points to another disk with room.** When the disk holding aegis fills and the host has another disk below the disk's `clear:` level, writable by aegis's user and with more free space, the notice names it and asks agents to put new clones, build output, caches and downloads there, instead of telling them to start no large download or build. The disks are the ones the host meters list, so `host: hide_mounts` keeps one out.
  help: sessions#notices

- **This release is tested with Claude Code 2.1.296 to 2.1.311, Codex 0.163.0 to 0.164.0 and OpenCode 2.0.31 to 2.1.2.** Claude Code 2.1.311 passed every canary scenario at both ends of the range; OpenCode 2.2.0 did not (see Known issues), so its range stays where it was.
  help: sessions#an-untested-harness-version

### Fixed

- **OpenCode servers no longer outlive what started them.** An `opencode serve`
  child survived its `aegis serve` being stopped or killed, a doctor or catalog
  probe cancelled while it started, and test servers stopped at teardown; at
  about 300 MB each, 81 of them took 24 GB and woke the OOM killer. The child
  now dies with the process that started it, a cancelled start or probe ends
  it, and `aegis serve` ends at start any OpenCode server whose owner is gone,
  including the ones earlier versions left behind.

- **A harness that exits cleanly between turns no longer marks its session as an error.** Claude Code exiting with code 0 while idle used to show `Claude Code exited with code 0` with the error mark, and on a workflow step that was already done it also gave the hidden session a tab nobody could archive. Now the session is asleep, marked `exited`, and the next message wakes it. Closing a done step's session that a later step may still continue in (`session:`) is still refused, but the refusal names those steps and says the run closes it once none can.

- **The tab bar's session menu opens under its button.** With the tabs overflowing, the "N ▾" menu opened in the top-left corner over the header and transcript, because its position came out as NaN.

- **On a phone the message box opens two lines wide when you tap into it.** It
  was one row beside five buttons, about 130 px wide: its placeholder wrapped
  and was cut off at the bottom, a scroll bar showed, and a tap changed
  nothing. A focused box now takes the whole width with its buttons under it,
  the empty box has no placeholder on a touch screen, and the scroll bar shows
  only once the text outgrows the box.

- **On a phone, the new tab fits the screen whatever tip it shows.** A long rotating tip made the whole column as wide as the tip on one line, so the message box, the send button and the last option chips ran off the right edge. The tip is now cut with an ellipsis.

- **The journal records closed issues and the repo of every merge.** A pull request merged or opened with `gh pr --repo owner/name` is now filed under the local checkout whose `origin` is that repo, where before it named no repo. `gh issue close N` is a new `issue` entry, and a merged pull request adds one for each `Closes #N`, `Fixes #N` or `Resolves #N` in the body its `gh pr create` passed. The journal rebuilds itself once on upgrade, so history gains these entries. The Journal view's search box now matches an entry's repo too, so typing a repo's name finds its merges and closed issues.

- **The Fleet no longer scrolls sideways on a phone.** A card waiting on several sessions listed them all in one unbreakable label, which pushed the whole Fleet wider than the screen; the label now ends in an ellipsis.

### Known issues

- On OpenCode, a session's first prompt can go out before aegis's tools are
  offered, about 2 s before they appear, so the agent's first turn has no
  `aegis_*` tool. On CI the canary failed 3 OpenCode scenarios twice on 2.1.2
  and 5 once on 2.0.31; the same race was seen at 2.13.0, so it is not new in
  this release (#540).
- OpenCode 2.2.0 is outside the tested range: on it the canary also fails a
  queue worker's result waking the session that enqueued it (#755) and
  `/tutorial`'s guide reading its page (#740).
- A tab that returns from the Fleet, or reloads with its copy on the device,
  downloads 4 to 7 KB of transcript frames where 2.16.0 downloaded about 1 KB
  (`return_tab_kb` and `cold_saved_kb` in `make bench`). Every timing in the
  bench is the same or faster than 2.16.0's on the same host.

## [2.16.0] - 2026-10-23

### Added

- **Every icon comes from one set, drawn in the theme, and the Help tab shows them all.** The dictation mark was an emoji, a dozen marks were font characters (✓, ◫, ▸_, ☰, ⏱) and the session panel's buttons were SVG copied into the page; each now draws from the sprite, so it takes the theme's colours and looks the same on every device. A session's harness, effort and permission now show as icons beside their words in the session card, the composer's chips and the Fleet card. The new Icons help page lists every symbol, what it means and where it shows, drawn in the current theme, and a test fails a change that adds an emoji, an inline SVG, a name with no symbol, a symbol nothing uses or one the page does not list.
  help: icons

- **aegis runs inside your own Python program.** `async with Server(root) as srv` starts an aegis server in your event loop, with no browser needed. `srv.sessions.spawn()` returns a `Session`, `await session.ask(text)` returns the typed `Turn` it started, and `session.events()` yields typed transcript entries and the end of each turn. Every other operation is a typed method on `srv.ops`, with signatures an editor completes. The package now ships `py.typed`.
  help: library

- **Queues, workflows and schedules from Python.** `srv.queues.enqueue()` returns a `Task` you can `wait()` on for its result. `srv.workflows.arm(definition, owner=session)` returns a `WorkflowRun`: `wait()` returns when the run ends or something needs an answer, and `answer()` passes a gate as its main agent. `srv.schedules.create(name, cron=..., prompt=...)` returns a `Schedule` to pause, resume, fire or delete. Each `info()` returns a typed snapshot.
  help: library#queues-workflows-and-schedules

- **Alt+Shift+[ and Alt+Shift+] move the tab in front one place left or right**, from the message box too, by the rules a drag follows: a group's head moves the whole group, any other member moves only inside its group. Before, a tab moved only by a drag with the mouse.
  help: sessions#order-the-tabs

- **`/quiet` quiets the session it is typed in**, as Alt+Q and the Quiet button do. Before, Alt+Q had no slash command, though `/sleep` and `/archive` each have one, and `/quiet` was refused.
  help: sessions#quiet-sessions

### Changed

- **The monitors page says how to wait on CI after a re-run or a push.** For a few seconds after either, `gh pr checks` still reports the last attempt, so a monitor armed then woke on the old failure or the old green run. The new section checks the pushed commit, or only the checks started after the re-run, and warns that a re-run is a new job id.
  help: monitors#wait-on-ci-again-after-a-re-run-or-a-push

- **This release is tested with Claude Code 2.1.296 to 2.1.309, Codex 0.163.0 to 0.164.0 and OpenCode 2.0.31 to 2.1.2.** Claude Code 2.1.309 and Codex 0.164.0 passed every canary scenario; OpenCode 2.1.4 did not (see Known issues), so its range stays where it was.
  help: sessions#an-untested-harness-version

### Fixed

- **The tab card wears the theme again.** Hovering a tab drew its card huge and see-through, in serif, with the clock icon at full width: the card sat outside the app root, where no theme variable and no Fleet card rule reached it. It now mounts inside it.

- **A streaming reply no longer jumps the transcript.** While an agent's reply streamed in, the view jumped up by up to a screen and back at each piece of text, and once more when the reply finished: every new copy of the row skipped layout at a 40 px placeholder for one frame. A replaced row now keeps the old row's height until it is drawn (#668).

- **A workflow step's badge stays inside its Fleet card.** A run title longer than the card pushed the `workflow · <title> · <step>` badge past the card's edge and over its neighbour's. The title now gives way with an ellipsis, the step name stays, and hovering shows the whole line.

### Known issues

- A queue worker on OpenCode can finish without its result waking the session
  that enqueued it. The canary scenario fails on OpenCode 2.0.31 and 2.1.4,
  and failed once on 2.1.2 before passing alone, so it is not new in this
  release (#651).
- OpenCode 2.1.4 is outside the tested range: on it the canary also fails a
  read session calling aegis, turn_end and plan_update reaching the card, and
  /tutorial starting its guide (#652, #665, #666).

## [2.15.0] - 2026-10-23

### Added

- **The new tab teaches one feature at a time and flags a broken setup.** Under the chips, a tip from the help pages changes every few seconds and opens its page when clicked; every help page now declares its hints. A `/feedback` row starts a session that drafts an issue for aegis. For an admin, a row says when `aegis doctor` finds errors or warnings, unfolds each one as a sentence, and its `/doctor` button, or `/doctor` typed in any session, starts a session that fixes them with the agent.
  help: config#check-it

- **Agent replies can be read aloud.** A speaker button on each reply reads it and the rest of its turn, and one beside the microphone reads each new reply as it arrives. Speech is made in the browser with its own voice, or with Phonon, a neural voice for English replies that a browser opts in to in Settings after a 65 MB download and a speed check.
  help: transcript#read-replies-aloud

### Changed

- **/feedback shows the issue draft as a rendered page.** The draft used to arrive as one fenced block of raw Markdown; it now lands as a page laid out as GitHub will show it, with "File it" and "Change something" buttons, and falls back to the fenced block when no browser is open.
  help: feedback#show-the-draft

- **A recap is one quiet line, and asks only when the session waits on you.** The latest recap was a bordered card that outshouted the transcript; it now reads like the older ones. While a session waited on a monitor or CI, the recap sometimes turned the agent's next step into an order from you ("Merge #636 when CI passes"); it now names what the session needs only when it needs you, and its prompt keeps both lines addressed to you.
  help: config#recaps

### Fixed

- **On a phone, the header fits on one row.** It wrapped, leaving the help button alone on a second row, while Fleet and the panel toggle took the width the tabs needed. Fleet now starts the tab row, and the session panel's toggle is the last button of the transcript's navigation pill, as on a desktop.

- **Typing `/` in the new tab opens the command list.** A whole command typed there already ran in the new session, but nothing showed which commands exist. The list now opens under the box with aegis's commands, and the harness's own once a session in that directory has listed them.

- **Continuing in a fresh session keeps its group.** The new session joins the group of tabs the old one was in and heads it when the old one did, instead of opening alone at the end of the bar. Its first message names the sessions the old one started and asks it to tell them it continues the work, and once the old session is archived they count as the new one's: its card lists them and it waits on them.

## [2.14.0] - 2026-10-22

### Added

- **Cursor Agent is a fourth harness: `harness: cursor`.** aegis could run
  Claude Code, OpenCode and Codex only, so a Cursor workspace had to be driven
  in a terminal beside the rest. A cursor agent now runs through
  `cursor-agent acp` with its own model catalog, its model, effort and
  permission applied while it runs, the aegis MCP endpoint handed to each
  session through `session/new` (each with its own token), permission requests
  answered by the configured level and never "allow always", streamed text,
  tools and the harness's own generated title in the transcript, prompts typed
  mid-turn queued instead of cancelling the run, and an interrupt that closes
  the turn and resumes the conversation with `session/load`. `aegis doctor`
  probes its version and catalog like the other harnesses, and an untested
  version is named with the command that installs a tested one. Cursor reports
  no cost or token counts through ACP, so those sessions show neither.
  help: config#add-an-agent

- **Several people on one server, each as their own Linux user.** With `multi_user:` in `.aegis.yaml`, every token names a Linux user, and each person's harness, terminals, monitors, workflow steps and the git calls made for them run as that user with no capabilities, so git and GitHub record each person's own work. The server needs `CAP_SETUID`, `CAP_SETGID` and `CAP_SETPCAP` from its unit (`aegis service install --multi-user`), and `aegis doctor` checks the setup.
  help: tokens#linux-users

- **In multi-user mode, files are read and written as their person.** The Files view, Alt+O, the editor, downloads, `file_send`, attachments and artifact drafts open each file with the Linux credentials of the person it is for, so the kernel checks every access. A member's Files view shows their home, and their attachments and artifact drafts live under `~/.aegis` there, where their agent can reach them.
  help: tokens#linux-users

- **Secrets that never enter the transcript.** `secret_send` hands the person a password, token or key from a file: the server keeps a random pad in memory and only the XOR on the card, and the person reveals it once before it expires. `secret_request` asks the person for a secret in a password field on a card and writes it 0600 to a new file the agent uses by reference, removed when the session closes. Both work through linked servers, and the agent's priming steers it to them for credentials.
  help: secrets

- **An agent's browser docks beside its transcript.** `browser_open` places the browser in the session's canvas (`dock=`, right by default), where the person watches, takes over and gives it back without leaving the session; a browser the person gives to a session docks there too. When control reaches the person, the view they see fits the page's viewport to itself.
  help: browsers#opening-one

- **Browsers the agent and the person share.** A Chromium runs on the server, held like a terminal and streamed live into a tab. The person clicks and types into it; an agent reads and drives it with the `browser_*` tools, hands the page over for a captcha, a sign-in or a step to try, and is woken with what the person did when they give it back. Profiles keep sign-ins between opens. Needs the `browser` extra.
  help: browsers

- **In multi-user mode, a member sees only its own.** Its sessions, terminals, workflow runs, schedules, queue tasks, archive and journal are the only ones it or its agents can list or address, and someone else's answers as a thing that does not exist. An admin still sees everything; without `multi_user` nothing changes.
  help: tokens#linux-users

- **A dictated message tells the agent it was dictated.** Dictation gets about three words in ten wrong (29% WER, measured), and the agent read the result as if it were typed. Now a message whose box got dictated text carries a line asking the agent to read it by context and ask about what it cannot make sense of; the person's row shows a small "dictated" mark instead of that line.
  help: sessions#dictate-a-message

- **The Fleet shows a group of sessions as one stack.** A session and those it started take one cell: the head's card with the edges of two more behind it in the group's colour, a badge with the group's size, and a row with each member's state. A member that needs you marks the stack and is named on it, and under "Needs you first" the stack ranks by its most urgent member. A click unfolds the group across the grid with every member's card and who started it; Stack folds it again. Queue workers and quiet sessions keep cards of their own, and the Fleet's unfolding is kept apart from the bar's folds.
  help: sessions

- **A session tab shows its card on hover.** Resting the pointer on a tab opens that session's Fleet card under it, with the tab menu's actions as icon buttons (open, quiet, interrupt, sleep, restart, hand off, rename, archive), and the pointer can move onto it. On a phone a long press on a tab opens the same card as a sheet from the bottom edge; cards in the Fleet keep their menu.
  help: sessions

- **Sessions started from another session gather in one group.** A session spawned by an agent, a queue worker, a session an agent started on a linked server, and a session a person started from another one's transcript or with `/spawn` all join the group of the session that started the chain, fixed at spawn so it outlives that session. The tab bar draws each group as one block in its own colour, headed by its oldest open member, whose count folds the group to one tab and blinks when a hidden member needs you. Dragging a head moves its group, a member moves only inside its group, and Alt+J unfolds a group to reach a hidden member. A head's menu archives the whole group after one question.
  help: sessions

`turn_end` takes `close`: an agent the person told to close when it finishes ends its last turn done with `close: true`, and aegis archives it and every session it or they started once the turn ends. It is refused, with what still runs, while a monitor, background task, queue task, workflow run or any session in that tree is not finished.
  help: handoffs#close-yourself-when-you-finish

- **Alt+Q quiets the session in front.** It runs the Quiet button, so the tab hides until the turn ends, only for a working or waiting session; it works from the message box and shows in the ? list and the palette.
  help: sessions

- **`/multiuser` walks you through setting up several people.** An admin types it, and the session's agent reads the new help page multi-user, looks at the host, asks who the people are and which folders they share, and shows every command (users, groups, the pool file, the unit, the tokens) before it runs one. On a server already in the mode, it starts at adding a person.
  help: multi-user

- **Alt+A archives the session in front.** It runs the Archive button, so a session that is not done still asks first; it works from the message box and shows in the ? list and the palette.
  help: sessions

- **Phone width for every artifact.** Each artifact's bar, on its card, in the viewer and in a docked pane, has a Phone width button that narrows the page to 390 px, so you can see on a desktop how it looks on a phone. Agents are told to lay every page out for both widths.
  help: artifacts

- **An agent can suggest a change to `.aegis.yaml` that you apply from a card.** `config_suggest` puts the diff in the transcript with Apply and Not now; Apply writes exactly that text, and a file changed since makes the card stale instead of overwriting it. Only an admin applies.
  help: config

- **`/setup` moves how you already work into aegis.** Type it in any session: the agent reads your harnesses, skills, instruction files, cron jobs and, after you say yes, your past transcripts, proposes on one page what each becomes (agents, queues, schedules, workflows), and applies what you tick. Run it again whenever you like; it proposes only what is new since the last run.
  help: setup

- **A busy agent learns who is waiting, and an urgent handoff reaches it mid-turn.** A message held for a working session's turn to end is now announced on its next aegis tool result, with its sender and first line, so the agent can finish early when it changes the work. `peer_handoff(urgent=true)` skips the wait on Claude Code and Codex and reaches the running turn at its next tool step, marked `steered in` in the transcript; the reply says `steered into`.
  help: handoffs#hand-work-over

### Changed

- **The Host rows list every disk the server mounts.** They showed only the filesystem holding aegis, so a second disk with room to spare (`/mnt/data` beside a full `/`) was invisible. Each disk now has its own row in the Fleet band and the session sidebar, the `disk` tile shows the fullest, and a `host:` block hides mount points or adds ZFS and NFS ones.
  help: config#disks

- **`plan_update` answers with the plan it saved.** The reply lists each item with its state and reminds the agent to call again when an item starts or finishes or the work changes, so the plan on the card stays true without waiting for the stale-plan nudge.
  help: sessions

- **Recaps and side notes work with every configured harness.** `recap:` and
  `btw:` no longer require Claude Code; they use the selected Claude Code,
  OpenCode or Codex agent through a read-only one-shot call.
  help: config#recaps

- **The quota warns only when you are over pace.** A window turns amber, and sessions get the quota notice, when its spend projects past 100% at reset with half of it already spent; it turns red at 90% spent. Before, a projection of 80% was already a warning, so a week ending with 15% unused told every agent to cut back.
  help: sessions#notices

- **Agents are primed for browsers only where browsers run, and told to point the person at the tab.** The primer's browser paragraph now appears only when the `browser` extra is installed and the server is not in multi-user mode. It tells the agent that a new browser is a tab the person has to open, and to read what the person did with `browser_events`. The help page adds how to smoke-test a page with the person and how to turn a session they clicked through into a Playwright script.
  help: browsers#turning-a-session-into-a-test

- **After filing feedback, the agent offers to start on the fix.** A filed bug, feature or docs issue now ends with one question, "fix it now" or "later", and a yes starts the change in the aegis repository from that issue.
  help: feedback#offer-the-fix

- **A card of several files pages with a swipe and goes round.** On a touch screen a sideways swipe across the card or the viewer shows the next or previous file, and the pager wraps: Next on the last file shows the first, Previous on the first shows the last, where the buttons used to disable at the ends.
  help: artifacts#send-a-file-instead

- **`turn_end` reminds an agent to set both its handle and its title.** Agents often renamed the handle and kept the title aegis drew from the first prompt, so the tab and the card read the prompt instead of the work. Until both are set, `turn_end` answers with one line asking for a `session_rename` with both. Workers never get it, and sessions from before this release count as named.
  help: sessions#rename-it

- **The tab bar reads with a dozen sessions open.** Each tab shows its session's whole handle, with the title under it in smaller text, and never shrinks; a full strip scrolls sideways, and a button at its end lists every open session. A linked server's name now sits inside its tab instead of in a badge that spilled over the next one. The header's buttons are bare icons, Files shows on a phone too, and the session panel's toggle moved into the transcript's navigation pill (on a phone it stays in the header, above the drawer).
  help: sessions

- **The Repos row lists each repo once.** A session's main checkout and worktrees of one repo sit inside one section, and each other session that wrote there is named once with its checkouts under it, where the card used to repeat the repo per worktree and every peer on every one. The sidebar line sums a repo's checkouts into one line.
  help: sessions#the-repos-a-session-works-in

- **Archiving the open tab opens the next one.** As with Quiet, the view moves to the next tab, or the nearest one before it, and to the Fleet only when no tab is left; this holds when the archive came from another browser or an agent.
  help: sessions

- **`turn_end` refuses done while something will still wake the agent.** A live monitor, a callback queue task, a background task or an approved workflow run starts another turn when it ends, so a done card with its Archive button was wrong. The refusal names what is live and tells the agent to cancel it, end the turn without `turn_end` to wait, or pass review.
  help: sessions

### Fixed

- **A session's token no longer shows in the harness's command line.** Claude Code got its aegis token inside `--mcp-config` on its argv, which every user on the host can read from `/proc`; the config now names `${AEGIS_SESSION_TOKEN}` and Claude Code reads it from its environment.

- **A slash command typed in the new tab runs as a command.** `/effort low` or `/help` there started a session and sent the line to the agent as plain text; it now runs in the new session as it would typed in its own box.

- **A message longer than one line gets the box's whole width.** The attach, dictate and send buttons sat beside the text, so every line of it lost their width, about 150 px on a phone, and a message took nearly twice the lines it needed. Past one line the buttons now drop to a row of their own under the text, in a session's composer and on the new tab.

- **The "continue fresh" chip hands off at once.** It opened the brief panel first; a tap now starts the fresh session with the brief straight away.

## [2.13.1] - 2026-10-21

### Fixed

- **`/whats-new` names the file glyphs that shipped in 2.13.0.** The Files tree and the Alt+O picker show a glyph for each folder, open or closed, and for each file's kind: Markdown, code, config, image, PDF, audio, video, archive, or plain. 2.13.0's own notes left the entry out.
  help: files#the-folder-tree

## [2.13.0] - 2026-10-21

### Added

- **Agents are told when the host runs short.** Each live session learns
  once, on its next message or aegis tool result, that the disk, memory, CPU
  or quota has crossed a line, and again when it clears. A notice never
  starts a turn and never enters the system prompt. Every agent frees only
  what its own session created; one session the person opened asks about
  the rest, and a notice at critical shows a toast. `/announce` and
  `notice_announce` let a person or an admin's agent tell every agent
  something the same way, and `notices:` in `.aegis.yaml` moves or turns off
  each line.
  help: sessions#notices

- **Settings edits an agent's cascade.** An agent's model in Settings is now
  an ordered list: move a model up or down, remove one, add one from the
  harness's models with its rank, Intelligence Index and price, or sort the list by
  the ranking. A warning names the first pair out of ranking order with both
  scores, a model that is cooling shows dimmed with the time it is free again,
  and saving writes `models:` for two or more models and `model:` for one.
  help: config#cascades

- **The doctor warns when a cascade puts a weaker model first.** aegis now
  ships Artificial Analysis's Coding and Intelligence Indexes and list prices
  for the models its harnesses offer, refreshed at each release, and
  `aegis doctor` names the first model in a `models:` list that sits above
  one scoring higher on the Intelligence Index (the Coding Index breaking
  ties), or an unranked model above a ranked one. The order is not changed.
  help: config#cascades

- **An agent can name an ordered list of models.** `models:` in `.aegis.yaml`
  makes a cascade: sessions, queue workers, workflow nodes and schedules start
  on the first model that is not cooling and whose quota gate is open, and a
  turn that fails on quota, a rate limit, an overload or a model that left the
  provider falls to the next model and continues the same turn. The
  transcript says when it falls, the card shows the model's place in the
  cascade, and a model that failed cools so new sessions skip it. `model:`
  agents work as before.
  help: config#cascades

- **Every model pick shows how good a model is and what it costs.** The new
  tab's model chip, the `/model` menu and an agent's model in Settings show
  each model's rank among its harness's models, its Intelligence Index and its
  price per million tokens in and out, or "free". A Models section in
  Settings lists every model the installed harnesses run, the ones agents use
  first with their place in each cascade, filtered by harness and price and
  sorted by any column, and agents read the same list with `models_list`.
  help: config#models

- **Files, the Journal, sent cards, canvas tabs and the archive have menus.**
  A right-click or long press on a Files row adds Insert path, which writes
  the path into the last session's message box at the cursor, New session
  here and Terminal here, which start in that folder. A Journal entry offers
  its commit or pull request on GitHub and its session; a sent card offers
  Dock right, Dock left, Open in new window and Download; a canvas tab offers
  Undock and Move to window; an archive row offers Read and Reopen.
  help: files

- **Lines of a file and elements of a page can be asked about or commented
  on.** Selecting text in the viewer, the Files editor, rendered Markdown, a
  sent HTML page or an artifact shows a bar, and a right-click or long press
  opens a menu, with Ask, Ask aside, New session, Comment and Copy. What the
  session gets starts with where the text is: `` `src/x.py:3-4` ``, the
  nearest heading of a Markdown file, or a page's heading and element. Comment
  collects notes in a tray that sends them as one message; until then a
  reload keeps them. A sent page this browser already showed before the
  upgrade comes from its cache, without the menu; clearing the browser's cache
  for the aegis address brings it.
  help: files#pointing-at-lines-and-comments

- **A selection in a transcript can be asked about, and rows have a menu.**
  Selecting text inside one row shows a bar: Ask quotes it into the message
  box above your draft, Ask aside does the same after `/btw`, New session
  opens the form with this session's agent, model and folder and the quote,
  and Copy copies it without a code block's language label or copy buttons.
  A right-click or long press on a reply, your message or a tool row opens a
  menu with Reply, Edit and resend, Open file, Copy and Copy link; the link
  opens the session at that row.
  help: transcript#quoting-and-row-menus

- **/feedback turns a complaint or a wish into a good aegis issue.** Type `/feedback` with a few words, or none, in any session: the agent reads the help page, asks only what it still needs, shows you a draft and files it on GitHub once you say yes, or gives you a link that opens the issue already written. Agents also offer to file when aegis itself gets something wrong.
  help: feedback

- **Agents are told what they track, and a stalled monitor wakes its owner.**
  A session's next message carries a short status block when its plan, its
  live monitors or the queue tasks it has out changed. A warning rides on the
  next message or aegis tool result when a plan has gone ten minutes of work
  untouched, or when a monitor has stalled, cannot run its check or has
  overrun its ETA; the monitor warnings wake an agent that was waiting
  instead of leaving it asleep until the timeout. Thresholds live under
  `notices:` in `.aegis.yaml`, declared by each source.
  help: monitors#a-monitor-that-stalls

- **The session panel shows the repos a session works in.** A Repos row lists
  each repository and worktree the session wrote to, with its uncommitted
  files, its unpushed commits and its open pull requests as links, or a check
  when nothing is pending. Its card adds the commits and PRs the session left
  in each repo and the other sessions working there. It follows writes within
  seconds, mid-turn.
  help: sessions#the-repos-a-session-works-in

- **Settings edits every key of `.aegis.yaml`.** Recaps and side notes,
  terminal profiles, the memory caps, the context thresholds, nudges,
  notices, the network readings, each agent's kept Claude Code tools and each
  queue's `quiet:` joined the sections it had. A blank field is left out of
  the file and shows its default. `aegis doctor` no longer warns that it does
  not read `btw:`.
  help: config#editing-it

- **Auto on a person's gate hands it to the main agent, once and for good.**
  The card's Auto button makes that gate, and every later time the same step
  asks (each map item, loop round and retry), a gate the main agent answers.
  Before, a person who told the main agent "merge them yourself" still had to
  press Continue on every card, because no agent may answer a person's gate.
  help: workflows#gates

- **The main agent hears when a person's gate opens and when it is passed.**
  It gets a `gate` message when the card opens and a `passed` one when the
  person continues, with nothing to answer, so it can tell the person their
  card waits without polling `workflow_status` from a monitor.
  help: workflows#while-it-runs

- **A loop out of rounds takes "more".** `workflow_answer` with choice
  "more" runs one round more of a loop whose `until` never passed, or `value`
  rounds more, where "retry" ran all its rounds again from the start.
  help: workflows#when-a-step-fails

- **A failed or timed-out command keeps the end of its output.** The last 50
  lines show in the failure message and as the step's `tail` in
  `workflow_status`. Before, a step past its deadline said only that it ran
  past it, and a failed one only its last line, so each failure needed a
  rerun by hand to see why.
  help: workflows#when-a-step-fails

- **The Files tree and the Alt+O picker show what each entry is.** A folder
  has its glyph, open or closed, and a file the glyph of its kind: Markdown,
  code, config, image, PDF, audio, video, archive, or plain. They are drawn in
  aegis's own line style and take the row's colour, so an ignored entry dims
  with its row.
  help: files#the-folder-tree

### Changed

- **`aegis init` proposes a cascade of every free OpenCode model, best
  first.** With OpenCode installed, the proposal is an agent `free` whose
  `models:` are the catalog's free models that can run an agent, ordered by
  the shipped ranking, unranked ones last, so a first config falls to the
  next free model when one runs out instead of stopping. Beside Claude Code
  it adds a `light` queue on `free` and `opus` stays the default; without
  it, `free` is the default and the `general` queue runs it. A paid model
  never joins the cascade; a catalog with no free model gets its best model
  alone, as before.
  Settings' Set up offer makes the same proposal.
  help: config#cascades

- **A turn that ends without turn_end is asked about within seconds.** The
  idle nudge comes two seconds after such a turn instead of ten minutes, so a
  card does not read done for ten minutes when it was not. `nudges:` in
  `.aegis.yaml` sets the wait and the plan nudge, or turns the idle one off.
  help: sessions#what-the-agent-reports

- **`workflow_answer` and `workflow_stop` reply in a few lines.** They return
  the run's status, the named step's state and what the run still waits on,
  instead of the whole run, which was 60 KB on a long run and spilled past the
  tool output limit. `workflow_status` still returns the whole run.
  help: workflows#when-a-step-fails

### Fixed

- **Read sessions on Claude Code 2.1.301 and later can call aegis's tools again.** Claude Code started refusing every MCP call in plan mode, the mode a `read` session runs in, so such a session could not end its turn, keep a plan or read help. aegis's tools now declare themselves read-only to the harness, which plan mode lets through; aegis still decides which of them a session may call, and plan mode still refuses writes. This release is tested with Claude Code 2.1.296 to 2.1.306 and OpenCode 2.0.31 to 2.1.2 (#442).

- **Untested harness versions: the panel shows the version, and the words are right.** A session running on a harness version outside the tested range names that version in its panel's harness row, in the warning colour. A start nobody was asked about no longer says "nobody was there to ask" when a person's wake, Continue or `/workflow` started it. `aegis doctor` reports a harness whose `--version` fails as a version it could not read, a warning, and still lists its models, instead of an error. A harness that could not be built at server start is logged instead of ending the startup check (#450, #454, #455, #456).

- **Chrome desktop push subscriptions can register.** Aegis now accepts Google's
  `jmt17.google.com` Web Push endpoint instead of rejecting it as unknown.

- **A queue worker continued after a restart no longer leaves its task running.** The server continued the worker before it loaded the queue tasks, so a worker that ended its turn in that window ended it with no task to complete, and the task stayed `running` (#505).

### Performance

- **Closing a session no longer reloads the archive.** Each close made every open Fleet read the archive's first page again, about 85 KB on a busy server, to add one row; the close now carries that row, and the Fleet adds it where it sorts.

- **The websocket compresses with the standard 32 KB window.** uvicorn's default websocket offered a 4 KB window, which compressed an idle browser's traffic 4 to 1; the full window does 7 to 1, about 40% fewer bytes on the wire, at about 300 KB of memory per open socket.

- **A session's card update sends only what changed.** Every update to a session re-sent its whole row, 40-odd fields, when one or two had changed, and that was about a third of what an idle browser received. The browser now asks for only the changed fields; an older browser or linked server still gets whole rows.

- **Workflow runs reach the browser as summaries.** Every browser got every run with its whole tree and story, about 50 KB a run, on every open and on every change to a node; that was 70% of what opening aegis cost. The browser now gets each run's summary, and a run whole only while one of its cards is on screen.

### Known issues

- On a slow machine, an OpenCode session's first prompt can reach the model
  without aegis's tools: OpenCode reports aegis's MCP server connected before
  it has listed its tools. The next message has them. Seen on CI runners at
  both ends of the tested range, never on the test host (#540).

## [2.12.0] - 2026-10-20

### Added

- **Each release names the harness versions it was tested with.** aegis now
  ships a min and a max version per harness. A person who starts a session on
  a version outside them is asked first (start once, always allow, cancel); a
  session an agent, queue, schedule or workflow starts runs anyway with a
  notice in its transcript; `aegis serve` and `aegis doctor` warn. Every
  message names the binary found and the command that installs a tested
  version. `harness_versions:` in `.aegis.yaml` turns each part off, and the
  OpenCode 2 check in `aegis doctor` is now this general one.
  help: sessions#an-untested-harness-version

- **Alt+O opens any file on the server, and the Files view edits it.** From
  anywhere in aegis, Alt+O lists every file under the config root, newest
  first, filtered as you type; `path:line` opens at a line. The file opens at
  its own address, `#files=<path>`, in an editor with highlighting for about
  thirty languages, and Ctrl+S saves it, keeping its line endings and
  permissions. A save checks that the file on disk is still the version it
  was based on: when a session changed it meanwhile, nothing is written and
  a banner offers the diff, the disk's version, or your buffer on purpose.
  Admins and members may write; sessions and linked servers may not, and no
  path reaches outside the root, the server's state folder or a .git
  directory. Every save is logged with its author in `fs-log.jsonl`.
- **The Files view has a folder tree.** Folders open in place from the
  config root, ignored entries hidden unless asked for; right-click or a long
  press creates, renames, deletes or copies a path, and a row dragged onto a
  folder moves there. A delete goes to a trash in the server's state with Undo
  in a toast, kept 30 days. The open file follows the disk: an untouched
  buffer takes a session's write by itself, an edited one shows the banner.
  On a phone the tree is a drawer behind ☰.
- **The Files view renders what it opens.** Markdown opens rendered, with its
  relative images; HTML runs in a sandboxed frame; images, PDF, audio and
  video open in their viewers, each text format with a Source switch to the
  editor. Any other file offers a download and, on the server's desktop, its
  own app. A path a reply names gets Open in Files in the viewer, to edit it
  at that line.
  help: files

- **`aegis map` maps a repository's code for agents.** `aegis map repo` shows
  the folders and files with each module's first doc line, `outline` a file's
  definitions, and `callers`, `callees` and `impact` every use of a
  definition, marking with `?` those matched by name only. It parses with
  tree-sitter, so it works in Python, TypeScript, Go, Rust, Java, C and the
  other languages the grammar pack has, with no language server. The first run
  in a repository indexes it in seconds; later ones re-parse only changed
  files, and every session of the user shares the index. The agent primer
  points agents at it before they grep.
  help: code-map

- **Claude Code sessions start without the Claude Code tools aegis replaces.**
  Agent, SendMessage, Workflow, the cron and wakeup tools, Monitor, TaskStop,
  PushNotification and the task-list tools are off in every session with
  aegis's tools, which saves about 5.9k input tokens per session and keeps an
  agent on queues, monitors and plan_update. An agent that needs one keeps it
  with `keep_harness_tools:` in `.aegis.yaml`.
  help: config#claude-code-tools-aegis-replaces

- **A workflow's main agent hears when its run is approved, and where it next stops.**
  Approving a run used to tell its main agent nothing, so its last message
  still asked for the approval and the person did not know what came next.
  Now the approval wakes it once with a message naming the run's next stop
  (its first gate or main step, or its end), and the agent tells the person
  the run is going, that they can still write to it to steer the run or ask
  about it, and when the run next needs anyone. The tab stays on waiting.
  help: workflows#while-it-runs

- **Fleet cards and session tabs have a menu.** A right-click, a long press
  on a touch screen, or the ContextMenu key or Shift+F10 opens it: Open, Open
  in new tab, Quiet or Unquiet, Interrupt, Continue, Stop, Hand off, Rename…
  and Close, each shown only when it applies and acting on that session, not
  the one in view. Files' tree menu and the canvas's tab and Move menus now
  open through the same module, with icons, and a right-click on a canvas tab
  offers Undock as a long press does.
  help: sessions#menus

- **`aegis map` follows a call through the receiver's type.** A call such as
  `self.queues.turn_ended()` resolved by method name only, so it pointed at
  the wrong definition, often the caller itself, and a call through a protocol
  never reached the class implementing it. The map now types a receiver from
  annotations, constructor calls, class fields, aliased imports and the
  assignments to an attribute elsewhere in the repository, and a call through
  a base method reaches every override. A call on an unknown receiver no
  longer matches module-level functions, and a call on an outside type
  matches nothing. Python, JavaScript and TypeScript; a `Spec` per language
  adds another.
  help: code-map#callers-and-impact

- **`aegis map --exclude` leaves out folders, and a cold index is twice as
  fast.** A tracked `legacy/` folder was two thirds of aegis's own index and
  joined every name match; `-x legacy` (a path or a glob, repeatable) keeps it
  out of the views without re-parsing anything. The first index parses in a
  pool of processes with tree-sitter queries instead of a walk over every
  node: on aegis's 1,370 files, measured side by side on a busy host, about
  18 s down to 7 to 13 s, and 7 s with `-x legacy`.
  help: code-map#the-index

- **`aegis map metrics`, `cycles`, `unused` and `diff` give a codebase's
  numbers.** Per function, file and folder: lines, complexity as ruff's C901
  counts it, docs, typed parameters and returns, calls on receivers of
  unknown type, and fan-in; cycles of uses between files or folders;
  definitions nothing names; and, for a branch, each changed definition with
  its sizes before and after and its users. They judge nothing: each takes
  `--json`, and a review or a CI gate is a `jq` filter over it.
  help: code-map#numbers-for-a-review

### Changed

- **One name for each step of a session's life: Sleep, Wake, Continue,
  Restart and Archive.** Stop and a park were two names for one state, and
  are now one, asleep, whose Fleet mark says why: slept, idle (a park),
  exited or server. Restart is real: it ends the process and starts a fresh
  one on the same conversation, where the panel's old Restart only sent
  "Continue" (that button is Continue now). Close is Archive everywhere.
  `/sleep`, `/restart` and `/archive` are new; `/stop` and `/close` stay as
  aliases. Quiet gets its own mark, so `zz` means asleep only.
  help: sessions#sleep-wake-restart-archive-and-reopen

- **`aegis map` comes from wayfind, a package of its own.** The code map moved
  out of aegis into [wayfind](https://github.com/apiad/wayfind), so the same
  commands run where aegis is not installed, such as a CI job (`uvx wayfind`).
  aegis depends on it and `aegis map` works as before. Its index now lives
  under `~/.cache/wayfind`, so the first command after upgrading re-indexes.
  help: code-map

### Fixed

- **A running workflow's main agent shows waiting, not a stale needs_you.**
  Approving a run left the main agent's card asking for that approval until
  the run first woke it, sometimes for hours, and between agent steps the
  card did not count the run at all, so the agent was nudged for being idle
  while it waited correctly. Now the approval answers the ask, the card says
  waiting on `workflow <run>` for every kind of step and between them, and
  the main agent gets no idle nudge while its run lives.

- **A workflow step that already finished no longer fails on its deadline.** A done step or group whose deadline passed while a later step was still running failed then, woke the main agent, and a step with retries ran its command again. A deadline now applies only to a step that is still pending or running.

- **A `session: main` step no longer waits behind another one.** A main step
  was shown as queued while any other main step of its run was open, as if it
  waited for room, though the main agent holds no slot. A one-minute step on
  one branch could sit behind a review on another branch that waited 25
  minutes on a monitor. Each main step is now delivered when it is ready, and
  with several open, `workflow_result` and `workflow_output` take `node`, the
  step they report.

- **Settings keeps a workflow import's message when the page redraws.** The
  line that says a workflow was imported, or why a file did not lint, vanished
  when Settings redrew, such as when the config changed on disk or the replace
  dialog closed. It now stays until the next import.

## [2.11.0] - 2026-10-16

### Added

- **Idle sessions can give their memory back.** A `park:` block names the harnesses whose sessions park, and after how many seconds. A session parks only when ending its harness kills nothing and nobody is looking at it; the next message, or the first keystroke in its composer, resumes it with its context. A Claude Code harness holds about 300 MB while it waits.
  help: sessions#parked-sessions

- **Workflows.** An agent can write a piece of work as a workflow: a tree in which every node says what it does. The person approves it from a card in the transcript, the server runs each step as a locked session, and the card tells what happened. It runs steps in sequence or side by side, maps a step over a list, and keeps the server under a pool of agents (`workflows: {max_agents}`), in total and per agent. Workflows now run shell commands, checks that wait on a command, an expression or a judging agent, pauses, branches and loops, with deadlines, retries, reusable blocks and named result schemas; a server restart never runs a command twice, and agents are told when to reach for a workflow. The lint refuses a `{{...}}` written inside shell quotes, where its quoting would come undone, and the card says how often each command runs: once, for each item, or each round. A failed step no longer fails the run: it waits for the main agent, which retries it, skips it, changes it or ends the run; workflows stop at gates for the main agent or the person, workers ask the main agent questions, the main agent writes notes into the story, a running workflow changes only through a diff the person approves on a card, a stopped run can be armed again keeping what ran, and a step can run in the main agent's own session. A workflow's card is a canvas item: it opens full screen, docks, moves to another window, and `workflow_arm` places it with `dock`; its header counts done, failed and open questions over a progress bar, Now says what is working and what comes next, and a map of more than six items folds. A step's `see` opens its part of the plan, steps open read-only from the card without adding a tab, and `session: <id>` runs a step in an earlier step's session. Workflows can be saved into the project with `workflow_save` and run again: a person types `/workflow <id> <text>`, the agent turns the text into args, and the run starts with no second click. `/loop` is now aegis's own, a built-in workflow that repeats a prompt until the agent says it is done, on a server timer that survives a restart. A schedule can fire a saved workflow; it is pinned to the version a person approved, and pauses for approval when the workflow changes. Settings → Workflows sets the server's pool of workflow sessions, lists the saved workflows with their steps, exports one as a YAML file and imports one through the lint. A help page of seven workflow recipes, each linted whole by a test, covers implement and review, merge on green CI after the person agrees, one agent per item, an early output, a nightly run, polling and a judge's check, and the system prompt sends agents there. The main agent hears when a person rejects its plan; an if's deadline counts while its probe runs; a folded map's story folds with it; and the lint checks a workflow's args schema.
  help: workflows

- **The network readings are back.** The Host rows of the Fleet band and of the session sidebar show whether packets leave the server and how fast a handshake takes, the address its traffic exits from with its location, and the link's speed, measured every 15 minutes while a browser watches or on a click. Each linked server shows its own. A `network:` block changes the cadences and the anchors, or turns them off.
  help: config#network-readings

- **A waiting session names the workers it waits on.** A session that ended its turn to wait on a queue task read a bare "waiting" in its panel, and `waiting · 1 queue task` in the Fleet, so it looked idle. Its card now names each worker, and the session panel lists them in a Waiting on section, a click opening the worker. Spawned child sessions show the same way.
  help: queues#while-you-wait

- **An agent can call its aegis tools from its shell.** `aegis call <tool>
  key=value ...` runs one tool as the session whose shell ran it, with the same
  permissions and result, and `aegis tools` lists them. A loop over many calls
  is one Bash call, and a result piped into `wc`, `jq` or `grep` never enters
  the agent's context: counting the words of 22 help pages cost a Sonnet
  session $0.18 to $0.33 this way, against $1.44 through the tools, which it
  read every page through and then pasted into `wc -w`.
  help: commands#tools-from-an-agent-s-shell

### Changed

- **A schedule an agent creates or edits waits for you.** It is born paused, with a card under the agent's call that shows the whole schedule and unpauses it. An agent can no longer start or fire a schedule nobody approved.
  help: schedules#an-agent-s-schedule-waits-for-you

- **`/loop` in a schedule's prompt now means aegis's built-in loop workflow.** A schedule saved earlier with a `/loop` prompt pauses at its next fire and shows the loop's steps on its card; unpausing it approves that version, and from then on it fires the workflow.
  help: schedules#fire-a-workflow

### Fixed

- A sent file or artifact on a linked server's session, or on this server's
  after visiting a linked one, no longer shows "Not Found" when you return to
  its tab. A tab kept from earlier drew its cards with the previous tab's
  server's address, so the file was asked of the wrong server (#425).

- On a weak connection a message no longer hangs in the box. A plain-text
  send with no answer within 5 seconds becomes the session's queued draft,
  the page reconnects, and the draft goes out by itself, once. Before, the box
  handed the text back after 3 seconds and asked to send it again (#429).

- Opening Help no longer moves the focus to its search box when the page list
  arrives after you already clicked something, such as Every key. The ? that
  should close the key list was typed into the search instead (#433).

## [2.10.0] - 2026-10-15

### Added

- **Terminals: a shell or a command on the server, in a tab.** Press + and
  pick a shell, or a profile from the new `terminals:` block of `.aegis.yaml`.
  It keeps running when the browser closes, a browser that opens it again
  replays what it printed, and a profile with `restart:` starts again with
  aegis. Agents get terminals in a later release.
  help: terminals

- **Quiet sessions keep background work out of the tab bar.** A session that is working or waiting can be quieted from the session panel, by an agent with `session_quiet`, or from the start with `session_spawn(quiet=true)` and `/spawn --quiet`. It loses its tab, keeps a dimmed card in the last group of the Fleet, and gets its tab back when its turn ends or someone clicks its card. Queue workers start quiet, so only a failed one shows.
  help: sessions#quiet-sessions

- **Schedules fire a prompt on a clock.** A schedule sends its prompt every
  few minutes, on a cron line or once at a set time, into a new session from
  an agent or into an open session's inbox. An optional bash check fires a
  tick only when its output changed, and hands that output to the agent. The
  overlap rule waits for a run still working, skips the tick or runs beside
  it, and a new run is archived when its last `turn_end` said done. A fire
  waits while the quota is over the schedule's own launch lines, by default
  while the weekly window is off pace. Agents get nine `schedule_*` tools
  (#390).
  help: schedules

- **A view for schedules.** The Schedules button in the top bar, or Alt+K,
  lists every schedule with its next tick, shows each one's layers and recent
  runs with the quiet ticks folded, and edits it in a form laid out as the
  same layers, with a button that tries the check before saving and a quota
  line per pool and window, or no limit (#390).
  help: schedules#the-view

- **A reply's references say what they are before a click.** A path in backticks shows a file icon, a folder icon, or a struck-out name when nothing is there; `owner/repo` and `owner/repo#n` link to GitHub unless a local path has the name; a bare URL carries its site's icon (GitHub, PyPI, arXiv, npm, or a globe) and a short label. A new read-only op, `path.stat`, answers once per reply as it nears the view.
  help: transcript#paths-in-replies

- **`/btw <question>` asks a side question without spending a turn.** It works
  in any session, while the agent is mid-turn too: aegis reads the transcript
  and answers with the agent that `btw: {agent: <name>}` names in
  `.aegis.yaml`, in one call with no tools. The answer appears as a block in
  the transcript that every browser sees and that folds with a click, and
  later side notes see the earlier ones, so a follow-up works. The agent never
  receives the question or the answer.
  help: commands

- **Any help page can become a guided tour, and a question typed in Help can go to an agent.** Every page in the Help tab has a Guided tour button that starts a guide based on that page; a tutorial page still gets its tutorial, and a tour of another page leaves the tutorial hint on offer. Typing in the Help tab's search box adds an Ask an agent row that starts a session in a new tab with the question and the page it was asked from; Enter still opens the best hit.
  help: sessions#from-the-help-tab

- **The session panel says where a session runs and whether it is a queue worker.** The handle reads `handle@server` under the title, where the server used to show only in the hover card, and a worker carries the same `worker · <queue>` badge as its Fleet card.
  help: sessions#rename-it

### Changed

- **Agents are told to prefer aegis's tools over their harness's.** The primer now says to wait with `monitor_start`, plan with `plan_update`, and send subagent-sized work to a queue instead of a harness subagent, since only aegis's versions show on the person's screen. It also asks for documents meant for the person as one self-contained HTML page sent with `file_send`.
  help: sessions#aegis-tools-first

- **The getting-started tutorial now runs from one session to a queue of workers.** It is five levels, with an artifact docked beside the transcript on the way; the old eight steps stopped before artifacts, docking and queues. Four extra tutorials cover layouts and the canvas, linked servers, the phone, and running a server for other people. A tutorial's guide opens with a welcome and what the page covers, answers questions on the way, and returns to the step it was on.
  help: getting-started

- **`turn_end` done now means the whole task is over.** Agents passed done on
  turns that only finished a step, and a done card offers an Archive button,
  so the person had to read the message to learn the work went on. The primer
  and the tool schema now say a step passes review, and `turn_end` refuses
  done while the plan has items not done.
  help: sessions#what-the-agent-reports

### Fixed

- **The new tab's message box grows with what you type.** It stayed three lines tall and scrolled from the fourth line on, with the view mostly empty around it. It now grows until the form fills the view, and only then scrolls.

- **A full disk no longer freezes sessions until a restart.** When a write failed, the task reading the agent's output died without a word: the transcript stopped where it was, the agent blocked once its output pipe filled, and only restarting `aegis serve` brought it back. Now a line that cannot be stored is logged and dropped, and the session shows new events as soon as the disk has room again.

- **A tool error with a long message no longer stalls the server.** The MCP library's log handler wrapped the message in time growing with its length squared, on the loop every session shares: a page's 4,000-character error held it for seconds on a busy host. Its log is plain text now.

- **A click on a quiet session's card opens that session.** While the session was working, the click could open the tab next to it instead: an update to the card that crossed the click left the page believing the session was still quiet.

### Performance

- **The server starts about 7 MB smaller, and a reload into a session asks for
  it sooner.** The Web Push code imported `cryptography` with the server, so
  every server carried its bindings whether or not any device had turned push
  on; it is now imported the first time a message is signed. A reload into a
  session read this device's copy of it only after the Fleet's snapshot had
  arrived, and the subscription waited for that read; the copy is now read
  while the socket connects, so the transcript is asked for about 30 ms sooner.

## [2.9.0] - 2026-10-14

### Added

- **Each session gets its own memory cap when aegis runs as a systemd service with `Delegate=yes`.** aegis runs every agent, and everything it starts, in a cgroup of its own, capped by the new `session_memory_max` key (40% of the host's RAM by default). A runaway test run then hits an out-of-memory kill inside its own session, which takes its largest process and leaves the agent, the server and every other session running. Without delegation nothing changes.
  help: config#memory-per-session

- **`aegis service install` writes the systemd unit, and `aegis doctor` checks
  an installed one.** The unit's settings (`KillMode=mixed`,
  `OOMPolicy=continue`, memory caps sized to the host, a negative
  `OOMScoreAdjust`) were copied by hand from the README, and a hand-written
  unit drifted from them with nothing reporting it. `install` asks for the
  user, port, root and memory caps with defaults from the host, takes each as
  a flag, and prints the `sudo` commands rather than running them;
  `--dry-run` prints the unit. The doctor warns on each setting a live aegis
  unit sets differently.
  help: service

### Removed

- **OpenCode 1 is no longer supported.** aegis drives the latest stable release of each harness; install OpenCode 2 with `npm install -g @opencode/cli`. `aegis doctor` reports an older `opencode` as an error that says so. Transcripts of OpenCode 1 sessions keep their stored lines but no longer render their turns.

### Fixed

- **A large request no longer logs its whole params.** `aegis serve` logged
  every call's params at info level in full, so one artifact submit near the
  64 KB cap wrote a 65 KB line; where stdout was a pipe nobody drained, that
  line could block the server on its own log. Each field is now cut at 200
  characters, with its total size.

- **Settings no longer drops a choice being typed when the config or a link changes.** A chip's typed filter is not an edit until Enter takes it, so a config change on disk or a link going on or offline in that moment redrew the form and replaced the chip: Enter then landed on a fresh one, the choice was lost and Save stayed disabled. The form now waits until the focus leaves its fields, then catches up, keeping the edit and saying the file moved if it did.

- **A Codex child that dies under a send is reported once, by its exit.** When
  `codex app-server` exited before it answered the request a send was waiting
  on, the send also failed: the transcript gained a "the message did not reach
  the agent" error on top of the exit row, the session went idle before it went
  stopped, and whoever sent the message got an error. Now the exit row is the
  only report, as it already was for OpenCode.

- **OpenCode sessions run on OpenCode 2.** OpenCode 2 moved its whole server API under `/api` and serves its web app on every other path, so aegis read an HTML page where it expected events: no OpenCode session could start ("the event stream closed") and the model picker was empty (#357). The driver now speaks OpenCode 2's API and its event stream, sets the model and system prompt on the session, and runs aegis's tools by name rather than through OpenCode's code mode.

- **A reply turning read no longer redraws its row, and the transcript no longer stops following on its own.** Being read re-sent the message and replaced its row, which dropped the pointer's hover and any text selected in it. And when the list grew between a scroll to the bottom and that scroll's event (a page's card sizing itself, a row taking its real height), the transcript read its own scroll as the reader moving away, stopped following, and new replies landed below the view. Pressing a button in the row under the "new since you left" divider also lost the click: selecting the row hid the divider and the row shrank between press and release.

- **In a host OOM, the kernel kills a runaway session before the server.**
  Every agent process aegis starts now raises its `oom_score_adj` to 500, so
  the processes it spawns inherit it; before, they shared the server's 0, and
  the kernel could kill the server and every session with it. The README
  gives the unit settings to pair with it: `OOMPolicy=continue`, `MemoryHigh`,
  `MemoryMax` and a negative `OOMScoreAdjust`.
- **Concurrent test runs on one host share a cap on browsers.** Each browser
  test takes one of N slots under `flock` first (one per GiB of available
  memory, at most one per core; `AEGIS_TEST_BROWSERS` overrides it), so
  several `pytest -n auto` runs no longer start a Chromium per worker each.

- **A refused tool call no longer stalls the server.** fastmcp logged each
  refused aegis tool call (a `no_session`, a `quota_closed`) as a rich
  traceback, and rendering it held the event loop, and every session on it,
  for about half a second. The traceback is still logged, as plain text.

- **A reload no longer moves a prompt above the answer it arrived during.** When an OpenCode or Codex session read a second prompt while the answer to the first was still streaming, the transcript showed the answer first, but a reload put the prompt above it. Both now keep the answer where it started.

- **On a phone, a help section opened from a search hit no longer lands under the "← Help" arrow.** Its offset left out the page's top padding, so the heading touched the arrow.

## [2.8.0] - 2026-10-13

### Added

- **Pages and files can stay in view beside the transcript.** Dock any page or sent file from its card, then arrange the panes in columns by dragging, or move them to a second browser window for another monitor; on a phone they become tabs. Agents dock with `dock=` on `artifact_send` and `file_send`, and read or rewrite the arrangement with `layout_read` and `layout_set`. A file sent again from the same path updates its card and its pane. Sent files and pages no longer fold away at the second fold level.
  help: transcript#the-canvas

- **The Gorgoneion moves, on the new tab, the boot screen and the Fleet band.**
  The eye looks left, right and blinks every 5 seconds, and each serpent bends
  so its tip crosses from one side of its body to the other, the six out of
  phase so the wave travels round the head. The new tab's mark grows from 30 to
  50 px, the boot screen shows it at 96 px above "Connecting…" and the sign-in
  form, and this server's Fleet band carries it at 44 px (32 px on a phone).
  With the system's reduce-motion setting on, it holds still. The favicon and
  the app icons do not change.
  help: getting-started#3-open-the-fleet

- **The sidebar counts tool calls, the cache hit rate and compactions, and a large idle session warns before its cache goes cold.** The hit rate turns red below 80% while the session is warm, which means something broke the cache. A Claude Code session over 100k tokens that has sat idle past the cache's one-hour lifetime says that its next message rewrites the whole context, about 20 times what a warm turn reads; over one week, 17 such resumes rewrote 5.9M tokens. The terminal app had both, and 2.0 had dropped them.
  help: sessions#context-and-the-cache

- **A session past 300k tokens can continue in a fresh one at a natural break.** `turn_end` tells the agent its context size, the agent passes a brief when its task is at a break, and the reply row offers "continue fresh": the same agent starts with the brief and the last turns, and the old session is archived once the new one has answered. Over one week, 10 of 530 sessions passed 300k tokens and carried 38% of all the context tokens read.
  help: handoffs#continue-in-a-fresh-session

### Fixed

- **A message sent on a bad connection locks the box, gets a verdict in 3 seconds, and never arrives twice.** On a socket that stalled without closing, Send left the text in an editable box with no sign of progress or failure, so the person pressed again, and when the connection came back every press was delivered: one transcript held the same message three times, 5 ms apart. Now the box and the button lock with a spinner until the server answers; after 3 s with no answer the box unlocks with the text and says it was not confirmed. Each message carries a nonce that `session.send` remembers, so sending it again, or a stalled socket flushing several copies at once, delivers it once.

## [2.7.0] - 2026-10-12

### Added

A member token spends the subscription only below its lines. Each token, or every
member by default, gets a policy per provider: closed, open, or a launch line and a
stop line on each quota window, edited in Settings by dragging two handles on a
gauge. Over its launch line a member's spawns are refused with the reason, its queue
tasks wait and its messages are held; at its stop line aegis interrupts its turns and
continues them when the gauge drops back under the launch line, restarts included.
A member sees its own lines on its quota gauge. An admin's agents can now spawn on a
linked server, where that server's policy for the link's token decides. (#311)
  help: tokens#quota-lines

A server holds many tokens, each a principal with a name and a role, and every
session and queue task has an owner. A member reads every session and changes only
the ones it owns; server settings, links, tokens and spawning on a linked server are
for admins. Admins manage tokens in Settings and with `aegis token add`, `list` and
`revoke`, and a link acts as the token it presents. (#311)
  help: tokens#members-and-admins

A restart of `aegis serve` continues the turns it interrupted, and sends the
messages sessions were holding, instead of leaving each one for a person to restart.
After a crash a turn continues once, and a harness the crash left running is ended
first. A turn that restarts cut twice in a row, or a harness that failed on its own,
waits for a person. (#312)
  help: sessions#when-the-server-restarts

- **Open shows a sent file or an artifact inside aegis, over the transcript.**
  It used to leave for a new browser tab, where Markdown and source arrived as
  unstyled plain text. The viewer covers the session's transcript and composer
  and leaves the tabs and the session panel usable. Markdown renders in the
  theme, source shows whole with line numbers and syntax colours, and PDFs,
  HTML, images and media fill the view. A live artifact runs there and answers
  the agent from there. Esc or the close button returns to the transcript, and
  a new tab is one click away in the viewer's bar. The card's Open, new tab,
  Open natively and Download are now compact icon buttons.
  help: transcript#files-and-the-viewer

- **A file path in an agent's reply opens the file.** Click
  `src/app.py:142` in a reply and the viewer opens that file scrolled to line
  142, with the line marked. Agents are now asked to quote files relative to
  the folder aegis serves from, so the link finds them; a path that is not
  there says where it looked, and one that names two files, in that folder
  and in the session's own, asks which to open.
  help: transcript#paths-in-replies

Toasts. Refusals and failures that were red text under the message box, and the "Nobody needs you" note, are now cards in the corner that leave on their own, stack up to three and hold while hovered. Agents get a `toast` tool that shows one line in every open browser, naming the session; while the page is hidden it also arrives as a desktop notification; a click opens its tab (#329).
  help: sessions#toasts

On a phone, a session whose agent ended its turn as done now ends its transcript
with an Archive button: one tap closes it, without opening the drawer for Close.
The session stays in the archive. The desktop layout is unchanged. (#333)
  help: sessions#stop-close-and-reopen

- **Agents can look up how to use aegis.** aegis now ships help pages, written
  for the installed version, on its sessions, monitors, queues, handoffs,
  artifacts, links, configuration and commands, with a getting-started tour.
  Every agent gets `help_search` and `help_read` to find and read them, and its
  primer tells it to search before answering how to do something in aegis or
  using a feature it has not used in the session. The pages are checked
  against the code in both directions, in CI too: a tool, command, CLI
  subcommand or config key no page names fails, and so does a page naming one
  that does not exist.
  help: writing-help-pages

- **A Help tab reads and searches the help pages in the browser.** The `?` at
  the right end of the tab bar opens it: the pages grouped as tutorials, how-to
  pages and concepts, a search box that asks the same index agents search with
  `help_search`, and each page drawn in the current theme. `/help` followed by
  words opens it with those words searched; `/help` alone still opens the
  command menu. On a phone the list and the page are two screens. The keyboard
  list that button used to open is still on the `?` key, and the tab's "Every
  key" opens it too. (#339)
  help: getting-started#8-find-the-help-pages

- **`/tutorial` starts a guide that walks you through a help page.** Run it in
  any session, press Start this tutorial on a tutorial page in the Help tab, or
  click the hint under the new tab's chips, which offers the getting-started
  tour until you take it or dismiss it. The guide runs in a new tab, reads the
  page with `help_read` and goes one step per turn, asking before anything that
  spawns agents or spends quota. `/tutorial <page>` completes the tutorial
  pages. The server remembers who has started a tutorial, so the hint is the
  same on every device.
  help: commands#slash-commands

- **`/whats-new` walks you through what changed since your last tour.** After
  an upgrade, a hint under the new tab's message box offers it until you take
  it or dismiss it, and typing it in a session does the same. It starts a guide session in a new tab whose first
  message carries the release notes you have not toured, newest last, and the
  guide opens each entry's help page to show you how to use the change. The
  changelog now ships inside the package, and every added or changed entry
  names its help page on a last `help:` line.
  help: commands#slash-commands

- **Ten themes.** Settings now offers Electric, Phosphor, Blueprint, Amphora,
  Riso, Solari, Aizome and Poster beside Ink and Logbook. Each commits to one
  idea: a lit circuit trace, a green CRT with scanlines, a drafting sheet,
  black-figure pottery, a two-ink risograph print, a departure board with
  split-flap tool names, indigo cloth stitched in white, a brutalist print.
  Electric replaces the navy theme, and a browser that saved the old name opens
  in Electric. The fonts are Latin-only OFL subsets, about 590 KB, which a
  browser fetches only for the theme in use.
  help: config#the-theme

- **aegis installs as an app and opens without a connection.** A service worker keeps the client on the device, so aegis opens with no network and a banner says the connection is down. aegis offers its own install dialog, whose bar is the real download of the client, and a new version downloads in the background and asks to reload.
  help: phone#install-it-as-an-app

- **Without a connection, aegis shows what this device last saw.** The Fleet and the twenty transcripts opened most recently are kept on the device and readable offline, marked with how long ago they were seen. With a connection, reopening aegis draws them at once and fetches only what changed.
  help: phone#without-a-connection

- **A message written without a connection waits and goes out when it returns.** It shows as queued in the transcript and survives a reload. If the session moved on while you were away, it asks before sending instead of answering a question nobody asks any more.
  help: phone#messages-written-offline

- **Push notifications reach a phone with aegis closed.** The bell subscribes this device and chooses what it hears about: a session that needs you, an error, something to read, finished work, or an agent's toast. Tapping one opens the session; a session already open in front stays quiet. Only the major browsers' push services are accepted; `AEGIS_PUSH_HOSTS` (comma-separated hosts) adds a self-hosted one.
  help: phone#push-notifications

### Changed

- **The new tab's composer looks and behaves like a session's.** Attach, mic and send sit inside the message box; the agent, harness, model, effort and permission chips sit on a line below it. On a touch screen Enter adds a line there and the button starts the session, as it already did in a session, so a mistap no longer spawns one with half a message.
  help: sessions#start-a-session

Reopen is drawn like the actions around it: an archived session's side panel shows it as a tile like Stop, Restart and Close, and the archive's rows show Read and Reopen as icon buttons instead of filled text buttons.
  help: sessions#stop-close-and-reopen

- **Tool rows show code the way an editor does.** A file an agent read opens
  as numbered, coloured lines; a Bash command is coloured; an edit shows side
  by side on a wide screen and as one compact column on a phone, with the
  changed words marked and, for Claude Code, the real line numbers. A file an
  agent wrote shows as the file. Nothing more is downloaded until you open
  the row.
  help: transcript#tool-rows

- **Replies read well on a phone, and their code is coloured.** A table no
  longer breaks words mid-word: it scrolls sideways with its first column
  pinned, and on a narrow screen each row becomes a small card. Code blocks
  show their language and are coloured in each theme's own quiet palette, as
  is code in the viewer; a phone downloads the colouring only for the
  languages it meets. Task lists show checkboxes, and your own messages are
  Markdown too. A reply no longer has a copy button of its own: each code
  block and each table has one, and a table pastes as Markdown into a chat
  and as cells into a spreadsheet. `c` still copies the selected reply.
  help: transcript#replies

The latest recap stays shown at the third fold level, where only the messages are left; older recaps still fold with the rest of the work (#327).
  help: transcript#folding

- **The archive leaves out queue workers unless you ask for them.** A worker's result already went to whoever enqueued its task, so its row was one nobody read, and on a server that runs queues they were about a quarter of the archive. A "Queue workers" chip in the archive header says how many match and shows them on a click. `archive.list` takes `workers: true` to include them and reports how many match in `workers`.
  help: sessions#stop-close-and-reopen

### Fixed

The Journal row in the session's side panel draws each entry's icon again, instead of printing its name (`prompt`, `read`) over the entry's text (#318).

`aegis doctor` reads `recap` as a known key: a valid block no longer warns, and a recap naming an undefined or non-Claude Code agent is an error on its own row (#325).

- **Notifications show on Android.** They now come from a service worker, the only way Chrome on Android shows one; before, the bell said notifications were on and none appeared. Tapping one opens its session, also when aegis was closed.

### Performance

- **This release costs some load time for what it adds.** Measured against
  2.6.0 on a quiet 4-core host, over two runs: booting with 100 sessions takes
  about 3 ms more (+40%), a cold load of a 2,325-entry transcript about 70 ms
  more (+16 to 21%), the Fleet about 90 ms more (+26 to 43%), the page's heap
  about 4 MB more and the server about 8 MB more. #345 tracks finding which
  change costs what.

## [2.6.0] - 2026-10-10

### Added

- **aegis keeps a journal of what was done, and agents and people can search it.**
  Commits, pull requests, plan items turning done and turns that changed files are
  recorded from the transcripts without anyone writing them down. Agents ask with
  `journal_search` (by day, words, a path, a session) and add decisions and
  blockers with `journal_note`; people use the Journal view (Alt+L), the sidebar's
  Journal row, or `aegis journal search` and `aegis journal rebuild` in a shell. A
  closed session's transcript now ends with a "closed" row. The Journal view has one
  search box that fuzzy-matches an entry's text, paths, kind and every name its
  session has had, the header opens it from a book icon, and the theme picker has
  moved from the header into Settings, under "This browser".

- **Attach files to a message.** Drop, paste or pick files in a session's
  message box, or in a new tab's first message. Each uploads as a chip with its progress, and when you send,
  the files land in the session's inbox and the agent reads their absolute
  paths after your text. Your message shows them as one card that pages. It
  works on sessions of a linked server. Agents cannot attach files.

- **aegis nudges an agent that drifts.** An agent whose last turn ended with
  no `turn_end` and that has sat 10 minutes with nothing to wait on is asked
  once what it is doing: done, needs you, or something else. An agent that has
  worked 15 minutes without touching a plan that still has items not done is
  told, once per plan, to update it or carry on. Both arrive as inbox rows
  headed `aegis:nudge`, never as your message. A question to you, a wait on a
  monitor or task, an interrupt and queue workers are left alone. Of 232 turns
  in the vps stores, 151 ended with no `turn_end`, and the card read each as
  done.

### Changed

- **Reply suggestions end the transcript instead of sitting on the message
  box.** Three pills grew the composer to 260 px of an 844 px phone screen for
  as long as the turn went unanswered. They now follow the last row, scroll
  away with the transcript on phone and desktop, and short ones share a line.
  A click still sends the reply and clears them.

- **Every mark in the UI is a themed SVG icon.** The transcript's gutter drew
  📖, 🔎 and 🌐 as colour emoji and the rest (✎ ⌬ ✻ ⏺ ❯ ⇄ ▤ ▣) in whatever
  font the system fell back to, so a row looked different on every machine and
  ignored the theme. The gutter, the send and interrupt buttons, the run
  carets, the file card's buttons, the version marks and the quota gauges now
  draw from the one icon sprite, in the theme's colours. A linked server still
  on an older aegis keeps its characters.
- **The new tab carries the brand.** The Gorgoneion in the theme's accent,
  then "ægis" in Source Serif 4, the same in every theme.
- **The tab title no longer starts with ● while the agent works.**

- **The transcript's navigator fits a phone.** At 390 px with touch it was
  376 × 46 px, the whole width of the screen, because every button grew to
  44 px and the label read "4 unread · message 4 of 4" over two lines. It is now
  299 × 36 px: the buttons draw at 34 px and still take a 44 px tap, and the
  label reads "4/4", accent with a dot when some are unread, the words in its
  tooltip. Two buttons are new: the next session that needs you (Alt+J, with
  a count, greyed when nobody does), and the start of the last agent message,
  where the latest button goes to its end.

### Fixed

- **`aegis init` asks again after a typo instead of crashing.** `uvx` installs
  Typer 0.27, whose prompt no longer catches a bad choice, so a mistyped answer
  to `aegis init` ended in a traceback. It now says why and asks again, and the
  lock moves to Typer 0.27.3 so the tests run what users get.

- **The Fleet's archive fits a phone.** Its six-column table made the Fleet
  507 px wide on a 390 px screen, with Reopen past the edge and the server
  filter cut to its first button. Below 760 px a row is now its title over
  handle · where · age · cost, with Reopen on the right, and the server filter
  wraps under the search box. A click on an archive row opens Read on every
  screen, as Enter on a selected row already did (#295).

- **A read or write Claude Code session can call aegis's own tools.** Claude
  Code refused every aegis tool in plan mode, which `read` maps to, and in
  acceptEdits, which `write` maps to, and on Haiku in `auto`, so those
  sessions could not end a turn with `turn_end`, keep a plan, or answer a
  nudge. aegis now lets its own tools through in every mode and decides itself
  what a read session may call: its own card (`turn_end`, `plan_update`,
  `session_rename`), reading (`session_list`, `peer_read` and the status
  tools), waiting on other sessions, and `file_send`. A read session is
  refused `monitor_start`, which runs a shell command, the artifact tools, and
  anything that acts on another session: spawn, close, handoff and enqueue.
  The same rule now holds for OpenCode and Codex, whose read sessions could
  call every aegis tool, and it follows a live `/permission` change (#305).

## [2.5.0] - 2026-10-10

### Added

- **Codex sessions.** An agent whose harness is `codex` runs `codex app-server`
  and behaves like a Claude or OpenCode session: streamed text, mid-turn prompts
  through `turn/steer`, interrupts, resume, aegis tools over MCP, subagents as
  Task rows, and model, effort and permission changes that need no restart unless the
  provider changes. The
  card prices OpenAI models at their published rates and free OpenRouter models
  at zero. A model is `provider/model`, such as `openai/gpt-6.1-sol` or
  `openrouter/nvidia/nemotron-3-super-120b-a12b:free`.

- **Messages, code blocks and tool output have a copy button.** It shows when
  the row or block is hovered or focused, and `c` copies the selected row. It
  copies the raw text: a message's Markdown, a block's code, and a tool's whole
  output, which the server reads back from the store because a row keeps only
  the last 40 lines. Copying meant drag-selecting, which in a long transcript
  also caught the neighbouring rows.

- **Ctrl+K (⌘K on a Mac) opens a command palette.** It lists the client's
  actions that apply to the view you are in, each with its keys, narrows them as
  you type, runs the chosen one with Enter and closes with Esc. The dozen-plus
  Alt shortcuts could be found only by pressing `?`. The palette, the `?` list
  and the keys now read one registry in `keys.js`, so an action added there shows
  in all three.

- **Ctrl+F finds text anywhere in the open transcript.** The browser's find saw
  only the rows mounted and laid out, and none of a closed row's output, so most
  of a long session could not be searched. With the transcript focused, Ctrl+F
  (Cmd+F on a Mac) opens a find bar that searches every entry: the text the
  page holds, and through a new `transcript.search` operation the tool output,
  arguments, diffs and thinking the page fetches only when a row opens. Matches
  are highlighted; Enter and Shift+Enter step through them, opening the folded
  run and the closed row they are in; the bar shows "n of m" and Esc closes it.
  A second Ctrl+F inside the bar is the browser's own find (#250).

- **A finished session archives from the Fleet in one click, and closing it asks nothing.** A Fleet card whose attention is `done` has an Archive button that closes the session like Close does, without opening it; no other state shows it. Close and `/close` skip the confirmation for a done session and ask exactly as before for any other.
- **A middle click on a Fleet card or a tab closes the session.** It takes the same path as Close: at once for a done session, with the confirmation for any other.

- **Agents can close sessions with `session_close`.** Closing six finished
  workers used to take a hand-written websocket call with the server's token. A
  session the agent spawned, or a worker whose task it enqueued, now closes at
  once when it is done, into the archive like the Close button. Any other close,
  including the agent's own session, is refused first with what that session is
  doing, who started it and a suggestion to ask the person, and goes through on a
  second call with the one-time token the refusal carries (valid five minutes).

### Changed

- **A finished queue worker's card fades and sinks on the Fleet.** A worker whose
  task is over kept a card identical to a live session's, so a batch of finished
  workers crowded out the sessions that still needed you. Its card is now faded and
  sorted after the live cards, and it leaves the "Needs you" group; it stays
  clickable and returns to full weight under the pointer or the selection. A failed
  task or an errored worker keeps its full-weight card, and so does any stopped
  session whose turn errored.

### Fixed

- **A closed session shows in the Fleet's archive at once.** The archive was
  read before the Close and nothing read it again, so the session appeared only
  after a reload. The client now rereads the archive when a session leaves the
  open list, wherever it was closed (#160).

- **The new-tab model chip lists every model the agent's harness can run.** It
  offered four fixed Claude aliases plus the models `.aegis.yaml` names, which
  missed most of what Claude Code lists and nothing at all for OpenCode, whose
  153 models never appeared. The chip now reads the harness's own catalog, the
  one the server validates a model change against, and type-ahead filters it.
  The agent's model stays marked as current. (#172, #241)

- **A submit from an artifact page no longer vanishes on an odd label.** `aegis.submit(data, label)` cut the label by UTF-16 units and let an empty first line through, so a label that started with a newline, or whose cut landed inside an emoji, was refused by the server and the person saw nothing happen. The page now cuts by code points, repairs lone surrogates and sends `answered` when the first line is empty.

- **A session's model no longer changes meaning after its first turn.** `session_list` and the fleet card showed the configured alias (`opus`) until the harness's first init and the resolved id (`claude-opus-5-5`) after, so two sessions from one agent looked different for no reason. `model` is now what was configured from spawn on, and `model_id` is the resolved id, null until the harness names it. The settings panel shows `opus → claude-opus-5-5`; the header chip keeps the alias and carries the id as its tooltip.

- **Linking to a server older than links says why it failed.** `aegis link add`
  against a server from before 2.4.0 printed a bare `HTTP 403`. It now says the
  far server most likely predates links and that both ends need 2.4.0 or newer,
  and the README states the requirement (#244).

- **A submit the server refuses now shows on the artifact's card.** When an agent's page sent data over 64 KB, or answered an artifact that was no longer live, the refusal only reached the page's console and Submit looked dead. The card now shows `Not sent:` and the server's reason until a submit lands, and the page script gets the same reason through `aegis.onStatus` and `<html data-refused>` to render in its own look.

- **aegis works on a phone without things covering each other.** The message
  navigator floats above the composer however tall it grows, and the transcript
  keeps room for it at its foot, so it no longer hides the reply suggestions or
  the last line. The composer opens one line tall, its text
  centred on the buttons and at 16 px so iOS does not zoom in. The monitor card
  opens as a sheet over the drawer instead of behind it. Settings has a button,
  the header's icons are their real size, a Fleet card's footer wraps whole
  items, and tabs keep their titles and scroll sideways (#280).

- **A Claude session's text streams into the transcript as it is written.**
  aegis did not pass `--include-partial-messages` to `claude`, so a reply landed
  one whole message at a time, while an OpenCode reply already streamed. Claude's
  text and thinking deltas now draw a live row that the finished block replaces,
  and, as with OpenCode, the deltas are never written to the transcript store.

## [2.4.0] - 2026-10-09

### Added

- **`aegis usage`, `aegis usage repo` and `aegis usage repos` are back.** 2.0
  dropped them with the legacy tree, so `/cost-report` ran a pinned 0.42.0 that
  cannot read aegis 2's store. They now read aegis's own transcripts, imported
  legacy sessions included, plus `~/.claude/projects` and any `--extra-root`
  (gzipped or not), with the old attribution bands, coverage check and JSON.
  Prices come from a new table copied from Anthropic's pricing page: the old one
  charged 1-hour cache writes a quarter too much and had no Opus 5.5 or Fable
  rates. OpenCode work is reported as unpriced rather than left out.

- **One aegis shows and drives another: links.** `aegis link add vps
  https://dev.example` (the token on stdin) makes this server a client of the
  far one. Its sessions appear in the Fleet under their own band, with the far
  server's host meters and quota, and in the tab bar with a server tag; they
  take prompts, interrupts and closes from here. A link that drops greys its
  band, cards and tabs and comes back on its own. The far server can never
  reach this one: the link reads replies and channel patches and nothing else.
  Both servers need this release or newer: an older far server refuses the
  link with a bare HTTP 403 (#244).

- **`aegis import-legacy` brings the sessions of aegis before 2.0 into the
  archive.** Since 2.0 the legacy state directory was moved aside and read by
  nothing, so every older conversation was out of reach; on zion that was 1,665
  logs. The command rewrites each one as an archived session that the archive
  lists and a tab reads, skips sessions with no content, and skips what it
  already imported when run again. Reopening one resumes its Claude session only
  while Claude Code still keeps it.

- **A landing page at apiad.github.io/aegis, and a README that says what aegis
  is.** Both now open with aegis as a programmable multi-agent meta-harness and
  explain its three parts: it runs the `claude` and `opencode` you already pay
  for, its agents hand work to each other across linked machines, and they
  write pages into the transcript that answer back. The landing page has one
  aegis window beside the text, synced both ways: scrolling shows each feature
  in it, and hovering or clicking a piece of the window finds its feature. The
  window is markup copied from the client's own DOM and styled by its own CSS
  (`scripts/site_css.py`, checked by `tests/test_site.py`), and it acts like the
  client where that is cheap: tabs, fold levels, the panel's cards, the layout
  picker, the theme. `site/` on main is published from Actions and replaces the
  pre-2.0 mkdocs site.

- **Dictation shows words while you talk.** Text landed only every 20 seconds,
  and the first 20 looked like nothing was happening. Now each pause puts the
  words on screen about a second later, and a final pass over every 20-to-28
  second stretch replaces them with the text that stays. Pieces with under a
  second of voice are no longer transcribed alone, which is where `Thank you.`
  came from; and a recording the browser ends on its own says so.

- **A Read, Write or Edit row can show its file.** Open the row and press *Show the file*: aegis copies the file the tool used, as it is now, and opens its card inside the row, with the preview and the Open and Download links of a sent file. The agent does not have to send it, and never sees that you looked. The card stays in the row after a reload and in the archive; pressing the button again replaces it with a fresh copy. Rows from a linked server do not offer it (#214).

- **Agents hand the person an interactive page and hear the answer.**
  `artifact_create` writes a working skeleton, the agent edits it,
  `artifact_send` runs it hidden in the browser, when one has the transcript
  open, and lands it in the transcript only when it starts (with none open it
  lands untried and the agent is told so). A click, a submit or a script error reaches the agent
  as an inbox turn; state the page keeps is read with `artifact_read`; the
  agent pushes new state or a new page with `artifact_update`. Until now an
  agent could only send a static file and ask in prose.

- **Fold a transcript down to the conversation.** The new button in the navigator above the message box, `z` in the transcript or `Alt+Z` anywhere steps through three levels. The first shows everything. The second folds each stretch of tool calls, thinking and system notes between two messages into one line that says what it holds, such as `3 tool calls · Edit ×2, Bash · 3 thoughts · 1 failed · 42s`, or names the tool it is running now. Inbox rows (monitor wakes, queue results, handoffs), sent files, pages, errors and recaps stay. The third folds everything except your messages and the agent's replies. Click a line, or press Enter on it, to open that stretch alone. The level is kept per browser and applies to every tab. Over 151 real transcripts the second level leaves 38% of the rows on screen (#223).

- **The plan says how long each item took and how much work is left.** A
  Fleet card shows a segmented bar, the count and an estimate of the work
  left (`▰▰▰▰▱▱▱▱ 4/8 · ~12m`), and the current item's time on its `now`
  row. The sidebar adds the plan's work and idle time and each item's time,
  and the spinner on the item in progress turns only while the agent works.
  Waiting on a monitor or a queue task counts as work; waiting on you is idle
  and never enters the estimate. Everything comes from timestamps aegis
  already stored; the agent reports nothing new.

- **Agents see other sessions and wait on them.** `session_list` now carries
  each session's attention and its line, what it waits on, its plan with what
  it is doing now, its model and its spend. The new `monitor_sessions` tool
  waits until a list of sessions has finished and wakes the agent `ok`, or
  `blocked` as soon as one needs you or goes quiet for two minutes without
  saying it finished, so "when the une-tools sessions finish, cut a release"
  works without polling. Only a session whose last turn called `turn_end`
  counts as finished. Its card in the sidebar reads
  "1 of 2" and lists each session (#234).

### Changed

- **`file_send` takes a list of files and shows them as one card.** The tool's `path` is now `paths`, one to twenty files, so an agent sends a flow's screenshots or a pair of PDFs in one call instead of stacking a card per file. The card pages through the set with ‹ › and an `n / N` counter, and builds each preview only when its file is shown. Every file is checked before any is copied, so a call with one bad path fails whole and leaves no copies in the state root. Transcripts recorded before keep rendering as they did (#214).

- **The icon is the Gorgoneion.** The app icon was an amber hexagon outline and the
  tab favicon a lowercase "a" on a grey tile. Neither one referred to the aegis, and
  both lost their detail in a 16 px tab. Both are now the Gorgon's head that the aegis
  carries on its breast: a solid head with the eye knocked out and six serpents. The
  dot for sessions that need you still sits on the favicon in the theme's accent.

- **The session panel is compact, collapsible and resizable.** Each section is
  one short row, and its details open in a card beside the panel on hover or
  keyboard focus, or under the row on a tap in the phone's drawer. A new Host
  row shows the session's server's CPU, RAM and disk. The plan keeps the last
  two finished steps and everything still to do, and its card holds the whole
  list. Stop, Restart and Close are one row of three equal cells with icons;
  under 230 px they keep only the icons. The panel button in the top bar, or
  Alt+B, collapses the panel on a desktop, and dragging its left edge sets the
  width between 200 and 480 px (double-click resets it to 260). This browser
  keeps both.

### Fixed

- **The archive shows every closed session, not the newest 50.** The client
  never asked for a second page, so on a server with 110 sessions 60 could not
  be reached, and the timestamp cursor skipped a session that shared its time
  with the last row of a page. The Fleet now says `Showing 50 of 120` and
  pages with Show 50 more; `archive.list` takes a cursor and returns the page,
  the total and a count per server.

- **An archived session's side panel no longer reads "undefined".** The model
  line prints the harness's label, which only a live session's card carried, so
  every archived session showed "undefined, <model>".

- **The new-tab composer's chips are type-ahead pickers, and the send button keeps its corner.** The agent, harness, model, effort, permission and theme chips were native selects: drawn in the operating system's chrome, outside the theme, and answering a keystroke by jumping to the next option starting with that letter. Each is now a chip that opens a filterable list under it: type a fragment, arrow through the matches, Enter picks, Esc keeps what was there, and the model chip takes any id typed into it. Settings draws its agent and queue cards with the same chips. An agent whose model is a full id such as `claude-fable-5-1` used to widen the row until the mic and send buttons wrapped onto a line of their own; the chips now wrap on the left and the buttons stay bottom-right (#207).

- **An OpenCode session showed Claude's quota.** The panel always drew the
  `claude` provider. The quota channel now names each provider's harness, and
  the panel shows the provider the session spends: Claude for Claude Code,
  OpenCode Go for an `opencode-go/...` model, and a note saying aegis reads no
  quota for any other model.

- **`/spawn` tells the new agent where you typed it again.** Since 2.0 a spawned agent got only the words after the agent name, with no idea which tab or conversation they referred to. Its first message now carries the last three turns of the tab you typed `/spawn` in (your words whole, the agent's prose trimmed to fit, no tool calls), how to read more of that tab with `peer_read`, and how to hand the result back with `peer_handoff`. On a linked server it gets the tail and a `handle@server` to hand off to, since it cannot read across the link. A tab with nothing said in it yet still sends the bare prompt (#231).

## [2.3.0] - 2026-10-08

### Added

- **aegis knows what you have read, on every browser.** Each agent message
  carries a mark until it has been on screen for a second; a done or review badge
  clears once you have read it, and a needs-you badge blinks only while unread.
  Opening a tab after a while shows a "new since you left" divider, and a
  navigator pill at the bottom right walks the agent messages (Alt+↑, Alt+↓) and
  jumps to the first unread (Alt+U). The page title counts the sessions that need
  you, the favicon gets a dot, and with the bell on, a session that needs you
  while the page is hidden sends a desktop notification.

- **A recap when you come back to a tab.** Opening a tab with a long unread
  stretch shows two sentences as the last row of the transcript: what the session
  was doing and what it needs from you, in the language you write in. It costs
  one cheap call on the agent named by `recap: {agent: <name>}` in `.aegis.yaml`
  (about $0.002 on Haiku), is made once per point in the transcript for every
  browser, folds to one line once you reply, and a sparkle on the navigator asks
  for a fresh one. Without `recap:` nothing is called.

- **Every session says what it needs from you.** Tabs, Fleet cards and the Fleet
  band carry a badge: working, needs you, error, review, waiting or done. Agents
  report their own plan (`plan_update`) and how their turn ended (`turn_end`),
  with up to three suggested replies that show as pills on the message box and
  send on click. Error and waiting come from what the server already knows:
  failed turns, live monitors, background tasks, queue tasks and child
  sessions. The Fleet can put the sessions that need you first, or keep your tab
  order.

- **OpenCode agents run in aegis.** An agent with `harness: opencode` and a `provider/model` spawns from the new tab and runs `opencode serve` for its session: the transcript streams as it is written, prompts and slash commands, interrupt, resume, `/model`, `/effort` and `/permission`, every aegis tool over MCP, queue work, and a card with cost, context and the title OpenCode gives it. `aegis serve --opencode` names the binary. For every session, the card reads "waiting for the model" between a prompt and the first thing the agent says, and a cost under half a cent shows four decimals instead of $0.00.

- **aegis works on a phone.** Below 760 px the tabs get their own row that scrolls sideways, ☰ opens the session's side panel as a drawer, and the Fleet band stacks. On a touch screen the reply chips, buttons and tool rows are at least 40 to 44 px tall, and Enter in the message box adds a line while ↵ sends.

- **aegis installs as an app, and a browser signs in once.** Chrome's menu offers "Add to home screen" (Android) or "Install" (desktop), named after the server. Opening the URL `aegis serve` prints, or pasting its token into the new sign-in field, sets an HttpOnly cookie that lasts a year, so an installed app opens signed in. No script on the page can read the token any more.

- **aegis creates, checks and edits `.aegis.yaml`, and follows it live.** `aegis init` writes a first config from the harnesses installed on the machine and their models, asking for each value with the proposal filled in (`--yes` takes them all). `aegis doctor` names every problem by its place in the file: a harness that is not on PATH, a model its harness does not list, an effort the model does not take, a queue on a missing agent, a key aegis does not read. A Settings page (Alt+S) edits agents, the default agent and queues, keeps the file's comments, and runs the doctor on its rows. aegis re-reads the file whenever it changes, so a queue added in an editor takes tasks without a restart, and a file that does not parse leaves the last good one in force instead of stopping every spawn.

- **Alt+J goes to the session that has waited longest for you.** Pressed again it
  cycles through the rest: sessions that asked you something, then errors, then
  reviews and finished sessions you have not read, the longest waiting first in
  each. It lands on the first unread message. The Fleet's "Needs you" group uses
  the same order instead of the tab order.

- **Dictation.** A mic button in the message box and in the new-session box, and Alt+M, turn speech into text in your browser with Cactus Whistle, a 16.9 MB model that runs as WebAssembly. Text lands in the box while you talk and is never sent on its own; pressing Enter while dictating waits for the last words and sends them too. No audio leaves the browser. The first use downloads the engine and model (17.8 MB) to the server's cache, `~/.cache/aegis/dictation` or `$AEGIS_DICTATION_DIR`, checked against pinned hashes.

### Changed

- **Interrupt is the ■ beside send, and the side panel has Restart.** The text Stop under the message box is gone. Restart sends "Continue", which also resumes a stopped session. Close now asks in aegis's own dialog.

- **A failed tool call starts closed, like every tool row.** Its red status and one-line result show on the closed row; open it for the output.

### Fixed

- **A Bash row is named by the comment its command opens with.** Claude Code
  leaves out the optional `description` field for whole sessions: in early
  October, 14 of 81 sessions sent it on none of their Bash calls, and their rows
  showed the raw command. The primer now asks agents to open every Bash command
  with a line like `# Count the open issues`, and the row takes its name from
  that line first, then from `description`, then from the command itself. A
  leading comment does not stop a `Bash(git status:*)` allow rule from matching.

- **A session waits on a child that waits.** A parent whose spawned session
  armed a monitor, enqueued a task or ran a background command showed done as
  soon as the child's turn ended. It now shows waiting until the whole chain
  below it finishes, at any depth.

- **The Fleet's quota bars keep their percentage beside them in a window under 1100 px.** A rule meant for the quota column also matched every quota bar, so each bar took a row of its own and its percentage dropped under it, cut off on the left.

### Performance

- **A transcript costs a quarter of the bytes, and a return to a tab costs only what changed.** Tool arguments, output, diffs and thinking text load when you open a row; they were 75% of a snapshot. Switching back to one of the last 8 tabs, or reconnecting after a phone slept, sends only the entries that changed since. The protocol is now version 2: reload any page left open across the upgrade.

- **Measured against 2.2.0 on one machine, two runs each.** A line of agent output costs the server about 10% more at the median (120 against 108 µs): entries now carry a revision and pass through the projection that leaves collapsed detail behind. The browser heap is about 15% larger, from keeping the last 8 tabs. Cold load of a 2,325-entry transcript, keystroke cost and Fleet load did not move beyond run-to-run noise. The per-PR CI warnings in this range sit inside that runner's noise: #192 changed one CSS selector and warned by 22 to 34%.

## [2.2.0] - 2026-10-08

### Added

- **The client can be driven from the keyboard.** Alt+. focuses the message
  box, Alt+, the transcript or the Fleet cards, Alt+[ and Alt+] step through
  Fleet and the tabs, Alt+N opens a new session. Outside a text field, j and k
  move a selected row through the transcript, J and K jump between your own
  messages, g and G go to the ends, Enter or Space opens a row's details and o
  presses its first button; in Fleet, j and k walk the cards and the archive and
  Enter opens one. 0 to 9 pick a tab, because Chrome on Linux keeps Alt+1 to 9
  for its own tabs and the page never sees them. ? lists every key.

- **Slash commands in the composer.** `/model`, `/effort` and `/permission` switch a
  running session through Claude's control requests and survive a resume; `/rename`,
  `/title`, `/stop` and `/close` act on the session; Claude's own commands, skills
  and `.claude/commands` pass through. Typing `/` or pressing Alt+/ opens a menu that
  completes names, models and effort levels. An unknown command is refused instead
  of being sent to the model as a paid prompt.

- **A monitor has an ETA again, and a card that shows everything about it.**
  Hovering a monitor in the session sidebar opens a card with its description,
  id, start, check interval and timeout, a chart of its progress readings with
  the ETA, and each of its `done`, `progress` and `fail` commands with the last
  result: exit code, verdict, and its last stderr line. The row shows the ETA
  (`66% · ~2m`) or how late it is. The ETA takes the rate since progress first
  moved, so a CI wait's setup time at 0 no longer stretches it. A check bash
  cannot run (a missing command, including one inside a pipeline) marks the row
  `check fails` in red: before, it looked exactly like a condition still
  waiting until its timeout an hour later.

### Changed

- **The new tab is a composer: type the first message, pick the agent and its
  settings, press Enter.** An agent is now a preset of harness, model, effort,
  permission and an optional `priming:` prompt, and every field but the priming
  can be changed per session. Agents get the same power as
  `mcp__aegis__session_spawn` and `mcp__aegis__agents_list`, with one limit: a
  session an agent spawns gets at most the agent's own permission. `.aegis.yaml` has
  no defaults any more: an agent missing a field, or a queue missing
  `max_parallel`, is shown with what is missing instead of being filled in.
  To upgrade, give every agent `harness: claude-code` (or `provider:`), an
  `effort` and a `permission`, and every queue a `max_parallel`.

- **Send sits inside the message box.** The button moved from the chips row to
  the box's bottom right, as `↵`, in a slot a microphone button can join. The
  model, effort and permission chips and Stop stay below the box.

- **A monitor whose progress is unknown shows a moving bar, not an empty one.**
  With no `progress` command, before its command has printed a reading, or at
  a reading of 0, the bar on the monitor's row slides instead of sitting at 0%,
  which read as stalled. With reduced motion asked for, it pulses instead.

- **`monitor_start` requires `progress`, which may be `null`.** 44 of 51
  monitors armed on zion in early October had no progress command, 33 of them
  waits on CI checks that could have been counted. Leaving the field out is now
  refused, and the field, the tool and the primer tell the agent how to measure
  progress: finished checks, jobs, files or lines over the total, or elapsed over
  expected time. A real Haiku asked to wait on a pull request's CI gave the
  monitor a progress command in 1 of 6 runs before and 8 of 8 after.

- **Agents end each Bash call on a line of counts, and that line is the row's
  verdict.** The primer now asks for a final line the command computed
  (`&& echo "$n files changed"`), chained with `&&` so a failure keeps its exit
  code. It also warns that `n=$(grep -c …) &&` stops the chain on a count of
  zero, against piping a test run without `pipefail`, and against `pkill -f`,
  which kills the call that runs it. In 124,529 legacy Bash calls,
  4,007 test runs printed failures and still showed green because of a pipe,
  and 180 `pkill -f` calls died with exit code 144.

### Fixed

- **The message box opens at its full height.** A session opened from the Fleet,
  the new-tab form or a fresh load drew its message box collapsed, because the
  box was sized while the session view was still hidden and measured 0. The view
  now shows before the box is sized.

- **A Bash row's verdict is the call's own last line again, not Claude Code's
  note.** Claude Code appends "Shell cwd was reset to …" after any call that
  changed directory and "[This command modified …]" after one that rewrote a
  file it had read. Either replaced the verdict; aegis now skips both.

- **A tool row's verdict uses the room its description leaves.** It was cut
  at 46 characters even beside a one-word description. The description and the
  verdict now share the row 30:70, and each takes what the other does not need.

### Performance

- **Typing costs the same in a long session and with many tabs open.** Each
  keystroke made the browser hit-test and repaint every transcript row, and
  every working session made it rebuild every tab four times a second. With a
  2,263-entry transcript a key cost 21 ms of main thread and now costs 6.4 ms.
  Going from 10 to 100 open tabs, with 5 working, added 4.3 ms per key and now
  adds 0.5 ms. The transcript mounts its last 200 rows and loads earlier ones as
  you scroll up. Session cards reach the browser merged, at most four times a
  second, and only the changed tab and card are redrawn.

## [2.1.0] - 2026-10-07

### Added

- **`aegis` alone opens aegis in its own window.** With no command it serves as
  `aegis serve` does and, once the port listens, opens the URL in a Chromium-family
  browser in app mode (`--app=`): no tabs, no address bar, no token in sight. Before,
  bare `aegis` failed with "Missing command" and the URL had to be pasted into a tab.
  If this root's server is already running, `aegis` opens a window on it and exits;
  a port held by anything else still fails. The browser is the desktop default when
  it is Chromium-family, else the first Chrome, Chromium, Edge or Brave on PATH, else
  the system browser; `--browser` or `AEGIS_BROWSER` overrides it. `aegis serve
  --window` does the same with serve's options.

- **`aegis serve -d` runs in the background.** `--detach` starts the server in its
  own session, so it survives the terminal and SSH hangups, and returns once the
  port listens, printing the URL with its token, the pid and the `kill` that stops
  it. Output goes to `.aegis/state/serve.log` and the pid to `.aegis/state/serve.pid`.
  Before, a remote host needed tmux, screen or a hand-rolled `setsid nohup`, which
  hid boot errors until someone read the log; now a server that dies before
  listening fails the command with the end of its log.

- **The client shows which aegis is serving it and the newest release.** The
  top bar carries the running version next to the server name, and the session
  sidebar ends with an "aegis on <host>" section: the release number with
  `✓ current` or `↑ update` against PyPI, or, for a build from git, the short
  commit with a `dev` badge, its ref and the release it is based on. A git build
  reports the last release number from its metadata, so until now two dev
  builds looked the same. The server asks PyPI at most once an hour; offline,
  the latest release reads `unknown` and nothing else changes.

- **`aegis serve --origin` runs aegis behind an HTTPS reverse proxy.** The
  websocket accepted only a loopback `Host` with an `http://` origin, so behind
  Caddy at a public name every socket closed with 4403 and the page never booted.
  `--origin https://dev.example` (repeatable) accepts sockets whose `Host` is that
  origin's host and whose `Origin` is exactly that origin; the token is still
  required, and `serve` prints the public URL next to the local one.

- **Agents can hand you files.** The new `file_send` tool copies a file into the
  server's state and puts it in the session's transcript: images, PDFs, HTML
  reports, audio and video preview inline, Markdown renders, text and CSV show
  their first 40 lines. Every file is a card with Open, Download and, when your
  browser runs on the server's own desktop, Open natively, which hands the file
  to the desktop's app for it. aegis serves it at an unguessable
  `/files/<id>/<name>` link, so it works the same from a browser on the server's
  machine and from one reaching it remotely. Until now an agent could only print
  a path. HTML, SVG and XML run sandboxed in an opaque origin, so a report's
  script cannot read the token that drives your agents.

- **The quota and host gauges are back.** The Fleet view opens with a band: this
  server's sessions by state; CPU, RAM, disk and average context; and one gauge
  per window of every subscription aegis holds credentials for (Claude's 5 hours
  and week, OpenCode Go's 5 hours, week and month). A tick on each bar marks how
  much of the window is gone, so fill past it means spending faster than the
  window refills; the projection at reset prints from 80%. The session sidebar
  gets a Quota section with Claude's two windows. Agents read the same numbers
  with `quota_read`, which never asks the vendor. Readings are shared with every
  aegis on the machine through `~/.cache/aegis/quota/`. The band costs the Fleet
  view's first paint about 14 ms (CI's benchmark, `fleet_load_ms` 66.1 → 80.5 on
  one runner): it subscribes to two more channels and draws the gauges.

## [2.0.1] - 2026-10-06

### Changed

- **State lives in `.aegis/state/`.** 2.0.0 kept it in a directory of its own
  next to the legacy tree's. `aegis serve` now refuses to start on a
  `.aegis/state/` that still holds the legacy tree's state (`daemon.lock`,
  `workspace.json`, `history_index.json`, `comms/`), and prints the one `mv`
  that moves it to `.aegis/legacy-state/`. Move your 2.0.0 state into
  `.aegis/state/` once the legacy one is out of the way.

## [2.0.0] - 2026-10-06

aegis is now a web-native workplace for coding agents. The terminal app is gone;
its code is kept under `legacy/` in the repository, and `pip install
"aegis-harness<2"` still installs it.

### Changed

- **`aegis serve` runs Claude Code sessions and serves them to browser tabs.**
  Open the URL it prints (it carries a token, kept in the state directory and
  reused across restarts). It listens on 127.0.0.1:8742 by default and reads the
  `agents:` and `queues:` maps of `.aegis.yaml`. Its state was kept apart from
  the legacy tree's `.aegis/state/` in this release (moved there in 2.0.1).

### Added

- **Sessions in tabs, with Fleet as home.** The tab bar is the server's open
  sessions, the same in every browser, in an order each browser keeps by drag
  (Alt+1 to Alt+9 switch, Alt+0 is Fleet). Fleet shows a card per session and
  the archive below it.
- **Lazy resume, Stop, Close, Reopen.** A server restart brings every session
  back stopped, and the next prompt resumes it with `claude --resume`. Stop ends a
  process and keeps the tab; Close archives a session for every browser; Reopen
  brings it back. Handles and titles rename in place.
- **A transcript built for reading.** Tool rows with one-line verdicts, failures
  opened, diff windows for edits, rendered Markdown, a prompt sent mid-turn shown
  as not read yet until Claude reads it, Esc to interrupt. Three themes: Ink,
  Logbook, Syalia.
- **aegis's tools for agents over MCP.** Each session's `claude` connects to
  `/mcp` with its own token, so no tool asks who is calling. Tools are named after
  their operation: `mcp__aegis__monitor_start`, `monitor_cancel`, `monitor_list`,
  `queue_enqueue`, `task_status`, `task_cancel`, `task_resume`, `peer_handoff`,
  `peer_read`, `session_list`, `session_rename`, `meta`.
- **An inbox.** Monitor wakes, queue results and handoffs arrive as turns headed
  `> from <kind>:<name>`; a busy session gets them together when its turn ends.
- **Monitors** poll bash conditions (`done`, `fail`, `progress`) and wake their
  owner; they show in the sidebar and survive a restart.
- **Queues** spawn worker sessions and call back with the worker's last message
  once it has nothing pending: no live monitor, no held message, no background
  task still running. A worker in the middle of a task when the server restarts is
  resumed.

### Removed

- **The TUI, the daemon, and everything only it used:** slash commands,
  workflows and their DSL, schedules, canvases, shared terminals, execution
  hosts, groups, claims, reminders, recaps, voice input, the web relay, and the
  documentation site. Dropped dependencies: textual, lovelaice, croniter,
  watchdog, ptyprocess, agent-client-protocol, jsonschema, markdown-it-py,
  pathspec, tomli-w, rich, and the `voice` extra.

## [0.42.0] - 2026-10-02

### Fixed

- **F3 and F10 show every quota window of every provider, keep the last reading when fetches fail, and poll Claude a third as often.** F3 kept only each provider's worst window, so two of five bars were on screen, and a provider whose fetches failed for five minutes (Claude's usage endpoint answering 429, say) lost its row in both F3 and F10 with no word on why. Now each window has a bar; the last good reading stays up with `(stale)` for as long as fetches fail; a provider with credentials but no reading yet prints its reason (`cc  rate limited`). Readings are cached in `~/.cache/aegis/quota/` and shared by every aegis process, so a new TUI starts from the last reading, a second TUI adopts the first one's instead of asking again, and a 429 any of them sees backs all of them off. Claude is read every three minutes instead of every minute, and a turn end may not ask sooner than one minute instead of ten seconds. A busy session at 80x40 runs one row past the F3 column and scrolls by that row.

## [0.41.0] - 2026-10-01

### Changed

- **A tool row's label uses the width its result leaves.** The result is right-aligned against the elapsed time and the label gets the rest of the row, instead of a fixed column of at most 48 cells that clipped it beside a two-character `ok` and left most of a wide row blank. A long result still wins, and the label keeps at least 16 cells.

- **Claude agents are told what their Bash row shows.** The priming now says the operator sees one row per Bash call, its last non-empty line, and asks for commands whose last line is the result and for tests, linters, builds and commits run unpiped. Measured with and without on ten fixture tasks: failing test and lint calls that reported their exit code went from 0 of 12 to 6 of 6, gates masked by a pipe or a trailing `echo` fell from 15 of 115 calls to 2 of 55, and rows that said nothing about the outcome fell from 32% to 22%. Answers and output tokens did not change.

### Fixed

- **A failed Bash row shows its verdict, not just `Exit code 1`.** Claude Code heads a failed result with that line and the row read only the first line, so 2,752 real rows in two weeks hid the summary the command printed last. The row now reads `Exit code 1 · 2 failed, 39 passed`. An oversized result that Claude Code saved to disk shows its size instead of the wrapper's closing `</persisted-output>` tag.

## [0.40.1] - 2026-10-01

### Fixed

- **Ctrl+W, leaving F10 and quitting no longer close the TUI.** The brain
  calls widget observers from its own tasks, which carry no Textual
  `active_app` or another view's, so a timer a widget armed there (the tool
  spinner, F10's redraw) died on its first tick. Removing the widget then
  re-raised that `LookupError` and the view exited. Every callback a widget
  subscribes on the brain now runs as the widget's own app.

## [0.40.0] - 2026-09-30

### Added

- **Stop and restart, on every F10 item and at the top of the F3 column.** `■`
  cuts a session's turn, exactly as `Escape` does inside its own tab; `↻` cuts
  the turn and sends it `continue`, which is `Escape` then typing the word, in
  one click. An idle session has nothing to cut, so `↻` there is only the
  message. On F10 the pair opens each item's first line rather than sitting in
  the detail beside it, so the icons stack into a column and four runaway
  agents are four clicks straight down the list: a click on an icon moves no
  selection, scrolls no detail and opens no tab. `s` and `r` do the same to the
  selected item, and a closed session's pair is greyed and inert. The F3 pair
  acts on the tab in front of you, queue workers included.

- **The `afk` and `afk_progress` built-in workflows** — an unattended coordinator
  that works a GitHub Project of prompt cards. Each issue body is a
  self-contained prompt; `afk` hands one to a queue worker, and on a later tick
  re-runs the repo's own gate itself and moves the card on what it measured
  rather than on what the worker claimed. A red gate is `Failed` whatever the
  report says, and a final message carrying no parseable `aegis-report` block is
  `Failed` too. Nothing reaches `Done` without a person: the furthest a worker
  may claim is `needs-review`.

  The board is the only state either workflow keeps — the task id lives in a
  marker on the card's pinned comment — so a crash costs one tick. Before
  starting anything the coordinator reads the live Claude subscription windows
  and starts nothing above `weekly_stop_at` or `session_stop_at`, or when the
  reading cannot be taken at all; reaping runs first either way, so a closed
  window still lets finished work land. `afk_progress` costs no agent calls and
  runs at a much tighter cadence, mirroring each worker's task list onto its
  card and flagging a plan untouched for `stall_after_s`. It writes only
  `Progress` and the comment's `Plan` section, so the two schedules never
  contend. Enable both by naming `afk` in `workflows:`. See `docs/afk.md`,
  which also lists what the design specifies and the code does not do yet —
  notification, and the `Waiting` status.

- **`WorkflowEngine.task_status()` and `WorkflowEngine.plan_state()`**, and
  `QueueManager.status()` now carries `worker_handle`. A workflow that enqueues
  with `callback=False` and returns had no way to learn what became of the task
  on a later run, which is the shape every reconciler needs.

- **`aegis_task_resume` and `aegis_task_retry`, `/queues tasks` and `/resume`, and a
  read-only `aegis queue ls|show`** — the surfaces for acting on a parked worker.
  `aegis_task_resume(task_id)` rebuilds the harness under the same session and
  tells it to continue, with the retry budget reset: an operator who looked at
  the worker and said go is new information, and charging the new run for the old
  run's failures would park it again on the first stall. `aegis_task_retry` is
  the separate, explicit door — it re-runs the original payload as a NEW task and
  closes the parked session — and resume never falls back to it, because
  re-running a half-finished worker's prompt is a second execution rather than a
  recovery. `/queues tasks [<queue>]` lists tasks with their full ids (that is
  what `/resume` takes) and `/resume <task_id>` is the same door from the TUI.
  The contents of a collection are a subverb rather than the singular noun, so
  `/queue` stays retired: it was the old name for `/queues`, and a singular noun
  listing a different collection sits beside `/queues` on every `/qu`. The CLI is
  deliberately read-only: the daemon socket is a view-attachment stream rather
  than request/response RPC, so a standalone process cannot ask a live brain to
  rebuild anything, and a `resume` subcommand could only edit the log and lie
  about a worker it never touched.
- **Standalone TUI mode can rebuild a stalled worker.** Its session-manager
  adapter grew `get`, `reconnect` and `resume_from`, without which stall-and-
  rebuild was a silent no-op there and a cold restore could only ever park.

- **`aegis usage repo <path>` and `aegis usage repos <dir>` measure what a
  repository cost to build.** Token counts priced against the model registry
  across all four transcript stores (`sessions/`, `backfill/`,
  `claude-import/` and claude-code's own `~/.claude/projects`), deduplicated
  globally, attributed to one repo by locality, and joined with classified git
  history. Both attribution rules are reported, proportional and strict, so the
  output carries its own error bar; so is transcript coverage, because git counts
  every commit a repo ever had while cost only exists from the oldest surviving
  transcript, and a repo whose work predates that floor otherwise comes out
  looking free. `aegis_repo_cost` serves the cached answer to agents with its age
  in hours. Within one aegis session log the reader picks its path once: by
  message when the messages carry token counts, by `Result` otherwise, because an
  ACP session (OpenCode, Gemini) carries `usage: null` on its messages and a
  message-only reader priced all six of this workspace's ACP sessions at zero
  without complaining. Calls are priced by their session's own provider and
  recorded model rather than by a model family, since rates are keyed by
  provider and `claude-code` has no `gemini` entry; calls whose recorded model is
  not a model at all (OpenCode writes `OpenCode`, Gemini writes nothing) are
  counted under **unpriced work** instead of being charged zero.
- **F3's SYSTEM block now answers whether the network works.** A `NET` row
  carries egress liveness with its handshake RTT, the Cloudflare colo, and an
  opt-in throughput figure; the row under it carries the exit IP. The two
  questions it exists for are the ones that decide what an agent should do
  next — on a captive network egress dies silently and the failures arrive
  later looking like bugs in whatever was being built, and a link measured at
  139 KB/s is forty times under the threshold where work stays local instead
  of going to a server.

  Three readings on three cadences, because they differ by a factor of three
  thousand in cost: a TCP handshake every 20s, a 300-byte lookup every 300s
  and whenever egress comes back, and a megabyte download only when
  `network.speed_interval` is set or you type `/net`. TCP rather than ICMP,
  because a captive portal answers `ping` and refuses the connection. A
  throughput figure is never shown without its age, and never at all when the
  transfer delivered less than it asked for.

- **A tab warns before a message would re-read a large context uncached.** After an hour idle, Claude Code's prompt cache has expired and the next message pays for the whole context again: over 30 days of real transcripts, 130 resumes of contexts above 100k tokens missed the cache and re-wrote 51.2M tokens, a median of 383k each. When you come back to such a tab, a line under the last turn says how many tokens the next message will re-read and offers `/spawn <agent> continue this task` to carry on in a fresh context. Claude Code sessions only, since only their TTL was measured.

### Changed

- **Quota bars are coloured by pace, not by level alone.** A window now also
  reports where its spend lands at reset: `percent / elapsed_fraction`, green
  under 80%, yellow from 80 to 100, red above it. The colour is the worse of
  that and the old spent-so-far verdict, so level and the vendor's own alarm can
  still escalate a comfortable projection but never relax a real one. The
  projection prints beside the percent (`45% →150% ↻ 3h30m`) once it is what
  decided the colour. Windows spend most of their life in the same colour as
  before; what changes is that a burst reads red while there is still time to
  slow down, and relaxes on its own as the window measures it.

  A five-hour window opens against a 15% floor on the elapsed fraction, because
  one turn six minutes in would otherwise project to 250% and every window would
  open red. Consequence worth knowing: red always needs more than 15% of the
  quota spent. A window with no reset time, no known span, or a stale reading
  keeps its level-only colour rather than guessing.

- **A quota countdown past a day is counted in days.** `↻ 105h34m` is now
  `↻ 4d09h`. Four cells back on every weekly gauge, which is what lets the
  projection share the tail without squeezing the bar to its three-cell floor.
- **`make check` runs the tests, and `typecheck` is advisory until its list is
  empty.** `typecheck` sat ahead of `test` and has never passed — `ty` is 0.0.29,
  was never configured here, and reports a few hundred diagnostics on working
  code — so the gate aborted at stage four every time and had never once run the
  suite, while AGENTS.md defined done as "`make check` passes". The tests now run
  first and typecheck prints its count without failing the build, the same way
  this repo already treats `rift`: warning until the list is empty, then promoted
  to blocking. `make typecheck` stays strict for driving the number down.
  Tracked in #8.
- **CI enforces the gates instead of only the tests.** It ran `pytest` and
  nothing else, so four of five gates were enforced by whoever remembered them,
  and two had silently drifted. It now runs `format-check`, `lint`, the suite and
  a non-blocking `typecheck`, each as its own named step. `lint-docs` stays
  local: `rift` is private and not on PyPI.
- **A `scheduler:` block is documented, and `voice:`'s sub-keys are no longer
  read as top-level sections.** The `rift` rule checking that every config
  section is documented extracted `raw.get(...)` across the whole loader, so
  `voice:`'s own keys counted as sections; the sub-parsers now take a `block`
  parameter and the rule sees top-level sections only. `scheduler:` itself parses
  and is read by nothing, and is now documented as accepted with no effect rather
  than looking like configuration that works.

- **The old browser client, `RemoteSessionManager` and `aegis --remote` are
  deleted.** The hand-written JS client and its aegis-aware WebSocket protocol
  are gone, along with the `--remote` TUI that spoke the same protocol and the
  twenty branches it threaded through the TUI. `aegis web` serves browsers and
  ssh serves remote terminals. `aegis web` gains `--no-autostart` for systemd,
  and serves a service worker that unregisters the retired PWA.
- **`aegis web` is a client of the daemon, and the daemon no longer serves
  the web.** `aegis web` runs as its own process: it ensures a token and a
  daemon, serves the same TUI to each browser tab through xterm.js, and
  relays each tab's frames to the daemon's unix socket unchanged. A tab
  whose daemon restarts reconnects to its view. The daemon binds no web port
  even with a `web:` block configured, so a terminal `aegis` never starts a
  web server, and `aegis web` no longer writes its port into `.aegis.yaml`.
  On a phone, a row of on-screen keys sends Esc, Tab, Ctrl and the arrows.
- **`aegis serve` is now `aegis server`.** `serve` still works and is hidden
  from `--help`.

- **An ephemeral agent whose turn ends badly is no longer destroyed.** A queue
  worker used to be closed the moment a turn ended in anything but `ready`, and
  closing is irreversible: the session left the roster, its MCP token was
  revoked, its pane was dropped, and its conversation stopped being reachable by
  any path aegis offers. A dropped SSH link to an execution host arrives as
  `Result(is_error=True)`, so a tunnel blip destroyed an hour of context. The
  worker now **stalls and rebuilds** — the harness under the session is replaced,
  the conversation resumes from the id the harness reported, and the worker is
  told it was interrupted and is still on the same task, so from inside the turn
  simply never ended. The task keeps its slot for the rebuild window and no
  longer; `max_attempts` (default 2) bounds it.

  When the attempts run out the worker is **parked** rather than closed. Parking
  is one mechanism — its `Origin.kind` leaves `EPHEMERAL_KINDS` — and it buys two
  behaviours: the ghost book stops reading the session as a departure and fading
  it, and `close_guard` starts protecting it like any other non-disposable
  session. The task goes to `recoverable`, a third status beside `completed` and
  `failed` rather than a flavour of failure, and `aegis_delegate`/`run()` report
  it as itself with the worker's handle, so a delegating caller is not told
  "failed" about work that is one call from continuing. The `max_parallel` slot is
  freed immediately, so parking never blocks the queue, and the producer's
  callback says where the conversation is and carries whatever the worker had
  already said.

  On restart, a task that was in flight replays into a resume or a park, **never
  a re-run**: a worker that got halfway may already have committed, pushed,
  deployed or sent mail. It used to be declared `failed: interrupted` while its
  tab came back from `plan_resume` with the whole conversation in it and nobody
  ever looked at it again. Parked tasks rehydrate too, and stay quiet — their
  producer was told once already.

  A parked session is a real session, and the idle reaper will not reap a daemon
  while one stands, so `recoverable_ttl_s` (default a day, `0` disables) closes
  one nobody acted on and fails its task. What that costs is a conversation, and
  it says so — a bounded, announced loss after a full day in which anyone could
  have read or resumed it, which is a different thing from the silent loss four
  seconds after a dropped link.
- **Release notes are written as fragments, one file per change.** `CHANGELOG.md`
  was the only file that conflicted on every PR: each change appended to the top
  of the same list under `## [Unreleased]`, so two agents working in parallel
  wrote adjacent lines in one hunk, and three PRs in one afternoon produced three
  conflicts while nothing else in the tree collided once. A change now drops a
  file in `changelog.d/` named `<slug>.<category>.md`, so two PRs never touch the
  same bytes, and `python -m aegis.changelog apply --version x.y.z` collates them
  into a release section at release time. The category lives in the filename,
  which also removes the second failure this file had — placing a bullet meant
  reading the whole release section, and inserting at the first matching heading
  had already produced two `### Changed` blocks under one release. An unknown
  category is refused by name rather than skipped, because a fragment nobody
  renders is an entry missing from the release notes.

- **The file picker honours `.gitignore`.** Inside a repo, `git ls-files`
  decides what the picker lists, so every `.gitignore`, `info/exclude` and the
  global excludes count exactly as git counts them. A repo inside a gitignored
  directory, such as `repos/<name>` in a workspace that ignores `repos/`, is
  indexed by its own rules. Submodules are included, and worktrees are not.
  On the Workspace the index went from 61,486 paths to 36,414, and the walk
  from 5.9 s to 1.7 s of CPU. Scratch trees under a gitignored `.playground/`
  no longer enter it, and the delete burst behind #18 came from one of those.

- **`aegis_read_peer` returns the conversation, not the command output.** The default window is 4 turns and 10k tokens instead of 12 and 24k, and each run of tool calls collapses to one `tools: Bash×3, Read` line; `tools=True` brings the calls and their results back. Over 569 real logs the median window fell from 33.5k to 8.5k characters and p90 from 95.5k to 16.2k.

- **Known issues page, starting with scroll tearing on VTE terminals.** Rows
  that duplicate for a frame while scrolling in Ptyxis or GNOME Terminal come
  from VTE not implementing synchronized output, not from aegis. The new page
  explains the cause and the workaround (a terminal with mode 2026, such as
  Ghostty), and the README no longer says every frame is atomic.

### Fixed

- **A configured built-in workflow is registered even when its module is already
  imported.** Registration is an import side effect — the module body runs
  `@workflow` — so `register_builtins` calling `import_module` on a cached module
  registered nothing and returned as if it had succeeded. The scheduler
  dispatches by name, so that left a boot able to complete with a dead registry
  and fail later at the first schedule that fired into it. A cached module is now
  reloaded, and a name still missing afterwards raises `ConfigError` at boot
  instead.
- **The `ci` workflow is green again.** Typer renders `--help` through Rich and
  forces a terminal when `GITHUB_ACTIONS` is set, so on CI — and nowhere else —
  help output carried ANSI escapes and two assertions matching a plain
  `│ server` command row failed. The test suite now sets Typer's own
  `_TYPER_FORCE_DISABLE_TERMINAL` opt-out, so `--help` assertions read the same
  on a runner as on a laptop.
- **The transcript no longer hides part of what the agent was sent.** The pane
  renders the operator's own message as Markdown, and a line that is nothing but
  an open tag starts an HTML block that Rich's Markdown renderer has no handler
  for — so a `<system-reminder>` block rendered as blank rows while the agent
  received every word of it. Every path through `render_user_block` was
  affected: typed prompts, `/spawn` openings, handoff bodies and queue payloads.
  Tag-only lines are now shown as inline code, and the gate is that every
  non-blank line of a user block appears on screen, driven through a real pane
  rather than a Rich console.
- **A pushed transcript window keeps its lines.** `/spawn`'s composed opening
  and `@peer`'s ask carried their window between `--- tail of X ---` markers,
  which is an ordinary Markdown paragraph — the pane folded every newline and
  the window rendered as one run-on line with the speaker labels glued together.
  The window now rides in a fenced block whose length adapts to any fence inside
  it.
- **A `/spawn` tail carries what was said, not just the last few tool calls.**
  `assemble` filled purely backwards from the newest event, and the newest
  events in an agent transcript are always tool calls, so the byte budget ran
  out before reaching the `user:` line that opened the turn. Measured over 71
  real `/spawn` preambles, 30 of them (42%) carried not one `user:` line, and
  raising the budget only raised the bill — at 24k it bought 1 user line against
  261 tool lines. The fill now admits by priority (the operator's words, then
  the agent's prose up to a reserved share, then tool calls, then prose again
  for what is left). Replayed over 601 real windows at the same budget, windows
  with no `user:` line fall from 415 to 25, with no window losing one it used to
  have and no growth in size. `/btw` and `@peer` share the assembler and get the
  same change.
- **An image result no longer spends a window slot on base64.** A `Read` of a
  PNG comes back as a content block carrying the whole file encoded, and
  clipping it to the per-item cap kept 200 characters of `iVBORw0KGgo…` — no
  information, a full slot. One real `/spawn` tail was three of those and
  nothing else. Such a result now renders as `[image, N chars]`.
- **A `/spawn` that arrives blind says so.** All five fall-backs in
  `_spawn_opening` returned the bare prompt with no trace, and `Origin` never
  reaches the session log, so afterwards nothing distinguished a spawn that
  carried its tail from one that did not. The confirmation line now names the
  reason, while the operator can still paste the context in themselves.

- **A rebuilt harness now actually starts.** `AgentSession.adopt` swaps the
  process under a live session, and `_run_turn` calls `start()` only while
  `_started` is False — a flag `adopt` left set from the dead process's life.
  The next turn went straight to `send()` on a driver that had never spawned
  (the claude driver asserts on `self._proc` there), so the turn died before a
  byte reached the model while `recovery.rebuild` reported success. Against a
  real `claude` killed mid-count, that arrived as a second bad turn end
  milliseconds after the first: one SIGKILL spent the whole retry budget and
  parked the task the recovery plane had just saved, and `aegis_task_resume`
  then refused it because the empty driver had no conversation id to resume
  from. Every test of the path passed, because every stub harness starts
  lazily and tolerates a `send` with no process behind it. The same flag also
  governs the manual `/reconnect` repair of a dropped remote link.
- **The F3 sidebar shows `⚡ N tok/s` again, along with four other figures it
  had been discarding.** Drawing its own CTX gauge made the CONTEXT section
  fall back to the narrowest metrics tier, which carries neither the
  generation speed nor the cached share, the reasoning share, the tool count
  or the compaction counter — so the panel that exists to spend the vertical
  axis on detail was showing less of it than the one-line status bar. It now
  reads the numbers off the metrics model instead of scavenging a rendered
  string, and puts them on two rows of their own: the per-turn measurements
  on one, the accumulating counters on the other. A narrow column sheds the
  shares and keeps the speed, which is the figure with no other surface here.

- **Six defects in the network block, found by an adversarial review of the
  whole branch.** A `/net` reading that started before an outage could overwrite
  the sample that saw it, so the sidebar went back to green on a dead link;
  `refresh` is now serialised. An exit IP that could not be re-confirmed was
  shown as current, so moving to a captive network displayed your previous
  network's address beside a green tick; it now carries its age. `interval: 0`
  was accepted and turned the poller into a hot loop issuing tens of thousands
  of handshakes a second — every cadence and budget must now be positive, and
  only `speed_interval` may be `0`, because that is its off switch. The probe
  loop was released in `action_quit` alone, leaking one per app that exited any
  other way. `speed_timeout` was an httpx per-operation timeout rather than the
  budget it promised, so a link that kept trickling was never cut off. And an
  unbracketed IPv6 anchor was silently mangled into a host that never connects,
  which read as a permanent `✗ no egress`; brackets are now required, because
  `2606:4700:4700::1111:443` is itself a valid address and the form is genuinely
  ambiguous.
- **A complete throughput sample is no longer discarded for being fast.** The
  floor meant to prevent a division by a hair also threw away any megabyte that
  arrived in under 10 ms — above roughly 800 Mbps — so the row vanished on
  exactly the links good enough for the answer to be good news.

- **The throughput probe no longer inherits the handshake's three-second
  timeout.** `network.timeout` governs a TCP handshake, where three seconds
  means a dead anchor. The 1 MB download was given the same budget, so it
  reported `unmeasured — ConnectTimeout (0 of 1000000 bytes in 3.16s)` and
  failed on precisely the slow links the reading exists to judge, while
  succeeding on the fast ones where the answer does not change any decision.
  It now has `network.speed_timeout`, default 30 seconds.

- **A spawned agent's tab keeps drawing after you first open it.** A tab that opens in the background draws the agent's first events while hidden, and the first time you looked at it the replay step reset its window to the length of the log it had read at construction, zero for a new session. Every block after that was recorded and never drawn, so the transcript stopped wherever your first look found it until you pressed Alt+End or reopened it. Events that arrived before the tab was mounted at all were dropped from the screen the same way. The first look now draws the whole history, replay and live events together, in order and once.

- **A queue worker whose monitor fires during its last turn is no longer closed with the wake inside it.** A working session buffers a delivered message until its turn ends, and the queue's close guard counted only messages held for sessions that were not bound. When a worker armed a monitor, kept working and wrote a file, the monitor tripped before the turn ended; the finalizer ran while the turn digest was diffing the repo, saw no live monitor and an empty inbox, marked the task completed with the worker's "I'll wait" line and closed the session. The inbox now counts the bound session's buffer too, so the worker is deferred until the wake has run. `aegis_close` reads the same count.

- **A tab opened with `/spawn` shows the prompt it was started with.** The brain sends that opening turn, not the pane, and the pane dropped claude's echo of it on the assumption that it had drawn the line itself, so the operator watched an agent answer a prompt they could not see. The same held for `aegis_spawn` and queue workers. The spawned tab now leads with the operator's own words, then where they came from, then the tail the agent was handed.

- **A queue worker resumed after a daemon restart keeps its tab.** `aegis_task_resume` closes the parked session and respawns its conversation under the same handle. Each view dropped the old pane and mounted the new one in two concurrent workers, and when the mount ran while the old pane was still leaving the screen it hit a duplicate widget id, took it for a detached view and gave up: the worker ran with no tab anywhere. Mounts and drops for a handle now take turns, and a drop only removes the pane of the session it was for. A pane mounted over a session already mid-turn also reads `working` from the start instead of `idle`.

- **A daemon with an armed schedule no longer reaps itself as idle.** The idle reaper looked only at attached views and live sessions, so a daemon whose whole job is firing schedules exited after `AEGIS_IDLE_TIMEOUT` and its schedules stopped without a word: the AFK coordinator logged `daemon idle for 1800s; exiting` and never moved another card. It now also asks the scheduler, so an enabled schedule, including one pushed at runtime, keeps the daemon up, and a daemon with no schedules still cleans itself up.

### Performance

- **Benchmarked against 0.39.0 on zion** (`bench/history/zion/0.40.0.json`).
  The daemon boots 32 to 39% faster and the first frame arrives 29 to 49%
  sooner across the streaming scenarios (first frame 4.07 s to 2.70 s in
  `claude-blocks`), and a render tick's median fell about 35%.

  `two-clients` reads as a regression and is not a like-for-like one: the
  second client's median marker latency went from 60 ms to 98 ms and the median
  tick from 4.2 ms to 9.8 ms. In 0.39.0 that second client left 93 to 95% of the
  markers undrawn (`latency.markers_undrawn_b_pct`, in three separate runs), so
  its latency was measured on the few it did draw and the daemon rendered for
  one view. In 0.40.0 it draws all of them and the daemon renders for both
  views. That matches the frozen-tab fix above (#16), though no run isolated
  that commit.

  Other rows regressed and are not explained: `idle` compose p95 2.2 to 3.4 ms,
  `typing` loop lag max 28 to 43 ms, `resize` settle max 698 to 982 ms. The
  baseline has one repeat and was recorded on a busy host, so the comparison
  cannot tell them from noise; a same-day run of `idle` on both versions showed
  no regression.
- **A burst of deleted files no longer pins the daemon's CPU.** The file
  picker's index removed paths with a linear scan while holding the GIL: 3.6 ms
  per delete or rename on a 61k-path Workspace, even for a `.pyc` or a
  `.git/index.lock` that was never indexed. When an agent built and deleted a
  root filesystem inside the Workspace, the daemon spent more than 20 minutes
  draining the events, and every view and MCP call slowed down with it. Removal
  is now a binary search, and events under ignored paths are dropped before any
  stat. Replaying a 30k-file create-and-delete burst went from 52 s of CPU to
  7 s.

- **The file index starts when first used and stops watching when idle.**
  Every view used to walk the whole cwd at mount and keep a watchdog observer
  on it for the life of the daemon: 100,953 inotify watches on the Workspace,
  and about 11% of a core of event processing with 12 agents working, whether
  or not anyone opened the picker. The index is now built by the first
  Ctrl+O, file browser tab, or Ctrl+click or Alt+click on a path. The
  observer stops after 10 minutes without one of those, and the next query
  answers from the stale index while a re-walk refreshes it.

## [0.39.0] - 2026-09-23

### Changed

- **The `F3` sidebar draws its fractions as bars.** Context, quota, loop,
  plan progress, queue saturation and the three host meters are gauges now,
  sharing the renderer the `F10` fleet band already used — so the two
  dashboards read as one program rather than two. Section headings are rules
  and no longer cost a blank row each, and `PLAN` shows a window around the
  current task rather than every task: a twenty-task plan used to push
  `QUEUES`, `MONITORS`, `REPOS` and `SYSTEM` off the bottom of the column
  entirely. Measured on one busy session at three widths, the column went
  from 48-50 rows to 32-35 — a 40-row terminal gives it 37, so it used to
  overflow and scroll and now it fits.
- **Quota shows the window closest to exhaustion, one per provider**, rather
  than every window. Five bar windows across two providers is what a real
  session has, and a row each cost four rows the column does not have. The
  binding window is the one that decides which rail you can launch on; the
  rest are one `/usage` away.
- **Monitor bars draw `█` rather than `▓`**, in the collapsed strip as well
  as the sidebar, so every bar in aegis is drawn the same way.

### Fixed

- The sidebar's `now` recap line wrapped flush left, so its continuation
  read as a separate row of the section. It hangs under its label now.

### Performance

- The redesign costs no rendering time. `bench/history/zion/0.39.0.json`
  shows `render.tick_ms.max` and `startup.daemon_boot_ms` up against the
  0.38.0 baseline, but that baseline was recorded on a quiet machine and
  this one was not (`host.load_per_core.max` 0.14 against 1.20). Measured
  the controlled way instead — 0.38.0 from PyPI and this tree, same
  machine, minutes apart — the resize scenario's worst tick went 329 ms to
  182 ms and daemon boot 4,685 ms to 2,585 ms, with `sidebar.settle_ms.p50`
  unchanged at 698 ms.

## [0.38.0] - 2026-09-21

### Changed

- **Your own message renders as a panel.** It was one tinted line whose
  band stopped where the text stopped, while the recap — which is not the
  conversation — got a panel and full Markdown. Now it takes the recap's
  proportions with its own edge and colours, and its body is Markdown:
  fenced blocks, lists and backticks render.

- **One row per tool call, and the row shows the result.** The transcript
  gives a tool call a single line: which call it was, a verdict digest
  (`3629 passed`, `+12 −3`, `no matches`, `501 lines`), and the elapsed
  time in a right-hand column. The label carries no input — not the Bash
  command, not the string an edit replaced, not the directory a grep
  searched — and it is what gives way when the row runs out of width, so
  the result is never the thing that gets clipped. Verdicts start at the
  same cell on every row. While a call is in flight its **icon pulses**
  and the middle column stays clear; the icon settles and the result lands
  there the moment it returns. Clicking it
  opens the full input and full output in a scrollable window — `c` copies
  the output, `f` hands it to a file tab, `n` and `p` step through the
  turn's calls. This replaces the folded result line, the six-row diff
  preview and the inline argument expansion, which between them cost up to
  a dozen rows per call and showed the first 100 characters of the output,
  which is where a read shows its imports and a command shows its progress
  bar. A tool call replayed from an earlier session is now clickable too;
  it never was.

- **The recap says what is being solved, not which files changed.** One
  format for the end-of-turn recap, the `now` line and `/recap`: the task,
  the outcome in at most 20 words, and what comes next, written at the level
  of intent and never as a list of files, commits, ids or counts. The
  previous task is handed back so it stays stable. `/recap` reads the last
  eight turns instead of the whole conversation.

### Added

- **`aegis doctor --dedupe` drops the duplicate records a second writer
  left behind.** Transcripts written while a pane held a second log writer
  hold each event twice or three times, and replay draws them that many
  times. Content alone cannot tell a copy from a repeat — `SystemInit`
  reappears on every resume and `ContextUpdate` repeats by design, and over
  a corpus of 817 logs a content-only match flagged 375 repeats, 224 of them
  legitimate. What identifies the accident is that one `_fire_event` call
  drove every writer, so the copies are adjacent and share an instant. The
  rewrite is atomic and keeps the original.

- **The input box drafts your next message.** When a turn ends on a
  proposal waiting for a go-ahead, the reply you would most likely type
  appears as dim text in the empty box; `Tab` accepts it, any other key
  replaces it. Nothing enters the box until you press `Tab`. It rides the
  end-of-turn recap as a fifth field, so it costs no extra call and follows
  `recap:` in `.aegis.yaml`. The prompt was calibrated against 40 real turn
  boundaries: it stays quiet on most turns, because after a turn that
  reports finished work you usually start something new.


- **Each turn says whether it needs you.** The end-of-turn recap classifies
  the turn as needs you, error, review, waiting or done. The model proposes
  the category; an error result, a queue or workflow worker, and a live
  monitor, queue callback or spawned session decide over it. Tabs lead with
  the category's mark until you open them (`?` blinks), the recap block names
  it, and anything but done is drawn even when the turn changed no file. The
  category survives a restart.
- **`F10` shows every session at once, and `aegis dash` keeps it open on a
  second monitor.** A band of bars on top (CPU, RAM, disk, average context,
  and every quota window with its reset time) with counters by turn
  attention; a list of sessions whose items keep `did` and `now` whole; and
  the selected session in full on the right: now, did, live monitors with
  their ETA, context, plan and turn gauges, the plan's tasks, recent tool
  calls and spend. Working sessions pulse, errors and critical quotas
  blink, and a monitor without progress sweeps. Arrows move the detail,
  Enter or a second click opens the tab, and `1`-`9` jump to a tab number.
  Left alone for two minutes it rotates the detail to whatever changed,
  needs-you first, at most one switch every 20 s. A queue, workflow or group
  worker says who made it and who gets the answer, and stays on screen for
  60 s after it closes. After a restart the list is rebuilt from each
  session's log. `aegis dash` takes `attach`'s `--view` and `--cwd`.

  The `now` line is a one-shot call of about $0.007-0.015 on haiku, made
  only for working sessions a client has on screen: the active tab while
  F3 is open (where it also shows), every session while F10 is open. The
  first comes after a turn has run 60 s, then at most one every 120 s;
  the `fleet:` block in `.aegis.yaml` changes both, or turns the line off
  with `recap: off`. See `docs/usage.md`.

- **`aegis bench` measures what reaches the terminal, and runs with every
  release.** It drives a real `aegis serve` and a real client in a pty, with
  fake `claude` and `lovelaice-acp` agents replaying recorded or synthetic
  sessions, and reports marker-to-bytes latency, frame tick time with its
  layout, compose and display split, event-loop stalls, GC pauses, CPU and
  memory, per scenario and per repeat. `compare` gives per-metric verdicts
  and exits 1 on a regression, `history` tables saved releases,
  `--target X.Y.Z` measures an older release from PyPI, `--profile` records
  a py-spy profile, and `selftest` proves the rig sees an injected 40 ms
  regression. Production code knows nothing about it: the probe loads
  through a `python -c` launcher.

  The first runs found four aegis behaviours, none fixed here. A cold
  attach leaves focus on the tab bar. Ctrl+T in a daemon view opens the new
  tab in the background. ACP replies render only when the turn ends. A
  second attached view stops drawing a live stream. See
  `know-how/benchmarking.md`.

- **`aegis bench run -s fleet` opens F10 in a fresh daemon.** It runs
  `many-tabs`' seven Claude-shaped streams, presses F10 inside the window,
  and fails unless the pty client drew the band and a card headed
  `N handle` for every tab, and, after `2`, the tab bar with tab 2 in
  reverse video and tab 3 not. Not in the default set. Its first runs
  showed the grid repainting the whole terminal at up to 60 frames/s; the
  fix is under Fixed. With it, on zion at 120x40, three repeats, host
  65-94% busy: 2.0 frames/s of 10.7 KB, 21 KB/s, with the grid open, where
  `many-tabs` with the stream visible draws 18.8 frames/s of 9.6 KB. Frame
  tick p50/p95 3.5/31.2 ms against 4.2/46.3 ms; daemon CPU 0.39 s/s against
  0.83. The grid hides every transcript, so `fleet` has no marker latency.

  A bench world no longer polls the operator's quota accounts. It
  inherited `HOME`, so the TUI read the real Claude and OpenCode
  credentials; the world now sets `CLAUDE_CREDS` and `OPENCODE_AUTH` to
  files that do not exist.

- **The `REPOS` section now says how many lines the session wrote, not just
  how many files are dirty.** `~n` answers *how much is uncommitted right
  now* and goes to zero on every commit — so a session that commits as it
  goes has always read as though nothing happened there. Rows now carry
  `+412 -88` alongside it: lines added and deleted since this session first
  touched the repo, **spanning commits**.

  The anchor is a baseline captured once, on the first write, and never
  re-captured — the `HEAD` sha plus the dirt that was already there, which
  is subtracted back out so a checkout someone else left dirty does not read
  as this session's doing. Untracked files are counted by hand, because
  `git diff` cannot see them and a session of brand-new files is exactly the
  case the section exists for; anything binary or over 1 MB counts zero.

  Costs two more git calls per repo per 5s tick, in the same off-thread
  refresh (76 ms for `Workspace`, 26 ms for `repos/aegis`), each degrading
  to zero rather than taking the row down. On a narrow column the churn
  outlives `~n ↑n`: those describe a moment, this describes the session.

### Fixed

- **`Ctrl+T` opens its tab in front, ready to type in.** The new tab
  mounted behind the current one in every daemon view, so the next thing
  typed went to the tab you were already in. Two routes mount a pane and
  they race: the spawn that asked for the tab, and the brain's session
  observer, which never asks for the foreground and wins. The spawn's
  request is now honoured on a pane another route already mounted.

- **A queue worker's card names the session that gets its answer.** A task
  enqueued locally with `aegis_enqueue` showed no `→` target on its F10
  card, because the card read the field only a remote peer's task fills.
  It now names the session that enqueued it, and a task a remote peer
  sent still names that peer.

- **The F10 band counts a session waiting on a local queue task as
  `waiting`.** A session that enqueued work with a callback and ended its
  turn to wait was counted as `ready`, because the check matched a field
  only a remote peer's task carries. It now counts as waiting while its
  task is pending or running.

- **Closing a session stops its turn recap.** A recap started when a turn
  ended kept running its one-shot call after the session closed, still
  billing, and then delivered its line to a pane that was gone. `close()`
  now cancels it.

- **One-shot generation calls no longer pay for reasoning or for the
  project directory.** On the Claude driver, the turn recap, `/btw`,
  session titles and the fleet's `now` line now run with
  `MAX_THINKING_TOKENS=0`, and every one-shot call, the loop judge
  included, runs from an empty directory. The loop judge keeps the CLI's
  thinking default on purpose: it decides whether an instruction is
  satisfied, the one call where reasoning may earn its cost, and it has not
  been measured on and off. Thinking took a recap-shaped call from 4.7 s and
  103 output tokens to 27.1 s and 2,508, and its latency swung 8.7-30.4 s
  run to run.
  Launching from the Workspace root read 11,445 input tokens for $0.0287,
  against 4,902 for $0.0162 from an empty directory, and $0.0073 on the
  next call once that prefix is cached.

- **A cancelled recap or loop-judge call no longer keeps billing.**
  Cancelling a one-shot generation left its `claude -p` process running to
  completion, paid for and unread, because `asyncio.CancelledError` slipped
  past the driver's `except Exception`. A turn recap superseded by a newer
  one, or a mid-turn recap whose turn ended, hit this every time. The
  driver now kills the process and reaps it before the cancel propagates.

- **`recap: false` and `loop_judge: false` in `.aegis.yaml` now take effect.**
  They were parsed and then ignored: every session hard-coded both to on, so
  setting either to `false` changed nothing. A session now reads `recap`,
  `loop_judge` and the `fleet:` block from its config root when it needs
  them, so an edit applies on the next turn without a restart. A config that
  fails to load falls back to the defaults and logs one warning.

- **A queue worker that renames itself reports back again.** The queue kept
  its workers under the handle it minted, and `rename_handle` never told it,
  so a worker that followed the briefing and renamed itself finished its turn
  and nothing happened: no callback to the producer, no close, and its
  `max_parallel` slot stayed taken until restart. A producer that renamed
  with a task in flight had its callback sent to the old name. The rename
  now carries both ends of every task.

- **F10's fleet grid no longer repaints the whole terminal 57 times a
  second.** With seven sessions streaming behind it, the pty client got 50-60
  frames/s of 14.7 KB, 730-890 KB/s; now it gets 2.0 frames/s of 10.7 KB,
  21 KB/s (`aegis bench run -s fleet`, three repeats each, host 31-94%
  busy). Daemon CPU fell from 0.74 to 0.39 s/s. The cause was Textual
  8.2.6, not the grid, whose own redraws were 2 a second throughout. A
  screen under a pushed screen stays live, forwards its dirty regions up
  and marks itself for a full repaint, which it runs on its next idle and
  forwards again, so a busy covered screen repainted itself and the top
  screen on every update tick. `AegisApp` now keeps no screen live under
  an opaque top screen, which every pushed screen is here. This applies to
  every modal: the screen under a picker or the queue dashboard now waits
  and catches up when it is uncovered. `many-tabs`, with no screen pushed,
  is within noise: 16.3 → 18.8 frames/s, marker p95 355 → 286 ms, both
  runs 69-89% busy.

- **Agents could not see tabs opened with `/spawn`, `/fork`, Ctrl+R or a
  restart.** Only Ctrl+N had been moved onto the brain when the daemon
  arrived. The other ways a view opens a tab built the session inside the
  view, so its harness got no MCP token and the brain never listed it:
  `aegis_list_sessions` came back empty, and `read_peer`, `handoff`,
  `rename` and `/loop` answered "unknown session" for tabs on screen. Every
  one of them now creates the session on the brain, and a bridged view that
  tries to build its own raises. Tabs opened before this fix stay invisible
  until the daemon restarts on it.

- **A monitor an agent armed never appeared in the TUI.** Under the daemon,
  every attached view built its own queues, monitors, reminders, inbox,
  canvas, terminals, groups and claims beside the brain's. Agents reach the
  brain's through MCP and the screen rendered the view's, so
  `aegis_monitor` answered ok and the strip stayed empty; the queue chips
  and dashboard had the same blindness. A view now adopts the brain's planes
  and refuses to open over a brain that lacks one, and closing a tab in a
  view no longer unbinds the brain's session from its inbox.
  `src/aegis/core/planes.py` lists which planes a view adopts, and a test
  fails when a new `attach_*` lands on `SessionManager` without being
  listed.

- **Clients starting aegis at the same moment could leave several daemons
  on one root.** `ensure_daemon` checked the socket and then spawned with
  nothing atomic in between, and each new daemon deleted the previous one's
  socket on its way up, leaving that one running with its agents and ports
  but unreachable. On 2026-09-13 that was four daemons in eighty seconds.
  A daemon now holds an flock on `.aegis/state/daemon.lock` for its whole
  life. A second `aegis serve` for the same root says "a daemon is already
  running" and exits before it binds a port or touches the socket, and a
  client waits for a daemon that holds the lock instead of spawning beside
  it. The kernel releases the lock when a daemon dies, SIGKILL included, so
  a crash never leaves a file to delete by hand.

## [0.37.0] - 2026-08-27

### Fixed

- **`/spawn` could mint a handle another pane was still holding, and the app
  died with `DuplicateIds`.** `ConversationPane` keys its Textual DOM id on
  the handle it was *born* with, and Textual ids are immutable — so a
  renamed pane goes on occupying its birth name in the DOM for its whole
  life, while all five mint sites scored candidates against "the handles
  sessions carry right now", a set that name had just left. `generate_name`
  prefers unused adjectives and laureates, which is why it only bit on a
  long-lived aegis with several renamed tabs: *sometimes*.

  The same shape bit the headless planes more quietly. Monitors, reminders,
  claims, MCP tokens and history rows are keyed by handle, so a recycled
  name silently inherited a dead session's wakes.

  `HandleRegistry` is now the single authority: every handle bound in this
  process is remembered, and never handed to a different session. Ownership
  is tracked by birth handle, so a session that renamed away can still
  rename *back* into one of its own former names while everyone else is
  refused. Wired through `AegisApp._spawn`, `_SessionManagerAdapter.spawn`
  and `.fork`, `SessionManager._sync_spawn` and the queue's worker factory,
  plus the three paths that bind an externally-chosen handle — workspace
  restore, `Ctrl+R` reopen and remote pane hydration — which now skip or
  refuse a collision instead of mounting a second pane on one DOM id.

### Added

- **An aegis log, separate from the session transcripts.** Per-session
  JSONL records what each *agent* said; nothing recorded what aegis itself
  did. So when the TUI died, the only account was a Rich traceback printed
  as Textual tore the terminal down — on the alternate screen, after the app
  had stopped. A crash that leaves no artifact can only be re-witnessed.

  `.aegis/state/aegis.log` now carries it: plain text, rotated at 5 MB,
  flushed on every crash write so the record is on disk *before* the process
  gets to exit. Four doors are wired — `sys.excepthook`, `threading.
  excepthook`, the asyncio loop handler, and `AegisApp._handle_exception`,
  which fires while the app is still up. Stdlib `aegis.*` loggers (the
  scheduler's `logger.exception` calls among them) land there too instead of
  going nowhere.

  Each crash carries the pane roster beside the traceback — which tabs were
  up, what each answers to, and which handles are retired but still holding
  a DOM id — because that is what a bare `DuplicateIds` does not tell you.
  Exceptions carried as a *payload* rather than a cause are unwrapped, since
  every pane mount runs in a worker and `WorkerFailed`'s own traceback names
  nothing.

  Read it with `aegis logs` (`--crashes` for banners and their tracebacks,
  `-f` to follow, `--path` for the file).

## [0.36.0] - 2026-08-27

### Added

- **Keyboard navigation of the transcript.** Reading back over a turn was a
  mouse-only gesture: the transcript is not focusable, and `Up`/`Down` in the
  input are sent-message recall. `Alt+↑` / `Alt+↓` now scroll one line, and
  `Ctrl+↑` / `Ctrl+↓` hop to the start of the previous / next message — one
  press from the tail parks the beginning of the last agent message on the
  first visible row, which is the case the keys exist for. `Alt+End` returns
  to the live tail and re-sticks the pane so a running turn is followed again.

  App-level and `priority=True`, so the focused input never sees them; both
  modifier families are unbound in Textual's `TextArea`. Walking off the top
  of the mounted window scrolls to row 0, the same trigger mouse scroll-up
  uses to page older blocks in; walking off the bottom hands over to
  `jump_to_end`.

- **The loop judge decides whether a `/loop` continues — from facts, not
  the agent's self-report.** A loop used to carry a coda on every
  iteration asking the agent to call `aegis_loop_stop` when satisfied.
  That is the agent grading its own homework from inside the tunnel it
  has been in for N turns, and on 2026-07-30 it cost a whole night of
  autonomy: a loop reaped at iteration 1 of 20 with the model-manager UI,
  the download/load API and the docs unbuilt.

  Now an external judge reads what the turn actually *did* — commits,
  files written, plan movement — plus a window of the conversation, and
  returns `continue`, `done` or `stuck`. `aegis_loop_stop` keeps its
  identity gating but becomes **advisory**: the agent states a claim and
  the judge is free to reject it. The operator's `/loop stop` stays
  authoritative; only the agent is second-guessed.

  Two properties worth knowing. The failure mode is **continue** — the
  iteration cap bounds runaway, and a failed API call must never silently
  end a night of work. And the instruction is still delivered **verbatim**,
  with the judge's addendum appended rather than substituted: a
  judge-authored replacement is the ideal vector for reading a looping
  instruction more narrowly each iteration, which is the failure the burn
  is an instance of.

  `stuck` is the new verdict the facts made possible. A loop that spins —
  turns that read as productive while nothing lands — used to burn to its
  cap; nothing in a transcript distinguishes that from progress.

  Replayed against a real model, the burn scenario now answers:
  *"Backend wiring is done, but the UI for loading/unloading models has
  not been built or connected; operator cannot yet use the feature as
  specified."*

- **A one-line recap after any turn that moved the substrate**, plus
  `/recap` for a building / done / remaining block about the whole
  session. The automatic line is detached and cancellable — a measured
  ~7s one-shot cannot be allowed to stall every turn boundary — and a new
  turn drops an in-flight recap rather than rendering it late against a
  transcript that has moved on.

  It gates on **substrate movement, not turn count**. Claude Code gates
  on turn count and `anthropics/claude-code#56346` reports the
  predictable result: in a conversation of questions and reads, 10+
  identical recaps accumulate. Ten identical recaps here would require
  ten turns that each changed something and each changed it the same way.

  The recap never enters the agent's context: like a `/btw` side note it
  lands in the pane's history and is never appended to the session log —
  which also stops recaps compounding into summaries of their own
  summaries.

- **`/btw` sees what the session did, not only what it said.** Side notes
  now carry the same turn-facts block, so "did that commit land?" is
  answerable. Previously it was answerable only from whatever `git` calls
  survived the window's 500-char item clip.

- **Per-session MCP identity — `from_handle` becomes a transport fact.** The
  aegis MCP server is co-resident and shared, so it had no way to tell which
  agent was calling: each agent is told its handle in the primer and passes it
  back *by convention*, and nothing checked it. Tolerable while every consumer
  was observational; not tolerable once `aegis_claim` and `aegis_close` gate
  on it.

  aegis now mints an opaque **session token per harness spawn**, rides it on
  the MCP config it already writes for both driver families, and resolves it
  server-side at the middleware choke point. Two consumers: the comms ledger's
  `from` — which closes the attribution hole for every tool that takes no
  `from_handle` at all (`aegis_list_sessions`, `aegis_claims`,
  `aegis_canvas_list`, `aegis_meta`, the `aegis_config_*` family), recorded
  unattributed since the ledger shipped — and a `verified_handle` on
  `aegis_claim` / `aegis_release` / `aegis_close` / `aegis_loop_stop`.

  **v1 resolves and records, and never refuses**: a caller with no token
  keeps exactly today's behaviour. A rename re-points the token rather than
  reissuing it (the process did not restart); close revokes, and a reconnect
  mints afresh.

  Three traps, each silent rather than loud, are pinned by tests. The header
  must not be `Authorization` — FastMCP strips it, and the result is
  indistinguishable from the unattributed state the feature exists to remove.
  ACP headers are a list of `{name, value}`, not a mapping. And the SSH
  launcher's MCP-config placeholder is now matched by **shape** rather than
  by equality with a rebuilt config string: under the old comparison, baking
  anything extra into the blob meant no substitution and **no MCP plane at
  all on remote hosts, with no error** — mutation-verified, and the 36
  pre-existing launcher tests stay green under the broken version.

- Config: `recap:` and `loop_judge:`, both defaulting on. Both bill to
  `text_generation:`, which is worth setting — an unset knob bills one-shots
  at the session's own model (measured $0.32–$0.46 per call on Opus against
  $0.045 on haiku).

### Performance

- **One-shot generation no longer loads the project's `CLAUDE.md`, skills
  and plugins** — ~15k tokens a generation call cannot use, since it is
  handed its window explicitly. `--setting-sources ""` cuts the prefix
  **21,445 → 6,926 input tokens**, verified against the real CLI, and the
  cut applies to `/btw` and generated session titles as much as to the new
  generators.

  Two measurements behind it worth recording. The window is *not* the
  cost — cutting it 4.5× saved 26%, while varying only the working
  directory moved the total from 6,319 to 20,611 tokens. And the prompt
  cache warms only on an **identical** prompt: five recap-shaped calls
  with differing tails showed `cache_read: 0` every time, so a per-turn
  feature never amortizes and the cold price is the steady state. The
  `$0.0044` figure previously recorded in `_oneshot_argv`'s docstring was
  a warm price; it is now corrected.

### Fixed

- **The file browser's filter box drew nothing you typed.** `#fb-filter`
  forced `height: 1` while keeping Textual's default `border: tall`, which
  collapsed the `Input`'s content region to zero rows. Filtering *worked* —
  the value was there and the list narrowed — but the text was invisible, so
  the box read as broken. Drops the border for horizontal padding, matching
  the house style already used in the agent picker and session history.

## [0.35.0] - 2026-08-26

### Added

- **`Ctrl+O` opens a file browser, not a modal picker.** The old picker was
  filename-first: it wanted you to know what you were looking for, dismissed
  itself the moment you did, and left nothing behind. The most common reason
  to open a file here is *see whatever the agent just touched*, which is a
  question about recency, not about names.

  So `Ctrl+O` now opens a **FileBrowserTab** — an ordinary tab, so several
  coexist and none of them steal the screen. It lists files newest-first
  (`FileIndexer` grew an mtime layer and a `paths_by_mtime()` accessor) with a
  relative age against each row, and a filter that narrows *without* re-sorting,
  because alphabetical order is the thing the tab exists to avoid. A
  `DirectoryTree` sidebar rides on `F3` alongside every other sidebar in the
  app, and selecting from it opens straight into the file.

  Picking a file turns the same tab into the editor rather than spawning
  another one — it mounts a real `FileTab`, so it is the editor you already
  know (`e` edit, `Ctrl+S` save, `p` Markdown preview, `Ctrl+X` external) and
  stays that editor as `FileTab` evolves. `b` or `Escape` goes back to the
  list, with the cursor on the file you were just reading; the 2-second
  refresh holds it there rather than walking it back to the top under you.
  The list is capped at 200 rows and says how many it dropped, since a silent
  cap reads as a complete listing.

  The old `FilePickerModal` is untouched and still serves the `Ctrl+click`
  backtick-token path, which is genuinely filename-first.

### Fixed

- **Escape reaches file tabs at all.** `AegisApp` binds `escape` at
  `priority=True`, and a priority app binding is checked *before* the focused
  widget — so `FileTab.key_escape` never ran inside the app. Leaving edit
  mode, leaving Markdown preview, and answering the discard prompt were all
  documented, all unit-tested, and all dead in the product; the only escape
  anyone got was the app's own interrupt. Tabs that own escape now implement
  an `escape_handled()` rung that `action_interrupt` calls above the pane
  ladder, and return `False` when they want nothing so the rungs below still
  run. An editing editor claims the key before the browser does, so leaving
  edit mode no longer risks abandoning the file being edited.

## [0.34.0] - 2026-08-12

### Added

- **The status bar shows every subscription's quota, not just Claude's.**
  OpenCode Go joins Claude, reading its rolling / weekly / monthly windows from
  `opencode.ai/zen/go/v1/usage`. Both render at once —
  `⧗ cc 5h 26% · wk 64% │ oc 5h 0% · wk 0% · mo 14%` — collapsing under width
  pressure first to bare numbers and finally to one figure per provider: the
  window closest to exhaustion, which is the number that decides whether a
  launch is worth it.

  The segment is no longer gated on having an agent of that kind open. Quota is
  an account property, and the question it answers — *which rail should I start
  this on?* — has to be answerable before the agent that would spend it exists.
  Remote sessions count too: an agent on the daemon host spends the same
  account, so the local reading is the right one rather than a wrong one. What
  gates a provider now is credentials, and holding none is not treated as a
  failure — a provider you have no account for drops out silently instead of
  reporting "no credentials" at you forever. A token that is present and
  *rejected* still reports, because that one is your problem to fix.

  Adding a vendor is now a module and a registry entry. `QuotaProvider` carries
  the credentials reader, the fetch, and the windows that vendor wants on the
  bar, so nothing in the poller, the renderer or the app knows a window called
  `weekly_all` or `monthly` exists.

  `aegis usage quota` reports the same from a shell, without opening anything.
  `/usage quota` reports every provider, and its headline summarises *all* of
  their windows rather than the pair the bar has room for — Claude reports a
  third window (`weekly_scoped` on this account) that never reaches the status
  bar and can still be the binding constraint.

- **The input locks while the mic is open, and says so.** A one-row strip
  above the input shows `● Recording  0:04 — ctrl+g to stop` and then
  `⠋ Transcribing  0:02`, with the key it is actually bound to rather than a
  hardcoded one. Typing and submitting are refused for the whole span.

  This was losing text. The input's contents were captured when recording
  *started* and reassigned when the transcript landed, so anything typed in
  between — during the recording *or* during the decode, which had no
  indicator at all — was silently overwritten. The transcript now appends to
  whatever is in the box at the moment it arrives, so a future hole in the
  lock degrades to "both survive, in order" rather than "your text vanishes".

  Pressing the voice key again during the decode is ignored. It used to start
  a fresh recording, because the session handle is already cleared by then,
  and the in-flight decode would have cleared the new recording's state.

- **An agent is now told when you rename it.** It could not see the change
  before — no message announced it, and its system prompt still carried the
  handle it was born with — so it went on passing a dead name as
  `from_handle`, addressing monitors and queue callbacks to a session that
  did not exist. The notice rides the next turn rather than starting one, so
  renaming an idle agent still costs nothing, and it lands before the agent
  acts rather than after.

  Operator renames only. An agent that renames itself already has the return
  value, and a *peer* rename is indistinguishable from a self-rename until
  `from_handle` becomes a transport fact (`TASKS.md:245`) — faking the
  attribution would be worse than the honest gap.

  The notice travels the wire too: `RemoteManager` forwards `by` over RPC,
  because the far side owns the session and so the far side has to raise it.

### Fixed

- **A session no longer thinks forever after its turn ends.** Claude puts
  things on the wire between turns that belong to no turn: `commands_changed`
  when skills reload, a bare re-`init`, `hook_started`, `task_updated`,
  `task_notification`. aegis asked only whether the harness queue was
  non-empty, so the idle watcher promoted one of those lone notices into an
  unsolicited turn — and the drain then parked forever on a read waiting for
  a `Result` that was never coming. The session sat in `working`, rendering
  as an agent thinking with no event ever arriving, until someone noticed and
  pressed `Esc`.

  The predicate now asks the question it meant to ask: **is a turn waiting to
  be drained**, not is the queue non-empty. Only events that can occur inside
  a turn — assistant text and thinking, tool use and results, plan updates,
  the `Result` itself — promise a `Result`, and only those promote. Telemetry
  that merely rides along with a turn (`thinking_tokens`, `compact_boundary`)
  is deliberately excluded: it cannot start a turn on its own, and the real
  turn's events arrive right behind it. The end-of-stream sentinel still
  promotes, so a dead harness surfaces as `error` rather than going quietly
  idle on a subprocess that no longer exists.

  Nothing is dropped. Out-of-band notices stay queued and drain with the next
  turn, where they render as nothing — which is what they rendered as before.

  Found in `plush-pearl`'s log: a turn ended cleanly at 13:06:55, a
  `commands_changed` landed 67 seconds later, and the session never moved
  again. Eleven sessions in the on-disk history end on exactly that shape —
  a tail of pure system notices after the final `Result`. Regression tests in
  `tests/test_claude_idle_promotion.py` drive the real `ClaudeSession` queue
  on purpose: the fake in `test_core_session.py` drains its list and returns,
  so it cannot block, and could never have caught this.

- **A rename no longer strands the session's monitors and reminders.**
  `SessionManager.rename_handle` migrated the inbox and the lock claims and
  stopped there, even though it owns the monitor and reminder planes too
  (`attach_monitor_manager` / `attach_reminder_service`). `AegisApp` migrates
  all of them, so the two rename paths disagreed and only one of them left
  you stranded.

  Both planes key their records by the handle that armed them, and that key
  is what the wake is delivered to. A monitor left under the old name is not
  merely invisible in a UI scoped by `for_handle` — it keeps watching, and
  when its condition trips it delivers to a handle no session answers to, so
  the agent waits forever on a callback that already went somewhere else.

  Caught live: a session renamed mid-run kept its monitor under the old
  handle, and `aegis_monitors(from_handle=<new>)` came back empty while the
  monitor was still watching under `<old>`.

- **A monitor now refuses a handle it could never wake.** `start_monitor`
  already refuses a *condition* that can never trip — "checked here, not only
  at the MCP surface, so no caller can route around it". The handle is the
  same defect one field over, and it was not checked at all: `_fire` delivers
  to `from_handle`, so a stale one meant the monitor polled for its whole
  timeout, tripped, delivered into the void, and the agent waited forever on
  a callback that had already gone nowhere.

  This is not an exotic mistake. **An agent is never told when the operator
  renames it** — no message announces it, and its system prompt still carries
  the handle it was born with — so it goes on passing the name it remembers.
  Caught exactly that way on 2026-08-12: a session renamed at 13:22:14 armed
  monitors at 13:27:31 and 13:31:54 under the handle it no longer had. Both
  armed happily and watched for minutes in silence.

  The refusal names the live handles and points at `aegis_list_sessions`, so
  a renamed agent can find itself instead of guessing. Inert when the session
  manager cannot answer (no manager, or an empty session list — a stub or a
  boot-time race), so it bites in production without vetoing the suite.

## [0.33.0] - 2026-08-11

### Added

- **The `F3` side dashboard — the pane's whole right-hand column, instead of
  four strips fighting for one row.** Press `F3` (or type `/tasks`) and a
  full-height sidebar carries `SESSION`, `CONTEXT`, `PLAN`, `QUEUES`,
  `MONITORS`, `REPOS` and `SYSTEM`; the main column becomes transcript and
  input. Press it again and the pane is exactly what it was.

  The status bar had run out of room. Eight segments compete for one line,
  and each new thing worth watching — a plan, a queue depth, a monitor's
  progress — arrived as another collapsed strip above the input, each doing
  its own truncation. The column's vertical axis is free, which is the whole
  argument for it: sections are ordered by **volatility**, highest first,
  because the panel scrolls and what you see without scrolling should be what
  moves. An empty section renders nothing at all, not a heading over a blank.

  **`F3` toggles a mode, and the mode is app-wide.** One flag fans out to
  every pane, and a tab opened later comes up in the mode rather than
  collapsed beside its siblings — which is what makes a fan-out readable,
  since the point is comparing agents. It shipped per-pane and that was
  wrong: switching tabs changed the layout under you.

  Every row is fitted to the column, top tier down, at 26 / 33 / 40 / 60
  cells — one invariant in `tests/test_sidebar_render.py` pins it, because
  the body is a `Static` in a `VerticalScroll` and an over-long row does not
  clip, it wraps and pushes everything below it off the panel.

- **The sidebar's `SYSTEM` block now says when and where.** Under the
  CPU/RAM/disk meters it carries three more rows: the date, time, zone and
  locale; the directory this aegis is rooted at (`CWD ~/Workspace/repos/aegis`
  — home collapsed to `~`, narrowing from the head, since in a path you
  already live in the prefix is the part you can reconstruct); and the build
  actually running (`aegis 0.32.0+b78cb3d`, off `version.BUILD`, which
  latches at import for exactly this reason — under an editable checkout
  "what am I running" and "what is on disk" diverge the moment a commit
  lands beneath a live TUI).

  Sidebar-only: a one-row status bar has no space for four more segments,
  and the column's vertical axis is free — which is what the panel is for.
  Ordered by volatility like every other section, one level down: the
  meters move every tick, the clock every minute, the last two never. The
  repaint rides the existing app tick (`set_system` already fires every
  second and lands on `_refresh_sidebar`), so the clock stays current
  without a timer of its own.

- **`/spawn <agent> <prompt>` now carries where you were standing.** Typed
  from a live pane, the new agent's opening turn gets the same three things
  `@peer` sends: provenance of *place* ("the operator started you from tab
  `alpha` (opus)"), a bounded tail of that pane's transcript, and a pointer
  to `aegis_read_peer("alpha")` for the rest. So `/spawn opus please verify
  this test` now means something — the new agent can see which test, and go
  read the conversation if the tail is not enough.

  It closes the last row of the context-carrying table. `aegis_handoff`
  carries nothing and you retype it; `@peer` carries a bounded slice to an
  idle peer; `/fork` carries the entire conversation for about a dollar;
  `/spawn` carried nothing at all, which is why a fresh agent's first four
  turns went to grepping for a referent that was one log read away.

  One thing inverts on purpose. `@peer` tells its target *not* to start long
  work — it is spending someone else's idle turn. A spawn is the opposite:
  paying for a new agent is exactly buying one that goes and does the thing,
  so the composed body says do the work, and offers `aegis_handoff` back to
  the source as the way home.

  The tail is assembled at the **teaser** budget (2k tokens), not
  `read_peer`'s own 24k default. Measured on a real 410KB transcript, the
  wide budget turned a 3-turn window into 95,346 characters of preamble in
  front of the three words the operator typed — and the turn bound does not
  save you, because one long in-flight turn is a single turn. `read_peer`
  grew `budget_tokens` / `item_chars` on both bridges for this, pinned by
  `test_read_peer_takes_the_same_window_knobs_on_both_bridges`.

  The preamble rides on the tail: a pane whose first input is the `/spawn`
  itself, a damaged log, or a bridge without `read_peer` all fall back to
  the bare prompt, because provenance pointing at a transcript nobody can
  read buys the new agent a failed tool call and a paragraph of confusion.
  `aegis_spawn` over MCP is unchanged — an agent calling it is told to write
  a self-contained payload and has the context to do so. Spec:
  `docs/superpowers/specs/2026-08-10-aegis-spawn-with-provenance-design.md`.

- **`REPOS` in the `F3` sidebar — which repos the agents are writing to,
  on what branch, and whether more than one is in there.** aegis runs many
  agents over one checkout and nothing on screen said where they were
  standing; two agents in one repo is the collision `src/aegis/locks/`
  exists to prevent, and you found out at `git diff`, hours later.

  ```
  REPOS                              2
  ● aegis        main ~6 ↑6  calm-hopper
  ● Workspace    main ~2
  ```

  `●` is you, `·` is peers only, amber is more than one live writer. `~n`
  is uncommitted files — how you spot the seven an agent left behind in a
  repo it stopped working in an hour ago — and `↑n` is unpushed commits,
  which is the "a VPS job clones `origin` and silently gets the old tree"
  failure made visible. A detached `HEAD` or a rebase in flight replaces
  the branch, in the error colour.

  **Membership is writes only.** A repo enters when an agent runs `Write` /
  `Edit` / `NotebookEdit` (ACP is recognised by tool *kind*, since every
  harness on that seam picks its own titles) and stays for the life of that
  session. Reads do not promote — otherwise every repo an agent merely
  grepped shows up and the section stops meaning *work is happening here*.
  Bash is missed on purpose: guessing write targets out of a shell command
  is the heuristic the mandatory-claims spec already declined to dress up
  as complete, and a row that appeared because something misread a `>`
  inside a quoted string would make the whole section untrusted.

  One `git status --porcelain=v2 --branch` per repo returns branch,
  upstream, ahead/behind and the dirty list together. It runs off the UI
  thread behind a 5s TTL, **only while the sidebar is open**, and a paint
  never waits on it: a new row shows its branch immediately from
  `.git/HEAD` (one file read) and fills in counts on the next tick. Repos
  on a remote host are listed and never probed — the same path names a
  different tree there, so `git status` locally would be a silently wrong
  answer rather than an error.

  TUI only; the web client renders no `REPOS`, the same debt the sidebar
  itself and the live task list already owe.

- **A compaction counter, `✂n`, beside the context gauge.** When the harness
  drops older context to keep going, that is the single most consequential
  thing that can happen to a long session and nothing on screen said it had.
  Claude Code reports it exactly — a `system` / `compact_boundary` event
  carrying `trigger`, `pre_tokens` and `post_tokens`, which aegis now parses
  into a typed event — so the counter is a count, not an inference. Yellow at
  one, red at two or more, and each boundary re-baselines the gauge to the
  post-compaction size, without which `ctx` would sit at ~100% for the rest
  of the turn.

  There is deliberately **no heuristic fallback for ACP harnesses**. The
  obvious one — a large drop in reported context — was tried and measured
  against the local corpus: it fires 1,272 times against 17 real
  compactions, ~1.3% precision, and no online variant beat 12%. Nearly half
  its detections are subagent context switches and 98% recover inside the
  same turn. So on a harness with no protocol signal the counter stays
  absent, which is the honest reading.

- **A monitor now tells an agent what else it is watching.** A monitor
  outlives the process it watches: kill that process — a PID sweep, a
  superseding run — and the monitor keeps polling for a marker nothing will
  ever write, then wakes the agent with a stale verdict or times out much
  later. Nothing said so, and the one tool that would show it,
  `aegis_monitors()`, is a call an agent has no reason to make.

  So the roster goes where the agent is already looking. `aegis_monitor`
  returns `also_watching`, every monitor callback appends a *"Still watching
  (N)"* block, and both print full ids with percent beside elapsed — that
  pair is what exposes an orphan, since a monitor frozen at 60% for nineteen
  minutes is plainly watching a corpse. `aegis_monitors()` also takes an
  optional `from_handle`, because unscoped it lists every peer's monitors
  with nothing marking ownership, and that is the state the roster now sends
  agents to inspect.

  **`aegis_monitor_cancel` says what it killed.** `{ok: true, state:
  "cancelled"}` asked the agent to take on faith that it hit the monitor it
  meant, and ULIDs differ in a handful of characters. The result now names
  the description of what died and hands back the remaining roster, counted
  — cancelling is when an agent is pruning, which makes it the best of the
  three moments to show the rest of the pile. Neither path sends an inbox
  wake: the agent just made that decision and does not need reminding of it.

  Paid for on 2026-08-10: a session killed a chained pytest by PID, which
  also killed the shell waiting to write the marker file. Its monitor sat at
  60% forever, the agent armed two more, was woken by one of them and never
  noticed — Alex had to point at it twice from outside. Either touch point
  alone would have caught it.

- **A call into the aegis layer now looks like one.** Every `aegis_*` tool
  renders with a glyph from the layer's own family, in the layer's own
  colour, on a line that names the counterpart — `⇄ weary-turing · "the
  render is yours"`, `⊙ exclusive · src/aegis/mcp/ · 3 paths`. Before this,
  all 72 of them fell through `describe_tool`'s unknown-tool branch and
  rendered as *the first stringy argument, truncated* — for a handoff, the
  caller's own handle, which says nothing about the call. Nineteen glyphs
  name semantic acts rather than tools; read-the-room calls (`list_sessions`,
  `claims`, every `config_*`) share one pale `∘` so polling never wears the
  conversation's weight. A coverage test over `server.list_tools()` fails
  the build if a newly-added tool has no descriptor.
- **`aegis comms list`** reads back who talked to whom. A FastMCP
  `on_call_tool` middleware appends one envelope per call — `from`, typed
  `to`, family, verb, thread, outcome, duration — to a daily JSONL under
  `.aegis/state/comms/`. `thread` adopts the substrate's own ids
  (`task_id`, `monitor_id`, `claim_id`, …), so an `enqueue` and the callback
  that lands in another agent's inbox minutes later share one. Filter with
  `--handle` (matches either end), `--thread`, `--family`, `--since`.

### Changed

- **`F3` is one mode for the whole app, not a per-tab widget.** The
  dashboard sidebar shipped scoped to the active pane, which meant
  switching tabs changed the layout under you and every new tab landed
  collapsed beside its open siblings. `F3`, `/tasks` and the pane's own
  toggle now flip a single app-level flag that fans out to every pane,
  and a pane mounted later adopts it.

### Fixed

- **The context gauge measured the wrong thing, and read over 100% on most
  agentic turns.** `ctx` is meant to answer "how full is the model's window",
  but it was fed the turn's *accumulated* true input — and an agentic turn is
  many round trips, so the figure grew with every tool call. Replayed over
  the 381 local session logs (6,871 turns), **4,256 of them — 61.9% — render
  above 100% today**, the worst at **92,956%** across 1,138 sub-turns. The
  gauge now takes the **peak single sub-turn**, which is the quantity that
  actually has to fit in the window: replaying the shipped code over the same
  corpus leaves **1 turn in 7,042 above 100%**, and reintroducing the
  one-line bug takes it back to 4,271. Cumulative accounting (cost, session
  input) is unaffected — it was never the same number.

  ACP sessions get a real window too: `context_size` off the harness's own
  context update overrides the bundled model registry, which is what closes
  the last outlying turn.

- **Every `Ctrl+Q` printed a `LookupError` crash dump, and the tab roster
  silently stopped being saved.** The debounce timer behind the roster write
  is armed from `AppBridge` methods that run in MCP handler tasks
  (`aegis_title`, `aegis_rename`, spawn, close) — and a Textual `Timer`
  copies the context that armed it, then reads `active_app` on its first
  tick. There is none in a handler task, so the timer died immediately and
  nothing retrieved the exception until shutdown awaited the dead task.

  The dump at quit was the visible half. The invisible half is worse: the
  flush never ran, so the timer handle stayed set, so every later debounced
  roster write for the rest of the session was dropped on the early return —
  and a crash then lost the tab roster entirely, since only the synchronous
  write in `action_quit` survived. Fixed by arming the timer inside the app's
  context, verified by hand on a fresh instance (agent calls `aegis_title`,
  then `Ctrl+Q` → rc=0, no traceback) and not only in the suite.

- **The sidebar no longer crashes the app when the context fills up.** The
  `ctx N (P%)` gauge and the `✂N` compaction counter colour themselves once
  the window is half full, and they wrote that colour as Textual's
  theme-variable markup (`[$warning]…[/$warning]`). The status bar is a
  Textual `Static` and reads it; the F3 sidebar parses the *same strings*
  with `rich.text.Text`, and Rich does not accept `[$warning]` as an opening
  tag while it does accept `[/$warning]` as a closing one — so it raised
  `MarkupError` and took the TUI down. Nothing carried a tag below 50%,
  which is why this only ever fired on a long session. `render_tiers` now
  takes the palette, the way `sysmeter` and the strips already do, and
  writes a palette hex closed by the bare `[/]` — the one dialect both
  parsers accept. A caller with no palette gets no markup at all, which
  also fixes the web client showing a literal `[$warning]✂1[/$warning]`
  where the segment should be (it sets the string as `textContent`).

- **A queue callback carries the worker's last *message*, not its last
  chunk.** Assistant text arrives as a token stream — one message is many
  events, which is the entire reason `render.coalesce_chunks` exists — and
  the queue captured "the last `AssistantText`" by overwriting on each one.
  So a worker that signed off with *"Fixed the deadlock in storage.py;
  suite is green."* reported back to its producer as **`"green."`**. Short
  single-chunk replies came through intact, which is why this survived: the
  bug is invisible exactly until the worker has something substantial to
  say. Chunks now accumulate by `message_id`, with the same run rule
  `coalesce_chunks` uses — adjacent events with equal ids are one message
  (equal includes both `None`, the pre-slice-2 claude case), and any other
  event ends the run, without which an id-less driver would concatenate the
  worker's whole monologue.

  The same capture also folded in **subagent narration**. `capture_next_reply`
  states the rule — "a peer that runs a `Task` must not fold its subagent's
  commentary into the answer the operator reads" — and the queue was the one
  capture path in the codebase that never applied it, so a worker that
  dispatched a `Task` could report its subagent's chatter back to the
  producer as its own answer. Events carrying a `parent_tool_use_id` are now
  skipped (skipped, not treated as an intervening event — ending the run
  there would truncate the worker's own message whenever a subagent spoke
  mid-stream), which also keeps the queue dashboard's tail in the worker's
  own voice.

- **A queue callback carries what the worker actually said.** The task
  result *is* the worker's final assistant text — that is the contract
  `aegis_enqueue` sells ("phrase the payload so the worker's natural final
  answer is the thing you want back"). Two paths that end a worker threw
  it away:

  - **`cancel()`** sent the producer the literal string `"cancelled"`. A
    worker that had done twenty minutes of work and said so was reduced to
    one word, and the producer had no way to know anything had happened.
    The body now leads with the outcome and carries the last message under
    it, and the text is recorded as the task's `result` so
    `aegis_task_status` shows it too.
  - **`_mark_interrupted()`** (boot replay after a crash) sent only the
    restart notice. The `deferred` record now persists the worker's last
    text — the one point at which a *live* worker's words reach disk — so
    a worker that was waiting when the process died still reports back.

  A worker that ends having emitted no assistant text at all (tool calls
  only) used to produce an **empty** callback body, which in an inbox is
  indistinguishable from a message that failed to render. It now says what
  happened. Nothing invents a quote for a worker that said nothing: each
  path passes its own honest note for the empty case ("never dispatched",
  "the worker had not said anything yet", "nothing of the worker survived
  the restart").

- **A queue worker that armed a waker no longer dies at its turn
  boundary.** Ending a turn is how an agent *waits* — the monitor briefing
  says so outright ("returns `{monitor_id}` immediately; END YOUR TURN") —
  but `QueueManager._finalize` read any turn boundary as completion:
  marked the task `completed`, sent the producer a callback, and closed the
  session.

  Paid for on 2026-08-10 in `repos/ainbox`. A worker took the warden
  write-lock-deadlock task, did the work, armed a monitor on the test
  suite, said *"Waiting on the warden suite — I'll report when it lands"*
  and ended its turn. It was closed on the spot. The monitor's wake had
  nowhere to land, so the suite result was never read; the producer's
  callback was that sentence, which is a promise and not a result; the task
  read `completed`; and the actual work — a `beaver-db` pin bump, a
  `Storage.health` probe, a `/healthz` route and its integration test — sat
  **uncommitted in a shared checkout** that Alex and other agents were
  writing to.

  `_finalize` now asks whether the worker is still waiting on something
  before finalizing anything. If it is, the task stays in flight, no
  callback is sent, the session stays alive, and a `deferred` record goes
  in the queue log. The waker fires, the worker takes its reporting turn,
  and *that* boundary finalizes normally.

  Deferring conditions are exactly the **self-terminating** ones — live
  monitors (they have timeouts), pending reminders (they have fire times),
  unconsumed inbox messages (they resolve at the next turn boundary), an
  armed loop. Held **file claims deliberately do not defer**: a claim is
  released only by the agent holding it, so a worker that forgot would pin
  a `max_parallel` slot until the process died. `aegis_close` is right to
  refuse on one — a human is asking and can go look — and the substrate is
  right not to.

  The conditions are not a second copy: the fact-gathering that
  `aegis_close` did inline moved to `close_guard.gather_facts`, and both
  callers now read the same planes. `still_working_reasons` is the
  substrate's half of `refuse_reasons`, with the ownership questions
  dropped because nobody is asking permission.

## [0.32.0] - 2026-08-07

### Added

- **Session titles — a label beside the handle, so ten tabs stop reading
  `lucid-knuth`.** A session now carries a `title` saying what it is
  *doing*, distinct from the handle, which stays what it always was:
  identity — `from_handle` on every MCP call, the inbox routing key, half
  the log id. Conflating the two was the actual bug behind the old
  "rename yourself once your purpose settles" workaround.
  **A session titles itself.** When its first turn finishes, aegis makes
  one cheap structured call to summarize what you asked for and titles the
  session with the result — once per session, not per turn, because a
  label that churns is worse than one that doesn't. Point the existing
  `text_generation:` key at a small profile to keep it off your main
  model's bill. Generation is best-effort by contract: a bad day at the
  endpoint leaves the session untitled and cannot disturb the turn.
  Set one by hand with **`/title <text>`**; bare **`/title`** regenerates
  from where the conversation is *now* (told the previous title, and given
  the transcript tail rather than the opening request — the case where the
  original title has stopped being true), and **`/title --clear`** drops
  it. Agents name themselves with **`aegis_title`** or
  **`aegis_rename(…, title=…)`**.
  Writes are ordered `human > agent > auto`: an agent cannot overwrite
  what you typed, and the refusal says so instead of failing quietly. That
  ordering is also the entire concurrency story — a title that loses simply
  never lands, so there is no request-id bookkeeping anywhere.
  Titles ride the append-only `SessionMeta` record the transcript already
  uses for renames, so they survive a restart, and **`Ctrl+R`** shows and
  filters on them — where they earn the most, a history row having a whole
  line to spend. The active session's title also sits in the status line.
  Not in the tab bar, deliberately: four tabs already measure 127 cells
  before any title, past a 120-column terminal, and a title takes that
  to 190–210.

### Fixed

- A `/rename` silently blanked the session's title: the header it appends
  re-derives every field, and wrote `title=""` over what you had set.
- A resumed session forgot its title *and its `title_source`*, so after any
  restart an agent could overwrite a title the operator had set by hand —
  the precedence rule was only ever as strong as one uptime.

## [0.31.0] - 2026-08-06

### Added

- **The live task list — a plan is now session state, not a run of
  anonymous tool calls.** `TaskCreate` / `TaskUpdate` / `TodoWrite` and
  ACP's plan updates all fold into one cumulative plan, and a tracker on
  the session times each task as it runs. The time is *working* time, not
  wall clock: it accrues only while the session is mid-turn, so a task left
  in progress overnight reports the minute of work it actually got rather
  than nine hours of idling — and the in-progress circle spins on exactly
  that condition, so the rotation is a literal rendering of the clock
  running.
  Three surfaces read the one tracker. An always-on **strip** above the
  status bar carries a circle per task, the count, and what is running now.
  **`F3`** (or `/tasks`) opens a **dock** beside the transcript with a row
  per task and its working time, subagent plans nested underneath — which
  is what makes a fan-out legible, since it shows which of several parallel
  agents is still grinding. And the plan reaches other agents: the tab bar
  carries a `3/8`, `aegis_list_sessions` rolls it up on `SessionInfo.plan`,
  and the new **`aegis_peer_plan`** drills into a peer's full list, so an
  agent deciding who to hand work to learns not just that a peer is busy
  but how far along it is and what it is on.

  The plan **survives a restart**: a resumed session replays its own
  transcript through the tracker and comes back with the tasks *and* their
  banked working time intact, rather than blank until the agent next
  happens to list them. A log that stops mid-turn always replays to idle,
  so an interrupted session cannot return claiming hours on its first
  paint. A task that never started reads `—`, never `0:00` — the two mean
  different things and must not look alike.

## [0.30.0] - 2026-08-05

### Added

- **SSH execution hosts — run a harness on another machine.** A new
  `hosts:` config section, and `host` becomes a third orthogonal spawn axis
  beside agent profile and harness: any harness on any host, resolved per
  spawn and never persisted, exactly like the `model`/`effort` overrides.
  Reach it from `Ctrl+N` (a host tier ahead of the usual ones),
  `/spawn main@vps:/srv/app`, or `aegis_spawn(..., host="vps")` so an agent
  can place a peer itself. The point is not remote *access* — it is that
  the agent's `Bash`/`Read`/`Edit` run natively over there instead of one
  `ssh` invocation per command. One SSH ControlMaster per host is shared by
  every session on it, and a reverse tunnel carries the local MCP plane
  across, so a remote agent is an ordinary peer: same handles, same
  handoffs, same canvases. This is neither `--remote` (the TUI attaching to
  a remote serve) nor `remotes:` (federated serves) — here there is one
  aegis, local, and only the subprocess is elsewhere.
  Paths become host-scoped, which fixes a silent wrong answer:
  `/home/apiad/Workspace/src/foo.py` exists on both machines and is a
  *different file*, so `Ctrl+click` on a remote pane now offers
  `vps:/…/foo.py` rather than opening the local one, file claims carry
  their host, and the tab is marked `@vps`. A dropped link reports itself
  instead of leaving a dead tab looking idle, and `/reconnect` rebuilds the
  harness on the same host, resuming the same conversation in the same tab.
  `aegis config host add|remove|list` writes it all scriptably.
  A host runs its harness under a login shell by default (`login_shell`,
  on unless you turn it off): a non-interactive `ssh host cmd` never
  sources your profile, so a harness installed in `~/.local/bin` — where
  the Claude Code installer puts it — would not be on `PATH` at all, and
  on a machine carrying both a system and a user install it is the login
  shell that resolves the newer one.
  Docs: [Execution hosts](https://apiad.github.io/aegis/hosts/); spec:
  `docs/superpowers/specs/2026-08-04-aegis-ssh-execution-hosts-design.md`;
  procedure: `know-how/ssh-execution-hosts.md`.

- **`Ctrl+click` a `Read`/`Write`/`Edit` block to open that file (TUI).** The
  gesture prose blocks already had for backtick tokens now works on the tool
  call itself — and it needs no fuzzy matching, because the call already named
  the exact path. `Read` lands on its `offset`, `Edit` on the line its
  `old_string` starts at, which is resolved by reading the file at click time
  rather than at render time: the edit has by then removed its own anchor, so
  the answer is only correct if it is computed late. When neither the anchor
  nor its first line is still findable, the file opens at the top rather than
  on a guessed line. Plain click still expands the args; harnesses that report
  a file through ACP `locations` instead of a `file_path` get the gesture too.

## [0.29.0] - 2026-08-01

### Added

- **Reorderable tabs (TUI).** `Ctrl+Shift+←/→` carries the active tab one slot
  along the bar, and a tab can be dragged there with the mouse. Order is
  clamped at the ends rather than wrapped — a tab teleporting from first to
  last reads as a bug — and it survives a restart, because the roster
  snapshot writes each tab's `order` from its list position.

  Tab order *is* `app._panes` order (the ContentSwitcher keys on pane id, not
  on child order), so the whole feature is a list splice plus a repaint. The
  drag deliberately takes no mouse capture: cells are positional, so the cell
  the pointer is over already *is* the drop target, and Textual's own routing
  does the hit-testing. Each crossing emits one `TabBar.Reordered` hop, which
  is what makes the tab appear to follow the pointer.

- **`@peer` — ask an idle agent, from where you're standing.** Type
  `@lucid-knuth is this schema right?` in any pane. An idle peer answers, and
  the answer lands as a real turn in *its* transcript and a transient block in
  *yours* — your own agent neither sees it nor pays for it.

  It fills the hole between `aegis_handoff` (free, carries no context, you
  retype everything) and `/fork` (~$1, carries the whole conversation, spawns a
  new agent): a bounded slice of where you are standing, delivered to an agent
  that already exists.

  **Idle-only is the domain, not a limitation.** The case for the feature is
  extracting value from a warm context that is currently producing nothing; a
  busy peer inverts it, since it is already producing value and cutting in
  costs you the thing you were asking for. So the guard reads the *target* and
  never the source — which makes `@peer` legal while your *own* tab is
  mid-turn, and that is the point: you spend a long turn's dead time asking
  someone who is free.

  - `@handle …` is sugar for `/peer handle …`, routed as a `classify_input`
    rewrite so the dispatcher, the effect channel, the palette and the web seam
    all carry it unchanged. `@@` is the literal-`@` escape, mirroring `//`;
    only a leading `@` addresses, so `a@b.com` mid-line stays prose.
  - The peer is sent a **teaser** — 2k tokens of your transcript tail against
    `/btw`'s 32k — assembled with `btw.window.assemble`. It costs a log read
    and no model call, which is what lets the design push a pointer rather than
    a summary. Its honest header ("6 of 143 events") goes to the peer
    deliberately: the failure mode here is not laziness but that a model cannot
    detect a gap, and a stated boundary turns an undetectable absence into a
    legible one.
  - `aegis_read_peer(handle, turns=12)` is the pull half, at 24k. It unlocks
    nothing — the logs are plain JSONL in the project root and every agent has
    Read and Bash — but it fixes *addressing*: a log id carries the session's
    **birth** handle and is never renamed, so current-handle → file is not
    derivable by an agent that only knows who it is talking to.
  - `--cc` delivers the peer's answer into your own conversation as a real
    turn. Decided by the operator at send time, never by the peer at reply
    time: the peer cannot judge relevance to a conversation it holds a 3-turn
    window of, and being agreeable it would guess yes.
  - Busy peers are marked in the completion palette rather than hidden, so the
    idle-only constraint is visible at type-time instead of arriving as a
    refusal at send-time.

  Spec: `docs/superpowers/specs/2026-07-31-aegis-at-mention-peer-ask-design.md`

- **`/btw` — a side note that doesn't cost a conversation.** `/btw <question>`
  answers from the current pane's own transcript tail and disappears: a
  bounded window of the log, one throwaway model call, an inline block. It is
  legal mid-turn, where `/fork` is not — `/btw` never touches the harness
  session, it reads aegis's own log and makes an independent call, so a live
  turn's dangling `tool_use` cannot follow it.

  Notes are transient by construction. A note goes into the pane's history so
  scrolling keeps it, and is never appended to the session log — so side notes
  do not compound, and the fifth `/btw` still sees real conversation rather
  than four of its own prior musings.

  - The window assembler fills **newest-first** under a 32k budget, and its
    header states what it dropped ("6 of 143 events") to the model and to the
    reader alike. Filling from the front would have dropped the turn that
    prompted the question, and `/btw` would confidently answer one nobody
    asked.
  - It runs **off the input handler**. Awaiting a 12–17s call inside a Textual
    message handler held the pane's whole message pump: no working indicator,
    no tool spinners, no input. A deferred command now mounts a placeholder
    that echoes your question, dispatches on a worker, and rewrites that block
    in place — so the note stays where you asked it while the agent's output
    streams past underneath.
  - **`Esc` cancels a running note**, ahead of clearing a half-typed line and
    well ahead of interrupting the turn: the spinning block is the thing on
    screen billing by the second. Cancelling leaves a tombstone rather than
    removing the block, and the wording comes from the command, so `@peer`
    says "stopped waiting" rather than the lie that anything was cancelled.
  - `/btw` and `@peer` answers **render as markdown on a surface of their
    own** — a raised panel plus a thin left bar. Making the answer beautiful
    made it camouflage: for `@peer` especially, a real turn from a different
    session must not read as your own agent talking.

- **`/fork` — branch a conversation into a worker that already knows.**
  `/fork [prompt] [--slug S] [--model M] [--effort E]` branches the current
  pane; `aegis_fork(target_handle, …)` forks an idle peer. A slash command is
  served by aegis rather than sent to the agent, so the pane is idle and there
  is no half-written turn to branch from — which is exactly why self-fork over
  MCP is refused with a pointer at `/fork` rather than a generic reason.

  The parent is untouched by being forked: its `session_id` is unmoved and its
  log byte-identical, both asserted, because both would break silently. A fork
  costs roughly $1, and that measurement lives in the MCP docstring where an
  agent deciding whether to fan out will actually read it.

- **A one-shot `generate()` seam on drivers** — no session, no MCP, no tools.
  `supports_oneshot` + `generate()`, plus a `text_generation:` config key that
  decides which model pays for aegis's own small calls.

  It exists because `claude -p` with default flags is not a generator, it is
  an agent. Same window, same question, haiku: the default run spent 21.9s and
  $0.0633 on 53,593 input tokens going looking for files a side note has no
  business reading, then answered "I cannot verify". With `--system-prompt`
  and `--tools ""` it took 8.5s and $0.0044 on 2,361 tokens and answered
  correctly. Shedding the tool schemas sheds the urge to use them.

- **`aegis_monitor` refuses `pgrep -f` in a condition, and says what to use
  instead.** A condition runs in a shell whose own command line contains the
  pattern, so `pgrep -f 'pytest -q'` matches itself — it is true when nothing
  is running, and `! pgrep -f …` is false forever. The monitor never trips and
  times out instead, which reads as a hung process rather than a broken
  condition. Now a deterministic guard, with the fix in the message: a
  completion marker in a log, or `! kill -0 <pid>`.

### Fixed

- **`WorkflowEngine.send()` silently returned `""`.** `workflow/runner.py` has
  reached for `session_send_and_await` on the bridge via `getattr(…, None)`
  since the workflow scaffold landed, and no production class ever defined it —
  so every `engine.send()` fell through to fire-and-forget and returned an
  empty string instead of the agent's reply. `SessionManager` now implements
  it. Found while building `@peer`, which is its first real caller.

- **Monitors were invisible in any tab born from a spawn or a fork.** The
  strip is composed once, in `ConversationPane.compose()`, and only when the
  caller passed a `monitor_manager` — which three of six construction sites
  did not, including the one behind `aegis_spawn`, `/spawn`, group spawn and
  every queue worker. The monitor always worked; only the row was missing,
  which is why it survived so long. (The strip is composed at construction, so
  this does not repair tabs in an already-running aegis — restart, and boot
  restore rebuilds them.)

- **`Ctrl+R` crashed partway down a long session list.** Handles come from a
  finite pool and only avoid *live* ones, so two logs routinely share one; the
  history modal keyed its options by handle, and the second collision raised
  `DuplicateID` out of `on_mount`. On a real 268-session state dir the first
  collision sat at index 93 — everything older than that was unreachable, and
  it degrades as more handles recycle. Keyed by `log_id` now, which is minted
  once at spawn and never reused. Selection lookups moved with it: keying by
  handle also reopened the *first* row with that handle rather than the
  highlighted one.

- **Replay rendered the agent talking to itself.** Reopening a conversation
  showed answers with no questions: the user's own turns are in every
  transcript (claude runs with `--replay-user-messages`) but had no typed
  event, so they fell through to `Unknown` and were dropped. `isReplay` is the
  predicate — measured over 269 transcripts, it marks genuine user turns and
  nothing else, where matching `type:user` alone would have rendered skill
  bodies and subagent prompts as things you said. Retroactive: 374 user turns
  recover from six real logs without a migration.

- **The mounted transcript window is bounded when you scroll up.** The `N_MAX`
  check was nested inside the stick-to-bottom branch, so reading back through
  a thread while an agent worked mounted every new block and never evicted —
  measured climbing past 650, and unbounded on a resumed session. The window
  grows a second edge and evicts from whichever end is furthest from the
  viewport, so eviction can no longer fight `_load_older`. This closes the
  last open finding from 0.28.0's audit.

- **Assistant prose and folded tool blocks are selectable.** Textual extracts
  a selection only from widgets that render a `Text`; a `Markdown` and a
  folded `tool_use`+`tool_result` pair are not, so they returned nothing.
  Blocks already carry a plain-text payload for click-to-copy, and the
  selection now uses it.

### Performance

Continuing 0.28.0's audit — the same scenario, the reflow tax rather than the
repaint tax. Textual rebuilds the whole compositor map on any layout change,
and its cost is linear in the number of mounted widgets, so the wins here are
about *not asking for layout* and about halving what a mounted block costs.

- **Transcript cells are no longer wrapped in a second widget.**
  `CopyableBlock` composed a child `Static`, so every block counted twice.
  At a full 300-block window: one reflow 308 → 140 ms, a keystroke in the
  input box 226 → 151 ms, one scroll line 261 → 136 ms. The marginal cost of
  a mounted block falls 0.86 → 0.33 ms.

- **Four places stopped asking for a layout pass when nothing moved.**
  `StatusBar.update()` defaulted to `layout=True`, firing one full-screen
  reflow per streamed delta; eviction and back-fill pruned and mounted one
  block at a time, each a reflow; streaming repaints are now throttled to
  20/s against the record-is-truth contract. Layout refreshes over 40 deltas:
  116 → 29. A/B against v0.28.1 at 300 blocks: reflow 236 → 110 ms, keystroke
  245 → 136 ms, scroll line 286 → 131 ms, 100 gapped deltas 5,614 → 2,723 ms.

- **The 10 Hz timers stopped asking too** — the working indicator and each
  running tool block, both repainting for the whole duration of every turn.
  Over one second of a real turn (indicator running, three tools in flight):
  140 layout passes → 18, or ~880 ms of layout per turn-second down to
  ~113 ms. That is what the 69% idle CPU on a live TUI actually was.

- **Reopening a session reads its transcript off the event loop.** On the
  largest real log — 24.8 MB, 17,990 records — decoding is ~500 ms, and it ran
  on the loop, so the UI froze mid-reopen. Both async call sites now thread
  it: the `Ctrl+R` reopen, and the boot restore, where it runs once per
  restored tab and the freezes add up.

### Internal

- **The hermetic suite is hermetic again.** Two `lovelaice` files spawn a real
  `lovelaice-acp` subprocess and call a real model over the network, but
  carried only `skipif` gates and not `pytest.mark.live` — so `pytest -m "not
  live"` had been running two network-dependent tests all along, and failed
  the day the endpoint went down.

## [0.28.1] - 2026-07-29

### Performance

- **A background tab no longer repaints its transcript.** It painted every
  streamed delta into a widget that isn't on screen — the same render cost as
  the foreground tab, paid once per open tab on the single UI thread. The
  record stays current on every delta (it is the source of truth, and the
  transcript never lies about what arrived); only the widget waits, and
  `on_show` reconciles it.

  Median of three A/B runs, 10 tabs ingesting 1,200 events: wall 7.60s →
  6.42s, 158 → 187 events/s, loop lag p50 124.5 → 78.5 ms, p95 857 → 665 ms.

  Modest next to 0.28.0's wins, because what remains in that scenario is
  mounting the widgets rather than repainting them. Closing that — and the
  still-open "window is unbounded while scrolled up" from 0.28.0 — needs the
  same change: a second window edge, so a pane can hold history it has not
  mounted.

## [0.28.0] - 2026-07-29

### Performance

Five measured audits of "sluggish with many tabs and long histories". Same
benchmark, same machine, before and after — ratios are the result, the box
was loaded so the absolute figures are pessimistic:

| scenario | before | after |
|---|---|---|
| per-event cost, fresh tab | 0.73 ms | 0.46 ms |
| per-event cost, 100 blocks deep | 3.42 ms | 0.42 ms |
| per-event cost, 300 blocks (the cap) | 10.4 ms | 0.46 ms |
| 10 tabs ingesting 1,200 events | 14.5 s | 4.3 s |
| worst-case UI stall, 10 tabs | 1,913 ms | 563 ms |
| reopening a 5,000-event conversation | 4.58 s | 0.073 s |
| `Ctrl+R` on a 619 MB corpus | 14.3 s | 0.04 s |

- **Per-event cost no longer grows with transcript depth.** `refresh_metrics`
  ran after every ingested event and found its status bar with
  `self.query(StatusBar)` — a deep, uncached, CSS-matching walk over every
  descendant of the pane, which is to say over the transcript. Four of the
  five audits found this independently. The status bar and working indicator
  are held directly now.
- **Resuming a conversation renders only what it shows.** Replay called
  `render_event` on every event in the log to mount ten blocks, and rendering
  assistant text constructs a `rich.Markdown`, which parses in its
  constructor. Records carry their source events and render on
  materialization; scroll-up was already the natural place for that.
- **Boot no longer scales with tab count.** Resumed tabs are mounted hidden,
  and now defer their replay until first shown.
- **`Ctrl+R` is off the event loop and cached.** The scan ran on the loop and
  re-read the whole corpus every time; it now runs on a thread and keeps a
  `(size, mtime)`-keyed sidecar index. A corrupt, stale, or unwritable index
  costs a re-scan, never a wrong listing.
- **The tab bar repaints only cells that changed** (40 panes flipping state
  together was 1.4 s of frozen UI), **the file index publishes while it
  walks** (the picker was empty for 17–43 s on a 60k-file tree) **and inserts
  with `bisect`** rather than re-sorting per filesystem event, **the session
  log holds its fd** (270 µs → 50 µs per event, re-validated on turn barriers
  so a `doctor --repair` rewrite can't be written into an orphaned inode),
  **closing a tab stops decoding the whole transcript** to answer two
  booleans, **roster writes are debounced**, **background bells are
  rate-limited**, and **terminal tabs freeze their ticker when hidden**.
- `LOAD_BATCH` is 40, not 100: mounting costs ~3.7 ms/block, so a scroll-up
  load was a 370 ms hitch.

Known limit, deliberately left: the mounted window is still unbounded while
you are scrolled up. Two attempts depended on layout timing — one fought
`_load_older` for the blocks it had just mounted, the other evicted nothing.
The real fix needs a second window edge and a remount-on-return path. Its
cost was mostly the DOM walk above, which is gone.

### Added

- **`aegis doctor --archive`** gzips closed transcripts older than
  `--archive-days` (90 by default) in place. Nothing pruned the state dir
  before, and it grows ~9 MB/day. Compress rather than delete: a transcript
  is the only copy of a conversation. Archived logs stay readable and
  resumable, only closed ones are touched, live handles are skipped, and a
  failed compression leaves the original alone.

## [0.27.0] - 2026-07-29

### Added

- **Alt+click a transcript block to open it natively.** Third gesture on a
  block: click copies, `ctrl+click` opens it in aegis's file tab, `alt+click`
  hands it to the desktop's own handler — your editor, image viewer, or
  browser — the way double-clicking would. Same token resolution as
  `ctrl+click`, including the chooser when a block names several files, plus
  URLs, which aegis has nothing to do with and a browser does. A `.desktop`
  file is refused (the handler would *run* it, and the path came out of agent
  output), and remote sessions say local-only rather than opening whatever
  sits at that path on your machine.

  Alt rather than shift: VTE terminals reserve shift to bypass mouse
  reporting, so a shift+click never reaches the application at all. Textual
  reports Alt as `meta` (SGR bit 8).

- **`aegis_close(handle, from_handle)`** — an agent can reap the workers it
  spawned, which keeps the tab bar honest. Refused unless it spawned the
  target *and* the target is demonstrably finished: not mid-turn, no live
  monitors, no pending reminders, nothing undelivered in its inbox, no queue
  task running, no armed loop, no file claims held. A refusal reports every
  unmet condition at once, so the caller knows what to wait for instead of
  re-calling to discover the next one. Group membership is not yet checked.

## [0.26.0] - 2026-07-29

### Added

- **The done line says how long ago the turn ended** —
  `── done in 12.3s · 4¢ · 4m ago ──` — so a tab you come back to tells you
  whether you are reading something fresh or something that has been sitting
  for an hour. Refreshed on the one-second tick for the pane you're looking
  at, and again on show. Only the newest terminator carries an age; the
  previous one drops it rather than freezing at a number that stops being
  true. (The web client shows the same line but has no per-event timestamps
  to compute an age from, so it is unchanged for now.)
- **`aegis_monitor` takes a `cwd`.** Conditions still default to the project
  root, but an agent working inside `repos/<name>` can now say so — a
  relative path resolves against the root. A condition that silently resolves
  the wrong directory never trips, so the monitor used to sit there until it
  timed out instead of failing; a `cwd` that doesn't exist is now rejected up
  front.

### Fixed

- **Pending reminders survive a rename.** A future-time reminder is addressed
  to the handle that left it, so one armed before a session renamed itself
  fired at a name nothing answered to — the same defect fixed for monitors in
  0.25.0. Loops were already safe (their state lives on the session) and are
  now covered by a test.
- The pane's dispatch observer no longer raises when its batch lands after
  the pane is pruned. Being an observer, the failure surfaced only as a
  logged ERROR on teardown.

## [0.25.0] - 2026-07-29

### Added

- **Click a tab to switch to it.** The tab bar's cells are clickable and route
  through the same activation path as `Ctrl+1..9` / `Ctrl+Tab`, so a click also
  clears the unseen mark and focuses the input. Hovering underlines the tab.

### Fixed

- **Monitors stay visible when a session renames itself.** The strip captured
  its handle at compose time, so any monitor a renamed agent armed afterwards
  was filtered out and never appeared. Monitors armed *before* a rename were
  worse: their completion wake went to a handle nothing answered to. They now
  move with the session, alongside the existing inbox and locks renames.
- **Two teardown crashes.** Pruning a widget clears its component styles while
  the compositor can still render it a tick later, which panicked the app
  through `TextArea`'s render path (closing the last tab did exactly that).
  And messages dispatched during teardown hit a bare
  `query_one(ContentSwitcher)` in `_active` / `_refresh_tabbar` /
  `_write_snapshot`, panicking on `NoMatches` — they now treat a missing DOM
  as nothing to do, which also stops a half-dismantled roster from reaching
  `workspace.json`.
- **The file indexer no longer leaks an inotify instance per app.** Its
  watchdog observer was released only in `action_quit`, so any other exit path
  kept it — 128 per user is the kernel's budget.

### Changed

- **Monitors stack, one per row**, instead of sharing a single line where a
  long description pushed the next monitor's bar off the edge.
- **Agents are asked for a `progress` condition on every monitor.** The tool
  docstring, briefing, and per-session priming now treat it as the default
  rather than an option, with recipes for deriving one — it is the difference
  between an ETA and an anonymous spinner.

### Internal

- Every test runs in its own project directory. The suite shared the repo's
  real `.aegis/state`, so one test's saved workspace was resumed by the next
  test's app — and by the next run, since nothing cleaned it up. A leftover
  terminal entry alone could hang an unrelated test. Also cuts `test_tui.py`
  from 307s to 39s.

## [0.24.1] - 2026-07-29

### Fixed

- **Session history is now `Ctrl+R`** (was `Ctrl+H`, which never fired). Most
  terminals send Ctrl+H as `\x08`, which the xterm parser reports as
  `backspace` — the binding was dead everywhere except terminals speaking the
  kitty keyboard protocol. `Ctrl+H` stays bound as a hidden alias for those.

## [0.24.0] - 2026-07-28

### Session history (`Ctrl+H`)

- **New: a persistent, cross-process record of your sessions.** `Ctrl+H` opens
  a modal listing every user-initiated agent session — open or closed, this
  launch or a previous one. Enter does the right thing per row: jump to a live
  tab, **resume** a closed one with full conversation continuity (Claude / any
  resume-capable driver), or open a fresh session with the recorded profile.
  Filter as you type; Up/Down to navigate.
- Backed by two new event variants (`SessionMeta` header + `SessionClosed`
  marker) written into the existing per-session `.jsonl` log. The header is
  written lazily on the first user message (so its preview is populated) and
  only for user-initiated TUI tabs — queue workers, group members, and
  workflow agents are excluded. A header with no close marker reads back as an
  inferred crash.

### TUI performance

- **Streaming no longer re-parses the whole message per token.** Assistant text
  streams as plain `Text` and is parsed to Markdown once when the turn settles
  — ~90× less render work on a long message, and it no longer ran in background
  panes. Streamed text now explicitly follows the bottom while you're at the
  tail (and never yanks you down when you've scrolled up).
- **Background panes freeze their spinner timers.** A hidden tab's
  WorkingIndicator + per-tool spinners no longer tick at 10 Hz into the shared
  message pump; they resume on show. Multiple busy tabs no longer compound.

## [0.23.0] - 2026-07-28

### Harnesses are a registry; models and effort are per-session

- **New: a top-level `harnesses:` section in `.aegis.yaml`.** A harness is a
  named provider entry — a driver plus its credentials/endpoint — declared
  once and referenced by agents. `openrouter: {driver: lovelaice, base_url:
  …, api_key_file: …}` lets you point the same driver at two different
  endpoints (an OpenRouter and a local Ollama, say), which the old
  one-provider-per-agent shape couldn't express. The four driver strings
  (`claude-code`, `gemini`, `opencode`, `lovelaice`) auto-register as
  implicit harnesses, so every existing config loads unchanged.
- **New: pick model and effort when you open a tab.** The agent picker is now
  two-tier — named presets on top (unchanged), registered harnesses below.
  Choosing a harness opens a model picker (the live catalogue, with free-text
  fallback) and, for claude-code, an effort picker. The pick is a transient
  agent; it isn't written to `.aegis.yaml`.
- **`aegis_spawn` and `/spawn` take `model` / `effort` / `prompt` overrides**,
  layered over a named profile without persisting. Queues, schedules, and
  groups are untouched — they still resolve named profiles.
- **New: `aegis config harness {add,list,remove}`** authors the registry from
  the shell; the TUI's Add-agent modal is harness-aware.

### OpenCode is first-class — including its free models

- **`agent.model` now selects the OpenCode model.** `opencode acp` takes no
  model flag, so the driver injects `OPENCODE_CONFIG_CONTENT`; the free tier
  (`opencode/deepseek-v4-flash-free`, `north-mini-code-free`, and the other
  `-free` models) is reachable from aegis for the first time. Verified against
  the real CLI, and per-session MCP injection still works alongside it.

### Personas: an optional system prompt per agent

- **New: an agent may carry a `prompt:` file** — a persona (a reviewer, a
  Spanish writer, a terse ops agent). It's read at spawn and injected as a
  system prompt that composes with, never replaces, the aegis handle primer.
  Claude appends it after the primer; ACP drivers prepend it on the first
  turn (verified: a real OpenCode agent obeys the persona).

## [0.22.0] - 2026-07-24

### Live Claude quota in the status bar

- **New: the status bar shows how much of your Claude subscription is spent.**
  `⧗ 5h 64% · wk 7%` sits beside the metrics whenever a Claude agent is open —
  the quota is an account property, so a background worker burning the window
  while you sit in another tab is exactly the case this catches. No Claude
  agent open means no segment and no network call at all.
- Past 80% the window that is running out grows a reset countdown
  (`⧗ 5h 87% ⟶2h14m`), because "when does it reset" is only a question once
  the number is high. Amber and red follow the API's own severity rather than
  a threshold invented here.
- A failing fetch says so rather than going quiet: `⧗ quota — auth expired`,
  `— no credentials`, `— rate limited`, `— unreachable`. A single failed poll
  keeps the last numbers, dimmed, with their age; only sustained failure drops
  them. A 429 additionally parks the poller for five minutes, and an explicit
  `/usage quota` will not override that backoff.
- **New: `/usage quota`** prints every window the API reports — percent,
  severity, reset time and countdown — forcing a fresh read. Works in the web
  client too.
- Remote mode (`aegis --remote`) shows no quota: the agent runs on the daemon
  host and spends that host's account, not yours.

### The status bar fits the terminal

- **The bar no longer clips.** It was composing ~226 columns unconditionally
  and letting Textual cut whatever fell off the right. Segments now carry
  progressively narrower forms and a priority, and the bar degrades from the
  bottom until it fits — dropping what never changes (build string, model name,
  system stats) before what does (state, loop, quota, tokens and cost).
- Metrics narrows in four stages, shedding the tool counter and throughput
  first, then the cached and reasoning shares, keeping tokens, cost and turn
  time to the end. `ctx 88.2K (44%)` becomes `ctx 44%` when space is tight —
  the percentage is the part you act on.

### Interrupts stop being destructive

- **A monitor no longer cuts a busy agent's turn.** It used to interrupt any
  real turn so the notice "landed immediately" — but the agent is usually
  still finishing the very turn that armed the monitor, so a fast `done`
  condition threw away the tail of that turn (its closing message included)
  for nothing. The callback is now buffered and chained at the turn boundary,
  the same path a queue result or a handoff takes. `aegis_monitor(...,
  interrupt=True)` opts back in when the news genuinely can't wait — matching
  `aegis_handoff(..., interrupt=True)`.
- **An interrupt now drains what was queued behind the turn it cut.** A
  cancelled turn never reaches `_chain_if_pending`, so monitor callbacks,
  queue results and chips buffered while it ran used to strand until some
  unrelated future poke. `AgentSession.interrupt()` dispatches them as the
  next turn. Only the inbox tier — Esc still means stop for reminders and
  `/loop`. Callers that deliver their own message right after (send-with-
  interrupt, `aegis_handoff(interrupt=True)`, monitors that opted in, queue
  cancel) pass `drain=False` so everything goes out as one turn.
- `AegisApp.interrupt(handle)` now awaits the pane's interrupt worker instead
  of firing it off. It was returning before the turn was actually cut, so a
  peer's follow-up delivery could land against a still-working session.

### `/loop` — repeat an instruction until the agent says it's done

- **New: `/loop <instruction>` arms a looping instruction on a session.** The
  instruction is re-delivered every time the session would otherwise settle
  idle, until the agent judges it satisfied and reaps it with
  `aegis_loop_stop`. It sits at the *lowest* rung of
  `AgentSession._chain_if_pending` — below inbox messages, below the
  spontaneous-event drain, below reminders — so handoffs, monitor callbacks and
  anything you type preempt the next iteration rather than starving behind it.
- **A loop yields to an armed `aegis_monitor`.** While a monitor is watching
  the handle the loop does not fire and its counter does not advance. Without
  that gate, `/loop run the tests` plus a monitor is a spin loop: the agent
  burns whole turns asking "done yet?" while the monitor waits to wake it.
- Five ways out: `aegis_loop_stop` (the intended one), the iteration cap
  (default 20, `--max N`) which reports as *capped* rather than completed,
  `/loop stop`, Esc — interrupt means stop, or the loop re-fires the moment the
  interrupted turn ends — and a harness error, so a broken session can't spin
  on its own error. `/loop` alone shows status; the status bar carries
  `⟳ loop 3/20`.
- Loops are session-scoped and in-memory. They do not survive a restart, by
  design: auto-firing a restored loop would mean a cold TUI starts spending
  tokens at boot without anyone asking it to.
- Agent-armed loops (an `aegis_loop` tool) are deliberately **not** in this
  release. When they land they'll sit behind the same human-approval gate
  dynamic workflows use.

### Fixed

- **Turn-end `aegis_remind` never found its session in the TUI.**
  `ReminderService._session_for` looks up `getattr(sm, "get", None)`; in the
  TUI the session manager is the `AegisApp`, which had no `get()` (nor does
  Textual's `App`), so every turn-end reminder answered "no live session".
  Only `aegis serve` — the path the feature was smoke-tested on — worked.
- **Background-mounted panes stacked on top of the active tab.** Textual's
  `ContentSwitcher` hides children only at its own mount or on a `current`
  old→new transition, so a bare `cs.mount()` left the new pane visible.
  Affected agent-spawned sessions (`aegis_spawn`, queue workers), terminals
  restored on reload, and restored file tabs — which were also stealing
  `cs.current` from the resumed active tab.

### Added

- The running build (`aegis 0.21.0+<sha>`) now shows in the TUI status bar,
  resolved at import so it reports the code this process actually loaded
  rather than whatever the checkout has moved on to.

### Self-reminders — `aegis_remind`

- **New: an agent can leave a note for its future self, delivered back to its
  own inbox.** Two timings, one tool. `aegis_remind(from_handle, note)` (no
  `after`) is a **turn-end** reminder: it comes back as the session's very
  last turn once everything else settles — the new lowest-priority tier in
  `AgentSession._chain_if_pending`, strictly *behind* buffered inbox messages
  (monitor / queue / handoff callbacks) and behind any spontaneous
  harness-event drain. If the turn ends but the inbox still holds items, those
  are consumed first; the reminder is the last thing.
- `aegis_remind(..., after="20m")` (seconds or a duration string like `30s` /
  `2h` / `1h30m`) is a **future-time** reminder: a lightweight `ReminderService`
  timer drops the note into the inbox at that time, where it behaves as an
  ordinary message (waking the agent if idle). `aegis_reminders` /
  `aegis_reminder_cancel` list and cancel pending future-time reminders.
  Reminders are in-memory (not persisted across a `serve` restart).

## [v0.21.0] - 2026-07-22

### Reasoning-token accounting — real counts + `% think`

- **Fixed: every Claude 'thought' block showed `~1 tok`.** The compact thought
  summary estimated tokens from `len(text)//4`, but Claude redacts the
  reasoning text (it streams empty), so the estimate always floored to 1.
  Claude *does* stream the real running estimate via `system/thinking_tokens`
  events — which the parser dropped as `Unknown`. Those are now parsed into a
  typed `ThinkingTokens(estimated, delta)` event; the per-block total is
  stamped onto `AssistantThinking.token_estimate` and used by every renderer
  (TUI live pane, static/replay, web, server-side HTML), falling back to the
  length heuristic only for harnesses that stream the reasoning text instead.
- **Status line shows the reasoning share of output.** Cumulative thinking
  tokens accumulate into `SessionMetrics` and render as a breakdown of the
  output segment: `↓73.9K (80% think)`. Shown only for harnesses that report
  it. The cost-view `thinking_tokens` stays 0 — reasoning is billed inside
  output, so counting it again would double-bill.
- **`ThinkingTokens` are transient.** Hundreds stream per turn, so they're
  skipped by the session-log observer and the web fan-out (persisting them
  would bloat the log and drift the event-seq index); the cumulative estimate
  rides on the persisted `AssistantThinking` block and the state-frame metrics.

### Monitors — the aegis monitor is the authoritative waker

- **Fixed: a monitor watching a native background task could stall the wake
  ~1 min ('interrupted').** When a monitor's `done` watched a Claude
  `run_in_background` task's output file, it raced that task's own completion
  notification: the monitor saw the session `working` (actually the harness
  draining its OWN notification as an unsolicited turn) and interrupted it
  mid-resume, wedging the wake behind an extra replay cycle. The monitor no
  longer interrupts an unsolicited-turn drain.
- **The monitor now leads.** While a monitor watches a handle, the session
  holds back promotion of the harness's own spontaneous events into a
  competing unsolicited turn — they queue and fold into the turn the monitor's
  delivered message drives. Result: a single authoritative wake, so pairing a
  monitor with a native background task is safe. `aegis_meta` guidance updated
  to say the monitor is the preferred waker.

## [v0.20.0] - 2026-07-21

### Working-indicator lifecycle + compact 'thought' blocks

- **Fixed: the working spinner could linger after Escape-interrupt.**
  `session.interrupt()` emits `(ready, finished=False)`, but the pane only
  removed the spinner on `finished=True` — so it was orphaned whenever no
  trailing `Result` arrived. The indicator is now reconciled to the live
  state (visible iff the agent is working), so interrupt clears it
  deterministically.
- **Fixed: the spinner didn't return on a self-woken / chained turn.** When a
  harness emitted events after `Result` (a background Monitor firing, an inbox
  wake), a lingering/frozen indicator made `_start_indicator()` no-op.
  `WorkingIndicator.start()` is now idempotent (cancels prior timers) and
  `_start_indicator()` always (re)starts a live one.
- **Reasoning blocks render as a compact summary.** A streamed thinking block
  now shows `💭 thought · 0:42 · ~1.2k tok` (elapsed + approximate token count,
  ~4 chars/token — the harness doesn't report thinking tokens) instead of a
  wall of reasoning text. The full reasoning stays in the block's copy payload.
  Replay matches (minus the duration, which history doesn't record).

### Process monitors — `aegis_monitor` (poll, visualize, auto-wake)

- **Wait on a long process without polling.** A new MCP tool `aegis_monitor`
  replaces the agent's `while …; sleep; tail` pattern. aegis does *not* own the
  process — the agent launches it (or it already runs, like a dev server) and
  hands aegis bash conditions evaluated on an interval in the session cwd:
  `done` (exit 0 ⇒ complete), optional `fail` (exit 0 ⇒ failed), optional
  `progress` (echoes 0–100 for a bar + ETA). A `timeout_s` backstop is terminal.
- **Auto-wake on the outcome.** On any terminal state the agent is woken via its
  inbox — the same `InboxRouter.deliver` path as queue callbacks — **interrupting
  its current turn if busy** so the notice lands immediately; an idle agent is
  woken directly. The agent fires the monitor, ends its turn, and continues when
  it completes — no turns burned polling.
- **TUI strip.** A `MonitorStrip` above the status bar (mirrors `QueueStrip`)
  shows one row per live monitor: `pytest ▓▓▓░░ 62% · ETA 0:18`, or
  `dev server ⣾ 0:42 watching` when there's no progress. Drops off on completion.
- **Surface.** `aegis_monitor`, `aegis_monitors` (list), `aegis_monitor_cancel`
  (no agent callback on cancel); monitors auto-reap on session close. The agent
  priming instructs *always* using this over sleep/tail loops. Backed by a new
  `MonitorManager` (poll loop + interrupt-if-working delivery), memory-only in
  v1. Remote mode shows the TUI host's monitors; web-client parity is a follow-up.

### Status-bar system meter

- **CPU / RAM / disk at a glance.** The status bar gains a
  `CPU 23% · RAM 38% · DSK 71%` segment — all system-wide percentages, sampled
  once per app tick (not per pane) from the local host. `DSK` reports the
  filesystem holding the project root (the disk agents write into). A metric
  turns amber past 90% so a hot machine catches the eye. Backed by `psutil`;
  remote mode shows the TUI host's figures (per-remote stats deferred).

## [v0.19.0] - 2026-07-20

### Dynamic Workflows — Track 2 JSON DSL

- **Agent-authorable dynamic workflows as a validated JSON document.** The
  safe/data counterpart to Track-1 durable `@workflow` Python: a JSON spec
  describing a fan-out/pipeline orchestration of **real aegis agents across
  harnesses**, licensed by schema validation (a malformed spec is rejected at
  the tool boundary; a valid spec is safe by construction). Where a single
  in-harness feature cannot, a dynamic workflow spawns any profile / hands to a
  live session / delegates to a queue, is **durable across process restarts and
  hosts**, and can **pause for the operator** mid-run.
- **Node families.** `sequence` + `agent` (with `target` = `spawn` | `session`
  | `queue`); `map` (bounded-concurrency fan-out via an `asyncio.Semaphore`) +
  `parallel` (barrier); `loop` (hard-bounded `max_rounds`) + `if` (branch
  routing) with typed `shell` (true iff exit 0) and `judge` (agent-call)
  predicates; a TUI-only `human` node via `ask_human` (an `enum` schema becomes
  selectable options).
- **Data flow.** `refs` selectors and templates resolve against a run-scoped
  `Store`; `agent` nodes take `inputs` substitution and a JSON-Schema `schema`
  that coerces structured output (prompt-engineered + `jsonschema`-validated,
  one bounded reparse-retry).
- **Durability.** Per-node checkpoint/resume — on resume only the in-flight
  node re-runs; `loop`/`if` decisions replay deterministically.
- **Semantic validator.** Rejects id collisions, selectors referencing an id
  not declared earlier in document order, an `agent` node with no `target` when
  there is no default agent, and unknown `spawn.profile` / `queue.queue`
  references — before the workflow runs.
- **Cost gate + MCP surface.** `aegis_run_dynamic_workflow` validates, gates,
  and launches; a plan-preview reports the projected agent count (a labelled
  static upper bound); the gate is operator-implicit or prompts the agent above
  a cost threshold (`dynamic_workflow_autoapprove_agents` config key). This is
  also the first landing of the Track-1 gating rule the design called out as
  missing.
- Spec: `docs/superpowers/specs/2026-07-17-aegis-json-dsl-dynamic-workflows-design.md`;
  plan: `docs/superpowers/plans/2026-07-17-aegis-json-dsl-dynamic-workflows.md`.

### `aegis usage` — session usage & cost analytics

- **Read-only usage-and-cost dashboard over the session logs.** Aggregates the
  per-tab event streams already persisted to `.aegis/state/sessions/<handle>.jsonl`
  into a dashboard plus deeper cuts — temporal (usage over time), per-session,
  and per-tool — with segment-aware cost and token-split math and price
  resolution against the model registry.
- **`/usage` slash command (TUI + web).** Reuses the shared renderer so the
  in-app command and the `aegis usage` CLI surface identical figures.
- Spec: `docs/superpowers/specs/2026-07-17-aegis-usage-command-design.md`;
  plan: `docs/superpowers/plans/2026-07-17-aegis-usage-command.md`.

## [v0.18.0] - 2026-07-17

### Slash commands 2D — command palette (drop-up typeahead)

- **Inline drop-up completion panel.** Typing `/` raises a panel above the
  input with fuzzy-matched commands and their one-line summaries; past the
  verb it completes subverbs and **live argument values** — agent slugs (with
  `harness · model · permission`), session handles (`agent · state`), queue /
  group / schedule / terminal names, theme ids, and flag names. A ghost usage
  hint shows the remaining arguments. Up/Down navigate, Tab/Enter accept, Esc
  dismisses; Enter with the panel closed submits as before.
- **One engine, two frontends.** A pure `complete(text, bridge) -> Completions`
  in the harness-agnostic commands core drives both the TUI (`CommandPalette`
  widget mounted above the input, with a `GrowingInput.key_interceptor` hook)
  and the web client (a `complete` WS RPC feeding a drop-up `<div>`), so both
  show identical candidates.
- **Completer seam.** `Arg` gains an optional `completer` (a static tuple or a
  `(bridge) -> choices` callable, each choice a value or `(value, detail)`
  pair). Subverbs are the first positional's completer; dynamic values are a
  later positional's bridge-driven completer. A new `fuzzy` scorer ranks
  matches. `complete()` never raises — a throwing completer contributes no
  items.

### Slash commands 2C — prompt commands + plugin `@command`

- **User-authored prompt commands.** `.aegis/commands/<name>.md` files register
  as `source=user` commands: frontmatter carries `description` / `argument-hint`,
  and the body is a template with `$1..$9` / `$ARGUMENTS` substitution, `@file`
  includes, and embedded `` !`shell` `` expansion (args-first, so a `$1` inside
  an `@file` or `` !`…` `` resolves before the include/shell runs). Expansion
  rides the `CommandResult.effect` `{"kind":"deliver"}` channel, so both the TUI
  and web seams send the rendered text to the agent as a normal message —
  Claude-Code slash-command parity.
- **Plugin `@command` decorator.** A `@command` decorator sits beside
  `@workflow` / `@hook` / `@tool`; commands defined in a plugin are
  auto-registered (`source=plugin`) on the plugin import sweep. An example ships
  in the bundled plugin.
- **Source precedence.** Both loaders plug into 2A's `source`-tagged registry,
  now with a full precedence rule in `register()` — **builtin > user > plugin** —
  so a user file shadows a plugin command of the same name but can never override
  a protected builtin. The 2D palette color-codes the three sources.
- **Boot-load, no live watch.** Prompt + plugin commands load at TUI `on_mount`
  and at `serve` boot; there is no filesystem watch in this slice.

### Slash commands 2B — full builtin coverage

- **Operator-useful builtins over the `AppBridge`.** New commands drive the
  meta-harness from the keyboard: `/groups` (list / status / dissolve),
  `/schedules` (list / show / enable / disable / remove / logs), `/terminals`
  (list / new / run / close), `/rename`, `/close`, `/themes`, and `/clear`.
  Agent management folds into `/agents` (`add` / `remove`); queue listing
  lands on `/queues` (**renamed from `/queue`** — 2A was unreleased, so no
  alias).
- **Conventions.** Collection nouns are plural (`/agents`, `/groups`,
  `/schedules`, `/terminals`, `/themes`, `/queues`); a bare noun-command is
  equivalent to its `list`.
- **Effect channel.** `CommandResult` gains an optional `effect` dict the
  frontend seams apply after rendering the block — `/themes <name>` switches
  the live theme (TUI `app.theme`, web stylesheet + localStorage) and
  `/clear` cosmetically wipes the transcript, leaving a marker that shows the
  context tokens still in play (the agent's context is untouched). Threaded
  through both the TUI pane and the web client.
- **Builtins are a package.** `commands/builtins.py` became a `builtins/`
  package (one module per command family). Added a `list_groups` method to the
  groups bridge.
- **Deferred / dropped.** `/model` and `/effort` (mid-session model/effort
  change) are deferred to a 2B.1 session-mutation slice — they require a
  resume-restart, not a thin call. `/handoff` is intentionally not a command
  (redundant with switching tabs for the operator; agent→agent handoff stays
  the MCP tool); `/config` is dropped (agent verbs live on `/agents`).

### Slash commands 2A — parser + resolution core

- **Declarative typed arguments.** Commands now declare an `ArgSpec`
  (positionals — required / optional / greedy — plus boolean and valued
  `--flags`); `dispatch()` parses the input against it and hands the handler a
  validated `Args`, replacing per-handler `.split()`. Flags are recognized
  anywhere among the non-greedy positionals (a boolean flag may lead or
  trail); a trailing greedy positional stops flag parsing so free-text
  (prompts) survives verbatim, `--x` and quotes included.
- **Protected builtins + command sources.** The registry tags each command
  with a `source` (`builtin` / `user` / `plugin`); a non-builtin command that
  collides with a builtin name is rejected (`CommandCollision`). `/help`
  groups by source. This is the seam the 2C user/plugin loaders plug into.
- **`//` literal-slash escape.** Typing `//foo` delivers a literal `/foo`
  message to the agent instead of running a command, via a shared
  `classify_input()` helper used by both the TUI and web seams.
- **`/queues new` persistence.** `/queues new <name> [agent]` writes to
  `.aegis.yaml` (comment-preserving, same path as `aegis config add-queue`)
  and hot-registers; `--ephemeral` keeps the old session-only behavior.
  (2B renamed `/queue` → `/queues`.)
- **Web parity.** The web `deliver` RPC routes `/command` through the same
  `dispatch()` and returns a `command_result` frame the client renders as a
  transcript block; `//` unescapes there too. The slash surface now works
  identically from the TUI and web input boxes.
- Spec/plan:
  `docs/superpowers/specs/2026-07-17-aegis-slash-commands-2a-parser-resolution-design.md`,
  `docs/superpowers/plans/2026-07-17-aegis-slash-commands-2a.md`.

## [0.17.0] - 2026-07-16

### Removed

- **The Telegram frontend is gone** (breaking). The bot bridge, its command
  surface, and the `telegram_*` config keys were removed; the web client is
  the remote surface now. Earlier entries below that describe Telegram
  features are retained as the historical record of what shipped at the time.

### Slash commands + shell escape (TUI input)

- **`!<command>` shell escape.** Typing `!cmd` in the input runs `cmd` in a
  local shell (in the session's project root) and injects `$ cmd` plus its
  combined stdout/stderr into the conversation as your next message, so the
  agent sees the result. Output is capped, merges stderr, notes a non-zero
  exit, and times out after 60s. A bare `!` is a no-op.
- **`/<command>` slash commands (Phase 1).** Control commands aegis executes
  itself — a human-facing front-end over the same `AppBridge` surface agents
  drive through MCP; they never reach the harness. Results render as a
  `/`-glyph transcript block (red on failure); unknown commands point at
  `/help`. Builtins: `/help`, `/sessions`, `/agents`, `/spawn <agent>
  [prompt]`, `/queue new <name> [agent]`, `/enqueue <queue> <payload>`. The
  registry + pure `dispatch()` are harness-agnostic so the web client can
  reuse them. Spec:
  `docs/superpowers/specs/2026-07-16-aegis-slash-commands-design.md`.
- **Input-prefix accents.** While the input starts with `!` / `/`, its
  outline **and text** turn magenta / bright blue so a shell escape or command
  reads as distinct from a plain message (green) at a glance. Precedence:
  recording > shell-escape > slash-command > working > idle.

### Live terminals — correctness fixes

- **OSC 133 parser handles ST-terminated sequences**, not just BEL. Modern
  shell integrations (starship, VTE, Ghostty) terminate `]133;C` with ST
  (`ESC \`); the old BEL-only scan ran past it and **swallowed the following
  `]133;D` exit marker**, so `aegis_term_run` never saw command-end and always
  timed out on those machines. The parser now strips *all* OSC sequences (VTE
  / title / cwd noise no longer leaks into captured output), recognizes the
  `C` (output-start) marker, and returns an **ordered** output/event stream so
  a same-read `B…C…output…D` no longer wipes the output.
- **Marker-injection fallback** when shell integration is unavailable: aegis
  injects its own `printf` boundary markers so command-boundary + exit
  detection still work instead of hanging (the fallback the spec promised but
  never wired).
- **Bounded default `run()` timeout (120s)** so an interactive/never-returning
  command can't hang the per-terminal lock forever; a reader-loop crash now
  finalizes the pending command instead of stranding it.
- **Cleaner capture**: the echoed command line + prompt redraw are stripped
  (reset at the command-start / output-start markers).
- **Stops clobbering your shell**: array-aware prepend into `PROMPT_COMMAND`
  (starship / atuin / direnv / VTE render through it); zsh uses the
  `precmd_functions` / `preexec_functions` arrays instead of replacing hooks.
- **Multi-line commands rejected** with a clear error (each newline is a fresh
  prompt cycle → multiple `D` markers → corrupted correlation).

### Status-line tok/s meter

- The status line now carries a rolling **`⚡ N tok/s`** generation-speed
  segment (right after the `↓output` tokens): token-weighted output
  tokens/sec over the last 5 completed turns (`SessionMetrics.recent_tps()`,
  fed from a `(output, turn_seconds)` ring buffer on `commit`). Only real
  generation turns count — tool-only or instant turns are skipped — and the
  segment is hidden until the first such turn completes. Shows in both the TUI
  and the web status bar (both render from `SessionMetrics.render`).

### TUI input handling + handoff interrupt

- Richer chat-input gestures in `GrowingInput`: `Alt+Enter` (and `Ctrl+Enter`
  where the terminal distinguishes it) **send-with-interrupt** — cut the live
  turn and send the message now instead of queuing it behind the turn; `Esc`
  **clears a non-empty input** first and only interrupts the turn when the
  input is empty; `Up`/`Down` **recall previously-sent messages**
  (boundary-aware — active only at the first/last line so multi-line editing is
  intact — per-pane, session-lifetime, draft-preserving). `Enter` still
  enqueues; `Shift+Enter` / `Ctrl+J` still insert a newline (`Alt+Enter` moved
  off newline duty).
- The input outline now echoes the agent state dot: a **vivid green** outline
  when the agent is idle (live — your message acts immediately) versus a
  **subdued** outline while it is working (your message queues behind the
  turn), so you can tell at a glance whether you are writing against a live or
  busy agent. Voice recording still overrides with the amber outline.
- `aegis_handoff` gains `interrupt: bool = False`. `interrupt=True` cuts a busy
  peer's in-progress turn (via the new `AppBridge.interrupt(handle)`) before
  delivering, so the handoff lands as the peer's next turn instead of buffering
  — for blocking corrections a peer needs *now*. Returns `interrupted & landed
  at <target>` in that case. Default is byte-for-byte the old behavior.

### Web protocol v2 — compact-by-default + central persistence

- Events stream **compact-by-default**: heavy bodies are truncated on the
  wire (`ToolResult` clipped to a head, `ToolUse.raw_input` dropped,
  `AssistantThinking` body emptied) with a `truncated` flag; full detail is
  fetched on demand via the new `get_event` RPC. Foundation for the mobile /
  flaky-connection web PWA.
- `aegis serve`/web now persists sessions to JSONL like the TUI does
  (`SessionManager.attach_persistence`), so `seq` is a real disk line index in
  every frontend and web sessions survive a `serve` restart.
- `hello` advertises `protocol_version: 2` + `capabilities: ["compact"]`;
  `TOOL_RESULT_HEAD_LINES` / `TOOL_INPUT_HEAD_LINES` join the constants block.
- The web client renders transcripts **client-side** from the compact `event`
  payload (`renderEvent.js`, mirroring `render_html.py`); the server no longer
  ships a rendered `html` blob per event. Truncated blocks (tool input/output,
  thinking) expand on tap via `get_event`, cached per tab. This completes the
  wire diet — tool-heavy turns stream a fraction of the previous bytes.
- The web client is now an installable **PWA**: `manifest.webmanifest` + icon,
  a service worker that precaches the app shell and serves it cache-first
  (cache-busted per `server_version`), and a reconnecting banner for flaky
  links. Launches instantly and works installed; live actions require the
  connection (no offline outbox in v1).
- Mobile-first web layout: below 640px the client shows a session **list** and
  a full-screen **conversation** view (same DOM/state), with the composer
  pinned above the keyboard and a back control. **Swipe** left/right moves
  between agents. Desktop is unchanged; dashboards are desktop/TUI-only on
  mobile v1.

## [0.16.0] - 2026-06-26

### Unified input queue + click-to-dequeue chips

Every inbound message — text typed into the box and agent handoffs —
now flows through one inbox queue.

- `AgentSession.deliver` returns a `Delivery(landed | queued, depth)`
  receipt: `landed` when the agent was idle (consumed into a turn now),
  `queued` with its position when mid-turn. A new `on_dispatch` observer
  fires when a buffered batch starts its turn.
- Text-box input is no longer blocked while the agent works. It's
  delivered as a headerless `sender=user` message (a plain user turn)
  and, when the agent is mid-turn, shows as a click-to-dequeue **chip**
  above the input box (`PendingStrip`/`Chip`). Clicking a chip cancels
  that message before it reaches the agent. The input stays enabled —
  you can keep typing.
- `aegis_handoff` to a busy peer no longer rejects — it queues and
  returns `landed at <t>` or `queued for <t> (position N)`.

### Transcript windowing for long sessions

The TUI ConversationPane now keeps a bounded set of mounted blocks:
evicts the top when the count exceeds `N_MAX`, restores older blocks on
debounced scroll-up with anchor preservation, and trims the initial
replay so resumed long sessions start snappy. Sticky-bottom tracking
gates auto-scroll.

### pre_spawn hooks + socks-proxy plugin

- New `pre_spawn` hook event lets hooks rewrite a harness subprocess's
  argv/env before exec (wired in the Claude and ACP drivers).
- `socks-proxy` plugin tunnels harness subprocesses through
  `proxychains4`, built on the new `pre_spawn` seam.

### memory-system plugin (v0.1.0)

Second canonical plugin under `plugins/memory-system/`. Hermes-inspired
persistent memory:

- Per-project `.aegis/memory/` with `SOUL.md`, `USER.md`, and a
  `MEMORY.md` index over typed entries (`user` / `feedback` / `fact` /
  `reference`).
- `pre_turn` hook injects SOUL + USER + index + judgment primer on
  turn 0; top-5 entry teasers (name + description, 1000-word cap) on
  later turns.
- Five `@tool`s: `memory_add`, `memory_replace`, `memory_remove`,
  `memory_search`, `memory_read`.
- `dream` `@workflow` -- three-stage consolidate + synthesize pass over
  the last 7 days of `.aegis/state/sessions/`. Writes new entries +
  a dated `dreams/dream-YYYY-MM-DD.md` narrative log. Defaults to a
  Haiku-backed `dreamer` agent.
- Install optionally drops a daily 3am cron via
  `aegis.scheduler.push.write_atomic` (overlay file at
  `.aegis/schedules/memory-dream.yaml`); cron fires while `aegis serve`
  runs.

Proves the v1 plugin substrate generalizes beyond `skill-system` --
every primitive shape (`@hook`, `@tool`, `@workflow`) is exercised
end-to-end.

## [0.15.1] - 2026-05-29

The 0.15.0 release commit bumped `pyproject.toml` but didn't
regenerate `uv.lock`, so CI and the release workflow both failed on
`uv sync --locked` and nothing reached PyPI. This patch syncs the
lockfile to match the project version. No source-code or behavior
changes — 0.15.0 and 0.15.1 are byte-identical except for the lock.

## [0.15.0] - 2026-05-28

Two big lines land together: the **plugin substrate v1** (hooks +
tools + plugin install/uninstall + registry resolution + a canonical
`skill-system` plugin) and the **driver visibility parity arc** —
seven slices that close the gap on what Claude / Gemini / OpenCode
each publish on the wire, surfaced through one canonical event surface
the renderer treats identically.

### Plugin substrate (v1)

Five-slice plan landed end-to-end: hooks, tools, plugin
install/uninstall lifecycle, registry resolution, and a canonical
`skill-system` plugin.

- **Hooks** (`@hook`). `pre_turn` modifies the user message before it
  reaches the harness (`prepend_system`, `rewrite_user`, `block`);
  `post_turn`, `session_start`, `session_end` are observer hooks
  with per-hook timeout and JSONL logging. All four fire at the right
  point in `AgentSession`'s turn loop — `session_start` once at the
  top of the first turn, `session_end` on `close()`. Composition rules
  thread multiple `pre_turn` results deterministically.
- **Tools** (`@tool`). Decorator + registry with reserved-name guard,
  invocation wrapper that handles timeout / sync-or-async / JSONL
  logging, and FastMCP registration so every `@tool` lights up as an
  MCP tool the spawned agent can call.
- **Plugin lifecycle.** `plugin.toml` manifest parser,
  `InstallContext` for `_install.py` hooks, local-path install with
  rollback on failure, lockfile write/read, uninstall flow that calls
  `_uninstall.py` and strips config. `aegis plugin
  install/uninstall/list/show` typer subapp drives it from the CLI.
- **Registry resolution.** `gh:owner/repo[#path]` and `file://`
  registry URL parsers, `git archive` HTTPS fetch, install wired
  through registries; `aegis plugin update` + `aegis plugin search`
  round out the surface.
- **Canonical `skill-system` plugin** at `plugins/skill-system/`
  registers a `pre_turn` hook that lazy-loads filesystem skills + a
  `load_skill` MCP tool. Live integration test drives a real claude
  subprocess through the install → invoke loop.

### Driver visibility — parity slice 7 (SystemInit enrichment)

`SystemInit` carries optional `model`, `permission_mode`, `version`,
`available_commands` fields. Both substrates populate at boot:

- Claude `parse()` reads `system.init.model`,
  `system.init.permissionMode`, `system.init.claude_code_version`, and
  `system.init.slash_commands[].name`.
- `AcpSession.start()` emits a `SystemInit` immediately after
  `new_session` returns, with the agent name + version from
  `InitializeResponse.agent_info`. `AvailableCommandsUpdate` arrives
  later in the ACP timeline and surfaces as a follow-on `SystemInit`
  with only `available_commands` populated; consumers see two
  `SystemInit`s and can merge.

State `event_codec` round-trips every new field with
backward-compatible defaults.

This closes the 7-slice driver-visibility parity arc. The canonical
event surface now exposes every signal both substrates publish — what
the model is doing, what tools it invoked with what arguments on which
files with what diff, the running plan, mid-turn cost / mode / title
telemetry, and end-of-turn cost / stop_reason / per-model attribution.

### Driver visibility — parity slice 6 (mid-turn ContextUpdate)

New event types `ContextUpdate` + `CostUsage` are the canonical home
for mid-turn ACP telemetry that doesn't belong in the transcript:

- `UsageUpdate` (cost amount + context used/size) →
  `ContextUpdate(cost=CostUsage(…))`
- `CurrentModeUpdate` → `ContextUpdate(mode=…)`
- `SessionInfoUpdate` → `ContextUpdate(title=…)`

The renderer returns `None` for `ContextUpdate` so the pane skips it;
downstream subscribers (status bar, metrics observers) consume through
the standard event-observer surface — that wiring lands in a follow-on.
Claude has no equivalent — claude reports cost / size only at turn end
on `Result` (slice 5).

State `event_codec` round-trips cost/mode/title independently with
backward-compatible defaults.

### Driver visibility — parity slice 5 (Result enrichment)

`Result` event gains optional `stop_reason`, `ttft_ms`, `num_turns`,
`cost_usd`, `model_usage`, `permission_denials` fields. Each driver
populates whatever it surfaces (claude → all except cost is from
result.total_cost_usd; ACP → stop_reason from PromptResponse, cost
accumulated from mid-turn UsageUpdate.cost.amount, model_usage from
gemini's field_meta.quota.model_usage list).

The terminator line in the transcript grows from
`── done in 2.5s ──` to
`── done in 2.5s · $0.0042 · max_tokens ──` when the new fields fire.
Cost is shown only when > 0 (so claude-subscription turns stay
quiet) and `stop_reason` is shown only when non-default (so the
happy `end_turn` path stays silent).

State `event_codec` round-trips every new field with
backward-compatible defaults; legacy Result records still decode.

### Driver visibility — parity slice 4 (file-diff preview)

`ToolResult` now carries an optional `diff: (path, old_text, new_text)`
tuple that drivers populate for edit-shaped tool calls.

- ACP side: `session_update` walks `ToolCallProgress.content` for a
  `FileEditToolCallContent` block and captures `(path, old_text,
  new_text)` from it.
- Claude side: `ParserState` gains a `tool_diffs` dict; the `Edit`
  tool_use parser captures `(file_path, old_string, new_string)`, the
  `Write` parser captures `(file_path, "", content)` since Write
  overwrites. The matching tool_result attaches the cached diff.
- `render_event` shows a small unified preview when `diff` is
  populated and the call succeeded — trimmed common prefix/suffix,
  capped at 6 visible rows with a "… N more" footer, red `-` gutters
  for removed lines and green `+` for added. Failed edits still show
  the single-line `error …` form.

Real-CLI smoke against an opencode write of a 5-line file shows the
full added content live in the transcript:

```
✏️ write
  ┌ target.out
  │ + alpha
  │ + beta
  │ + gamma
  │ + delta
  │ + epsilon
  └
```

State `event_codec` round-trips the diff with backward-compatible
defaults.

### Driver visibility — parity slice 3 (AgentPlan blocks)

New canonical event `AgentPlan` + `PlanEntry` dataclass unifies
claude's `TodoWrite` tool input and ACP's `AgentPlanUpdate` notification.

- The claude `parse()` intercepts `tool_use(name="TodoWrite")` and
  emits `AgentPlan(entries=…)` instead of a generic `ToolUse`. Each
  entry's `content` + `status` (`pending` / `in_progress` /
  `completed`) flows through; priority defaults to `medium` (claude
  doesn't expose one).
- The ACP driver's `session_update` handler maps `AgentPlanUpdate` →
  `AgentPlan` with priority preserved.
- `render_event` grows a plan branch: `📋 Plan — N/M done` header
  followed by one row per entry with status glyphs (● completed,
  ◐ in_progress, ○ pending). High-priority entries bold their
  content; low-priority dim. Empty plans render `📋 (no plan)`.
- State `event_codec` round-trips with the natural shape; legacy
  records still decode.

Real-CLI smoke against an opencode planning turn: 4 distinct
`AgentPlan` events emitted (0/3 → 1/3 → 2/3 → 3/3 progress) with
proper glyphs interleaved with tool calls. The model's plan
revisions are now visible in real time instead of buried inside a
`⏺ TodoWrite(…)` blob.

### Driver visibility — parity slice 2 (chunk coalescing by message_id)

`AssistantText` / `AssistantThinking` now carry `message_id` (claude
from `assistant.message.id`, ACP from each chunk's `message_id`). A
new pure helper `aegis.render.coalesce_chunks` merges adjacent
same-`(type, message_id)` chunks into one event; any non-chunk event
(`ToolUse`, `ToolResult`, `Result`, …) breaks the run.

`replay_blocks` pipes its events through the coalescer before
rendering. An opencode session that persists ~116 thought-chunk
events under one message_id now renders as a single ✻ block on
resume instead of 116 separate lines. Live pane streaming was
unchanged — `_stream_append` already coalesced by kind for the
in-flight path.

Visible measurement (real opencode acp turn, file-read + write +
report):

- Raw events: **80**
- After coalesce: **9**

State `event_codec` round-trips `message_id` with backward-compatible
defaults; legacy persisted records still decode.

### Driver visibility — parity slice 1

Tool calls now read identically across all three drivers (claude
stream-json, gemini --acp, opencode acp) — every tool call carries
its semantic `kind`, `tool_call_id`, structured `raw_input`, and file
`locations`, and `ToolResult` correlates back via `tool_call_id` so
`kind` is available downstream. The TUI renderer picks a glyph by
kind (📖 read, ✏️ edit, ⌬ execute, 🔎 search, ✻ think, 🌐 fetch, ➡️
move, 🗑 delete, 🔄 switch_mode, ⏺ fallback) and shows a path tail
hint (`foo.py:42`) instead of the bare tool name.

Bug fixes:

- ACP failed tool calls were silently rendered as green ok lines —
  `is_error` is now derived from `ToolCallProgress.status == "failed"`.
- Gemini's PromptResponse usage was always zero because Gemini puts
  token counts in `field_meta.quota.token_count` (wire alias `_meta`),
  not in the canonical `usage` field — `AcpSession.send` now falls
  back to `field_meta.quota` when `usage` is None.

Spec: `docs/superpowers/specs/2026-05-28-aegis-driver-visibility-parity-design.md`.
Slice 2 (chunk aggregation by `message_id`) is next.

## [0.14.0] - 2026-05-28

### Workspace recovery: complete

`aegis` now restores the full previous workspace on relaunch — every
ConversationPane (claude-code via `claude --resume`; gemini and opencode
via ACP `loadSession`), every TerminalTab (re-spawned as a fresh shell
over its existing ledger), and every FileTab (re-opened at the saved
path). Both `Ctrl+Q` and crash exits persist a final snapshot so any
session_id latched mid-turn reaches disk and the next boot can resume.

Key wiring:

- `AegisApp.on_mount` loads `~/.aegis/state/workspace.json` once and
  threads the snapshot through `_resume_agent_tabs`, `_resume_terminals`,
  and `_resume_files` — so the default-spawn that fires when no agent
  tabs were resumable no longer clobbers terminals / files (a
  pre-existing bug that meant terminal-resume never actually worked).
- New `_boot_done` guard suppresses snapshot writes during the on_mount
  sequence so `self.theme = …` triggering `watch_theme → _refresh_tabbar`
  can't overwrite the saved roster before resume runs.
- `action_quit` now writes a final snapshot before teardown.
- `AcpDriver` advertises `supports_resume = True`; `AcpSession.start()`
  calls `conn.load_session(session_id=…)` instead of `new_session(…)`
  when a resume id is set. If the spawned agent doesn't implement
  `loadSession`, the resumed tab surfaces a clear ⚠ banner.
- New `WorkspaceFile(path, order, created_at)` schema entry; file
  tabs persist via `_write_snapshot` (filtering FileTab panes) and
  restore via the existing `_open_file_tab` path. Dirty buffers and
  cursor positions intentionally NOT preserved — file tabs are
  viewers, not long-lived sessions.

### Model registry: YAML-backed + auto-refresh

The hardcoded `aegis.budget.prices.PRICES` dict and the substring-pattern
`context_window_for` function are gone — both now derive from a single
canonical YAML at `src/aegis/data/models.yaml`, served by a new
`aegis.models` registry module. At CLI boot, `aegis` fires a best-effort
background fetch of
`https://raw.githubusercontent.com/apiad/aegis/main/src/aegis/data/models.yaml`
into `~/.cache/aegis/models.yaml` (24h TTL). The cache wins over the
bundled file on next load — so updating prices or adding new models is
a single PR to `main`, no release required. Cache failures (404, HTML
body, partial download) never corrupt the local copy: the fetcher
parse-validates before atomic replace, and a corrupt cache silently
falls back to the bundled YAML.

Public surface:

- `aegis.models.get_prices(provider, model)` — exact + alias match,
  raises `UnknownPriceError` on miss (preserves the legacy
  `prices.lookup` contract).
- `aegis.models.get_context_window(harness, model)` — exact, then
  alias, then `context_window_patterns` substring fallback, then
  provider default; 0 for unknown providers.
- `aegis.models.models_for(provider)` — `(name, label)` pairs powering
  the picker.
- `aegis.budget.prices` is a thin backward-compat shim over the
  registry; existing callers (`cost.compute`, queue manager, budget
  evaluator) keep working unchanged.

### Registry-backed model picker in `AddAgentModal`

The Add-Agent modal's model field is now a `Select` populated from
`aegis.models.models_for(<provider>)`. Switching providers repopulates
the dropdown; picking `<custom>` reveals an Input for any arbitrary
model name. `ModelEntry` gains an `aliases` list (so `claude-opus-4-7`
and `opus` resolve to the same prices) and an optional `label` for the
"opus → claude-opus-4-7" picker subtitle.

### Refresh tooling

- `scripts/refresh-models.py` regenerates `models.yaml` from
  `https://models.dev/api.json` (the catalog OpenCode itself consults
  per opencode.ai/docs/models). Curation lives at the top of the script
  (CLAUDE_CODE / GEMINI / OPENCODE lists). `--diff` previews,
  `--apply` writes.
- `aegis models refresh` synchronously refetches the GitHub raw URL +
  reloads the in-memory registry (use when you don't want to wait for
  the 24h background TTL). `aegis models clear` deletes the local
  cache. `aegis models list [provider]` prints exactly what aegis
  currently sees.

### Model catalog corrections

The bundled catalog regenerated from models.dev surfaces several
inaccuracies in the prior hardcoded table:

- **Claude Opus 4.7 is $5 / $25 per MTok**, not the legacy Opus 4.1
  $15 / $75. A 3× cost-reporting error in earlier 0.13.x sessions.
- **Claude Sonnet 4.6 has a 1M context window**, not 200k.
- **Gemini lineup:** `gemini-3-pro-preview`, `gemini-3.5-flash`,
  `gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-3.1-flash-lite` —
  model IDs match what `ai.google.dev` publishes.
- **OpenCode** entries now use the `<vendor>/<model-id>` form opencode
  writes in its own config, sourced from the same models.dev provider
  IDs: `anthropic/claude-{opus-4-7, sonnet-4-6, haiku-4-5}`,
  `google/gemini-{3-pro-preview, 3.5-flash, 2.5-pro, 2.5-flash}`,
  `moonshotai/{kimi-k2.6, kimi-k2-thinking, kimi-k2-0905-preview}`,
  `minimax/MiniMax-{M2.7, M2.1, M2}`, `deepseek/deepseek-{v4-pro,
  v4-flash, chat, reasoner}`, `alibaba/{qwen3.7-max, qwen3-coder-plus,
  qwen3.6-plus}`.

The pre-existing bare `kimi-k2.6` slug is preserved as an alias of
`moonshotai/kimi-k2.6` so existing `.aegis.yaml` files don't break.

Parser hardening: `cache_hit` / `cache_write` are now optional in the
YAML (many providers don't publish them); missing fields default to 0
and `thinking` falls back to `output`. Pre-fix, parsing raised
`KeyError` on Moonshot / MiniMax / DeepSeek rows that omit
`cache_write`.

### Live cost segment in the status line

The status line gains a USD cost segment between the ctx % and the
tool counter, recomputed every render from the running token tallies
against the rate card. Adaptive formatting keeps it short:

```
↑12.0k (45% cached) ↓3.1k · ctx 12k (6%) · 12.3¢ · ⚒ 4 · 3s / 1m12s
↑1.2M (60% cached) ↓45k · ctx 1.2M (60%) · $5.43 · ⚒ 28 · 4s / 18m02s
```

Sub-cent → `X.Y¢`, 1¢–99¢ → `N¢`, ≥$1 → `$X.XX`. Unknown model or
lookup failure drops the segment silently.

`SessionMetrics` gains `c_cache_write` (tracking `cache_creation`
tokens separately from `cache_read`, billed at different rates) plus
`provider` / `model` strings that drive the lookup, and five
`@property` accessors mapping internal counters to the attribute
names `aegis.budget.cost.compute()` reads — so the same registry
path powers both per-turn budget enforcement and the live status
line.

### Fixes

- **ACP usage mapping.** Gemini and OpenCode sessions were rendering
  0 / 0 / 0 / 0 for every status-line metric: the driver populated
  `Result.input_tokens` / `Result.output_tokens` as bare fields from
  the legacy `field_meta["quota"]["token_count"]` path but never set
  `Result.usage`, and `SessionMetrics.commit` reads `ev.usage`
  exclusively. The ACP SDK has had a structured
  `PromptResponse.usage` (`acp.schema.Usage`) with
  `input_tokens` / `output_tokens` / `cached_read_tokens` /
  `cached_write_tokens` / `thought_tokens` since the protocol added
  it — the driver now reads it directly and builds a `TokenUsage`
  with `thought_tokens` folded into `output` (every provider aegis
  surfaces today bills thinking at the output rate).

## [0.13.0] - 2026-05-27

### MCP config-edit surface

Spawned agents can now mutate `.aegis.yaml` through the same
comment-preserving, validated, atomic-write path the `aegis config`
CLI uses — 12 new MCP tools surfaced uniformly to every spawned
harness. Additive paths hot-register on the live `QueueManager` /
agent map / plugin loader so the "create queue → enqueue to it" loop
works within a single `aegis serve` session; removes persist to YAML
but defer effect to next restart, signalled via the return-value
`restart_required_for` field.

Read tools (4):

- `aegis_config_show` — full parsed `.aegis.yaml`; telegram token
  redacted to `<set>`/`<unset>`.
- `aegis_config_list_agents` — `[{slug, harness, model, effort,
  permission}, …]`.
- `aegis_config_list_queues` — `[{name, agent, max_parallel,
  budgets}, …]`.
- `aegis_config_list_schedules` — `[{name, cron, enabled, workflow},
  …]`.

Write tools (8) — all wrapping the corresponding `aegis.config.edit`
helper:

- `aegis_config_add_agent(slug, harness, model, effort?, permission?)`
  — **live** (registers on the agent map).
- `aegis_config_remove_agent(slug)` — persisted; restart required.
- `aegis_config_add_queue(name, agent, max_parallel, budgets?)` —
  **live** (registers on `QueueManager`).
- `aegis_config_remove_queue(name)` — persisted; restart required.
- `aegis_config_add_plugin_dir(path)` — **live** (re-runs
  `import_plugins` so any new `@workflow` registers immediately).
- `aegis_config_remove_plugin_dir(path)` — persisted; restart
  required.
- `aegis_config_set_schedule_enabled(name, enabled)` /
  `aegis_config_toggle_schedule_enabled(name)` — live; the existing
  `ReloadWatcher` picks the change up.

Every write returns
`{ok, live, restart_required_for, [note]}`. Validation failures
(unknown harness, duplicate slug, queue referencing a missing agent)
bubble up as `{error: ...}` with the same wording the human sees at
`aegis config …`. A per-server `asyncio.Lock` serializes writes; the
existing `_atomic_write` (tempfile + rename) keeps the on-disk file
well-formed under concurrent calls. Out of scope in v1:
`set_telegram`, `set_default_agent`, fully-live removes, dry-run
mode, and groups/remotes (no `aegis.config.edit` helpers yet).

Spec: `docs/superpowers/specs/2026-05-27-mcp-config-edit-design.md`.
Plan: `docs/superpowers/plans/2026-05-27-mcp-config-edit.md`.

### Live context-size meter

The status-line metrics widget gained a `ctx Nk (P%)` segment showing
the most recent turn's authoritative `true_input` against the model's
context window, alongside the existing cumulative `↑` total. While a
turn is in flight, `p_in` (the monotonic max of streamed assistant
usages) drives the live value; at turn end the committed
`result.usage.true_input` takes over. Window comes from a hardcoded
`context_window_for(harness, model)` map — Claude Opus 4.x at 1M,
Sonnet/Haiku 4.x at 200k, Gemini at 1M, anything with `1m` in the
model name at 1M, OpenCode 200k. Unknown harness suppresses the
segment.

## [0.12.0] - 2026-05-27

### BREAKING

- **`.aegis.py` removed.** `.aegis.yaml` is now the single config
  substrate. Migration: rewrite your imperative `Agent(...)` /
  `queues = {...}` / `telegram_token = ...` lines as YAML sections
  (see [Configuration](docs/configuration.md)). `find_project_root`
  keys off `.aegis.yaml`; any `.aegis.py` in the tree is ignored.
- **`aegis init` retired.** Bootstrap paths now: launch `aegis` in
  an empty directory (the TUI opens the ConfigPanel — press `a` to
  add an agent), or use the scriptable CLI verbs (`aegis config
  agent add <slug> --provider <…> --model <…>` writes a minimal
  `.aegis.yaml`).

### `aegis config` CLI surface

Scriptable, idempotent subcommands for every authorable section of
`.aegis.yaml`. Each writing verb routes through ruamel.yaml so
existing comments and key order are preserved, validates the
prospective body via `yaml_loader.load_config` before persisting, and
fails loud on invalid input (the on-disk file is unchanged):

- `aegis config show [--json]`
- `aegis config agent list / add <slug> --provider --model
                                       [--effort] [--permission] /
                            remove <slug>`
- `aegis config queue list / add <name> --agent --max-parallel
                                       [--budget …]+ /
                            remove <name>`
- `aegis config telegram show / set [--token --chat-id --auto-prompt
                                    + matching --clear-* variants]`
- `aegis config default-agent <slug>`
- `aegis config plugin-dir list / add / remove`

`--budget` format: `usd:1.00:1h` or `output_tokens:500000:1h`
(repeatable).

### TUI ConfigPanel

New tab type alongside `ConversationPane` / `FileTab` / `TerminalTab`.
Stacks four sections — default-agent + agents table, queues table,
telegram block (token redacted), plugin_dirs list — and re-reads
`.aegis.yaml` on each refresh.

- **Boot-into-panel.** Launching `aegis` in a directory with no
  `.aegis.yaml` no longer refuses to start. The TUI mounts the panel
  as the only tab, status bar nudges you to add an agent.
- **Mid-session.** `F2` opens (or focuses) the panel from any other
  tab. `Ctrl+,` was the original binding but most terminals don't
  deliver it distinctly from `,`.
- **AddAgentModal.** Press `a` on the panel → modal with
  slug/provider/model/effort/permission fields, validates through
  the same `add_agent` helper the CLI uses, refreshes on save.

### File picker — keyboard nav + bypass on unique match

- Up/Down/PgUp/PgDn move the highlight while focus stays in the
  Input (priority bindings).
- Top match is always preselected after each filter pass — Enter
  opens it without arrow keys.
- Escape is now a priority binding so the Input can't swallow it.
- Indexer poll is one-shot; was running every 150ms forever and
  clobbering your typed query.
- Ctrl+click on a backtick token bypasses the picker entirely when
  the token resolves to a unique indexed file (otherwise falls back
  to the prefilled picker, whose dismiss path now actually opens
  the file — the previous `push_screen` call dropped the result).

### File viewer — cancel-edit confirm bar

Escape in edit mode with unsaved modifications now shows a
`⚠ unsaved edits — [d] discard / [esc] keep editing` bar and parks
the TextArea read-only so the bar's keystrokes don't get typed into
the buffer. Clean buffer still exits edit mode silently.

## [0.11.2] - 2026-05-26

### File picker improvements

- Background `FileIndexer` (watchdog + `os.walk`) starts on app load — picker
  opens instantly instead of blocking on `rglob`. Ships its own comprehensive
  ignore list (`.git`, `__pycache__`, `.venv`, `node_modules`, `*.pyc`, etc.);
  does not parse `.gitignore`. Live-updates as agents create or delete files.
- `FilePickerModal` reads from `FileIndexer` when available; falls back to
  synchronous walk in test environments without a full `AegisApp`.
- `CopyableBlock`: click = copy text (restored); ctrl+click = open file from
  backtick token. Multiple tokens → `_TokenChooser` lets you pick which one.
  Tooltip updated to `"click to copy | ctrl+click to open file"` when tokens
  are present.

## [0.11.1] - 2026-05-26

### File viewer/editor

- `FileTab` — new TUI tab type for viewing and lightly editing any file with
  syntax highlighting (tree-sitter via `textual[syntax]`).
- Ctrl+O opens a fuzzy `FilePickerModal` with typeahead over the current
  working directory (up to 5000 entries).
- Clicking any backtick-wrapped token in an agent response opens the file
  picker pre-filled with that token.
- MCP tool `aegis_view_file(path)` lets agents surface a file to the operator
  mid-task; focuses an existing tab if the same path is already open.
- VIEW mode (default): read-only; 2s mtime polling auto-reloads on disk
  changes.
- EDIT mode (`e`): writable; disk changes show a warning bar with `[r]` reload
  / `[k]` keep options; Ctrl+S saves; Esc returns to VIEW.

## [0.11.0] - 2026-05-26

### Telegram renderer + correctness (buckets B+D from the v0.10 critique)

- Replace MarkdownV2-escape-everything render path with HTML parse mode.
  Worker replies with fenced code, bold, italic, blockquotes, links now
  render natively instead of as literal backslashes.
- Greedy chunker; replies >3 parts spill to a `.md` attachment with a
  500-char peek caption (uses new `sendDocument`).
- Status message becomes a live per-turn ticker — edits on tool-use
  boundaries instead of every 2s. Tool-call activity is now visible.
- Multi-observer migration: TUI and Telegram both register via
  `add_event_observer` / `add_state_observer`; two frontends can
  observe the same session without clobbering.
- New `add_close_observer` on `AgentSession`; `_active` clears on any
  session-close path.
- Telegram update offset persists across restart.
- Tactical fixes: send_message=None guard, refresh-loop exceptions
  caught and logged.

### New dependency
- `markdown-it-py>=3.0`

## [0.10.0] - 2026-05-26

### Added
- **Telegram substrate command surface.** Nine new chat commands
  reach every existing substrate from the phone:
  - `/queue list` + `/queue show <name>` — local-only (no cross-host
    queue endpoint yet).
  - `/schedule list [@peer]` + `/schedule show <name> [@peer]` +
    `/schedule run <name>` (local-only fire-now).
  - `/budget list [@peer]` + `/budget show <queue> [@peer]`.
  - `/peers` — list configured remotes with reachability probe.
  - `/help` + `/help <name>` — registry-driven.
- **Command registry** in `src/aegis/telegram/commands.py`. The five
  existing verbs (`/new`, `/close`, `/interrupt`, `/agents`,
  `/sessions`) migrated into the same registry; single source of
  truth for `/help`.
- **`@<peer>` cross-host syntax** parsed by the dispatcher. Each
  handler decides whether to honor it; commands that don't support
  cross-host return a clear error.
- **Plain-text output by default; tabular data in fenced code
  blocks** for proper monospace alignment on mobile. No
  MarkdownV2-escape gymnastics in any new command.

### Changed
- `TelegramFrontend.__init__` grows `bridge` and `cfg` positional
  params. Existing `aegis serve` wire-up updated; no external API
  change.

## [0.9.0] - 2026-05-26

### Added
- **Per-queue budgets.** Each queue may declare one or more
  `(constraint, window)` ceilings (USD or output-token) over a
  rolling window. New `aegis_enqueue` calls are rejected with a
  structured error when admitting the task would push the queue
  over any of the declared budgets; ALL budgets must allow. Rejection
  names every blocked constraint and an `unblock_at` ETA.
- **Cost accounting.** Existing per-queue JSONL audit now carries a
  `cost` field on every `completed` and `failed` record:
  `{usd, input_tokens, output_tokens, cache_hit_tokens,
  cache_write_tokens, thinking_tokens}` computed from
  `SessionMetrics` (committed c_in/c_out/c_cached counters) +
  a static per-(provider, model) price table at
  `src/aegis/budget/prices.py`. Unknown models record
  `cost: {error: "unknown_model"}` without crashing the finalizer.
  Failed workers count toward budget — they burned tokens too.
- **`BudgetExceeded` typed exception** for the workflow engine:
  `engine.enqueue` raises with the full Decision attached so
  workflow Python can choose a retry strategy.
- **`aegis_budget_status` MCP tool** with `target=None` local and
  `target="<peer>"` cross-host via the new `GET /remote/v1/budget`
  and `GET /remote/v1/budget/<queue>` HTTP endpoints.
- **`aegis budget` CLI** — `list` (one-line summary per queue) and
  `show <queue>` (full Decision with per-budget rows). `--remote
  <peer>` on both.

The TUI strip + dashboard band described in the spec are
**deferred to v0.9.1**.

Spec: `docs/superpowers/specs/2026-05-25-aegis-per-queue-budgets-design.md`.

## [0.8.1] - 2026-05-25

### Fixed

Three issues in the v0.8.0 wire-callback path that together prevented
callbacks from working in any documented configuration:

- **`RemotePlaneSpec` now carries a `peer_name` field.** v0.8.0
  `cli.py` read it via `getattr(..., None) or "this-serve"`, but the
  dataclass had no such field — so every outbound callback identified
  the sender as the literal string `"this-serve"`, which no real
  receiver's `remotes:` map names. Round-trip was 100% miss.
- **`aegis_enqueue(target=…)` now defaults `callback` to False**
  (matching v0.7 fire-and-forget semantics). v0.8.0 made it default
  True, which silently broke pre-existing agent prompts that called
  the tool against a remote target without specifying callback —
  those calls began returning an error when this serve had no
  `remote_plane` configured. The signature also widened from
  `callback: bool = True` to `callback: bool | None = None` so the
  default can be context-sensitive (True for local, False for
  remote).
- **Loud rejection at MCP-tool boundary** when `callback=True` is
  set on a remote target and any of `remote_plane.peer_name` /
  `remotes[target].peer_name` / `remote_plane` block is missing.
  v0.8.0 silently sent `callback_to=None` on the wire in those cases
  and the receiver's observer dropped without error.

Also:

- **Callback observer now holds a strong reference** to every
  in-flight `asyncio.create_task` and discards on completion via
  `add_done_callback(set.discard)`. v0.8.0 fire-and-forget tasks
  could be garbage-collected mid-await under burst load, dropping
  callbacks without a log line. (Python docs explicitly warn about
  this pattern.)

Deployment behavior: fire-and-forget enqueues continue to work
unchanged. Callback-using deployments need `remote_plane.peer_name`
set in `.aegis.yaml` on the caller's side (and the matching
`remotes.<peer>.peer_name` on the caller's side already; symmetric
on the receiver). The MCP-tool error returned when something is
missing now points at the exact missing field.

## [0.8.0] - 2026-05-25

### Added
- **Wire callbacks for remote queues.** `aegis_enqueue(target=…, callback=True)` now actually delivers the worker's final message to the originating agent's inbox once the remote task terminates. Symmetric peers config (both sides define each other in `remotes:`); RemoteSpec gains an optional `peer_name` field that controls the `callback_to` round-trip. Best-effort, no retry, log+drop on miss; receiver's queue JSONL records every callback attempt.
- **Remote schedule control plane.** Five new endpoints under `/remote/v1/schedule` (PUT push, GET list/show, DELETE remove, GET logs); five matching `aegis_schedule_*` MCP tools (push/list/show/remove/logs, each with optional `target=` for cross-host); CLI `aegis schedule push --to <peer>` and `--remote <peer>` flag on inspection verbs. Pushed schedules land in the receiver's `.aegis/schedules/<name>.yaml` overlay folder with a `# pushed_from:` provenance comment; the v0.6 hot-reload watcher picks them up and they become indistinguishable from native schedules. Source classification (`inline` / `overlay` / `pushed`) is surfaced in list + show responses.

Spec: `docs/superpowers/specs/2026-05-25-aegis-remote-callbacks-schedule-control-design.md`.

## [0.7.1] - 2026-05-25

### Changed
- **Remote-plane public surface rewritten** to drop the
  Telegram-as-default-return-channel framing that crept in from the
  design spec. The remote plane has no built-in return channel; the
  `callback_note` string returned to the calling agent now reads
  *"no wire return channel in v1; completion behavior is whatever
  the receiving serve is configured to do"*. README, docs/remote.md,
  docs/index.md, docs/roadmap.md, docs/configuration.md, and the
  `aegis_enqueue` docstring rewritten in the same voice. Example
  URLs are now neutral tailnet IPs.
- No code-behavior changes — only one user-visible string (the
  `callback_note`) and the `aegis_enqueue` docstring. The wire
  protocol, queue semantics, and config schema are unchanged from
  0.7.0.

## [0.7.0] - 2026-05-25

### Added
- **Remote plane.** Server-to-server enqueue over HTTP. `aegis serve`
  exposes a second HTTP plane (distinct from the loopback MCP plane),
  bound to whatever address you want it reachable from, that other
  `aegis serve` instances can POST into. `aegis_enqueue` grows an
  optional `target=` parameter that routes the call to a configured
  remote's `/remote/v1/enqueue`; the remote enqueues into its own
  `QueueManager` (recorded with `enqueued_by="remote:<from>"`) and
  runs the worker on its own filesystem under its own agent profiles.
  In v1 there is **no wire return channel** — completion behavior is
  whatever the receiving serve is configured to do on queue
  completion; the calling aegis is not notified over the wire. Two
  new top-level sections in `.aegis.yaml`: `remotes` (outbound peers;
  `url` plus optional `token`; per-name overlay files at
  `.aegis/remotes/<name>.yaml` with fail-loud collision detection)
  and `remote_plane` (inbound bind address + optional
  `accept_tokens` bearer allowlist + optional `accept_from`
  source-IP allowlist; gates compose with AND; default off). All
  failure paths return clear, distinguishable error dicts to the
  calling agent — no silent fallback to local enqueue. Recommended
  deployment binds the plane to a private overlay network (Tailscale,
  Headscale, WireGuard, VPN) so the network itself acts as the
  outermost trust boundary; tokens and IP allowlists are
  defense-in-depth knobs on top. Docs: `docs/remote.md`.

## [0.6.0] - 2026-05-25

### Added
- **Agent groups.** Sixth coordination primitive: named committees
  of agents with one in-flight broadcast slot, a four-field broadcast
  contract (`objective`, `output_format`, `tool_guidance`,
  `boundaries`), `wait_all` and `wait_any` waiters (the latter with
  passive loser cancellation via `group:<name>/cancel:<id>` inbox
  envelopes), four built-in reducers (`concat`, `join_by_handle`,
  `last_wins`, `majority_vote`) plus `register_reducer` for custom
  reductions, append-only JSONL audit per group under
  `.aegis/state/groups/<name>.jsonl` with on-boot replay that ignores
  torn trailing lines. Nine MCP tools (`aegis_group_spawn`,
  `aegis_group_spawn_mixed`, `aegis_group_broadcast`,
  `aegis_group_wait_all`, `aegis_group_wait_any`, `aegis_group_status`,
  `aegis_group_dissolve`, `aegis_group_rename`,
  `aegis_group_move_member`). Mirror surface on `WorkflowEngine`
  (`spawn_group` / `broadcast` / `wait_all` / `wait_any` /
  `dissolve_group` / `rename_group` / `move_member`) plus the
  `engine.ephemeral_group(profiles=[…])` context manager for
  one-shot committees. YAML configuration: `groups:` section in
  `.aegis.yaml` with `defaults:` and `presets:`, drop-in overlays at
  `.aegis/groups/<name>.yaml`, preset-name collisions fail loud.
  `aegis_group_spawn_mixed(preset=...)` resolves presets from
  config. TUI surface: `GroupTabState` with aggregate-state emoji
  (`✓` / `⏳` / `⚠` / `⛔`) and `GroupDashboard` render with three
  panels (Members, Current broadcast, Recent broadcasts).
- **Scheduler substrate.** Cron-style scheduled workflow execution
  inside `aegis serve`. Declarative in `.aegis.yaml` under a top-level
  `schedules:` section; drop-in overlays under `.aegis/schedules/<name>.yaml`
  merge into the table with fail-loud conflict detection. Each entry
  declares `workflow`, `args`, a trigger (`cron` or `fire_at`), a
  `lifecycle` (`forever`, `once`, `{fires: N}`, `{until: <iso>}`),
  `on_overlap` (`skip` / `queue` / `kill`), and optional `notify` /
  `timeout` / `enabled` knobs. A single asyncio tick loop walks the
  table every 60 s, dispatches eligible entries through the workflow
  runner, and appends lifecycle events (`fire_requested` /
  `fire_completed` / `fire_failed`) to `.aegis/state/schedules/<name>.jsonl`.
  A derived snapshot at `.aegis/state/schedules.snapshot.json` carries
  the next-fire-time + in-flight flag per schedule for dashboards.
  On-boot replay rebuilds `fire_count` from the JSONL, closes dangling
  `fire_requested` records as `failed:interrupted`, and flags
  past-due fires for a single backfill.
- **Built-in workflows.** `prompt(agent, text)` spawns an agent, sends
  one message, closes; `enqueue(queue, payload, callback=false)` is
  the canonical scheduler→queue handoff.
- **`aegis schedule` CLI.** `list / show / run / enable / disable / logs`.
  `enable` / `disable` go through a comment-preserving ruamel.yaml
  editor so operator-curated YAML survives automation.
- **Hot reload.** A watchdog observer over `.aegis.yaml` and the
  overlay folders re-reads the config on every edit and atomic-swaps
  the running scheduler's schedule table. Parse errors keep the prior
  config intact and append a `reload_failed` record to
  `.aegis/state/aegis_events.jsonl`.

Spec: `docs/superpowers/specs/2026-05-25-aegis-scheduler-design.md`.

## [0.5.1] - 2026-05-23

### Fixed
- `tests/test_cli.py::test_version_flag_prints_and_exits` and
  `tests/test_cli_clean_flag.py::test_clean_flag_shows_in_help` both
  failed on CI for the v0.5.0 tag (the former hard-coded the prior
  version string; the latter assumed no ANSI escapes in Typer/Rich
  help output, which CI runners trigger via `FORCE_COLOR=1`).
  v0.5.0 was tagged but never published to PyPI as a result — 0.5.1
  is the first release of the 0.5.x line.

## [0.5.0] - 2026-05-23

### Added
- **Live terminals.** Fifth coordination primitive: a real PTY-backed
  shell (bash or zsh) that any agent or Alex can spawn, run commands
  on, send raw keystrokes to, read history from, and subscribe to.
  Command boundaries are detected from [OSC 133 shell-integration
  markers](https://gitlab.freedesktop.org/Per_Bothner/specifications/blob/master/proposals/semantic-prompts.md);
  every finalized command is appended to a JSONL ledger and fires
  a `✉ from term:<name>` inbox notification (with cmd / exit code /
  duration / stdout tail) to every subscriber except the writer.
  Eight MCP tools (`aegis_term_spawn / list / run / keys / read /
  subscribe / unsubscribe / close`). TUI surface: `Ctrl+E` opens
  a `term:<name>` tab with per-command blocks; the input bar has
  `run` (Enter submits a command) and `raw` (`Ctrl+K` toggles —
  every keystroke goes straight to the PTY) modes. State at
  `.aegis/state/terminals/<name>/` (meta.json + ledger.jsonl +
  raw.log + shell rcfile); `aegis --resume` re-spawns saved
  terminals as fresh shells over their existing ledger, and any
  commands that were in flight are marked `killed_by_restart: true`.
  Spec: `docs/superpowers/specs/2026-05-21-live-terminals-design.md`.
  Docs: `docs/terminals.md`.
- **Workflow catalog v1.** Four seed workflows under `aegis.workflows`:
  `brainstorm_to_spec` (interactive Q/A → spec doc), `execute_plan`
  (parse plan markdown → dispatch implementer per task with durable
  resume), `review_branch` (parallel multi-reviewer fan-out → markdown
  report), `tdd_cycle` (three-phase predicate-driven loop). Engine
  gains `ask_human`, `spawn`/`close`, `checkpoint`/`resume_state`,
  `bash_predicate`, `parallel`, `config`, `host`, `workflow_id`.
  Runner becomes a long-lived class owning background workflow tasks
  with a JSONL ledger at `.aegis/state/<id>/`; `aegis_run_workflow`
  MCP tool is now non-blocking. New tools `aegis_workflow_status` and
  `aegis_workflow_cancel`; new CLI commands `aegis workflow status`
  and `aegis workflow cancel`. Spec:
  `docs/superpowers/specs/2026-05-22-workflow-catalog-design.md`.
  Docs: `docs/workflows.md`.
- **Session persistence.** `aegis` resumes the last workspace by default;
  `aegis --clean` opts out. Per-tab event logs + workspace.json live under
  `.aegis/state/`. Tabs whose drivers don't support session resume
  (currently Gemini, OpenCode) are skipped with a startup banner.
- **Shared canvas.** Third coordination primitive after queues and
  inbox handoffs: a markdown file multiple agents can read, write
  sections of, and subscribe to. Writes fire `✉ from canvas:<name>`
  inbox notifications to every other subscriber with diff math + a
  preview — same delivery channel as queue callbacks and handoffs,
  zero new TUI. Six MCP tools (`aegis_canvas_open / read /
  write_section / append_to_section / subscribe / unsubscribe /
  list`); section ownership is by convention only in v1, ledger
  records who wrote what. State at `.aegis/state/canvases/<name>/`;
  the markdown file lives wherever the caller points it. Spec:
  `docs/superpowers/specs/2026-05-21-shared-canvas-design.md`. Docs:
  `docs/canvas.md`.

## [0.4.0] - 2026-05-21

### Added
- **Queue dashboard.** Always-on one-line strip above every
  conversation's status bar (per-queue depth + most recent worker;
  adaptive format for 1 / 2–3 / 4+ queues) plus a `Ctrl+D` modal
  dashboard with `QUEUES / IN-FLIGHT / QUEUED / RECENT` bands and an
  inline `DetailPanel` showing payload, lifecycle, and a live
  assistant-text tail. `↑↓` move, `>` jumps to the worker's tab,
  `Esc` closes. Backed by a new `QueueDigest` aggregator subscribed
  to a push-based `QueueManager.subscribe()` hook (committed-state
  observability; observer exceptions never poison the substrate).
- **Inbox visibility in the TUI.** When a handoff, queue callback,
  Telegram message, or any other inbox message lands on an agent, the
  pane mounts a distinct `✉` block in the transcript before the agent
  reacts — sender / task / status / timestamp header plus up to 4 body
  lines (truncation footer if longer). New
  `AgentSession.on_inbox` observer slot fires synchronously on every
  `deliver()`, idle or mid-turn. Pure renderer
  `render.render_inbox_block(msg, colors)`.

### Fixed
- App-level `escape` priority binding no longer swallows modal-dismiss
  presses — `action_interrupt` dismisses a pushed `ModalScreen`
  before falling through to pane interrupt. Previously, pressing
  `Esc` to close the agent picker or queue dashboard was a silent
  no-op.
- Queue strip no longer sits flush against the model/permission
  status line — 1-row transparent margin separates the two panel
  bands.

## [0.3.0] - 2026-05-21

First public PyPI release as `aegis-harness`. Distribution name is
`aegis-harness`; the importable package is still `aegis`.

### Added
- **Multi-provider parity via ACP.** Gemini and OpenCode drivers rewritten
  on the official Agent Client Protocol Python SDK
  (`agent-client-protocol >= 0.10`). Multi-turn, streaming, cancellation,
  and per-session MCP injection are now identical across `claude-code`,
  `gemini`, and `opencode`.
- **Per-provider config classes** (`ClaudeCode`, `GeminiCLI`, `OpenCode`)
  in `aegis.config`. Legacy flat `Agent(harness=..., model=..., ...)`
  shape still works via a back-compat validator.
- **Task queues + workflows.** `aegis_enqueue` / `aegis_task_status` MCP
  tools, `QueueManager` (FIFO + max-parallel + substrate-deterministic
  dispatch + JSONL replay), `InboxRouter` with universal sender tagging,
  `@workflow` decorator + `WorkflowEngine` runtime, `aegis workflow
  list/run` CLI, `aegis_run_workflow` MCP tool.
- **Headless mode.** `aegis serve` runs SessionManager + MCP plane without
  a TUI, with an optional Telegram front-end (`/new`, `/close`,
  `/interrupt`, `/<handle> …`, bare-text routing). Configured via
  `telegram_token` / `telegram_chat_id` / `auto_add_to_telegram_prompt`
  in `.aegis.py`. systemd unit template at `scripts/aegis-serve.service`.
- **`aegis init` wizard.** Rich-powered interactive wizard that detects
  installed agent CLIs, walks through agent + queue setup, and refuses
  to clobber an upstream `.aegis.py` without `--force`.
- **TUI polish.** Per-block click-to-copy with hover tooltip, inline
  `WorkingIndicator` (spinner + rotating verb + elapsed timer) mounted
  inside the transcript, glued `ToolUse`↔`ToolResult` blocks,
  max-variety alliterating handle generation (no laureate or adjective
  reuse, letter cycling).
- **OIDC release workflow.** `.github/workflows/release.yml` publishes
  to PyPI on `v*` tag push using PyPI trusted publishing — no token
  stored in the repo.
- **Expanded docs.** New pages for Drivers, Queues, Workflows, the MCP
  plane, and an auto-generated API reference via mkdocstrings.

### Changed
- Distribution renamed from `aegis` to `aegis-harness` (the name `aegis`
  was already taken on PyPI). Import path is unchanged.
- README + docs site rewritten for the multi-provider surface; old
  Phase 1/1.5/2 framing replaced with a current-capability summary.
- Removed `legacy/` (sidelined FastMCP prototype) and `notes/`
  (scratch markdown). Git history preserves both.

### Fixed
- ACP driver: workaround for an upstream SDK race in `Connection.__init__`
  that was killing every Gemini/OpenCode session on startup.
- ACP driver: measure `duration_ms` locally in `send()` (the final
  status line was always showing 0.0s).

## [0.2.0] - 2026-05-18

### Added
- MCP plane (slice 1): a shared FastMCP HTTP server owned by aegis;
  spawned agents are injected strict + primed and get an `aegis_meta`
  orientation tool.
- MCP plane (slice 2): `aegis_list_sessions` / `aegis_list_agents` /
  `aegis_handoff` (fire-and-forget inter-agent context transfer);
  per-pane self-reported handle baked into the priming so each agent
  knows who it is and passes that as `from_handle`.

### Fixed
- Driver: large `tool_result` payloads (e.g. reading a SOUL.md-sized
  file) no longer silent-hang a turn. `create_subprocess_exec` now
  uses a 16 MiB `StreamReader` buffer (root cause: 64 KiB default was
  too small for legitimate lines), and `_pump_stdout` has a
  `try/finally` so the stream-closed sentinel always fires. Tool-result
  display is capped at 100 chars. Regression tests cover both
  guarantees.

## [0.1.0] - 2026-05-18

First tagged release — a usable, personal-infrastructure-grade meta-harness.

### Added
- CLI driver: runs Claude Code via `claude -p` stream-json (bidirectional,
  no log scraping); agent profiles from a Python `.aegis.py`.
- Full-screen Textual TUI replacing the line REPL.
- Multi-tab: N independent agent sessions, a sideways-scrolling tab bar,
  per-tab agent profiles, an `AgentPicker` modal, generated handles
  (`adjective-laureate`), cross-tab signalling (state dot + sticky `*` +
  bell).
- Theme engine (Textual-native) with the default **Ink** theme; themes are
  drop-in.
- Live status-line metrics: true input (incl. cache) with cached %, output,
  tool calls, turn / session time; provisional while streaming, exact at
  turn end.
- Lazy session start (harness spawns on first message, not tab open).
- `aegis --version`.

### Notes
- Not general-public-ready; runs from source via `uv`, drives a local
  `claude` CLI. The earlier FastMCP workflow-engine prototype is preserved
  under `legacy/`, unbuilt.
