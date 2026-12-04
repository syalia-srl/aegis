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

Files refuses saves and relevant file operations on pinned paths. Aegis
checks the launch repository and its linked worktrees before dispatching a
session turn, queue worker turn or main workflow shell command. A mismatch
found at lock creation or before dispatch is preserved for that pin generation.

After tool output, a turn result or a main workflow shell exit, Aegis
reconciles members that were clean before dispatch. It restores pin bytes
and directory membership by publishing a staged replacement. A failing
shell still reaches reconciliation. If a parent moves or Aegis cannot
safely replace an entry, it reports the path and preserves the affected
content. A replacement that races the final exchange can leave a retained
entry in a hidden staging directory next to the pin.

Direct writes can reach disk before reconciliation. Concurrent readers can
see those changes. The session notice reports the affected paths. A checkout
difference alone carries no writer identity. On a Linux host with usable
`strace`, Aegis can separately report a positive write to a pinned path by a
main workflow shell command or its traced child. This can fail the step
even if the command restores the original bytes and mtime.

Unlocking releases the recorded pin and leaves disk contents in place.
To accept a preserved edit and establish a new baseline, unlock and pin it
again. Per-call attribution and third-strike enforcement for native
harness tools remain pending.
