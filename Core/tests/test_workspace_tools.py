from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from xgpt_os.core.policy import ApprovalManager, ApprovalRequired, ExecutionGateway, PolicyEngine
from xgpt_os.core.tools import (
    RepositoryReader,
    WorkspaceAccessError,
    WorkspaceTools,
    tool_registry,
)
from xgpt_os.database import Database


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "Core" / "xgpt_os").mkdir(parents=True)
    (root / "Core" / "README.md").write_text("# XGPT\nreal content\n", encoding="utf-8")
    (root / "Core" / "xgpt_os" / "module.py").write_text(
        "def autonomous():\n    return 'autopilot'\n", encoding="utf-8"
    )
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (root / "Core" / ".env").write_text("SECRET=2\n", encoding="utf-8")
    return root


@pytest.fixture
def gateway(tmp_path: Path) -> ExecutionGateway:
    database = Database(tmp_path / "state" / "xgpt.db")
    database.initialize()
    return ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))


@pytest.fixture
def tools(project: Path, tmp_path: Path) -> WorkspaceTools:
    return WorkspaceTools(project, tmp_path / "state")


def test_read_returns_real_content_and_hash(tools: WorkspaceTools) -> None:
    result = tools.read({"path": "Core/README.md", "max_bytes": 1_024})
    assert result["content"].startswith("# XGPT")
    assert result["sha256"] == hashlib.sha256(b"# XGPT\nreal content\n").hexdigest()
    assert result["truncated"] is False


def test_path_traversal_and_secrets_are_rejected(tools: WorkspaceTools) -> None:
    for path in ("../outside", "/etc/passwd", "Core/.env", ".env"):
        with pytest.raises(ValueError):
            tools.read({"path": path, "max_bytes": 1_024})


def test_list_filters_secret_files(tools: WorkspaceTools) -> None:
    result = tools.list({"path": "Core", "limit": 50})
    names = {entry["name"] for entry in result["entries"]}
    assert "README.md" in names
    assert ".env" not in names


def test_search_finds_literal_code(tools: WorkspaceTools) -> None:
    result = tools.search({"query": "autopilot", "include": "*.py", "max_results": 10})
    assert result["results"]
    assert result["results"][0]["path"].endswith("module.py")


def test_repository_reader_lists_and_searches_only_its_root(
    project: Path, tmp_path: Path, gateway: ExecutionGateway
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET_OUTSIDE\n", encoding="utf-8")
    (project / "Core" / "escape.txt").symlink_to(outside)
    reader = RepositoryReader(project)
    reader.register(gateway)

    entries = gateway.execute(
        "repository.file.list", {"path": "Core", "limit": 50}, actor="model"
    )
    names = {entry["name"] for entry in entries["entries"]}
    assert {"README.md", "xgpt_os"} <= names
    assert ".env" not in names
    assert "escape.txt" not in names

    nested = gateway.execute(
        "repository.file.list", {"path": "Core/xgpt_os", "limit": 50}, actor="model"
    )
    assert "module.py" in {entry["name"] for entry in nested["entries"]}

    found = gateway.execute(
        "repository.code.search",
        {"query": "autopilot", "include": "*.py"},
        actor="model",
    )
    assert found["results"][0]["path"] == "Core/xgpt_os/module.py"
    assert all("SECRET_OUTSIDE" not in item["text"] for item in found["results"])
    with pytest.raises(ValueError):
        reader.read({"path": "escape.txt", "max_bytes": 64})

    registry = {item["id"]: item for item in tool_registry(gateway)}
    for action_id in (
        "repository.file.read",
        "repository.file.list",
        "repository.code.search",
    ):
        assert registry[action_id]["risk"] == "LOW"
        assert registry[action_id]["model_callable"] is True
        assert registry[action_id]["requires_approval"] is False


def test_project_scoped_tools_target_canonical_repo_not_private_workspace(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = tmp_path / "repo"
    python = repo / "Core" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\necho '1 passed in 0.01s'\nexit 0\n", encoding="utf-8")
    python.chmod(0o755)
    tools = WorkspaceTools(workspace, tmp_path / "state", project_root=repo)

    result = tools.run_tests({"target": "tests/test_intent.py", "timeout_ms": 5_000})
    assert result["ok"] is True
    assert "1 passed" in result["summary"]


def test_write_requires_matching_hash_and_keeps_backup(tools: WorkspaceTools) -> None:
    original = b"# XGPT\nreal content\n"
    digest = hashlib.sha256(original).hexdigest()
    result = tools.write(
        {"path": "Core/README.md", "content": "# changed\n", "expected_sha256": digest}
    )
    assert result["backup"] is not None
    assert Path(result["backup"]).read_bytes() == original
    assert Path(tools.root / "Core/README.md").read_text(encoding="utf-8") == "# changed\n"

    with pytest.raises(RuntimeError):
        tools.write(
            {"path": "Core/README.md", "content": "x", "expected_sha256": digest}
        )


def test_write_on_read_only_workspace_returns_access_error(tmp_path: Path) -> None:
    # Finding F1 regression: writing into a non-writable workspace must raise a
    # typed WorkspaceAccessError (PermissionError mapped), never a raw OSError
    # that the action route would turn into an unhandled HTTP 500.
    root = tmp_path / "project"
    (root / "Core").mkdir(parents=True)
    target = root / "Core" / "notes.txt"
    target.write_text("keep", encoding="utf-8")
    target.chmod(0o444)
    root.joinpath("Core").chmod(0o500)
    try:
        tools = WorkspaceTools(root, tmp_path / "state")
        with pytest.raises(WorkspaceAccessError):
            tools.write({"path": "Core/notes.txt", "content": "denied\n"})
    finally:
        target.chmod(0o600)
        root.joinpath("Core").chmod(0o700)


def test_test_runner_uses_bounded_argv(tmp_path: Path) -> None:
    root = tmp_path / "project"
    python = root / "Core" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\necho '3 passed in 0.01s'\nexit 0\n", encoding="utf-8")
    python.chmod(0o755)
    tools = WorkspaceTools(root, tmp_path / "state")
    result = tools.run_tests({"target": "tests/test_intent.py", "timeout_ms": 5_000})
    assert result["ok"] is True
    assert "3 passed" in result["summary"]


def test_gateway_registration_and_approval_flow(
    tools: WorkspaceTools, gateway: ExecutionGateway
) -> None:
    tools.register(gateway)
    ids = set(gateway.actions)
    assert {
        "workspace.file.read",
        "workspace.file.list",
        "workspace.code.search",
        "workspace.git.status",
        "workspace.file.diff",
        "workspace.test.run",
        "workspace.file.write",
        "workspace.frontend.build",
        "opencode.delegate",
    } <= ids

    with pytest.raises(ApprovalRequired):
        gateway.execute("workspace.test.run", {"timeout_ms": 5_000}, actor="user")

    # Rebuilding the dashboard is a real state change, so it must always ask.
    with pytest.raises(ApprovalRequired):
        gateway.execute("workspace.frontend.build", {}, actor="user")

    # Delegating engineering work to OpenCode is a real state change.
    with pytest.raises(ApprovalRequired):
        gateway.execute("opencode.delegate", {"prompt": "fix the failing test"}, actor="user")

    registry = {item["id"]: item for item in tool_registry(gateway)}
    assert registry["opencode.delegate"]["risk"] == "HIGH"
    assert registry["opencode.delegate"]["requires_approval"] is True
    assert registry["workspace.file.read"]["risk"] == "LOW"
    # Reviewing a diff is read-only, so it must never demand approval.
    assert registry["workspace.file.diff"]["risk"] == "LOW"
    assert registry["workspace.file.diff"]["requires_approval"] is False
    assert registry["workspace.file.write"]["requires_approval"] is True
    assert registry["workspace.file.write"]["backend"] == "execution_gateway"


def test_frontend_build_runs_the_project_script_and_reports_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    frontend = root / "Core" / "frontend"
    (frontend / "dist" / "assets").mkdir(parents=True)
    (frontend / "package.json").write_text('{"scripts": {"build": "vite build"}}', encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npm = bin_dir / "npm"
    npm.write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "[ \"$1\" = run ] && [ \"$2\" = build ] || { echo 'unexpected argv' >&2; exit 9; }\n"
        "printf 'vite v6 building\\n'\n"
        "printf 'dist/assets/index-abc.js  492 kB\\n'\n"
        "printf 'built in 473ms\\n'\n",
        encoding="utf-8",
    )
    npm.chmod(0o755)
    (frontend / "dist" / "assets" / "index-abc.js").write_text("x", encoding="utf-8")
    (frontend / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    tools = WorkspaceTools(root, tmp_path / "state")
    result = tools.build_frontend({})

    assert result["ok"] is True
    assert result["exit_code"] == 0
    assert "built in" in result["summary"]
    assert result["assets"] == ["index-abc.js"]
    assert result["dist_index"] is True

    with pytest.raises(ValueError):
        tools.build_frontend({"command": "rm -rf /"})


def test_frontend_build_without_npm_is_an_honest_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    (root / "Core" / "frontend").mkdir(parents=True)
    (root / "Core" / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))

    result = WorkspaceTools(root, tmp_path / "state").build_frontend({})

    assert result["ok"] is False
    assert result["exit_code"] == 127
    assert "npm not found" in result["summary"]


def test_opencode_delegate_runs_bounded_argv_and_extracts_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "opencode"
    stub.write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "printf '{\"type\":\"text\",\"part\":{\"text\":\"بررسی شد\"}}\\n'\n"
        "printf '{\"type\":\"text\",\"part\":{\"text\":\"تست‌ها سبز است\"}}\\n'\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    tools = WorkspaceTools(root, tmp_path / "state")
    result = tools.delegate({"prompt": "سلام", "timeout_ms": 30_000})

    assert result["ok"] is True
    assert result["exit_code"] == 0
    assert "بررسی شد" in result["text"]
    assert "تست‌ها سبز است" in result["text"]
    with pytest.raises(ValueError):
        tools.delegate({"prompt": "x", "script": "rm -rf /"})


def test_opencode_delegate_without_binary_is_honest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    result = WorkspaceTools(tmp_path, tmp_path / "state").delegate({"prompt": "x"})
    assert result["ok"] is False
    assert result["exit_code"] == 127
    assert "not installed" in result["summary"]


def test_opencode_delegate_uses_isolated_direct_tool_capable_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    captured = tmp_path / "captured.txt"
    config_copy = tmp_path / "opencode-config.json"
    stub = bin_dir / "opencode"
    stub.write_text(
        "#!/bin/sh\n"
        "set -e\n"
        f"printf '%s\\n' \"$@\" > '{captured}'\n"
        f"printf '%s\\n' \"$GROQ_API_KEY\" >> '{captured}'\n"
        f"cp \"$XDG_CONFIG_HOME/opencode/opencode.json\" '{config_copy}'\n"
        "printf '{\"type\":\"text\",\"part\":{\"text\":\"تمام\"}}\\n'\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-secret-value")

    result = WorkspaceTools(root, state).delegate({"prompt": "سلام"})

    assert result["ok"] is True
    lines = captured.read_text(encoding="utf-8").splitlines()
    assert "--standalone" in lines
    assert lines[lines.index("--model") + 1] == "xgpt-groq/qwen/qwen3.8-27b"
    assert lines[-1] == "test-groq-secret-value"
    config = json.loads(config_copy.read_text(encoding="utf-8"))
    provider = config["providers"]["xgpt-groq"]
    assert provider["settings"]["apiKey"] == "{env:GROQ_API_KEY}"
    assert provider["settings"]["baseURL"] == "https://api.groq.com/openai/v1"
    assert provider["models"]["qwen/qwen3.8-27b"]["capabilities"]["tools"] is True
    assert "test-groq-secret-value" not in config_copy.read_text(encoding="utf-8")
    # The private temp config directory is removed after the run.
    assert not list(state.glob("opencode-delegate-*"))


# ------------------------------------------------------------- workspace.file.diff


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _committed_repo(root: Path) -> Path:
    """A real git repository with one committed file."""
    root.mkdir()
    target = root / "notes.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "XGPT Test")
    _git(root, "add", "notes.txt")
    _git(root, "commit", "-q", "-m", "baseline")
    return target


def test_file_diff_reports_working_tree_change(tmp_path: Path) -> None:
    target = _committed_repo(tmp_path / "project")
    target.write_text("alpha\nBETA\n", encoding="utf-8")

    result = WorkspaceTools(tmp_path / "project", tmp_path / "state").file_diff(
        {"path": "notes.txt", "staged": False, "context_lines": 3}
    )

    assert result["ok"] is True
    assert result["changed"] is True
    assert result["lines_added"] == 1
    assert result["lines_removed"] == 1
    assert "-beta" in result["diff"]
    assert "+BETA" in result["diff"]
    assert result["error"] is None


def test_file_diff_staged_mode_differs_from_working_tree(tmp_path: Path) -> None:
    target = _committed_repo(tmp_path / "project")
    target.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    _git(tmp_path / "project", "add", "notes.txt")

    tools = WorkspaceTools(tmp_path / "project", tmp_path / "state")
    staged = tools.file_diff({"path": "notes.txt", "staged": True, "context_lines": 3})
    assert staged["staged"] is True
    assert staged["changed"] is True
    assert "+gamma" in staged["diff"]

    # Nothing else was edited after staging, so the working tree is clean.
    unstaged = tools.file_diff({"path": "notes.txt", "staged": False, "context_lines": 3})
    assert unstaged["changed"] is False
    assert unstaged["diff"] == ""


def test_file_diff_rejects_traversal_secrets_and_missing_paths(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.txt").write_text("x\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    tools = WorkspaceTools(root, tmp_path / "state")
    params = {"staged": False, "context_lines": 3}

    with pytest.raises(ValueError, match="traversal"):
        tools.file_diff({**params, "path": "../outside.txt"})
    with pytest.raises(ValueError, match="excluded"):
        tools.file_diff({**params, "path": ".env"})
    with pytest.raises(ValueError, match="does not exist"):
        tools.file_diff({**params, "path": "missing.txt"})


def test_file_diff_redacts_secrets_in_the_output(tmp_path: Path) -> None:
    target = _committed_repo(tmp_path / "project")
    target.write_text(
        "alpha\nbeta\napi_key = 'sk-abcdefgh1234567890'\n", encoding="utf-8"
    )

    result = WorkspaceTools(tmp_path / "project", tmp_path / "state").file_diff(
        {"path": "notes.txt", "staged": False, "context_lines": 3}
    )

    assert result["changed"] is True
    assert "sk-abcdefgh1234567890" not in result["diff"]
    assert "[REDACTED]" in result["diff"]


def test_file_diff_validation_happens_on_the_gateway_path(
    tools: WorkspaceTools, gateway: ExecutionGateway
) -> None:
    _git(tools.root, "init", "-q")
    tools.register(gateway)

    with pytest.raises(ValueError, match="context_lines"):
        gateway.execute(
            "workspace.file.diff",
            {"path": "notes.txt", "context_lines": 99},
            actor="model",
        )
    with pytest.raises(ValueError, match="Unexpected parameters"):
        gateway.execute(
            "workspace.file.diff", {"path": "notes.txt", "command": "rm"}, actor="model"
        )
    # LOW risk + model-callable: runs without any approval prompt.
    result = gateway.execute("workspace.file.diff", {"path": "Core"}, actor="model")
    assert result["ok"] is True
    assert "changed" in result
