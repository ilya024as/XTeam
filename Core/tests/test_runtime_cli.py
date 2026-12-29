"""Tests for the read-first XGPT runtime inventory / safe prune command."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xgpt_os import launcher

CANONICAL = 1000
EXTRA = 2001


class SettingsStub:
    host = "127.0.0.1"
    port = 41813


HEALTH = {
    "service": "xgpt-os",
    "pid": CANONICAL,
    "version": "0.3.0",
    "commit": "abc123",
    "mode": "service",
}


@dataclass
class Service:
    name: str = "xgpt"
    manager: str = "runit"
    state: str = "running"
    pid: int = CANONICAL
    managed: bool = True


def setup(
    monkeypatch: Any, tmp_path: Path, pids: list[int], *, extra_verified: bool = True
) -> list[int]:
    killed: list[int] = []
    monkeypatch.setattr(launcher, "PID_FILE", tmp_path / ".xgpt-runtime.pid")
    monkeypatch.setattr(launcher, "probe_health", lambda *a, **k: dict(HEALTH))
    monkeypatch.setattr(launcher.runtime_state, "detect_service", lambda *a, **k: Service())
    monkeypatch.setattr(launcher.runtime_state, "read_pid_file", lambda *a, **k: CANONICAL)
    monkeypatch.setattr(launcher.runtime_state, "scan_xgpt_pids", lambda *a, **k: list(pids))
    monkeypatch.setattr(launcher.runtime_state, "port_is_open", lambda *a, **k: True)
    monkeypatch.setattr(
        launcher.runtime_state, "read_cmdline", lambda pid: f"python -m xgpt_os serve {pid}"
    )
    monkeypatch.setattr(launcher.runtime_state, "process_state", lambda pid: "S")
    monkeypatch.setattr(launcher.runtime_state, "is_process_stopped", lambda pid: False)
    monkeypatch.setattr(
        launcher.runtime_state,
        "is_xgpt_process",
        lambda pid: pid == CANONICAL or (extra_verified and pid == EXTRA),
    )
    alive = set(pids)

    def kill(pid: int, sig: int) -> None:
        killed.append(pid)
        alive.discard(pid)

    monkeypatch.setattr(launcher.os, "kill", kill)
    monkeypatch.setattr(
        launcher.runtime_state, "process_alive", lambda pid: pid in alive
    )
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)
    return killed


def test_inventory_marks_canonical_and_read_only(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    killed = setup(monkeypatch, tmp_path, [CANONICAL])
    settings = SettingsStub()
    assert launcher._cmd_runtime(settings, "inventory") == 0
    out = capsys.readouterr().out
    assert "XGPT runtime inventory" in out
    assert f"PID {CANONICAL}" in out
    assert "CANONICAL" in out
    assert "No extra XGPT runtime" in out
    assert killed == []


def test_prune_dry_run_signals_nothing(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    killed = setup(monkeypatch, tmp_path, [CANONICAL, EXTRA])
    assert launcher._cmd_runtime(SettingsStub(), "prune", apply=False) == 0
    out = capsys.readouterr().out
    assert f"Extra runtime(s): {EXTRA}" in out
    assert "Dry run: no process signalled" in out
    assert killed == []


def test_prune_apply_removes_only_verified_extra(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    killed = setup(monkeypatch, tmp_path, [CANONICAL, EXTRA])
    assert launcher._cmd_runtime(SettingsStub(), "prune", apply=True) == 0
    out = capsys.readouterr().out
    assert f"REMOVED PID {EXTRA}" in out
    assert CANONICAL not in killed
    assert killed == [EXTRA]


def test_prune_never_signals_recycled_pid(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    killed = setup(monkeypatch, tmp_path, [CANONICAL, EXTRA], extra_verified=False)
    assert launcher._cmd_runtime(SettingsStub(), "prune", apply=True) == 0
    out = capsys.readouterr().out
    assert f"SKIP PID {EXTRA}" in out
    assert killed == []


def test_runtime_renderer_plain_and_coloured() -> None:
    import io

    from xgpt_os.runtime_render import GREEN, RED, RuntimeInventoryRenderer

    class Buffer(io.StringIO):
        tty = False

        def isatty(self) -> bool:
            return self.tty

    plain_stream = Buffer()
    coloured_stream = Buffer()
    coloured_stream.tty = True
    plain = RuntimeInventoryRenderer(plain_stream, color=False)
    plain.header()
    plain.table_header()
    plain.row("CANONICAL", CANONICAL, "R", "python -m xgpt_os serve")
    plain.row("EXTRA", EXTRA, "T/STOPPED", "python -m xgpt_os serve")
    plain.footer(canonical=1, extras=1, live=True, action="Xgpt runtime prune --apply")
    out = plain_stream.getvalue()
    assert "\x1b[" not in out
    assert "ROLE" in out and "COMMAND" in out
    assert "CANONICAL" in out and "EXTRA" in out
    assert "1 canonical · 1 extra · healthy" in out

    coloured = RuntimeInventoryRenderer(coloured_stream, color=True)
    coloured.header()
    coloured.table_header()
    coloured.row("CANONICAL", CANONICAL, "R", "serve")
    coloured.row("EXTRA", EXTRA, "S", "serve")
    out = coloured_stream.getvalue()
    assert f"{GREEN}CANONICAL" in out
    assert f"{RED}EXTRA" in out
