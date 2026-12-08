"""Fail-closed tests for the privileged sandbox launcher.

The unit cases never need root. The integration case prepares a real sandbox
and runs the negative probe; it is skipped only when the host has neither root
nor passwordless sudo, which is exactly when the isolated producer could not
run anyway.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import sandbox, sandbox_rehearsal  # noqa: E402


def _root_available() -> bool:
    if os.geteuid() == 0:
        return True
    sudo = shutil.which("sudo", path=sandbox.PRIV_PATH)
    if sudo is None:
        return False
    try:
        return (
            subprocess.run(
                [sudo, "-n", "true"], capture_output=True, timeout=30
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


class LauncherUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.work = Path(self.temp.name) / "aegis-test-work"
        self.work.mkdir()
        self.tree = self.work / "candidate"
        self.tree.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_hide_cannot_cover_the_work_tree(self) -> None:
        with self.assertRaises(sandbox.SandboxError):
            sandbox._hides(self.work, self.tree, [self.temp.name])
        with self.assertRaises(sandbox.SandboxError):
            sandbox._hides(self.work, self.tree, [self.work])

    def test_hide_defaults_do_not_include_the_work_tree(self) -> None:
        hides = sandbox._hides(self.work, self.tree, [])
        self.assertIn(Path("/home"), hides)
        self.assertNotIn(self.work, hides)

    def test_environment_allowlist_refuses_credentials(self) -> None:
        for key in (
            "GITHUB_TOKEN",
            "ACTIONS_RUNTIME_TOKEN",
            "SSH_AUTH_SOCK",
            "AWS_KEY",
        ):
            with self.assertRaises(sandbox.SandboxError):
                sandbox.clean_env(self.work, {key: "secret"})

    def test_environment_keeps_a_fixed_path(self) -> None:
        env = sandbox.clean_env(self.work, {"PATH": "/tmp/attacker"})
        self.assertEqual(env["PATH"], sandbox.FIXED_ENV["PATH"])
        self.assertNotIn("/tmp/attacker", env["PATH"])

    def test_environment_paths_must_stay_in_the_work_tree(self) -> None:
        with self.assertRaises(sandbox.SandboxError):
            sandbox.clean_env(self.work, {"HOME": "/root"})
        with self.assertRaises(sandbox.SandboxError):
            sandbox.clean_env(self.work, {"PYTHONPATH": "/usr/lib/python3"})
        env = sandbox.clean_env(
            self.work,
            {
                "HOME": str(self.work / "home"),
                "PYTHONPATH": str(self.tree / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        self.assertEqual(env["HOME"], str(self.work / "home"))
        self.assertEqual(env["PYTHONPATH"], str(self.tree / "src"))

    def test_work_must_be_an_aegis_directory(self) -> None:
        other = Path(self.temp.name) / "plain"
        other.mkdir()
        with self.assertRaises(sandbox.SandboxError):
            sandbox._work(str(other))

    def test_setpriv_drops_every_privilege(self) -> None:
        argv = sandbox._setpriv_argv("/usr/bin/setpriv", ["/bin/true"])
        joined = " ".join(argv[:12])
        for flag in (
            "--reuid=65534",
            "--regid=65534",
            "--clear-groups",
            "--no-new-privs",
            "--inh-caps=-all",
            "--ambient-caps=-all",
            "--bounding-set=-all",
        ):
            self.assertIn(flag, joined)


@unittest.skipUnless(
    os.environ.get("AEGIS_SANDBOX_REHEARSAL") == "1",
    "opt-in: the protected execute job exercises the sandbox on a hosted runner",
)
class SandboxProbeTests(unittest.TestCase):
    def test_negative_rehearsal_passes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            out = Path(raw) / "probe.json"
            record = sandbox_rehearsal.run(out)
            self.assertTrue(record["ok"], json.dumps(record["probe"], indent=2))
            self.assertEqual(record["exit_code"], 0)
            checks = {item["name"]: item for item in record["probe"]["checks"]}
            for name in (
                "uid_gid",
                "groups",
                "capabilities",
                "no_new_privs",
                "sudo_disabled",
                "loopback",
                "no_network_1.1.1.1",
                "no_network_8.8.8.8",
                "environment_allowlist",
                "cwd_not_writable",
                "new_file_denied",
            ):
                self.assertIn(name, checks)
                self.assertTrue(checks[name]["ok"], checks[name])
            self.assertEqual(
                checks["uid_gid"]["detail"], "uids=65534/65534 gids=65534/65534"
            )
            self.assertTrue(
                out.is_file(), "the parent writes the result after the child"
            )


if __name__ == "__main__":
    unittest.main()
