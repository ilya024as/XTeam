"""Importing the app module must not open a database.

`xgpt_os/app.py` used to end with a bare ``app = create_app()``. That is fine
for uvicorn, but it also meant **every** import of the module — a diagnostic
script, a tool that only wanted ``create_app``, an ad-hoc ``python -c`` —
constructed the real application against the real data directory and ran
schema migrations there. That is not hypothetical: a read-only route-table
check migrated the live database from v9 to v10.

The app is now built lazily on first attribute access, so the two properties
below must hold forever:

* importing the module creates nothing;
* ``xgpt_os.app.app`` still exists, because uvicorn resolves
  ``xgpt_os.app:app`` with ``getattr``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]


def _run(code: str, data_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "XGPT_DATA_DIR": str(data_dir),
        # Never let a stray real-provider probe run in this subprocess.
        "XGPT_ENVIRONMENT": "test",
    }
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-c", code, str(data_dir)],
        cwd=CORE,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_importing_the_module_does_not_create_a_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    code = (
        "import pathlib, sys\n"
        "import xgpt_os.app as module\n"
        "print('has-app-attr', 'app' in vars(module))\n"
        "print('db', (pathlib.Path(sys.argv[1]) / 'xgpt.sqlite3').exists())\n"
        "print('dir', (pathlib.Path(sys.argv[1])).exists())\n"
    )
    result = _run(code + "\n", data_dir)
    assert result.returncode == 0, result.stderr
    assert "has-app-attr False" in result.stdout
    assert "db False" in result.stdout
    assert "dir False" in result.stdout, "the data dir must not even be created"


def test_the_module_level_app_still_resolves_for_uvicorn(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    code = (
        "import xgpt_os.app as module\n"
        "app = module.app\n"
        "print('type', type(app).__name__)\n"
        "print('stable', module.app is app)\n"
        "print('routes', sum(1 for r in app.routes if getattr(r, 'methods', None)))\n"
    )
    result = _run(code, data_dir)
    assert result.returncode == 0, result.stderr
    assert "type FastAPI" in result.stdout
    assert "stable True" in result.stdout, "uvicorn must get one app, not a new one per access"
    assert "routes 0" not in result.stdout


def test_create_app_stays_importable_without_side_effects(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    code = (
        "import pathlib, sys\n"
        "from xgpt_os.app import create_app\n"
        "print('callable', callable(create_app))\n"
        "print('db', (pathlib.Path(sys.argv[1]) / 'xgpt.sqlite3').exists())\n"
    )
    result = _run(code, data_dir)
    assert result.returncode == 0, result.stderr
    assert "callable True" in result.stdout
    assert "db False" in result.stdout


def test_unknown_module_attribute_still_raises_attribute_error(tmp_path: Path) -> None:
    """A module-level ``__getattr__`` must not swallow typos."""

    data_dir = tmp_path / "state"
    code = (
        "import xgpt_os.app as module\n"
        "try:\n"
        "    module.does_not_exist\n"
        "except AttributeError as exc:\n"
        "    print('raised', 'does_not_exist' in str(exc))\n"
    )
    result = _run(code, data_dir)
    assert result.returncode == 0, result.stderr
    assert "raised True" in result.stdout


def test_hasattr_on_create_app_does_not_build_anything(tmp_path: Path) -> None:
    """Introspection of the factory must stay free of side effects."""

    data_dir = tmp_path / "state"
    code = (
        "import pathlib, sys\n"
        "import xgpt_os.app as module\n"
        "print('hasattr', hasattr(module, 'create_app'))\n"
        "print('db', (pathlib.Path(sys.argv[1]) / 'xgpt.sqlite3').exists())\n"
    )
    result = _run(code, data_dir)
    assert result.returncode == 0, result.stderr
    assert "hasattr True" in result.stdout
    assert "db False" in result.stdout


def test_accessing_the_app_attribute_does_build_it(tmp_path: Path) -> None:
    """The lazy property must actually work, not just stay absent."""

    data_dir = tmp_path / "state"
    code = (
        "import pathlib, sys\n"
        "import xgpt_os.app as module\n"
        "print('built', type(module.app).__name__)\n"
        "print('db', (pathlib.Path(sys.argv[1]) / 'xgpt.sqlite3').exists())\n"
    )
    result = _run(code, data_dir)
    assert result.returncode == 0, result.stderr
    assert "built FastAPI" in result.stdout
    assert "db True" in result.stdout, "asking for the app must build a real one"
