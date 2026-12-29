from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.core.qa_gates import (
    GateStreamService,
    process_start_ticks,
    write_meta_atomic,
)

CORE_DIR = Path(__file__).resolve().parents[1]
SCRIPT = CORE_DIR / "scripts" / "xgpt_gates.py"


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}


def test_pytest_legacy_log_moves_from_running_to_passed_and_failed(tmp_path: Path) -> None:
    qa = tmp_path / "qa"
    qa.mkdir()
    log = qa / "mission17-pytest-full.log"
    log.write_text("................ [ 13%]\n", encoding="utf-8")
    service = GateStreamService(tmp_path)

    live = service.snapshot(now=time.time())
    assert live["run_id"] == "mission17"
    assert live["overall"] == "RUNNING"
    assert live["active"] is True
    gate = live["gates"][0]
    assert gate["gate"] == "backend-tests"
    assert gate["status"] == "RUNNING"
    assert gate["progress"]["percent"] == 13

    log.write_text(
        "................ [ 13%]\n"
        ".... [100%]\n"
        "4 passed in 0.42s\n"
        "FULL_RC=0\n",
        encoding="utf-8",
    )
    done = service.snapshot(now=time.time())
    assert done["overall"] == "PASSED"
    assert done["gates"][0]["status"] == "PASSED"
    assert done["gates"][0]["exit_code"] == 0
    assert done["gates"][0]["counters"]["passed"] == 4
    assert done["gates"][0]["progress"]["percent"] == 100

    log.write_text(
        "F. [100%]\n1 failed, 2 passed in 0.5s\nFULL_RC=1\n",
        encoding="utf-8",
    )
    failed = service.snapshot(now=time.time())
    assert failed["overall"] == "FAILED"
    assert failed["gates"][0]["status"] == "FAILED"
    assert failed["gates"][0]["exit_code"] == 1
    assert failed["gates"][0]["counters"]["failed"] == 1


def test_stale_legacy_log_is_not_reported_as_running(tmp_path: Path) -> None:
    qa = tmp_path / "qa"
    qa.mkdir()
    log = qa / "verify-old-pyflakes.log"
    log.write_text("some old output\n", encoding="utf-8")
    old = time.time() - 3600
    os.utime(log, (old, old))
    snap = GateStreamService(tmp_path).snapshot(now=time.time(), stale_seconds=60)
    assert snap["overall"] == "PARTIAL"
    assert snap["gates"][0]["status"] == "UNKNOWN"


def test_sidecar_metadata_uses_real_process_identity(tmp_path: Path) -> None:
    qa = tmp_path / "qa"
    qa.mkdir()
    log = qa / "verify-1-backend-tests.log"
    meta = qa / "verify-1-backend-tests.meta.json"
    log.write_text("......... [ 42%]\n", encoding="utf-8")
    pid = os.getpid()
    write_meta_atomic(
        meta,
        {
            "schema_version": 1,
            "run_id": "verify-1",
            "gate": "backend-tests",
            "kind": "pytest",
            "label": "تست کامل بک‌اند",
            "pid": pid,
            "pid_start_ticks": process_start_ticks(pid),
            "started_at": "2026-12-15T00:00:00+00:00",
            "exit_code": None,
            "status": "running",
            "log_file": log.name,
        },
    )
    service = GateStreamService(tmp_path)
    live = service.snapshot(now=time.time(), stale_seconds=60)
    gate = live["gates"][0]
    assert live["overall"] == "RUNNING"
    assert gate["status"] == "RUNNING"
    assert gate["progress"]["percent"] == 42
    assert gate["pid"] == pid

    # A live PID paired with mismatched start ticks (PID reuse) is never
    # accepted as the same running gate.
    write_meta_atomic(
        meta,
        {
            "schema_version": 1,
            "run_id": "verify-1",
            "gate": "backend-tests",
            "kind": "pytest",
            "pid": pid,
            "pid_start_ticks": 1,
            "exit_code": None,
            "status": "running",
            "log_file": log.name,
        },
    )
    reused = service.snapshot(now=time.time(), stale_seconds=60)
    assert reused["gates"][0]["status"] == "STALLED"

    write_meta_atomic(
        meta,
        {
            "schema_version": 1,
            "run_id": "verify-1",
            "gate": "backend-tests",
            "kind": "pytest",
            "pid": pid,
            "pid_start_ticks": process_start_ticks(pid),
            "exit_code": 0,
            "status": "passed",
            "log_file": log.name,
        },
    )
    finished = service.snapshot(now=time.time(), stale_seconds=60)
    assert finished["overall"] == "PASSED"
    assert finished["gates"][0]["status"] == "PASSED"
    assert finished["gates"][0]["exit_code"] == 0


def test_vitest_summary_and_public_projection(tmp_path: Path) -> None:
    qa = tmp_path / "qa"
    qa.mkdir()
    (qa / "mission17-frontend-test.log").write_text(
        "Test Files  37 passed (37)\nTests  213 passed (213)\n",
        encoding="utf-8",
    )
    snap = GateStreamService(tmp_path).public_snapshot()
    assert snap["overall"] == "PASSED"
    gate = snap["gates"][0]
    assert gate["gate"] == "frontend-tests"
    assert gate["counters"]["tests_total"] == 213
    assert "log_file" not in gate
    assert "meta_file" not in gate


def test_run_gate_streams_output_and_records_exit_code(tmp_path: Path) -> None:
    ok = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-gate",
            "--data-dir",
            str(tmp_path),
            "--run-id",
            "verify-cli",
            "--gate",
            "frontend-lint",
            "--",
            sys.executable,
            "-c",
            "print('gate-hello')",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert ok.returncode == 0, ok.stderr
    assert "gate-hello" in ok.stdout
    meta = json.loads(
        (tmp_path / "qa" / "verify-cli-frontend-lint.meta.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta["exit_code"] == 0
    assert meta["status"] == "passed"
    assert (tmp_path / "qa" / "verify-cli-frontend-lint.log").read_text(
        encoding="utf-8"
    ) == "gate-hello\n"

    failure = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-gate",
            "--data-dir",
            str(tmp_path),
            "--run-id",
            "verify-fail",
            "--gate",
            "pyflakes",
            "--",
            sys.executable,
            "-c",
            "import sys; print('lint-bad'); sys.exit(3)",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert failure.returncode == 3
    snap = GateStreamService(tmp_path).public_snapshot(run_id="verify-fail")
    assert snap["overall"] == "FAILED"
    assert snap["gates"][0]["exit_code"] == 3

    streamed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--data-dir",
            str(tmp_path),
            "--run-id",
            "verify-cli",
            "--follow",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert streamed.returncode == 0
    payload = json.loads(streamed.stdout.splitlines()[0])
    assert payload["run_id"] == "verify-cli"
    assert payload["overall"] == "PASSED"


def test_qa_gates_api_is_authenticated_and_redacted(app_factory: Any) -> None:
    app = app_factory()
    qa = app.state.settings.data_dir / "qa"
    qa.mkdir(parents=True, exist_ok=True)
    (qa / "mission17-frontend-test.log").write_text(
        "Test Files  37 passed (37)\nTests  213 passed (213)\n",
        encoding="utf-8",
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/qa/gates").status_code == 401
        assert client.get("/api/v1/qa/gates/stream").status_code == 401
        headers = _pair(client)
        response = client.get("/api/v1/qa/gates", headers=headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["overall"] == "PASSED"
        gate = payload["gates"][0]
        assert gate["gate"] == "frontend-tests"
        assert "log_file" not in gate
        assert "meta_file" not in gate
        assert "_log_mtime" not in gate
        assert str(app.state.settings.data_dir) not in response.text

        invalid = client.get("/api/v1/qa/gates?run_id=../etc", headers=headers)
        assert invalid.status_code == 400

        stream = client.get(
            "/api/v1/qa/gates/stream?max_seconds=1&interval=0.1",
            headers=headers,
        )
        assert stream.status_code == 200, stream.text
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert "event: snapshot" in stream.text
        assert "event: end" in stream.text
        assert "log_file" not in stream.text
