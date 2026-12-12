"""The maintainer's enrollment of the aegis server key.

AUTH-2 asks that the admission authority be established independently of the
candidate. The trust root is not accepted because the candidate ships it, but
because the maintainer signed it: ``.constitution/trust/aegis.pub.sig`` is a
detached ``ssh-keygen -Y`` signature, under namespace
``constitution-authority``, over the exact bytes of
``.constitution/trust/aegis.pub``. The signer is the principal ``maintainer``
in ``.constitution/authority/allowed_signers``, and its fingerprint must equal
the one pinned here and in the gate workflow.

The pin is a constant in this file because a candidate that could change it
could enroll itself. On the founding pull request the workflow, the checker and
this constant all come from the candidate, so the same fingerprint is written
in ``docs/constitution.md`` for the independent reviewer to compare.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import signatures

MAINTAINER_FINGERPRINT = "SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM"
NAMESPACE = "constitution-authority"
PRINCIPAL = "maintainer"

KEY = Path(".constitution") / "trust" / "aegis.pub"
SIGNATURE = Path(".constitution") / "trust" / "aegis.pub.sig"
SIGNERS = Path(".constitution") / "authority" / "allowed_signers"


class AuthorityError(RuntimeError):
    """The enrollment of the aegis key could not be established."""


def verify(
    root: Path,
    *,
    fingerprint: str = MAINTAINER_FINGERPRINT,
    key: Path | None = None,
    signature: Path | None = None,
    allowed_signers: Path | None = None,
) -> dict[str, Any]:
    """Verify the maintainer's enrollment of the key at ``root``.

    The signature covers the key file's exact bytes, newline included, so a
    different key line under the same signature fails. A missing signature is a
    refusal, not an empty pass.
    """
    root = Path(root).resolve()
    key_path = Path(key) if key is not None else root / KEY
    signature_path = Path(signature) if signature is not None else root / SIGNATURE
    signers_path = (
        Path(allowed_signers) if allowed_signers is not None else root / SIGNERS
    )
    if not key_path.is_file():
        raise AuthorityError(f"no enrolled key at {key_path}")
    data = key_path.read_bytes()
    try:
        actual = signatures.verify(
            data,
            signature_path,
            signers_path,
            identity=PRINCIPAL,
            namespace=NAMESPACE,
        )
    except signatures.SignatureError as exc:
        raise AuthorityError(
            f"the maintainer's enrollment of {key_path} does not verify: {exc}"
        ) from exc
    if actual != fingerprint:
        raise AuthorityError(
            f"the enrollment is signed by {actual}, not by the pinned maintainer "
            f"{fingerprint}"
        )
    return {
        "status": "pass",
        "fingerprint": actual,
        "key": str(key_path),
        "key_sha256": signatures.sha256(data),
        "signature": str(signature_path),
        "signers": str(signers_path),
    }
