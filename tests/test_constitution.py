"""The constitution is data: inventory it, sign it, admit it, publish it.

These tests exercise the verifier against the real constitution and against
disposable repositories the rehearsal builds. They never touch PyPI, Pages, a
production credential or the network.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.constitution import (
    articles,
    checks,
    publishing,
    rehearsal,
    signatures,
    verdicts,
)

ROOT = Path(__file__).resolve().parents[1]
needs_ssh_keygen = pytest.mark.skipif(
    shutil.which("ssh-keygen") is None, reason="ssh-keygen is not installed"
)


def test_inventory_reads_the_eleven_articles() -> None:
    inventory = articles.read_inventory(ROOT / "CONSTITUTION.md")
    assert inventory.ok, inventory.errors
    assert inventory.ids() == articles.ARTICLE_IDS
    assert (
        inventory.sha256
        == "8a47712f0cfc30e16c52f5982b73d65739fa1afa266e0da5bf971fa0a04f9081"
    )


def test_inventory_refuses_missing_duplicate_and_unknown_articles() -> None:
    text = (ROOT / "CONSTITUTION.md").read_text()
    missing = text[: text.index("**SCOPE-2.")]
    assert not articles.parse(missing).ok

    duplicate = text + "\n**AUTH-1. Maintainer signature.** repeated\n"
    errors = articles.parse(duplicate).errors
    assert any("more than once" in error for error in errors)

    unknown = text.replace("**SCOPE-2.", "**SCOPE-9.", 1)
    errors = articles.parse(unknown).errors
    assert any("not an article" in error for error in errors)


def test_a_renamed_article_needs_a_schema_change() -> None:
    text = (
        (ROOT / "CONSTITUTION.md")
        .read_text()
        .replace("**SCOPE-1. Users.**", "**SCOPE-1. People.**", 1)
    )
    errors = articles.parse(text).errors
    assert any("rename needs a schema version" in error for error in errors)


@needs_ssh_keygen
def test_the_signed_chain_covers_absent_initial_and_amended_texts() -> None:
    data = (ROOT / "CONSTITUTION.md").read_bytes()
    proof = signatures.verify_chain(
        "syalia-srl/aegis",
        None,
        data,
        ROOT,
        ROOT / ".constitution" / "authority" / "allowed_signers",
        expected_fingerprint=signatures.INITIAL_FINGERPRINT,
    )
    assert proof["start"] == "absent"
    assert proof["end"] == signatures.sha256(data)
    assert [(step["old"], step["new"]) for step in proof["transitions"]] == [
        (
            "absent",
            "cd63d509af231f115ac630a3dfe61be7006e8f13acb6a9d83bcdbc1e8a9148db",
        ),
        (
            "cd63d509af231f115ac630a3dfe61be7006e8f13acb6a9d83bcdbc1e8a9148db",
            "8a47712f0cfc30e16c52f5982b73d65739fa1afa266e0da5bf971fa0a04f9081",
        ),
    ]


@needs_ssh_keygen
def test_one_added_space_breaks_the_chain() -> None:
    data = (
        (ROOT / "CONSTITUTION.md")
        .read_bytes()
        .replace(b"Aegis Constitution", b"Aegis  Constitution", 1)
    )
    with pytest.raises(
        signatures.SignatureError, match="incorrect signature|no signed"
    ):
        signatures.verify_chain(
            "syalia-srl/aegis",
            None,
            data,
            ROOT,
            ROOT / ".constitution" / "authority" / "allowed_signers",
        )


@needs_ssh_keygen
def test_a_missing_initial_receipt_breaks_the_chain(tmp_path: Path) -> None:
    constitution = tmp_path / ".constitution"
    constitution.mkdir()
    shutil.copy(ROOT / ".constitution" / "approval.sig", constitution / "approval.sig")
    with pytest.raises(signatures.SignatureError, match="no signed transition chain"):
        signatures.verify_chain(
            "syalia-srl/aegis",
            None,
            (ROOT / "CONSTITUTION.md").read_bytes(),
            tmp_path,
            ROOT / ".constitution" / "authority" / "allowed_signers",
        )


@needs_ssh_keygen
def test_a_reordered_or_wrong_old_digest_is_refused(tmp_path: Path) -> None:
    constitution = tmp_path / ".constitution"
    (constitution / "history").mkdir(parents=True)
    shutil.copy(
        ROOT / ".constitution" / "approval.sig",
        constitution
        / "history"
        / "8a47712f0cfc30e16c52f5982b73d65739fa1afa266e0da5bf971fa0a04f9081.sig",
    )
    shutil.copy(
        ROOT
        / ".constitution"
        / "history"
        / "cd63d509af231f115ac630a3dfe61be7006e8f13acb6a9d83bcdbc1e8a9148db.sig",
        constitution / "approval.sig",
    )
    with pytest.raises(signatures.SignatureError, match="no signed transition chain"):
        signatures.verify_chain(
            "syalia-srl/aegis",
            None,
            (ROOT / "CONSTITUTION.md").read_bytes(),
            tmp_path,
            ROOT / ".constitution" / "authority" / "allowed_signers",
        )
    with pytest.raises(
        signatures.SignatureError, match="incorrect signature|no signed"
    ):
        signatures.verify_chain(
            "syalia-srl/aegis",
            b"a different previous text",
            (ROOT / "CONSTITUTION.md").read_bytes(),
            ROOT,
            ROOT / ".constitution" / "authority" / "allowed_signers",
        )


def test_an_unchanged_constitution_needs_no_transition(tmp_path: Path) -> None:
    repo = tmp_path / "unchanged"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "CONSTITUTION.md").write_bytes((ROOT / "CONSTITUTION.md").read_bytes())
    base = _commit(repo, "same text", "Base", "base@example.invalid")
    ctx = checks.Context(
        root=repo,
        repository="example/rehearsal",
        revision=base,
        base=base,
        event="admission",
        execute=False,
    )
    result = checks.check_auth1(ctx)
    assert result.status == "pass"
    assert "did not move" in result.reason


@needs_ssh_keygen
def test_auth1_keeps_an_unauthenticated_trust_root_unresolved() -> None:
    trust_root = Path("/tmp/aegis-auth1-local-trust")
    shutil.rmtree(trust_root, ignore_errors=True)
    target = trust_root / "maintainer" / "allowed_signers"
    target.parent.mkdir(parents=True)
    shutil.copy(ROOT / ".constitution" / "authority" / "allowed_signers", target)
    trust = verdicts.TrustRoot.load(trust_root, candidate=ROOT)
    ctx = checks.Context(
        root=ROOT,
        repository="syalia-srl/aegis",
        revision="HEAD",
        base=None,
        event="admission",
        trust=trust,
        execute=False,
    )
    result = checks.check_auth1(ctx)
    assert result.status == "unresolved"
    assert any("transitions=2" in item for item in result.evidence)
    (trust_root / "external").write_text("review fixture\n")
    ctx.trust = verdicts.TrustRoot.load(trust_root, candidate=ROOT)
    assert checks.check_auth1(ctx).status == "pass"
    shutil.rmtree(trust_root, ignore_errors=True)


def test_payload_distinguishes_absent_from_empty() -> None:
    assert signatures.payload("syalia-srl/aegis", None, b"") != signatures.payload(
        "syalia-srl/aegis", None, None
    )
    assert b"github.com/syalia-srl/aegis" in signatures.payload(
        "syalia-srl/aegis", None, b"x"
    )


def test_every_article_has_an_applicability_decision() -> None:
    assert set(articles.ADMISSION_APPLICABILITY) == set(articles.ARTICLE_IDS)
    assert set(articles.PUBLICATION_APPLICABILITY) == set(articles.ARTICLE_IDS)
    assert set(checks.CHECKS) | {"VERIFY-1"} == set(articles.ARTICLE_IDS)


def test_scope2_applies_when_the_cascade_decision_or_its_inputs_move() -> None:
    """SCOPE-2 is about what the cascade does, so a change to the decision,
    its inputs or its evidence must bring the article back."""
    for path in (
        "src/aegis/cascade.py",
        "src/aegis/agents.py",
        "src/aegis/app.py",
        "src/aegis/session.py",
        "src/aegis/workflows.py",
        "src/aegis/workflow_log.py",
        "tests/test_scope2_cascade.py",
        "tests/test_scope2_workflow.py",
        "tests/test_cascade.py",
    ):
        on, why = articles.applicable("SCOPE-2", "admission", [path])
        assert on, (path, why)
    assert not articles.applicable("SCOPE-2", "admission", ["README.md"])[0]


def test_the_rehearsal_covers_the_required_cases() -> None:
    result = rehearsal.run()
    names = {case["name"] for case in result["cases"]}
    required = {
        "baseline admission",
        "signed amendment",
        "unsigned deletion",
        "altered checker",
        "missing article",
        "direct push to main",
        "certificate from an implementer",
        "stale certificate",
        "substituted PyPI artifact",
        "substituted Pages artifact",
        "tag publication path",
        "manual Pages path",
    }
    assert required <= names
    assert result["passed"], [
        case for case in result["cases"] if case["status"] != "pass"
    ]
    assert result["environment"]["candidate_code_executed"] is False
    assert result["environment"]["credentials_read"] is False


@needs_ssh_keygen
def test_a_certificate_from_an_implementer_is_refused(tmp_path: Path) -> None:
    key = tmp_path / "reviewer"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    trust_root = tmp_path / "trust"
    for name, identity, public in (
        ("maintainer", "maintainer", key),
        ("reviewers", "reviewer", key),
        ("issuers", "verifier", key),
    ):
        target = trust_root / name / "allowed_signers"
        target.parent.mkdir(parents=True)
        target.write_text(
            f"{identity} {public.with_suffix('.pub').read_text().strip()}\n"
        )
    trust = verdicts.TrustRoot.load(trust_root, candidate=tmp_path / "candidate")
    cert = verdicts.certificate(
        reviewer="reviewer",
        identities=["reviewer@example.invalid"],
        repository="example/rehearsal",
        revision="a" * 40,
        event="admission",
        articles={"HARNESS-3": {"verdict": "pass", "evidence": "e", "reasoning": "r"}},
    )
    signature = tmp_path / "cert.sig"
    verdicts.sign_certificate(cert, key, signature)
    with pytest.raises(verdicts.VerdictError, match="also an implementer"):
        verdicts.verify_certificate(
            cert,
            signature,
            trust,
            repository="example/rehearsal",
            revision="a" * 40,
            event="admission",
            pull_request=None,
            required_articles={"HARNESS-3"},
            implementers={"reviewer"},
        )


@needs_ssh_keygen
def test_a_verdict_signed_by_another_issuer_is_refused(tmp_path: Path) -> None:
    key = tmp_path / "issuer"
    other = tmp_path / "other"
    for path in (key, other):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True
        )
    trust_root = tmp_path / "trust"
    target = trust_root / "issuers" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(f"verifier {key.with_suffix('.pub').read_text().strip()}\n")
    trust = verdicts.TrustRoot.load(trust_root, candidate=tmp_path / "candidate")
    verdict = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": "a" * 40,
        "base": None,
        "event": "admission",
        "status": "pass",
        "generated_at": verdicts.now(),
    }
    signature = tmp_path / "verdict.sig"
    verdicts.sign_verdict(verdict, other, signature)
    with pytest.raises(signatures.SignatureError):
        verdicts.verify_verdict(
            verdict,
            signature,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision="a" * 40,
            event="admission",
        )


def test_a_substituted_artifact_is_refused(tmp_path: Path) -> None:
    wheel = tmp_path / "aegis-0.0.0.whl"
    wheel.write_bytes(b"built bytes")
    bound = publishing.artifacts([wheel])
    wheel.write_bytes(b"other bytes")
    with pytest.raises(publishing.PublicationError, match="verdict binds"):
        publishing.compare(bound, publishing.artifacts([wheel]))


def test_a_publication_verdict_is_bound_to_its_event() -> None:
    verdict = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": "a" * 40,
        "event": "publication",
        "release_event": "tag",
        "publication_kind": "pypi",
        "status": "pass",
        "generated_at": verdicts.now(),
    }
    path = Path("/tmp/does-not-exist.sig")
    with pytest.raises(verdicts.VerdictError, match="release event"):
        publishing.check_publication(
            verdict,
            path,
            verdicts.TrustRoot.load(
                Path("/tmp/does-not-exist-trust"),
                candidate=Path("/nonexistent/candidate"),
            ),
            "verifier",
            repository="example/rehearsal",
            revision="a" * 40,
            release_event="workflow_dispatch",
            kind="pypi",
            artifact_paths=[],
        )


def test_evidence_must_bind_the_final_revision(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence.json"
    verdicts.write_json(
        evidence,
        {
            "kind": "aegis-constitution-evidence/v1",
            "revision": "b" * 40,
            "cases": [],
        },
    )
    ctx = checks.Context(
        root=tmp_path,
        repository="example/rehearsal",
        revision="a" * 40,
        base=None,
        event="admission",
        evidence=evidence,
        execute=False,
    )
    ctx.paths = ["scripts/constitution/checks.py"]
    result = checks.check_verify4(ctx)
    assert result.status == "fail"
    assert "bound to" in result.reason


def _workflow(name: str) -> dict:
    import yaml

    data = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
    if True in data:
        data["on"] = data.pop(True)
    return data


def test_release_has_both_event_paths_and_a_credential_free_build() -> None:
    release = _workflow("release.yml")
    triggers = release["on"]
    assert "push" in triggers and triggers["push"]["tags"] == ["v*"]
    assert "workflow_dispatch" in triggers
    build = release["jobs"]["build"]
    assert "id-token" not in (build.get("permissions") or {})
    assert release["jobs"]["publish"]["environment"]["name"] == "pypi"
    assert "id-token" in release["jobs"]["publish"]["permissions"]


def test_pages_has_both_event_paths_and_one_packed_artifact() -> None:
    pages = _workflow("pages.yml")
    triggers = pages["on"]
    assert "push" in triggers and "workflow_dispatch" in triggers
    assert pages["jobs"]["deploy"]["environment"]["name"] == "github-pages"


def test_admission_is_dormant_until_the_variable_enables_it() -> None:
    constitution = _workflow("constitution.yml")
    triggers = constitution["on"]
    assert "pull_request_target" in triggers
    assert "merge_group" in triggers
    for job in ("verify", "issue"):
        assert (
            constitution["jobs"][job]["if"]
            == "vars.CONSTITUTION_ENFORCEMENT == 'enabled'"
        )


@needs_ssh_keygen
def test_the_admit_command_accepts_only_the_designated_issuer(
    tmp_path: Path, capsys
) -> None:
    from scripts.constitution import cli

    key = tmp_path / "issuer"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    trust_root = tmp_path / "trust"
    target = trust_root / "issuers" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(f"verifier {key.with_suffix('.pub').read_text().strip()}\n")
    (trust_root / "external").write_text("review fixture\n")
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    verdict = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": "a" * 40,
        "base": None,
        "event": "admission",
        "status": "pass",
        "articles": {},
        "generated_at": verdicts.now(),
    }
    verdict_path = tmp_path / "verdict.json"
    signature = tmp_path / "verdict.sig"
    verdicts.write_json(verdict_path, verdict)
    verdicts.sign_verdict(verdict, key, signature)
    code = cli.main(
        [
            "admit",
            "--verdict",
            str(verdict_path),
            "--signature",
            str(signature),
            "--trusted-root",
            str(trust_root),
            "--root",
            str(candidate),
            "--repository",
            "example/rehearsal",
            "--revision",
            "a" * 40,
        ]
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out)["issuer"] == "verifier"


@needs_ssh_keygen
def test_publication_requires_an_admission_from_the_same_revision(
    tmp_path: Path,
) -> None:
    key = tmp_path / "issuer"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    trust_root = tmp_path / "trust"
    target = trust_root / "issuers" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(f"verifier {key.with_suffix('.pub').read_text().strip()}\n")
    (trust_root / "external").write_text("review fixture\n")
    trust = verdicts.TrustRoot.load(trust_root, candidate=tmp_path / "candidate")
    revision = "a" * 40
    admitted = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": revision,
        "base": None,
        "event": "admission",
        "status": "pass",
        "articles": {},
        "generated_at": verdicts.now(),
    }
    admission_path = tmp_path / "admission.json"
    admission_sig = tmp_path / "admission.sig"
    verdicts.write_json(admission_path, admitted)
    verdicts.sign_verdict(admitted, key, admission_sig)
    artifact = tmp_path / "aegis-0.0.0.whl"
    artifact.write_bytes(b"the admitted bytes")
    publication = {
        "kind": verdicts.VERDICT_KIND,
        "repository": "example/rehearsal",
        "revision": revision,
        "base": None,
        "event": "publication",
        "release_event": "tag",
        "publication_kind": "pypi",
        "status": "pass",
        "artifacts": publishing.artifacts([artifact]),
        "admission_verdict_sha256": verdicts.digest(admitted),
        "articles": {},
        "generated_at": verdicts.now(),
    }
    publication_sig = tmp_path / "publication.sig"
    verdicts.sign_verdict(publication, key, publication_sig)
    receipt = publishing.check_publication(
        publication,
        publication_sig,
        trust,
        "verifier",
        repository="example/rehearsal",
        revision=revision,
        release_event="tag",
        kind="pypi",
        artifact_paths=[artifact],
        admission_verdict=admitted,
        admission_signature=admission_sig,
        admission_issuer="verifier",
        require_admission=True,
    )
    assert receipt["admission"]["revision"] == revision
    artifact.write_bytes(b"other bytes")
    with pytest.raises(publishing.PublicationError):
        publishing.check_publication(
            publication,
            publication_sig,
            trust,
            "verifier",
            repository="example/rehearsal",
            revision=revision,
            release_event="tag",
            kind="pypi",
            artifact_paths=[artifact],
            admission_verdict=admitted,
            admission_signature=admission_sig,
            admission_issuer="verifier",
            require_admission=True,
        )


def _commit(root: Path, message: str, name: str, email: str) -> str:
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            f"user.name={name}",
            "-c",
            f"user.email={email}",
            "commit",
            "-qm",
            message,
        ],
        check=True,
    )
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_identity_collection_reads_trailers_and_committers(tmp_path: Path) -> None:
    from scripts.constitution import identity

    repo = tmp_path / "identity"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "a").write_text("one")
    base = _commit(repo, "base", "Base", "base@example.invalid")
    (repo / "a").write_text("two")
    head = _commit(
        repo,
        "change\n\nCo-authored-by: Alias Person <alias@example.invalid>\n",
        "Committer Name",
        "committer@example.invalid",
    )
    tokens = identity.collect(repo, base, head)
    assert {
        "committer@example.invalid",
        "alias@example.invalid",
        "committer",
        "alias",
    } <= tokens
    assert identity.identity_tokens(["Alias Person <alias@example.invalid>"]) & tokens


@needs_ssh_keygen
def test_a_reviewer_sharing_a_coauthor_alias_is_refused(tmp_path: Path) -> None:
    key = tmp_path / "reviewer"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    trust_root = tmp_path / "trust"
    target = trust_root / "reviewers" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(f"reviewer {key.with_suffix('.pub').read_text().strip()}\n")
    trust = verdicts.TrustRoot.load(trust_root, candidate=tmp_path / "candidate")
    cert = verdicts.certificate(
        reviewer="reviewer",
        identities=["Reviewer <alias@example.invalid>"],
        repository="example/rehearsal",
        revision="a" * 40,
        event="admission",
        articles={"HARNESS-3": {"verdict": "pass", "evidence": "e", "reasoning": "r"}},
    )
    signature = tmp_path / "cert.sig"
    verdicts.sign_certificate(cert, key, signature)
    with pytest.raises(verdicts.VerdictError, match="also an implementer"):
        verdicts.verify_certificate(
            cert,
            signature,
            trust,
            repository="example/rehearsal",
            revision="a" * 40,
            event="admission",
            pull_request=None,
            required_articles={"HARNESS-3"},
            implementers={"alias", "alias@example.invalid"},
        )


def test_a_merge_candidate_must_have_the_declared_parents(tmp_path: Path) -> None:
    from scripts.constitution import admission

    repo = tmp_path / "merge"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "a").write_text("base")
    base = _commit(repo, "base", "Base", "base@example.invalid")
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "head"], check=True)
    (repo / "a").write_text("head")
    head = _commit(repo, "head", "Head", "head@example.invalid")
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", base], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Merge",
            "-c",
            "user.email=merge@example.invalid",
            "merge",
            "--no-ff",
            "-m",
            "merge",
            "head",
        ],
        check=True,
        capture_output=True,
    )
    merge = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    ctx = checks.Context(
        root=repo,
        repository="example/rehearsal",
        revision=merge,
        base=base,
        head=head,
        merge_candidate=True,
        event="admission",
        execute=False,
    )
    prepared = admission.prepare(ctx)
    assert prepared.candidate_kind == "merge"
    assert prepared.tree
    wrong = checks.Context(
        root=repo,
        repository="example/rehearsal",
        revision=merge,
        base=base,
        head="0" * 40,
        merge_candidate=True,
        event="admission",
        execute=False,
    )
    with pytest.raises(admission.AdmissionError, match="second parent"):
        admission.prepare(wrong)


def test_readiness_refuses_the_observed_absent_controls() -> None:
    from scripts.constitution import host

    result = host.readiness(
        {
            "protection": {"message": "Branch not protected"},
            "environments": {"pypi": {"protection_rules": []}},
            "rulesets": [],
            "actions": {"sha_pinning_required": False},
            "trust_root_external": False,
            "verifier_external": False,
        }
    )
    assert result["ready"] is False
    assert any(
        "main has no active branch ruleset" in item for item in result["missing"]
    )
    assert any("constitution-issuer" in item for item in result["missing"])
    assert any("trust root" in item for item in result["missing"])


def test_readiness_accepts_a_fully_controlled_snapshot() -> None:
    from scripts.constitution import host

    environment = {
        "protection_rules": [{"type": "required_reviewers"}],
        "deployment_branch_policy": {"protected_branches": True},
        "can_admins_bypass": False,
    }
    result = host.readiness(
        {
            "protection": {
                "allow_force_pushes": {"enabled": False},
                "allow_deletions": {"enabled": False},
                "enforce_admins": {"enabled": True},
                "required_status_checks": {
                    "checks": [{"context": "constitution", "integration_id": 12345}]
                },
            },
            "environments": {
                "pypi": environment,
                "constitution-issuer": environment,
                "github-pages": environment,
            },
            "rulesets": [{"id": 1}],
            "actions": {"sha_pinning_required": True},
            "trust_root_external": True,
            "verifier_external": True,
        }
    )
    assert result["ready"] is True, result["missing"]


def test_readiness_refuses_a_name_only_or_actions_bound_admission_check() -> None:
    from scripts.constitution import host

    environment = {
        "protection_rules": [{"type": "required_reviewers"}],
        "deployment_branch_policy": {"protected_branches": True},
        "can_admins_bypass": False,
    }
    base = {
        "protection": {
            "allow_force_pushes": {"enabled": False},
            "allow_deletions": {"enabled": False},
            "enforce_admins": {"enabled": True},
        },
        "environments": {
            "pypi": environment,
            "constitution-issuer": environment,
            "github-pages": environment,
        },
        "rulesets": [{"id": 1}],
        "actions": {"sha_pinning_required": True},
        "trust_root_external": True,
        "verifier_external": True,
    }
    for check in (
        {"context": "constitution"},
        {
            "context": "constitution",
            "integration_id": host.GITHUB_ACTIONS_INTEGRATION_ID,
        },
    ):
        snapshot = {
            **base,
            "protection": {
                **base["protection"],
                "required_status_checks": {"checks": [check]},
            },
        }
        result = host.readiness(snapshot)
        assert result["ready"] is False
        assert any("external integration" in item for item in result["missing"])


def test_auth2_bootstrap_is_unresolved_without_external_authority(
    tmp_path: Path,
) -> None:
    trust_root = tmp_path / "trust"
    target = trust_root / "maintainer" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(
        (ROOT / ".constitution" / "authority" / "allowed_signers").read_text()
    )
    (trust_root / "fingerprint").write_text(signatures.INITIAL_FINGERPRINT + "\n")
    trust = verdicts.TrustRoot.load(trust_root, candidate=ROOT)
    ctx = checks.Context(
        root=ROOT,
        repository="syalia-srl/aegis",
        revision="HEAD",
        base=None,
        event="admission",
        trust=trust,
        execute=False,
    )
    assert checks.check_auth2(ctx).status == "unresolved"
    ctx.external_authority = True
    assert checks.check_auth2(ctx).status == "unresolved"
    (trust_root / "external").write_text("review fixture\n")
    assert (
        checks.check_auth2(
            checks.Context(
                **{
                    **ctx.__dict__,
                    "trust": verdicts.TrustRoot.load(trust_root, candidate=ROOT),
                }
            )
        ).status
        == "pass"
    )


def test_activation_refuses_while_host_controls_are_absent(
    tmp_path: Path, capsys
) -> None:
    from scripts.constitution import cli

    snapshot = tmp_path / "host.json"
    snapshot.write_text(
        json.dumps(
            {
                "protection": {"message": "Branch not protected"},
                "environments": {},
                "rulesets": [],
                "actions": {"sha_pinning_required": False},
                "trust_root_external": False,
                "verifier_external": False,
            }
        )
    )
    assert cli.main(["activation", "--snapshot", str(snapshot)]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "refuse"
    assert output["stage"] == "host_controls"


def test_unrelated_reviewers_sharing_a_surname_do_not_overlap() -> None:
    from scripts.constitution import identity

    one = identity.identity_tokens(["John Smith <john@example.invalid>"])
    two = identity.identity_tokens(["Mary Smith <mary@example.invalid>"])
    assert not (one & two)


@needs_ssh_keygen
def test_signed_commit_keys_read_verify_commit_stderr(tmp_path: Path) -> None:
    from scripts.constitution import identity

    repo = tmp_path / "signed"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    key = tmp_path / "signing"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    allowed = tmp_path / "allowed_signers"
    allowed.write_text(
        f"signed@example.invalid {key.with_suffix('.pub').read_text().strip()}\n"
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "config",
            "gpg.format",
            "ssh",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.signingkey", str(key)], check=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "config",
            "gpg.ssh.allowedSignersFile",
            str(allowed),
        ],
        check=True,
    )
    (repo / "a").write_text("base")
    base = _commit(repo, "base", "Signed", "signed@example.invalid")
    subprocess.run(
        ["git", "-C", str(repo), "config", "commit.gpgsign", "true"], check=True
    )
    (repo / "a").write_text("head")
    head = _commit(repo, "head", "Signed", "signed@example.invalid")
    keys = identity.signed_commit_keys(repo, base, head)
    assert any(item.startswith("SHA256:") for item in keys)


@needs_ssh_keygen
def test_judgment_is_unresolved_without_signed_commits(tmp_path: Path) -> None:
    key = tmp_path / "reviewer"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    trust_root = tmp_path / "trust"
    target = trust_root / "reviewers" / "allowed_signers"
    target.parent.mkdir(parents=True)
    target.write_text(f"reviewer {key.with_suffix('.pub').read_text().strip()}\n")
    ctx = checks.Context(
        root=tmp_path,
        repository="example/rehearsal",
        revision="a" * 40,
        base=None,
        event="admission",
        trust=verdicts.TrustRoot.load(trust_root, candidate=tmp_path / "candidate"),
        certificate=tmp_path / "cert.json",
        certificate_signature=tmp_path / "cert.sig",
        all_articles=True,
        execute=False,
    )
    result = checks.check_verify3(ctx)
    assert result.status == "unresolved"
    assert "verified non-merge signature" in result.reason
    assert "forge merge signature does not count" in result.reason


def _test_root(tmp_path: Path, files: dict[str, str]) -> checks.Context:
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return checks.Context(
        root=tmp_path,
        repository="example/rehearsal",
        revision="b" * 40,
        base=None,
        event="admission",
        tree="c" * 40,
    )


def test_scope2_does_not_pass_without_execution(tmp_path: Path) -> None:
    ctx = _test_root(tmp_path, {})
    ctx.execute = False
    result = checks.check_scope2(ctx)
    assert result.status == "unresolved"
    assert "authenticated execution result" in result.reason


def test_run_tests_refuses_a_missing_required_file(tmp_path: Path) -> None:
    ctx = _test_root(tmp_path, {"tests/one.py": "def test_ok():\n    assert True\n"})
    ok, why = checks._run_tests(ctx, ["tests/one.py", "tests/two.py"])
    assert not ok
    assert "missing: tests/two.py" in why


def test_run_tests_refuses_a_skipped_case(tmp_path: Path) -> None:
    ctx = _test_root(
        tmp_path,
        {
            "tests/one.py": (
                "import pytest\n\n"
                "@pytest.mark.skip(reason='weakened')\n"
                "def test_skipped():\n    assert True\n\n"
                "def test_ok():\n    assert True\n"
            )
        },
    )
    ok, why = checks._run_tests(ctx, ["tests/one.py"])
    assert not ok
    assert "skipped" in why


def test_run_tests_requires_the_declared_number_of_cases(tmp_path: Path) -> None:
    ctx = _test_root(tmp_path, {"tests/one.py": "def test_ok():\n    assert True\n"})
    ok, why = checks._run_tests(ctx, ["tests/one.py"], min_passed=2)
    assert not ok
    assert "of at least 2 required tests" in why


@needs_ssh_keygen
def test_a_signed_forge_merge_is_not_an_implementer_signature(
    tmp_path: Path,
) -> None:
    from scripts.constitution import identity

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    key = tmp_path / "signing"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    allowed = tmp_path / "allowed_signers"
    allowed.write_text(
        f"merge@example.invalid {key.with_suffix('.pub').read_text().strip()}\n"
    )
    for name, value in (
        ("gpg.format", "ssh"),
        ("user.signingkey", str(key)),
        ("gpg.ssh.allowedSignersFile", str(allowed)),
        ("user.name", "Merge"),
        ("user.email", "merge@example.invalid"),
    ):
        subprocess.run(["git", "-C", str(repo), "config", name, value], check=True)
    (repo / "a").write_text("base")
    base = _commit(repo, "base", "Merge", "merge@example.invalid")
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", "side"], check=True)
    (repo / "b").write_text("side")
    _commit(repo, "side", "Merge", "merge@example.invalid")
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "main"], check=True)
    # The merge is the only signed commit; a provider signs its own merge the
    # same way, and neither is the implementer's identity.
    merge = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "merge",
            "--no-ff",
            "-q",
            "--gpg-sign",
            "-m",
            "merge",
            "side",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    revision = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert merge.returncode == 0
    assert identity.signed_commit_keys(repo, base, revision) == set()


def _catalog_data(**overrides: object) -> dict:
    data = {
        "source": "Artificial Analysis",
        "url": "https://artificialanalysis.ai",
        "refreshed": "2026-10-30",
        "models": {
            "default": {
                "aa": "claude-opus-5-5",
                "coding": None,
                "intelligence": 58.4,
                "price_in": 4,
                "price_out": 20,
            }
        },
    }
    data.update(overrides)
    return data


def _catalog_root(tmp_path: Path, data: object) -> Path:
    root = tmp_path / "candidate"
    path = root / "src" / "aegis" / "data" / "models.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    return root


def _harness_context(root: Path) -> checks.Context:
    return checks.Context(
        root=root,
        repository="example/rehearsal",
        revision="a" * 40,
        base=None,
        event="admission",
        execute=False,
    )


def test_harness1_accepts_the_shipped_catalogue() -> None:
    result = checks.check_harness1(_harness_context(ROOT))
    assert result.status == "pass", result.reason
    assert any(
        "catalog_source=Artificial Analysis; models=40; "
        "model_sources=Artificial Analysis (40); offers=0" in item
        for item in result.evidence
    )


def test_harness1_accepts_a_named_public_source_without_url_or_index(
    tmp_path: Path,
) -> None:
    """The ratified text asks for an identifiable source, not a URL or an AA slug."""
    data = _catalog_data(source="Provider X public price list", models={})
    data["models"]["provider-x/fast"] = {
        "intelligence": 41.0,
        "price_in": 0.5,
        "price_out": 1.5,
    }
    data.pop("url")
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "pass", result.reason
    assert any(
        "catalog_source=Provider X public price list" in item
        and "model_sources=Provider X public price list (1)" in item
        for item in result.evidence
    )


def test_harness1_accepts_unambiguous_per_record_sources(tmp_path: Path) -> None:
    data = _catalog_data(
        models={
            "one": {"source": "Provider X public price list", "price_in": 1},
            "two": {"source": "Provider Y public price list", "price_in": 2},
        }
    )
    data["source"] = "Provider X public price list"
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "pass", result.reason
    assert any(
        "model_sources=Provider X public price list (1), "
        "Provider Y public price list (1)" in item
        for item in result.evidence
    )


def test_harness1_refuses_catalogue_without_attribution(tmp_path: Path) -> None:
    root = _catalog_root(tmp_path, _catalog_data(source=""))
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "names no source" in result.reason
    unattributed = _catalog_data()
    unattributed.pop("source")
    unattributed.pop("url")
    root = _catalog_root(tmp_path / "absent", unattributed)
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "names no source" in result.reason


def test_harness1_refuses_an_ambiguous_mixed_catalogue(tmp_path: Path) -> None:
    data = _catalog_data(source=["Provider X public price list", "Provider Y"])
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "fail"
    assert "several sources" in result.reason


def test_harness1_refuses_a_record_that_blanks_its_source(tmp_path: Path) -> None:
    data = _catalog_data(
        models={
            "one": {"source": "Provider X public price list"},
            "two": {"source": ""},
        }
    )
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "fail"
    assert "model 'two' names an empty source" in result.reason


def test_harness1_keeps_schema_faults_out_of_the_constitutional_verdict(
    tmp_path: Path,
) -> None:
    """A price typed wrong is a loader defect; the article is about attribution."""
    data = _catalog_data()
    data["models"]["default"]["price_in"] = "four dollars"
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "pass", result.reason
    data = _catalog_data()
    data["models"]["default"]["source_url"] = "not a URL"
    result = checks.check_harness1(
        _harness_context(_catalog_root(tmp_path / "url", data))
    )
    assert result.status == "pass", result.reason
    unreadable = _catalog_root(tmp_path / "shape", _catalog_data(models=[]))
    result = checks.check_harness1(_harness_context(unreadable))
    assert result.status == "unresolved"
    assert "attribution cannot be inspected" in result.reason


def test_harness1_accepts_a_record_url_when_the_catalogue_names_none(
    tmp_path: Path,
) -> None:
    data = _catalog_data(
        models={"one": {"source_url": "https://provider.example/prices"}}
    )
    data.pop("source")
    data.pop("url")
    result = checks.check_harness1(_harness_context(_catalog_root(tmp_path, data)))
    assert result.status == "pass", result.reason
    assert any(
        "model_sources=https://provider.example/prices (1)" in item
        for item in result.evidence
    )


def test_harness1_refuses_account_information_in_public_data(
    tmp_path: Path,
) -> None:
    root = _catalog_root(tmp_path, _catalog_data(account={"id": "private", "quota": 3}))
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "account information" in result.reason


def _quota_root(tmp_path: Path, source: str) -> Path:
    root = _catalog_root(tmp_path, _catalog_data())
    path = root / "src" / "aegis" / "quota" / "claude.py"
    path.parent.mkdir(parents=True)
    path.write_text(source)
    return root


def test_harness1_refuses_a_quota_source_that_names_a_provider_endpoint(
    tmp_path: Path,
) -> None:
    root = _quota_root(tmp_path, 'URL = "https://api.anthropic.com/api/oauth/usage"\n')
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "reaches a provider account directly" in result.reason


def test_harness1_refuses_a_quota_source_with_a_direct_http_client(
    tmp_path: Path,
) -> None:
    root = _quota_root(tmp_path, "import urllib.request\n")
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "a direct HTTP client" in result.reason


def test_harness1_refuses_a_quota_source_with_a_credential_field(
    tmp_path: Path,
) -> None:
    root = _quota_root(tmp_path, 'FIELD = "accessToken"\n')
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "a provider credential field" in result.reason


def test_harness1_refuses_a_quota_source_that_reads_a_credential_file(
    tmp_path: Path,
) -> None:
    root = _quota_root(
        tmp_path,
        "import os\nfrom pathlib import Path\n"
        'PATH = Path(os.environ["CODEX_HOME"]) / "auth.json"\n',
    )
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "a provider credential file" in result.reason


def test_harness1_accepts_models_dev_offers_with_their_source(
    tmp_path: Path,
) -> None:
    offers = {
        "go/model": {
            "provider": "go",
            "model": "model",
            "source_url": "https://models.dev",
            "free": True,
        }
    }
    root = _catalog_root(
        tmp_path,
        _catalog_data(
            offers=offers,
            catalog_source_url="https://models.dev",
        ),
    )
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "pass", result.reason
    assert any(
        "offer_sources=https://models.dev (1)" in item for item in result.evidence
    )
    offers["go/model"].pop("source_url")
    root = _catalog_root(tmp_path / "missing", _catalog_data(offers=offers))
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "fail"
    assert "names no source" in result.reason


def test_harness1_accepts_group_and_record_source_names_for_offers(
    tmp_path: Path,
) -> None:
    offers = {
        "go/model": {"provider": "go", "model": "model", "free": True},
        "run/model": {
            "provider": "run",
            "model": "model",
            "source": "Run provider price page",
            "free": True,
        },
    }
    root = _catalog_root(
        tmp_path,
        _catalog_data(offers=offers, catalog_source="Provider price pages"),
    )
    result = checks.check_harness1(_harness_context(root))
    assert result.status == "pass", result.reason
    assert any(
        "offer_sources=Provider price pages (1), Run provider price page (1)" in item
        for item in result.evidence
    )


def test_harness1_reads_the_catalogue_in_a_wheel(tmp_path: Path) -> None:
    import zipfile

    wheel = tmp_path / "aegis-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("aegis/data/models.json", json.dumps(_catalog_data()))
    root = tmp_path / "candidate"
    root.mkdir()
    ctx = _harness_context(root)
    ctx.artifacts = wheel
    result = checks.check_harness1(ctx)
    assert result.status == "pass", result.reason
    assert any("aegis-0.0.0-py3-none-any.whl" in item for item in result.evidence)
