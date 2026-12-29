"""Health, runtime, environment, system, engineering, self-check,
dashboard, terminal-intel, tools, diagnostics and repair routes.
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, HTTPException, Request

from xgpt_os import __version__
from xgpt_os.api.routes._router import router
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.gateway_integrity import gateway_integrity
from xgpt_os.core.project import with_live_dna
from xgpt_os.core.tools import tool_registry
from xgpt_os.database import Database
from xgpt_os.device.pty_sessions import MAX_SESSIONS as PTY_MAX_SESSIONS
from xgpt_os.device.terminal_intel import PROFILES
from xgpt_os.runtime import (
    SERVICE_NAME,
    RuntimeInfo,
    detect_runtime,
    schedule_service_action,
    service_action_report,
)
from xgpt_os.security import require_session


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    service = request.app.state.runtime_service
    started_at = getattr(request.app.state, "started_at", time.monotonic())
    started_wall = getattr(request.app.state, "process_started_at", time.time())
    return {
        "service": "xgpt-os",
        "version": __version__,
        # Build identity lets the CLI prove whether a running process loaded
        # the current commit instead of trusting version strings or PID files.
        "commit": os.getenv("XGPT_BUILD_COMMIT", "unknown"),
        "status": "ok" if database.health() else "degraded",
        "bind": settings.host,
        "port": settings.port,
        # Runtime identity lets the CLI and the dashboard detect the exact
        # process instead of guessing from a PID file.
        "pid": getattr(request.app.state, "process_pid", os.getpid()),
        "uptime_seconds": round(time.monotonic() - started_at, 2),
        "started_at": datetime.fromtimestamp(started_wall, UTC).isoformat(),
        "mode": getattr(request.app.state, "runtime_mode", "foreground"),
        "supervisor": {
            "manager": service.manager,
            "name": service.name,
            "state": service.state,
        },
    }


def _runtime_snapshot(request: Request) -> RuntimeInfo:
    """Reconcile this process's self-report with supervisor/PID/port state."""

    settings = request.app.state.settings
    database: Database = request.app.state.database
    service = request.app.state.runtime_service
    health_payload = {
        "service": "xgpt-os",
        "version": __version__,
        "commit": os.getenv("XGPT_BUILD_COMMIT", "unknown"),
        "status": "ok" if database.health() else "degraded",
        "pid": getattr(request.app.state, "process_pid", os.getpid()),
        "uptime_seconds": round(
            time.monotonic() - getattr(request.app.state, "started_at", time.monotonic()), 2
        ),
    }
    # Health/supervisor identity is authoritative here, so a dead/recycled PID
    # artifact can be removed instead of being reported as a permanent warning.
    return detect_runtime(
        settings, health=health_payload, service=service, clean_stale_pid_file=True
    )


@router.get("/runtime", dependencies=[Depends(require_session)])
def runtime_detail(request: Request) -> dict[str, Any]:
    return _runtime_snapshot(request).as_dict()


@router.get("/runtime/supervisor", dependencies=[Depends(require_session)])
def runtime_supervisor(request: Request) -> dict[str, Any]:
    """Read-only first-launch/readiness checks and canonical workspace proof."""

    supervisor = request.app.state.runtime_supervisor
    return supervisor.snapshot()


@router.post("/runtime/start", dependencies=[Depends(require_session)])
def runtime_start(request: Request) -> dict[str, Any]:
    """Professional app-controlled start: asks the supervisor to bring XGPT up.

    The answer is the supervisor's own outcome, never a constant: a failing
    ``sv up`` must not reach the owner as "started".
    """
    report = service_action_report("up", name=SERVICE_NAME)
    status = "started" if report.ok else "failed"
    # Every lifecycle action is attributable: an outage with no audit row is
    # an outage nobody can explain (2026-12-14: 28 minutes of silent down).
    request.app.state.database.add_audit(
        "user",
        "system.runtime.start",
        "ALLOW" if report.ok else "DENY",
        {"status": status, "detail": report.detail},
    )
    return {"status": status, "detail": report.detail}


@router.post("/runtime/stop", dependencies=[Depends(require_session)])
def runtime_stop(request: Request) -> dict[str, Any]:
    """Professional app-controlled stop: asks the supervisor to take XGPT down."""
    report = service_action_report("down", name=SERVICE_NAME)
    status = "stopped" if report.ok else "failed"
    request.app.state.database.add_audit(
        "user",
        "system.runtime.stop",
        "ALLOW" if report.ok else "DENY",
        {"status": status, "detail": report.detail},
    )
    return {"status": status, "detail": report.detail}


@router.post("/runtime/restart", dependencies=[Depends(require_session)])
def runtime_restart(request: Request) -> dict[str, Any]:
    """Restart the runtime without stranding the page that asked for it.

    ``sv restart`` kills this process, so no inline answer can be truthful: the
    status is "restarting" (accepted and queued) and the client confirms with a
    health probe, exactly like the capsule does. A refused queue reports
    "failed" with the supervisor's reason.
    """

    scheduled = schedule_service_action("restart", name=SERVICE_NAME)
    status = "restarting" if scheduled.scheduled else "failed"
    request.app.state.database.add_audit(
        "user",
        "system.runtime.restart",
        "ALLOW" if scheduled.scheduled else "DENY",
        {"status": status, "detail": scheduled.detail},
    )
    return {
        "status": status,
        "detail": scheduled.detail,
    }


@router.get("/environment", dependencies=[Depends(require_session)])
def environment_detail(request: Request) -> dict[str, Any]:
    """Live host/shell/Linux environment plus the real runtime state.

    Read-only: installing a distribution is the approval-gated
    ``environment.install`` typed action, never this GET.
    """

    manager = getattr(request.app.state, "environment", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="environment manager unavailable")
    return {
        "environment": manager.status(),
        "runtime": _runtime_snapshot(request).as_dict(),
    }


@router.get("/ui-audit", dependencies=[Depends(require_session)])
def ui_audit_detail(request: Request) -> dict[str, Any]:
    """Measured design/tooling audit of the single dashboard.

    Read-only evidence for the assistant and the «استودیو» view: it never edits
    files or installs anything.
    """

    audit = getattr(request.app.state, "ui_audit", None)
    if audit is None:
        raise HTTPException(status_code=503, detail="ui audit unavailable")
    return audit.snapshot()


@router.get("/opencode", dependencies=[Depends(require_session)])
def opencode_server_status(request: Request, fresh: bool = False) -> dict[str, Any]:
    return request.app.state.opencode_status.snapshot(fresh=fresh)


@router.get("/system", dependencies=[Depends(require_session)])
def system_status(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    runtime = _runtime_snapshot(request)
    gateway = request.app.state.unified_gateway
    active_tasks = len(getattr(request.app.state.unified_gateway.missions, "_tasks", {}))
    preview_allowed = (
        settings.environment == "development" and settings.allow_preview_origin
    )
    return {
        "service": "XGPT OS",
        "version": __version__,
        "runtime": runtime.as_dict(),
        # This handler is answering the request, so the API is serving; the
        # origin policy is read from the live settings instead of a literal.
        "api": {
            "state": "SERVING",
            "origin_policy": "preview_allowed" if preview_allowed else "strict",
            "remote_binding": settings.host not in {"127.0.0.1", "localhost", "::1"},
        },
        "database": {"state": "AVAILABLE" if database.health() else "ERROR"},
        "model_router": {"state": request.app.state.unified_gateway.models.aggregate_state()},
        "policy": {
            "state": "ACTIVE" if gateway.execution.actions else "NO_ACTIONS_REGISTERED",
            "authority": "Core policy engine",
            "unknown_operations": "DENY",
            "registered_actions": len(gateway.execution.actions),
        },
        "execution_gateway": {
            "state": "NO_ACTIONS_REGISTERED" if not gateway.execution.actions else "ACTIVE",
            "registered_actions": sorted(gateway.execution.actions),
            "shell_exec": {
                "enabled": settings.enable_shell_exec,
                "workspace": str(request.app.state.shell_service.workspace_path()),
            },
            "terminal": {
                "enabled": settings.enable_terminal_sessions,
                "max_sessions": PTY_MAX_SESSIONS,
                "active": len(
                    [
                        item
                        for item in request.app.state.shell_service.sessions.list()
                        if item["alive"]
                    ]
                ),
            },
        },
        # Scope is only the in-process mission task registry: this is not an
        # external supervisor, and the state is derived from the live tasks.
        "supervisor": {
            "state": "RUNNING" if active_tasks else "IDLE",
            "scope": "in-process mission task lifecycle",
            "owner": "MissionManager in the current Uvicorn process",
            "external_supervisor": "not configured",
            "active_tasks": active_tasks,
        },
        "memory": {"saved_items": database.memory_count()},
        "opencode": request.app.state.opencode_status.snapshot(),
        "uptime_seconds": round(time.monotonic() - request.app.state.started_at, 2),
    }


@router.get("/project", dependencies=[Depends(require_session)])
def project_dna(request: Request) -> dict[str, Any]:
    state = request.app.state
    settings = state.settings
    workspace = str(settings.workspace_dir)
    capabilities = state.capability_registry.describe_all()
    capability_states: dict[str, int] = {}
    for item in capabilities:
        status = str(item.get("availability") or item.get("state") or "UNKNOWN")
        capability_states[status] = capability_states.get(status, 0) + 1
    live = {
        "version": __version__,
        "runtime_mode": str(getattr(state, "runtime_mode", "UNKNOWN")),
        "data_root": str(settings.data_dir),
        "workspace": {"path": workspace},
        "database": {
            "path": str(state.database.path),
            "healthy": bool(state.database.health()),
        },
        "capabilities": {
            "registered": len(capabilities),
            "by_state": capability_states,
        },
    }
    return {
        **with_live_dna(live),
        "product_stage": "foundation",
        "verified_runtime": system_status(request),
    }


# ---------------------------------------------------- agent team & repo intel
@router.get("/agents/team", dependencies=[Depends(require_session)])
def agents_team(request: Request) -> dict[str, Any]:
    """Read-only coordination snapshot of the ten-role engineering team."""

    return request.app.state.agent_team.snapshot()


@router.get("/agents/team/plan", dependencies=[Depends(require_session)])
def agents_team_plan(request: Request, text: str = "") -> dict[str, Any]:
    """Preview role assignment for one orchestrator plan (executes nothing)."""

    cleaned = text.strip()[:2000]
    if not cleaned:
        raise HTTPException(status_code=400, detail="متن درخواست خالی است")
    plan = request.app.state.orchestrator.plan(cleaned)
    return request.app.state.agent_team.coordinate(plan, persist=False, extra_text=cleaned)


@router.get("/repository/intel", dependencies=[Depends(require_session)])
def repository_intel(request: Request) -> dict[str, Any]:
    """Read-only file classification + quarantine manifest (never deletes)."""

    return request.app.state.repo_intel.snapshot()


# ---------------------------------------------------- self engineering
@router.get("/engineering", dependencies=[Depends(require_session)])
def engineering_snapshot(request: Request, refresh: bool = False) -> dict[str, Any]:
    """Read-only self-knowledge, criticism, innovation and improvement plans."""

    engine = request.app.state.self_engineering
    return engine.snapshot(refresh=refresh)


@router.get("/engineering/answer", dependencies=[Depends(require_session)])
def engineering_answer(request: Request, q: str = "") -> dict[str, Any]:
    """Answer an engineering question from live evidence; executes nothing."""

    engine = request.app.state.self_engineering
    return engine.answer(q[:500])


# --------------------------------------------------------------- terminal
@router.get("/terminal", dependencies=[Depends(require_session)])
def terminal_audit(request: Request) -> dict[str, Any]:
    terminal = request.app.state.terminal
    return {"audit": terminal.audit(), "profiles": terminal.list_profiles()}


@router.get("/terminal/profiles/{profile_id}", dependencies=[Depends(require_session)])
def terminal_profile(profile_id: str, request: Request) -> dict[str, Any]:
    if profile_id not in PROFILES:
        raise HTTPException(status_code=404, detail="Unknown terminal profile")
    return {"profile": request.app.state.terminal.preview(profile_id)}


# -------------------------------------------------------------------- tools
@router.get("/tools", dependencies=[Depends(require_session)])
def list_tools(request: Request) -> dict[str, Any]:
    gateway: UnifiedGateway = request.app.state.unified_gateway
    # tool_registry documents an ExecutionGateway, so use the escape hatch.
    tools = tool_registry(gateway.execution)
    return {"tools": tools, "count": len(tools)}


# -------------------------------------------------------------- diagnostics
@router.get("/diagnostics", dependencies=[Depends(require_session)])
def diagnostics(request: Request) -> dict[str, Any]:
    return request.app.state.diagnostics.run()


@router.get("/selfcheck", dependencies=[Depends(require_session)])
def selfcheck(request: Request, fresh: bool = False) -> dict[str, Any]:
    """Evidence-based audit with root causes and safe remediation paths."""

    return request.app.state.self_audit.report(fresh=fresh)


@router.post("/selfcheck/heal", dependencies=[Depends(require_session)])
async def selfcheck_heal(request: Request) -> dict[str, Any]:
    """Apply only allowlisted, low-risk repairs for auto-fixable findings."""

    return await request.app.state.self_audit.heal()


@router.get("/dashboard/health", dependencies=[Depends(require_session)])
def dashboard_health(request: Request) -> dict[str, Any]:
    """Live per-section dashboard health built from read-only probes."""

    return request.app.state.dashboard_health.check()


@router.post("/dashboard/health/heal", dependencies=[Depends(require_session)])
async def dashboard_health_heal(request: Request) -> dict[str, Any]:
    """Repair failing dashboard sections through the existing allowlist only."""

    return await request.app.state.dashboard_health.heal()


@router.get("/dashboard/health/fixes", dependencies=[Depends(require_session)])
def dashboard_health_fixes(request: Request) -> dict[str, Any]:
    """Ranked repair candidates: severity first, then risk, then cost.

    Read-only — it proposes, it never repairs.  Only ids present in
    ``diagnostics.REPAIRS`` can appear.
    """

    return {"candidates": request.app.state.dashboard_health.fix_candidates()}


@router.get("/dashboard/health/tick", dependencies=[Depends(require_session)])
def dashboard_health_tick(request: Request) -> dict[str, Any]:
    """The last periodic (or manual) read-only guardian snapshot."""

    agent = request.app.state.dashboard_health
    return {"last": agent.last_tick(), "current": agent.health_tick()}


@router.post(
    "/diagnostics/{repair_id}/repair", dependencies=[Depends(require_session)]
)
async def run_repair(repair_id: str, request: Request) -> dict[str, Any]:
    try:
        result = await request.app.state.diagnostics.repair(repair_id)
    except ValueError as invalid:
        raise HTTPException(status_code=404, detail=str(invalid)) from invalid
    return {"status": "executed", **result}


# ------------------------------------------------ evidence-bound self-healing
@router.get("/healing/plan", dependencies=[Depends(require_session)])
def healing_plan(request: Request, fresh: bool = False) -> dict[str, Any]:
    """Read-only healing plan with authority levels and live evidence."""

    coordinator = getattr(request.app.state, "healing", None)
    if coordinator is None:
        raise HTTPException(status_code=503, detail="healing coordinator unavailable")
    return coordinator.plan(fresh=fresh)


@router.post("/healing/apply-safe", dependencies=[Depends(require_session)])
async def healing_apply_safe(request: Request) -> dict[str, Any]:
    """Apply only allowlisted diagnostics repairs, then re-verify evidence."""

    coordinator = getattr(request.app.state, "healing", None)
    if coordinator is None:
        raise HTTPException(status_code=503, detail="healing coordinator unavailable")
    result = await coordinator.apply_safe(actor="user")
    # The coordinator records its own before/after audit row only when it
    # actually attempted a repair; a no-op attempt is visible in the response.
    return result


@router.get("/gateway/integrity", dependencies=[Depends(require_session)])
def gateway_integrity_detail(request: Request) -> dict[str, Any]:
    """Single-gateway / single-ModelRouter integrity verdict (read-only)."""

    return gateway_integrity(request.app.state)
