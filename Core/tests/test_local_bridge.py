"""Loopback LiteLLM bridge contract: auth, provider pin, and streaming."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.providers.router import GatewayResult

ORIGIN = "http://testserver"
PATH = "/api/v1/local-bridge/v1/chat/completions"


class _FakeRouter:
    def __init__(self) -> None:
        self.requests: list[Any] = []

    async def run(self, request: Any) -> GatewayResult:
        self.requests.append(request)
        return GatewayResult(
            text="سلام از پل محلی",
            provider_id="opencode-bridge",
            model_id="iceman-free",
            route_key="opencode-bridge::iceman-free",
            usage={"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            finish_reason="stop",
        )


def test_bridge_requires_bearer_and_pins_opencode_provider(
    app_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = app_factory()
    fake = _FakeRouter()
    app.state.model_router = fake
    monkeypatch.setenv("LITELLM_MASTER_KEY", "bridge-test-token")
    body = {
        "model": "auto-free",
        "messages": [{"role": "user", "content": "سلام"}],
        "max_tokens": 64,
    }
    with TestClient(app) as client:
        denied = client.post(PATH, headers={"Origin": ORIGIN}, json=body)
        assert denied.status_code == 401
        assert fake.requests == []

        allowed = client.post(
            PATH,
            headers={"Origin": ORIGIN, "Authorization": "Bearer bridge-test-token"},
            json=body,
        )
        assert allowed.status_code == 200
        payload = allowed.json()
        assert payload["choices"][0]["message"]["content"] == "سلام از پل محلی"
        assert payload["usage"]["total_tokens"] == 7
        assert len(fake.requests) == 1
        assert fake.requests[0].metadata["providers"] == ["opencode-bridge"]
        assert fake.requests[0].messages[0].content == "سلام"

        streamed = client.post(
            PATH,
            headers={"Origin": ORIGIN, "Authorization": "Bearer bridge-test-token"},
            json={**body, "stream": True},
        )
        assert streamed.status_code == 200
        assert streamed.headers["content-type"].startswith("text/event-stream")
        assert "سلام از پل محلی" in streamed.text
        assert "data: [DONE]" in streamed.text
