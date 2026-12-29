from __future__ import annotations

from typing import Any


def test_view_integrity_reports_real_endpoints_and_actions(
    client: Any, authenticated: Any
) -> None:
    response = client.get("/api/v1/views/integrity", headers=authenticated())
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["summary"]["total"] == 14
    assert payload["summary"]["working"] >= 8
    by_id = {row["id"]: row for row in payload["views"]}
    assert by_id["assistant"]["status"] == "WORKING"
    assert by_id["environment"]["status"] == "WORKING"
    assert by_id["studio"]["status"] in {"READ_ONLY", "DEMO"}
    for row in payload["views"]:
        assert row["endpoints"], row
        assert isinstance(row["action_count"], int)


def test_real_action_prefixes_are_classified_as_working(client: Any, authenticated: Any) -> None:
    payload = client.get("/api/v1/views/integrity", headers=authenticated()).json()
    by_id = {row["id"]: row for row in payload["views"]}
    for view_id in ("gateway", "brain", "project", "system", "engineering"):
        assert by_id[view_id]["status"] == "WORKING", (view_id, by_id[view_id])
    assert by_id["studio"]["status"] == "READ_ONLY"
