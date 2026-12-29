"""M.1 gate: the periodic guardian tick is read-only and persists its verdict."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xgpt_os.config import Settings
from xgpt_os.core.dashboard_health import SECTION_SOURCES


def test_health_tick_persists_a_snapshot_next_to_the_other_state(
    app: Any,
) -> None:
    agent = app.state.dashboard_health
    payload = agent.health_tick()

    assert payload["persisted"] is True
    path = Path(app.state.settings.data_dir) / "health_tick.json"
    assert path.exists(), "the tick must leave evidence on disk"

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["status"] in {"PASS", "WARN", "FAIL"}
    assert 0 <= stored["score"] <= 100
    assert [item["id"] for item in stored["sections"]] == list(SECTION_SOURCES)


def test_health_tick_keeps_live_model_snapshot(app: Any) -> None:
    agent = app.state.dashboard_health
    models = {"checked_at": "2026-12-16T00:00:00Z", "responsive_count": 3, "state": "ok"}
    payload = agent.health_tick(models=models)

    assert payload["models"] == models
    stored = json.loads((Path(app.state.settings.data_dir) / "health_tick.json").read_text())
    assert stored["models"]["responsive_count"] == 3


def test_plain_health_tick_preserves_recent_model_snapshot(app: Any) -> None:
    agent = app.state.dashboard_health
    from datetime import UTC, datetime

    models = {
        "checked_at": datetime.now(UTC).isoformat(),
        "responsive_count": 2,
        "state": "ok",
    }
    agent.health_tick(models=models)
    plain = agent.health_tick()
    assert plain["models"] == models


def test_health_tick_does_not_mutate_database_or_runtime(app: Any) -> None:
    agent = app.state.dashboard_health
    database = app.state.database

    before_tables = {
        table for table in _table_names(database)
    }
    before_missions = len(app.state.mission_manager.list(limit=50))

    agent.health_tick()

    after_tables = {table for table in _table_names(database)}
    after_missions = len(app.state.mission_manager.list(limit=50))
    assert after_tables == before_tables, "a tick must not migrate the schema"
    assert after_missions == before_missions, "a tick must not create work"


def _table_names(database: Any) -> list[str]:
    connection = database.connection() if hasattr(database, "connection") else None
    if connection is None:
        return []
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    return [row[0] for row in rows.fetchall()]


def test_health_tick_reads_fresh_probes_not_the_cache(app: Any) -> None:
    agent = app.state.dashboard_health

    first = agent.check()
    assert agent.check()["cache"] == "hit"

    tick = agent.health_tick()
    assert tick["checked_at"] >= first["checked_at"]
    # The tick drops the cache before probing, so the snapshot is fresh.
    # The returned report is the fresh one; a subsequent check may reuse it.
    assert tick["status"] in {"PASS", "WARN", "FAIL"}
    assert tick["cache"] == "fresh"


def test_last_tick_returns_none_before_any_tick(app: Any) -> None:
    app.state.dashboard_health.invalidate()
    assert app.state.dashboard_health.last_tick() is None


def test_a_corrupt_tick_file_never_breaks_the_guardian(app: Any) -> None:
    path = Path(app.state.settings.data_dir) / "health_tick.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")

    assert app.state.dashboard_health.last_tick() is None


def test_interval_is_configurable_and_zero_disables_it() -> None:
    assert Settings(dashboard_health_interval_seconds=0).dashboard_health_interval_seconds == 0
    assert Settings(dashboard_health_interval_seconds=60).dashboard_health_interval_seconds == 60

    try:
        Settings(dashboard_health_interval_seconds=-1)
    except ValueError as exc:
        assert "Dashboard health interval" in str(exc)
    else:
        raise AssertionError("a negative interval must be rejected")
