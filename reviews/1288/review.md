# PR #1288 · Send to Agent changes

I reviewed the diff from `b11904f4` to `d9514f7d9ca324aafd1f7f0300a40e209ee7ebb3` against issue #1287 and the Constitution. I found no functional or constitutional blocker.

## What reached the agent

I reran the independent Source reproducer against a fresh server in Chromium. Interactive permitted only quantity edits. Removing the first of 100 rows in Source and appending a new row produced a 374-byte prompt at the simulated CLI. It contained two Markdown edits, a deletion at row 0 and an insertion at original offset 100. None of the 99 surviving product names appeared. The repository tests confirmed the same two row operations in Source and Rich Edit.

The distinction in `artifact_changes.message` matters. Interactive permissions constrain row matching while the Markdown stays fixed. When the source changes, the comparison can match surviving rows across a shift. Both quantity swaps sent only the changed cells. The Interactive row replacement and combined row and column deletion omitted surviving product names. The heading and trailing word reached the CLI without the table, and two subsequent sends on one revision each reported one cell. Applying the independent prose test's edits backwards reconstructed both submitted texts exactly.

I ran 9 Chromium cases and 36 comparison, revision and primer tests. All passed. I also exercised four submissions through the receipt store with supplied form answers. The initial and repeated unchanged sends reported no changes. The other messages identified a removed key, a changed quantity, edits to Markdown, CSS and JavaScript, and the answer reset after the script changed. View data stayed out.

`markdown_artifacts.reserve` selects the latest accepted receipt for this artifact. A retry reuses its frozen message and attachment references. The full validated answer remains in the receipt. The tests cover pending reservations, late acceptance, concurrent retries, repeated text and the revision reference for edits exceeding the 4 KiB source budget. Row matching compares snapshots and cannot recover the user's exact sequence of edits when rows are indistinguishable.

## Constitution

- HARNESS-1 through HARNESS-3 remain satisfied. The new dependency compares text locally. The MCP primer describes the new message format. Delivery still uses `session.send` with the original nonce mapping and authorized attachments. No provider data source, authentication flow, credential use or provider call changed.
- HARNESS-4 governs release compatibility. This PR changes no harness version bounds or invocation protocol. The simulated CLI verifies message content. This review did not certify a release or exercise live providers.
- SCOPE-1 and SCOPE-2 remain satisfied. Receipts stay in the session database and comparisons are scoped to one artifact. The change introduces no user identities, account switching or quota management.
