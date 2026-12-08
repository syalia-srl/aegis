"""Advance a protected branch to one exact admitted merge candidate.

This is the only writer that may move the promoted ref. It asks GitHub for the
pull request's base, head and merge ref, fetches those exact objects, requires
hosted checks on the tested tree, verifies an admission verdict signed by the
protected issuer, and only then pushes the merge commit with the promotion
deploy key. Nothing here trusts a caller-supplied revision, and every failure
happens before the push.

The deploy key is broader than a branch: GitHub's ``update`` rule bypass covers
every write deploy key on the repository. The caller therefore must supply a key
inventory (``keys.json``) and this module refuses when another write key exists.
It never disables or revokes unrelated keys.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import admission, signatures, verdicts

API = "https://api.github.com"
DEFAULT_CHECKS = ("gates", "fast", "bench")
ALLOWED_CHECK_APPS = ("github-actions",)
PROMOTION_NAMESPACE = "constitution-promotion"


class PromotionError(RuntimeError):
    """A promotion precondition failed; the ref was not advanced."""


def _git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        env=merged,
    )
    if result.returncode != 0:
        raise PromotionError(
            f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip()


def _api(path: str, token: str | None = None) -> Any:
    request = urllib.request.Request(
        API + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "syalia-srl-aegis-authority",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise PromotionError(f"GitHub {path} returned {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise PromotionError(f"GitHub {path} is unreachable: {exc}") from exc


@dataclass(frozen=True)
class PullRequest:
    repository: str
    number: int
    state: str
    merged: bool
    draft: bool
    base_ref: str
    base: str
    head: str
    merge: str
    tree: str


def pull_request(
    repository: str, number: int, target_branch: str | None, token: str | None = None
) -> PullRequest:
    data = _api(f"/repos/{repository}/pulls/{number}", token)
    if data.get("state") != "open" or data.get("merged"):
        raise PromotionError(
            f"{repository}#{number} is {data.get('state')!r}/merged={data.get('merged')!r}"
        )
    base_ref = str((data.get("base") or {}).get("ref") or "")
    if target_branch is not None and base_ref != target_branch:
        raise PromotionError(
            f"{repository}#{number} targets {base_ref!r}, not {target_branch!r}"
        )
    head = str((data.get("head") or {}).get("sha") or "")
    merge = str(data.get("merge_commit_sha") or "")
    if not (head and merge):
        raise PromotionError(
            f"{repository}#{number} has no head/merge revision; GitHub has not "
            "computed a merge candidate"
        )
    # GitHub's pull request object can keep the base SHA from when the PR was
    # opened. The merge ref is rebased on the current base tip, so the merge
    # commit's first parent is the base the candidate will actually advance.
    commit = _api(f"/repos/{repository}/git/commits/{merge}", token)
    parents = [str(item.get("sha") or "") for item in commit.get("parents") or []]
    if len(parents) != 2 or not all(parents):
        raise PromotionError(
            f"merge candidate {merge} does not have exactly two parents: {parents}"
        )
    base = parents[0]
    if parents[1] != head:
        raise PromotionError(
            f"merge candidate {merge} joins {parents[1]}, not the PR head {head}"
        )
    return PullRequest(
        repository=repository,
        number=number,
        state=str(data["state"]),
        merged=bool(data.get("merged")),
        draft=bool(data.get("draft")),
        base_ref=base_ref,
        base=base,
        head=head,
        merge=merge,
        tree="",
    )


def _remote_refs(remote: str, number: int) -> dict[str, str]:
    result = subprocess.run(
        [
            "git",
            "ls-remote",
            remote,
            f"refs/pull/{number}/merge",
            f"refs/pull/{number}/head",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PromotionError(
            "cannot read the pull request refs: " + result.stderr.strip()
        )
    refs = {}
    for line in result.stdout.splitlines():
        sha, name = line.split("\t", 1)
        refs[name] = sha
    missing = [
        name
        for name in (f"refs/pull/{number}/merge", f"refs/pull/{number}/head")
        if name not in refs
    ]
    if missing:
        raise PromotionError("GitHub exposes no " + ", ".join(missing))
    return refs


def fetch_candidate(
    work: Path, remote: str, pr: PullRequest, *, depth: int = 0
) -> None:
    """Fetch the exact PR refs and base, then bind the API to the objects."""
    refs = _remote_refs(remote, pr.number)
    if refs[f"refs/pull/{pr.number}/merge"] != pr.merge:
        raise PromotionError(
            f"merge ref moved: GitHub API says {pr.merge}, refs/pull/{pr.number}/merge "
            f"is {refs[f'refs/pull/{pr.number}/merge']}"
        )
    if refs[f"refs/pull/{pr.number}/head"] != pr.head:
        raise PromotionError(
            f"PR head moved: GitHub API says {pr.head}, refs/pull/{pr.number}/head "
            f"is {refs[f'refs/pull/{pr.number}/head']}"
        )
    _git(work, "init", "--quiet") if not (work / ".git").exists() else None
    _git(work, "remote", "remove", "candidate") if _has_remote(
        work, "candidate"
    ) else None
    _git(work, "remote", "add", "candidate", remote)
    args = ["fetch", "--no-tags"]
    if depth:
        args.append(f"--depth={depth}")
    args.extend(
        [
            "candidate",
            f"refs/pull/{pr.number}/merge:refs/promotion/merge",
            f"refs/pull/{pr.number}/head:refs/promotion/head",
            f"{pr.base}:refs/promotion/base",
        ]
    )
    _git(work, *args)
    merge = _git(work, "rev-parse", "refs/promotion/merge")
    head = _git(work, "rev-parse", "refs/promotion/head")
    base = _git(work, "rev-parse", "refs/promotion/base")
    if merge != pr.merge or head != pr.head or base != pr.base:
        raise PromotionError(
            "fetched objects do not match the GitHub API: "
            f"merge {merge}/{pr.merge}, head {head}/{pr.head}, base {base}/{pr.base}"
        )
    parents = _git(work, "rev-list", "--parents", "-n1", merge).split()
    if len(parents) != 3 or parents[1] != base or parents[2] != head:
        raise PromotionError(
            f"{merge} is not the two-parent merge of {base} and {head}"
        )
    tree = _git(work, "rev-parse", f"{merge}^{{tree}}")
    head_tree = _git(work, "rev-parse", f"{head}^{{tree}}")
    if tree != head_tree:
        raise PromotionError(
            "the merge tree differs from the tested PR head tree; hosted checks on the "
            "head do not cover the merged content"
        )
    pr = PullRequest(**{**pr.__dict__, "tree": tree})
    (work / ".promotion.json").write_text(json.dumps(pr.__dict__, indent=2) + "\n")


def _has_remote(work: Path, name: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(work), "remote"], capture_output=True, text=True
    )
    return result.returncode == 0 and name in result.stdout.split()


def hosted_checks(
    repository: str,
    revision: str,
    *,
    required: Iterable[str] = DEFAULT_CHECKS,
    token: str | None = None,
) -> list[dict[str, Any]]:
    """Require a completed, successful GitHub Actions check on this exact revision."""
    data = _api(
        f"/repos/{repository}/commits/{revision}/check-runs?per_page=100", token
    )
    runs = data.get("check_runs") or []
    found: dict[str, dict[str, Any]] = {}
    for run in runs:
        name = str(run.get("name") or "")
        app = str((run.get("app") or {}).get("slug") or "")
        if (
            name in required
            and run.get("head_sha") == revision
            and run.get("status") == "completed"
            and run.get("conclusion") == "success"
            and app in ALLOWED_CHECK_APPS
        ):
            found[name] = {
                "name": name,
                "id": run.get("id"),
                "conclusion": run.get("conclusion"),
                "app": app,
                "completed_at": run.get("completed_at"),
            }
    missing = sorted(set(required) - set(found))
    if missing:
        raise PromotionError(
            f"hosted checks are not successful on {revision}: " + ", ".join(missing)
        )
    return [found[name] for name in required]


def deploy_key_fingerprint(private_key: Path) -> str:
    result = subprocess.run(
        ["ssh-keygen", "-y", "-f", str(private_key)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PromotionError("cannot read the promotion deploy key")
    public = result.stdout.strip()
    with tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False) as handle:
        handle.write(public + "\n")
        path = Path(handle.name)
    try:
        return signatures.key_fingerprint(public)
    finally:
        path.unlink(missing_ok=True)


def key_inventory(path: Path) -> dict[str, Any]:
    data = verdicts.read_json(path)
    keys = data.get("keys") or []
    write = [key for key in keys if not key.get("read_only")]
    return {"all": keys, "write": write}


def require_key_inventory(
    path: Path, expected_fingerprint: str, public_key: Path
) -> dict[str, Any]:
    """Refuse a promotion when any write deploy key is not the pinned authority key."""
    data = key_inventory(path)
    expected = signatures.key_fingerprint(public_key.read_text().strip())
    if expected != expected_fingerprint:
        raise PromotionError(
            f"promotion key fingerprint {expected} is not pinned {expected_fingerprint}"
        )
    matches = [
        key
        for key in data["write"]
        if str(key.get("fingerprint") or "") == expected_fingerprint
    ]
    others = [key for key in data["write"] if key not in matches]
    if others:
        raise PromotionError(
            "another write deploy key exists; the DeployKey bypass is not exclusive: "
            + ", ".join(f"{key.get('id')}:{key.get('title')}" for key in others)
        )
    if len(matches) != 1:
        raise PromotionError(
            "the pinned promotion deploy key is "
            + ("missing" if not matches else "ambiguous")
            + " in the repository inventory"
        )
    return data


def fast_forward(
    work: Path,
    remote: str,
    target_ref: str,
    revision: str,
    key: Path,
    *,
    expected_previous: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Push one exact commit to the target ref, refusing anything but a fast-forward."""
    remote_ref = f"refs/heads/{target_ref.removeprefix('refs/heads/')}"
    current = subprocess.run(
        ["git", "ls-remote", remote, remote_ref],
        capture_output=True,
        text=True,
    )
    if current.returncode != 0:
        raise PromotionError("cannot read the target ref: " + current.stderr.strip())
    previous = current.stdout.split()[0] if current.stdout.strip() else ""
    if expected_previous is not None and previous != expected_previous:
        raise PromotionError(
            f"target ref moved: expected {expected_previous}, found {previous}"
        )
    if not previous:
        raise PromotionError(f"target ref {remote_ref} does not exist")
    if previous == revision:
        raise PromotionError("the target ref already names the candidate")
    _git(
        work,
        "fetch",
        "--no-tags",
        "candidate",
        f"refs/heads/{target_ref.removeprefix('refs/heads/')}:refs/promotion/previous",
    )
    local_previous = _git(work, "rev-parse", "refs/promotion/previous")
    if local_previous != previous:
        raise PromotionError(
            f"the target ref moved while reading it: ls-remote {previous}, "
            f"fetched {local_previous}"
        )
    ancestor = subprocess.run(
        ["git", "-C", str(work), "merge-base", "--is-ancestor", previous, revision],
        capture_output=True,
    )
    if ancestor.returncode != 0:
        raise PromotionError(
            f"{revision} is not a fast-forward of {previous}; refusing to rewrite history"
        )
    if dry_run:
        return {"previous": previous, "revision": revision, "pushed": False}
    env = {
        "GIT_SSH_COMMAND": (
            f"ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
        )
    }
    _git(work, "push", "--porcelain", remote, f"{revision}:{remote_ref}", env=env)
    after = subprocess.run(
        ["git", "ls-remote", remote, remote_ref],
        capture_output=True,
        text=True,
    )
    now = after.stdout.split()[0] if after.stdout.strip() else ""
    if now != revision:
        raise PromotionError(f"push reported success but {remote_ref} is {now}")
    return {"previous": previous, "revision": revision, "pushed": True}


def promote(
    *,
    work: Path,
    repository: str,
    pull_number: int,
    target_branch: str,
    remote: str,
    trust_path: Path,
    verdict_path: Path,
    signature_path: Path,
    issuer: str,
    ssh_key: Path,
    key_inventory_path: Path,
    expected_key_fingerprint: str,
    required_checks: Iterable[str] = DEFAULT_CHECKS,
    token: str | None = None,
    dry_run: bool = False,
    staging: bool = False,
) -> dict[str, Any]:
    """Run every check and then advance the target ref, or raise before writing."""
    trust = verdicts.TrustRoot.load(trust_path, candidate=work)
    if not trust.external:
        raise PromotionError("the issuer trust root is not externally authenticated")
    # Every git operation in this process must use the promotion key, not an
    # ambient user key on the host. The key is the only credential this job has.
    os.environ["GIT_SSH_COMMAND"] = (
        f"ssh -i {ssh_key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
    )
    branch = target_branch.removeprefix("refs/heads/")
    if staging:
        if branch != "promotion-staging":
            raise PromotionError(
                "staging promotion is limited to refs/heads/promotion-staging"
            )
    else:
        pr_checked = pull_request(repository, pull_number, branch, token)
        if pr_checked.base_ref != branch:
            raise PromotionError(
                f"production promotion must target the PR base {pr_checked.base_ref!r}"
            )
    pr = pull_request(repository, pull_number, None if staging else branch, token)
    if pr.draft and not staging:
        raise PromotionError("the pull request is still a draft")
    fetch_candidate(work, remote, pr)
    pr = PullRequest(**json.loads((work / ".promotion.json").read_text()))
    checks = hosted_checks(repository, pr.head, required=required_checks, token=token)
    verdict = verdicts.read_json(verdict_path)
    if verdict.get("pull_request") != pull_number:
        raise PromotionError(
            f"verdict names PR {verdict.get('pull_request')!r}, not {pull_number}"
        )
    receipt = admission.check_admission(
        verdict,
        signature_path,
        trust,
        issuer,
        repository=repository,
        revision=pr.merge,
        base=pr.base,
        tree=pr.tree,
        head=pr.head,
        merge_ref=pr.merge,
    )
    public_key = work / ".promotion-key.pub"
    result = subprocess.run(
        ["ssh-keygen", "-y", "-f", str(ssh_key)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PromotionError("cannot derive the promotion public key")
    public_key.write_text(result.stdout.strip() + "\n")
    inventory = require_key_inventory(
        key_inventory_path, expected_key_fingerprint, public_key
    )
    push = fast_forward(
        work,
        remote,
        target_branch,
        pr.merge,
        ssh_key,
        dry_run=dry_run,
    )
    return {
        "kind": "aegis-constitution-promotion/v1",
        "repository": repository,
        "pull_request": pull_number,
        "target_ref": f"refs/heads/{branch}",
        "rehearsal": staging,
        "pr_base_ref": pr.base_ref,
        "previous": push["previous"],
        "revision": pr.merge,
        "base": pr.base,
        "head": pr.head,
        "merge_ref": pr.merge,
        "tree": pr.tree,
        "admission": receipt,
        "checks": checks,
        "deploy_key_fingerprint": signatures.key_fingerprint(
            public_key.read_text().strip()
        ),
        "write_deploy_keys": [
            {"id": key.get("id"), "title": key.get("title")}
            for key in inventory["write"]
        ],
        "pushed": push["pushed"],
        "promoted_at": verdicts.now(),
    }


def sign_receipt(receipt: dict[str, Any], key: Path, signature: Path) -> Path:
    return signatures.sign(
        verdicts.canonical(receipt), key, signature, namespace=PROMOTION_NAMESPACE
    )
