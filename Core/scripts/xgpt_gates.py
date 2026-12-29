#!/usr/bin/env python3
"""Smart live stream and runner for XGPT verification gates.

Examples
--------
Stream the latest gates until they finish::

    python3 Core/scripts/xgpt_gates.py --follow --interval 1

Machine-readable one-shot or NDJSON stream::

    python3 Core/scripts/xgpt_gates.py --json
    python3 Core/scripts/xgpt_gates.py --follow --json

Run any command as an audited gate (used by ``Core/scripts/verify.sh``)::

    python3 Core/scripts/xgpt_gates.py run-gate \\
        --run-id verify-20261215-183000 --gate backend-tests -- \\
        .venv/bin/python -m pytest -q

The script uses only the Python standard library.  It never executes shell
commands in snapshot/follow mode and never prints raw log contents.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

CORE_DIR = Path(__file__).resolve().parents[1]
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from xgpt_os.core.qa_gates import (  # noqa: E402
    SCHEMA_VERSION,
    STALE_SECONDS,
    GateStreamService,
    is_valid_run_id,
    process_start_ticks,
    safe_name,
    utc_now,
    write_meta_atomic,
)

_LABELS = {
    "backend-tests": "تست کامل بک‌اند",
    "frontend-tests": "تست فرانت‌اند",
    "frontend-lint": "Lint فرانت‌اند",
    "frontend-typecheck": "Typecheck فرانت‌اند",
    "pyflakes": "Pyflakes",
    "diff-check": "git diff --check",
}
_KINDS = {
    "backend-tests": "pytest",
    "frontend-tests": "vitest",
}
_ICONS = {
    "PASSED": "✓",
    "FAILED": "✗",
    "RUNNING": "●",
    "STALLED": "!",
    "UNKNOWN": "?",
    "PARTIAL": "~",
    "IDLE": "·",
}
_COLORS = {
    "PASSED": "\033[32m",
    "FAILED": "\033[31m",
    "RUNNING": "\033[36m",
    "STALLED": "\033[33m",
    "UNKNOWN": "\033[33m",
    "PARTIAL": "\033[33m",
    "IDLE": "\033[90m",
}
_RESET = "\033[0m"


def _default_data_dir() -> Path:
    raw = os.environ.get("XGPT_QA_DATA_DIR")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".local/share/xgpt-os"


def _display_dir(path: Path) -> str:
    try:
        return "~/" + str(path.resolve().relative_to(Path.home().resolve()))
    except (OSError, ValueError):
        return str(path)


def _format_bar(percent: Any, width: int = 10) -> str:
    if not isinstance(percent, (int, float)):
        return "[" + "." * width + "]  --"
    value = max(0, min(100, int(percent)))
    filled = round(value * width / 100)
    return f"[{'#' * filled}{'.' * (width - filled)}] {value:3d}%"


def _gate_detail(gate: dict[str, Any]) -> str:
    parts: list[str] = []
    counters = gate.get("counters") or {}
    summary = str(gate.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    elif counters:
        observed = counters.get("observed") or {}
        for key in ("passed", "failed", "errors", "skipped"):
            if counters.get(key) is not None:
                parts.append(f"{key}={counters[key]}")
            elif observed.get(key):
                parts.append(f"{key}~{observed[key]}")
    else:
        parts.append("no result yet")
    age = gate.get("age_seconds")
    if age is not None:
        parts.append(f"updated {int(age)}s ago")
    if gate.get("pid"):
        parts.append(f"pid={gate['pid']}")
    return " · ".join(parts)


def render_human(snapshot: dict[str, Any], data_dir: Path | None = None) -> str:
    color = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    run_id = snapshot.get("run_id") or "-"
    overall = str(snapshot.get("overall") or "IDLE")
    counts = snapshot.get("counts") or {}
    lines = [
        (
            f"XGPT SMART GATES  run={run_id}  overall={overall}  "
            f"passed={counts.get('passed', 0)} failed={counts.get('failed', 0)} "
            f"running={counts.get('running', 0)} total={counts.get('total', 0)}"
        )
    ]
    gates = snapshot.get("gates") or []
    if not gates:
        lines.append("  no gate logs found")
    for gate in gates:
        status = str(gate.get("status") or "UNKNOWN")
        icon = _ICONS.get(status, "?")
        label = str(gate.get("label") or gate.get("gate") or "")
        progress = gate.get("progress") or {}
        bar = _format_bar(progress.get("percent"))
        status_text = f"{icon} {status:<7}"
        if color:
            status_text = f"{_COLORS.get(status, '')}{status_text}{_RESET}"
        lines.append(
            f"  {status_text} {str(gate.get('gate', '')):<18} {label:<20} "
            f"{bar}  {_gate_detail(gate)}"
        )
    if data_dir is not None:
        lines.append(f"  logs: {_display_dir(data_dir / 'qa')}")
    return "\n".join(lines)


def _snapshot_signature(snapshot: dict[str, Any]) -> str:
    stripped = {key: value for key, value in snapshot.items() if key != "generated_at"}
    return json.dumps(stripped, ensure_ascii=False, sort_keys=True)


def _exit_code_for(snapshot: dict[str, Any]) -> int:
    return 1 if snapshot.get("overall") in {"FAILED", "STALLED"} else 0


def _emit(snapshot: dict[str, Any], *, as_json: bool, data_dir: Path | None) -> None:
    if as_json:
        print(json.dumps(snapshot, ensure_ascii=False, sort_keys=True), flush=True)
    else:
        print(render_human(snapshot, data_dir), flush=True)


def cmd_run_gate(argv: list[str]) -> int:
    data_dir = _default_data_dir()
    run_id = ""
    gate = "gate"
    label: str | None = None
    command: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            command = argv[index + 1 :]
            break
        if token in {"--data-dir", "--run-id", "--gate", "--label"}:
            if index + 1 >= len(argv):
                print(f"missing value for {token}", file=sys.stderr)
                return 2
            value = argv[index + 1]
            if token == "--data-dir":
                data_dir = Path(value).expanduser()
            elif token == "--run-id":
                run_id = value
            elif token == "--gate":
                gate = value
            elif token == "--label":
                label = value
            index += 2
            continue
        print(f"unknown run-gate argument: {token}", file=sys.stderr)
        return 2
    if not command:
        print("run-gate requires a command after --", file=sys.stderr)
        return 2
    if not run_id:
        run_id = "verify-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    if not is_valid_run_id(run_id):
        print("run-id must match [A-Za-z0-9][A-Za-z0-9._-]{0,79}", file=sys.stderr)
        return 2
    gate_key = safe_name(gate)
    qa_dir = data_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(qa_dir, 0o700)
    except OSError:
        pass
    log_path = qa_dir / f"{run_id}-{gate_key}.log"
    meta_path = log_path.with_suffix(".meta.json")
    started_at = utc_now()
    log_handle = log_path.open("wb")
    started = time.time()
    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
    except OSError as exc:
        log_handle.close()
        write_meta_atomic(
            meta_path,
            {
                "schema_version": SCHEMA_VERSION,
                "run_id": run_id,
                "gate": gate_key,
                "kind": _KINDS.get(gate_key, "generic"),
                "label": label or _LABELS.get(gate_key, gate_key),
                "pid": None,
                "pid_start_ticks": None,
                "started_at": started_at,
                "started_epoch": started,
                "finished_at": utc_now(),
                "finished_epoch": time.time(),
                "exit_code": 127,
                "status": "failed",
                "log_file": log_path.name,
                "error": type(exc).__name__,
            },
        )
        print(f"failed to start gate command: {type(exc).__name__}", file=sys.stderr)
        return 127
    ticks = process_start_ticks(proc.pid)
    meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "gate": gate_key,
        "kind": _KINDS.get(gate_key, "generic"),
        "label": label or _LABELS.get(gate_key, gate_key),
        "pid": proc.pid,
        "pid_start_ticks": ticks,
        "started_at": started_at,
        "started_epoch": started,
        "finished_at": None,
        "finished_epoch": None,
        "exit_code": None,
        "status": "running",
        "log_file": log_path.name,
    }
    write_meta_atomic(meta_path, meta)

    stdout_ok = True
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(8192)
            if not chunk:
                break
            log_handle.write(chunk)
            log_handle.flush()
            if stdout_ok:
                try:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                except BrokenPipeError:
                    stdout_ok = False
        returncode = proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            returncode = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            returncode = proc.wait()
        returncode = 130
    finally:
        try:
            proc.stdout.close() if proc.stdout is not None else None
        except OSError:
            pass
        log_handle.close()
        meta.update(
            {
                "finished_at": utc_now(),
                "finished_epoch": time.time(),
                "exit_code": returncode,
                "status": "passed" if returncode == 0 else "failed",
            }
        )
        write_meta_atomic(meta_path, meta)
    if returncode < 0:
        return 128 + (-returncode)
    return int(returncode)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "run-gate":
        return cmd_run_gate(args[1:])
    data_dir = _default_data_dir()
    run_id: str | None = None
    follow = False
    as_json = False
    interval = 1.0
    stale = STALE_SECONDS
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--data-dir":
            if index + 1 >= len(args):
                print("missing value for --data-dir", file=sys.stderr)
                return 2
            data_dir = Path(args[index + 1]).expanduser()
            index += 2
        elif token == "--run-id":
            if index + 1 >= len(args):
                print("missing value for --run-id", file=sys.stderr)
                return 2
            run_id = args[index + 1]
            index += 2
        elif token == "--interval":
            if index + 1 >= len(args):
                print("missing value for --interval", file=sys.stderr)
                return 2
            try:
                interval = float(args[index + 1])
            except ValueError:
                print("--interval must be a number", file=sys.stderr)
                return 2
            interval = max(0.1, min(10.0, interval))
            index += 2
        elif token == "--stale":
            if index + 1 >= len(args):
                print("missing value for --stale", file=sys.stderr)
                return 2
            try:
                stale = float(args[index + 1])
            except ValueError:
                print("--stale must be a number", file=sys.stderr)
                return 2
            stale = max(5.0, min(3600.0, stale))
            index += 2
        elif token in {"--follow", "-f"}:
            follow = True
            index += 1
        elif token == "--json":
            as_json = True
            index += 1
        elif token in {"--help", "-h"}:
            print(__doc__)
            return 0
        else:
            print(f"unknown argument: {token}", file=sys.stderr)
            return 2
    if run_id is not None and not is_valid_run_id(run_id):
        print("run-id must match [A-Za-z0-9][A-Za-z0-9._-]{0,79}", file=sys.stderr)
        return 2
    service = GateStreamService(data_dir)
    last_signature: str | None = None
    last_snapshot: dict[str, Any] | None = None
    while True:
        snapshot = service.public_snapshot(run_id=run_id, stale_seconds=stale)
        signature = _snapshot_signature(snapshot)
        if signature != last_signature:
            _emit(snapshot, as_json=as_json, data_dir=data_dir)
            last_signature = signature
        last_snapshot = snapshot
        if not follow:
            break
        # Stop once the selected run has reached a terminal state.  While a
        # gate is running this loop keeps emitting only real changes.
        if snapshot.get("run_id") is not None and not snapshot.get("active"):
            if snapshot.get("overall") not in {"RUNNING"}:
                break
        time.sleep(interval)
    return _exit_code_for(last_snapshot or {"overall": "IDLE"})


if __name__ == "__main__":
    sys.exit(main())
