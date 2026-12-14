"""Consumer web adapters refuse by their provider's terms, not by banning browsers."""

from types import SimpleNamespace

import pytest

from aegis.agents import agents_from, resolve
from aegis.chrome import CallError, Chrome
from aegis.harness import harness_for, terms_refusal
from aegis.meta import MetaStore
from aegis.ops import OpError
from aegis.session import Session, SpawnSpec
from aegis.transcript.store import Store, read_store
from aegis.harnesses.web_agent.providers import PROVIDERS
from aegis.harnesses.web_agent.transport import WebBridges

NAMES = ("web-gemini", "web-deepseek", "web-qwen", "web-chatgpt")


def test_every_consumer_adapter_records_a_blocking_primary_source():
    assert set(PROVIDERS) == set(NAMES)
    for name in NAMES:
        provider = PROVIDERS[name]
        assert provider.assessment.blocked is True
        assert provider.assessment.url.startswith("https://")
        assert provider.assessment.effective
        refusal = terms_refusal(name)
        assert refusal is not None
        assert provider.assessment.url in refusal
        assert "nothing was deleted" in refusal


def test_a_spawn_for_a_blocked_adapter_names_its_terms_and_the_official_route(tmp_path):
    agents = agents_from(
        {
            "agents": {
                "research": {
                    "harness": "web-chatgpt",
                    "model": "web",
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    with pytest.raises(OpError) as caught:
        resolve(agents, None, "research", {}, tmp_path)
    assert caught.value.code == "terms_blocked"
    message = caught.value.message
    assert "OpenAI Terms of Use" in message
    assert "https://openai.com/policies/row-terms-of-use/" in message
    assert "harness: codex" in message


def test_an_override_to_a_blocked_adapter_is_refused(tmp_path):
    agents = agents_from(
        {
            "agents": {
                "worker": {
                    "harness": "codex",
                    "model": "openai/gpt-5.5",
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    with pytest.raises(OpError) as caught:
        resolve(agents, None, "worker", {"harness": "web-qwen"}, tmp_path)
    assert caught.value.code == "terms_blocked"
    assert "Qwen Service Agreement" in caught.value.message


def test_the_official_codex_cli_is_not_affected():
    assert terms_refusal("codex") is None
    assert harness_for("codex", "no-claude", "no-opencode").src == "codex"


async def test_a_blocked_resume_keeps_the_stored_transcript_and_names_the_reason(
    tmp_path,
):
    path = tmp_path / "state" / "transcripts" / "old-chat.jsonl"
    Store(path).append(
        {"ts": 1.0, "src": "aegis", "kind": "send", "text": "Earlier task"}
    )
    metas = MetaStore(tmp_path / "state" / "sessions")
    metas.write({"log_id": "old-chat"})
    session = Session(
        log_id="old-chat",
        handle="research-sidekick",
        spec=SpawnSpec("research", "web", "", "full", tmp_path, harness="web-chatgpt"),
        store=Store(path),
        stderr_path=tmp_path / "state" / "stderr" / "old-chat.log",
        claude_bin="no-claude",
        publish=lambda *_: None,
        metas=metas,
        resume_id="web-chatgpt:old",
    )
    with pytest.raises(OpError) as caught:
        await session.ensure_running()
    assert caught.value.code == "terms_blocked"
    assert "OpenAI Terms of Use" in caught.value.message
    records, damaged = read_store(path)
    assert damaged == 0
    assert any(
        r.get("kind") == "send" and r.get("text") == "Earlier task" for r in records
    )
    assert any(
        r.get("kind") == "harness_error" and "OpenAI Terms of Use" in r.get("text", "")
        for r in records
    )
    assert metas.path("old-chat").exists()
    assert session.resume_id == "web-chatgpt:old"
    assert session.status == "asleep"


def test_the_bridge_refuses_before_touching_chrome(tmp_path):
    manager = WebBridges(Chrome(tmp_path, lambda *_: None))
    session = SimpleNamespace(
        log_id="old-chat",
        handle="research-sidekick",
        spec=SimpleNamespace(harness="web-chatgpt"),
    )
    with pytest.raises(CallError) as caught:
        manager.for_session(session)
    assert caught.value.code == "terms_blocked"
    assert "OpenAI Terms of Use" in caught.value.message
    assert manager.bridges == {}


def test_each_adapter_names_its_own_instrument_clause_and_source():
    pairs = {(p.assessment.instrument, p.assessment.url) for p in PROVIDERS.values()}
    assert len(pairs) == len(NAMES)
    assert all("prohibit" in p.assessment.prohibits for p in PROVIDERS.values())
