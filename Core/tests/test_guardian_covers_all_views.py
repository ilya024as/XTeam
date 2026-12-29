"""M.1 gate: the guardian must cover every real dashboard view.

The nav list is parsed from App.tsx itself, so adding a view without teaching
the guardian about it fails here instead of silently producing a blind spot.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from xgpt_os.core.dashboard_health import (
    DIAGNOSTIC_SOURCES,
    SECTION_LABELS,
    SECTION_SOURCES,
)

APP_TSX = Path(__file__).resolve().parents[1] / "frontend" / "src" / "App.tsx"


def _nav_ids() -> list[str]:
    """Every id declared in App.tsx NAV_ITEMS (the single source of truth)."""

    text = APP_TSX.read_text(encoding="utf-8")
    block = re.search(r"const NAV_ITEMS[^=]*=\s*\[(.*?)\n\];", text, re.S)
    assert block, "NAV_ITEMS not found in App.tsx"
    return re.findall(r"\{\s*id:\s*'([a-z_]+)'", block.group(1))


def _mobile_ids() -> list[str]:
    text = APP_TSX.read_text(encoding="utf-8")
    block = re.search(r"const MOBILE_NAV_IDS[^=]*=\s*\[(.*?)\];", text, re.S)
    assert block, "MOBILE_NAV_IDS not found in App.tsx"
    return re.findall(r"'([a-z_]+)'", block.group(1))


def test_every_nav_view_has_a_health_section_in_nav_order() -> None:
    nav = _nav_ids()

    assert len(nav) >= 14, "expected the full 14-view navigation"
    assert list(SECTION_SOURCES) == nav, (
        "SECTION_SOURCES must mirror App.tsx NAV_ITEMS exactly, in order"
    )
    assert list(SECTION_LABELS) == nav
    assert set(SECTION_SOURCES) == set(SECTION_LABELS)


def test_every_mobile_tab_is_covered_too() -> None:
    mobile = _mobile_ids()

    assert mobile, "mobile bar ids not found"
    missing = [tab for tab in mobile if tab not in SECTION_SOURCES]
    assert not missing, f"mobile tabs without a guardian section: {missing}"


def test_every_section_has_a_probe_that_can_actually_run() -> None:
    for section_id, sources in SECTION_SOURCES.items():
        assert sources, f"section {section_id} has no source"
        for source in sources:
            known = source in DIAGNOSTIC_SOURCES or source.startswith(
                ("assistant", "missions", "project", "knowledge", "engineering",
                 "tools", "settings", "environment", "studio", "runtime")
            )
            assert known, f"section {section_id} references unknown source {source}"


def test_report_covers_all_sections(app: Any) -> None:
    report = app.state.dashboard_health.check()
    ids = [section["id"] for section in report["sections"]]

    assert ids == _nav_ids()
    for section in report["sections"]:
        assert section["sources"], f"{section['id']} produced no evidence"
        for source in section["sources"]:
            assert source["detail"], f"{section['id']}/{source['id']} has no detail"


SYSTEM_PANEL = Path(__file__).resolve().parents[1] / "frontend" / "src" / "SystemPanel.tsx"


def test_every_evidence_key_has_a_persian_label() -> None:
    """The card must not print a bare internal key as its only heading.

    Live defect (2026-12-12): the owner saw rows titled "knowledge",
    "engineering", "terminal", "environment", "studio" and "tools" inside an
    otherwise Persian card.
    """

    text = SYSTEM_PANEL.read_text(encoding="utf-8")
    block = re.search(r"const SOURCE_LABELS[^=]*=\s*\{(.*?)\n\};", text, re.S)
    assert block, "SOURCE_LABELS not found in SystemPanel.tsx"
    labels = dict(re.findall(r"(\w+):\s*'([^']*)'", block.group(1)))

    required = set(DIAGNOSTIC_SOURCES)
    for sources in SECTION_SOURCES.values():
        required.update(sources)

    missing = sorted(key for key in required if key not in labels)
    assert not missing, f"evidence keys without a Persian label: {missing}"
    for key, label in labels.items():
        assert label.strip(), f"empty label for {key}"
        assert not re.fullmatch(r"[A-Za-z_]+", label), f"{key} still shows an English key"
