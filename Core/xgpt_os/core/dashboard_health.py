"""Section-level dashboard health agent.

Maps every dashboard navigation section to cheap, read-only evidence probes
and offers repairs only from the existing allowlist (``diagnostics.REPAIRS`` +
``SelfAudit.heal``). This module never executes shell commands, device
mutations, model calls or database migrations; it only reuses evidence that
Core subsystems already collect (SystemDiagnostics, SelfAudit,
SelfEngineering, ModelRouter, CapabilityRegistry, ExecutionGateway).
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xgpt_os.core.diagnostics import REPAIRS
from xgpt_os.core.events import EventBus

CHECK_TTL_SECONDS = 15

SECTION_LABELS: dict[str, str] = {
    "overview": "فضای کار",
    "assistant": "دستیار",
    "missions": "وظایف",
    "capabilities": "دستگاه",
    "project": "پروژه",
    "gateway": "مدل و اتصال",
    "brain": "دانش پروژه",
    "engineering": "مهندسی خودسازمانده",
    "terminal": "ترمینال پیشرفته",
    "environment": "محیط اجرا",
    "studio": "استودیو طراحی",
    "tools": "ابزارها",
    "system": "سلامت سیستم",
    "settings": "تنظیمات",
}

# One entry per dashboard navigation section.  The key order mirrors
# App.tsx NAV_ITEMS exactly (14 views); `test_guardian_covers_all_views.py`
# parses that file so the two can never drift apart again.
SECTION_SOURCES: dict[str, tuple[str, ...]] = {
    # The command centre is only useful when the service is reachable and the
    # model plus a task can actually be reported on.
    "overview": ("port", "providers", "missions"),
    "assistant": ("assistant", "providers"),
    "missions": ("missions",),
    "capabilities": ("capabilities", "shizuku"),
    "project": ("project",),
    "gateway": ("gateway",),
    "brain": ("memory", "knowledge"),
    "engineering": ("engineering",),
    "terminal": ("terminal",),
    "environment": ("environment",),
    "studio": ("studio",),
    "tools": ("tools",),
    # ``runtime`` answers the one question a green test suite cannot: is the
    # process the owner is looking at actually built from this tree, and is
    # this tree still able to update itself?
    "system": ("database", "disk", "port", "imports", "runtime"),
    "settings": ("settings",),
}

# Sources whose evidence comes from SystemDiagnostics.checks by id.
DIAGNOSTIC_SOURCES: frozenset[str] = frozenset(
    {
        "providers",
        "capabilities",
        "shizuku",
        "terminal",
        "gateway",
        "memory",
        "database",
        "disk",
        "port",
        "imports",
    }
)

# Which allowlisted repair may address a failing source (never invents keys).
SOURCE_REPAIRS: dict[str, str] = {
    "providers": "catalog.refresh",
    "capabilities": "capabilities.recheck",
    "shizuku": "capabilities.recheck",
    "database": "dirs.ensure",
    "disk": "dirs.ensure",
}

_DIAG_STATUS = {"ok": "PASS", "warning": "WARN", "error": "FAIL"}

_RANK = {"PASS": 0, "UNKNOWN": 1, "WARN": 2, "FAIL": 3}
_SCORE = {"PASS": 1.0, "WARN": 0.5, "UNKNOWN": 0.5, "FAIL": 0.0}


def _worst(statuses: list[str]) -> str:
    if not statuses:
        return "UNKNOWN"
    return max(statuses, key=lambda item: _RANK.get(item, 1))


class DashboardHealthAgent:
    """Read-only per-section health probes with allowlisted self-repair."""

    def __init__(self, *, state: Any) -> None:
        # Lazy attribute access: every probe resolves its dependency at call
        # time, so partial construction order in create_app() is irrelevant.
        self.state = state
        self._diag_cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._cache: tuple[float, dict[str, Any]] | None = None

    # ------------------------------------------------------------------ util
    def _attr(self, name: str) -> Any:
        return getattr(self.state, name, None)

    def invalidate(self) -> None:
        self._cache = None
        self._diag_cache = None

    def _diagnostics(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        if self._diag_cache is not None and now - self._diag_cache[0] < CHECK_TTL_SECONDS:
            return self._diag_cache[1]
        checks: dict[str, dict[str, Any]] = {}
        diagnostics = self._attr("diagnostics")
        if diagnostics is None:
            checks = {}
        else:
            run = diagnostics.run()
            for item in run.get("checks") or []:
                if isinstance(item, dict) and item.get("id"):
                    checks[str(item["id"])] = item
        self._diag_cache = (now, checks)
        return checks

    # ---------------------------------------------------------------- probes
    def _source(self, source: str) -> tuple[str, str]:
        if source in DIAGNOSTIC_SOURCES:
            check = self._diagnostics().get(source)
            if check is None:
                return "UNKNOWN", "بدون شواهد تشخیصی"
            status = _DIAG_STATUS.get(str(check.get("status")), "UNKNOWN")
            return status, str(check.get("detail") or check.get("title") or "")
        probe = getattr(self, f"_probe_{source}", None)
        if probe is None:
            return "UNKNOWN", "سوند پیاده‌سازی نشده است"
        try:
            status, detail = probe()
        except Exception as exc:  # noqa: BLE001 - a crashed probe is a defect
            return "FAIL", f"سوند خطا داد: {type(exc).__name__}"
        return status, detail

    def _repair_for(self, source_id: str, status: str) -> str | None:
        """Prefer the failing subsystem's own verdict about what can help."""

        if status not in {"FAIL", "WARN"}:
            return None
        if source_id in DIAGNOSTIC_SOURCES:
            check = self._diagnostics().get(source_id)
            if check is not None and "repair" in check:
                candidate = check.get("repair")
                return candidate if candidate in REPAIRS else None
        candidate = SOURCE_REPAIRS.get(source_id)
        return candidate if candidate in REPAIRS else None

    def _probe_assistant(self) -> tuple[str, str]:
        intent = self._attr("intent_engine")
        memory = self._attr("memory_manager")
        router = self._attr("model_router")
        missing = [
            name
            for name, value in (
                ("intent_engine", intent),
                ("memory_manager", memory),
                ("model_router", router),
            )
            if value is None
        ]
        if missing:
            return "FAIL", f"سیم‌کشی ناقص: {', '.join(missing)}"
        model_state = router.aggregate_state() if hasattr(router, "aggregate_state") else "UNKNOWN"
        if model_state == "AVAILABLE":
            return "PASS", f"مدل={model_state}، قصد و حافظه متصل"
        return "WARN", f"مدل={model_state}؛ قصد و حافظه متصل"

    def _probe_missions(self) -> tuple[str, str]:
        missions = self._attr("mission_manager")
        if missions is None:
            return "FAIL", "MissionManager متصل نیست"
        latest = missions.list(limit=1)
        count = len(latest)
        return "PASS", f"MissionManager فعال؛ {count} مأموریت اخیر"

    def _probe_project(self) -> tuple[str, str]:
        database = self._attr("database")
        if database is None:
            return "FAIL", "پایگاه‌داده متصل نیست"
        healthy = bool(database.health())
        from xgpt_os.core.project import PROJECT_DNA  # local: cheap static

        if not healthy:
            return "FAIL", "پایگاه‌داده در دسترس نیست"
        return "PASS", f"DNA پروژه ({PROJECT_DNA.get('product', 'XGPT')}) و پایگاه‌داده در دسترس"

    def _probe_knowledge(self) -> tuple[str, str]:
        knowledge = self._attr("knowledge_graph")
        if knowledge is None:
            return "FAIL", "دانش‌نامه متصل نیست"
        summary = knowledge.summary()
        nodes = int(summary.get("nodes") or summary.get("node_count") or 0)
        edges = int(summary.get("edges") or summary.get("edge_count") or 0)
        if nodes <= 0:
            return "WARN", "دانش‌نامه هنوز خالی است"
        return "PASS", f"{nodes} گره و {edges} رابطه در دانش‌نامه"

    def _probe_engineering(self) -> tuple[str, str]:
        engine = self._attr("self_engineering")
        if engine is None:
            return "FAIL", "موتور مهندسی متصل نیست"
        snapshot = engine.snapshot()
        # The cache state is a raw token ("hit"/"miss"). Printing it inside a
        # Persian sentence made it render as "(miss کش)" after bidi reordering.
        cache = str(snapshot.get("cache", "miss"))
        cache_fa = {"hit": "آماده", "miss": "خالی"}.get(cache, "نامشخص")
        return "PASS", f"دانش خود-مهندسی آماده؛ کش {cache_fa}"

    def _probe_tools(self) -> tuple[str, str]:
        gateway = self._attr("execution_gateway")
        if gateway is None:
            return "FAIL", "ExecutionGateway متصل نیست"
        from xgpt_os.core.tools import tool_registry  # local: avoid import cycle

        tools = tool_registry(gateway)
        if not tools:
            return "WARN", "هیچ ابزاری ثبت نشده است"
        return "PASS", f"{len(tools)} ابزار ثبت‌شده در دروازه"

    def _probe_settings(self) -> tuple[str, str]:
        # The route dependency (require_session) already proved the session.
        missing = [
            name
            for name in ("settings", "pairing")
            if self._attr(name) is None
        ]
        if missing:
            return "FAIL", f"سیم‌کشی ناقص: {', '.join(missing)}"
        return "PASS", "نشست معتبر؛ تنظیمات و جفت‌سازی در دسترس"

    def _probe_environment(self) -> tuple[str, str]:
        """The Linux runtime host: prefix, python and an install job that is
        not stuck mid-run."""

        manager = self._attr("environment")
        if manager is None:
            return "FAIL", "EnvironmentManager متصل نیست"
        status = manager.status()
        host = status.get("host") or {}
        job = status.get("install") or {}
        python = host.get("python")
        if not python:
            return "WARN", "پایتون محیط میزبان شناسایی نشد"
        job_state = str(job.get("state") or "IDLE")
        if job_state in {"RUNNING", "STARTED"}:
            # A job left open by a dead process would block every later run.
            started = str(job.get("started_at") or "")
            if job.get("finished_at") is None and started:
                return "WARN", f"نصب محیط در جریان است (state={job_state})"
            return "PASS", f"محیط میزبان آماده؛ نصب در وضعیت {job_state}"
        if job_state == "FAILED":
            return "FAIL", f"آخرین نصب محیط ناموفق بود: {job.get('error') or 'خطا'}"
        # `python` already carries the implementation name ("Python 3.14.10");
        # prefixing it produced "python Python 3.14.10".
        return "PASS", f"محیط میزبان آماده؛ {python}"

    def _probe_runtime(self) -> tuple[str, str]:
        """Is this running process current with the tree it lives in?

        Tests can be green while the deployed tree is frozen at an old commit,
        has no ``.git`` at all, or is serving a build older than its sources.
        Those are exactly the conditions that made a live dashboard disagree
        with the repository, so they belong in the owner's health view.
        """

        from xgpt_os.core import runtime_truth

        core = Path(__file__).resolve().parents[2]
        settings = self._attr("settings")
        data_dir = getattr(settings, "data_dir", None) if settings is not None else None
        findings = runtime_truth.deploy_findings(
            core, Path(data_dir) if data_dir is not None else None
        )
        labels = {
            "git": "این نسخه بدون مخزن git مستقر شده؛ به‌روزرسانی خودکار ممکن نیست",
            "autoupdate": "به‌روزرسانی خودکار ناموفق بود",
            "dist": "ساخت فرانت‌اند با منبع هم‌خوان نیست",
            "schema": "نسخهٔ پایگاه‌داده با کد هم‌خوان نیست",
        }
        problems = [
            (status, key, detail)
            for status, key, detail in findings
            if status != runtime_truth.PASS
        ]
        if not problems:
            return "PASS", "این اجرا با درخت خودش هم‌خوان است"
        worst = runtime_truth.worst(findings)
        detail = "؛ ".join(
            f"{labels.get(key, key)} ({detail})" for _status, key, detail in problems[:3]
        )
        return worst, detail

    def _probe_studio(self) -> tuple[str, str]:
        """The Design Studio is only healthy when its UI audit has evidence."""

        audit = self._attr("ui_audit")
        if audit is None:
            return "FAIL", "UIAudit متصل نیست"
        snapshot = audit.snapshot()
        counts = snapshot.get("counts") or {}
        total = int(counts.get("total") or 0)
        if total <= 0:
            return "WARN", "ممیزی رابط کاربری هنوز اجرا نشده است"
        score = int(snapshot.get("score") or 0)
        failed = int(counts.get("fail") or 0)
        if failed:
            return "WARN", f"ممیزی رابط: {failed} مورد شکست از {total} (امتیاز {score})"
        return "PASS", f"ممیزی رابط سالم؛ {total} مورد، امتیاز {score}"

    # ---------------------------------------------------------------- ranked
    def fix_candidates(self) -> list[dict[str, Any]]:
        """Every repairable finding, best first — with its real cost and risk.

        Ranking is deliberate and conservative:

        1. ``FAIL`` before ``WARN`` (a broken view first).
        2. A source whose subsystem already named its own repair beats a
           guessed default: the subsystem knows whether a refresh can help.
        3. Lower risk first, then lower cost, then section order — so two
           equally broken views resolve in the order the owner sees them.

        Only repairs that exist in ``diagnostics.REPAIRS`` are ever listed;
        this method never invents an action.
        """

        report = self.check()
        risk = {"catalog.refresh": 2, "capabilities.recheck": 1, "dirs.ensure": 0}
        cost = {"catalog.refresh": 2, "capabilities.recheck": 1, "dirs.ensure": 0}
        rank = 0
        candidates: list[dict[str, Any]] = []
        for order, section in enumerate(report["sections"]):
            for source in section["sources"]:
                repair = source.get("repair")
                if not repair or repair not in REPAIRS:
                    continue
                rank += 1
                candidates.append(
                    {
                        "rank": rank,
                        "section": section["id"],
                        "section_label": section["label"],
                        "source": source["id"],
                        "status": source["status"],
                        "repair": repair,
                        "repair_label": REPAIRS[repair],
                        "risk": risk.get(repair, 3),
                        "cost": cost.get(repair, 3),
                        "expected_effect": source["detail"],
                        "section_order": order,
                    }
                )
        # ``rank`` above only assigns the section order; re-sort for severity.
        candidates.sort(
            key=lambda item: (
                0 if item["status"] == "FAIL" else 1,
                item["risk"],
                item["cost"],
                item["section_order"],
            )
        )
        for index, item in enumerate(candidates, start=1):
            item["rank"] = index
            item.pop("section_order", None)
        return candidates

    # ------------------------------------------------------------------ tick
    def health_tick(self, models: dict[str, Any] | None = None) -> dict[str, Any]:
        """Periodic, read-only health pass that keeps the last report on disk.

        Nothing here mutates the database, the runtime or the device: it
        re-reads the probes and writes one small JSON file so the next session
        (or a crashed one) can still show what the guardian last saw.  The
        cache is dropped first, otherwise a tick would just persist the
        previous tick.
        """

        self.invalidate()
        report = self.check()
        settings = self._attr("settings")
        payload = {
            "checked_at": report["checked_at"],
            "status": report["status"],
            "score": report["score"],
            "cache": report.get("cache", "fresh"),
            "sections": [
                {"id": item["id"], "status": item["status"], "repair": item["repair"]}
                for item in report["sections"]
            ],
            "tick": "manual",
        }
        # Model liveness belongs in the same snapshot as the rest of the
        # dashboard health. The guardian loop probes it immediately before this
        # tick; a plain read-only tick (e.g. the dashboard GET) must not erase
        # that evidence, so only reuse a recent snapshot from disk.
        settings = self._attr("settings")
        data_dir = getattr(settings, "data_dir", None) if settings is not None else None
        if models is None and data_dir is not None:
            previous = self.last_tick() or {}
            carried = previous.get("models")
            if isinstance(carried, dict):
                try:
                    stamp = datetime.fromisoformat(str(carried.get("checked_at", "")).replace("Z", "+00:00"))
                    if (datetime.now(UTC) - stamp).total_seconds() <= 600:
                        models = carried
                except (TypeError, ValueError):
                    models = None
        if models is not None:
            payload["models"] = models
        if data_dir is not None:
            path = Path(data_dir) / "health_tick.json"
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps(payload, ensure_ascii=False), encoding="utf-8"
                )
                payload["persisted"] = True
            except OSError:
                # A tick must never take the guardian down with it.
                payload["persisted"] = False
        else:
            payload["persisted"] = False
        return payload

    def last_tick(self) -> dict[str, Any] | None:
        """The most recent persisted tick, or ``None`` if it never ran."""

        settings = self._attr("settings")
        data_dir = getattr(settings, "data_dir", None) if settings is not None else None
        if data_dir is None:
            return None
        try:
            raw = (Path(data_dir) / "health_tick.json").read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    # ---------------------------------------------------------------- public
    def check(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cache is not None and now - self._cache[0] < CHECK_TTL_SECONDS:
            return {**self._cache[1], "cache": "hit"}

        sections: list[dict[str, Any]] = []
        for section_id, source_ids in SECTION_SOURCES.items():
            sources: list[dict[str, Any]] = []
            for source_id in source_ids:
                status, detail = self._source(source_id)
                repair = self._repair_for(source_id, status)
                sources.append(
                    {"id": source_id, "status": status, "detail": detail, "repair": repair}
                )
            status = _worst([item["status"] for item in sources])
            repair = next(
                (item["repair"] for item in sources if item.get("repair")), None
            )
            sections.append(
                {
                    "id": section_id,
                    "label": SECTION_LABELS[section_id],
                    "status": status,
                    "repair": repair,
                    "sources": sources,
                }
            )

        overall = _worst([section["status"] for section in sections])
        score = round(
            100
            * sum(_SCORE.get(section["status"], 0.5) for section in sections)
            / max(len(sections), 1)
        )
        checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        by_id = {section["id"]: section["status"] for section in sections}

        def _dimension(*section_ids: str) -> str:
            values = [by_id[item] for item in section_ids if item in by_id]
            return _worst(values) if values else "UNKNOWN"

        # One rollup verdict for CORE / MODEL / RUNTIME so the health tab can
        # show a single status instead of three judges disagreeing. Derived
        # only from the section verdicts above — never invented here.
        rollup = {
            "status": overall,
            "score": score,
            "core": _dimension("system", "project", "brain", "engineering"),
            "model": _dimension("gateway", "overview", "assistant"),
            "runtime": _dimension("system"),
            "checked_at": checked_at,
        }
        payload: dict[str, Any] = {
            "checked_at": checked_at,
            "status": overall,
            "score": score,
            "rollup": rollup,
            "cache": "fresh",
            "sections": sections,
            "repairs": [
                {"id": key, "label": value} for key, value in REPAIRS.items()
            ],
        }
        self._cache = (now, payload)
        return payload

    async def heal(self) -> dict[str, Any]:
        """Detect failing sections, repair them, then prove the repair landed.

        Every attempted repair carries a ``before``/``after`` status for its
        section: a repair that ran without improving anything is reported as
        ``verified=False`` instead of being silently counted as a fix.
        """

        before = self.check()
        status_before = {
            section["id"]: section["status"] for section in before["sections"]
        }
        attempted: list[dict[str, Any]] = []
        seen: set[str] = set()
        diagnostics = self._attr("diagnostics")
        for section in before["sections"]:
            if section["status"] not in {"FAIL", "WARN"}:
                continue
            for item in section["sources"]:
                repair_id = item.get("repair")
                if not repair_id or repair_id in seen:
                    continue
                seen.add(repair_id)
                entry: dict[str, Any] = {"id": repair_id, "section": section["id"]}
                try:
                    if diagnostics is None:
                        raise RuntimeError("diagnostics unavailable")
                    result = await diagnostics.repair(repair_id)
                    entry["ok"] = True
                    entry["result"] = {
                        key: result.get(key)
                        for key in ("changed", "state", "evidence")
                        if key in result
                    }
                except (ValueError, RuntimeError) as exc:
                    entry["ok"] = False
                    entry["error"] = type(exc).__name__
                attempted.append(entry)

        audit: Any = None
        self_audit = self._attr("self_audit")
        if self_audit is not None:
            try:
                audit = await self_audit.heal()
            except Exception as exc:  # noqa: BLE001 - report, never crash
                audit = {"error": type(exc).__name__}

        # Post-repair gate: drop the cache and read the sections again, so the
        # verdict comes from fresh evidence rather than the pre-repair report.
        self.invalidate()
        after = self.check()
        status_after = {section["id"]: section["status"] for section in after["sections"]}
        for entry in attempted:
            entry["before"] = status_before.get(entry["section"], "UNKNOWN")
            entry["after"] = status_after.get(entry["section"], "UNKNOWN")
            entry["verified"] = (
                _RANK.get(entry["after"], 1) < _RANK.get(entry["before"], 1)
            )

        return {
            "attempted": attempted,
            "audit": audit,
            "health": after,
            "fix_candidates": self.fix_candidates(),
        }


async def consume_events(bus: EventBus, agent: DashboardHealthAgent) -> None:
    """Invalidate the guardian's cache whenever the canonical bus wakes us.

    The database stays the source of truth and the event is only a wake-up:
    the next ``check()`` re-reads every probe, so a section that changed after
    the 15-second cache window can never be reported stale. Nothing is probed
    here, on the publishing thread or otherwise; this consumer only drops two
    cached dictionaries and returns to waiting.
    """

    subscription = bus.subscribe()
    try:
        async for _event in subscription:
            agent.invalidate()
    finally:
        subscription.close()
