- **`aegis attest` signs a reviewer's verdict about one exact revision.** A
  command from the config runs in a detached worktree under the server's state
  directory, its exit and output are recorded, and the server signs a canonical
  `aegis-attestation/v1` document with an Ed25519 key the session never reads.
  Journal-backed independence refuses a reviewer who wrote the commit, plain
  `ssh-keygen -Y verify` checks the result, and a failed command is still
  attested instead of vanishing.
help: attest
