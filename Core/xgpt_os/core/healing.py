"""Evidence-bound self-healing coordinator (Mission 22).

The coordinator never invents a repair and never edits code, configuration or
the device. It consumes the existing evidence producers — ``SelfAudit``,
``DashboardHealthAgent``, ``SystemDiagnostics`` and the ModelRouter integrity
report — and classifies every finding into an explicit authority level:

* ``SAFE_AUTO`` — the finding already maps to one of the existing allowlisted
  diagnostics repairs (``diagnostics.REPAIRS``). The owner (or the existing
  background self-audit loop) may execute it without a per-operation
  Operation Approval, but every attempt is audited and must carry
  before/after evidence.
* ``APPROVAL_REQUIRED`` — a real change that is not on the safe allowlist.
  The coordinator only names the next step; it never executes it.
* ``OBSERVE`` — informational or historical finding with no action offered.
* ``BLOCKED`` — a subsystem that cannot be probed in this runtime, recorded
  as a blocker instead of a fake pass.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from xgpt_os.core.diagnostics import REPAIRS
from xgpt_os.core.gateway_integrity import gateway_integrity, model_router_integrity

LEVELS = ("SAFE_AUTO", "APPROVAL_REQUIRED", "OBSERVE", "BLOCKED")

LEVEL_LABELS: dict[str, str] = {
    "SAFE_AUTO": "اصلاح خودکار مجاز (فهرست سفید)",
    "APPROVAL_REQUIRED": "نیازمند تأیید صریح مالک",
    "OBSERVE": "فقط مشاهده",
    "BLOCKED": "مسدود / بدون شواهد",
}


class SelfHealingCoordinator:
    """Read-only planning plus allowlisted, evidence-verified safe repair."""

    def __init__(
        self,
        *,
        self_audit: Any,
        dashboard_health: Any,
        diagnostics: Any,
        database: Any,
        gateway: Any,
        model_router: Any,
        state: Any | None = None,
    ) -> None:
        self.self_audit = self_audit
        self.dashboard_health = dashboard_health
        self.diagnostics = diagnostics
        self.database = database
        self.gateway = gateway
        self.model_router = model_router
        self.state = state
        self._running = asyncio.Lock()

    # ------------------------------------------------------------------ plan
    def _classify_diagnosis(self, diagnosis: dict[str, Any]) -> dict[str, Any]:
        repair_id = diagnosis.get("repair")
        auto = bool(diagnosis.get("auto_fixable")) and repair_id in REPAIRS
        severity = str(diagnosis.get("severity") or "info")
        evidence = diagnosis.get("evidence") or {}
        if auto:
            level = "SAFE_AUTO"
            next_step = f"allowlisted repair: {repair_id}"
            approval_required = False
        elif severity in {"critical", "warning"}:
            level = "APPROVAL_REQUIRED"
            next_step = str(diagnosis.get("remediation") or "نیازمند بررسی و تأیید مالک")
            approval_required = True
        else:
            level = "OBSERVE"
            next_step = str(diagnosis.get("remediation") or "اقدامی لازم نیست")
            approval_required = False
        return {
            "id": f"diagnosis:{diagnosis.get('id')}",
            "source": "self_audit",
            "title": diagnosis.get("title") or diagnosis.get("id") or "یافته",
            "severity": severity,
            "level": level,
            "approval_required": approval_required,
            "autonomous": level == "SAFE_AUTO",
            "repair": repair_id if auto else None,
            "proposed_repair": repair_id,
            "cause": diagnosis.get("cause"),
            "remediation": diagnosis.get("remediation"),
            "next_step": next_step,
            "evidence": evidence,
            "confidence": diagnosis.get("confidence", "high"),
        }

    def _section_items(self, health: dict[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for section in health.get("sections") or []:
            status = str(section.get("status") or "UNKNOWN")
            if status == "PASS":
                continue
            repair_id = section.get("repair")
            failing = [
                source
                for source in section.get("sources") or []
                if source.get("status") in {"FAIL", "WARN"}
            ]
            evidence = {
                "section": section.get("id"),
                "status": status,
                "sources": [
                    {
                        "id": source.get("id"),
                        "status": source.get("status"),
                        "detail": source.get("detail"),
                        "repair": source.get("repair"),
                    }
                    for source in failing
                ],
            }
            if repair_id in REPAIRS:
                level = "SAFE_AUTO"
                approval_required = False
                next_step = f"allowlisted repair: {repair_id}"
            elif status == "UNKNOWN":
                level = "BLOCKED"
                approval_required = False
                next_step = "کاوشگر این بخش در دسترس نیست؛ شواهد کامل نشده است"
            else:
                level = "APPROVAL_REQUIRED"
                approval_required = True
                next_step = "اصلاح این بخش در فهرست سفید خودکار نیست و نیازمند تأیید مالک است"
            items.append(
                {
                    "id": f"section:{section.get('id')}",
                    "source": "dashboard_health",
                    "title": section.get("label") or section.get("id") or "بخش",
                    "severity": "warning" if status == "WARN" else "critical",
                    "level": level,
                    "approval_required": approval_required,
                    "autonomous": level == "SAFE_AUTO",
                    "repair": repair_id if level == "SAFE_AUTO" else None,
                    "proposed_repair": repair_id,
                    "cause": f"وضعیت بخش: {status}",
                    "remediation": next_step,
                    "next_step": next_step,
                    "evidence": evidence,
                    "confidence": "high",
                }
            )
        return items

    def plan(self, *, fresh: bool = False) -> dict[str, Any]:
        """Return the full read-only healing plan with evidence."""

        audit = self.self_audit.report(fresh=fresh)
        try:
            health = self.dashboard_health.check()
        except Exception as exc:  # noqa: BLE001 - probe failure is evidence
            health = {"status": "UNKNOWN", "score": 0, "sections": [], "error": type(exc).__name__}
        items: list[dict[str, Any]] = []
        for diagnosis in audit.get("diagnoses") or []:
            items.append(self._classify_diagnosis(diagnosis))
        items.extend(self._section_items(health))

        # The dashboard and self-audit often describe the same failure. Keep one
        # item per (level, repair/proposed id) so the owner sees a short plan,
        # while preserving both sources in the evidence.
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for item in items:
            key = (item["level"], str(item.get("proposed_repair") or item["id"]))
            if key not in merged:
                merged[key] = item
                continue
            existing = merged[key]
            existing["evidence"] = {
                "primary": existing.get("evidence"),
                "related": item.get("evidence"),
            }
            existing["sources"] = sorted(
                {str(existing.get("source")), str(item.get("source"))}
            )
        plan_items = sorted(
            merged.values(),
            key=lambda item: (
                LEVELS.index(str(item.get("level"))) if item.get("level") in LEVELS else 9,
                0 if item.get("severity") == "critical" else 1,
                str(item.get("id")),
            ),
        )

        # ModelRouter / gateway integrity is a separate invariant: exactly one
        # ModelRouter and one ExecutionGateway authority must drive missions,
        # diagnostics, the API facade and every Core subsystem.
        integrity = self._router_integrity()
        full_integrity = self._gateway_integrity()
        if integrity["state"] != "PASS" or full_integrity["state"] != "PASS":
            plan_items.insert(
                0,
                {
                    "id": "invariant:model-router",
                    "source": "gateway_integrity",
                    "title": "یکپارچگی دروازهٔ مدل و اجرا",
                    "severity": "critical",
                    "level": "APPROVAL_REQUIRED",
                    "approval_required": True,
                    "autonomous": False,
                    "repair": None,
                    "proposed_repair": None,
                    "cause": "بیش از یک نمونه یا اتصال ناهماهنگ ModelRouter/ExecutionGateway دیده شد.",
                    "remediation": "اتصال سرویس‌ها به همان ModelRouter و ExecutionGateway کانونی را بررسی و تأیید کنید.",
                    "next_step": "بررسی سیم‌کشی ModelRouter و ExecutionGateway",
                    "evidence": {
                        "router": integrity,
                        "gateway": full_integrity,
                    },
                    "confidence": "high",
                },
            )

        summary = {level: 0 for level in LEVELS}
        for item in plan_items:
            summary[item["level"]] = summary.get(item["level"], 0) + 1
        safe_repairs = sorted(
            {
                str(item["repair"])
                for item in plan_items
                if item["level"] == "SAFE_AUTO" and item.get("repair") in REPAIRS
            }
        )
        return {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "read_only": True,
            "engine": "SelfHealingCoordinator",
            "levels": [
                {"id": level, "label": LEVEL_LABELS[level]} for level in LEVELS
            ],
            "policy": {
                "safe_allowlist": sorted(REPAIRS),
                "auto_requires_approval": False,
                "controlled_requires_approval": True,
                "code_or_config_mutation_by_engine": False,
                "evidence_required": "before/after state and audit row",
            },
            "summary": {
                **summary,
                "total": len(plan_items),
                "safe_repairs": safe_repairs,
                "needs_approval": summary.get("APPROVAL_REQUIRED", 0),
            },
            "items": plan_items,
            "router_integrity": integrity,
            "gateway_integrity": full_integrity,
            "audit_state": audit.get("state"),
            "health_score": audit.get("health_score"),
            "auto_repairs": sorted(
                {str(item) for item in audit.get("auto_repairs") or []}
            ),
        }

    def _router_integrity(self) -> dict[str, Any]:
        if self.state is not None:
            return model_router_integrity(self.state)
        checks: dict[str, str] = {}
        if self.model_router is None:
            return {"state": "FAIL", "checks": {"model_router": "missing"}}
        # Fallback for unit callers that construct the coordinator without the
        # full app.state: compare every concrete reference we were given.
        checks["router_present"] = "PASS"
        diagnostics_router = getattr(self.diagnostics, "router", None)
        checks["diagnostics_router"] = (
            "PASS" if diagnostics_router is self.model_router else "FAIL"
        )
        audit_router = getattr(self.self_audit, "model_router", None)
        if audit_router is not None:
            checks["self_audit_router"] = (
                "PASS" if audit_router is self.model_router else "FAIL"
            )
        facade_models = getattr(self.gateway, "models", None)
        if facade_models is not None:
            checks["unified_gateway_router"] = (
                "PASS" if facade_models is self.model_router else "FAIL"
            )
        status = "PASS" if checks and all(v == "PASS" for v in checks.values()) else "FAIL"
        return {"state": status, "checks": checks, "router_type": type(self.model_router).__name__}

    def _gateway_integrity(self) -> dict[str, Any]:
        if self.state is not None:
            return gateway_integrity(self.state)
        return {
            "state": "PASS" if self.gateway is not None else "FAIL",
            "checks": {"unified_gateway_present": self.gateway is not None},
            "failed": [] if self.gateway is not None else ["unified_gateway_present"],
            "model_router": self._router_integrity(),
        }

    # ----------------------------------------------------------------- apply
    async def apply_safe(self, *, actor: str = "user") -> dict[str, Any]:
        """Execute only allowlisted safe repairs, then re-verify by evidence."""

        async with self._running:
            before_plan = await asyncio.to_thread(self.plan)
            before_state = {
                "audit_state": before_plan.get("audit_state"),
                "health_score": before_plan.get("health_score"),
                "summary": before_plan.get("summary"),
            }
            before_safe = list(before_plan["summary"].get("safe_repairs") or [])
            if not before_safe:
                return {
                    "status": "no_op",
                    "changed": False,
                    "verified": False,
                    "reason": "هیچ یافته‌ای در فهرست سفید اصلاح خودکار نیست.",
                    "before": before_state,
                    "after": before_state,
                    "performed": [],
                    "skipped": [],
                    "plan": before_plan,
                }
            result = await self.self_audit.heal()
            after_plan = await asyncio.to_thread(self.plan, fresh=True)
            after_state = {
                "audit_state": after_plan.get("audit_state"),
                "health_score": after_plan.get("health_score"),
                "summary": after_plan.get("summary"),
            }
            performed = result.get("performed") or []
            changed = any(bool(item.get("changed")) for item in performed)
            verified = bool(
                changed
                or (
                    before_plan.get("audit_state") != "HEALTHY"
                    and after_plan.get("audit_state") == "HEALTHY"
                )
                or (
                    int(before_plan.get("health_score") or 0)
                    < int(after_plan.get("health_score") or 0)
                )
            )
            self.database.add_audit(
                str(actor or "user"),
                "healing.safe.apply",
                "ALLOW",
                {
                    "safe_repairs": before_safe,
                    "performed": [
                        {
                            "repair": item.get("repair"),
                            "changed": bool(item.get("changed")),
                            "verified": bool(item.get("verified")),
                            "outcome": item.get("outcome"),
                        }
                        for item in performed
                    ],
                    "changed": changed,
                    "verified": verified,
                    "before": before_state,
                    "after": after_state,
                },
            )
            return {
                "status": "executed",
                "changed": changed,
                "verified": verified,
                "before": before_state,
                "after": after_state,
                "performed": performed,
                "skipped": result.get("skipped") or [],
                "plan": after_plan,
            }
