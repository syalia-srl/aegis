"""The one-shot path the recap and /btw share."""

import json

from pydantic import BaseModel

from aegis import oneshot

CONFIG = (
    "default_agent: opus\nagents:\n"
    "  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
    "  oc: {harness: opencode, model: opencode-go/x, effort: high, permission: full}\n"
)


class Out(BaseModel):
    answer: str
    needs_more: bool = False


def test_load_generator_reads_any_key_and_names_it_in_errors(tmp_path):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    assert oneshot.load_generator(tmp_path, "btw") is None
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: {agent: opus}\n")
    assert oneshot.load_generator(tmp_path, "btw") == {
        "agent": "opus",
        "harness": "claude-code",
        "model": "opus",
    }
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: opus\n")
    assert "btw: {agent: <name>}" in oneshot.load_generator(tmp_path, "btw")["error"]
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: {agent: nobody}\n")
    assert "'nobody'" in oneshot.load_generator(tmp_path, "btw")["error"]
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "btw: {agent: oc}\n")
    assert oneshot.load_generator(tmp_path, "btw") == {
        "agent": "oc",
        "harness": "opencode",
        "model": "opencode-go/x",
    }


def test_a_generator_on_a_harness_without_one_shot_calls_is_refused(tmp_path):
    (tmp_path / ".aegis.yaml").write_text(
        "agents:\n  cur: {harness: cursor, model: fake-pro, effort: medium, permission: read}\nrecap: {agent: cur}\n"
    )
    got = oneshot.load_generator(tmp_path, "recap")
    assert got is not None and "cursor" in got["error"]


def test_argv_carries_the_given_schema_and_system_and_never_the_prompt():
    a = oneshot.argv("/bin/claude", "m", Out, "be brief")
    assert "--" not in a and a[-1] == "--strict-mcp-config"
    assert json.loads(a[a.index("--json-schema") + 1])["properties"].keys() == {
        "answer",
        "needs_more",
    }
    assert a[a.index("--system-prompt") + 1] == "be brief"


def test_argv_uses_open_code_run_in_read_only_plan_mode():
    a = oneshot.argv(
        "/bin/opencode", "provider/model", Out, "be brief", harness="opencode"
    )
    assert a[:2] == ["/bin/opencode", "run"]
    assert (
        "--standalone" in a and "--format" in a and a[a.index("--format") + 1] == "json"
    )
    assert a[a.index("--agent") + 1] == "plan"
    assert "be brief" not in a  # no message argument: run reads stdin


def test_argv_uses_codex_exec_in_a_read_only_ephemeral_session():
    a = oneshot.argv("/bin/codex", "openai/model", Out, "be brief", harness="codex")
    assert a[:2] == ["/bin/codex", "exec"]
    assert a[a.index("--model") + 1] == "model"
    assert "--ephemeral" in a and "--json" in a
    assert a[a.index("--sandbox") + 1] == "read-only"
    assert a[a.index("--output-schema") + 1] == ".oneshot-Out.json"
    assert a[-1] == "-" and "be brief" not in a


def test_the_message_on_stdin_carries_the_system_prompt_where_no_flag_does():
    assert oneshot.message("be brief", "context") == "context"
    for h in ("opencode", "codex"):
        assert oneshot.message("be brief", "context", h) == "be brief\n\ncontext"


def test_a_harness_without_a_schema_flag_is_asked_for_the_schema_object():
    assert oneshot.message("be brief", "context", "claude-code", Out) == "context"
    for h in ("opencode", "codex"):
        text = oneshot.message("be brief", "context", h, Out)
        assert text.startswith("be brief\n\ncontext\n\n")
        assert "one JSON object" in text
        assert '"answer"' in text and '"needs_more"' in text


def test_run_writes_the_codex_schema_before_the_child_starts(tmp_path):
    import asyncio
    import sys

    script = tmp_path / "fake-codex"
    script.write_text(
        "#!"
        + sys.executable
        + "\n"
        + "import pathlib, sys\n"
        + "schema = pathlib.Path(sys.argv[sys.argv.index('--output-schema') + 1])\n"
        + "sys.stdout.write(schema.read_text())\n"
    )
    script.chmod(0o755)
    argv = oneshot.argv(str(script), "openai/model", Out, "be brief", harness="codex")
    out = asyncio.run(oneshot.run(argv, tmp_path / "oneshot", 5, "prompt", Out))
    written = json.loads(out)
    assert written["properties"].keys() == {"answer", "needs_more"}
    assert written["additionalProperties"] is False
    assert written["required"] == ["answer", "needs_more"]
    assert (tmp_path / "oneshot" / ".oneshot-Out.json").is_file()


def test_parse_validates_against_the_given_model():
    env = {
        "structured_output": {"answer": "yes"},
        "total_cost_usd": 0.01,
        "duration_ms": 900,
    }
    value, cost, ms = oneshot.parse(json.dumps(env), Out)
    assert value == Out(answer="yes") and cost == 0.01 and ms == 900
    assert oneshot.parse("not json", Out) == (None, 0.0, 0)


def test_parse_accepts_newline_delimited_harness_events():
    stdout = "\n".join(
        [
            json.dumps({"type": "step_start"}),
            json.dumps(
                {
                    "type": "text",
                    "part": {"text": '{"answer":"yes","needs_more":false}'},
                }
            ),
            json.dumps({"type": "step_finish", "cost": 0.02, "duration": 700}),
        ]
    )
    value, cost, ms = oneshot.parse(stdout, Out)
    assert value == Out(answer="yes") and cost == 0.02 and ms == 700


class TextOut(BaseModel):
    text: str


def test_parse_prefers_the_answer_a_transport_text_field_serializes():
    # Codex's item and OpenCode's part both carry the model's answer in a
    # ``text`` field. When that answer is itself the schema's object, the
    # outer field is transport, not the paragraph (#1194).
    inner = json.dumps({"text": "La revisión está pendiente."}, ensure_ascii=False)
    streams = [
        json.dumps(
            {
                "type": "item/completed",
                "threadId": "t",
                "turnId": "u",
                "item": {"type": "agentMessage", "id": "m", "text": inner},
            }
        ),
        json.dumps({"type": "text", "part": {"type": "text", "text": inner}}),
    ]
    for stdout in streams:
        value, _, _ = oneshot.parse(stdout, TextOut)
        assert value == TextOut(text="La revisión está pendiente.")


def test_parse_keeps_a_plain_text_transport_field_as_text():
    stdout = json.dumps(
        {"type": "text", "part": {"type": "text", "text": "La revisión sigue."}}
    )
    value, _, _ = oneshot.parse(stdout, TextOut)
    assert value == TextOut(text="La revisión sigue.")
