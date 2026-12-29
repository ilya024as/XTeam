"""Regression tests for the generated independent auto-update script."""

from __future__ import annotations

import subprocess
from pathlib import Path

from xgpt_os.launcher import (
    AUTOUPDATE_INTERVAL_SECONDS,
    AUTOUPDATE_LOG_KEEP_BYTES,
    AUTOUPDATE_LOG_MAX_BYTES,
    _autoupdate_run_text,
    _autoupdate_script_text,
)


def test_default_runit_interval_is_low_power(tmp_path: Path) -> None:
    # A 3-minute loop reloaded the updater all day and kept the CPU warm.
    assert AUTOUPDATE_INTERVAL_SECONDS >= 24 * 60 * 60
    text = _autoupdate_run_text(tmp_path / "autoupdate.sh", str(AUTOUPDATE_INTERVAL_SECONDS))
    assert f'INTERVAL="{AUTOUPDATE_INTERVAL_SECONDS}"' in text
    assert "sleep \"$INTERVAL\"" in text
    assert text.count("Xgpt") == 0
    assert (tmp_path / "autoupdate.sh").as_posix() in text


def test_script_declares_lock_and_bounded_log(tmp_path: Path) -> None:
    text = _autoupdate_script_text(tmp_path / "autoupdate.log", "/usr/bin/Xgpt")

    assert 'LOCK="$LOG.lock"' in text
    assert "kill -0" in text
    assert str(AUTOUPDATE_LOG_MAX_BYTES) in text
    assert str(AUTOUPDATE_LOG_KEEP_BYTES) in text
    assert "/usr/bin/Xgpt update" in text


def test_script_is_valid_posix_shell(tmp_path: Path) -> None:
    script = tmp_path / "autoupdate.sh"
    script.write_text(
        _autoupdate_script_text(tmp_path / "autoupdate.log", "/bin/true"),
        encoding="utf-8",
    )

    result = subprocess.run(
        ["sh", "-n", str(script)], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr


def test_script_rotates_oversized_log_and_releases_lock(tmp_path: Path) -> None:
    log = tmp_path / "autoupdate.log"
    log.write_bytes(b"x" * (AUTOUPDATE_LOG_MAX_BYTES + 4096))
    fake_xgpt = tmp_path / "fake-xgpt"
    fake_xgpt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_xgpt.chmod(0o755)
    script = tmp_path / "autoupdate.sh"
    script.write_text(
        _autoupdate_script_text(log, str(fake_xgpt)), encoding="utf-8"
    )

    result = subprocess.run(
        ["sh", str(script)], capture_output=True, text=True, timeout=30
    )

    assert result.returncode == 0, result.stderr
    assert log.stat().st_size < AUTOUPDATE_LOG_MAX_BYTES
    assert not (tmp_path / "autoupdate.log.lock").exists()
