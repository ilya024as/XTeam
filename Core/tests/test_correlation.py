from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.api.correlation import CORRELATION_HEADER, resolve_correlation_id
from xgpt_os.core.correlation import correlation_scope, get_correlation_id
from xgpt_os.core.missions import MissionManager
from xgpt_os.core.policy import (
    ActionSpec,
    ApprovalManager,
    ExecutionGateway,
    PolicyEngine,
)
from xgpt_os.database import Database
from xgpt_os.schemas import RiskLevel

_HEX32 = re.compile(r"^[0-9a-f]{32}$")


def _database(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


def _validator(params: dict[str, Any]) -> dict[str, Any]:
    return params


def _audit_rows(db: Database, action: str) -> list[dict[str, Any]]:
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT decision, details_json FROM audit_log WHERE action=? ORDER BY id",
            (action,),
        ).fetchall()
    return [
        {"decision": row["decision"], **json.loads(row["details_json"])} for row in rows
    ]


def _gateway(db: Database) -> ExecutionGateway:
    return ExecutionGateway(db, PolicyEngine(), ApprovalManager(db))


def test_model_allow_audit_row_carries_a_correlation_id(tmp_path: Path) -> None:
    db = _database(tmp_path)
    gateway = _gateway(db)
    gateway.register(
        ActionSpec(
            id="workspace.file.read",
            description="Read a file",
            risk=RiskLevel.LOW,
            handler=lambda params: params,
            validate=_validator,
            model_callable=True,
        )
    )
    gateway.execute("workspace.file.read", {"path": "a.txt"}, actor="model")

    rows = _audit_rows(db, "workspace.file.read")
    assert len(rows) == 1
    assert rows[0]["decision"] == "ALLOW"
    assert _HEX32.match(rows[0]["correlation_id"])


def test_deny_audit_row_carries_a_correlation_id(tmp_path: Path) -> None:
    import pytest

    from xgpt_os.core.policy import PolicyDenied

    db = _database(tmp_path)
    gateway = _gateway(db)
    with pytest.raises(PolicyDenied):
        gateway.execute("unknown.action", {}, actor="model")

    rows = _audit_rows(db, "unknown.action")
    assert rows and rows[0]["decision"] == "DENY"
    assert _HEX32.match(rows[0]["correlation_id"])


def test_user_direct_allow_shares_one_correlation_id(tmp_path: Path) -> None:
    db = _database(tmp_path)
    gateway = _gateway(db)
    gateway.register(
        ActionSpec(
            id="memory.save",
            description="Save a memory",
            risk=RiskLevel.MEDIUM,
            handler=lambda params: params,
            validate=_validator,
            model_callable=False,
        )
    )
    gateway.execute_user("memory.save", {"content": "hi"}, correlation_id="fixedcorr000000000000000000000001")

    rows = _audit_rows(db, "memory.save")
    assert len(rows) == 1
    assert rows[0]["decision"] == "ALLOW"
    assert rows[0]["source"] == "user_direct"
    # An explicitly supplied correlation id is preserved end-to-end.
    assert rows[0]["correlation_id"] == "fixedcorr000000000000000000000001"


def test_distinct_executions_get_distinct_correlation_ids(tmp_path: Path) -> None:
    db = _database(tmp_path)
    gateway = _gateway(db)
    gateway.register(
        ActionSpec(
            id="workspace.file.read",
            description="Read a file",
            risk=RiskLevel.LOW,
            handler=lambda params: params,
            validate=_validator,
            model_callable=True,
        )
    )
    gateway.execute("workspace.file.read", {"path": "a.txt"}, actor="model")
    gateway.execute("workspace.file.read", {"path": "b.txt"}, actor="model")

    rows = _audit_rows(db, "workspace.file.read")
    assert len(rows) == 2
    assert rows[0]["correlation_id"] != rows[1]["correlation_id"]


# --- request-level propagation (the HTTP half of spec C) ------------------
#
# The tests above prove the gateway stamps an id. These prove the id is the
# *request's* id: resolved by middleware, inherited by sync routes running in
# a threadpool, written to audit_log and mission_events, echoed to the client,
# and never leaked into the next request.


def _pair_with(client: TestClient, correlation_id: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN, CORRELATION_HEADER: correlation_id},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _audit_correlation_ids(app: Any) -> list[Any]:
    with app.state.database.connect() as db:
        rows = db.execute(
            "SELECT details_json FROM audit_log ORDER BY id"
        ).fetchall()
    return [
        json.loads(row["details_json"]).get("correlation_id") for row in rows
    ]


def test_request_correlation_id_reaches_the_audit_log(app: Any) -> None:
    """The id the client sends is the id every audit row of that request carries."""

    with TestClient(app) as client:
        headers = _pair_with(client, "trace-abc.123")
        headers[CORRELATION_HEADER] = "trace-abc.123"

        response = client.post("/api/v1/conversations", headers=headers)

        assert response.status_code == 201, response.text
        assert response.headers.get(CORRELATION_HEADER) == "trace-abc.123"
        assert _audit_correlation_ids(app) == ["trace-abc.123", "trace-abc.123"]


def test_request_without_a_header_gets_a_generated_id(app: Any) -> None:
    with TestClient(app) as client:
        headers = _pair(client)

        first = client.post("/api/v1/conversations", headers=headers)
        second = client.post("/api/v1/conversations", headers=headers)

        for response in (first, second):
            assert response.status_code == 201
            issued = response.headers.get(CORRELATION_HEADER)
            assert issued and _HEX32.match(issued), issued

        assert (
            first.headers[CORRELATION_HEADER] != second.headers[CORRELATION_HEADER]
        ), "each request gets its own trace id"

        # rows: [pair, first create, second create]
        ids = _audit_correlation_ids(app)
        assert len(ids) == 3
        assert ids[1] == first.headers[CORRELATION_HEADER]
        assert ids[2] == second.headers[CORRELATION_HEADER]
        assert all(value and _HEX32.match(value) for value in ids)


def test_hostile_inbound_correlation_id_is_replaced(app: Any) -> None:
    """A client-controlled value must never reach an audit row verbatim."""

    hostile = "../etc/passwd\nX-Injected: 1"

    with TestClient(app) as client:
        headers = _pair(client)
        headers[CORRELATION_HEADER] = hostile

        response = client.post("/api/v1/conversations", headers=headers)

        assert response.status_code == 201, response.text
        issued = response.headers.get(CORRELATION_HEADER)
        assert issued != hostile
        assert _HEX32.match(issued), issued

    raw = json.dumps(_audit_correlation_ids(app))
    assert "passwd" not in raw
    assert "X-Injected" not in raw


def test_rejected_request_still_carries_a_trace_id(app: Any) -> None:
    """Correlation is outermost, so even a rejected request stays traceable."""

    with TestClient(app) as client:
        rejected = client.post(
            "/api/v1/conversations", headers={"Origin": "http://evil.example"}
        )

        assert rejected.status_code == 403
        issued = rejected.headers.get(CORRELATION_HEADER)
        assert issued and _HEX32.match(issued), issued
        assert _audit_correlation_ids(app) == []


def test_correlation_id_does_not_leak_between_requests(app: Any) -> None:
    with TestClient(app) as client:
        headers = _pair(client)
        headers[CORRELATION_HEADER] = "first-request"
        tagged = client.post("/api/v1/conversations", headers=headers)
        assert tagged.headers[CORRELATION_HEADER] == "first-request"

        # A later request with no header must not inherit "first-request".
        untagged = client.post("/api/v1/conversations", headers=headers)
        headers.pop(CORRELATION_HEADER)
        clean = client.post("/api/v1/conversations", headers=headers)

        assert untagged.headers[CORRELATION_HEADER] == "first-request"
        assert clean.headers[CORRELATION_HEADER] != "first-request"
        assert _HEX32.match(clean.headers[CORRELATION_HEADER])
        assert get_correlation_id() is None, "no id may survive the request"


def test_gateway_inherits_the_ambient_correlation_id(tmp_path: Path) -> None:
    """The ContextVar path: no caller passes an id explicitly."""

    db = _database(tmp_path)
    gateway = _gateway(db)
    gateway.register(
        ActionSpec(
            id="memory.save",
            description="Save a memory",
            risk=RiskLevel.MEDIUM,
            handler=lambda params: params,
            validate=_validator,
            model_callable=False,
        )
    )
    ambient = "ambient" + "0" * 28

    with correlation_scope(ambient):
        assert get_correlation_id() == ambient
        gateway.execute_user("memory.save", {"content": "hi"})

    rows = _audit_rows(db, "memory.save")
    assert rows[0]["correlation_id"] == ambient
    assert get_correlation_id() is None, "the scope must reset"


def test_explicit_id_still_beats_the_ambient_one(tmp_path: Path) -> None:
    db = _database(tmp_path)
    gateway = _gateway(db)
    gateway.register(
        ActionSpec(
            id="memory.save",
            description="Save a memory",
            risk=RiskLevel.MEDIUM,
            handler=lambda params: params,
            validate=_validator,
            model_callable=False,
        )
    )

    with correlation_scope("ambient" + "0" * 28):
        gateway.execute_user(
            "memory.save", {"content": "hi"}, correlation_id="explicit" + "0" * 24
        )

    rows = _audit_rows(db, "memory.save")
    assert rows[0]["correlation_id"] == "explicit" + "0" * 24


def test_add_audit_stamps_the_ambient_id_only_when_absent(tmp_path: Path) -> None:
    db = _database(tmp_path)

    with correlation_scope("ambient" + "0" * 28):
        db.add_audit("user", "plain.action", "ALLOW", {"k": 1})
        db.add_audit(
            "user", "explicit.action", "ALLOW", {"correlation_id": "caller-owned"}
        )

    with db.connect() as connection:
        rows = connection.execute(
            "SELECT action, details_json FROM audit_log ORDER BY id"
        ).fetchall()

    assert json.loads(rows[0]["details_json"])["correlation_id"] == "ambient" + "0" * 28
    assert json.loads(rows[1]["details_json"])["correlation_id"] == "caller-owned"
    assert get_correlation_id() is None


def test_mission_events_carry_the_ambient_correlation_id() -> None:
    """`MissionManager._event` is the single publish point for mission_events."""

    class _Recorder:
        def __init__(self) -> None:
            self.data: list[dict[str, Any]] = []

        def add_event(
            self, mission_id: str, event_type: str, message: str, data: dict[str, Any]
        ) -> int:
            self.data.append(data)
            return 1

    recorder = _Recorder()
    fake = SimpleNamespace(database=recorder)
    ambient = "ambient" + "0" * 28

    with correlation_scope(ambient):
        MissionManager._event(fake, "m1", "kind", "message", {"a": 1})
    MissionManager._event(fake, "m1", "kind", "message", {"a": 2})

    assert recorder.data[0] == {"a": 1, "correlation_id": ambient}
    assert recorder.data[1] == {"a": 2}, "no request means no id to stamp"
    assert get_correlation_id() is None


def test_resolve_correlation_id_accepts_plain_values_only() -> None:
    assert resolve_correlation_id("abc-123_X.9") == "abc-123_X.9"
    assert resolve_correlation_id("a" * 64) == "a" * 64

    for bad in (
        None,
        "",
        "a" * 65,
        "../etc/passwd",
        "with space",
        "line\nbreak",
        "semi;colon",
        "unicode-ü",
    ):
        generated = resolve_correlation_id(bad)
        assert generated != bad, bad
        assert _HEX32.match(generated), generated

    assert resolve_correlation_id(None) != resolve_correlation_id(None)
