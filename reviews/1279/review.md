# PR 1279 constitutional review

I reviewed the diff from 2c329d4b through 30c79c82 independently of the
implementation. The executable change is the standalone editor, its shared
CodeMirror bundle and a language loader export. The design documents describe
later changes to the server. This PR does not implement those changes.

## Applicable articles

- HARNESS-1 through HARNESS-3. The demo reads three local source strings and
  stores their snapshot in browser local storage. Neither the editor nor its
  runtime reads provider metadata, credentials or quotas, authenticates with
  providers or invokes a harness. The preview has scripts disabled. Interactive
  runs in a separate sandbox without same-origin access or an agent bridge.
- HARNESS-4. This PR changes no supported harness version or adapter and
  publishes no release. Version bounds still require release verification.
- SCOPE-1 and SCOPE-2. The snapshot belongs to the local browser. There is
  no account registration, ownership model, quota routing or quota management.

## Evidence and limits

On 9c4286bb I reproduced missing previews after intervening prose and extra
quote markers in multiline HTML. On 30c79c82 I repeated the cases in Chromium
at 390 px. Both tables rendered, the intervening text remained visible and
the quoted div displayed only its contents. A simulated tap followed by text
insertion and undo restored the exact source. The added regression tests cover
editing the second sibling, nested quotes and undo. Touch emulation cannot
verify a physical phone's virtual keyboard or selection handles.

No constitutional violation found. This review covers the standalone demo
only. Persistence on the server, message delivery and migration require
separate reviews when implemented.
