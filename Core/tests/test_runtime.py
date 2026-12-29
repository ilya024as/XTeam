"""Runtime detection: precise, reconciled, and safe against recycled PIDs."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os import launcher, runtime
from xgpt_os.config import Settings


def test_is_xgpt_process_requires_both_identity_and_runtime_command(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)
    monkeypatch.setattr(
        runtime,
        "read_cmdline",
        lambda _pid: "/data/.../python -m xgpt_os.launcher serve",
    )
    assert runtime.is_xgpt_process(4242) is True

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m pytest -q")
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "process_alive", lambda _pid: False)
    assert runtime.is_xgpt_process(4242) is False


def test_detect_service_parses_runit_status(monkeypatch: Any, tmp_path: Path) -> None:
    service_dir = tmp_path / "xgpt"
    service_dir.mkdir()
    monkeypatch.setattr(runtime, "_runit_service_dir", lambda _name: service_dir)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/usr/bin/sv" if name == "sv" else None)

    class Result:
        stdout = "run: xgpt: (pid 30982) 632s; run: log: (pid 30981) 632s"
        stderr = ""
        returncode = 0

    monkeypatch.setattr(runtime, "_run", lambda _cmd, **_kw: Result())
    info = runtime.detect_service()
    assert info.manager == "runit"
    assert info.state == "running"
    assert info.pid == 30982
    assert info.uptime_seconds == 632.0

    class Down:
        stdout = "down: xgpt: 12s, normally up"
        stderr = ""
        returncode = 0

    monkeypatch.setattr(runtime, "_run", lambda _cmd, **_kw: Down())
    assert runtime.detect_service().state == "stopped"


def test_detect_runtime_reports_stopped_without_any_source(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "STOPPED"
    assert info.pid is None
    assert info.mode == "none"


def test_detect_runtime_flags_a_foreign_port_owner(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: True)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "FOREIGN"
    assert any("XGPT API" in warning for warning in info.warnings)


def test_process_state_detects_a_stopped_runtime_from_proc(monkeypatch: Any, tmp_path: Path) -> None:
    stat = tmp_path / "stat"
    # A command name may itself contain ')'; the state must come after the
    # final closing parenthesis, not from a naive whitespace split.
    stat.write_text("4242 (xgpt) odd (name) T 1 1 1", encoding="utf-8")
    monkeypatch.setattr(runtime, "_proc", lambda _pid, _name: stat)
    assert runtime.process_state(4242) == "T"
    assert runtime.is_process_stopped(4242) is True

    stat.write_text("4242 (xgpt serve) S 1 1 1", encoding="utf-8")
    assert runtime.process_state(4242) == "S"
    assert runtime.is_process_stopped(4242) is False


def test_detect_runtime_marks_stopped_xgpt_as_stale_not_foreign(monkeypatch: Any) -> None:
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [4242])
    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m xgpt_os serve")
    monkeypatch.setattr(runtime, "is_process_stopped", lambda pid: pid == 4242)
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: True)
    info = runtime.detect_runtime(Settings(), pid_file=None)
    assert info.state == "STALE"
    assert info.pid == 4242
    assert any("stopped by SIGSTOP" in warning for warning in info.warnings)
    assert not any("did not answer as an XGPT API" in warning for warning in info.warnings)


def test_detect_runtime_trusts_health_pid_and_reports_service_mode(monkeypatch: Any) -> None:
    service = runtime.ServiceInfo(manager="runit", state="running", pid=30982)
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda pid: pid == 30982)
    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "python -m xgpt_os.launcher serve")
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    info = runtime.detect_runtime(
        Settings(),
        health={"status": "ok", "version": runtime.__version__, "pid": 30982, "uptime_seconds": 12.5},
        pid_file=None,
        service=service,
    )
    assert info.state == "RUNNING"
    assert info.mode == "service"
    assert info.pid == 30982
    assert info.pid_source == "health"
    assert info.uptime_seconds == 12.5
    assert info.warnings == []


def test_detect_runtime_marks_stale_pid_file(monkeypatch: Any, tmp_path: Path) -> None:
    pid_file = tmp_path / ".xgpt-runtime.pid"
    pid_file.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)
    monkeypatch.setattr(runtime, "process_alive", lambda _pid: False)
    info = runtime.detect_runtime(Settings(), pid_file=pid_file)
    assert info.state == "STOPPED"
    assert any("999999" in artifact for artifact in info.stale_artifacts)


def test_launcher_find_running_pid_never_trusts_a_recycled_pid(
    monkeypatch: Any, tmp_path: Path
) -> None:
    pid_file = tmp_path / ".xgpt-runtime.pid"
    # A PID that belongs to this pytest process, not to an XGPT runtime.
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    monkeypatch.setattr(launcher, "PID_FILE", pid_file)
    monkeypatch.setattr(launcher, "_load_settings", Settings)
    monkeypatch.setattr(runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda **_kw: [])
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_kw: False)

    assert launcher._find_running_pid() is None
    assert not pid_file.exists()


def test_launcher_stop_runtime_refuses_to_signal_a_non_xgpt_pid(monkeypatch: Any) -> None:
    monkeypatch.setattr(launcher, "_find_running_pid", lambda: 4242)
    monkeypatch.setattr(launcher, "_termux_wake_lock", lambda _enable: True)
    monkeypatch.setattr(launcher, "_NotificationWatchdog_clear", lambda: None)
    monkeypatch.setattr(runtime, "service_action", lambda *_a, **_kw: False)
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda _pid: False)
    monkeypatch.setattr(launcher, "_clear_pid", lambda: None)

    def fail_kill(*_args: Any) -> None:
        raise AssertionError("must not signal a recycled PID")

    monkeypatch.setattr(launcher.os, "kill", fail_kill)
    assert launcher._stop_runtime() is True


def test_health_endpoint_reports_runtime_identity(client: TestClient) -> None:
    payload = client.get("/api/v1/health").json()
    assert payload["service"] == "xgpt-os"
    assert isinstance(payload["pid"], int)
    assert payload["pid"] > 0
    assert payload["uptime_seconds"] >= 0
    assert payload["mode"] in {"service", "daemon", "foreground", "external"}
    assert "supervisor" in payload


def test_runtime_endpoint_requires_session(client: TestClient) -> None:
    assert client.get("/api/v1/runtime").status_code == 401


def test_system_endpoint_reports_a_reconciled_runtime(
    client: TestClient, authenticated: Any
) -> None:
    headers = authenticated()
    payload = client.get("/api/v1/system", headers=headers).json()
    runtime_info = payload["runtime"]
    assert runtime_info["state"] in {"RUNNING", "DEGRADED"}
    assert runtime_info["port"] == 41813
    assert "service" in runtime_info
    assert isinstance(runtime_info["warnings"], list)


def test_system_endpoint_derives_state_instead_of_printing_literals(
    app_factory: Any,
) -> None:
    app = app_factory()
    with TestClient(app) as client:
        headers = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": "http://testserver"},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert headers.status_code == 200, headers.text
        auth = {
            "Origin": "http://testserver",
            "X-CSRF-Token": client.cookies.get("xgpt_csrf"),
        }
        payload = client.get("/api/v1/system", headers=auth).json()

    # No mission has run, so the in-process supervisor is idle, not "RUNNING".
    assert payload["supervisor"]["state"] == "IDLE"
    assert payload["supervisor"]["active_tasks"] == 0
    assert payload["api"]["state"] == "SERVING"
    assert payload["api"]["origin_policy"] == "strict"
    assert payload["api"]["remote_binding"] is False
    assert payload["policy"]["state"] == "ACTIVE"
    assert payload["policy"]["registered_actions"] == len(
        payload["execution_gateway"]["registered_actions"]
    )


def test_run_server_loads_core_env_before_starting(monkeypatch: Any) -> None:
    import dotenv
    import uvicorn

    from xgpt_os import server

    loaded: list[Path] = []
    started: list[dict[str, Any]] = []
    monkeypatch.setattr(
        dotenv, "load_dotenv", lambda path, override=False: loaded.append(Path(path))
    )
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **kw: started.append(kw))
    monkeypatch.setattr(server.Settings, "from_env", classmethod(lambda _cls: Settings()))

    server.run_server()

    assert loaded and loaded[0].name == ".env"
    assert started and started[0]["port"] == 41813


def test_shell_or_tool_mentioning_xgpt_is_not_a_runtime(monkeypatch: Any) -> None:
    """A recycled PID whose command line merely mentions the project is safe."""

    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)

    monkeypatch.setattr(
        runtime,
        "read_cmdline",
        lambda _pid: "zsh -c cd /home/XGPT && grep -n xgpt_os launcher.py serve",
    )
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "grep -rn xgpt_os launcher.py")
    assert runtime.is_xgpt_process(4242) is False

    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: "/usr/bin/env python3 -m xgpt_os serve")
    assert runtime.is_xgpt_process(4242) is True


@pytest.mark.parametrize(
    "verb",
    [
        "update",
        "autoupdate",
        "verify",
        "restart",
        "stop",
        "status",
        "runtime",
        "repair",
        "backup",
        "logs",
        "open",
        "pairing-code",
    ],
)
def test_a_one_shot_launcher_command_is_never_the_runtime(
    monkeypatch: Any, verb: str
) -> None:
    """An update in progress must not be killed as a "duplicate runtime".

    ``Xgpt`` execs ``python -m xgpt_os.launcher <verb>``. The updater therefore
    matched the old identity+runtime-token test, and ``detect_runtime``'s
    ``/proc`` scan fallback could return it as the runtime while the supervisor
    was between processes. ``_stop_runtime`` then sent it SIGTERM: an
    auto-update ended with ``exit=143`` in its activation stage.
    """

    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)
    monkeypatch.setattr(
        runtime, "read_cmdline", lambda _pid: f"/data/.../python -m xgpt_os.launcher {verb}"
    )
    assert runtime.is_xgpt_process(4242) is False


@pytest.mark.parametrize(
    "cmdline",
    [
        "/data/.../python -m xgpt_os.launcher serve",
        "/data/.../python -m xgpt_os.launcher dashboard --daemon",
        "/data/.../python -m xgpt_os.launcher --daemon --no-browser",
        "/data/.../python -m xgpt_os.launcher",
        "/data/.../python -m xgpt_os.server",
    ],
)
def test_every_server_form_is_still_the_runtime(monkeypatch: Any, cmdline: str) -> None:
    monkeypatch.setattr(runtime, "process_alive", lambda _pid: True)
    monkeypatch.setattr(runtime, "read_cmdline", lambda _pid: cmdline)
    assert runtime.is_xgpt_process(4242) is True


def test_stale_pid_artifact_is_cleaned_when_health_is_authoritative(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from types import SimpleNamespace

    from xgpt_os import runtime

    pid_file = tmp_path / "xgpt.pid"
    dead_pid = 999999
    live_pid = 1234
    pid_file.write_text(str(dead_pid), encoding="utf-8")
    monkeypatch.setattr(runtime, "read_pid_file", lambda _p: dead_pid)
    monkeypatch.setattr(runtime, "process_alive", lambda pid: pid == live_pid)
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda pid: True)
    monkeypatch.setattr(runtime, "read_cmdline", lambda pid: "python -m xgpt_os serve")
    monkeypatch.setattr(runtime, "is_process_stopped", lambda pid: False)
    monkeypatch.setattr(runtime, "detect_service", lambda *a, **k: runtime.ServiceInfo())
    monkeypatch.setattr(runtime, "scan_xgpt_pids", lambda *a, **k: [live_pid])
    monkeypatch.setattr(runtime, "port_is_open", lambda *a, **k: True)

    info = runtime.detect_runtime(
        SimpleNamespace(host="127.0.0.1", port=41813),
        health={"service": "xgpt-os", "status": "ok", "pid": live_pid, "version": "0.3.0"},
        pid_file=pid_file,
        clean_stale_pid_file=True,
    )
    assert info.pid == live_pid
    assert not pid_file.exists()
    assert info.stale_artifacts == []


def test_explicit_runit_stop_writes_boot_respecting_down_marker(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """`Xgpt stop` must survive a reboot instead of auto-starting again."""
    service_dir = tmp_path / "xgpt"
    service_dir.mkdir()
    calls: list[list[str]] = []
    monkeypatch.setattr(runtime, "_runit_service_dir", lambda _name: service_dir)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/usr/bin/sv" if name == "sv" else None)
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *a, **k: runtime.ServiceInfo(manager="runit", name="xgpt", state="running"),
    )
    monkeypatch.setattr(
        runtime,
        "_run",
        lambda argv: calls.append(argv)
        or type("R", (), {"stdout": "", "stderr": "", "returncode": 0})(),
    )

    assert runtime.service_action("down") is True
    assert (service_dir / "down").exists()
    assert calls[-1] == ["/usr/bin/sv", "down", "xgpt"]

    assert runtime.service_action("up") is True
    assert not (service_dir / "down").exists()
    assert calls[-1] == ["/usr/bin/sv", "up", "xgpt"]

    (service_dir / "down").write_text("", encoding="utf-8")
    assert runtime.service_action("restart") is True
    assert not (service_dir / "down").exists()


def test_service_action_reports_the_supervisor_exit_status(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """A failing `sv up` must not be reported as a successful start.

    ``service_action`` used to return True for any completed subprocess, so the
    API could only ever say "started". The boolean stays (the launcher's
    fallback logic depends on it) but it now follows the real exit status, and
    ``service_action_report`` carries the reason for the API.
    """
    service_dir = tmp_path / "xgpt"
    service_dir.mkdir()
    monkeypatch.setattr(runtime, "_runit_service_dir", lambda _name: service_dir)
    monkeypatch.setattr(
        runtime.shutil, "which", lambda name: "/usr/bin/sv" if name == "sv" else None
    )
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *a, **k: runtime.ServiceInfo(manager="runit", name="xgpt", state="running"),
    )
    monkeypatch.setattr(
        runtime,
        "_run",
        lambda argv: type(
            "R", (), {"stdout": "", "stderr": "fail: xgpt: unable to change to service directory", "returncode": 1}
        )(),
    )

    report = runtime.service_action_report("up")
    assert report.ok is False
    assert report.reason == "exit:1"
    assert report.returncode == 1
    assert report.detail == "service_action.up.exit:1"
    assert runtime.service_action("up") is False

    monkeypatch.setattr(
        runtime,
        "_run",
        lambda argv: type("R", (), {"stdout": "", "stderr": "", "returncode": 0})(),
    )
    report = runtime.service_action_report("up")
    assert report.ok is True
    assert report.reason == "ok"
    assert runtime.service_action("up") is True


def test_service_action_reports_an_unmanaged_runtime_honestly(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *a, **k: runtime.ServiceInfo(manager="none", name="xgpt", state="not-installed"),
    )
    report = runtime.service_action_report("up")
    assert report.ok is False
    assert report.reason == "unmanaged"
    assert report.detail == "service_action.up.unmanaged"
    with pytest.raises(ValueError):
        runtime.service_action_report("explode")


def test_runit_service_dir_honours_isolation_override(monkeypatch: Any, tmp_path: Path) -> None:
    services = tmp_path / "services"
    (services / "xgpt").mkdir(parents=True)
    monkeypatch.setenv("XGPT_RUNIT_SERVICE_DIR", str(services))
    monkeypatch.setenv("PREFIX", "/nonexistent/prefix")
    assert runtime._runit_service_dir("xgpt") == services / "xgpt"
    assert runtime._runit_service_dir("other") is None


def _runit(monkeypatch: Any, tmp_path: Path) -> None:
    service_dir = tmp_path / "xgpt"
    service_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(runtime, "_runit_service_dir", lambda _name: service_dir)
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *_a, **_kw: runtime.ServiceInfo(manager="runit", state="running", pid=1),
    )


def test_schedule_service_action_detaches_a_delayed_restart(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """`sv restart` must not run inside the request that asked for it.

    Running it inline kills the process before it can answer, which is why the
    route reports "restarting" and the page polls health for the real outcome.
    The detached helper is the real ``_detached_restart`` (divergence-aware),
    spawned with a path bootstrap — not an opaque shell string.
    """
    _runit(monkeypatch, tmp_path)
    monkeypatch.setattr(
        runtime.shutil, "which", lambda name: "/usr/bin/sv" if name == "sv" else None
    )
    captured: list[list[str]] = []
    monkeypatch.setattr(
        runtime, "_spawn_detached", lambda argv: captured.append(argv) or True
    )

    result = runtime.schedule_service_action("restart", "xgpt")

    assert result.scheduled is True
    assert result.reason == "scheduled"
    assert result.detail == "service_action.restart.scheduled"
    assert len(captured) == 1
    argv = captured[0]
    assert argv[0] == runtime.sys.executable
    assert argv[1] == "-c"
    assert "_detached_restart" in argv[2]
    assert argv[3] == "1.50"
    assert argv[5].isdigit()
    assert argv[6] == "/usr/bin/sv"
    assert argv[7] == "xgpt"


def test_schedule_service_action_clears_a_down_marker(
    monkeypatch: Any, tmp_path: Path
) -> None:
    _runit(monkeypatch, tmp_path)
    marker = tmp_path / "xgpt" / "down"
    marker.write_text("", encoding="utf-8")
    monkeypatch.setattr(runtime.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(runtime, "_spawn_detached", lambda _argv: True)

    assert runtime.schedule_service_action("restart", "xgpt").scheduled is True
    assert not marker.exists()


def test_schedule_service_action_refuses_without_a_supervisor(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        runtime, "detect_service", lambda *_a, **_kw: runtime.ServiceInfo()
    )
    result = runtime.schedule_service_action("restart", "xgpt")
    assert result.scheduled is False
    assert result.reason == "unmanaged"
    assert result.detail == "service_action.restart.unmanaged"


def test_schedule_service_action_refuses_a_non_runit_manager(
    monkeypatch: Any,
) -> None:
    """Only runit is exercised end to end; do not pretend on another manager."""
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *_a, **_kw: runtime.ServiceInfo(manager="systemd", state="running"),
    )
    result = runtime.schedule_service_action("restart", "xgpt")
    assert result.scheduled is False
    assert result.reason == "unmanaged"


def test_schedule_service_action_reports_a_missing_command(
    monkeypatch: Any, tmp_path: Path
) -> None:
    _runit(monkeypatch, tmp_path)
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: None)
    result = runtime.schedule_service_action("restart", "xgpt")
    assert result.scheduled is False
    assert result.reason == "no_command"


def test_schedule_service_action_reports_a_spawn_error(
    monkeypatch: Any, tmp_path: Path
) -> None:
    _runit(monkeypatch, tmp_path)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(runtime, "_spawn_detached", lambda _argv: False)
    result = runtime.schedule_service_action("restart", "xgpt")
    assert result.scheduled is False
    assert result.reason == "spawn_error"


def _diverged_setup(
    monkeypatch: Any, *, health_owner: int | None, service_pid: int | None, verified: bool
) -> list[int]:
    """Fake the three divergence facts; record every signal sent."""
    sent: list[int] = []
    monkeypatch.setattr(runtime, "health_pid", lambda *_a, **_k: health_owner)
    monkeypatch.setattr(
        runtime,
        "detect_service",
        lambda *_a, **_k: runtime.ServiceInfo(
            manager="runit", state="running", pid=service_pid
        ),
    )
    monkeypatch.setattr(runtime, "is_xgpt_process", lambda _pid: verified)
    monkeypatch.setattr(runtime.os, "kill", lambda pid, _sig: sent.append(pid))
    monkeypatch.setattr(runtime, "port_is_open", lambda *_a, **_k: False)
    return sent


def test_stop_diverged_owner_terms_only_a_proven_divergence(
    monkeypatch: Any,
) -> None:
    """The observed race: daemon owns the port, runit supervises another pid.

    ``sv restart`` alone restarts the supervised child, which refuses to bind
    and loops. The owner may be signalled only when health advertises it, the
    supervisor names a different pid, and its cmdline is positively XGPT.
    """
    sent = _diverged_setup(
        monkeypatch, health_owner=4242, service_pid=4100, verified=True
    )
    assert runtime.stop_diverged_runtime_owner("127.0.0.1", 41813) == 4242
    assert sent == [4242]


def test_stop_diverged_owner_never_signals_without_proof(monkeypatch: Any) -> None:
    # Same pid: the supervisor owns the serving process — nothing to heal.
    sent = _diverged_setup(
        monkeypatch, health_owner=4100, service_pid=4100, verified=True
    )
    assert runtime.stop_diverged_runtime_owner("127.0.0.1", 41813) is None
    assert sent == []

    # Supervisor pid unknown: divergence cannot be proven — leave it alone.
    sent = _diverged_setup(
        monkeypatch, health_owner=4242, service_pid=None, verified=True
    )
    assert runtime.stop_diverged_runtime_owner("127.0.0.1", 41813) is None
    assert sent == []

    # Cmdline not positively XGPT (recycled pid): never signal a guess.
    sent = _diverged_setup(
        monkeypatch, health_owner=4242, service_pid=4100, verified=False
    )
    assert runtime.stop_diverged_runtime_owner("127.0.0.1", 41813) is None
    assert sent == []

    # No health answer: no owner, no signal.
    sent = _diverged_setup(
        monkeypatch, health_owner=None, service_pid=4100, verified=True
    )
    assert runtime.stop_diverged_runtime_owner("127.0.0.1", 41813) is None
    assert sent == []


def test_detached_restart_heals_divergence_then_execs_sv(monkeypatch: Any) -> None:
    """The detached helper stops the diverged owner, then becomes `sv restart`."""
    calls: list[tuple] = []
    monkeypatch.setattr(runtime.time, "sleep", lambda _s: calls.append(("sleep", _s)))
    monkeypatch.setattr(
        runtime,
        "stop_diverged_runtime_owner",
        lambda host, port: calls.append(("heal", host, port)),
    )
    monkeypatch.setattr(
        runtime.os, "execv", lambda path, argv: calls.append(("execv", path, tuple(argv)))
    )

    runtime._detached_restart(["1.50", "127.0.0.1", "41813", "/usr/bin/sv", "xgpt"])

    assert calls == [
        ("sleep", 1.5),
        ("heal", "127.0.0.1", 41813),
        ("execv", "/usr/bin/sv", ("/usr/bin/sv", "restart", "xgpt")),
    ]


def test_spawn_detached_starts_a_new_session(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    class Popen:
        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            seen["argv"] = argv
            seen.update(kwargs)

    monkeypatch.setattr(runtime.subprocess, "Popen", Popen)
    assert runtime._spawn_detached(["/usr/bin/sh", "-c", "true"]) is True
    assert seen["argv"] == ["/usr/bin/sh", "-c", "true"]
    assert seen["start_new_session"] is True
    assert seen["stdin"] is runtime.subprocess.DEVNULL


def test_spawn_detached_reports_os_error(monkeypatch: Any) -> None:
    def boom(*_a: Any, **_kw: Any) -> None:
        raise OSError("no fork for you")

    monkeypatch.setattr(runtime.subprocess, "Popen", boom)
    assert runtime._spawn_detached(["/usr/bin/sh", "-c", "true"]) is False
