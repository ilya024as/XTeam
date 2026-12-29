"""Read-only, process-aware stream of XGPT verification gate logs.

The QA logs are ordinary text files under ``<data_dir>/qa``.  This module
turns them into structured, live gate state without executing anything and
without exposing raw log content or filesystem paths through the API.

Design choices that make the stream reliable on a mobile device:

* sidecar metadata (``*.meta.json``) is written atomically by the gate runner
  and carries the real process id plus ``/proc/<pid>/stat`` start ticks, so a
  reused PID can never be mistaken for a still-running gate;
* legacy logs without metadata are still understood: pytest progress and final
  RC markers, Vitest summaries and file freshness decide their state;
* parsing only reads a bounded tail (last 1 MiB) with ``errors="replace"``, so a
  huge or truncated log cannot block the event loop or crash decoding;
* snapshot signatures are stable so the CLI/SSE layers can emit updates only
  when something actually changed.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_LOG_BYTES = 1024 * 1024
STALE_SECONDS = 180.0

_PRIVATE_GATE_FIELDS = frozenset(
    {
        "log_file",
        "meta_file",
        "command",
        "_pid",
        "_pid_start_ticks",
        "_log_mtime",
    }
)

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_EXIT_PATTERNS = (
    re.compile(r"\bFULL_RC=(-?\d+)\b"),
    re.compile(r"\bGATE_EXIT=(-?\d+)\b"),
    re.compile(r"\[exit=(-?\d+)\]"),
    re.compile(r"\bEXIT_CODE=(-?\d+)\b"),
)
_PERCENT = re.compile(r"\[\s*(\d{1,3})%\s*\]")


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def safe_name(value: str, fallback: str = "gate") -> str:
    cleaned = _SAFE_NAME.sub("_", str(value or "")).strip("._-")
    return (cleaned or fallback)[:80]


def is_valid_run_id(value: str) -> bool:
    return bool(_RUN_ID.match(value or ""))


def _gate_definition(stem: str) -> tuple[str, str, str]:
    """Return ``(run_id, gate, kind)`` from a log file stem."""

    lowered = stem.lower()
    token = ""
    gate = ""
    kind = "generic"
    if "pytest" in lowered:
        token, gate, kind = "pytest", "backend-tests", "pytest"
    elif "frontend-test" in lowered or "vitest" in lowered:
        token, gate, kind = "frontend-test", "frontend-tests", "vitest"
    elif "frontend-lint" in lowered or lowered.endswith("-lint") or lowered == "lint":
        token, gate, kind = "frontend-lint", "frontend-lint", "generic"
    elif "frontend-typecheck" in lowered or "typecheck" in lowered:
        token, gate, kind = "frontend-typecheck", "frontend-typecheck", "generic"
    elif "pyflakes" in lowered:
        token, gate, kind = "pyflakes", "pyflakes", "generic"
    elif "diff-check" in lowered or "diff_check" in lowered:
        token, gate, kind = "diff-check", "diff-check", "generic"
    if token:
        index = lowered.find(token)
        prefix = stem[:index].rstrip("-_ ") if index >= 0 else stem
        run_id = prefix or "default"
        return run_id, gate, kind
    return "default", stem, kind


def _read_tail(path: Path, limit: int = MAX_LOG_BYTES) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > limit:
                handle.seek(size - limit)
            data = handle.read(limit)
    except OSError:
        return ""
    return data.decode("utf-8", errors="replace")


def _process_start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        fields = raw.rsplit(")", 1)[1].split()
        return int(fields[19])
    except (IndexError, ValueError):
        return None


def process_start_ticks(pid: int) -> int | None:
    """Public helper for the gate runner to pin a child PID's start time."""

    return _process_start_ticks(pid)


def process_alive(pid: int | None, start_ticks: int | None = None) -> bool:
    if not pid or pid <= 0:
        return False
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        raw = stat_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        # Non-Linux hosts: best-effort existence check.
        if Path("/proc").is_dir():
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    try:
        fields = raw.rsplit(")", 1)[1].split()
        state = fields[0]
        current_ticks = int(fields[19])
    except (IndexError, ValueError):
        return False
    if state == "Z":
        return False
    if start_ticks is not None and current_ticks != int(start_ticks):
        return False
    return True


def _parse_exit_code(text: str) -> int | None:
    result: int | None = None
    for pattern in _EXIT_PATTERNS:
        matches = pattern.findall(text)
        if matches:
            try:
                result = int(matches[-1])
            except ValueError:
                continue
    return result


def _parse_pytest(text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    counters: dict[str, Any] = {}
    progress: dict[str, Any] = {}
    percentages = [int(value) for value in _PERCENT.findall(text)]
    if percentages:
        progress["percent"] = max(0, min(100, percentages[-1]))
    # Count progress glyphs only on lines that end with a percent marker, so
    # normal summary text is not mistaken for test dots.
    line_counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    for line in text.splitlines():
        if not _PERCENT.search(line):
            continue
        body = _PERCENT.split(line, maxsplit=1)[0]
        # pytest -q may prefix a test file line with dots only; live progress
        # contains no reliable names, so count conventional glyphs.
        line_counts["passed"] += body.count(".")
        line_counts["failed"] += body.count("F")
        line_counts["errors"] += body.count("E")
        line_counts["skipped"] += body.count("s")
    if any(line_counts.values()):
        counters["observed"] = line_counts
    # Summary line, for example: "1 failed, 1091 passed in 43.2s".
    summary_lines = [
        line
        for line in text.splitlines()
        if re.search(r"\b\d+\s+(?:passed|failed|error|errors|skipped)\b", line)
        and not line.lstrip().startswith("=")
    ]
    if summary_lines:
        summary = summary_lines[-1]
        parsed = False
        for key, pattern in (
            ("passed", r"(\d+)\s+passed"),
            ("failed", r"(\d+)\s+failed"),
            ("errors", r"(\d+)\s+errors?"),
            ("skipped", r"(\d+)\s+skipped"),
            ("warnings", r"(\d+)\s+warnings?"),
        ):
            match = re.search(pattern, summary)
            if match:
                counters[key] = int(match.group(1))
                parsed = True
        if parsed:
            counters["summary_line"] = summary.strip()[:300]
            progress["percent"] = 100
    return counters, progress


def _parse_vitest(text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    counters: dict[str, Any] = {}
    progress: dict[str, Any] = {}
    for label, key in (("Test Files", "test_files"), ("Tests", "tests")):
        match = None
        for candidate in re.finditer(
            rf"{label}\s+(?:(\d+)\s+failed\s*\|\s*)?(\d+)\s+passed\s*\((\d+)\)",
            text,
        ):
            match = candidate
        if match:
            failed = int(match.group(1) or 0)
            passed = int(match.group(2))
            total = int(match.group(3))
            counters[f"{key}_passed"] = passed
            counters[f"{key}_failed"] = failed
            counters[f"{key}_total"] = total
            if key == "tests":
                counters["passed"] = passed
                counters["failed"] = failed
                counters["total"] = total
                progress["percent"] = 100 if total else 0
    return counters, progress


def _parse_meta(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _gate_record(log_path: Path, now: float, stale_seconds: float) -> dict[str, Any]:
    try:
        stat = log_path.stat()
    except OSError:
        return {}
    meta_path = log_path.with_suffix(".meta.json")
    meta = _parse_meta(meta_path) if meta_path.is_file() else {}
    stem = log_path.stem
    derived_run, derived_gate, derived_kind = _gate_definition(stem)
    run_id = str(meta.get("run_id") or derived_run)
    gate = str(meta.get("gate") or derived_gate)
    kind = str(meta.get("kind") or derived_kind)
    label = str(meta.get("label") or gate)

    text = _read_tail(log_path)
    if kind == "pytest":
        counters, progress = _parse_pytest(text)
    elif kind == "vitest":
        counters, progress = _parse_vitest(text)
    else:
        counters, progress = {}, {}

    exit_code: int | None = None
    has_meta = bool(meta)
    pid = meta.get("pid") if has_meta else None
    pid_ticks = meta.get("pid_start_ticks") if has_meta else None
    if has_meta and meta.get("exit_code") is not None:
        try:
            exit_code = int(meta["exit_code"])
        except (TypeError, ValueError):
            exit_code = None
    if exit_code is None:
        exit_code = _parse_exit_code(text)

    updated_epoch = stat.st_mtime
    age = max(0.0, now - updated_epoch)
    meta_running = bool(has_meta and exit_code is None)
    alive = process_alive(pid, pid_ticks) if meta_running else False

    if exit_code is not None:
        state = "PASSED" if exit_code == 0 else "FAILED"
    elif meta_running:
        state = "RUNNING" if alive else "STALLED"
        if state == "RUNNING" and age > stale_seconds:
            state = "STALLED"
    else:
        failed = int(counters.get("failed") or 0) + int(counters.get("errors") or 0)
        passed = int(counters.get("passed") or 0)
        if counters.get("summary_line") or passed or failed:
            state = "FAILED" if failed else ("PASSED" if passed else "UNKNOWN")
        else:
            state = "RUNNING" if age <= stale_seconds else "UNKNOWN"

    if state in {"RUNNING", "STALLED"} and not progress:
        progress = {"percent": None}

    summary_parts: list[str] = []
    if counters.get("summary_line"):
        summary_parts.append(str(counters["summary_line"]))
    else:
        for key in ("passed", "failed", "errors", "skipped"):
            if counters.get(key) is not None:
                summary_parts.append(f"{key}={counters[key]}")
        if counters.get("tests_total") is not None:
            summary_parts.append(
                f"tests={counters['tests_passed']}/{counters['tests_total']}"
            )
            if counters.get("test_files_total") is not None:
                summary_parts.append(
                    f"files={counters['test_files_passed']}/{counters['test_files_total']}"
                )
    if state == "STALLED":
        if meta_running and not alive:
            summary_parts.append("gate process exited without a result")
        else:
            summary_parts.append(f"no log output for {int(age)}s")
    elif state == "RUNNING" and has_meta and not alive:
        summary_parts.append("process state unavailable")

    record: dict[str, Any] = {
        "run_id": run_id,
        "gate": gate,
        "kind": kind,
        "label": label,
        "status": state,
        "exit_code": exit_code,
        "progress": progress,
        "counters": counters,
        "summary": "; ".join(summary_parts)[:400],
        "started_at": meta.get("started_at"),
        "finished_at": meta.get("finished_at"),
        "updated_at": datetime.fromtimestamp(updated_epoch, UTC).isoformat(),
        "updated_epoch": updated_epoch,
        "stale": state == "STALLED" and meta_running,
        "age_seconds": round(age, 1),
        "pid": pid,
        "_pid": pid,
        "_pid_start_ticks": pid_ticks,
        "_log_mtime": updated_epoch,
        "log_file": log_path.name,
        "meta_file": meta_path.name if has_meta else None,
    }
    return record


def _public_gate(record: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in record.items()
        if key not in _PRIVATE_GATE_FIELDS
    }


class GateStreamService:
    """Read-only scanner/parser for a directory of verification gate logs."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.qa_dir = self.data_dir / "qa"

    def _discover_records(self, now: float, stale_seconds: float) -> list[dict[str, Any]]:
        if not self.qa_dir.is_dir():
            return []
        records: list[dict[str, Any]] = []
        try:
            entries = list(self.qa_dir.iterdir())
        except OSError:
            return []
        for path in entries:
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix != ".log":
                continue
            try:
                if path.stat().st_size > 16 * 1024 * 1024:
                    # Still allow parsing the tail; this guard only avoids
                    # touching obviously unrelated giant files if named .log.
                    pass
            except OSError:
                continue
            record = _gate_record(path, now, stale_seconds)
            if record:
                records.append(record)
        return records

    @staticmethod
    def _overall(gates: list[dict[str, Any]]) -> str:
        if not gates:
            return "IDLE"
        statuses = {str(item["status"]) for item in gates}
        if "RUNNING" in statuses:
            return "RUNNING"
        if "FAILED" in statuses:
            return "FAILED"
        if "STALLED" in statuses:
            return "STALLED"
        if "UNKNOWN" in statuses:
            return "PARTIAL"
        if statuses == {"PASSED"}:
            return "PASSED"
        return "PARTIAL"

    def snapshot(
        self,
        *,
        run_id: str | None = None,
        stale_seconds: float = STALE_SECONDS,
        now: float | None = None,
    ) -> dict[str, Any]:
        current = time.time() if now is None else float(now)
        records = self._discover_records(current, max(1.0, stale_seconds))
        if run_id:
            records = [item for item in records if item["run_id"] == run_id]
        grouped: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            grouped.setdefault(record["run_id"], []).append(record)
        selected_id: str | None = None
        if grouped:
            selected_id = max(
                grouped,
                key=lambda key: max(item["updated_epoch"] for item in grouped[key]),
            )
        selected = sorted(
            grouped.get(selected_id, []),
            key=lambda item: (str(item["gate"]), item["log_file"]),
        )
        overall = self._overall(selected)
        counts = {
            "total": len(selected),
            "passed": sum(1 for item in selected if item["status"] == "PASSED"),
            "failed": sum(1 for item in selected if item["status"] == "FAILED"),
            "running": sum(1 for item in selected if item["status"] == "RUNNING"),
            "stalled": sum(1 for item in selected if item["status"] == "STALLED"),
            "unknown": sum(1 for item in selected if item["status"] == "UNKNOWN"),
        }
        return {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.fromtimestamp(current, UTC).isoformat(),
            "run_id": selected_id,
            "overall": overall,
            "active": any(item["status"] == "RUNNING" for item in selected),
            "counts": counts,
            "gates": selected,
        }

    def public_snapshot(
        self,
        *,
        run_id: str | None = None,
        stale_seconds: float = STALE_SECONDS,
    ) -> dict[str, Any]:
        snap = self.snapshot(run_id=run_id, stale_seconds=stale_seconds)
        snap["gates"] = [_public_gate(item) for item in snap["gates"]]
        return snap


def write_meta_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)
