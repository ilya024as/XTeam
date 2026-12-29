from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers import cooldowns
from xgpt_os.providers.base import (
    ChatMessage,
    CompletionResult,
    ProviderFailure,
)
from xgpt_os.providers.catalog import (
    ModelDescriptor,
    descriptor_from_config,
    descriptor_from_metadata,
    is_free_model,
    score_descriptor,
)
from xgpt_os.providers.deepseek_web import (
    DEEPSEEK_WEB_PROVIDER_ID,
    DeepSeekWebProvider,
)
from xgpt_os.providers.free_tier import (
    DedupCache,
    FreeTierLedger,
    Pacer,
    dedup_enabled,
    env_int,
    estimate_tokens,
    free_tier_enabled,
    rank_free,
)
from xgpt_os.providers.health import (
    CircuitBreaker,
    RetryPolicy,
    UsageStats,
    normalize_failure,
    tokens_from_usage,
)
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider
from xgpt_os.providers.opencode_bridge import (
    OPENCODE_BRIDGE_PROVIDER_ID,
    OpenCodeBridgeProvider,
)
from xgpt_os.providers.pollinations import (
    POLLINATIONS_PROVIDER_ID,
    PollinationsProvider,
)
from xgpt_os.providers.unorouter import (
    UNOROUTER_PROVIDER_ID,
    UnorouterProvider,
)

EventCallback = Callable[[str, str, dict[str, Any]], Any | Awaitable[Any]]
DeltaCallback = Callable[[str], Any | Awaitable[Any]]

# Unicode ranges that carry no readable meaning: private-use glyphs, zero-width
# joiners/marks, the replacement char, and tag/variation selectors.  Free models
# occasionally spend the whole budget emitting these "glyph clusters" instead of
# an answer; they are non-empty but useless, so we treat them like empty content
# and fall back to the next route.
_GARBLE_RE = re.compile(
    "[\u00ad\u200b\u200d-\u200f\u202a-\u202e\u2060-\u2064\ufeff\ufdd0-\ufdef"
    "\ue000-\uf8ff\ufff0-\uffff\U000e0000-\U000e007f\U000f0000-\U000ffffd]"
)


def _looks_garbled(text: str) -> bool:
    """True when a response is dominated by non-readable glyph characters."""
    stripped = text.strip()
    if len(stripped) < 2:
        return False
    garbled = len(_GARBLE_RE.findall(stripped))
    # A handful of stray marks inside real prose is fine; a response that is
    # mostly glyphs (or where glyphs outnumber letters) is garbage.
    letters = sum(1 for ch in stripped if ch.isalnum())
    return garbled >= 8 or garbled > letters


def _now() -> str:
    return datetime.now(UTC).isoformat()


# A past success is evidence for a bounded time only. Measured on this device:
# five providers reported AVAILABLE while every live chat answered 403/429,
# because one of their catalog routes had answered up to 38 hours earlier. A
# dashboard that says "available" while nothing can answer is worse than no
# dashboard, so a stale success is reported as DEGRADED until it is re-proven.
AVAILABLE_FRESHNESS_SECONDS = 6 * 60 * 60.0

# Providers whose API keys are owned by the local LiteLLM gateway. When that
# gateway is configured, XGPT must not probe their upstream endpoints directly:
# the gateway's own live report is the single source of truth, and a duplicate
# completion probe burns the very free-tier per-minute quota (UnoRouter 429,
# Groq/OpenRouter limits, gateway fallback storms) that the gateway is pacing.
_GATEWAY_MANAGED_ENV_NAMES = frozenset(
    {
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "GROQ_API_KEY",
        "UNOROUTER_API_KEY",
        "KILO_API_KEY",
        "DEEPSEEK_API_KEY",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
    }
)


def _age_seconds(stamp: Any) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0.0, (datetime.now(UTC) - parsed).total_seconds())


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


@dataclass(slots=True)
class GatewayRequest:
    messages: list[ChatMessage]
    task_kind: str = "chat"
    language: str = "en"
    needs: frozenset[str] = frozenset()
    mode: str = "assistant"
    max_tokens: int | None = None
    temperature: float | None = 0.7
    tools: list[dict[str, Any]] | None = None
    response_format: dict[str, Any] | None = None
    stream: bool = True
    max_attempts: int | None = None
    timeout_seconds: float | None = None
    allow_fallback: bool = True
    reasoning_effort: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class GatewayResult:
    text: str
    provider_id: str
    model_id: str
    route_key: str
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    attempts: int = 0
    finish_reason: str | None = None
    tool_calls: tuple[dict[str, Any], ...] = ()
    reasoning_tokens: int = 0
    fallback_used: bool = False
    # Honest model evidence: what the router selected vs what the provider
    # reported actually answering, plus why a fallback route was used.
    selected_model_id: str | None = None
    actual_model_id: str | None = None
    fallback_reason: str | None = None


class GatewayError(Exception):
    def __init__(
        self,
        message: str,
        *,
        kind: str = "exhausted",
        attempts: int = 0,
        last_failure: ProviderFailure | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.attempts = attempts
        self.last_failure = last_failure
        self.provider_id = provider_id
        self.model_id = model_id

    def __str__(self) -> str:
        return self.message


class ModelRoute:
    """One provider/model pair selected by the central gateway."""

    def __init__(
        self,
        router: ModelRouter,
        descriptor: ModelDescriptor,
        config: ProviderConfig,
        adapter: OpenAICompatibleProvider,
    ):
        self.router = router
        self.descriptor = descriptor
        self.config = config
        self.adapter = adapter

    @property
    def id(self) -> str:
        """Provider id (kept for the pre-gateway mission contract)."""

        return self.descriptor.provider_id

    @property
    def provider_id(self) -> str:
        return self.descriptor.provider_id

    @property
    def model(self) -> str:
        return self.descriptor.model_id

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    @property
    def route_key(self) -> str:
        return self.descriptor.route_key

    @property
    def tasks(self) -> tuple[str, ...]:
        return self.descriptor.tasks

    @property
    def configured(self) -> bool:
        return self.config.configured

    async def stream_chat(self, messages: list[ChatMessage], **kwargs: Any) -> AsyncIterator[str]:
        adapter = self.router._adapter_for(self)
        if isinstance(adapter, OpenAICompatibleProvider):
            async for chunk in adapter.stream_chat(messages, **kwargs):
                yield chunk
            return
        async for chunk in adapter.stream_chat(messages):
            yield chunk

    async def complete(self, messages: list[ChatMessage], **kwargs: Any) -> CompletionResult:
        adapter = self.router._adapter_for(self)
        if isinstance(adapter, OpenAICompatibleProvider):
            return await adapter.complete(messages, model=self.model, **kwargs)
        chunks: list[str] = []
        async for chunk in adapter.stream_chat(messages):
            chunks.append(chunk)
        return CompletionResult(text="".join(chunks), model=self.model)

    async def probe(self, *, deep: bool = False) -> tuple[bool, str | None]:
        adapter = self.router._adapter_for(self)
        if isinstance(adapter, OpenAICompatibleProvider):
            success, reason = await adapter.probe(model=self.model)
            if success and deep:
                return await adapter.verify_inference(model=self.model)
            return success, reason
        return await adapter.probe()

    def public_dict(self) -> dict[str, Any]:
        return {
            **self.descriptor.public_dict(),
            **self.router._health.get(self.route_key, {}),
            "circuit": self.router._circuits[self.route_key].snapshot(),
            "usage": self.router._usage[self.route_key].snapshot(),
        }


class ModelRouter:
    """Central model gateway: catalog, capability routing, resilience, usage.

    This is the *only* model gateway in XGPT.  Missions, the API and future
    agents call :meth:`run` instead of talking to a provider directly.
    """

    @staticmethod
    def _make_provider(
        config: ProviderConfig, timeout_seconds: float
    ) -> Any:
        if config.id == UNOROUTER_PROVIDER_ID:
            return UnorouterProvider(config, timeout_seconds)
        if config.id == DEEPSEEK_WEB_PROVIDER_ID:
            return DeepSeekWebProvider(config, timeout_seconds)
        if config.id == OPENCODE_BRIDGE_PROVIDER_ID:
            return OpenCodeBridgeProvider(config, timeout_seconds)
        if config.id == POLLINATIONS_PROVIDER_ID:
            return PollinationsProvider(config, timeout_seconds)
        return OpenAICompatibleProvider(config, timeout_seconds)

    def __init__(
        self,
        settings: Settings,
        database: Any | None = None,
        cooldown_dir: Path | None = None,
    ):
        self.settings = settings
        self.database = database
        self.providers: dict[str, OpenAICompatibleProvider] = {
            config.id: self._make_provider(config, settings.provider_timeout_seconds)
            for config in settings.provider_configs
        }
        self.configs: dict[str, ProviderConfig] = {
            config.id: config for config in settings.provider_configs
        }
        self.routes: dict[str, ModelRoute] = {}
        self._default_routes: dict[str, str] = {}
        self._health: dict[str, dict[str, Any]] = {}
        self._circuits: dict[str, CircuitBreaker] = {}
        self._usage: dict[str, UsageStats] = {}
        self._catalog: dict[str, list[dict[str, Any]]] = {}
        self._catalog_evidence: dict[str, dict[str, Any]] = {}
        self._retry = RetryPolicy(
            max_attempts=settings.provider_max_attempts,
            base_seconds=settings.provider_retry_base_seconds,
            max_seconds=settings.provider_retry_max_seconds,
        )
        self._last_used: dict[str, str] = {}
        self._lock = asyncio.Lock()
        # A live report probes every free route. Repeated dashboard loads must
        # not spend the providers' one-request-per-minute free quota again.
        self._live_cache: dict[bool, tuple[float, dict[str, Any]]] = {}
        self._live_cache_lock = asyncio.Lock()
        # Rate-limit windows outlive the process; restoring them prevents every
        # restart from re-burning an already exhausted free route. Persistence is
        # opt-in so unit tests never touch the live data directory.
        self._cooldown_dir = cooldown_dir
        self._persisted_cooldowns: dict[str, float] = (
            cooldowns.load(cooldown_dir) if cooldown_dir is not None else {}
        )
        # Free-tier quota management: day-windowed accounting, request pacing
        # and (optionally) an exact-match cache so identical prompts cost no
        # quota.  Ceilings come from the environment; 0 means "no ceiling" and
        # only the pacing/demotion rules apply.
        self._free_tier_enabled = free_tier_enabled()
        self._free_tier = FreeTierLedger.load(
            cooldown_dir,
            daily_attempts_limit=env_int("XGPT_FREE_TIER_ATTEMPTS"),
            daily_tokens_limit=env_int("XGPT_FREE_TIER_TOKENS"),
        )
        self._pacer = Pacer()
        self._dedup: DedupCache | None = DedupCache() if dedup_enabled() else None
        self._free_tier_saved_at = 0.0
        for config in settings.provider_configs:
            models = tuple(dict.fromkeys(config.models or (config.model,)))
            for model in models:
                self._add_route(config, model, meta=None, is_default=model == config.model)
        self._load_probes()

    def invalidate_live_cache(self) -> None:
        """Drop live reports after a key, provider or catalog change."""

        self._live_cache.clear()

    def live_report_snapshot(self) -> dict[str, Any] | None:
        """Read-only view of the newest cached live report, without probing.

        The dashboard health pass is synchronous; it must not perform network
        I/O, but it also must not label the gateway DEGRADED while a fresh live
        probe has already proven real responsive routes. This exposes only the
        evidence already collected by ``live_models``.
        """

        entry = self._live_cache.get(False)
        if entry is None:
            return None
        report = deepcopy(entry[1])
        report["cached"] = True
        report["cache_age_seconds"] = round(time.monotonic() - entry[0], 2)
        return report

    # ------------------------------------------------------- cooldown durability
    def _apply_persisted_cooldown(self, route_key: str) -> None:
        """Re-open a stored rate-limit window for this process."""

        expiry = self._persisted_cooldowns.get(route_key)
        if not expiry:
            return
        remaining = float(expiry) - time.time()
        if remaining <= 0:
            self._persisted_cooldowns.pop(route_key, None)
            return
        circuit = self._circuits.get(route_key)
        if circuit is None:
            return
        circuit.cooldown_until = max(
            circuit.cooldown_until, time.monotonic() + remaining
        )
        if circuit.last_error is None:
            circuit.last_error = "Rate limited by provider"

    def _remember_cooldown(self, route_key: str) -> None:
        """Persist the active cooldown so a restart does not burn quota again."""

        circuit = self._circuits.get(route_key)
        if circuit is None:
            return
        remaining = float(
            circuit.snapshot().get("cooldown_remaining_seconds") or 0.0
        )
        if remaining <= 0:
            return
        self._persisted_cooldowns[route_key] = time.time() + remaining
        if self._cooldown_dir is not None:
            cooldowns.save(self._cooldown_dir, self._persisted_cooldowns)
        # Keep the quota ledger in step with a cooldown the circuit decided on:
        # a route that must not be called must not be counted as usable.
        self._free_tier.mark_cooled(route_key, self._persisted_cooldowns[route_key])
        self._save_free_tier(force=True)

    def _forget_cooldown(self, route_key: str) -> None:
        if self._persisted_cooldowns.pop(route_key, None) is not None:
            if self._cooldown_dir is not None:
                cooldowns.save(self._cooldown_dir, self._persisted_cooldowns)
        self._free_tier.mark_cooled(route_key, None)

    def _save_free_tier(self, *, force: bool = False) -> None:
        """Persist quota accounting at most every 30 s (best effort)."""

        if self._cooldown_dir is None:
            return
        now = time.time()
        if not force and now - self._free_tier_saved_at < 30.0:
            return
        self._free_tier_saved_at = now
        self._free_tier.save(self._cooldown_dir)

    # ------------------------------------------------------------------ probes
    def _load_route_probes(self, route: ModelRoute) -> None:
        if self.database is None or not hasattr(self.database, "get_model_probes"):
            return
        keys = [route.route_key]
        # Legacy provider IDs kept probes under a different route key.
        legacy_prefixes = {
            "openrouter-auto": "openrouter-free",
        }
        old = legacy_prefixes.get(route.provider_id)
        if old:
            keys.append(f"{old}::{route.model_id}")
        rows = []
        for key in keys:
            try:
                rows.extend(self.database.get_model_probes(key))
            except Exception:
                continue
        for row in rows:
            try:
                capability = str(row["capability"])
                passed = bool(row["passed"])
            except (KeyError, TypeError, IndexError):
                continue
            route.descriptor.verified[capability] = passed
            if capability == "inference" and passed:
                health = self._health.get(route.route_key)
                if health is not None:
                    checked_at = None
                    try:
                        checked_at = row["checked_at"]
                    except (KeyError, IndexError, TypeError):
                        pass
                    # Persisted capability evidence without a timestamp cannot
                    # establish current liveness. In particular, never stamp an
                    # old or malformed probe as "now" during router startup.
                    if checked_at:
                        health["state"] = "AVAILABLE"
                        health["catalog_verified"] = True
                        health["last_successful_request_at"] = (
                            health.get("last_successful_request_at") or checked_at
                        )

    def _load_probes(self) -> None:
        for route in self.routes.values():
            self._load_route_probes(route)

    # ------------------------------------------------------------------ routes
    def _add_route(
        self,
        config: ProviderConfig,
        model_id: str,
        *,
        meta: dict[str, Any] | None = None,
        is_default: bool = False,
    ) -> ModelRoute:
        route_key = f"{config.id}::{model_id}"
        existing = self.routes.get(route_key)
        if meta is not None:
            descriptor = descriptor_from_metadata(
                config.id,
                model_id,
                meta,
                provider_priority=config.priority,
                configured_tasks=config.tasks,
            )
        elif existing is not None:
            descriptor = existing.descriptor
        else:
            descriptor = descriptor_from_config(
                config.id,
                model_id,
                name=config.name if model_id == config.model else f"{config.name} · {model_id}",
                provider_priority=config.priority,
                tasks=config.tasks,
                cost_class=config.cost_class,
            )
        if existing is not None:
            descriptor.verified = existing.descriptor.verified
            descriptor.route_key = route_key
        if config.id == DEEPSEEK_WEB_PROVIDER_ID:
            adapter: Any = DeepSeekWebProvider(
                config, self.settings.provider_timeout_seconds, model=model_id
            )
        elif config.id == OPENCODE_BRIDGE_PROVIDER_ID:
            adapter = OpenCodeBridgeProvider(
                config, self.settings.provider_timeout_seconds, model=model_id
            )
        elif config.id == POLLINATIONS_PROVIDER_ID:
            adapter = PollinationsProvider(
                config, self.settings.provider_timeout_seconds, model=model_id
            )
        else:
            adapter = OpenAICompatibleProvider(
                config, self.settings.provider_timeout_seconds, model=model_id
            )
        route = ModelRoute(self, descriptor, config, adapter)
        self.routes[route_key] = route
        if is_default or config.id not in self._default_routes:
            self._default_routes[config.id] = route_key
        if route_key not in self._health:
            self._health[route_key] = {
                "state": "UNVERIFIED" if config.configured else "NOT_CONFIGURED",
                "last_checked_at": None,
                "last_successful_request_at": None,
                "last_successful_check_at": None,
                "catalog_verified": meta is not None,
                "failure_reason": None,
            }
        else:
            self._health[route_key]["state"] = (
                "UNVERIFIED" if config.configured else "NOT_CONFIGURED"
            )
            if meta is not None:
                self._health[route_key]["catalog_verified"] = True
        self._circuits.setdefault(
            route_key,
            CircuitBreaker(
                failure_threshold=self.settings.circuit_failure_threshold,
                recovery_seconds=self.settings.circuit_recovery_seconds,
            ),
        )
        self._apply_persisted_cooldown(route_key)
        self._usage.setdefault(route_key, UsageStats())
        if existing is None:
            self._load_route_probes(route)
        return route

    def _adapter_for(self, route: ModelRoute) -> Any:
        provider = self.providers.get(route.provider_id)
        if provider is None:
            return route.adapter
        if isinstance(provider, DeepSeekWebProvider):
            # One adapter per model: deepseek-reasoner must keep thinking on.
            return route.adapter
        if not isinstance(provider, OpenAICompatibleProvider):
            # Test doubles / future adapters expose a single configured model.
            return provider
        if getattr(provider, "model", None) == route.model_id:
            return provider
        return route.adapter

    def _default_route(self, provider_id: str) -> ModelRoute | None:
        route_key = self._default_routes.get(provider_id)
        if route_key:
            return self.routes.get(route_key)
        return next(
            (route for route in self.routes.values() if route.provider_id == provider_id),
            None,
        )

    def _route_by_key(self, key: str) -> ModelRoute | None:
        if key in self.routes:
            return self.routes[key]
        return self._default_route(key)

    # ------------------------------------------------------------------ catalog
    def _reported_state(self, route_key: str) -> str:
        """Provider state as evidence supports it, not as history remembers it."""

        health = self._health.get(route_key) or {}
        state = str(health.get("state") or "UNKNOWN")
        if state not in {"AVAILABLE", "UNVERIFIED"}:
            return state
        age = _age_seconds(health.get("last_successful_request_at"))
        if state == "UNVERIFIED":
            # A catalog refresh re-adds every route and resets its stored label
            # to UNVERIFIED. That must not hide a real answer from minutes ago:
            # the dashboard would claim "unverified" next to its own recent
            # success timestamp. A recorded failure still wins over the label.
            if health.get("failure_reason") or age is None:
                return "UNVERIFIED"
            return "AVAILABLE" if age <= AVAILABLE_FRESHNESS_SECONDS else "UNVERIFIED"
        if age is None:
            # AVAILABLE without any successful inference record cannot be
            # justified to the owner; report it as degraded instead.
            return "DEGRADED"
        return "AVAILABLE" if age <= AVAILABLE_FRESHNESS_SECONDS else "DEGRADED"

    def _freshness_note(self, routes: list[ModelRoute]) -> str | None:
        """Explain why a provider that once answered is now reported degraded."""

        ages: list[float | None] = []
        for route in routes:
            health = self._health.get(route.route_key) or {}
            if str(health.get("state") or "") != "AVAILABLE":
                continue
            ages.append(_age_seconds(health.get("last_successful_request_at")))
        if not ages:
            return None
        known = [age for age in ages if age is not None]
        if not known:
            return (
                "این ارائه‌دهنده هیچ پاسخ موفق واقعی ثبت‌شده‌ای ندارد؛ علامت "
                "«در دسترس» آن معتبر نیست تا دوباره آزمایش شود."
            )
        newest = min(known)
        if newest <= AVAILABLE_FRESHNESS_SECONDS:
            return None
        hours = round(newest / 3600.0, 1)
        return (
            f"آخرین پاسخ موفق این ارائه‌دهنده حدود {hours} ساعت پیش بود؛ وضعیت تا "
            "آزمایش دوباره «افت‌کرده» گزارش می‌شود."
        )

    def list_models(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for provider_id in sorted(
            self.providers, key=lambda key: (self.configs[key].priority, key)
        ):
            config = self.configs[provider_id]
            route = self._default_route(provider_id)
            health = self._health.get(route.route_key, {}) if route else {}
            provider_routes = [
                item for item in self.routes.values() if item.provider_id == provider_id
            ]
            route_states = [
                self._reported_state(item.route_key) for item in provider_routes
            ]
            provider_state = health.get("state", "NOT_CONFIGURED")
            if "AVAILABLE" in route_states:
                provider_state = "AVAILABLE"
            elif "AUTH_FAILED" in route_states:
                provider_state = "AUTH_FAILED"
            elif any(
                state in {"DEGRADED", "OPEN", "COOLDOWN"} for state in route_states
            ):
                provider_state = "DEGRADED"
            auth_reason = next(
                (
                    self._health.get(r.route_key, {}).get("failure_reason")
                    for r in provider_routes
                    if self._reported_state(r.route_key) == "AUTH_FAILED"
                    and self._health.get(r.route_key, {}).get("failure_reason")
                ),
                None,
            )
            rows.append(
                {
                    **config.public_dict(),
                    "state": provider_state,
                    "last_checked_at": health.get("last_checked_at"),
                    "last_successful_request_at": health.get("last_successful_request_at"),
                    "last_successful_check_at": health.get("last_successful_check_at"),
                    "catalog_verified": bool(health.get("catalog_verified")),
                    "failure_reason": (
                        auth_reason
                        or health.get("failure_reason")
                        or (
                            None
                            if provider_state == "AVAILABLE"
                            else self._freshness_note(provider_routes)
                        )
                    ),
                    "cost_verified": False,
                    "model_count": len(provider_routes),
                    "free_model_count": sum(
                        1 for item in provider_routes if item.descriptor.is_free
                    ),
                    "catalog_free_count": self._catalog_evidence.get(provider_id, {}).get(
                        "free", 0
                    ),
                    "catalog_evidence": self._catalog_evidence.get(provider_id, {}),
                    "circuit": (
                        self._circuits[route.route_key].snapshot() if route else None
                    ),
                    "usage": (
                        self._usage[route.route_key].snapshot() if route else None
                    ),
                }
            )
        return rows

    def add_provider(self, config: ProviderConfig) -> dict[str, Any] | None:
        """Activate a curated provider at runtime without restarting the app."""

        if config.id in self.providers or not config.configured:
            return None
        self._catalog.pop(config.id, None)
        self._catalog_evidence.pop(config.id, None)
        self.invalidate_live_cache()
        self.providers[config.id] = self._make_provider(
            config, self.settings.provider_timeout_seconds
        )
        self.configs[config.id] = config
        for model_id in dict.fromkeys(config.models or (config.model,)):
            self._add_route(config, model_id, meta=None, is_default=model_id == config.model)
        self._load_probes()
        return next(
            (item for item in self.list_models() if item["id"] == config.id), None
        )

    async def check_provider(self, provider_id: str) -> dict[str, Any] | None:
        """Validate a configured key with a real catalog request and bounded timing."""

        config = self.configs.get(provider_id)
        adapter = self.providers.get(provider_id)
        if config is None or adapter is None:
            return None
        started = time.perf_counter()
        result: dict[str, Any] = {
            "provider_id": provider_id,
            "configured": config.configured,
            "credential_configured": bool(config.api_key),
            "checked_at": _now(),
        }
        if not config.configured:
            result.update(valid=False, http_status=None, latency_ms=None,
                          reason="کلید یا تنظیمات ارائهدهنده کامل نیست", model_count=0)
            return result
        if not config.catalog_discovery:
            config = replace(config, catalog_discovery=True)
            self.configs[provider_id] = config
            adapter.config = config
        try:
            catalog = await asyncio.wait_for(
                adapter.fetch_catalog(), timeout=min(self.settings.provider_timeout_seconds, 15.0)
            )
        except TimeoutError:
            catalog = None
            reason = "درخواست به ارائهدهنده زمانگیر شد"
            status: int | None = None
            auth_error = False
        except ProviderFailure as error:
            catalog = None
            reason = error.message
            status = error.status_code
            auth_error = bool(error.auth_error)
        except Exception:
            catalog = None
            reason = "بررسی ارائهدهنده ناموفق بود"
            status = None
            auth_error = False
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        result["latency_ms"] = latency_ms
        result["http_status"] = status if catalog is None else 200
        if catalog is None:
            summary = await self._record_catalog_failure(config, reason)
            # Reflect auth/rate-limit failures into route health so Models tab
            # shows the real cause, not a stale generic state.
            route = self._default_route(provider_id)
            if route is not None:
                h = self._health.get(route.route_key, {})
                h["last_checked_at"] = result["checked_at"]
                h["failure_reason"] = reason
                if auth_error:
                    h["state"] = "AUTH_FAILED"
                else:
                    # Region/policy blocks, timeouts and 429s are transient
                    # facts about the network, not a rejected credential.
                    h["state"] = "DEGRADED"
                self._health[route.route_key] = h
            self.invalidate_live_cache()
            result.update(
                valid=False,
                reason=reason,
                model_count=0,
                catalog_evidence=self._catalog_evidence.get(provider_id, summary),
            )
            return result
        # The catalog was already fetched above; applying it directly avoids a
        # second network call and its rate-limit cost.
        provider_summary = await self._apply_catalog(config, catalog)
        result.update(
            valid=True,
            reason=None,
            model_count=len(catalog),
            free_models=provider_summary.get("free", 0),
            routes_added=provider_summary.get("added", 0),
            catalog_evidence=self._catalog_evidence.get(provider_id, provider_summary),
        )
        return result

    def remove_provider(self, provider_id: str) -> bool:
        if provider_id not in self.providers:
            return False
        self._catalog.pop(provider_id, None)
        self._catalog_evidence.pop(provider_id, None)
        self.invalidate_live_cache()
        self.providers.pop(provider_id, None)
        self.configs.pop(provider_id, None)
        self._default_routes.pop(provider_id, None)
        for route_key in [
            key for key, route in self.routes.items() if route.provider_id == provider_id
        ]:
            self.routes.pop(route_key, None)
            self._health.pop(route_key, None)
            self._circuits.pop(route_key, None)
            self._usage.pop(route_key, None)
        return True

    def list_catalog(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for route in sorted(
            self.routes.values(),
            key=lambda item: (
                item.config.priority,
                item.descriptor.model_id,
            ),
        ):
            row = route.public_dict()
            # A route card must not say AVAILABLE for a success that is days
            # old while its provider row says DEGRADED; both read the same
            # reconciled state and the same freshness note.
            state = self._reported_state(route.route_key)
            row["state"] = state
            if state == "DEGRADED" and not row.get("failure_reason"):
                row["failure_reason"] = self._freshness_note([route])
            rows.append(row)
        return rows

    async def refresh_catalog(
        self, provider_ids: list[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """Fetch all catalogs concurrently, then apply results atomically.

        A single slow or unreachable provider must not consume the startup
        budget or block discovery of the others.  Each fetch is bounded and
        runs outside the route lock.
        """

        self.invalidate_live_cache()
        targets = [
            config
            for config in self.configs.values()
            if (provider_ids is None or config.id in provider_ids)
            and config.catalog_discovery
            and config.configured
            and self.providers.get(config.id) is not None
        ]
        timeout = min(self.settings.provider_timeout_seconds, 15.0)

        async def fetch(
            config: ProviderConfig,
        ) -> tuple[ProviderConfig, list[dict[str, Any]] | None, str | None]:
            adapter = self.providers[config.id]
            try:
                models = await asyncio.wait_for(adapter.fetch_catalog(), timeout=timeout)
                return config, models, None
            except TimeoutError:
                return config, None, "Catalog refresh timed out"
            except ProviderFailure as exc:
                return config, None, exc.message
            except Exception:
                return config, None, "Catalog refresh failed or timed out"

        fetched = await asyncio.gather(*(fetch(config) for config in targets))
        summary: dict[str, dict[str, Any]] = {}
        for config, models, error in fetched:
            if models is None:
                summary[config.id] = await self._record_catalog_failure(config, error)
            else:
                summary[config.id] = await self._apply_catalog(config, models)
        return summary

    async def _record_catalog_failure(
        self, config: ProviderConfig, error: str | None
    ) -> dict[str, Any]:
        """Record a bounded catalog failure without touching unrelated routes."""

        async with self._lock:
            route = self._default_route(config.id)
            if route is not None:
                health = self._health[route.route_key]
                health["state"] = "DEGRADED"
                health["failure_reason"] = (error or "catalog unavailable")[:300]
                health["last_checked_at"] = _now()
            summary = {
                "models": 0,
                "free": 0,
                "added": 0,
                "error": (error or "catalog unavailable")[:300],
            }
            self._catalog_evidence[config.id] = {**summary, "checked_at": _now()}
            return summary

    async def _apply_catalog(
        self, config: ProviderConfig, models: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Apply one already-fetched catalog atomically to routes and evidence."""

        async with self._lock:
            self._catalog[config.id] = models
            ids = {item.get("id") for item in models}
            free_count = 0
            added = 0
            for meta in models:
                model_id = meta.get("id")
                if not isinstance(model_id, str) or not model_id:
                    continue
                free = is_free_model(meta)
                if free:
                    free_count += 1
                # Paid or unknown-priced models are never auto-routed; the
                # operator's configured model is always kept.
                if model_id != config.model and not free:
                    continue
                before = len(self.routes)
                self._add_route(
                    config,
                    model_id,
                    meta=meta,
                    is_default=model_id == config.model,
                )
                if len(self.routes) > before:
                    added += 1
            route = self._default_route(config.id)
            if route is not None:
                health = self._health[route.route_key]
                health["last_checked_at"] = _now()
                if config.model in ids:
                    health["catalog_verified"] = True
                    health["last_successful_check_at"] = _now()
                    health["failure_reason"] = None
                    if health["state"] == "DEGRADED":
                        health["state"] = "UNVERIFIED"
                else:
                    health["catalog_verified"] = False
                    health["state"] = "DEGRADED"
                    health["failure_reason"] = (
                        "Configured model was not present in the provider catalog"
                    )
            summary = {
                "models": len(models),
                "free": free_count,
                "added": added,
                "error": None,
            }
            self._catalog_evidence[config.id] = {**summary, "checked_at": _now()}
            return summary

    # --------------------------------------------------------------- selection
    def _route_tier(self, route: ModelRoute) -> int:
        """Evidence tier for automatic selection. Lower is stronger.

        0 — this route produced a real answer within the freshness window.
        1 — the catalog/key check is fresh.
        2 — configured only, or inference evidence is historical; never claim it
            as a live AutoRoute route.
        """

        health = self._health.get(route.route_key, {})
        if health.get("failure_reason"):
            # A recorded failure is newer evidence than an older success; do not
            # keep advertising the route as "live" until it answers again.
            return 2
        success_age = _age_seconds(health.get("last_successful_request_at"))
        if success_age is not None and success_age <= AVAILABLE_FRESHNESS_SECONDS:
            return 0
        check_age = _age_seconds(health.get("last_successful_check_at"))
        if (
            health.get("catalog_verified")
            and check_age is not None
            and check_age <= AVAILABLE_FRESHNESS_SECONDS
        ):
            return 1
        # The persisted capability flag is useful metadata, but without a
        # fresh timestamp it is historical evidence, not current route health.
        # A recent real answer already qualifies above as tier 0.
        if (
            route.descriptor.verified.get("inference") is True
            and success_age is not None
            and success_age <= AVAILABLE_FRESHNESS_SECONDS
        ):
            return 1
        return 2

    def _route_score(self, route: ModelRoute, request: GatewayRequest) -> float:
        usage = self._usage[route.route_key]
        circuit = self._circuits[route.route_key]
        health = self._health.get(route.route_key, {})
        success_age = _age_seconds(health.get("last_successful_request_at"))
        descriptor = route.descriptor
        if (
            descriptor.verified.get("inference") is True
            and (success_age is None or success_age > AVAILABLE_FRESHNESS_SECONDS)
        ):
            descriptor = replace(
                descriptor,
                verified={**descriptor.verified, "inference": False},
            )
        score = score_descriptor(
            descriptor,
            task_kind=request.task_kind,
            language=request.language,
            needs=request.needs,
            latency_ms=usage.ewma_latency_ms,
            failures=circuit.failures,
        )
        if success_age is not None and success_age <= AVAILABLE_FRESHNESS_SECONDS:
            # A recent completed request is stronger evidence than a large
            # context window or an unverified capability claim.
            score += 25.0
        if health.get("failure_reason"):
            score -= 15.0
        if self._last_used.get(request.task_kind) == route.route_key:
            score -= 4.0
        return score

    def candidates(
        self,
        task_kind: str,
        language: str = "en",
        needs: frozenset[str] = frozenset(),
        prompt_tokens: int = 0,
        diagnostics: list[dict[str, Any]] | None = None,
    ) -> list[ModelRoute]:
        request = GatewayRequest(
            messages=[], task_kind=task_kind, language=language, needs=needs
        )
        configured = [
            route
            for route in self.routes.values()
            if route.config.enabled
            and route.config.configured
            # A confirmed 401/403 must not be retried after the circuit
            # half-opens; only an explicit verification can clear this state.
            and self._health.get(route.route_key, {}).get("state") != "AUTH_FAILED"
        ]
        strict = [
            route
            for route in configured
            if route.descriptor.supports(task_kind)
            and self._circuits[route.route_key].can_attempt()
        ]
        if not strict:
            # Never dead-end on a metadata gap: text models can still answer
            # with a prompt-level fallback.  Vision is the exception because a
            # text-only model cannot see the image.
            strict = [
                route
                for route in configured
                if route.descriptor.text_output
                and (task_kind != "vision" or route.descriptor.vision_input)
                and self._circuits[route.route_key].can_attempt()
            ]
        # Hard capability needs must filter candidates even when task_kind is
        # plain "chat". For example the assistant tool loop attaches tool
        # schemas and asks for needs={"tools"}; selecting a text-only bridge
        # that silently discards the schemas would make the loop fake itself.
        # Only restrict when at least one capable route exists, so a metadata
        # gap still falls back instead of dead-ending.
        if needs & {"tools", "vision"}:
            capable = [
                route
                for route in strict
                if ("tools" not in needs or route.descriptor.supports_tools)
                and ("vision" not in needs or route.descriptor.vision_input)
            ]
            if capable:
                strict = capable
        # Never let a merely configured route jump ahead of a model that
        # actually answered recently. The tier is the primary key; descriptor
        # quality, cost and latency only order routes inside the same tier.
        # For tool requests, a route whose tool calling was actually executed
        # and verified outranks a route that only advertises ``tools`` in its
        # catalog metadata (catalog claims can be stale or wrong).
        def tool_evidence(route: ModelRoute) -> int:
            if "tools" not in needs:
                return 0
            verified = route.descriptor.verified.get("tools")
            if verified is True:
                return 2
            if verified is False:
                return -1
            return 0

        ordered = sorted(
            strict,
            key=lambda route: (
                -self._route_tier(route),
                tool_evidence(route),
                self._route_score(route, request),
            ),
            reverse=True,
        )
        # Context-window fit: never select a route whose known context window
        # cannot hold this prompt plus a minimal output allowance. Unknown
        # context_length (0) stays eligible rather than guessing.
        if prompt_tokens > 0:
            fitting: list[ModelRoute] = []
            for route in ordered:
                context_limit = int(route.descriptor.context_length or 0)
                # Reserve a small output budget so a prompt equal to the full
                # window is refused before the provider rejects it.
                reserve = min(1024, max(256, context_limit // 8)) if context_limit else 0
                if context_limit > 0 and prompt_tokens + reserve > context_limit:
                    if diagnostics is not None:
                        diagnostics.append(
                            {
                                "route_key": route.route_key,
                                "reason": "context_limit",
                                "prompt_tokens": prompt_tokens,
                                "context_length": context_limit,
                            }
                        )
                    continue
                fitting.append(route)
            ordered = fitting
        if not self._free_tier_enabled:
            return ordered
        # Quota-aware layer: demote a route that is cooling down, has just
        # failed, or has already spent most of its daily allowance.  With no
        # quota pressure this returns the router's own order untouched.
        return rank_free(
            ordered,
            ledger=self._free_tier,
            prompt_tokens=prompt_tokens,
            pinned=self._last_used.get(task_kind),
        )

    def record_execution_capability(
        self, provider_id: str, model_id: str, capability: str
    ) -> bool:
        """Verify a capability from a real executed tool call, not advertising.

        Missions call this only after schema validation, policy approval and a
        successful gateway execution. A stale catalog claim can therefore never
        make a model "tool-capable" on its own.
        """

        route_key = f"{provider_id}::{model_id}"
        route = self.routes.get(route_key)
        if route is None:
            return False
        route.descriptor.verified[capability] = True
        if self.database is not None and hasattr(self.database, "save_model_probe"):
            self.database.save_model_probe(
                route_key,
                capability,
                True,
                {"source": "live_tool_execution", "capability": capability},
            )
        return True

    # ------------------------------------------------------------------- verify
    async def verify(self, provider_id: str) -> dict[str, Any] | None:
        route = self._default_route(provider_id)
        if route is None:
            return None
        success, reason = await route.probe()
        health = self._health[route.route_key]
        health["last_checked_at"] = _now()
        health["failure_reason"] = reason
        health["catalog_verified"] = success
        if not route.config.configured:
            health["state"] = "NOT_CONFIGURED"
        elif success:
            health["state"] = (
                "AVAILABLE" if health["last_successful_request_at"] else "UNVERIFIED"
            )
        else:
            health["state"] = "DEGRADED"
        if success:
            health["last_successful_check_at"] = _now()
        return next(
            (model for model in self.list_models() if model["id"] == provider_id), None
        )

    async def verify_route(
        self, route_key: str, *, deep: bool = False, probe_suite: bool = False
    ) -> dict[str, Any] | None:
        route = self._route_by_key(route_key)
        if route is None:
            return None
        success, reason = await route.probe(deep=deep)
        health = self._health[route.route_key]
        health["last_checked_at"] = _now()
        health["failure_reason"] = reason
        health["catalog_verified"] = success
        if success:
            health["state"] = "AVAILABLE" if deep else "UNVERIFIED"
            health["last_successful_check_at"] = _now()
            if deep:
                health["last_successful_request_at"] = _now()
                self._circuits[route.route_key].record_success()
                self._forget_cooldown(route.route_key)
                self._usage[route.route_key].record(success=True, latency_ms=0)
                route.descriptor.verified["inference"] = True
                if self.database is not None and hasattr(self.database, "save_model_probe"):
                    self.database.save_model_probe(
                        route.route_key,
                        "inference",
                        True,
                        {"source": "deep_verify"},
                    )
        else:
            health["state"] = "DEGRADED"
            self._circuits[route.route_key].record_failure(reason or "verification failed")
        if probe_suite and success:
            await self.probe_capabilities(route)
        return next(
            (item for item in self.list_catalog() if item["route_key"] == route.route_key),
            None,
        )

    async def probe_capabilities(self, route: ModelRoute) -> dict[str, bool]:
        adapter = self._adapter_for(route)
        results: dict[str, bool] = {}
        # Free pools commonly allow one request per minute per model. A suite
        # fires several probes back-to-back, so the first 429 must stop the rest
        # instead of turning earlier proof into a false capability claim.
        deferred: set[str] = set()
        rate_limited = False

        async def run_probe(name: str, messages: list[ChatMessage], **kwargs: Any) -> CompletionResult | None:
            nonlocal rate_limited
            if rate_limited:
                return None
            try:
                if isinstance(adapter, OpenAICompatibleProvider):
                    result = await adapter.complete(
                        messages,
                        model=route.model_id,
                        max_tokens=1024,
                        temperature=0,
                        **kwargs,
                    )
                else:
                    chunks: list[str] = []
                    async for chunk in adapter.stream_chat(messages):
                        chunks.append(chunk)
                    result = CompletionResult(text="".join(chunks), model=route.model_id)
                results[name] = bool(result.text.strip() or result.tool_calls)
                return result
            except ProviderFailure as exc:
                if exc.status_code == 429 or exc.kind == "rate_limited":
                    rate_limited = True
                    if route.descriptor.verified.get(name) is True:
                        results[name] = True
                        deferred.add(name)
                    return None
                results[name] = False
                return None
            except Exception:
                results[name] = False
                return None

        inference = await run_probe(
            "inference", [ChatMessage("user", "Reply with exactly: XGPT-READY")]
        )
        if inference is not None:
            results["inference"] = bool(inference.text.strip())
        persian = await run_probe(
            "persian", [ChatMessage("user", "فقط بنویس: آماده")]
        )
        if persian is not None:
            results["persian"] = bool(re.search(r"[\u0600-\u06ff]", persian.text))
        json_result = await run_probe(
            "json",
            [
                ChatMessage(
                    "system",
                    "Return only a JSON object with the key ok set to true. No markdown.",
                ),
                ChatMessage("user", "Confirm."),
            ],
            response_format={"type": "json_object"},
        )
        if json_result is not None:
            try:
                parsed = json.loads(json_result.text)
                results["json"] = isinstance(parsed, dict) and parsed.get("ok") is True
            except (json.JSONDecodeError, TypeError):
                results["json"] = False
        code_result = await run_probe(
            "code",
            [
                ChatMessage(
                    "user",
                    "Return only Python code that prints 4. No markdown fences.",
                )
            ],
        )
        if code_result is not None:
            results["code"] = bool(
                re.search(r"\b(print|return|def)\b", code_result.text)
            )
        tools_result = await run_probe(
            "tools",
            [ChatMessage("user", "Call the ping tool with value 1.")],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "description": "Echo a value",
                        "parameters": {
                            "type": "object",
                            "properties": {"value": {"type": "integer"}},
                            "required": ["value"],
                        },
                    },
                }
            ],
        )
        if tools_result is not None:
            verified_call = False
            for call in tools_result.tool_calls or ():
                function = call.get("function") if isinstance(call, dict) else getattr(call, "function", None)
                name = function.get("name") if isinstance(function, dict) else getattr(function, "name", None)
                arguments = function.get("arguments") if isinstance(function, dict) else getattr(function, "arguments", None)
                if name != "ping":
                    continue
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except (json.JSONDecodeError, TypeError):
                        continue
                if isinstance(arguments, dict) and arguments.get("value") == 1:
                    verified_call = True
                    break
            results["tools"] = verified_call
        for capability, passed in results.items():
            route.descriptor.verified[capability] = passed
            # A deferred capability is kept from earlier real evidence; it must
            # not be written again as if this run had just proved it.
            if capability in deferred:
                continue
            if self.database is not None and hasattr(self.database, "save_model_probe"):
                self.database.save_model_probe(
                    route.route_key,
                    capability,
                    passed,
                    {"source": "gateway_probe"},
                )
        return results

    # --------------------------------------------------------------- live /model
    async def live_models(
        self,
        *,
        deep: bool = False,
        timeout_seconds: float | None = None,
        cache_seconds: float = 0.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """Live ping + responsiveness check for every free, configured model.

        Only models that answer a provider catalog ping with HTTP 200 *and*
        return a usable chat completion are included in the ranked result.
        Paid and unknown-priced models are excluded before any request is made,
        so the probe never creates a billable call; they are instead listed in
        ``professional`` with a real catalog ping (HTTP status + measured
        latency) clearly labelled ``ping_kind="catalog"``.  Routes whose
        credential was rejected upstream stay visible in ``auth_blocked``
        instead of silently disappearing, and ``providers`` carries one shared
        catalog ping per configured provider so a provider-level 403/429 is
        reported with its real status and latency.  Every reported number comes
        from the request performed in this run; nothing is inferred from a
        marketing name or a cached catalog entry.  A short explicit cache is
        available for read-only dashboard reloads and is always labelled as
        cached; `force=True` always performs a fresh probe.
        """

        if cache_seconds > 0 and not force:
            now = time.monotonic()
            async with self._live_cache_lock:
                entry = self._live_cache.get(deep)
            if entry is not None and now - entry[0] < cache_seconds:
                cached = deepcopy(entry[1])
                cached["cached"] = True
                cached["cache_age_seconds"] = round(now - entry[0], 2)
                return cached

        checked_at = _now()
        budget = max(
            1.0, min(float(timeout_seconds or self.settings.provider_timeout_seconds), 12.0)
        )
        local_gateway_active = any(
            config.id == "local-gateway" and config.enabled and config.configured
            for config in self.configs.values()
        )

        def _gateway_managed(config: ProviderConfig) -> bool:
            return local_gateway_active and (
                config.id == "local-gateway"
                or config.api_key_env in _GATEWAY_MANAGED_ENV_NAMES
            )

        skipped_gateway_managed = sum(
            1
            for route in self.routes.values()
            if route.config.enabled
            and route.config.configured
            and _gateway_managed(route.config)
        )
        eligible = [
            route
            for route in self.routes.values()
            if route.config.enabled
            and route.config.configured
            and route.descriptor.is_free
            and not _gateway_managed(route.config)
            and self._health.get(route.route_key, {}).get("state") != "AUTH_FAILED"
            and self._circuits[route.route_key].can_attempt()
        ]
        # A route inside a rate-limit cooldown is not probed again (that would
        # burn the very quota it is waiting for), but it must not disappear
        # either: hiding it makes the report look like the provider vanished.
        # Its real remaining cooldown is reported with zero new requests.
        cooling_down: list[dict[str, Any]] = []
        for route in self.routes.values():
            if not (route.config.enabled and route.config.configured):
                continue
            if _gateway_managed(route.config):
                continue
            if not route.descriptor.is_free:
                continue
            if self._health.get(route.route_key, {}).get("state") == "AUTH_FAILED":
                continue
            circuit = self._circuits[route.route_key]
            if circuit.can_attempt():
                continue
            snapshot = circuit.snapshot()
            remaining = float(
                snapshot.get("cooldown_remaining_seconds")
                or snapshot.get("recovery_remaining_seconds")
                or 0.0
            )
            cooling_down.append(
                {
                    **route.descriptor.public_dict(),
                    "ping_http_status": None,
                    "ping_ok": False,
                    "ping_kind": "skipped",
                    "ping_latency_ms": None,
                    "http_status": None,
                    "latency_ms": None,
                    "speed": None,
                    "responsive": False,
                    "score": 0.0,
                    "rank": None,
                    "reason": (
                        "در دورهٔ خنک‌سازی پس از محدودیت نرخ است؛ "
                        "بدون درخواست تازه گزارش می‌شود"
                    ),
                    "failure_kind": "rate_limited",
                    "retry_after_seconds": round(remaining, 1) if remaining > 0 else None,
                    "circuit": snapshot,
                }
            )
        cooling_down.sort(key=lambda item: str(item.get("route_key")))
        excluded_paid = sum(
            1
            for route in self.routes.values()
            if route.config.enabled
            and route.config.configured
            and not route.descriptor.is_free
            and not _gateway_managed(route.config)
        )

        # Rank by evidence-aware score first, so the strongest free families
        # (Claude/Gemini/DeepSeek/GPT) are the ones actually probed when a
        # provider exposes dozens of free catalog entries. Probing every free
        # model is what produced HTTP 429 loops: each completion consumes the
        # same daily quota.
        eligible.sort(
            key=lambda route: (
                -score_descriptor(route.descriptor, task_kind="chat", language="fa"),
                str(route.route_key),
            )
        )
        probe_cap = 12 if deep else 6
        probed_routes: list[ModelRoute] = []
        deferred: list[ModelRoute] = []
        per_provider: dict[str, int] = {}
        for route in eligible:
            used = per_provider.get(route.provider_id, 0)
            if used < probe_cap:
                probed_routes.append(route)
                per_provider[route.provider_id] = used + 1
            else:
                deferred.append(route)

        ping_cache: dict[str, dict[str, Any]] = {}
        ping_lock = asyncio.Lock()
        semaphore = asyncio.Semaphore(4)
        # Several free providers allow only *one* request per minute for the
        # whole account, not per model. The old parallel burst therefore made
        # every model look dead at once: the first completion consumed the
        # window and the other in-flight calls received 429. One completion at
        # a time per provider keeps the remaining models probeable and makes
        # the report truthful (one throttled, the rest skipped - not "all
        # non-responsive").
        provider_probe_locks: dict[str, asyncio.Lock] = {}
        # Once a provider answers 429, probing its remaining free models only
        # burns the same exhausted quota. The whole provider stops for this run.
        rate_limited_providers: set[str] = set()
        rate_lock = asyncio.Lock()

        async def provider_ping(provider_id: str) -> dict[str, Any]:
            """One bounded catalog fetch per provider, shared by every model."""

            async with ping_lock:
                cached = ping_cache.get(provider_id)
            if cached is None:
                adapter = self.providers.get(provider_id)
                cached = {
                    "http_status": None,
                    "ids": frozenset(),
                    "models": [],
                    "reason": "Provider ping failed",
                    "latency_ms": None,
                    "retry_after": None,
                    "auth_error": False,
                    "failure_kind": None,
                }
                if adapter is not None:
                    started = time.monotonic()
                    try:
                        catalog = await asyncio.wait_for(
                            adapter.fetch_catalog(), timeout=budget
                        )
                        cached = {
                            "http_status": 200,
                            "ids": frozenset(
                                str(item.get("id"))
                                for item in catalog
                                if isinstance(item, dict) and item.get("id") is not None
                            ),
                            "models": [
                                item for item in catalog if isinstance(item, dict)
                            ],
                            "reason": None,
                            "latency_ms": int((time.monotonic() - started) * 1000),
                            "retry_after": None,
                            "auth_error": False,
                            "failure_kind": None,
                        }
                    except ProviderFailure as exc:
                        cached = {
                            "http_status": exc.status_code,
                            "ids": frozenset(),
                            "models": [],
                            "reason": exc.message[:200],
                            "latency_ms": int((time.monotonic() - started) * 1000),
                            "retry_after": exc.retry_after,
                            "auth_error": bool(exc.auth_error),
                            "failure_kind": exc.kind,
                        }
                    except TimeoutError:
                        cached["latency_ms"] = int((time.monotonic() - started) * 1000)
                        cached["reason"] = "Provider ping timed out"
                    except Exception:
                        cached["latency_ms"] = int((time.monotonic() - started) * 1000)
                        cached["reason"] = "Provider ping failed"
                async with ping_lock:
                    ping_cache[provider_id] = cached
            return cached

        async def catalog_ping(provider_id: str, model_id: str) -> dict[str, Any]:
            cached = await provider_ping(provider_id)
            ok = model_id in cached["ids"]
            return {
                "http_status": cached["http_status"],
                "ok": ok,
                "latency_ms": cached.get("latency_ms"),
                "retry_after": cached.get("retry_after"),
                "auth_error": bool(cached.get("auth_error")),
                "failure_kind": cached.get("failure_kind"),
                "reason": None if ok else (cached["reason"] or "Model not in live catalog"),
            }

        async def probe(route: ModelRoute) -> dict[str, Any]:
            descriptor = route.descriptor
            entry: dict[str, Any] = {
                **descriptor.public_dict(),
                "ping_http_status": None,
                "ping_ok": False,
                "ping_kind": "completion",
                "ping_latency_ms": None,
                "http_status": None,
                "latency_ms": None,
                "speed": None,
                "responsive": False,
                "score": 0.0,
                "rank": None,
                "reason": None,
                "failure_kind": None,
                "retry_after_seconds": None,
            }
            provider_lock = provider_probe_locks.setdefault(
                route.provider_id, asyncio.Lock()
            )
            async with semaphore, provider_lock:
                async with rate_lock:
                    blocked = route.provider_id in rate_limited_providers
                if blocked:
                    entry["ping_kind"] = "skipped"
                    entry["reason"] = (
                        "ارائه‌دهنده در همین بررسی HTTP 429 داد؛ بررسی بقیهٔ مدل‌ها "
                        "متوقف شد تا سهمیه هدر نرود"
                    )
                    entry["failure_kind"] = "rate_limited"
                    return entry
                ping = await catalog_ping(route.provider_id, route.model_id)
                entry["ping_http_status"] = ping["http_status"]
                entry["ping_ok"] = bool(ping["ok"])
                entry["ping_latency_ms"] = ping["latency_ms"]
                if not ping["ok"]:
                    entry["reason"] = ping["reason"] or "Provider did not answer with HTTP 200"
                    entry["failure_kind"] = (
                        ping.get("failure_kind")
                        or (
                            "auth"
                            if ping["auth_error"]
                            else "rate_limited"
                            if (ping["http_status"] == 429 or ping["retry_after"])
                            else "catalog"
                        )
                    )
                    entry["retry_after_seconds"] = ping["retry_after"]
                    if entry["failure_kind"] == "rate_limited":
                        async with rate_lock:
                            rate_limited_providers.add(route.provider_id)
                    return entry
                started = time.monotonic()
                try:
                    result = await asyncio.wait_for(
                        self._adapter_for(route).complete(
                            [ChatMessage("user", "Reply with exactly: XGPT-READY")],
                            model=route.model_id,
                            max_tokens=48,
                            temperature=0,
                        ),
                        timeout=budget,
                    )
                    latency_ms = int((time.monotonic() - started) * 1000)
                    status = result.status_code
                    usable = bool(result.text.strip()) and not _looks_garbled(result.text)
                    ok = status is not None and 200 <= status < 300 and usable
                    entry["http_status"] = status
                    entry["latency_ms"] = latency_ms
                    if ok:
                        self._record_success(route, result, latency_ms)
                        # public_dict() copied the verified map before the
                        # successful probe was recorded; refresh it for the
                        # report so evidence comes from this run.
                        entry["verified"] = dict(descriptor.verified)
                    else:
                        failure = ProviderFailure(
                            route.provider_id,
                            "Model returned an empty or unreadable response",
                            retryable=True,
                            status_code=status,
                            kind="empty_content",
                        )
                        self._record_failure(route, failure, latency_ms)
                        entry["reason"] = failure.message
                        entry["failure_kind"] = "empty_content"
                except TimeoutError:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    failure = ProviderFailure(
                        route.provider_id, "Provider did not answer in time", kind="timeout"
                    )
                    self._record_failure(route, failure, latency_ms)
                    entry["latency_ms"] = latency_ms
                    entry["reason"] = failure.message
                    entry["failure_kind"] = "timeout"
                except ProviderFailure as exc:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    self._record_failure(route, exc, latency_ms)
                    entry["http_status"] = exc.status_code
                    entry["latency_ms"] = latency_ms
                    entry["reason"] = exc.message[:200]
                    entry["failure_kind"] = (
                        "auth" if exc.auth_error else "rate_limited" if exc.kind == "rate_limited" else exc.kind
                    )
                    entry["retry_after_seconds"] = exc.retry_after
                    if exc.status_code == 429 or exc.kind == "rate_limited":
                        async with rate_lock:
                            rate_limited_providers.add(route.provider_id)
                except Exception:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    failure = normalize_failure(Exception(), route.provider_id)
                    self._record_failure(route, failure, latency_ms)
                    entry["latency_ms"] = latency_ms
                    entry["reason"] = "Live probe failed"
                    entry["failure_kind"] = "other"

                if entry["reason"] is None:
                    entry["responsive"] = True
                    latency = entry["latency_ms"] or 0
                    entry["speed"] = (
                        "fast" if latency < 1_500 else "medium" if latency < 4_000 else "slow"
                    )
                    entry["score"] = round(
                        score_descriptor(
                            descriptor,
                            task_kind="chat",
                            language="fa",
                            latency_ms=float(latency),
                            failures=0,
                        ),
                        2,
                    )
            return entry

        results = await asyncio.gather(*(probe(route) for route in probed_routes))
        deferred_rows: list[dict[str, Any]] = [
            {
                **route.descriptor.public_dict(),
                "ping_http_status": None,
                "ping_ok": False,
                "ping_kind": "skipped",
                "ping_latency_ms": None,
                "http_status": None,
                "latency_ms": None,
                "speed": None,
                "responsive": False,
                "score": 0.0,
                "rank": None,
                "reason": (
                    "برای جلوگیری از اتمام سهمیه در این اجرا بررسی نشد؛ "
                    "با /model deep دوباره آزمایش می‌شود"
                ),
                "failure_kind": "probe_budget",
                "retry_after_seconds": None,
            }
            for route in deferred
        ]
        deferred_rows.sort(key=lambda item: str(item.get("route_key")))
        responsive = [item for item in results if item["responsive"]]
        responsive.sort(key=lambda item: (-item["score"], item["latency_ms"] or 0))
        for index, item in enumerate(responsive, start=1):
            item["rank"] = index
        if deep and responsive:
            by_key = {route.route_key: route for route in eligible}
            for item in responsive[:5]:
                route = by_key.get(str(item["route_key"]))
                if route is not None:
                    await self.probe_capabilities(route)
                    item["verified"] = dict(route.descriptor.verified)
        rejected = [item for item in results if not item["responsive"]]
        rejected.sort(key=lambda item: str(item["route_key"]))

        # One shared catalog ping per configured provider.  This is a plain
        # GET (never a billable completion), so it can honestly report a
        # provider-level HTTP 403/429 with a real measured latency.
        configured_providers = [
            config.id
            for config in self.configs.values()
            if config.enabled
            and config.configured
            and config.id in self.providers
            and not _gateway_managed(config)
        ]
        pings = dict(
            zip(
                configured_providers,
                await asyncio.gather(
                    *(provider_ping(provider_id) for provider_id in configured_providers)
                ),
                strict=False,
            )
        )
        provider_rows: list[dict[str, Any]] = []
        for provider_id in configured_providers:
            cached = pings[provider_id]
            provider_rows.append(
                {
                    "provider_id": provider_id,
                    "http_status": cached.get("http_status"),
                    "latency_ms": cached.get("latency_ms"),
                    "ok": cached.get("http_status") == 200,
                    "auth_error": bool(cached.get("auth_error")),
                    "failure_kind": cached.get("failure_kind"),
                    "retry_after_seconds": cached.get("retry_after"),
                    "reason": None
                    if cached.get("http_status") == 200
                    else (cached.get("reason") or "Provider catalog ping failed"),
                }
            )
        provider_rows.sort(key=lambda row: (not row["ok"], str(row["provider_id"])))

        # Routes whose credential was rejected upstream must stay visible:
        # hiding them would make the live report lie by omission.  They are
        # listed from stored health without issuing a new request.
        auth_blocked: list[dict[str, Any]] = []
        for route in self.routes.values():
            if not (route.config.enabled and route.config.configured):
                continue
            if _gateway_managed(route.config):
                continue
            health = self._health.get(route.route_key, {})
            if health.get("state") != "AUTH_FAILED":
                continue
            auth_blocked.append(
                {
                    **route.descriptor.public_dict(),
                    "ping_http_status": None,
                    "ping_ok": False,
                    "ping_kind": "skipped",
                    "ping_latency_ms": None,
                    "http_status": None,
                    "latency_ms": None,
                    "speed": None,
                    "responsive": False,
                    "score": 0.0,
                    "rank": None,
                    "reason": health.get("failure_reason")
                    or "Upstream rejected this credential for the model (HTTP 403)",
                    "failure_kind": "auth",
                    "retry_after_seconds": None,
                }
            )
        auth_blocked.sort(key=lambda item: str(item.get("route_key")))

        # Professional (paid / unknown-priced) models of configured providers:
        # listed with a real catalog ping and its measured latency, but never
        # with a billable completion probe.  Metadata comes from the fresh ping
        # when it succeeded; otherwise the stored catalog is used and the row
        # honestly carries the ping failure.
        professional: list[dict[str, Any]] = []
        known_route_keys = set(self.routes)
        for provider_id in configured_providers:
            cached = pings[provider_id]
            ids = cached.get("ids") or frozenset()
            fresh_models = cached.get("models") or []
            raw_models = (
                fresh_models
                if fresh_models
                else self._catalog.get(provider_id, [])
            )
            for meta in raw_models:
                if not isinstance(meta, dict):
                    continue
                model_id = meta.get("id")
                if not isinstance(model_id, str) or not model_id:
                    continue
                if is_free_model(meta):
                    continue
                route_key = f"{provider_id}::{model_id}"
                if route_key in known_route_keys:
                    # Already represented as a route (responsive / rejected /
                    # auth_blocked); never list it twice.
                    continue
                ok = model_id in ids
                status = cached.get("http_status")
                professional.append(
                    {
                        "route_key": route_key,
                        "provider_id": provider_id,
                        "model_id": model_id,
                        "name": str(meta.get("name") or model_id),
                        "is_free": False,
                        "pricing": meta.get("pricing") or {},
                        "context_length": meta.get("context_length"),
                        "ping_http_status": status,
                        "ping_ok": ok,
                        "ping_kind": "catalog",
                        "ping_latency_ms": cached.get("latency_ms"),
                        "latency_ms": cached.get("latency_ms"),
                        "http_status": status if ok else None,
                        "responsive": None,
                        "speed": None,
                        "score": 0.0,
                        "rank": None,
                        "reason": None
                        if ok
                        else (cached.get("reason") or "Provider catalog ping failed"),
                        "failure_kind": None
                        if ok
                        else (
                            cached.get("failure_kind")
                            or (
                                "auth"
                                if cached.get("auth_error")
                                else "rate_limited"
                                if (status == 429 or cached.get("retry_after"))
                                else "catalog"
                            )
                        ),
                        "retry_after_seconds": cached.get("retry_after"),
                    }
                )
        professional.sort(
            key=lambda item: (
                not item["ping_ok"],
                item["ping_latency_ms"] if isinstance(item["ping_latency_ms"], int) else 1 << 30,
                str(item["provider_id"]),
                str(item["model_id"]),
            )
        )

        report: dict[str, Any] = {
            "checked_at": checked_at,
            "checked": len(results),
            "responsive_count": len(responsive),
            "excluded": {
                "paid_or_unknown_price": excluded_paid,
                "non_responsive": len(rejected),
                "auth_blocked": len(auth_blocked),
                "professional_catalog_only": len(professional),
                "cooling_down": len(cooling_down),
                "deferred_probe_budget": len(deferred_rows),
                "gateway_managed": skipped_gateway_managed,
            },
            "models": responsive,
            "rejected": rejected,
            "auth_blocked": auth_blocked,
            "cooling_down": cooling_down,
            "deferred": deferred_rows,
            "professional": professional,
            "providers": provider_rows,
            "cached": False,
            "cache_age_seconds": 0.0,
        }
        if cache_seconds > 0:
            async with self._live_cache_lock:
                self._live_cache[deep] = (time.monotonic(), deepcopy(report))
        return report

    # --------------------------------------------------------------------- run
    async def run(
        self,
        request: GatewayRequest,
        *,
        on_event: EventCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_reasoning: DeltaCallback | None = None,
    ) -> GatewayResult:
        prompt_tokens = estimate_tokens(request.messages)
        if self._dedup is not None:
            # An identical prompt answered moments ago must cost nothing: the
            # repeat is served from memory instead of spending quota again.
            cache_key = DedupCache.key(
                f"{request.task_kind}:{request.language}",
                request.messages,
                needs=sorted(request.needs),
            )
            cached_text = self._dedup.get(cache_key)
            if cached_text is not None:
                await self._emit(
                    on_event,
                    "dedup_hit",
                    "پاسخ تکراری از حافظهٔ محلی پاسخ داده شد؛ سهمیه‌ای مصرف نشد",
                    {"task_kind": request.task_kind},
                )
                return GatewayResult(
                    text=cached_text,
                    provider_id="local",
                    model_id="dedup-cache",
                    route_key="local::dedup-cache",
                    usage={},
                    latency_ms=0,
                    attempts=0,
                    finish_reason="stop",
                    fallback_used=False,
                )
        candidate_diagnostics: list[dict[str, Any]] = []
        candidates = self.candidates(
            request.task_kind,
            request.language,
            request.needs,
            prompt_tokens=prompt_tokens,
            diagnostics=candidate_diagnostics,
        )
        for skipped in candidate_diagnostics:
            await self._emit(
                on_event,
                "route_skipped",
                "مسیر به‌دلیل محدودیت پنجرهٔ زمینه برای این درخواست کنار گذاشته شد",
                skipped,
            )
        # Exclude non-tool models whenever the caller attaches real tool
        # schemas. A text-only route would silently discard them and make the
        # agent loop look autonomous while never being able to execute a tool.
        if "tools" in request.needs and request.tools:
            tool_capable = [
                route
                for route in candidates
                if route.descriptor.supports_tools
                or route.descriptor.verified.get("tools") is True
            ]
            if not tool_capable:
                raise GatewayError(
                    "هیچ مسیر فعالی قابلیت فراخوانی ابزار را ندارد؛ "
                    "مدل بدون این قابلیت برای اجرای ابزار انتخاب نمی‌شود.",
                    kind="tools_unsupported",
                )
            candidates = tool_capable
        allowed_providers = (
            request.metadata.get("providers")
            if isinstance(request.metadata, dict)
            else None
        )
        if isinstance(allowed_providers, (list, tuple, set, frozenset)) and allowed_providers:
            allowed = {str(provider) for provider in allowed_providers}
            restricted = [route for route in candidates if route.provider_id in allowed]
            if not restricted:
                raise GatewayError(
                    "هیچ مسیر فعالی از ارائه‌دهندهٔ درخواستی در دسترس نیست.",
                    kind="no_provider",
                )
            candidates = restricted
        if not candidates:
            if candidate_diagnostics:
                raise GatewayError(
                    "پنجرهٔ زمینهٔ هیچ مسیر فعالی برای این درخواست کافی نیست؛ "
                    "درخواست کوتاه‌تر یا مدل با زمینهٔ بزرگ‌تر لازم است.",
                    kind="context_limit",
                )
            auth_blocked = [
                route
                for route in self.routes.values()
                if route.config.enabled
                and route.config.configured
                and self._health.get(route.route_key, {}).get("state") == "AUTH_FAILED"
            ]
            if auth_blocked:
                raise GatewayError(
                    "احراز هویت ارائه‌دهنده ناموفق است؛ "
                    "کلید یا سطح دسترسی را اصلاح و مدل را دوباره راستی‌آزمایی کنید.",
                    kind="auth",
                    provider_id=auth_blocked[0].provider_id,
                )
            raise GatewayError(
                "مدل زبانی پیکربندی و راستی‌آزمایی نشده است؛ "
                "از بخش تنظیمات، یک ارائه‌دهندهٔ معتبر اضافه کنید.",
                kind="no_provider",
            )
        max_attempts = min(
            5,
            max(1, int(request.max_attempts or self.settings.provider_max_attempts)),
        )
        total_attempts = 0
        last_failure: ProviderFailure | None = None
        auth_failure: ProviderFailure | None = None
        attempted_routes: list[str] = []
        catalog_refreshed = False
        fallback_reason: str | None = None

        # Three routes were too few: when the first three are rate-limited or
        # return unusable content, a fourth healthy route must still be tried.
        # Tool requests get a wider fallback window because free catalogs
        # often advertise tools on models that later reject the payload; the
        # verified tool route can sit just past the first five entries.
        max_routes = 8 if "tools" in request.needs else 5
        for index, route in enumerate(candidates[:max_routes]):
            circuit = self._circuits[route.route_key]
            if not circuit.can_attempt():
                fallback_reason = f"route_cooldown:{route.route_key}"
                await self._emit(
                    on_event,
                    "route_skipped",
                    "مدل در دورهٔ خنک‌سازی یا قطع‌کننده است",
                    {
                        "route_key": route.route_key,
                        "reason": "circuit_open",
                        "circuit": circuit.snapshot(),
                    },
                )
                continue
            if index == 0:
                await self._emit(
                    on_event,
                    "model_selected",
                    "مدل بر اساس قابلیت‌های راستی‌آزمایی‌شده انتخاب شد",
                    {
                        "provider_id": route.provider_id,
                        "model_id": route.model_id,
                        "selected_model_id": route.model_id,
                        "route_key": route.route_key,
                        "task_kind": request.task_kind,
                        "prompt_tokens": prompt_tokens,
                        "context_length": route.descriptor.context_length,
                        "fallback": False,
                    },
                )
            else:
                await self._emit(
                    on_event,
                    "fallback_selected",
                    "مدل جایگزین انتخاب شد",
                    {
                        "provider_id": route.provider_id,
                        "model_id": route.model_id,
                        "selected_model_id": route.model_id,
                        "route_key": route.route_key,
                        "previous_route_key": attempted_routes[-1]
                        if attempted_routes
                        else None,
                        "reason": fallback_reason or "previous_route_failed",
                        "attempt": index + 1,
                    },
                )
            attempted_routes.append(route.route_key)
            if self._free_tier_enabled:
                # Pace instead of bursting: a burst is what turns a healthy
                # free provider into a rate-limited one, and the quota is the
                # same either way.
                wait_seconds = self._pacer.acquire(route.route_key)
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)
            for attempt in range(1, max_attempts + 1):
                total_attempts += 1
                await self._emit(
                    on_event,
                    "provider_request_started",
                    "درخواست به ارائه‌دهنده ارسال شد",
                    {
                        "provider_id": route.provider_id,
                        "model_id": route.model_id,
                        "route_key": route.route_key,
                        "attempt": attempt,
                    },
                )
                started = time.monotonic()
                try:
                    result = await self._invoke(
                        route, request, on_delta, on_reasoning
                    )
                    latency_ms = int((time.monotonic() - started) * 1000)
                    if not result.text.strip() and not result.tool_calls:
                        raise ProviderFailure(
                            route.provider_id,
                            "Provider returned an empty response",
                            retryable=True,
                            kind="empty_content",
                            empty_content=True,
                        )
                    if not result.tool_calls and _looks_garbled(result.text):
                        raise ProviderFailure(
                            route.provider_id,
                            "Provider returned an unreadable glyph response",
                            retryable=True,
                            kind="garbled_content",
                            empty_content=True,
                        )
                    actual_model_id = str(result.model or route.model_id)
                    self._record_success(route, result, latency_ms)
                    self._last_used[request.task_kind] = route.route_key
                    usage = result.usage if isinstance(result.usage, dict) else {}
                    await self._emit(
                        on_event,
                        "provider_succeeded",
                        "پاسخ معتبر از مدل دریافت شد",
                        {
                            "provider_id": route.provider_id,
                            "model_id": route.model_id,
                            "selected_model_id": route.model_id,
                            "actual_model_id": actual_model_id,
                            "route_key": route.route_key,
                            "latency_ms": latency_ms,
                            "attempt": attempt,
                            "fallback_used": index > 0 or fallback_reason is not None,
                            "fallback_reason": fallback_reason,
                            "usage": {
                                "prompt_tokens": usage.get("prompt_tokens"),
                                "completion_tokens": usage.get("completion_tokens"),
                                "total_tokens": usage.get("total_tokens"),
                            },
                        },
                    )
                    if self._dedup is not None and not result.tool_calls:
                        # Only a plain completed answer is cacheable: a reply
                        # with tool calls is part of a moving conversation.
                        self._dedup.put(
                            DedupCache.key(
                                f"{request.task_kind}:{request.language}",
                                request.messages,
                                needs=sorted(request.needs),
                            ),
                            result.text,
                        )
                    return GatewayResult(
                        text=result.text,
                        provider_id=route.provider_id,
                        model_id=route.model_id,
                        route_key=route.route_key,
                        usage=result.usage,
                        latency_ms=latency_ms,
                        attempts=total_attempts,
                        finish_reason=result.finish_reason,
                        tool_calls=result.tool_calls,
                        reasoning_tokens=result.reasoning_tokens,
                        fallback_used=index > 0 or fallback_reason is not None,
                        selected_model_id=route.model_id,
                        actual_model_id=actual_model_id,
                        fallback_reason=fallback_reason if (index > 0 or fallback_reason) else None,
                    )
                except asyncio.CancelledError:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    failure = ProviderFailure(
                        route.provider_id,
                        "Request cancelled",
                        retryable=False,
                        kind="cancelled",
                    )
                    self._record_failure(route, failure, latency_ms)
                    raise
                except ProviderFailure as exc:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    last_failure = exc
                    self._record_failure(route, exc, latency_ms)
                    await self._emit(
                        on_event,
                        "provider_failed",
                        "درخواست مدل ناموفق بود",
                        {
                            "provider_id": route.provider_id,
                            "model_id": route.model_id,
                            "route_key": route.route_key,
                            "kind": exc.kind,
                            "status_code": exc.status_code,
                            "retryable": exc.retryable,
                            "attempt": attempt,
                            "fallback_available": len(candidates) > 1,
                        },
                    )
                    fallback_reason = f"{exc.kind}: {exc.message[:180]}"
                    if exc.empty_content:
                        # Empty or unreadable output is a model-quality problem.
                        # Retrying the same route wastes time; fall through to the
                        # next verified candidate instead.
                        break
                    if exc.kind == "timeout":
                        # A route cannot answer within the per-attempt timeout
                        # is hanging (TLS stall, dead gateway). Retrying it only
                        # adds another full timeout to the owner's wait, so move
                        # to the next verified route immediately.
                        break
                    if exc.auth_error:
                        # Do not hide the credential failure: surface it and mark
                        # the route unusable, but let verified alternatives try.
                        auth_failure = exc
                        await self._emit(
                            on_event,
                            "provider_auth_failed",
                            "احراز هویت ارائه‌دهنده ناموفق است؛ این مسیر تا اصلاح کلید استفاده نمی‌شود.",
                            {
                                "provider_id": route.provider_id,
                                "model_id": route.model_id,
                                "route_key": route.route_key,
                                "status_code": exc.status_code,
                            },
                        )
                        self._health[route.route_key]["state"] = "AUTH_FAILED"
                        circuit.record_failure(exc.message)
                        break
                    if exc.catalog_stale:
                        # A 404 means this model id is gone from the provider's
                        # catalog. Refresh once, then let another verified free
                        # route answer instead of failing the whole request.
                        if not catalog_refreshed:
                            catalog_refreshed = True
                            await self.refresh_catalog([route.provider_id])
                        continue
                    if exc.status_code == 429 or exc.kind == "rate_limited":
                        circuit.record_rate_limit(
                            exc.retry_after, self.settings.rate_limit_cooldown_seconds
                        )
                        self._remember_cooldown(route.route_key)
                        self._health[route.route_key]["state"] = "COOLDOWN"
                        fallback_reason = f"rate_limited: retry_after={exc.retry_after}"
                        break
                    if exc.retryable and attempt < max_attempts:
                        delay = self._retry.delay(attempt)
                        await self._emit(
                            on_event,
                            "provider_retry",
                            "تلاش دوباره با تأخیر نمایی",
                            {
                                "route_key": route.route_key,
                                "attempt": attempt,
                                "delay_seconds": round(delay, 2),
                            },
                        )
                        await asyncio.sleep(delay)
                        continue
                    break
                except Exception as exc:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    failure = normalize_failure(exc, route.provider_id)
                    last_failure = failure
                    fallback_reason = f"{failure.kind}: {failure.message[:180]}"
                    self._record_failure(route, failure, latency_ms)
                    await self._emit(
                        on_event,
                        "provider_failed",
                        "خطای داخلی در درخواست مدل",
                        {
                            "provider_id": route.provider_id,
                            "model_id": route.model_id,
                            "route_key": route.route_key,
                            "kind": failure.kind,
                            "attempt": attempt,
                        },
                    )
                    break
            if not request.allow_fallback:
                break

        final_failure = auth_failure or last_failure
        message = self._safe_failure_message(final_failure)
        kind = "exhausted"
        if final_failure is not None:
            kind = final_failure.kind
        raise GatewayError(
            message,
            kind=kind,
            attempts=total_attempts,
            last_failure=final_failure,
            provider_id=final_failure.provider_id if final_failure else None,
            model_id=None,
        )

    async def _invoke(
        self,
        route: ModelRoute,
        request: GatewayRequest,
        on_delta: DeltaCallback | None,
        on_reasoning: DeltaCallback | None = None,
    ) -> CompletionResult:
        adapter = self._adapter_for(route)
        kwargs: dict[str, Any] = {
            "tools": request.tools,
            "response_format": request.response_format,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "reasoning_effort": request.reasoning_effort,
        }
        if isinstance(adapter, OpenAICompatibleProvider):
            if request.stream and on_delta is not None:
                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                usage: dict[str, Any] = {}
                finish_reason: str | None = None
                tool_calls: tuple[dict[str, Any], ...] = ()
                reasoning_tokens = 0
                model = route.model_id
                response_id: str | None = None
                async for event in adapter.stream_events(
                    request.messages, model=route.model_id, **kwargs
                ):
                    if event.type == "delta" and event.text:
                        content_parts.append(event.text)
                        await _maybe_await(on_delta(event.text))
                    elif event.type == "reasoning" and event.reasoning:
                        reasoning_parts.append(event.reasoning)
                        if on_reasoning is not None:
                            await _maybe_await(on_reasoning(event.reasoning))
                    elif event.type == "done":
                        usage = event.usage
                        finish_reason = event.finish_reason
                        tool_calls = event.tool_calls
                        reasoning_tokens = event.reasoning_tokens
                        model = event.model or model
                        response_id = event.response_id
                return CompletionResult(
                    text="".join(content_parts),
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    usage=usage,
                    model=model,
                    reasoning="".join(reasoning_parts),
                    reasoning_tokens=reasoning_tokens,
                    response_id=response_id,
                )
            return await adapter.complete(
                request.messages, model=route.model_id, **kwargs
            )
        # Test doubles and future adapters only need stream_chat.
        chunks: list[str] = []
        async for chunk in adapter.stream_chat(request.messages):
            chunks.append(chunk)
            if on_delta is not None:
                await _maybe_await(on_delta(chunk))
        return CompletionResult(text="".join(chunks), model=route.model_id)

    # --------------------------------------------------------------- accounting
    def _record_success(
        self, route: ModelRoute, result: CompletionResult, latency_ms: int
    ) -> None:
        health = self._health[route.route_key]
        health["state"] = "AVAILABLE"
        health["last_checked_at"] = _now()
        health["last_successful_request_at"] = _now()
        health["failure_reason"] = None
        self._circuits[route.route_key].record_success()
        self._forget_cooldown(route.route_key)
        self._usage[route.route_key].record(
            success=True,
            latency_ms=latency_ms,
            tokens=tokens_from_usage(result.usage),
        )
        self._free_tier.record(
            route.route_key,
            status="ok",
            tokens=tokens_from_usage(result.usage),
        )
        self._save_free_tier()
        if route.descriptor.verified.get("inference") is not True:
            route.descriptor.verified["inference"] = True
            if self.database is not None and hasattr(self.database, "save_model_probe"):
                try:
                    self.database.save_model_probe(
                        route.route_key, "inference", True, {"source": "live_request"}
                    )
                except Exception:
                    pass
        self._persist_usage(route, True, latency_ms, result.usage, None)

    def _record_failure(
        self, route: ModelRoute, failure: ProviderFailure, latency_ms: int
    ) -> None:
        health = self._health[route.route_key]
        health["state"] = "DEGRADED"
        health["last_checked_at"] = _now()
        health["failure_reason"] = failure.message[:300]
        circuit = self._circuits[route.route_key]
        circuit.record_failure(failure.message)
        if circuit.state in {"OPEN", "COOLDOWN"}:
            health["state"] = circuit.state
        self._usage[route.route_key].record(
            success=False, latency_ms=latency_ms, error=failure.message
        )
        # A refused call did not reach the model, so it must not consume the
        # daily allowance — but it must set the cooldown the router honours.
        if str(getattr(failure, "kind", "")) == "rate_limited":
            self._free_tier.record(
                route.route_key,
                status="rate_limited",
                retry_after=getattr(failure, "retry_after", None),
            )
        else:
            self._free_tier.record(route.route_key, status="error")
        self._save_free_tier()
        self._persist_usage(route, False, latency_ms, {}, failure.message)

    def _persist_usage(
        self,
        route: ModelRoute,
        success: bool,
        latency_ms: int,
        usage: dict[str, Any],
        error: str | None,
    ) -> None:
        if self.database is None or not hasattr(self.database, "record_model_usage"):
            return
        try:
            self.database.record_model_usage(
                route.route_key,
                route.provider_id,
                route.model_id,
                success=success,
                tokens=tokens_from_usage(usage),
                latency_ms=latency_ms,
                error=error,
            )
        except Exception:
            # Usage accounting must never break a mission.
            return

    def record_request(
        self, provider_id: str, success: bool, reason: str | None = None
    ) -> None:
        route = self._route_by_key(provider_id)
        if route is None:
            return
        if success:
            self._record_success(
                route, CompletionResult(text="", model=route.model_id), 0
            )
        else:
            self._record_failure(
                route,
                ProviderFailure(
                    route.provider_id, reason or "Provider request failed"
                ),
                0,
            )

    def usage_snapshot(self) -> dict[str, Any]:
        routes = []
        for route in self.routes.values():
            routes.append(
                {
                    "route_key": route.route_key,
                    "provider_id": route.provider_id,
                    "model_id": route.model_id,
                    **self._usage[route.route_key].snapshot(),
                    "circuit": self._circuits[route.route_key].snapshot(),
                }
            )
        totals = {
            "requests": sum(item["requests"] for item in routes),
            "successes": sum(item["successes"] for item in routes),
            "failures": sum(item["failures"] for item in routes),
            "total_tokens": sum(item["total_tokens"] for item in routes),
        }
        return {"totals": totals, "routes": routes}

    def autoroute_snapshot(self) -> dict[str, Any]:
        """Report only evidence-backed AutoRoute capacity.

        A configured route is not a live route. ``ready_count`` counts models
        with a fresh real answer; ``catalog_ready_count`` adds models whose
        catalog/key check succeeded. Both are reported separately so the
        dashboard can stop claiming 121 "ready" routes when only a few have
        ever answered.
        """

        request = GatewayRequest(messages=[], task_kind="chat", language="fa")
        configured = [
            route
            for route in self.routes.values()
            if route.config.enabled and route.config.configured
        ]
        eligible: list[tuple[int, float, ModelRoute]] = []
        for route in configured:
            state = self._reported_state(route.route_key)
            if state == "AUTH_FAILED":
                continue
            if not self._circuits[route.route_key].can_attempt():
                continue
            if route.descriptor.is_free is False:
                continue
            tier = self._route_tier(route)
            eligible.append((tier, self._route_score(route, request), route))
        eligible.sort(key=lambda item: (item[0], -item[1]))

        def row(route: ModelRoute, tier: int) -> dict[str, Any]:
            health = self._health.get(route.route_key, {})
            return {
                "route_key": route.route_key,
                "provider_id": route.provider_id,
                "model_id": route.model_id,
                "state": self._reported_state(route.route_key),
                "tier": tier,
                "verified_inference": bool(route.descriptor.verified.get("inference")),
                "fresh_success": tier == 0,
                "catalog_verified": bool(health.get("catalog_verified")),
                "latency_ms": self._usage[route.route_key].ewma_latency_ms,
            }

        live = [item for item in eligible if item[0] == 0]
        catalog_ready = [item for item in eligible if item[0] <= 1]
        best = eligible[0] if eligible else None
        blocked_auth = sorted(
            {
                route.provider_id
                for route in configured
                if self._reported_state(route.route_key) == "AUTH_FAILED"
            }
        )
        cooling = sorted(
            {
                route.provider_id
                for route in configured
                if not self._circuits[route.route_key].can_attempt()
            }
        )
        return {
            "ready_count": len(live),
            "catalog_ready_count": len(catalog_ready),
            "unverified_count": len(eligible) - len(catalog_ready),
            "ready_routes": [row(route, tier) for tier, _, route in eligible[:12]],
            "best_route": (
                row(best[2], best[0]) if best is not None and best[0] <= 1 else None
            ),
            "blocked_auth_providers": blocked_auth,
            "cooling_providers": cooling,
            "policy": "free_only_verified_first",
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.aggregate_state(),
            "providers": self.list_models(),
            "catalog": self.list_catalog(),
            "usage": self.usage_snapshot(),
            "autoroute": self.autoroute_snapshot(),
            "free_tier": self.free_tier_report(),
        }

    def aggregate_state(self) -> str:
        configured = [
            route
            for route in self.routes.values()
            if route.config.enabled and route.config.configured
        ]
        if not configured:
            return "NOT_CONFIGURED"
        states = [self._reported_state(route.route_key) for route in configured]
        if "AVAILABLE" in states:
            return "AVAILABLE"
        if any(
            state in {"DEGRADED", "OPEN", "COOLDOWN", "AUTH_FAILED"} for state in states
        ):
            return "DEGRADED"
        return "UNVERIFIED"

    def free_tier_report(self) -> dict[str, Any]:
        """Honest quota report: what is left, what is cooling, what is spent.

        Every number comes from requests this process actually made (plus the
        persisted ledger), never from a provider's marketing limits.  With no
        configured ceiling the report says so instead of inventing a
        "remaining" figure.
        """

        led = self._free_tier
        routes: list[dict[str, Any]] = []
        for route in sorted(self.routes.values(), key=lambda item: item.route_key):
            key = route.route_key
            quota = led.quota_for(key)
            routes.append(
                {
                    "route_key": key,
                    "provider_id": route.provider_id,
                    "model_id": route.model_id,
                    "is_free": bool(route.descriptor.is_free),
                    "attempts": quota.attempts,
                    "successes": quota.successes,
                    "tokens": quota.tokens,
                    "cooldown_remaining_seconds": round(led.cooldown_remaining(key), 1),
                    "spent_fraction": round(led.spent_fraction(key), 3),
                    "exhausted": led.is_exhausted(key),
                }
            )
        return {
            "enabled": self._free_tier_enabled,
            "daily_attempts_limit": led.daily_attempts_limit,
            "daily_tokens_limit": led.daily_tokens_limit,
            "headroom": led.headroom,
            "dedup_enabled": self._dedup is not None,
            "pacing": self._pacer.snapshot(),
            "cache": (self._dedup.snapshot() if self._dedup is not None else None),
            "routes": routes,
            "checked_at": _now(),
        }

    def _safe_failure_message(self, failure: ProviderFailure | None) -> str:
        if failure is None:
            return "پاسخ از مدل دریافت نشد؛ هیچ ارائه‌دهنده‌ای پاسخ معتبر نداد."
        if failure.auth_error:
            return (
                f"احراز هویت ارائه‌دهنده ({failure.provider_id}) ناموفق است؛ "
                "کلید یا سطح دسترسی را بررسی کنید."
            )
        if failure.status_code == 429 or failure.kind == "rate_limited":
            wait = (
                f" (حدود {max(1, round(failure.retry_after))} ثانیه)"
                if failure.retry_after
                else ""
            )
            return (
                "همهٔ مدل‌های آزاد موقتاً محدود شده‌اند؛ کمی بعد دوباره تلاش کنید"
                f"{wait}."
            )
        if failure.kind == "not_found":
            return "شناسهٔ مدل در کاتالوگ ارائه‌دهنده پیدا نشد؛ کاتالوگ به‌روزرسانی شد."
        if failure.kind == "policy_blocked":
            return (
                "سیاست امنیتی ارائه‌دهندهٔ مدل دسترسی به این مسیر را رد کرد؛ "
                "مدل جایگزین امتحان شد. در صورت تکرار، ارائه‌دهنده یا مدل دیگری انتخاب کنید."
            )
        if failure.kind == "region_blocked":
            return (
                "ارائه‌دهندهٔ مدل دسترسی از این محدودهٔ شبکه را مسدود کرده است؛ "
                "مدل جایگزین امتحان شد. در صورت تکرار، ارائه‌دهنده یا مسیر شبکه را تغییر دهید."
            )
        if failure.kind in {"empty_content", "garbled_content"}:
            return (
                "مدل پیش از تولید پاسخ، سهمیهٔ خروجی را صرف استدلال یا "
                "نویسه‌های نامفهوم کرد؛ مدل جایگزین امتحان شد."
            )
        if failure.kind in {"timeout", "network"}:
            return "ارائه‌دهنده پاسخ نداد یا زمان درخواست تمام شد؛ مدل جایگزین امتحان شد."
        if failure.kind == "transient" and failure.status_code:
            return (
                f"ارائه‌دهنده موقتاً در دسترس نیست (HTTP {failure.status_code})؛ "
                "مدل جایگزین امتحان شد."
            )
        return "پاسخ معتبر از مدل دریافت نشد؛ جزئیات حساس در رابط نمایش داده نمی‌شود."

    @staticmethod
    async def _emit(
        callback: EventCallback | None,
        event_type: str,
        message: str,
        data: dict[str, Any],
    ) -> None:
        if callback is None:
            return
        await _maybe_await(callback(event_type, message, data))
