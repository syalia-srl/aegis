"""The ``knowledge:`` block of an agent (v1): parse, form, describe, match."""

from pathlib import Path

from aegis.agents import load_agents
from aegis.doctor import _agent as doctor_row
from aegis.knowledge.scope import (
    KnowledgeScope,
    describe,
    form,
    out_of_scope,
    parse,
)

PRESET = "{harness: claude-code, model: opus, effort: high, permission: full}"


def agent(tmp_path: Path, knowledge: str):
    (tmp_path / ".aegis.yaml").write_text(
        "agents:\n  a:\n    harness: claude-code\n    model: opus\n    effort: high\n"
        f"    permission: full\n    knowledge: {knowledge}\n"
    )
    (a,) = load_agents(tmp_path)
    return a


# -- parse -------------------------------------------------------------------


def test_parse_none_and_empty_are_unrestricted():
    assert parse(None)[0].any
    assert parse({})[0].any


def test_parse_hint_skills_memories():
    s, err = parse(
        {
            "hint": False,
            "skills": {"allow": ["read-only-investigation", "verify-*"]},
            "memories": {"deny": ["user-*"]},
        }
    )
    assert err is None
    assert s.hint is False
    assert s.skills.matches("read-only-investigation")
    assert s.skills.matches("verify-this")
    assert not s.skills.matches("other")
    assert s.memories.matches("admin")
    assert not s.memories.matches("user-bot")


def test_parse_none_selector_means_allow_all():
    s, err = parse({"skills": "none", "memories": "none"})
    assert err is None
    assert not s.skills.matches("anything")
    assert not s.memories.matches("anything")


def test_parse_skills_bare_list_is_allow():
    s, err = parse({"skills": ["a", "b"]})
    assert err is None
    assert s.skills.mode == "allow"
    assert s.skills.matches("a") and s.skills.matches("b")


def test_parse_memories_bare_list_is_an_error(tmp_path):
    a = agent(tmp_path, "{memories: [user-a]}")
    assert a.error and "memory lists are tags in #1112" in a.error


def test_parse_allow_and_deny_together_is_an_error(tmp_path):
    a = agent(tmp_path, "{skills: {allow: [a], deny: [b]}}")
    assert a.error and "takes allow or deny, not both" in a.error


def test_parse_hint_must_be_bool(tmp_path):
    a = agent(tmp_path, "{hint: yes}")
    assert a.error and "must be true or false" in a.error


def test_parse_unknown_key_errors(tmp_path):
    a = agent(tmp_path, "{know_how: false}")
    assert a.error and "reserved for upstream issue #1112" in a.error
    a = agent(tmp_path, "{extra: 1}")
    assert a.error and "does not take 'extra'" in a.error


def test_parse_pattern_must_be_lowercase_glob(tmp_path):
    a = agent(tmp_path, "{skills: {allow: ['A/b']}}")
    assert a.error and "skills.allow[0]" in a.error


# -- form / describe ---------------------------------------------------------


def test_form_round_trips_and_empty_is_braces():
    assert form({"hint": False, "skills": {"allow": ["a"]}}) == {
        "hint": False,
        "skills": {"allow": ["a"]},
    }
    assert form(None) == {}
    assert form({}) == {}


def test_describe_line():
    assert (
        describe(
            {
                "hint": False,
                "skills": {"allow": ["a", "b"]},
                "memories": {"deny": ["user-*"]},
            }
        )
        == "hint off; skills allow a, b; memories deny user-*"
    )
    assert describe({}) == ""
    assert describe(None) == ""


# -- matches / out_of_scope --------------------------------------------------


def test_out_of_scope_none_and_any_are_none():
    assert out_of_scope(None, "skill", "x") is None
    assert out_of_scope(KnowledgeScope(), "skill", "x") is None


def test_out_of_scope_deny_and_allow():
    s, _ = parse({"skills": {"deny": ["bad"]}, "memories": {"allow": ["good"]}})
    assert out_of_scope(s, "skill", "bad") is not None
    assert out_of_scope(s, "skill", "good") is None
    assert out_of_scope(s, "memory", "good") is None
    assert out_of_scope(s, "memory", "else") is not None


def test_out_of_scope_message_names_kind_mode_and_patterns():
    s, _ = parse({"skills": {"allow": ["read-only-investigation", "verify-*"]}})
    msg = out_of_scope(s, "skill", "deploy-bot")
    assert msg == (
        "skill deploy-bot is outside this session's knowledge scope; "
        "allow read-only-investigation, verify-*"
    )
    msg = out_of_scope(s, "memory", "user-bot")
    assert msg is None  # no memories selector: open


# -- regression -----------------------------------------------------------------


def test_empty_block_is_identical_to_no_block():
    """knowledge: {} and the absence of the block are the same: unrestricted."""
    assert parse({})[0].any
    s, _ = parse({})
    assert s.hint is True and s.skills is None and s.memories is None
    assert s.record() == {}
    assert describe({}) == ""
    assert describe(None) == ""
    assert out_of_scope(s, "skill", "anything") is None
    assert out_of_scope(s, "memory", "anything") is None


def test_doctor_row_shows_knowledge(tmp_path):
    a = agent(
        tmp_path, "{hint: false, skills: {allow: [a, b]}, memories: {deny: [user-*]}}"
    )
    assert a.error is None
    (row,) = doctor_row(a, None)
    assert row.level == "ok"
    assert (
        row.message == "claude-code opus, effort high, permission full; "
        "knowledge: hint off; skills allow a, b; memories deny user-*"
    )
