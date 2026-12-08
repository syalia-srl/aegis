"""Benign invalid inputs must be refused before a shell or a checkout uses them."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT))

from scripts.constitution import cli, inputs  # noqa: E402

VALID = {
    "repository_value": "syalia-srl/aegis",
    "candidate_ref_value": "refs/pull/1223/merge",
    "base": "3d7d909927dd421acd5039040570d4f4d7868906",
    "head": "bcbac37d723a4ad42f663eecbd4262f4b2b33f36",
    "merge_ref": "f5634e5d433b87c8ea4328c4ca045b4c7ad88fee",
    "pull_request_value": "1223",
    "merge_candidate": "true",
    "certificate": "reviews/certificate.json",
    "certificate_signature": "reviews/certificate.sig",
    "provenance": "reviews/provenance.json",
    "provenance_signature": "reviews/provenance.sig",
}


class InputAcceptTests(unittest.TestCase):
    def test_valid_values_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            authority = Path(raw)
            for name in (
                "reviews/certificate.json",
                "reviews/certificate.sig",
                "reviews/provenance.json",
                "reviews/provenance.sig",
            ):
                path = authority / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("fixture\n")
            inputs.validate_workflow(**{**VALID, "authority_root": authority})

    def test_optional_values_may_be_empty(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            inputs.validate_workflow(
                **{
                    **VALID,
                    "head": "",
                    "merge_ref": "",
                    "pull_request_value": "",
                    "merge_candidate": "false",
                    "certificate": "",
                    "certificate_signature": "",
                    "provenance": "",
                    "provenance_signature": "",
                    "authority_root": Path(raw),
                }
            )


class InputRejectTests(unittest.TestCase):
    def assert_refused(self, **overrides: str) -> None:
        with tempfile.TemporaryDirectory() as raw:
            value = {**VALID, "authority_root": Path(raw)}
            value.update(overrides)
            certificate = value.get("certificate") or ""
            path = Path(certificate)
            if certificate and ".." not in path.parts and not path.is_absolute():
                path = value["authority_root"] / path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture\n")
            with self.assertRaises(inputs.InputError):
                inputs.validate_workflow(**value)

    def test_shell_metacharacters_in_repository(self) -> None:
        for value in ("o/r; id", "o/r$(id)", "o/r\nid", "o", "o/r/extra"):
            self.assert_refused(repository_value=value)

    def test_shell_metacharacters_in_ref(self) -> None:
        for value in ("refs/heads/x; id", "refs/heads/$(id)", "-c", "a..b", "a/"):
            self.assert_refused(candidate_ref_value=value)

    def test_shell_metacharacters_in_revisions(self) -> None:
        for value in ("$(id)", "0" * 39, "f" * 41, "z" * 40):
            self.assert_refused(base=value)

    def test_shell_metacharacters_in_pull_request(self) -> None:
        for value in ("12; id", "0", "-1", "1.5", "$(id)"):
            self.assert_refused(pull_request_value=value)

    def test_non_boolean_merge_candidate(self) -> None:
        self.assert_refused(merge_candidate="true; id")

    def test_certificate_path_escape(self) -> None:
        for value in ("../../etc/passwd", "/etc/passwd", "reviews/../../etc/passwd"):
            self.assert_refused(certificate=value)

    def test_certificate_symlink_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            authority = Path(raw)
            (authority / "reviews").mkdir()
            target = authority / "reviews" / "real.json"
            target.write_text("fixture\n")
            link = authority / "reviews" / "link.json"
            link.symlink_to(target)
            value = {
                **VALID,
                "authority_root": authority,
                "certificate": "reviews/link.json",
            }
            with self.assertRaises(inputs.InputError) as caught:
                inputs.validate_workflow(**value)
            self.assertIn("symlink", str(caught.exception))

    def test_missing_certificate_is_refused(self) -> None:
        self.assert_refused(certificate="reviews/missing.json")


class InputCliTests(unittest.TestCase):
    def run_cli(self, **overrides: str) -> int:
        with tempfile.TemporaryDirectory() as raw:
            authority = Path(raw)
            value = {**VALID, "authority_root": authority}
            value.update(overrides)
            for field in (
                "certificate",
                "certificate_signature",
                "provenance",
                "provenance_signature",
            ):
                relative = Path(value.get(field) or "")
                if (
                    value.get(field)
                    and ".." not in relative.parts
                    and not relative.is_absolute()
                ):
                    path = authority / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("fixture\n")
            args = [
                "validate-inputs",
                "--authority-root",
                str(value["authority_root"]),
                "--repository",
                value["repository_value"],
                "--candidate-ref",
                value["candidate_ref_value"],
                "--base",
                value["base"],
                "--head",
                value["head"],
                "--merge-ref",
                value["merge_ref"],
                "--pull-request",
                value["pull_request_value"],
                "--merge-candidate",
                value["merge_candidate"],
                "--certificate",
                value["certificate"],
                "--certificate-signature",
                value["certificate_signature"],
                "--provenance",
                value["provenance"],
                "--provenance-signature",
                value["provenance_signature"],
            ]
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                return cli.main(args)

    def test_cli_accepts_valid_inputs(self) -> None:
        self.assertEqual(self.run_cli(), 0)

    def test_cli_refuses_a_shell_payload(self) -> None:
        self.assertEqual(self.run_cli(candidate_ref_value="refs/heads/x; id"), 1)

    def test_cli_refuses_a_path_escape(self) -> None:
        self.assertEqual(self.run_cli(certificate="../../etc/passwd"), 1)


if __name__ == "__main__":
    unittest.main()
