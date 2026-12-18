# The constitutional protocol

`CONSTITUTION.md` is the rulebook and the maintainer's signature ratifies it.
This page is the procedure that holds a revision or an artifact to it: **three
signatures and nothing else**, on a trust root the maintainer enrolled.

1. A change to the constitution text carries the maintainer's signed chain from
   the base text.
2. A merge to `main` carries one reviewer artifact that names its exact commit.
3. A release carries one reviewer artifact in the tagged tree.

Underneath them sits one enrollment: the maintainer signs the aegis server's
public key, and the gate accepts the trust root because of that signature, never
because the candidate ships it. That is AUTH-2.

The old admission machinery — the authority branch, the verifier pin, the issuer
key, the promotion key, the staging branches, the provenance statement — is
gone. `aegis attest` signs a document the gate verifies with `ssh-keygen`, and
that is the whole mechanism.

## Where the pieces live

| Piece | Location |
|---|---|
| The text and the maintainer's signature | `CONSTITUTION.md`, `.constitution/approval.sig`, receipts under `.constitution/history/` |
| The aegis server's public line | `.constitution/trust/aegis.pub` |
| The maintainer's enrollment of that line | `.constitution/trust/aegis.pub.sig` |
| The maintainer's public key for the text chain | `.constitution/trust/maintainer.allowed_signers` |
| The maintainer's public key for the enrollment | `.constitution/authority/allowed_signers` |
| The reviewer's artifact for a merge | `.constitution/review.json` and `.sig` |
| The reviewer's artifact for a release | `.constitution/release.json` and `.sig` in the tagged tree |
| The gate | `.github/workflows/constitution.yml`, `.github/workflows/release.yml` |
| The rules, runnable | `scripts/constitution/gate.py`, `scripts/constitution/signatures.py`, `scripts/constitution/authority.py` |

The server's private key stays on the server, in
`<state>/keys/attestation` with mode 0600. `.constitution/trust/aegis.pub` is
the line `aegis attest key export` prints, and the gate trusts the line the base
revision carries.

## 1. The maintainer signs the text

The maintainer signs a three-line UTF-8 payload: the repository identity
`github.com/<owner>/<name>`, `old=<digest>` and `new=<digest>`. A digest is the
lowercase SHA-256 of the exact document bytes, or the literal `absent` for a
missing file. The namespace is `constitution` and the principal is `maintainer`.

`CONSTITUTION.md` changes only through that signature. An amendment commits the
new text, `.constitution/approval.sig` over the final step, and one receipt
under `.constitution/history/<new digest>.sig` per earlier step. The gate
verifies the whole chain from the base revision's text to the candidate's, so a
correctly signed but reordered or stale receipt does not pass.

```bash
python -m scripts.constitution sign-transition \
  --key /path/to/maintainer-key \
  --repository syalia-srl/aegis \
  --old CONSTITUTION.md --new /tmp/CONSTITUTION.md \
  --out .constitution/approval.sig

python -m scripts.constitution verify-transition \
  --root . --repository syalia-srl/aegis \
  --base "$(git merge-base HEAD origin/main)" --revision HEAD
```

The gate runs the checker from the **base** revision with the base's
`maintainer.allowed_signers`, so a candidate cannot enroll its own key. When the
base has no checker at all — the bootstrap — it runs the candidate's, and
additionally requires the chain to be signed by the pinned maintainer
fingerprint below.

## 2. The authority is enrolled by the maintainer

AUTH-2 says the admission authority is established independently of the
candidate. The gate reads `.constitution/trust/aegis.pub` from the trust root
and accepts it only with a detached `ssh-keygen -Y` signature over that file's
exact bytes, newline included:

| Field | Required value |
|---|---|
| the file | `.constitution/trust/aegis.pub` |
| the signature | `.constitution/trust/aegis.pub.sig` |
| the namespace | `constitution-authority` |
| the principal | `maintainer` |
| the signers | `.constitution/authority/allowed_signers` |
| the signer's fingerprint | `SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM` |

The fingerprint is the constant `MAINTAINER_FINGERPRINT` in
`scripts/constitution/authority.py`, and the gate workflow sets it the same way.
The candidate cannot change it: on every pull request after the founding one the
workflow, the checker and the constant come from the base branch. On the
founding pull request they come from the candidate, so the reviewer compares the
fingerprint above with the workflow's `MAINTAINER_FINGERPRINT` and with the
constant before trusting either.

The maintainer produces the signature over the file exactly as committed:

```bash
ssh-keygen -Y sign -f /path/to/maintainer-key -n constitution-authority \
  .constitution/trust/aegis.pub
```

`ssh-keygen` writes `.constitution/trust/aegis.pub.sig` beside the file. Commit
both, in the same commit.

A reviewer runs the same check the gate runs:

```bash
uv run python -m scripts.constitution verify-authority \
  --root . \
  --fingerprint SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM
```

It prints the fingerprint, the key's SHA-256 and the files it read, and exits
non-zero when the signature is missing, was made by another key, or covers a
different key line. `verify-article AUTH-2` runs the same check.

### Bootstrap

On the pull request that first brings the gate to `main`, the base has no
`.constitution/trust/aegis.pub`. That run reads the trust root, the enrollment,
the checker and the aegis code from the candidate, and marks its report
`bootstrap: true`. It is still a bootstrap, not a free pass: the enrollment must
verify under the pinned fingerprint, the maintainer's transition chain must be
signed by that same fingerprint, and the signature, the subject and the reviewer
issuer are still required. From the next pull request the base carries the key
and its enrollment, and the gate trusts those.

The maintainer must sign `.constitution/trust/aegis.pub` before the founding
pull request can pass. It does not exist in the candidate until then, and
`verify-authority` refuses it with `no signature at`.

### Rotation

A new `.constitution/trust/aegis.pub` line needs a new
`.constitution/trust/aegis.pub.sig` from the maintainer, committed in a normal
pull request. The gate trusts the base's key and enrollment, so the rotation
pull request's artifact is verified with the key the base carries; from the next
merge the new line and its signature are the base's and the next artifact must
be signed by the new key. Commit the two files together: a key line without its
signature stops every later gate run, and the maintainer is the only one who can
restore it.

## 3. The reviewer attests a merge

A merge to `main` needs `.constitution/review.json` and `.constitution/review.json.sig`
at the head: an `aegis-attestation/v1` document the aegis server signed after
running the reviewer's alias at one fixed commit. The gate checks:

| Field | Required value |
|---|---|
| the signature | verifies under `.constitution/trust/aegis.pub` |
| `claim` | `constitution-check` |
| `subject.repository` | this repository |
| `subject.pull_request` | this pull request |
| `verdict` | `pass` |
| `result.exit` | `0` |
| `issuer.agent` | `reviewer` |
| `checks` | includes `independent-session` |
| `author` and `issuer` | identified author and reviewer with distinct session IDs and distinct agent names |
| `issued_at` / `expires_at` | unexpired |
| `subject.commit` | the head, or its parent under the artifact rule |

The gate never runs the reviewer and never reads the note. It runs on
`pull_request_target`, so the workflow that judges a pull request comes from
the base branch; a `pull_request` workflow would come from the merge ref, where
the candidate can change it. How the reviewer establishes that the applicable
articles are met is the reviewer's job: it reads the diff, `CONSTITUTION.md` and
the provider terms, runs the article commands below and the `constitution-check`
alias, and signs its verdict.

```yaml
# .aegis.yaml, on the machine whose key the trust root carries
attest:
  server: aegis@vps
  commands:
    constitution-check:
      run: "uv run pytest -q tests/test_constitution_gate.py"
      agents: [reviewer]
      independence: true
      timeout: 1800
```

```bash
aegis attest constitution-check --pr 1223 --verdict pass \
  --note "Read the diff and the applicable articles; they pass." \
  --out .constitution/review.json
```

### The artifact commit rule

An artifact cannot name the commit that adds it, because that commit does not
exist yet. So the subject is the head, or the head's parent when the last commit
changes only `.constitution/review.json` and `.constitution/review.json.sig`.
Commit the artifact on its own, and the gate accepts the commit it names. A last
commit that also changes code is refused.

## 4. The reviewer attests a release

`.constitution/release.json` and its `.sig` travel in the tagged tree. Before
anything is published, the release workflow verifies the same fields with claim
`constitution-release`, against the tag's commit or the parent under the same
artifact rule. The reviewer's alias for a release is expected to cover every
constitutional article; the document records that the command ran and its verdict, and
the gate reads the verdict, not the prose.

```bash
aegis attest constitution-release --tag v2.23.0 --verdict pass \
  --note "Reviewed the constitutional articles for the tagged tree." \
  --out .constitution/release.json
```

## 5. The reviewer's article commands

`verify-article` is the reviewer's tool, not a gate step: the gate must not run
candidate code, so the workflow never calls it. It reads the candidate at
`--revision` and exits non-zero on a violation or on missing evidence. Run it
from a checkout of the candidate, at the commit being reviewed:

```bash
uv run python -m scripts.constitution verify-article HARNESS-2 \
  --root . --repository syalia-srl/aegis --revision <sha> --base <sha>
```

The articles with a mechanical command:

| Article | What the command decides |
|---|---|
| `AUTH-1` | the maintainer's signed chain runs from the base text to this text |
| `AUTH-2` | the aegis key is enrolled by the maintainer under the pinned fingerprint |
| `VERIFY-2` | every mechanical article has a command and every other has its reason |
| `HARNESS-1` | every public provider value names its source, and the adapter tests pass |
| `HARNESS-2` | aegis implements no provider authorization endpoint, secret or code grant |
| `HARNESS-4` | candidate-bound evidence covers both declared bounds for every versioned harness, and each maximum matches the observed stable |
| `SCOPE-1` | no user model, identity assignment or member registry ships |
| `SCOPE-2` | the quota and cascade tests pass, including the failure paths |

### HARNESS-2 evidence for the Canvas runtime

The verifier reads the candidate's committed Git objects. An executable binary
with no inspection remains unresolved. For the Canvas QuickJS runtime, provide a
reviewer-controlled directory with the actual distribution files and reconstructed
browser bundle through `AEGIS_HARNESS2_QUICKJS_REFERENCE`. Use a directory outside
the checkout. All text implementation, including the bundle, still goes through
the ordinary authorization-flow check. The verifier parses the committed consumer
as JavaScript with Acorn from the reviewer's Node installation (Node 22.22.2 in
CI). It requires a static named import of `loadQuickJS` bound locally as
`loadQuickJS` from `../vendor/quickjs/quickjs.mjs`, without linking or evaluating
candidate modules. Separately, it compares every runtime and license member byte
for byte and uses Node to validate the WebAssembly module and enumerate its host
imports without instantiating it. An unverified consumer import, missing member,
missing evidence, invalid WebAssembly module or unexpected host import blocks
the mechanical result.

Nightly slow shards and release hermetic tests prepare the reference in a fresh
runner directory and expose it only to their pytest invocation. The builder
resolves exact package versions from the public npm registry in an isolated
environment, disables install scripts and verifies registry signatures before
running esbuild. The public registry and build tool are trust inputs. The
reference starts without the candidate's npm configuration, lockfile, distribution
files or digest list.

To reproduce the positive test from a clean checkout, run `uv sync --locked`
and put Node 22.22.2 and its bundled npm on `PATH`. Keep the generated lockfile,
npm cache and build log with the review. For independent review, inspect the
builder or run an independently obtained copy of the procedure.

```bash
# Reproduce the CI test with a freshly built reference
reference=$(mktemp -d /tmp/quickjs-reference.XXXXXX)
bash scripts/build-quickjs-reference.sh "$reference" > "$reference.log" 2>&1 &&
  AEGIS_HARNESS2_QUICKJS_REFERENCE="$reference" \
  uv run pytest -o addopts= -p no:cacheprovider -q \
  tests/test_constitution_articles.py::test_harness2_passes_on_this_candidate
```

The same environment variable supplies the reference when running local targets
that include the slow test, such as `make test-slow` and `make test-all`.
Running the positive case with the variable unset must fail with
`QuickJS: independent runtime evidence required`.

The registry signature binds the package version and archive integrity. It does
not attest how upstream built the archive. The WASM import names are minified.
Review their bindings in the reconstructed JavaScript (memory, libc support and
QuickJS callbacks), then review the Aegis host callbacks. The mechanical check
establishes identity and the shape of the host boundary. Separately observe the
installed wheel serving the matched bundle and WASM, exercise its guest isolation
in Chromium, and challenge the verifier with a provider flow, an opaque
replacement, and a missing runtime member. The article command and its slow
test can use the prepared directory offline. Neither the installed client nor
the article command fetches it.


Four articles are not mechanically checkable in this tree, and the command says
so instead of pretending:

- `VERIFY-1` is the gate itself: it authenticates the reviewer's artifact.
- `VERIFY-3` is the reviewer's independence, which the artifact establishes.
- `VERIFY-4` is the reviewer's challenge, which the reviewer reproduces.
- `HARNESS-3` is the applicable provider terms, which only the reviewer can read
  and judge.

`HARNESS-1` inspects the packaged catalogue the candidate reads and exercises
the ranking loader with synthetic cached, override and retrieved snapshots.
For the catalogue bound to the registered ranking producer, it checks each
model or offer association against independent evidence of that producer's
output. It observes the effective catalogue after the ranking loader applies
merges and overrides, then checks the associations through their consumers.
A witnessed association remains in scope if it moves to another resource.
The verifier requires a uniquely identifiable input record for each effective
association. It reports unresolved if the merge obscures the winning origin.
Snapshot dates, row order and other records do not affect producer evidence.
It compares each observed model and offer field through its consumer with
the original resource's field, record or catalogue declaration. A merge
must preserve the contributing declaration. A combined header alone cannot
supply it, and coincident values from conflicting sources leave the field
unresolved. The built-in loader selects one snapshot at a time. Its
packaged fallback uses records that already carry their own sources.
For a new or changed association, record the producer's reviewed output and
its revision in `scripts/constitution/ranking-producer-evidence.json`. The
command returns unresolved if that witness is missing or ambiguous.
Other catalogues use their own declared sources.
It also runs the adapter and quota-source tests. `SCOPE-2` runs the three
protected cascade and workflow files. Both commands execute candidate code in
a clean environment, so reviewers run them only on a candidate they chose.

### Release compatibility evidence

Run `verify-article HARNESS-4 --compatibility-evidence <file>` on the release
candidate. The file is JSON with the full candidate SHA in `revision` and
the GitHub Actions run IDs for `min` and `max` under `canary_runs`.

The verifier resolves each stable version from its official distribution
channel. It fetches each run from the repository's GitHub Actions API and
requires a successful canary workflow on the candidate SHA. It verifies
the tested versions and a passing turn for each harness from the workflow's
published artifacts. An unavailable source or missing result leaves the
release without sufficient evidence. For an admission that does not
publish, exercise the verifier with permitted and deliberately invalid
evidence.

## Independence

A reviewer agent that did not write the change issues the artifact; a person
attesting from a shell is not an agent, so the agent rule does not apply to
them. `aegis attest` refuses when the caller is the commit's author, when the
journal has no author for it, or when the alias does not list the caller's
agent. Nothing here decides product scope, pricing or licensing terms; those
stay with the maintainer, who reads the pull request.

## What this does not claim

A compromised server, a reviewer that signs without reading, or two agents of
the same person are outside what a signature can show. The artifact binds a
verdict to a commit; it does not prove the verdict was wise.
