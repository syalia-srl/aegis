"""The maintainer's signed transitions and the merge and release gate.

The constitution keeps its text and its maintainer signatures; admission and
publication are one reviewer attestation each, verified by
``scripts.constitution.gate``. It is tooling, not an agent capability: no tool
is registered from here.
"""

from . import gate, signatures

__all__ = ["gate", "signatures"]
