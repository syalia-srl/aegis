"""Command line for the maintainer's signed transitions and the reviewer's tools.

Every subcommand prints one JSON document and a non-zero exit is the refusal,
so a workflow reads it directly. ``verify-transition`` verifies the maintainer's
chain and ``sign-transition`` signs one; ``verify-authority`` verifies the
maintainer's enrollment of the aegis key; ``verify-article`` runs one article's
mechanical check on a candidate. The last two are the reviewer's tools: the
gate never runs them, because it must not execute candidate code.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from . import articles, authority, checks, signatures

CONSTITUTION = "CONSTITUTION.md"
SIGNERS = Path(".constitution") / "trust" / "maintainer.allowed_signers"


def git_blob(root: Path, revision: str, path: str) -> bytes | None:
    """The file's bytes at one revision, or None when the revision has no such file."""
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"],
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False))


def cmd_verify_transition(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    old = git_blob(root, args.base, CONSTITUTION)
    new = git_blob(root, args.revision, CONSTITUTION)
    signers = (
        Path(args.allowed_signers).resolve() if args.allowed_signers else root / SIGNERS
    )
    proof = signatures.verify_chain(
        args.repository,
        old,
        new,
        root,
        signers,
        expected_fingerprint=args.fingerprint,
    )
    proof["status"] = "pass"
    _print(proof)
    return 0


def cmd_sign_transition(args: argparse.Namespace) -> int:
    old = None if args.old == "absent" else Path(args.old).read_bytes()
    new = None if args.new == "absent" else Path(args.new).read_bytes()
    data = signatures.payload(args.repository, old, new)
    signatures.sign(data, Path(args.key), Path(args.out))
    _print({"payload_sha256": signatures.sha256(data), "signature": args.out})
    return 0


def cmd_verify_authority(args: argparse.Namespace) -> int:
    proof = authority.verify(
        Path(args.root),
        fingerprint=args.fingerprint,
        key=Path(args.key) if args.key else None,
        signature=Path(args.signature) if args.signature else None,
        allowed_signers=Path(args.allowed_signers) if args.allowed_signers else None,
    )
    _print(proof)
    return 0


def cmd_verify_article(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if args.revision in ("worktree", "HEAD"):
        revision = checks.head_revision(root)
    else:
        revision = args.revision
        head = checks.head_revision(root)
        if head != revision:
            _print(
                {
                    "article": args.article,
                    "status": "fail",
                    "reason": f"the checkout is at {head}, not at {revision}",
                }
            )
            return 1
    ctx = checks.Context(
        root=root,
        repository=args.repository,
        revision=revision,
        base=args.base or None,
        fingerprint=args.fingerprint,
        compatibility_evidence=(
            Path(args.compatibility_evidence).resolve()
            if args.compatibility_evidence
            else None
        ),
        allowed_signers=(
            Path(args.allowed_signers).resolve() if args.allowed_signers else None
        ),
    )
    result = checks.run_article(ctx, args.article)
    _print(result.to_json())
    return 0 if result.status in ("pass", "not_applicable") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.constitution")
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser(
        "verify-transition", help="verify the maintainer's signed chain"
    )
    verify.add_argument("--root", default=".")
    verify.add_argument("--repository", required=True)
    verify.add_argument("--base", required=True, help="the base revision")
    verify.add_argument("--revision", default="HEAD")
    verify.add_argument("--allowed-signers")
    verify.add_argument(
        "--fingerprint",
        help="require the chain to be signed by this pinned fingerprint",
    )
    verify.set_defaults(func=cmd_verify_transition)

    transition = sub.add_parser("sign-transition", help="sign an amendment payload")
    transition.add_argument("--key", required=True)
    transition.add_argument("--repository", required=True)
    transition.add_argument("--old", required=True, help="path, or the word absent")
    transition.add_argument("--new", required=True, help="path, or the word absent")
    transition.add_argument("--out", required=True)
    transition.set_defaults(func=cmd_sign_transition)

    enrollment = sub.add_parser(
        "verify-authority", help="verify the maintainer's enrollment of the aegis key"
    )
    enrollment.add_argument("--root", default=".")
    enrollment.add_argument(
        "--fingerprint",
        default=authority.MAINTAINER_FINGERPRINT,
        help="the pinned maintainer fingerprint",
    )
    enrollment.add_argument("--key")
    enrollment.add_argument("--signature")
    enrollment.add_argument("--allowed-signers")
    enrollment.set_defaults(func=cmd_verify_authority)

    article = sub.add_parser("verify-article", help="run one article's check")
    article.add_argument("article", choices=articles.ARTICLE_IDS)
    article.add_argument("--root", default=".")
    article.add_argument("--repository", required=True)
    article.add_argument("--revision", default="HEAD")
    article.add_argument("--base", default="")
    article.add_argument(
        "--fingerprint",
        help="pin the maintainer's fingerprint (defaults to the constant for AUTH-2)",
    )
    article.add_argument("--allowed-signers")
    article.add_argument(
        "--compatibility-evidence", help="release evidence for HARNESS-4"
    )
    article.set_defaults(func=cmd_verify_article)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (
        signatures.SignatureError,
        authority.AuthorityError,
        checks.CheckError,
        OSError,
    ) as exc:
        _print({"status": "error", "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
