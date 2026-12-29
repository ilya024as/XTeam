"""Coordinated multi-agent engineering team for XGPT OS.

The team is a coordination layer, not a second runtime, model client, router or
execution engine. All ten specialist roles work from one
:class:`~xgpt_os.core.orchestrator.UnifiedOrchestrator` plan, one shared
blackboard, one Capability Registry and the existing ExecutionGateway flow.

Responsibilities handled here:

* assign plan steps to the right specialist role deterministically;
* keep task dependencies ordered and detect overlapping file claims;
* refuse to mark a task ``COMPLETED`` without Core verification evidence;
* publish an honest snapshot of roles, tasks, conflicts and file claims.

Nothing in this module executes tools, shells, models or device operations. A
task can only become ``COMPLETED`` through :meth:`AgentTeam.complete_task`
with evidence produced by a real verification command or probe.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

MAX_BOARD_TASKS = 400
MAX_CONFLICTS = 100
_FILE_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+"
    r"\.(?:py|java|kt|tsx|ts|js|json|md|sh|xml|yaml|yml|sql|html|css)"
)
_EVIDENCE_TEXT_KEYS = ("detail", "command", "source", "summary", "output")

ACTIVE_STATES = frozenset({"PENDING", "BLOCKED", "READY", "IN_PROGRESS", "AWAITING_VERIFICATION"})
CLAIM_STATES = frozenset({"PENDING", "READY", "IN_PROGRESS", "AWAITING_VERIFICATION"})
TERMINAL_STATES = frozenset({"COMPLETED", "FAILED"})


@dataclass(frozen=True, slots=True)
class RoleSpec:
    id: str
    name: str
    name_fa: str
    responsibility: str
    intents: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_fa": self.name_fa,
            "responsibility": self.responsibility,
            "intents": list(self.intents),
            "keywords": list(self.keywords),
        }


# Exactly ten specialist roles. The chief orchestrator owns coordination and
# the final report; every other role owns one engineering domain.
ROLES: tuple[RoleSpec, ...] = (
    RoleSpec(
        "chief_orchestrator",
        "Chief Orchestrator",
        "هماهنگ‌کنندهٔ ارشد",
        "Owns task assignment, dependency/conflict resolution and the final evidence-bound report.",
        intents=("general.chat", "conversation_act", "assistant.introduce"),
        keywords=("orchestrate", "هماهنگ", "گزارش نهایی", "plan"),
    ),
    RoleSpec(
        "architect",
        "Architect Agent",
        "معمار",
        "Maintains Project DNA, module boundaries and architecture-map accuracy.",
        intents=("project.audit", "self.engineering", "self.access"),
        keywords=("architecture", "dna", "معماری", "پروژه", "module", "ماژول"),
    ),
    RoleSpec(
        "core_engineer",
        "Core Engineer",
        "مهندس هسته",
        "Changes the single Core (intent, missions, memory, gateway facade) through typed actions.",
        intents=("code.modify", "filesystem.edit", "filesystem.write", "filesystem.create", "python.execute", "self.repair"),
        keywords=("core", "intent", "mission", "backend", "هسته", "باگ", "کد"),
    ),
    RoleSpec(
        "runtime_engineer",
        "Runtime Engineer",
        "مهندس رانتایم",
        "Owns the internal Python runtime, lifecycle controller, ports and workspace execution.",
        intents=("shell.execute", "terminal_inspection", "native_termux_access", "terminal.profile.audit", "terminal.profile.optimize", "terminal.profile.apply"),
        keywords=("runtime", "رانتایم", "lifecycle", "port", "workspace", "shell", "ترمینال", "service"),
    ),
    RoleSpec(
        "android_engineer",
        "Android Engineer",
        "مهندس اندروید",
        "Owns the APK, Application-scoped lifecycle, foreground service, permissions and capability adapters.",
        intents=("device.diagnose", "device.inspect", "device.capabilities", "filesystem.read", "git.inspect"),
        keywords=("android", "apk", "اندروید", "termux", "shizuku", "service", "manifest", "webview"),
    ),
    RoleSpec(
        "gateway_engineer",
        "Gateway Engineer",
        "مهندس درگاه مدل",
        "Owns model routing, provider health, fallback, quotas and normalization in the single gateway.",
        intents=(),
        keywords=("gateway", "provider", "model", "router", "litellm", "openrouter", "groq", "مدل", "درگاه", "فالبک"),
    ),
    RoleSpec(
        "frontend_engineer",
        "Frontend Engineer",
        "مهندس رابط کاربری",
        "Owns the single dashboard, real-data binding and accessible Persian RTL UI.",
        intents=(),
        keywords=("ui", "ux", "frontend", "dashboard", "view", "رابط", "داشبورد", "panel", "css", "tsx"),
    ),
    RoleSpec(
        "security_engineer",
        "Security Engineer",
        "مهندس امنیت",
        "Audits approval, policy, secrets, session/CSRF and execution boundaries.",
        intents=("memory.delete",),
        keywords=("security", "approval", "policy", "permission", "secret", "auth", "csrf", "امنیت", "مجوز", "تایید"),
    ),
    RoleSpec(
        "qa_engineer",
        "QA Engineer",
        "مهندس تضمین کیفیت",
        "Runs unit/integration/regression gates and rejects unverified completion.",
        intents=("project.audit",),
        keywords=("test", "pytest", "regression", "verify", "تست", "آزمون", "تایید", "verification"),
    ),
    RoleSpec(
        "repository_engineer",
        "Repository Engineer",
        "مهندس مخزن",
        "Owns repository layout, dependency hygiene, docs and controlled cleanup manifests.",
        intents=("tool.run", "git.inspect", "git.modify", "filesystem.delete", "self.engineering"),
        keywords=("git", "repo", "documentation", "مخزن", "مستندات", "cleanup", "clean", "dependency", "فایل"),
    ),
)

ROLE_IDS = tuple(role.id for role in ROLES)
_ROLE_BY_ID = {role.id: role for role in ROLES}


def _now() -> float:
    return time.time()


def extract_files(*texts: Any) -> tuple[str, ...]:
    """Extract repository-relative file tokens from plan text (no I/O)."""

    found: list[str] = []
    for text in texts:
        if not isinstance(text, str):
            continue
        for match in _FILE_TOKEN.findall(text[:4000]):
            clean = match.strip("./")
            if clean and clean not in found and len(clean) <= 240:
                found.append(clean)
    return tuple(found[:24])


@dataclass(slots=True)
class TeamTask:
    id: str
    title: str
    role: str
    step_id: str
    depends_on: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    state: str = "PENDING"
    block_reason: str = ""
    evidence: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "role": self.role,
            "step_id": self.step_id,
            "depends_on": list(self.depends_on),
            "files": list(self.files),
            "state": self.state,
            "block_reason": self.block_reason,
            "evidence": [dict(item) for item in self.evidence],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def evidence_is_valid(evidence: Any) -> tuple[bool, str]:
    """Completion requires Core-produced evidence, never an agent's claim."""

    if not isinstance(evidence, list) or not evidence:
        return False, "هیچ شاهد تأییدی ثبت نشده است"
    for item in evidence:
        if not isinstance(item, dict):
            continue
        if item.get("verified") is not True:
            continue
        if any(str(item.get(key) or "").strip() for key in _EVIDENCE_TEXT_KEYS):
            return True, ""
    return False, "شواهد باید verified=True و دست‌کم یک توصیف/فرمان واقعی داشته باشند"


class AgentTeam:
    """Single in-process coordination board for the ten specialist roles."""

    def __init__(self, orchestrator: Any, registry: Any | None = None) -> None:
        self.orchestrator = orchestrator
        self.registry = registry
        self._lock = threading.RLock()
        self._tasks: list[TeamTask] = []
        self._by_id: dict[str, TeamTask] = {}
        self._conflicts: list[dict[str, Any]] = []
        self._sequence = 0

    # ------------------------------------------------------------------ roles
    @staticmethod
    def roles() -> list[dict[str, Any]]:
        return [role.to_dict() for role in ROLES]

    @staticmethod
    def role(role_id: str) -> RoleSpec | None:
        return _ROLE_BY_ID.get(role_id)

    @staticmethod
    def assign_role(intent_id: str, step: dict[str, Any] | None = None) -> str:
        """Deterministically route one plan step to the responsible specialist."""

        step = step or {}
        kind = str(step.get("kind") or "")
        text = " ".join(
            [
                str(intent_id or ""),
                str(step.get("title") or ""),
                str(step.get("action_id") or ""),
                " ".join(str(item) for item in (step.get("capabilities") or ())),
            ]
        ).lower()

        # Verification steps always go to QA unless they are pure probes.
        if kind == "verify":
            return "qa_engineer"

        scores: dict[str, float] = {role.id: 0.0 for role in ROLES}
        for role in ROLES:
            if intent_id and intent_id in role.intents:
                scores[role.id] += 3.0
            for keyword in role.keywords:
                lowered = keyword.lower()
                if not lowered:
                    continue
                if lowered.isascii():
                    # Whole-token match so "port" cannot fire on "report" and
                    # "ui" cannot fire inside "build".
                    if re.search(rf"(?<![a-z0-9_]){re.escape(lowered)}(?![a-z0-9_])", text):
                        scores[role.id] += 1.0
                elif lowered in text:
                    scores[role.id] += 1.0
        # Deterministic priority tie-break: specific roles first, chief last.
        best = max(
            (role.id for role in ROLES if role.id != "chief_orchestrator"),
            key=lambda rid: (scores[rid], -ROLE_IDS.index(rid)),
        )
        if scores[best] > 0:
            return best
        if kind in {"probe", "read"} and ("device." in intent_id or "shizuku" in text or "termux" in text):
            return "android_engineer"
        if kind in {"action", "report"} and intent_id.startswith("project"):
            return "chief_orchestrator"
        return "chief_orchestrator" if intent_id in {"general.chat", ""} else best

    # --------------------------------------------------------------- blackboard
    def _new_id(self) -> str:
        self._sequence += 1
        return f"T{self._sequence}"

    def _active_claim(self, files: Iterable[str], *, exclude: str | None = None) -> TeamTask | None:
        wanted = {item for item in files if item}
        if not wanted:
            return None
        for task in self._tasks:
            if task.id == exclude or task.state not in CLAIM_STATES:
                continue
            if wanted & set(task.files):
                return task
        return None

    def register_task(
        self,
        title: str,
        role: str,
        *,
        step_id: str = "",
        files: Iterable[str] = (),
        depends_on: Iterable[str] = (),
    ) -> TeamTask:
        clean_title = " ".join(str(title or "").split())[:300]
        if not clean_title:
            raise ValueError("task title is required")
        if role not in _ROLE_BY_ID:
            raise ValueError(f"unknown role: {role}")
        clean_files = [str(item).strip() for item in files if str(item).strip()][:24]
        with self._lock:
            task_id = self._new_id()
            task = TeamTask(
                id=task_id,
                title=clean_title,
                role=role,
                step_id=str(step_id or ""),
                depends_on=[str(item) for item in depends_on if str(item)],
                files=clean_files,
                state="PENDING",
            )
            claim = self._active_claim(clean_files)
            if claim is not None:
                task.state = "BLOCKED"
                task.block_reason = f"تعارض فایل با وظیفهٔ {claim.id} ({claim.role})"
                self._record_conflict(task, claim, clean_files)
            else:
                missing = [
                    dep for dep in task.depends_on
                    if dep not in self._by_id or self._by_id[dep].state != "COMPLETED"
                ]
                if missing:
                    task.state = "BLOCKED"
                    task.block_reason = "در انتظار تکمیل وابستگی: " + ", ".join(missing[:4])
            self._tasks.append(task)
            self._by_id[task.id] = task
            if len(self._tasks) > MAX_BOARD_TASKS:
                overflow = self._tasks.pop(0)
                self._by_id.pop(overflow.id, None)
            return task

    def _record_conflict(self, task: TeamTask, claim: TeamTask, files: Iterable[str]) -> None:
        shared = sorted(set(task.files) & set(claim.files))
        self._conflicts.append(
            {
                "at": _now(),
                "task_id": task.id,
                "role": task.role,
                "conflicts_with": claim.id,
                "other_role": claim.role,
                "files": shared,
            }
        )
        if len(self._conflicts) > MAX_CONFLICTS:
            del self._conflicts[: len(self._conflicts) - MAX_CONFLICTS]

    def _unblock(self, task: TeamTask) -> None:
        if task.state != "BLOCKED":
            return
        missing = [
            dep for dep in task.depends_on
            if dep not in self._by_id or self._by_id[dep].state != "COMPLETED"
        ]
        claim = self._active_claim(task.files, exclude=task.id)
        if missing:
            task.block_reason = "در انتظار تکمیل وابستگی: " + ", ".join(missing[:4])
            return
        if claim is not None:
            task.block_reason = f"تعارض فایل با وظیفهٔ {claim.id} ({claim.role})"
            return
        task.state = "PENDING"
        task.block_reason = ""
        task.updated_at = _now()

    def start_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._by_id.get(task_id)
            if task is None:
                return {"ok": False, "error": "وظیفه پیدا نشد"}
            self._unblock(task)
            if task.state == "BLOCKED":
                return {"ok": False, "error": task.block_reason, "task": task.to_dict()}
            if task.state not in {"PENDING", "READY"}:
                return {"ok": False, "error": f"وظیفه در وضعیت {task.state} قابل شروع نیست", "task": task.to_dict()}
            claim = self._active_claim(task.files, exclude=task.id)
            if claim is not None:
                self._record_conflict(task, claim, task.files)
                task.state = "BLOCKED"
                task.block_reason = f"تعارض فایل با وظیفهٔ {claim.id} ({claim.role})"
                return {"ok": False, "error": task.block_reason, "task": task.to_dict()}
            task.state = "IN_PROGRESS"
            task.updated_at = _now()
            return {"ok": True, "task": task.to_dict()}

    def complete_task(self, task_id: str, evidence: list[dict[str, Any]]) -> dict[str, Any]:
        """Complete only with real verified evidence; otherwise stay unverified."""

        with self._lock:
            task = self._by_id.get(task_id)
            if task is None:
                return {"ok": False, "error": "وظیفه پیدا نشد"}
            if task.state in TERMINAL_STATES:
                return {"ok": False, "error": f"وظیفه قبلاً بسته شده است ({task.state})"}
            if task.state not in {"IN_PROGRESS", "AWAITING_VERIFICATION"}:
                return {"ok": False, "error": "وظیفه هنوز شروع نشده است", "task": task.to_dict()}
            ok, reason = evidence_is_valid(evidence)
            if not ok:
                task.state = "AWAITING_VERIFICATION"
                task.block_reason = reason
                task.updated_at = _now()
                return {"ok": False, "error": reason, "task": task.to_dict()}
            for item in evidence:
                if isinstance(item, dict):
                    task.evidence.append(
                        {key: value for key, value in item.items() if key != "secret"}
                    )
            task.state = "COMPLETED"
            task.block_reason = ""
            task.updated_at = _now()
            for candidate in self._tasks:
                self._unblock(candidate)
            return {"ok": True, "task": task.to_dict()}

    def fail_task(self, task_id: str, reason: str) -> dict[str, Any]:
        with self._lock:
            task = self._by_id.get(task_id)
            if task is None:
                return {"ok": False, "error": "وظیفه پیدا نشد"}
            if task.state in TERMINAL_STATES:
                return {"ok": False, "error": f"وظیفه قبلاً بسته شده است ({task.state})"}
            task.state = "FAILED"
            task.block_reason = " ".join(str(reason or "").split())[:300] or "اجرا ناموفق بود"
            task.updated_at = _now()
            return {"ok": True, "task": task.to_dict()}

    # -------------------------------------------------------------- coordination
    def coordinate(
        self,
        plan: Any,
        *,
        persist: bool = False,
        files: Iterable[str] = (),
        extra_text: str = "",
    ) -> dict[str, Any]:
        """Turn one Orchestrator plan into role-assigned, dependency-ordered tasks."""

        steps = list(getattr(plan, "steps", None) or ())
        intent_id = str(getattr(plan, "intent_id", "") or "")
        label = str(getattr(plan, "label", "") or "")
        default_files = tuple(str(item) for item in files if str(item))
        preview = AgentTeam(self.orchestrator, self.registry) if not persist else self
        tasks: list[dict[str, Any]] = []
        previous: str | None = None

        for index, raw_step in enumerate(steps[:24]):
            step = dict(raw_step) if isinstance(raw_step, dict) else {}
            step_id = str(step.get("id") or f"step-{index + 1}")
            title = str(step.get("title") or step_id)
            role = self.assign_role(intent_id, step)
            step_files = default_files or extract_files(title)
            depends = [previous] if previous else []
            task = preview.register_task(
                title,
                role,
                step_id=step_id,
                files=step_files,
                depends_on=depends,
            )
            tasks.append(task.to_dict())
            previous = task.id

        return {
            "intent_id": intent_id,
            "label": label,
            "risk_level": str(getattr(plan, "risk_level", "LOW") or "LOW"),
            "requires_approval": bool(getattr(plan, "requires_approval", False)),
            "persisted": bool(persist),
            "task_count": len(tasks),
            "tasks": tasks,
            "conflicts": [dict(item) for item in preview._conflicts[-12:]],
            "roles_used": sorted({task["role"] for task in tasks}),
            "note": "هماهنگی فقط برنامه‌ریزی می‌کند؛ اجرا همچنان از مسیر ExecutionGateway و تأییدهای Core انجام می‌شود.",
        }

    # ----------------------------------------------------------------- snapshot
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counts: dict[str, int] = {}
            for task in self._tasks:
                counts[task.state] = counts.get(task.state, 0) + 1
            claims = [
                {"task_id": task.id, "role": task.role, "files": list(task.files), "state": task.state}
                for task in self._tasks
                if task.files and task.state in CLAIM_STATES
            ]
            return {
                "state": "ACTIVE" if counts.get("IN_PROGRESS") else "IDLE",
                "roles": self.roles(),
                "role_count": len(ROLES),
                "tasks": [task.to_dict() for task in self._tasks[-80:]],
                "task_count": len(self._tasks),
                "state_counts": counts,
                "file_claims": claims,
                "conflicts": [dict(item) for item in self._conflicts[-20:]],
                "verification_policy": {
                    "completed_requires_core_evidence": True,
                    "evidence_shape": "list of {verified: true, detail|command|source|summary}",
                    "execution_path": "ExecutionGateway + PolicyEngine + ApprovalManager (unchanged)",
                },
            }
