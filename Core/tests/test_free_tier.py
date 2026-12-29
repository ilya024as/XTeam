"""Free-tier quota manager: anti-rate-limit accounting, pacing and selection."""

from __future__ import annotations

import json
import time
from pathlib import Path

from xgpt_os.providers.free_tier import (
    DAY_SECONDS,
    FAILURE_WINDOW_SECONDS,
    DedupCache,
    FreeTierLedger,
    Pacer,
    dedup_enabled,
    free_tier_enabled,
    rank_free,
)
from xgpt_os.providers.free_tier import (
    DedupCache as _Dedup,
)


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeRoute:
    def __init__(self, route_key: str) -> None:
        self.route_key = route_key


# ------------------------------------------------------------------ flags
def test_free_tier_is_on_by_default_and_can_be_disabled() -> None:
    assert free_tier_enabled({}) is True
    assert free_tier_enabled({"XGPT_FREE_TIER": "0"}) is False
    assert free_tier_enabled({"XGPT_FREE_TIER": "off"}) is False
    assert dedup_enabled({}) is False
    assert dedup_enabled({"XGPT_FREE_TIER_DEDUP": "on"}) is True


# ------------------------------------------------------------- accounting
def test_attempts_count_failures_but_a_rate_limit_refusal_does_not() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_attempts_limit=10)

    ledger.record("groq/x", status="ok", tokens=100)
    ledger.record("groq/x", status="error")  # reached the provider: spends quota
    ledger.record("groq/x", status="rate_limited", retry_after=30)

    quota = ledger.quota_for("groq/x")
    assert quota.attempts == 2, "a refused call must not consume the daily allowance"
    assert quota.successes == 1
    assert quota.tokens == 100
    assert quota.last_limited_at == clock()
    assert ledger.cooldown_remaining("groq/x") == 30


def test_new_day_restores_the_allowance_but_keeps_the_cooldown() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_attempts_limit=10)
    ledger.record("groq/x", status="ok")
    ledger.record("groq/x", status="rate_limited", retry_after=120)
    assert ledger.is_exhausted("groq/x") is True

    clock.advance(DAY_SECONDS + 5)
    quota = ledger.quota_for("groq/x")
    assert quota.attempts == 0, "the day bucket rolls over"
    assert quota.successes == 0
    assert quota.cooldown_until is not None, "a fresh refusal still applies today"


def test_route_is_exhausted_before_the_provider_refuses() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_attempts_limit=10, headroom=0.9)
    for _ in range(8):
        ledger.record("groq/x", status="ok")
    assert ledger.is_exhausted("groq/x") is False, "two requests of headroom left"
    ledger.record("groq/x", status="ok")
    assert ledger.is_exhausted("groq/x") is True, "stopped at the 90% safety margin"


def test_token_ceiling_rejects_a_prompt_that_would_overflow() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_tokens_limit=1_000)
    ledger.record("gemini/x", status="ok", tokens=800)
    assert ledger.is_exhausted("gemini/x", prompt_tokens=1) is False
    assert ledger.is_exhausted("gemini/x", prompt_tokens=150) is True, (
        "800 + 150 would cross the 900-token margin"
    )


def test_cooldowns_block_use_and_expire() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock)
    ledger.mark_cooled("openai/x", until=clock() + 60)
    assert ledger.is_exhausted("openai/x") is True
    clock.advance(61)
    assert ledger.is_exhausted("openai/x") is False


def test_recent_failures_are_reported_only_inside_the_window() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock)
    ledger.record("a", status="error")
    assert ledger.recent_failures() == {"a": 2}
    clock.advance(FAILURE_WINDOW_SECONDS + 1)
    assert ledger.recent_failures() == {}


# -------------------------------------------------------------- selection
def test_selection_drops_spent_and_cooling_routes() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_attempts_limit=10)
    routes = [FakeRoute("a"), FakeRoute("b"), FakeRoute("c")]
    for _ in range(10):
        ledger.record("a", status="ok")
    ledger.mark_cooled("b", until=clock() + 30)

    ranked = rank_free(
        routes, ledger=ledger
    )
    assert [r.route_key for r in ranked] == ["c"], "only the unspent, uncooling route remains"


def test_selection_keeps_the_router_order_when_nothing_is_limited() -> None:
    ledger = FreeTierLedger(daily_attempts_limit=100)
    routes = [FakeRoute("a"), FakeRoute("b"), FakeRoute("c")]
    ranked = rank_free(routes, ledger=ledger)
    assert [r.route_key for r in ranked] == ["a", "b", "c"], "no reason to reorder"


def test_selection_penalises_a_recently_failed_route_and_prefers_the_pin() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock)
    routes = [FakeRoute("a"), FakeRoute("b")]
    ledger.record("a", status="error")

    ranked = rank_free(
        routes,
        ledger=ledger,
        pinned="b",
    )
    assert [r.route_key for r in ranked] == ["b", "a"], (
        "the failure penalty beats the score gap, so the failed route is demoted"
    )


def test_selection_puts_the_avoided_route_last() -> None:
    ledger = FreeTierLedger()
    routes = [FakeRoute("a"), FakeRoute("b")]
    ranked = rank_free(routes, ledger=ledger, avoid="a")
    assert ranked[-1].route_key == "a"


def test_selection_respects_the_remaining_token_budget() -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_tokens_limit=1_000)
    routes = [FakeRoute("a")]
    ledger.record("a", status="ok", tokens=995)
    assert rank_free(routes, ledger=ledger, prompt_tokens=20) == []


# ----------------------------------------------------------------- pacing
def test_pacer_allows_a_burst_then_makes_the_caller_wait() -> None:
    clock = FakeClock()
    pacer = Pacer(now=clock, rate_per_minute=60.0, burst=2.0, jitter_ratio=0.0)

    assert pacer.acquire("a") == 0.0
    assert pacer.acquire("a") == 0.0
    waiting = pacer.acquire("a")
    assert waiting > 0, "the bucket is empty, so the next call must be spaced out"

    clock.advance(waiting + 0.01)
    assert pacer.acquire("a") == 0.0, "the bucket refilled after the wait"


def test_pacer_refills_over_time_instead_of_staying_saturated() -> None:
    clock = FakeClock()
    pacer = Pacer(now=clock, rate_per_minute=60.0, burst=1.0, jitter_ratio=0.0)
    assert pacer.acquire("a") == 0.0
    assert pacer.acquire("a") > 0
    clock.advance(1.0)  # one slot per second at 60/minute
    assert pacer.acquire("a") == 0.0


# ------------------------------------------------------------------ cache
def test_dedup_cache_serves_the_identical_prompt_and_expires() -> None:
    clock = FakeClock()
    cache = DedupCache(now=clock, ttl_seconds=60.0)
    key = DedupCache.key("a", [{"role": "user", "content": "ping"}])
    cache.put(key, "pong")

    assert cache.get(key) == "pong"
    assert cache.get(DedupCache.key("a", [{"role": "user", "content": "other"}])) is None

    clock.advance(61)
    assert cache.get(key) is None, "the entry expired"


def test_dedup_cache_is_bounded_and_key_depends_on_the_route() -> None:
    cache = DedupCache(max_entries=3)
    for i in range(5):
        cache.put(DedupCache.key("a", [{"role": "user", "content": str(i)}]), str(i))
    assert len(cache.entries) == 3
    assert cache.get(DedupCache.key("b", [{"role": "user", "content": "0"}])) is None


# ------------------------------------------------------------ persistence
def test_ledger_round_trips_through_a_json_file(tmp_path: Path) -> None:
    clock = FakeClock()
    ledger = FreeTierLedger(now=clock, daily_attempts_limit=10)
    ledger.record("groq/x", status="ok", tokens=42)
    ledger.record("groq/x", status="error")
    ledger.save(tmp_path)

    restored = FreeTierLedger.load(tmp_path, now=clock, daily_attempts_limit=10)
    quota = restored.quota_for("groq/x")
    assert quota.attempts == 2
    assert quota.successes == 1
    assert quota.tokens == 42


def test_a_corrupt_ledger_file_never_blocks_a_request(tmp_path: Path) -> None:
    path = tmp_path / "free_tier.json"
    path.write_text("{ not json", encoding="utf-8")

    ledger = FreeTierLedger.load(tmp_path)
    assert ledger.quotas == {}
    ledger.record("a", status="ok")
    assert ledger.quota_for("a").attempts == 1


def test_snapshot_carries_only_counters_never_credentials(tmp_path: Path) -> None:
    ledger = FreeTierLedger(daily_attempts_limit=10, daily_tokens_limit=5_000)
    ledger.record("groq/x", status="ok", tokens=1)
    ledger.save(tmp_path)
    payload = json.loads((tmp_path / "free_tier.json").read_text(encoding="utf-8"))

    assert set(payload) == {"daily_attempts_limit", "daily_tokens_limit", "headroom", "quotas"}
    quota = payload["quotas"]["groq/x"]
    assert set(quota) == {
        "attempts", "successes", "tokens", "window_start",
        "last_limited_at", "last_ok_at", "last_failure_at", "cooldown_until",
    }
    # Nothing that could be a credential: no long opaque strings anywhere.
    assert not any(
        isinstance(value, str) and len(value) > 40
        for value in payload["quotas"]["groq/x"].values()
    )


def test_free_tier_uses_wall_clock_by_default() -> None:
    ledger = FreeTierLedger()
    before = time.time()
    ledger.record("a", status="ok")
    assert ledger.quota_for("a").last_ok_at >= before


def test_dedup_alias_is_exported() -> None:
    assert _Dedup is DedupCache
