# PR #1294 · Release 2.23 tab tests

Approved for #1293. I reviewed `efe091b5641f684d4e7d7bf58dc125786c29f14b`
against `release/2.23` at `a39405c8f66977351b356d469988769c18a16de8`.
Only the two browser tests changed.

## Functional review

I ran both focused cases in series with the PR's diagnostic probe, a fresh
server per case, simulated clients and real Chromium. Both passed in 26.11 s.
The PR also records 50 passing cases across the two modules without the probe.

The temporary loopback content script sends each zoom request to the extension
worker, which calls `chrome.tabs.setZoom` on the sending tab. This removes the
wait for a Playwright worker startup event. The GitHub timeout did not recur
locally, so its original cause remains unconfirmed.

At 125% the probe measured 656 CSS pixels and a device pixel ratio of 1.25.
Focus moved to `hdr-burger` and the menu stayed closed. At 100% it measured
820 CSS pixels and a ratio of 1. Focus returned to `sessions-toggle`. Both
width and focus conditions at the 760 px breakpoint remain intact.

The drag helper still requires 350 ms of stable row identities. It now resolves
both selectors and captures both rectangles in that same browser callback.
Each selector must match exactly one visible row with nonzero dimensions.
On the fourth drag, the probe renamed the group over the WebSocket after
measurement and before pointer movement. The old row lost its box and its
replacement had one. The native gesture still moved the group above the session.

The test retains pointer input, both drop directions for sessions and groups,
the separate mid-drag rename, gap and invalid drops, layout cancellation,
reload persistence, edge scrolling, Escape and the page error check. No timeout,
marker, retry policy or CI gate changed.

## Constitutional review

HARNESS-1 through HARNESS-3 and SCOPE-1 through SCOPE-2 are unaffected.
The test extension and row measurements introduce no provider data access,
authentication, provider calls, user identities or quota management.
HARNESS-4 remains a release check. This diff changes no supported versions
and the simulated clients establish no compatibility bounds. I found no
constitutional discrepancy.
