"""Whether the host actually enforces what the candidate says it does.

A workflow in the candidate is not a host control. This module reads a snapshot
of the repository's protection, environments, rulesets and Actions policy and
refuses to call the result ready while any required control is missing or owned
by the candidate. It never changes a setting.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REQUIRED_ENVIRONMENTS = {
    "constitution-issuer": "the issuer key and reviewer approval",
    "pypi": "the publishing credential",
    "github-pages": "the Pages deployment",
}


def _protected(protection: dict[str, Any] | None) -> list[str]:
    missing: list[str] = []
    if not protection:
        return ["main has no branch protection"]
    if protection.get("message"):
        missing.append("main has no branch protection: " + str(protection["message"]))
        return missing
    if protection.get("allow_force_pushes", {}).get("enabled"):
        missing.append("force pushes are allowed on main")
    if protection.get("allow_deletions", {}).get("enabled"):
        missing.append("deletions are allowed on main")
    if not protection.get("enforce_admins", {}).get("enabled"):
        missing.append("administrators can bypass protection on main")
    checks = (protection.get("required_status_checks") or {}).get("checks") or []
    contexts = (protection.get("required_status_checks") or {}).get("contexts") or []
    names = {item.get("context") for item in checks} | set(contexts)
    if not any("constitution" in str(name) for name in names):
        missing.append("the admission check is not required on main")
    return missing


def _environment(name: str, value: dict[str, Any] | None) -> list[str]:
    if not value:
        return [f"environment {name} does not exist"]
    missing: list[str] = []
    rules = value.get("protection_rules") or []
    if not rules:
        missing.append(f"environment {name} has no protection rules")
    if value.get("can_admins_bypass") is not False:
        missing.append(f"environment {name} lets administrators bypass its rules")
    policy = value.get("deployment_branch_policy")
    if name in ("pypi", "constitution-issuer") and not policy:
        missing.append(f"environment {name} has no deployment branch policy")
    return missing


def readiness(snapshot: dict[str, Any]) -> dict[str, Any]:
    missing: list[str] = []
    missing.extend(_protected(snapshot.get("protection")))
    environments = snapshot.get("environments") or {}
    for name in REQUIRED_ENVIRONMENTS:
        missing.extend(_environment(name, environments.get(name)))
    if snapshot.get("rulesets") == []:
        missing.append("no repository ruleset guards main")
    if (snapshot.get("actions") or {}).get("sha_pinning_required") is not True:
        missing.append("Actions does not require SHA pinning")
    if not snapshot.get("trust_root_external"):
        missing.append("the trust root is not administered outside the candidate")
    if not snapshot.get("verifier_external"):
        missing.append("the verifier is not administered outside the candidate")
    return {
        "ready": not missing,
        "missing": missing,
        "observed": {
            "protection": bool(snapshot.get("protection")),
            "environments": sorted(environments),
            "rulesets": snapshot.get("rulesets"),
            "actions": snapshot.get("actions"),
            "trust_root_external": snapshot.get("trust_root_external"),
            "verifier_external": snapshot.get("verifier_external"),
        },
    }


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())
