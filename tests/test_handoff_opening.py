"""A cascade handoff's first message: the task it continues, and the
instruction to read the old session for what the brief misses (spec
2026-12-07)."""

from aegis.agent_ops import (
    CASCADE_HANDOFF,
    SPAWN_TAIL_CHARS,
    first_message,
    handoff_opening,
)


def test_the_first_message_comes_before_the_last_turns():
    text = handoff_opening(
        "old-1", None, "tail text", first="do the thing", instruction="go"
    )
    assert "Its first message:\n\ndo the thing" in text
    assert text.index("Its first message:") < text.index("Its last turns:")
    assert text.endswith("What to do now:\n\ngo")


def test_first_message_is_the_first_user_entry_as_the_tail_renders_it():
    entries = [
        {"kind": "prose", "md": "an early word"},
        {"kind": "user", "md": "do the thing"},
        {"kind": "user", "md": "and then this"},
    ]
    assert first_message(entries) == "user: do the thing"
    assert first_message([]) == ""
    assert first_message([{"kind": "prose", "md": "no user"}]) == ""


def test_first_message_is_cut_to_the_tail_size():
    entry = {"kind": "user", "md": "x" * (SPAWN_TAIL_CHARS + 100)}
    assert len(first_message([entry])) == SPAWN_TAIL_CHARS


def test_the_instruction_names_the_handle_and_how_to_read_it():
    text = CASCADE_HANDOFF.format(
        from_model="glm-5",
        from_harness="opencode",
        error="429",
        harness="claude-code",
        model="sonnet",
        handle="old-1",
    )
    assert text.count("old-1") == 2
    assert "peer_read target=old-1 last=200 tools=true" in text


def test_first_message_of_a_handoff_session_is_the_task_it_carries():
    first = first_message([{"kind": "user", "md": "fix the login bug"}])
    opening = handoff_opening("old-1", None, "tail text", first=first, instruction="go")
    again = first_message(
        [{"kind": "user", "md": opening}, {"kind": "prose", "md": "x"}]
    )
    assert again == "user: fix the login bug"
    assert "You continue the work" not in again
