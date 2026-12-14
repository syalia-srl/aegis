"""Ports a harness offers the rest of Aegis.

Each harness declares its own ports, inherits the defaults here, or leaves
the absent port in place. ``get_capabilities`` is a local description: it
does not start a CLI or touch the network.
"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

PERMISSIONS = ("read", "write", "auto", "full")


@dataclass(frozen=True)
class Offer:
    available: bool
    why: str = ""


@dataclass(frozen=True)
class Capabilities:
    label: str
    efforts: tuple[str, ...]
    permissions: tuple[str, ...]
    models: Offer
    one_shot: Offer
    synthesis: Offer
    quota: Offer
    quota_windows: tuple[tuple[str, str], ...]
    price: Offer
    cost_estimated: bool
    cost_hidden_when_empty: bool
    context_estimated: bool
    context_window: Offer
    cache: Offer
    steer: Offer
    harness_tools: Offer
    isolated: Offer
    sign_in: Offer
    sign_in_paste: bool
    sign_in_note: str
    dynamic_models: Offer
    park: Offer
    cascade: Offer
    mcp_transports: tuple[str, ...]
    settings_agent: bool = False
    web: bool = False
    quota_by_model_prefix: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def wire(self) -> dict:
        return asdict(self)


class UnavailableGenerator:
    available = False
    tools_disabled = False

    def __init__(self, why: str) -> None:
        self.why = why

    def bound(self, binary: str) -> UnavailableGenerator:
        return self

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        raise ValueError(self.why)

    def message(self, system: str, prompt: str, schema: type | None = None) -> str:
        raise ValueError(self.why)

    async def complete(self, *args, **kwargs):
        raise ValueError(self.why)


def schema_request(schema: Any) -> str:
    return (
        "Reply with one JSON object and nothing else: no markdown fence, no prose. "
        "The object must match this schema:\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )


class CliGenerator:
    """One tool-less generation. The harness supplies ``argv`` and ``message``."""

    why = ""
    tools_disabled = True
    asks_schema_in_message = False

    def __init__(self, binary: str) -> None:
        self.binary = binary

    @property
    def available(self) -> bool:
        """Offered when this generator can turn tools off.

        A harness may override this to check the flags its own command needs.
        """
        return self.tools_disabled

    def bound(self, binary: str):
        return type(self)(binary)

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        raise ValueError(f"{type(self).__name__} has no one-shot command")

    def message(self, system: str, prompt: str, schema: type | None = None) -> str:
        text = f"{system}\n\n{prompt}"
        if self.asks_schema_in_message and schema is not None:
            text = f"{text}\n\n{schema_request(schema)}"
        return text

    async def complete(
        self,
        model: str,
        schema: type,
        system: str,
        prompt: str,
        timeout: float,
        cwd: Path,
    ):
        from . import oneshot

        out = await oneshot.run(
            self.argv(self.binary, model, schema, system),
            cwd,
            timeout,
            self.message(system, prompt, schema),
        )
        return oneshot.parse(out, cast(Any, schema))


class NoPrice:
    estimated = False
    prices_offered = False

    def __init__(self) -> None:
        self._extra: dict = {}
        self._prefixes: tuple[str, ...] = ()

    def overlay(self, extra: Mapping, prefixes: tuple[str, ...] = ()) -> None:
        self._extra = dict(extra)
        self._prefixes = prefixes
        self.estimated = True
        self.prices_offered = True

    def rates(self, model: str | None):
        if model:
            key = model.split("[", 1)[0].strip().lower()
            if key in self._extra:
                return self._extra[key]
            if (
                any(key.startswith(prefix) for prefix in self._prefixes)
                and "auto" in self._extra
            ):
                return self._extra["auto"]
        return None

    def estimate(self, model: str | None, usage: Any) -> Decimal | None:
        rates = self.rates(model)
        if rates is None or usage is None:
            return None
        return rates.cost(
            inp=getattr(usage, "input", 0) or 0,
            out=getattr(usage, "output", 0) or 0,
            cc5=getattr(usage, "cache_creation", 0) or 0,
            cc1=0,
            cache_read=getattr(usage, "cache_read", 0) or 0,
        )


class PriceTable(NoPrice):
    prices_offered = True

    def __init__(self, lookup, estimated: bool = False) -> None:
        super().__init__()
        self._lookup = lookup
        self.estimated = estimated

    def rates(self, model: str | None):
        found = super().rates(model)
        if found is not None:
            return found
        return self._lookup(model)


class QuotaSource:
    def __init__(self, providers: tuple = (), by_model_prefix: bool = False) -> None:
        self.providers = providers
        self.by_model_prefix = by_model_prefix

    def available_for(self, model: str | None) -> bool:
        if not self.providers:
            return False
        provider = self.providers[0]
        if getattr(provider, "fetch", None) is None and not getattr(
            provider, "reports", False
        ):
            return bool(provider.available())
        if self.by_model_prefix:
            if model is None:
                return True
            return any((model or "").startswith(f"{p.name}/") for p in self.providers)
        return True

    def why(self, model: str | None) -> str:
        if self.available_for(model):
            return ""
        return "this harness has no quota reading for that model"

    @property
    def windows(self) -> tuple[tuple[str, str], ...]:
        if not self.providers:
            return ()
        return tuple(self.providers[0].bar_windows)

    def replace(self, providers: tuple) -> None:
        self.providers = providers


class Meter:
    def billing(
        self, key_source: str | None, model: str | None, account: str | None
    ) -> str:
        return account or "api"

    def fee_window(self) -> str | None:
        return None


class Ports:
    """Methods a harness inherits until it declares a port of its own.

    Shared attribute defaults live on ``DefaultHarness``.
    """

    efforts: tuple[str, ...]
    permissions: tuple[str, ...]
    models_available: bool
    models_why: str
    sign_in: bool
    sign_in_paste: bool
    sign_in_note: str
    dynamic_models: bool
    cascade_offered: bool
    settings_agent: bool
    web: bool
    quota_by_model_prefix: bool
    context_estimated: bool
    label: str
    src: str
    generator: Any
    pricer: Any
    quota: Any
    steers_mid_turn: bool
    contains: frozenset[str]
    mcp_transports: frozenset[str]

    def check_model(self, model: str) -> str | None:
        return None

    def pool(self, model: str | None) -> str | None:
        return None

    def launch_extras(self, native: Any) -> dict:
        return {"env": {}, "pin_hook": None, "pin_plugin": None}

    def parser(self):
        from .transcript.entries import PARSERS

        factory = PARSERS.get(self.src)
        return None if factory is None else factory()

    def classify(self, text: str):
        return None

    def install_command(self, r: Any, path: str | None, raw_version: str | None):
        return None

    def credential_probe(self, model: str) -> list[str] | None:
        return None

    def sign_in_recipe(self):
        """This harness's login recipe, run with the binary it was given."""
        if not self.sign_in:
            return None
        from .signin.recipes import load_recipes

        recipe = load_recipes().get(getattr(self, "name", ""))
        if recipe is None or not recipe.cmd:
            return recipe
        if recipe.cmd[0] == getattr(self, "default_bin", recipe.cmd[0]):
            recipe.cmd = [getattr(self, "bin", recipe.cmd[0]), *recipe.cmd[1:]]
        return recipe

    def get_capabilities(self, model: str | None = None) -> Capabilities:
        price = (
            self.pricer.rates(model) is not None
            if model
            else bool(getattr(self.pricer, "prices_offered", False))
        )
        one = Offer(self.generator.available, self.generator.why)
        quota_on = self.quota.available_for(model)
        return Capabilities(
            label=self.label,
            efforts=tuple(self.efforts),
            permissions=tuple(self.permissions),
            models=Offer(self.models_available, self.models_why),
            one_shot=one,
            synthesis=one,
            quota=Offer(quota_on, self.quota.why(model)),
            quota_windows=self.quota.windows,
            price=Offer(bool(price)),
            cost_estimated=self.pricer.estimated,
            cost_hidden_when_empty=self.pricer.estimated,
            context_estimated=self.context_estimated,
            context_window=Offer(True),
            cache=Offer(True),
            steer=Offer(bool(self.steers_mid_turn)),
            harness_tools=Offer("harness_tools" in self.contains),
            isolated=Offer("isolated" in self.contains),
            sign_in=Offer(self.sign_in),
            sign_in_paste=self.sign_in_paste,
            sign_in_note=self.sign_in_note,
            dynamic_models=Offer(self.dynamic_models),
            park=Offer(True),
            cascade=Offer(self.cascade_offered),
            mcp_transports=tuple(sorted(self.mcp_transports)),
            settings_agent=self.settings_agent,
            web=self.web,
            quota_by_model_prefix=self.quota_by_model_prefix,
            extra={},
        )


def equip(harness: Any) -> Any:
    """Fill any port the harness left undeclared. Safe to call more than once."""
    if getattr(harness, "_equipped", False):
        return harness
    if not hasattr(harness, "generator"):
        harness.generator = UnavailableGenerator(
            f"{getattr(harness, 'label', 'this harness')} has no one-shot calls"
        )
    if not hasattr(harness, "pricer"):
        harness.pricer = NoPrice()
    if not hasattr(harness, "quota"):
        harness.quota = QuotaSource()
    if not hasattr(harness, "meter"):
        harness.meter = Meter()
    from .harnesses.common import DefaultHarness

    for name in (
        "native_locks",
        "keeps_background",
        "mcp_env_conflict",
        "cleans_resume",
        "efforts",
        "permissions",
        "models_available",
        "models_why",
        "sign_in",
        "sign_in_paste",
        "sign_in_note",
        "sign_in_label",
        "default_bin",
        "dynamic_models",
        "cascade_offered",
        "settings_agent",
        "web",
        "quota_by_model_prefix",
        "context_estimated",
        "name",
        "label",
        "src",
        "cache_ttl_s",
        "park_measured",
        "free_provider_selector",
        "replaceable_tools",
        "scan_prices",
        "scan_default_model",
        "keeps_shell_cwd",
    ):
        if not hasattr(harness, name):
            setattr(harness, name, getattr(DefaultHarness, name))
    for name in (
        "check_model",
        "pool",
        "launch_extras",
        "parser",
        "classify",
        "install_command",
        "credential_probe",
        "sign_in_recipe",
        "get_capabilities",
    ):
        if not hasattr(harness, name):
            setattr(harness, name, getattr(Ports, name).__get__(harness, type(harness)))
    harness._equipped = True
    return harness


class HarnessMap:
    def __init__(self, harnesses: Mapping[str, Any]) -> None:
        self._harnesses = dict(harnesses)

    def named(self, name: str) -> Any:
        try:
            return self._harnesses[name]
        except KeyError:
            raise ValueError(f"no harness named {name!r}") from None

    def items(self):
        return self._harnesses.items()

    def quota_sources(self) -> tuple:
        found = []
        seen = set()
        for _, harness in self._harnesses.items():
            for provider in harness.quota.providers:
                if provider.name not in seen:
                    seen.add(provider.name)
                    found.append(provider)
        return tuple(found)

    def capabilities(self, name: str, model: str | None = None) -> dict | None:
        harness = self._harnesses.get(name)
        if harness is None:
            return None
        return harness.get_capabilities(model).wire()


_ACTIVE: HarnessMap | None = None


def set_active(registry: HarnessMap | None) -> None:
    global _ACTIVE
    _ACTIVE = registry


def active() -> HarnessMap | None:
    return _ACTIVE


def lookup(name: str) -> Any:
    if _ACTIVE is not None and name in dict(_ACTIVE.items()):
        return _ACTIVE.named(name)
    from .harness import harness_for
    from .harnesses.catalog import default_bin

    return harness_for(
        name,
        default_bin("claude-code") or "claude",
        default_bin("opencode") or "opencode",
        default_bin("codex") or "codex",
        default_bin("cursor") or "cursor-agent",
        default_bin("pi") or "pi",
    )


def generator_for(name: str, binary: str) -> Any:
    """The one-shot generator of ``name``, bound to the binary the host runs."""
    try:
        gen = lookup(name).generator
    except ValueError:
        return UnavailableGenerator(f"no harness named {name!r}")
    return gen.bound(binary) if hasattr(gen, "bound") else gen


def offers_dynamic(name: str) -> bool:
    try:
        return bool(lookup(name).get_capabilities().dynamic_models.available)
    except ValueError:
        return False


def assemble(
    claude_bin: str = "claude",
    opencode_bin: str = "opencode",
    codex_bin: str = "codex",
    cursor_bin: str = "cursor-agent",
    pi_bin: str = "pi",
    config_root: Path | None = None,
) -> HarnessMap:
    from .harness import harness_for
    from .harnesses import names as harness_names

    built = {
        name: harness_for(name, claude_bin, opencode_bin, codex_bin, cursor_bin, pi_bin)
        for name in harness_names()
    }
    if config_root is not None:
        built = bind_local(built, Path(config_root))
    registry = HarnessMap(built)
    set_active(registry)
    return registry


def bind_local(built: dict[str, Any], config_root: Path) -> dict[str, Any]:
    """Apply workspace decorators. They live outside the installed package."""
    from .usage.prices import Prices

    local = config_root / ".aegis" / "local"
    price_file = local / "cursor-default-price.json"
    cursor = built.get("cursor")
    if cursor is not None and price_file.is_file():
        data = json.loads(price_file.read_text())
        rates = data.get("rates_usd_per_mtok") or {}
        price = Prices(
            Decimal(str(rates.get("input", "0"))),
            Decimal(str(rates.get("output", "0"))),
            Decimal(str(rates.get("cache_write_5m", rates.get("input", "0")))),
            Decimal(str(rates.get("cache_write_1h", rates.get("input", "0")))),
            Decimal(str(rates.get("cache_read", "0"))),
        )
        extra = {name: price for name in data.get("models") or ()}
        if "default" in extra and "auto" not in extra:
            extra["auto"] = extra["default"]
        cursor.pricer.overlay(extra, tuple(data.get("prefixes") or ()))
        cursor.local_replaces = "cursor-default-price"
    quota_file = local / "cursor_quota.py"
    if cursor is not None and quota_file.is_file():
        provider = _load_cursor_quota(quota_file)
        if (
            provider is not None
            and getattr(
                cursor.quota.providers[0] if cursor.quota.providers else None,
                "fetch",
                None,
            )
            is None
        ):
            cursor.quota.replace((provider,))
            cursor.local_replaces_quota = "cursor-quota"
    bind = local / "harness_bind.py"
    if bind.is_file():
        spec = importlib.util.spec_from_file_location("aegis_local_bind", bind)
        if spec is not None and spec.loader is not None:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if hasattr(module, "bind"):
                built = module.bind(built)
    return built


def _load_cursor_quota(path: Path):
    spec = importlib.util.spec_from_file_location(
        "aegis.harnesses.cursor.quota_local", path
    )
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "aegis.quota"
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    return getattr(module, "PROVIDER", None)
