from __future__ import annotations

import os
from typing import Any

from xgpt_os import runtime as runtime_module
from xgpt_os.runtime import ServiceInfo, detect_runtime


def test_health_payload_is_authoritative_when_proc_cmdline_is_hidden(
    app: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(runtime_module, "is_xgpt_process", lambda pid: False)
    health = {
        "service": "xgpt-os",
        "status": "ok",
        "version": "0.3.0",
        "pid": os.getpid(),
    }
    info = detect_runtime(
        app.state.settings,
        health=health,
        pid_file=None,
        service=ServiceInfo(manager="none", state="not-installed"),
    )
    assert info.pid == os.getpid()
    assert info.pid_source == "health"
    assert info.state == "RUNNING"
    assert info.backend in {"embedded", "termux", "proot", "local"}


def test_backend_is_derived_from_the_live_command(app: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime_module, "is_xgpt_process", lambda pid: True)
    monkeypatch.setattr(
        runtime_module,
        "read_cmdline",
        lambda pid: "/data/app/.../lib/python3.14 standalone.py --serve",
    )
    health = {"service": "xgpt-os", "status": "ok", "version": "0.3.0", "pid": os.getpid()}
    info = detect_runtime(
        app.state.settings,
        health=health,
        pid_file=None,
        service=ServiceInfo(manager="none", state="not-installed"),
    )
    assert info.backend == "embedded"
    payload = info.as_dict()
    assert payload["backend"] == "embedded"
