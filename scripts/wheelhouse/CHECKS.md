# Release workflow checks

The pull request workflow builds wheelhouses from the published v2.22.0
web wheel and the candidate wheel. Both jobs check offline installation,
the installed version, rejection on Python 3.12, and the authenticated
Fleet and packaged Help in Chromium.

Run the production release workflow's tag binding, tested-byte recheck,
and GitHub release shell steps against a disposable store:

```bash
uv run --no-project --with pyyaml==6.0.3 python scripts/wheelhouse/challenge.py
```

The challenge uses a real local annotated Git tag, SHA-256 checks and byte
comparisons. Its mock GitHub CLI checks each attestation's required
arguments and simulates release operations in a temporary directory.
It rejects a missing checksum attestation, a wrong source ref and a moved
tag before creating a draft. It interrupts the second upload, rejects
a foreign draft and conflicting bytes, then resumes the original draft
and verifies the two assets. It also checks retries against a published
release and rejects a missing published asset.

## Real GitHub provenance

Run the same GitHub CLI policy flags against an existing signed fixture
with a GitHub-authenticated `gh`. This public fixture was signed by the
GitHub CLI deployment workflow on `refs/heads/trunk`. Its certificate
pins that source branch, even though its bytes are served by a tag release.

```bash
set -euo pipefail
fixture=$(mktemp -d)
trap 'rm -rf "$fixture"' EXIT
asset=gh_2.102.0_linux_arm64.tar.gz
gh release download v2.102.0 -R cli/cli --pattern "$asset" --dir "$fixture"
cd "$fixture"
gh attestation download "$asset" --repo cli/cli
bundle=(sha256:*.jsonl)
workflow=cli/cli/.github/workflows/deployment.yml
ref=refs/heads/trunk
revision=fc4b137cdef0a6bd28fd461b7cf9c84a5812a8cd

verify() {
  gh attestation verify "$1" --bundle "${bundle[0]}" --repo cli/cli \
    --signer-workflow "$2" --source-ref "$3" --source-digest "$4"
}

verify "$asset" "$workflow" "$ref" "$revision"
! verify "$asset" "$workflow" refs/tags/v2.102.0 "$revision" || exit 1
! verify "$asset" "$workflow" "$ref" 0000000000000000000000000000000000000000 || exit 1
! verify "$asset" cli/cli/.github/workflows/release.yml "$ref" "$revision" || exit 1
cp "$asset" changed.tar.gz
printf x >> changed.tar.gz
! verify changed.tar.gz "$workflow" "$ref" "$revision" || exit 1
```

Expect one acceptance, then four failures for the source ref, source
digest, workflow identity and changed bytes respectively. The signed
fixture exercises real GitHub signature and certificate verification.
An Aegis wheelhouse attestation and publication require an authorized
Aegis release run.
