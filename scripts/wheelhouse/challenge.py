"""Run release.yml's shell steps with a local tag and a disposable release store."""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mock_gh(args):
    """Implement only the CLI calls the release step is allowed to make."""
    store = Path(os.environ["RELEASE_STORE"])
    record = store / "release.json"
    if args[:2] == ["attestation", "verify"]:
        expected = json.loads((store / "attestations.json").read_text())
        if expected.get(args[2]) != [digest(Path(args[2])), *args[3:]]:
            sys.exit("fixture attestation rejected")
        return

    group, action, tag, *flags = args
    assert group == "release" and tag == "v1.2.3", args
    if action == "create":
        assert not record.exists()
        assert "--draft" in flags and "--verify-tag" in flags
        record.write_text(
            json.dumps(
                {
                    "isDraft": True,
                    "body": flags[flags.index("--notes") + 1],
                    "url": "https://example.invalid/local-release",
                }
            )
        )
        return
    if not record.exists():
        sys.exit("fixture release not found")
    release = json.loads(record.read_text())
    if action == "view":
        release["assets"] = [{"name": p.name} for p in (store / "assets").iterdir()]
        print(json.dumps(release))
    elif action == "upload":
        [name] = flags
        assert release["isDraft"] and not (store / "assets" / name).exists()
        if name == os.environ.get("FAIL_UPLOAD"):
            sys.exit("fixture interrupted upload")
        shutil.copyfile(name, store / "assets" / name)
    elif action == "download":
        assert flags == ["--pattern", flags[1], "--dir", "downloaded"]
        shutil.copyfile(store / "assets" / flags[1], Path("downloaded") / flags[1])
    elif action == "edit":
        assert flags == ["--draft=false", "--verify-tag"] and release["isDraft"]
        release["isDraft"] = False
        record.write_text(json.dumps(release))
    else:
        raise AssertionError(args)


def challenge(tmp):
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/release.yml").read_text())
    jobs = workflow["jobs"]
    assert set(jobs["github-release"]["needs"]) == {
        "build",
        "gate",
        "wheelhouse",
        "provenance",
    }
    assert set(jobs["publish"]["needs"]) == {"build", "gate", "wheelhouse"}
    assert set(jobs["provenance"]["needs"]) == {"gate", "wheelhouse"}

    def step(job, name):
        return next(s["run"] for s in jobs[job]["steps"] if s.get("name") == name)

    repo = tmp / "tag-source"
    subprocess.run(["git", "init", "-q", repo], check=True)

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                repo,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                *args,
            ],
            text=True,
        ).strip()

    (repo / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    git("add", "pyproject.toml")
    git("commit", "-qm", "Release candidate")
    revision = git("rev-parse", "HEAD")
    git("tag", "-am", "Fixture release", "v1.2.3")

    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\nexec "
        + shlex.join([sys.executable, __file__, "--mock-gh"])
        + ' "$@"\n'
    )
    gh.chmod(0o755)
    (bin_dir / "python").symlink_to(sys.executable)
    store = tmp / "release"
    assets = store / "assets"
    assets.mkdir(parents=True)
    record = store / "release.json"
    run_dir = tmp / "wheelhouse"
    run_dir.mkdir()
    archive = run_dir / "aegis-harness-1.2.3-cp313-linux-x86_64-gnu.tar.gz"
    archive.write_bytes(b"fixture archive")
    checksum = archive.with_suffix(".gz.sha256")
    checksum.write_text(f"{digest(archive)}  {archive.name}\n")
    repo_name = "fixture/offline-release"
    tag_ref = "refs/tags/v1.2.3"
    policy = [
        "--repo",
        repo_name,
        "--signer-workflow",
        f"{repo_name}/.github/workflows/release.yml",
        "--source-ref",
        tag_ref,
        "--source-digest",
        revision,
    ]
    evidence = {p.name: [digest(p), *policy] for p in (archive, checksum)}
    attestations = store / "attestations.json"
    attestations.write_text(json.dumps(evidence))
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.{repo}.insteadOf",
        "GIT_CONFIG_VALUE_0": f"https://github.com/{repo_name}",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GH_REPO": repo_name,
        "GITHUB_REF": tag_ref,
        "GITHUB_REF_NAME": "v1.2.3",
        "GITHUB_RUN_ID": "42",
        "GITHUB_OUTPUT": str(tmp / "outputs"),
        "GITHUB_STEP_SUMMARY": str(tmp / "summary"),
        "RELEASE_STORE": str(store),
        "ARCHIVE_SHA256": digest(archive),
        "CHECKSUM_SHA256": digest(checksum),
        "REVISION": revision,
    }

    def run(label, script, cwd=run_dir, *, reject=None, **changes):
        shutil.rmtree(run_dir / "downloaded", ignore_errors=True)
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=cwd,
            env=env | changes,
            capture_output=True,
            text=True,
        )
        output = result.stdout + result.stderr
        if reject is None:
            assert result.returncode == 0, output
        else:
            assert result.returncode != 0 and reject in output, output
            print(f"{label}: rejected ({reject})")
            return
        print(f"{label}: accepted")

    bind = step("build", "Bind the event to the admitted tag and packaged version")
    run("Annotated tag on the release commit", bind, repo)
    assert (tmp / "outputs").read_text() == f"revision={revision}\n"
    git("commit", "--allow-empty", "-qm", "Different revision")
    run("Unrelated checkout", bind, repo, reject="Checkout differs")
    assert (tmp / "outputs").read_text() == f"revision={revision}\n"

    recheck = step("provenance", "Recheck the tested bytes")
    run("Both tested digests", recheck)
    run("Changed checksum digest", recheck, CHECKSUM_SHA256="0" * 64, reject="FAILED")

    publish = step("github-release", "Verify provenance and publish")
    del evidence[checksum.name]
    attestations.write_text(json.dumps(evidence))
    run("Missing checksum attestation", publish, reject="fixture attestation rejected")
    assert not record.exists()
    evidence[checksum.name] = [digest(checksum), *policy]
    attestations.write_text(json.dumps(evidence))
    run(
        "Wrong source ref",
        publish,
        GITHUB_REF="refs/tags/v9.9.9",
        reject="fixture attestation rejected",
    )
    assert not record.exists()

    git("tag", "-fam", "Moved tag", "v1.2.3")
    run(
        "Moved annotated tag",
        publish,
        reject="no longer points to the reviewed revision",
    )
    assert not record.exists()
    git("tag", "-fam", "Restored fixture tag", "v1.2.3", revision)

    run(
        "Upload interrupted after archive",
        publish,
        FAIL_UPLOAD=checksum.name,
        reject="fixture interrupted upload",
    )
    draft = record.read_bytes()
    uploaded = assets / archive.name
    assert json.loads(draft)["isDraft"] and list(assets.iterdir()) == [uploaded]
    run(
        "Draft owned by another run",
        publish,
        GITHUB_RUN_ID="43",
        reject="Draft belongs",
    )
    assert record.read_bytes() == draft and list(assets.iterdir()) == [uploaded]
    uploaded.write_bytes(b"conflicting archive")
    run("Existing asset mismatch", publish, reject="differ")
    assert record.read_bytes() == draft and list(assets.iterdir()) == [uploaded]
    assert uploaded.read_bytes() == b"conflicting archive"
    shutil.copyfile(archive, uploaded)
    run("Resume partial draft", publish)
    assert not json.loads(record.read_text())["isDraft"]
    assert {p.name: p.read_bytes() for p in assets.iterdir()} == {
        p.name: p.read_bytes() for p in (archive, checksum)
    }
    run("Verify completed publication again", publish)
    (assets / checksum.name).unlink()
    run(
        "Missing asset on published release",
        publish,
        reject="Published release is missing",
    )
    assert not (assets / checksum.name).exists()
    print("13 release step cases verified with a disposable CLI fixture")


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1] == "--mock-gh":
        mock_gh(sys.argv[2:])
    else:
        with tempfile.TemporaryDirectory(prefix="wheelhouse-release-") as directory:
            challenge(Path(directory))
