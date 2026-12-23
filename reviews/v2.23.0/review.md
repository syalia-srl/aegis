# Aegis 2.23.0 constitutional review

**Approved for the six articles at `41350470acd3687c0ccc11cad28e201a78124832` on 23 December 2026.** I found no constitutional violation. This verdict covers the candidate in #1297. Release checks are recorded separately below.

I compared the candidate with `v2.22.0`, checked the release history through #1166 and #1290, and read the reviews for #1275, #1279, #1280, #1282, #1285, #1286, #1288, #1290, #1292 and #1294. Since the integration at `f37f71d4`, only tests, review records and CI workflows have changed. The tree at the #1297 base `e78b1ed2` matches the reviewed #1294 head `9b738074`.

Against that base, #1297 extends the build job timeout from 20 to 60 minutes and tests two save sequences. Holding the first request causes the next two edits to share a save at revision 3. Waiting for each acknowledgement reaches revision 4. Both cases check the revision after reload and read all three source files through MCP. The product, build inputs, verification steps and publishing permissions are unchanged.

## HARNESS-1. Source of provider information

`ranking.py` resolves sources per field for public benchmarks and provider offers. It omits values without an identifiable source. The catalogue distinguishes advertised offers from the models available through a local harness. Claude Code supplies usage through its own requests and events. Codex reports its account and limits through the app-server. Cursor's pools remain unknown.

`quota/opencode.py` first asks the installed CLI for its Console workspace reading. Only when that yields no usable windows does it use the [documented Go usage endpoint](https://opencode.ai/docs/console/go#usage). Both paths timestamp and label their readings. The fallback binds the result to the existing Go key's hash. A Console workspace reading does not inherit that identity.

## HARNESS-2. Authentication

The sign-in cards drive the installed CLI's login command, mask terminal output and relay input. The CLI handles the exchange and credential storage. Codex account inspection requests no refresh. The Go exception uses an existing credential for a read-only request to a fixed endpoint and refuses redirects. The local MCP caller check authenticates a session to Aegis.

## HARNESS-3. Terms of use

The consumer adapters for ChatGPT, Qwen, DeepSeek and Gemini remain blocked under the assessments in `web_agent/terms.py`. Refusal covers launch, resume and page reads without substitution. Pi's Anthropic extension checks developer keys and final request headers. The driver requires policy activation before sending prompts or steering. I found no provider OAuth impersonation or new use of subscription credentials outside their harness. The Go request identifies Aegis and uses the published usage interface.

## HARNESS-4. Release compatibility

I compared `src/aegis/data/tested-harnesses.toml` with both version reports and checked all five current stable channels directly. The four npm latest versions and the build in [Cursor's installer](https://cursor.com/install) matched the maxima.

| Harness | Minimum verified | Stable maximum verified |
| --- | --- | --- |
| [Claude Code](https://registry.npmjs.org/@anthropic-ai/claude-code/latest) | 2.1.296 | 2.1.357 |
| [Codex](https://registry.npmjs.org/@openai/codex/latest) | 0.163.0 | 0.180.0 |
| [OpenCode](https://registry.npmjs.org/@opencode/cli/latest) | 2.4.2 | 2.6.7 |
| Cursor | 2026.10.14-0f9edde | 2026.12.15-99da7c2 |
| [Pi](https://registry.npmjs.org/@earendil-works/pi-coding-agent/latest) | 1.5.0 | 1.11.0 |

Claude Code and Codex retain the previous minima. Cursor now names the full build and Pi joins the matrix. #1166 records the first-prompt MCP race (#540), changed Go login and registry reconciliation behind the OpenCode floor of 2.4.2. The table gives the oldest demonstrated versions for this candidate.

I checked the GitHub run heads and parsed both JUnit reports. [Minimum](https://github.com/syalia-srl/aegis/actions/runs/51424178970) passed 112 and skipped 15. [Maximum](https://github.com/syalia-srl/aegis/actions/runs/51423517233) passed 114 and skipped 13. Neither reported a failure or error. Two native Bash hook cases require Codex 0.172 or later and ran at the maximum. Four clients used local model responses. Both Cursor runs covered signed-out ACP negotiation and the login requirement, a recorded turn and a session with a test double. They establish no authenticated Cursor inference or personal quota reading.

Both runs used `ef5b3a97`. I verified that the entire difference to `41350470` is `tests/test_artifact_autosave_browser.py`. The clients, shipped code, dependencies, bounds and canary suite are identical. I accept these runs as compatibility evidence for this tree. Recheck stable channels at tagging and revisit this review if the candidate or stable versions change.

## SCOPE-1. Users

The diff removes the built-in user registry, multi-user mode and user switching. Standalone policy recognizes one server authority. Embedding hosts supply their own identity and opaque ownership key. Artifact operations resolve the caller's session by log ID. Revision authors and delivery receipts create no user accounts.

## SCOPE-2. Quotas

Guards can hold starts and turns. Budgets cap local spending by session or lineage. Neither assigns provider capacity. After a quota or rate-limit failure, the cascade requires a provably shared pool. An unknown pool cannot authorize a switch. Workflow retries pin the failed model, including judge retries. Availability failures follow a separate path. Catalogue filters, projections and artifact delivery add no quota pooling or continuation on another quota.

## Verification limits

I ran 100 focused tests against this checkout covering quota sources, cascade and workflow restrictions, web terms, rankings and catalogue behavior. All passed. The system Rift reported four mismatches. CI's pinned Rift 0.9.0 passed all 14 rules.

The earlier offline log at `a39405c8` verifies 82 wheels and a Chromium Fleet and Help smoke test. The local benchmark passed. The fast run recorded 4,636 passes but failed the duration rule (#1169). The maintainer accepted that timing exception. The rule remains in place.

At review time the [Current wheel job](https://github.com/syalia-srl/aegis/actions/runs/51426456937/job/158907930651) on #1297 had failed waiting for Chromium's debug port in `scripts/wheelhouse/verify.py`. The earlier offline pass does not resolve that failure. The [nightly run](https://github.com/syalia-srl/aegis/actions/runs/51426435563) and remaining CI checks were still outstanding. The release coordinator must resolve the wheel failure and verify final results before publication. This review claims no new physical-device or guided smoke test. #1165 tracks the landing film.

## Independent incremental review at `13bd0e8171a2421959f5feaa3becbb2fe10e6a7c`

**Approved for all six articles.** I rechecked the release verdict at
`41350470`, the PR verdict at `3356ce1d` and the tree against `e78b1ed2`.
Since the release verdict only the two reviews and the focused editor test
have changed. HARNESS-1 through HARNESS-3 retain the same provider sources,
authentication and permitted uses. SCOPE-1 and SCOPE-2 retain the same
identity and quota behavior.

For HARNESS-4, the entire difference from the canary head `ef5b3a97`
consists of two browser test files and two reviews. I matched all five
version ranges to `tested-harnesses.toml`. The prior compatibility evidence
and its limits still apply. Recheck stable versions at tagging.

Both offline wheel jobs [passed on `38fe44f5`](https://github.com/syalia-srl/aegis/actions/runs/51428009563)
after the earlier Chromium timeout. The [nightly dock failure](https://github.com/syalia-srl/aegis/actions/runs/51426435563/job/158907869653)
matched the original 700 ms delay probe. Focus stayed outside the dock and
the idle editor loaded revision 2. The revised test waits for the destination
stage and checks focus on both sides of publication. I reran the viewer
and dock cases with the delay probe. Both passed in 26.22 seconds, with
focus inside the dock at both probe readings. This verifies the specific
regression. Final CI and publication remain with the release coordinator.

## Independent incremental review on 23 December 2026 at `6574aae802c5efbde18f7f7f84c954d703fc08e7`

**Approved for all six articles.** I compared the prior reviewed candidate
`13bd0e81` with the #1297 merge `d35cab05`. Only the two review records
changed. The merge tree matches `e7938d84`. [PR #1298](https://github.com/syalia-srl/aegis/pull/1298)
then changed only the Cursor maximum in the manifest and changelog.

HARNESS-1 through HARNESS-3 retain the provider sources, CLI authentication
and permitted uses reviewed above. Cursor reports its own login requirement
and private usage remains unknown. SCOPE-1 and SCOPE-2 retain the same
host identity and quota restrictions. No account or pool switching changed.

For HARNESS-4, [Cursor's installer](https://cursor.com/install) now selects
2026.12.23-045d656, superseding the earlier table's 2026.12.15-99da7c2.
I checked the four npm latest endpoints linked above and matched both
installed version reports to the candidate.

| Harness | [Minimum at d35cab05](https://github.com/syalia-srl/aegis/actions/runs/51434347599) | [Maximum at 6574aae8](https://github.com/syalia-srl/aegis/actions/runs/51435356067) |
| --- | --- | --- |
| Claude Code | 2.1.296 | 2.1.357 |
| Codex | 0.163.0 | 0.180.0 |
| OpenCode | 2.4.2 | 2.6.7 |
| Cursor | 2026.10.14-0f9edde | 2026.12.23-045d656 |
| Pi | 1.5.0 | 1.11.0 |

The minimum JUnit report has 112 passes and 15 skips. The maximum has
114 passes and 13 skips. Both have zero failures and errors. The two
additional passes are Codex native shell cases. I accept the base minimum
evidence because all five minima, canaries and runtime code are identical.
The maximum report verifies the new Cursor build directly.

Both signed-out binaries negotiated ACP v1 and required authentication
on session creation. Transcript replay and a test double covered turns.
The other four clients used simulated model responses. No paid inference,
authenticated Cursor turn or personal quota check was performed.

All 100 focused local tests and 14 pinned Rift v0.9.0 rules passed.
I rechecked both successful [offline jobs](https://github.com/syalia-srl/aegis/actions/runs/51428009563)
at `38fe44f5`. That evidence predates the new manifest. The earlier smoke,
timing and release limitations still apply. The tag and version checks,
wheelhouse gate, distribution hash verification and PyPI trusted publishing
are unchanged. Accepted PyPI files cannot be replaced.

Final CI, nightly, benchmarks and integration remain with the coordinator.
Recheck stable channels and both bounds on the final candidate before
tagging. Refresh the review if the candidate or stable builds change.

## Independent review at `866962b65a269c5b7cce164c829aeb598e9fc3b8`

**Approved for all six articles.** The only change since `f5ed68c1`
makes the Spanish chat test wait for session data. I reproduced the
missing placeholder with a 700 ms hello delay and verified that the
unchanged assertions pass after the snapshot. HARNESS-1 through HARNESS-3
retain the same provider sources, authentication and permitted uses.
SCOPE-1 and SCOPE-2 retain the same identity and quota restrictions.

For HARNESS-4, all five ranges, runtime code and canary tests match
`6574aae8`. The minimum and maximum evidence above still applies with
the same signed-out Cursor coverage. Final release checks, including
stable versions and both bounds before tagging, remain open.
