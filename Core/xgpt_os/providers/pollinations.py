"""Pollinations public free tier adapter.

Pollinations exposes an OpenAI-compatible chat endpoint at
``https://text.pollinations.ai/v1/chat/completions`` but its public catalog
lives at ``https://text.pollinations.ai/models`` and returns a plain JSON
array (``name``/``description``/``aliases`` ...), not the OpenAI ``{data: []}``
shape.  Requesting ``/v1/models`` returns an unrelated text document, which
made the generic adapter mark the provider as DEGRADED even though chat worked.

This adapter keeps the chat transport untouched and normalizes the real
catalog endpoint.  The anonymous tier is keyless and free; no paid models are
advertised from it.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from xgpt_os.providers.base import ProviderFailure
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider

POLLINATIONS_PROVIDER_ID = "pollinations"


class PollinationsProvider(OpenAICompatibleProvider):
    """OpenAI-compatible chat with the Pollinations ``/models`` catalog."""

    async def fetch_catalog(self) -> list[dict[str, Any]]:
        if not self.configured:
            raise ProviderFailure(
                self.id, "Provider is not fully configured", retryable=False
            )
        url = f"{self.config.base_url.rstrip('/')}/models"
        try:
            async with self._client() as client:
                response = await client.get(url)
                body = await response.aread()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider catalog is unreachable or timed out",
                retryable=True,
                kind="network",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(
                self.id,
                "Provider catalog request failed",
                retryable=True,
                kind="network",
            ) from exc
        if response.status_code >= 400:
            raise ProviderFailure(
                self.id,
                f"Provider catalog returned HTTP {response.status_code}",
                retryable=response.status_code >= 500 or response.status_code == 429,
                kind="provider_error",
            )
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider catalog was not valid JSON",
                retryable=True,
                kind="invalid_json",
            ) from exc
        if not isinstance(payload, list) or not payload:
            raise ProviderFailure(
                self.id,
                "Provider did not return a verifiable model catalog",
                retryable=False,
                kind="invalid_catalog",
            )
        models: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            model_id = item.get("name")
            if not isinstance(model_id, str) or not model_id.strip():
                continue
            inputs = item.get("input_modalities")
            outputs = item.get("output_modalities")
            parameters: list[str] = []
            if item.get("tools"):
                parameters.append("tools")
            if item.get("reasoning"):
                parameters.append("reasoning")
            models.append(
                {
                    "id": model_id,
                    "name": model_id,
                    "description": str(item.get("description") or "")[:1_000],
                    "architecture": {
                        "input_modalities": (
                            [str(v) for v in inputs if isinstance(v, str)]
                            if isinstance(inputs, list)
                            else ["text"]
                        ),
                        "output_modalities": (
                            [str(v) for v in outputs if isinstance(v, str)]
                            if isinstance(outputs, list)
                            else ["text"]
                        ),
                    },
                    "supported_parameters": parameters,
                    "aliases": [
                        str(v)
                        for v in (item.get("aliases") or [])
                        if isinstance(v, str)
                    ],
                    # Anonymous public tier: keyless, no billing, no paid SKUs.
                    "isFree": True,
                    "pricing": {"prompt": "0", "completion": "0"},
                }
            )
        if not models:
            raise ProviderFailure(
                self.id,
                "Provider did not return a verifiable model catalog",
                retryable=False,
                kind="invalid_catalog",
            )
        return models
