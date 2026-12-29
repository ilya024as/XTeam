#!/usr/bin/env python3
"""Authenticated, read-only live audit of the running XGPT runtime.

Uses a one-time pairing code from the private data directory and prints only
status summaries; no key or pairing code is ever echoed. Output JSON is
written to the path given as the first argument.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:41813/api/v1"
ORIGIN = "http://127.0.0.1:41813"
DATA = Path(os.path.expanduser("~/.local/share/xgpt-os"))
PATHS = [
    "/health",
    # Warm the real live-probe cache before reading health/selfcheck; those
    # read-only views must report the newest evidence, not the last restart.
    "/model?deep=false&force=false",
    "/dashboard/health",
    "/selfcheck?fresh=true",
    "/runtime/supervisor",
    "/environment",
    "/gateway/providers/status",
]


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("xgpt-live-audit.json")
    code = json.loads((DATA / "pairing-code.json").read_text(encoding="utf-8"))["code"]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    pair = urllib.request.Request(
        BASE + "/auth/pair",
        data=json.dumps({"pairing_code": code}).encode(),
        method="POST",
    )
    pair.add_header("Content-Type", "application/json")
    pair.add_header("Origin", ORIGIN)
    with opener.open(pair, timeout=30) as response:
        response.read()

    csrf = next((cookie.value for cookie in jar if cookie.name == "xgpt_csrf"), "")
    report: dict[str, object] = {}
    for path in PATHS:
        request = urllib.request.Request(BASE + path)
        request.add_header("Origin", ORIGIN)
        if csrf:
            request.add_header("X-CSRF-Token", csrf)
        try:
            with opener.open(request, timeout=120) as response:
                report[path.lstrip("/").split("?")[0]] = json.load(response)
        except Exception as exc:  # noqa: BLE001 - audit must stay read-only
            report[path.lstrip("/").split("?")[0]] = {"error": f"{type(exc).__name__}: {exc}"[:200]}

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    sc = report.get("selfcheck", {})
    dh = report.get("dashboard/health", {})
    gw = report.get("gateway/providers/status", {}).get("gateway", {})
    print(f"saved={out_path}")
    print(f"selfcheck_state={sc.get('state')} health_score={sc.get('health_score')}")
    print(f"dashboard_health={dh.get('status')} score={dh.get('score')}")
    print(f"gateway={gw.get('status')} latency_ms={gw.get('latency_ms')} models={gw.get('model_count')}")
    for section in dh.get("sections", []):
        if section.get("status") != "PASS":
            print(f"section={section.get('id')} status={section.get('status')} repair={section.get('repair')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
