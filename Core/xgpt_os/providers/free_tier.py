"""Free-tier quota manager: spend free quotas as slowly as possible.

Free providers (Gemini, Groq, OpenRouter, NVIDIA, Cloudflare, Cohere, GitHub
Models, …) hand out a small daily allowance.  On its own each one runs out
quickly; the trick to using them professionally is not "more keys", it is
*accounting and pacing*:

1. **Attempts, not successes, consume quota.**  A provider bills a failed call
   against the daily allowance too; only a rate-limit refusal does not.  So a
   ledger that counts successes under-reports usage and keeps hammering a
   model that is already spent.
2. **A hard daily ceiling per route.**  Once a route's attempts or tokens reach
   its ceiling it is not used again until the window rolls over — instead of
   discovering the limit by taking a 429.
3. **Pacing, not bursts.**  A token bucket with jitter spreads requests so the
   per-minute window is never saturated; a burst is what turns a healthy
   provider into a rate-limited one.
4. **Failures are contagious.**  A model that just failed or was refused is
   penalised for a few minutes so the next request reaches a different route,
   and a 429 sets a cooldown that is honoured (with ``Retry-After``).
5. **Identical prompts cost nothing.**  A short-lived exact-match cache means a
   repeated command is answered from memory instead of burning quota.

This module is deliberately pure and injectable: the clock, the limits and the
storage are passed in, so the rules can be tested without a provider, a
database or a network.  Persistence reuses the same plain-JSON approach as
``providers/cooldowns.py`` (no schema change, no migration, easy to remove).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

DAY_SECONDS = 86_400
#: How long a failure keeps a route demoted (seconds).
FAILURE_WINDOW_SECONDS = 300
#: Safety margin: stop using a route a little before the provider says no.
DEFAULT_HEADROOM = 0.9
#: How long an identical prompt may be answered from the cache.
DEFAULT_DEDUP_TTL_SECONDS = 120.0


def free_tier_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether quota-aware selection is active (default: on)."""

    env = os.environ if environ is None else environ
    return env.get("XGPT_FREE_TIER", "1").strip().lower() not in {"0", "false", "off"}


def dedup_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether identical prompts may be served from the local cache."""

    env = os.environ if environ is None else environ
    return env.get("XGPT_FREE_TIER_DEDUP", "0").strip().lower() in {"1", "true", "on"}


def env_int(name: str, default: int = 0) -> int:
    """Read a non-negative integer ceiling from the environment.

    ``0`` (the default) means "no ceiling": the ledger still counts and the
    router still paces and demotes, but no model is withheld on a guess about a
    provider's daily limit.
    """

    raw = (os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return max(0, value)


def estimate_tokens(messages: Sequence[Any] | None) -> int:
    """Conservative prompt-size estimate: ~chars/4 plus per-message overhead.

    Used only to decide whether a prompt would blow the remaining token budget
    of a free route; a slightly high estimate is the safe direction.
    """

    total = 0
    for message in messages or ():
        if isinstance(message, Mapping):
            content = message.get("content")
        else:
            content = getattr(message, "content", None)
        total += 4  # role + delimiters, kept conservative
        if isinstance(content, str):
            total += len(content) // 4
        elif content is not None:
            total += len(json.dumps(content, ensure_ascii=False, default=str)) // 4
    return max(1, total)


@dataclass
class RouteQuota:
    """One day-window of quota accounting for a single route."""

    attempts: int = 0
    successes: int = 0
    tokens: int = 0
    window_start: float = 0.0
    last_limited_at: float | None = None
    last_ok_at: float | None = None
    last_failure_at: float | None = None
    cooldown_until: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempts": self.attempts,
            "successes": self.successes,
            "tokens": self.tokens,
            "window_start": self.window_start,
            "last_limited_at": self.last_limited_at,
            "last_ok_at": self.last_ok_at,
            "last_failure_at": self.last_failure_at,
            "cooldown_until": self.cooldown_until,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RouteQuota:
        return cls(
            attempts=int(data.get("attempts") or 0),
            successes=int(data.get("successes") or 0),
            tokens=int(data.get("tokens") or 0),
            window_start=float(data.get("window_start") or 0.0),
            last_limited_at=_maybe_float(data.get("last_limited_at")),
            last_ok_at=_maybe_float(data.get("last_ok_at")),
            last_failure_at=_maybe_float(data.get("last_failure_at")),
            cooldown_until=_maybe_float(data.get("cooldown_until")),
        )


def _maybe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class FreeTierLedger:
    """Day-windowed usage accounting for free routes.

    ``attempts`` counts every call that reached a provider (successes plus
    errors); a rate-limit refusal does not consume quota and is recorded only
    as ``last_limited_at``.
    """

    now: Callable[[], float] = time.time
    #: Optional per-route ceilings; ``None`` means "no explicit ceiling".
    daily_attempts_limit: int | None = None
    daily_tokens_limit: int | None = None
    #: Fractions of the ceiling still usable (a safety margin against a 429).
    headroom: float = DEFAULT_HEADROOM
    quotas: dict[str, RouteQuota] = field(default_factory=dict)

    # ------------------------------------------------------------------ clock
    def _day_start(self, timestamp: float | None = None) -> float:
        stamp = self.now() if timestamp is None else timestamp
        # UTC day buckets, matching how providers count "per day".
        return stamp - (stamp % DAY_SECONDS)

    def _ensure(self, route_key: str) -> RouteQuota:
        quota = self.quotas.get(route_key)
        if quota is None:
            quota = RouteQuota(window_start=self._day_start())
            self.quotas[route_key] = quota
            return quota
        day = self._day_start()
        if quota.window_start != day:
            # New day: the allowance comes back, so the counters reset.  The
            # cooldown is kept — a refusal just received still applies.
            cooldown_until = quota.cooldown_until
            self.quotas[route_key] = RouteQuota(window_start=day, cooldown_until=cooldown_until)
        return self.quotas[route_key]

    # --------------------------------------------------------------- recording
    def record(
        self,
        route_key: str,
        *,
        status: str,
        tokens: int = 0,
        retry_after: float | None = None,
    ) -> RouteQuota:
        """Record one attempt.  ``status``: ``ok`` | ``error`` | ``rate_limited``."""

        quota = self._ensure(route_key)
        stamp = self.now()
        if status == "rate_limited":
            quota.last_limited_at = stamp
            if retry_after:
                quota.cooldown_until = stamp + float(retry_after)
            return quota

        # Every call that reached the provider spends quota, even a failure.
        quota.attempts += 1
        if status == "ok":
            quota.successes += 1
            quota.tokens += max(0, int(tokens))
            quota.last_ok_at = stamp
        else:
            quota.last_failure_at = stamp
        return quota

    def mark_cooled(self, route_key: str, until: float | None = None) -> None:
        """Apply (or clear) a cooldown decided elsewhere, e.g. by a circuit."""

        quota = self._ensure(route_key)
        quota.cooldown_until = until

    # --------------------------------------------------------------- reading
    def quota_for(self, route_key: str) -> RouteQuota:
        return self._ensure(route_key)

    def cooldown_remaining(self, route_key: str) -> float:
        quota = self.quotas.get(route_key)
        if quota is None or not quota.cooldown_until:
            return 0.0
        return max(0.0, quota.cooldown_until - self.now())

    def recent_failures(self, route_keys: Iterable[str] | None = None) -> dict[str, int]:
        """Failures per route inside the failure window (used as a penalty)."""

        stamp = self.now()
        keys = list(route_keys) if route_keys is not None else list(self.quotas)
        out: dict[str, int] = {}
        for key in keys:
            quota = self.quotas.get(key)
            if quota is None or quota.last_failure_at is None:
                continue
            if stamp - quota.last_failure_at <= FAILURE_WINDOW_SECONDS:
                # One failure is a hint; a streak is a strong signal.
                out[key] = 1 if quota.successes else 2
        return out

    def spent_fraction(self, route_key: str) -> float:
        """How much of the route's daily allowance is already spent (0..1+)."""

        quota = self.quotas.get(route_key)
        if quota is None:
            return 0.0
        parts: list[float] = []
        if self.daily_attempts_limit:
            parts.append(quota.attempts / float(self.daily_attempts_limit))
        if self.daily_tokens_limit:
            parts.append(quota.tokens / float(self.daily_tokens_limit))
        if not parts:
            return 0.0
        return max(parts)

    def is_exhausted(self, route_key: str, *, prompt_tokens: int = 0) -> bool:
        """True when the route must not be used again in this window."""

        if self.cooldown_remaining(route_key) > 0:
            return True
        fraction = self.spent_fraction(route_key)
        if fraction >= self.headroom:
            return True
        if self.daily_tokens_limit:
            quota = self.quotas.get(route_key)
            if quota and quota.tokens + prompt_tokens > self.daily_tokens_limit * self.headroom:
                return True
        return False

    def snapshot(self) -> dict[str, Any]:
        return {
            "daily_attempts_limit": self.daily_attempts_limit,
            "daily_tokens_limit": self.daily_tokens_limit,
            "headroom": self.headroom,
            "quotas": {key: quota.as_dict() for key, quota in sorted(self.quotas.items())},
        }

    # ------------------------------------------------------------ persistence
    @staticmethod
    def path_for(data_dir: Any) -> Any:
        return (data_dir / "free_tier.json") if data_dir else None

    @classmethod
    def load(
        cls,
        data_dir: Any,
        *,
        now: Callable[[], float] = time.time,
        daily_attempts_limit: int | None = None,
        daily_tokens_limit: int | None = None,
    ) -> FreeTierLedger:
        ledger = cls(
            now=now,
            daily_attempts_limit=daily_attempts_limit,
            daily_tokens_limit=daily_tokens_limit,
        )
        path = cls.path_for(data_dir)
        try:
            if path and path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for key, value in (data.get("quotas") or {}).items():
                        if isinstance(value, dict):
                            ledger.quotas[str(key)] = RouteQuota.from_dict(value)
        except (OSError, ValueError):
            # A corrupt ledger must never block a request; the next record()
            # recreates the window.
            ledger.quotas = {}
        return ledger

    def save(self, data_dir: Any) -> None:
        path = self.path_for(data_dir)
        if not path:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.snapshot(), ensure_ascii=False), encoding="utf-8")
        except OSError:
            # Saving is best effort: losing the ledger only costs pacing.
            pass


@dataclass
class Pacer:
    """Token bucket per route: spread requests instead of bursting into a 429."""

    now: Callable[[], float] = time.monotonic
    rate_per_minute: float = 20.0
    burst: float = 5.0
    jitter_ratio: float = 0.25
    tokens: dict[str, float] = field(default_factory=dict)
    updated: dict[str, float] = field(default_factory=dict)

    def _refill(self, route_key: str) -> None:
        stamp = self.now()
        last = self.updated.get(route_key, stamp)
        elapsed = max(0.0, stamp - last)
        self.updated[route_key] = stamp
        current = self.tokens.get(route_key, self.burst)
        self.tokens[route_key] = min(self.burst, current + elapsed * (self.rate_per_minute / 60.0))

    def acquire(self, route_key: str) -> float:
        """Consume one request slot and return the seconds the caller must wait."""

        self._refill(route_key)
        current = self.tokens.get(route_key, self.burst)
        if current >= 1.0:
            self.tokens[route_key] = current - 1.0
            return 0.0
        missing = 1.0 - current
        seconds = missing / (self.rate_per_minute / 60.0)
        if self.jitter_ratio:
            seconds *= 1.0 + random.random() * self.jitter_ratio
        self.tokens[route_key] = 0.0
        return round(seconds, 3)

    def snapshot(self) -> dict[str, Any]:
        return {
            "rate_per_minute": self.rate_per_minute,
            "burst": self.burst,
            "tokens": {key: round(value, 3) for key, value in sorted(self.tokens.items())},
        }


@dataclass
class DedupCache:
    """Exact-match cache: an identical prompt must not spend quota twice."""

    now: Callable[[], float] = time.time
    ttl_seconds: float = DEFAULT_DEDUP_TTL_SECONDS
    max_entries: int = 256
    entries: dict[str, tuple[float, str]] = field(default_factory=dict)

    @staticmethod
    def key(route_key: str, messages: Sequence[Any], **params: Any) -> str:
        payload = json.dumps(
            {"route": route_key, "messages": messages, "params": params},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> str | None:
        entry = self.entries.get(cache_key)
        if entry is None:
            return None
        stamp, value = entry
        if self.now() - stamp > self.ttl_seconds:
            self.entries.pop(cache_key, None)
            return None
        return value

    def put(self, cache_key: str, value: str) -> None:
        self.entries[cache_key] = (self.now(), value)
        if len(self.entries) > self.max_entries:
            # Drop the oldest entry: cheap and deterministic.
            oldest = min(self.entries, key=lambda key: self.entries[key][0])
            self.entries.pop(oldest, None)

    def snapshot(self) -> dict[str, Any]:
        return {"entries": len(self.entries), "ttl_seconds": self.ttl_seconds}


def rank_free(
    routes: Sequence[Any],
    *,
    ledger: FreeTierLedger,
    prompt_tokens: int = 0,
    pinned: str | None = None,
    avoid: str | None = None,
) -> list[Any]:
    """Re-order routes so free quotas last longer.

    The router already produces an evidence-aware score and an ordering; this
    adds the *quota* dimension on top of it.  When no route is cooling down,
    spent or failing the input order is returned untouched — a normal run must
    not be reshuffled by a policy that has nothing to say.

    A route is dropped when it is cooling down, when it has already spent its
    daily allowance, or when the prompt alone would exceed what is left.
    """

    recent = ledger.recent_failures()

    def demotions(route: Any) -> float:
        """How far this route must fall behind its peers (0 = keep the order)."""

        key = str(getattr(route, "route_key", ""))
        penalty = 0.0
        if ledger.cooldown_remaining(key) > 0:
            penalty += 1_000.0
        penalty += 6.0 * min(4, recent.get(key, 0))
        # Prefer the route with the most allowance left, so a burst of work does
        # not drain the strongest free model first.
        penalty += 20.0 * ledger.spent_fraction(key)
        if avoid and key == avoid:
            # A model whose answer the client just threw away is tried last, so
            # the retry reaches a different one.
            penalty += 1_000.0
        if pinned and key == pinned and penalty > 0.0:
            # A conversation keeps its model when that model is only mildly
            # demoted.  The bonus can never make a penalty go negative: an
            # unverified pinned route must not be able to jump ahead of a route
            # the router just proved live (tier stays the primary key).
            penalty = max(0.0, penalty - 8.0)
        return penalty

    usable: list[Any] = []
    for route in routes:
        key = str(getattr(route, "route_key", ""))
        if ledger.is_exhausted(key, prompt_tokens=prompt_tokens):
            continue
        usable.append(route)

    penalties = [demotions(route) for route in usable]
    if not any(penalty != 0.0 for penalty in penalties):
        # Nothing to demote: the router's own evidence ordering stands.
        return list(usable)
    # Least demoted first; ties keep the router's original order.
    return [
        route
        for _, route in sorted(
            zip(penalties, usable, strict=False), key=lambda pair: pair[0]
        )
    ]
