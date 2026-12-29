"""Tests for the live, colour-coded ``Xupdate`` terminal renderer."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

from xgpt_os import update_render as ur


class Buffer(io.StringIO):
    tty = False

    def isatty(self) -> bool:
        return self.tty


@dataclass
class FakeStage:
    name: str
    status: str
    detail: str = ""
    seconds: float = 0.1


@dataclass
class FakeReport:
    repo_root: str = "/repo"
    branch: str = "arena/2c1e7357-xgpt"
    local_head: str = "a" * 40
    ahead: int = 0
    behind: int = 0
    changed_files: list[str] = field(default_factory=list)
    dirty_paths: list[str] = field(default_factory=list)
    untracked_count: int = 0
    stages: list[FakeStage] = field(default_factory=list)
    results: dict[str, str] = field(
        default_factory=lambda: {
            "git": "UP_TO_DATE — no new GitHub commit",
            "backend": "HEALTHY — existing venv verified",
            "frontend": "UNCHANGED — prebuilt dist valid",
            "backend_verify": "PASSED — launcher verify",
            "runtime": "LIVE — PID 15099 · commit 298a0166f86d",
            "dashboard": "SERVED — HTTP 200 / matches dist",
            "apk": "CURRENT — installed versionCode 100 matches source",
        }
    )
    final: str = "UP_TO_DATE"
    reason: str = "UP_TO_DATE_NO_COMMIT"
    elapsed: float = 8.3


def make_renderer(*, color: bool, tty: bool = True) -> tuple[ur.LiveUpdateRenderer, Buffer]:
    stream = Buffer()
    stream.tty = tty
    return (
        ur.LiveUpdateRenderer(
            stream,
            color=color,
            watched=("A.py", "B.py", "C.py"),
            repo_root=None,
        ),
        stream,
    )


def test_color_detection_respects_explicit_env(monkeypatch: Any) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("XGPT_UPDATE_COLOR", "1")
    assert ur.color_enabled(Buffer()) is True
    monkeypatch.setenv("XGPT_UPDATE_COLOR", "0")
    assert ur.color_enabled(Buffer()) is False
    monkeypatch.delenv("XGPT_UPDATE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    assert ur.color_enabled(Buffer()) is False
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "dumb")
    assert ur.color_enabled(Buffer()) is False


def test_plain_stream_has_no_ansi_and_shows_full_evidence() -> None:
    renderer, out = make_renderer(color=False, tty=False)
    report = FakeReport(
        behind=2,
        changed_files=["Core/xgpt_os/update_engine.py"],
        dirty_paths=["Core/notes.txt"],
        untracked_count=1,
    )
    renderer.start(report)
    renderer.activity("fetching origin/arena/2c1e7357-xgpt")
    renderer.stage(FakeStage("CHECKING", "COMPLETED", "repo clean check"), report)
    renderer.stage(FakeStage("FETCHING", "COMPLETED", "remote_head=bbbb"), report)
    renderer.stage(FakeStage("UPDATING", "COMPLETED", "fast-forward applied"), report)
    renderer.stage(FakeStage("INSTALLING", "COMPLETED", "HEALTHY"), report)
    renderer.finish(report)
    text = out.getvalue()
    assert "\x1b[" not in text
    assert "XGPT UPDATE ENGINE" in text
    assert "Detected Update : YES — 2 new commit(s)" in text
    assert "fetching origin/arena/2c1e7357-xgpt" in text
    assert "UPDATED" in text and "Core/xgpt_os/update_engine.py" in text
    assert "SAME" in text and "MISMATCH" in text and "Core/notes.txt" in text
    assert "untracked path(s)" in text
    assert "XGPT UPDATE — UP_TO_DATE" in text
    assert "Reason" in text and "UP_TO_DATE_NO_COMMIT" in text
    assert "100%" in text
    # Every separate status must remain visible in live mode (the old static
    # report showed them) — including the APK capsule status.
    assert "APK status:" in text
    assert "Runtime activation:" in text
    assert "Git sync:" in text
    # Redirected output must not spam a progress bar after every file line.
    assert text.count("[█") + text.count("[░") <= 12


def test_colours_distinguish_updated_same_and_mismatch() -> None:
    renderer, out = make_renderer(color=True)
    report = FakeReport(
        behind=1,
        changed_files=["A.py"],
        dirty_paths=["B.py"],
    )
    renderer.start(report)
    renderer.stage(FakeStage("CHECKING", "COMPLETED"), report)
    renderer.stage(FakeStage("FETCHING", "COMPLETED"), report)
    renderer.stage(FakeStage("UPDATING", "COMPLETED"), report)
    renderer.finish(report)
    text = out.getvalue()
    assert ur.GREEN in text and ur.YELLOW in text and ur.RED in text
    assert f"{ur.RED}MISMATCH{ur.RESET}" in text
    assert f"{ur.GREEN}UPDATED{ur.RESET}" in text
    assert f"{ur.YELLOW}SAME{ur.RESET}" in text
    assert "\r\x1b[2K" in text  # live progress bar is redrawn in place


def test_up_to_date_reports_detected_no_in_green() -> None:
    renderer, out = make_renderer(color=False, tty=False)
    renderer.finish(FakeReport())
    text = out.getvalue()
    assert "Detected Update : NO — already current at aaaaaaaaaaaa" in text
    assert "100%" in text


class SpyRenderer:
    def __init__(self) -> None:
        self.events: list[str] = []

    def start(self, _report: Any) -> None:
        self.events.append("START")

    def activity(self, label: str) -> None:
        self.events.append(f"ACTIVE:{label}")

    def stage(self, stage: Any, _report: Any) -> None:
        self.events.append(f"STAGE:{stage.name}")

    def files(self, _report: Any) -> None:
        self.events.append("FILES")

    def finish(self, _report: Any) -> None:
        self.events.append("FINISH")


def test_engine_drives_live_renderer_end_to_end(
    monkeypatch: Any, tmp_path: Any, capsys: Any
) -> None:
    import importlib.util
    import sys
    from pathlib import Path

    helper = Path(__file__).with_name("test_update_engine.py")
    spec = importlib.util.spec_from_file_location("test_update_engine_helper", helper)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    engine, _, _, _ = module.make_engine(monkeypatch, tmp_path)
    spy = SpyRenderer()
    engine._renderer = spy
    assert engine.run() == 0
    assert spy.events[0] == "START"
    assert spy.events[-1] == "FINISH"
    names = [event for event in spy.events if event.startswith("STAGE:")]
    assert "STAGE:CHECKING" in names
    assert "STAGE:FETCHING" in names
    assert "STAGE:UPDATING" in names
    assert any(event.startswith("ACTIVE:fetching") for event in spy.events)
    # Live mode must not also dump the static report block.
    assert "XGPT UPDATE ENGINE —" not in capsys.readouterr().out
