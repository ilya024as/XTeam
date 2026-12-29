"""Unofficial DeepSeek web provider (chat.deepseek.com private API).

Why this exists
---------------
From this network OpenAI/Groq/OpenRouter reject requests by country or security
policy and the public DeepSeek API needs a paid key. The DeepSeek *web* API is
reachable and the account owner can supply their own web session token. This
adapter drives that API directly with ``httpx``; it does not start a second
server and does not touch the canonical runtime.

Honesty / limits
----------------
- This is **unofficial** and can break whenever DeepSeek changes its web app.
- It requires the owner's own ``userToken`` from chat.deepseek.com. The token is
  stored only through the existing credential store (0600, never returned).
- Tool calling and OpenAI-style ``response_format`` are not supported; requests
  that need them are rejected by the capability layer, not silently degraded.
- The proof-of-work solver is the MIT-licensed WASM shipped with
  https://github.com/xtekky/deepseek4free (see ``deepseek_web_pow.wasm`` and
  ``deepseek_web_pow.mjs``). It runs in Node's built-in WASI because the
  ``wasmtime`` wheel does not load on Termux/Android.

The adapter never logs or returns the token, the raw upstream body, or cookies.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx

from xgpt_os.providers.base import (
    ChatMessage,
    CompletionResult,
    ProviderFailure,
)

DEEPSEEK_WEB_PROVIDER_ID = "deepseek-web"
DEEPSEEK_WEB_BASE = "https://chat.deepseek.com/api/v0"
DEEPSEEK_WEB_MODELS = ("deepseek-chat", "deepseek-reasoner")
_POW_SCRIPT = Path(__file__).with_name("deepseek_web_pow.mjs")
_MAX_PROMPT_CHARS = 60_000

_BROWSER_HEADERS = {
    "accept": "*/*",
    "accept-language": "en-US,en;q=0.9",
    "content-type": "application/json",
    "origin": "https://chat.deepseek.com",
    "referer": "https://chat.deepseek.com/",
    "user-agent": (
        "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Mobile Safari/537.36"
    ),
    "x-app-version": "20250120.1",
    "x-client-locale": "en_US",
    "x-client-platform": "web",
}


def _catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": "deepseek-chat",
            "name": "DeepSeek V3 (web, unofficial)",
            "isFree": True,
            "context_length": 128000,
            "supports_tools": False,
            "supports_json": False,
        },
        {
            "id": "deepseek-reasoner",
            "name": "DeepSeek R1 reasoning (web, unofficial)",
            "isFree": True,
            "context_length": 128000,
            "supports_tools": False,
            "supports_json": False,
        },
    ]


def _status_failure(provider_id: str, status: int, payload: dict[str, Any] | None) -> ProviderFailure:
    code = payload.get("code") if isinstance(payload, dict) else None
    message = str(payload.get("msg") or "") if isinstance(payload, dict) else ""
    lowered = f"{code} {message}".casefold()
    # DeepSeek's web API reports an invalid/expired session as HTTP 200 with
    # code 40003 and msg "Authorization Failed" (observed live 2026-12-05), so
    # the HTTP status alone must not downgrade an auth failure to a transient one.
    auth_codes = {40001, 40002, 40003, 401, 403}
    auth_words = ("token", "authorization", "unauthorized", "login", "sign in")
    if status in {401, 403} or code in auth_codes or any(word in lowered for word in auth_words):
        return ProviderFailure(
            provider_id,
            "DeepSeek web rejected the session token; sign in again and update it",
            retryable=False,
            status_code=status,
            kind="auth",
            auth_error=True,
        )
    if status == 429 or "rate" in lowered or "too many" in lowered:
        return ProviderFailure(
            provider_id,
            "DeepSeek web rate limit reached; retry later",
            retryable=True,
            status_code=429,
            kind="rate_limited",
        )
    return ProviderFailure(
        provider_id,
        f"DeepSeek web returned HTTP {status}",
        retryable=status >= 500,
        status_code=status,
        kind="transient" if status >= 500 else "provider_error",
    )


def _compose_prompt(messages: list[ChatMessage]) -> str:
    """Flatten an OpenAI-style conversation into one web prompt.

    The web API is session based and stateless for XGPT (each request is an
    independent call), so the whole conversation is composed once. Roles are
    labelled to keep the instruction boundaries visible to the model.
    """

    parts: list[str] = []
    for message in messages:
        role = (message.role or "user").strip().lower()
        content = (message.content or "").strip()
        if not content:
            continue
        label = {"system": "System", "assistant": "Assistant", "tool": "Tool"}.get(
            role, "User"
        )
        parts.append(f"{label}:\n{content}")
    prompt = "\n\n".join(parts).strip()
    if len(prompt) > _MAX_PROMPT_CHARS:
        prompt = prompt[-_MAX_PROMPT_CHARS:]
    return prompt


class DeepSeekWebProvider:
    """Drive chat.deepseek.com with the owner's web session token."""

    def __init__(
        self,
        config: Any,
        timeout_seconds: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        model: str | None = None,
        pow_solver: Any | None = None,
        node_path: str | None = None,
    ):
        self.config = config
        self.id = getattr(config, "id", DEEPSEEK_WEB_PROVIDER_ID)
        self.name = getattr(config, "name", "DeepSeek Web")
        self.model = model or getattr(config, "model", DEEPSEEK_WEB_MODELS[0])
        self.configured = bool(getattr(config, "configured", False))
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self._pow_solver = pow_solver
        self._node_path = node_path

    # ------------------------------------------------------------------ HTTP
    def _headers(self, pow_response: str | None = None) -> dict[str, str]:
        headers = dict(_BROWSER_HEADERS)
        token = (self.config.api_key or "").strip()
        if token:
            headers["authorization"] = f"Bearer {token}"
        if pow_response:
            headers["x-ds-pow-response"] = pow_response
        return headers

    def _client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(
            self.timeout_seconds,
            connect=min(20.0, self.timeout_seconds),
            read=self.timeout_seconds,
            write=min(30.0, self.timeout_seconds),
            pool=min(20.0, self.timeout_seconds),
        )
        return httpx.AsyncClient(
            timeout=timeout,
            transport=self.transport,
            follow_redirects=False,
        )

    @staticmethod
    def _json(response: Any) -> dict[str, Any]:
        try:
            payload = response.json()
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _biz(payload: dict[str, Any]) -> dict[str, Any]:
        data = payload.get("data")
        if not isinstance(data, dict):
            return {}
        biz = data.get("biz_data")
        return biz if isinstance(biz, dict) else {}

    # ------------------------------------------------------------- catalog/auth
    async def fetch_catalog(self) -> list[dict[str, Any]]:
        """Validate the token with a real authenticated request, then return models."""

        if not self.configured:
            raise ProviderFailure(
                self.id,
                "DeepSeek web token is not configured",
                retryable=False,
                kind="auth",
                auth_error=True,
            )
        async with self._client() as client:
            try:
                response = await client.get(
                    f"{DEEPSEEK_WEB_BASE}/users/current", headers=self._headers()
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                raise ProviderFailure(
                    self.id,
                    "DeepSeek web is unreachable or timed out",
                    retryable=True,
                    kind="network",
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderFailure(
                    self.id, "DeepSeek web request failed", retryable=True, kind="network"
                ) from exc
        payload = self._json(response)
        code = payload.get("code")
        if response.status_code != 200 or code not in (0, None):
            raise _status_failure(self.id, response.status_code, payload)
        return _catalog()

    async def probe(self, *, deep: bool = False) -> tuple[bool, str | None]:
        try:
            await self.fetch_catalog()
            return True, None
        except ProviderFailure as exc:
            return False, exc.message

    # ------------------------------------------------------------------- PoW
    async def _solve_pow(self, challenge: dict[str, Any]) -> str:
        if self._pow_solver is not None:
            solved = self._pow_solver(challenge)
            if asyncio.iscoroutine(solved):
                solved = await solved
            return str(solved)
        node = self._node_path or shutil.which("node")
        if not node:
            raise ProviderFailure(
                self.id,
                "Node.js is required for the DeepSeek proof-of-work solver",
                retryable=False,
                kind="pow_unavailable",
            )
        if not _POW_SCRIPT.exists():
            raise ProviderFailure(
                self.id,
                "DeepSeek proof-of-work helper is missing",
                retryable=False,
                kind="pow_unavailable",
            )
        process = await asyncio.create_subprocess_exec(
            node,
            "--no-warnings",
            str(_POW_SCRIPT),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        payload = json.dumps(challenge, ensure_ascii=True).encode("utf-8")
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(payload), timeout=min(60.0, self.timeout_seconds)
            )
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise ProviderFailure(
                self.id,
                "DeepSeek proof-of-work timed out",
                retryable=True,
                kind="timeout",
            ) from exc
        if process.returncode != 0 or not stdout.strip():
            # stderr is a local helper message, never a token or upstream body.
            raise ProviderFailure(
                self.id,
                "DeepSeek proof-of-work failed",
                retryable=True,
                kind="pow_failed",
            )
        return stdout.decode("ascii", "ignore").strip()

    # ------------------------------------------------------------------- chat
    async def _create_session(self, client: httpx.AsyncClient) -> str:
        response = await client.post(
            f"{DEEPSEEK_WEB_BASE}/chat_session/create",
            headers=self._headers(),
            json={"character_id": None},
        )
        payload = self._json(response)
        code = payload.get("code")
        if response.status_code != 200 or code not in (0, None):
            raise _status_failure(self.id, response.status_code, payload)
        session_id = self._biz(payload).get("chat_session", {})
        if isinstance(session_id, dict):
            session_id = session_id.get("id")
        if not isinstance(session_id, str) or not session_id:
            raise ProviderFailure(
                self.id,
                "DeepSeek web did not return a chat session",
                retryable=True,
                kind="invalid_response",
            )
        return session_id

    async def _pow_challenge(self, client: httpx.AsyncClient) -> dict[str, Any]:
        response = await client.post(
            f"{DEEPSEEK_WEB_BASE}/chat/create_pow_challenge",
            headers=self._headers(),
            json={"target_path": "/api/v0/chat/completion"},
        )
        payload = self._json(response)
        code = payload.get("code")
        if response.status_code != 200 or code not in (0, None):
            raise _status_failure(self.id, response.status_code, payload)
        challenge = self._biz(payload).get("challenge")
        if not isinstance(challenge, dict) or not challenge.get("challenge"):
            raise ProviderFailure(
                self.id,
                "DeepSeek web returned no proof-of-work challenge",
                retryable=True,
                kind="invalid_response",
            )
        return challenge

    async def stream_chat(self, messages: list[ChatMessage], **_: Any) -> AsyncIterator[str]:
        prompt = _compose_prompt(messages)
        if not prompt:
            raise ProviderFailure(
                self.id, "Prompt is empty", retryable=False, kind="bad_request"
            )
        thinking = self.model == "deepseek-reasoner"
        async with self._client() as client:
            session_id = await self._create_session(client)
            challenge = await self._pow_challenge(client)
            solution = await self._solve_pow(challenge)
            body = {
                "chat_session_id": session_id,
                "parent_message_id": None,
                "prompt": prompt,
                "ref_file_ids": [],
                "thinking_enabled": thinking,
                "search_enabled": False,
                "character_id": None,
                "device_id": "",
            }
            async with client.stream(
                "POST",
                f"{DEEPSEEK_WEB_BASE}/chat/completion",
                headers=self._headers(solution),
                json=body,
            ) as response:
                if response.status_code != 200:
                    raw = await response.aread()
                    payload: dict[str, Any] = {}
                    try:
                        parsed = json.loads(raw)
                        payload = parsed if isinstance(parsed, dict) else {}
                    except Exception:
                        payload = {}
                    raise _status_failure(self.id, response.status_code, payload)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    path = data.get("p")
                    value = data.get("v")
                    # Status/metadata frames carry non-content values; only
                    # the content path is response text.
                    if path == "response/status" and value == "FINISHED":
                        break
                    if path == "response/content":
                        if isinstance(value, str) and value:
                            if "Observation:" in value:
                                break
                            yield value
                        continue
                    if not isinstance(path, str) or not path.startswith("response/"):
                        # Some frames only stream a plain appended fragment.
                        if (
                            isinstance(value, str)
                            and value
                            and data.get("o") in {"APPEND", "SET"}
                        ):
                            yield value

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        model: str | None = None,
    ) -> CompletionResult:
        if tools:
            raise ProviderFailure(
                self.id,
                "DeepSeek web does not support tool calling",
                retryable=False,
                kind="unsupported_capability",
            )
        if response_format:
            raise ProviderFailure(
                self.id,
                "DeepSeek web does not support structured response formats",
                retryable=False,
                kind="unsupported_capability",
            )
        if model and model != self.model:
            self.model = model
        chunks: list[str] = []
        async for chunk in self.stream_chat(messages):
            chunks.append(chunk)
        text = "".join(chunks)
        if not text.strip():
            raise ProviderFailure(
                self.id,
                "DeepSeek web returned an empty response",
                retryable=True,
                kind="empty_content",
            )
        return CompletionResult(text=text, model=self.model, status_code=200)
