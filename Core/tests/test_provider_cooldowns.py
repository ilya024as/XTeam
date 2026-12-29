"""Durable rate-limit cooldowns: file contract and router restoration."""

from __future__ import annotations

import time
from pathlib import Path

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers import cooldowns
from xgpt_os.providers.router import ModelRouter


def _config() -> ProviderConfig:
    return ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )


def test_roundtrip_keeps_only_active_entries(tmp_path: Path) -> None:
    now = time.time()
    cooldowns.save(
        tmp_path,
        {
            "local::qwen3:8b": now + 60,
            "local::expired": now - 5,
            "local::far": now + cooldowns.MAX_COOLDOWN_SECONDS + 60,
        },
    )

    restored = cooldowns.load(tmp_path)

    assert list(restored) == ["local::qwen3:8b"]
    assert restored["local::qwen3:8b"] > now


def test_file_is_private_and_corruption_is_ignored(tmp_path: Path) -> None:
    cooldowns.save(tmp_path, {"local::qwen3:8b": time.time() + 60})
    path = cooldowns.path_for(tmp_path)

    assert oct(path.stat().st_mode & 0o777) == "0o600"
    path.write_text("{not-json", encoding="utf-8")
    assert cooldowns.load(tmp_path) == {}


def test_router_restores_cooldown_and_clears_it_on_success(tmp_path: Path) -> None:
    settings = Settings(provider_configs=(_config(),), data_dir=tmp_path)
    cooldowns.save(tmp_path, {"local::qwen3:8b": time.time() + 45})

    router = ModelRouter(settings, cooldown_dir=tmp_path)

    circuit = router._circuits["local::qwen3:8b"]
    assert circuit.can_attempt() is False
    assert circuit.snapshot()["state"] == "COOLDOWN"

    circuit.record_success()
    router._forget_cooldown("local::qwen3:8b")

    assert cooldowns.load(tmp_path) == {}


def test_persistence_is_opt_in(tmp_path: Path) -> None:
    """Unit-test routers must never write the live data directory."""

    settings = Settings(provider_configs=(_config(),), data_dir=tmp_path)
    router = ModelRouter(settings)

    route_key = "local::qwen3:8b"
    router._circuits[route_key].cooldown_until = time.monotonic() + 60
    router._persisted_cooldowns[route_key] = time.time() + 60
    router._remember_cooldown(route_key)

    assert not cooldowns.path_for(tmp_path).exists()
