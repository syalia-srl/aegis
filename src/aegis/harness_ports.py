"""Ports a harness offers the rest of Aegis.

The caller receives a harness and asks that object. A missing capability is
an object that refuses with a readable reason. ``get_capabilities`` is a
local description: it does not start a CLI or touch the network.
"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from .agents import EFFORTS
from .usage.prices import Prices, codex_prices_for, cursor_prices_for, prices_for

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

    def __init__(self, why: str) -> None:
        self.why = why

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        raise ValueError(self.why)

    def message(self, system: str, prompt: str, schema: type | None = None) -> str:
        raise ValueError(self.why)

    async def complete(self, *args, **kwargs):
        raise ValueError(self.why)


class CliGenerator:
    """One tool-less generation. ``kind`` selects the harness command."""

    available = True
    why = ""

    def __init__(self, kind: str, binary: str) -> None:
        self.kind = kind
        self.binary = binary

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        from . import oneshot

        if self.kind == "cursor":
            return [
                binary or self.binary,
                "-p",
                "--model",
                model,
                "--output-format",
                "json",
                "--mode",
                "ask",
            ]
        return oneshot.argv(
            binary or self.binary, model, schema, system, harness=self.kind
        )

    def message(self, system: str, prompt: str, schema: type | None = None) -> str:
        from . import oneshot

        if self.kind == "cursor":
            text = f"{system}\n\n{prompt}"
        else:
            text = oneshot.message(system, prompt, self.kind)
        if self.kind in {"opencode", "codex", "cursor"} and schema is not None:
            text = f"{text}\n\n{oneshot_schema_request(schema)}"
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
        return oneshot.parse(out, schema)


def oneshot_schema_request(schema: type) -> str:
    return (
        "Reply with one JSON object and nothing else: no markdown fence, no prose. "
        "The object must match this schema:\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )


class Pricer:
    estimated = False

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.estimated = kind == "cursor"
        self._extra: dict[str, Prices] = {}
        self._prefixes: tuple[str, ...] = ()

    def overlay(self, extra: Mapping[str, Prices], prefixes: tuple[str, ...] = ()) -> None:
        self._extra = dict(extra)
        self._prefixes = prefixes
        self.estimated = True

    def rates(self, model: str | None) -> Prices | None:
        if model:
            key = model.split("[", 1)[0].strip().lower()
            if key in self._extra:
                return self._extra[key]
            if any(key.startswith(prefix) for prefix in self._prefixes) and "auto" in self._extra:
                return self._extra["auto"]
        if self.kind == "claude-code":
            return prices_for(model)
        if self.kind == "codex":
            return codex_prices_for(model)
        if self.kind == "cursor":
            return cursor_prices_for(model)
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


class QuotaSource:
    def __init__(self, providers: tuple = ()) -> None:
        self.providers = providers

    def available_for(self, model: str | None) -> bool:
        if not self.providers:
            return False
        provider = self.providers[0]
        if getattr(provider, "fetch", None) is None and not getattr(
            provider, "reports", False
        ):
            # A provider with no permitted fetch still shows as unknown when
            # the harness is installed. The offer stays available so the
            # gauges keep their place; the reading itself stays unknown.
            return bool(provider.available())
        if provider.harness == "opencode":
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
    def __init__(self, kind: str) -> None:
        self.kind = kind

    def billing(self, key_source: str | None, model: str | None, account: str | None) -> str:
        if self.kind == "codex":
            return "codex"
        if self.kind == "claude-code" and key_source not in (None, "none"):
            return "api"
        if self.kind == "opencode" and not (model or "").startswith("opencode-go/"):
            return "api"
        return account or "api"

    def fee_window(self) -> str | None:
        if self.kind == "claude-code":
            return "weekly_all"
        if self.kind == "opencode":
            return "weekly"
        return None


def _providers_for(name: str) -> tuple:
    from .quota import PROVIDERS

    return tuple(p for p in PROVIDERS if p.harness == name)


def equip(harness: Any) -> Any:
    """Attach ports to a constructed harness. Safe to call more than once."""
    if getattr(harness, "_equipped", False):
        return harness
    name = harness.name
    web = getattr(harness, "src", "") == "web"
    binary = getattr(harness, "bin", "") or ""
    if name in {"claude-code", "opencode", "codex", "cursor"}:
        harness.generator = CliGenerator(name, binary)
    else:
        harness.generator = UnavailableGenerator(
            f"{harness.label} has no one-shot calls"
        )
    harness.pricer = Pricer(name if not web else "web")
    harness.quota = QuotaSource(_providers_for(name))
    harness.meter = Meter(name if not web else "web")
    harness.native_locks = name in {"claude-code", "codex", "opencode"}
    harness.keeps_background = name == "claude-code"
    harness._equipped = True

    def check_model(model: str) -> str | None:
        if name == "opencode" and "/" not in model:
            return "an OpenCode model is provider/model, such as opencode-go/deepseek-v4-pro"
        if name == "codex" and "/" not in model:
            return "a Codex model is provider/model, such as openai/gpt-5.5"
        return None

    def pool(model: str | None) -> str | None:
        from .quota_gate import POOLS

        for pool_name, owner in POOLS.items():
            if owner != name:
                continue
            if name == "opencode" and not (model or "").startswith(f"{pool_name}/"):
                continue
            return pool_name
        return None

    def launch_extras(native: Any) -> dict:
        if native is None:
            return {"env": {}, "pin_hook": None, "pin_plugin": None}
        env = {}
        if name == "codex":
            from . import file_lock_native

            env[file_lock_native.SOCKET_ENV] = str(native.path)
        return {
            "env": env,
            "pin_hook": native.claude_hook if name == "claude-code" else None,
            "pin_plugin": native.opencode_plugin() if name == "opencode" else None,
        }

    def parser():
        from .transcript.entries import PARSERS

        factory = PARSERS.get(harness.src)
        return None if factory is None else factory()

    def classify(text: str):
        from .cascade import classify as classify_fall

        return classify_fall(name, text)

    def get_capabilities(model: str | None = None) -> Capabilities:
        efforts: tuple[str, ...]
        if web:
            efforts = ()
        elif name == "pi":
            from .pi.config import EFFORTS as PI_EFFORTS

            efforts = PI_EFFORTS
        else:
            efforts = EFFORTS
        price = harness.pricer.rates(model) is not None if model else harness.pricer.kind in {
            "claude-code",
            "codex",
            "cursor",
        }
        one = Offer(harness.generator.available, harness.generator.why)
        quota_on = harness.quota.available_for(model)
        return Capabilities(
            label=harness.label,
            efforts=efforts,
            permissions=PERMISSIONS,
            models=Offer(not web, "the model is chosen on the page" if web else ""),
            one_shot=one,
            synthesis=one,
            quota=Offer(quota_on, harness.quota.why(model)),
            quota_windows=harness.quota.windows,
            price=Offer(bool(price)),
            cost_estimated=harness.pricer.estimated,
            cost_hidden_when_empty=harness.pricer.estimated,
            context_estimated=name == "cursor",
            context_window=Offer(True),
            cache=Offer(True),
            steer=Offer(bool(harness.steers_mid_turn)),
            harness_tools=Offer("harness_tools" in harness.contains),
            isolated=Offer("isolated" in harness.contains),
            sign_in=Offer(name in {"claude-code", "opencode"}),
            sign_in_paste=name == "opencode",
            sign_in_note="official" if name == "claude-code" else "",
            dynamic_models=Offer(name == "opencode"),
            park=Offer(True),
            cascade=Offer(name in {"claude-code", "opencode"}),
            mcp_transports=tuple(sorted(harness.mcp_transports)),
            settings_agent=name == "claude-code",
            web=web,
            quota_by_model_prefix=name == "opencode",
            extra={},
        )

    harness.check_model = check_model
    harness.pool = pool
    harness.launch_extras = launch_extras
    harness.parser = parser
    harness.classify = classify
    harness.get_capabilities = get_capabilities
    harness.mcp_env_conflict = name == "codex"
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

    return harness_for(name, "claude", "opencode")


def generator_for(name: str, binary: str) -> Any:
    """The one-shot generator of ``name``, bound to the binary the host runs."""
    try:
        gen = lookup(name).generator
    except ValueError:
        return UnavailableGenerator(f"no harness named {name!r}")
    if isinstance(gen, CliGenerator):
        return CliGenerator(gen.kind, binary)
    return gen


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
    from .agents import WEB_PROVIDERS
    from .harness import harness_for

    names = ("claude-code", "opencode", "codex", "cursor", "pi", *WEB_PROVIDERS)
    built = {
        name: harness_for(
            name, claude_bin, opencode_bin, codex_bin, cursor_bin, pi_bin
        )
        for name in names
    }
    if config_root is not None:
        built = bind_local(built, Path(config_root))
    registry = HarnessMap(built)
    set_active(registry)
    return registry


def bind_local(built: dict[str, Any], config_root: Path) -> dict[str, Any]:
    """Apply workspace decorators. They live outside the installed package."""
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
        if provider is not None and getattr(
            cursor.quota.providers[0] if cursor.quota.providers else None, "fetch", None
        ) is None:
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
    spec = importlib.util.spec_from_file_location("aegis.quota.cursor_local", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "aegis.quota"
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    return getattr(module, "PROVIDER", None)
