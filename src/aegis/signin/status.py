"""What Settings shows for each harness that has a sign-in recipe (#946):
whether it is installed, its version, and what aegis knows of its sign-in.
aegis keeps no credential, so a harness's sign-in is its own to report."""

from __future__ import annotations

from ..harness_versions import read_version
from .recipes import Recipe


async def harness_status(recipes: dict[str, Recipe]) -> list[dict]:
    """One row per recipe. ``signed_in`` and ``expires`` are None: the
    credential is the harness's own, and aegis neither reads it nor keeps one."""
    rows = []
    for harness, recipe in recipes.items():
        version, _path = await read_version(recipe.cmd[0])
        row: dict[str, object] = {
            "harness": harness,
            "installed": version is not None,
            "version": version,
            "signed_in": None,
            "expires": None,
            "problem": None,
        }
        rows.append(row)
    return rows
