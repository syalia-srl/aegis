"""Fail-closed tests for executed SCOPE-2 evidence.

These build a disposable candidate repository, run the real producer in the
non-isolated rehearsal mode, and exercise the issuer-side verifier. They never
touch GitHub, the authority trust root, the subject repository or a private key.
The isolated producer path is exercised on the host separately; the verifier
refuses evidence whose isolation block is absent or false, which is what the
issuer consumes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.constitution import checks, execution, verdicts  # noqa: E402

AUTHORITY = "example/authority"
BASE = "0" * 40
REVISION = "1" * 40


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def commit(root: Path, message: str) -> str:
    (root / "marker").write_text(message + "\n")
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.com",
        "commit",
        "-q",
        "-m",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def write_tests(root: Path, count: int, *, skip_one: bool = False) -> None:
    tests = root / "tests"
    tests.mkdir(exist_ok=True)
    first = count // 3
    second = count // 3
    third = count - first - second
    names = [
        "test_scope2_cascade.py",
        "test_scope2_workflow.py",
        "test_cascade.py",
    ]
    counts = [first, second, third]
    for name, amount in zip(names, counts):
        body = (
            "import pytest\n\n"
            f"@pytest.mark.parametrize('i', range({amount}))\n"
            "def test_behavior(i):\n"
            "    assert i >= 0\n"
        )
        if skip_one and name == "test_scope2_workflow.py":
            body = (
                "import pytest\n\n"
                "pytestmark = pytest.mark.skip(reason='challenge')\n"
                f"@pytest.mark.parametrize('i', range({amount}))\n"
                "def test_behavior(i):\n"
                "    assert i >= 0\n"
            )
        (tests / name).write_text(body)


class Fixture:
    def __init__(self, root: Path, *, skip_one: bool = False) -> None:
        self.root = root
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "README").write_text("fixture\n")
        self.base = commit(self.repo, "base")
        write_tests(self.repo, 60, skip_one=skip_one)
        self.revision = commit(self.repo, "tests")
        self.tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        self.authority_revision = "a" * 40
        self.run_id = 4242
        self.run_attempt = 1
        self.workflow = ".github/workflows/verify.yml"
        self.logs = root / "logs"
        self.evidence = root / "execution.json"
        self.origin_path = root / "origin.json"

    def produce(self, *, isolate: bool = False) -> dict:
        command = [
            sys.executable,
            "-m",
            "scripts.execute",
            "--candidate",
            str(self.repo),
            "--repository",
            "o/r",
            "--revision",
            self.revision,
            "--base",
            self.base,
            "--tree",
            self.tree,
            "--pull-request",
            "7",
            "--authority-repository",
            AUTHORITY,
            "--authority-revision",
            self.authority_revision,
            "--workflow-path",
            self.workflow,
            "--event",
            "workflow_dispatch",
            "--job",
            "execute",
            "--run-id",
            str(self.run_id),
            "--run-attempt",
            str(self.run_attempt),
            "--logs-dir",
            str(self.logs),
            "--out",
            str(self.evidence),
        ]
        if isolate:
            command.append("--isolate")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        result = subprocess.run(
            command, cwd=str(ROOT), env=env, capture_output=True, text=True
        )
        return {
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }

    def manifest(self) -> dict:
        return execution.read(self.evidence)[0]

    def write_manifest(self, value: dict) -> None:
        verdicts.write_json(self.evidence, value)

    def digest(self) -> str:
        return execution.sha256(verdicts.canonical(self.manifest()))

    def origin(
        self,
        *,
        name: str | None = None,
        job: str = "execute",
        conclusion: str = "success",
        head_sha: str | None = None,
        repository: str = AUTHORITY,
    ) -> dict:
        artifact = name or execution.ARTIFACT_PREFIX + self.digest()
        return execution.build_origin(
            repository=repository,
            run={
                "id": self.run_id,
                "run_attempt": self.run_attempt,
                "event": "workflow_dispatch",
                "path": self.workflow,
                "head_sha": head_sha or self.authority_revision,
                "head_repository": {"full_name": repository},
            },
            jobs={
                "jobs": [
                    {
                        "id": 9,
                        "name": job,
                        "status": "completed",
                        "conclusion": conclusion,
                    }
                ]
            },
            artifacts={
                "artifacts": [
                    {
                        "id": 11,
                        "name": artifact,
                        "digest": "sha256:deadbeef",
                        "expired": False,
                    }
                ]
            },
        )

    def write_origin(self, value: dict) -> None:
        verdicts.write_json(self.origin_path, value)

    def verify(self, *, require_isolation: bool = False, origin: dict | None = None):
        value = self.manifest()
        return execution.verify(
            value,
            origin,
            repository="o/r",
            revision=self.revision,
            base=self.base,
            head=None,
            merge_ref=None,
            tree=self.tree,
            pull_request=7,
            candidate_root=self.repo,
            expected_authority=AUTHORITY,
            expected_authority_revision=self.authority_revision,
            expected_run_id=self.run_id,
            expected_run_attempt=self.run_attempt,
            require_isolation=require_isolation,
            require_origin=origin is not None,
            logs_dir=self.logs,
        )


class ExecutionAcceptTests(unittest.TestCase):
    def test_local_rehearsal_is_accepted_without_the_origin(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            produced = fixture.produce()
            self.assertEqual(produced["returncode"], 0, produced["stderr"])
            proof = fixture.verify(origin=fixture.origin())
            self.assertGreaterEqual(proof.counts["passed"], execution.MIN_PASSED)
            self.assertEqual(proof.counts["skipped"], 0)
            self.assertEqual(len(proof.inventory), len(execution.INVENTORY))
            self.assertTrue(proof.digest)

    def test_issuer_scope2_passes_from_the_attestation_without_executing(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            fixture.write_origin(fixture.origin())
            trust = verdicts.TrustRoot(
                path=Path(raw),
                maintainer=Path(raw) / "m",
                reviewers=Path(raw) / "r",
                issuers=Path(raw) / "i",
                fingerprint="SHA256:fixture",
                external=True,
            )
            ctx = checks.Context(
                root=fixture.repo,
                repository="o/r",
                revision=fixture.revision,
                base=fixture.base,
                event="admission",
                trust=trust,
                execution=fixture.evidence,
                execution_origin=fixture.origin_path,
                execution_logs=fixture.logs,
                authority_repository=AUTHORITY,
                authority_revision=fixture.authority_revision,
                run_id=fixture.run_id,
                run_attempt=fixture.run_attempt,
                pull_request=7,
                tree=fixture.tree,
                execute=False,
                require_execution_isolation=False,
            )
            result = checks.check_scope2(ctx)
            self.assertEqual(result.status, "pass", result.reason)
            self.assertTrue(
                any(item.startswith("execution_sha256=") for item in result.evidence)
            )

    def test_issuer_without_the_attestation_stays_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            ctx = checks.Context(
                root=fixture.repo,
                repository="o/r",
                revision=fixture.revision,
                base=fixture.base,
                event="admission",
                execute=False,
                tree=fixture.tree,
            )
            result = checks.check_scope2(ctx)
            self.assertEqual(result.status, "unresolved")

    def test_origin_reduces_the_github_api_payload(self) -> None:
        origin = execution.build_origin(
            repository=AUTHORITY,
            run={
                "id": 1,
                "run_attempt": 2,
                "event": "workflow_dispatch",
                "path": ".github/workflows/verify.yml",
                "head_sha": "a" * 40,
                "head_repository": {"full_name": AUTHORITY},
            },
            jobs={
                "jobs": [
                    {
                        "id": 2,
                        "name": "verify",
                        "status": "completed",
                        "conclusion": "success",
                    },
                    {
                        "id": 3,
                        "name": "execute",
                        "status": "completed",
                        "conclusion": "success",
                    },
                ]
            },
            artifacts={
                "artifacts": [
                    {
                        "id": 4,
                        "name": "authority-verdict",
                        "digest": "sha256:x",
                        "expired": False,
                    },
                    {
                        "id": 5,
                        "name": "execution-evidence-" + "b" * 64,
                        "digest": "sha256:y",
                        "expired": False,
                    },
                ]
            },
            collected_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual([job["name"] for job in origin["jobs"]], ["execute"])
        self.assertEqual(len(origin["artifacts"]), 1)
        self.assertEqual(origin["head_repository"], AUTHORITY)


class ExecutionRejectTests(unittest.TestCase):
    def test_isolated_is_required_for_the_issuer(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(require_isolation=True, origin=fixture.origin())
            self.assertIn("unprivileged", str(caught.exception))

    def test_skipped_test_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw), skip_one=True)
            produced = fixture.produce()
            self.assertEqual(produced["returncode"], 0, produced["stderr"])
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("skipped", str(caught.exception))

    def test_missing_required_file_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            git(fixture.repo, "rm", "-q", "tests/test_cascade.py")
            missing = commit(fixture.repo, "remove a required test")
            with self.assertRaises(execution.ExecutionError) as caught:
                execution.candidate_inventory(fixture.repo, missing)
            self.assertIn("missing", str(caught.exception))

    def test_tampered_inventory_digest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            value = fixture.manifest()
            value["inventory"][0]["sha256"] = "0" * 64
            fixture.write_manifest(value)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("tampered", str(caught.exception))

    def test_tampered_log_artifact_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            (fixture.logs / "stdout").write_text("substituted\n")
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("tampered", str(caught.exception))

    def test_stale_evidence_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            value = fixture.manifest()
            value["issued_at"] = (
                (datetime.now(UTC) - timedelta(hours=7))
                .replace(microsecond=0)
                .isoformat()
            )
            fixture.write_manifest(value)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("old", str(caught.exception))

    def test_wrong_candidate_tree_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            value = fixture.manifest()
            value["tree"] = "0" * 40
            fixture.write_manifest(value)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("tree", str(caught.exception))

    def test_tampered_counts_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            value = fixture.manifest()
            value["commands"][0]["counts"]["passed"] = 999
            fixture.write_manifest(value)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("counts", str(caught.exception))

    def test_untrusted_workflow_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            value = fixture.manifest()
            value["producer"]["workflow_path"] = ".github/workflows/evil.yml"
            fixture.write_manifest(value)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin())
            self.assertIn("workflow", str(caught.exception))

    def test_wrong_authority_revision_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin(head_sha="f" * 40))
            self.assertIn("head_sha", str(caught.exception))

    def test_failed_execute_job_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=fixture.origin(conclusion="failure"))
            self.assertIn("success", str(caught.exception))

    def test_extra_execution_artifact_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            origin = fixture.origin()
            origin["artifacts"].append(
                {
                    "id": 12,
                    "name": execution.ARTIFACT_PREFIX + "0" * 64,
                    "digest": "sha256:other",
                    "expired": False,
                }
            )
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(origin=origin)
            self.assertIn("exactly one", str(caught.exception))

    def test_artifact_name_must_carry_the_evidence_digest(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            with self.assertRaises(execution.ExecutionError) as caught:
                fixture.verify(
                    origin=fixture.origin(name=execution.ARTIFACT_PREFIX + "0" * 64)
                )
            self.assertIn("expected", str(caught.exception))

    def test_expected_run_id_must_match(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            fixture = Fixture(Path(raw))
            self.assertEqual(fixture.produce()["returncode"], 0)
            with self.assertRaises(execution.ExecutionError) as caught:
                execution.verify(
                    fixture.manifest(),
                    fixture.origin(),
                    repository="o/r",
                    revision=fixture.revision,
                    base=fixture.base,
                    head=None,
                    merge_ref=None,
                    tree=fixture.tree,
                    pull_request=7,
                    candidate_root=fixture.repo,
                    expected_authority=AUTHORITY,
                    expected_authority_revision=fixture.authority_revision,
                    expected_run_id=9999,
                    expected_run_attempt=fixture.run_attempt,
                    require_isolation=False,
                )
            self.assertIn("run_id", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
