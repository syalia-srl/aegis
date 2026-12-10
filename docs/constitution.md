# The constitutional protocol

`CONSTITUTION.md` is the rulebook and the maintainer's signature ratifies it.
This page is the procedure that holds a revision or an artifact to it: **three
signatures and nothing else.**

1. A change to the constitution text carries the maintainer's signed chain from
   the base text.
2. A merge to `main` carries one reviewer artifact that names its exact commit.
3. A release carries one reviewer artifact in the tagged tree.

The old admission machinery — the authority branch, the verifier pin, the issuer
key, the promotion key, the staging branches, the provenance statement — is
gone. `aegis attest` signs a document the gate verifies with `ssh-keygen`, and
that is the whole mechanism.

## Where the pieces live

| Piece | Location |
|---|---|
| The text and the maintainer's signature | `CONSTITUTION.md`, `.constitution/approval.sig`, receipts under `.constitution/history/` |
| The aegis server's public line | `.constitution/trust/aegis.pub` |
| The maintainer's public key | `.constitution/trust/maintainer.allowed_signers` |
| The reviewer's artifact for a merge | `.constitution/review.json` and `.sig` |
| The reviewer's artifact for a release | `.constitution/release.json` and `.sig` in the tagged tree |
| The gate | `.github/workflows/constitution.yml`, `.github/workflows/release.yml` |
| The rules, runnable | `scripts/constitution/gate.py`, `scripts/constitution/signatures.py` |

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
base has no checker at all — the bootstrap — it runs the candidate's.

## 2. The reviewer attests a merge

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
| `issued_at` / `expires_at` | unexpired |
| `subject.commit` | the head, or its parent under the artifact rule |

The gate never runs the reviewer and never reads the note. It runs on
`pull_request_target`, so the workflow that judges a pull request comes from
the base branch; a `pull_request` workflow would come from the merge ref, where
the candidate can change it. How the reviewer
establishes that the applicable articles are met is the reviewer's job: it reads
the diff, `CONSTITUTION.md` and the provider terms, runs the `constitution-check`
alias, and signs its verdict.

```yaml
# .aegis.yaml, on the machine whose key the trust root carries
attest:
  server: aegis@vps
  commands:
    constitution-check:
      run: "uv run pytest -q tests/test_constitution_gate.py"
      agents: [reviewer]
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

### Bootstrap

On the pull request that first brings the gate to `main`, the base has no
`.constitution/trust/aegis.pub`. That run reads the trust root, the checker and
the aegis code from the candidate, and marks its report `bootstrap: true`. The
signature, the subject and the reviewer issuer are still required. From the next
pull request the base carries the trust root and the gate is judged by its own
ancestor.

## 3. The reviewer attests a release

`.constitution/release.json` and its `.sig` travel in the tagged tree. Before
anything is published, the release workflow verifies the same fields with claim
`constitution-release`, against the tag's commit or the parent under the same
artifact rule. The reviewer's alias for a release is expected to cover all
eleven articles; the document records that the command ran and its verdict, and
the gate reads the verdict, not the prose.

```bash
aegis attest release-check --tag v2.23.0 --verdict pass \
  --note "All eleven articles; the tagged tree is the one reviewed." \
  --out .constitution/release.json
```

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
