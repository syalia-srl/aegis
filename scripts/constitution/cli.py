"""Command line for the maintainer's signed transitions.

Every subcommand prints one JSON document and a non-zero exit is the refusal,
so a workflow reads it directly. Two commands survive: ``verify-transition``,
which the gate runs from the base revision, and ``sign-transition``, which the
maintainer runs after amending the text.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import signatures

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
    proof = signatures.verify_chain(args.repository, old, new, root, signers)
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
    verify.set_defaults(func=cmd_verify_transition)

    transition = sub.add_parser("sign-transition", help="sign an amendment payload")
    transition.add_argument("--key", required=True)
    transition.add_argument("--repository", required=True)
    transition.add_argument("--old", required=True, help="path, or the word absent")
    transition.add_argument("--new", required=True, help="path, or the word absent")
    transition.add_argument("--out", required=True)
    transition.set_defaults(func=cmd_sign_transition)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (signatures.SignatureError, OSError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
