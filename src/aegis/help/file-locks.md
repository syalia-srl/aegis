---
title: File locks
kind: concept
when: pinning test or specification files, unlocking a file, or investigating a lock conflict across Git worktrees
hints:
  - Pin the current bytes of a Git file from Files with Lock. #pin-and-release
  - Quote globs in the shell so Aegis can save the selector. #pin-and-release
---

A file lock saves the current bytes on disk, including uncommitted changes.
The pin is stored in Git's common directory and is shared by every linked
worktree. A glob captures the files it matches when you lock it. An explicit
directory also captures its recursive membership, including empty directories.

## Pin and release

- In Files, open a Git file and click **Lock**. **Unlock** releases a pin
  created directly for that file. For a directory or glob pin, release the
  original selector in the composer or shell.
- In the session composer, send `/lock tests/test_rules.py` or
  `/lock tests/test_*.py`. Send `/unlock` with the original selector to
  release it. Paths start from the session directory.
- In a shell on the server, run
  `aegis lock 'tests/test_*.py' --token-file /path/to/.aegis/state/token`.
  Run `aegis unlock 'tests/test_*.py' --token-file /path/to/.aegis/state/token`
  to release it. Use `--port` if the server listens on another local port.

Use the browser admin token file for shell commands. Agent session credentials
from `aegis call` do not authorize a lock change. Keep the admin credential
out of prompts, logs and command arguments. A process with the server's OS
identity can access any credentials that identity can read.

## Lock conflicts

Files refuses file operations that would change pinned paths. Aegis checks
the launch repository and its linked worktrees before dispatching a session,
queue worker or workflow shell command. A mismatch present at admission is
preserved for that pin generation.

After tool output, turn completion or a workflow shell exit, Aegis
reconciles members that were clean before dispatch. Workflow shell checks,
branch probes and progress commands also reconcile. Aegis publishes a staged
replacement to restore pin bytes and directory membership. If it cannot
safely replace an entry, it reports and preserves the affected content.

Direct writes can reach disk before reconciliation. Concurrent readers can
see those changes. Aegis reports restored paths with unknown writers when it
has only filesystem observations. On Linux with working `strace`, positive
writes to pinned paths by a traced invocation or its children count as one
strike per invocation, even if the command restores the bytes and mtime.

Workflow shell strikes accumulate on the run, including across command
retries, checks and progress readings. The third strike ends the run and its
remaining commands, and reports the failure to its owner. Native shell
strikes accumulate on the session. Aegis sends the first two notices in the
tool output. On the third it stops the session and reports the failure to its
queue or workflow caller. The stopped session remains readable. Start a new
session to continue.

Native tracing applies to full-permission Claude Code Bash and OpenCode
shell calls. Codex can use the trusted Bash hook below. Other native tools
and unsupported syscall or path forms can produce restoration notices
without writer attribution. Aegis does not use a tool result or a Codex PTY
handle as a writer identity.

Unlocking releases the recorded pin and leaves disk contents in place.
To accept a preserved edit and establish a new baseline, unlock and pin it
again.

## Codex Bash hook

For a full-permission Codex session, add this hook to the Codex user config
and review and trust it in Codex's hook UI. Use the Python executable from
the environment where Aegis is installed. This path was exercised with
Codex 0.172.0 and local execution.

```toml
[[hooks.PreToolUse]]
matcher = "Bash"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "/path/to/aegis-venv/bin/python -m aegis.file_lock_native hook"
```

The hook is inactive outside a full-permission Aegis session with admitted
pins. When active, it runs the Bash command through Aegis's per-invocation
tracer. Custom shells and tools that bypass the Bash hook remain outside
this coverage.
