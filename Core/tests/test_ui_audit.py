from __future__ import annotations

from pathlib import Path
from typing import Any

from xgpt_os.core.ui_audit import UIAudit, register_ui_actions
from xgpt_os.schemas import RiskLevel


def _frontend(tmp_path: Path, *, complete: bool = True) -> Path:
    root = tmp_path / "frontend"
    src = root / "src"
    src.mkdir(parents=True)
    deps = {
        "framer-motion": "^15.0.0",
        "clsx": "^2.0.0",
        "date-fns": "^4.0.0",
        "react-error-boundary": "^4.0.0",
        "axe-core": "^4.0.0",
    }
    dev = deps if complete else {}
    (root / "package.json").write_text(
        __import__("json").dumps(
            {
                "dependencies": deps if complete else {"react": "19.3.1"},
                "devDependencies": dev,
            }
        ),
        encoding="utf-8",
    )
    (root / "index.html").write_text('<html dir="rtl"></html>', encoding="utf-8")
    tokens = "\n".join(f"  --token-{i}: #fff;" for i in range(14))
    (src / "styles.css").write_text(
        ":root {\n" + tokens + "\n}\n"
        "@media (max-width: 700px) {}\n@media (min-width: 900px) {}\n"
        "@media (prefers-reduced-motion: reduce) {}\n@media print {}\n"
        "@keyframes fade { from { opacity: 0 } to { opacity: 1 } }\n",
        encoding="utf-8",
    )
    (src / "App.tsx").write_text(
        "const x = lazy(() => import('./Panel'));\n"
        "<button aria-label=\"ok\" />\n<ErrorBoundary />\n",
        encoding="utf-8",
    )
    for i in range(6):
        (src / f"Panel{i}.test.tsx").write_text("export {};\n", encoding="utf-8")
    (src / "Panel0.tsx").write_text("export {};\n", encoding="utf-8")
    assets = root / "dist" / "assets"
    assets.mkdir(parents=True)
    (assets / "index-abc.js").write_bytes(b"x" * 1024)
    return root


def test_complete_dashboard_scores_high_and_reports_passes(tmp_path: Path) -> None:
    audit = UIAudit(_frontend(tmp_path))
    snapshot = audit.snapshot()

    assert snapshot["score"] >= 90, snapshot
    assert snapshot["counts"]["fail"] == 0
    ids = {item["id"] for item in snapshot["findings"]}
    assert {"motion", "rtl", "accessibility", "error-boundary", "lazy", "bundle"} <= ids
    assert any(item["id"] == "lib:framer-motion" and item["state"] == "PASS" for item in snapshot["findings"])


def test_missing_tooling_is_reported_with_prioritized_actions(tmp_path: Path) -> None:
    audit = UIAudit(_frontend(tmp_path, complete=False))
    snapshot = audit.snapshot()

    assert snapshot["score"] < 60
    missing = {item["id"] for item in snapshot["recommendations"]}
    assert {"lib:framer-motion", "lib:react-error-boundary"} <= missing
    priorities = [item["priority"] for item in snapshot["recommendations"]]
    assert priorities == sorted(priorities, reverse=True)
    # Every recommendation carries a concrete action, not just a label.
    assert all(item["action"] for item in snapshot["recommendations"])


def test_audit_is_read_only_and_deterministic(tmp_path: Path) -> None:
    root = _frontend(tmp_path)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    audit = UIAudit(root)
    first = audit.snapshot()
    second = audit.snapshot()
    after = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    assert first == second
    assert before == after


def test_registered_action_is_low_risk_and_model_callable(tmp_path: Path) -> None:
    audit = UIAudit(_frontend(tmp_path))

    class Gateway:
        def __init__(self) -> None:
            self.specs: list[Any] = []

        def register(self, spec: Any) -> None:
            self.specs.append(spec)

    gateway = Gateway()
    register_ui_actions(gateway, audit)

    assert [spec.id for spec in gateway.specs] == ["ui.audit"]
    spec = gateway.specs[0]
    assert spec.risk is RiskLevel.LOW
    assert spec.model_callable is True
    assert spec.validate({}) == {}


def test_ui_audit_endpoint_is_session_protected(client: Any, authenticated: Any) -> None:
    response = client.get("/api/v1/ui-audit", headers=authenticated())

    assert response.status_code == 200, response.text
    body = response.json()
    assert 0 <= body["score"] <= 100
    assert body["counts"]["total"] == len(body["findings"])
    assert "recommendations" in body
    assert "dependencies" in body["inventory"]
