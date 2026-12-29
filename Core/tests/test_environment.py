from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from xgpt_os.device.environment import (
    ALLOWED_DISTROS,
    EnvironmentManager,
    register_environment_actions,
)
from xgpt_os.schemas import RiskLevel


def _manager(tmp_path: Path, *, proot: bool = True, runner: Any = None) -> EnvironmentManager:
    prefix = tmp_path / "com.termux" / "usr"
    prefix.mkdir(parents=True)

    def fake_which(name: str) -> str | None:
        if name == "proot-distro" and proot:
            return "/fake/bin/proot-distro"
        return None

    return EnvironmentManager(
        tmp_path / "data",
        prefix=prefix,
        home=tmp_path,
        which=fake_which,
        runner=runner,
    )


def test_detect_reports_real_host_and_installed_distros(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    rootfs = manager.rootfs_dir()
    (rootfs / "ubuntu").mkdir(parents=True)
    (rootfs / "debian").mkdir()

    status = manager.status()

    host = status["host"]
    assert host["host"] in {"termux", "linux", "proot"}
    assert host["proot_distro"] == "/fake/bin/proot-distro"
    assert host["installed_distros"] == ("debian", "ubuntu")
    assert host["python"] is None
    assert status["install"]["state"] == "IDLE"
    assert status["allowed_distros"] == list(ALLOWED_DISTROS)


def test_detect_reports_proot_distro_v5_containers(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    root = manager.containers_dir()
    (root / "debian" / "rootfs").mkdir(parents=True)
    (root / "ubuntu" / "rootfs").mkdir(parents=True)
    # A container without a rootfs is not an installed distro.
    (root / "alpine").mkdir(parents=True)

    installed = manager.detect().installed_distros

    assert installed == ("debian", "ubuntu")
    assert manager.plan_install("debian")["already_installed"] is True
    assert manager.plan_install("alpine")["already_installed"] is False


def test_plan_rejects_unknown_distro_and_missing_proot(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    assert manager.plan_install("windows")["allowed"] is False
    assert manager.plan_install("ubuntu")["argv"] == [
        "/fake/bin/proot-distro",
        "install",
        "ubuntu",
    ]

    no_proot = _manager(tmp_path / "other", proot=False)
    plan = no_proot.plan_install("ubuntu")
    assert plan["allowed"] is False
    assert "proot-distro" in plan["reason"]


def test_install_runs_allowlisted_argv_and_records_real_log(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def runner(argv: list[str], log_path: Path) -> int:
        calls.append(argv)
        log_path.write_text("Installing Ubuntu...\n[1/3] downloading\nDone\n", encoding="utf-8")
        return 0

    manager = _manager(tmp_path, runner=runner)

    result = manager.start_install("ubuntu", background=False)

    assert result["started"] is True
    assert calls == [["/fake/bin/proot-distro", "install", "ubuntu"]]
    status = manager.status()
    assert status["install"]["state"] == "COMPLETED"
    assert status["install"]["returncode"] == 0
    assert "downloading" in "\n".join(status["log_tail"])


def test_install_failure_is_reported_not_hidden(tmp_path: Path) -> None:
    def runner(_argv: list[str], log_path: Path) -> int:
        log_path.write_text("network error\n", encoding="utf-8")
        return 7

    manager = _manager(tmp_path, runner=runner)

    manager.start_install("debian", background=False)

    job = manager.job()
    assert job.state == "FAILED"
    assert job.returncode == 7
    assert job.error and "7" in job.error


def test_already_installed_and_in_progress_are_not_started_twice(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    (manager.rootfs_dir() / "alpine").mkdir(parents=True)

    installed = manager.start_install("alpine", background=False)
    assert installed["started"] is False

    manager.base_dir.mkdir(parents=True, exist_ok=True)
    manager.state_path.write_text(
        json.dumps({"state": "INSTALLING", "distro": "ubuntu"}), encoding="utf-8"
    )
    with pytest.raises(RuntimeError):
        manager.start_install("ubuntu", background=False)


def test_registered_actions_are_typed_and_install_requires_approval(tmp_path: Path) -> None:
    manager = _manager(tmp_path)

    class Gateway:
        def __init__(self) -> None:
            self.specs: list[Any] = []

        def register(self, spec: Any) -> None:
            self.specs.append(spec)

    gateway = Gateway()
    register_environment_actions(gateway, manager)

    by_id = {spec.id: spec for spec in gateway.specs}
    assert set(by_id) == {
        "environment.status",
        "environment.install",
        "environment.bootstrap",
        "environment.exec",
    }
    assert by_id["environment.status"].risk is RiskLevel.LOW
    assert by_id["environment.install"].risk is RiskLevel.HIGH
    assert by_id["environment.bootstrap"].risk is RiskLevel.HIGH
    assert by_id["environment.bootstrap"].model_callable is False
    assert by_id["environment.install"].model_callable is False
    # Validation is the only path to an argv; arbitrary values never pass.
    with pytest.raises(ValueError):
        by_id["environment.install"].validate({"distro": "rm -rf /"})
    assert by_id["environment.install"].validate({"distro": "Ubuntu"}) == {"distro": "ubuntu"}


def test_environment_endpoint_is_read_only_and_reports_real_state(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()

    response = client.get("/api/v1/environment", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["environment"]["host"]["host"] in {"termux", "linux", "proot"}
    assert "allowed_distros" in body["environment"]
    assert body["environment"]["install"]["state"] in {"IDLE", "COMPLETED", "FAILED"}
    assert body["runtime"]["port"] > 0


def test_exec_runs_argv_inside_installed_distro_without_a_shell(tmp_path: Path) -> None:
    import subprocess

    calls: list[list[str]] = []

    def exec_runner(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        assert timeout == 30
        return subprocess.CompletedProcess(argv, 0, "hello\n", "")

    manager = EnvironmentManager(
        tmp_path / "data",
        prefix=tmp_path / "com.termux" / "usr",
        home=tmp_path,
        which=lambda name: "/fake/bin/proot-distro" if name == "proot-distro" else None,
        exec_runner=exec_runner,
    )
    (manager.rootfs_dir() / "ubuntu").mkdir(parents=True)

    result = manager.exec_in_distro("ubuntu", "printf hello", timeout=30)

    assert calls == [["/fake/bin/proot-distro", "login", "ubuntu", "--", "printf", "hello"]]
    assert result["exit_code"] == 0
    assert result["stdout"] == "hello\n"
    assert result["argv"] == ["printf", "hello"]


def test_exec_refuses_uninstalled_or_unlisted_distro(tmp_path: Path) -> None:
    def exec_runner(argv: list[str], _timeout: float) -> Any:
        raise AssertionError("no process may run")

    manager = EnvironmentManager(
        tmp_path / "data",
        prefix=tmp_path / "com.termux" / "usr",
        home=tmp_path,
        which=lambda name: "/fake/bin/proot-distro" if name == "proot-distro" else None,
        exec_runner=exec_runner,
    )

    with pytest.raises(ValueError):
        manager.exec_in_distro("ubuntu", "echo hi")  # not installed
    with pytest.raises(ValueError):
        manager.exec_in_distro("windows", "echo hi")
    with pytest.raises(ValueError):
        manager.exec_in_distro("ubuntu", "")


def _bootstrap_manager(tmp_path: Path, *, pkg: bool = True, proot: bool = False, runner: Any = None) -> EnvironmentManager:
    prefix = tmp_path / "com.termux" / "usr"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)
    if pkg:
        (bin_dir / "pkg").write_text("#!/bin/sh\n", encoding="utf-8")

    def fake_which(name: str) -> str | None:
        if name == "proot-distro" and proot:
            return "/fake/bin/proot-distro"
        return None

    return EnvironmentManager(
        tmp_path / "data",
        prefix=prefix,
        home=tmp_path,
        which=fake_which,
        runner=runner,
    )


def test_embedded_capsule_reports_its_own_reason_not_a_termux_pkg_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XGPT_CAPSULE", "1")
    manager = _manager(tmp_path, proot=False)

    host = manager.detect()
    assert host.runtime_flavour == "embedded"

    plan = manager.plan_bootstrap()
    assert plan["allowed"] is False
    assert plan["argv"] == []
    assert "RUN_COMMAND" in plan["reason"]
    assert "Shizuku" in plan["reason"]


def test_bootstrap_plan_installs_proot_distro_only_on_termux(tmp_path: Path) -> None:
    manager = _bootstrap_manager(tmp_path)
    plan = manager.plan_bootstrap()
    assert plan["allowed"] is True
    assert plan["argv"] == [
        str(tmp_path / "com.termux" / "usr" / "bin" / "pkg"),
        "install",
        "-y",
        "proot-distro",
    ]

    # Already installed: the action is a no-op, never a second install.
    installed = _bootstrap_manager(tmp_path / "have", proot=True)
    assert installed.plan_bootstrap()["already_installed"] is True

    # No pkg: refuse instead of guessing another package manager.
    missing = _bootstrap_manager(tmp_path / "none", pkg=False)
    assert missing.plan_bootstrap()["allowed"] is False


def test_bootstrap_runs_allowlisted_pkg_argv_and_records_state(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def runner(argv: list[str], log_path: Path) -> int:
        calls.append(argv)
        log_path.write_text("Installing proot-distro...\n", encoding="utf-8")
        return 0

    manager = _bootstrap_manager(tmp_path, runner=runner)
    result = manager.start_bootstrap(background=False)

    assert result["started"] is True
    assert calls == [[manager.pkg_path(), "install", "-y", "proot-distro"]]
    job = manager.job()
    assert job.state == "COMPLETED"
    assert job.operation == "bootstrap"
    assert manager.status()["bootstrap"]["already_installed"] is False


def test_bootstrap_refusal_when_proot_is_present_is_not_an_error(tmp_path: Path) -> None:
    manager = _bootstrap_manager(tmp_path, proot=True)
    result = manager.start_bootstrap(background=False)
    assert result["started"] is False
    assert result["plan"]["already_installed"] is True


def test_stale_installing_state_is_reconciled_on_startup(tmp_path: Path) -> None:
    data = tmp_path / "data"
    base = data / "environment"
    base.mkdir(parents=True)
    (base / "install-state.json").write_text(
        json.dumps({"state": "INSTALLING", "distro": "debian", "operation": "distro"}),
        encoding="utf-8",
    )
    (base / "install.log").write_text("partial install output\n", encoding="utf-8")

    manager = _manager(data.parent)

    job = manager.job()
    assert job.state == "FAILED"
    assert job.finished_at is not None
    assert "متوقف شد" in (job.error or "")
    # The evidence from the interrupted attempt is preserved.
    assert (base / "install.log").read_text(encoding="utf-8") == "partial install output\n"


def test_previous_install_log_is_rotated_not_destroyed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.base_dir.mkdir(parents=True, exist_ok=True)
    manager.state_path.write_text(
        json.dumps({"state": "FAILED", "distro": "debian"}), encoding="utf-8"
    )
    manager.log_path.write_text("old failed run\n", encoding="utf-8")

    def runner(argv: list[str], log_path: Path) -> int:
        log_path.write_text("new run\n", encoding="utf-8")
        return 0

    manager._runner = runner
    manager.start_install("debian", background=False)

    assert (manager.base_dir / "install.log.1").read_text(encoding="utf-8") == "old failed run\n"
    assert manager.log_path.read_text(encoding="utf-8") == "new run\n"


def test_install_failure_is_classified_from_real_log(tmp_path: Path) -> None:
    def runner(argv: list[str], log_path: Path) -> int:
        log_path.write_text("tar: write error: No space left on device\n", encoding="utf-8")
        return 1

    manager = _manager(tmp_path, runner=runner)
    manager.start_install("debian", background=False)

    job = manager.job()
    assert job.state == "FAILED"
    assert "فضای ذخیره" in (job.error or "")
    assert "No space left" not in (job.error or "")


def test_install_timeout_is_recorded_without_leaving_a_child(tmp_path: Path) -> None:
    import os
    import sys

    from xgpt_os.device import environment as environment_module

    pid_file = tmp_path / "child.pid"

    manager = _manager(tmp_path)
    manager.base_dir.mkdir(parents=True, exist_ok=True)
    original = environment_module.INSTALL_TIMEOUT_SECONDS
    environment_module.INSTALL_TIMEOUT_SECONDS = 0.3
    try:
        with pytest.raises(TimeoutError):
            manager._default_runner(
                [
                    sys.executable,
                    "-c",
                    f"import os,time;open({str(pid_file)!r},'w').write(str(os.getpid()));time.sleep(30)",
                ],
                manager.log_path,
            )
    finally:
        environment_module.INSTALL_TIMEOUT_SECONDS = original

    pid = int(pid_file.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_exec_shell_mode_runs_inside_the_container(tmp_path: Path) -> None:
    import subprocess

    calls: list[list[str]] = []

    def exec_runner(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "3\n", "")

    manager = EnvironmentManager(
        tmp_path / "data",
        prefix=tmp_path / "com.termux" / "usr",
        home=tmp_path,
        which=lambda name: "/fake/bin/proot-distro" if name == "proot-distro" else None,
        exec_runner=exec_runner,
    )
    (manager.rootfs_dir() / "debian").mkdir(parents=True)

    result = manager.exec_in_distro(
        "debian", "printf 'a\\nb\\nc\\n' | wc -l", shell=True, timeout=20
    )

    assert calls == [
        [
            "/fake/bin/proot-distro",
            "login",
            "debian",
            "--",
            "sh",
            "-lc",
            "printf 'a\\nb\\nc\\n' | wc -l",
        ]
    ]
    assert result["shell"] is True
    assert result["argv"] == ["sh", "-lc", "printf 'a\\nb\\nc\\n' | wc -l"]
    assert result["stdout"] == "3\n"

    with pytest.raises(ValueError):
        manager.exec_in_distro("debian", ["echo", "hi"], shell=True)
