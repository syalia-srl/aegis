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
import os
import math
from datetime import date, datetime
import urllib.request
from collections.abc import Sequence
from typing import Any
from dataclasses import dataclass, field, replace
from functools import cache
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from .claude.control import Model


@dataclass(frozen=True)
class Score:
    aa: str  # the Artificial Analysis slug
    coding: float | None
    intelligence: float | None
    price_in: float | None
    price_out: float | None


@dataclass(frozen=True)
class Ranking:
    refreshed: str  # YYYY-MM-DD, or "" before the first refresh
    models: dict[str, Score]
    url: str = "https://artificialanalysis.ai"  # the attribution's link

    offers: dict[str, dict] = field(default_factory=dict)
    catalog_refreshed: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> Ranking:
        return cls(
            refreshed=data.get("refreshed") or "",
            offers=data.get("offers") or {},
            catalog_refreshed=data.get("catalog_refreshed") or "",
            url=data.get("url") or "https://artificialanalysis.ai",
            models={
                k: Score(
                    aa=v.get("aa", ""),
                    coding=v.get("coding"),
                    intelligence=v.get("intelligence"),
                    price_in=v.get("price_in"),
                    price_out=v.get("price_out"),
                )
                for k, v in (data.get("models") or {}).items()
            },
        )

    def score(self, model: str) -> Score | None:
        return self.models.get(model)

    def score_for(self, model: str, provider: str | None = None) -> Score | None:
        """``model``'s score, read under ``provider`` when the same id is not
        keyed on its own. A connection's catalog names ``deepseek-v4.1-flash``
        where the file keys the endpoint's ``opencode-go/deepseek-v4.1-flash``.
        """
        s = self.models.get(model)
        if s is None and provider:
            s = self.models.get(f"{provider}/{model}")
        return s

    def _key(
        self, model: str, provider: str | None = None
    ) -> tuple[float, float] | None:
        s = self.score_for(model, provider)
        if s is None or s.intelligence is None:
            return None
        return (s.intelligence, s.coding if s.coding is not None else -1.0)

    def order(self, models: Sequence[str], provider: str | None = None) -> list[str]:
        """The models by Intelligence Index, higher first, the Coding Index
        breaking ties; those with no Intelligence Index last, as given."""
        ranked = [m for m in models if self._key(m, provider) is not None]
        ranked.sort(key=lambda m: self._key(m, provider) or (0.0, 0.0), reverse=True)
        return ranked + [m for m in models if self._key(m, provider) is None]

    def rank(
        self, model: str, among: Sequence[str], provider: str | None = None
    ) -> int | None:
        """The model's 1-based place in ``order(among)``, or None when it is
        not among them or has no Intelligence Index."""
        if model not in among or self._key(model, provider) is None:
            return None
        return self.order(among, provider).index(model) + 1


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
            data = nightly
    return Ranking.from_dict(data)


def provider_of(pool: str | None, base_url: str | None) -> str | None:
    """The catalog provider a connection's model id is keyed by: the pool that
    pays for its sessions, else the endpoint's own name, read as the label
    before its public suffix (``api.commandcode.ai`` -> ``commandcode``)."""
    if pool and pool != "none":
        return pool
    host = urlsplit(base_url or "").hostname or ""
    labels = host.split(".")
    if len(labels) >= 2:
        return labels[-2]
    return host or None


def annotate(
    models: Sequence[Model],
    r: Ranking | None = None,
    provider: str | None = None,
) -> tuple[Model, ...]:
    """The models with their scores and rank among themselves, and the file's
    price where the harness gave none. Pass one harness's catalog: the rank
    is among the models given. A connection's catalog gives a bare model id;
    ``provider`` keys it as the ranking file does."""
    r = r or ranking()
    among = [m.value for m in models]
    out = []
    for m in models:
        s = r.score_for(m.value, provider)
        if s is None:
            out.append(m)
            continue
        own = m.price_in is not None or m.price_out is not None
        out.append(
            replace(
                m,
                rank=r.rank(m.value, among, provider),
                coding=s.coding,
                intelligence=s.intelligence,
                price_source=(m.price_source or "local harness")
                if own
                else "Artificial Analysis list price",
                price_in=m.price_in if own else s.price_in,
                price_out=m.price_out if own else s.price_out,
            )
        )
    return tuple(out)
