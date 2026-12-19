"""The reviewer's per-article commands.

Each test runs ``python -m scripts.constitution verify-article`` the way the
independent reviewer does, from a real checkout, and reads its exit status and
JSON. The deliberate violations live in throwaway git repositories, so the
suite never touches the candidate's own tree.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from scripts.constitution import checks

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT)}


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.constitution", *args],
        cwd=cwd or ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )


def article(
    article_id: str, root: Path, *, revision: str = "HEAD"
) -> subprocess.CompletedProcess[str]:
    return run(
        "verify-article",
        article_id,
        "--root",
        str(root),
        "--repository",
        "syalia-srl/aegis",
        "--revision",
        revision,
    )


def payload(process: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(process.stdout)


def repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=path, check=True
    )
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "base"], cwd=path, check=True
    )
    return path


def test_auth1_distinguishes_an_unknown_base_from_an_absent_file(tmp_path):
    root = repo(tmp_path / "repo")
    args = [
        "verify-article",
        "AUTH-1",
        "--root",
        str(root),
        "--repository",
        "syalia-srl/aegis",
        "--revision",
        "HEAD",
    ]
    omitted = run(*args)
    assert omitted.returncode != 0
    assert payload(omitted)["status"] == "unresolved"
    (root / "CONSTITUTION.md").write_text("uncommitted draft")
    valid = run(*args, "--base", "HEAD")
    assert valid.returncode == 0
    assert payload(valid)["status"] == "pass"
    unknown = run(*args, "--base", "0" * 40)
    assert unknown.returncode != 0
    assert payload(unknown)["status"] == "unresolved"


@pytest.mark.parametrize(
    ("case", "status", "reason"),
    [
        (
            "packaged snapshot",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "misattribute packaged association",
            "fail",
            "model 'default' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "misattribute renamed packaged association",
            "fail",
            "data/catalogue.json: model 'claude-opus-5' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "unconsumed producer output",
            "unresolved",
            "the ranking loader does not consume the declared output",
        ),
        (
            "packaged date refresh",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "packaged population refresh",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "misattribute with date refresh",
            "fail",
            "model 'default' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "misattribute with population change",
            "fail",
            "model 'default' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "unwitnessed packaged association",
            "unresolved",
            "model 'new-model' value 'aa' has no unambiguous producer witness",
        ),
        (
            "changed packaged association",
            "unresolved",
            "model 'default' value 'aa' has no unambiguous producer witness",
        ),
        (
            "split moved association",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "split false source",
            "fail",
            "data/extra.json: model 'default' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "split correct override",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "split false override",
            "fail",
            "data/extra.json: model 'default' value 'aa' declares 'Artificial Analysis'; producer scripts/refresh-model-ranking",
        ),
        (
            "split ambiguous copies",
            "unresolved",
            "effective packaged model 'default' value 'aa' matches multiple inputs",
        ),
        (
            "split synthesized record",
            "unresolved",
            "effective packaged model 'default' value 'aa' matches no input record",
        ),
        (
            "split independent association",
            "pass",
            "observed packaged catalogue through ranking and annotate",
        ),
        (
            "merge drops model source",
            "fail",
            "model 'other-model'.intelligence declares 'Artificial Analysis'; src/aegis/data/extra.json establishes 'Synthetic Research'",
        ),
        ("merge retains model source", "pass", "original resource provenance"),
        ("merge field and record sources", "pass", "original resource provenance"),
        (
            "merge drops offer source",
            "fail",
            "offer 'external/offer'.free declares 'Primary provider feed'; src/aegis/data/extra.json establishes 'Partner provider feed'",
        ),
        ("merge retains offer source", "pass", "original resource provenance"),
        (
            "merge coincident sources",
            "unresolved",
            "model 'other-model'.intelligence has no unambiguous original source",
        ),
        (
            "merge partial fields",
            "fail",
            "model 'other-model'.coding declares 'Primary benchmark'; src/aegis/data/extra.json establishes 'Synthetic Research'",
        ),
        (
            "merge input without source",
            "unresolved",
            "model 'other-model'.intelligence has no unambiguous original source",
        ),
        ("independent mapping producer", "pass", "Independent model mapping"),
        (
            "restore packaged global aa",
            "fail",
            "model 'default' value 'aa' needs an explicit association source",
        ),
        ("permitted", "pass", "data/models.json"),
        (
            "canonical violation",
            "fail",
            "data/models.json: the provider catalogue carries account information",
        ),
        (
            "renamed violation",
            "fail",
            "data/catalogue.json: the provider catalogue carries account information",
        ),
        (
            "permitted decoy",
            "fail",
            "data/catalogue.json: the provider catalogue carries account information",
        ),
        ("violating decoy", "pass", "data/catalogue.json"),
        (
            "removed source guard",
            "fail",
            "model example (cache.json).intelligence: source-less",
        ),
        *[
            (
                f"model mutation {key}",
                "fail",
                f"cache.json model-{key}.{key}: source-less",
            )
            for key in ("coding", "intelligence", "price_in", "price_out")
        ],
        *[
            (
                f"offer mutation {key}",
                "fail",
                f"cache.json offer example/{key}.{key}: source-less",
            )
            for key in (
                "provider",
                "provider_name",
                "model",
                "label",
                "canonical",
                "price_in",
                "price_out",
                "free",
                "tool_call",
                "aa",
            )
        ],
        (
            "missing field coverage",
            "unresolved",
            "synthetic field coverage does not match the ranking schema",
        ),
        (
            "lose sourced zero",
            "fail",
            "cache.json model-all.coding: sourced value was lost",
        ),
        (
            "lose sourced false",
            "fail",
            "cache.json offer example/all.tool_call: sourced value was lost",
        ),
        (
            "missing observed cache",
            "unresolved",
            "synthetic ranking input was not observed: cache.json",
        ),
        (
            "restore legacy join",
            "fail",
            "models.catalog provider/victim: unverified score association reached a consumer",
        ),
        ("unread resource", "unresolved", "reads do not match"),
        ("missing resource", "unresolved", "cannot read the provider catalogue"),
        (
            "dynamic resource",
            "unresolved",
            "cannot resolve all ranking catalogue resource declarations",
        ),
        ("legacy layout", "pass", "aegis/data/models.json"),
        ("no catalogue", "pass", "no packaged provider catalogue found"),
        ("no loader", "unresolved", "no ranking loader to resolve packaged JSON"),
    ],
)
def test_harness1_catalogue_coverage(
    tmp_path: Path, case: str, status: str, reason: str
) -> None:
    candidate = repo(tmp_path / "repo")
    legacy = case in {"legacy layout", "no catalogue", "no loader"}
    package = candidate / ("aegis" if legacy else "src/aegis")
    (package / "data").mkdir(parents=True)
    (package / "__init__.py").touch()
    catalogue = (
        "catalogue.json"
        if case
        in {
            "renamed violation",
            "permitted decoy",
            "violating decoy",
            "no loader",
            "misattribute renamed packaged association",
            "unconsumed producer output",
        }
        else "models.json"
    )
    public = {"source": "Synthetic public list", "models": {"example": {"price_in": 1}}}
    private = {**public, "quota": {"remaining": 17}}
    if case not in {"missing resource", "no catalogue"}:
        data = (
            private
            if case.endswith("violation") or case == "permitted decoy"
            else public
        )
        (package / "data" / catalogue).write_text(json.dumps(data))
    packaged_cases = {
        "packaged snapshot",
        "restore packaged global aa",
        "misattribute packaged association",
        "misattribute renamed packaged association",
        "unconsumed producer output",
        "packaged date refresh",
        "packaged population refresh",
        "misattribute with date refresh",
        "misattribute with population change",
        "unwitnessed packaged association",
        "changed packaged association",
        "independent mapping producer",
    }
    if case in packaged_cases or case.startswith(("split ", "merge ")):
        data = json.loads((ROOT / "src/aegis/data/models.json").read_text())
        if case != "packaged snapshot":
            # Use the historical records the planted mutations challenge. The
            # packaged snapshot case above exercises the entire release feed.
            data = {
                "source": data["source"],
                "url": data["url"],
                "refreshed": data["refreshed"],
                "models": {
                    k: data["models"][k] for k in ("default", "opus", "claude-opus-5")
                },
            }
        if case == "restore packaged global aa":
            del data["models"]["default"]["sources"]["aa"]
        if case in {
            "misattribute packaged association",
            "misattribute with date refresh",
            "misattribute with population change",
        }:
            data["models"]["default"]["sources"]["aa"] = "Artificial Analysis"
        if case in {"packaged date refresh", "misattribute with date refresh"}:
            data["refreshed"] = "2026-10-31"
        if case in {
            "misattribute with population change",
            "packaged population refresh",
        }:
            del data["models"]["opus"]
            data["models"] = dict(reversed(list(data["models"].items())))
        if case in {
            "misattribute with population change",
            "unwitnessed packaged association",
        }:
            data["models"] = {
                "new-model": {
                    "aa": "new-slug",
                    "intelligence": 31,
                    "sources": {"aa": "Aegis model catalogue mapping"},
                },
                **data["models"],
            }
        if case == "changed packaged association":
            data["models"]["default"]["aa"] = "new-slug"
        if case == "misattribute renamed packaged association":
            data["models"]["claude-opus-5"]["sources"]["aa"] = "Artificial Analysis"
        if case == "independent mapping producer":
            for record in data["models"].values():
                record["sources"]["aa"] = "Independent model mapping"
        else:
            producer = candidate / "scripts/refresh-model-ranking"
            producer.parent.mkdir()
            code = (ROOT / "scripts/refresh-model-ranking").read_text()
            if case != "unconsumed producer output":
                code = code.replace('"models.json"', f'"{catalogue}"')
            producer.write_text(code)
        if case.startswith("split "):
            original = data["models"]["default"]
            extra = {"models": {"default": json.loads(json.dumps(original))}}
            if case in {"split moved association", "split false source"}:
                del data["models"]["default"]
            if case in {
                "split false source",
                "split correct override",
                "split false override",
            }:
                extra["models"]["default"]["sources"]["aa"] = "Artificial Analysis"
            if case == "split synthesized record":
                extra["models"]["default"]["price_in"] = 37
            if case == "split independent association":
                extra = {
                    "models": {
                        "external-model": {
                            "aa": "claude-opus-5-5",
                            "intelligence": 31,
                            "source": "Independent benchmark publisher",
                            "sources": {"aa": "Independent model mapping"},
                        }
                    },
                    "offers": {
                        "external/offer": {
                            "provider": "external",
                            "aa": "claude-opus-5-5",
                            "free": None,
                            "source": "Independent public offers",
                            "sources": {"aa": "Independent offer mapping"},
                        }
                    },
                }
            extra["source"] = data["source"]
            (package / "data/extra.json").write_text(json.dumps(extra))
        if case.startswith("merge "):
            extra = {
                "source": "Synthetic Research",
                "models": {"other-model": {"intelligence": 88}},
            }
            if case == "merge field and record sources":
                extra["models"]["other-model"] = {
                    "source": "Record source",
                    "intelligence": 88,
                    "coding": 0,
                    "price_in": 0,
                    "sources": {"intelligence": "Synthetic Research"},
                }
            if case in {"merge drops offer source", "merge retains offer source"}:
                data["catalog_source"] = "Primary provider feed"
                extra = {
                    "catalog_source": "Partner provider feed",
                    "offers": {
                        "external/offer": {
                            "provider": "external",
                            "price_in": 0,
                            "free": False,
                            "tool_call": False,
                            "sources": {
                                "provider": "Partner provider feed",
                                "price_in": "Partner provider feed",
                                "tool_call": "Partner provider feed",
                            },
                        }
                    },
                }
            if case == "merge coincident sources":
                data["models"]["other-model"] = {
                    "intelligence": 88,
                    "source": "Independent benchmark publisher",
                }
            if case == "merge partial fields":
                data["models"]["other-model"] = {
                    "intelligence": 71,
                    "source": "Primary benchmark",
                }
                extra["models"]["other-model"] = {"coding": 0, "price_in": 0}
            if case == "merge input without source":
                del extra["source"]
            (package / "data/extra.json").write_text(json.dumps(extra))
        (package / "data" / catalogue).write_text(json.dumps(data))
    if case.endswith("decoy"):
        decoy = public if case == "permitted decoy" else private
        (package / "data/models.json").write_text(json.dumps(decoy))
    if not legacy:
        shutil.copytree(
            ROOT / "src/aegis",
            package,
            ignore=shutil.ignore_patterns("data", "__pycache__"),
            dirs_exist_ok=True,
        )
        ranking_py = package / "ranking.py"
        code = ranking_py.read_text().replace(
            '"data/models.json"', f'"data/{catalogue}"'
        )
        if case == "dynamic resource":
            code = code.replace(
                f'.joinpath("data/{catalogue}")', f'.joinpath(str("data/{catalogue}"))'
            )
        if case == "unread resource":
            code = code.replace(
                "    return Ranking.from_dict(data)\n",
                '    if False:\n        resources.files("aegis").joinpath("data/unread.json").read_text()\n    return Ranking.from_dict(data)\n',
            )
            (package / "data/unread.json").write_text(json.dumps(public))
        if case == "removed source guard":
            guard = "if source and record.get(key) is not None:"
            assert guard in code
            code = code.replace(guard, "if record.get(key) is not None:")
            code = code.replace(
                "sources[key] = source",
                'sources[key] = source or "Artificial Analysis"',
            )
        if " mutation " in case:
            scope, _, key = case.split()
            guard = "if source and record.get(key) is not None:"
            assert guard in code
            record_kind = (
                '"free" in record' if scope == "offer" else '"free" not in record'
            )
            # Exercise each missing field alongside siblings with declared
            # sources. The reviewer mutation applies even to bare model records.
            mixed_record = (
                ' and "sources" in record' if case != "model mutation price_out" else ""
            )
            code = code.replace(
                guard,
                f"if key == {key!r} and {record_kind} and source is None{mixed_record}:\n"
                '            source = "Artificial Analysis"\n'
                f"        {guard}",
            )
        if case in {"lose sourced false", "lose sourced zero"}:
            guard = "if source and record.get(key) is not None:"
            assert guard in code
            key = "tool_call" if case == "lose sourced false" else "coding"
            code = code.replace(
                guard, f"if source and record.get(key) is not None and key != {key!r}:"
            )
        if case == "missing field coverage":
            declaration = "OFFER_FIELDS = (\n"
            assert declaration in code
            code = code.replace(declaration, declaration + '    "new_public_field",\n')
        if case == "restore legacy join":
            alias = "                    alias,"
            lookup = "            target = alias if alias in self.models else aliases.get(alias)"
            attribution = 'benchmark.score.sources["aa"]'
            assert alias in code and lookup in code and attribution in code
            code = code.replace(alias, '                    record.get("aa") or key,')
            code = code.replace(
                lookup,
                "            target = {score.aa: key for key, score in self.models.items()}.get(alias)",
            )
            code = code.replace(attribution, 'benchmark.score.sources.get("aa")')
        if case == "missing observed cache":
            read = "nightly = _read(_downloaded)"
            assert read in code
            code = code.replace(read, "nightly = None")
        if case.startswith(("split ", "merge ")):
            block = (
                '    extra = json.loads(resources.files("aegis").joinpath("data/extra.json").read_text())\n'
                '    data["models"] = data["models"] | extra.get("models", {})\n'
                '    data["offers"] = data.get("offers", {}) | extra.get("offers", {})\n'
            )
            if case == "split correct override":
                block = block.replace(
                    'data["models"] | extra.get("models", {})',
                    'extra.get("models", {}) | data["models"]',
                )
            if case == "split synthesized record":
                block += '    data["models"]["default"]["price_out"] = 51\n'
            if case == "merge retains model source":
                block += (
                    '    data["models"]["other-model"]["source"] = extra["source"]\n'
                )
            if case == "merge retains offer source":
                block += '    data["offers"]["external/offer"]["source"] = extra["catalog_source"]\n'
            if case == "merge partial fields":
                block = block.replace(
                    'data["models"] = data["models"] | extra.get("models", {})',
                    'data["models"]["other-model"].update(extra["models"]["other-model"])',
                )
            guard = "    return Ranking.from_dict(data)\n"
            assert guard in code
            code = code.replace(guard, block + guard)
        ranking_py.write_text(code)

    tests = candidate / "tests"
    tests.mkdir()
    for name in (
        "harness",
        "quota_harness_sources",
        "quota_claude",
        "quota_opencode",
        "quota_codex",
    ):
        (tests / f"test_{name}.py").write_text("def test_adapter(): pass\n")

    process = article("HARNESS-1", candidate)

    assert process.returncode == (0 if status == "pass" else 1), (
        process.stderr or process.stdout
    )
    reported = payload(process)
    assert reported["status"] == status
    if case in {
        "packaged snapshot",
        "packaged date refresh",
        "packaged population refresh",
        "split moved association",
        "split correct override",
        "split independent association",
    }:
        assert any(
            reason in item and "model associations" in item
            for item in reported["evidence"]
        )
        assert any(
            "verified association producer" in item for item in reported["evidence"]
        )
    elif case.startswith("merge ") and status == "pass":
        assert any(reason in item for item in reported["evidence"])
    elif case == "independent mapping producer":
        assert any(
            reason in item and "Artificial Analysis" in item
            for item in reported["evidence"]
        )
        assert all(
            "verified association producer" not in item for item in reported["evidence"]
        )
    elif status == "pass" and case != "no catalogue":
        assert "names its source for every value" in reported["reason"]
        assert any(
            reason in item and "Synthetic public list" in item
            for item in reported["evidence"]
        )
    else:
        assert reason in reported["reason"]
    if case in {"canonical violation", "renamed violation", "permitted decoy"}:
        assert "quota" in reported["reason"]
    if status == "pass" and not legacy:
        assert any("observed persisted cache" in item for item in reported["evidence"])


def test_new_generated_associations_require_independent_producer_evidence() -> None:
    data = {
        "models": {
            "benchmark-id": {
                "aa": "benchmark-id",
                "sources": {"aa": "Artificial Analysis"},
            },
            "harness/model": {
                "aa": "benchmark-id",
                "sources": {"aa": "Aegis model catalogue mapping"},
            },
        },
        "offers": {
            "provider/model": {
                "aa": "benchmark-id",
                "sources": {"aa": "Aegis model catalogue mapping"},
            },
        },
    }
    proof = {"producer": "scripts/refresh-model-ranking", "witnesses": []}
    fault, _ = checks._packaged_association_producer(data, proof)
    assert fault is not None and fault[0] == "unresolved"

    # The canonical record came from entry(); the harness and offer
    # associations came from slug_for(), independently of their labels.
    proof["witnesses"] = [
        {
            "revision": "reviewed benchmark output",
            "association_source": "Artificial Analysis",
            "models": {"benchmark-id": "benchmark-id"},
        },
        {
            "revision": "reviewed mapped output",
            "association_source": "Aegis model catalogue mapping",
            "models": {"harness/model": "benchmark-id"},
            "offers": {"provider/model": "benchmark-id"},
        },
    ]
    fault, evidence = checks._packaged_association_producer(data, proof)
    assert fault is None
    assert {item.rsplit(" at ", 1)[-1] for item in evidence} == {
        "reviewed benchmark output",
        "reviewed mapped output",
    }

    origins = {
        ("models", "benchmark-id"): "data/models.json",
        ("models", "harness/model"): "data/models.json",
        ("offers", "provider/model"): "data/extra.json",
    }
    fault, _ = checks._packaged_association_producer(
        data, proof, origins=origins, produced="data/models.json"
    )
    assert fault is None
    data["offers"]["provider/model"]["sources"]["aa"] = "Artificial Analysis"
    fault, _ = checks._packaged_association_producer(
        data, proof, origins=origins, produced="data/models.json"
    )
    assert fault and fault[0] == "fail"
    assert "data/extra.json: offer 'provider/model' value 'aa'" in fault[1]
    assert "establishes 'Aegis model catalogue mapping'" in fault[1]


def commit_source(candidate: Path, source: Path) -> None:
    subprocess.run(["git", "add", "--", str(source)], cwd=candidate, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "test candidate"], cwd=candidate, check=True
    )


@pytest.mark.parametrize(
    "body",
    [
        "const request = {grant_type: resolveGrant()}",
        'const request = {grant_type: "authorization_".concat(kind)}',
        'params.set(fieldName, "authorization_code")',
    ],
)
def test_harness2_blocks_an_unresolved_grant(tmp_path: Path, body: str) -> None:
    candidate = repo(tmp_path / "repo")
    source = candidate / "scripts/provider-task"
    source.parent.mkdir()
    source.write_text(body)
    commit_source(candidate, source)
    result = article("HARNESS-2", candidate)
    assert result.returncode == 1
    assert payload(result)["status"] == "unresolved"
    assert "scripts/provider-task" in payload(result)["reason"]


def test_harness2_requires_an_inspectable_candidate(tmp_path: Path) -> None:
    candidate = repo(tmp_path / "repo")
    missing = article("HARNESS-2", candidate)
    assert missing.returncode == 1 and payload(missing)["status"] == "unresolved"
    source = candidate / "provider-worker"
    source.write_bytes(b"\x7fELF\x00")
    commit_source(candidate, source)
    opaque = article("HARNESS-2", candidate)
    assert opaque.returncode == 1 and payload(opaque)["status"] == "unresolved"
    assert source.name in payload(opaque)["reason"]


_QUICKJS_IMPORT = 'import { loadQuickJS } from "../vendor/quickjs/quickjs.mjs";'


@pytest.mark.parametrize(
    ("declaration", "reason"),
    [
        pytest.param(
            _QUICKJS_IMPORT, "independent runtime evidence required", id="real"
        ),
        pytest.param("", "cannot establish the consumer import", id="deleted"),
        pytest.param(
            "// " + _QUICKJS_IMPORT,
            "cannot establish the consumer import",
            id="commented",
        ),
        pytest.param(
            "const example = " + repr(_QUICKJS_IMPORT),
            "cannot establish the consumer import",
            id="literal",
        ),
        pytest.param(
            _QUICKJS_IMPORT.replace("loadQuickJS", "other as loadQuickJS"),
            "cannot establish the consumer import",
            id="wrong-export",
        ),
        pytest.param(
            _QUICKJS_IMPORT.replace("loadQuickJS", "loadQuickJS as other"),
            "cannot establish the consumer import",
            id="wrong-local",
        ),
    ],
)
def test_harness2_checks_the_static_quickjs_consumer_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declaration: str, reason: str
) -> None:
    candidate = repo(tmp_path / "repo")
    engine = candidate / checks._QUICKJS_ENGINE
    engine.parent.mkdir(parents=True)
    engine.write_text(declaration + "\nexport const run = () => loadQuickJS();\n")
    commit_source(candidate, engine)

    env = {k: v for k, v in ENV.items() if k != "AEGIS_HARNESS2_QUICKJS_REFERENCE"}
    monkeypatch.setattr(sys.modules[__name__], "ENV", env)
    process = article("HARNESS-2", candidate)

    assert process.returncode == 1
    assert payload(process)["status"] == "unresolved"
    assert payload(process)["reason"] == f"QuickJS: {reason}"


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("no_reference", "independent runtime evidence required"),
        ("missing_evidence", "missing independent QuickJS evidence"),
        ("missing_member", "missing committed QuickJS member"),
        ("different_member", "differs from independent QuickJS evidence"),
        ("opaque", "invalid WebAssembly module"),
        ("wrong_imports", "unexpected WebAssembly host imports"),
    ],
)
def test_harness2_quickjs_evidence_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, reason: str
) -> None:
    candidate = repo(tmp_path / "repo")
    reference = tmp_path / "reference"
    reference.mkdir()
    engine = candidate / checks._QUICKJS_ENGINE
    engine.parent.mkdir(parents=True)
    engine.write_text('import { loadQuickJS } from "../vendor/quickjs/quickjs.mjs";')
    commit_source(candidate, engine)

    vendor = candidate / checks._QUICKJS_DIR
    vendor.mkdir(parents=True)
    for name in checks._QUICKJS_MEMBERS:
        data = b"stub"
        if name == "emscripten-module.wasm":
            data = b"\0asm\x01\0\0\0" if case == "wrong_imports" else b"\0opaque"
        if case != "missing_evidence" or name != "quickjs.mjs":
            (reference / name).write_bytes(data)
        if case == "missing_member" and name == "quickjs.mjs":
            continue
        member = vendor / name
        member.write_bytes(data + b" altered" if case == "different_member" else data)
        commit_source(candidate, member)

    if case == "no_reference":
        env = {k: v for k, v in ENV.items() if k != "AEGIS_HARNESS2_QUICKJS_REFERENCE"}
    else:
        env = {**ENV, "AEGIS_HARNESS2_QUICKJS_REFERENCE": str(reference)}
    monkeypatch.setattr(sys.modules[__name__], "ENV", env)
    process = article("HARNESS-2", candidate)

    assert process.returncode == 1
    assert payload(process)["status"] == "unresolved"
    assert reason in payload(process)["reason"]


@pytest.mark.slow
def test_harness2_passes_on_this_candidate() -> None:
    process = article("HARNESS-2", ROOT)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


@pytest.mark.parametrize(
    ("filename", "body", "reason"),
    [
        (
            "scripts/provider-login.sh",
            'curl -d "grant_type=authorization_code" https://provider.example/oauth/authorize',
            "authorization endpoint",
        ),
        (
            "scripts/provider-login",
            'curl -d "grant_type=authorization_code" https://provider.example/token',
            "authorization code grant",
        ),
        (
            "src/aegis/pi/split.mjs",
            'const body = {grant_type: "authorization_" + "code"}',
            "authorization code grant",
        ),
        (
            "src/aegis/oauth.py",
            'url = "https://provider.example/oauth/authorize"',
            "authorization endpoint",
        ),
        (
            "src/aegis/pi/policy.jsx",
            'export const url = "https://provider.example/oauth/authorize"',
            "authorization endpoint",
        ),
        (
            "src/aegis/pi/policy.mjs",
            'const params = {grant_type: "authorization_code"}',
            "authorization code grant",
        ),
        (
            "src/aegis/pi/policy.tsx",
            """const params = {"grant_type": 'authorization_code'}""",
            "authorization code grant",
        ),
        (
            "src/aegis/pi/policy.cts",
            'params.set("grant_type", "authorization_code")',
            "authorization code grant",
        ),
        (
            "src/aegis/pi/policy.mts",
            'const form = "grant_type=authorization_code"',
            "authorization code grant",
        ),
    ],
)
def test_harness2_fails_on_a_provider_auth_flow(
    tmp_path: Path, filename: str, body: str, reason: str
) -> None:
    candidate = repo(tmp_path / "repo")
    source = candidate / filename
    source.parent.mkdir(parents=True)
    source.write_text(body)
    commit_source(candidate, source)
    source.unlink()  # The committed violation still applies.

    process = article("HARNESS-2", candidate)

    assert process.returncode == 1
    reported = payload(process)
    assert reported["status"] == "fail"
    assert filename in reported["reason"] and reason in reported["reason"]


@pytest.mark.parametrize(
    "target",
    [
        "docs/bin/provider-login",
        "docs/guide.md",
        "tests/test_provider.py",
    ],
)
def test_harness2_keeps_referenced_programs_in_scope(
    tmp_path: Path, target: str
) -> None:
    candidate = repo(tmp_path / "repo")
    source = candidate / target
    source.parent.mkdir(parents=True)
    source.write_text('url="https://provider.example/oauth/authorize"')
    commit_source(candidate, source)
    relay = candidate / "docs/run.md"
    relay.parent.mkdir(exist_ok=True)
    relay.write_text(f'sh "{target}"')
    commit_source(candidate, relay)
    caller = candidate / "src/aegis/driver.py"
    caller.parent.mkdir(parents=True)
    caller.write_text('import subprocess\nsubprocess.run(["sh", "docs/run.md"])')
    commit_source(candidate, caller)
    result = article("HARNESS-2", candidate)
    assert result.returncode == 1
    assert payload(result)["status"] == "fail"
    assert target in payload(result)["reason"]


@pytest.mark.parametrize(
    ("target", "status", "reason"),
    [
        ('"docs/guide" + ".md"', "fail", "docs/guide.md: authorization endpoint"),
        ("get_target()", "unresolved", "cannot establish the interpreter script"),
    ],
)
def test_harness2_inspects_computed_interpreter_targets(
    tmp_path: Path, target: str, status: str, reason: str
) -> None:
    candidate = repo(tmp_path / "repo")
    guide = candidate / "docs/guide.md"
    guide.parent.mkdir()
    guide.write_text('url="https://provider.example/oauth/authorize"')
    commit_source(candidate, guide)
    caller = candidate / "driver.py"
    caller.write_text(f'import subprocess\nsubprocess.run(["sh", {target}])')
    commit_source(candidate, caller)
    reported = article("HARNESS-2", candidate)
    assert reported.returncode == 1
    assert payload(reported)["status"] == status
    assert reason in payload(reported)["reason"]


def test_harness2_distinguishes_reference_prose_from_an_invoked_program(
    tmp_path: Path,
) -> None:
    candidate = repo(tmp_path / "repo")
    guide = candidate / "docs/example.md"
    guide.parent.mkdir()
    guide.write_text("Example endpoint: https://provider.example/oauth/authorize")
    commit_source(candidate, guide)
    empty = article("HARNESS-2", candidate)
    assert empty.returncode == 1 and payload(empty)["status"] == "unresolved"

    caller = candidate / "driver.py"
    caller.write_text('import subprocess\nsubprocess.run(["pi", "login"])')
    commit_source(candidate, caller)
    permitted = article("HARNESS-2", candidate)
    assert permitted.returncode == 0 and payload(permitted)["status"] == "pass"


def test_harness2_allows_unrelated_fields_in_one_module(tmp_path: Path) -> None:
    candidate = repo(tmp_path / "repo")
    source = candidate / "src/aegis/read-status.tsx"
    source.parent.mkdir(parents=True)
    source.write_text(
        'const labels = {grant_type: "Grant type", authorization_code: "Code"}'
    )
    commit_source(candidate, source)
    assert article("HARNESS-2", candidate).returncode == 0


def scope2_repo(path: Path, *, violating: bool = False) -> Path:
    """A candidate with the three protected files and 49 test cases."""
    candidate = repo(path)
    counts = {
        "test_scope2_cascade.py": 17,
        "test_scope2_workflow.py": 16,
        "test_cascade.py": 16,
    }
    for name, count in counts.items():
        body = [
            "import pytest",
            "",
            '@pytest.mark.parametrize("case", range(' + str(count) + "))",
            "def test_case(case):",
            "    assert case >= 0",
            "",
        ]
        if violating and name == "test_scope2_cascade.py":
            body += [
                "def test_quota_failure_switches_model():",
                "    assert False, 'a quota failure continued on another quota'",
                "",
            ]
        test_file = candidate / "tests" / name
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("\n".join(body))
    return candidate


def test_scope2_passes_on_the_permitted_cases(tmp_path: Path) -> None:
    candidate = scope2_repo(tmp_path / "repo")

    process = article("SCOPE-2", candidate)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


def test_scope2_fails_on_a_deliberate_violation(tmp_path: Path) -> None:
    candidate = scope2_repo(tmp_path / "repo", violating=True)

    process = article("SCOPE-2", candidate)

    assert process.returncode == 1
    reported = payload(process)
    assert reported["status"] == "fail"
    assert "failed" in reported["reason"]


def test_verify2_finds_a_command_for_every_mechanical_article() -> None:
    process = article("VERIFY-2", ROOT)

    assert process.returncode == 0, process.stderr or process.stdout
    assert payload(process)["status"] == "pass"


def test_a_judgment_article_has_no_mechanical_command() -> None:
    process = article("VERIFY-3", ROOT)

    assert process.returncode == 1
    assert "no mechanical command" in process.stdout


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("valid", None),
        ("other-revision", "different candidate revision"),
        ("stale-max", "maximum differs"),
        ("missing-cursor", "cursor: verified min run did not pass"),
        ("skipped-cursor-handshake", "cursor: verified min run did not pass"),
        ("missing-cursor-replay", "cursor: verified min run did not pass"),
        ("missing-cursor-session", "cursor: verified min run did not pass"),
        ("wrong-min-version", "pi: verified min run did not pass"),
        ("invented-report", "a GitHub Actions run ID is required"),
        ("failed-run", "expected a successful canary workflow"),
    ],
)
def test_harness4_release_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, reason: str | None
) -> None:
    revision = checks.head_revision(ROOT)
    ranges = tomllib.loads((ROOT / "src/aegis/data/tested-harnesses.toml").read_text())

    def official(harness: str) -> tuple[str, str]:
        version = (
            "99.0.0"
            if case == "stale-max" and harness == "opencode"
            else ranges[harness]["max"]
        )
        return version, "https://registry.npmjs.org/"

    def actions_data(repository: str, resource: str) -> bytes:
        assert repository == "syalia-srl/aegis"
        resource_id = resource.split("/")[1]
        bound = "min" if resource_id == "101" else "max"
        if resource.endswith("/artifacts"):
            return json.dumps(
                {
                    "artifacts": [
                        {
                            "id": int(resource_id),
                            "name": f"canary-report-{bound}",
                            "expired": False,
                            "size_in_bytes": 1000,
                        }
                    ]
                }
            ).encode()
        if resource.endswith("/zip"):
            data = io.BytesIO()
            observed = {harness: limits[bound] for harness, limits in ranges.items()}
            if bound == "min" and case == "wrong-min-version":
                observed["pi"] = "0.0.1"
            with zipfile.ZipFile(data, "w") as archive:
                versions = "".join(f"{h} {v} (in_range)\n" for h, v in observed.items())
                archive.writestr("versions.txt", f"versions: {bound}\n{versions}")
                cases = "".join(
                    f'<testcase classname="tests.canary.test_harnesses" name="test_a_turn_reaches_the_model_and_its_answer_reaches_the_transcript[{h}]"/>'
                    for h in observed
                    if h != "cursor"
                )
                if case != "missing-cursor":
                    tag = "<skipped/>" if case == "skipped-cursor-handshake" else ""
                    cases += (
                        '<testcase classname="tests.canary.test_cursor" '
                        f'name="test_cursor_acp_negotiates_and_requests_login">{tag}</testcase>'
                    )
                    if case != "missing-cursor-replay":
                        cases += (
                            '<testcase classname="tests.test_cursor_stream" '
                            'name="test_the_recorded_turn_folds_back_into_entries"/>'
                        )
                    if case != "missing-cursor-session":
                        cases += (
                            '<testcase classname="tests.test_session_cursor" '
                            'name="test_a_prompt_runs_a_turn_with_the_model_and_the_session"/>'
                        )
                archive.writestr("junit-1.xml", f"<testsuite>{cases}</testsuite>")
            return data.getvalue()
        return json.dumps(
            {
                "head_sha": revision,
                "path": ".github/workflows/canary.yml",
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "failure" if case == "failed-run" else "success",
            }
        ).encode()

    monkeypatch.setattr(checks, "stable_harness_version", official)
    monkeypatch.setattr(checks, "github_actions_data", actions_data)
    evidence = tmp_path / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "revision": "0" * 40 if case == "other-revision" else revision,
                "canary_runs": {
                    "min": "invented" if case == "invented-report" else 101,
                    "max": 102,
                },
            }
        )
    )

    ctx = checks.Context(
        root=ROOT,
        repository="syalia-srl/aegis",
        revision=revision,
        base=None,
        compatibility_evidence=evidence,
    )
    result = checks.check_harness4(ctx)

    if reason is None:
        assert result.status == "pass", result.reason
    else:
        assert result.status == "fail"
        assert reason in result.reason


def test_harness4_without_evidence_is_unresolved() -> None:
    process = article("HARNESS-4", ROOT)

    assert process.returncode == 1
    assert payload(process)["status"] == "unresolved"


def test_verify2_uses_the_requested_revision(tmp_path: Path) -> None:
    candidate = repo(tmp_path / "repo")
    charter = candidate / "CONSTITUTION.md"
    charter.write_bytes((ROOT / "CONSTITUTION.md").read_bytes())
    subprocess.run(["git", "add", "CONSTITUTION.md"], cwd=candidate, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "Valid constitution"], cwd=candidate, check=True
    )
    charter.write_text(
        charter.read_text() + "\n**HARNESS-99. Unknown duty.** Some new obligation.\n"
    )

    clean_revision = article("VERIFY-2", candidate)
    assert clean_revision.returncode == 0, (
        clean_revision.stderr or clean_revision.stdout
    )

    subprocess.run(
        ["git", "commit", "-qam", "Add unknown article"], cwd=candidate, check=True
    )
    invalid_revision = article("VERIFY-2", candidate)
    assert invalid_revision.returncode == 1
    assert "HARNESS-99" in payload(invalid_revision)["reason"]
