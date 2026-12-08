"""Fail-closed tests for the promotion path and applicability.

These tests never touch GitHub. They exercise the decisions that must happen
before a deploy key can write: applicability, evidence binding, check origin,
key inventory and fast-forward ancestry.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.constitution import articles, checks, promotion  # noqa: E402


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def commit(root: Path, message: str) -> str:
    (root / "file.txt").write_text(message + "\n")
    git(root, "add", "file.txt")
    git(
        root,
        "-c",
        "user.name=T",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "-m",
        message,
    )
    return git(root, "rev-parse", "HEAD")


class ApplicabilityTests(unittest.TestCase):
    def test_initial_adoption_evaluates_every_guarantee(self) -> None:
        for article in ("HARNESS-1", "HARNESS-3", "SCOPE-1", "SCOPE-2", "VERIFY-4"):
            on, reason = articles.applicable(
                article, "admission", [], base_has_constitution=False
            )
            self.assertTrue(on, article)
            self.assertIn("initial constitution", reason)

    def test_checker_change_evaluates_every_guarantee(self) -> None:
        paths = ["scripts/constitution/checks.py"]
        for article in ("HARNESS-3", "SCOPE-1", "SCOPE-2", "VERIFY-4"):
            on, reason = articles.applicable(
                article, "admission", paths, base_has_constitution=True
            )
            self.assertTrue(on, article)
            self.assertIn("every guarantee", reason)

    def test_unrelated_change_stays_narrow(self) -> None:
        on, _ = articles.applicable(
            "SCOPE-1", "admission", ["docs/readme.md"], base_has_constitution=True
        )
        self.assertFalse(on)


class EvidenceBindingTests(unittest.TestCase):
    def test_wrong_head_is_rejected(self) -> None:
        ctx = checks.Context(
            root=Path("."),
            repository="o/r",
            revision="a" * 40,
            base="b" * 40,
            event="admission",
            head="c" * 40,
            merge_ref="a" * 40,
            pull_request=7,
            tree="d" * 40,
        )
        evidence = {
            "repository": "o/r",
            "revision": "a" * 40,
            "base": "b" * 40,
            "head": "e" * 40,
            "merge_ref": "a" * 40,
            "pull_request": 7,
            "tree": "d" * 40,
        }
        fault = checks._binding_fault(evidence, ctx)
        self.assertIsNotNone(fault)
        self.assertIn("head", fault or "")


class HostedCheckTests(unittest.TestCase):
    def test_spoofed_app_is_not_a_hosted_check(self) -> None:
        payload = {
            "check_runs": [
                {
                    "name": "gates",
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "success",
                    "app": {"slug": "candidate-job"},
                }
            ]
        }
        with mock.patch.object(promotion, "_api", return_value=payload):
            with self.assertRaises(promotion.PromotionError):
                promotion.hosted_checks("o/r", "a" * 40, required=("gates",))

    def test_github_actions_check_on_exact_sha_passes(self) -> None:
        payload = {
            "check_runs": [
                {
                    "name": "gates",
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "success",
                    "app": {"slug": "github-actions"},
                    "id": 1,
                }
            ]
        }
        with mock.patch.object(promotion, "_api", return_value=payload):
            found = promotion.hosted_checks("o/r", "a" * 40, required=("gates",))
        self.assertEqual(found[0]["id"], 1)


class KeyInventoryTests(unittest.TestCase):
    def test_extra_write_key_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "keys.json"
            path.write_text(
                json.dumps(
                    {
                        "keys": [
                            {
                                "id": 1,
                                "title": "authority",
                                "read_only": False,
                                "fingerprint": "SHA256:mine",
                            },
                            {
                                "id": 2,
                                "title": "other",
                                "read_only": False,
                                "fingerprint": "SHA256:other",
                            },
                        ]
                    }
                )
            )
            public = Path(tmp) / "key.pub"
            public.write_text("ssh-ed25519 AAAA test\n")
            with mock.patch.object(
                promotion.signatures, "key_fingerprint", return_value="SHA256:mine"
            ):
                with self.assertRaises(promotion.PromotionError) as caught:
                    promotion.require_key_inventory(path, "SHA256:mine", public)
            self.assertIn("not exclusive", str(caught.exception))


class FastForwardTests(unittest.TestCase):
    def test_non_ancestor_is_refused_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote = base / "remote.git"
            git(base, "init", "--quiet", "--bare", str(remote))
            work = base / "work"
            work.mkdir()
            git(work, "init", "--quiet")
            git(work, "remote", "add", "candidate", str(remote))
            one = commit(work, "one")
            git(work, "checkout", "-q", "-b", "side")
            two = commit(work, "two")
            git(work, "checkout", "-q", "-b", "mainline", one)
            three = commit(work, "three")
            git(work, "push", "--quiet", "candidate", f"{three}:refs/heads/main")
            git(work, "push", "--quiet", "candidate", f"{two}:refs/heads/side")
            with tempfile.TemporaryDirectory() as keys:
                key = Path(keys) / "key"
                key.write_text("not used")
                with self.assertRaises(promotion.PromotionError) as caught:
                    promotion.fast_forward(
                        work, str(remote), "main", two, key, dry_run=True
                    )
            self.assertIn("not a fast-forward", str(caught.exception))

    def test_fast_forward_dry_run_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote = base / "remote.git"
            git(base, "init", "--quiet", "--bare", str(remote))
            work = base / "work"
            work.mkdir()
            git(work, "init", "--quiet")
            git(work, "remote", "add", "candidate", str(remote))
            one = commit(work, "one")
            git(work, "push", "--quiet", "candidate", f"{one}:refs/heads/main")
            two = commit(work, "two")
            git(work, "push", "--quiet", "candidate", f"{two}:refs/heads/side")
            with tempfile.TemporaryDirectory() as keys:
                key = Path(keys) / "key"
                key.write_text("not used")
                result = promotion.fast_forward(
                    work, str(remote), "main", two, key, dry_run=True
                )
            self.assertFalse(result["pushed"])
            self.assertEqual(
                subprocess.run(
                    ["git", "-C", str(remote), "rev-parse", "refs/heads/main"],
                    capture_output=True,
                    text=True,
                ).stdout.strip(),
                one,
            )


if __name__ == "__main__":
    unittest.main()
