# Constitutional admission and publication

`CONSTITUTION.md` is the rulebook, ratified by the maintainer's signature. This
page is the same-repository procedure that holds a revision or an artifact to
it.

## Where the pieces live

| Piece | Location |
|---|---|
| The rulebook and its two receipts | `CONSTITUTION.md`, `.constitution/` on the candidate branch |
| Verifier, trust root, sandbox, promotion logic | `refs/heads/authority` (protected) |
| Admission workflow | `.github/workflows/constitution.yml` on `main` |
| Promotion workflow | `.github/workflows/promote.yml` on `main` |
| Issuer key | `constitution-issuer` environment |
| Promotion deploy key | `constitution-promotion` environment |

There is no external authority repository and no second verifier copy. The
workflow checks out the authority revision pinned by
`CONSTITUTION_VERIFIER_REF` into `authority/`, separately from the candidate.
A pull request cannot edit `main` or `authority`, cannot choose its verifier,
cannot mint a verdict, and cannot reach the signing or deploy credential.

## Admission

Dispatch `constitution` on `main` with the candidate ref, base and head. The
run:

1. validates every input before any candidate checkout;
2. evaluates every applicable article with no credential;
3. runs the protected behavioral command in an unprivileged sandbox with no
   network;
4. re-evaluates the same revision with `--no-execute`, authenticates the
   execution origin, and signs the fresh verdict in `constitution-issuer`.

A missing reviewer certificate, a stale certificate, a candidate that edits its
enforcement inputs, or a trust root that is not the pinned authority is a
blocking verdict. The signed verdict names the exact repository, revision,
base, head, merge ref and tree.

## Promotion

Dispatch `promote` on `main` with the PR number. It re-resolves the PR, calls
the admission workflow, verifies the signed verdict, the exact merge ref and
tree, the live deploy-key inventory and the hosted checks, and only then
fast-forwards the target ref with the deploy key. `main` is never written by a
candidate job and never force-pushed or deleted.

## History

Receipts, certificates and provenance produced by the retired external
authority are preserved under `authority/historical/` on the authority ref.
They are authentic history for an old candidate and are never reused.
