"""M.1 gate: repair candidates are ranked and never leave the allowlist."""

from __future__ import annotations

import time
from typing import Any

from xgpt_os.core.dashboard_health import SECTION_SOURCES
from xgpt_os.core.diagnostics import REPAIRS

_SEVERITY = {"FAIL": 0, "WARN": 1, "UNKNOWN": 2, "PASS": 3}


def _inject(agent: Any, checks: dict[str, dict[str, Any]]) -> None:
    agent.invalidate()
    agent._diag_cache = (time.monotonic(), checks)


def test_candidates_are_ordered_by_severity_then_risk(app: Any) -> None:
    agent = app.state.dashboard_health
    # providers (WARN) and disk (FAIL) are both repairable: disk must lead.
    _inject(
        agent,
        {
            "providers": {"id": "providers", "status": "warning", "detail": "متری"},
            "disk": {"id": "disk", "status": "error", "detail": "پر شده"},
        },
    )

    candidates = agent.fix_candidates()

    assert candidates, "a failing source with a repair must be offered"
    ranks = [item["rank"] for item in candidates]
    assert ranks == list(range(1, len(candidates) + 1)), "ranks must be contiguous"

    severities = [_SEVERITY[item["status"]] for item in candidates]
    assert severities == sorted(severities), "FAIL must be offered before WARN"

    for item in candidates:
        assert item["repair"] in REPAIRS, "candidates may never leave the allowlist"
        assert item["repair_label"] == REPAIRS[item["repair"]]
        assert item["section"] in SECTION_SOURCES
        assert item["section_label"]
        assert item["expected_effect"], "a candidate must explain what it fixes"


def test_only_failing_sections_are_offered(app: Any) -> None:
    agent = app.state.dashboard_health
    _inject(agent, {})  # no diagnostics-backed source is failing

    candidates = agent.fix_candidates()
    assert all(item["status"] in {"FAIL", "WARN"} for item in candidates)
    assert all(item["repair"] in REPAIRS for item in candidates)


def test_a_subsystem_that_named_no_repair_is_not_offered(app: Any) -> None:
    agent = app.state.dashboard_health
    # diagnostics may veto the default repair (e.g. a rejected key cannot be
    # fixed by refreshing the catalog); the candidate list must honour that.
    _inject(
        agent,
        {
            "providers": {
                "id": "providers",
                "status": "warning",
                "detail": "کلید رد شد",
                "repair": None,
            }
        },
    )

    assert all(item["source"] != "providers" for item in agent.fix_candidates())


def test_ranking_is_stable_across_calls(app: Any) -> None:
    agent = app.state.dashboard_health
    _inject(
        agent,
        {
            "disk": {"id": "disk", "status": "error", "detail": "پر شده"},
            "providers": {"id": "providers", "status": "error", "detail": "خطا"},
        },
    )

    first = [item["repair"] for item in agent.fix_candidates()]
    second = [item["repair"] for item in agent.fix_candidates()]
    assert first == second, "the same evidence must produce the same plan"
