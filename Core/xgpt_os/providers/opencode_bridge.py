"""OpenCode Zen bridge: use the owner's local OpenCode login as a provider.

OpenCode's free-tier chat models are only served to the official OpenCode
client; a raw API call with an API key receives ``FreeUsageLimitError``.  This
adapter therefore reuses the *already authenticated* local ``opencode`` binary
as a transport.  It runs one isolated, non-interactive, read-only ``plan`` turn
in a temporary directory and parses the JSON event stream.

It is intentionally a fallback, not the primary path:

* every call pays the OpenCode startup cost (a few seconds);
* there is no token streaming;
* the prompt becomes a process argument, so only a local, trusted user can see
  it (same-device process listing).

The paid Console/Go path stays a normal OpenAI-compatible provider; this module
only covers free models that would otherwise be unreachable outside OpenCode.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

import httpx

from xgpt_os.config import ProviderConfig
from xgpt_os.providers.base import (
    ChatMessage,
    CompletionResult,
    ProviderFailure,
    StreamEvent,
)
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider

OPENCODE_BRIDGE_PROVIDER_ID = "opencode-bridge"
OPENCODE_ZEN_PROVIDER_ID = "opencode-zen"
ZEN_MODELS_URL = "https://opencode.ai/zen/v1/models"
MAX_PROMPT_CHARS = 24_000
MAX_TEXT_CHARS = 200_000

# One bridge turn at a time: each call starts an isolated OpenCode server, and
# several concurrent servers on a phone would exhaust memory and CPU.
_RUN_LOCK = threading.Lock()

# Used only when the public model list is unreachable.  These are the free text
# models measured on 2026-12-05; they are a seed, not a capability claim.  The
# live catalog replaces them as soon as it answers.
_FALLBACK_FREE = (
    "deepseek-v4.1-flash-free",
    "big-pickle",
    "mimo-v2.6-flash-free",
    "nemotron-3.5-lightning-free",
    "flint-40b-free",
    "hy4-flash-free",
)


def _price(value: Any) -> float | None:
    if isinstance(value, dict):
        value = value.get("price")
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _modalities(item: dict[str, Any], key: str) -> list[str]:
    values = item.get("modalities")
    if not isinstance(values, dict):
        return []
    raw = values.get(key)
    if not isinstance(raw, list):
        return []
    return [str(value) for value in raw if isinstance(value, str)][:8]


def normalize_zen_catalog(payload: Any) -> list[dict[str, Any]]:
    """Normalize OpenCode's model list into the gateway's metadata shape.

    Only free text chat models are returned: the bridge cannot bill a paid
    model and cannot run embeddings/decision/image models as chat.
    """

    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    result: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        if item.get("type") not in (None, "chat"):
            continue
        output = _modalities(item, "output")
        if output and "text" not in output:
            continue
        cost = item.get("cost") if isinstance(item.get("cost"), dict) else {}
        text_cost = cost.get("text") if isinstance(cost.get("text"), dict) else {}
        input_price = _price(text_cost.get("input"))
        output_price = _price(text_cost.get("output"))
        if input_price is None or output_price is None:
            continue
        if input_price != 0.0 or output_price != 0.0:
            continue
        limit = item.get("limit") if isinstance(item.get("limit"), dict) else {}
        # The bridge is a text-only transport: ``complete``/``stream_events``
        # cannot forward function schemas, response_format or reasoning_effort
        # to the nested OpenCode ``plan`` turn. Never advertise capabilities
        # that the transport discards, even when the upstream model supports
        # them: a false ``tools`` claim makes the router choose a route that
        # cannot execute XGPT tools at all.
        parameters: list[str] = []
        context = limit.get("context")
        output_limit = limit.get("output")
        result.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id)[:160],
                "description": str(item.get("description") or "")[:1_000],
                "context_length": int(context) if isinstance(context, (int, float)) else 0,
                "max_completion_tokens": (
                    int(output_limit) if isinstance(output_limit, (int, float)) else 0
                ),
                "input_modalities": _modalities(item, "input") or ["text"],
                "output_modalities": output or ["text"],
                "supported_parameters": parameters,
                "isFree": True,
                "pricing": {"prompt": "0", "completion": "0"},
                "mayTrainOnYourPrompts": item.get("family") == "big-pickle",
            }
        )
    return result


def _fallback_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": model_id,
            "name": model_id,
            "context_length": 128_000,
            "max_completion_tokens": 8_192,
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "supported_parameters": [],
            "isFree": True,
            "pricing": {"prompt": "0", "completion": "0"},
        }
        for model_id in _FALLBACK_FREE
    ]


def build_prompt(messages: list[ChatMessage]) -> str:
    """Flatten a chat into one bounded, explicit prompt.

    The bridge has no separate system channel, so system instructions are
    labelled and placed first.  Tool messages are shown as observations; a
    bridge turn never receives tool schemas and cannot call XGPT tools, so
    the catalog does not advertise ``tools`` or ``response_format`` either.
    """

    lines: list[str] = []
    system: list[str] = []
    for message in messages:
        content = (message.content or "").strip()
        if not content:
            continue
        role = (message.role or "user").strip().lower()
        if role == "system":
            system.append(content)
        elif role == "assistant":
            lines.append(f"Assistant: {content}")
        elif role == "tool":
            lines.append(f"Tool result: {content}")
        else:
            lines.append(f"User: {content}")
    head = ""
    if system:
        head = "System instructions (follow these):\n" + "\n\n".join(system) + "\n\n"
    body = "\n\n".join(lines)
    prompt = (head + body).strip()
    if not prompt:
        prompt = "Reply with a short greeting."
    if len(prompt) > MAX_PROMPT_CHARS:
        # Keep the system instructions and the most recent turns.
        keep = MAX_PROMPT_CHARS - len(head)
        prompt = head + body[-max(keep, 0) :]
    return prompt


#: Node/undici transport failures that the OpenCode CLI can print as if they
#: were assistant prose (``Retry due to: ECONNRESET attempt 1``).  They are
#: transport diagnostics, never an answer, so they must not reach the chat.
_TRANSPORT_MARKERS = (
    "econnreset",
    "econnrefused",
    "etimedout",
    "esockettimedout",
    "enotfound",
    "eai_again",
    "epipe",
    "socket hang up",
    "fetch failed",
    "retry due",
)

_TRANSPORT_HINTS = ("retry", "attempt", "undici", "fetch failed", "network")


def looks_like_transport_noise(line: str) -> bool:
    """True when one output line is a transport log, not assistant text."""

    lowered = (line or "").casefold()
    if not any(marker in lowered for marker in _TRANSPORT_MARKERS):
        return False
    if line.lstrip().startswith(("[", "{")):
        return True
    return any(hint in lowered for hint in _TRANSPORT_HINTS)


def _strip_transport_noise(text: str) -> str:
    if not text:
        return text
    lines = [line for line in text.splitlines() if not looks_like_transport_noise(line)]
    return "\n".join(lines).strip()


def extract_text(raw: str) -> str:
    """Read assistant text from ``opencode run --format json`` events.

    Transport retry lines (undici ``ECONNRESET`` etc.) are stripped: the CLI
    sometimes emits them inside a ``text`` part, and showing them as the answer
    confused the owner into thinking XGPT broke.
    """

    parts: list[str] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") != "text":
            continue
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        text = part.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return _strip_transport_noise("".join(parts))[:MAX_TEXT_CHARS]


def _classify_failure(output: str) -> tuple[str, bool, float | None]:
    lowered = (output or "").casefold()
    retry_after: float | None = None
    for marker in ("retryafterms", "retry_after_ms"):
        index = lowered.find(marker)
        if index >= 0:
            digits = ""
            for character in lowered[index + len(marker) :]:
                if character.isdigit():
                    digits += character
                elif digits:
                    break
            if digits:
                retry_after = max(1.0, int(digits) / 1000.0)
                break
    if "free usage limit" in lowered or "rate limit" in lowered or "429" in lowered:
        return "rate_limit", True, retry_after or 120.0
    if "not available in your country" in lowered or "unsupported_country" in lowered or "country_blocked" in lowered or "region_not_supported" in lowered:
        # A geo/region refusal cannot be fixed by retrying the same route.
        return "region_blocked", False, None
    if "access denied by security policy" in lowered or "security_policy" in lowered:
        # The provider's own policy firewall refused the request. It is not a
        # credential problem and retrying the same route cannot help; stop
        # immediately and report the real cause instead of spending retries.
        return "policy_blocked", False, None
    if any(marker in lowered for marker in _TRANSPORT_MARKERS):
        # A dropped socket is transient: retry soon instead of cooling the
        # route down for minutes as if the provider had refused us.
        return "transport", True, retry_after or 5.0
    if "not installed" in lowered or "not found" in lowered or "no such file" in lowered:
        return "bridge_unavailable", False, None
    if (
        "unauthorized" in lowered
        or "authentication" in lowered
        or "not logged in" in lowered
        or " 401" in lowered
    ):
        return "auth", False, None
    if "timed out" in lowered or "timeout" in lowered:
        return "timeout", True, None
    return "bridge_error", True, None


def _bridge_config_home() -> Path:
    """A minimal OpenCode config: no plugins, no project instructions."""

    root = Path(
        os.environ.get("XGPT_OPENCODE_BRIDGE_DIR")
        or (Path(tempfile.gettempdir()) / "xgpt-opencode-bridge")
    )
    config = root / "config" / "opencode"
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = config / "opencode.json"
    if not target.exists():
        target.write_text(
            '{"$schema": "https://opencode.ai/config.json"}\n', encoding="utf-8"
        )
        os.chmod(target, 0o600)
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


class OpenCodeBridgeProvider(OpenAICompatibleProvider):
    """OpenAI-compatible surface backed by the local OpenCode binary."""

    def __init__(
        self,
        config: ProviderConfig,
        timeout_seconds: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        model: str | None = None,
    ):
        super().__init__(
            config, timeout_seconds, transport, model=model
        )
        self.binary = shutil.which("opencode")
        # A key is never required: the local OpenCode login is the credential.
        self.configured = bool(self.binary) and config.enabled
        self.last_catalog_fallback = False

    def _catalog_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(
                min(self.timeout_seconds, 20.0),
                connect=min(15.0, self.timeout_seconds),
                read=min(20.0, self.timeout_seconds),
            ),
            transport=self.transport,
            follow_redirects=False,
            headers={
                "Accept": "application/json",
                "User-Agent": "XGPT-OS/0.4 (+local-first)",
            },
        )

    async def fetch_catalog(self) -> list[dict[str, Any]]:
        """Read the public Zen catalog; fall back to a measured seed list.

        The model list itself is public.  Falling back keeps the provider's
        routes available during a transient network failure instead of
        silently removing the only working free path.
        """

        try:
            async with self._catalog_client() as client:
                response = await client.get(ZEN_MODELS_URL)
                body = await response.aread()
            if response.status_code >= 400:
                raise ValueError("catalog status")
            payload = json.loads(body)
        except (httpx.HTTPError, ValueError, UnicodeDecodeError):
            self.last_catalog_fallback = True
            return _fallback_catalog()
        models = normalize_zen_catalog(payload)
        self.last_catalog_fallback = not models
        return models or _fallback_catalog()

    async def probe(self, model: str | None = None) -> tuple[bool, str | None]:
        target = model or self.model
        if not self.binary:
            return False, "opencode is not installed on PATH"
        try:
            catalog = await self.fetch_catalog()
        except ProviderFailure as exc:
            return False, exc.message
        if target not in {item.get("id") for item in catalog}:
            return False, "Configured model is not a free model in the Zen catalog"
        return True, None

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
        target = model or self.model
        if not self.binary:
            raise ProviderFailure(
                self.id,
                "opencode is not installed; install it or disable the bridge",
                retryable=False,
                kind="bridge_unavailable",
            )
        if not target:
            raise ProviderFailure(
                self.id, "No free model was chosen for the bridge", retryable=False
            )
        root = _bridge_config_home()
        env = dict(os.environ)
        env["XDG_CONFIG_HOME"] = str(root / "config")
        env.pop("OPENCODE_SESSION", None)
        argv = [
            self.binary,
            "run",
            "--standalone",
            "--archived",
            "--agent",
            "plan",
            "--format",
            "json",
            "--model",
            f"opencode/{target}",
            build_prompt(messages),
        ]
        timeout = min(max(float(self.timeout_seconds), 90.0), 300.0)

        def _run() -> subprocess.CompletedProcess[str]:
            with _RUN_LOCK:
                return subprocess.run(
                    argv,
                    cwd=str(root / "work"),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=timeout,
                    env=env,
                )

        try:
            completed = await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired as exc:
            raise ProviderFailure(
                self.id,
                "OpenCode bridge timed out while producing an answer",
                retryable=True,
                kind="timeout",
            ) from exc
        except OSError as exc:
            raise ProviderFailure(
                self.id,
                "OpenCode bridge could not start",
                retryable=False,
                kind="bridge_unavailable",
            ) from exc
        if completed.returncode != 0:
            kind, retryable, retry_after = _classify_failure(
                (completed.stdout or "") + "\n" + (completed.stderr or "")
            )
            raise ProviderFailure(
                self.id,
                {
                    "rate_limit": "OpenCode free usage limit reached; try again later",
                    "bridge_unavailable": "OpenCode bridge is not available",
                    "auth": "OpenCode is not signed in on this device",
                    "policy_blocked": "OpenCode provider denied access by its security policy",
                    "region_blocked": "OpenCode provider does not offer this model in your region",
                    "timeout": "OpenCode bridge timed out",
                    "transport": "The model connection dropped before answering; retrying shortly",
                }.get(kind, "OpenCode bridge returned an error"),
                retryable=retryable,
                kind=kind,
                auth_error=kind == "auth",
                retry_after=retry_after,
            )
        text = extract_text(completed.stdout or "")
        if not text:
            if any(
                marker in ((completed.stdout or "") + (completed.stderr or "")).casefold()
                for marker in _TRANSPORT_MARKERS
            ):
                raise ProviderFailure(
                    self.id,
                    "The model connection dropped before answering; retrying shortly",
                    retryable=True,
                    kind="transport",
                    retry_after=5.0,
                )
            raise ProviderFailure(
                self.id,
                "OpenCode bridge returned an empty response",
                retryable=True,
                kind="empty_content",
                empty_content=True,
            )
        return CompletionResult(
            text=text,
            finish_reason="stop",
            usage={},
            model=f"opencode/{target}",
            status_code=200,
        )

    async def stream_events(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        model: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Any:
        result = await self.complete(
            messages,
            tools=tools,
            response_format=response_format,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            model=model,
        )
        yield StreamEvent("delta", text=result.text)
        yield StreamEvent(
            "done",
            text=result.text,
            usage=result.usage,
            finish_reason=result.finish_reason,
            model=result.model,
        )
