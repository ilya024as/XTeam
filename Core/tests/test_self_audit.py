from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from xgpt_os.core import runtime_truth as rt
from xgpt_os.core.diagnostics import REPAIRS


def test_selfcheck_report_is_grounded_in_runtime_evidence(app: Any) -> None:
    report = app.state.self_audit.report(fresh=True)

    assert report["state"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert 0 <= report["health_score"] <= 100
    assert report["diagnoses"]
    assert report["evidence"]["database"]["quick_check"] == "ok"
    assert report["evidence"]["runtime"]["pid"] == os.getpid()
    assert report["coverage"]["capabilities"] >= 1
    assert report["counts"]["diagnoses"] == len(report["diagnoses"])
    assert report["upgrade_plan"]
    for step in report["upgrade_plan"]:
        assert step["risk"] in {"low", "medium", "high"}
        assert step["automatic"] is not step["requires_approval"]
        assert step["id"].startswith("plan:")


def test_selfcheck_persists_latest_and_history(app: Any) -> None:
    app.state.self_audit.report(fresh=True)
    directory = Path(app.state.settings.data_dir) / "self-audit"
    latest = json.loads((directory / "latest.json").read_text(encoding="utf-8"))
    history = json.loads((directory / "history.json").read_text(encoding="utf-8"))

    assert latest["state"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert history[-1]["checked_at"] == latest["checked_at"]


def test_selfcheck_diagnoses_log_signatures(app_factory: Any, tmp_path: Path) -> None:
    app = app_factory()
    log = tmp_path / "runtime.log"
    log.write_text(
        "INFO start\n"
        "ERROR database is locked\n"
        "Traceback (most recent call last):\n"
        "ModuleNotFoundError: No module named 'missing'\n",
        encoding="utf-8",
    )
    app.state.self_audit.log_path = log

    report = app.state.self_audit.report(fresh=True)
    diagnoses = {item["id"]: item for item in report["diagnoses"]}

    assert diagnoses["log:database_locked"]["severity"] == "warning"
    assert diagnoses["log:traceback"]["severity"] == "critical"
    assert diagnoses["log:module_missing"]["severity"] == "critical"
    assert "Traceback" in diagnoses["log:traceback"]["evidence"]["sample"]


def test_selfcheck_detects_stale_frontend_build(app_factory: Any, tmp_path: Path) -> None:
    app = app_factory()
    dist = tmp_path / "dist"
    source = tmp_path / "src"
    (dist / "assets").mkdir(parents=True)
    source.mkdir()
    (dist / "assets" / "app.js").write_text("built", encoding="utf-8")
    index = dist / "index.html"
    index.write_text('<script src="/assets/app.js"></script>', encoding="utf-8")
    (source / "App.tsx").write_text("export const App = () => null;", encoding="utf-8")

    older = time.time() - 120
    os.utime(index, (older, older))
    app.state.self_audit.frontend_dist = dist

    report = app.state.self_audit.report(fresh=True)
    stale = [item for item in report["diagnoses"] if item["id"] == "frontend:stale"]

    assert stale
    assert stale[0]["severity"] == "warning"
    assert "npm run build" in stale[0]["remediation"]


def test_test_files_do_not_make_a_fresh_frontend_build_stale(app_factory: Any, tmp_path: Path) -> None:
    app = app_factory()
    dist = tmp_path / "dist"
    source = tmp_path / "src"
    (dist / "assets").mkdir(parents=True)
    source.mkdir()
    (dist / "assets" / "app.js").write_text("built", encoding="utf-8")
    index = dist / "index.html"
    index.write_text('<script src="/assets/app.js"></script>', encoding="utf-8")
    app_file = source / "App.tsx"
    app_file.write_text("export const App = () => null;", encoding="utf-8")
    test_file = source / "App.test.tsx"
    test_file.write_text("it('works', () => undefined);", encoding="utf-8")

    base = time.time() - 120
    os.utime(index, (base, base))
    os.utime(app_file, (base, base))
    os.utime(test_file, (time.time(), time.time()))
    app.state.self_audit.frontend_dist = dist

    report = app.state.self_audit.report(fresh=True)

    assert report["evidence"]["frontend"]["stale"] is False
    assert not [item for item in report["diagnoses"] if item["id"] == "frontend:stale"]


def test_selfcheck_reports_missing_frontend_assets(app_factory: Any, tmp_path: Path) -> None:
    app = app_factory()
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<script src="/assets/gone.js"></script>', encoding="utf-8")
    app.state.self_audit.frontend_dist = dist

    report = app.state.self_audit.report(fresh=True)
    missing = [item for item in report["diagnoses"] if item["id"] == "frontend:missing-assets"]

    assert missing
    assert missing[0]["severity"] == "critical"
    assert missing[0]["evidence"]["missing"] == ["/assets/gone.js"]


def test_upgrade_plan_marks_only_allowlisted_repairs_automatic(app: Any) -> None:
    report = app.state.self_audit.report(fresh=True)

    automatic = [step for step in report["upgrade_plan"] if step["automatic"]]
    assert automatic
    assert all(step["risk"] == "low" for step in automatic)
    assert all(
        step["command"] is None or isinstance(step["command"], str)
        for step in report["upgrade_plan"]
    )
    assert [step["severity"] for step in report["upgrade_plan"]] == sorted(
        (step["severity"] for step in report["upgrade_plan"]),
        key={"critical": 0, "warning": 1, "info": 2}.__getitem__,
    )


def test_heal_runs_only_allowlisted_auto_repairs(app: Any, monkeypatch: Any) -> None:
    audit = app.state.self_audit
    crafted = {
        "state": "DEGRADED",
        "checked_at": "2026-01-01T00:00:00+00:00",
        "duration_ms": 1,
        "health_score": 70,
        "counts": {"critical": 0, "warning": 1, "info": 0, "diagnoses": 2},
        "diagnoses": [
            {
                "id": "capabilities:unknown",
                "severity": "warning",
                "repair": "capabilities.recheck",
                "auto_fixable": True,
            },
            {
                "id": "log:traceback",
                "severity": "critical",
                "repair": None,
                "auto_fixable": False,
            },
        ],
        "coverage": {},
        "evidence": {},
        "auto_repairs": ["capabilities.recheck"],
    }
    calls: list[str] = []

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        calls.append(repair_id)
        return {
            "repair_id": repair_id,
            "label": REPAIRS[repair_id],
            "evidence": {},
            "before": "DEGRADED",
            "after": "HEALTHY",
            "duration_ms": 2,
        }

    monkeypatch.setattr(audit, "run", lambda: crafted)
    monkeypatch.setattr(audit.diagnostics, "repair", fake_repair)

    first = asyncio.run(audit.heal())
    assert calls == ["capabilities.recheck"]
    assert first["performed"][0]["ok"] is True

    second = asyncio.run(audit.heal())
    assert calls == ["capabilities.recheck"]
    assert second["skipped"][0]["reason"] == "cooldown"


def test_selfcheck_api_returns_report(client: Any, authenticated: Any) -> None:
    headers = authenticated()

    response = client.get("/api/v1/selfcheck", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert isinstance(body["diagnoses"], list)
    assert "coverage" in body


def test_selfcheck_heal_api_is_session_protected(client: Any) -> None:
    response = client.post("/api/v1/selfcheck/heal", headers={"Origin": "http://testserver"})

    assert response.status_code in {401, 403}


def _seed_mission(
    database: Any,
    status: str,
    updated_at: str,
    reason: str | None = None,
) -> str:
    mission_id = str(uuid.uuid4())
    database.create_mission(
        {
            "id": mission_id,
            "title": "seed",
            "intent": "seed",
            "mode": "assistant",
            "use_memory": 0,
            "status": status,
            "language": "fa",
            "task_kind": "chat",
            "provider_id": None,
            "model_id": None,
            "result": None,
            "plan_json": None,
            "intent_json": None,
            "failure_reason": reason,
            "created_at": updated_at,
            "updated_at": updated_at,
        }
    )
    return mission_id


def test_mission_evidence_uses_rolling_24h_updated_at_window(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    _seed_mission(app.state.database, "failed", (now - timedelta(hours=1)).isoformat())
    _seed_mission(app.state.database, "blocked_provider", (now - timedelta(hours=2)).isoformat())
    _seed_mission(app.state.database, "failed", (now - timedelta(hours=25)).isoformat())
    _seed_mission(app.state.database, "completed", (now - timedelta(minutes=10)).isoformat())

    evidence = app.state.self_audit._mission_evidence()

    assert evidence["window"]["basis"] == "updated_at"
    assert evidence["window"]["hours"] == 24
    assert evidence["recent_failure_count"] == 2
    assert evidence["recent_blocked_count"] == 1
    assert evidence["recent_completed_count"] == 1
    assert len(evidence["recent_failures"]) == 2


def test_later_success_does_not_suppress_mission_warning(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    _seed_mission(
        app.state.database,
        "failed",
        (now - timedelta(hours=2)).isoformat(),
        "provider auth failed",
    )
    _seed_mission(app.state.database, "completed", (now - timedelta(hours=1)).isoformat())

    report = app.state.self_audit.report(fresh=True)
    diagnosis = next(
        item for item in report["diagnoses"] if item["id"] == "missions:recent-failures"
    )

    assert diagnosis["severity"] == "warning"
    # The 24 h mission window is history: visible, but not part of the
    # present-tense score. Recompute from every non-mission diagnosis and
    # require an exact match, so a current warning still lowers the score.
    scored = [
        item for item in report["diagnoses"] if not item["id"].startswith("missions:")
    ]
    expected_score = max(
        0,
        100
        - 25 * sum(1 for item in scored if item["severity"] == "critical")
        - 10 * sum(1 for item in scored if item["severity"] == "warning"),
    )
    expected_state = (
        "ERROR"
        if any(item["severity"] == "critical" for item in scored)
        else "DEGRADED"
        if any(item["severity"] == "warning" for item in scored)
        else "HEALTHY"
    )
    assert report["health_score"] == expected_score
    assert report["state"] == expected_state
    assert report["score_basis"]["excluded_ids"] == ["missions:recent-failures"]
    assert report["score_basis"]["excluded_historical"] >= 1
    assert report["counts"]["diagnoses"] == len(report["diagnoses"])
    assert diagnosis["evidence"]["last_completed_at"]
    assert diagnosis["evidence"]["recent_completed_count"] == 1
    assert diagnosis["evidence"]["success_after_last_failure"] is True
    assert diagnosis["evidence"]["failures_after_last_success"] is False


def test_health_dimensions_separate_runtime_tests_provider_and_history(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    _seed_mission(app.state.database, "blocked_provider", (now - timedelta(hours=1)).isoformat())

    report = app.state.self_audit.report(fresh=True)
    dimensions = report["health_dimensions"]

    assert dimensions["current_runtime"]["diagnostics_state"] == report["evidence"]["diagnostics"]["state"]
    assert dimensions["provider"]["check_status"] in {"ok", "warning", "error"}
    assert isinstance(dimensions["provider"]["auth_failed_routes"], list)
    assert dimensions["recent_missions"]["recent_failure_count"] == 1
    assert dimensions["tests"]["collected"] is False
    assert not any(item["id"].startswith("test:") for item in report["diagnoses"])


def test_mission_evidence_total_is_not_truncated_by_display_limit(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    for index in range(12):
        _seed_mission(
            app.state.database,
            "failed",
            (now - timedelta(minutes=index + 1)).isoformat(),
            f"failure-{index}",
        )

    report = app.state.self_audit.report(fresh=True)
    diagnosis = next(
        item for item in report["diagnoses"] if item["id"] == "missions:recent-failures"
    )

    assert diagnosis["evidence"]["total"] == 12
    assert diagnosis["evidence"]["failed_execution"] == 12
    assert diagnosis["evidence"]["blocked_provider"] == 0
    assert len(diagnosis["evidence"]["ids"]) == 10


def test_provider_blocked_missions_are_named_as_a_provider_problem(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    for index in range(3):
        _seed_mission(
            app.state.database,
            "blocked_provider",
            (now - timedelta(minutes=index + 1)).isoformat(),
            "no provider reachable",
        )

    report = app.state.self_audit.report(fresh=True)
    diagnosis = next(
        item for item in report["diagnoses"] if item["id"] == "missions:recent-failures"
    )

    assert diagnosis["severity"] == "warning"
    assert "مسیر مدل مسدود بود" in diagnosis["title"]
    assert "خطای اجرا" not in diagnosis["title"]
    assert diagnosis["evidence"]["failed_execution"] == 0
    assert diagnosis["evidence"]["blocked_provider"] == 3


def test_mixed_mission_failures_report_both_causes(app_factory: Any) -> None:
    app = app_factory()
    now = datetime.now(UTC)
    _seed_mission(app.state.database, "blocked_provider", (now - timedelta(minutes=2)).isoformat())
    _seed_mission(app.state.database, "failed", (now - timedelta(minutes=3)).isoformat())

    report = app.state.self_audit.report(fresh=True)
    diagnosis = next(
        item for item in report["diagnoses"] if item["id"] == "missions:recent-failures"
    )

    assert "خطای اجرا" in diagnosis["title"]
    assert "مسیر مسدود" in diagnosis["title"]
    assert diagnosis["evidence"]["failed_execution"] == 1
    assert diagnosis["evidence"]["blocked_provider"] == 1


def test_log_evidence_reads_supervisor_log_when_daemon_log_is_stale(
    app: Any, tmp_path: Path
) -> None:
    stale = tmp_path / "daemon.log"
    stale.write_text("INFO old daemon start\n", encoding="utf-8")
    older = time.time() - 3600
    os.utime(stale, (older, older))
    supervised = tmp_path / "current"
    supervised.write_text(
        "INFO supervised start\n"
        "ERROR database is locked\n"
        "Traceback (most recent call last):\n"
        "token=super-secret-value must never be shown\n",
        encoding="utf-8",
    )
    app.state.self_audit.log_path = stale
    app.state.self_audit.supervisor_log_path = supervised

    evidence = app.state.self_audit.report(fresh=True)["evidence"]["log"]
    assert evidence["exists"] is True
    assert evidence["stale_primary"] is True
    assert evidence["counts"]["database_locked"] >= 1
    assert evidence["counts"]["traceback"] >= 1
    assert "Traceback" in evidence["samples"]["traceback"]
    assert "super-secret-value" not in json.dumps(evidence)


def test_missing_supervisor_log_is_honest(app: Any, tmp_path: Path) -> None:
    only = tmp_path / "daemon-only.log"
    only.write_text("INFO start\n", encoding="utf-8")
    app.state.self_audit.log_path = only
    app.state.self_audit.supervisor_log_path = tmp_path / "missing-current"

    evidence = app.state.self_audit.report(fresh=True)["evidence"]["log"]
    assert evidence["exists"] is True
    assert evidence["counts"] == {}
    assert evidence["samples"] == {}
    assert evidence["paths"][str(app.state.self_audit.supervisor_log_path)] is False


def test_heal_is_not_disabled_by_a_short_device_uptime(
    app: Any, monkeypatch: Any
) -> None:
    """A fresh boot has monotonic() < cooldown; "never repaired" is not a repair."""

    audit = app.state.self_audit
    crafted = {
        "state": "DEGRADED",
        "diagnoses": [
            {
                "id": "capabilities:unknown",
                "severity": "warning",
                "repair": "capabilities.recheck",
                "auto_fixable": True,
            }
        ],
    }
    calls: list[str] = []

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        calls.append(repair_id)
        return {
            "repair_id": repair_id,
            "label": REPAIRS[repair_id],
            "evidence": {},
            "before": "DEGRADED",
            "after": "HEALTHY",
            "duration_ms": 1,
        }

    monkeypatch.setattr(audit, "run", lambda: crafted)
    monkeypatch.setattr(audit.diagnostics, "repair", fake_repair)
    monkeypatch.setattr(audit, "_last_repair", {})
    monkeypatch.setattr("xgpt_os.core.self_audit.time.monotonic", lambda: 42.0)

    result = asyncio.run(audit.heal())
    assert calls == ["capabilities.recheck"]
    assert result["performed"][0]["ok"] is True


def test_a_touched_source_with_a_matching_build_stamp_is_not_stale(
    app_factory: Any, tmp_path: Path
) -> None:
    """The build stamp proves content parity where mtime only proves activity.

    Saving a file with identical bytes bumps its timestamp. The old check then
    announced "the served build lacks recent UI changes" while the update engine
    called the same bundle UNCHANGED — two panels contradicting each other about
    one build.
    """

    app = app_factory()
    frontend = tmp_path / "frontend"
    dist = frontend / "dist"
    source = frontend / "src"
    (dist / "assets").mkdir(parents=True)
    source.mkdir(parents=True)
    (dist / "assets" / "app.js").write_text("built", encoding="utf-8")
    (dist / "index.html").write_text('<script src="/assets/app.js"></script>', encoding="utf-8")
    (source / "App.tsx").write_text("export const App = () => null;", encoding="utf-8")
    (dist / "build-info.json").write_text(
        json.dumps({"srcHash": rt.src_fingerprint(source)}), encoding="utf-8"
    )
    older = time.time() - 3600
    os.utime(dist / "index.html", (older, older))
    app.state.self_audit.frontend_dist = dist

    evidence = app.state.self_audit.report(fresh=True)["evidence"]["frontend"]

    assert evidence["build_stamp"] == evidence["source_hash"]
    assert evidence["stale"] is False
    assert not [
        item
        for item in app.state.self_audit.report(fresh=True)["diagnoses"]
        if item["id"] == "frontend:stale"
    ]


def test_an_old_address_in_use_line_is_history_when_the_port_answers(app: Any) -> None:
    audit = app.state.self_audit
    log = {
        "counts": {"address_in_use": 4},
        "samples": {"address_in_use": "ERROR address already in use"},
    }
    healthy = {"diagnostics": {"checks": [{"id": "port", "status": "ok"}]}}
    [diagnosis] = audit._diagnose_log(log, healthy)
    assert diagnosis["severity"] == "info"
    assert "تاریخی" in diagnosis["cause"]
    assert diagnosis["evidence"]["port_status_now"] == "ok"

    conflicting = {"diagnostics": {"checks": [{"id": "port", "status": "error"}]}}
    [diagnosis] = audit._diagnose_log(log, conflicting)
    assert diagnosis["severity"] == "critical"


def test_a_permission_gate_is_not_a_critical_failure(app: Any) -> None:
    """`capabilities.recheck` cannot grant an Android permission."""

    [diagnosis] = app.state.self_audit._diagnose_capabilities(
        [
            {
                "id": "shizuku.doze.whitelist",
                "state": "PERMISSION_REQUIRED",
                "reason": None,
                "checked_at": "2026-12-14T00:00:00Z",
            }
        ]
    )
    assert diagnosis["severity"] == "warning"
    assert diagnosis["repair"] is None
    assert "منتظر اجازهٔ شماست" in diagnosis["title"]


def test_a_historical_log_line_is_not_an_upgrade_plan_item(app: Any) -> None:
    audit = app.state.self_audit
    evidence = {
        "coverage": {
            "probe_only": [],
            "capabilities": 0,
            "available": 0,
            "actions": 0,
            "tools": 0,
            "with_actions": [],
            "tested_actions": [],
        }
    }
    historical = {
        "id": "log:address_in_use",
        "severity": "info",
        "title": "تداخل پورت در یک اجرای قبلی",
        "remediation": "اقدامی لازم نیست.",
        "repair": None,
        "auto_fixable": False,
        "risk": "low",
    }
    probe_only = {
        "id": "capabilities:never-checked",
        "severity": "info",
        "title": "1 توانایی هرگز آزمون نشده است",
        "remediation": "بررسی را اجرا کنید.",
        "repair": "capabilities.recheck",
        "auto_fixable": True,
    }
    plan = audit._upgrade_plan([historical, probe_only], evidence)
    ids = [step["id"] for step in plan]

    assert "plan:log:address_in_use" not in ids
    assert "plan:capabilities:never-checked" in ids, "an automatic one-click fix stays"


def _heal_crafted_report(state: str = "DEGRADED") -> dict[str, Any]:
    return {
        "state": state,
        "diagnoses": [
            {
                "id": "capabilities:unknown",
                "severity": "warning",
                "repair": "capabilities.recheck",
                "auto_fixable": True,
            }
        ],
    }


def test_heal_reports_an_unchanged_repair_as_unverified_and_backs_off(
    app: Any, monkeypatch: Any
) -> None:
    """N.25: 182 of 183 live heal rows were DEGRADED -> DEGRADED with ok:true.

    ``ok`` stays the execution proof (same split as dashboard_health.heal);
    ``changed``/``verified`` carry the improvement proof, and a no-op backs
    off exponentially instead of re-probing (and re-auditing) every hour.
    """

    audit = app.state.self_audit
    monkeypatch.setattr(audit, "run", lambda: _heal_crafted_report())
    calls: list[str] = []

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        calls.append(repair_id)
        return {
            "repair_id": repair_id,
            "label": REPAIRS[repair_id],
            "evidence": {},
            "before": "DEGRADED",
            "after": "DEGRADED",
            "duration_ms": 1,
        }

    monkeypatch.setattr(audit.diagnostics, "repair", fake_repair)

    first = asyncio.run(audit.heal())
    assert calls == ["capabilities.recheck"]
    performed = first["performed"][0]
    assert performed["ok"] is True  # executed without error
    assert performed["changed"] is False
    assert performed["verified"] is False
    assert performed["outcome"] == "unchanged"
    assert audit._repair_noop_streak["capabilities.recheck"] == 1

    rows = [
        row
        for row in app.state.database.list_audit(50)
        if row["action"] == "selfcheck.heal"
    ]
    assert rows, "the executed attempt is still audited evidence"
    details = json.loads(rows[-1]["details_json"])
    assert details["changed"] is False
    assert details["performed"][0]["outcome"] == "unchanged"

    # Cooldown expiry alone must not re-arm a no-op: the backoff still holds.
    audit._last_repair.clear()
    second = asyncio.run(audit.heal())
    assert calls == ["capabilities.recheck"], "backoff must not re-probe"
    assert second["performed"] == []
    assert second["skipped"][0]["reason"] == "unchanged_backoff"
    assert second["skipped"][0]["retry_in_seconds"] > 3600


def test_heal_changed_repair_resets_the_noop_streak(
    app: Any, monkeypatch: Any
) -> None:
    audit = app.state.self_audit
    monkeypatch.setattr(audit, "run", lambda: _heal_crafted_report())
    outcomes = iter(["DEGRADED", "HEALTHY"])

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        return {
            "repair_id": repair_id,
            "label": REPAIRS[repair_id],
            "evidence": {},
            "before": "DEGRADED",
            "after": next(outcomes),
            "duration_ms": 1,
        }

    monkeypatch.setattr(audit.diagnostics, "repair", fake_repair)

    asyncio.run(audit.heal())  # unchanged: streak 1 + backoff armed
    assert audit._repair_noop_streak["capabilities.recheck"] == 1

    audit._last_repair.clear()
    audit._repair_backoff_until["capabilities.recheck"] = 0.0  # backoff expired
    result = asyncio.run(audit.heal())
    performed = result["performed"][0]
    assert performed["changed"] is True
    assert performed["verified"] is True
    assert performed["outcome"] == "changed"
    assert audit._repair_noop_streak["capabilities.recheck"] == 0
    assert "capabilities.recheck" not in audit._repair_backoff_until


async def test_diagnostics_repair_reports_whether_the_state_changed(
    app: Any, monkeypatch: Any
) -> None:
    """dashboard_health reads ``changed`` from the repair result when present."""

    diagnostics = app.state.diagnostics
    states = iter([{"state": "DEGRADED"}, {"state": "DEGRADED"}])
    monkeypatch.setattr(diagnostics, "run", lambda: next(states))

    result = await diagnostics.repair("dirs.ensure")
    assert result["changed"] is False
    assert result["before"] == result["after"] == "DEGRADED"

    rows = [
        row
        for row in app.state.database.list_audit(50)
        if row["action"] == "diagnostics.repair.dirs.ensure"
    ]
    assert rows and json.loads(rows[-1]["details_json"])["changed"] is False
