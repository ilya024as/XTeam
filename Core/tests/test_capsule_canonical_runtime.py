"""Source-level guards for the capsule's "one runtime" rule.

The capsule is a *view* on the owner's canonical dashboard at
`127.0.0.1:41813`. It is not allowed to become a second backend: when a
canonical runtime is already healthy, the capsule must adopt it and stop any
child it started, instead of launching its own bundled copy on 41814/41815
(which is what made every dashboard release invisible on the phone, with the
WebView rendering an old bundled shell while the repo built a newer one).

Android framework tests cannot run on this device (no Gradle/`android.jar` at
test time), so these are source-level assertions in the same style as
`test_capsule_runtime_bridge.py`. They are honest about that: the APK pipeline
(`build_apk.sh` → `verify_apk.sh`) is what proves the APK itself.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ANDROID = REPO_ROOT / "android"
INSTALLER = ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "RuntimeInstaller.java"
BUILD = ANDROID / "build_apk.sh"


def _installer() -> str:
    return INSTALLER.read_text(encoding="utf-8")


def test_canonical_port_is_a_single_named_constant() -> None:
    source = _installer()
    assert "private static final int CANONICAL_PORT = 41813;" in source


def test_canonical_runtime_is_adopted_before_a_bundled_child_is_started() -> None:
    source = _installer()
    ensure = source[source.index("int ensureStarted(Progress progress)") :]
    ensure = ensure[: ensure.index("private boolean adoptCanonical")]
    adopt = ensure.index("if (allowCanonical && adoptCanonical(progress))")
    loop = ensure.index("for (int candidate : FALLBACK_PORTS)")
    assert adopt < loop, "a bundled runtime would start before the canonical one is considered"
    # The default entry point must keep adopting the owner's runtime; only the
    # explicit app-owned mode may pass allowCanonical=false.
    assert "return ensureStarted(progress, true);" in source


def test_the_capsule_never_claims_the_canonical_address() -> None:
    # Live defect: `sv restart xgpt` opened a window; the capsule started its
    # bundled runtime on 41813, and the real service then failed to bind
    # ("address already in use"). The owner saw the bundled dashboard with an
    # empty database. A fallback child must never own 41813.
    source = _installer()
    assert "private static final int[] FALLBACK_PORTS = {41814, 41815};" in source
    assert "int[] PORTS = {41813" not in source
    assert "for (int candidate : FALLBACK_PORTS)" in source


def test_a_restarting_canonical_runtime_is_waited_for() -> None:
    # Two seconds of downtime is not an absent runtime. A bounded wait keeps a
    # routine restart from demoting the owner to a fallback child.
    source = _installer()
    ensure = source[source.index("int ensureStarted(Progress progress)") :]
    ensure = ensure[: ensure.index("private boolean adoptCanonical")]
    assert "if (allowCanonical && awaitCanonical(progress))" in ensure
    assert ensure.index("awaitCanonical") < ensure.index("provision(progress)")
    wait = source[source.index("private boolean awaitCanonical(Progress progress)") :]
    wait = wait[: wait.index("private boolean adoptCanonical(Progress progress)")]
    assert "for (int attempt = 0; attempt < 10; attempt++)" in wait
    assert "canonicalHealthy(CANONICAL_PORT)" in wait


def test_a_fallback_child_hands_the_address_back() -> None:
    source = _installer()
    assert "int yieldToCanonical()" in source
    yield_method = source[source.index("int yieldToCanonical()") :]
    yield_method = yield_method[: yield_method.index("private boolean awaitCanonical")]
    assert "stop();" in yield_method, "the fallback child must end before switching"
    assert "port = CANONICAL_PORT;" in yield_method

    activity = (
        ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    assert "installer.yieldToCanonical()" in activity
    assert "scheduleCanonicalWatch();" in activity
    # The watch must stop when the app leaves the foreground.
    pause = activity[activity.index("protected void onPause()") :]
    pause = pause[: pause.index("protected void onStart()")] if "protected void onStart()" in pause else pause[:600]
    assert "removeCallbacks(canonicalWatch)" in pause


def test_identity_is_checked_not_just_http_200() -> None:
    # A 200 from some other local server must never be rendered as XGPT.
    source = _installer()
    healthy = source[source.index("private static boolean canonicalHealthy(int candidate)") :]
    healthy = healthy[: healthy.index("private boolean reuseCurrentRuntime()")]
    assert '"/api/v1/health"' in healthy
    assert 'contains("\\"service\\":\\"xgpt-os\\"")' in healthy
    assert 'contains("\\"status\\":\\"ok\\"")' in healthy
    assert "getResponseCode() != 200" in healthy


def test_adopting_ends_the_capsule_own_child() -> None:
    source = _installer()
    adopt = source[source.index("private boolean adoptCanonical(Progress progress)") :]
    adopt = adopt[: adopt.index("private static boolean canonicalHealthy")]
    assert "stop();" in adopt, "two backends must never run at once"
    assert "deleteQuietly(pidFile)" in adopt, "the owner's process is not ours to signal"
    assert "port = CANONICAL_PORT;" in adopt


def test_installer_can_reuse_its_own_child_reports_the_saved_port() -> None:
    # Regression guard for a real class of bug: the saved port was read from a
    # variable that did not exist, so reuse could never succeed.
    source = _installer()
    reuse = source[source.index("private boolean reuseCurrentRuntime()") :]
    reuse = reuse[: reuse.index("private void stopStale()")]
    assert "readText(portFile)" in reuse
    assert "readText(pidFile)" in reuse


def test_release_signing_key_survives_a_clean_build() -> None:
    # A debug key stored under app/build/ disappears on every clean build, so
    # the APK identity changes and `pm install -r` fails with
    # INSTALL_FAILED_UPDATE_INCOMPATIBLE — whose only "fix" is uninstalling and
    # destroying the owner's local data (observed live on this device).
    script = BUILD.read_text(encoding="utf-8")
    assert 'KEYSTORE="${XGPT_KEYSTORE:-$HERE/keystore/debug.keystore}"' in script
    assert 'KEYSTORE="$BUILD/debug.keystore"' not in script
    assert 'mkdir -p "$(dirname "$KEYSTORE")"' in script


def test_a_slow_local_probe_waits_instead_of_demoting_the_owner() -> None:
    # Live defect: 800 ms connect/read timeouts made a throttled phone look
    # like an absent runtime. The capsule then started its bundled backend on
    # 41814 while the real one was healthy on 41813, and the owner saw the
    # wrong dashboard. Probes must be patient.
    source = _installer()
    assert "private static final int PROBE_CONNECT_MS = 2500;" in source
    assert "private static final int PROBE_READ_MS = 3000;" in source
    assert "connection.setConnectTimeout(800)" not in source
    assert "connection.setReadTimeout(800)" not in source


def test_a_returning_canonical_runtime_is_rechecked_after_boot() -> None:
    source = _installer()
    ensure = source[source.index("int ensureStarted(Progress progress)") :]
    ensure = ensure[: ensure.index("private boolean adoptCanonical")]
    assert "Last look" in ensure
    assert "if (canonicalHealthy(CANONICAL_PORT))" in ensure


def test_the_watch_compares_the_page_and_not_only_the_tracked_port() -> None:
    # Live defect: runtimePort said 41813 while the WebView still displayed the
    # offline card, so the "port changed" early return skipped the reload.
    activity = (
        ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    watch = activity[activity.index("private final Runnable canonicalWatch") :]
    watch = watch[: watch.index("private void scheduleCanonicalWatch()")]
    assert "web.getUrl().startsWith(runtimeHome())" in watch
    assert "if (next == runtimePort)" not in watch


def test_the_offline_card_leaves_by_itself_once_the_runtime_answers() -> None:
    page = (ANDROID / "app" / "src" / "main" / "assets" / "offline.html").read_text(
        encoding="utf-8"
    )
    assert "var following = false;" in page
    assert "if (live && !following)" in page
    assert "go();" in page
    assert "در حال اتصال به رانت‌ایم…" in page


def test_localhost_probes_bypass_the_phone_proxy() -> None:
    # Live root cause found on the owner's phone: the active VPN network
    # advertises an HTTP proxy on 127.0.0.1:10808, so Android's default proxy
    # selector sent "127.0.0.1:41813/..." through that proxy instead of straight
    # to the runtime. Every probe timed out (curl answered in 7 ms), the capsule
    # decided the canonical runtime was absent, and it started a second backend.
    installer = _installer()
    assert "openConnection(Proxy.NO_PROXY)" in installer
    assert ".openConnection();" not in installer

    activity = (
        ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    assert "openConnection(Proxy.NO_PROXY)" in activity
    assert ".openConnection();" not in activity


def test_app_owned_mode_opts_out_explicitly_and_never_silently() -> None:
    """`bundled` mode must be an explicit owner choice, never an accident.

    The capsule may only stop adopting/waiting for the owner's runtime when the
    persisted mode says so: the single-argument entry point keeps adopting,
    MainActivity passes the flag, the canonical watch is disabled in that mode,
    and the preference is read from storage (never decided at runtime by the
    page).
    """
    source = _installer()
    assert "int ensureStarted(Progress progress, boolean allowCanonical)" in source
    assert "allowCanonical && canonicalHealthy(CANONICAL_PORT)" in source

    activity = (
        ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    assert 'private static final String PREF_RUNTIME_MODE = "runtime_mode";' in activity
    assert 'private static final String MODE_BUNDLED = "bundled";' in activity
    assert "runtimeMode = readRuntimeMode();" in activity
    assert "!MODE_BUNDLED.equals(mode)" in activity
    assert "web == null || MODE_BUNDLED.equals(runtimeMode)" in activity
    # The owner picks the mode; a page can read it but must never write it.
    assert "public String runtimeMode()" in activity
    assert '@JavascriptInterface public String setMode' not in activity


def test_runtime_chooser_is_reachable_without_the_runtime() -> None:
    """The owner must be able to change the mode while the runtime is down.

    `xgpt://settings/runtime` is only delivered through a page navigation and
    the activity declares no `xgpt` intent filter, so a dead runtime left the
    owner with no in-app way back. The native launch card therefore carries
    its own chooser.
    """
    activity = (
        ANDROID / "app" / "src" / "main" / "java" / "com" / "xgpt" / "os" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    panel = activity[activity.index("private View buildBootPanel()") :]
    panel = panel[: panel.index("private void hideBootPanel()")]
    assert "choose.setOnClickListener" in panel
    assert "showRuntimeModeDialog();" in panel
    strings = (ANDROID / "app" / "src" / "main" / "res" / "values" / "strings.xml").read_text(
        encoding="utf-8"
    )
    assert 'name="runtime_mode_choose"' in strings
