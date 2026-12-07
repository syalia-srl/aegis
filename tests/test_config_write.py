from pathlib import Path

import pytest
from ruamel.yaml import YAML

from aegis.config import (
    AgentDoc,
    AgentRef,
    ConfigDoc,
    QueueDoc,
    doc_from,
    load,
    stamp_of,
    validate,
    write,
)
from aegis.ops import OpError

# The Workspace's own .aegis.yaml as of 2026-10-08: comments, the string
# `provider:` form, a pinned model.
WORKSPACE = """\
agents:
  opus:
    provider: claude-code
    model: opus
    effort: high
    permission: full
  # Cheap read-only profile for small one-shot sessions. Pinned rather than
  # the `haiku` alias so its cost does not drift with the CLI.
  haiku:
    provider: claude-code
    model: claude-haiku-4-5-20251001
    effort: low
    permission: read
  # Background research and bulk work on Alex's OpenCode Go allowance.
  deepseek:
    provider: opencode
    model: opencode-go/deepseek-v4-pro
    effort: high
    permission: full
default_agent: opus
queues:
  general:
    agent: opus
    max_parallel: 5
  deepseek:
    agent: deepseek
    max_parallel: 6
"""


def setup(tmp_path: Path, text: str) -> tuple[Path, ConfigDoc]:
    p = tmp_path / ".aegis.yaml"
    p.write_text(text)
    return p, doc_from(YAML(typ="safe").load(text))


def safe(p: Path) -> dict:
    return YAML(typ="safe").load(p.read_text())


def test_comments_forms_and_untouched_agents_survive_an_edit(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    doc.agents[0].effort = "max"
    assert write(p, doc, stamp_of(p)) == []
    text = p.read_text()
    assert "# Cheap read-only profile" in text and "# Background research" in text
    assert "harness:" not in text, "the provider: form is kept"
    data = safe(p)
    assert data["agents"]["opus"] == {
        "provider": "claude-code",
        "model": "opus",
        "effort": "max",
        "permission": "full",
    }
    assert data["agents"]["haiku"]["model"] == "claude-haiku-4-5-20251001"
    assert text.replace("effort: max", "effort: high", 1) == WORKSPACE


def test_the_nested_provider_form_is_edited_where_its_fields_are(tmp_path):
    p, doc = setup(
        tmp_path,
        "agents:\n  n:\n    provider: {name: claude-code, model: haiku, effort: low, permission: read}\n",
    )
    doc.agents[0].model = "opus"
    assert write(p, doc, stamp_of(p)) == []
    assert safe(p)["agents"]["n"] == {
        "provider": {
            "name": "claude-code",
            "model": "opus",
            "effort": "low",
            "permission": "read",
        }
    }


def test_unknown_keys_are_kept(tmp_path):
    p, doc = setup(tmp_path, "scheduler: {tick_seconds: 5}\n" + WORKSPACE)
    assert write(p, doc, stamp_of(p)) == []
    assert safe(p)["scheduler"] == {"tick_seconds": 5}


def test_added_removed_and_emptied_sections(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    doc.agents = [a for a in doc.agents if a.name != "haiku"]
    doc.agents.append(
        AgentDoc(
            name="new",
            harness="claude-code",
            model="sonnet",
            effort="low",
            permission="read",
        )
    )
    doc.queues = []
    assert write(p, doc, stamp_of(p)) == []
    data = safe(p)
    assert list(data["agents"]) == ["opus", "deepseek", "new"]
    assert data["agents"]["new"] == {
        "harness": "claude-code",
        "model": "sonnet",
        "effort": "low",
        "permission": "read",
    }
    assert "queues" not in data


def test_a_multiline_priming_is_a_literal_block(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    doc.agents[0].priming = "You review.\nRank by severity.\n"
    assert write(p, doc, stamp_of(p)) == []
    assert "priming: |" in p.read_text()
    assert safe(p)["agents"]["opus"]["priming"] == "You review.\nRank by severity.\n"


def test_a_stale_stamp_is_refused_and_nothing_is_written(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    old = stamp_of(p)
    p.write_text(WORKSPACE + "# edited in an editor\n")
    before = p.read_bytes()
    with pytest.raises(OpError) as e:
        write(p, doc, old)
    assert e.value.code == "stale"
    assert p.read_bytes() == before


def test_expecting_no_file_when_one_exists_is_stale(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    with pytest.raises(OpError) as e:
        write(p, doc, None)
    assert e.value.code == "stale"


def test_a_write_over_a_broken_file_is_refused(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text("agents: [1, 2\n")
    before = p.read_bytes()
    with pytest.raises(OpError) as e:
        write(p, ConfigDoc(), stamp_of(p))
    assert e.value.code == "bad_config"
    assert p.read_bytes() == before


def test_an_invalid_document_writes_nothing_and_names_each_row(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    doc.agents[0].effort = "huge"
    doc.queues.append(QueueDoc(name="orphan", agent="nobody", priority=-1))
    doc.default_agent = "ghost"
    before = p.read_bytes()
    problems = write(p, doc, stamp_of(p))
    assert p.read_bytes() == before
    assert {f.row for f in problems} == {
        "agents.opus",
        "queues.orphan",
        "default_agent",
    }
    assert all(f.level == "error" for f in problems)


def test_validate_refuses_duplicates_and_blank_names(tmp_path):
    same = AgentDoc(
        name="a", harness="claude-code", model="opus", effort="high", permission="full"
    )
    rows = [
        f.where
        for f in validate(
            ConfigDoc(agents=[same, same, same.model_copy(update={"name": " "})])
        )
    ]
    assert "agents.a" in rows and "agents. " in rows


def test_a_new_file_is_created_from_nothing(tmp_path):
    p = tmp_path / ".aegis.yaml"
    doc = ConfigDoc(
        agents=[
            AgentDoc(
                name="opus",
                harness="claude-code",
                model="opus",
                effort="high",
                permission="full",
            )
        ],
        default_agent="opus",
        queues=[QueueDoc(name="general", agent="opus", priority=3)],
        max_workers=5,
    )
    assert write(p, doc, None) == []
    assert p.read_text().startswith("# aegis configuration.")
    data = safe(p)
    assert list(data) == ["default_agent", "agents", "queues", "max_workers"]
    assert doc_from(data) == doc


@pytest.mark.parametrize(
    "text", ["- just\n- a list\n", "agents: !custom {a: 1}\n", "# only a comment\n"]
)
def test_a_write_over_a_file_the_server_cannot_read_is_refused(tmp_path, text):
    # The writer refuses exactly what the reader refuses (config.load): a
    # non-mapping top level, a tag the safe loader rejects, a comment-only file.
    p = tmp_path / ".aegis.yaml"
    p.write_text(text)
    with pytest.raises(OpError) as e:
        write(p, ConfigDoc(), stamp_of(p))
    assert e.value.code == "bad_config"
    assert p.read_text() == text


POOL = WORKSPACE + "# the pool\nworkflows:\n  max_agents: {total: 6, opus: 2}\n"


def test_the_workflow_pool_reads_writes_and_clears(tmp_path):
    p, doc = setup(tmp_path, POOL)
    assert doc.max_agents == {"total": 6, "opus": 2}
    doc.max_agents = {"total": 8, "opus": 2, "haiku": 1}
    assert write(p, doc, stamp_of(p)) == []
    assert safe(p)["workflows"] == {"max_agents": {"total": 8, "opus": 2, "haiku": 1}}
    assert "# the pool" in p.read_text()
    doc.max_agents = {}
    assert write(p, doc, stamp_of(p)) == []
    assert "workflows" not in safe(p)


def test_an_untouched_pool_is_written_as_it_was(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE + "workflows: {max_agents: 6}\n")
    assert doc.max_agents == {"total": 6}
    assert write(p, doc, stamp_of(p)) == []
    assert "workflows: {max_agents: 6}" in p.read_text()


def test_the_pool_names_agents_and_stays_under_its_total(tmp_path):
    _, doc = setup(tmp_path, WORKSPACE)
    doc.max_agents = {"total": 2, "gpt": 1, "opus": 3}
    assert {f.row: f.message for f in validate(doc)} == {
        "workflows.gpt": "no agent named 'gpt'",
        "workflows.opus": "opus 3 is above total 2",
    }


def test_a_broken_pool_is_kept_through_a_write(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE + "workflows: {max_agents: lots}\n")
    assert doc.max_agents == {}
    doc.default_agent = "haiku"
    assert write(p, doc, stamp_of(p)) == []
    assert "max_agents: lots" in p.read_text()


def test_harness_versions_round_trip_keeps_comments(tmp_path):
    text = WORKSPACE + "harness_versions:\n  person: warn  # we track betas\n"
    p, doc = setup(tmp_path, text)
    assert doc.harness_versions.person == "warn"
    doc.harness_versions.accepted = {"codex": ["0.170.0"]}
    assert write(p, doc, stamp_of(p)) == []
    out = p.read_text()
    assert "# we track betas" in out and "# Background research" in out
    assert safe(p)["harness_versions"] == {
        "person": "warn",
        "accepted": {"codex": ["0.170.0"]},
    }
    doc = doc_from(safe(p))
    doc.harness_versions.person = "ask"
    doc.harness_versions.accepted = {}
    assert write(p, doc, stamp_of(p)) == []
    assert "harness_versions" not in safe(p), "every field at its default"


def test_harness_versions_agent_ask_is_a_finding(tmp_path):
    _, doc = setup(tmp_path, WORKSPACE)
    doc.harness_versions.agent = "ask"
    (f,) = validate(doc)
    assert f.where == "harness_versions" and "nobody is there to answer" in f.message


def test_accept_version_twice_leaves_one_entry(tmp_path):
    from aegis.config import accept_version

    p, _ = setup(tmp_path, WORKSPACE)
    accept_version(p, "claude-code", "2.1.301")
    accept_version(p, "claude-code", "2.1.301")
    assert safe(p)["harness_versions"] == {"accepted": {"claude-code": ["2.1.301"]}}
    assert "# Background research" in p.read_text()


def test_accept_version_ignores_findings_elsewhere(tmp_path):
    from aegis.config import accept_version

    p, _ = setup(tmp_path, WORKSPACE + "  broken: {agent: opus}\n")
    accept_version(p, "codex", "0.170.0")
    assert safe(p)["harness_versions"] == {"accepted": {"codex": ["0.170.0"]}}


def test_accept_version_on_an_unparseable_file_raises(tmp_path):
    from aegis.config import accept_version

    p = tmp_path / ".aegis.yaml"
    p.write_text("agents: [1, 2\n")
    with pytest.raises(OpError) as e:
        accept_version(p, "claude-code", "2.1.301")
    assert e.value.code == "bad_config"


def test_accept_version_on_an_unwritable_folder_raises_an_op_error(tmp_path):
    from aegis.config import accept_version

    d = tmp_path / "ro"
    d.mkdir()
    p, _ = setup(d, WORKSPACE)
    d.chmod(0o555)
    try:
        with pytest.raises(OpError) as e:
            accept_version(p, "claude-code", "2.1.301")
        assert e.value.code == "unwritable"
    finally:
        d.chmod(0o755)


def test_settings_save_keeps_model_and_models_shapes_and_comments(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(
        "agents:\n  o:\n    provider: claude-code\n    model: opus  # pinned\n    effort: high\n    permission: full\n"
        "  free:\n    provider: opencode\n    models:\n      - opencode/a\n      - opencode/b\n    effort: high\n    permission: full\n"
    )
    doc = doc_from(load(p)[0])
    assert write(p, doc, stamp_of(p)) == []
    text = p.read_text()
    assert (
        "model: opus  # pinned" in text
        and "models:\n      - opencode/a\n      - opencode/b" in text
    )


ONE_MODEL_LIST = (
    "agents:\n  free:\n    provider: opencode\n    models: [opencode/a]\n"
    "    effort: high\n    permission: full\n"
)


def test_a_one_model_list_stays_a_list_where_it_was(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(ONE_MODEL_LIST)
    assert write(p, doc_from(load(p)[0]), stamp_of(p)) == []
    assert p.read_text() == ONE_MODEL_LIST


def test_a_one_model_list_takes_a_new_model_as_a_list(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(ONE_MODEL_LIST)
    doc = doc_from(load(p)[0])
    doc.agents[0].model = "opencode/x"
    assert write(p, doc, stamp_of(p)) == []
    assert "    models: [opencode/x]\n    effort: high\n" in p.read_text()


def test_a_file_without_models_keeps_its_old_list_indentation(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(
        "agents:\n    o:\n        provider: claude-code\n        model: opus\n"
        "        effort: high\n        permission: full\n"
        "        keep_harness_tools:\n            - Agent\n"
    )
    doc = doc_from(load(p)[0])
    doc.agents[0].effort = "low"
    assert write(p, doc, stamp_of(p)) == []
    assert "keep_harness_tools:\n    - Agent" in p.read_text()


def test_the_product_switches_survive_a_save_and_defaults_are_not_written(tmp_path):
    p, doc = setup(
        tmp_path,
        "agents:\n  p: {harness: opencode, model: opencode-go/m, effort: high,"
        " permission: full, isolated: true, notices: false}\n",
    )
    assert (doc.agents[0].isolated, doc.agents[0].notices) == (True, False)
    doc.agents[0].notices = True
    assert write(p, doc, stamp_of(p)) == []
    node = safe(p)["agents"]["p"]
    assert node["isolated"] is True
    assert not {"notices", "harness_tools", "primer"} & set(node)


def budget_file(tmp_path, budget: str):
    return setup(
        tmp_path,
        "agents:\n  a: {harness: claude-code, model: opus, effort: high,"
        f" permission: full, budget: {budget}}}\n",
    )


@pytest.mark.parametrize(
    "budget", ["[{usd: 2, per: session}, {tokens: 9, per: 7d}]", "[]"]
)
def test_a_budget_is_written_back_as_the_file_has_it(tmp_path, budget):
    p, doc = budget_file(tmp_path, budget)
    before = safe(p)["agents"]["a"]["budget"]
    assert doc.agents[0].budget == before
    doc.default_agent = "a"
    assert write(p, doc, stamp_of(p)) == []
    assert safe(p)["agents"]["a"]["budget"] == before


@pytest.mark.parametrize("budget", ["{usd: 2}", "[{usd: 2, per: week}]", "[3]"])
def test_a_wrong_budget_is_kept_and_named_never_dropped(tmp_path, budget):
    """A wrong budget: reaches the page as the file has it, and a save
    names its row and writes nothing: it is never turned into no budget."""
    p, doc = budget_file(tmp_path, budget)
    text = p.read_text()
    assert doc.agents[0].budget == safe(p)["agents"]["a"]["budget"]
    doc.default_agent = "a"
    (f,) = write(p, doc, stamp_of(p))
    assert f.row == "agents.a" and "budget" in f.message
    assert p.read_text() == text


def test_an_agent_without_budget_writes_none(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    assert doc.agents[0].budget is None
    assert write(p, doc, stamp_of(p)) == []
    assert "budget" not in safe(p)["agents"]["opus"]


CONNECTION = """\
agents:
  go:
    harness: claude-code
    model: deepseek-v4.1-flash
    effort: high
    permission: full
    # The Go plan's endpoint
    base_url: https://opencode.ai/inference/go/anthropic
    pool: opencode-go  # the gauge it draws on
    api_key_file: ~/.config/aegis/go.key
    env:
      # Claude Code's small model, served by the same endpoint
      ANTHROPIC_DEFAULT_HAIKU_MODEL: deepseek-v4.1-flash
"""


def test_a_save_keeps_the_connection_and_its_comments(tmp_path):
    p, doc = setup(tmp_path, CONNECTION)
    a = doc.agents[0]
    assert (a.base_url, a.pool, a.api_key_file) == (
        "https://opencode.ai/inference/go/anthropic",
        "opencode-go",
        "~/.config/aegis/go.key",
    )
    assert a.env == {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-v4.1-flash"}
    a.effort = "max"
    assert write(p, doc, stamp_of(p)) == []
    text = p.read_text()
    assert text == CONNECTION.replace("effort: high", "effort: max")


def test_a_refused_connection_is_named_and_never_dropped(tmp_path):
    p, doc = setup(tmp_path, CONNECTION.replace("pool: opencode-go", "pool: codex"))
    text = p.read_text()
    assert doc.agents[0].pool == "codex"
    doc.default_agent = "go"
    (f,) = write(p, doc, stamp_of(p))
    assert f.row == "agents.go" and "pool codex" in f.message
    assert p.read_text() == text


def test_an_agent_without_a_connection_writes_none(tmp_path):
    p, doc = setup(tmp_path, WORKSPACE)
    assert write(p, doc, stamp_of(p)) == []
    opus = safe(p)["agents"]["opus"]
    assert not {"base_url", "pool", "api_key_file", "env"} & set(opus)


AGENT_ENTRY = """\
agents:
  go:
    harness: claude-code
    model: ds-flash
    effort: high
    permission: full
  s:
    harness: claude-code
    models:
      - sonnet
      - kimi
      - agent: go
    effort: high
    permission: full
"""


def test_an_agent_entry_is_written_back_unchanged(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(AGENT_ENTRY)
    assert write(p, doc_from(load(p)[0]), stamp_of(p)) == []
    assert p.read_text() == AGENT_ENTRY


def test_an_agent_entry_moved_is_written_in_its_new_place(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(AGENT_ENTRY)
    doc = doc_from(load(p)[0])
    s = {a.name: a for a in doc.agents}["s"]
    s.models = ["sonnet", AgentRef(agent="go"), "kimi"]
    assert write(p, doc, stamp_of(p)) == []
    assert safe(p)["agents"]["s"]["models"] == ["sonnet", {"agent": "go"}, "kimi"]
    assert "      - agent: go\n      - kimi\n" in p.read_text()


def test_a_flow_style_agent_entry_survives_a_save(tmp_path):
    # ruamel writes one mapping of a flow sequence without its braces, so the
    # bytes change while the meaning does not.
    p = tmp_path / ".aegis.yaml"
    p.write_text(
        "agents:\n  go: {harness: claude-code, model: ds-flash, effort: high,"
        " permission: full}\n"
        "  s: {harness: claude-code, models: [sonnet, kimi, {agent: go}],"
        " effort: high, permission: full}\n"
    )
    assert write(p, doc_from(load(p)[0]), stamp_of(p)) == []
    assert safe(p)["agents"]["s"]["models"] == ["sonnet", "kimi", {"agent": "go"}]


def test_validate_finds_a_borrowed_agent_in_the_file(tmp_path):
    p = tmp_path / ".aegis.yaml"
    p.write_text(AGENT_ENTRY)
    assert validate(doc_from(load(p)[0])) == []
    p.write_text(
        "agents:\n  s: {harness: claude-code, models: [sonnet, kimi, {agent: go}],"
        " effort: high, permission: full}\n"
    )
    found = validate(doc_from(load(p)[0]))
    assert [(f.level, f.row, f.message) for f in found] == [
        ("error", "agents.s", "models names agent 'go', which is not in agents")
    ]


def test_descriptions_round_trip_edit_clear_and_overlay(tmp_path):
    from aegis.agents import agents_from
    from aegis.config import overlay

    p, doc = setup(
        tmp_path,
        WORKSPACE
        + "hosts:\n  other:\n    agents:\n      opus: {description: Remote review.}\n    queues:\n      general: {description: Remote work.}\n",
    )
    doc.agents[0].description = "Review difficult changes."
    doc.queues[0].description = "Implementation and debugging."
    assert write(p, doc, stamp_of(p)) == []
    saved = safe(p)
    reread = doc_from(saved)
    assert reread.agents[0].description == "Review difficult changes."
    assert reread.queues[0].description == "Implementation and debugging."
    assert agents_from(saved)[0].as_dict()["description"] == "Review difficult changes."
    remote = doc_from(overlay(saved, "other"))
    assert remote.agents[0].description == "Remote review."
    assert remote.queues[0].description == "Remote work."
    reread.agents[0].description = " "
    reread.queues[0].description = ""
    assert write(p, reread, stamp_of(p)) == []
    cleared = safe(p)
    assert "description" not in cleared["agents"]["opus"]
    assert "description" not in cleared["queues"]["general"]
