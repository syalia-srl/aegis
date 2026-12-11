"""The maintainer's signed transition of ``CONSTITUTION.md``.

The maintainer signs a three-line payload: repository identity, ``old=<digest>``
and ``new=<digest>``. The digest is lowercase SHA-256 over the exact document
bytes, or the literal ``absent``. The namespace is ``constitution`` and the
principal is ``maintainer``. Nothing here invents a key: verification takes an
allowed-signers file the caller obtained independently of the candidate, which
the gate reads from the base revision.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

MAINTAINER_IDENTITY = "maintainer"
CONSTITUTION_NAMESPACE = "constitution"
ABSENT = "absent"


class SignatureError(RuntimeError):
    """A signature, key or payload could not be established."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def repository_identity(repository: str) -> str:
    """The identity the maintainer signs: ``github.com/<owner>/<name>``."""
    value = repository.strip().lower()
    if "/" not in value:
        raise SignatureError(f"{repository!r} is not an owner/name repository")
    return value if "." in value.split("/", 1)[0] else f"github.com/{value}"


def payload_from_digests(repository: str, old: str, new: str) -> bytes:
    """The signed bytes when only the transition digests are known."""
    return f"{repository_identity(repository)}\nold={old}\nnew={new}\n".encode()


def payload(repository: str, old: bytes | None, new: bytes | None) -> bytes:
    """The exact bytes the maintainer signs. An absent file is not an empty one."""
    old_value = ABSENT if old is None else sha256(old)
    new_value = ABSENT if new is None else sha256(new)
    return payload_from_digests(repository, old_value, new_value)


def verify(
    payload_bytes: bytes,
    signature: Path,
    allowed_signers: Path,
    *,
    identity: str = MAINTAINER_IDENTITY,
    namespace: str = CONSTITUTION_NAMESPACE,
) -> str:
    """Verify a detached signature and return the signer's key fingerprint."""
    if shutil.which("ssh-keygen") is None:
        raise SignatureError("ssh-keygen is not installed")
    if not signature.is_file():
        raise SignatureError(f"no signature at {signature}")
    if not allowed_signers.is_file():
        raise SignatureError(f"no allowed-signers file at {allowed_signers}")
    result = subprocess.run(
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(allowed_signers),
            "-I",
            identity,
            "-n",
            namespace,
            "-s",
            str(signature),
        ],
        input=payload_bytes,
        capture_output=True,
    )
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise SignatureError(message or "ssh-keygen rejected the signature")
    match = re.search(rb"(SHA256:[A-Za-z0-9+/=]+)", result.stdout + result.stderr)
    if not match:
        raise SignatureError("ssh-keygen verified but printed no fingerprint")
    return match.group(1).decode()


def sign(
    payload_bytes: bytes,
    key: Path,
    output: Path,
    *,
    namespace: str = CONSTITUTION_NAMESPACE,
) -> Path:
    """Sign bytes with a private key. Only the maintainer runs this."""
    if shutil.which("ssh-keygen") is None:
        raise SignatureError("ssh-keygen is not installed")
    if not key.is_file():
        raise SignatureError(f"no private key at {key}")
    with tempfile.NamedTemporaryFile("wb", delete=False) as handle:
        handle.write(payload_bytes)
        data_path = Path(handle.name)
    try:
        # ssh-keygen -Y sign writes <input>.sig beside the input; signing stdin
        # would leave no file to collect.
        result = subprocess.run(
            [
                "ssh-keygen",
                "-Y",
                "sign",
                "-f",
                str(key),
                "-n",
                namespace,
                str(data_path),
            ],
            capture_output=True,
        )
        if result.returncode != 0:
            raise SignatureError(
                result.stderr.decode(errors="replace").strip()
                or "ssh-keygen sign failed"
            )
        produced = Path(str(data_path) + ".sig")
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(produced, output)
    finally:
        data_path.unlink(missing_ok=True)
        Path(str(data_path) + ".sig").unlink(missing_ok=True)
    return output


def verify_transition_digests(
    repository: str,
    old: str,
    new: str,
    signature: Path,
    allowed_signers: Path,
    *,
    identity: str = MAINTAINER_IDENTITY,
) -> dict[str, str]:
    """Check one signed transition when only its digests are known."""
    actual = verify(
        payload_from_digests(repository, old, new),
        signature,
        allowed_signers,
        identity=identity,
    )
    return {"signer": identity, "fingerprint": actual, "old": old, "new": new}


DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def _signature_label(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def verify_chain(
    repository: str,
    old: bytes | None,
    new: bytes | None,
    root: Path,
    allowed_signers: Path,
    *,
    identity: str = MAINTAINER_IDENTITY,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Verify every signed step from the base text to the candidate text.

    ``.constitution/approval.sig`` signs the final step. Earlier steps are
    receipts under ``.constitution/history/<new digest>.sig``; a receipt's file
    name is only the claimed digest, so the signed payload must still match it.
    The chain starts at the base revision's digest and ends at the candidate's,
    which keeps a correctly signed but reordered or stale receipt from passing.
    """
    start = ABSENT if old is None else sha256(old)
    end = ABSENT if new is None else sha256(new)
    if start == end:
        raise SignatureError("no transition: previous and proposed text are identical")
    root = root.resolve()
    approval = root / ".constitution" / "approval.sig"
    history = root / ".constitution" / "history"
    receipts: list[tuple[str, Path]] = []
    if history.is_dir():
        for path in sorted(history.glob("*.sig")):
            claimed = path.name.removesuffix(".sig")
            if DIGEST_RE.fullmatch(claimed) and path.is_file():
                receipts.append((claimed, path))
    queue: deque[tuple[str, list[dict[str, str]]]] = deque([(start, [])])
    seen = {start}
    while queue:
        node, links = queue.popleft()
        try:
            proof = verify_transition_digests(
                repository,
                node,
                end,
                approval,
                allowed_signers,
                identity=identity,
            )
        except SignatureError:
            proof = None
        if proof is not None:
            if (
                expected_fingerprint is not None
                and proof["fingerprint"] != expected_fingerprint
            ):
                raise SignatureError(
                    f"the transition is signed by {proof['fingerprint']}, not by "
                    f"the pinned maintainer {expected_fingerprint}"
                )
            transitions = links + [
                {
                    **proof,
                    "signature": _signature_label(approval, root),
                }
            ]
            return {
                "signer": identity,
                "fingerprint": proof["fingerprint"],
                "start": start,
                "end": end,
                "transitions": transitions,
            }
        if len(links) >= len(receipts):
            continue
        for claimed, path in receipts:
            if claimed == node or claimed in seen:
                continue
            try:
                step = verify_transition_digests(
                    repository,
                    node,
                    claimed,
                    path,
                    allowed_signers,
                    identity=identity,
                )
            except SignatureError:
                continue
            if (
                expected_fingerprint is not None
                and step["fingerprint"] != expected_fingerprint
            ):
                continue
            seen.add(claimed)
            queue.append(
                (
                    claimed,
                    links
                    + [
                        {
                            **step,
                            "signature": _signature_label(path, root),
                        }
                    ],
                )
            )
    raise SignatureError(
        f"no signed transition chain from {start} to {end}; the latest "
        ".constitution/approval.sig must sign the final step and every earlier "
        "step needs a receipt under .constitution/history/<new digest>.sig"
    )
