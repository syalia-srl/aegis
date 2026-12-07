import pytest

from types import SimpleNamespace

from aegis.quota_gate import NONE, decide, pool_for, pool_of, pool_of_record, validate

NOW = 10_000.0


def snap(*windows, read_at=NOW - 30, state="ok", name="claude"):
    return {
        "providers": [
            {"name": name, "state": state, "read_at": read_at, "windows": list(windows)}
        ]
    }


def w(kind, percent, projected=None, resets_at=NOW + 3600, label=None):
    return {
        "kind": kind,
        "label": label or kind,
        "percent": percent,
        "projected": projected,
        "resets_at": resets_at,
    }


LINES = {
    "claude": {
        "mode": "lines",
        "lines": {
            "session": {"launch": 50, "stop": 90},
            "weekly_all": {"launch": "pace", "stop": 90},
        },
    }
}


def test_the_pool_of_a_harness():
    assert pool_for("claude-code", "opus") == "claude"
    assert pool_for("opencode", "opencode-go/kimi") == "opencode-go"
    assert pool_for("opencode", "anthropic/sonnet") is None
    assert pool_for("codex", "gpt") == "codex"


def spec(harness, model, pool=None):
    return SimpleNamespace(harness=harness, model=model, pool=pool)


def test_a_recorded_pool_wins_over_the_harness():
    assert pool_of(spec("claude-code", "deepseek", "opencode-go")) == "opencode-go"
    assert pool_of(spec("claude-code", "opus", NONE)) is None


def test_no_recorded_pool_derives_as_pool_for():
    for h, m in [
        ("claude-code", "opus"),
        ("opencode", "opencode-go/kimi"),
        ("opencode", "anthropic/sonnet"),
        ("codex", "gpt"),
    ]:
        assert pool_of(spec(h, m)) == pool_for(h, m)


def test_pool_of_asks_another_model_of_the_session():
    s = spec("opencode", "opencode-go/kimi")
    assert pool_of(s, "anthropic/sonnet") is None
    assert pool_of(s) == "opencode-go"
    s = spec("claude-code", "opus", "opencode-go")
    assert pool_of(s, "sonnet") == "opencode-go"


def test_a_record_reads_as_a_spec():
    go = {"harness": "claude-code", "model": "x", "pool": "opencode-go"}
    assert pool_of_record(go) == "opencode-go"
    assert pool_of_record({"harness": "claude-code", "pool": "none"}) is None
    assert pool_of_record({"harness": "claude-code", "model": "opus"}) == "claude"
    oc = {"harness": "opencode", "model": "opencode-go/kimi"}
    assert pool_of_record(oc) == "opencode-go"
    assert pool_of_record({}) is None


@pytest.mark.parametrize(
    "windows,state",
    [
        ((w("session", 40), w("weekly_all", 30, projected=80)), "open"),
        ((w("session", 50), w("weekly_all", 30, projected=80)), "closed"),
        ((w("session", 40), w("weekly_all", 30, projected=120)), "closed"),
        ((w("session", 90), w("weekly_all", 30, projected=80)), "stopped"),
        ((w("session", 40), w("weekly_all", 95, projected=99)), "stopped"),
    ],
)
def test_lines_decide(windows, state):
    assert decide(LINES, "claude", snap(*windows), NOW).state == state


def test_no_policy_is_never_gated():
    assert decide(None, "claude", snap(w("session", 99)), NOW).state == "open"
    assert decide(None, None, snap(), NOW).state == "open"


def test_a_pool_the_policy_does_not_name_is_closed():
    assert decide(LINES, "opencode-go", snap(w("session", 1)), NOW).state == "closed"
    assert decide(LINES, None, snap(w("session", 1)), NOW).state == "closed"
    assert decide(LINES, "codex", snap(), NOW).state == "closed"


def test_codex_explicit_open_and_closed_modes():
    assert decide({"codex": {"mode": "open"}}, "codex", snap(), NOW).state == "open"
    assert decide({"codex": {"mode": "closed"}}, "codex", snap(), NOW).state == "closed"


def test_open_and_closed_modes():
    opened = {"claude": {"mode": "open"}}
    assert decide(opened, "claude", snap(w("session", 99)), NOW).state == "open"
    shut = {"claude": {"mode": "closed"}}
    assert decide(shut, "claude", snap(w("session", 0)), NOW).state == "closed"


def test_a_stale_reading_closes_but_never_stops():
    old = snap(w("session", 99), read_at=NOW - 901, state="stale")
    assert decide(LINES, "claude", old, NOW).state == "closed"
    recent = snap(w("session", 99), read_at=NOW - 600, state="stale")
    assert decide(LINES, "claude", recent, NOW).state == "stopped"
    calm = snap(w("session", 10), read_at=NOW - 600, state="stale")
    assert decide(LINES, "claude", calm, NOW).state == "open"


def test_no_reading_at_all_is_closed():
    assert decide(LINES, "claude", {"providers": []}, NOW).state == "closed"
    failed = snap(read_at=None, state="failed")
    assert decide(LINES, "claude", failed, NOW).state == "closed"


def test_the_why_names_the_window_and_the_line():
    g = decide(
        LINES,
        "claude",
        snap(w("session", 91, label="5 hours"), w("weekly_all", 10, projected=50)),
        NOW,
    )
    assert "5 hours" in g.why and "91" in g.why and "90" in g.why
    assert g.resets_at == NOW + 3600


@pytest.mark.parametrize(
    "policy,ok",
    [
        (LINES, True),
        ({}, True),
        ({"claude": {"mode": "open"}}, True),
        ({"codex": {"mode": "open"}}, True),
        ({"codex": {"mode": "lines", "lines": {}}}, True),
        ({"claude": {"mode": "lines"}}, False),
        (
            {
                "claude": {
                    "mode": "lines",
                    "lines": {"session": {"launch": 95, "stop": 90}},
                }
            },
            False,
        ),
        (
            {
                "claude": {
                    "mode": "lines",
                    "lines": {"session": {"launch": "pace", "stop": 101}},
                }
            },
            False,
        ),
        (
            {
                "claude": {
                    "mode": "lines",
                    "lines": {"session": {"launch": True, "stop": 90}},
                }
            },
            False,
        ),
        (
            {
                "claude": {
                    "mode": "lines",
                    "lines": {"rolling": {"launch": 5, "stop": 90}},
                }
            },
            False,
        ),
        ({"claude": {"mode": "maybe"}}, False),
        ({"nope": {"mode": "open"}}, False),
        ([], False),
    ],
)
def test_validate(policy, ok):
    assert (validate(policy) == []) is ok


def test_a_hand_edited_pool_that_does_not_validate_is_closed():
    broken = {"claude": {"mode": "lines", "lines": {"session": {"launch": 50}}}}
    g = decide(broken, "claude", snap(w("session", 10)), NOW)
    assert g.state == "closed" and "stop is 1 to 100" in g.why


def test_a_policy_in_one_line():
    from aegis.quota_gate import describe

    assert describe(None) == "never gated"
    assert describe({}) == "every pool closed"
    assert describe(LINES | {"codex": {"mode": "open"}}) == (
        "claude: session 50/90, weekly_all pace/90; codex: open"
    )


def test_a_refusal_names_the_line_that_reopens_the_gate():
    from aegis.quota_gate import refusal

    stopped = decide(LINES, "claude", snap(w("session", 95, label="5 hours")), NOW)
    text = refusal("ben", stopped)
    assert "stop line 90%" in text and "5 hours drops below 50%" in text
    assert "at the latest at" in text
    paced = decide(LINES, "claude", snap(w("weekly_all", 30, projected=130)), NOW)
    assert "back on pace" in refusal("ben", paced)


def test_the_three_line_forms_read_as_one_map():
    from aegis.quota_gate import line_of

    assert line_of(80) == {"used": 80}
    assert line_of("pace") == {"projected": 100}
    assert line_of({"used": 80, "projected": 90, "stop": 97}) == {
        "used": 80,
        "projected": 90,
        "stop": 97,
    }
    assert line_of(True) is None and line_of("soon") is None


GUARD = {"claude": {"weekly_all": {"used": 80, "projected": 90, "stop": 97}}}


@pytest.mark.parametrize(
    "percent,projected,state,says,reopens",
    [
        (60, 85, "open", "", ""),
        (86, 85, "closed", "at 86%, launch line 80%", "drops below 80% used"),
        (
            60,
            104,
            "closed",
            "on pace for 104% at reset, launch line 90%",
            "is projected below 90%",
        ),
        (
            97,
            120,
            "stopped",
            "stop line 97%",
            "drops below 80% used and is projected below 90%",
        ),
    ],
)
def test_a_map_line_closes_on_used_or_projected_and_stops_on_used(
    percent, projected, state, says, reopens
):
    from aegis.quota_gate import lines_gate

    g = lines_gate(GUARD, "claude", snap(w("weekly_all", percent, projected)), NOW)
    assert g.state == state and says in g.why
    if state != "open":
        assert g.reopens == (f"claude weekly_all {reopens}",)


def test_a_map_line_has_no_line_on_a_pool_never_read_and_a_stale_one_closes():
    from aegis.quota_gate import lines_gate

    assert lines_gate(GUARD, "claude", {"providers": []}, NOW).state == "open"
    assert lines_gate(GUARD, "opencode-go", snap(), NOW).state == "open"
    old = snap(w("weekly_all", 99, 120), read_at=NOW - 901)
    assert lines_gate(GUARD, "claude", old, NOW).state == "closed"


@pytest.mark.parametrize(
    "quota,says",
    [
        (GUARD, None),
        ({"claude": {"session": 50, "weekly_all": "pace"}}, None),
        ({"claude": {"weekly_all": {"stop": 90}}}, "names used, projected or both"),
        ({"claude": {"weekly_all": {"used": 95, "stop": 90}}}, "used is below stop"),
        ({"claude": {"weekly_all": {"used": 80, "soon": 1}}}, "not soon"),
        ({"claude": {"weekly_all": True}}, "a line is a percent"),
        ({"claude": {"rolling": 50}}, "has no window"),
        ({"nope": {"weekly": 50}}, "reads no quota"),
    ],
)
def test_quota_errors(quota, says):
    from aegis.quota_gate import quota_errors

    errs = quota_errors(quota)
    assert (says is None and errs == []) or any(says in e for e in errs)


@pytest.mark.parametrize(
    "line,projected,state",
    [
        ("pace", 100, "open"),  # pace holds only above 100%, as it always did
        ("pace", 101, "closed"),
        ({"projected": 100}, 100, "closed"),  # a map line closes at its line
        ({"projected": 100}, 99, "open"),
    ],
)
def test_pace_closes_above_100_and_a_map_projected_at_its_line(line, projected, state):
    from aegis.quota_gate import lines_gate

    quota = {"claude": {"weekly_all": line}}
    g = lines_gate(quota, "claude", snap(w("weekly_all", 40, projected)), NOW)
    assert g.state == state


def test_codex_weekly_quota_lines_control_the_gate_and_are_offered_once():
    from aegis.quota_gate import pools_wire

    policy = {
        "codex": {"mode": "lines", "lines": {"weekly_all": {"launch": 50, "stop": 90}}}
    }
    assert validate(policy) == []
    for used, state in ((12, "open"), (60, "closed"), (95, "stopped")):
        assert (
            decide(
                policy, "codex", snap(w("weekly_all", used), name="codex"), NOW
            ).state
            == state
        )
    (codex,) = [p for p in pools_wire() if p["name"] == "codex"]
    assert {w["kind"] for w in codex["windows"]} == {
        "session",
        "weekly_all",
        "primary",
        "secondary",
    }
    assert all(
        w["pace"] for w in codex["windows"] if w["kind"] in ("session", "weekly_all")
    )
