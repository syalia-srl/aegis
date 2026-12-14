"""How good each model is and what it costs, from the vendored ``data/models.json``.

The scores are Artificial Analysis's Coding and Intelligence Indexes, and the
price is its list price in USD per million tokens. ``scripts/refresh-model-ranking``
rebuilds the packaged file before a release. The ``model-ranking`` workflow
publishes benchmark scores daily and models.dev provider offers hourly.
Instances download that snapshot every 15 minutes into their state directory.
A failed download keeps the last good snapshot; offline instances fall back to
the packaged scores. ``model_ranking: false`` disables downloads.

The file is keyed by the model id an agent names (the catalog's ``value``).
A model is ranked when it has an Intelligence Index. Ranked models order by
Intelligence Index, higher first, the Coding Index breaking ties; unranked ones
go after every ranked one, in the order they were given. The Intelligence Index
orders because Artificial Analysis publishes it for every model it lists, while
many, the newest included, have no Coding Index.

``AEGIS_MODELS_FILE`` names a file read in place of both, so a test can serve
sample scores from a real ``aegis serve``. ``AEGIS_MODELS_URL`` points the
download elsewhere; empty, it never runs, which keeps the tests off the network.
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

from .claude.control import Model


AA_URL = "https://artificialanalysis.ai"
MODELS_DEV_URL = "https://models.dev/api.json"
FREE_SOURCE = "Aegis (derived from models.dev list prices)"


SCORE_FIELDS = ("coding", "intelligence", "price_in", "price_out")
OFFER_FIELDS = (
    "provider",
    "provider_name",
    "model",
    "label",
    "canonical",
    "price_in",
    "price_out",
    "free",
    "tool_call",
    "aa",
)


def _source(value: object) -> str | None:
    if isinstance(value, list) and len(value) == 1:
        return _source(value[0])
    return value.strip() or None if isinstance(value, str) else None


def _url(value: object) -> str | None:
    url = _source(value)
    return url if url and re.fullmatch(r"https?://\S+", url) else None


def _origin(record: dict, fallback: str | None, *urls: str) -> str | None:
    if "source" in record:
        return _source(record["source"])
    return next((url for key in urls if (url := _url(record.get(key)))), fallback)


def _values(
    record: dict, fields: tuple[str, ...], origin: str | None
) -> tuple[dict, dict[str, str]]:
    """An explicit value declaration takes precedence over record and group."""
    declared = record.get("sources")
    declared = declared if isinstance(declared, dict) else {}
    sources = {}
    values = {}
    for key in fields:
        inherited = None if key == "aa" else origin
        source = _source(declared[key]) if key in declared else inherited
        if source and record.get(key) is not None:
            sources[key] = source
            values[key] = record[key]
    return values, sources


def price_source(sources: dict[str, str]) -> str | None:
    names = dict.fromkeys(
        sources[key] for key in ("price_in", "price_out") if key in sources
    )
    return (
        " / ".join(
            "Artificial Analysis list price" if name == "Artificial Analysis" else name
            for name in names
        )
        or None
    )


@dataclass(frozen=True)
class Score:
    aa: str | None  # declared benchmark alias, separate from the model ID
    coding: float | None
    intelligence: float | None
    price_in: float | None
    price_out: float | None
    sources: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RankedBenchmark:
    score: Score
    rank: int | None
    association: dict[str, str] = field(default_factory=dict)

    def wire(self) -> dict:
        return {
            "rank": self.rank,
            "coding": self.score.coding,
            "intelligence": self.score.intelligence,
            "sources": {
                **self.association,
                **{
                    key: self.score.sources[key]
                    for key in ("coding", "intelligence")
                    if key in self.score.sources
                },
            },
        }


@dataclass(frozen=True)
class Ranking:
    refreshed: str  # YYYY-MM-DD, or "" before the first refresh
    models: dict[str, Score]
    url: str | None = None
    catalog_url: str | None = None
    score_source: str | None = None

    offers: dict[str, dict] = field(default_factory=dict)
    catalog_refreshed: str = ""

    @classmethod
    def from_dict(cls, data: dict, fallback: Ranking | None = None) -> Ranking:
        group = _origin(data, None, "source_url", "url")
        models = {}
        used_fallback = False
        for key, record in (data.get("models") or {}).items():
            origin = _origin(record, group, "source_url", "url")
            values, sources = _values(record, (*SCORE_FIELDS, "aa"), origin)
            # Old AA snapshots copied numbers from a slug into a harness or
            # offer ID. The benchmark source never attested to that mapping.
            raw_alias = record.get("aa")
            if (
                origin in {"Artificial Analysis", AA_URL}
                and raw_alias
                and raw_alias != key
                and "aa" not in sources
            ):
                values, sources = _values(record, SCORE_FIELDS, None)
                if (
                    not sources
                    and fallback
                    and (packaged := fallback.score(key))
                    and packaged.aa == raw_alias
                ):
                    models[key] = packaged
                    used_fallback = True
            alias = values.get("aa")
            if not isinstance(alias, str) or not alias.strip():
                sources.pop("aa", None)
                alias = None
            if sources:
                models[key] = Score(
                    alias,
                    *(values.get(field) for field in SCORE_FIELDS),
                    sources=sources,
                )
        catalog_url = _url(data.get("catalog_source_url"))
        offer_group = (
            _source(data["catalog_source"]) if "catalog_source" in data else catalog_url
        )
        offers = {}
        models_dev = catalog_url == MODELS_DEV_URL
        for key, record in (data.get("offers") or {}).items():
            # On the published feed, source_url was provider documentation.
            # The offer values came from the declared models.dev catalogue.
            origin = (
                _origin(record, offer_group)
                if models_dev
                else _origin(record, offer_group, "source_url")
            )
            values, sources = _values(record, OFFER_FIELDS, origin)
            if models_dev:
                declared = record.get("sources")
                declared = declared if isinstance(declared, dict) else {}
                if values.get("tool_call") is False and "tool_call" not in declared:
                    values.pop("tool_call")
                    sources.pop("tool_call")
                if not values.get("canonical"):
                    values.pop("canonical", None)
                    sources.pop("canonical", None)
                if "free" not in declared:
                    values.pop("free", None)
                    sources.pop("free", None)
                    if all(
                        sources.get(field) in {MODELS_DEV_URL, "models.dev"}
                        for field in ("price_in", "price_out")
                    ):
                        values["free"] = values["price_in"] == values["price_out"] == 0
                        sources["free"] = FREE_SOURCE
            if values:
                offers[key] = {
                    "provider": None,
                    "free": None,
                    **values,
                    "sources": sources,
                    "source_url": (
                        catalog_url
                        if models_dev
                        else _url(record.get("source_url")) or _url(origin)
                    )
                    if origin and set(sources.values()) == {origin}
                    else None,
                }
        score_sources = {
            s.sources[field]
            for s in models.values()
            for field in ("coding", "intelligence")
            if field in s.sources
        }
        return cls(
            refreshed=(data.get("refreshed") or "")
            if models and not used_fallback
            else "",
            models=models,
            offers=offers,
            catalog_refreshed=(data.get("catalog_refreshed") or "") if offers else "",
            url=(_url(data.get("source_url")) or _url(data.get("url")))
            if group and score_sources == {group}
            else None,
            catalog_url=catalog_url if offers else None,
            score_source=next(iter(score_sources)) if len(score_sources) == 1 else None,
        )

    def score(self, model: str) -> Score | None:
        return self.models.get(model)

    @staticmethod
    def _metadata(score: Score) -> tuple:
        return tuple(
            (getattr(score, key), score.sources.get(key)) for key in SCORE_FIELDS
        )

    def benchmark_aliases(self) -> dict[str, str]:
        """Resolve declared slugs to model IDs, preferring the canonical ID.

        Identical sourced records are interchangeable. Conflicting aliases
        cannot choose a model when the catalogue has no canonical record.
        """
        matches: dict[str, list[str]] = {}
        for key, score in self.models.items():
            if score.aa and "aa" in score.sources:
                matches.setdefault(score.aa, []).append(key)
        aliases = {}
        for alias, keys in matches.items():
            if alias in self.models:
                aliases[alias] = alias
            else:
                first = min(keys)
                metadata = self._metadata(self.models[first])
                if all(self._metadata(self.models[key]) == metadata for key in keys):
                    aliases[alias] = first
        return aliases

    def catalogue_benchmarks(self) -> dict[str, RankedBenchmark]:
        aliases = self.benchmark_aliases()
        results: dict[str, RankedBenchmark] = {}
        ranks: dict[tuple, int] = {}
        for key in self.order(sorted(self.models)):
            score = self.models[key]
            if score.coding is None and score.intelligence is None:
                continue
            rank = None
            if score.intelligence is not None:
                # Deduplicate copies of the same benchmark. The provenance and
                # scores in the group must agree, even when the slug agrees.
                identity = (
                    score.aa if key not in aliases and "aa" in score.sources else key
                )
                group = (
                    identity,
                    score.intelligence,
                    score.coding,
                    score.sources.get("intelligence"),
                    score.sources.get("coding"),
                )
                rank = ranks.setdefault(group, len(ranks) + 1)
            results[key] = RankedBenchmark(score, rank)
        for key, offer in self.offers.items():
            alias = offer.get("aa")
            source = _source((offer.get("sources") or {}).get("aa"))
            if key in results or not isinstance(alias, str) or not source:
                continue
            target = alias if alias in self.models else aliases.get(alias)
            if target is not None and target in results:
                benchmark = results[target]
                association = {"aa": source}
                if target != alias:
                    association["benchmark_alias"] = benchmark.score.sources["aa"]
                results[key] = replace(benchmark, association=association)
        return results

    def _key(self, model: str) -> tuple[float, float] | None:
        s = self.models.get(model)
        if s is None or s.intelligence is None:
            return None
        return (s.intelligence, s.coding if s.coding is not None else -1.0)

    def order(self, models: Sequence[str]) -> list[str]:
        """The models by Intelligence Index, higher first, the Coding Index
        breaking ties; those with no Intelligence Index last, as given."""
        ranked = [m for m in models if self._key(m) is not None]
        ranked.sort(key=lambda m: self._key(m) or (0.0, 0.0), reverse=True)
        return ranked + [m for m in models if self._key(m) is None]

    def rank(self, model: str, among: Sequence[str]) -> int | None:
        """The model's 1-based place in ``order(among)``, or None when it is
        not among them or has no Intelligence Index."""
        if model not in among or self._key(model) is None:
            return None
        return self.order(among).index(model) + 1


NIGHTLY_URL = (
    "https://raw.githubusercontent.com/syalia-srl/aegis/model-ranking/models.json"
)
FETCH_TIMEOUT_S = 30.0
REFRESH_S = 900.0
RETRY_S = 900.0

# The downloaded file, set by the server (``use``); None reads only the
# packaged one.
_downloaded: Path | None = None


def valid(data: Any) -> bool:
    """A ranking file aegis can read: a date and at least one scored model."""
    if not isinstance(data, dict) or not isinstance(data.get("refreshed"), str):
        return False
    try:
        date.fromisoformat(data["refreshed"])
        if "catalog_refreshed" in data:
            datetime.fromisoformat(data["catalog_refreshed"])
    except (ValueError, TypeError):
        return False
    models = data.get("models")
    if not isinstance(models, dict) or not models:
        return False
    for model in models.values():
        if not isinstance(model, dict) or not isinstance(model.get("aa", ""), str):
            return False
        for key in ("intelligence", "coding", "price_in", "price_out"):
            value = model.get(key)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
            ):
                return False
    offers = data.get("offers", {})
    if not isinstance(offers, dict):
        return False
    for offer in offers.values():
        if (
            not isinstance(offer, dict)
            or not isinstance(offer.get("provider"), str)
            or "free" not in offer
        ):
            return False
        if offer.get("free") is not None and not isinstance(offer["free"], bool):
            return False
        if offer.get("aa") is not None and not isinstance(offer["aa"], str):
            return False
    return any(m.get("intelligence") is not None for m in models.values())


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if valid(data) else None


def use(path: Path | None) -> None:
    """Read ``path``, the last good download, in place of the packaged file
    whenever it is valid and not older; None goes back to the packaged one."""
    global _downloaded
    if path != _downloaded:
        _downloaded = path
        ranking.cache_clear()


def download(path: Path, url: str | None = None) -> bool:
    """Fetch the nightly file into ``path`` when it is valid, atomically, and
    drop the cached ranking. False, and ``path`` untouched, on any failure:
    the network, a body that is not a ranking, or one older than ``path``."""
    url = url if url is not None else os.environ.get("AEGIS_MODELS_URL", NIGHTLY_URL)
    if not url:
        return False
    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_S) as r:
            data = json.loads(r.read())
    except (OSError, ValueError):
        return False
    if not valid(data):
        return False
    have = _read(path)
    if have is not None and (data["refreshed"], data.get("catalog_refreshed", "")) < (
        have["refreshed"],
        have.get("catalog_refreshed", ""),
    ):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)
    ranking.cache_clear()
    return True


@cache
def ranking() -> Ranking:
    if path := os.environ.get("AEGIS_MODELS_FILE"):
        return Ranking.from_dict(json.loads(Path(path).read_text()))
    data = json.loads(resources.files("aegis").joinpath("data/models.json").read_text())
    if _downloaded is not None:
        nightly = _read(_downloaded)
        if nightly is not None and nightly["refreshed"] >= data.get("refreshed", ""):
            return Ranking.from_dict(nightly, Ranking.from_dict(data))
    return Ranking.from_dict(data)


def annotate(models: Sequence[Model], r: Ranking | None = None) -> tuple[Model, ...]:
    """The models with their scores and rank among themselves, and the file's
    price where the harness gave none. Pass one harness's catalog: the rank
    is among the models given."""
    r = r or ranking()
    positions: dict[str, int] = {}
    for index, key in enumerate(r.order([m.value for m in models]), start=1):
        positions.setdefault(key, index)
    out = []
    for m in models:
        s = r.score(m.value)
        own = m.price_in is not None or m.price_out is not None
        if s is None:
            out.append(
                replace(m, price_source="local harness")
                if own and not m.price_source
                else m
            )
            continue
        out.append(
            replace(
                m,
                rank=positions[m.value] if s.intelligence is not None else None,
                coding=s.coding if s.coding is not None else m.coding,
                intelligence=s.intelligence
                if s.intelligence is not None
                else m.intelligence,
                price_source=(m.price_source or "local harness")
                if own
                else price_source(s.sources),
                sources={
                    **m.sources,
                    **{
                        key: source
                        for key, source in s.sources.items()
                        if key in SCORE_FIELDS
                        and (not own or key not in ("price_in", "price_out"))
                    },
                },
                price_in=m.price_in if own else s.price_in,
                price_out=m.price_out if own else s.price_out,
            )
        )
    return tuple(out)
