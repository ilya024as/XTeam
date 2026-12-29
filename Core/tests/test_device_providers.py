"""Provider health must recover on its own, not only when someone asks.

Live defect (2026-12-12): the dashboard pill said Shizuku was disconnected for
20 minutes after a service restart, while `rish -c 'id'` answered `uid=2000`
immediately. `DeviceProviderRegistry` had recorded the startup failure with a
backoff, and nothing ever re-probed, so the stale failure was served forever.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from xgpt_os.device.providers import DeviceProviderRegistry

APP_SOURCE = Path(__file__).resolve().parents[1] / "xgpt_os/app.py"


def _registry(probe: object) -> DeviceProviderRegistry:
    registry = DeviceProviderRegistry()
    registry.register("shizuku_rish", "Shizuku (rish)", probe)  # type: ignore[arg-type]
    return registry


def test_a_failure_exposes_backoff_and_skips_the_probe() -> None:
    calls: list[int] = []

    def probe() -> bool:
        calls.append(1)
        return False

    registry = _registry(probe)
    state = registry.refresh("shizuku_rish")

    assert state.healthy is False
    assert state.backoff_until is not None
    assert len(calls) == 1

    # A second unforced refresh inside the backoff window must not probe again.
    registry.refresh("shizuku_rish")
    assert len(calls) == 1


def test_the_provider_recovers_when_the_backoff_expires() -> None:
    answers = {"ok": False}

    def probe() -> bool:
        return answers["ok"]

    registry = _registry(probe)
    registry.refresh("shizuku_rish")
    assert registry.get("shizuku_rish").healthy is False  # type: ignore[union-attr]

    # Shizuku comes back; time passes past the recorded backoff.
    answers["ok"] = True
    state = registry.get("shizuku_rish")
    assert state is not None
    state.backoff_until = time.monotonic() - 1

    recovered = registry.refresh("shizuku_rish")

    assert recovered.healthy is True
    assert recovered.consecutive_failures == 0
    assert recovered.backoff_until is None


def test_a_forced_refresh_ignores_backoff() -> None:
    calls: list[int] = []

    def probe() -> bool:
        calls.append(1)
        return False

    registry = _registry(probe)
    registry.refresh("shizuku_rish")
    registry.refresh("shizuku_rish", force=True)

    assert len(calls) == 2


def test_a_raising_probe_is_recorded_not_raised() -> None:
    def probe() -> bool:
        raise RuntimeError("rish exploded")

    registry = _registry(probe)
    state = registry.refresh("shizuku_rish")

    assert state.healthy is False
    assert "rish exploded" in (state.last_error or "")


def test_the_health_tick_loop_re_probes_providers() -> None:
    """The loop is source-guarded: it cannot run without a live supervisor.

    `create_app` only starts background loops outside the test environment, so
    the guarantee is pinned where it is written. The behaviour it relies on
    (backoff respected, recovery after expiry) is covered above.
    """

    source = APP_SOURCE.read_text(encoding="utf-8")
    tick = source.index("async def _health_tick_loop")

    assert "device_providers.refresh_all" in source[tick:], (
        "the periodic health tick must re-probe device providers"
    )


@pytest.mark.parametrize("provider_id", ["native_termux", "termux_api", "shizuku_rish"])
def test_unknown_provider_refresh_is_a_programming_error(provider_id: str) -> None:
    registry = DeviceProviderRegistry()

    if provider_id in registry.snapshot():
        pytest.skip("unexpected registry prepopulation")

    with pytest.raises(KeyError):
        registry.refresh(provider_id)
