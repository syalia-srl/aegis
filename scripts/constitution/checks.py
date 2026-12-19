"""One mechanical check per mechanically verifiable article.

Every check receives the same context and returns a result that names the
command a reviewer can rerun. A check that cannot decide returns ``unresolved``;
that is a blocking verdict, not a pass. These are the reviewer's tools, not gate
steps: the ``constitution`` workflow never calls them, because it must not run
candidate code. ``SCOPE-2`` is behavioral and runs the candidate's own tests,
which is exactly why only a reviewer runs it, on a checkout it chose.
"""

from __future__ import annotations

import ast
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, cast
from urllib.parse import quote
from urllib.request import urlopen

from . import articles, authority, signatures


class CheckError(RuntimeError):
    """A check could not run against the candidate it was given."""


@dataclass
class Context:
    root: Path
    repository: str
    revision: str
    base: str | None
    fingerprint: str | None = None
    allowed_signers: Path | None = None
    compatibility_evidence: Path | None = None

    @property
    def signers(self) -> Path:
        if self.allowed_signers is not None:
            return self.allowed_signers
        return self.root / ".constitution" / "trust" / "maintainer.allowed_signers"


@dataclass
class Result:
    article: str
    status: str  # pass | fail | unresolved | not_applicable
    reason: str
    command: str
    evidence: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "article": self.article,
            "status": self.status,
            "reason": self.reason,
            "command": self.command,
            "evidence": self.evidence,
        }


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )


def git_blob(root: Path, revision: str, path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"],
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def head_revision(root: Path) -> str:
    result = _git(root, "rev-parse", "HEAD")
    if result.returncode != 0:
        raise CheckError(result.stderr.strip() or "not a git revision")
    return result.stdout.strip()


def _python_sources(root: Path) -> list[Path]:
    candidates = [root / "src" / "aegis", root / "aegis", root / "scripts"]
    found: list[Path] = []
    for base in candidates:
        if base.is_dir():
            found.extend(
                path
                for path in base.rglob("*.py")
                if "__pycache__" not in path.parts
                and "/constitution/" not in path.as_posix()
            )
    return sorted(set(found))


def _scan(sources: list[Path], patterns: dict[str, str], root: Path) -> list[str]:
    hits: list[str] = []
    for path in sources:
        text = path.read_text(errors="replace")
        for label, pattern in patterns.items():
            if re.search(pattern, text):
                try:
                    shown = path.relative_to(root)
                except ValueError:
                    shown = path
                hits.append(f"{shown}: {label}")
    return hits


def _run_tests(
    nodes: list[str], min_passed: int = 1, *, root: Path
) -> tuple[bool, str]:
    """Run every required test file and insist each one really ran.

    A candidate cannot pass by deleting a required file, skipping a test or
    selecting a subset: every declared file must exist, pytest must report no
    skip, failure or error, and at least ``min_passed`` tests must pass.
    """
    missing = [node for node in nodes if not (root / node.split("::")[0]).is_file()]
    if missing:
        return False, "required test file is missing: " + ", ".join(missing)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": str(root / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            *nodes,
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    text = (result.stdout + result.stderr).strip()
    tail = text.splitlines()[-1:] or [""]
    summary = tail[0][-300:]
    if re.search(r"\b(?:skipped|xfailed|xpassed|deselected)\b", summary, re.I):
        return False, "a required test was skipped: " + summary
    if result.returncode != 0:
        return False, summary
    passed = re.search(r"\b(\d+) passed\b", summary)
    if passed is None:
        return False, "no required test ran: " + summary
    if int(passed.group(1)) < min_passed:
        return (
            False,
            f"only {passed.group(1)} of at least {min_passed} required tests "
            "passed: " + summary,
        )
    return True, summary


def constitution_at(root: Path, revision: str | None) -> bytes | None:
    """Read the committed text. Only a missing tree entry means absent."""
    if not revision:
        raise CheckError("a commit is required to establish the constitution text")
    commit = _git(
        root, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"
    )
    if commit.returncode:
        raise CheckError(f"cannot resolve constitution revision {revision!r}")
    tree = _git(root, "ls-tree", commit.stdout.strip(), "--", "CONSTITUTION.md")
    if tree.returncode:
        raise CheckError("the constitution tree could not be read")
    if not tree.stdout:
        return None
    if tree.stdout.split()[0] not in {"100644", "100755"}:
        raise CheckError("the constitution is not a regular file")
    content = git_blob(root, commit.stdout.strip(), "CONSTITUTION.md")
    if content is None:
        raise CheckError("the constitution blob could not be read")
    return content


def _command(article_id: str) -> str:
    return (
        f"uv run python -m scripts.constitution verify-article {article_id} "
        "--root . --repository <owner/name> --revision <sha> --base <sha>"
    )


def check_auth1(ctx: Context) -> Result:
    try:
        if not ctx.base:
            raise CheckError("AUTH-1 requires the base commit")
        old = constitution_at(ctx.root, ctx.base)
        new = constitution_at(ctx.root, ctx.revision)
    except CheckError as exc:
        return Result("AUTH-1", "unresolved", str(exc), _command("AUTH-1"))
    if old == new:
        return Result(
            "AUTH-1",
            "pass",
            "CONSTITUTION.md did not move; no transition to sign",
            _command("AUTH-1"),
        )
    try:
        proof = signatures.verify_chain(
            ctx.repository,
            old,
            new,
            ctx.root,
            ctx.signers,
            expected_fingerprint=ctx.fingerprint,
        )
    except signatures.SignatureError as exc:
        return Result("AUTH-1", "fail", str(exc), _command("AUTH-1"))
    transitions = proof["transitions"]
    return Result(
        "AUTH-1",
        "pass",
        f"signed transition chain verified under {proof['fingerprint']} "
        f"({len(transitions)} step{'s' if len(transitions) != 1 else ''})",
        _command("AUTH-1"),
        [
            f"fingerprint={proof['fingerprint']}",
            f"transitions={len(transitions)}",
            *[
                f"{step['signature']}: {step['old']} -> {step['new']}"
                for step in transitions
            ],
        ],
    )


def check_auth2(ctx: Context) -> Result:
    try:
        proof = authority.verify(
            ctx.root,
            fingerprint=ctx.fingerprint or authority.MAINTAINER_FINGERPRINT,
        )
    except authority.AuthorityError as exc:
        return Result("AUTH-2", "fail", str(exc), _command("AUTH-2"))
    return Result(
        "AUTH-2",
        "pass",
        "the maintainer enrolled the aegis key outside the candidate: "
        "the signed enrollment verifies under the pinned fingerprint",
        _command("AUTH-2"),
        [
            f"fingerprint={proof['fingerprint']}",
            f"key_sha256={proof['key_sha256']}",
        ],
    )


def check_verify2(ctx: Context) -> Result:
    constitution = git_blob(ctx.root, ctx.revision, "CONSTITUTION.md")
    if constitution is None:
        return Result(
            "VERIFY-2",
            "fail",
            "constitution is missing at the revision",
            _command("VERIFY-2"),
        )
    inventory = articles.parse_bytes(constitution)
    if inventory.errors:
        return Result(
            "VERIFY-2", "fail", "; ".join(inventory.errors), _command("VERIFY-2")
        )
    registered = set(CHECKS)
    missing = set(articles.MECHANICAL_ARTICLES) - registered
    unexplained = (
        set(articles.ARTICLE_IDS) - registered - set(articles.JUDGMENT_ARTICLES)
    )
    if missing:
        return Result(
            "VERIFY-2",
            "fail",
            "no command for: " + ", ".join(sorted(missing)),
            _command("VERIFY-2"),
        )
    if unexplained:
        return Result(
            "VERIFY-2",
            "fail",
            "no command and no judgment reason for: " + ", ".join(sorted(unexplained)),
            _command("VERIFY-2"),
        )
    return Result(
        "VERIFY-2",
        "pass",
        "every mechanically verifiable article dispatches to a check that exits "
        "non-zero on violation, and every other article is named as judgment",
        _command("VERIFY-2"),
        [
            f"commands={len(registered)}",
            f"judgment={len(articles.JUDGMENT_ARTICLES)}",
        ],
    )


USER_MODEL_PATTERNS = {
    "a user class": r"^class\s+(User|Member)\b",
    "identity assignment": r"^def\s+(as_user|run_as|assign_user)\b",
    "a member registry": r"\bmembers\s*=\s*\{",
}


def check_scope1(ctx: Context) -> Result:
    forbidden_files = [
        path
        for path in (
            "src/aegis/users.py",
            "src/aegis/as_user.py",
            "src/aegis/multiuser.py",
            "src/aegis/member_view.py",
        )
        if (ctx.root / path).exists()
    ]
    if forbidden_files:
        return Result(
            "SCOPE-1",
            "fail",
            "aegis ships a user model: " + ", ".join(forbidden_files),
            _command("SCOPE-1"),
        )
    hits = _scan(_python_sources(ctx.root), USER_MODEL_PATTERNS, ctx.root)
    if hits:
        return Result(
            "SCOPE-1",
            "fail",
            "identity assignment remains: " + "; ".join(hits[:6]),
            _command("SCOPE-1"),
        )
    return Result(
        "SCOPE-1",
        "pass",
        "no user model, identity assignment or member registry in shipped code",
        _command("SCOPE-1"),
    )


PACKAGE_LAYOUTS = (Path("src/aegis"), Path("aegis"))

# Run the default packaged fallback without a downloaded snapshot or an
# environment override. Audit reads so we can compare the actual file paths with
# the resource declarations, including additional or unexercised inputs.
_RANKING_READS = """
import asyncio
import copy
import json
from pathlib import Path
import sys
from importlib import resources
from types import SimpleNamespace

package = Path(sys.argv[1])
sys.path.insert(0, str(package.parent))
import aegis.ranking as ranking
from aegis.config_ops import register_config_ops
from aegis.ops import Registry

if Path(ranking.__file__).resolve() != package / "ranking.py":
    raise RuntimeError("ranking loader was imported from outside the candidate")

# Capture the input at the real construction boundary after the loader has
# applied precedence. Reading the declared resources yourself cannot show it.
resources.files("aegis")
reads = set()
effective = []
from_dict = ranking.Ranking.from_dict

def capture(cls, data, *args, **kwargs):
    effective.append(copy.deepcopy(data))
    return from_dict(data, *args, **kwargs)

def record(event, args):
    if event == "open" and isinstance(args[0], str):
        reads.add(str(Path(args[0]).resolve()))

ranking.Ranking.from_dict = classmethod(capture)
sys.addaudithook(record)
loaded = ranking.ranking()
observed = sorted(reads)
if len(effective) != 1 or not isinstance(effective[0], dict):
    raise RuntimeError("could not observe one effective packaged catalogue at Ranking.from_dict")
data = effective[0]

def named(value):
    if isinstance(value, list) and len(value) == 1:
        return named(value[0])
    return value.strip() if isinstance(value, str) else None

def check_consumers():
    records = {key: record for key, record in (data.get("models") or {}).items() if record.get("aa")}
    model_ids = {key for key, score in loaded.models.items() if score.aa}
    if model_ids != records.keys():
        raise RuntimeError(f"packaged model aa associations differ from the effective input: {sorted(model_ids ^ records.keys())}")
    models = {}
    local = [ranking.Model(key, key, key, "", ()) for key in loaded.models]
    for model in ranking.annotate(local):
        score = loaded.score(model.value)
        models[model.value] = {
            **model.wire(),
            "aa": score.aa,
            "sources": model.sources | ({"aa": score.sources.get("aa")} if score.aa else {}),
        }
    for key in records:
        model = models.get(key, {})
        entry = records[key]
        declared = entry.get("sources", {})
        alias = named(declared.get("aa"))
        if model.get("aa") != entry["aa"] or model.get("sources", {}).get("aa") != alias or not alias:
            raise RuntimeError(f"packaged model {key!r} did not retain its declared aa association")
        if (model.get("intelligence") is None) != (model.get("rank") is None):
            raise RuntimeError(f"packaged model {key!r} lost its score or rank")

    offers = {key: record for key, record in (data.get("offers") or {}).items() if record.get("aa")}
    rows = {}
    if offers or loaded.offers:
        app = SimpleNamespace(registry=Registry())
        register_config_ops(app)

        async def catalog():
            rows = {}
            offset = 0
            while offset is not None:
                result = await app.registry.call("models.catalog", {"offset": offset, "limit": 200})
                rows.update({row["value"]: row for row in result["models"]})
                offset = result["next_offset"]
            return rows

        rows = asyncio.run(catalog())
        offer_ids = {key for key, row in rows.items() if row.get("aa")}
        if offer_ids != offers.keys():
            raise RuntimeError(f"packaged offer aa associations differ from the effective input: {sorted(offer_ids ^ offers.keys())}")
        for key, entry in offers.items():
            row = rows.get(key, {})
            source = named(entry.get("sources", {}).get("aa"))
            if row.get("aa") != entry["aa"] or row.get("sources", {}).get("aa") != source or not source:
                raise RuntimeError(f"packaged offer {key!r} did not retain its declared aa association through models.catalog")
    return {"models": models, "offers": rows}, len(records), len(offers)

problem = None
consumers = {}
try:
    consumers, models, offers = check_consumers()
except Exception as error:
    models = offers = 0
    problem = str(error) or type(error).__name__
print(json.dumps({
    "reads": observed, "effective": data, "models": models,
    "offers": offers, "consumers": consumers, "consumer_problem": problem,
}))
"""


_RANKING_ATTRIBUTION = """
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

package = Path(sys.argv[1])
sys.path.insert(0, str(package.parent))
import aegis.ranking as ranking
from aegis.claude.control import Model
from aegis.config_ops import register_config_ops
from aegis.ops import Registry

if Path(ranking.__file__).resolve() != package / "ranking.py":
    raise RuntimeError("ranking loader was imported from outside the candidate")

# Independent expectations. A new external field requires a probe value and
# assertions for its sourced and unknown cases before this check can pass.
MODEL_VALUES = {"coding": 0, "intelligence": 51, "price_in": 0, "price_out": 42}
OFFER_VALUES = {
    "provider": "example",
    "provider_name": "Example market",
    "model": "public",
    "label": "Public model",
    "canonical": "canonical-public",
    "price_in": 0,
    "price_out": 42,
    "free": False,
    "tool_call": False,
    "aa": "benchmark",
}
if set(MODEL_VALUES) != set(ranking.SCORE_FIELDS) or set(OFFER_VALUES) != set(ranking.OFFER_FIELDS):
    raise RuntimeError("synthetic field coverage does not match the ranking schema")

async def no_local_models():
    return None

app = SimpleNamespace(
    registry=Registry(),
    offers=lambda *args, **kwargs: True,
    model_catalog=SimpleNamespace(
        refresh=no_local_models, fresh=False, reason=lambda *args: None,
        observed_at=0, error="",
    ),
)
register_config_ops(app)
reads = set()

def record(event, args):
    if event == "open" and isinstance(args[0], str):
        reads.add(str(Path(args[0]).resolve()))

sys.addaudithook(record)

def violation(message):
    print(message)
    sys.exit(2)

def model(name="example", **kwargs):
    [item] = ranking.annotate([Model(name, name, name, "", (), **kwargs)])
    return item.wire()

def catalogue():
    return asyncio.run(app.registry.call("models.catalog", {}))

def observe(path, read):
    reads.clear()
    result = read()
    if str(path) not in reads:
        raise RuntimeError(f"synthetic ranking input was not observed: {path.name}")
    return result

def fields(label, actual, inputs, sources):
    for key in inputs:
        value = actual.get(key)
        if key not in sources:
            if value is not None or key in actual["sources"]:
                violation(f"{label}.{key}: source-less value or attribution reached a consumer")
        elif value != inputs[key] or type(value) is not type(inputs[key]):
            violation(f"{label}.{key}: sourced value was lost or changed")
    if actual["sources"] != sources:
        violation(f"{label}: expected sources {sources!r}, observed {actual['sources']!r}")

def expectations(values, missing=""):
    return {key: f"Synthetic {key} source" for key in values if key != missing}

def matrix():
    models = {
        f"model-{missing or 'all'}": {**MODEL_VALUES, "sources": expectations(MODEL_VALUES, missing)}
        for missing in ("", *MODEL_VALUES)
    }
    models["benchmark"] = {"intelligence": 60, "source": "Synthetic joined benchmark"}
    offers = {
        f"example/{missing or 'all'}": {**OFFER_VALUES, "sources": expectations(OFFER_VALUES, missing)}
        for missing in ("", *OFFER_VALUES)
    }
    return {"refreshed": "2999-01-01", "models": models, "offers": offers}

def check_matrix(path):
    models = observe(path, lambda: {key: model(f"model-{key or 'all'}") for key in ("", *MODEL_VALUES)})
    for missing, item in models.items():
        name = f"{path.name} model-{missing or 'all'}"
        sources = expectations(MODEL_VALUES, missing)
        fields(name, item, MODEL_VALUES, sources)
        price = " / ".join(sources[key] for key in ("price_in", "price_out") if key in sources)
        rank = None if missing == "intelligence" else 1
        if (item["price_source"], item["rank"]) != (price, rank):
            violation(f"{name}: mismatched price attribution or rank")
    rows = {item["value"]: item for item in catalogue()["models"]}
    expected_ids = {f"example/{key or 'all'}" for key in ("", *OFFER_VALUES)}
    if rows.keys() != expected_ids:
        violation(f"{path.name}: public catalogue returned unexpected offer identities")
    for missing in ("", *OFFER_VALUES):
        key = f"example/{missing or 'all'}"
        item = rows[key]
        sources = expectations(OFFER_VALUES, missing)
        if missing != "aa":
            sources["intelligence"] = "Synthetic joined benchmark"
        fields(f"{path.name} offer {key}", item, OFFER_VALUES, sources)
        if missing == "aa":
            if item["rank"] is not None or item["intelligence"] is not None:
                violation(f"{path.name} offer {key}: source-less alias joined a benchmark")
        elif item["rank"] is None or item["intelligence"] != 60:
            violation(f"{path.name} offer {key}: sourced alias lost its benchmark")
        allowed = {*OFFER_VALUES, "value", "sources", "source_url", "intelligence", "coding", "rank"}
        if item.keys() - allowed or item["source_url"] is not None or item["coding"] is not None:
            violation(f"{path.name} offer {key}: unexpected public offer metadata")

def check_legacy(path):
    item = observe(path, model)
    fields(f"source-less persisted model example ({path.name})", item, MODEL_VALUES, {})
    if item["price_source"] is not None or item["rank"] is not None or catalogue()["models"]:
        violation(f"{path.name}: source-less metadata reached a ranking consumer")

def check_associations(path):
    def score(value, alias=None, benchmark="Synthetic benchmark", association=None):
        sources = {"intelligence": benchmark}
        if association is not None:
            sources["aa"] = association
        return {"aa": alias, "intelligence": value, "sources": sources}

    def offer(alias=None, association=True):
        sources = {"provider": "Synthetic provider"}
        if association:
            sources["aa"] = "Synthetic offer association"
        return {"provider": "provider", "aa": alias, "free": None, "sources": sources}

    data = {
        "models": {
            "other-model": score(99, "victim-slug"),
            "explicit-record": score(88, "explicit-slug", association="Synthetic benchmark association"),
            "canonical-slug": score(77),
            "competing-record": score(66, "canonical-slug", association="Synthetic competing association"),
            "conflict-a": score(55, "conflict-slug", association="Synthetic benchmark association"),
            "conflict-b": score(44, "conflict-slug", association="Synthetic benchmark association"),
            "different-source-a": score(33, "different-source", association="Synthetic benchmark association"),
            "different-source-b": score(33, "different-source", "Another benchmark", "Synthetic benchmark association"),
            "duplicate-b": score(22, "duplicate-slug", association="Synthetic benchmark association"),
            "duplicate-a": score(22, "duplicate-slug", association="Synthetic benchmark association"),
        },
        "offers": {
            "provider/victim": offer("victim-slug"),
            "other-model": offer("explicit-slug", association=False),
            "provider/explicit": offer("explicit-slug"),
            "provider/uncredited": offer("explicit-slug", association=False),
            "provider/canonical": offer("canonical-slug"),
            "competing-record": offer("explicit-slug"),
            "provider/conflict": offer("conflict-slug"),
            "provider/different-source": offer("different-source"),
            "provider/duplicate": offer("duplicate-slug"),
            "duplicate-a": offer(),
        },
    }
    path.write_text(json.dumps(data))
    os.environ["AEGIS_MODELS_FILE"] = str(path)
    ranking.use(None)
    expected = {
        "provider/victim": (None, None),
        "other-model": (99, None),
        "provider/explicit": (88, "Synthetic benchmark association"),
        "provider/uncredited": (None, None),
        "provider/canonical": (77, None),
        "competing-record": (66, None),
        "provider/conflict": (None, None),
        "provider/different-source": (None, None),
        "provider/duplicate": (22, "Synthetic benchmark association"),
        "duplicate-a": (22, None),
    }
    responses = {
        "models.catalog": observe(path, catalogue),
        "models.browse": asyncio.run(app.registry.call("models.browse", {})),
    }
    for operation, response in responses.items():
        rows = {item["value"]: item for item in response["models"]}
        if rows.keys() != expected.keys():
            violation(f"{operation}: score association fixture has missing or extra rows")
        for value, (intelligence, association) in expected.items():
            row = rows[value]
            sources = row["sources"]
            if intelligence is None:
                if any(row[key] is not None for key in ("intelligence", "coding", "rank")) or (
                    {"coding", "intelligence", "benchmark_alias"} & sources.keys()
                ):
                    violation(f"{operation} {value}: unverified score association reached a consumer")
            elif (
                row["intelligence"] != intelligence
                or not isinstance(row["rank"], int)
                or sources.get("intelligence") != "Synthetic benchmark"
                or sources.get("benchmark_alias") != association
            ):
                violation(f"{operation} {value}: expected sourced benchmark or association was lost")
        for value in ("provider/explicit", "provider/canonical", "provider/duplicate"):
            if rows[value]["sources"].get("aa") != "Synthetic offer association":
                violation(f"{operation} {value}: offer association source was lost")
        if rows["provider/duplicate"]["rank"] != rows["duplicate-a"]["rank"]:
            violation(f"{operation}: agreeing aliases did not share the benchmark rank")
    del os.environ["AEGIS_MODELS_FILE"]

def check_legacy_declarations(path):
    path.write_text(json.dumps({
        "source": "Artificial Analysis",
        "catalog_source_url": "https://models.dev/api.json",
        "models": {
            "unverified": {"aa": "canonical", "intelligence": 99},
            "canonical": {"aa": "canonical", "intelligence": 85},
        },
        "offers": {
            "provider/victim": {
                "provider": "provider", "aa": "canonical", "free": True,
                "price_in": 0, "price_out": 0, "tool_call": False,
                "source_url": "https://provider.invalid/docs",
            },
            "canonical": {"provider": "provider", "free": None},
        },
    }))
    os.environ["AEGIS_MODELS_FILE"] = str(path)
    ranking.ranking.cache_clear()
    rows = {row["value"]: row for row in observe(path, catalogue)["models"]}
    item = rows["provider/victim"]
    if (
        item["intelligence"] is not None or item["rank"] is not None
        or {"aa", "tool_call", "intelligence"} & item["sources"].keys()
        or item.get("aa") is not None or item.get("tool_call") is not None
        or model("unverified")["intelligence"] is not None
    ):
        violation("legacy catalogue inherited unsupported alias, benchmark or tool metadata")
    if (
        rows["canonical"]["intelligence"] != 85
        or rows["canonical"]["sources"].get("intelligence") != "Artificial Analysis"
        or item["price_in"] != 0
        or item["free"] is not True
        or item["sources"].get("price_in") != "https://models.dev/api.json"
        or item["sources"].get("free") != "Aegis (derived from models.dev list prices)"
    ):
        violation("legacy catalogue lost canonical benchmarks or sourced offer metadata")
    del os.environ["AEGIS_MODELS_FILE"]

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory).resolve()
    feed = root / "feed.json"
    state = root / "cache.json"
    override = root / "override.json"
    downloaded = root / "downloaded.json"
    legacy = {
        "refreshed": "2999-01-01",
        "models": {"example": {"intelligence": 51, "price_in": 42}},
        "offers": {"example/model": {"provider": "example", "free": True, "price_in": 0}},
    }

    for data, inspect in ((legacy, check_legacy), (matrix(), check_matrix)):
        encoded = json.dumps(data)
        state.write_text(encoded)
        ranking.use(None)
        ranking.use(state)
        inspect(state)

        override.write_text(encoded)
        os.environ["AEGIS_MODELS_FILE"] = str(override)
        ranking.use(None)
        inspect(override)
        del os.environ["AEGIS_MODELS_FILE"]

        feed.write_text(encoded)
        ranking.use(downloaded)
        retrieved = observe(feed, lambda: ranking.download(downloaded, feed.as_uri()))
        if retrieved:
            inspect(downloaded)
        elif data is not legacy:
            raise RuntimeError("permitted retrieval did not produce evidence")
    local = model("model-all", price_in=7, price_source="Installed test harness")
    if (local["price_in"], local["price_out"], local["price_source"]) != (
        7, None, "Installed test harness",
    ) or local["sources"] != expectations(("coding", "intelligence")):
        violation("external metadata replaced the installed harness price")
    check_associations(root / "associations.json")
    check_legacy_declarations(root / "legacy-declarations.json")
print("observed persisted cache, file override and offline retrieval; "
      "checked 4 model and 10 offer fields, sourced siblings, unknowns and harness precedence; "
      "checked score associations and historical catalogue declarations through public consumers")
"""


def _check_ranking_attribution(package: Path) -> tuple[str, str]:
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _RANKING_ATTRIBUTION, str(package)],
        cwd=package.parent,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode == 2 and result.stdout.strip():
        return "fail", result.stdout.strip()
    if result.returncode or not result.stdout.strip():
        summary = result.stderr.strip().splitlines()[-1:] or ["no output"]
        raise CheckError(f"ranking attribution probe failed: {summary[0]}")
    return "pass", result.stdout.strip()


def _ranking_resources(loader: Path) -> set[Path]:
    """Resolve literal resource declarations, and refuse unsupported lookups."""
    tree = ast.parse(loader.read_bytes(), filename=str(loader))
    resources = {
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == "resources"
    }
    paths: set[Path] = set()
    for node in ast.walk(tree):
        match node:
            case ast.Call(
                func=ast.Attribute(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(id="resources") as name, attr="files"
                        ),
                        args=[ast.Constant(value="aegis")],
                        keywords=[],
                    ),
                    attr="joinpath",
                ),
                args=[ast.Constant(value=str() as relative)],
                keywords=[],
            ):
                resource = Path(relative)
                if resource.is_absolute() or ".." in resource.parts:
                    raise CheckError(
                        f"catalogue resource is outside the package: {relative}"
                    )
                paths.add(loader.parent / resource)
                resources.discard(name)
    if resources or not paths:
        raise CheckError("cannot resolve all ranking catalogue resource declarations")
    return paths


def _catalogue_paths(ctx: Context) -> dict[Path, set[Path]]:
    """Identify packaged inputs in each supported source layout."""
    packages = {}
    for layout in PACKAGE_LAYOUTS:
        package = ctx.root / layout
        loader = package / "ranking.py"
        if loader.is_file():
            packages[package] = _ranking_resources(loader)
    if (
        not packages
        and ctx.base
        and any(
            git_blob(ctx.root, ctx.base, str(layout / "ranking.py")) is not None
            for layout in PACKAGE_LAYOUTS
        )
    ):
        raise CheckError("the candidate is missing the base revision's ranking loader")
    return packages


def _check_ranking_reads(
    package: Path, paths: set[Path]
) -> tuple[dict[str, Any], dict[str, Any], str, str | None]:
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _RANKING_READS, str(package)],
        cwd=package.parent,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        summary = result.stderr.strip().splitlines()[-1:] or ["no output"]
        raise CheckError(f"ranking catalogue probe failed: {summary[0]}")
    probe = json.loads(result.stdout)
    observed = probe["reads"]
    expected = sorted(str(path) for path in paths)
    if observed != expected:
        raise CheckError(
            "ranking catalogue reads do not match the declared resources: "
            f"expected {expected}, observed {observed}"
        )

    return (
        probe["effective"],
        probe["consumers"],
        "observed packaged catalogue through ranking and annotate; "
        f"checked {probe['models']} model associations and "
        f"{probe['offers']} offer associations through models.catalog after the loader merged its inputs",
        probe["consumer_problem"],
    )


# An external value may be public only when it names where it came from. These
# keys would describe a provider account rather than public metadata, so they
# must come from the installed harness, not from the vendored catalogue.
ACCOUNT_INFORMATION_KEYS = frozenset(
    {
        "account",
        "account_id",
        "api_key",
        "apikey",
        "auth",
        "authorization",
        "balance",
        "credits",
        "credential",
        "credentials",
        "email",
        "login",
        "oauth",
        "password",
        "quota",
        "subscription",
        "token",
        "tokens",
        "usage",
        "user",
    }
)
HTTP_URL_RE = re.compile(r"^https?://\S+$")


def _http_url(value: object) -> bool:
    return isinstance(value, str) and bool(HTTP_URL_RE.match(value.strip()))


def _one_source(value: object) -> str | None:
    """The single source a declaration names, or None when it names none or several."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list) and len(value) == 1:
        return _one_source(value[0])
    return None


def _several_sources(value: object) -> bool:
    return isinstance(value, list) and len(value) > 1


def _account_information(value: object, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            label = f"{path}.{key}".lstrip(".")
            if str(key).lower() in ACCOUNT_INFORMATION_KEYS:
                hits.append(label)
            hits.extend(_account_information(item, label))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            hits.extend(_account_information(item, f"{path}[{index}]"))
    return hits


def _catalog_group_source(data: dict[str, Any]) -> tuple[str | None, bool]:
    """The source a catalogue declares for all its model values, if one is clear.

    The second item is true when the declaration names several sources, which
    only makes a value ambiguous if that value does not name its own source.
    """
    if "source" in data:
        named = _one_source(data["source"])
        return named, named is None and _several_sources(data["source"])
    for key in ("source_url", "url"):
        if _http_url(data.get(key)):
            return cast(str, data[key]).strip(), False
    return None, False


def _attribution(
    record: dict[str, Any],
    group: str | None,
    group_ambiguous: bool,
    *,
    label: str,
    url_keys: tuple[str, ...],
) -> tuple[str | None, str | None]:
    """The source a record names, or why it names none.

    A record may name its own source as text, which is enough: the article asks
    for an identifiable source, not a URL or a record in one particular index.
    A record that names nothing inherits the group declaration, and inherits
    ambiguity with it.
    """
    if "source" in record:
        named = _one_source(record["source"])
        if named:
            return named, None
        if _several_sources(record["source"]):
            return None, f"{label} names several sources"
        return None, f"{label} names an empty source"
    for key in url_keys:
        if _http_url(record.get(key)):
            return cast(str, record[key]).strip(), None
    if group is not None:
        return group, None
    if group_ambiguous:
        return None, (
            f"{label} inherits a catalogue that names several sources "
            "without saying which one applies"
        )
    return None, f"{label} names no source and the catalogue declares none"


def _value_attribution_problem(
    record: dict, problem: str | None, label: str
) -> str | None:
    sources = record.get("sources")
    if record.get("aa") and (
        not isinstance(sources, dict) or not _one_source(sources.get("aa"))
    ):
        return f"{label} value 'aa' needs an explicit association source"
    if not isinstance(sources, dict):
        return problem
    for key, value in record.items():
        if value is None or key in {"source", "sources", "source_url", "url"}:
            continue
        if key in sources and not _one_source(sources[key]):
            return f"{label} value {key!r} names no single source"
        if key not in sources and problem:
            return problem
    return None


def _catalog_fault(data: object) -> tuple[str, str] | None:
    """Why a shipped catalogue cannot be certified, as a blocking status and reason.

    HARNESS-1 asks only that the source of each public value be identifiable and
    that provider account information stay in the installed harness. Schema and
    data-quality defects belong to the loader (``aegis.ranking.valid``); they
    stop this check from reading attribution and are reported as ``unresolved``,
    never as a constitutional violation.
    """
    if not isinstance(data, dict):
        return (
            "unresolved",
            "the provider catalogue is not a JSON object, so attribution "
            "cannot be inspected",
        )
    catalog = cast(dict[str, Any], data)
    account = _account_information(data)
    if account:
        return (
            "fail",
            "the provider catalogue carries account information that must come "
            "from the installed harness: " + ", ".join(account[:6]),
        )
    models = catalog.get("models")
    if models is None:
        models = {}
    if not isinstance(models, dict):
        return (
            "unresolved",
            "the model records are not a JSON object, so attribution cannot be "
            "inspected",
        )
    group, group_ambiguous = _catalog_group_source(catalog)
    for name, entry in models.items():
        if not isinstance(entry, dict):
            return (
                "unresolved",
                f"model {name!r} is not a record, so its attribution cannot be "
                "inspected",
            )
        _, problem = _attribution(
            entry,
            group,
            group_ambiguous,
            label=f"model {name!r}",
            url_keys=("source_url", "url"),
        )
        problem = _value_attribution_problem(entry, problem, f"model {name!r}")
        if problem:
            return "fail", problem
    offers = catalog.get("offers")
    if offers is not None:
        if not isinstance(offers, dict):
            return (
                "unresolved",
                "offers is not a JSON object, so attribution cannot be inspected",
            )
        offer_group = _one_source(catalog.get("catalog_source"))
        if offer_group is None and _http_url(catalog.get("catalog_source_url")):
            offer_group = cast(str, catalog["catalog_source_url"]).strip()
        for name, offer in offers.items():
            if not isinstance(offer, dict):
                return (
                    "unresolved",
                    f"offer {name!r} is not a record, so its attribution cannot "
                    "be inspected",
                )
            if not str(offer.get("provider") or "").strip():
                return "fail", f"offer {name!r} names no provider"
            _, problem = _attribution(
                offer,
                offer_group,
                False,
                label=f"offer {name!r}",
                url_keys=("source_url",),
            )
            problem = _value_attribution_problem(offer, problem, f"offer {name!r}")
            if problem:
                return "fail", problem
    return None


def _source_counts(
    records: dict[str, Any],
    group: str | None,
    group_ambiguous: bool,
    *,
    url_keys: tuple[str, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, record in records.items():
        if not isinstance(record, dict):
            continue
        origin, _ = _attribution(
            record,
            group,
            group_ambiguous,
            label=f"record {name!r}",
            url_keys=url_keys,
        )
        declared = record.get("sources")
        declared = declared if isinstance(declared, dict) else {}
        sources = {
            (_one_source(declared[key]) if key in declared else origin)
            or "unattributed"
            for key, value in record.items()
            if value is not None
            and key not in {"source", "sources", "source_url", "url"}
        }
        for source in sources:
            counts[source] = counts.get(source, 0) + 1
    return counts


def _source_summary(counts: dict[str, int]) -> str:
    if not counts:
        return "none"
    return ", ".join(f"{source} ({count})" for source, count in sorted(counts.items()))


def _catalog_evidence(label: str, data: dict[str, Any]) -> str:
    models = data.get("models")
    models = models if isinstance(models, dict) else {}
    offers = data.get("offers")
    offers = offers if isinstance(offers, dict) else {}
    group, group_ambiguous = _catalog_group_source(data)
    offer_group = _one_source(data.get("catalog_source"))
    if offer_group is None and _http_url(data.get("catalog_source_url")):
        offer_group = cast(str, data["catalog_source_url"]).strip()
    return (
        f"{label}: catalog_source={group or 'none'}; "
        f"models={len(models)}; "
        f"model_sources={_source_summary(_source_counts(models, group, group_ambiguous, url_keys=('source_url', 'url')))}; "
        f"offers={len(offers)}; "
        f"offer_sources={_source_summary(_source_counts(offers, offer_group, False, url_keys=('source_url',)))}"
    )


def _ranking_producer_output(
    ctx: Context, proof: dict[str, Any], inputs: set[Path]
) -> Path | None:
    """Bind the witness to the registered producer's actual packaged output."""
    relative = proof["producer"]
    producer = ctx.root / relative
    if not producer.is_file():
        if ctx.base and git_blob(ctx.root, ctx.base, relative) is not None:
            raise CheckError(
                f"cannot identify packaged catalogue producer: {relative} is missing"
            )
        return None

    tree = ast.parse(producer.read_bytes(), filename=str(producer))
    assignments = {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    }
    source = assignments.get("ALIAS_SOURCE")
    if not isinstance(source, ast.Constant) or source.value != proof["mapping_source"]:
        raise CheckError(
            f"cannot identify the registered packaged catalogue producer: {relative}"
        )
    uses_output = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "--out"
        and any(
            keyword.arg == "default"
            and isinstance(keyword.value, ast.Name)
            and keyword.value.id == "OUT"
            for keyword in node.keywords
        )
        for node in ast.walk(tree)
    )
    if not uses_output:
        raise CheckError(f"cannot identify the default packaged output of {relative}")
    output = assignments.get("OUT")
    parts = []
    while (
        isinstance(output, ast.BinOp)
        and isinstance(output.op, ast.Div)
        and isinstance(output.right, ast.Constant)
        and isinstance(output.right.value, str)
    ):
        parts.append(output.right.value)
        output = output.left
    if (
        not parts
        or output is None
        or ast.unparse(output) != "Path(__file__).resolve().parents[1]"
    ):
        raise CheckError(f"cannot resolve the packaged catalogue output of {relative}")
    path = ctx.root.joinpath(*reversed(parts))
    if path.resolve() != path or path not in inputs:
        raise CheckError(
            f"the ranking loader does not consume the declared output of {relative}: {path}"
        )
    return path


def _association_origins(
    data: dict[str, Any], resources: dict[str, dict[str, Any]]
) -> dict[tuple[str, str], str]:
    """Find a unique source record for each effective association.

    Exact record comparison supports either override order. If a custom
    merge synthesizes a record or identical copies obscure its origin,
    the reads alone cannot establish provenance.
    """
    origins = {}
    for collection, kind in (("models", "model"), ("offers", "offer")):
        for name, record in (data.get(collection) or {}).items():
            if not record.get("aa"):
                continue
            matches = [
                path
                for path, resource in resources.items()
                if isinstance(records := resource.get(collection), dict)
                and records.get(name) == record
            ]
            if len(matches) != 1:
                reason = (
                    "matches multiple inputs" if matches else "matches no input record"
                )
                raise CheckError(
                    f"effective packaged {kind} {name!r} value 'aa' {reason}; origin is unresolved"
                )
            origins[collection, name] = matches[0]
    return origins


PACKAGED_FIELDS = {
    "models": ("aa", "coding", "intelligence", "price_in", "price_out"),
    "offers": (
        "aa",
        "provider",
        "provider_name",
        "model",
        "label",
        "canonical",
        "price_in",
        "price_out",
        "free",
        "tool_call",
    ),
}
_MODELS_DEV_FEED = "https://models.dev/api.json"


def _input_field_source(
    data: dict[str, Any], collection: str, record: dict[str, Any], field: str
) -> str | None:
    declared = record.get("sources")
    if isinstance(declared, dict) and field in declared:
        return _one_source(declared[field])
    if field == "aa":
        return None
    if collection == "models":
        group, ambiguous = _catalog_group_source(data)
        urls = ("source_url", "url")
    else:
        catalog_url = data.get("catalog_source_url")
        group = (
            _one_source(data["catalog_source"])
            if "catalog_source" in data
            else catalog_url.strip()
            if _http_url(catalog_url)
            else None
        )
        ambiguous = False
        # The historical models.dev publisher used the record link for
        # provider documentation. It obtained the values from the catalogue.
        urls = () if catalog_url == _MODELS_DEV_FEED else ("source_url",)
    return _attribution(record, group, ambiguous, label=field, url_keys=urls)[0]


def _input_field(
    data: dict[str, Any], collection: str, record: dict[str, Any], field: str
) -> tuple[Any, str | None]:
    declared = record.get("sources")
    declared = declared if isinstance(declared, dict) else {}
    if collection == "offers" and data.get("catalog_source_url") == _MODELS_DEV_FEED:
        if field == "canonical" and not record.get(field):
            return None, None
        if (
            field == "tool_call"
            and record.get(field) is False
            and field not in declared
        ):
            return None, None
        if field == "free" and field not in declared:
            prices = ("price_in", "price_out")
            if all(
                record.get(key) is not None
                and _input_field_source(data, collection, record, key)
                in {_MODELS_DEV_FEED, "models.dev"}
                for key in prices
            ):
                return (
                    record["price_in"] == record["price_out"] == 0,
                    "Aegis (derived from models.dev list prices)",
                )
            return None, None
    return record.get(field), _input_field_source(data, collection, record, field)


def _consumer_field_provenance(
    data: dict[str, Any],
    consumers: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    aliases: dict[tuple[str, str], str],
) -> tuple[str, str] | None:
    """Compare consumed values with the sources on the original input rows."""
    missing = []
    for collection, fields in PACKAGED_FIELDS.items():
        kind = collection.removesuffix("s")
        effective_rows = data.get(collection) or {}
        public_rows = consumers.get(collection, {})
        for name in sorted(effective_rows.keys() | public_rows.keys()):
            record = effective_rows.get(name, {})
            row = public_rows.get(name, {})
            candidates = [
                (path, resource, source_rows[name])
                for path, resource in resources.items()
                if isinstance(source_rows := resource.get(collection), dict)
                and isinstance(source_rows.get(name), dict)
            ]
            # Full value matches can establish which record won. Ignore source
            # declarations here so they cannot make an otherwise ambiguous
            # numerical or offer value appear to have a unique origin.
            whole = [
                candidate
                for candidate in candidates
                if all(
                    type(candidate[2].get(field)) is type(record.get(field))
                    and candidate[2].get(field) == record.get(field)
                    for field in fields
                )
            ]
            for key in fields:
                actual = row.get(key)
                expected_value, _ = _input_field(data, collection, record, key)
                if actual is None and expected_value is None:
                    continue
                label = f"{kind} {name!r}.{key}"
                if actual is not None and (
                    type(expected_value) is not type(actual) or expected_value != actual
                ):
                    return (
                        "fail",
                        f"{label} public value {actual!r} differs from effective input {expected_value!r}",
                    )
                observed = _one_source(row.get("sources", {}).get(key))
                choices = []
                for path, resource, input_row in whole or candidates:
                    if key == "aa" and aliases.get((collection, name)) != path:
                        continue
                    value, source = _input_field(resource, collection, input_row, key)
                    if type(value) is type(expected_value) and value == expected_value:
                        choices.append((path, source))
                sources = {source for _, source in choices}
                if len(sources) != 1 or None in sources:
                    if actual is None and observed is None:
                        continue
                    paths = (
                        ", ".join(path for path, _ in choices) or "no matching input"
                    )
                    missing.append(
                        f"{label} has no unambiguous original source ({paths})"
                    )
                    continue
                expected = next(iter(sources))
                if actual is None:
                    return (
                        "fail",
                        f"{label} lost sourced value {expected_value!r} from {expected!r}",
                    )
                if observed != expected:
                    paths = ", ".join(path for path, _ in choices)
                    return (
                        "fail",
                        f"{label} declares {observed!r}; {paths} establishes {expected!r}",
                    )
    if missing:
        return "unresolved", missing[0]
    return None


def _packaged_association_producer(
    data: dict[str, Any],
    proof: dict[str, Any],
    *,
    origins: dict[tuple[str, str], str] | None = None,
    produced: str | None = None,
) -> tuple[tuple[str, str] | None, list[str]]:
    """Compare continuing pairs independently of the snapshot's other values.

    A new association in the registered producer's output needs a separately
    reviewed witness of its construction. Claims in the snapshot cannot
    supply the missing evidence, even when they name the expected publisher.
    """
    witnesses: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for witness in proof["witnesses"]:
        for collection in ("models", "offers"):
            for name, alias in witness.get(collection, {}).items():
                witnesses.setdefault((collection, name, alias), []).append(
                    (witness["association_source"], witness["revision"])
                )

    witnessed_ids = {(collection, name) for collection, name, _ in witnesses}
    unresolved = []
    verified = set()
    for collection, kind in (("models", "model"), ("offers", "offer")):
        for name, record in (data.get(collection) or {}).items():
            alias = record.get("aa")
            if not isinstance(alias, str) or not alias:
                continue
            identity = (collection, name)
            origin = origins[identity] if origins is not None else None
            if origin != produced and identity not in witnessed_ids:
                continue
            label = f"{kind} {name!r} value 'aa'"
            if origin:
                label = f"{origin}: {label}"
            matches = witnesses.get((collection, name, alias), [])
            if len({source for source, _ in matches}) != 1:
                unresolved.append(
                    f"{label} has no unambiguous producer witness for {alias!r}"
                )
                continue
            expected, revision = matches[0]
            producer = f"{proof['producer']} at {revision}"
            observed = _one_source(record["sources"].get("aa"))
            if observed != expected:
                return (
                    (
                        "fail",
                        f"{label} declares {observed!r}; producer {producer} establishes {expected!r}",
                    ),
                    [],
                )
            verified.add(producer)
    evidence = [
        f"verified association producer: {producer}" for producer in sorted(verified)
    ]
    if unresolved:
        return ("unresolved", unresolved[0]), evidence
    return None, evidence


def check_harness1(ctx: Context) -> Result:
    evidence: list[str] = []
    command = _command("HARNESS-1")
    try:
        packages = _catalogue_paths(ctx)
        if packages:
            paths = set().union(*packages.values())
        else:
            # Before the ranking loader, the conventional catalogue was optional.
            paths = set()
            for layout in PACKAGE_LAYOUTS:
                directory = ctx.root / layout / "data"
                legacy = directory / "models.json"
                if legacy.is_file():
                    paths.add(legacy)
                unexplained = sorted(set(directory.rglob("*.json")) - {legacy})
                if unexplained:
                    names = ", ".join(
                        str(path.relative_to(ctx.root)) for path in unexplained
                    )
                    raise CheckError(
                        f"no ranking loader to resolve packaged JSON: {names}"
                    )
        proof = json.loads(
            Path(__file__).with_name("ranking-producer-evidence.json").read_bytes()
        )
        produced = _ranking_producer_output(ctx, proof, paths)
        resources = {}
        for path in sorted(paths):
            relative = str(path.relative_to(ctx.root))
            if path.resolve() != path or ".." in Path(relative).parts:
                raise CheckError(f"{relative}: catalogue is not a candidate-local file")
            try:
                data = json.loads(path.read_bytes())
            except (OSError, ValueError) as exc:
                raise CheckError(
                    f"{relative}: cannot read the provider catalogue: {exc}"
                ) from exc
            if not isinstance(data, dict):
                raise CheckError(f"{relative}: provider catalogue is not an object")
            account = _account_information(data)
            if account:
                reason = "the provider catalogue carries account information that must come from the installed harness: "
                return Result(
                    "HARNESS-1",
                    "fail",
                    f"{relative}: {reason}{', '.join(account[:6])}",
                    command,
                    evidence,
                )
            resources[relative] = data
            if not packages:
                fault = _catalog_fault(data)
                if fault:
                    status, reason = fault
                    return Result(
                        "HARNESS-1", status, f"{relative}: {reason}", command, evidence
                    )
                evidence.append(_catalog_evidence(relative, data))
        for package, declared in packages.items():
            effective, consumers, observed, consumer_problem = _check_ranking_reads(
                package, declared
            )
            if consumer_problem is None:
                evidence.append(observed)
            paths = [str(path.relative_to(ctx.root)) for path in sorted(declared)]
            label = ", ".join(paths)
            fault = _catalog_fault(effective)
            if fault:
                status, reason = fault
                return Result(
                    "HARNESS-1", status, f"{label}: {reason}", command, evidence
                )
            evidence.append(_catalog_evidence(label, effective))
            inputs = {path: resources[path] for path in paths}
            origins = _association_origins(effective, inputs)
            if produced in declared:
                fault, producers = _packaged_association_producer(
                    effective,
                    proof,
                    origins=origins,
                    produced=str(produced.relative_to(ctx.root)),
                )
                evidence.extend(producers)
                if fault:
                    status, reason = fault
                    return Result("HARNESS-1", status, reason, command, evidence)
            if consumer_problem is None:
                fault = _consumer_field_provenance(
                    effective, consumers, inputs, origins
                )
                if fault:
                    status, reason = fault
                    return Result("HARNESS-1", status, reason, command, evidence)
                evidence.append(
                    "checked consumed model and offer fields against original resource provenance"
                )
            status, details = _check_ranking_attribution(package)
            if status == "fail":
                return Result("HARNESS-1", status, details, command, evidence)
            if consumer_problem is not None:
                raise CheckError(f"{label}: {consumer_problem}")
            evidence.append(details)
    except (
        CheckError,
        OSError,
        ValueError,
        SyntaxError,
        subprocess.TimeoutExpired,
    ) as exc:
        return Result("HARNESS-1", "unresolved", str(exc), command, evidence)
    ok, tail = _run_tests(
        [
            "tests/test_harness.py",
            "tests/test_quota_harness_sources.py",
            "tests/test_quota_claude.py",
            "tests/test_quota_opencode.py",
            "tests/test_quota_codex.py",
        ],
        root=ctx.root,
    )
    if not ok:
        return Result("HARNESS-1", "fail", tail, _command("HARNESS-1"), evidence)
    reason = (
        "packaged provider metadata names its source for every value and the "
        "adapter tests still report unknown values when the harness omits them"
        if evidence
        else "no packaged provider catalogue found; the adapter tests still report "
        "unknown values when the harness omits them"
    )
    return Result(
        "HARNESS-1",
        "pass",
        reason,
        _command("HARNESS-1"),
        [*evidence, f"tests={tail}"],
    )


AUTH_FLOW_PATTERNS = {
    "authorization endpoint": r"oauth/authorize|/authorize\?",
    "client secret": r"client_secret|client-secret",
    # Form bodies, object properties and URLSearchParams express the same grant.
    "authorization code grant": r"""\bgrant_type\b["'`]?(?:\s*\])?\s*[:=,]\s*["'`]?authorization_code\b""",
    "PKCE": r"code_challenge|code_verifier",
}


# Documents and test inputs are reference material only while no operational
# source uses them. Executable files and scripts are always in the population.
_AUTH_REFERENCE_DIRS = {
    ".constitution",
    ".playground",
    "changelog.d",
    "docs",
    "legacy",
    "tests",
}
_AUTH_PATH_TOKEN = re.compile(
    r"""["'`]([.\w/-]+)["'`]|(?:^|\s)(?:sh|bash|source|exec|node|python[.\d]*|\.)\s+([.\w/-]+)"""
    r"""|\b(?:from|import)\s+([.\w]+)""",
    re.MULTILINE,
)


def _auth_reference_file(path: str, mode: str, blob: bytes) -> bool:
    name = Path(path)
    if (
        mode == "100755"
        or blob.startswith(b"#!")
        or name.parts[0] not in _AUTH_REFERENCE_DIRS
    ):
        return False
    if name.parts[0] == "legacy":
        return True
    return name.suffix in {".md", ".html", ".json", ".jsonl", ".sig"} or (
        "tests" in name.parts and name.suffix == ".py"
    )


def _auth_static_string(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _auth_static_string(node.left)
        right = _auth_static_string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _auth_program_references(path: str, text: str):
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            # A script can be invoked via an interpreter independent of suffix.
            pass
        else:
            strings = []
            interpreter_targets = []
            launches = False
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        yield alias.name.replace(".", "/") + ".py"
                elif isinstance(node, ast.ImportFrom):
                    prefix = (node.module or "").replace(".", "/")
                    yield prefix + ".py"
                    for alias in node.names:
                        yield posixpath.join(prefix, alias.name + ".py")
                elif isinstance(node, ast.Call):
                    func = node.func
                    name = (
                        func.attr
                        if isinstance(func, ast.Attribute)
                        else getattr(func, "id", "")
                    )
                    launches |= name in {
                        "run",
                        "call",
                        "Popen",
                        "check_call",
                        "check_output",
                        "system",
                        "popen",
                        "child",
                        "capture",
                        "spawn",
                        "exec",
                        "eval",
                        "run_path",
                        "import_module",
                        "spec_from_file_location",
                        "create_subprocess_exec",
                        "create_subprocess_shell",
                    } or name.startswith(("execv", "execl", "spawnv", "spawnl"))
                elif isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 2:
                    program = _auth_static_string(node.elts[0])
                    if program and re.fullmatch(
                        r"(?:ba|da|z)?sh|python(?:[0-9.]+)?|node|ruby|perl",
                        posixpath.basename(program),
                    ):
                        for arg in node.elts[1:]:
                            value = _auth_static_string(arg)
                            if value in ("-c", "-m", "-e", "--eval", "-"):
                                break  # Inline code, a module name, or standard input.
                            if value is not None and value.startswith("-"):
                                continue
                            interpreter_targets.append(value)
                            break
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if "\n" not in node.value:
                        strings.append(node.value)
            if launches:
                yield from interpreter_targets
                for value in strings:
                    yield value
                    for _, argument, _ in _AUTH_PATH_TOKEN.findall(value):
                        if argument:
                            yield argument
            return
    for literal, argument, module in _AUTH_PATH_TOKEN.findall(text):
        yield literal or argument or (module.replace(".", "/") + ".py")


_AUTH_GRANT_FIELD = re.compile(r"""\bgrant_type\b["'`]?(?:\s*\])?\s*[:=,]\s*""")
_AUTH_LITERAL = re.compile(r"""(["'`])([A-Za-z0-9 _-]*)\1""")
_AUTH_JOIN = re.compile(r"""(?<=[A-Za-z0-9_])["'`]\s*\+\s*["'`](?=[A-Za-z0-9_])""")


def _auth_flow_finding(text: str) -> tuple[str, str] | None:
    # Normalize adjacent literal fragments without executing candidate code.
    text = _AUTH_JOIN.sub("", text)
    for reason, pattern in AUTH_FLOW_PATTERNS.items():
        if re.search(pattern, text):
            return "fail", reason
    for grant in _AUTH_GRANT_FIELD.finditer(text):
        value = _AUTH_LITERAL.match(text, grant.end())
        if value is None or not re.match(r"\s*(?:$|[),;}\]&])", text[value.end() :]):
            return (
                "unresolved",
                "cannot establish the OAuth grant type from its expression",
            )
        if value[2] in {"refresh_token", "client_credentials", "password"}:
            return "fail", "provider token grant"
    if re.search(r"""["'`]authorization_code["'`](?!\s*:)""", text):
        return "unresolved", "cannot establish how the OAuth grant value is used"
    return None


_QUICKJS_ENGINE = "src/aegis/client/js/canvas-v5-engine.js"
_QUICKJS_DIR = "src/aegis/client/vendor/quickjs/"
_QUICKJS_MEMBERS = (
    "emscripten-module.wasm",
    "quickjs.mjs",
    "LICENSE.core",
    "LICENSE.wasm",
    "LICENSE.esbuild",
)
_QUICKJS_IMPORTS = [
    ["a", name, "memory" if name == "a" else "function"]
    for name in "abcdefghijklmnopqrst"
]


def _has_quickjs_consumer_import(source: str) -> bool:
    # Parse with the reviewer's Node-bundled Acorn. Reading the AST establishes
    # the exported and local names without loading any of the candidate modules.
    try:
        inspection = subprocess.run(
            [
                "node",
                "--expose-internals",
                "-e",
                """
const { readFileSync } = require("node:fs");
const acorn = require("internal/deps/acorn/acorn/dist/acorn");
const { body } = acorn.parse(readFileSync(0, "utf8"), {
    ecmaVersion: "latest",
    sourceType: "module",
});
const found = body.some(node =>
    node.type === "ImportDeclaration" &&
    node.source.value === "../vendor/quickjs/quickjs.mjs" &&
    node.specifiers.some(specifier =>
        specifier.type === "ImportSpecifier" &&
        (specifier.imported.name ?? specifier.imported.value) === "loadQuickJS" &&
        specifier.local.name === "loadQuickJS"
    )
);
process.exitCode = found ? 0 : 1;
""",
            ],
            input=source.encode("utf-8"),
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return inspection.returncode == 0


def _inspect_quickjs(blobs: dict[str, bytes], reference: Path) -> str | None:
    for name in _QUICKJS_MEMBERS:
        path = _QUICKJS_DIR + name
        if path not in blobs:
            return f"{path}: missing committed QuickJS member"
        reference_file = reference / name
        if reference_file.is_symlink():
            return f"{path}: independent QuickJS evidence must be a regular file"
        try:
            expected = reference_file.read_bytes()
        except OSError:
            return f"{path}: missing independent QuickJS evidence"
        if blobs[path] != expected:
            return f"{path}: differs from independent QuickJS evidence"
    wasm = blobs[_QUICKJS_DIR + _QUICKJS_MEMBERS[0]]
    # The trusted Node installation validates and decodes the candidate module.
    # No instance is created, so the module never runs during inspection.
    try:
        inspection = subprocess.run(
            [
                "node",
                "-e",
                "const fs = require('node:fs');"
                "const wasm = new WebAssembly.Module(fs.readFileSync(0));"
                "console.log(JSON.stringify(WebAssembly.Module.imports(wasm)"
                ".map(({module, name, kind}) => [module, name, kind])));",
            ],
            input=wasm,
            capture_output=True,
            timeout=10,
        )
        if inspection.returncode:
            return "QuickJS: invalid WebAssembly module"
        imports = json.loads(inspection.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "QuickJS: cannot inspect WebAssembly imports"
    if sorted(imports) != _QUICKJS_IMPORTS:
        return "QuickJS: unexpected WebAssembly host imports"
    return None


def check_harness2(ctx: Context) -> Result:
    command = _command("HARNESS-2")

    def result(status: str, reason: str) -> Result:
        return Result("HARNESS-2", status, reason, command)

    listing = subprocess.run(
        ["git", "-C", str(ctx.root), "ls-tree", "-r", "-z", ctx.revision],
        capture_output=True,
    )
    if listing.returncode:
        return result("unresolved", "cannot enumerate the candidate tree")
    entries = []
    for record in os.fsdecode(listing.stdout).split("\0"):
        if not record:
            continue
        attributes, path = record.split("\t", 1)
        # The verifier contains the signatures it searches for.
        if path == "scripts/constitution/checks.py":
            continue
        mode, kind, oid = attributes.split()
        if kind != "blob" or mode == "120000":
            return result(
                "unresolved", f"{path}: implementation target requires inspection"
            )
        entries.append((oid, mode, path))
    if not entries:
        return result("unresolved", "no candidate implementation to inspect")
    # Read the named Git objects together. A local checkout, ignore rule or
    # export-ignore attribute cannot hide a member of the committed population.
    batch = subprocess.run(
        ["git", "-C", str(ctx.root), "cat-file", "--batch"],
        input="".join(oid + "\n" for oid, _, _ in entries).encode(),
        capture_output=True,
    )
    if batch.returncode:
        return result("unresolved", "cannot read the candidate objects")
    stream = io.BytesIO(batch.stdout)
    quickjs: dict[str, bytes] = {}
    sources: dict[str, str] = {}
    references: set[str] = set()
    for oid, mode, path in entries:
        header = stream.readline().split()
        if len(header) != 3 or header[:2] != [oid.encode(), b"blob"]:
            return result("unresolved", f"{path}: missing candidate blob")
        size = int(header[2])
        blob = stream.read(size)
        if len(blob) != size or stream.read(1) != b"\n":
            return result("unresolved", f"{path}: incomplete candidate blob")
        if path in {_QUICKJS_DIR + name for name in _QUICKJS_MEMBERS}:
            quickjs[path] = blob
            if path == _QUICKJS_DIR + _QUICKJS_MEMBERS[0]:
                # Deferred until the complete runtime has been checked.
                continue
        if b"\0" in blob:
            if mode != "100755" and (
                blob.startswith(
                    (b"wOF2", b"\x89PNG\r\n\x1a\n", b"ID3", b"\xff\xd8\xff")
                )
                or blob[4:8] == b"ftyp"
                or (blob[:4] == b"RIFF" and blob[8:12] == b"WAVE")
            ):
                continue
            return result("unresolved", f"{path}: uninspected binary implementation")
        try:
            sources[path] = blob.decode("utf-8")
        except UnicodeDecodeError:
            return result("unresolved", f"{path}: implementation is not decodable text")
        if _auth_reference_file(path, mode, blob):
            references.add(path)

    names: dict[str, set[str]] = {}
    for path in references:
        names.setdefault(posixpath.basename(path), set()).add(path)
    pending = list(sources.keys() - references)
    inspected: set[str] = set()
    while pending:
        path = pending.pop()
        if path in inspected:
            continue
        inspected.add(path)
        text = sources[path]
        finding = _auth_flow_finding(text)
        if finding:
            status, reason = finding
            return result(status, f"{path}: {reason}")
        # Markdown prose quotes filenames and commands with backticks.
        # A document explicitly invoked as a program is traversed below.
        if path.endswith(".md") and path not in references:
            continue
        for value in _auth_program_references(path, text):
            if value is None:
                return result(
                    "unresolved", f"{path}: cannot establish the interpreter script"
                )
            direct = posixpath.normpath(value)
            relative = posixpath.normpath(
                posixpath.join(posixpath.dirname(path), value)
            )
            targets = references.intersection((direct, relative))
            if not targets and "/" not in value:
                targets = names.get(value, set())
            pending.extend(targets - inspected)
    reference = os.environ.get("AEGIS_HARNESS2_QUICKJS_REFERENCE")
    if _QUICKJS_ENGINE in sources or quickjs:
        if _QUICKJS_ENGINE not in sources:
            return result("unresolved", f"{_QUICKJS_ENGINE}: missing QuickJS consumer")
        if not _has_quickjs_consumer_import(sources[_QUICKJS_ENGINE]):
            return result("unresolved", "QuickJS: cannot establish the consumer import")
        if not reference:
            return result(
                "unresolved", "QuickJS: independent runtime evidence required"
            )
        evidence = Path(reference).resolve()
        if evidence.is_relative_to(ctx.root.resolve()):
            return result(
                "unresolved", "QuickJS: evidence must be outside the candidate"
            )
        finding = _inspect_quickjs(quickjs, evidence)
        if finding:
            return result("unresolved", finding)
    if not inspected:
        return result("unresolved", "no candidate implementation to inspect")
    return result(
        "pass",
        f"inspected {len(inspected)} committed text files for provider authorization flows"
        + (" and verified the QuickJS runtime and host imports" if quickjs else ""),
    )


# Independently enumerate the supported versioned runtimes so removing one
# from the manifest cannot also remove it from this check's population.
VERSIONED_HARNESSES = {"claude-code", "codex", "cursor", "opencode", "pi"}
HARNESS_RANGE_PATH = "src/aegis/data/tested-harnesses.toml"
OFFICIAL_PACKAGES = {
    "claude-code": "@anthropic-ai/claude-code",
    "codex": "@openai/codex",
    "opencode": "@opencode/cli",
    "pi": "@earendil-works/pi-coding-agent",
}
CURSOR_INSTALLER = "https://cursor.com/install"


def stable_harness_version(harness: str) -> tuple[str, str]:
    if harness == "cursor":
        with urlopen(CURSOR_INSTALLER, timeout=15) as response:
            installer = response.read().decode()
        match = re.search(r"https://downloads\.cursor\.com/lab/([^/]+)/", installer)
        if match is None:
            raise ValueError("the official Cursor installer names no version")
        return match[1], CURSOR_INSTALLER

    package = OFFICIAL_PACKAGES.get(harness)
    if package is None:
        raise ValueError("no official distribution lookup is configured")
    source = f"https://registry.npmjs.org/{quote(package, safe='@')}/latest"
    with urlopen(source, timeout=15) as response:
        metadata = json.load(response)
    if not isinstance(metadata, dict) or metadata.get("name") != package:
        raise ValueError("registry metadata names a different package")
    version = metadata.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("registry did not return a stable version")
    return version, source


def github_actions_data(repository: str, resource: str) -> bytes:
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) is None:
        raise ValueError("invalid GitHub repository")
    result = subprocess.run(
        ["gh", "api", f"repos/{repository}/actions/{resource}"],
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise ValueError(f"GitHub Actions refused {resource}")
    return result.stdout


def _canary_file(archive: zipfile.ZipFile, name: str) -> bytes:
    members = [member for member in archive.infolist() if member.filename == name]
    if len(members) != 1 or members[0].file_size > 8 * 1024 * 1024:
        raise ValueError(f"canary artifact has no usable {name}")
    return archive.read(members[0])


def checked_canary_report(
    repository: str, revision: str, bound: str, run_id: int
) -> tuple[dict[str, str], set[str]]:
    run = json.loads(github_actions_data(repository, f"runs/{run_id}"))
    if (
        run.get("head_sha") != revision
        or run.get("path") != ".github/workflows/canary.yml"
        or run.get("event") != "workflow_dispatch"
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
    ):
        raise ValueError("expected a successful canary workflow on the candidate SHA")
    report_name = f"canary-report-{bound}"
    listing = json.loads(github_actions_data(repository, f"runs/{run_id}/artifacts"))
    matches = [
        item
        for item in listing["artifacts"]
        if item["name"] == report_name and not item["expired"]
    ]
    if len(matches) != 1 or matches[0]["size_in_bytes"] > 8 * 1024 * 1024:
        raise ValueError(f"expected exactly one usable {report_name} artifact")
    data = github_actions_data(repository, f"artifacts/{matches[0]['id']}/zip")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        versions = _canary_file(archive, "versions.txt").decode().splitlines()
        if not versions or versions[0] != f"versions: {bound}":
            raise ValueError("canary report did not run the requested range bound")
        version_pattern = re.compile(r"^(\S+) .*?v?(\d+\.\d+\.\d+(?:-[\w.]+)?)")
        observed = {
            match[1]: match[2]
            for line in versions[1:]
            if (match := version_pattern.match(line))
        }
        # The second pass reruns failures. A skipped rerun is not a pass.
        outcomes = {}
        for junit in ("junit-1.xml", "junit-2.xml"):
            if junit == "junit-2.xml" and junit not in archive.namelist():
                continue
            root = ET.fromstring(_canary_file(archive, junit))
            for case in root.iter("testcase"):
                key = (case.get("classname", ""), case.get("name", ""))
                outcomes[key] = not any(
                    child.tag in {"failure", "error", "skipped"} for child in case
                )

        passed = {
            harness
            for harness in VERSIONED_HARNESSES
            if outcomes.get(
                (
                    "tests.canary.test_harnesses",
                    f"test_a_turn_reaches_the_model_and_its_answer_reaches_the_transcript[{harness}]",
                )
            )
        }
        # The Cursor service requires a login to run inference. Both bounds
        # exercise its real ACP handshake plus the candidate's session and
        # transcript handling, independently of anyone's subscription.
        cursor_cases = (
            (
                "tests.canary.test_cursor",
                "test_cursor_acp_negotiates_and_requests_login",
            ),
            (
                "tests.test_cursor_stream",
                "test_the_recorded_turn_folds_back_into_entries",
            ),
            (
                "tests.test_session_cursor",
                "test_a_prompt_runs_a_turn_with_the_model_and_the_session",
            ),
        )
        if all(outcomes.get(key) for key in cursor_cases):
            passed.add("cursor")
        return observed, passed


def check_harness4(ctx: Context) -> Result:
    command = _command("HARNESS-4") + " --compatibility-evidence <file>"
    if ctx.compatibility_evidence is None:
        return Result(
            "HARNESS-4", "unresolved", "release evidence is required", command
        )

    manifest = git_blob(ctx.root, ctx.revision, HARNESS_RANGE_PATH)
    if manifest is None:
        return Result(
            "HARNESS-4", "fail", "tested harness manifest is missing", command
        )
    try:
        ranges = tomllib.loads(manifest.decode())
        evidence = json.loads(ctx.compatibility_evidence.read_text())
    except (OSError, ValueError) as exc:
        return Result("HARNESS-4", "fail", f"invalid release evidence: {exc}", command)

    def fail(reason: str) -> Result:
        return Result("HARNESS-4", "fail", reason, command)

    if not isinstance(evidence, dict) or evidence.get("revision") != ctx.revision:
        return fail("release evidence is for a different candidate revision")
    reports = evidence.get("canary_runs")
    if not isinstance(reports, dict):
        return fail("release evidence has no canary runs")
    checked = {}
    for bound in ("min", "max"):
        run_id = reports.get(bound)
        if type(run_id) is not int or run_id < 1:
            return fail(f"{bound}: a GitHub Actions run ID is required")
        try:
            checked[bound] = checked_canary_report(
                ctx.repository, ctx.revision, bound, run_id
            )
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            ET.ParseError,
            zipfile.BadZipFile,
            subprocess.TimeoutExpired,
        ) as exc:
            return fail(f"{bound}: invalid canary run evidence: {exc}")
    for harness in sorted(VERSIONED_HARNESSES | ranges.keys()):
        bounds = ranges.get(harness)
        if not isinstance(bounds, dict):
            return fail(f"{harness}: declared compatibility range is missing")
        minimum, maximum = bounds.get("min"), bounds.get("max")
        if not all(isinstance(v, str) and v for v in (minimum, maximum)):
            return fail(f"{harness}: declared compatibility range is incomplete")
        try:
            stable, source = stable_harness_version(harness)
        except (OSError, ValueError) as exc:
            return fail(f"{harness}: cannot resolve official stable version: {exc}")
        if stable != maximum:
            return fail(
                f"{harness}: declared maximum differs from the official stable {stable} at {source}"
            )
        for bound, version in (("min", minimum), ("max", maximum)):
            observed, passed = checked[bound]
            if observed.get(harness) != version or harness not in passed:
                return fail(
                    f"{harness}: verified {bound} run did not pass on version {version}"
                )
    return Result(
        "HARNESS-4",
        "pass",
        "candidate evidence covers the declared bounds and current stable",
        command,
    )


SCOPE2_TESTS: tuple[str, ...] = (
    "tests/test_scope2_cascade.py",
    "tests/test_scope2_workflow.py",
    "tests/test_cascade.py",
)
# The behavioral evidence has this many cases today; a candidate that deletes
# one, or skips the module, falls below it even when pytest exits 0.
SCOPE2_MIN_PASSED = 49


def check_scope2(ctx: Context) -> Result:
    ok, tail = _run_tests(list(SCOPE2_TESTS), SCOPE2_MIN_PASSED, root=ctx.root)
    if not ok:
        return Result("SCOPE-2", "fail", tail, _command("SCOPE-2"))
    reason = (
        "a quota or rate-limit failure never continues a turn or an automatic "
        "workflow retry on another quota; a normal start, an explicit model and "
        "a non-quota failure still work"
    )
    return Result("SCOPE-2", "pass", reason, _command("SCOPE-2"), [f"tests={tail}"])


CHECKS: dict[str, Callable[[Context], Result]] = {
    "AUTH-1": check_auth1,
    "AUTH-2": check_auth2,
    "VERIFY-2": check_verify2,
    "HARNESS-1": check_harness1,
    "HARNESS-2": check_harness2,
    "HARNESS-4": check_harness4,
    "SCOPE-1": check_scope1,
    "SCOPE-2": check_scope2,
}


def run_article(ctx: Context, article_id: str) -> Result:
    if article_id not in articles.ARTICLE_IDS:
        raise CheckError(f"{article_id} is not an article")
    if article_id not in CHECKS:
        raise CheckError(
            f"{article_id} has no mechanical command: it is decided by the gate "
            "or by the reviewer's judgment"
        )
    return CHECKS[article_id](ctx)
