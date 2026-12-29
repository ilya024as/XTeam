"""The Git Sync panel reads one envelope, so every method must return it.

Observed live on the owner's device (2026-12-12): the Settings view showed
«وضعیت Git Sync خوانده نشد» and «نیازمند تنظیم» while `GET /update/git-sync`
answered 200 with a configured token. The client is typed as
`{ git_sync: GitSyncStatus }` and dereferences `r.git_sync.username`; the GET
route returned the bare status, so that dereference threw a TypeError and the
UI reported a network failure that never happened.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.core import git_sync


def test_get_returns_the_same_envelope_as_write(
    client: TestClient, authenticated: Any
) -> None:
    response = client.get("/api/v1/update/git-sync", headers=authenticated())

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"git_sync"}
    status = payload["git_sync"]
    for key in ("configured", "enabled", "username", "token_masked"):
        assert key in status, f"missing {key} in {sorted(status)}"


def test_get_reports_a_configured_repository(
    client: TestClient, authenticated: Any
) -> None:
    """The exact state the panel failed to display."""

    data_dir = client.app.state.settings.data_dir
    git_sync.save(
        data_dir, token="ghp_exampletoken1234567890", username="owner", enabled=True
    )

    payload = client.get("/api/v1/update/git-sync", headers=authenticated()).json()

    assert payload["git_sync"]["configured"] is True
    assert payload["git_sync"]["username"] == "owner"
    # The token itself must never leave the server.
    assert "ghp_exampletoken1234567890" not in str(payload)


def test_get_requires_a_session(client: TestClient) -> None:
    response = client.get("/api/v1/update/git-sync")

    assert response.status_code == 401
