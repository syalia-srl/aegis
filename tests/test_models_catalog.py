"""A harness process queries the public catalogue through the real MCP endpoint."""

import json

import pytest

from aegis import ranking

from .test_agents import mcp, turn, world  # noqa: F401


@pytest.fixture(autouse=True)
def clear_ranking():
    ranking.ranking.cache_clear()
    yield
    ranking.ranking.cache_clear()


@pytest.mark.parametrize("sourced", [True, False])
async def test_agent_queries_catalog_without_provider_login(
    world,  # noqa: F811
    monkeypatch,
    sourced,
):
    path = world.root / "catalog.json"
    path.write_text(
        json.dumps(
            {
                **({"source": "Synthetic benchmark"} if sourced else {}),
                "refreshed": "2026-11-24",
                **({"catalog_source": "Synthetic offers"} if sourced else {}),
                "catalog_refreshed": "2026-11-24T12:00:00+00:00",
                "models": {"public/model": {"aa": "model", "intelligence": 50.0}},
                "offers": {
                    "public/model": {
                        "provider": "public",
                        "free": True,
                        "aa": "model",
                        "price_in": 0,
                        "price_out": 0,
                    }
                },
            }
        )
    )
    monkeypatch.setenv("AEGIS_MODELS_FILE", str(path))
    s = await world.spawn()
    await s.configure(permission="read")
    said = await turn(s, mcp("models_catalog", provider="public", free=True))
    assert said.startswith("mcp ok: "), said
    result = json.loads(said.removeprefix("mcp ok: "))
    if not sourced:
        assert result["total"] == 0
        assert result["models"] == []
        assert result["source_url"] is None
        assert result["catalog_source_url"] is None
        return
    assert result["total"] == 1
    assert result["models"][0]["rank"] == 1
    assert result["models"][0]["free"] is True
    assert result["models"][0]["sources"]["free"] == "Synthetic offers"
    assert result["models"][0]["sources"]["intelligence"] == "Synthetic benchmark"
    assert result["catalog_source_url"] is None
    print("Read-only agent → real MCP models_catalog:")
    print(json.dumps(result, indent=2))


async def test_catalog_joins_only_source_qualified_aliases(world, monkeypatch):  # noqa: F811
    path = world.root / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "models": {
                    "other-model": {
                        "aa": "victim-slug",
                        "intelligence": 99,
                        "sources": {"intelligence": "Synthetic benchmark"},
                    },
                    "verified-model": {
                        "aa": "verified-slug",
                        "intelligence": 80,
                        "sources": {
                            "intelligence": "Synthetic benchmark",
                            "aa": "Verified benchmark mapping",
                        },
                    },
                },
                "offers": {
                    "provider/victim": {
                        "provider": "provider",
                        "aa": "victim-slug",
                        "source": "Offer source",
                        "sources": {"aa": "Offer source"},
                    },
                    "provider/legitimate": {
                        "provider": "provider",
                        "aa": "verified-slug",
                        "source": "Offer source",
                        "sources": {"aa": "Offer source"},
                    },
                    "provider/uncredited": {
                        "provider": "provider",
                        "aa": "verified-slug",
                        "sources": {"provider": "Offer source"},
                    },
                    "other-model": {"provider": "provider", "source": "Offer source"},
                },
            }
        )
    )
    monkeypatch.setenv("AEGIS_MODELS_FILE", str(path))
    session = await world.spawn()
    await session.configure(permission="read")
    said = await turn(session, mcp("models_catalog", provider="provider"))
    assert said.startswith("mcp ok: "), said
    rows = {
        row["value"]: row for row in json.loads(said.removeprefix("mcp ok: "))["models"]
    }
    for key in ("provider/victim", "provider/uncredited"):
        row = rows[key]
        assert row["intelligence"] is row["rank"] is row["coding"] is None
        assert {"intelligence", "coding", "benchmark_alias"}.isdisjoint(row["sources"])
    direct = rows["other-model"]
    assert (direct["intelligence"], direct["rank"]) == (99, 1)
    assert direct["sources"]["intelligence"] == "Synthetic benchmark"
    joined = rows["provider/legitimate"]
    assert (joined["intelligence"], joined["rank"]) == (80, 2)
    assert joined["sources"] == {
        "provider": "Offer source",
        "aa": "Offer source",
        "benchmark_alias": "Verified benchmark mapping",
        "intelligence": "Synthetic benchmark",
    }
