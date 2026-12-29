from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_PATH = REPOSITORY_ROOT / "Installer.py"


def _load_installer() -> ModuleType:
    module = ModuleType("xgpt_installer_app_test")
    module.__file__ = str(INSTALLER_PATH)
    source = INSTALLER_PATH.read_text(encoding="utf-8")
    exec(compile(source, str(INSTALLER_PATH), "exec"), module.__dict__)
    return module


def _fake_android_tree(root: Path, apk_bytes: bytes = b"PK\x03\x04fake-apk") -> Path:
    """Create a minimal android/ tree the installer will accept."""
    android = root / "android"
    (android / "app" / "build" / "outputs").mkdir(parents=True)
    (android / "build_apk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (android / "app" / "build" / "outputs" / "xgpt.apk").write_bytes(apk_bytes)
    return android


class _Result:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_install_app_without_source_returns_nonzero(tmp_path: Path) -> None:
    installer = _load_installer()
    monkey_root = tmp_path / "empty_repo"
    monkey_root.mkdir()
    installer.ROOT = monkey_root  # no android/ directory at all
    assert installer._install_standalone_app() == 1


def test_install_app_does_not_report_success_from_a_previous_install(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Regression: an existing install must never make a failed route pass.

    Reproduction (pre-fix): `pm install` failed with MANAGE_USERS, yet the
    function printed "Installed" because `pm path` still found the old app.
    """
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)

    # Build is a no-op; the APK file already exists.
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)

    # lastUpdateTime never moves: the pre-existing install stays untouched.
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")

    # Every pm route fails (MIUI MANAGE_USERS behaviour).
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *a, **k: _Result(returncode=255, stderr="SecurityException: MANAGE_USERS"),
    )
    # Keep the fast routes out of the way so the test never touches the device.
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    assert installer._install_standalone_app() == 1


def test_install_app_succeeds_only_when_the_install_stamp_moves(
    tmp_path: Path, monkeypatch: Any
) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)

    # First call = stamp before the routes; later calls = a genuinely new one.
    calls = {"n": 0}

    def _stamp() -> str:
        calls["n"] += 1
        return "" if calls["n"] == 1 else "2026-12-01 17:55:00"

    monkeypatch.setattr(installer, "_capsule_last_update", _stamp)

    def _run_ok(cmd: Any = None, **kwargs: Any) -> _Result:
        argv = list(cmd or [])
        if argv[:2] == ["pm", "path"]:
            return _Result(0, stdout="package:/data/app/com.xgpt.os/base.apk\n")
        if argv[:2] == ["pm", "install"]:
            return _Result(0, stdout="Success\n")
        return _Result(0, stdout="")

    monkeypatch.setattr(installer.subprocess, "run", _run_ok)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    assert installer._install_standalone_app() == 0


def test_install_app_build_failure_returns_nonzero(tmp_path: Path, monkeypatch: Any) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("build exploded")

    monkeypatch.setattr(installer, "_run", _boom)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    assert installer._install_standalone_app() == 1


def test_route_succeeded_never_accepts_failure_output() -> None:
    installer = _load_installer()
    assert not installer._route_succeeded("", "2026-12-01 10:00:00")
    assert not installer._route_succeeded(None, "2026-12-01 10:00:00")
    assert not installer._route_succeeded(
        "Failure [INSTALL_FAILED_INVALID_APK]", "2026-12-01 10:00:00"
    )


def test_route_succeeded_trusts_pm_success_over_binder_hiccups(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A transient `pm path` failure must not turn a real install into failure.

    Reproduction (MIUI/HyperOS): Route 2 printed `Success`, but `pm path` from
    the Termux uid transiently failed with `Failed transaction (2147483646)`.
    The old function then opened Route 3, whose system-installer dialog showed
    "There was a problem parsing the package" although the app was installed.
    """
    installer = _load_installer()
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: False)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")
    assert installer._route_succeeded("Success\n", "2026-12-01 10:00:00")
    assert installer._route_succeeded("Success\n", "")

    # A readable, unchanged stamp is advisory only — some devices do not move
    # lastUpdateTime when reinstalling the same version, but pm still committed.
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 11:00:00")
    assert installer._route_succeeded("Success\n", "2026-12-01 10:00:00")


def test_route_succeeded_degrades_gracefully_when_stamp_unreadable(
    monkeypatch: Any,
) -> None:
    """No DUMP permission (Termux uid) must not block a genuine install.

    `pm install` prints `Success` only after the session commits, and stdout
    is captured per-call, so route-scoped Success + a resolvable package is
    already a fresh-install witness; the stamp is defence in depth on top of
    it, not a precondition.
    """
    installer = _load_installer()
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: True)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "")
    # before and after both unreadable -> pm Success + pm path is the witness
    assert installer._route_succeeded("Success\n", "")
    # before readable, after unreadable (DUMP lost mid-run) -> still accepted:
    # the Success line itself is route-scoped and cannot come from an old run
    assert installer._route_succeeded("Success\n", "2026-12-01 10:00:00")
    # An unresolvable `pm path` is no longer a veto: the route-scoped Success
    # line is authoritative even when the binder call transiently fails.
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: False)
    assert installer._route_succeeded("Success\n", "")
    assert not installer._route_succeeded("Failure [INSTALL_FAILED_INVALID_APK]", "")


def test_successful_route_never_opens_system_installer_dialog(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Regression: a real `Success` must stop the flow before Route 3.

    Route 3 opens Android's installer; on this device it produced the
    misleading "There was a problem parsing the package" prompt even though
    Shizuku had already installed the capsule.
    """
    installer = _load_installer()
    installer.ROOT = tmp_path
    (tmp_path / "android" / "app" / "src" / "main").mkdir(parents=True)
    (tmp_path / "android" / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        '<manifest package="com.xgpt.os" android:versionCode="100" '
        'android:versionName="1.0.0"/>',
        encoding="utf-8",
    )
    _fake_android_tree(tmp_path)
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")
    monkeypatch.setattr(
        installer, "_capsule_version_code", lambda: 100
    )

    calls: list[str] = []

    def fake_run(argv: Any = None, **kwargs: Any) -> _Result:
        cmd = [str(part) for part in (argv or [])]
        calls.append(" ".join(cmd))
        if cmd[:2] == ["pm", "install"]:
            # Some devices print `Success` on stderr, not stdout.
            return _Result(0, stderr="Success\n")
        if cmd[:2] == ["pm", "path"]:
            # Transient MIUI binder failure from the Termux uid.
            return _Result(1, stderr="Failure calling service package: Failed transaction (2147483646)")
        return _Result(0, stdout="")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    opened: list[Any] = []
    monkeypatch.setattr(installer.subprocess, "Popen", lambda *a, **k: opened.append(a))

    assert installer._install_standalone_app() == 0
    assert not opened, "system installer must not be opened after a real pm Success"
    assert any("pm install" in call for call in calls)


def test_capsule_version_code_uses_shizuku_fallback(monkeypatch: Any) -> None:
    installer = _load_installer()

    def fail(*args: Any, **kwargs: Any) -> _Result:
        return _Result(1, stderr="Permission Denial")

    def succeed(*args: Any, **kwargs: Any) -> _Result:
        return _Result(0, stdout="package:com.xgpt.os versionCode:100\n")

    monkeypatch.setattr(installer.shutil, "which", lambda name: "/fake/rish" if name == "rish" else None)
    monkeypatch.setattr(installer.subprocess, "run", lambda argv=None, **k: fail() if argv and argv[0] == "pm" else succeed())
    assert installer._capsule_version_code() == 100


def test_capsule_source_version_reads_manifest(tmp_path: Path, monkeypatch: Any) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    manifest = tmp_path / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('<manifest android:versionCode="100"/>', encoding="utf-8")
    assert installer._capsule_source_version_code() == 100


def test_install_error_diagnosis_is_typed() -> None:
    installer = _load_installer()
    cases = {
        "Failure calling service package: Failed transaction (2147483646)": "BINDER_RESTRICTION",
        "java.lang.SecurityException: Permission Denial": "PERMISSION",
        "Failure [INSTALL_FAILED_ALREADY_EXISTS]": "ALREADY_EXISTS",
        "Failure [INSTALL_FAILED_SIGNATURE_MISMATCH]": "SIGNATURE_MISMATCH",
        "Failure [INSTALL_FAILED_VERSION_DOWNGRADE]": "VERSION_DOWNGRADE",
        "Failure [INSTALL_FAILED_INVALID_APK]: Parse error": "PARSE_ERROR",
    }
    for output, expected in cases.items():
        assert expected in installer._diagnose_install_error(output)


def test_apk_self_repair_rebuilds_once_on_integrity_failure(
    tmp_path: Path, monkeypatch: Any
) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)
    (tmp_path / "android" / "verify_apk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    checks = {"n": 0}

    def fake_verify(apk: Any) -> bool:
        checks["n"] += 1
        return checks["n"] > 1

    builds: list[Any] = []
    monkeypatch.setattr(installer, "_verify_apk_ok", fake_verify)
    monkeypatch.setattr(installer, "_run", lambda *a, **k: builds.append(a))
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "")
    monkeypatch.setattr(
        installer,
        "_capsule_version_code",
        lambda: 100,
    )
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda argv=None, **k: _Result(0, stdout="Success\n") if argv and "install" in argv else _Result(0, stdout=""),
    )
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)

    assert installer._install_standalone_app() == 0
    assert len(builds) == 2, "one rebuild after the failed integrity check"


def test_shizuku_route_uses_shared_apk_not_a_base64_argv(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A 26 MB payload cannot travel in argv (E2BIG); share one readable copy."""
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)
    shared_root = tmp_path / "sdcard"
    monkeypatch.setenv("EXTERNAL_STORAGE", str(shared_root))
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)
    monkeypatch.setattr(installer, "_verify_apk_ok", lambda _apk: True)
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: "2026-12-01 10:00:00")
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: True)
    monkeypatch.setattr(installer, "_capsule_version_code", lambda: 100)
    monkeypatch.setattr(
        installer.shutil,
        "which",
        lambda name: "/bin/rish" if name == "rish" else None,
    )

    rish_calls: list[str] = []

    def fake_run(argv: Any = None, **kwargs: Any) -> _Result:
        cmd = [str(part) for part in (argv or [])]
        if cmd[:2] == ["pm", "install"]:
            return _Result(
                1,
                stderr="SecurityException: You either need MANAGE_USERS or CREATE_USERS",
            )
        if cmd and cmd[0] == "/bin/rish":
            script = cmd[-1]
            rish_calls.append(script)
            assert "base64" not in script
            assert str(shared_root / "Download" / "xgpt-os.apk") in script
            return _Result(0, stdout="Success\n")
        return _Result(0, stdout="")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)

    assert installer._install_standalone_app() == 0
    assert rish_calls, "Shizuku route must run after the binder restriction"
    shared = shared_root / "Download" / "xgpt-os.apk"
    assert shared.is_file()
    assert shared.read_bytes() == (tmp_path / "android/app/build/outputs/xgpt.apk").read_bytes()


def test_silent_shizuku_install_is_witnessed_by_moved_stamp(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """rish may print nothing; the package manager stamp is the real witness."""
    installer = _load_installer()
    installer.ROOT = tmp_path
    _fake_android_tree(tmp_path)
    monkeypatch.setenv("EXTERNAL_STORAGE", str(tmp_path / "sdcard"))
    monkeypatch.setattr(installer, "_run", lambda *a, **k: None)
    monkeypatch.setattr(installer, "_verify_apk_ok", lambda _apk: True)
    monkeypatch.setattr(installer, "_capsule_apk_installed", lambda: True)
    monkeypatch.setattr(installer, "_capsule_version_code", lambda: 100)
    stamps = iter(["2026-12-01 10:00:00", "2026-12-05 10:47:03"])
    monkeypatch.setattr(installer, "_capsule_last_update", lambda: next(stamps, "2026-12-05 10:47:03"))
    monkeypatch.setattr(
        installer.shutil,
        "which",
        lambda name: "/bin/rish" if name == "rish" else None,
    )

    def fake_run(argv: Any = None, **kwargs: Any) -> _Result:
        cmd = [str(part) for part in (argv or [])]
        if cmd[:2] == ["pm", "install"]:
            return _Result(1, stderr="SecurityException: MANAGE_USERS")
        if cmd and cmd[0] == "/bin/rish":
            return _Result(0, stdout="")
        return _Result(1, stdout="")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    opened: list[Any] = []
    monkeypatch.setattr(installer.subprocess, "Popen", lambda *a, **k: opened.append(a))

    assert installer._install_standalone_app() == 0
    assert not opened, "a witnessed silent install must not open the system installer"


def test_the_install_path_requires_the_shipped_engine(tmp_path: Path, monkeypatch: Any) -> None:
    """A shell-only APK would install "fine" and start nothing.

    Observed class: the CI proof artifact of run 49168754411 has no
    assets/runtime.zip, yet verify_apk.sh printed APK VERIFY OK before the gate
    existed. The product install path must ask for the strict gate.
    """
    installer = _load_installer()
    installer.ROOT = tmp_path
    android = _fake_android_tree(tmp_path)
    (android / "verify_apk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    seen: list[list[str]] = []

    def fake_run(argv: Any = None, **kwargs: Any) -> Any:
        seen.append(list(argv))
        return _Result(0)

    monkeypatch.delenv("XGPT_ALLOW_SHELL_ONLY_APK", raising=False)
    monkeypatch.setattr(installer.subprocess, "run", fake_run)

    assert installer._verify_apk_ok(tmp_path / "android" / "app" / "build" / "outputs" / "xgpt.apk")
    assert seen and seen[-1][:3] == ["bash", str(android / "verify_apk.sh"), "--require-runtime"]


def test_a_deliberate_proof_install_can_skip_the_engine_gate(
    tmp_path: Path, monkeypatch: Any
) -> None:
    installer = _load_installer()
    installer.ROOT = tmp_path
    android = _fake_android_tree(tmp_path)
    (android / "verify_apk.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    seen: list[list[str]] = []

    def fake_run(argv: Any = None, **kwargs: Any) -> Any:
        seen.append(list(argv))
        return _Result(0)

    monkeypatch.setenv("XGPT_ALLOW_SHELL_ONLY_APK", "1")
    monkeypatch.setattr(installer.subprocess, "run", fake_run)

    assert installer._verify_apk_ok(tmp_path / "android" / "app" / "build" / "outputs" / "xgpt.apk")
    assert "--require-runtime" not in seen[-1]
