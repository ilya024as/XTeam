"""Tests for the read-only runtime truth helpers and report.

``xgpt_os/core/runtime_truth.py`` holds the file-reading rules that both the
operator script and the in-process dashboard probe use, so those are tested
directly. The script adds the network comparison and the human report; its one
network case serves a real directory over a real socket rather than mocking
``urlopen``.
"""

from __future__ import annotations

import functools
import http.server
import importlib.util
import json
import sqlite3
import threading
from pathlib import Path
from types import ModuleType

import pytest

from xgpt_os.core import runtime_truth as rt

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "xgpt_runtime_verify.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("xgpt_runtime_verify", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load()


# --- asset extraction -------------------------------------------------------


def test_asset_refs_reads_script_and_stylesheet_in_order() -> None:
    html = (
        '<script type="module" crossorigin src="/assets/index-abc.js"></script>'
        '<link rel="stylesheet" crossorigin href="/assets/index-def.css">'
    )
    assert rt.asset_refs(html) == ["index-abc.js", "index-def.css"]


def test_asset_refs_ignores_absolute_and_relative_urls() -> None:
    html = (
        '<script src="https://cdn.example/x.js"></script>'
        '<link href="/icons/mark.svg">'
        '<link href="./assets/local.js">'
    )
    assert rt.asset_refs(html) == []


def test_asset_refs_on_a_shell_without_assets_is_empty() -> None:
    assert rt.asset_refs("<!doctype html><html></html>") == []


# --- auto-update log --------------------------------------------------------


def test_last_autoupdate_reports_the_newest_run_and_its_real_reason(tmp_path: Path) -> None:
    log = tmp_path / "autoupdate.log"
    log.write_text(
        "\n[2026-12-01T00:00:00Z] XGPT independent auto-update starting\n"
        "Checking origin/main for updates…\n"
        "[2026-12-01T00:00:05Z] finished with exit=0\n"
        "\n[2026-12-08T21:03:39Z] XGPT independent auto-update starting\n"
        "Checking origin/reconcile/x for updates…\n"
        "Git fetch failed:\n"
        "\n"
        "fatal: couldn't find remote ref reconcile/x\n"
        "\n[2026-12-08T21:03:42Z] finished with exit=1\n",
        encoding="utf-8",
    )
    record = rt.last_autoupdate(log)
    assert record is not None
    assert record["started_at"] == "2026-12-08T21:03:39Z"
    assert record["exit"] == 1
    # The generic header alone is useless; the fatal line is the real reason.
    assert record["reason"] == "fatal: couldn't find remote ref reconcile/x"


def test_last_autoupdate_handles_a_missing_log(tmp_path: Path) -> None:
    assert rt.last_autoupdate(tmp_path / "nope.log") is None


def test_a_killed_run_reports_the_signal_and_the_stage(tmp_path: Path) -> None:
    """exit=143 used to be reported as "no reason logged".

    A run killed by SIGTERM never writes its final report; the only honest
    evidence is the exit code, the shell's "Terminated" line and the last stage
    the engine announced before it died.
    """

    log = tmp_path / "autoupdate.log"
    log.write_text(
        "[2026-12-14T00:39:13Z] XGPT independent auto-update starting\n"
        "  → running launcher verify…\n"
        "  ✔ VERIFYING      3.4s  PASSED — launcher verify\n"
        "  → probing live runtime and served dashboard…\n"
        "Terminated\n"
        "[2026-12-14T00:39:27Z] finished with exit=143\n",
        encoding="utf-8",
    )
    record = rt.last_autoupdate(log)
    assert record is not None
    assert record["exit"] == 143
    assert "SIGTERM (15)" in record["reason"]
    assert "probing live runtime and served dashboard" in record["reason"]


def test_a_killed_run_without_a_stage_still_names_the_signal(tmp_path: Path) -> None:
    log = tmp_path / "autoupdate.log"
    log.write_text(
        "[2026-12-14T00:39:13Z] XGPT independent auto-update starting\n"
        "[2026-12-14T00:39:27Z] finished with exit=137\n",
        encoding="utf-8",
    )
    record = rt.last_autoupdate(log)
    assert record is not None and "SIGKILL (9)" in record["reason"]


def test_last_autoupdate_handles_a_run_that_never_finished(tmp_path: Path) -> None:
    log = tmp_path / "autoupdate.log"
    log.write_text("[2026-12-08T00:00:00Z] XGPT independent auto-update starting\n", encoding="utf-8")
    record = rt.last_autoupdate(log)
    assert record is not None and record["exit"] is None


# --- schema -----------------------------------------------------------------


def test_database_version_is_read_only(tmp_path: Path) -> None:
    path = tmp_path / "xgpt.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version=10")
    connection.commit()
    connection.close()
    before = path.stat().st_mtime_ns
    assert rt.database_version(path) == 10
    assert path.stat().st_mtime_ns == before, "reading must not touch the file"


def test_database_version_returns_none_for_missing_or_broken(tmp_path: Path) -> None:
    assert rt.database_version(tmp_path / "missing.sqlite3") is None
    broken = tmp_path / "broken.sqlite3"
    broken.write_bytes(b"not a database at all")
    assert rt.database_version(broken) is None


def test_code_schema_version_reads_the_marker(tmp_path: Path) -> None:
    source = tmp_path / "database.py"
    source.write_text("connection.execute('PRAGMA user_version=12')", encoding="utf-8")
    assert rt.code_schema_version(source) == 12


def test_code_schema_version_is_none_without_a_marker(tmp_path: Path) -> None:
    source = tmp_path / "database.py"
    source.write_text("# no marker here\n", encoding="utf-8")
    assert rt.code_schema_version(source) is None


# --- freshness --------------------------------------------------------------


def test_newest_mtime_only_counts_requested_suffixes(tmp_path: Path) -> None:
    (tmp_path / "a.tsx").write_text("x", encoding="utf-8")
    (tmp_path / "b.md").write_text("x", encoding="utf-8")
    tsx = (tmp_path / "a.tsx").stat().st_mtime
    newest = rt.newest_mtime(tmp_path, (".tsx",))
    assert newest == pytest.approx(tsx, abs=0.001)


# --- deploy findings --------------------------------------------------------


def _core_tree(tmp_path: Path, *, git: bool, dist: bool = True) -> Path:
    core = tmp_path / "Core"
    (core / "xgpt_os").mkdir(parents=True)
    (core / "xgpt_os" / "database.py").write_text("PRAGMA user_version=10", encoding="utf-8")
    (core / "frontend" / "src").mkdir(parents=True)
    (core / "frontend" / "src" / "App.tsx").write_text("x", encoding="utf-8")
    if dist:
        (core / "frontend" / "dist").mkdir(parents=True)
        (core / "frontend" / "dist" / "index.html").write_text("x", encoding="utf-8")
    if git:
        (tmp_path / ".git").mkdir()
    return core


def _by_key(findings: list[rt.Finding]) -> dict[str, rt.Finding]:
    return {key: (status, key, detail) for status, key, detail in findings}


def test_deploy_findings_flag_a_tree_without_git(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=False)
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["git"][0] == rt.WARN
    assert "auto-update cannot work" in findings["git"][2]


def test_deploy_findings_do_not_flag_a_tree_with_git(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=True)
    findings = _by_key(rt.deploy_findings(core, None))
    assert "git" not in findings


def test_deploy_findings_ignore_autoupdate_that_was_never_installed(
    tmp_path: Path,
) -> None:
    """A deliberate "no auto-update" must not look like a broken runtime."""

    core = _core_tree(tmp_path, git=True)
    data_dir = tmp_path / "state"
    data_dir.mkdir()
    findings = _by_key(rt.deploy_findings(core, data_dir))
    assert findings["autoupdate"] == (rt.PASS, "autoupdate", "not installed")


def test_deploy_findings_warn_when_installed_autoupdate_never_ran(
    tmp_path: Path,
) -> None:
    core = _core_tree(tmp_path, git=True)
    data_dir = tmp_path / "state"
    data_dir.mkdir()
    (data_dir / "autoupdate.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    findings = _by_key(rt.deploy_findings(core, data_dir))
    assert findings["autoupdate"][0] == rt.WARN
    assert "never logged" in findings["autoupdate"][2]


def test_deploy_findings_report_a_failed_autoupdate_as_fail(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=True)
    data_dir = tmp_path / "state"
    data_dir.mkdir()
    (data_dir / "autoupdate.log").write_text(
        "[2026-12-08T21:03:39Z] XGPT independent auto-update starting\n"
        "Git fetch failed:\n\nfatal: couldn't find remote ref x\n\n"
        "[2026-12-08T21:03:42Z] finished with exit=1\n",
        encoding="utf-8",
    )
    findings = _by_key(rt.deploy_findings(core, data_dir))
    assert findings["autoupdate"][0] == rt.FAIL
    assert "couldn't find remote ref" in findings["autoupdate"][2]


def test_deploy_findings_are_pass_for_a_current_tree(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=True)
    data_dir = tmp_path / "state"
    data_dir.mkdir()
    (data_dir / "autoupdate.log").write_text(
        "[2026-12-08T21:03:39Z] XGPT independent auto-update starting\n"
        "[2026-12-08T21:03:42Z] finished with exit=0\n",
        encoding="utf-8",
    )
    findings = rt.deploy_findings(core, data_dir)
    assert rt.worst(findings) == rt.PASS


def test_deploy_findings_flag_a_missing_build(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=True, dist=False)
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.FAIL


def test_deploy_findings_warn_when_the_build_is_older_than_the_source(
    tmp_path: Path,
) -> None:
    core = _core_tree(tmp_path, git=True)
    index = core / "frontend" / "dist" / "index.html"
    source = core / "frontend" / "src" / "App.tsx"
    old = index.stat().st_mtime - 3600
    import os

    os.utime(index, (old, old))
    os.utime(source, (old + 60, old + 60))
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.WARN
    assert "rebuild needed" in findings["dist"][2]


def test_deploy_findings_prove_the_build_came_from_these_sources(
    tmp_path: Path,
) -> None:
    core = _core_tree(tmp_path, git=True)
    src = core / "frontend" / "src"
    stamp = core / "frontend" / "dist" / "build-info.json"
    stamp.write_text(
        json.dumps({"srcHash": rt.src_fingerprint(src)}), encoding="utf-8"
    )
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.PASS
    assert "matches these sources" in findings["dist"][2]


def test_a_touched_source_with_identical_bytes_is_not_a_rebuild_warning(
    tmp_path: Path,
) -> None:
    """Content proof wins over mtime, in both directions.

    Saving a file with the same bytes (or ``touch``, a checkout, a restored
    backup) moves its timestamp without changing the build input. The dashboard
    used to warn "rebuild needed" while the update engine correctly called the
    same bundle UNCHANGED.
    """

    core = _core_tree(tmp_path, git=True)
    src = core / "frontend" / "src"
    stamp = core / "frontend" / "dist" / "build-info.json"
    stamp.write_text(
        json.dumps({"srcHash": rt.src_fingerprint(src)}), encoding="utf-8"
    )
    source = src / "App.tsx"
    newer = (core / "frontend" / "dist" / "index.html").stat().st_mtime + 600
    import os

    os.utime(source, (newer, newer))
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.PASS
    assert "content is identical" in findings["dist"][2]


def test_deploy_findings_fail_when_a_referenced_asset_is_missing(
    tmp_path: Path,
) -> None:
    """A stamped shell that points at a deleted bundle is not deployable."""

    core = _core_tree(tmp_path, git=True)
    src = core / "frontend" / "src"
    dist = core / "frontend" / "dist"
    (dist / "assets").mkdir()
    (dist / "assets" / "index-abc.js").write_text("bundle", encoding="utf-8")
    (dist / "index.html").write_text(
        '<script type="module" src="/assets/index-abc.js"></script>'
        '<link rel="stylesheet" href="/assets/index-missing.css">',
        encoding="utf-8",
    )
    (dist / "build-info.json").write_text(
        json.dumps({"srcHash": rt.src_fingerprint(src)}), encoding="utf-8"
    )
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.FAIL
    assert "index-missing.css" in findings["dist"][2]


def test_deploy_findings_fail_when_the_build_content_is_from_other_sources(
    tmp_path: Path,
) -> None:
    """A fresh mtime is not proof: the content hash must match too."""

    core = _core_tree(tmp_path, git=True)
    src = core / "frontend" / "src"
    stamp = core / "frontend" / "dist" / "build-info.json"
    stamp.write_text(
        json.dumps({"srcHash": rt.src_fingerprint(src)}), encoding="utf-8"
    )
    # Edit a source file *after* the build, with an older mtime than dist:
    # exactly the case that used to pass the timestamp check.
    edited = src / "App.tsx"
    index = core / "frontend" / "dist" / "index.html"
    edited.write_text("changed", encoding="utf-8")
    old = index.stat().st_mtime - 600
    import os

    os.utime(edited, (old, old))
    findings = _by_key(rt.deploy_findings(core, None))
    assert findings["dist"][0] == rt.FAIL
    assert "built from different sources" in findings["dist"][2]


def test_src_fingerprint_tracks_real_source_bytes(tmp_path: Path) -> None:
    core = _core_tree(tmp_path, git=True)
    src = core / "frontend" / "src"
    before = rt.src_fingerprint(src)
    (src / "App.tsx").write_text("different", encoding="utf-8")
    assert before != rt.src_fingerprint(src)


# --- served bytes versus this tree (real HTTP, no mocking) ------------------


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:  # keep pytest output clean
        return


@pytest.fixture()
def served(tmp_path: Path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<script type="module" src="/assets/index-abc.js"></script>', encoding="utf-8"
    )
    (dist / "assets" / "index-abc.js").write_text("console.log(1)\n", encoding="utf-8")
    handler = functools.partial(_Quiet, directory=str(dist))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", dist
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_bundle_diff_passes_when_the_served_bytes_match(served) -> None:
    base, dist = served
    findings = rt.bundle_diff(base, dist)
    assert findings and all(status == rt.PASS for status, _, _ in findings)


def test_bundle_diff_fails_when_the_tree_is_different(served, tmp_path: Path) -> None:
    base, _dist = served
    other = tmp_path / "other" / "assets"
    other.mkdir(parents=True)
    (other / "index-abc.js").write_text("console.log(2)\n", encoding="utf-8")
    findings = rt.bundle_diff(base, tmp_path / "other")
    assert rt.worst(findings) == rt.FAIL
    assert "DIFFERS from this repo" in findings[0][2]


def test_bundle_diff_fails_when_the_asset_is_absent_from_this_tree(served) -> None:
    base, _dist = served
    findings = rt.bundle_diff(base, Path("/nonexistent-tree"))
    assert rt.worst(findings) == rt.FAIL
    assert "does not exist in this repo" in findings[0][2]


# --- verdict ----------------------------------------------------------------


def test_report_worst_is_the_highest_severity() -> None:
    report = verify.Report()
    report.add("a", rt.PASS, "")
    report.add("b", rt.WARN, "")
    assert report.worst() == rt.WARN
    report.add("c", rt.FAIL, "")
    assert report.worst() == rt.FAIL
    assert report.exit_code() == 1


def test_report_without_failures_exits_zero() -> None:
    report = verify.Report()
    report.add("a", rt.PASS, "")
    report.add("b", rt.WARN, "")
    assert report.exit_code() == 0


def test_unreachable_service_fails_fast_and_does_not_hang(tmp_path: Path) -> None:
    code = verify.main(
        ["--base", "http://127.0.0.1:1", "--repo", str(tmp_path), "--data-dir", str(tmp_path)]
    )
    assert code == 1


def test_an_unreachable_service_is_reported_as_fail_not_raised() -> None:
    report = verify.Report()
    health = verify.check_service(report, "http://127.0.0.1:1")
    assert health is None
    assert report.rows[0][0] == "service"
    assert report.rows[0][1] == rt.FAIL
    assert report.exit_code() == 1
