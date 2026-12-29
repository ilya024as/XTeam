from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.app import create_app
from xgpt_os.config import Settings

PAIRING_CODE = "test-pairing-code-92"
TEST_ORIGIN = "http://testserver"


@pytest.fixture(autouse=True, scope="session")
def isolate_live_runit_service(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """Never let the suite read or mutate the device's real runit directory.

    A test that reached the live supervisor once started the real runtime and
    deleted the persisted stop marker. The suite must be hermetic.
    """

    root = tmp_path_factory.mktemp("runit-service")
    previous = os.environ.get("XGPT_RUNIT_SERVICE_DIR")
    os.environ["XGPT_RUNIT_SERVICE_DIR"] = str(root)
    try:
        yield root
    finally:
        if previous is None:
            os.environ.pop("XGPT_RUNIT_SERVICE_DIR", None)
        else:
            os.environ["XGPT_RUNIT_SERVICE_DIR"] = previous


@pytest.fixture
def app_factory(tmp_path: Path) -> Callable[..., Any]:
    counter = 0

    def factory(**overrides: Any) -> Any:
        nonlocal counter
        counter += 1
        setting_values = {
            "environment": "test",
            "data_dir": tmp_path / f"state-{counter}",
            **overrides.pop("settings", {}),
        }
        settings = Settings(**setting_values)
        return create_app(settings, pairing_code=PAIRING_CODE, **overrides)

    return factory


@pytest.fixture
def app(app_factory: Callable[..., Any]) -> Any:
    return app_factory()


@pytest.fixture
def client(app: Any) -> Any:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def authenticated(client: Any) -> Callable[[str], dict[str, str]]:
    def pair(origin: str = TEST_ORIGIN) -> dict[str, str]:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": origin},
            json={"pairing_code": PAIRING_CODE},
        )
        assert response.status_code == 200, response.text
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        return {"Origin": origin, "X-CSRF-Token": csrf}

    return pair


@pytest.fixture
def all_route_sources() -> str:
    """Full source of the ``xgpt_os.api.routes`` package.

    ``routes.py`` became a package in the D2 split, so ``getsource(routes)``
    alone returns only the thin ``__init__`` and the I1 source guards would
    pass vacuously. Walk every submodule instead, and self-check that real
    route code was actually scanned so the guard can never go silent.
    """

    import importlib
    import inspect
    import pkgutil

    from xgpt_os.api import routes

    chunks = [inspect.getsource(routes)]
    for module in pkgutil.iter_modules(routes.__path__):
        chunks.append(
            inspect.getsource(
                importlib.import_module(f"{routes.__name__}.{module.name}")
            )
        )
    source = "".join(chunks)
    assert "def health" in source, "route source scan lost real route bodies"
    assert source.count("@router.") >= 90, "route decorator scan looks incomplete"
    return source
