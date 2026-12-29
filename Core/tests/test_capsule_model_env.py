from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_capsule_enables_the_proven_opencode_bridge() -> None:
    text = (ROOT / "android" / "bundle_runtime.sh").read_text(encoding="utf-8")
    assert 'XGPT_ENABLE_OPENCODE_BRIDGE", "1"' in text
    assert 'XGPT_OPENCODE_BRIDGE_MODEL", "hy4-flash-free"' in text


def test_capsule_marks_runtime_environment_as_embedded() -> None:
    text = (ROOT / "android" / "bundle_runtime.sh").read_text(encoding="utf-8")
    assert 'XGPT_CAPSULE", "1"' in text
