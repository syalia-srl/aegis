# PR #1302 constitutional review

**Approved** on 23 December 2026 at `5716c5ffd4529773257e07b484d8bf00b0390af1`
against `release/2.23` at `e40eab584421b7440d5a258747aae7cb00912592`.
I independently reviewed the six added lines in the attachment-only browser test.

## What the test verifies

[Issue #1200](https://github.com/syalia-srl/aegis/issues/1200) records an
eight-second wait for a header after the turn ended. The
[PR](https://github.com/syalia-srl/aegis/pull/1302) documents two nightly
timeouts. Neither run captured row coordinates. The controlled case shows
why turn completion alone cannot establish eligibility for a pin. The
cause of those hosted timeouts remains open.

The supplied base log shows the original wait expiring with the only
request's bottom 269.19 px below the transcript top. I repeated the
forced scroll on the head at 390 × 640. The same starting position had
a hidden header. The test passed in 11.26 s with both filename markers
in a 2,438-character header.

I also measured both waits without forcing the starting position. With
the row bottom 60.19 px below the top the header stayed hidden. At
59.81 px above it the header appeared. The case passed in 10.57 s.
The existing `place` helper scrolls and reads the actual row rectangle.
Each new sign assertion reports the measured position on failure.
The helper samples before its final settling delay, so these checks do
not track every frame.

The test now exercises both sides of the visibility rule. It still
requires all 20 uploads, turn completion, a nonempty pin within the
original eight-second wait, the first and last filename markers, collapsed
state, exclusion of reply text, pane containment and no browser errors.
No marker or timeout changed. Explicit positioning removes reliance on
where automatic scrolling stops. The separate follow and one-pixel
threshold checks remain intact. I found no weakened verification.

## Articles

- **HARNESS-1**. The browser reads fixture filenames and DOM geometry. No provider data source changes.
- **HARNESS-2**. The fake agent requires no provider sign-in. Authentication is unchanged.
- **HARNESS-3**. The test adds no provider request, credential use or OAuth behavior.
- **HARNESS-4**. The manifest, clients and canary inputs are identical to the base. The [release review](../v2.23.1/review.md) records both bounds.
- **SCOPE-1**. Scrolling one transcript changes no identity or session ownership rule.
- **SCOPE-2**. No quota, allocation or retry logic changes.
