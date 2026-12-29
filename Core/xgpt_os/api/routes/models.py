"""Provider/model catalog, credentials, routing verification and
gateway snapshot routes.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import Depends, HTTPException, Request

from xgpt_os.api.routes._router import router
from xgpt_os.config import Settings
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.policy import PolicyDenied
from xgpt_os.providers import templates, user_providers
from xgpt_os.providers.credentials import CredentialError
from xgpt_os.providers.user_providers import UserProviderError
from xgpt_os.schemas import (
    ModelVerifyRequest,
    ProviderCredentialRequest,
    ProviderSetupRequest,
)
from xgpt_os.security import require_session


@router.get("/models", dependencies=[Depends(require_session)])
async def list_models(request: Request) -> dict[str, Any]:
    router_state = request.app.state.unified_gateway.models
    rows = router_state.list_models()
    try:
        evidence = await asyncio.wait_for(_gateway_evidence(request), timeout=6.0)
    except Exception:
        evidence = {"gateway": {"status": "unknown", "latency_ms": None, "model_count": 0}, "gateway_live": None}
    gateway = evidence["gateway"]
    gateway_live = evidence["gateway_live"]
    gateway_entries = {
        str(item.get("provider")): item
        for item in ((gateway_live or {}).get("providers") or [])
        if isinstance(item, dict)
    }
    try:
        live_report = await asyncio.wait_for(
            router_state.live_models(deep=False, cache_seconds=45.0),
            timeout=4.0,
        )
    except Exception:
        live_report = {"providers": [], "models": [], "responsive_count": 0, "checked": 0, "cached": True}
    pings = {
        str(item.get("provider_id")): item
        for item in (live_report.get("providers") or [])
        if isinstance(item, dict)
    }
    responsive_providers = {
        str(item.get("provider_id"))
        for item in (live_report.get("models") or [])
        if isinstance(item, dict) and item.get("responsive")
    }
    configs = getattr(router_state, "configs", {})
    for row in rows:
        provider_id = str(row.get("id"))
        config = configs.get(provider_id)
        env_name = str(getattr(config, "api_key_env", "") or "")
        if provider_id == "local-gateway":
            status = str(gateway.get("status") or "unknown")
            ok = status == "ok"
            row["gateway_state"] = status
            row["provider_state"] = (
                "AVAILABLE" if ok else "DEGRADED" if status == "down" else "UNVERIFIED"
            )
            row["state"] = row["provider_state"]
            row["state_source"] = "local_gateway_health"
            if ok:
                live_count = (gateway_live or {}).get("live_free_count")
                suffix = (
                    f"؛ {live_count} مدل زنده از {gateway.get('model_count', 0)} مسیر"
                    if isinstance(gateway_live, dict)
                    else ""
                )
                row["failure_reason"] = None
                row["gateway_note"] = f"Gateway لوکال پاسخ می‌دهد{suffix}"
            else:
                row["failure_reason"] = "Gateway لوکال در دسترس نیست"
        elif env_name in _GATEWAY_ENV_PROVIDER:
            target = _GATEWAY_ENV_PROVIDER[env_name]
            if gateway_live is None:
                row["gateway_state"] = "unavailable"
                row["provider_state"] = "DEGRADED"
                row["state"] = "DEGRADED"
                row["state_source"] = "gateway_live_unavailable"
                row["failure_reason"] = (
                    "گزارش زندهٔ Gateway در دسترس نیست؛ وضعیت از کش/پروب مستقیم گزارش نمی‌شود."
                )
            else:
                entry = gateway_entries.get(target) or {}
                raw_state = str(entry.get("state") or "unknown")
                mapped = _provider_state_from_gateway_state(raw_state)
                row["gateway_state"] = raw_state
                row["provider_state"] = mapped
                row["state"] = mapped
                row["state_source"] = "gateway_live"
                reason = str(
                    entry.get("summary_fa")
                    or entry.get("action_fa")
                    or entry.get("label")
                    or ""
                )
                if mapped == "AVAILABLE":
                    row["failure_reason"] = None
                elif reason:
                    row["failure_reason"] = reason
                if entry.get("checked_at"):
                    row["last_checked_at"] = entry.get("checked_at")
        else:
            if provider_id in responsive_providers:
                row["state"] = "AVAILABLE"
            else:
                ping = pings.get(provider_id) or {}
                if ping.get("auth_error"):
                    row["state"] = "AUTH_FAILED"
                elif ping.get("http_status") == 429:
                    row["state"] = "COOLDOWN"
                elif ping and not ping.get("ok") and ping.get("http_status") is not None:
                    row["state"] = "DEGRADED"
            row["provider_state"] = row.get("state")
            row["state_source"] = "xgpt_live_probe"
    configured_rows = [row for row in rows if row.get("configured")]
    if not configured_rows:
        aggregate = "NOT_CONFIGURED"
    elif any(row.get("state") == "AVAILABLE" for row in configured_rows):
        aggregate = "AVAILABLE"
    elif any(
        row.get("state") in {"DEGRADED", "OPEN", "COOLDOWN", "AUTH_FAILED"}
        for row in configured_rows
    ):
        aggregate = "DEGRADED"
    else:
        aggregate = "UNVERIFIED"
    return {
        "state": aggregate,
        "models": rows,
        "catalog": router_state.list_catalog(),
        "usage": router_state.usage_snapshot(),
        "autoroute": router_state.autoroute_snapshot(),
        # Quota reality next to the catalog: a route the ledger has already
        # spent must not be presented as an available free model.
        "free_tier": router_state.free_tier_report(),
    }


@router.get("/model", dependencies=[Depends(require_session)])
async def model_command_report(
    request: Request, deep: bool = False, force: bool = False
) -> dict[str, Any]:
    """Live data behind the ``/model`` chat command.

    Only free models that answered a real ping and produced a usable response
    are returned in ``models``; paid and silent models are counted in
    ``excluded`` and never shown as usable.
    """

    # A short cache stops repeated Models-tab loads from consuming the
    # providers' per-minute free quota. `force` is an explicit fresh probe.
    report = await request.app.state.unified_gateway.models.live_models(
        deep=deep, cache_seconds=45.0, force=force
    )
    request.app.state.database.add_audit(
        "user",
        "model.command",
        "ALLOW",
        {
            "deep": deep,
            "force": force,
            "cached": bool(report.get("cached")),
            "checked": report.get("checked"),
            "responsive": report.get("responsive_count"),
        },
    )
    return report


@router.get("/gateway", dependencies=[Depends(require_session)])
def gateway_snapshot(request: Request) -> dict[str, Any]:
    return request.app.state.unified_gateway.models.snapshot()


def _classify_status(status: int, reason: str | None) -> tuple[str, str]:
    """Turn a raw provider result into an honest, user-facing state."""

    text = (reason or "").lower()
    if status == 200:
        return "ok", "پاسخ معتبر"
    if status in (401, 403):
        if "security policy" in text or "access denied" in text:
            return "edge_policy", "سیاست امنیتی شبکه/لبه"
        return "auth", "احراز هویت یا مجوز"
    if status == 429 or "credit" in text or "quota" in text or "rate" in text:
        return "quota", "اعتبار یا سهمیه"
    if status == 0:
        return "network", "اتصال یا DNS"
    if status >= 500:
        return "upstream", "خطای سرویسدهنده"
    return "provider_error", "خطای Provider"


_GATEWAY_ENV_PROVIDER = {
    "GROQ_API_KEY": "groq",
    "OPENROUTER_API_KEY": "openrouter",
    "OPENAI_API_KEY": "openai",
    "UNOROUTER_API_KEY": "unorouter",
    "KILO_API_KEY": "kilo",
    "DEEPSEEK_API_KEY": "deepseek",
    "GEMINI_API_KEY": "gemini",
    "ANTHROPIC_API_KEY": "anthropic",
}

_GATEWAY_STATE_KIND = {
    "live": "ok",
    "invalid": "auth",
    "no_credits": "quota",
    "rate_limited": "quota",
    "policy": "edge_policy",
    "network_error": "network",
    "upstream_error": "upstream",
    "empty": "unconfigured",
}

_GATEWAY_STATE_TO_PROVIDER_STATE = {
    "live": "AVAILABLE",
    "invalid": "AUTH_FAILED",
    "no_credits": "COOLDOWN",
    "rate_limited": "COOLDOWN",
    "policy": "AUTH_FAILED",
    "network_error": "DEGRADED",
    "upstream_error": "DEGRADED",
    "empty": "NOT_CONFIGURED",
    "unknown": "UNVERIFIED",
    "unavailable": "DEGRADED",
}


def _provider_state_from_gateway_state(state: str) -> str:
    """Translate the gateway's raw provider state to the router vocabulary.

    Both ``/models`` and ``/gateway/providers/status`` feed the same dashboard
    badges; translating in one place keeps them from disagreeing (for example
    showing a green direct-probe row while the gateway reports 401).
    """

    return _GATEWAY_STATE_TO_PROVIDER_STATE.get(state, "UNVERIFIED")


async def _gateway_evidence(request: Request) -> dict[str, Any]:
    """Fetch the local gateway health + provider matrix with a short cache.

    ``/models`` and ``/gateway/providers/status`` are loaded together on the
    Gateway tab; sharing one bounded snapshot avoids duplicate multi-second
    gateway calls while keeping the evidence fresh for a manual probe.
    """

    now = time.monotonic()
    cached = getattr(request.app.state, "_gateway_evidence_cache", None)
    if cached is not None and now - cached[0] < 15.0:
        return cached[1]
    master_key = os.getenv("LITELLM_MASTER_KEY", "")
    gateway: dict[str, Any] = {"status": "unknown", "latency_ms": None, "model_count": 0}
    gateway_live: dict[str, Any] | None = None
    if master_key:
        headers = {"Authorization": f"Bearer {master_key}"}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                started = datetime.now(UTC)
                live = await client.get("http://127.0.0.1:4000/health/liveliness")
                latency_ms = int(
                    (datetime.now(UTC) - started).total_seconds() * 1000
                )
                models = await client.get(
                    "http://127.0.0.1:4000/v1/models", headers=headers
                )
                gateway = {
                    "status": "ok" if live.status_code == 200 and models.status_code == 200 else "down",
                    "latency_ms": latency_ms,
                    "model_count": len(models.json().get("data", [])) if models.status_code == 200 else 0,
                }
        except Exception:
            gateway = {"status": "down", "latency_ms": None, "model_count": 0}
        if gateway.get("status") == "ok":
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    response = await client.get(
                        "http://127.0.0.1:4000/gateway/ui/live", headers=headers
                    )
                if response.status_code == 200 and isinstance(response.json(), dict):
                    gateway_live = response.json()
            except Exception:
                gateway_live = None
    evidence = {"gateway": gateway, "gateway_live": gateway_live}
    request.app.state._gateway_evidence_cache = (now, evidence)
    return evidence


@router.get("/gateway/providers/status", dependencies=[Depends(require_session)])
async def gateway_providers_status(request: Request) -> dict[str, Any]:
    """Combined, evidence-only status of the local gateway and all providers.

    Browser never talks to :4000 directly; this same-origin route owns the
    credential and reports only latency/status/classification, never a key.
    For providers served by the local LiteLLM gateway, the gateway's own live
    report is the single source of truth so a public ``/models`` endpoint can
    never turn an invalid token into a green row.
    """

    evidence = await _gateway_evidence(request)
    gateway = evidence["gateway"]
    gateway_live = evidence["gateway_live"]

    try:
        live_report = await asyncio.wait_for(
            request.app.state.unified_gateway.models.live_models(
                deep=False, cache_seconds=45.0
            ),
            timeout=4.0,
        )
    except Exception:
        live_report = {"providers": [], "responsive_count": 0, "checked": 0, "cached": True}
    pings = {
        str(item.get("provider_id")): item
        for item in (live_report.get("providers") or [])
        if isinstance(item, dict)
    }
    gateway_entries = {
        str(item.get("provider")): item
        for item in ((gateway_live or {}).get("providers") or [])
        if isinstance(item, dict)
    }
    configs = getattr(request.app.state.unified_gateway.models, "configs", {})
    rows: list[dict[str, Any]] = []
    for provider in request.app.state.unified_gateway.models.list_models():
        provider_id = str(provider.get("id"))
        row: dict[str, Any] = {
            "id": provider.get("id"),
            "name": provider.get("name"),
            "configured": bool(provider.get("configured")),
            "http_status": None,
            "latency_ms": None,
            "kind": "provider_error",
            "reason_fa": "",
            "state": provider.get("state"),
            "model_count": provider.get("model_count"),
            "source": "xgpt_probe",
        }
        config = configs.get(provider_id)
        env_name = str(getattr(config, "api_key_env", "") or "")
        if provider_id == "local-gateway":
            ok = gateway.get("status") == "ok"
            row.update(
                {
                    "http_status": 200 if ok else None,
                    "latency_ms": gateway.get("latency_ms"),
                    "kind": "ok" if ok else "network",
                    "reason_fa": (
                        f"Gateway لوکال پاسخ می‌دهد؛ {gateway_live.get('live_free_count', 0)} مدل زنده "
                        f"از {gateway.get('model_count', 0)} مسیر"
                        if ok and isinstance(gateway_live, dict)
                        else ("Gateway لوکال پاسخ می‌دهد" if ok else "Gateway لوکال در دسترس نیست")
                    ),
                    "state": gateway.get("status"),
                    "gateway_state": gateway.get("status"),
                    "provider_state": (
                        "AVAILABLE"
                        if gateway.get("status") == "ok"
                        else "DEGRADED"
                        if gateway.get("status") == "down"
                        else "UNVERIFIED"
                    ),
                    "source": "local_gateway_health",
                    "live_free_count": (gateway_live or {}).get("live_free_count"),
                }
            )
        elif env_name in _GATEWAY_ENV_PROVIDER:
            target = _GATEWAY_ENV_PROVIDER[env_name]
            if gateway_live is None:
                row.update(
                    {
                        "kind": "network",
                        "reason_fa": "گزارش زندهٔ Gateway در دسترس نیست؛ وضعیت از کش/پروب مستقیم گزارش نمی‌شود.",
                        "state": "unavailable",
                        "gateway_state": "unavailable",
                        "provider_state": "DEGRADED",
                        "source": "gateway_live_unavailable",
                    }
                )
            else:
                entry = gateway_entries.get(target, {})
                state = str(entry.get("state") or "unknown")
                reason = str(
                    entry.get("summary_fa") or entry.get("action_fa") or entry.get("label") or ""
                )
                http_status = entry.get("http")
                row.update(
                    {
                        "http_status": int(http_status) if http_status else None,
                        "latency_ms": entry.get("latency_ms"),
                        "kind": _GATEWAY_STATE_KIND.get(state, "provider_error"),
                        "reason_fa": reason,
                        "state": state,
                        "gateway_state": state,
                        "provider_state": _provider_state_from_gateway_state(state),
                        "token_valid": entry.get("token_valid"),
                        "discovered_models_count": entry.get("discovered_models_count"),
                        "discovered_free_models_count": entry.get(
                            "discovered_free_models_count"
                        ),
                        "live_models_count": entry.get("live_models_count"),
                        "checked_at": entry.get("checked_at"),
                        "gateway_provider": target,
                        "source": "gateway_live",
                    }
                )
        else:
            ping = pings.get(provider_id, {})
            status = int(ping.get("http_status") or 0)
            kind, reason = _classify_status(
                status, ping.get("reason") or provider.get("failure_reason")
            )
            provider_state = row.get("state")
            if provider_id in {
                str(item.get("provider_id"))
                for item in (live_report.get("models") or [])
                if isinstance(item, dict) and item.get("responsive")
            }:
                provider_state = "AVAILABLE"
            elif kind in {"auth", "edge_policy"}:
                provider_state = "AUTH_FAILED"
            elif kind == "quota":
                provider_state = "COOLDOWN"
            elif kind in {"network", "upstream", "provider_error"} and status:
                provider_state = "DEGRADED"
            if kind == "ok" and provider_state in {"DEGRADED", "AUTH_FAILED", "COOLDOWN"}:
                # The catalog ping answered 200, but the model-level probe did
                # not confirm a usable response; never show a green "valid
                # answer" chip for a provider the rest of the UI marks failed.
                kind = (
                    "auth"
                    if provider_state == "AUTH_FAILED"
                    else "quota"
                    if provider_state == "COOLDOWN"
                    else "upstream"
                )
                reason = "کاتالوگ پاسخ داد اما پاسخ مدل تأیید نشد"
            elif kind == "ok" and provider_state == "UNVERIFIED":
                reason = "کاتالوگ پاسخ می‌دهد؛ پاسخ مدل هنوز تأیید نشده"
            row.update(
                {
                    "http_status": status or None,
                    "latency_ms": ping.get("latency_ms"),
                    "kind": kind,
                    "reason_fa": reason,
                    "provider_state": provider_state,
                }
            )
        rows.append(row)
    rows.sort(key=lambda row: (row["kind"] != "ok", row.get("latency_ms") or 10**9))
    if isinstance(gateway_live, dict):
        gateway_providers = [
            item
            for item in (gateway_live.get("providers") or [])
            if isinstance(item, dict)
        ]
        responsive_count = int(gateway_live.get("live_free_count") or 0)
        checked_count = sum(
            int(item.get("tested_models_count") or 0) for item in gateway_providers
        )
    else:
        responsive_count = int(live_report.get("responsive_count", 0))
        checked_count = int(live_report.get("checked", 0))
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "gateway": gateway,
        "providers": rows,
        "responsive_count": responsive_count,
        "checked_count": checked_count,
        "cached": bool(live_report.get("cached")),
        "gateway_live_checked_at": (gateway_live or {}).get("checked_at"),
        "single_source": "gateway_live" if isinstance(gateway_live, dict) else "xgpt_direct",
    }


@router.post("/models/refresh", dependencies=[Depends(require_session)])
async def refresh_model_catalog(request: Request) -> dict[str, Any]:
    summary = await request.app.state.unified_gateway.models.refresh_catalog()
    request.app.state.database.add_audit(
        "user",
        "model.catalog.refresh",
        "ALLOW",
        {"providers": sorted(summary)},
    )
    return {"refreshed": summary, **request.app.state.unified_gateway.models.snapshot()}


@router.post("/models/verify", dependencies=[Depends(require_session)])
async def verify_model_route(body: ModelVerifyRequest, request: Request) -> dict[str, Any]:
    result = await request.app.state.unified_gateway.models.verify_route(
        body.route_key, deep=body.deep, probe_suite=body.probe_suite
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Model route is not configured")
    request.app.state.database.add_audit(
        "user",
        "model.verify",
        result["state"],
        {"route_key": body.route_key, "deep": body.deep, "probe_suite": body.probe_suite},
    )
    return result


@router.post("/models/credentials", dependencies=[Depends(require_session)])
def save_model_credential(
    body: ProviderCredentialRequest, request: Request
) -> dict[str, Any]:
    """Store a user-supplied key without ever echoing it to the client."""

    settings: Settings = request.app.state.settings
    config = next(
        (item for item in settings.provider_configs if item.id == body.provider_id), None
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    if not config.api_key_env:
        raise HTTPException(status_code=400, detail="Provider has no credential variable")
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "provider.credential.save",
            {"provider_id": config.id, "api_key": body.api_key},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CredentialError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    request.app.state.unified_gateway.models.invalidate_live_cache()
    return {
        "provider_id": config.id,
        "credential_configured": bool(config.api_key),
        "providers": request.app.state.unified_gateway.models.list_models(),
    }


@router.delete("/models/credentials/{provider_id}", dependencies=[Depends(require_session)])
def delete_model_credential(provider_id: str, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    config = next(
        (item for item in settings.provider_configs if item.id == provider_id), None
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    if not config.api_key_env:
        raise HTTPException(status_code=400, detail="Provider has no credential variable")
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "provider.credential.delete", {"provider_id": config.id}
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CredentialError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    request.app.state.unified_gateway.models.invalidate_live_cache()
    return {
        "provider_id": config.id,
        "credential_configured": bool(config.api_key),
        "providers": request.app.state.unified_gateway.models.list_models(),
    }


@router.get("/models/templates", dependencies=[Depends(require_session)])
def list_model_templates(request: Request) -> dict[str, Any]:
    """Curated, safe presets; only variable names, never secret values."""

    settings: Settings = request.app.state.settings
    router_state = request.app.state.unified_gateway.models
    configured_envs = {
        config.api_key_env for config in router_state.configs.values() if config.api_key
    }
    setup_ids = set(user_providers.load_ids(settings.data_dir))
    rows = []
    for template in templates.public_templates():
        row = dict(template)
        row["key_configured"] = template["env_var"] in configured_envs
        row["user_setup"] = template["id"] in setup_ids
        rows.append(row)
    return {"templates": rows}


@router.post("/models/providers", dependencies=[Depends(require_session)])
def setup_model_provider(body: ProviderSetupRequest, request: Request) -> dict[str, Any]:
    """Register a curated provider from the dashboard and store its key safely."""

    router_state: Any = request.app.state.unified_gateway.models
    source = templates.get_template(body.template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(body.template_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user(
            "provider.setup",
            {"template_id": body.template_id, "api_key": body.api_key},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (CredentialError, UserProviderError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    same_env = bool(source.env_var) and any(
        item.api_key_env == source.env_var and item.id != config.id
        for item in router_state.configs.values()
    )
    if config.id not in router_state.configs and not same_env:
        router_state.add_provider(config)
    request.app.state.database.add_audit(
        "user",
        "model.provider.setup",
        "ALLOW",
        {"template_id": source.id, "provider_id": config.id},
    )
    return {
        "template_id": source.id,
        "provider_id": config.id,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.delete("/models/providers/{template_id}", dependencies=[Depends(require_session)])
def remove_model_provider(template_id: str, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    router_state: Any = request.app.state.unified_gateway.models
    source = templates.get_template(template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(template_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    gateway: UnifiedGateway = request.app.state.unified_gateway
    try:
        gateway.execute_user("provider.remove", {"template_id": template_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (CredentialError, UserProviderError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if config.id not in {item.id for item in settings.provider_configs}:
        router_state.remove_provider(config.id)
    request.app.state.database.add_audit(
        "user",
        "model.provider.remove",
        "ALLOW",
        {"template_id": source.id, "provider_id": config.id},
    )
    return {
        "template_id": source.id,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.post("/models/providers/{template_id}/check", dependencies=[Depends(require_session)])
async def check_model_provider(template_id: str, request: Request) -> dict[str, Any]:
    """Run a real, bounded catalog request to validate a stored key."""

    router_state: Any = request.app.state.unified_gateway.models
    source = templates.get_template(template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(template_id)
    provider_id = config.id if config else None
    if provider_id and provider_id in router_state.configs:
        check = await router_state.check_provider(provider_id)
    else:
        check = {
            "provider_id": provider_id,
            "configured": False,
            "credential_configured": False,
            "valid": False,
            "http_status": None,
            "latency_ms": None,
            "reason": "کلیدی برای این ارائهدهنده ذخیره نشده است",
            "model_count": 0,
        }
    router_state.invalidate_live_cache()
    request.app.state.database.add_audit(
        "user",
        "model.provider.check",
        "ALLOW",
        {"template_id": source.id, "valid": bool(check and check.get("valid"))},
    )
    return {
        "template_id": source.id,
        "check": check,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.post("/models/{provider_id}/verify", dependencies=[Depends(require_session)])
async def verify_model_provider(provider_id: str, request: Request) -> dict[str, Any]:
    result = await request.app.state.unified_gateway.models.verify(provider_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    request.app.state.unified_gateway.models.invalidate_live_cache()
    request.app.state.database.add_audit(
        "user", "model.verify", result["state"], {"provider_id": provider_id}
    )
    return result
