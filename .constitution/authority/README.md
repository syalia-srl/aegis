# Maintainer signing authority

The repository identity is `github.com/syalia-srl/aegis`. The initial
transition has an absent previous document. Its OpenSSH signature uses
the namespace `constitution` and the principal `maintainer`.

The UTF-8 payload has three LF-terminated lines: the repository identity,
`old=<previous>`, and `new=<proposed>`. Use lowercase SHA-256 hex over
the exact document bytes, or the literal `absent` for a missing file.

For passphrase enrollment, the Ed25519 seed is the 32-byte scrypt output
(N=131072, r=8, p=1) on the exact passphrase bytes. Its salt is the UTF-8
repository identity followed by the ASCII string `/approval/v1/` and the
32 raw bytes hex-encoded in the adjacent salt file. The enrolled public
key uses OpenSSH allowed-signers format. Its fingerprint is
`SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM`.

For admission, obtain the trusted signer from an independently established
source. Checking a signature against the copy supplied by the same
candidate establishes internal consistency only.
