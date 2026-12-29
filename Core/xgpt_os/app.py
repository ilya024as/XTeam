from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from xgpt_os import __version__
from xgpt_os.api.correlation import CorrelationIdMiddleware
from xgpt_os.api.idempotency import IdempotencyMiddleware
from xgpt_os.api.routes import router
from xgpt_os.config import Settings
from xgpt_os.core.agent_team import AgentTeam
from xgpt_os.core.autopilot import Autopilot
from xgpt_os.core.build_center import BuildCenter
from xgpt_os.core.dashboard_health import DashboardHealthAgent, consume_events
from xgpt_os.core.diagnostics import SystemDiagnostics
from xgpt_os.core.events import EventBus
from xgpt_os.core.gateway import UnifiedGateway
from xgpt_os.core.healing import SelfHealingCoordinator
from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.knowledge import KnowledgeGraph
from xgpt_os.core.memory import MemoryManager
from xgpt_os.core.missions import MissionManager
from xgpt_os.core.orchestrator import UnifiedOrchestrator
from xgpt_os.core.policy import ApprovalManager, ExecutionGateway, PolicyEngine
from xgpt_os.core.repo_intel import RepositoryIntelligence
from xgpt_os.core.self_audit import SelfAudit
from xgpt_os.core.self_engineering import SelfEngineeringEngine
from xgpt_os.core.tools import RepositoryReader, WorkspaceTools
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.shell import ShellService
from xgpt_os.device.terminal_intel import TerminalIntelligence
from xgpt_os.device.termux import TermuxAPIAdapter
from xgpt_os.opencode import OpenCodeStatus
from xgpt_os.providers.credentials import load_into_environ
from xgpt_os.providers.router import ModelRouter
from xgpt_os.runtime import (
    ServiceInfo,
    consume_watchdog_revive,
    detect_service,
    runtime_mode_for_self,
)
from xgpt_os.security import (
    BrowserSecurityMiddleware,
    InMemoryRateLimitMiddleware,
    PairingService,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)

logger = logging.getLogger("xgpt")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PROJECT_ROOT.parent
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

# A schema error used to reach the owner as FastAPI's raw English 422 body. The
# dashboard renders `detail` verbatim, so one handler turns every validation
# failure into one Persian sentence that names the field. Wire identifiers
# (`pairing_code`, `token`, …) stay as they are in the API contract.
_VALIDATION_FIELDS = {
    "pairing_code": "کد جفت‌سازی",
    "token": "توکن",
    "message": "متن پیام",
    "text": "متن",
    "name": "نام",
    "id": "شناسه",
    "code": "کد",
    "reason": "دلیل",
    "session_id": "شناسهٔ نشست",
    "mission_id": "شناسهٔ مأموریت",
    "conversation_id": "شناسهٔ گفتگو",
    "action": "کنش",
    "ack": "تأیید",
}
_VALIDATION_REASONS = {
    "missing": "الزامی است",
    "string_type": "باید متن باشد",
    "int_type": "باید عدد صحیح باشد",
    "int_parsing": "باید عدد صحیح باشد",
    "float_type": "باید عدد باشد",
    "float_parsing": "باید عدد باشد",
    "bool_type": "باید درست یا نادرست باشد",
    "bool_parsing": "باید درست یا نادرست باشد",
    "list_type": "باید فهرست باشد",
    "dict_type": "باید شیء باشد",
    "json_invalid": "بدنهٔ JSON معتبر نیست",
    "string_too_short": "کوتاه‌تر از حد مجاز است",
    "string_too_long": "بلندتر از حد مجاز است",
    "greater_than": "کمتر از حد مجاز است",
    "greater_than_equal": "کمتر از حد مجاز است",
    "less_than": "بیشتر از حد مجاز است",
    "less_than_equal": "بیشتر از حد مجاز است",
    "literal_error": "یکی از مقادیر مجاز نیست",
    "enum": "یکی از مقادیر مجاز نیست",
    "uuid_parsing": "شناسهٔ معتبر نیست",
    "value_error": "مقدار نامعتبر است",
}


def persian_validation_detail(errors: list[dict[str, Any]]) -> str:
    """Turn structured validation errors into one honest Persian sentence."""

    parts: list[str] = []
    for error in errors[:4]:
        location = [
            str(part)
            for part in error.get("loc") or ()
            if part not in {"body", "query", "path", "header", "cookie"}
        ]
        field = location[-1] if location else ""
        label = _VALIDATION_FIELDS.get(field, field)
        reason = _VALIDATION_REASONS.get(str(error.get("type") or ""), "")
        if not reason:
            reason = "مقدار نامعتبر است"
        parts.append(f"{label}: {reason}" if label else reason)
    if not parts:
        return "درخواست نامعتبر است."
    return "درخواست نامعتبر است — " + "؛ ".join(parts) + "."



async def probe_bridge_health(model_router: Any) -> bool:
    """One bounded, real inference turn so the model tab can show live state.

    The OpenCode bridge needs no stored key: it reuses the owner's local
    authenticated CLI. A successful turn is the only honest evidence for a
    "زنده" badge, so this probe records a real GatewayResult or nothing.
    """
    from xgpt_os.providers.base import ChatMessage
    from xgpt_os.providers.router import GatewayRequest

    try:
        await asyncio.wait_for(
            model_router.run(
                GatewayRequest(
                    messages=[ChatMessage("user", "ping")],
                    stream=False,
                    max_attempts=1,
                    allow_fallback=False,
                    max_tokens=8,
                )
            ),
            timeout=90.0,
        )
        return True
    except Exception:
        return False


def create_app(
    settings: Settings | None = None,
    *,
    pairing_code: str | None = None,
    database: Database | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    load_into_environ(settings.data_dir, settings.provider_configs)
    database = database or Database(settings.database_path)
    # One canonical event bus (D4) for the whole process. Wired into the
    # database (the single audit and mission-event writer) and into the
    # UnifiedGateway (the reader side); in-process only, never an HTTP API.
    event_bus = EventBus()
    database.events = event_bus
    service = (
        ServiceInfo(manager="none", state="unknown")
        if settings.environment == "test"
        else detect_service()
    )
    process_started_at = time.time()
    memory = MemoryManager(database)
    knowledge_graph = KnowledgeGraph(database, project_root=REPO_ROOT)
    model_router = ModelRouter(
        settings, database=database, cooldown_dir=settings.data_dir
    )
    policy_engine = PolicyEngine()
    approval_manager = ApprovalManager(database)
    from xgpt_os.device.permissions import PermissionCenter

    permission_center = PermissionCenter(settings.data_dir)
    execution_gateway = ExecutionGateway(
        database,
        policy_engine,
        approval_manager,
        permission_gate=permission_center.gate,
    )
    capability_registry = CapabilityRegistry(
        database, permission_center=permission_center
    )
    from xgpt_os.device.providers import DeviceProviderRegistry

    device_providers = DeviceProviderRegistry()

    def _probe_native_termux() -> bool:
        return TermuxAPIAdapter.termux_environment_detected() or TermuxAPIAdapter.proot_environment_detected()

    def _probe_termux_api() -> bool:
        record, _ = capability_registry.check("termux_api.battery.read", fresh=False)
        return bool(record and record.get("state") == "AVAILABLE")

    def _probe_shizuku() -> bool:
        record, _ = capability_registry.check("termux.shizuku", fresh=False)
        return bool(record and record.get("state") == "AVAILABLE")

    device_providers.register("native_termux", "Native Termux / PRoot", _probe_native_termux)
    device_providers.register("termux_api", "Termux:API", _probe_termux_api)
    device_providers.register("shizuku_rish", "Shizuku (rish)", _probe_shizuku)
    device_providers.refresh_all()
    terminal = TerminalIntelligence(settings.data_dir)
    # One canonical workspace for AI file tools, the gated shell and the human
    # PTY. The runtime creates it lazily on first use; it is never the source
    # checkout, so shell/git tools operate on the same private copy standalone
    # seeds from the reviewed project snapshot.
    workspace_tools = WorkspaceTools(
        settings.workspace_dir,
        settings.data_dir,
        project_root=REPO_ROOT,
    )
    workspace_tools.register(execution_gateway)
    # The delegate tool must use the same verified ModelRouter selection as
    # every other Core model call; never pick a provider independently.
    workspace_tools.set_model_router(model_router)
    # Read-only repository self-access is a separate LOW-risk action confined
    # to the canonical checkout; the user workspace stays a distinct root.
    repository_reader = RepositoryReader(REPO_ROOT)
    repository_reader.register(execution_gateway)
    from xgpt_os.device.actions import register_terminal_actions

    register_terminal_actions(execution_gateway, terminal)
    from xgpt_os.device.environment import (
        EnvironmentManager,
        register_environment_actions,
    )

    environment = EnvironmentManager(settings.data_dir)
    register_environment_actions(execution_gateway, environment)
    from xgpt_os.core.ui_audit import UIAudit, register_ui_actions

    ui_audit = UIAudit(PROJECT_ROOT / "frontend")
    register_ui_actions(execution_gateway, ui_audit)
    from xgpt_os.core.memory import register_memory_actions

    register_memory_actions(execution_gateway, memory, knowledge_graph)
    # The Doze exemption action is registered whenever the rish bridge exists,
    # even with the global Termux-action flag off: the capability probe tells
    # the owner an auto-fix button will add the packages, so that typed,
    # approval-gated path must actually exist (see register_shizuku_doze_action).
    # The flag still gates Termux:API and device operations as a class.
    from xgpt_os.device.actions import register_shizuku_doze_action

    register_shizuku_doze_action(execution_gateway)
    if settings.enable_termux_actions:
        from xgpt_os.device.actions import register_shizuku_actions, register_termux_actions

        register_termux_actions(execution_gateway)
        register_shizuku_actions(
            execution_gateway,
            dashboard_url=f"http://127.0.0.1:{settings.port}/",
            data_dir=settings.data_dir,
        )
        from xgpt_os.device.actions import register_device_read_actions
        from xgpt_os.device.shizuku import ShizukuRishAdapter

        register_device_read_actions(
            execution_gateway, shizuku=ShizukuRishAdapter()
        )
    shell_service = ShellService(database, settings)
    if settings.enable_shell_exec:
        from xgpt_os.device.actions import register_shell_actions

        register_shell_actions(execution_gateway, shell_service)
    diagnostics = SystemDiagnostics(
        settings,
        database,
        capability_registry,
        model_router,
        terminal,
        shell_service,
        execution_gateway,
    )
    self_audit = SelfAudit(
        settings,
        database,
        capability_registry,
        diagnostics,
        execution_gateway,
        project_root=PROJECT_ROOT,
        frontend_dist=FRONTEND_DIST,
    )
    intent_engine = IntentEngine()
    orchestrator = UnifiedOrchestrator(
        capability_registry, intent_engine=intent_engine, gateway=execution_gateway
    )
    agent_team = AgentTeam(orchestrator=orchestrator, registry=capability_registry)
    opencode_status = OpenCodeStatus(
        probe_legacy=settings.environment != "test"
    )
    self_engineering = SelfEngineeringEngine(
        project_root=REPO_ROOT,
        database=database,
        gateway=execution_gateway,
        capability_registry=capability_registry,
        model_router=model_router,
        device_providers=device_providers,
        knowledge_graph=knowledge_graph,
        opencode_status=opencode_status,
        shell_enabled=settings.enable_shell_exec,
        termux_actions_enabled=settings.enable_termux_actions,
        settings=settings,
        self_audit=self_audit,
        permission_center=permission_center,
    )
    autopilot = Autopilot(
        database,
        capability_registry,
        memory,
        settings,
        terminal,
        gateway=execution_gateway,
        diagnostics=diagnostics,
        self_audit=self_audit,
        orchestrator=orchestrator,
        self_engineering=self_engineering,
    )
    pairing = PairingService(
        database,
        settings,
        pairing_code,
        pairing_code_path=settings.data_dir / "pairing-code.json",
    )
    mission_manager = MissionManager(
        database,
        model_router,
        memory,
        settings,
        execution_gateway=execution_gateway,
        autopilot=autopilot,
        shell_service=shell_service,
        permission_center=permission_center,
        knowledge_graph=knowledge_graph,
        workspace_tools=workspace_tools,
    )
    from xgpt_os.core.user_actions import register_user_actions

    register_user_actions(
        execution_gateway,
        database=database,
        settings=settings,
        permission_center=permission_center,
        mission_manager=mission_manager,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        interrupted = database.interrupt_running_missions()
        if interrupted:
            logger.warning("Marked %s interrupted mission(s) after runtime restart", interrupted)
        # A revived outage must surface in the product's own audit log: the
        # watchdog cannot write to the database (the process was dead), so it
        # leaves a marker that is consumed exactly here, once, at startup.
        revived = consume_watchdog_revive(database, settings.data_dir)
        if revived is not None:
            logger.warning("Watchdog revived the stopped runtime: %s", revived)
        try:
            # Read-only source scan + audit/memory evidence; never a startup gate.
            await asyncio.to_thread(knowledge_graph.ensure_built)
        except Exception:
            logger.warning("Knowledge graph build failed; existing snapshot remains available")
        app.state.started_at = time.monotonic()
        app.state.runtime_mode = runtime_mode_for_self(service=service)
        if settings.environment != "test":
            logger.info(
                "A one-time pairing code is stored in the private state directory; "
                "run `xgpt pairing-code` in a local terminal to view it."
            )
        if settings.catalog_refresh_on_start and settings.environment != "test":
            try:
                await asyncio.wait_for(model_router.refresh_catalog(), timeout=20.0)
            except Exception:
                # Catalog discovery is an enhancement, never a startup gate.
                logger.warning("Model catalog refresh failed; configured routes remain available")

        # The bridge has no API key to validate, so a catalog refresh alone
        # cannot promote it. One bounded real turn gives the dashboard honest
        # "live" evidence without blocking startup.
        bridge_probe_task: asyncio.Task[None] | None = None
        capability_probe_task: asyncio.Task[None] | None = None
        if (
            settings.environment != "test"
            and os.getenv("XGPT_ENABLE_OPENCODE_BRIDGE", "").strip() == "1"
            and "opencode-bridge" in model_router.configs
        ):
            async def _bridge_probe() -> None:
                await asyncio.sleep(3.0)
                if not await probe_bridge_health(model_router):
                    logger.warning("OpenCode bridge probe did not produce a live answer")

            bridge_probe_task = asyncio.create_task(
                _bridge_probe(), name="opencode-bridge-probe"
            )

        # Evidence-based capability auto-check: the dashboard should never show
        # a stale "unknown/disabled" when the device can actually be probed.
        capability_watcher: asyncio.Task[None] | None = None
        self_audit_task: asyncio.Task[None] | None = None
        health_tick_task: asyncio.Task[None] | None = None
        health_bus_task: asyncio.Task[None] | None = None
        if (
            settings.startup_capability_probe
            and settings.environment != "test"
            and TermuxAPIAdapter.termux_environment_detected()
        ):
            registry = app.state.capability_registry

            async def _auto_check_capabilities() -> None:
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(registry.check_all_termux), timeout=90.0
                    )
                except Exception:
                    logger.warning(
                        "Startup capability auto-check incomplete; on-demand checks remain available"
                    )

            capability_probe_task = asyncio.create_task(
                _auto_check_capabilities(), name="capability-auto-check"
            )

            async def _capability_watch() -> None:
                """Self-heal blocked capabilities without user action.

                Runs only while a Termux/Shizuku capability is not available, so
                the cost is zero in the healthy case. The next pass re-probes and
                records fresh evidence; it never changes device settings. Any
                Doze mutation requires a separate one-time approval.
                """

                while True:
                    await asyncio.sleep(300)
                    try:
                        blocked = any(
                            item["id"].startswith(("termux", "shizuku"))
                            and item["state"]
                            in {
                                "BLOCKED_BY_SYSTEM",
                                "DISCONNECTED",
                                "DEGRADED",
                                "NOT_INSTALLED",
                                "PERMISSION_REQUIRED",
                            }
                            for item in registry.list()
                        )
                        if not blocked:
                            continue
                        await asyncio.wait_for(
                            asyncio.to_thread(registry.check_all_termux), timeout=120.0
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning(
                            "Background capability re-check failed; next pass continues"
                        )

            capability_watcher = asyncio.create_task(
                _capability_watch(), name="capability-watcher"
            )

        if settings.environment != "test":

            async def _self_audit_loop() -> None:
                """Refresh the self-audit and apply only safe allowlisted repairs."""

                await asyncio.sleep(10)
                while True:
                    try:
                        await self_audit.heal()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # Keep the traceback: a silent repeated failure used to
                        # hide the real repair defect from runtime diagnostics.
                        logger.exception("Self-audit pass failed; the next pass continues")
                    try:
                        # Self-engineering must work in the background, not only
                        # while its tab is open: keep the read-only snapshot and
                        # improvement proposals warm on the audit cadence (the
                        # engine has its own 5-minute cache). Read-only — it
                        # never executes a repair on its own.
                        await asyncio.to_thread(self_engineering.snapshot)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception(
                            "Background self-engineering pass failed; the next pass continues"
                        )
                    await asyncio.sleep(settings.self_audit_interval_seconds)

            self_audit_task = asyncio.create_task(
                _self_audit_loop(), name="self-audit-loop"
            )

        if (
            settings.environment != "test"
            and settings.dashboard_health_interval_seconds > 0
        ):

            async def _health_tick_loop() -> None:
                """Let the guardian see degradation nobody asked about.

                Read-only: it re-reads the probes and persists one small JSON
                snapshot, so a section that breaks at 3am is still recorded
                when the owner opens the dashboard.  It never repairs anything
                on its own — repairs stay behind an explicit heal call.
                """

                await asyncio.sleep(settings.dashboard_health_interval_seconds)
                while True:
                    try:
                        # Provider health is a separate snapshot and used to be
                        # re-probed only when the owner tapped refresh: a
                        # Shizuku restart left the dashboard pill red until
                        # someone did. The backoff inside the registry is
                        # respected, so this stays cheap while a provider is
                        # down and returns to one probe per tick once it is up.
                        await asyncio.to_thread(device_providers.refresh_all)
                        # Probe first, then persist: the old order wrote the
                        # snapshot before the model probe, so the dashboard
                        # always displayed one tick's stale model state.
                        models_snapshot: dict[str, Any] | None = None
                        try:
                            # Model liveness on the same rear-guard cadence
                            # (default 5 min): the dashboard's 60 s poll only
                            # reads cached router state, so without this a
                            # provider dying at 3am looked AVAILABLE until
                            # someone tapped "live check". live_models keeps
                            # its own 45 s cache and skips auth-failed routes;
                            # a failure here must never fail the whole tick.
                            live_report = await app.state.unified_gateway.models.live_models(
                                deep=False, cache_seconds=45.0
                            )
                            models_snapshot = {
                                "checked_at": live_report.get("checked_at"),
                                "cached": bool(live_report.get("cached")),
                                "responsive_count": live_report.get("responsive_count"),
                                "checked_count": live_report.get("checked"),
                                "state": live_report.get("state"),
                            }
                        except Exception:
                            logger.debug(
                                "Periodic model live probe failed; next tick retries",
                                exc_info=True,
                            )
                        app.state.dashboard_health.health_tick(models=models_snapshot)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception(
                            "Dashboard health tick failed; the next pass continues"
                        )
                    await asyncio.sleep(settings.dashboard_health_interval_seconds)

            health_tick_task = asyncio.create_task(
                _health_tick_loop(), name="dashboard-health-tick"
            )

        # The guardian consumes the canonical bus so a section that just changed
        # cannot be served from its 15-second cache. The bus is only a wake-up:
        # no probe runs here and the database stays the source of truth.
        health_bus_task = asyncio.create_task(
            consume_events(event_bus, app.state.dashboard_health),
            name="dashboard-health-bus",
        )
        try:
            yield
        finally:
            # Cancel and await every background loop with a hard bound. An
            # untracked task or a thread stuck in a long model/subprocess call
            # used to keep Uvicorn in "Waiting for background tasks" long
            # after SIGTERM, making a service restart look like a hang.
            background_tasks = [
                task
                for task in (
                    bridge_probe_task,
                    capability_probe_task,
                    capability_watcher,
                    self_audit_task,
                    health_tick_task,
                    health_bus_task,
                )
                if task is not None and not task.done()
            ]
            for task in background_tasks:
                task.cancel()
            if background_tasks:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*background_tasks, return_exceptions=True),
                        timeout=5.0,
                    )
                except TimeoutError:
                    logger.warning(
                        "Background runtime tasks did not stop within 5 seconds"
                    )
            try:
                await asyncio.wait_for(mission_manager.shutdown(), timeout=8.0)
            except TimeoutError:
                logger.warning("Mission shutdown exceeded 8 seconds; continuing")
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(shell_service.sessions.shutdown), timeout=5.0
                )
            except TimeoutError:
                logger.warning("PTY shutdown exceeded 5 seconds; continuing")

    app = FastAPI(
        title="XGPT OS Local API",
        version=__version__,
        docs_url="/api/docs" if settings.is_development else None,
        redoc_url=None,
        # The machine-readable schema is always available at the conventional
        # path so tools never receive the SPA HTML shell; interactive docs stay
        # development-only. Authentication on every protected route is
        # unchanged: the schema describes endpoints, it does not grant access.
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.knowledge_graph = knowledge_graph
    app.state.pairing = pairing
    app.state.memory_manager = memory
    app.state.model_router = model_router
    app.state.policy_engine = policy_engine
    app.state.execution_gateway = execution_gateway
    app.state.permission_center = permission_center
    app.state.shell_service = shell_service
    app.state.workspace_tools = workspace_tools
    app.state.repository_reader = repository_reader
    app.state.mission_manager = mission_manager
    # The single front door routes use for all three authorities (D1). The raw
    # services stay on app.state for the tests that inspect or stub them, but
    # no route reaches past the facade.
    app.state.unified_gateway = UnifiedGateway(
        execution=execution_gateway,
        models=model_router,
        missions=mission_manager,
        events=event_bus,
    )
    app.state.events = event_bus
    app.state.capability_registry = capability_registry
    app.state.device_providers = device_providers
    app.state.terminal = terminal
    app.state.environment = environment
    app.state.ui_audit = ui_audit
    app.state.diagnostics = diagnostics
    app.state.self_audit = self_audit
    app.state.dashboard_health = DashboardHealthAgent(state=app.state)
    app.state.self_engineering = self_engineering
    app.state.autopilot = autopilot
    app.state.intent_engine = intent_engine
    app.state.orchestrator = orchestrator
    app.state.agent_team = agent_team
    app.state.repo_intel = RepositoryIntelligence(
        REPO_ROOT, data_dir=settings.data_dir
    )
    app.state.opencode_status = opencode_status
    app.state.started_at = time.monotonic()
    app.state.runtime_service = service
    app.state.process_pid = os.getpid()
    app.state.process_started_at = process_started_at
    app.state.runtime_mode = runtime_mode_for_self(service=service)
    from xgpt_os.core.runtime_supervisor import RuntimeSupervisor

    app.state.runtime_supervisor = RuntimeSupervisor(settings, app.state)
    # Read-only Build Center inventory (Mission 22): real artifacts, version
    # consistency and toolchain evidence; building/installing stays a CLI
    # operation requiring explicit owner approval.
    app.state.build_center = BuildCenter(REPO_ROOT)
    # Evidence-bound self-healing plan and allowlisted safe repair coordinator
    # (Mission 22). It reads the same SelfAudit / DashboardHealth evidence as
    # the dashboard and never edits code, configuration or the device.
    app.state.healing = SelfHealingCoordinator(
        self_audit=self_audit,
        dashboard_health=app.state.dashboard_health,
        diagnostics=diagnostics,
        database=database,
        gateway=app.state.unified_gateway,
        model_router=model_router,
        state=app.state,
    )

    # Registered first so it ends up innermost: size, rate, CSRF/browser and
    # security-header checks all still run before an idempotent request is
    # answered, and every replayed response still gets the security headers.
    app.add_middleware(IdempotencyMiddleware, database=database)
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        InMemoryRateLimitMiddleware, requests_per_minute=settings.rate_limit_per_minute
    )
    app.add_middleware(BrowserSecurityMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    # Added last, therefore outermost: even a request rejected by the Host and
    # Origin checks, or one that never reaches a route, still carries a trace
    # id that is echoed back on the response.
    app.add_middleware(CorrelationIdMiddleware)

    @app.exception_handler(RequestValidationError)
    async def _persian_validation_error(
        _request: Any, exc: RequestValidationError
    ) -> JSONResponse:
        # One Persian sentence instead of FastAPI's raw English 422 body; the
        # dashboard renders `detail` verbatim (Core/frontend/src/api.ts).
        return JSONResponse(
            status_code=422,
            content={"detail": persian_validation_detail(exc.errors())},
        )

    app.include_router(router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> JSONResponse:
        healthy = database.health()
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "service": "xgpt-os"},
            status_code=200 if healthy else 503,
        )

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def frontend_fallback(path: str) -> Response:
            # Unknown API paths are NOT screens: they must never answer
            # 200 + HTML (health probes and client fetches would read the
            # SPA shell as success). Registered API routes win over this
            # catch-all; only unrouted api/* falls through here.
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            # Reserved backend schema/doc paths must never silently become
            # the SPA shell when their route is disabled in production.
            if path in {"openapi.json", "docs", "redoc"}:
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            requested = FRONTEND_DIST / path
            if path and requested.is_file() and FRONTEND_DIST in requested.resolve().parents:
                return FileResponse(requested)
            index = FRONTEND_DIST / "index.html"
            if index.exists():
                return FileResponse(index)
            return FileResponse(FRONTEND_DIST / "index.html", status_code=503)

    return app


# ``app`` is built on first access, never at import time.
#
# It used to be a bare ``app = create_app()`` at module level, which meant any
# import of this module — a diagnostic script, a tool that only wanted
# ``create_app``, an ad-hoc ``python -c`` — opened the real database and ran
# schema migrations against it. That happened for real: a read-only check
# migrated the live database from v9 to v10.
#
# Uvicorn resolves ``xgpt_os.app:app`` with ``getattr``, so the server still
# finds a module-level ``app``; it is simply created on demand. Importing the
# module now has no side effects.
_APP: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    global _APP
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if _APP is None:
        _APP = create_app()
    return _APP
