from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from xgpt_os import __version__


def test_project_route_merges_live_observed_facts_with_provenance(
    client: TestClient, authenticated: Any
) -> None:
    assert client.get("/api/v1/project").status_code in {401, 403}
    response = client.get("/api/v1/project", headers=authenticated())
    assert response.status_code == 200
    payload = response.json()

    # Static identity is preserved for existing dashboard consumers.
    assert payload["id"] == "xgpt-os"
    assert payload["name"] == "XGPT OS"
    assert payload["security_invariants"]
    assert "verified_runtime" in payload

    live = payload["live"]
    settings = client.app.state.settings
    assert live["version"] == __version__
    assert live["data_root"] == str(settings.data_dir)
    assert live["workspace"]["path"] == str(settings.workspace_dir)
    assert live["database"]["healthy"] is True
    assert live["capabilities"]["registered"] == len(
        client.app.state.capability_registry.describe_all()
    )
    assert live["capabilities"]["registered"] >= 21

    provenance = payload["provenance"]
    assert provenance["mutates_code_or_database"] is False
    assert provenance["observed_at"]
    assert "project.py" in provenance["static_source"]
