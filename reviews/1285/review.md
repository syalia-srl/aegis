# PR #1285 independent review

Approved for #1284. I reviewed 05efbc52..0665b4cc. No blocking findings.

## Constitution

The six files change client and site styles, HTML fragment measurement,
browser coverage, help and release notes. The client measures the existing
script-disabled preview in place. Its sandbox and content policy are unchanged.

HARNESS-1 through HARNESS-3 introduce no requirements for this diff because
it neither reads provider information nor changes authentication, credentials
or provider calls. HARNESS-4 applies at release. The patch changes no supported
versions. SCOPE-1 and SCOPE-2 are satisfied. It adds no user model, identity
mapping, quota management or switching.

## Browser evidence

I ran the layout regression and both existing non-Markdown phone tests in
Chromium against fresh servers. All three passed. I also measured the layout
in the real client. At both tested heights, Interactive, Source and Rich Edit
filled the dock and viewer from the last visible toolbar to the bottom with
zero gap. In the 390 px viewer, Source used 779 of 939 px below 160 px of
controls. Rich Edit used 825 px below 114 px of controls. Focus near the
bottom and scrolling inside the editor passed.

The earlier failure log shows the frame/body comparison timing out. On the
reviewed head, the wrapping table and its frame both measured 42 px high in
the wide viewer, 114 px at 390 px and 42 px after widening again. Both were
96 px in the dock. The observer skips unchanged widths and disconnects on
widget destruction. The supplied screenshots show the last line and following
paragraph at both narrow widths.

## Scope and gaps

Chat keeps its height limits. Comparing the two client assets from the base
with the head at 1720 × 860, Interactive and Source retained their sizes.
Rich Edit also gets the active-line change and intrinsic frame sizing in chat.
Its sample frame shrank from 240 px to the body's 42 px, removing empty space.

The desktop Phone width button already fails to narrow Markdown Interactive.
With both base and head assets, the button showed pressed while the viewer
frame stayed 1460 px wide. The toggle targets iframe[data-artifact], which
the Markdown runtime does not use. This is separate from resizing the actual
viewport and predates this patch. The existing phone tests exercise the
non-Markdown path.
