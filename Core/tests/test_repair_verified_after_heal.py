"""M.1 gate: a repair is only claimed after the evidence actually improved."""

from __future__ import annotations

from typing import Any

import pytest

from xgpt_os.core import runtime_truth as rt
from xgpt_os.core.diagnostics import REPAIRS


@pytest.fixture(autouse=True)
def _current_deployment(monkeypatch: Any) -> None:
    """The subject here is repair verification, not this checkout's build state.

    ``system`` health also probes the real tree, so an unbuilt local edit would
    leave that section FAIL and make a correct repair look unverified. Deploy
    truth has its own tests; here it is held constant at PASS.
    """

    monkeypatch.setattr(
        rt, "deploy_findings", lambda core, data_dir: [(rt.PASS, "dist", "fresh")]
    )


async def _heal_with(
    app: Any,
    monkeypatch: Any,
    checks_before: dict[str, dict[str, Any]],
    checks_after: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    agent = app.state.dashboard_health
    current = {"checks": checks_before}

    def fake_run() -> dict[str, Any]:
        return {"checks": [dict(v, id=k) for k, v in current["checks"].items()]}

    monkeypatch.setattr(app.state.diagnostics, "run", fake_run)
    agent.invalidate()

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        assert repair_id in REPAIRS, "heal must never leave the allowlist"
        # The subsystem applies its repair and the next read sees new evidence.
        current["checks"] = checks_after
        return {"changed": True, "state": "HEALTHY"}

    monkeypatch.setattr(app.state.diagnostics, "repair", fake_repair)

    async def fake_audit_heal() -> dict[str, Any]:
        return {"performed": [], "skipped": []}

    monkeypatch.setattr(app.state.self_audit, "heal", fake_audit_heal)
    return await agent.heal()


async def test_a_successful_repair_is_verified_with_before_and_after(
    app: Any, monkeypatch: Any
) -> None:
    result = await _heal_with(
        app,
        monkeypatch,
        checks_before={
            "database": {"id": "database", "status": "error", "detail": "خراب"},
            "disk": {"id": "disk", "status": "error", "detail": "پر"},
            "port": {"id": "port", "status": "ok", "detail": "آزاد"},
            "imports": {"id": "imports", "status": "ok", "detail": "سالم"},
        },
        checks_after={
            "database": {"id": "database", "status": "ok", "detail": "سالم"},
            "disk": {"id": "disk", "status": "ok", "detail": "سالم"},
            "port": {"id": "port", "status": "ok", "detail": "آزاد"},
            "imports": {"id": "imports", "status": "ok", "detail": "سالم"},
        },
    )

    entry = next(item for item in result["attempted"] if item["id"] == "dirs.ensure")
    assert entry["ok"] is True
    assert entry["before"] == "FAIL"
    assert entry["after"] == "PASS"
    assert entry["verified"] is True, "evidence improved, so the repair is real"


async def test_a_repair_that_changed_nothing_is_reported_unverified(
    app: Any, monkeypatch: Any
) -> None:
    stuck = {"disk": {"id": "disk", "status": "error", "detail": "همچنان پر"}}
    result = await _heal_with(app, monkeypatch, checks_before=stuck, checks_after=stuck)

    entry = next(item for item in result["attempted"] if item["id"] == "dirs.ensure")
    assert entry["ok"] is True, "the call itself succeeded"
    assert entry["before"] == "FAIL"
    assert entry["after"] == "FAIL"
    assert entry["verified"] is False, "no improvement must not be sold as a fix"


async def test_every_attempt_carries_a_before_after_verdict(
    app: Any, monkeypatch: Any
) -> None:
    result = await _heal_with(
        app,
        monkeypatch,
        checks_before={"disk": {"id": "disk", "status": "error", "detail": "پر"}},
        checks_after={"disk": {"id": "disk", "status": "ok", "detail": "سالم"}},
    )

    assert result["attempted"], "expected at least one repair"
    for entry in result["attempted"]:
        assert "before" in entry and "after" in entry
        assert isinstance(entry["verified"], bool)
    assert "fix_candidates" in result, "heal must hand back the ranked plan"


async def test_heal_result_exposes_the_ranked_follow_up_plan(
    app: Any, monkeypatch: Any
) -> None:
    result = await _heal_with(
        app,
        monkeypatch,
        checks_before={"disk": {"id": "disk", "status": "error", "detail": "پر"}},
        checks_after={"disk": {"id": "disk", "status": "ok", "detail": "سالم"}},
    )

    candidates = result["fix_candidates"]
    assert isinstance(candidates, list)
    for item in candidates:
        assert item["repair"] in REPAIRS
        assert item["rank"] >= 1
