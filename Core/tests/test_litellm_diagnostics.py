from __future__ import annotations

import json
from typing import Any

import pytest

from xgpt_os.providers import litellm_diagnostics as diagnostic


class _Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_diagnostic_refuses_to_send_key_to_non_loopback(monkeypatch: Any) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network opener must not be called for a remote URL")

    monkeypatch.setattr(diagnostic, "urlopen", forbidden)
    with pytest.raises(ValueError, match="off loopback"):
        diagnostic.diagnose(base_url="https://gateway.example:4000")


def test_diagnostic_uses_listener_key_for_read_only_model_list(monkeypatch: Any) -> None:
    secret = "private-test-master-key"
    calls: list[tuple[str, str | None]] = []

    def fake_opener(request: Any, timeout: float) -> _Response:
        authorization = request.headers.get("Authorization")
        calls.append((request.full_url, authorization))
        if request.full_url.endswith("/v1/models"):
            assert authorization == f"Bearer {secret}"
            return _Response(200, b'{"data":[{"id":"default"},{"id":"free-route"}]}')
        assert authorization is None
        return _Response(200, b'{"status":"ok"}')

    report = diagnostic.diagnose(
        environ={},
        listener_pids=[8123],
        process_key_reader=lambda pid: secret if pid == 8123 else None,
        opener=fake_opener,
    )

    assert report["health_status"] == 200
    assert report["models_status"] == 200
    assert report["model_count"] == 2
    assert report["model_ids"] == ["default", "free-route"]
    assert report["key_source"] == "proxy_process_environment"
    assert secret not in json.dumps(report)
    assert calls[0][0].endswith("/health/liveliness")
    assert calls[1][0].endswith("/v1/models")


def test_diagnostic_without_visible_key_does_not_attempt_models() -> None:
    report = diagnostic.diagnose(
        environ={},
        listener_pids=[],
        opener=lambda *args, **kwargs: _Response(200, b"{}"),
    )

    assert report["health_status"] == 200
    assert report["models_status"] == "skipped_no_key"
    assert report["model_count"] is None


def test_diagnostic_reports_auth_failure_without_response_body() -> None:
    def fake_opener(request: Any, timeout: float) -> _Response:
        if request.full_url.endswith("/v1/models"):
            from urllib.error import HTTPError

            raise HTTPError(request.full_url, 401, "unauthorized", {}, None)
        return _Response(200, b"{}")

    report = diagnostic.diagnose(
        environ={"LITELLM_MASTER_KEY": "private-test-key"},
        listener_pids=[],
        opener=fake_opener,
    )

    assert report["models_status"] == 401
    assert report["model_count"] is None
    assert "private-test-key" not in json.dumps(report)


def test_listener_parser_returns_only_pid_not_command_line(monkeypatch: Any) -> None:
    class Result:
        stdout = (
            "LISTEN 0 128 127.0.0.1:4000 0.0.0.0:* "
            'users:(("litellm",pid=4321,fd=7)) secret=must-not-escape\n'
        )

    monkeypatch.setattr(diagnostic.subprocess, "run", lambda *a, **kw: Result())
    assert diagnostic._listener_pids(4000) == [4321]
