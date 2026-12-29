#!/usr/bin/env python3
"""Read-only local LiteLLM Proxy diagnostic; never prints credentials.

Run with the same Python/user/network namespace as the XGPT/LiteLLM services:
    python Core/scripts/diagnose_litellm.py

This checks only the local health and authenticated model-list endpoints. It
never sends a completion request or contacts an upstream model provider.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "http://127.0.0.1:4000"


def _is_loopback_url(value: str) -> bool:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _listener_pids(port: int) -> list[int]:
    """Return PIDs listening on a port without displaying process arguments."""

    try:
        result = subprocess.run(
            ["ss", "-lntp"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    port_pattern = re.compile(rf":{port}(?:\s|$)")
    pids: set[int] = set()
    for line in result.stdout.splitlines():
        if "LISTEN" not in line or not port_pattern.search(line):
            continue
        pids.update(int(value) for value in re.findall(r"\bpid=(\d+)", line))
    return sorted(pids)


def _process_master_key(pid: int) -> str | None:
    """Read just the named variable from procfs; never return it to output."""

    try:
        entries = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except (OSError, PermissionError):
        return None
    prefix = b"LITELLM_MASTER_KEY="
    for entry in entries:
        if entry.startswith(prefix):
            value = entry[len(prefix) :]
            if value:
                try:
                    return value.decode("utf-8")
                except UnicodeDecodeError:
                    return None
    return None


def _get(
    url: str,
    *,
    key: str | None,
    timeout: float,
    opener: Callable[..., Any] = urlopen,
) -> tuple[int | str, int, bytes]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = Request(url, headers=headers, method="GET")
    started = time.monotonic()
    try:
        with opener(request, timeout=timeout) as response:
            return (
                int(response.status),
                round((time.monotonic() - started) * 1000),
                response.read(),
            )
    except HTTPError as exc:
        return exc.code, round((time.monotonic() - started) * 1000), b""
    except (URLError, TimeoutError, OSError) as exc:
        return type(exc).__name__, round((time.monotonic() - started) * 1000), b""


def diagnose(
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 5.0,
    environ: Mapping[str, str] | None = None,
    listener_pids: list[int] | None = None,
    process_key_reader: Callable[[int], str | None] = _process_master_key,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, Any]:
    """Return a secret-free status report, suitable for redacted sharing."""

    if not _is_loopback_url(base_url):
        raise ValueError("Refusing to send local gateway credentials off loopback")
    env = os.environ if environ is None else environ
    parsed = urlsplit(base_url.rstrip("/"))
    root = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    pids = _listener_pids(port) if listener_pids is None else listener_pids

    key = str(env.get("LITELLM_MASTER_KEY") or "").strip()
    key_source = "shell_environment" if key else None
    if not key:
        for pid in pids:
            key = process_key_reader(pid) or ""
            if key:
                key_source = "proxy_process_environment"
                break

    health_status, health_latency, _ = _get(
        f"{root}/health/liveliness", key=None, timeout=timeout, opener=opener
    )
    report: dict[str, Any] = {
        "base_url": root,
        "listener_pid_visible": bool(pids),
        "health_status": health_status,
        "health_latency_ms": health_latency,
        "key_source": key_source or "not_found",
        "models_status": "skipped_no_key",
        "models_latency_ms": None,
        "model_count": None,
        "model_ids": [],
    }
    if not key:
        return report

    models_status, models_latency, body = _get(
        f"{root}/v1/models", key=key, timeout=timeout, opener=opener
    )
    report["models_status"] = models_status
    report["models_latency_ms"] = models_latency
    if models_status == 200:
        try:
            payload = json.loads(body)
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            ids = [
                str(row["id"])
                for row in rows
                if isinstance(row, dict) and row.get("id")
            ] if isinstance(rows, list) else []
            report["model_count"] = len(ids)
            report["model_ids"] = ids[:40]
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError):
            report["models_status"] = "invalid_json"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    try:
        report = diagnose(base_url=args.base_url, timeout=max(1.0, min(args.timeout, 10.0)))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["health_status"] == 200 and report["models_status"] == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
