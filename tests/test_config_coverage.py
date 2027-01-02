"""Every key .aegis.yaml takes has a place in the Settings form (#527).

The keys come from the readers' own declarations (TOP_KEYS, AGENT_KEYS, the
blocks' defaults), so a key added to a reader fails these tests until the
form's document carries it and the page has a control for it. A new top-level
block fails ``reader_keys`` until its keys are listed here.
"""

import re
from pathlib import Path

from ruamel.yaml import YAML

from aegis import config
from aegis.config import doc_from, validate, write
from aegis.mcp_servers import HTTP_KEYS, STDIO_KEYS
from aegis.net.config import KEYS as NET_KEYS
from aegis.term_profiles import PROFILE_KEYS

JS = Path(__file__).parents[1] / "src" / "aegis" / "client" / "js" / "settings.js"

# Spelled another way in the file, edited by the control of the key it names.
ALIASES = {"agents.*.provider": "agents.*.harness"}
# Keys the form leaves out on purpose. hosts holds what differs per server, and
# the form edits the shared layer every server reads (#950). attest is per
# server too: its key path and server name cannot be shared through git, and
# `aegis doctor` validates the block.
HOST_ONLY = {"hosts.*", "attest.*"}

# A file that sets every key, none to its default.
FULL = """\
default_agent: opus
exit_via: far
agents:
  opus: {exit: "off", harness: claude-code, model: opus, effort: high, permission: full, priming: Be brief., description: Complex implementation., keep_harness_tools: [Agent], mcp: [notes, phone], harness_tools: false, isolated: true, primer: false, notices: false, tools: {deny: [workflows], queues: [general], agents: [quick]}, knowledge: {hint: false, skills: {allow: [x]}, memories: {deny: [user-*]}}, quota: {claude: {weekly_all: {used: 80, projected: 90, stop: 97}}, on_closed: refuse, advice: File it.}, budget: [{usd: 2, per: session}, {tokens: 2000000, per: 24h}]}
  quick: {harness: claude-code, models: [haiku, sonnet], effort: low, permission: read}
queues:
  general: {agent: opus, description: General work., priority: 3, quiet: false, quota: {opencode-go: {weekly: pace}, on_closed: reject}, max_pending: 50}
max_workers: 7
model_ranking: false
recap: {agent: quick}
btw: {agent: opus}
group_names: {agent: opus}
context: {handoff_at: 200000, cold_after: 1800, cold_min: 50000}
session_memory_max: 3G
terminal_memory_max: 1G
terminals:
  api: {cmd: uvicorn app:app, cwd: app, restart: on-failure, env: {PORT: "8000"}, access: {ops: read}}
mcp:
  notes: {url: "http://notes/mcp", headers: {Authorization: "Bearer ${NOTES_TOKEN}"}}
  phone: {command: uv, args: [run, phone], env: {PHONE_STATE: /var/phone}}
park: {claude-code: 1200, opencode: 600, codex: 900}
network:
  enabled: false
  interval: 30
  trace_interval: 600
  speed_interval: 0
  speed_bytes: 500000
  timeout: 5
  speed_timeout: 20
  anchors: ["9.9.9.9:443"]
host: {hide_mounts: [/srv/scratch], add_mounts: [/tank]}
workflows: {max_agents: {total: 6, opus: 3}}
usage:
  owners: {aegis: acme-co}
  owner_names: {acme-co: Acme}
  subscriptions: {a1b2: {name: claude-max, fee: 200, renews: 14}}
harness_versions: {person: warn, agent: "off", startup: "off", accepted: {opencode: ["2.0.33"]}}
nudges: {silent_s: false, plan_min: 20}
knowledge:
  embeddings: minishlab/potion-multilingual-128M
  know_how: false
  sources: [{root: docs, format: markdown, include: ['**/*.md'], exclude: [drafts]}]
quota: {projection: {half_life: {5h: 45m, week: 12h, month: 2d}}}
notices:
  disk: {on: 80, critical: 95, clear: 70}
  memory: {on: 85, critical: 92, clear: 80, psi_full: 10}
  cpu: {on: 60, clear: 40}
  quota: false
  status: {lines: 3}
  monitors: {stall_min: 20, broken_checks: 5, overdue_min: 15, wake: false}
  feeds: {wake: false}
  plan: {stale_min: 5}
  silence: {min: 10}
  queues: false
  held: false
  guard: false
  budget: false
"""


def reader_keys() -> list[str]:
    """Every key path the readers take; ``*`` stands for a name."""
    notices = []
    for kind, default in config._notices_defaults().items():
        if isinstance(default, dict) and default:
            notices += [f"{kind}.{k}" for k in default]
        else:
            notices.append(kind)  # only on or off
    blocks = {
        "agents": [f"*.{k}" for k in config.AGENT_KEYS],
        "queues": [f"*.{k}" for k in config.QUEUE_KEYS],
        "terminals": [f"*.{k}" for k in PROFILE_KEYS],
        "mcp": [f"*.{k}" for k in HTTP_KEYS + STDIO_KEYS],
        "park": ["*"],  # a harness's name
        "workflows": ["max_agents"],
        "usage": list(config.USAGE_DEFAULTS),
        "harness_versions": list(config.HV_DEFAULTS),
        "context": list(config.CONTEXT_DEFAULTS),
        "nudges": list(config.NUDGES_DEFAULTS),
        "knowledge": list(config.KNOWLEDGE_DEFAULTS),
        "quota": [f"projection.half_life.{n}" for n in config.QUOTA_SPANS],
        "network": list(NET_KEYS),
        "host": ["hide_mounts", "add_mounts"],
        "notices": notices,
        "recap": ["agent"],
        "btw": ["agent"],
        "group_names": ["agent"],
        "hosts": ["*"],  # a server's name
        "attest": ["*"],  # aliases, the server name and the key path
    }
    scalars = {
        "default_agent",
        "exit_via",
        "session_memory_max",
        "terminal_memory_max",
        "max_workers",
        "model_ranking",
    }
    out = []
    for top in config.TOP_KEYS:
        if top in scalars:
            out.append(top)
            continue
        assert top in blocks, f"{top}: a block this test does not know; list its keys"
        out += [f"{top}.{k}" for k in blocks[top]]
    return [k for k in out if k not in HOST_ONLY]


def paths(node: object, prefix: str = "") -> set[str]:
    """The key paths a parsed file sets, a name under a named block as ``*``."""
    if not isinstance(node, dict):
        return {prefix}
    out = set()
    for k, v in node.items():
        named = prefix in ("agents", "queues", "terminals", "park", "mcp")
        p = f"{prefix}.{'*' if named else k}" if prefix else str(k)
        leaf = p in (
            "workflows.max_agents",
            "harness_versions.accepted",
            "usage.owners",
            "usage.owner_names",
            "usage.subscriptions",
            "agents.*.tools",
            "agents.*.quota",
            "agents.*.knowledge",
            "queues.*.quota",
        ) or (p.startswith(("terminals.*.", "mcp.*.")) and p.count(".") == 2)
        out |= {p} if leaf else paths(v, p)
    return out


def safe(text: str) -> dict:
    return YAML(typ="safe").load(text)


def test_the_full_file_sets_every_key():
    assert set(reader_keys()) - set(ALIASES) - paths(safe(FULL)) == set()


def test_the_form_document_carries_every_key(tmp_path):
    """Written from nothing, the form's document of FULL is FULL."""
    doc = doc_from(safe(FULL))
    assert validate(doc) == []
    p = tmp_path / ".aegis.yaml"
    assert write(p, doc, None) == []
    assert safe(p.read_text()) == safe(FULL)


def test_every_key_has_a_control_in_settings(tmp_path):
    """A key is drawn from the wire's schema, or named in settings.js."""
    (tmp_path / ".aegis.yaml").write_text(FULL)
    schema = {f["key"] for f in config.Config(tmp_path).current().wire()["schema"]}
    # Each word of each string literal: a control may name two keys.
    named = {
        w for lit in re.findall(r'"([^"\n]*)"', JS.read_text()) for w in lit.split()
    }
    missing = [k for k in reader_keys() if ALIASES.get(k, k) not in schema | named]
    assert missing == []


def test_source_defaults_match_settings_and_explicit_empty_list_disables_them(tmp_path):
    snapshot = config.Config(tmp_path).current()
    field = next(
        f for f in snapshot.wire()["schema"] if f["key"] == "knowledge.sources"
    )
    roots = [source.root for source in snapshot.knowledge["sources"]]
    assert roots == [".claude/skills", ".codex/skills"]
    assert field["default"] == [{"root": root, "format": "skill"} for root in roots]

    (tmp_path / ".aegis.yaml").write_text("knowledge: {sources: []}\n")
    snapshot = config.Config(tmp_path).current()
    assert snapshot.knowledge["sources"] == ()
    assert snapshot.wire()["doc"]["settings"]["knowledge.sources"] == []
