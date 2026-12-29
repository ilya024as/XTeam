from __future__ import annotations

from pathlib import Path

from xgpt_os.core import git_sync


def test_git_sync_save_status_clear(tmp_path: Path) -> None:
    st = git_sync.status(tmp_path)
    assert st["configured"] is False
    st2 = git_sync.save(tmp_path, token="ghp_exampletoken1234567890", username="user", enabled=True)
    assert st2["configured"] is True
    assert st2["enabled"] is True
    assert st2["username"] == "user"
    assert "1234567890" not in st2["token_masked"]
    st3 = git_sync.clear(tmp_path)
    assert st3["configured"] is False


def test_git_sync_env_creates_askpass(tmp_path: Path) -> None:
    git_sync.save(tmp_path, token="ghp_exampletoken1234567890", username="u", enabled=True)
    ask = git_sync.git_env(tmp_path)
    try:
        assert ask.script_path is not None
        assert ask.script_path.exists()
        assert ask.env["GIT_TERMINAL_PROMPT"] == "0"
        assert ask.env["XGPT_GIT_TOKEN"] == "ghp_exampletoken1234567890"
    finally:
        ask.cleanup()
    assert ask.script_path is None or not ask.script_path.exists()
