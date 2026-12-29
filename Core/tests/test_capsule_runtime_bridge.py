"""Source-level guards for the capsule's runtime connection bridges.

These tests do not simulate an Android device. They assert that the reviewed,
constant-command bridges and the honest runtime detection stay compiled into
the capsule, so a future edit cannot silently downgrade it to a read-only
offline card or widen it into a general shell bridge.
"""

from __future__ import annotations

import tarfile
from pathlib import Path
from types import ModuleType

from xgpt_os.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ANDROID = REPO_ROOT / "android" / "app" / "src" / "main"
MANIFEST = ANDROID / "AndroidManifest.xml"
ACTIVITY = ANDROID / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
OFFLINE = ANDROID / "assets" / "offline.html"
VERIFY = REPO_ROOT / "android" / "verify_apk.sh"


def test_manifest_declares_the_termux_run_permission() -> None:
    manifest = MANIFEST.read_text(encoding="utf-8")
    assert 'com.termux.permission.RUN_COMMAND' in manifest
    # Android 11+ package visibility is required to see the apps we connect to.
    assert '<queries>' in manifest
    assert 'moe.shizuku.privileged.api' in manifest
    assert 'com.termux' in manifest


def test_activity_probes_real_health_and_never_shows_a_cached_dashboard() -> None:
    source = ACTIVITY.read_text(encoding="utf-8")
    assert 'return runtimeHome() + "/api/v1/health";' in source
    assert "setCacheMode(WebSettings.LOAD_NO_CACHE)" in source
    assert "private void loadRuntimeOrOffline()" in source
    assert "loadRuntimeOrOffline();" in source  # onResume re-probe
    assert "connection.getResponseCode() == 200" in source


def test_termux_strategy_uses_only_a_constant_reviewed_command() -> None:
    source = ACTIVITY.read_text(encoding="utf-8")
    assert 'private static final String START_SCRIPT' in source
    assert "sv up xgpt" in source
    assert "Xgpt dashboard --daemon --no-browser" in source
    assert 'new String[]{"-lc", script}' in source
    assert 'requestTermuxStart(START_SCRIPT)' in source
    assert '"com.termux.RUN_COMMAND_BACKGROUND", true' in source
    assert '"Xgpt start"' not in source


def test_linux_setup_bridge_is_fixed_zero_argument_and_uses_termux_uid() -> None:
    source = ACTIVITY.read_text(encoding="utf-8")
    assert 'private static final String PROVISION_SCRIPT' in source
    assert "pkg install -y proot-distro" in source
    assert "proot-distro install debian" in source
    assert "xgpt-linux-setup.log" in source
    assert "xgpt-project.tar.gz" in source
    assert "public String provision()" in source
    assert "requestTermuxProvision()" in source
    assert '"com.termux.RUN_COMMAND"' in source
    assert "pendingProvision = true;" in source
    # The page cannot pass a command, path, distro or key through this bridge.
    assert "public String provision(String" not in source
    assert "provision(command" not in source
    assert "Runtime.getRuntime().exec" not in source


def test_permission_is_asked_only_when_a_start_is_requested() -> None:
    source = ACTIVITY.read_text(encoding="utf-8")
    assert "onRequestPermissionsResult" in source
    assert "pendingStart = true;" in source
    assert "requestPermissions(" in source
    # No unconditional permission request during onCreate.
    before_client = source.split("web.setWebViewClient", 1)[0]
    assert "requestPermissions(" not in before_client


def test_advanced_shizuku_bridge_is_optional_and_fail_closed() -> None:
    source = ACTIVITY.read_text(encoding="utf-8")
    # The capsule cannot read Termux's private prefix; the advanced path is a
    # constant rish script sent through the same approved RUN_COMMAND bridge.
    assert 'private static final String ADVANCED_SCRIPT' in source
    assert 'export RISH_APPLICATION_ID=com.termux; rish -c \'' in source
    # ADB-mode rish (uid 2000) cannot traverse Termux's 0700 prefix. The same
    # reviewed script is then executed by Termux's own shell, so the advanced
    # selection never leaves the runtime down and never widens the bridge.
    assert "\"' || \" + START_SCRIPT" in source
    assert '"available".equals(shizukuState)' in source
    assert 'connectionState = "DENIED"' in source
    assert "grantShizuku" in source
    assert "requestTermuxStart(ADVANCED_SCRIPT)" in source
    # No Shizuku permission dialog or shell process is started at launch.
    refresh_body = source.split("private void refreshShizukuStatus()", 1)[1]
    refresh_body = refresh_body.split("private boolean packageInstalled", 1)[0]
    assert "ProcessBuilder" not in refresh_body
    assert "runRish(" not in source
    # One precondition is shared by both entry points; the permission callback
    # can no longer launch the advanced script without re-checking it.
    assert "private boolean canAttemptAdvanced()" in source
    assert source.count("canAttemptAdvanced()") >= 3
    assert 'Shizuku is not installed (' not in source
    assert 'public String shizukuSnapshot()' in source
    assert "shizukuCheckedAt = System.currentTimeMillis()" in source
    assert "advancedAttemptedAt = System.currentTimeMillis()" in source
    # The page cannot inject a command into either bridge.
    assert 'public String start()' in source
    assert 'new String[]{"-lc", script}' in source


def test_offline_card_exposes_both_strategies_without_a_shell_input() -> None:
    page = OFFLINE.read_text(encoding="utf-8")
    assert 'id="start"' in page
    assert 'id="advanced"' in page
    assert 'id="grant"' in page
    assert 'bridge.start()' in page
    assert 'bridge.setAdvanced(' in page
    assert 'bridge.state()' in page
    assert 'Xgpt dashboard --daemon --no-browser' in page
    assert ">Xgpt start<" not in page
    assert "<input" in page and "type=\"text\"" not in page
    # v2 live status surface: coloured chips, honest timestamps, reduced
    # motion, and an explicit ADB-prefix remediation hint.
    assert 'id="chipRuntime"' in page and 'id="chipShizuku"' in page
    assert 'id="chipMode"' in page and 'id="chipTime"' in page
    assert "bridge.shizukuSnapshot()" in page
    assert "aria-live=\"polite\"" in page
    assert "prefers-reduced-motion" in page
    assert "ADB_HINT" in page
    assert "/data/data/com.termux" in page
    assert "dotEl.className" in page


def test_offline_card_adapts_to_live_state_and_disables_advanced_without_shizuku() -> None:
    page = OFFLINE.read_text(encoding="utf-8")
    # While the runtime is LIVE the card must not keep offering the
    # Termux start/copy controls, and the heading must change.
    assert 'heading.textContent = live' in page
    assert "رانتایم XGPT متصل" in page
    assert 'startBtn.style.display = live ? "none" : ""' in page
    # The advanced toggle needs Shizuku; disable it when Shizuku is absent.
    assert "advancedEl.disabled = (shizuku !== \"available\" && !EMBEDDED);" in page
    assert "advancedEl.disabled = (parts[0] !== \"available\" && !EMBEDDED);" in page
    # state parsing must not collapse a null state into "null".
    assert "if (raw === null || raw === undefined) {" in page


def test_backgrounding_or_destroying_the_capsule_never_stops_the_runtime() -> None:
    """Switching to Chrome (or destroying the Activity) must keep the server.

    The original defect: onStop/onDestroy called runtimeInstaller.stop(), so
    the dashboard died the moment the owner left the app. The runtime is owned
    by RuntimeInstaller for the life of the process; only unhealthy orphans
    are ever cleaned up, proven through /proc ownership first.
    """
    source = ACTIVITY.read_text(encoding="utf-8")
    # Strip line comments so prose mentioning the old behaviour cannot satisfy
    # (or defeat) the assertion.
    stripped = "\n".join(
        line.split("//", 1)[0] for line in source.splitlines()
    )
    for method in ("protected void onStop()", "protected void onDestroy()"):
        assert method in stripped
        body = stripped.split(method, 1)[1]
        body = body.split("\n    }", 1)[0]
        assert "runtimeInstaller.stop()" not in body
        assert "installer.stop()" not in body
    # The failure of the old design is documented, not repeated.
    assert "must never stop it" in source
    # Bounded recovery on return only from a real STOPPED state.
    onStart = stripped.split("protected void onStart()", 1)[1]
    onStart = onStart.split("\n    }", 1)[0]
    assert '"STOPPED".equals(connectionState)' in onStart
    assert "loadRuntimeOrOffline();" in onStart
    # A probe racing an in-flight start must not paint it dead, and a runtime
    # that died while away gets exactly one bounded recovery attempt.
    resume = stripped.split("protected void onResume()", 1)[1]
    resume = resume.split("protected void onPause()", 1)[0]
    assert '"CHECKING".equals(state)' in resume
    assert '"PROVISIONING".equals(state)' in resume
    assert "loadRuntimeOrOffline();" in resume
    # Android 12+ phantom-process killer: a foreground service keeps the
    # forked child important while the app is cached (owner in Chrome). The
    # Activity no longer owns that service: the Application-scoped
    # RuntimeController starts and stops it around the single runtime child.
    assert "runtimeController.start(" in stripped
    assert "RuntimeController.get(this)" in stripped
    controller = (
        ANDROID / "java" / "com" / "xgpt" / "os" / "RuntimeController.java"
    ).read_text(encoding="utf-8")
    assert "startRuntimeService();" in controller
    assert "stopRuntimeService();" in controller
    assert "startForegroundService(service)" in controller
    manifest = MANIFEST.read_text(encoding="utf-8")
    assert 'android.permission.FOREGROUND_SERVICE' in manifest
    assert '.XgptRuntimeService' in manifest
    assert 'android:name=".XgptApplication"' in manifest


def test_linux_setup_detects_proot_distro_on_stderr() -> None:
    """`proot-distro list` prints to stderr; discarding it hides an existing
    distro and triggers a bogus reinstall ("container already exists")."""
    source = ACTIVITY.read_text(encoding="utf-8")
    assert "proot-distro list 2>&1" in source
    assert "proot-distro list 2>/dev/null" not in source


def test_linux_setup_runs_in_an_independent_proot_container() -> None:
    """Termux only bootstraps its prerequisite and the allowlisted distro.

    The project install itself must run inside that independent proot-distro
    debian container (root within the container), with a sanitised PATH, and
    never into the Termux home. The snapshot is the runtime's own extracted
    copy: the shipped APK has no top-level assets/project.tar.gz, so
    getAssets().open("project.tar.gz") cannot be the source.
    """
    source = ACTIVITY.read_text(encoding="utf-8")
    assert "proot-distro login debian -- bash -s" in source
    assert ("export PATH=/usr/local/sbin:/usr/local/bin"
            ":/usr/sbin:/usr/bin:/sbin:/bin") in source
    assert "/root/XGPT" in source
    assert '"$HOME/XGPT"' not in source
    assert "Installer.py --install --yes --skip-frontend" in source
    assert "Installer.py --check" in source
    assert 'getAssets().open("project.tar.gz")' not in source
    installer = (ANDROID / "java" / "com" / "xgpt" / "os"
                 / "RuntimeInstaller.java").read_text(encoding="utf-8")
    assert "openProjectSnapshot" in installer
    assert '"app/project.tar.gz"' in installer


def test_linux_setup_returns_its_result_into_the_app() -> None:
    """The capsule holds no storage permission, so the documented
    RUN_COMMAND result channel is how the real transcript reaches the app:
    a mutable one-shot PendingIntent per execution, serialised by a receiver
    the WebView bridge can read. No page argument can reach either recipe."""
    source = ACTIVITY.read_text(encoding="utf-8")
    assert '"com.termux.RUN_COMMAND_PENDING_INTENT"' in source
    assert "setupResultIntent(" in source
    assert "PendingIntent.FLAG_MUTABLE" in source
    assert "public String setupStatus()" in source
    assert "public String refreshSetupStatus()" in source
    assert "private static final String STATUS_SCRIPT" in source
    assert "baseRunCommandIntent(PROVISION_SCRIPT)" in source
    assert "baseRunCommandIntent(STATUS_SCRIPT)" in source
    assert "baseRunCommandIntent(script)" in source
    receiver = (ANDROID / "java" / "com" / "xgpt" / "os"
                / "SetupResultReceiver.java").read_text(encoding="utf-8")
    assert 'getBundleExtra("result")' in receiver
    assert '"stdout"' in receiver and '"exitCode"' in receiver
    assert '"setup_log"' in receiver
    manifest = MANIFEST.read_text(encoding="utf-8")
    assert '.SetupResultReceiver' in manifest
    assert 'android:name=".SetupResultReceiver"' in manifest


def test_project_snapshot_ships_the_prebuilt_dashboard() -> None:
    """The container install reuses the measured dashboard build instead of
    re-running npm inside the container, so a fresh setup stays fast and
    does not depend on the npm registry."""
    script = (REPO_ROOT / "android" / "bundle_runtime.sh").read_text(encoding="utf-8")
    assert "--exclude='Core/frontend/dist'" not in script
    assert 'cp -a "$CORE/frontend/dist/."' in script


def test_apk_verifier_gates_the_compiled_artifact() -> None:
    script = VERIFY.read_text(encoding="utf-8")
    assert "com.termux.permission.RUN_COMMAND" in script
    assert "bridge.start()" in script
    assert "bridge.setAdvanced(" in script
    assert "RISH_APPLICATION_ID" in script
    assert "no stale Xgpt start" in script
    assert "live status chips" in script


def test_android_settings_bridge_opens_only_fixed_targets() -> None:
    manifest = MANIFEST.read_text(encoding="utf-8")
    source = ACTIVITY.read_text(encoding="utf-8")
    # Package visibility is needed to resolve the Termux:API app screen.
    assert '<package android:name="com.termux.api" />' in manifest

    # The page may name a target, never an intent, package or URI.
    assert "public String openSettings(String target)" in source
    assert "private static boolean knownSettingsTarget(String target)" in source
    for target in (
        '"accessibility"',
        '"app"',
        '"termux"',
        '"termux_api"',
        '"storage"',
        '"battery"',
        '"notifications"',
        '"shizuku"',
        '"files"',
    ):
        assert target in source
    assert "return \"unknown\";" in source
    assert "Settings.ACTION_ACCESSIBILITY_SETTINGS" in source
    assert "Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS" in source
    assert "Settings.ACTION_APP_NOTIFICATION_SETTINGS" in source
    assert 'Uri.parse("package:" + TERMUX_API_PACKAGE)' in source
    # No generic intent/URI/package pass-through from the WebView bridge.
    assert "Intent.parseUri(" not in source
    assert "getIntent(" not in source


def test_apk_ships_a_private_python_runtime_not_a_termux_shortcut() -> None:
    installer = ANDROID / "java" / "com" / "xgpt" / "os" / "RuntimeInstaller.java"
    source = installer.read_text(encoding="utf-8")
    # Extraction, private data, relocated interpreter and the canonical app.
    assert 'ZIP_ASSET = "runtime.zip"' in source
    assert 'new File(context.getFilesDir(), "runtime")' in source
    assert '"PYTHONHOME"' in source and '"PYTHONPATH"' in source
    assert '"LD_LIBRARY_PATH"' in source
    assert '"STANDALONE_PORT"' in source
    assert '"XGPT_CAPSULE", "1"' in source
    assert '"XGPT_ENABLE_SHELL_EXEC"' in source
    assert "standalone.py" in source
    # Lifecycle is bounded: no forced API newer than minSdk 24 and no loop.
    assert "destroyForcibly" not in source
    assert "interface Progress" in source
    assert "ensureStarted(Progress" in source
    assert "waitHealthy" in source
    # Stale cleanup proves ownership through /proc before killing anything.
    assert 'root.getAbsolutePath() + "/app/standalone.py"' in source
    assert 'new File("/proc/" + pid + "/status")' in source
    assert "android.os.Process.myUid()" in source
    # targetSdk >= 29 cannot execve from app data; nativeLibraryDir is the
    # sanctioned executable location.
    assert "nativeLibraryDir" in source
    assert "libxgptpython.so" in source
    assert "/system/bin/linker64" in source
    manifest = (ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'android:extractNativeLibs="true"' in manifest

    activity = ACTIVITY.read_text(encoding="utf-8")
    assert "RuntimeController.get(this)" in activity
    # One Application-scoped owner constructs the only RuntimeInstaller.
    controller = (
        ANDROID / "java" / "com" / "xgpt" / "os" / "RuntimeController.java"
    ).read_text(encoding="utf-8")
    assert "new RuntimeInstaller(this.context)" in controller
    assert "static RuntimeController get(Context context)" in controller
    assert "installer.bundled()" in activity
    # The runtime lives with the process: no lifecycle callback may stop it.
    assert "runtimeInstaller.stop();" not in activity
    assert "takeHandoffToken()" in activity
    assert "#handoff=" in activity
    assert "RUNTIME_HOME" not in activity
    assert "private volatile int runtimePort" in activity
    # Android 12+ kills forked children of cached apps as phantom processes;
    # a foreground service holds importance so backgrounding (Chrome) is safe.
    assert "XgptRuntimeService" in activity
    service = (ANDROID / "java" / "com" / "xgpt" / "os"
               / "XgptRuntimeService.java")
    assert service.is_file()
    service_source = service.read_text(encoding="utf-8")
    assert "startForeground(" in service_source
    manifest = (ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'android.permission.FOREGROUND_SERVICE' in manifest
    assert '.XgptRuntimeService' in manifest


def test_runtime_bundle_builder_packages_the_real_app() -> None:
    script = (REPO_ROOT / "android" / "bundle_runtime.sh").read_text(encoding="utf-8")
    assert "standalone.py" in script
    assert '"$CORE/xgpt_os"' in script
    assert '"$CORE/frontend/dist/."' in script
    assert "readelf" in script
    assert "issue_handoff_token" in script
    # Health must report the port the server actually bound, not Settings' default.
    assert "replace(Settings.from_env(), port=port)" in script
    assert "runtime.zip" in script
    assert "project.tar.gz" in script
    assert "--exclude='Core/node_modules'" in script
    assert "--exclude='Core/.env'" in script
    build = (REPO_ROOT / "android" / "build_apk.sh").read_text(encoding="utf-8")
    assert "-0 zip" in build
    assert '"$HERE/bundle_runtime.sh"' in build
    assert "newer \"$RUNTIME_ZIP\"" in build
    assert "lib/arm64-v8a/libxgptpython.so" in build
    ignore = (REPO_ROOT / "android" / ".gitignore").read_text(encoding="utf-8")
    assert "runtime.zip" in ignore and "runtime.version" in ignore

    version = ANDROID / "assets" / "runtime.version"
    archive = ANDROID / "assets" / "runtime.zip"
    if not archive.is_file():
        return  # a clean source checkout does not carry the measured bundle
    assert version.is_file()
    import zipfile

    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
    for required in (
        "bin/python3",
        "app/standalone.py",
        "app/xgpt_os/app.py",
        "app/frontend/dist/index.html",
        "app/project.tar.gz",
        "lib/python3.14/site-packages/fastapi/__init__.py",
    ):
        assert required in names
    assert not any(name.startswith("/") or ".." in name.split("/") for name in names)


def _load_standalone(tmp_path: Path) -> ModuleType:
    script = (REPO_ROOT / "android" / "bundle_runtime.sh").read_text(encoding="utf-8")
    marker = 'cat > "$RT/app/standalone.py" <<\'PY\''
    start = script.index(marker)
    start = script.index("\n", start) + 1
    end = script.index("\nPY\n", start)
    target = tmp_path / "app" / "standalone.py"
    target.parent.mkdir(parents=True)
    target.write_text(script[start:end], encoding="utf-8")
    import os

    module = ModuleType("xgpt_standalone_test")
    module.__file__ = str(target)
    saved_capsule_env = os.environ.get("XGPT_CAPSULE")
    try:
        exec(compile(script[start:end], str(target), "exec"), module.__dict__)
    finally:
        # standalone.py seeds XGPT_CAPSULE=1 (correctly, for the capsule);
        # this test must not leak that flag into other tests.
        if saved_capsule_env is None:
            os.environ.pop("XGPT_CAPSULE", None)
        else:
            os.environ["XGPT_CAPSULE"] = saved_capsule_env
    return module


def test_standalone_seeds_the_terminal_workspace_once(tmp_path: Path) -> None:
    module = _load_standalone(tmp_path)
    source = tmp_path / "snapshot" / "Core"
    source.mkdir(parents=True)
    (source / "README.md").write_text("reviewed snapshot", encoding="utf-8")
    snapshot = tmp_path / "app" / "project.tar.gz"
    with tarfile.open(snapshot, "w:gz") as archive:
        archive.add(source, arcname="Core")

    settings = Settings(environment="test", data_dir=tmp_path / "state")
    module.ensure_workspace(settings)
    workspace = settings.shell_workspace
    readme = workspace / "Core" / "README.md"
    assert readme.read_text(encoding="utf-8") == "reviewed snapshot"

    # A second launch must never overwrite the owner's edits.
    readme.write_text("my edits", encoding="utf-8")
    module.ensure_workspace(settings)
    assert readme.read_text(encoding="utf-8") == "my edits"
    assert not (workspace.parent / f"{workspace.name}.extracting").exists()
