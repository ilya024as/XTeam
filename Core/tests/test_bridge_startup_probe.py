from __future__ import annotations

import asyncio
from typing import Any

from xgpt_os.app import probe_bridge_health


class _Router:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def run(self, request: Any) -> Any:
        self.calls += 1
        if self.fail:
            raise RuntimeError("offline")
        return object()


def test_bridge_probe_uses_one_real_gateway_turn() -> None:
    router = _Router()
    assert asyncio.run(probe_bridge_health(router)) is True
    assert router.calls == 1


def test_bridge_probe_never_claims_success_on_failure() -> None:
    assert asyncio.run(probe_bridge_health(_Router(fail=True))) is False
