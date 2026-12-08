# Constitutional admission and publication

`CONSTITUTION.md` is the rulebook. This page is the procedure that holds a
revision or an artifact to it: the commands, the evidence inventory, the
certificate shape, the amendment path, and the host controls the repository
does not yet provide.

The verifier lives in `scripts/constitution/`. It reads the constitution as
data and never executes candidate code with a publication credential. The
workflows are the rehearsal harness shipped with the repository; production
independence requires a verifier administered outside the candidate.

## What was observed on 2026-12-07

These are measurements, not requirements. Absence is recorded as absence.

| Control | Observation |
|---|---|
| `main` branch protection | `GET .../branches/main/protection` returned 404, "Branch not protected" |
| Repository rulesets | `GET .../rulesets` returned `[]` |
| Force pushes and deletions | the repository endpoint returned `null` for both; with no protection rule, both are permitted |
| `pypi` environment | `protection_rules: []`, `deployment_branch_policy: null`, `can_admins_bypass: true` |
| `constitution-issuer` environment | not configured; the workflow names it but it has no protection rules |
| `github-pages` environment | one `branch_policy` rule; custom branch policies, protected branches `false`, `can_admins_bypass: true` |
| Actions permissions | `allowed_actions: all`, `sha_pinning_required: false` |
| Secrets present | `AA_API_KEY`, `AEGIS_KEYSTORE_B64`, `AEGIS_KEYSTORE_PASSWORD` (names only; values were not read) |
| Initial maintainer key | `SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM`, signature verifies over `github.com/syalia-srl/aegis`, `old=absent`, `new=cd63d509af231f115ac630a3dfe61be7006e8f13acb6a9d83bcdbc1e8a9148db` |
| Signed constitution transitions | `absent -> cd63d509…` in `.constitution/history/<digest>.sig`; `cd63d509… -> 8a47712f…` in `.constitution/approval.sig`; both verify under the pinned key |
| Shipped provider catalogue | `src/aegis/data/models.json`: `source=Artificial Analysis`, `url=https://artificialanalysis.ai`, 40 model values each with an `aa` slug, 0 offers, refreshed 2026-10-30 |

Nothing above is an external control. The admission workflow is dormant until
a maintainer sets `CONSTITUTION_ENFORCEMENT=enabled`; see *Activation*.

## Commands

Run from the repository root with `uv`:

```bash
# Inventory every article; a missing, duplicate, renamed or unknown article is an error.
uv run python -m scripts.constitution inventory --constitution CONSTITUTION.md

# Evaluate every applicable article for a candidate revision.
uv run python -m scripts.constitution verify \
  --repository syalia-srl/aegis --revision "$SHA" --base "$BASE" \
  --event admission --trusted-root /path/outside/the/candidate \
  --certificate /path/reviewer-cert.json --evidence /path/evidence.json \
  --pull-request 1223 --output verdict.json

# One article, for a reviewer reproducing a single failure.
uv run python -m scripts.constitution verify-article VERIFY-3 \
  --repository syalia-srl/aegis --revision "$SHA" --base "$BASE" \
  --event admission --trusted-root /path/outside/the/candidate

# Authenticate a verdict from its designated issuer.
uv run python -m scripts.constitution admit --verdict verdict.json \
  --signature verdict.sig --trusted-root /path/outside/the/candidate \
  --repository syalia-srl/aegis --revision "$SHA" --base "$BASE" --out admission.json

# Bind the built bytes to a signed publication verdict.
uv run python -m scripts.constitution attest-publication \
  --trusted-root /path/outside/the/candidate --repository syalia-srl/aegis \
  --revision "$SHA" --kind pypi --release-event tag --artifacts dist \
  --admission-verdict admission/verdict.json --admission-signature admission/verdict.sig \
  --key "$ISSUER_KEY" --out publication.json --signature publication.sig

# Recheck the downloaded bytes before the credential-bearing publish step.
uv run python -m scripts.constitution publication-check \
  --trusted-root /path/outside/the/candidate --repository syalia-srl/aegis \
  --revision "$SHA" --kind pypi --release-event tag --artifacts release/dist \
  --verdict publication.json --signature publication.sig --issuer verifier \
  --require-admission

# The whole positive and negative rehearsal, including PyPI and Pages event paths.
uv run python -m scripts.constitution rehearse --out-dir /tmp/constitution-rehearsal

# Refuse to call the host ready while a control is absent or candidate-owned.
uv run python -m scripts.constitution readiness --snapshot host-snapshot.json

# Activation needs both ready host controls and a signed admission verdict.
uv run python -m scripts.constitution activation --snapshot host-snapshot.json \
  --verdict admission/verdict.json --signature admission/verdict.sig \
  --trusted-root /path/outside/the/candidate --repository syalia-srl/aegis \
  --revision "$SHA" --tree "$TREE"
```

Every command prints one JSON document and exits non-zero on a refusal. A
reviewer reproduces an article with the command named in that article's result.

## Evidence inventory

Each mechanically verifiable article has one command, identified by its ID.
`verify` runs all applicable ones and aggregates VERIFY-1.

| Article | What the check reads | Applies at admission when | Command |
|---|---|---|---|
| AUTH-1 | `CONSTITUTION.md`, `.constitution/approval.sig`, `.constitution/history/*.sig`, the externally authenticated signer | the document moved or the initial one is adopted | `verify-article AUTH-1` |
| AUTH-2 | enrolled key, trust root outside the tree, external authority | always | `verify-article AUTH-2` |
| VERIFY-1 | every other article's verdict | always | `verify` |
| VERIFY-2 | the check registry and CLI dispatch | always | `verify-article VERIFY-2` |
| VERIFY-3 | reviewer certificate and implementer identities | HARNESS-3 or a scope article applies | `verify-article VERIFY-3` |
| VERIFY-4 | challenge evidence bound to the final revision | a checker, input or guarantee moved | `verify-article VERIFY-4` |
| HARNESS-1 | shipped provider data, quota sources and behavior | a harness or quota path moved | `verify-article HARNESS-1` |
| HARNESS-2 | authorization endpoints, secrets and code grants | a harness or sign-in path moved | `verify-article HARNESS-2` |
| HARNESS-3 | the reviewer's terms assessment | a harness path moved | `verify-article HARNESS-3` |
| SCOPE-1 | user classes, identity assignment, member registries | an identity path moved | `verify-article SCOPE-1` |
| SCOPE-2 | quota switching, pooling and allocation | a quota path moved | `verify-article SCOPE-2` |

At publication, every article except AUTH-1 and AUTH-2 applies to the artifact.
A missing certificate or evidence is a blocking verdict, not a warning.

## Reviewer certificates

A certificate is canonical JSON with these fields:

```json
{
  "kind": "aegis-constitution-certificate/v1",
  "reviewer": "reviewer",
  "repository": "syalia-srl/aegis",
  "revision": "<40 hex>",
  "event": "admission",
  "pull_request": 1223,
  "articles": {
    "HARNESS-3": {
      "verdict": "pass",
      "evidence": "what was read and run",
      "reasoning": "why it answers this article"
    }
  },
  "issued_at": "2026-12-07T22:00:00+00:00"
}
```

Sign it with `certify --key <reviewer key>`; the namespace is
`constitution-certificate` and the principal is the reviewer's name in the
trusted `reviewers/allowed_signers`. `identities` is signed and must name every
alias the reviewer used, because the verifier compares normalized emails, local
parts, GitHub noreply names and display-name words against every author,
committer, `Co-authored-by` and `Signed-off-by` trailer in `base..head`, plus
`--implementer`. It also reads `git verify-commit` and refuses a reviewer key
that verifiably signed a non-merge commit in the range. A reviewer who
implemented the change is refused even when the signature is valid. A
certificate for another revision is stale and refused.

An undeclared alias on an unsigned commit remains a residual risk: a signed
certificate can only be compared with the identities git recorded and the
caller authenticated. The verifier does not read a forge's merge signature as
the implementer's: it ignores merge commits and counts only a signature this
checkout can verify, so adding a cosmetic signed commit proves nothing. A
range with no verified non-merge signature is unresolved until authenticated
implementer or session provenance separates the implementer from the reviewer.

The trust root is a directory outside the candidate:

```text
trust/
  external                       # written only when the administrator authenticated it
  fingerprint                    # optional pin override, for a rehearsal
  maintainer/allowed_signers
  reviewers/allowed_signers
  issuers/allowed_signers
```

In production it comes from the verifier's own administration (a repository
variable or an independent checkout), never from the candidate. Without the
`external` marker, AUTH-1 and AUTH-2 are `unresolved`: a local copy derived from
the candidate proves internal consistency, not maintainer control or external
trust, and `admit` refuses to authenticate a verdict against it.

## Amendments

1. Change `CONSTITUTION.md` in the candidate and record the old and new bytes.
2. The maintainer signs the three-line payload:

   ```bash
   uv run python -m scripts.constitution sign-transition \
     --key "$MAINTAINER_KEY" --repository syalia-srl/aegis \
     --old path/to/previous/CONSTITUTION.md --new CONSTITUTION.md \
     --out .constitution/approval.sig
   ```

   The payload is `github.com/<owner>/<name>`, `old=<sha256-or-absent>`,
   `new=<sha256-or-absent>`, namespace `constitution`, principal `maintainer`.
   A deletion is `--new absent`; a restoration is `--old absent`.
3. Commit the document and the signature together. When a transition supersedes
   an earlier one, move the superseded signature to
   `.constitution/history/<new digest>.sig` and put the final transition in
   `.constitution/approval.sig`. Admission verifies the whole chain from the
   base revision to the candidate, so the initial receipt and the latest
   signature must both be present and in order. A changed byte, a missing
   receipt, a reordered or stale digest, an unsigned deletion or a signature
   from another key is refused.
4. A candidate may not substitute its own trusted signer or relax the
   enforcement files. AUTH-2 compares `.constitution/authority/*`, the
   constitution workflow, `release.yml`, `pages.yml` and the checker package to
   the base revision; an edit there is refused once a constitution exists.

## The merge candidate, not the pull request head

For a pull request the workflow checks out `refs/pull/<n>/merge`, the two-parent
commit GitHub reports as the tested merge candidate. `--merge-candidate`
requires exactly two parents, the first equal to the base and the second equal
to the PR head. `merge_group` uses the queue's head commit under the same check.
A direct push to `main` is a post-merge audit, not an admission. The verdict and
the admission receipt carry the candidate tree, and a publisher compares that
tree with the tag's tree, so a rebased or substituted commit cannot reuse the
verdict.

A verdict was produced against the GitHub merge ref of this PR (two parents:
the base and the PR head). The exact SHA, parents and tree are recorded in the
PR evidence; that verdict is not an admission verdict and the unresolved
articles below still block it.

## Publication

PyPI and Pages share one boundary: build once without a credential, bind the
artifact hash to the revision and the publication event, sign that binding with
the designated issuer, and recheck the bytes in the job that holds the
credential.

* `release.yml`: `build` runs tests and `uv build` with no publishing
  credential and uploads `dist/` plus `SHA256SUMS`. `attest` (protected
  environment `constitution-issuer`) fetches the admission verdict, hashes the
  downloaded artifacts and signs a publication verdict. `publish` (environment
  `pypi`) rechecks `SHA256SUMS`, runs `publication-check --require-admission`,
  then publishes exactly the downloaded files.
* `pages.yml`: `bundle` packs `site/` into one tar and hashes it. `attest`
  signs the same binding. `deploy` rechecks the tar, unpacks it and uploads the
  same bytes to Pages.
* Both tag push and `workflow_dispatch` are publication events. A verdict names
  its event; reusing a tag verdict for a manual dispatch is refused. Pages
  accepts a main push and a manual dispatch the same way.

## Activation

Production enforcement is not active. Activating it is a separate, audited
change:

1. Create a ruleset on `main` that blocks direct pushes and force pushes,
   requires the admission check, and grants no bypass to the candidate authors.
   The repository currently has none; the workflow's gate alone is not a host
   control.
2. Configure the `pypi` environment with required reviewers and a deployment
   branch policy for tags, and `constitution-issuer` with required reviewers.
   Neither exists today; `pypi` has no protection rules.
3. Provision `CONSTITUTION_TRUST_ROOT_B64` (public keys and pin) from an
   independently administered source, `CONSTITUTION_VERIFIER_REF` (a pinned
   commit of the verifier), and `CONSTITUTION_ISSUER_KEY` as an environment
   secret. The candidate cannot edit repository variables or environment
   secrets.
4. Run the admission rehearsal on a disposable protected branch with a
   non-production publication destination: `rehearse` creates its own
   repositories, keys, wheels and Pages tar under a temporary directory and
   never publishes. Record the baseline and each rejection.
5. Confirm recovery access: the maintainer key offline backup, repository
   administration, the PyPI project owners, and the issuer environment's
   reviewers. Without recovery access, do not enable the gate.
6. Set `CONSTITUTION_ENFORCEMENT=enabled` only after the admission rehearsal
   passes and recovery is confirmed. Removing the variable is the documented
   break-glass and requires repository administration.

## Readiness and review limits

`readiness` reads a snapshot of the host and returns `ready: false` while any
required control is absent or candidate-owned. The observed snapshot for this
repository is `c80c2660…`: no branch protection, no ruleset, `pypi` without
protection rules or a deployment branch policy, `constitution-issuer`
unconfigured, Actions not requiring SHA pinning, and neither the trust root nor
the verifier administered outside the candidate. The workflow is dormant and
candidate-owned; setting a repository variable would not create any of those
controls.

The rehearsal is a mechanism rehearsal. It builds disposable repositories,
keys, a real wheel, a sdist and a Pages tar under a temporary directory and
publishes to a filesystem destination. It does not exercise a protected branch,
a protected environment, a real issuer environment or PyPI. The built-wheel
evidence is real bytes (`4374785d…` and `6dd7f80f…`) bound to a revision and
tree, but its publication verdict was signed by a disposable issuer with
`require_admission=False`; it proves the hash boundary, not admission.

`AUTH-2` on the initial adoption is `unresolved`, not a pass. The candidate only
enrolls the pinned key and keeps the trust root outside the tree; it cannot
establish that an external authority or enforcement exists. Passing
`--external-authority` is a fixture-only assertion used by the rehearsal, and
the real adoption audit does not pass it. Treating the rehearsal or the bootstrap
as production enforcement would be wrong.

## Open verdicts on this adoption candidate

These are recorded, not hidden. They block production activation until a
reviewer resolves them or the article's applicability is formally decided.

* **AUTH-1 is unresolved.** The chain verifies mechanically: the history
  receipt signs `absent -> cd63d509…` and `.constitution/approval.sig` signs
  `cd63d509… -> 8a47712f…`. The trust root used for this audit is still a local
  copy; without an independently authenticated trust root, maintainer control is
  not established.
* **AUTH-2 is unresolved.** Initial adoption only bootstraps a pinned key; the
  host is unprotected and the workflow is candidate-owned. Supplying a trust
  root and a protected-host snapshot is a separate, external change.
* **HARNESS-1 passes mechanically.** The shipped
  `src/aegis/data/models.json` attributes every model value to Artificial
  Analysis (`source`, `url` and an `aa` slug per entry) and ships no offers.
  The article asks for an identifiable source, not a network fetch or a
  particular index: a catalogue-level source covers every model it lists
  unambiguously, a record may name its own source as text or URL, and a
  catalogue that declares several sources for records that name none is
  refused. A source need not be Artificial Analysis, carry a URL or have an
  `aa` slug. Account information remains harness-only; the catalogue check
  refuses an account, quota, token or usage field. Schema and data-quality
  faults belong to `aegis.ranking.valid`, which reports them when the catalogue
  is loaded; they are not constitutional violations, and block this check as
  `unresolved` only when they make attribution unreadable.
  The quota check no longer trusts adapter tests alone. It scans
  `src/aegis/quota/*.py` for a provider endpoint, an HTTP client or a
  credential field, and runs `tests/test_quota_harness_sources.py` at the real
  `Quota` entry point: a harness report is shown, no report is unknown, and a
  tick with a trapped network and canary token files reaches neither. Claude
  reads the turn's own `rate_limit_event`; Codex uses its official app-server
  `account/rateLimits/read`; Cursor and OpenCode Go have no permitted source
  and stay unknown. The direct token reads and Anthropic, Cursor and OpenCode
  usage calls that shipped earlier are removed.
* **HARNESS-3, SCOPE-1 and SCOPE-2 need independent review.** The mechanical
  scans find no user model and no quota switching, and no provider auth flow,
  but a project-wide absence and the provider terms need a signed certificate
  from a reviewer who did not implement the candidate. None is attached yet.
* **VERIFY-4 evidence for the adoption candidate is not final.** The rehearsal
  proves the mechanism on a disposable fixture; final evidence must be produced
  against the admitted SHA by the independently administered verifier.
* **AUTH-2 is a bootstrap.** The candidate introduces the enforcement files,
  which the initial adoption permits. After adoption, edits to them are
  refused.
