"""Read-only RuntimeSupervisor readiness and first-launch checks.

The process that owns the browser HTTP server is still :mod:`xgpt_os.app` /
``create_app()``; this module does not start a second runtime or a second
backend. It centralizes the checks an installer, the capsule or the owner
needs to know whether this installation is actually ready:

* platform / Android / Termux / capsule identity;
* writable private data directory and the single canonical workspace;
* AI tools and shell/PTY resolve to that exact workspace;
* database health, dashboard bundle and loopback port identity.

Every check reports real observed state (``PASS`` / ``WARN`` / ``FAIL``) and
never mutates files, databases, settings or device permissions. Bootstrap
extraction/startup remains in the existing Android ``RuntimeInstaller`` and
``standalone.py`` paths.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from xgpt_os import __version__


def _platform_name() -> str:
    if os.getenv("XGPT_CAPSULE", "").strip() == "1":
        return "android-capsule"
    if os.getenv("TERMUX_VERSION") or "/com.termux/" in os.getenv("PREFIX", ""):
        return "android-termux"
    if sys.platform.startswith("linux"):
        if Path("/system/build.prop").is_file() and Path("/proc/version").is_file():
            return "android"
        return "linux"
    return sys.platform


class RuntimeSupervisor:
    """Inspection facade over the live app state, not a second supervisor."""

    def __init__(self, settings: Any, state: Any):
        self.settings = settings
        self.state = state

    @staticmethod
    def _check(check_id: str, label: str, status: str, detail: str) -> dict[str, Any]:
        return {
            "id": check_id,
            "label": label,
            "status": status,
            "detail": detail,
        }

    def snapshot(self) -> dict[str, Any]:
        settings = self.settings
        workspace = Path(settings.workspace_dir)
        shell = getattr(self.state, "shell_service", None)
        tools = getattr(self.state, "workspace_tools", None)
        database = getattr(self.state, "database", None)
        checks: list[dict[str, Any]] = []

        platform_name = _platform_name()
        checks.append(
            self._check(
                "platform",
                "پلتفرم اجرا",
                "PASS",
                f"{platform_name} · Python {sys.version.split()[0]}",
            )
        )

        data_dir = Path(settings.data_dir)
        data_writable = data_dir.is_dir() and os.access(data_dir, os.W_OK)
        checks.append(
            self._check(
                "data_dir",
                "پوشهٔ دادهٔ خصوصی",
                "PASS" if data_writable else "FAIL",
                f"{data_dir} ({'نوشتنی' if data_writable else 'ناموجود یا فقط‌خواندنی'})",
            )
        )

        shell_root: Path | None = None
        if shell is not None:
            try:
                shell_root = Path(shell.workspace_path()).resolve()
            except OSError:
                shell_root = None
        ai_root = Path(tools.root).resolve() if tools is not None else None
        shared = shell_root is not None and ai_root is not None and shell_root == ai_root
        workspace_ok = workspace.is_dir() and os.access(workspace, os.W_OK)
        checks.append(
            self._check(
                "workspace",
                "فضای کار مشترک",
                "PASS" if shared and workspace_ok else "FAIL",
                f"{workspace} · AI={'مشترک' if shared else 'جدا'} · "
                f"{'نوشتنی' if workspace_ok else 'ناموجود یا فقط‌خواندنی'}",
            )
        )

        db_ok = bool(database.health()) if database is not None else False
        checks.append(
            self._check(
                "database",
                "پایگاه‌داده",
                "PASS" if db_ok else "FAIL",
                str(getattr(settings, "database_path", "SQLite")),
            )
        )

        frontend_index = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "index.html"
        frontend_ok = frontend_index.is_file()
        checks.append(
            self._check(
                "dashboard",
                "داشبورد تک‌صفحه‌ای",
                "PASS" if frontend_ok else "WARN",
                str(frontend_index) if frontend_ok else "بستهٔ dist پیدا نشد (حالت توسعه)",
            )
        )

        port = int(getattr(settings, "port", 0) or 0)
        loopback = getattr(settings, "host", "") in {"127.0.0.1", "localhost", "::1"}
        checks.append(
            self._check(
                "bind",
                "اتصال Loopback",
                "PASS" if loopback and 0 < port <= 65535 else "FAIL",
                f"{settings.host}:{port}",
            )
        )

        environment = getattr(self.state, "environment", None)
        linux: dict[str, Any]
        if environment is not None and hasattr(environment, "linux_runtime_plan"):
            try:
                linux = environment.linux_runtime_plan()
            except Exception:  # noqa: BLE001 - readiness must stay observable
                linux = {"profile": "unknown", "ready": False, "reason": "بررسی لینوکس ناموفق بود"}
        else:
            linux = {"profile": "unknown", "ready": False, "reason": "مدیر محیط در دسترس نیست"}
        checks.append(
            self._check(
                "linux",
                "محیط لینوکس (Debian-first)",
                "PASS" if linux.get("ready") else "WARN",
                f"{linux.get('profile', 'unknown')} · {linux.get('reason', '')}".strip(" ·"),
            )
        )

        critical = [item for item in checks if item["id"] in {"data_dir", "workspace", "database", "bind"}]
        ready = all(item["status"] == "PASS" for item in critical)
        return {
            "service": "xgpt-os",
            "version": __version__,
            "platform": platform_name,
            "ready": ready,
            "state": "READY" if ready else "NOT_READY",
            "workspace": str(workspace),
            "linux": linux,
            "checks": checks,
            "bootstrap": {
                "owner": "Android RuntimeInstaller + xgpt_os.app:create_app",
                "mode": "bundled" if os.getenv("XGPT_CAPSULE", "").strip() == "1" else "host",
                "read_only_checks": True,
            },
        }
