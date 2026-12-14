import time

import pytest

import aegis.config_ops as config_ops
from aegis.app import App
from aegis.cascade import Fall
from aegis.harnesses.common import Model
from aegis.doctor import Found
from aegis.ops import Caller
from aegis.ranking import Ranking, annotate
from aegis.roots import make_roots

CONFIG = """\
default_agent: opus
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  free:
    harness: opencode
    models: [zen/glm-free, zen/kimi-free]
    effort: high
    permission: full
  glm: {harness: opencode, model: zen/glm-free, effort: high, permission: full}
"""

# Sample scores, not Artificial Analysis data.
RANKING = Ranking.from_dict(
    {
        "url": "https://benchmark.example",
        "refreshed": "2026-10-18",
        "models": {
            "opus": {"aa": "o", "sources": {"aa": "Synthetic model mapping"},
                     "coding": 72.0, "intelligence": 75.3,
                     "price_in": 15.0, "price_out": 75.0},
            "sonnet": {"coding": 64.1, "intelligence": 68.0},
            "zen/kimi-free": {"coding": 41.2, "intelligence": 54.0},
            "zen/glm-free": {"coding": 38.9, "intelligence": 55.0},
            "zen/grok-free": {"coding": 29.7, "intelligence": None},
        },
    }
)  # fmt: skip


def m(value: str, free: bool = False, price: tuple | None = None) -> Model:
    p = price or (None, None)
    return Model(value, value, value, "", (), free=free, price_in=p[0], price_out=p[1])


FOUND = [
    Found(
        "claude-code",
        "/bin/claude",
        "1",
        annotate([m("opus"), m("sonnet"), m("haiku")], RANKING),
    ),
    Found(
        "opencode",
        "/bin/opencode",
        "1",
        annotate(
            [
                m("zen/big-pickle", True, (0, 0)),
                m("zen/grok-free", True, (0, 0)),
                m("zen/glm-free", True, (0, 0)),
                m("zen/kimi-free", True, (0, 0)),
            ],
            RANKING,
        ),
    ),
    Found("codex", None, error="codex is not on PATH"),
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    async def detect(*_):
        return FOUND

    monkeypatch.setattr(config_ops, "detect", detect)
    monkeypatch.setattr(config_ops, "ranking", lambda: RANKING)
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    return App(make_roots(tmp_path, tmp_path))


async def test_models_list_marks_used_by_with_cascade_positions(app):
    out = await app.registry.call("models.list", {}, Caller("agent", log_id="x"))
    assert (out["refreshed"], out["source_url"]) == (
        "2026-10-18",
        "https://benchmark.example",
    )
    rows = {(r["harness"], r["value"]): r for r in out["models"]}
    assert rows["opencode", "zen/kimi-free"]["used_by"] == [{"agent": "free", "at": 1}]
    assert rows["opencode", "zen/glm-free"]["used_by"] == [
        {"agent": "free", "at": 0},
        {"agent": "glm", "at": 0},
    ]
    assert rows["claude-code", "opus"]["used_by"] == [{"agent": "opus", "at": 0}]
    opus = rows["claude-code", "opus"]
    assert (opus["rank"], opus["coding"], opus["intelligence"]) == (1, 72.0, 75.3)
    assert (opus["price_in"], opus["price_out"], opus["free"]) == (15.0, 75.0, False)
    pickle = rows["opencode", "zen/big-pickle"]
    assert (pickle["rank"], pickle["free"], pickle["used_by"]) == (None, True, [])
    # In use first, then by Intelligence Index; those with none last, as
    # detected, even with a Coding Index (grok).
    assert [r["value"] for r in out["models"]] == [
        "opus",
        "zen/glm-free",
        "zen/kimi-free",
        "sonnet",
        "haiku",
        "zen/big-pickle",
        "zen/grok-free",
    ]
    assert "models.list" in [op.name for op in app.registry.agent_ops()]


async def test_models_list_reports_cooling(app):
    now = time.time()
    app.cooling.cool("opencode", "zen/kimi-free", Fall("model", 300), now)
    app.cooling.cool("claude-code", "opus", Fall("pool", 600), now)
    out = await app.registry.call("models.list", {})
    rows = {r["value"]: r for r in out["models"]}
    assert rows["zen/kimi-free"]["cooling_until"] == pytest.approx(now + 300)
    assert rows["zen/glm-free"]["cooling_until"] is None
    # Claude Code's limit cools the whole account: every Claude model.
    assert rows["sonnet"]["cooling_until"] == pytest.approx(now + 600)


async def test_public_catalog_filters_pages_and_keeps_unknown_status(app, monkeypatch):
    from dataclasses import replace

    offers = Ranking.from_dict(
        {
            "catalog_source": "Synthetic offers",
            "offers": {
                "one/a": {
                    "provider": "one",
                    "free": True,
                    "aa": "o",
                    "sources": {"aa": "Synthetic offer mapping"},
                },
                "two/a": {
                    "provider": "two",
                    "free": False,
                    "aa": "o",
                    "sources": {"aa": "Synthetic offer mapping"},
                },
            },
        }
    ).offers
    # In-process callers can also build a Ranking directly. An undeclared
    # association still cannot join a benchmark.
    offers["one/b"] = {"provider": "one", "free": None, "aa": "o"}
    rk = replace(RANKING, catalog_refreshed="2026-11-24T12:00:00+00:00", offers=offers)
    monkeypatch.setattr(config_ops, "ranking", lambda: rk)
    out = await app.registry.call(
        "models.catalog", {"limit": 1}, Caller("agent", log_id="x")
    )
    assert out["total"] == 3
    assert out["next_offset"] == 1
    assert out["models"][0]["value"] == "one/a"
    assert out["catalog_refreshed"] == rk.catalog_refreshed
    second = await app.registry.call("models.catalog", {"offset": 1, "limit": 1})
    assert second["models"][0]["rank"] == out["models"][0]["rank"] == 1
    third = await app.registry.call("models.catalog", {"offset": 2, "limit": 1})
    assert third["models"][0]["value"] == "one/b"
    assert third["models"][0]["rank"] is None
    assert third["models"][0]["intelligence"] is None
    free = await app.registry.call("models.catalog", {"provider": "one", "free": True})
    assert [m["value"] for m in free["models"]] == ["one/a"]
    paid = await app.registry.call("models.catalog", {"free": False})
    assert [m["value"] for m in paid["models"]] == ["two/a"]
    assert "models.catalog" in [op.name for op in app.registry.agent_ops()]
