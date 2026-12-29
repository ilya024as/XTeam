from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

PROJECT_DNA: dict[str, Any] = {
    "id": "xgpt-os",
    "name": "XGPT OS",
    "purpose": "Local-first personal AI assistant with a Persian-first mobile interface.",
    "languages": ["fa", "en"],
    "architecture": {
        "experience": "single PWA; Android companion is an optional separate native module",
        "canonical_api": "FastAPI application served on loopback",
        "core": "intent classification, policy, mission lifecycle, and opt-in memory",
        "persistence": "SQLite owned by the XGPT runtime",
        "supervision": (
            "in-process mission task lifecycle; when termux-services is installed, "
            "one optional runit service supervises the single canonical local API"
        ),
        "approvals": "exact-parameter, expiring, single-use approval records",
        "execution": (
            "typed allowlist only; every registered action passes the Core policy and "
            "exact, single-use approval gateway; arbitrary shell is not exposed to models"
        ),
        "device": (
            "fixed-command Termux:API probes and bounded Shizuku read-only fallbacks; "
            "a unified capability model reports real environment, permission and evidence"
        ),
    },
    "security_invariants": [
        "model output is untrusted and never grants authorization",
        "unknown actions are denied",
        "device operations do not bypass the Core policy or execution gateway",
        "provider credentials stay in server environment variables",
        "device and provider availability is reported only after evidence",
    ],
    "historical_phase_09": "Not recovered; no historical capabilities are claimed.",
}


def with_live_dna(live: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge observed runtime facts into the static DNA without overwriting it.

    Static entries stay authoritative for identity and invariants; ``live`` is a
    separate, freshly observed section with explicit provenance and timestamps so
    a stale markdown file can never masquerade as current runtime state.
    """

    merged = copy.deepcopy(PROJECT_DNA)
    if live is None:
        return merged
    merged["live"] = copy.deepcopy(live)
    merged["provenance"] = {
        "static_source": "Core/xgpt_os/core/project.py (PROJECT_DNA)",
        "live_source": "request-time state: settings, database health, capability registry",
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mutates_code_or_database": False,
    }
    return merged
