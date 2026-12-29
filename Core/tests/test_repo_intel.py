from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from xgpt_os.core.repo_intel import CATEGORIES, RepositoryIntelligence


def _build_tree(root: Path) -> None:
    files = {
        "Installer.py": "print('installer')\n",
        "Core/xgpt_os/core/a.py": "VALUE = 1\n",
        "Core/xgpt_os/core/broken.py": "def broken(:\n",
        "Core/xgpt_os/core/empty.py": "",
        "Core/frontend/dist/assets/app.js": "console.log('built')\n",
        "Core/docs/XGPT-OLD-REPORT.md": "# old report\n",
        "Core/docs/notes1.md": "same content\n",
        "Core/docs/notes2.md": "same content\n",
        "android/keystore/debug.keystore": "not a real key\n",
        "android/app/src/main/assets/runtime.zip": "zip-placeholder\n",
        "android/app/build/outputs/x.apk": "apk-placeholder\n",
        "Core/xgpt_os/core/stale.tmp": "temp\n",
    }
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (root / ".env").write_text("XGPT_SECRET_VALUE=super-secret-123\n", encoding="utf-8")


def test_classification_covers_the_repository_categories(tmp_path: Path) -> None:
    _build_tree(tmp_path)
    intel = RepositoryIntelligence(tmp_path)
    snapshot = intel.snapshot()

    assert snapshot["read_only"] is True
    assert snapshot["deletes_files"] is False
    assert set(snapshot["summary"]["categories"]) == set(CATEGORIES)

    def category_of(rel: str) -> str:
        for category, items in snapshot["categories"].items():
            if any(item["path"] == rel for item in items):
                return category
        raise AssertionError(f"{rel} missing from snapshot")

    assert category_of("Installer.py") == "REQUIRED"
    assert category_of("Core/xgpt_os/core/a.py") == "ACTIVE"
    assert category_of("Core/xgpt_os/core/broken.py") == "BROKEN"
    assert category_of("Core/xgpt_os/core/empty.py") == "INCOMPLETE"
    assert category_of("Core/frontend/dist/assets/app.js") == "GENERATED"
    assert category_of("android/app/src/main/assets/runtime.zip") == "GENERATED"
    assert category_of("Core/docs/XGPT-OLD-REPORT.md") == "LEGACY"
    assert category_of("Core/xgpt_os/core/stale.tmp") == "UNUSED"
    # Build outputs are pruned and never read as source.
    assert "android/app/build/outputs/x.apk" not in json.dumps(snapshot)
    # The duplicate doc is flagged, the canonical first copy is not.
    assert category_of("Core/docs/notes1.md") == "UNKNOWN"
    assert category_of("Core/docs/notes2.md") == "DUPLICATE"


def test_sensitive_paths_are_never_read_or_quarantined(tmp_path: Path) -> None:
    _build_tree(tmp_path)
    snapshot = RepositoryIntelligence(tmp_path).snapshot()
    serialized = json.dumps(snapshot)
    assert "super-secret-123" not in serialized
    assert ".env" not in json.dumps(
        [candidate["path"] for candidate in snapshot["quarantine_manifest"]["candidates"]]
    )
    assert "android/keystore/debug.keystore" not in json.dumps(
        [candidate["path"] for candidate in snapshot["quarantine_manifest"]["candidates"]]
    )
    sensitive_entries = [
        item
        for items in snapshot["categories"].values()
        for item in items
        if item.get("sensitive")
    ]
    assert {item["path"] for item in sensitive_entries} >= {".env", "android/keystore/debug.keystore"}


def test_quarantine_is_a_manifest_only_and_deletes_nothing(tmp_path: Path) -> None:
    _build_tree(tmp_path)
    before = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    snapshot = RepositoryIntelligence(tmp_path).snapshot()
    after = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    assert before == after

    manifest = snapshot["quarantine_manifest"]
    assert "manifest only" in manifest["action"]
    assert manifest["excluded_sensitive"] is True
    candidates = {item["path"]: item for item in manifest["candidates"]}
    assert "Core/docs/XGPT-OLD-REPORT.md" in candidates
    assert candidates["Core/docs/XGPT-OLD-REPORT.md"]["requires_review"] is True
    assert candidates["Core/xgpt_os/core/broken.py"]["category"] == "BROKEN"
    assert all(candidate["suggested_quarantine_path"].startswith("quarantine/") for candidate in candidates.values())


def test_repository_intel_route_is_read_only_and_protected(
    client: TestClient, authenticated: Any
) -> None:
    assert client.get("/api/v1/repository/intel").status_code in {401, 403}
    response = client.get("/api/v1/repository/intel", headers=authenticated())
    assert response.status_code == 200
    payload = response.json()
    assert payload["read_only"] is True
    assert payload["deletes_files"] is False
    assert payload["summary"]["scanned_paths"] > 0
    assert payload["quarantine_manifest"]["action"].startswith("none")
