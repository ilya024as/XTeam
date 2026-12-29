"""Validation failures must reach the owner in Persian, not as FastAPI's 422 body.

FastAPI's default body is a list of English error objects. The dashboard shows
`detail` verbatim, so the owner saw raw JSON-shaped English whenever a payload
was malformed. One handler in `create_app` now turns that into one Persian
sentence and names the field.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.app import persian_validation_detail


def test_a_missing_field_is_named_in_persian() -> None:
    text = persian_validation_detail([{"loc": ("body", "token"), "type": "missing"}])
    assert text == "درخواست نامعتبر است — توکن: الزامی است."


def test_an_unknown_error_type_still_gets_a_persian_sentence() -> None:
    text = persian_validation_detail(
        [{"loc": ("body", "pairing_code"), "type": "something_new"}]
    )
    assert "درخواست نامعتبر است" in text
    assert "کد جفت‌سازی" in text
    assert "مقدار نامعتبر است" in text


def test_an_empty_error_list_is_still_persian() -> None:
    assert persian_validation_detail([]) == "درخواست نامعتبر است."


def test_a_schema_error_over_http_is_a_persian_string(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": 12345},
        )
    assert response.status_code == 422
    body = response.json()
    detail = body["detail"]
    assert isinstance(detail, str), "the owner still receives FastAPI's error list"
    assert "درخواست نامعتبر است" in detail
    assert "کد جفت‌سازی" in detail
    assert "{" not in detail and "loc" not in detail
    assert "test-pairing-code" not in response.text


def test_a_malformed_body_is_a_persian_string(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN, "Content-Type": "application/json"},
            content=b"{not json",
        )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    assert "درخواست نامعتبر است" in detail


@pytest.mark.parametrize("field", ["token", "pairing_code"])
def test_wire_identifiers_never_leak_raw_english(field: str) -> None:
    text = persian_validation_detail([{"loc": ("body", field), "type": "string_type"}])
    assert "باید متن باشد" in text
    assert "Field required" not in text
    assert "Input should be" not in text
