"""Whether the host actually enforces what the candidate says it does.

A workflow in the candidate is not a host control. This module reads a snapshot
of the repository's protection, environments, rulesets and Actions policy and
refuses to call the result ready while any required control is missing or owned
by the candidate. It never changes a setting.

A status name alone is not issuance: any workflow in the repository can create
a check with the same name. A required admission check therefore has to name a
specific integration, and that integration cannot be the repository's own
GitHub Actions app.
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

# Every workflow in this repository reports through the same GitHub Actions
# integration. A check from it can be manufactured by a candidate workflow.
GITHUB_ACTIONS_INTEGRATION_ID = 15368


def _status_missing(
    checks: list[dict[str, Any]], contexts: list[str], *, surface: str
) -> list[str]:
    missing: list[str] = []
    names = {str(item.get("context")) for item in checks} | set(contexts)
    if not any("constitution" in str(name) for name in names):
        missing.append(f"the admission check is not required on {surface}")
        return missing
    bound = [
        item.get("integration_id")
        for item in checks
        if "constitution" in str(item.get("context") or "")
    ]
    if not bound or all(
        value in (None, GITHUB_ACTIONS_INTEGRATION_ID) for value in bound
    ):
        missing.append(
            "the admission check is not bound to an external integration; "
            "a same-repository workflow sharing the name is not issuance"
        )
    return missing


def _legacy_protection(protection: dict[str, Any] | None) -> list[str]:
    if not protection:
        return []
    if protection.get("message"):
        return ["main has no branch protection: " + str(protection["message"])]
    missing: list[str] = []
    if protection.get("allow_force_pushes", {}).get("enabled"):
        missing.append("force pushes are allowed on main")
    if protection.get("allow_deletions", {}).get("enabled"):
        missing.append("deletions are allowed on main")
    if not protection.get("enforce_admins", {}).get("enabled"):
        missing.append("administrators can bypass protection on main")
    required = protection.get("required_status_checks") or {}
    missing.extend(
        _status_missing(
            required.get("checks") or [],
            required.get("contexts") or [],
            surface="main",
        )
    )
    return missing


def _targets_main(ruleset: dict[str, Any]) -> bool:
    ref_name = (ruleset.get("conditions") or {}).get("ref_name") or {}
    include = [str(value) for value in ref_name.get("include") or []]
    return any(value in ("~DEFAULT_BRANCH", "refs/heads/main") for value in include)


def _active_main_ruleset(rulesets: list[dict[str, Any]]) -> dict[str, Any] | None:
    for ruleset in rulesets:
        if (
            ruleset.get("target") == "branch"
            and ruleset.get("enforcement") == "active"
            and _targets_main(ruleset)
        ):
            return ruleset
    return None


def _ruleset_protection(rulesets: list[dict[str, Any]]) -> list[str]:
    active = _active_main_ruleset(rulesets)
    if active is None:
        return ["main has no active branch ruleset"]
    types = {rule.get("type") for rule in active.get("rules") or []}
    missing: list[str] = []
    if "deletion" not in types:
        missing.append("the main ruleset does not block deletion")
    if "non_fast_forward" not in types:
        missing.append("the main ruleset does not block force pushes")
    if "pull_request" not in types:
        missing.append("the main ruleset does not require a pull request")
    status = next(
        (
            rule
            for rule in active.get("rules") or []
            if rule.get("type") == "required_status_checks"
        ),
        None,
    )
    if status is None:
        missing.append("the main ruleset does not require the admission check")
    else:
        parameters = status.get("parameters") or {}
        missing.extend(
            _status_missing(
                parameters.get("required_status_checks") or [], [], surface="main"
            )
        )
    return missing


def _protection(
    protection: dict[str, Any] | None, rulesets: list[dict[str, Any]]
) -> list[str]:
    if protection and not protection.get("message"):
        return _legacy_protection(protection)
    return _ruleset_protection(rulesets)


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
    missing.extend(
        _protection(snapshot.get("protection"), snapshot.get("rulesets") or [])
    )
    environments = snapshot.get("environments") or {}
    for name in REQUIRED_ENVIRONMENTS:
        missing.extend(_environment(name, environments.get(name)))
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
            "rulesets": snapshot.get("rulesets"),
            "environments": sorted(environments),
            "actions": snapshot.get("actions"),
            "trust_root_external": snapshot.get("trust_root_external"),
            "verifier_external": snapshot.get("verifier_external"),
        },
    }


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())
