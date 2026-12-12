---
title: Commands
kind: concept
when: looking up an aegis slash command or command-line subcommand, or installing shell tab completion
hints:
  - Type / in the composer to see every command this session takes. #slash-commands
  - Every aegis tool is also a shell command: aegis call <tool> key=value. #tools-from-an-agent-s-shell
  - Install shell tab completion with aegis completions install. #shell-completions
---

aegis has two sets of commands: slash commands typed in a session's message
box, and subcommands of the `aegis` program in a shell. A slash command that
is not aegis's goes to the session's harness as typed, so Claude Code's own
commands, such as its /compact, still work. Where both have a command of the
same name, aegis's takes its place: aegis's /loop runs on the server and
survives a restart, where the harness's would end with its process.

Repository cleanup: `/gc` (or `/gc 60`) shows a selection and approval card.
Agents use `gc_propose` and `gc_read`; see [repository cleanup](gc). The CLI's
`aegis gc --repos` scans the same artifacts; deletion requires an interactive
selection and confirmation. Existing session gc keeps its separate scope.

## Slash commands

Type / in a session's box to open the menu of every command, aegis's first;
Tab or Enter picks one. Alt+/ opens the same menu over a draft.

A line that starts with `@` instead goes to another session or agent: see
[mentions](handoffs#mention-from-the-composer).

After the command, the menu completes every argument that comes from a list:
the model, effort and permission, the tutorial page, the saved workflow, and
for `/spawn` and `/handoff` the agent, the flags and their values. `/spawn ` lists this
server's agents, its default first, then each linked server's that answers
as `agent@server`; a word that starts with `-` lists the flags it has not
used, and after `--model`, `--effort` or `--permission` the menu lists their
values. When choosing a model in the command menu or the new session Model
chip, type several words such as `mimo flash` to find
`opencode/mimo-v2.6-flash-free`. Tab inserts the selected model ID.
`/announce` completes `--until` and `--critical` the same way as other flags.
Text that is free, such as a prompt, completes nothing.

| command | what it does |
|---|---|
| `/model <name>` | switch this session's model |
| `/effort <level>` | switch its reasoning effort: low, medium, high, xhigh or max, as far as the model takes them |
| `/permission <mode>` | switch what the agent may do: read, write, auto or full |
| `/rename <handle>` | rename this session's handle |
| `/title <text>` | set this session's title |
| `/sleep` | end the process and keep the session, asleep; your next message wakes it |
| `/stop` | alias of `/sleep` |
| `/quiet` | quiet this session, or unquiet it when it is quiet, as Alt+Q does: its tab shows when a turn ends and hides when the next starts |
| `/autoclose [on\|off]` | close this session once its agent ends done: `turn_end` done without `close` is refused while it is on; alone, it toggles. See sessions#autoclose |
| `/autohandoff [N\|off]` | past `N` tokens of context, the agent writes a brief and the session continues in a fresh one on its own, with its monitors, feeds, queue tasks and schedules; alone, `N` is the configured `handoff_at:`. See handoffs#autohandoff |
| `/restart` | end the process and start a fresh one on the same conversation; nothing is sent. Use it after a change to the agent's MCP config or when the harness hangs |
| `/btw <question>` | ask a side question about this session, even while the agent works. aegis answers it from the transcript with the agent `btw:` names in `.aegis.yaml`, in one call with no tools, and shows the answer as a block you can fold. The agent never sees the question or the answer. One runs at a time per session; the block's cancel stops it |
| `/feedback [text]` | report a bug, ask for a feature or point out a docs gap in aegis. The agent reads the help page feedback, asks what it still needs and shows you a draft issue; nothing is filed until you say yes. Claude Code's own /feedback, which reports to Anthropic, is hidden in aegis. The /feedback row under the new tab's chips starts a new session with the chips you picked there, and the agent asks you what to report |
| `/remember <text>` | save a memory every later session can find. The agent writes it with `memory_save` in your own store and says what it saved (help page knowledge) |
| `/consolidate [text]` | review your skills and memories with the agent. It reads `knowledge_stats`, shows one page with a row per proposal (merge two duplicates, renew or drop an expired memory, fix a stale one, retire an unused skill, mend a broken link), each with its evidence and a checkbox, and applies only the rows you tick, each a commit with Undo on its card (help page consolidate) |
| `/workflow [id] [text]` | run a saved workflow now: the agent makes its args from your text and starts it, with no card to approve. Alone, it opens the menu of saved workflows |
| `/loop <prompt>` | repeat a prompt in this session until the agent says it is done, at a fixed interval when the prompt gives one ("every 5m") or at the agent's pace; Stop on its card ends it |
| `/spawn <agent>[@server] [prompt]` | start a session, here or on a linked server; flags `--quiet` (no tab until its turn ends; needs a prompt), `--model`, `--effort`, `--permission` and `--cwd` go before the prompt |
| `/handoff [text]` | continue this work in a new session that gets `text` as what to do next, and close this one to messages; flags `--agent`, `--model`, `--effort`, `--permission` and `--cwd` go before the text. See handoffs#continue-in-a-fresh-session |
| `/archive` | archive the session; Reopen in the archive brings it back. The browser asks first unless the session is done |
| `/close` | alias of `/archive` |
| `/lock <path or glob>` | pin current repository files from the session directory ([file locks](file-locks)) |
| `/unlock <selector>` | release a pin ([file locks](file-locks)) |
| `/help` | open the menu listing every command |
| `/help <query>` | open the Help tab with those words searched, such as `/help queues` |
| `/tutorial [page]` | start a guide session in a new tab that walks you through a help page, one step per turn. With no page it runs `getting-started`; after the space, the menu lists the tutorial pages. Typed in a session, the guide runs on the agent `default_agent:` names, in that session's directory, and nothing is sent to the session you typed it in. The hint under the new tab's chips does the same with the agent and chips you picked there. |
| `/whats-new` | start a guide session in a new tab that walks you through what changed in aegis since your last tour, one change per turn, opening each change's help page to show you how to use it. It covers the releases after the last one you toured, up to the version you run, from the release notes that ship with it; if you have toured this version already, it tours it again. Typed in a session, the guide runs on the agent `default_agent:` names, in that session's directory. The hint under the new tab's chips does the same with the chips you picked there, and its × marks this version toured without starting a guide. |
| `/doctor` | an admin's, listed only while `aegis doctor` finds a warning or an error. It runs the doctor again and starts a session in a new tab, on the agent `default_agent:` names, in the config root, whose first message is the report; the agent works through each problem with you and asks before it edits `.aegis.yaml`, installs or upgrades anything. When nothing is wrong any more it refuses. The new tab's doctor row has the same button, which uses the chips you picked there |

Your skills come after aegis's commands in the menu, marked aegis skill:
`/<name> [args]` sends the session the skill's text and your arguments, in
any harness (help page knowledge, Skills as commands).

A line that starts with // is sent as text, its first slash turned into a
space so the harness does not read a command, for when you mean the text. When
the harness has told aegis its commands, a slash line that names none of them
and no aegis command is refused before it costs a turn.

## The aegis program

| command | what it does |
|---|---|
| `aegis` | serve this directory's root and open a browser window on it |
| `aegis serve` | serve the root: `--port` (8742), `--host` (127.0.0.1), `--name` (this server's name, the host name by default), `--origin` for a public proxy's address, `--window` to open a window, `--detach` to run in the background |
| `aegis init` | write a first `.aegis.yaml` from the harnesses installed here; `--yes` takes every proposal |
| `aegis lock <path or glob>` | pin files with a local browser admin credential ([file locks](file-locks)) |
| `aegis unlock <selector>` | release a pin with the same credential ([file locks](file-locks)) |
| `aegis doctor` | check `.aegis.yaml`, the harnesses it names and the state directory, and warn where an installed aegis systemd unit differs from what `aegis service install` writes; exits 1 on an error |
| `aegis service install` | write a systemd unit for `aegis serve` with the recommended settings and print the `sudo` commands that install it; `--yes` takes every default, `--dry-run` prints the unit, `--output` names the file. See the systemd page |
| `aegis link add <name> <url>` | link another aegis server, reading its token from standard input; `--as` names this server there; the link goes both ways ([links](links)) |
| `aegis link list` | the linked servers, by name and URL |
| `aegis link remove <name>` | end a link |
| `aegis token revoke <name>` | replace the server's token, the one in `.aegis/state/token`, and print the new one; the name is the server's user |
| `aegis journal search [pattern]` | search what was done: `--since`, `--until`, `--path`, `--session`, `--kind`, `--limit` |
| `aegis journal rebuild` | rebuild the journal from every transcript |
| `aegis usage` | what the agents' work cost, from the usage rows aegis counts as each turn ends: `--since`, `--until`, `--split`, `--by`, `--measure`, `--where`, `--json`, `--sessions`, `--tools`; see the usage page |
| `aegis usage repo <path>` | the cost of one git repository's work |
| `aegis usage repos <dir>` | the cost of every repository directly under a directory |
| `aegis usage import` | count older work once: `--claude-projects` reads Claude Code's own session files, `--legacy <path>` a legacy tree; safe to run again |
| `aegis map` | a map of the git repository holding the current directory, or `--repo`, less `--exclude` paths, for an agent learning its code; see the code map page |
| `aegis map repo [path]` | its folders and files, with definition counts and each module's first doc line; `--depth` |
| `aegis map deps [path]` | which files use which, with how many uses |
| `aegis map outline <path>` | a file's or folder's classes and functions: line, signature, first doc line |
| `aegis map find <name>` | where a name is defined |
| `aegis map show <symbol>` | the source of one definition |
| `aegis map callers <symbol>` | every call of a definition, by file; `--depth` for callers of callers |
| `aegis map callees <symbol>` | what a definition calls |
| `aegis map impact <symbol>` | every definition that uses it, and what uses those; `--depth` (3) |
| `aegis map metrics [path]` | lines, complexity, docs, typing and fan-in per function, file and folder; `--sort`, `--top`, `--json` |
| `aegis map cycles [path]` | files, or folders with `--level package`, that use each other in a cycle; `--json` |
| `aegis map unused [path]` | definitions nothing names, and those only tests name; `--json` |
| `aegis map diff [base]` | each definition changed since base (the merge-base with origin/main), its sizes before and after and its users; `--json` |
| `aegis call <tool> [args]` | from an agent's shell, call one of its aegis tools as that agent; see below |
| `aegis tools [tool]` | from an agent's shell, list its aegis tools, or print one tool's description and JSON schema |
| `aegis run --agent NAME` | run one agent, one prompt, one value: a fresh session, an optional JSON Schema and the exit codes that say what happened ([run](run)) |
| `aegis attest <alias>` | run an alias from `.aegis.yaml` at one fixed ref, PR, tag or file and sign a canonical document with the server's key; `aegis attest verify`, `key export`, `key rotate` and `list` are the rest ([attest](attest)) |
| `aegis gc [--days N] [--apply]` | reclaim the disk that sessions archived more than N days ago (7 by default) still hold. Their transcripts are packed: images emptied, the rest gzipped, still read by `peer_read`, the archive and the journal. Their uploads, sent files, stderr logs, browser folders and the harness's own transcript (`~/.claude/projects`) are deleted, so they can no longer resume, and so is every browser profile no browser used in that time. Without `--apply` it only lists what would go and how much |
| `aegis import-legacy <dir>` | copy the sessions of aegis before 2.0 into the archive, to read |
| `aegis completions install [shell]` | install tab completion for bash, fish, zsh or nushell; the shell defaults to this one |
| `aegis completions show [shell]` | print that shell's completion script |
| `aegis pdfjs install` | download Mozilla's PDF viewer, which annotations on a PDF need, and check it against its pinned hash; a reload of the page picks it up ([files](files#annotating-images-and-pdfs)) |

Every subcommand but `aegis map`, `aegis completions` and `aegis pdfjs` takes `--root` to name the root instead of finding it from
the current directory (for `aegis init`, the directory to write into).
Every subcommand takes `--help` for its full list of options.
`aegis --version` prints the version.

## Shell completions

Tab completes `aegis`, its subcommands and their options after
`aegis completions install`. With no shell named, that installs for the
shell you are in, one of bash, fish, zsh and nushell. Name one to install
another: `aegis completions install fish`.

The script asks `aegis` again for each word, so commands added in a later
version complete without installing again. Open a new shell once afterwards.

`aegis completions show` prints the script and writes nothing, for a startup
file you keep yourself.

| shell | where install writes it |
|---|---|
| bash | `~/.local/share/bash-completion/completions/aegis`, and a line in `~/.bashrc` that sources it |
| fish | `~/.config/fish/completions/aegis.fish`, which fish loads on its own |
| zsh | `~/.zfunc/_aegis`, and `fpath` in `~/.zshrc`, plus `compinit` when that file does not run it yet |
| nushell | `~/.config/nushell/autoload/aegis.nu`, which nushell loads on its own |

Bash follows XDG_DATA_HOME when it is set, and fish and nushell follow
XDG_CONFIG_HOME. Zsh follows ZDOTDIR. `nu` is accepted as a name for nushell.

## Tools from an agent's shell

Every tool an agent has is also a shell command: `aegis call <tool>` with the
tool's arguments as `key=value` pairs, `aegis call <tool> '<json>'` with one
JSON object, or `aegis call <tool> -` to read that object from standard input.
A value is read as JSON when it parses, so `limit=3` is a number and
`paths='["a.py"]'` a list. The call acts as the session whose shell made it,
with the same permissions and the same result as the tool, and prints that
result; a tool's error goes to standard error with exit code 1.
`aegis tools` lists the tools, and `aegis tools <tool>` prints one tool's
description and JSON schema.

```bash
# Count the words of three help pages without reading them
for p in monitors queues handoffs; do
  echo "$p $(aegis call help_read page=$p | wc -w)"
done
```

Use it for loops over many calls and for work on what a tool returns:
counting, filtering, joining, piping into another command. The loop is one
Bash call, and the results never enter the agent's context. A single call is
as well made with the tool.

aegis gives each session's process `AEGIS_MCP_URL` and `AEGIS_SESSION_TOKEN`,
the same endpoint and token as its tools, and every command the agent runs
inherits them. Codex filters the token from its shell, so aegis gives that
shell `AEGIS_CALL_AUTH`, the path of a private credentials file, instead.
`aegis call` and `aegis tools` read it automatically; the file is removed
when the Codex process ends. Never print or copy its contents. A program the
agent starts, such as a test run or a build
script, can therefore act as the agent. Outside a session neither is set, and
`aegis call` says so and exits with code 2. The token ends with the agent's
process: a restart mints a new one.

The same process also gets variables that say where the session came from,
such as `AEGIS_QUEUE_TASK` or `AEGIS_SPAWNED_BY`
([a session's environment](sessions#a-session-s-environment)).

## Serving

`aegis serve` prints the address to open, with a token in it. Opening that
address once signs the browser in with a cookie that lasts a year, and the
token leaves the address bar. The admin's token is in `.aegis/state/token`
under the root. With `--detach` aegis serves in the background and keeps
running after the shell closes; its log is `.aegis/state/serve.log`, and it
prints the process id to stop it with.
