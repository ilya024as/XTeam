"""Approved Termux:API actions must self-heal and fail in Persian.

Measured on device: a frozen Termux:API app made ``termux-toast`` hang for the
full timeout, so the action surfaced an unactionable English error and the UI
looked like it had crashed. These tests pin the recovery path without touching
the real device.
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter


def _timeout() -> ProbeResult:
    return ProbeResult(
        "DEGRADED",
        "UNKNOWN",
        "termux-toast timed out (ensure Termux:API Android app is installed)",
        False,
    )


def _error() -> ProbeResult:
    return ProbeResult(
        "DEGRADED",
        "UNKNOWN",
        "Termux:API termux-toast exited with non-zero status",
        False,
    )


def _completed() -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["termux-toast"], returncode=0, stdout="", stderr=""
    )


def test_action_retries_once_after_starting_the_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = TermuxAPIAdapter()
    calls: list[float] = []
    started: list[bool] = []

    def fake_run_fixed(name: str, args: Any = None, *, timeout: float = 6.0, **_: Any):
        calls.append(timeout)
        if len(calls) == 1:
            return None, _timeout()
        return _completed(), None

    monkeypatch.setattr(adapter, "_run_fixed", fake_run_fixed)
    monkeypatch.setattr(adapter, "termux_api_start", lambda: started.append(True) or True)
    monkeypatch.setattr(TermuxAPIAdapter, "reap_stale_waiters", staticmethod(lambda: None))
    monkeypatch.setattr("xgpt_os.device.termux.time.sleep", lambda _seconds: None)

    assert adapter.show_toast(message="سلام") == {"shown": True, "short": True}
    assert started == [True]
    assert len(calls) == 2 and calls[1] >= 10.0


def test_action_reports_persian_remediation_after_a_real_block(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = TermuxAPIAdapter()
    reaped: list[bool] = []
    monkeypatch.setattr(adapter, "_run_fixed", lambda *a, **k: (None, _timeout()))
    monkeypatch.setattr(adapter, "termux_api_start", lambda: True)
    monkeypatch.setattr(TermuxAPIAdapter, "reap_stale_waiters", staticmethod(lambda: reaped.append(True)))
    monkeypatch.setattr("xgpt_os.device.termux.time.sleep", lambda _seconds: None)

    with pytest.raises(RuntimeError) as caught:
        adapter.vibrate(duration_ms=300)

    message = str(caught.value)
    assert "پاسخ نداد" in message
    assert "بهینه‌سازی باتری" in message
    assert reaped == [True]


def test_action_non_timeout_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = TermuxAPIAdapter()
    calls: list[str] = []

    def fake_run_fixed(name: str, *a: Any, **k: Any):
        calls.append(name)
        return None, _error()

    monkeypatch.setattr(adapter, "_run_fixed", fake_run_fixed)
    monkeypatch.setattr(adapter, "termux_api_start", lambda: pytest.fail("must not restart"))

    with pytest.raises(RuntimeError) as caught:
        adapter.send_notification(title="x", content="y")

    assert "با خطا متوقف شد" in str(caught.value)
    assert calls == [adapter.NOTIFICATION_COMMAND]
