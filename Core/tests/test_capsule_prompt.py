"""Tests for the final, optional APK question in an interactive Xupdate."""

from __future__ import annotations

from typing import Any

from xgpt_os import launcher


def setup(monkeypatch: Any, answer: str, *, source: str = "1.0.0", after: str = "100") -> list[Any]:
    monkeypatch.delenv("XGPT_UPDATE_APK_PROMPT", raising=False)
    monkeypatch.setattr(launcher, "_capsule_source_version", lambda: source)
    monkeypatch.setattr(launcher, "_capsule_source_version_code", lambda: "100")
    monkeypatch.setattr(launcher, "_capsule_installed_version", lambda: after)
    calls: list[Any] = []
    monkeypatch.setattr(launcher, "_offer_capsule_install", launcher._offer_capsule_install)
    return calls


def test_prompt_disabled_by_env(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setenv("XGPT_UPDATE_APK_PROMPT", "0")
    assert launcher._offer_capsule_install(confirm=lambda _p: "y") == 0
    assert "Install/upgrade" not in capsys.readouterr().out


def test_non_interactive_never_blocks(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.delenv("XGPT_UPDATE_APK_PROMPT", raising=False)
    monkeypatch.setattr(launcher.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(launcher.sys.stdout, "isatty", lambda: False)
    assert launcher._offer_capsule_install() == 0
    assert "non-interactive" in capsys.readouterr().out


def test_answer_no_runs_nothing(monkeypatch: Any, capsys: Any) -> None:
    setup(monkeypatch, "n")
    ran: list[Any] = []
    assert launcher._offer_capsule_install(
        confirm=lambda _p: "n", runner=lambda argv: ran.append(argv) or 0
    ) == 0
    out = capsys.readouterr().out
    assert "com.xgpt.os 1.0.0" in out
    assert "APK install skipped" in out
    assert ran == []


def test_answer_yes_installs_and_verifies(monkeypatch: Any, capsys: Any) -> None:
    setup(monkeypatch, "y")
    ran: list[Any] = []
    assert launcher._offer_capsule_install(
        confirm=lambda _p: "y", runner=lambda argv: ran.append(argv) or 0
    ) == 0
    out = capsys.readouterr().out
    assert "Installer.py --install-app" in out
    assert "APK install OK" in out
    assert "versionCode 100 matches source 100 (1.0.0)" in out
    assert len(ran) == 1


def test_failed_install_is_reported_honestly(monkeypatch: Any, capsys: Any) -> None:
    setup(monkeypatch, "y", after=None)
    assert launcher._offer_capsule_install(
        confirm=lambda _p: "y", runner=lambda _argv: 1
    ) == 1
    out = capsys.readouterr().out
    assert "APK install FAILED" in out
    assert "installer exit 1" in out
