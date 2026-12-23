# PR #1298 constitutional review

**Approved on 23 December 2026** at `6574aae802c5efbde18f7f7f84c954d703fc08e7`
against `release/2.23` at `d35cab05c57cd9b9252fb6a52b717d549880921d`.
I found no functional or constitutional blocker.

## HARNESS-4. Release compatibility

The two changed lines replace Cursor 2026.12.15-99da7c2 with
2026.12.23-045d656 in the packaged manifest and the 2.23.0 changelog.
[Cursor's installer](https://cursor.com/install) selects that exact build
in its download URL. The range check compares the hash on a boundary
date. I checked the actual binary versions because the old maximum would
also fall inside the new range.

I compared both GitHub run heads, version reports and JUnit files.
The [maximum run](https://github.com/syalia-srl/aegis/actions/runs/51435356067)
on the PR head recorded the new build and passed 114 tests with 13 skips.
The [minimum run](https://github.com/syalia-srl/aegis/actions/runs/51434347599)
on the base recorded 2026.10.14-0f9edde and passed 112 with 15 skips.
All ten versions matched the candidate. The minimum inputs, driver and
tests are unchanged. Neither run had failures or errors.

Both real Cursor binaries negotiated ACP v1 in an isolated home, advertised
authentication methods and required login on `session/new`. The recorded
turn and test-double session also passed. These checks establish no
authenticated inference or personal quota reading.

## Other articles

HARNESS-1 and HARNESS-2 remain satisfied. The public build comes from
Cursor, private usage stays unknown and the CLI handles sign-in.
HARNESS-3 remains satisfied. The change introduces no new provider
interaction or credential use. SCOPE-1 and SCOPE-2 remain satisfied.
The version gate adds no user accounts, quota allocation or switching.

I ran 100 focused tests covering versions, Cursor, canary configuration,
provider sources, terms, rankings and quota restrictions. All passed.
Rift v0.9.0 passed all 14 rules. Final CI, benchmark review and the
pre-tag stable check remain with the release coordinator.

## Independent review at `866962b65a269c5b7cce164c829aeb598e9fc3b8`

**Approved for all six articles.** Since `f5ed68c1`, four test lines
wait for the sessions snapshot. At 390 px with WebSocket hello delayed
700 ms, I reproduced the [nightly failure](https://github.com/syalia-srl/aegis/actions/runs/51433569551/job/158932509498)
on the prior test. The placeholder was absent at mount. The revised test
passed with the same delay and all five assertions intact. All 14 label
tests passed without the delay.

HARNESS-1 through HARNESS-3 and SCOPE-1 and SCOPE-2 retain the same
provider sources, authentication, permitted uses, identity and quota
behavior. The HARNESS-4 evidence above still applies. Only review records
and this test differ from the maximum run at `6574aae8`.
