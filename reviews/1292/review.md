# Independent review of PR #1292

Approved. I reviewed the three commits and final diff from release/2.23
`f37f71d486ce5c45885e55edb82a004f40dc1f86` through
`957ec19c8198db391e6b61e5e399379cc3ddc9cf`, the nightly failures, the
controlled traces and the dock and viewer screenshots. The changes affect
three test modules and the nightly report. No product code changed.

## Functional review

- Markdown. In `markdown-card.js`, selecting Interactive again captures
  state asynchronously and replaces the iframe. The test skips that click,
  scopes each button and measurement to the target stage, and checks
  `aria-pressed` before measuring. This also distinguishes Source and Rich
  Edit, which share the editor container. While docked, `entries.js` replaces
  the inline stage with a placeholder. Waiting for the inline stage to
  return therefore orders the viewer click after undocking. Both serial
  Chromium runs passed against fresh servers, one with the capture probe
  and one with undocking delayed 500 ms. The geometry, 390 px reflow,
  focus and scroll assertions remain intact.
- Cleanup. All 18 cases in `test_repo_gc.py` and `test_gc_ops.py` passed.
  The permission test traced zero external references during inventory and
  approval. Its real MCP proposal took 0.505 s with the original 15 s limit.
  Agent refusal, user selection, deletion, replay refusal and cancellation
  across restart remain covered. The separate inspection test calls the
  original scanner with a live process, a symlink and a launcher script.
  Other cases check exclusions and revalidation after a process appears.
  The timings show removal of host-dependent work. The exact cause of the
  nightly timeout remains unproven.
- CLI. Both cases passed with a missing dummy parent path and again with
  the session environment cleared. Since a missing file alone can yield
  exit 2, I also checked the actual subprocess environment. It omitted the
  URL, token and auth path. The simulated Codex session still checks private
  file and directory modes, a token-free shell call identifying the correct
  session, cleanup on stop and absence of the path variable in the parent
  before pytest restores its environment.
- Quarantine. I ran the base and head report blocks with empty and repeated
  failure lists. Both preserved prior summary text and produced identical
  appended bytes, including counts of one and three failures in three rounds.
  Head also wrote exactly those bytes to stdout. Collection, round count
  and the nonblocking job policy are unchanged.

## Constitution

- HARNESS-1 through HARNESS-3 remain satisfied. The CLI tests isolate
  local MCP session credentials. No provider data source, authentication
  flow, credential use with a provider or harness invocation changed.
- HARNESS-4 remains a release gate. The change leaves version bounds and
  protocols intact. Simulated clients do not establish release compatibility.
- SCOPE-1 and SCOPE-2 remain satisfied. The cleanup permission checks use
  existing caller roles. No user model, quota allocation or account
  switching was introduced.

I found no blocking discrepancy. CI, benchmarks, integration and release
verification remain separate from this review.
