# Independent review of PR #1290

Approved for integration into `release/2.23`. I found no blocking defect
or constitutional violation in the diff from `de3023a4` through
`cb42cd6a04a5f478b7d867027be6b2719588d979`. Publication still requires
a separate review of the final candidate.

## Integration and upgrades

I compared merge `a8a09daf` with both parents and checked the four subsequent
commits. The release parent retains its link minimum of 2.23.0 at both ends,
quota behavior, Pi policy and Canvas theme checks. The constitution, review
instructions, release workflow and wheelhouse scripts match main at
`bd6ebe28`. Removing the old constitutional admission machinery follows
#1275. The six remaining fragments went into one 2.23.0 section. History
from 2.22.0 back is byte-identical to the release parent.

Records without a Markdown flag keep their HTML or Canvas reader.
The test server retains the selected interpreter, historical loaders and
quota module override. The theme tests construct an old draft and still
exercise rejection and recovery through MCP. The resend test waits for the
actual probe, submits before acknowledging it and checks both replies.
I reran 15 cases covering these paths, restart, revisions and receipts.

I ran both local-only cutover cases in Chromium against the installed
2.23.0 wheel at 1440 and 390 pixels. Both rejected old send arguments
without changing the draft, saved edits and answers across restart and
showed one delivered message. I did not perform a full previous-version
rollback. The optional rollback fixture needs a build with both Canvas and
Markdown support. The published 2.22.0 wheel lacks those modules.

## Constitutional findings

- HARNESS-1. The installed model data matches the public snapshot at
  `16676cb2:models.json`. The loader tracks sources for benchmark and
  catalogue fields and leaves missing scores unknown. The diff keeps
  the release parent's native Claude and Codex readings, scoped OpenCode
  sources and unknown Cursor quota.
- HARNESS-2. The CLIs retain provider login. The artifact changes operate
  on session files, revisions and receipts. They add no credential or
  authentication flow.
- HARNESS-3. Consumer web adapters remain blocked. Pi retains its Anthropic
  developer-key restriction. I found no new provider access or client
  impersonation. The canaries used local model responses. Cursor coverage
  comprises signed-out ACP, a recorded turn and a test double.
- HARNESS-4. I matched the installed bounds to the version reports and
  JUnit results for the reviewed commit. Minimum run 51379896074 passed
  112 and skipped 15. Maximum run 51379076656 passed 114 and skipped 13.
  The two additional skips at Codex 0.163.0 concern native Bash hooks.
  Both cases ran at the maximum.

  | Client | Minimum | Maximum |
  |---|---|---|
  | Claude Code | 2.1.296 | 2.1.357 |
  | Codex | 0.163.0 | 0.180.0 |
  | OpenCode | 2.4.2 | 2.6.7 |
  | Cursor | 2026.10.14-0f9edde | 2026.12.15-99da7c2 |
  | Pi | 1.5.0 | 1.11.0 |

- SCOPE-1. The session owns documents and receipts. Author labels add no
  user registry or multi-user mode.
- SCOPE-2. The change leaves quota handling and continuation rules intact.
  Delivering an artifact does not select, pool or switch quotas.

## Publication checks and remaining evidence

All five PR checks passed at the reviewed commit, including 4,634 fast
tests. I verified the lock, diff and all 14 rules with CI's Rift 0.9.0.
The system Rift reported four mismatches. Wheelhouse run 51379088521
verified 13 release scenarios and 82 wheels, denied network sockets and
opened authenticated Fleet and Help in Chromium.

The tag workflow checks the commit and package version, builds once and
gates both destinations on archive verification. PyPI rechecks distribution
hashes. GitHub requires signed provenance, tag verification and byte
comparison of the downloaded assets. I reviewed those steps without
publishing.

Before tagging, recheck official stable versions and both bounds on the
final candidate, run the full release gates and guided smoke test, and
record the independent release review. Recheck Fleet load (212.35 to
256.40 ms in the second comparison) and track the film refresh in #1165.
