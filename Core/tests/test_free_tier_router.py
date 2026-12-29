"""Free-tier accounting wired into the model gateway (router integration)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers.base import ChatMessage
from xgpt_os.providers.free_tier import DedupCache
from xgpt_os.providers.router import GatewayError, GatewayRequest, ModelRouter


def _config(provider_id: str = "fake", model: str = "m1") -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=provider_id,
        base_url="https://provider.example/v1",
        model=model,
        tasks=("chat",),
    )


def _settings(*configs: ProviderConfig) -> Settings:
    return Settings(
        provider_configs=configs,
        provider_retry_base_seconds=0.05,
        provider_retry_max_seconds=0.06,
    )


def _completion(text: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-t",
        "model": "m1",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"total_tokens": 12},
    }


@pytest.mark.asyncio
async def test_success_is_recorded_in_the_quota_ledger() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("ok"))

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)

    await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")], stream=False))

    report = router.free_tier_report()
    route = next(r for r in report["routes"] if r["route_key"].startswith("fake"))
    assert route["attempts"] == 1
    assert route["successes"] == 1
    assert route["tokens"] == 12


@pytest.mark.asyncio
async def test_a_429_sets_a_cooldown_without_consuming_the_daily_allowance() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "120"}, text="rate limited")

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)

    with pytest.raises(GatewayError):
        await router.run(
            GatewayRequest(messages=[ChatMessage("user", "hi")], stream=False)
        )

    report = router.free_tier_report()
    route = next(r for r in report["routes"] if r["route_key"].startswith("fake"))
    assert route["attempts"] == 0, "a refused call must not spend the allowance"
    assert route["cooldown_remaining_seconds"] > 0, "but it must cool the route down"


@pytest.mark.asyncio
async def test_identical_prompt_is_served_from_cache_without_a_second_call() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_completion("answer"))

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    router._dedup = DedupCache()

    first = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "same question")], stream=False)
    )
    second = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "same question")], stream=False)
    )

    assert first.text == "answer"
    assert second.text == "answer"
    assert second.route_key == "local::dedup-cache"
    assert calls == 1, "the repeat must not reach the provider again"


@pytest.mark.asyncio
async def test_spent_route_is_dropped_from_candidates() -> None:
    router = ModelRouter(_settings(_config()))
    key = next(iter(router.routes))
    router._free_tier.daily_attempts_limit = 10
    for _ in range(10):
        router._free_tier.record(key, status="ok")

    assert router.candidates("chat") == [], "an exhausted route must not be offered"


@pytest.mark.asyncio
async def test_free_tier_report_never_leaks_configuration_secrets() -> None:
    router = ModelRouter(
        _settings(
            ProviderConfig(
                id="fake",
                name="fake",
                base_url="https://provider.example/v1",
                model="m1",
                tasks=("chat",),
                api_key_env="XGPT_TEST_FREE_TIER_KEY",
            )
        )
    )

    payload = json.dumps(router.free_tier_report(), ensure_ascii=False, default=str)
    assert "XGPT_TEST_FREE_TIER_KEY" not in payload
    assert "api_key" not in payload.lower()
