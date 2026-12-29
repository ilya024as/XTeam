#!/usr/bin/env python3
"""Read-only truth report for the running XGPT runtime.

Answers one question honestly: **is the thing the user is looking at built from
this repository?** Everything here is read-only — no writes, no restarts, no
device commands, no secrets printed.

Why this exists: the dashboard can be fully green in tests while the process on
port 41813 serves a bundle from a different tree (or a different machine). The
update engine's own "served matches dist" check cannot see that, because it
compares the served file with the same ``dist`` it just built. This script
compares the served bytes with *this* repository instead.

Checks
------
1. ``service``    — the API answers on ``--base``.
2. ``version``    — the served version equals ``xgpt_os.__version__``.
3. ``dashboard``  — every asset the served HTML references exists in this repo
                    with the same SHA-256.
4. ``dist``       — ``frontend/dist`` is not older than ``frontend/src``.
5. ``schema``     — the live database's ``user_version`` equals the marker in
                    ``database.py``.
6. ``autoupdate`` — the last automatic update did not fail.
7. ``service-run``— the runit service is up (only when ``sv`` is available).

The file-reading logic lives in ``xgpt_os/core/runtime_truth.py`` so the same
rules drive the in-process dashboard probe; this script only adds the network
comparison and the human report.

Exit code 0 when no check FAILs, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any

from xgpt_os.core.runtime_truth import (
    FAIL,
    PASS,
    WARN,
    bundle_diff,
    deploy_findings,
    fetch_bytes,
    last_autoupdate,
)

_RANK = {PASS: 0, WARN: 1, FAIL: 2}


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, name: str, status: str, detail: str) -> None:
        self.rows.append((name, status, detail))
        print(f"{status:4s}  {name:14s} {detail}")

    def worst(self) -> str:
        if not self.rows:
            return FAIL
        return max((status for _, status, _ in self.rows), key=lambda s: _RANK[s])

    def exit_code(self) -> int:
        return 0 if self.worst() != FAIL else 1


# ------------------------------------------------------------------- checks


def check_service(report: Report, base: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(fetch_bytes(f"{base}/api/v1/health"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        report.add("service", FAIL, f"{base} unreachable ({type(exc).__name__})")
        return None
    status = str(payload.get("status") or "unknown")
    report.add(
        "service",
        PASS if status in {"ok", "degraded"} else FAIL,
        f"{status} · pid {payload.get('pid')} · uptime {payload.get('uptime_seconds')}s",
    )
    return payload


def check_version(report: Report, health: dict[str, Any] | None, repo: Path) -> None:
    if health is None:
        report.add("version", WARN, "skipped: no health payload")
        return
    init = repo / "xgpt_os" / "__init__.py"
    local = None
    if init.is_file():
        match = re.search(
            r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8", errors="replace")
        )
        local = match.group(1) if match else None
    served = str(health.get("version") or "")
    if local is None:
        report.add("version", WARN, f"served {served}; repo version unknown")
        return
    report.add(
        "version",
        PASS if served == local else FAIL,
        f"served {served} vs repo {local}" + ("" if served == local else "  <- different build"),
    )


def check_dashboard(report: Report, base: str, repo: Path) -> None:
    findings = bundle_diff(base, repo / "frontend" / "dist")
    for status, _key, detail in findings:
        report.add("dashboard", status, detail)


def check_autoupdate(report: Report, data_dir: Path) -> None:
    record = last_autoupdate(data_dir / "autoupdate.log")
    if record is None:
        report.add("autoupdate", WARN, "no auto-update log")
        return
    if record["exit"] is None:
        report.add("autoupdate", WARN, f"last run {record['started_at']} never finished")
        return
    if record["exit"] == 0:
        report.add("autoupdate", PASS, f"last run {record['started_at']} exited 0")
        return
    report.add(
        "autoupdate",
        FAIL,
        f"last run {record['started_at']} exited {record['exit']}: "
        f"{record['reason'] or 'no reason logged'}",
    )


def check_deploy_files(report: Report, repo: Path, data_dir: Path) -> None:
    """Reuse the shared disk checks, minus the ones already reported above."""

    for status, key, detail in deploy_findings(repo, data_dir):
        if key in {"autoupdate"}:
            continue
        name = {"git": "git", "dist": "dist", "schema": "schema"}.get(key, key)
        report.add(name, status, detail)


def runit_state(name: str) -> str | None:
    sv = shutil.which("sv")
    if not sv:
        return None
    try:
        result = subprocess.run(
            [sv, "status", name], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout or result.stderr).strip() or None


def check_runit(report: Report) -> None:
    state = runit_state("xgpt")
    if state is None:
        report.add("service-run", WARN, "runit not available on this host")
        return
    # ``sv status`` prints e.g. ``down: xgpt: 8410s; run: log: (pid 1) 8410s``
    # — the trailing ``run: log:`` is the *log* service, so match the leading
    # state only, never a substring anywhere in the line.
    first = state.split()[0] if state.split() else ""
    report.add(
        "service-run",
        PASS if first.startswith("run:") else FAIL,
        state.replace("\n", " ")[:160],
    )


# --------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only runtime truth report.")
    parser.add_argument("--base", default="http://127.0.0.1:41813")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--data-dir", default=str(Path.home() / ".local/share/xgpt-os"))
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    data_dir = Path(args.data_dir).expanduser()
    base = args.base.rstrip("/")

    report = Report()
    health = check_service(report, base)
    check_version(report, health, repo)
    check_dashboard(report, base, repo)
    check_autoupdate(report, data_dir)
    check_deploy_files(report, repo, data_dir)
    check_runit(report)

    verdict = report.worst()
    print(f"\nVERDICT {verdict}")
    if args.json:
        print(json.dumps({"verdict": verdict, "checks": report.rows}, ensure_ascii=False))
    if verdict == FAIL:
        print(
            "The running service does not match this repository. "
            "A restart alone will not fix that; the deployed tree must be updated."
        )
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
