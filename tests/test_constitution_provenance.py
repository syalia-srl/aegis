"""Fail-closed tests for authenticated provenance and certificate bytes.

These tests build disposable repositories and keys. They never touch GitHub,
the authority trust root, or a reviewer's private key. A fixture maintainer key
stands in for the ratified signer so the accept and reject paths can be
reproduced without the real secret.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.constitution import (  # noqa: E402
    checks,
    provenance,
    signatures,
    verdicts,
)


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def commit(
    root: Path, message: str, name: str = "T", email: str = "t@example.com"
) -> str:
    (root / "file.txt").write_text(message + "\n")
    git(root, "add", "file.txt")
    git(
        root,
        "-c",
        f"user.name={name}",
        "-c",
        f"user.email={email}",
        "commit",
        "-q",
        "-m",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def keypair(directory: Path, name: str) -> Path:
    path = directory / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)],
        check=True,
    )
    return path


def public_line(key: Path, principal: str) -> str:
    fields = key.with_suffix(".pub").read_text().split()
    return f"{principal} {fields[0]} {fields[1]} {principal}\n"


class Fixture:
    """A disposable repository, trust root and two signing keys."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        self.base = commit(self.repo, "base")
        self.head = commit(self.repo, "head")
        self.tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        self.keys = root / "keys"
        self.keys.mkdir()
        self.maintainer = keypair(self.keys, "maintainer")
        self.reviewer = keypair(self.keys, "reviewer")
        self.maintainer_fingerprint = signatures.key_fingerprint(
            self.maintainer.with_suffix(".pub").read_text()
        )
        self.reviewer_fingerprint = signatures.key_fingerprint(
            self.reviewer.with_suffix(".pub").read_text()
        )
        self.trust_dir = root / "trust"
        (self.trust_dir / "maintainer").mkdir(parents=True)
        (self.trust_dir / "reviewers").mkdir()
        (self.trust_dir / "issuers").mkdir()
        (self.trust_dir / "maintainer" / "allowed_signers").write_text(
            public_line(self.maintainer, "maintainer")
        )
        (self.trust_dir / "reviewers" / "allowed_signers").write_text(
            public_line(self.reviewer, "reviewer-fixture")
        )
        (self.trust_dir / "issuers" / "allowed_signers").write_text("")
        (self.trust_dir / "fingerprint").write_text(self.maintainer_fingerprint + "\n")
        (self.trust_dir / "external").write_text("fixture\n")
        self.trust = verdicts.TrustRoot.load(self.trust_dir, candidate=self.repo)

    def certificate(
        self,
        *,
        revision: str | None = None,
        articles: dict | None = None,
    ) -> dict:
        covered = articles or {
            "HARNESS-3": {"verdict": "pass", "evidence": "e", "reasoning": "r"},
            "SCOPE-1": {"verdict": "pass", "evidence": "e", "reasoning": "r"},
            "SCOPE-2": {"verdict": "pass", "evidence": "e", "reasoning": "r"},
        }
        cert = verdicts.certificate(
            reviewer="reviewer-fixture",
            identities=["reviewer-fixture"],
            repository="o/r",
            revision=revision or self.head,
            event="admission",
            articles=covered,
            pull_request=1,
        )
        cert.update(
            {
                "base": self.base,
                "head": self.head,
                "merge_ref": self.head,
                "tree": self.tree,
            }
        )
        return cert

    def write_certificate(
        self, name: str, cert: dict, *, canonical: bool = True
    ) -> tuple[Path, Path]:
        path = self.root / f"{name}.json"
        signature = self.root / f"{name}.sig"
        if canonical:
            verdicts.write_json(path, cert)
        else:
            path.write_text(json.dumps(cert, indent=2) + "\n")
        verdicts.sign_certificate(cert, self.reviewer, signature)
        return path, signature

    def manifest(self, **overrides: object) -> dict:
        entry = {
            "sha": self.head,
            "tasks": ["task-impl"],
            "sessions": ["session-impl"],
        }
        manifest = provenance.build(
            repository="o/r",
            revision=self.head,
            base=self.base,
            head=self.head,
            merge_ref=self.head,
            tree=self.tree,
            pull_request=1,
            commits=[entry],
            reviewer={
                "principal": "reviewer-fixture",
                "task": "task-review",
                "session": "session-review",
                "fingerprint": self.reviewer_fingerprint,
            },
            source={
                "coordinator_session": "session-coordinator",
                "records": "aegis journal fixture",
                "records_sha256": hashlib.sha256(b"records").hexdigest(),
            },
        )
        manifest.update(overrides)
        return manifest

    def write_manifest(
        self, manifest: dict, name: str = "provenance"
    ) -> tuple[Path, Path]:
        path = self.root / f"{name}.json"
        signature = self.root / f"{name}.sig"
        verdicts.write_json(path, manifest)
        provenance.sign(path, self.maintainer, signature)
        return path, signature

    def context(
        self,
        certificate: tuple[Path, Path],
        roster: tuple[Path, Path] | None,
        *,
        execute: bool = True,
    ) -> checks.Context:
        return checks.Context(
            root=self.repo,
            repository="o/r",
            revision=self.head,
            base=self.base,
            event="admission",
            trust=self.trust,
            certificate=certificate[0],
            certificate_signature=certificate[1],
            provenance=roster[0] if roster else None,
            provenance_signature=roster[1] if roster else None,
            pull_request=1,
            head=self.head,
            merge_ref=self.head,
            implementers={"implementer@example.com"},
            execute=execute,
            all_articles=True,
            tree=self.tree,
        )


class CertificateBytesTests(unittest.TestCase):
    def test_canonical_certificate_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, signature = fixture.write_certificate("cert", cert)
            proof = verdicts.verify_certificate_file(
                path,
                signature,
                fixture.trust,
                repository="o/r",
                revision=fixture.head,
                event="admission",
                pull_request=1,
                required_articles={"HARNESS-3", "SCOPE-1", "SCOPE-2"},
                implementers=set(),
                base=fixture.base,
                head=fixture.head,
                merge_ref=fixture.head,
                tree=fixture.tree,
            )
            self.assertEqual(proof["reviewer"], "reviewer-fixture")
            self.assertEqual(proof["articles"], ["HARNESS-3", "SCOPE-1", "SCOPE-2"])

    def test_non_canonical_bytes_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, _ = fixture.write_certificate("cert", cert, canonical=False)
            with self.assertRaises(verdicts.VerdictError) as caught:
                verdicts.read_certificate(path)
            self.assertIn("canonical JSON", str(caught.exception))

    def test_altered_certificate_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, signature = fixture.write_certificate("cert", cert)
            altered = json.loads(json.dumps(cert))
            altered["articles"]["HARNESS-3"]["reasoning"] = "altered"
            verdicts.write_json(path, altered)
            with self.assertRaises(verdicts.VerdictError):
                verdicts.verify_certificate_file(
                    path,
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    event="admission",
                    pull_request=1,
                    required_articles={"HARNESS-3", "SCOPE-1", "SCOPE-2"},
                    implementers=set(),
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                )

    def test_tree_and_merge_ref_must_match(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            cert["tree"] = "0" * 40
            path, signature = fixture.write_certificate("cert", cert)
            with self.assertRaises(verdicts.VerdictError) as caught:
                verdicts.verify_certificate_file(
                    path,
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    event="admission",
                    pull_request=1,
                    required_articles={"HARNESS-3", "SCOPE-1", "SCOPE-2"},
                    implementers=set(),
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                )
            self.assertIn("tree", str(caught.exception))


class ForgedJudgmentTests(unittest.TestCase):
    def test_forged_harness3_does_not_pass(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, signature = fixture.write_certificate("cert", cert)
            forged = json.loads(json.dumps(cert))
            forged["articles"]["HARNESS-3"]["evidence"] = "FORGED"
            verdicts.write_json(path, forged)
            ctx = fixture.context((path, signature), None, execute=False)
            result = checks.check_harness3(ctx)
            self.assertEqual(result.status, "fail")
            self.assertIn("authenticated", result.reason)

    def test_no_execute_still_authenticates_the_certificate(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, signature = fixture.write_certificate("cert", cert)
            ctx = fixture.context((path, signature), None, execute=False)
            result = checks.check_harness3(ctx)
            self.assertEqual(result.status, "pass")
            self.assertTrue(ctx.certificate_proof)

    def test_forged_verdict_also_fails_verify3(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            path, signature = fixture.write_certificate("cert", cert)
            forged = json.loads(json.dumps(cert))
            forged["articles"]["SCOPE-1"]["verdict"] = "FORGED"
            verdicts.write_json(path, forged)
            ctx = fixture.context((path, signature), None, execute=False)
            self.assertEqual(checks.check_verify3(ctx).status, "fail")


class ProvenanceTests(unittest.TestCase):
    def test_signed_roster_separates_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            cert = fixture.certificate()
            certificate = fixture.write_certificate("cert", cert)
            roster = fixture.write_manifest(fixture.manifest())
            ctx = fixture.context(certificate, roster, execute=False)
            result = checks.check_verify3(ctx)
            self.assertEqual(result.status, "pass", result.reason)
            self.assertIn("reviewer_task=task-review", result.evidence)
            self.assertIn("provenance_sha256=", "".join(result.evidence))

    def test_roster_must_match_the_exact_range(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            manifest = fixture.manifest()
            manifest["commits"] = [
                {"sha": "0" * 40, "tasks": ["task-impl"], "sessions": ["session-impl"]}
            ]
            path, signature = fixture.write_manifest(manifest)
            with self.assertRaises(provenance.ProvenanceError) as caught:
                provenance.verify(
                    provenance.read(path)[0],
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                    pull_request=1,
                    range_commits=[fixture.head],
                )
            self.assertIn("exact range", str(caught.exception))

    def test_reviewer_cannot_be_an_implementer(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            manifest = fixture.manifest()
            manifest["reviewer"]["session"] = "session-impl"
            path, signature = fixture.write_manifest(manifest)
            with self.assertRaises(provenance.ProvenanceError) as caught:
                provenance.verify(
                    provenance.read(path)[0],
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                    pull_request=1,
                    range_commits=[fixture.head],
                )
            self.assertIn("implemented a commit", str(caught.exception))

    def test_roster_must_name_exact_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            manifest = fixture.manifest(tree="0" * 40)
            path, signature = fixture.write_manifest(manifest)
            with self.assertRaises(provenance.ProvenanceError) as caught:
                provenance.verify(
                    provenance.read(path)[0],
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                    pull_request=1,
                    range_commits=[fixture.head],
                )
            self.assertIn("tree", str(caught.exception))

    def test_unsigned_roster_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            manifest = fixture.manifest()
            path = fixture.root / "provenance.json"
            verdicts.write_json(path, manifest)
            other = keypair(fixture.root, "other")
            signature = fixture.root / "provenance.sig"
            signatures.sign(
                verdicts.canonical(manifest),
                other,
                signature,
                namespace=provenance.NAMESPACE,
            )
            with self.assertRaises(provenance.ProvenanceError) as caught:
                provenance.verify(
                    provenance.read(path)[0],
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                    pull_request=1,
                    range_commits=[fixture.head],
                )
            self.assertIn("did not verify", str(caught.exception))

    def test_expired_roster_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            manifest = fixture.manifest(
                issued_at=(datetime.now(UTC) - timedelta(days=31))
                .replace(microsecond=0)
                .isoformat()
            )
            path, signature = fixture.write_manifest(manifest)
            with self.assertRaises(provenance.ProvenanceError) as caught:
                provenance.verify(
                    provenance.read(path)[0],
                    signature,
                    fixture.trust,
                    repository="o/r",
                    revision=fixture.head,
                    base=fixture.base,
                    head=fixture.head,
                    merge_ref=fixture.head,
                    tree=fixture.tree,
                    pull_request=1,
                    range_commits=[fixture.head],
                )
            self.assertIn("old", str(caught.exception))

    def test_signed_roster_alone_does_not_replace_the_certificate(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            roster = fixture.write_manifest(fixture.manifest())
            missing = fixture.root / "missing.json"
            ctx = fixture.context((missing, missing), roster, execute=False)
            self.assertEqual(checks.check_verify3(ctx).status, "fail")


if __name__ == "__main__":
    unittest.main()
