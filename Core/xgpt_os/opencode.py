"""Read-only status adapter for an OpenCode server.

XGPT does not shell into OpenCode and does not expose OpenCode credentials. This
adapter reads the local service state file, verifies the recorded PID, and uses
loopback HTTP only for health/auth/catalog evidence.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


class OpenCodeStatus:
    """Probe the real OpenCode backend without printing or storing secrets."""

    DEFAULT_STATE_FILES = ("service.json", "service-stable.json")

    def __init__(
        self,
        state_path: Path | None = None,
        cache_seconds: float = 8.0,
        probe_legacy: bool = True,
    ):
        self._state_dir = Path.home() / ".local/state/opencode"
        self._explicit_state_path = state_path is not None
        self._state_candidates = [
            state_path
            if state_path is not None
            else self._state_dir / name
            for name in self.DEFAULT_STATE_FILES
        ]
        # Kept for callers/tests that inspect the configured default path.
        # The real file is resolved per probe: OpenCode 2.5 writes service.json
        # while older releases wrote service-stable.json, and a stale file may
        # still exist next to the live one.
        self.state_path = self._state_candidates[0]
        self.cache_seconds = max(0.0, cache_seconds)
        self.probe_legacy = probe_legacy
        self._cache: tuple[float, dict[str, Any]] | None = None

    def _resolve_state_path(self, binary: str | None) -> Path:
        """Pick the live OpenCode service state, preferring an alive PID.

        An explicit ``state_path`` always wins (tests and callers that pin a
        file). Otherwise ``service.json`` (OpenCode >= 2.5) is preferred over
        the legacy ``service-stable.json``; if both exist, the candidate whose
        recorded PID is actually running wins so a dead stale file can never
        hide the live daemon.
        """

        if self._explicit_state_path or self.state_path != self._state_candidates[0]:
            # Explicit constructor path, or a caller/test assigning state_path
            # after construction, always wins.
            return self.state_path
        existing = [path for path in self._state_candidates if path.is_file()]
        if not existing:
            return self._state_candidates[0]
        parsed: dict[Path, dict[str, Any]] = {}
        for path in existing:
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(value, dict):
                parsed[path] = value
        for path in existing:
            state = parsed.get(path)
            if state is not None and self._process_alive(state.get("pid"), binary):
                return path
        for path in existing:
            if path in parsed:
                return path
        return existing[0]

    def snapshot(self, fresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not fresh
            and self._cache is not None
            and now - self._cache[0] < self.cache_seconds
        ):
            return self._cache[1]
        report = self._probe()
        self._cache = (now, report)
        return report

    def _probe(self) -> dict[str, Any]:
        binary = shutil.which("opencode")
        state_path = self._resolve_state_path(binary)
        report: dict[str, Any] = {
            "state": "NO_SERVICE_STATE",
            "installed": binary is not None,
            "binary_path": binary,
            "state_path": str(state_path),
            "integration": "typed tools only; XGPT never shells into OpenCode",
            "backend": {
                "url": None,
                "connect_url": None,
                "bind_all": False,
                "port": None,
                "pid": None,
                "process_alive": False,
                "version": None,
                "health_state": "UNKNOWN",
                "health_http_status": None,
                "auth_required": False,
                "authenticated": False,
                "models_count": None,
                "first_catalog_model": None,
            },
            "legacy_port_41814": {"reachable": False, "checked": False},
            "supervisor": {
                "runit_service": False,
                "scope": "OpenCode self-daemonizes; XGPT does not supervise it",
            },
        }
        if not state_path.is_file():
            return report
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report["state"] = "INVALID_SERVICE_STATE"
            return report
        if not isinstance(state, dict):
            report["state"] = "INVALID_SERVICE_STATE"
            return report

        url = str(state.get("url") or "")
        parsed = urlsplit(url)
        # OpenCode writes its *bind* address into the state file. `0.0.0.0` is a
        # listen-all address, not a remote target: connecting through loopback
        # is safe and is the only thing we do here. Record the fact so the
        # dashboard can still warn about the service's own binding.
        bind_all = parsed.hostname in {"0.0.0.0", "::"}
        connect_host = "127.0.0.1" if parsed.hostname == "0.0.0.0" else (
            "[::1]" if parsed.hostname == "::" else parsed.hostname
        )
        allowed_hosts = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "::"}
        backend = report["backend"]
        backend["url"] = url
        backend["bind_all"] = bind_all
        backend["port"] = parsed.port
        backend["pid"] = state.get("pid")
        backend["version"] = state.get("version")
        backend["process_alive"] = self._process_alive(state.get("pid"), binary)
        password = str(state.get("password") or "")
        backend["auth_required"] = bool(password)
        if parsed.hostname not in allowed_hosts or not parsed.scheme == "http":
            report["state"] = "UNSAFE_SERVICE_URL"
            return report
        connect_url = (
            f"http://{connect_host}:{parsed.port}" if parsed.port else f"http://{connect_host}"
        )
        backend["connect_url"] = connect_url

        try:
            with httpx.Client(
                base_url=connect_url,
                auth=("opencode", password) if password else None,
                timeout=2.5,
                headers={"Origin": connect_url},
            ) as client:
                health = client.get("/healthz")
                backend["health_http_status"] = health.status_code
                backend["health_state"] = "OK" if health.status_code == 200 else "HTTP_ERROR"
                if health.status_code == 200:
                    info = client.get("/api/info")
                    backend["authenticated"] = info.status_code == 200
                    if info.status_code == 200:
                        payload = info.json()
                        if isinstance(payload, dict) and payload.get("version"):
                            backend["version"] = str(payload["version"])
                    models = client.get("/api/model")
                    if models.status_code == 200:
                        payload = models.json()
                        data = payload.get("data") if isinstance(payload, dict) else None
                        if isinstance(data, list):
                            backend["models_count"] = len(data)
                            if data and isinstance(data[0], dict) and data[0].get("id"):
                                backend["first_catalog_model"] = str(data[0]["id"])
        except Exception as error:  # network failure must stay a status, not a crash
            backend["health_state"] = "UNREACHABLE"
            backend["probe_error"] = type(error).__name__

        if self.probe_legacy:
            report["legacy_port_41814"] = self._probe_legacy_port()
        svdir = Path(os.environ.get("SVDIR", "/data/data/com.termux/files/usr/var/service"))
        report["supervisor"]["runit_service"] = (svdir / "opencode").exists()
        if backend["health_state"] == "OK" and backend["authenticated"]:
            report["state"] = "AVAILABLE"
        elif backend["process_alive"]:
            report["state"] = "DEGRADED"
        else:
            report["state"] = "UNREACHABLE"
        return report

    @staticmethod
    def _process_alive(pid: Any, binary: str | None) -> bool:
        try:
            cmdline = Path("/proc", str(int(pid)), "cmdline").read_bytes()
        except (OSError, TypeError, ValueError):
            return False
        command = cmdline.replace(b"\0", b" ").decode("utf-8", errors="replace").lower()
        return "opencode" in command and "serve" in command and bool(binary)

    @staticmethod
    def _probe_legacy_port() -> dict[str, Any]:
        result: dict[str, Any] = {"reachable": False, "checked": True}
        try:
            response = httpx.get(
                "http://127.0.0.1:41814/healthz", timeout=1.0, headers={"Origin": "http://127.0.0.1:41814"}
            )
            result["reachable"] = response.status_code == 200
            result["http_status"] = response.status_code
        except Exception:
            result["http_status"] = None
        return result
