# PR #1297 constitutional review

**Approved** at `3356ce1dac9590a268b70cd846e60d1f2e5f2bfe` against
`release/2.23` at `e78b1ed2bef48c256840d35c34208012d1044f41`.
The merge base `9b738074` has the same tree as the release base.
I found no functional or constitutional blocker in the three changed files.

## HARNESS-4 and release checks

The [2.22.0 build](https://github.com/syalia-srl/aegis/actions/runs/41856603657)
ran hermetic tests from 15:42:44 to 16:03:52 UTC. Those 21 minutes and
8 seconds alone exceed the former 20-minute job limit. I parsed both
workflows and changed only the base build timeout to 60 minutes in memory.
The documents then matched, including all five jobs and 26 steps. Test
selection, tag and version checks, digest verification, provenance,
dependencies between jobs and publication permissions are intact.
All 13 wheelhouse challenge cases passed locally.

The release review matches the approved copy for `41350470` byte for byte.
That record is the only change since the approved candidate. The PR changes
no harness bounds, canaries or shipped inputs. The release review's
requirement to recheck stable versions at tagging still applies.

## Autosave regression

I traced the client queue and the WebSocket interceptor. Waiting for each
acknowledgement forces revisions 2, 3 and 4. In the second case, Hold
intercepts the first Markdown save before forwarding it. The client keeps
that request pending while the JavaScript edit replaces the unsent CSS
snapshot with one containing both edits. Releasing the request yields
revision 3. Both browser cases passed locally, including the status after
reload, the two user rows, the exact revision and three file contents read
through MCP, and the check for page errors.

## Remaining articles and limits

HARNESS-1 through HARNESS-3 are unaffected. The test uses a fake harness
with the real local MCP endpoint and introduces no provider data source,
authentication flow or provider call. SCOPE-1 and SCOPE-2 are unchanged.
The diff adds no user identity, quota allocation or account switching.

CI, benchmarks and the separate Chromium startup failure tracked in #1270
remain with the release coordinator. This verdict covers the PR diff only.
