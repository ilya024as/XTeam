from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers.base import ChatMessage, ProviderFailure
from xgpt_os.providers.deepseek_web import (
    DEEPSEEK_WEB_PROVIDER_ID,
    DeepSeekWebProvider,
)
from xgpt_os.providers.router import ModelRouter


def _config(model: str = "deepseek-chat") -> ProviderConfig:
    return ProviderConfig(
        id=DEEPSEEK_WEB_PROVIDER_ID,
        name="DeepSeek Web (unofficial)",
        base_url="https://chat.deepseek.com",
        model=model,
        tasks=("chat", "analysis", "code"),
        priority=18,
        api_key_env="DEEPSEEK_WEB_TOKEN",
    )


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_WEB_TOKEN", "web-session-token-for-tests")


def _handler(routes: dict[str, httpx.Response]):
    def handler(request: httpx.Request) -> httpx.Response:
        for suffix, response in routes.items():
            if request.url.path.endswith(suffix):
                return response
        return httpx.Response(404, json={"code": 404})

    return handler


_OK_USER = httpx.Response(200, json={"code": 0, "data": {"biz_data": {}}})
_SESSION = httpx.Response(
    200,
    json={"code": 0, "data": {"biz_data": {"chat_session": {"id": "session-1"}}}},
)
_POW = httpx.Response(
    200,
    json={
        "code": 0,
        "data": {
            "biz_data": {
                "challenge": {
                    "algorithm": "sha3",
                    "challenge": "abc",
                    "salt": "salt",
                    "difficulty": 1000,
                    "expire_at": 1,
                    "signature": "sig",
                    "target_path": "/api/v0/chat/completion",
                }
            }
        },
    },
)
_SSE = (
    'data: {"v": "سلام", "o": "APPEND", "p": "response/content"}\n\n'
    'data: {"v": " دنیا", "o": "APPEND", "p": "response/content"}\n\n'
    'data: {"p": "response/status", "v": "FINISHED"}\n\n'
)


@pytest.mark.asyncio
async def test_catalog_validates_the_real_session_token(token: None) -> None:
    provider = DeepSeekWebProvider(
        _config(), transport=httpx.MockTransport(_handler({"/users/current": _OK_USER}))
    )
    catalog = await provider.fetch_catalog()
    assert {row["id"] for row in catalog} == {"deepseek-chat", "deepseek-reasoner"}
    assert all(row["isFree"] is True for row in catalog)


@pytest.mark.asyncio
async def test_invalid_token_is_an_auth_failure_not_a_generic_error(token: None) -> None:
    invalid = httpx.Response(200, json={"code": 40003, "msg": "INVALID_TOKEN"})
    provider = DeepSeekWebProvider(
        _config(), transport=httpx.MockTransport(_handler({"/users/current": invalid}))
    )
    with pytest.raises(ProviderFailure) as error:
        await provider.fetch_catalog()
    assert error.value.kind == "auth"
    assert error.value.auth_error is True
    assert "token" in error.value.message


@pytest.mark.asyncio
async def test_completion_streams_text_and_solves_the_pow(token: None) -> None:
    seen: dict[str, Any] = {}

    def fake_pow(challenge: dict[str, Any]) -> str:
        seen["challenge"] = challenge
        return "c29sdmVk"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat_session/create"):
            return _SESSION
        if request.url.path.endswith("/chat/create_pow_challenge"):
            return _POW
        if request.url.path.endswith("/chat/completion"):
            seen["pow_header"] = request.headers.get("x-ds-pow-response")
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200, text=_SSE, headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(404, json={"code": 404})

    provider = DeepSeekWebProvider(
        _config(),
        transport=httpx.MockTransport(handler),
        pow_solver=fake_pow,
    )
    result = await provider.complete(
        [
            ChatMessage("system", "پاسخ فارسی بده"),
            ChatMessage("user", "سلام"),
        ]
    )
    assert result.text == "سلام دنیا"
    assert result.status_code == 200
    assert seen["pow_header"] == "c29sdmVk"
    assert seen["auth"] == "Bearer web-session-token-for-tests"
    # Both the system instruction and the user turn reach the web prompt.
    assert "پاسخ فارسی بده" in seen["body"]["prompt"]
    assert "سلام" in seen["body"]["prompt"]
    assert seen["body"]["thinking_enabled"] is False


@pytest.mark.asyncio
async def test_reasoner_model_enables_thinking(token: None) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat_session/create"):
            return _SESSION
        if request.url.path.endswith("/chat/create_pow_challenge"):
            return _POW
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, text=_SSE)

    provider = DeepSeekWebProvider(
        _config("deepseek-reasoner"),
        transport=httpx.MockTransport(handler),
        pow_solver=lambda _challenge: "x",
    )
    await provider.complete([ChatMessage("user", "چرا؟")])
    assert seen["body"]["thinking_enabled"] is True


@pytest.mark.asyncio
async def test_tool_calling_is_rejected_honestly(token: None) -> None:
    provider = DeepSeekWebProvider(_config(), transport=httpx.MockTransport(_handler({})))
    with pytest.raises(ProviderFailure) as error:
        await provider.complete(
            [ChatMessage("user", "hi")],
            tools=[{"type": "function", "function": {"name": "x"}}],
        )
    assert error.value.kind == "unsupported_capability"


def test_router_uses_the_web_adapter_for_both_models(token: None) -> None:
    settings = Settings(provider_configs=(_config(),))
    router = ModelRouter(settings)
    assert isinstance(router.providers[DEEPSEEK_WEB_PROVIDER_ID], DeepSeekWebProvider)
    adapters = {
        route.route_key: route.adapter
        for route in router.routes.values()
        if route.provider_id == DEEPSEEK_WEB_PROVIDER_ID
    }
    assert isinstance(adapters["deepseek-web::deepseek-chat"], DeepSeekWebProvider)
    assert (
        router._adapter_for(router.routes["deepseek-web::deepseek-chat"]).model
        == "deepseek-chat"
    )


@pytest.mark.asyncio
async def test_live_shaped_http_200_authorization_failure_is_classified_as_auth(
    token: None,
) -> None:
    # Observed live from chat.deepseek.com on 2026-12-05: HTTP 200 with
    # {"code": 40003, "msg": "Authorization Failed"} for an invalid token.
    # The HTTP status alone must not turn this into a transient error.
    rejected = httpx.Response(200, json={"code": 40003, "msg": "Authorization Failed"})
    provider = DeepSeekWebProvider(
        _config(), transport=httpx.MockTransport(_handler({"/users/current": rejected}))
    )

    with pytest.raises(ProviderFailure) as error:
        await provider.fetch_catalog()

    assert error.value.kind == "auth"
    assert error.value.auth_error is True
    assert error.value.retryable is False
    assert "token" in error.value.message
