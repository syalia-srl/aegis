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

Files refuses saves and relevant file operations on pinned paths. A workflow
shell step checks the checkout before and after the main command. A session
checks for persistent differences after recognized tool output and turn results.
Direct writes by agent tools, shell commands and other processes can still
reach disk, and concurrent readers can see their changes. A notice identifies
a divergence; it does not identify the writer.

Existing and subsequently discovered differences remain in their worktrees.
Aegis reports them without auto-restoring or issuing strikes. If an agent
encounters a pin or conflict, leave the pinned path as found and ask the person
which version to keep. Unlocking releases the recorded pin and leaves disk
contents in place.
