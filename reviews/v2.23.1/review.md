# Aegis 2.23.1 constitutional review

**Approved for all six articles** on 23 December 2026 at
`b8c9ca0efe852aa34824254f92fba881f5cfd26f`. I found no constitutional
violation. Publication still requires the checks below.

I compared the candidate with the failed v2.23.0 tag at
`8c4c6912cb4eaf89b01d1ae88370cbaec51d1a7c`. Only review records
separate that tag from the last [independent review](../v2.23.0/review.md)
at `866962b6`. I used that review and the
[integration evidence in #1164](https://github.com/syalia-srl/aegis/issues/1164#issuecomment-8009829009)
for unchanged behavior. The [#1300 review](../1300/review.md) covers the
Chromium fix. Application code, dependency versions, tests, canaries and
the compatibility manifest are identical to the failed tag.

## HARNESS-1. Provider information

Public rankings and offers retain their sources. Claude Code reports its
usage and Codex supplies account limits through its app-server. Cursor
pools remain unknown. OpenCode prefers the CLI's Console workspace
reading. If that yields no usable windows, the documented Go usage
request identifies the source, observation time and account associated
with the existing key. It keeps the workspace reading separate.

## HARNESS-2. Authentication

The installed clients own sign-in and refresh. Aegis relays the CLI
exchange. The read-only Go exception uses an existing key at a fixed
endpoint and refuses redirects. The new build step installs a browser
without signing in to any provider.

## HARNESS-3. Terms of use

The four restricted consumer web adapters remain blocked at launch,
resume and page access. Pi checks Anthropic developer credentials and
request headers before use. The Go lookup identifies Aegis. I found
no new use of subscription credentials or imitation of a provider OAuth
client. This assessment relies on the existing provider reviews.

## HARNESS-4. Release compatibility

I read the four npm latest endpoints and Cursor's official installer.
All five stable versions matched the manifest and the release notes.

| Official channel | Tested minimum | Tested stable maximum |
| --- | --- | --- |
| [Claude Code](https://registry.npmjs.org/@anthropic-ai/claude-code/latest) | 2.1.296 | 2.1.357 |
| [Codex](https://registry.npmjs.org/@openai/codex/latest) | 0.163.0 | 0.180.0 |
| [OpenCode](https://registry.npmjs.org/@opencode/cli/latest) | 2.4.2 | 2.6.7 |
| [Cursor](https://cursor.com/install) | 2026.10.14-0f9edde | 2026.12.23-045d656 |
| [Pi](https://registry.npmjs.org/@earendil-works/pi-coding-agent/latest) | 1.5.0 | 1.11.0 |

I checked the run SHAs and downloaded both version lists and JUnit
reports for `8c4c6912`. All ten installations matched.
[Minimum](https://github.com/syalia-srl/aegis/actions/runs/51441852599)
passed 112 and skipped 15.
[Maximum](https://github.com/syalia-srl/aegis/actions/runs/51441184281)
passed 114 and skipped 13. Both had zero failures and errors. The minima
remain the oldest demonstrated versions in the prior review. I did not
search for earlier compatible builds.

Four clients used simulated inference. Cursor covered signed-out ACP,
the authentication requirement, transcript replay and a test double.
This leaves authenticated Cursor inference and personal quota readings
unverified. I made no paid calls.

## SCOPE-1. Users

Standalone Aegis has no built-in user registry or user switching.
Embedding hosts own identities and supply ownership keys. The release
notes preserve the 2.23.0 link protocol floor in `links.py`.

## SCOPE-2. Quotas

Guards delay work and budgets cap spending. They allocate no provider
quota. A quota failure can continue only within a known shared pool.
An unknown pool cannot authorize a switch. Workflow retries retain the
failed model. The release introduces no new route around those checks.

## Independent checks and remaining gates

I ran 115 focused tests across provider sources, OpenCode and Codex
quota, rankings, web terms, version ranges, quota cascades and removal
of multi-user mode. All passed, as did 16 annotation and version cases
with Chromium and 13 release recovery cases. The locally installed
recovery wheel reported 2.23.1 and passed dependency checks for 77
packages. The failed tag produced no distribution.

The coordinator must repeat both bounds on the integrated candidate,
check CI, nightly and benchmarks, and recheck stable versions before
tagging. Revisit this review if the candidate or stable channels change.
I did not run a guided smoke test, the full suite or the hosted release
workflow. The earlier timing exception (#1169) and film follow-up
(#1165) remain documented in #1164.

## Incremental review after #1302, 23 December 2026

**Approved for all six articles** at `5716c5ffd4529773257e07b484d8bf00b0390af1`.
I compared the prior candidate `b8c9ca0e` with `e40eab58` and found only
the two review records. The [#1302 review](../1302/review.md) covers the
only subsequent change, six lines in a browser test. I reproduced both
header states and found no loss of coverage. The earlier findings and
limitations carry forward.

- **HARNESS-1**. The new measurements come from the transcript DOM. Provider sources, attribution and unknown values are unchanged.
- **HARNESS-2**. The installed clients retain authentication. The read-only Go lookup is unchanged.
- **HARNESS-3**. No provider interaction changes. The adapter restrictions and credential checks reviewed above remain in force.
- **HARNESS-4**. I checked the version lists and JUnit reports on `e40eab584421b7440d5a258747aae7cb00912592`.
  All ten installations match the table above. The
  [minimum run](https://github.com/syalia-srl/aegis/actions/runs/51455141191)
  passed 112 and skipped 15. The
  [maximum run](https://github.com/syalia-srl/aegis/actions/runs/51454523087)
  passed 114 and skipped 13. Neither had failures or errors.
  Product, manifest and canary inputs are identical at the reviewed head.
  I relied on the coordinator's confirmation that the five official stables still match.
- **SCOPE-1**. The host still owns identities. The test adds no user model or ownership path.
- **SCOPE-2**. Quota sources, shared-pool checks and retry behavior remain unchanged.

These runs cover the base. The coordinator retains CI, final nightly,
benchmarks, both bounds on the integrated candidate and the pre-tag
stable check. Revisit this verdict if the candidate or stable versions change.
