"""Interactive PTY sessions: real shell, real streaming, real exit codes.

These tests exercise the human terminal path. They deliberately check that the
terminal is *not* exposed to the model, that the environment is scrubbed, and
that the workspace confinement still applies, because an interactive shell is
the strongest capability in the product.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.device.pty_sessions import _OutputBuffer


@pytest.fixture
def terminal(app_factory: Any) -> Any:
    app = app_factory(
        settings={"enable_shell_exec": True, "enable_terminal_sessions": True}
    )
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": PAIRING_CODE},
        )
        assert paired.status_code == 200, paired.text
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}
        yield client, app, headers


def _create(
    client: TestClient, headers: dict[str, str], **payload: Any
) -> dict[str, Any]:
    response = client.post("/api/v1/shell/sessions", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["session"]


def _input(
    client: TestClient, headers: dict[str, str], session_id: str, data: str
) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/shell/sessions/{session_id}/input",
        headers=headers,
        json={"data": data},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _wait_output(
    app: Any, session_id: str, needle: str, timeout: float = 6.0
) -> str:
    """Read the session buffer until ``needle`` appears (no HTTP involved)."""

    session = app.state.shell_service.sessions.get(session_id)
    assert session is not None
    cursor = 0
    collected = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor, text, _ = session.read_since(cursor)
        collected += text
        if needle in collected:
            return collected
        time.sleep(0.03)
    raise AssertionError(f"{needle!r} did not appear; output was {collected!r}")


def _wait_prompt(
    app: Any, session_id: str, *, count: int = 1, timeout: float = 8.0
) -> str:
    """Wait until the shell has printed ``count`` prompts in total.

    A prompt is the only readiness signal that survives Ctrl+C: the tty echoes
    ``^C`` the moment the byte arrives, which is *before* SIGINT is delivered
    and the pending input queue is flushed. Typing while that flush is still
    pending loses the line, so tests must wait for the shell, not the echo.
    """

    session = app.state.shell_service.sessions.get(session_id)
    assert session is not None
    cursor = 0
    collected = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor, text, _ = session.read_since(cursor)
        collected += text
        if collected.count("$ ") >= count:
            return collected
        time.sleep(0.03)
    raise AssertionError(f"prompt #{count} did not appear; output was {collected!r}")


def _stream(
    client: TestClient, session_id: str, *, cursor: int = 0, max_seconds: int = 2
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    url = (
        f"/api/v1/shell/sessions/{session_id}/stream"
        f"?cursor={cursor}&max_seconds={max_seconds}"
    )
    with client.stream("GET", url) as response:
        assert response.status_code == 200, response.text
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = json.loads(line[len("data: ") :])
            events.append(payload)
            if "exit_code" in payload:
                break
    return events


# --------------------------------------------------------------- buffer unit
def test_output_buffer_cursor_semantics() -> None:
    buffer = _OutputBuffer(limit=1024)
    first = b"a" * 600
    second = b"b" * 600

    buffer.append(first)
    cursor, data, reset = buffer.read(0)
    assert (cursor, data, reset) == (600, first, False)

    buffer.append(second)
    cursor2, data2, reset2 = buffer.read(cursor)
    assert data2 == second
    assert cursor2 == 1200
    assert reset2 is False

    # The old cursor fell out of the retained window; the client is told to
    # reset and receives the whole surviving 1024-byte buffer.
    cursor3, data3, reset3 = buffer.read(0)
    assert reset3 is True
    assert cursor3 == 1200
    assert len(data3) == 1024
    assert data3.endswith(second)

    cursor4, data4, reset4 = buffer.read(cursor3)
    assert (cursor4, data4, reset4) == (1200, b"", False)


# ------------------------------------------------------------------ lifecycle
def test_session_roundtrip_streams_output(terminal: Any) -> None:
    client, app, headers = terminal
    session = _create(client, headers, cols=90, rows=30)
    assert session["alive"] is True
    assert session["exit_code"] is None

    # The marker must only exist in the *result*, never in the echoed command,
    # otherwise a stripped newline would look like a successful execution.
    _input(client, headers, session["id"], "echo $((40+2))\n")
    output = _wait_output(app, session["id"], "42")
    assert "echo $((40+2))" in output.replace("\r", "")

    events = _stream(client, session["id"], max_seconds=1)
    streamed = "".join(str(item.get("data", "")) for item in events)
    assert "42" in streamed
    assert any(item.get("alive") is True for item in events)

    closed = client.delete(
        f"/api/v1/shell/sessions/{session['id']}", headers=headers
    )
    assert closed.status_code == 200
    assert closed.json()["closed"] is True
    assert client.get("/api/v1/shell/sessions").json()["items"] == []


def test_ctrl_c_interrupts_foreground_command(terminal: Any) -> None:
    client, app, headers = terminal
    session = _create(client, headers)
    # Wait for the first prompt so the ready state is known before typing.
    _wait_prompt(app, session["id"], count=1)
    _input(client, headers, session["id"], "sleep 30\n")
    # Confirm the shell actually took the command before interrupting it.
    _wait_output(app, session["id"], "sleep 30", timeout=4.0)
    time.sleep(0.3)
    # A literal ETX byte is what a real terminal sends for Ctrl+C; the tty line
    # discipline turns it into SIGINT for the foreground process group.
    #
    # ETX also flushes the tty input queue, so a single interrupt that lands
    # in that window can be lost (real SIGINT semantics, not an XGPT defect) —
    # which is exactly what made this case flaky under full-suite load. A human
    # presses Ctrl+C until the prompt comes back, so the test does the same and
    # then proves the *contract*: the 30 s command is gone and the shell still
    # answers with a fresh prompt.
    prompt = ""
    failures: list[str] = []
    # Under full-suite load the PTY reader thread can take seconds to publish a
    # prompt, so a short per-attempt window measures the phone's scheduler, not
    # the contract. One interrupt with a generous wait is the real semantics; a
    # second attempt only covers the POSIX "ETX with a non-empty input queue is
    # discarded without a signal" case.
    for _ in range(3):
        _input(client, headers, session["id"], "\x03")
        try:
            prompt = _wait_prompt(app, session["id"], count=2, timeout=20.0)
            break
        except AssertionError as error:
            failures.append(str(error))
    assert prompt, (
        "Ctrl+C never brought the prompt back: " + " || ".join(failures)
    )
    # The command must survive: had `sleep 30` still been in the foreground,
    # this line would sit in the tty queue and `42` could not appear in time.
    _input(client, headers, session["id"], "echo $((40+2))\n")
    output = _wait_output(app, session["id"], "42", timeout=8.0)
    assert "echo $((40+2))" in output.replace("\r", "")


def test_exit_reports_real_exit_code(terminal: Any) -> None:
    client, _app, headers = terminal
    session = _create(client, headers)
    _input(client, headers, session["id"], "exit 7\n")
    events = _stream(client, session["id"], max_seconds=3)
    exits = [item for item in events if "exit_code" in item]
    assert exits, f"no exit event in {events!r}"
    assert exits[-1]["exit_code"] == 7


def test_resize_is_applied_and_listed(terminal: Any) -> None:
    client, _app, headers = terminal
    session = _create(client, headers, cols=80, rows=24)
    response = client.post(
        f"/api/v1/shell/sessions/{session['id']}/resize",
        headers=headers,
        json={"cols": 120, "rows": 40},
    )
    assert response.status_code == 200
    assert response.json() == {"cols": 120, "rows": 40}
    items = client.get("/api/v1/shell/sessions").json()["items"]
    listed = next(item for item in items if item["id"] == session["id"])
    assert (listed["cols"], listed["rows"]) == (120, 40)


def test_session_limit_and_workspace_confinement(terminal: Any) -> None:
    client, _app, headers = terminal
    outside = client.post(
        "/api/v1/shell/sessions", headers=headers, json={"cwd": "/"}
    )
    assert outside.status_code == 400

    created = [_create(client, headers)["id"] for _ in range(4)]
    fifth = client.post("/api/v1/shell/sessions", headers=headers, json={})
    assert fifth.status_code == 409
    for session_id in created:
        client.delete(f"/api/v1/shell/sessions/{session_id}", headers=headers)


# -------------------------------------------------------------------- security
def test_sessions_require_auth_and_csrf(app_factory: Any) -> None:
    app = app_factory(settings={"enable_shell_exec": True})
    with TestClient(app) as client:
        assert client.get("/api/v1/shell/sessions").status_code == 401
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": PAIRING_CODE},
        )
        assert paired.status_code == 200

        no_csrf = client.post(
            "/api/v1/shell/sessions",
            headers={"Origin": TEST_ORIGIN},
            json={},
        )
        assert no_csrf.status_code == 403

        csrf = client.cookies.get("xgpt_csrf")
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}
        created = _create(client, headers)
        assert created["id"]


def test_system_reports_the_terminal_gate_and_active_sessions(terminal: Any) -> None:
    client, _app, headers = terminal
    gateway = client.get("/api/v1/system", headers=headers).json()["execution_gateway"]
    assert gateway["terminal"]["enabled"] is True
    assert gateway["terminal"]["max_sessions"] >= 1
    assert gateway["terminal"]["active"] == 0


def test_terminal_actions_are_not_model_callable(terminal: Any) -> None:
    client, _app, headers = terminal
    tools = client.get("/api/v1/tools", headers=headers).json()["tools"]
    identifiers = [
        str(tool.get("id") or tool.get("name") or "").lower() for tool in tools
    ]
    assert not any("pty" in identifier for identifier in identifiers)
    assert not any("shell.session" in identifier for identifier in identifiers)


def test_capsule_system_shell_works_without_a_termux_prefix(
    terminal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The APK has no $PREFIX; it must still get a real interactive shell."""

    client, app, headers = terminal
    monkeypatch.delenv("PREFIX", raising=False)
    session = _create(client, headers)
    assert session["shell"] == "/bin/sh"
    _input(client, headers, session["id"], "echo $((40+2))\n")
    output = _wait_output(app, session["id"], "42")
    assert "42" in output


def test_environment_is_scrubbed_and_terminal_is_real(
    terminal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, app, headers = terminal
    monkeypatch.setenv("XGPT_PTY_TEST_SECRET", "leak-me-please")
    session = _create(client, headers)
    _input(
        client,
        headers,
        session["id"],
        'printf "TERM=%s\\n" "$TERM"; printf "SECRET=%s\\n" "$XGPT_PTY_TEST_SECRET"\n',
    )
    output = _wait_output(app, session["id"], "TERM=xterm-256color")
    assert "SECRET=" in output.replace("\r", "")
    assert "leak-me-please" not in output


def test_sessions_disabled_on_a_locked_down_runtime(app_factory: Any) -> None:
    # The model gate and the human terminal gate are independent: a runtime may
    # allow the policy-gated model shell while refusing a raw interactive PTY.
    app = app_factory(
        settings={"enable_shell_exec": True, "enable_terminal_sessions": False}
    )
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": PAIRING_CODE},
        )
        assert paired.status_code == 200
        csrf = client.cookies.get("xgpt_csrf")
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": str(csrf)}
        blocked = client.post("/api/v1/shell/sessions", headers=headers, json={})
        assert blocked.status_code == 403
