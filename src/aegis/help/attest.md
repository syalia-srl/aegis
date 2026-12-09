---
title: Attest a revision
kind: howto
when: a reviewer must sign a verdict about one exact commit, tag, pull request or file, and a gate or a person must verify that signature
hints:
  - aegis attest runs one alias at one fixed subject and signs it with the server's key. #the-command
  - Verify it with aegis attest verify or plain ssh-keygen -Y verify. #verify
  - key export prints the line .constitution/trust/aegis.pub holds. #the-key
---

`aegis attest` runs one command from the server's `attest:` block at one
subject the server resolves once, then signs a canonical JSON document about
what ran. The session that asks never reads the private key: the server keeps
it and writes `FILE` and `FILE.sig`. Agents have the same operation as the tool
`attest`.

An attestation is not a claim about the present tree. It names one commit, tag,
pull request or file, so a verifier can bind the reviewer's verdict to the exact
revision being merged or published.

## The command

```bash
aegis attest test --ref 8fca5371
aegis attest review --pr 1223 --verdict pass \
  --note "Read the diff and the applicable articles; they pass." \
  --out .constitution/review.json
aegis attest release-check --tag v2.4.0 --verdict pass \
  --out .constitution/release.json
```

| flag | what it means |
|---|---|
| `--ref SHA\|BRANCH\|TAG` | the commit it names; a branch is read once and fixed to that commit |
| `--pr N` | the pull request's head and base, read through `gh`; the checkout must hold the head commit |
| `--tag NAME` | the tag object and the commit it points to |
| `--file PATH` | a file inside the repository: its size and SHA-256, with no worktree |
| `--verdict pass\|fail` | the reviewer's word, signed; `pass` by default |
| `--note TEXT` | the reviewer's reasoning, signed |
| `--out FILE` | where to write the document and `FILE.sig`; `ALIAS.json` by default |
| `--evidence FILE` | a file to hash at the subject and record; repeatable |
| `--expires-hours N` | how long the document verifies, 72 by default |
| `--timeout S` | override the alias's timeout |
| `--cwd DIR` | the repository to resolve the subject in |

The command's string expands `{repository}`, `{ref}`, `{sha}`, `{base}`,
`{tree}` and `{pull_request}` from the subject the server resolved. Expansion
happens once, in the server, and each value is quoted for the shell
(`shlex.quote`): the command is the admin's shell string, the values are data. A
branch may hold `$`, `;`, backticks or `(`, and an unquoted value would run as
code as the server's user. Write the placeholder bare, as in `--revision {sha}`
or `--base "{base}"`: a ref or a SHA stays bare, and a value that needs quoting
is quoted for you.

## What runs

For a git subject the server creates a detached worktree at the commit under
its state directory, never in the caller's tree, and removes it afterwards even
when the command fails. It runs the alias with `sh -c`, a whitelisted
environment (`PATH`, a temporary `HOME`, no inherited secrets) and the alias's
timeout. It records the exit code, duration, a hash of stdout and stderr, and
keeps the log under the state directory when `keep_log: true` or when the exit
is not zero.

A failed command is still an attestation: the document records its non-zero
exit, and the command exits non-zero after writing the document. The gate
refuses that document; the record still says the command ran and failed.

## The signed document

The document is canonical JSON: sorted keys, `(',', ':')` separators, UTF-8 and
one trailing newline. `id` is the SHA-256 of those bytes with `id` left out, so
a verifier recomputes it from the document alone.

```json
{
  "kind": "aegis-attestation/v1",
  "id": "sha256:...",
  "server": "aegis@vps",
  "key": {"principal": "aegis@vps", "fingerprint": "SHA256:...", "namespace": "aegis-attestation"},
  "claim": "review",
  "subject": {"kind": "pull-request", "repository": "syalia-srl/aegis", "pull_request": 1223, "ref": "refs/heads/topic", "commit": "8fca5371...", "base": "...", "tree": "..."},
  "author": {"agent": "coder", "session": "..."},
  "issuer": {"agent": "reviewer", "session": "..."},
  "verdict": "pass",
  "note": "Read the diff; the applicable articles pass.",
  "result": {"exit": 0, "duration_ms": 41230, "output_sha256": "...", "log": "attest/logs/..."},
  "evidence": [],
  "schema": {"path": ".constitution/schema/review.json", "sha256": "..."},
  "checks": ["subject-resolved", "agent-allowed", "independent-session", "subject-unchanged"],
  "issued_at": "2026-12-09T14:10:00Z",
  "expires_at": "2026-12-12T14:10:00Z"
}
```

The signature is detached in `FILE.sig`, made with
`ssh-keygen -Y sign -n aegis-attestation`. The private key is generated on first
use in the server's state directory at `keys/attestation` (mode 0600) and is
never printed.

## Verify

```bash
aegis attest verify .constitution/review.json \
  --expect claim=review \
  --expect repository=syalia-srl/aegis \
  --expect commit=8fca5371
```

`verify` authenticates the signature, recomputes the id, requires each
`--expect key=value` and refuses an expired document. `--expect` takes the
document's own field (`claim`, `verdict`, `server`, issued_at, ...), a dotted
path (`issuer.agent`, `result.exit`) or a subject field (`repository`,
`commit`, pull_request, `path`). `--signers FILE` names the allowed signers;
it defaults to `.constitution/trust/aegis.pub` of the current repository when
that file exists. `--sig FILE` overrides the signature path.

For a `--file` subject, `--expect sha256=VALUE` with the document's own value is
self-satisfying: the signer chose that hash. A verifier passes a SHA-256 it
computed outside the document, from the artifact it holds, or the check proves
only that the document agrees with itself.

The same check without aegis:

```bash
ssh-keygen -Y verify -f .constitution/trust/aegis.pub -I aegis@vps \
  -n aegis-attestation -s .constitution/review.json.sig \
  < .constitution/review.json
```

## The key

```bash
aegis attest key export
aegis attest key rotate
```

`key export` prints the public line, principal first, exactly as
`.constitution/trust/aegis.pub` holds it:

```text
aegis@vps ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA...
```

`key rotate` generates a new key and keeps the old public line usable during
the overlap; `aegis attest key export --all` prints both lines, and an allowed
signers file may hold both while older documents are still being verified.

## Policy and independence

The server refuses to sign before it writes anything when:

- the caller's agent is not in the alias's `agents`;
- the alias sets `independence: true` and the caller's session is the journal's
  author of the commit;
- the alias sets independence and the journal has no author for the commit:
  unknown is not independent;
- the subject moved between resolution and signing, because the ref tip or the
  file hash changed.

A person attesting from a shell is not an agent, so the agent rule does not
apply. `author` and `checks` in the document say what the server looked at, so
a verifier can tell what was enforced.

The journal is per server: it records the commits the sessions of this aegis
authored. A commit written on another aegis has no author here, so an alias with
`independence: true` refuses it with attest_no_author, and that is the
intended answer rather than a bug: this server cannot see who wrote it, and an
unknown author is not an independent one.

## The config block

```yaml
attest:
  server: aegis@vps
  key: ~/.aegis/keys/attestation
  commands:
    test:
      run: "pytest -q"
      agents: [reviewer, releaser]
      timeout: 900
    review:
      run: "python -m scripts.constitution check --repository {repository} --revision {sha} --base {base}"
      agents: [reviewer]
      timeout: 1800
      schema: .constitution/schema/review.json
      independence: true
```

`server` is the principal in the document and in the exported public line;
`key` overrides the key path (relative paths are under the state directory).
Each alias needs `run`; `agents` lists the agent presets allowed to call it,
`timeout` is in seconds (1800 by default), `schema` is a file hashed at the
subject, `independence` requires a different session from the commit's author,
and `keep_log: true` keeps the output even on success. `aegis doctor` names an alias
whose agent does not exist; `aegis attest list` prints what is configured.

The exit code is 0 when the command succeeded and the verdict is `pass`; a
non-zero command exit is that code, and a `fail` verdict with a zero command
exits 1. A refusal before signing exits 15 and prints `code: message` on
stderr, so a script can tell attest_moved from attest_no_author without
parsing the sentence.
