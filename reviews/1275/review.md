# Constitutional review for PR #1275

**Pass.** Independent review of the 35 files changed from `bc88e071` to
`d0cde79f` for issue #1274 found no constitutional violations or blocking defects.

## Applicability and evidence

All six product articles remain byte-for-byte unchanged.

| Articles | Assessment |
|---|---|
| HARNESS-1, HARNESS-2, HARNESS-3 | No changes to provider information sources, authentication, credentials or harness interactions. Existing product tests remain intact. |
| HARNESS-4 | Applies to the release procedure. `know-how/releasing.md` retains verification of both compatibility bounds and the latest stable versions, with independent review before tagging. |
| SCOPE-1, SCOPE-2 | No changes to user identity, quota management or continuation behavior. Both SCOPE-2 regression suites remain intact. |

`AGENTS.md` requires independent Markdown reviews for every PR and release,
refreshed when the candidate changes. The removed scripts, workflows and
tests implement the retired authorization and verification rules.

General `aegis attest` functionality and `tests/test_attest.py` remain unchanged.
Comparing the release workflow against the base confirms that all five retained
jobs preserve their behavior after removing the constitutional gate dependency
and updating diagnostic wording. Archive checksums, signed provenance and
publication verification remain in place.

## Checks and gaps

- `git diff --check bc88e071` passed.
- CI-pinned rift v0.9.0 passed all 14 rules. The locally installed v0.8.1 reported four errors.
- All 128 changelog fragments passed validation.

The independent reviewer inspected the product tests and release workflows
without executing them. Actual harness compatibility remains a release-time
obligation.
