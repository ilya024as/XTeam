"""The XGPT watchdog revives outages, never an owner's stop.

Contract under test (Core/scripts/xgpt-watchdog.sh):

* down WITHOUT the runit `down` marker on two consecutive checks -> `sv up`
  plus a revive marker for the app to audit at its next startup;
* down WITH the marker -> owner intent, never touched;
* running or uninstalled -> silent, no calls, no files.

The two-check rule is what keeps a normal `sv restart`'s short down-window
from being mistaken for an outage. `consume_watchdog_revive` covers the other
half: a dead runtime cannot write its own audit row, so startup consumes the
watchdog's marker exactly once.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

from xgpt_os.database import Database
from xgpt_os.runtime import consume_watchdog_revive, watchdog_revive_marker_path

WATCHDOG = Path(__file__).resolve().parent.parent / "scripts" / "xgpt-watchdog.sh"


def _fake_sv(directory: Path, status: str, up_rc: int = 0) -> Path:
    """A fake `sv`: reports *status*, records every call, honors *up_rc*."""

    directory.mkdir(parents=True, exist_ok=True)
    log = directory / "calls.log"
    script = directory / "sv"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$1" >> "{log}"\n'
        'case "$1" in\n'
        f"  status) printf '%s\\n' {shlex.quote(status)} ;;\n"
        f"  up) exit {up_rc} ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _calls(directory: Path) -> list[str]:
    log = directory / "calls.log"
    if not log.is_file():
        return []
    return log.read_text(encoding="utf-8").splitlines()


def _run_once(**env: str) -> subprocess.CompletedProcess[str]:
    merged = {**os.environ, **env}
    return subprocess.run(
        ["sh", str(WATCHDOG), "--once"],
        capture_output=True,
        text=True,
        env=merged,
        timeout=30,
        check=False,
    )


def test_watchdog_revives_a_markerless_down_service_after_two_checks(
    tmp_path: Path,
) -> None:
    service_dir = tmp_path / "service" / "xgpt"
    service_dir.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    sv = _fake_sv(bin_dir, "down: xgpt: 30s, normally up")
    marker = tmp_path / "state" / "watchdog-revive.json"
    knobs = {
        "XGPT_SV": str(sv),
        "XGPT_SERVICE_DIR": str(service_dir),
        "XGPT_REVIVE_MARKER": str(marker),
        "XGPT_INTERVAL": "1",
    }

    first = _run_once(**knobs)
    assert first.returncode == 0, first.stderr
    assert _calls(bin_dir) == ["status"], "first check must only observe"
    assert not marker.exists(), "one observation is never an outage"

    second = _run_once(**knobs)
    assert second.returncode == 0, second.stderr
    assert _calls(bin_dir) == ["status", "status", "up"]
    payload = json.loads(marker.read_text(encoding="utf-8"))
    assert payload["service"] == "xgpt"
    assert payload["observed"] == "down:"
    assert "revived" in second.stdout


def test_watchdog_respects_an_owners_intentional_stop(tmp_path: Path) -> None:
    service_dir = tmp_path / "service" / "xgpt"
    service_dir.mkdir(parents=True)
    (service_dir / "down").write_text("", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    sv = _fake_sv(bin_dir, "down: xgpt: 30s, normally up")
    marker = tmp_path / "state" / "watchdog-revive.json"
    knobs = {
        "XGPT_SV": str(sv),
        "XGPT_SERVICE_DIR": str(service_dir),
        "XGPT_REVIVE_MARKER": str(marker),
        "XGPT_INTERVAL": "1",
    }

    assert _run_once(**knobs).returncode == 0
    assert _run_once(**knobs).returncode == 0
    assert _calls(bin_dir) == [], "an owner stop is never touched, not even probed"
    assert not marker.exists()


def test_watchdog_leaves_a_running_service_alone(tmp_path: Path) -> None:
    service_dir = tmp_path / "service" / "xgpt"
    service_dir.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    sv = _fake_sv(bin_dir, "run: xgpt: (pid 42) 5s; run: log: (pid 41) 5s")
    marker = tmp_path / "state" / "watchdog-revive.json"
    knobs = {
        "XGPT_SV": str(sv),
        "XGPT_SERVICE_DIR": str(service_dir),
        "XGPT_REVIVE_MARKER": str(marker),
        "XGPT_INTERVAL": "1",
    }

    assert _run_once(**knobs).returncode == 0
    assert _run_once(**knobs).returncode == 0
    assert _calls(bin_dir) == ["status", "status"]
    assert not marker.exists()
    assert not Path(f"{marker}.pending").exists()


def test_watchdog_does_not_claim_a_revive_when_sv_up_fails(tmp_path: Path) -> None:
    service_dir = tmp_path / "service" / "xgpt"
    service_dir.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    sv = _fake_sv(bin_dir, "down: xgpt: 30s, normally up", up_rc=1)
    marker = tmp_path / "state" / "watchdog-revive.json"
    knobs = {
        "XGPT_SV": str(sv),
        "XGPT_SERVICE_DIR": str(service_dir),
        "XGPT_REVIVE_MARKER": str(marker),
        "XGPT_INTERVAL": "1",
    }

    assert _run_once(**knobs).returncode == 0
    assert _run_once(**knobs).returncode == 0
    assert "up" in _calls(bin_dir)
    assert not marker.exists(), "a failed `sv up` must never be reported as a revive"
    assert not Path(f"{marker}.pending").exists(), "retries re-arm the second check"


def test_watchdog_is_quiet_without_a_service_directory(tmp_path: Path) -> None:
    marker = tmp_path / "state" / "watchdog-revive.json"
    result = _run_once(
        XGPT_SV=str(tmp_path / "no-such-sv"),
        XGPT_SERVICE_DIR=str(tmp_path / "no-such-service"),
        XGPT_REVIVE_MARKER=str(marker),
        XGPT_INTERVAL="1",
    )
    assert result.returncode == 0, result.stderr
    assert not marker.exists()


def test_consume_watchdog_revive_audits_the_event_once(
    tmp_path: Path, monkeypatch: Any
) -> None:
    marker = tmp_path / "watchdog-revive.json"
    marker.write_text(
        '{"service":"xgpt","revived_at":"2026-12-14T16:04:00Z","observed":"down:"}',
        encoding="utf-8",
    )
    monkeypatch.setenv("XGPT_WATCHDOG_REVIVE_MARKER", str(marker))
    database = Database(tmp_path / "state" / "xgpt.sqlite3")

    payload = consume_watchdog_revive(database, tmp_path / "state")
    assert payload is not None and payload["service"] == "xgpt"
    rows = [dict(row) for row in database.list_audit(10)]
    assert any(
        row["action"] == "system.runtime.watchdog_revive"
        and row["actor"] == "watchdog"
        and row["decision"] == "ALLOW"
        for row in rows
    ), rows
    assert not marker.exists(), "the marker is consumed exactly once"
    assert consume_watchdog_revive(database, tmp_path / "state") is None


def test_consume_watchdog_revive_is_quiet_without_a_marker(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("XGPT_WATCHDOG_REVIVE_MARKER", raising=False)
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    assert consume_watchdog_revive(database, tmp_path / "state") is None
    assert database.list_audit(10) == []
    assert watchdog_revive_marker_path(tmp_path) == tmp_path / "watchdog-revive.json"


def test_consume_watchdog_revive_never_trusts_a_corrupt_marker(
    tmp_path: Path, monkeypatch: Any
) -> None:
    marker = tmp_path / "watchdog-revive.json"
    marker.write_text("not-json{{", encoding="utf-8")
    monkeypatch.setenv("XGPT_WATCHDOG_REVIVE_MARKER", str(marker))
    database = Database(tmp_path / "state" / "xgpt.sqlite3")

    payload = consume_watchdog_revive(database, tmp_path / "state")
    assert payload == {"unparsable": True, "size": 10}
    rows = [dict(row) for row in database.list_audit(10)]
    assert rows and rows[0]["action"] == "system.runtime.watchdog_revive"
    assert not marker.exists()
