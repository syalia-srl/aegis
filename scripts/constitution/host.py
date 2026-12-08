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


def _promotion(snapshot: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    promotion = snapshot.get("promotion") or {}
    update = promotion.get("update_ruleset") or {}
    protect = promotion.get("protect_ruleset") or {}
    include = ((update.get("conditions") or {}).get("ref_name") or {}).get(
        "include"
    ) or []
    if update.get("enforcement") != "active" or "refs/heads/main" not in include:
        missing.append("no active update-only ruleset targets main")
    types = {rule.get("type") for rule in update.get("rules") or []}
    if "update" not in types:
        missing.append("the promotion ruleset does not restrict updates")
    bypass = update.get("bypass_actors") or []
    if [(item.get("actor_type"), item.get("actor_id")) for item in bypass] != [
        ("DeployKey", None)
    ]:
        missing.append("the update rule does not bypass only for deploy keys")
    protect_include = ((protect.get("conditions") or {}).get("ref_name") or {}).get(
        "include"
    ) or []
    if (
        protect.get("enforcement") != "active"
        or "refs/heads/main" not in protect_include
    ):
        missing.append("no separate active protection ruleset targets main")
    if protect.get("bypass_actors"):
        missing.append("the protection ruleset has a bypass actor")
    protect_types = {rule.get("type") for rule in protect.get("rules") or []}
    if not {"deletion", "non_fast_forward"} <= protect_types:
        missing.append("the protection ruleset does not forbid deletion and force-push")
    keys = snapshot.get("deploy_keys") or {}
    write = [key for key in keys.get("keys") or [] if not key.get("read_only")]
    pinned = keys.get("promotion_fingerprint")
    if len(write) != 1 or write[0].get("fingerprint") != pinned:
        missing.append(
            "the only write deploy key is not the pinned authority promotion key"
        )
    authority = snapshot.get("authority_main") or {}
    parameters: dict[str, Any] = {}
    for rule in authority.get("rules") or []:
        if rule.get("type") == "pull_request":
            parameters = rule.get("parameters") or {}
            break
    reviewers = parameters.get("required_reviewers") or []
    if not reviewers and parameters.get("required_approving_review_count", 0) < 1:
        missing.append(
            "authority main can be self-approved; root changes need an independent review"
        )
    return missing


def _pypi(snapshot: dict[str, Any]) -> list[str]:
    identity = snapshot.get("pypi_identity") or {}
    missing: list[str] = []
    if identity.get("repository") != "syalia-srl/aegis":
        missing.append("the PyPI trusted publisher is not the subject repository")
    if identity.get("workflow") != ".github/workflows/release.yml":
        missing.append("the PyPI trusted publisher workflow changed")
    if identity.get("environment") != "pypi":
        missing.append("the PyPI trusted publisher environment changed")
    if identity.get("authority_publisher"):
        missing.append("the authority repository is registered as a PyPI publisher")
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
    missing.extend(_promotion(snapshot))
    missing.extend(_pypi(snapshot))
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
