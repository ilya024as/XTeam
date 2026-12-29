"""Persist provider rate-limit cooldowns across runtime restarts.

Circuit breakers are intentionally in-memory (they are cheap and per-process),
but a rate-limit window outlives the process. Without persistence every restart
re-opened the same exhausted free routes and burned another burst of 429s.
Only route keys and wall-clock expiry timestamps are stored; no prompts,
credentials or responses are written.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
FILENAME = "provider-cooldowns.json"
MAX_ENTRIES = 500
MAX_COOLDOWN_SECONDS = 24 * 60 * 60


def path_for(data_dir: Path) -> Path:
    return data_dir / FILENAME


def load(data_dir: Path) -> dict[str, float]:
    """Return non-expired ``route_key -> unix expiry`` entries."""

    try:
        raw = json.loads(path_for(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION:
        return {}
    entries = raw.get("cooldowns")
    if not isinstance(entries, dict):
        return {}
    now = time.time()
    cleaned: dict[str, float] = {}
    for key, value in entries.items():
        if not isinstance(key, str) or not key or len(key) > 300:
            continue
        if not isinstance(value, (int, float)):
            continue
        expiry = float(value)
        if expiry <= now or expiry - now > MAX_COOLDOWN_SECONDS:
            continue
        cleaned[key] = expiry
    return dict(sorted(cleaned.items(), key=lambda item: item[1])[:MAX_ENTRIES])


def save(data_dir: Path, cooldowns: dict[str, float]) -> None:
    """Atomically persist the still-active entries with private permissions."""

    now = time.time()
    active = {
        str(key): float(expiry)
        for key, expiry in cooldowns.items()
        if isinstance(key, str)
        and key
        and isinstance(expiry, (int, float))
        and now < float(expiry) <= now + MAX_COOLDOWN_SECONDS
    }
    active = dict(sorted(active.items(), key=lambda item: item[1])[:MAX_ENTRIES])
    payload: dict[str, Any] = {
        "version": SCHEMA_VERSION,
        "updated_at": int(now),
        "cooldowns": active,
    }
    target = path_for(data_dir)
    try:
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(data_dir),
            prefix=".provider-cooldowns-",
            delete=False,
            encoding="utf-8",
        )
        temporary = Path(handle.name)
        try:
            with handle:
                json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except Exception:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise
    except OSError:
        # Persistence is an optimization, never a correctness gate.
        return
