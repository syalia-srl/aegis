# PR 1282 constitutional review

I independently reviewed the change from 52e3a7a5 through 8df4e4e7.
New documents use Markdown, CSS and JavaScript. The previous formats keep
their readers. Closed Markdown records expose saved content without
granting a live editing session.

## Constitutional findings

- HARNESS-1 and HARNESS-2. The new parser dependencies process the published
  Markdown grid locally. The card and history readers handle document sources
  and responses. No provider data lookup, credential use or login flow was
  added.
- HARNESS-3. The MCP examples and tools describe the new format and its
  human send action. Delivery still uses the existing session transport.
  I tested it through the real MCP endpoint and a simulated CLI. The changes
  introduce no provider API integration or client impersonation.
- HARNESS-4. The change updates harness-facing instructions and test cases.
  It does not publish a release or change the support range. Release-time
  verification against supported harness versions is still required.
- SCOPE-1 and SCOPE-2. Access remains scoped to the owning session. The
  table binding checks allowed edits against the saved document revision.
  It adds neither account management nor provider quota controls.

## Verification and limits

On the first installed wheel I reproduced two rejected valid responses
and a stale header. I reran all three cases on the corrected wheel. Send
from Source after reset delivered 3. With a neighboring HTML table, the
interactive answer delivered 4. Renaming Quantity to Units changed both
the displayed header and the response while preserving the numeric qty
field. Each case produced one message for revision 2.

I compared the 253 client assets and three server modules in the wheel,
installation and checkout. All matched. I reviewed the offline and rollback
tests and their passing records. The rollback test boots the previous wheel
on a copy and compares the original Markdown databases byte for byte.
Chromium phone-width evidence does not establish keyboard and selection
behavior on physical hardware. No constitutional violation found.

## Help page follow-up

I reviewed f809309c after the help page check failed. It moves the existing
introduction ahead of the first section without changing any heading.
All 13 help page tests passed. I rebuilt and installed the wheel offline
and compared 567 installed package files against the tested installation.
Only help/artifacts.md changed. The constitutional findings still apply.
