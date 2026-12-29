from __future__ import annotations

import builtins
from pathlib import Path
from typing import Any

import pytest

from xgpt_os import launcher


class _GitResult:
    def __init__(self, stdout: str = "", stderr: str = "", returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class _NonInteractiveStdin:
    def isatty(self) -> bool:
        return False


def _git_fake(
    *,
    branch: str = "main",
    status: str = "",
    counts: str = "0\t2\n",
    calls: list[tuple[tuple[str, ...], float]] | None = None,
) -> Any:
    def fake_git(_repo_root: Path, *args: str, timeout: float = 60.0) -> _GitResult:
        command = tuple(args)
        if calls is not None:
            calls.append((command, timeout))
        if command == ("rev-parse", "--abbrev-ref", "HEAD"):
            return _GitResult(f"{branch}\n")
        if command == ("rev-parse", "--abbrev-ref", "origin/HEAD"):
            return _GitResult(f"origin/{branch}\n")
        if command == ("status", "--porcelain", "--untracked-files=no"):
            return _GitResult(status)
        if command[:3] == ("fetch", "--prune", "origin"):
            assert command == ("fetch", "--prune", "origin", branch)
            return _GitResult()
        if command[:3] == ("rev-list", "--left-right", "--count"):
            assert command[3] == f"HEAD...origin/{branch}"
            return _GitResult(counts)
        if command == ("rev-parse", "HEAD"):
            return _GitResult("a" * 40 + "\n")
        raise AssertionError(f"unexpected git command: {command!r}")

    return fake_git


def _update_spy(monkeypatch: Any, *, returncode: int = 0) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_update(**kwargs: Any) -> int:
        calls.append(kwargs)
        return returncode

    monkeypatch.setattr(launcher, "_update_dashboard", fake_update)
    return calls


@pytest.fixture(autouse=True)
def _no_real_side_effects(monkeypatch: Any) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a real subprocess call is not allowed in these tests")

    def no_prompt(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the dashboard auto-update must never prompt")

    monkeypatch.setattr(launcher.subprocess, "run", fail)
    monkeypatch.setattr(launcher.subprocess, "Popen", fail)
    monkeypatch.setattr(builtins, "input", no_prompt)


@pytest.fixture
def git_repo(monkeypatch: Any, tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    core = tmp_path / "Core"
    core.mkdir()
    monkeypatch.setattr(launcher, "CORE", core)
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name: "/fake/git" if name == "git" else None,
    )
    return tmp_path


def test_dashboard_auto_update_is_enabled_by_default(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.delenv("XGPT_UPDATE_CHECK", raising=False)
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(calls=git_calls))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    assert len(update_calls) == 1
    state = update_calls[0]["prefetched_state"]
    assert state.branch == "main"
    assert state.behind == 2
    assert state.dirty is False
    assert any(command[:2] == ("fetch", "--prune") for command, _ in git_calls)
    output, error = capsys.readouterr()
    assert "update detected" in output
    assert error == ""


def test_clean_behind_auto_updates_without_prompt(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(calls=git_calls))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert len(update_calls) == 1
    assert update_calls[0]["prefetched_state"].behind == 2
    assert "update available on 'main'" in output
    assert "Applying the automatic XGPT update" in output
    assert "Update XGPT now?" not in output
    assert error == ""
    fetches = [call for call in git_calls if call[0][:3] == ("fetch", "--prune", "origin")]
    assert len(fetches) == 1
    assert 0 < fetches[0][1] <= 15
    assert not any(command[0] == "reset" for command, _ in git_calls)


def test_clean_and_up_to_date_does_not_update(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher, "_git", _git_fake(counts="0\t0\n"))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    assert update_calls == []
    assert "up to date" in output
    assert error == ""


def test_dirty_tree_is_preserved_and_never_fetched(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(status=" M tracked.txt\n", calls=git_calls)
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    assert output == ""
    assert "1 tracked local change(s) preserved" in error
    assert not any(command[0] == "fetch" for command, _ in git_calls)
    assert update_calls == []


def test_diverged_branch_skips_auto_update(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(counts="1\t2\n", calls=git_calls))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    assert "diverged" in error
    assert "1 local" in error
    assert update_calls == []
    assert not any(command[0] in {"merge", "rebase", "reset"} for command, _ in git_calls)


def test_ahead_only_is_not_pushed(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(counts="3\t0\n", calls=git_calls))
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    _, error = capsys.readouterr()
    assert "3 local commit(s) are ahead" in error
    assert "nothing was pushed" in error
    assert update_calls == []
    commands = [command for command, _ in git_calls]
    assert not any(command[0] in {"push", "commit", "add"} for command in commands)


def test_auto_update_never_commits_or_pushes_user_work(
    monkeypatch: Any, git_repo: Path
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(calls=git_calls))
    _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    commands = [command for command, _ in git_calls]
    assert not any(command[0] in {"add", "commit", "push", "stash", "reset", "clean"} for command in commands)


def test_non_interactive_terminal_still_auto_updates_when_clean(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(launcher.sys, "stdin", _NonInteractiveStdin())
    monkeypatch.setattr(launcher, "_git", _git_fake())
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    output, error = capsys.readouterr()
    assert len(update_calls) == 1
    assert "Applying the automatic XGPT update" in output
    assert error == ""


@pytest.mark.parametrize("disabled", ["0", "false", "no", "off"])
def test_update_check_kill_switch_skips_all_git_operations(
    monkeypatch: Any, git_repo: Path, capsys: Any, disabled: str
) -> None:
    monkeypatch.setenv("XGPT_UPDATE_CHECK", disabled)

    def fail_git(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("_git must not be called when auto-update is disabled")

    monkeypatch.setattr(launcher, "_git", fail_git)
    update_calls = _update_spy(monkeypatch)

    launcher._auto_sync_before_dashboard()

    output, error = capsys.readouterr()
    assert (output, error) == ("", "")
    assert update_calls == []


def test_git_query_failure_never_blocks_the_dashboard(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    monkeypatch.setattr(
        launcher,
        "_git",
        lambda *_args, **_kwargs: _GitResult(stderr="git error", returncode=1),
    )
    update_calls = _update_spy(monkeypatch)

    launcher._auto_update_before_dashboard()

    _, error = capsys.readouterr()
    assert "Could not inspect the Git checkout" in error
    assert update_calls == []


def test_explicit_check_only_uses_the_shared_state_helper(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(launcher, "_git", _git_fake(calls=git_calls))

    assert launcher._update_dashboard(check_only=True) == 0

    output, error = capsys.readouterr()
    assert "2 new commit(s) available on origin/main." in output
    assert error == ""
    fetches = [call for call in git_calls if call[0][0] == "fetch"]
    assert fetches and fetches[0][1] == 120


def test_explicit_update_still_refuses_dirty_before_merging(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    git_calls: list[tuple[tuple[str, ...], float]] = []
    monkeypatch.setattr(
        launcher, "_git", _git_fake(status=" M tracked.txt\n", calls=git_calls)
    )

    assert launcher._update_dashboard() == 1

    _, error = capsys.readouterr()
    assert "refusing to overwrite user work" in error
    assert not any(command[:2] == ("merge", "--ff-only") for command, _ in git_calls)


def test_only_default_dashboard_command_auto_syncs(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    syncs: list[None] = []

    def fake_sync() -> None:
        syncs.append(None)

    monkeypatch.setattr(launcher, "_auto_sync_before_dashboard", fake_sync)
    monkeypatch.setattr(launcher, "_load_settings", lambda: object())
    monkeypatch.setattr(launcher, "_run_dashboard", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(launcher, "_cmd_status", lambda _settings: 0)
    update_calls = _update_spy(monkeypatch)

    assert launcher.main([]) == 0
    assert syncs == [None]

    assert launcher.main(["status"]) == 0
    assert launcher.main(["update"]) == 0
    assert syncs == [None]
    assert len(update_calls) == 1


def test_check_reports_default_branch_drift_instead_of_silent_up_to_date(
    monkeypatch: Any, git_repo: Path, capsys: Any
) -> None:
    """A checkout can be current on its branch while origin/main advanced."""

    def fake_git(_repo_root: Path, *args: str, timeout: float = 60.0) -> _GitResult:
        command = tuple(args)
        if command == ("rev-parse", "--abbrev-ref", "HEAD"):
            return _GitResult("arena/work\n")
        if command == ("status", "--porcelain", "--untracked-files=no"):
            return _GitResult("")
        if command == ("fetch", "--prune", "origin", "arena/work"):
            return _GitResult()
        if command == ("fetch", "--prune", "origin", "main"):
            return _GitResult()
        if command == ("rev-parse", "--abbrev-ref", "origin/HEAD"):
            return _GitResult("origin/main\n")
        if command == ("rev-list", "--left-right", "--count", "HEAD...origin/arena/work"):
            return _GitResult("0\t0\n")
        if command == ("rev-list", "--left-right", "--count", "HEAD...origin/main"):
            return _GitResult("58\t3\n")
        raise AssertionError(f"unexpected git command: {command!r}")

    monkeypatch.setattr(launcher, "_git", fake_git)
    monkeypatch.setattr(launcher, "_DEFAULT_BRANCH_FETCHED", set())

    assert launcher._update_dashboard(check_only=True) == 0

    output = capsys.readouterr().out
    assert "up to date on 'arena/work'" in output
    assert "default branch 'main'" in output
    assert "3 commit(s)" in output
    assert "--branch main" in output


def test_update_dashboard_accepts_an_explicit_branch(
    monkeypatch: Any, git_repo: Path
) -> None:
    """--branch must be forwarded to state discovery and the engine."""

    seen: list[str] = []

    def fake_state(_repo_root: Path, *, branch_override: str | None = None, **_: Any) -> Any:
        seen.append(branch_override or "")
        return launcher._GitUpdateState(
            branch=branch_override or "arena/work", ahead=0, behind=0, dirty=False
        )

    class _Engine:
        def __init__(self, _root: Path, *, branch: str, **_kwargs: Any) -> None:
            seen.append(f"engine:{branch}")

        def run(self) -> int:
            return 0

    monkeypatch.setattr(launcher, "_git_update_state", fake_state)
    monkeypatch.setattr("xgpt_os.update_engine.UpdateEngine", _Engine)

    assert launcher._update_dashboard(check_only=True, branch="main") == 0
    assert seen == ["main"]
