"""One runtime means one address.

The product rule is: one repository, one workspace, one app, one runtime, one
gateway. The address of that runtime used to be repeated as a literal in the
update engine, the terminal welcome line and the self-engineering report. With
``XGPT_PORT`` set, those copies kept pointing at 41813 while the service
listened elsewhere — a silent "the dashboard is down" that was really "we
looked at the wrong door".

These tests pin the single source of truth and the absence of copies.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xgpt_os.config import CANONICAL_PORT, Settings, canonical_base_url, canonical_port
from xgpt_os.device.terminal_intel import TerminalIntelligence
from xgpt_os.update_engine import UpdateEngine

CORE = Path(__file__).resolve().parents[1]
PACKAGE = CORE / "xgpt_os"


def test_the_default_runtime_address_is_the_documented_one() -> None:
    assert CANONICAL_PORT == 41813
    assert Settings().port == CANONICAL_PORT
    assert canonical_base_url() == f"http://127.0.0.1:{CANONICAL_PORT}"


def test_the_address_follows_xgpt_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XGPT_PORT", "42000")
    assert canonical_port() == 42000
    assert canonical_base_url() == "http://127.0.0.1:42000"
    # Settings validates the value through the same path.
    assert Settings.from_env().port == 42000


@pytest.mark.parametrize("raw", ["", "not-a-number", "0", "70000"])
def test_a_bad_port_falls_back_instead_of_raising(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("XGPT_PORT", raw)
    assert canonical_port() == CANONICAL_PORT
    assert canonical_base_url().endswith(f":{CANONICAL_PORT}")


def test_the_update_engine_derives_its_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XGPT_PORT", "42123")
    engine = UpdateEngine(tmp_path)
    assert engine.api_url == "http://127.0.0.1:42123"
    # An explicit argument still wins, so a test or an operator can point at a
    # probe instance without mutating global state.
    assert UpdateEngine(tmp_path, api_url="http://127.0.0.1:49999/").api_url == "http://127.0.0.1:49999"


def test_the_terminal_profile_uses_the_same_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XGPT_PORT", "42222")
    intel = TerminalIntelligence(tmp_path, home=tmp_path)
    text = intel._profile_text("pro-glass")
    assert "__XGPT_PORT__" not in text, "an unreplaced placeholder would reach the owner's shell"
    assert "http://127.0.0.1:42222/api/v1/health" in text
    assert "42222" in text


def test_no_module_keeps_a_private_copy_of_the_port() -> None:
    # The literal is allowed exactly once, as the documented default, plus in
    # the Android sources that define the capsule's canonical port.
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.name == "config.py":
            continue
        if "41813" in path.read_text(encoding="utf-8"):
            offenders.append(str(path.relative_to(CORE)))
    assert offenders == []


def test_the_runtime_reports_its_own_port_truthfully(tmp_path: Path) -> None:
    # Self-engineering must describe the configured port, not a copy of it.
    source = (PACKAGE / "core" / "self_engineering.py").read_text(encoding="utf-8")
    assert 'getattr(settings, "port", CANONICAL_PORT)' in source
