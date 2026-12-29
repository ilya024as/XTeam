"""Why `termux-notification-list` returns nothing, and what that must not hide.

Observed live on the owner's device (2026-12-12) with Termux:API 0.53.0:

    termux-notification-list  ->  exit 0, 0 bytes, empty stderr

and logcat showed the real cause on the app side:

    java.lang.NullPointerException ... NotificationListAPI$NotificationService
        .getActiveNotifications() on a null object reference

The notification-listener service was still listed in
`enabled_notification_listeners` but was not bound to the app process, so the
receiver threw before writing any result. `probe_notifications` reported that
as "Notification list returned invalid JSON", which pointed the owner at the
wrong problem: a healthy listener with zero notifications answers `[]`.

These tests pin the three distinguishable outcomes and never touch a device.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from xgpt_os.device.termux import ProbeResult, TermuxAPIAdapter


def _completed(stdout: str, *, code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["termux-notification-list"], returncode=code, stdout=stdout, stderr="")


@pytest.fixture()
def adapter(monkeypatch: pytest.MonkeyPatch) -> TermuxAPIAdapter:
    """An adapter whose Termux:API call is replaced by a canned response."""

    instance = TermuxAPIAdapter()
    canned: dict[str, Any] = {}

    def fake_run_api_probe(binary_name: str, *args: Any, **kwargs: Any):
        assert binary_name == TermuxAPIAdapter.NOTIFICATION_LIST_COMMAND
        return canned["result"], canned.get("error")

    monkeypatch.setattr(instance, "_run_api_probe", fake_run_api_probe)
    instance._canned = canned
    return instance


def _probe(adapter: TermuxAPIAdapter, result: Any, error: ProbeResult | None = None) -> ProbeResult:
    adapter._canned.update({"result": result, "error": error})
    return adapter.probe_notifications()


def test_empty_output_names_the_unbound_listener(adapter: TermuxAPIAdapter) -> None:
    """Zero bytes is a real fault and must name its fix, not "invalid JSON"."""

    result = _probe(adapter, _completed(""))

    assert result.successful is False
    assert result.failure_reason is not None
    assert "بایند" in result.failure_reason
    assert "invalid JSON" not in result.failure_reason
    detail = result.detail or {}
    assert detail["remediation"] == "rebind_notification_listener"
    assert detail["package"] == "com.termux.api"
    assert "NotificationListAPI$NotificationService" in detail["component"]


def test_whitespace_only_output_is_treated_as_empty(adapter: TermuxAPIAdapter) -> None:
    result = _probe(adapter, _completed("  \n\t "))

    assert result.successful is False
    assert (result.detail or {}).get("remediation") == "rebind_notification_listener"


def test_empty_array_is_healthy_zero_notifications(adapter: TermuxAPIAdapter) -> None:
    """The fix is only real if `[]` still counts as success."""

    result = _probe(adapter, _completed("[]"))

    assert result.successful is True
    assert result.state == "AVAILABLE"
    assert (result.detail or {}) == {"notification_count": 0}


def test_count_is_reported_and_bodies_are_not_kept(adapter: TermuxAPIAdapter) -> None:
    payload = json.dumps(
        [
            {"title": "private-a", "content": "secret-a"},
            {"title": "private-b", "content": "secret-b"},
        ]
    )

    result = _probe(adapter, _completed(payload))

    assert result.successful is True
    detail = result.detail or {}
    assert detail == {"notification_count": 2}
    assert "secret-a" not in json.dumps(detail)


def test_invalid_json_keeps_its_own_distinct_reason(adapter: TermuxAPIAdapter) -> None:
    result = _probe(adapter, _completed("not-json"))

    assert result.successful is False
    assert result.failure_reason == "Notification list returned invalid JSON"
    assert (result.detail or {}).get("remediation") is None


def test_timeout_diagnosis_is_unchanged(adapter: TermuxAPIAdapter) -> None:
    """A blocked bridge still comes from `_run_api_probe`, untouched here."""

    timeout = ProbeResult("DEGRADED", "UNKNOWN", "timed out", False, {"remediation": "start_app"})

    result = _probe(adapter, None, error=timeout)

    assert result is timeout
