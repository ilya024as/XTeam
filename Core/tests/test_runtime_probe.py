"""The dashboard must be able to say "this deployment is stale".

``DashboardHealthAgent._probe_runtime`` is the in-process half of the runtime
truth work (D16). It reads only local files, so it is tested with a temporary
data directory and a fake state object — no app, no database, no network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xgpt_os.core import runtime_truth as rt
from xgpt_os.core.dashboard_health import DashboardHealthAgent


@pytest.fixture(autouse=True)
def _isolate_build_freshness(monkeypatch: Any) -> None:
    """These tests are about auto-update evidence, not this checkout's build.

    ``_probe_runtime`` always inspects the real tree, so a local edit without a
    rebuild would fail the unrelated "dist" source here. The build-freshness
    rules have their own tests in ``test_runtime_verify.py``.
    """

    monkeypatch.setattr(rt, "newest_mtime", lambda *args, **kwargs: 0.0)
    monkeypatch.setattr(rt, "src_fingerprint", lambda *args, **kwargs: None)


def _agent(tmp_path: Path) -> DashboardHealthAgent:
    state = SimpleNamespace(settings=SimpleNamespace(data_dir=tmp_path))
    return DashboardHealthAgent(state=state)


def _write_log(tmp_path: Path, exit_code: int) -> None:
    (tmp_path / "autoupdate.log").write_text(
        "[2026-12-08T21:03:39Z] XGPT independent auto-update starting\n"
        "Git fetch failed:\n\n"
        "fatal: couldn't find remote ref reconcile/x\n\n"
        f"[2026-12-08T21:03:42Z] finished with exit={exit_code}\n",
        encoding="utf-8",
    )


CORE = Path(__file__).resolve().parents[1]


def _autoupdate_finding(data_dir: Path) -> tuple[str, str, str]:
    """The auto-update rule alone, from the real ``deploy_findings``.

    The aggregate status must not be used here: ``deploy_findings`` also judges
    this checkout's build, and CI has no ``Core/frontend/dist`` (it is
    gitignored), so the aggregate is FAIL there for a reason unrelated to
    auto-update. That is exactly what turned these two tests red only in CI.
    """

    findings = rt.deploy_findings(CORE, data_dir)
    matches = [finding for finding in findings if finding[1] == "autoupdate"]
    assert len(matches) == 1, f"expected one autoupdate finding, got {findings}"
    return matches[0]


def test_a_failed_autoupdate_is_a_fail_with_the_real_reason(tmp_path: Path) -> None:
    _write_log(tmp_path, 1)
    status, _key, detail = _autoupdate_finding(tmp_path)
    assert status == rt.FAIL
    assert "couldn't find remote ref" in detail


def test_no_autoupdate_log_is_pass_when_autoupdate_is_not_installed(tmp_path: Path) -> None:
    status, _key, detail = _autoupdate_finding(tmp_path)
    assert status == rt.PASS
    assert detail == "not installed"


def test_an_installed_autoupdate_that_never_ran_is_a_warning(tmp_path: Path) -> None:
    (tmp_path / "autoupdate.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    status, _key, detail = _autoupdate_finding(tmp_path)
    assert status == rt.WARN
    assert detail == "installed but has never logged a run"


def test_the_failed_autoupdate_reaches_the_owner_in_persian(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        rt,
        "deploy_findings",
        lambda core, data_dir: [
            (rt.PASS, "git", "ok"),
            (
                rt.FAIL,
                "autoupdate",
                "last run 2026-12-08T21:03:39Z exited 1: fatal: couldn't find remote ref",
            ),
        ],
    )
    status, detail = _agent(tmp_path)._probe_runtime()
    assert status == "FAIL"
    assert "به‌روزرسانی خودکار ناموفق بود" in detail
    assert "couldn't find remote ref" in detail


def test_a_current_tree_passes(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(
        rt,
        "deploy_findings",
        lambda core, data_dir: [(rt.PASS, "dist", "fresh")],
    )
    status, detail = _agent(tmp_path)._probe_runtime()
    assert status == "PASS"
    assert "هم‌خوان" in detail


def test_a_stale_build_is_reported_as_a_warning(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(
        rt,
        "deploy_findings",
        lambda core, data_dir: [
            (rt.PASS, "git", "ok"),
            (rt.WARN, "dist", "src is 60s newer than dist"),
        ],
    )
    status, detail = _agent(tmp_path)._probe_runtime()
    assert status == "WARN"
    assert "ساخت فرانت‌اند" in detail
    assert "60s newer" in detail


def test_a_missing_git_tree_is_explained_in_persian(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(
        rt,
        "deploy_findings",
        lambda core, data_dir: [(rt.WARN, "git", "no .git under /root/XGPT")],
    )
    status, detail = _agent(tmp_path)._probe_runtime()
    assert status == "WARN"
    assert "بدون مخزن git" in detail


def test_the_runtime_source_is_part_of_the_system_section() -> None:
    from xgpt_os.core.dashboard_health import SECTION_SOURCES

    assert "runtime" in SECTION_SOURCES["system"]
