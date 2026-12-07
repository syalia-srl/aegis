"""OpenSSH signatures, the transition payload, and the enrolled identity.

The maintainer signs a three-line payload: repository identity, ``old=<digest>``
and ``new=<digest>``. The digest is lowercase SHA-256 over the exact document
bytes, or the literal ``absent``. The namespace is ``constitution`` and the
principal is ``maintainer``. Nothing here invents a key: verification takes an
allowed-signers file the caller obtained independently of the candidate.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# The fingerprint of the key enrolled in .constitution/authority/allowed_signers
# at initial adoption. A verifier materialized outside the candidate carries its
# own copy; this constant lets a local run detect a swapped signer even when it
# falls back to the enrolled file.
INITIAL_FINGERPRINT = "SHA256:5Z52zZT/q6oQi/vesjHIGUNfrqkbakpVNjQh39EINpM"

MAINTAINER_IDENTITY = "maintainer"
CONSTITUTION_NAMESPACE = "constitution"
VERDICT_NAMESPACE = "constitution-verdict"
CERTIFICATE_NAMESPACE = "constitution-certificate"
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


def payload(repository: str, old: bytes | None, new: bytes | None) -> bytes:
    """The exact bytes the maintainer signs. An absent file is not an empty one."""
    old_value = ABSENT if old is None else sha256(old)
    new_value = ABSENT if new is None else sha256(new)
    return f"{repository_identity(repository)}\nold={old_value}\nnew={new_value}\n".encode()


def key_fingerprint(key: str) -> str:
    """The SHA256 fingerprint of one OpenSSH public key line."""
    fields = key.split()
    if len(fields) < 2:
        raise SignatureError("not an OpenSSH public key line")
    with tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False) as handle:
        handle.write(" ".join(fields[:2]) + "\n")
        path = Path(handle.name)
    try:
        result = subprocess.run(
            ["ssh-keygen", "-lf", str(path)],
            capture_output=True,
            text=True,
        )
    finally:
        path.unlink(missing_ok=True)
    if result.returncode != 0:
        raise SignatureError(result.stderr.strip() or "ssh-keygen -lf failed")
    match = re.search(r"\b(SHA256:[A-Za-z0-9+/=]+)", result.stdout)
    if not match:
        raise SignatureError("ssh-keygen printed no SHA256 fingerprint")
    return match.group(1)


def allowed_signer_keys(path: Path, identity: str | None = None) -> list[str]:
    """Public keys in an allowed-signers file, optionally only one principal's."""
    keys: list[str] = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 3:
            continue
        if identity is not None and fields[0] != identity:
            continue
        # The key begins at the first field that looks like a key type.
        for index, field in enumerate(fields):
            if field.startswith(("ssh-", "ecdsa-", "sk-")):
                keys.append(" ".join(fields[index : index + 2]))
                break
    return keys


def fingerprint_of_allowed_signers(
    path: Path, identity: str = MAINTAINER_IDENTITY
) -> str:
    keys = allowed_signer_keys(path, identity)
    if len(keys) != 1:
        raise SignatureError(
            f"{path} carries {len(keys)} keys for {identity!r}; admission needs exactly one"
        )
    return key_fingerprint(keys[0])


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
    """Sign bytes with a private key. Only the maintainer or verifier runs this."""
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


def constitution_bytes(root: Path) -> bytes | None:
    path = root / "CONSTITUTION.md"
    return path.read_bytes() if path.is_file() else None


def verify_transition(
    repository: str,
    old: bytes | None,
    new: bytes | None,
    signature: Path,
    allowed_signers: Path,
    *,
    expected_fingerprint: str | None = None,
    identity: str = MAINTAINER_IDENTITY,
) -> dict[str, str]:
    """Check a signed constitutional transition under one trusted signer."""
    printed = fingerprint_of_allowed_signers(allowed_signers, identity)
    expected = expected_fingerprint or INITIAL_FINGERPRINT
    if printed != expected:
        raise SignatureError(
            f"trusted signer fingerprint {printed} does not match the pinned {expected}"
        )
    actual = verify(
        payload(repository, old, new), signature, allowed_signers, identity=identity
    )
    if actual != expected:
        raise SignatureError(f"signature came from {actual}, not the pinned {expected}")
    return {
        "signer": identity,
        "fingerprint": actual,
        "old": ABSENT if old is None else sha256(old),
        "new": ABSENT if new is None else sha256(new),
    }
