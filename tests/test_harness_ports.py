from decimal import Decimal
from pathlib import Path

from aegis.harnesses.claude.harness import ClaudeCode
from aegis.harness import harness_for
from aegis.harness_ports import assemble, bind_local


def test_equip_keeps_the_concrete_harness():
    h = harness_for("claude-code", "/bin/claude", "/bin/opencode")
    assert isinstance(h, ClaudeCode)
    caps = h.get_capabilities("opus")
    assert caps.label == "Claude Code"
    assert caps.one_shot.available
    assert caps.harness_tools.available
    assert caps.sign_in.available


def test_capabilities_are_local_and_name_what_is_missing():
    pi = harness_for("pi", "claude", "opencode")
    caps = pi.get_capabilities()
    assert not caps.one_shot.available
    assert "one-shot" in caps.one_shot.why
    web = harness_for("web-qwen", "claude", "opencode")
    shown = web.get_capabilities()
    assert shown.web
    assert not shown.models.available
    assert shown.efforts == ()


def test_cursor_offers_a_one_shot_and_an_estimate():
    h = harness_for("cursor", "claude", "opencode")
    caps = h.get_capabilities("default")
    assert caps.one_shot.available
    assert caps.cost_estimated
    argv = h.generator.argv("cursor-agent", "default", type("S", (), {}), "sys")
    assert argv[:2] == ["cursor-agent", "-p"]
    assert "--mode" in argv and "ask" in argv


def test_local_price_overlay_prices_cursor_default(tmp_path: Path):
    local = tmp_path / ".aegis" / "local"
    local.mkdir(parents=True)
    (local / "cursor-default-price.json").write_text(
        '{"models": ["default", "auto"], "prefixes": ["auto-smart"],'
        ' "rates_usd_per_mtok": {"input": "2", "output": "6",'
        ' "cache_write_5m": "2", "cache_write_1h": "2", "cache_read": "0.5"}}'
    )
    built = {
        "cursor": harness_for("cursor", "claude", "opencode"),
    }
    bind_local(built, tmp_path)
    rates = built["cursor"].pricer.rates("default")
    assert rates is not None
    assert rates.input == Decimal("2")
    assert built["cursor"].pricer.rates("auto-smart-x") is rates or (
        built["cursor"].pricer.rates("auto-smart-x").input == Decimal("2")
    )


def test_assemble_enumerates_quota_from_every_harness():
    reg = assemble()
    names = {p.name for p in reg.quota_sources()}
    assert {"claude", "opencode-go", "cursor", "codex"} <= names
    assert reg.capabilities("opencode")["dynamic_models"]["available"]
