# PR 1280 constitutional review

I independently reviewed d9794e4b through 0c5e1f7c, including the fixes for
three defects reproduced at 8573ebcc. This stage requires explicit Markdown
creation. Canvas remains the default.

## Findings by article

- HARNESS-1 and HARNESS-2. The new operations store document revisions,
  interaction values and delivery receipts within the session's local state.
  They obtain no provider metadata or quota information and add no login
  flow or credential lookup.
- HARNESS-3. Delivery uses the existing session message operation and a
  session-scoped nonce. The interactive page runs in an opaque sandbox.
  Its documented API proposes state and receives updates. The host owns
  the send action. I used the simulated CLI and real MCP endpoint for the
  browser checks, without contacting a model provider.
- HARNESS-4. The diff changes no adapter compatibility bounds. Compatibility
  across the declared versions remains a release check.
- SCOPE-1 and SCOPE-2. Artifact ownership follows the existing session.
  The per-tab queue, source authorship labels and receipts introduce no
  user accounts, quota pooling, routing or management.

## Independent browser checks

At 8573ebcc I observed a stale mounted card, a blocked decision and a send
containing a later edit. On the fixed tree, I delayed a state write, used
the host send button with quantity 6, published conflicting CSS through
MCP and edited the heading after the gesture. After Keep mine, one message
referenced revision 3. Reading that revision over MCP returned all three
original inputs. Only revision 4 contained the later heading.

In a second run a clean mounted card advanced to revision 2. A conflicting
field rename preserved both 5 and the pending 8 through reload. Applying the
local answer restored 8 after a second reload with zero sends. I also checked
the recorded Alt+Enter retry receipt against both source revisions.

No constitutional discrepancy found. The browser checks use Chromium.
A physical phone's keyboard and selection handles remain unverified.
Historical migration and switching the default are outside this review.

## Follow-up through d2188e59

I checked the three CI fixes after the initial review. The extracted iframe
bootstrap has the same function body byte for byte. The keyboard rule still
covers the host runtime and only exempts named sandbox scripts alongside
the host registry. The policy tests supply a valid request nonce and treat
artifact IDs as local to the session already named by log_id, matching the
server lookup in resolve. The change leaves the production policy and
nonce validation intact. The site stylesheet matches the client copy.
These changes do not alter the conclusions above.
