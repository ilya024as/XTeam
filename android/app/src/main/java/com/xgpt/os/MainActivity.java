package com.xgpt.os;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;

/**
 * XGPT standalone capsule: a minimal, security-bound WebView that renders the
 * canonical dashboard served by the local XGPT runtime at 127.0.0.1:41813.
 *
 * The capsule never hosts a second backend, UI or runtime. It only connects to
 * the canonical runtime in the user's Termux prefix. Two reviewed connection
 * strategies are available:
 *  1. the official Termux RUN_COMMAND service (normal, least privilege);
 *  2. an optional advanced Shizuku bridge (only after the user grants Shizuku
 *     access to this app). Both run the same constant, non-parameterised
 *     start script; neither can be turned into a general shell bridge.
 *
 * Other boundaries: only the loopback runtime origin is rendered here, every
 * other origin is handed to the system browser, file/content access from the
 * WebView stays disabled, and a cached dashboard is never presented as a live
 * runtime.
 */
public class MainActivity extends Activity {

    private static final String RUNTIME_HOST = "127.0.0.1";
    private static final String RUNTIME_HOST_ALT = "localhost";
    private static final int RUNTIME_PORT = 41813;
    private static final String OFFLINE_PAGE = "file:///android_asset/offline.html";
    private static final String TAG = "XGPT";

    private static final String TERMUX_PACKAGE = "com.termux";
    private static final String TERMUX_RUN_PERMISSION = "com.termux.permission.RUN_COMMAND";
    private static final String TERMUX_PREFIX = "/data/data/com.termux/files/usr";
    private static final String TERMUX_HOME = "/data/data/com.termux/files/home";
    private static final String SHIZUKU_PACKAGE = "moe.shizuku.privileged.api";
    private static final String SHIZUKU_PACKAGE_LEGACY = "moe.shizuku.manager";
    private static final String TERMUX_API_PACKAGE = "com.termux.api";
    private static final int REQUEST_TERMUX_RUN = 4213;
    private static final String PREFS = "xgpt-capsule";
    private static final String PREF_ADVANCED = "advanced_shizuku";
    private static final String PREF_RUNTIME_MODE = "runtime_mode";

    /**
     * Which runtime this install is allowed to run.
     *
     * <p>`auto` (default, unchanged behaviour): use the bundled runtime when the
     * APK ships one, then yield to the canonical Termux runtime the moment it
     * answers. `bundled`: the app is its own runtime owner — the canonical
     * watch is disabled so this app cannot be handed back to Termux.
     * `external`: never start the bundled copy; use the Termux runtime only.
     *
     * <p>`bundled` is a data-ownership change, not a cosmetic switch: the
     * capsule's Core has its own private database under the app sandbox and
     * cannot read the Termux home database. The mode is therefore never chosen
     * silently; the owner picks it through `xgpt://settings/runtime`.
     */
    private static final String MODE_AUTO = "auto";
    private static final String MODE_BUNDLED = "bundled";
    private static final String MODE_EXTERNAL = "external";

    // Constant, reviewed start recipe. runit supervision is preferred so the
    // runtime comes back after an Android kill; the unsupervised daemon is only
    // a fallback for installs without termux-services.
    private static final String START_SCRIPT =
            "export PREFIX=\"${PREFIX:-/data/data/com.termux/files/usr}\"; "
            + "export PATH=\"$PREFIX/bin:$PATH\"; "
            + "if [ -d \"$PREFIX/var/service/xgpt\" ] "
            + "&& command -v sv >/dev/null 2>&1; then "
            + "rm -f \"$PREFIX/var/service/xgpt/down\"; sv up xgpt; "
            + "else Xgpt dashboard --daemon --no-browser; fi";

    // Advanced path: Termux's own rish binary asks the Shizuku service for the
    // privilege the user already granted to Termux (root or ADB shell). The
    // capsule cannot read Termux's private /data/data prefix, so it delegates
    // through the same approved RUN_COMMAND bridge instead of executing rish
    // from its own process. The inner script is constant and quote-safe.
    private static final String ADVANCED_SCRIPT =
            "export RISH_APPLICATION_ID=com.termux; rish -c '" + START_SCRIPT
            + "' || " + START_SCRIPT;

    // Constant, reviewed Linux setup recipe. It runs as the Termux UID through
    // the already-approved RUN_COMMAND bridge: Shizuku's shell cannot read the
    // 0700 Termux prefix. The page supplies no command, path or argument.
    // Termux only bootstraps its own prerequisite and the single allowlisted
    // distro; the project install itself runs inside an independent
    // proot-distro debian container (root inside the container), never in the
    // Termux home. The full transcript lands in the shared log and is echoed
    // back to the app through Termux's documented result channel. Re-runs are
    // idempotent: every phase re-checks before acting and overwrites in place.
    private static final String PROVISION_SCRIPT =
            "export PREFIX=\"${PREFIX:-/data/data/com.termux/files/usr}\"; "
            + "export PATH=\"$PREFIX/bin:$PATH\"; "
            + "LOG=/sdcard/Download/xgpt-linux-setup.log; "
            + "START=$(date +%s); "
            + "( "
            + "echo \"XGPT Linux setup $(date)\"; "
            + "echo '[1/6] termux: ensuring proot-distro'; "
            + "if ! command -v proot-distro >/dev/null 2>&1; then "
            + "pkg install -y proot-distro || exit 2; fi; "
            + "proot-distro list 2>&1 | grep -q debian "
            + "|| proot-distro install debian || exit 3; "
            + "echo '[2/6] termux: debian container ready'; "
            + "T0=$(date +%s); "
            + "proot-distro login debian -- bash -s <<'XGPT_INNER'\n"
            + "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
            + "export HOME=/root\n"
            + "unset PREFIX TERMUX_VERSION\n"
            + "echo \"[3/6] container: $(head -1 /etc/os-release 2>/dev/null) $(uname -m)\"\n"
            + "if command -v python3 >/dev/null 2>&1 && command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then\n"
            + "echo \"    deps present: $(python3 --version 2>&1) / $(node --version 2>&1)\"\n"
            + "else\n"
            + "echo '    deps missing: apt-get update + install'; "
            + "apt-get update -qq || exit 11; "
            + "apt-get install -y --no-install-recommends python3 python3-venv python3-pip nodejs npm curl ca-certificates xz-utils || exit 12; "
            + "echo \"    deps installed: $(python3 --version 2>&1) / $(node --version 2>&1)\"; "
            + "fi\n"
            + "mkdir -p /root/XGPT || exit 13\n"
            + "tar -xzf /sdcard/Download/xgpt-project.tar.gz -C /root/XGPT || exit 14\n"
            + "echo '[4/6] container: snapshot unpacked to /root/XGPT'\n"
            + "cd /root/XGPT || exit 15\n"
            + "python3 Installer.py --install --yes --skip-frontend || exit 16\n"
            + "echo '[5/6] container: install finished'\n"
            + "python3 Installer.py --check || exit 17\n"
            + "echo '[6/6] container: environment check passed'\n"
            + "XGPT_INNER\n"
            + "RC=$?; "
            + "echo \"container exited rc=$RC in $(( $(date +%s) - T0 ))s\"; "
            + "echo \"setup finished rc=$RC in $(( $(date +%s) - START ))s\"; "
            + "exit $RC "
            + ") > \"$LOG\" 2>&1; "
            + "RC=$?; "
            + "cat \"$LOG\"; "
            + "exit $RC";

    // Constant, reviewed status recipe. The capsule holds no storage
    // permission, so it cannot read the shared log itself; Termux owns the
    // file and echoes it back through the same result channel. Zero page
    // arguments, no command, path or distro can be supplied by the page.
    private static final String STATUS_SCRIPT =
            "export PATH=\"${PREFIX:-/data/data/com.termux/files/usr}/bin:$PATH\"; "
            + "LOG=/sdcard/Download/xgpt-linux-setup.log; "
            + "if [ -f \"$LOG\" ]; then cat \"$LOG\"; "
            + "else echo 'no setup log yet'; fi";

    private WebView web;
    private volatile String runtimeMode = MODE_AUTO;
    private View bootPanel;
    private TextView bootState;
    private TextView bootOwner;
    private volatile String connectionState = "UNKNOWN";
    private volatile String connectionDetail = "";
    private volatile String shizukuState = "unknown";
    private volatile long shizukuCheckedAt = 0L;
    private volatile long advancedAttemptedAt = 0L;
    private volatile boolean pendingStart = false;
    private volatile boolean pendingProvision = false;
    private volatile int runtimePort = RUNTIME_PORT;

    /** How often a fallback child checks whether the owner's runtime is back. */
    private static final long CANONICAL_WATCH_MS = 15_000L;

    /**
     * Hand the canonical address back as soon as the owner's runtime answers.
     *
     * Observed live: `sv restart xgpt` opened a two-second window, the capsule
     * started its bundled runtime, and the real service died with "address
     * already in use" — the owner then saw the bundled dashboard with an empty
     * database. The capsule now runs only on 41814/41815, and this watch
     * returns the app to 41813 the moment the real runtime is healthy again.
     */
    private final Runnable canonicalWatch = new Runnable() {
        @Override public void run() {
            final RuntimeInstaller installer = runtimeInstaller;
            if (web == null || installer == null) {
                return;
            }
            new Thread(new Runnable() {
                @Override public void run() {
                    final int next = installer.yieldToCanonical();
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (web == null) {
                                return;
                            }
                            // The canonical runtime is healthy, so the only
                            // correct page is its dashboard. Comparing the
                            // tracked port alone left the owner on the
                            // provisioning card when both had drifted apart
                            // (observed live: runtimePort said 41813 while the
                            // WebView still showed the offline page).
                            boolean showingRuntime = web.getUrl() != null
                                    && web.getUrl().startsWith(runtimeHome());
                            runtimePort = next;
                            connectionState = "LIVE";
                            connectionDetail = "";
                            if (!showingRuntime) {
                                stopRuntimeService();
                                web.loadUrl(runtimeHome());
                            }
                        }
                    });
                }
            }, "xgpt-canonical-watch").start();
            scheduleCanonicalWatch();
        }
    };

    private void scheduleCanonicalWatch() {
        if (web == null || MODE_BUNDLED.equals(runtimeMode)) {
            // In bundled mode this app owns its runtime; handing the WebView
            // back to a foreign 41813 would silently swap the database under
            // the owner (the exact split-brain the old yield caused).
            return;
        }
        web.removeCallbacks(canonicalWatch);
        web.postDelayed(canonicalWatch, CANONICAL_WATCH_MS);
    }

    private volatile long lastProvisionUi = 0L;
    private static final java.util.concurrent.atomic.AtomicInteger RESULT_IDS =
            new java.util.concurrent.atomic.AtomicInteger(1000);
    private RuntimeInstaller runtimeInstaller;
    private RuntimeController runtimeController;

    private String runtimeHome() {
        return "http://127.0.0.1:" + runtimePort;
    }

    private String healthUrl() {
        return runtimeHome() + "/api/v1/health";
    }

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        runtimeController = RuntimeController.get(this);
        runtimeInstaller = runtimeController.installer();
        runtimeMode = readRuntimeMode();
        web = new WebView(this);
        // App-owned launch surface first, WebView underneath: the owner sees a
        // native Persian status card instead of a half-painted foreign page.
        bootPanel = buildBootPanel();
        FrameLayout root = new FrameLayout(this);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(bootPanel, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);          // the React dashboard needs it
        settings.setDomStorageEnabled(true);          // session/tab state lives here
        settings.setAllowFileAccess(false);           // no local FS from the page
        settings.setAllowContentAccess(false);        // no content:// provider access
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        // Never show a cached dashboard as if the runtime were alive.
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);

        // Fixed-command bridges used only by the bundled offline card. The page
        // cannot pass arguments, paths or commands into either strategy.
        web.addJavascriptInterface(new RuntimeBridge(), "XgptRuntime");

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (request == null || request.getUrl() == null) {
                    return false;
                }
                Uri uri = request.getUrl();
                if (isRuntimeOrigin(uri)) {
                    return false; // render the canonical runtime in-app
                }
                if ("xgpt".equals(uri.getScheme()) && "settings".equals(uri.getHost())) {
                    String target = uri.getLastPathSegment();
                    openSettingsOnUiThread(target == null ? "" : target);
                    return true; // a fixed Android settings screen, never a page
                }
                // Never render a foreign origin inside the capsule: hand it to
                // the system browser so an external link cannot act as XGPT.
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (android.content.ActivityNotFoundException ignored) {
                    // no browser installed: stay where we are
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                // The runtime (or the honest offline card) has painted: the
                // native launch card has done its job.
                hideBootPanel();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        WebResourceError error) {
                if (request == null || !request.isForMainFrame()) {
                    return;
                }
                Uri failed = request.getUrl();
                if (failed != null && "file".equals(failed.getScheme())) {
                    return; // the offline card itself failed: never loop
                }
                int code = error != null ? error.getErrorCode() : 0;
                String description = error != null
                        ? String.valueOf(error.getDescription()) : "";
                Log.e(TAG, "main frame failed code=" + code + " desc=" + description
                        + " url=" + (failed != null ? failed : "?"));
                connectionState = "STOPPED";
                connectionDetail = description;
                loadOffline("webview:" + code, description);
            }
        });

        // Probe Shizuku without requesting anything: this only reads package
        // state and, if available, asks rish who it is. No permission is asked
        // until the user explicitly selects the advanced strategy.
        new Thread(new Runnable() {
            @Override public void run() {
                refreshShizukuStatus();
            }
        }, "xgpt-shizuku-probe").start();

        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState);
        } else {
            loadRuntimeOrOffline();
        }
    }

    /** Start the bundled runtime when present, else probe the external host. */
    private void loadRuntimeOrOffline() {
        connectionState = "CHECKING";
        final RuntimeInstaller installer = runtimeInstaller;
        final String mode = runtimeMode;
        showBootState(getString(R.string.boot_preparing));
        new Thread(new Runnable() {
            @Override public void run() {
                if (MODE_BUNDLED.equals(mode) && (installer == null || !installer.bundled())) {
                    // The owner asked for the app-owned runtime but this APK
                    // has no bundle: report that instead of silently borrowing
                    // the Termux one and pretending the choice was honoured.
                    connectionState = "UNAVAILABLE";
                    connectionDetail = getString(R.string.boot_owner_bundled_missing);
                    loadOfflineOnUi("bundled-missing", connectionDetail);
                    return;
                }
                if (installer != null && installer.bundled() && !MODE_EXTERNAL.equals(mode)) {
                    try {
                        int chosen = runtimeController.start(new RuntimeInstaller.Progress() {
                            @Override public void update(String text) {
                                connectionState = "PROVISIONING";
                                connectionDetail = text;
                                showBootState(text);
                                long now = System.currentTimeMillis();
                                // Never reload the offline card for every file;
                                // it would flicker and cost CPU on first launch.
                                if (now - lastProvisionUi < 1200) {
                                    return;
                                }
                                lastProvisionUi = now;
                                runOnUiThread(new Runnable() {
                                    @Override public void run() {
                                        if (web != null && !"LIVE".equals(connectionState)) {
                                            loadOffline("provisioning", connectionDetail);
                                        }
                                    }
                                });
                            }
                        }, !MODE_BUNDLED.equals(mode));
                        runtimePort = chosen;
                        openRuntime();
                        return;
                    } catch (Exception error) {
                        Log.e(TAG, "embedded runtime failed: " + error);
                        connectionState = "UNAVAILABLE";
                        connectionDetail = String.valueOf(error.getMessage());
                        stopRuntimeService();
                        loadOfflineOnUi("embedded-failed", connectionDetail);
                        return;
                    }
                }
                final boolean up = runtimeReachable(runtimeHome());
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (up) {
                            connectionState = "LIVE";
                            connectionDetail = "";
                            if (web != null) {
                                web.loadUrl(runtimeHome());
                            }
                        } else {
                            connectionState = "STOPPED";
                            connectionDetail = "health probe did not answer";
                            loadOffline("runtime-down", connectionDetail);
                        }
                    }
                });
            }
        }, "xgpt-runtime-probe").start();
    }

    /**
     * Hold foreground-service importance while the runtime lives. Without it
     * Android 12+ kills the forked Python child (a "phantom process") the
     * moment this app becomes cached — i.e. the instant the owner switches to
     * Chrome — and the dashboard dies even though no lifecycle callback
     * stopped anything. Started only after a healthy child exists; stopped
     * again on the failure path so the notification never outlives the server.
     */
    private void startRuntimeService() {
        try {
            Intent service = new Intent(this, XgptRuntimeService.class);
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
                startForegroundService(service);
            } else {
                startService(service);
            }
        } catch (Exception denied) {
            Log.w(TAG, "runtime importance service: " + denied);
        }
    }

    private void stopRuntimeService() {
        try {
            stopService(new Intent(this, XgptRuntimeService.class));
        } catch (Exception ignored) {
            // nothing to stop
        }
    }

    private void openRuntime() {
        String token = runtimeInstaller == null ? "" : runtimeInstaller.takeHandoffToken();
        String target = runtimeHome() + "/";
        if (token != null && !token.isEmpty()) {
            // Fragment, never a query string: it never reaches the HTTP server
            // or its logs, and the dashboard exchanges it once for a cookie.
            target += "#handoff=" + Uri.encode(token);
        }
        final String url = target;
        runOnUiThread(new Runnable() {
            @Override public void run() {
                connectionState = "LIVE";
                connectionDetail = "";
                if (web != null) {
                    web.loadUrl(url);
                }
            }
        });
    }

    private void loadOfflineOnUi(final String reason, final String detail) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                loadOffline(reason, detail);
            }
        });
    }

    private static boolean runtimeReachable(String home) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(home + "/api/v1/health").openConnection(Proxy.NO_PROXY);
            connection.setConnectTimeout(1200);
            connection.setReadTimeout(1200);
            connection.setUseCaches(false);
            connection.setRequestMethod("GET");
            return connection.getResponseCode() == 200;
        } catch (Exception error) {
            Log.i(TAG, "runtime probe: " + error.getClass().getSimpleName()
                    + ": " + error.getMessage());
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private void loadOffline(String reason, String detail) {
        if (web == null) {
            return;
        }
        web.loadUrl(OFFLINE_PAGE
                + "?reason=" + Uri.encode(reason == null ? "" : reason)
                + "&detail=" + Uri.encode(detail == null ? "" : detail)
                + "&state=" + Uri.encode(connectionState));
    }

    private boolean advancedEnabled() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        return prefs.getBoolean(PREF_ADVANCED, false);
    }

    private void setAdvancedEnabled(boolean enabled) {
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putBoolean(PREF_ADVANCED, enabled).apply();
        connectionDetail = enabled ? "advanced connection selected" : "standard connection selected";
    }

    /** Package presence only — never triggers a permission prompt at launch. */
    private void refreshShizukuStatus() {
        boolean installed = packageInstalled(SHIZUKU_PACKAGE)
                || packageInstalled(SHIZUKU_PACKAGE_LEGACY);
        shizukuState = installed ? "available" : "not-installed";
        shizukuCheckedAt = System.currentTimeMillis();
    }

    /**
     * One precondition for the advanced strategy, used by BOTH entry points.
     * The capsule cannot read Termux's private prefix or another app's Shizuku
     * grant, so it never claims root/adb. It reports only what it can observe.
     */
    private boolean canAttemptAdvanced() {
        refreshShizukuStatus();
        if (!"available".equals(shizukuState)) {
            connectionState = "DENIED";
            connectionDetail = "Shizuku نصب نیست یا توسط اپ دیده نمیشود";
            return false;
        }
        return true;
    }

    private boolean packageInstalled(String name) {
        try {
            getPackageManager().getPackageInfo(name, 0);
            return true;
        } catch (Exception missing) {
            return false;
        }
    }

    /** Shared, fixed RUN_COMMAND envelope: background bash in Termux home. */
    private Intent baseRunCommandIntent(String script) {
        Intent intent = new Intent("com.termux.RUN_COMMAND");
        intent.setClassName(TERMUX_PACKAGE, "com.termux.app.RunCommandService");
        intent.putExtra("com.termux.RUN_COMMAND_PATH",
                TERMUX_PREFIX + "/bin/bash");
        intent.putExtra("com.termux.RUN_COMMAND_ARGUMENTS",
                new String[]{"-lc", script});
        intent.putExtra("com.termux.RUN_COMMAND_WORKDIR", TERMUX_HOME);
        // Keeps the command out of a visible Termux window.
        intent.putExtra("com.termux.RUN_COMMAND_BACKGROUND", true);
        intent.putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", "0");
        return intent;
    }

    /** Ask the canonical runtime to bind its single port; wait without blocking the UI. */
    private String requestTermuxStart(String script) {
        try {
            if (ADVANCED_SCRIPT.equals(script)) {
                advancedAttemptedAt = System.currentTimeMillis();
            }
            startService(baseRunCommandIntent(script));
            Log.i(TAG, "RUN_COMMAND runtime start requested");
            watchStartup("Termux");
            return "requested";
        } catch (Exception error) {
            Log.e(TAG, "RUN_COMMAND failed: " + error);
            connectionState = "UNAVAILABLE";
            connectionDetail = error.getClass().getSimpleName();
            return "error:" + error.getClass().getSimpleName();
        }
    }

    /** Run the fixed Linux setup recipe as Termux; never accepts page arguments. */
    private String requestTermuxProvision() {
        try {
            if (checkSelfPermission(TERMUX_RUN_PERMISSION)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                return "permission";
            }
            RuntimeInstaller installer = runtimeInstaller;
            if (installer == null) {
                return "error:not-ready";
            }
            publishProjectSnapshot(installer);
            Intent intent = baseRunCommandIntent(PROVISION_SCRIPT);
            intent.putExtra("com.termux.RUN_COMMAND_PENDING_INTENT",
                    setupResultIntent("provision", "com.xgpt.os.action.SETUP_RESULT"));
            startService(intent);
            markSetupRunning();
            Log.i(TAG, "RUN_COMMAND Linux setup requested");
            return "requested";
        } catch (Exception error) {
            Log.e(TAG, "RUN_COMMAND Linux setup failed: " + error);
            return "error:" + error.getClass().getSimpleName();
        }
    }

    /** Ask Termux to echo the setup log back; the capsule holds no storage right. */
    private String requestTermuxStatus() {
        try {
            if (checkSelfPermission(TERMUX_RUN_PERMISSION)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                return "permission";
            }
            Intent intent = baseRunCommandIntent(STATUS_SCRIPT);
            intent.putExtra("com.termux.RUN_COMMAND_PENDING_INTENT",
                    setupResultIntent("status", "com.xgpt.os.action.SETUP_STATUS"));
            startService(intent);
            return "requested";
        } catch (Exception error) {
            Log.e(TAG, "RUN_COMMAND Linux setup status failed: " + error);
            return "error:" + error.getClass().getSimpleName();
        }
    }

    /**
     * Publish the secret-free snapshot where Termux and the container read it.
     * Scoped-storage devices refuse direct shared paths, so the MediaStore
     * Downloads collection (no permission needed on API 29+) is the fallback;
     * the fixed filename is the contract with the setup script.
     */
    private void publishProjectSnapshot(RuntimeInstaller installer)
            throws java.io.IOException {
        java.io.File shared = new java.io.File(
                android.os.Environment.getExternalStorageDirectory(),
                "Download/xgpt-project.tar.gz");
        try {
            try (java.io.InputStream in = installer.openProjectSnapshot()) {
                writeStream(in, shared);
            }
        } catch (java.io.IOException direct) {
            try (java.io.InputStream in = installer.openProjectSnapshot()) {
                writeStreamToDownloads(in);
            }
        }
        shared.setReadable(true, false);
    }

    private static long writeStream(java.io.InputStream in, java.io.File target)
            throws java.io.IOException {
        try (java.io.OutputStream out = new java.io.FileOutputStream(target)) {
            return pump(in, out);
        }
    }

    private static long pump(java.io.InputStream in, java.io.OutputStream out)
            throws java.io.IOException {
        byte[] buffer = new byte[64 * 1024];
        long total = 0;
        int read;
        while ((read = in.read(buffer)) > 0) {
            out.write(buffer, 0, read);
            total += read;
        }
        return total;
    }

    private void writeStreamToDownloads(java.io.InputStream in)
            throws java.io.IOException {
        if (Build.VERSION.SDK_INT < 29) {
            throw new java.io.IOException("shared storage write refused");
        }
        android.content.ContentResolver resolver = getContentResolver();
        android.net.Uri collection =
                android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        // Keep the fixed filename unique across re-runs: drop our own row.
        resolver.delete(collection,
                android.provider.MediaStore.MediaColumns.DISPLAY_NAME + "=?",
                new String[]{"xgpt-project.tar.gz"});
        android.content.ContentValues values = new android.content.ContentValues();
        values.put(android.provider.MediaStore.MediaColumns.DISPLAY_NAME,
                "xgpt-project.tar.gz");
        values.put(android.provider.MediaStore.MediaColumns.MIME_TYPE,
                "application/gzip");
        values.put(android.provider.MediaStore.MediaColumns.IS_PENDING, 1);
        android.net.Uri item = resolver.insert(collection, values);
        if (item == null) {
            throw new java.io.IOException("MediaStore insert refused");
        }
        try {
            try (java.io.OutputStream out = resolver.openOutputStream(item)) {
                if (out == null) {
                    throw new java.io.IOException("MediaStore stream refused");
                }
                pump(in, out);
            }
            values.clear();
            values.put(android.provider.MediaStore.MediaColumns.IS_PENDING, 0);
            resolver.update(item, values, null, null);
        } catch (java.io.IOException failure) {
            resolver.delete(item, null, null);
            throw failure;
        }
    }

    /**
     * Result channel for the fixed recipes: Termux fills stdout, stderr and
     * the exit code into this mutable one-shot token. The execution id must be
     * unique per run, otherwise Android cancels the token after the first
     * delivery and later results never arrive.
     */
    private PendingIntent setupResultIntent(String kind, String action) {
        Intent target = new Intent(action);
        target.setClassName(getPackageName(), SetupResultReceiver.class.getName());
        target.putExtra("kind", kind);
        int flags = PendingIntent.FLAG_ONE_SHOT;
        if (Build.VERSION.SDK_INT >= 31) {
            flags |= PendingIntent.FLAG_MUTABLE;
        }
        return PendingIntent.getBroadcast(this, RESULT_IDS.incrementAndGet(),
                target, flags);
    }

    /** The dashboard polls this marker to tell a live run from a finished one. */
    private void markSetupRunning() {
        getSharedPreferences("xgpt-capsule", android.content.Context.MODE_PRIVATE)
                .edit()
                .putString("setup_result",
                        "{\"state\":\"running\",\"at\":"
                                + System.currentTimeMillis() + "}")
                .apply();
    }

    /** Parse a stored setup JSON blob, or JSON null when it is absent/broken. */
    private static Object jsonOrNull(String text) {
        if (text == null || text.isEmpty()) {
            return org.json.JSONObject.NULL;
        }
        try {
            return new org.json.JSONObject(text);
        } catch (Exception absent) {
            return org.json.JSONObject.NULL;
        }
    }

    private void watchStartup(final String via) {
        connectionState = "STARTING";
        connectionDetail = via;
        new Thread(new Runnable() {
            @Override public void run() {
                boolean up = false;
                for (int attempt = 0; attempt < 30; attempt++) {
                    if (runtimeReachable(runtimeHome())) {
                        up = true;
                        break;
                    }
                    try {
                        Thread.sleep(1000);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        break;
                    }
                }
                final boolean reached = up;
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (reached) {
                            connectionState = "LIVE";
                            connectionDetail = via;
                            if (web != null) {
                                web.loadUrl(runtimeHome());
                            }
                        } else {
                            connectionState = "UNAVAILABLE";
                            connectionDetail = via + ": health did not answer in 30s";
                            loadOffline("startup-timeout", connectionDetail);
                        }
                    }
                });
            }
        }, "xgpt-startup-watch").start();
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_TERMUX_RUN) {
            return;
        }
        boolean granted = grantResults.length > 0
                && grantResults[0] == android.content.pm.PackageManager.PERMISSION_GRANTED;
        if (pendingProvision) {
            pendingProvision = false;
            if (granted) requestTermuxProvision();
            return;
        }
        if (!pendingStart) {
            return;
        }
        pendingStart = false;
        if (granted) {
            if (advancedEnabled() && !canAttemptAdvanced()) {
                return;
            }
            requestTermuxStart(advancedEnabled() ? ADVANCED_SCRIPT : START_SCRIPT);
        } else {
            connectionState = "DENIED";
            connectionDetail = "Termux RUN_COMMAND permission declined";
        }
    }

    /**
     * The only page-facing control surface. Every method maps to a fixed,
     * reviewed action; the page supplies no command, path or argument.
     */
    public class RuntimeBridge {
        /**
         * Which runtime this install may use: `auto`, `bundled` or `external`.
         * Read-only for the page; the owner sets it through the native dialog.
         */
        @JavascriptInterface
        public String runtimeMode() {
            return runtimeMode;
        }

        @JavascriptInterface
        public String runtimeState() {
            return runtimeController == null ? "UNKNOWN|0|" : runtimeController.snapshot();
        }

        @JavascriptInterface
        public boolean alwaysOn() {
            return runtimeController != null && runtimeController.alwaysOn();
        }

        /** Owner opt-in for sticky foreground service + boot re-arm. */
        @JavascriptInterface
        public void setAlwaysOn(final boolean enabled) {
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    if (runtimeController != null) {
                        runtimeController.setAlwaysOn(enabled);
                    }
                }
            });
        }

        /** `yes` only when this APK actually ships its own runtime bundle. */
        @JavascriptInterface
        public String bundledRuntime() {
            return runtimeInstaller != null && runtimeInstaller.bundled() ? "yes" : "no";
        }

        /** Open the app-owned runtime chooser (same path as the deep link). */
        @JavascriptInterface
        public String chooseRuntime() {
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    showRuntimeModeDialog();
                }
            });
            return "opening";
        }

        @JavascriptInterface
        public String start() {
            final RuntimeInstaller installer = runtimeInstaller;
            if (installer != null && installer.bundled()) {
                connectionState = "STARTING";
                connectionDetail = "";
                new Thread(new Runnable() {
                    @Override public void run() {
                        try {
                            int chosen = runtimeController.start(new RuntimeInstaller.Progress() {
                                @Override public void update(String text) {
                                    connectionState = "STARTING";
                                    connectionDetail = text;
                                }
                            }, !MODE_BUNDLED.equals(runtimeMode));
                            runtimePort = chosen;
                            openRuntime();
                        } catch (Exception error) {
                            connectionState = "UNAVAILABLE";
                            connectionDetail = String.valueOf(error.getMessage());
                            loadOfflineOnUi("embedded-failed", connectionDetail);
                        }
                    }
                }, "xgpt-embedded-start").start();
                return "starting";
            }
            if (checkSelfPermission(TERMUX_RUN_PERMISSION)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                // Ask only when the user actually requested a start. Both
                // strategies go through the same approved RUN_COMMAND bridge.
                pendingStart = true;
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        requestPermissions(
                                new String[]{TERMUX_RUN_PERMISSION}, REQUEST_TERMUX_RUN);
                    }
                });
                return "permission";
            }
            if (advancedEnabled()) {
                if (!canAttemptAdvanced()) {
                    return "permission";
                }
                Log.i(TAG, "advanced Shizuku start requested via Termux");
                return requestTermuxStart(ADVANCED_SCRIPT);
            }
            return requestTermuxStart(START_SCRIPT);
        }

        /** One-tap, fixed Linux setup; the page supplies no argv or shell text. */
        @JavascriptInterface
        public String provision() {
            if (checkSelfPermission(TERMUX_RUN_PERMISSION)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                pendingProvision = true;
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        requestPermissions(
                                new String[]{TERMUX_RUN_PERMISSION}, REQUEST_TERMUX_RUN);
                    }
                });
                return "permission";
            }
            return requestTermuxProvision();
        }

        /** Last setup result plus the latest echoed log, as one JSON object. */
        @JavascriptInterface
        public String setupStatus() {
            android.content.SharedPreferences prefs = getSharedPreferences(
                    "xgpt-capsule", android.content.Context.MODE_PRIVATE);
            try {
                org.json.JSONObject merged = new org.json.JSONObject();
                merged.put("result", jsonOrNull(prefs.getString("setup_result", "")));
                merged.put("log", jsonOrNull(prefs.getString("setup_log", "")));
                return merged.toString();
            } catch (Exception broken) {
                return "{\"result\":null,\"log\":null}";
            }
        }

        /** Ask Termux to echo the live setup log back into the app. */
        @JavascriptInterface
        public String refreshSetupStatus() {
            return requestTermuxStatus();
        }

        @JavascriptInterface
        public String state() {
            return connectionState + "|" + connectionDetail + "|" + shizukuState
                    + "|" + (advancedEnabled() ? "advanced" : "standard")
                    + "|" + shizukuCheckedAt + "|" + advancedAttemptedAt
                    + "|" + (runtimeInstaller != null && runtimeInstaller.bundled()
                        ? "embedded" : "termux");
        }

        /** Re-read package presence on return from Shizuku or a card tap. */
        @JavascriptInterface
        public String shizukuSnapshot() {
            refreshShizukuStatus();
            return shizukuState + "|" + shizukuCheckedAt;
        }

        @JavascriptInterface
        public void setAdvanced(final boolean enabled) {
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    setAdvancedEnabled(enabled);
                }
            });
        }

        @JavascriptInterface
        public boolean advanced() {
            return advancedEnabled();
        }

        @JavascriptInterface
        public String shizuku() {
            return shizukuState;
        }

        /** User-initiated navigation to the Shizuku permission screen. */
        @JavascriptInterface
        public String grantShizuku() {
            Intent launch = getPackageManager()
                    .getLaunchIntentForPackage(SHIZUKU_PACKAGE);
            if (launch == null) {
                launch = getPackageManager()
                        .getLaunchIntentForPackage(SHIZUKU_PACKAGE_LEGACY);
            }
            if (launch == null) {
                return "not-installed";
            }
            try {
                startActivity(launch);
                return "opened";
            } catch (Exception error) {
                return "error:" + error.getClass().getSimpleName();
            }
        }

        @JavascriptInterface
        public String permission() {
            return checkSelfPermission(TERMUX_RUN_PERMISSION)
                    == android.content.pm.PackageManager.PERMISSION_GRANTED
                    ? "granted" : "missing";
        }

        /**
         * Open one exact Android settings screen. The page passes only a
         * reviewed target name; it can never supply an intent, package or URI.
         * This is navigation, not a permission grant: Android still asks the
         * user, and the capsule never claims a permission it does not have.
         */
        @JavascriptInterface
        public String openSettings(String target) {
            if (!knownSettingsTarget(target)) {
                return "unknown";
            }
            openSettingsOnUiThread(target);
            return "opening";
        }

        /** Re-probe from the offline card; the page never bypasses detection. */
        @JavascriptInterface
        public void reload() {
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    loadRuntimeOrOffline();
                }
            });
        }

        @JavascriptInterface
        public String installed() {
            if (runtimeInstaller != null && runtimeInstaller.bundled()) {
                return "yes"; // the runtime ships inside this APK
            }
            return packageInstalled(TERMUX_PACKAGE) ? "yes" : "no";
        }
    }

    private static boolean knownSettingsTarget(String target) {
        return "accessibility".equals(target)
                || "app".equals(target)
                || "termux".equals(target)
                || "termux_api".equals(target)
                || "storage".equals(target)
                || "battery".equals(target)
                || "notifications".equals(target)
                || "shizuku".equals(target)
                || "files".equals(target);
    }

    private void openSettingsOnUiThread(final String target) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                if ("runtime".equals(target)) {
                    // Owner choice for runtime ownership; rendered by this app,
                    // never by the page and never by an Android settings screen.
                    showRuntimeModeDialog();
                    return;
                }
                try {
                    startActivity(settingsIntent(target));
                } catch (Exception error) {
                    Log.e(TAG, "settings target failed: " + target + " " + error);
                }
            }
        });
    }

    // ------------------------------------------------------- native launch UI
    private int dp(float value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()));
    }

    /** App-drawn launch card: real status text, Persian, RTL, no web content. */
    private View buildBootPanel() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        box.setBackgroundColor(getColor(R.color.xgpt_background));
        int pad = dp(28);
        box.setPadding(pad, pad, pad, pad);

        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ic_launcher);
        LinearLayout.LayoutParams logoParams = new LinearLayout.LayoutParams(dp(88), dp(88));
        logoParams.bottomMargin = dp(18);
        box.addView(logo, logoParams);

        TextView title = new TextView(this);
        title.setText(R.string.boot_title);
        title.setTextColor(getColor(R.color.xgpt_primary));
        title.setTextSize(24f);
        title.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        title.setGravity(Gravity.CENTER);
        box.addView(title);

        TextView state = new TextView(this);
        state.setText(R.string.boot_preparing);
        state.setTextColor(getColor(R.color.xgpt_on_surface));
        state.setTextSize(15f);
        state.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams stateParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stateParams.topMargin = dp(20);
        box.addView(state, stateParams);
        bootState = state;

        TextView owner = new TextView(this);
        owner.setTextColor(getColor(R.color.xgpt_muted));
        owner.setTextSize(12f);
        owner.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams ownerParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ownerParams.topMargin = dp(10);
        box.addView(owner, ownerParams);
        bootOwner = owner;
        updateBootOwnerText();

        // The runtime chooser must be reachable exactly when the runtime is
        // not: the deep link `xgpt://settings/runtime` is only delivered by a
        // page navigation, so with a dead runtime the owner had no way to
        // change the mode from inside the app.
        TextView choose = new TextView(this);
        choose.setText(R.string.runtime_mode_choose);
        choose.setTextColor(getColor(R.color.xgpt_primary));
        choose.setTextSize(14f);
        choose.setGravity(Gravity.CENTER);
        choose.setPadding(dp(18), dp(12), dp(18), dp(12));
        choose.setClickable(true);
        choose.setFocusable(true);
        choose.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View view) {
                showRuntimeModeDialog();
            }
        });
        LinearLayout.LayoutParams chooseParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        chooseParams.topMargin = dp(22);
        box.addView(choose, chooseParams);
        return box;
    }

    private void hideBootPanel() {
        final View panel = bootPanel;
        if (panel == null || panel.getVisibility() != View.VISIBLE) {
            return;
        }
        panel.animate().alpha(0f).setDuration(200).withEndAction(new Runnable() {
            @Override public void run() {
                panel.setVisibility(View.GONE);
            }
        }).start();
    }

    private void showBootPanel() {
        if (bootPanel == null) {
            return;
        }
        bootPanel.animate().cancel();
        bootPanel.setAlpha(1f);
        bootPanel.setVisibility(View.VISIBLE);
    }

    private void showBootState(final String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        runOnUiThread(new Runnable() {
            @Override public void run() {
                if (bootState != null) {
                    bootState.setText(text);
                }
            }
        });
    }

    /** States the runtime owner honestly; no zero, no guess. */
    private void updateBootOwnerText() {
        if (bootOwner == null) {
            return;
        }
        boolean bundled = runtimeInstaller != null && runtimeInstaller.bundled();
        String label;
        if (MODE_BUNDLED.equals(runtimeMode)) {
            label = getString(bundled
                    ? R.string.boot_owner_bundled
                    : R.string.boot_owner_bundled_missing);
        } else if (MODE_EXTERNAL.equals(runtimeMode)) {
            label = getString(R.string.boot_owner_external);
        } else {
            label = getString(bundled
                    ? R.string.boot_owner_auto
                    : R.string.boot_owner_external);
        }
        bootOwner.setText(label);
    }

    private String readRuntimeMode() {
        String saved = getSharedPreferences(PREFS, MODE_PRIVATE)
                .getString(PREF_RUNTIME_MODE, MODE_AUTO);
        if (MODE_BUNDLED.equals(saved) || MODE_EXTERNAL.equals(saved)) {
            return saved;
        }
        return MODE_AUTO;
    }

    private void showRuntimeModeDialog() {
        final String[] modes = {MODE_AUTO, MODE_BUNDLED, MODE_EXTERNAL};
        int current = 0;
        for (int i = 0; i < modes.length; i++) {
            if (modes[i].equals(runtimeMode)) {
                current = i;
            }
        }
        new AlertDialog.Builder(this)
                .setTitle(R.string.runtime_mode_title)
                .setSingleChoiceItems(
                        new CharSequence[]{
                                getString(R.string.runtime_mode_auto),
                                getString(R.string.runtime_mode_bundled),
                                getString(R.string.runtime_mode_external)},
                        current,
                        new DialogInterface.OnClickListener() {
                            @Override public void onClick(DialogInterface dialog, int which) {
                                dialog.dismiss();
                                applyRuntimeMode(modes[which]);
                            }
                        })
                .setNegativeButton(android.R.string.cancel, null)
                .show();
    }

    /** Persist and act on the owner's runtime choice. */
    private void applyRuntimeMode(final String mode) {
        final String next = (MODE_BUNDLED.equals(mode) || MODE_EXTERNAL.equals(mode))
                ? mode : MODE_AUTO;
        if (next.equals(runtimeMode)) {
            updateBootOwnerText();
            return;
        }
        String previous = runtimeMode;
        runtimeMode = next;
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putString(PREF_RUNTIME_MODE, next).apply();
        updateBootOwnerText();
        if (MODE_BUNDLED.equals(next)) {
            Toast.makeText(this, R.string.runtime_mode_bundled_warning, Toast.LENGTH_LONG).show();
        }
        if (MODE_BUNDLED.equals(previous)) {
            // Leaving app-owned mode: reap the bundled child this app started
            // through the single controller owner. The Termux runtime is never
            // touched by the capsule.
            if (runtimeController != null) {
                runtimeController.stop(true);
            } else {
                stopRuntimeService();
            }
        }
        if (web != null) {
            web.removeCallbacks(canonicalWatch);
        }
        runtimePort = RUNTIME_PORT;
        showBootPanel();
        loadRuntimeOrOffline();
    }

    private Intent settingsIntent(String target) {
        if ("accessibility".equals(target)) {
            return new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
        }
        if ("app".equals(target)) {
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName()));
        }
        if ("termux".equals(target)) {
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + TERMUX_PACKAGE));
        }
        if ("termux_api".equals(target)) {
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + TERMUX_API_PACKAGE));
        }
        if ("storage".equals(target)) {
            // The runtime and its files live in Termux; Android grants storage
            // to that app, so this opens the exact screen where the owner can
            // allow it. XGPT never asks for broad storage itself.
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + TERMUX_PACKAGE));
        }
        if ("battery".equals(target)) {
            return new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
        }
        if ("notifications".equals(target)) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                Intent intent = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                intent.putExtra(Settings.EXTRA_APP_PACKAGE, TERMUX_API_PACKAGE);
                return intent;
            }
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + TERMUX_API_PACKAGE));
        }
        if ("shizuku".equals(target)) {
            Intent launch = getPackageManager().getLaunchIntentForPackage(SHIZUKU_PACKAGE);
            if (launch == null) {
                launch = getPackageManager().getLaunchIntentForPackage(SHIZUKU_PACKAGE_LEGACY);
            }
            if (launch != null) {
                return launch;
            }
            return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + SHIZUKU_PACKAGE));
        }
        // Files app (DocumentsUI) via the standard APP_FILES category. No URI,
        // no content access and no result are passed back into the dashboard.
        return Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, Intent.CATEGORY_APP_FILES);
    }

    private boolean isRuntimeOrigin(Uri uri) {
        if (uri == null || !"http".equals(uri.getScheme())) {
            return false;
        }
        String host = uri.getHost();
        return (RUNTIME_HOST.equals(host) || RUNTIME_HOST_ALT.equals(host))
                && uri.getPort() == runtimePort;
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (web != null) {
            web.saveState(outState);
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        // Returning to the app: only act on a real STOPPED state (the runtime
        // was observed down). A start already in flight is CHECKING or
        // PROVISIONING and must not be duplicated. This is a visibility
        // boundary, not a watchdog loop, so a broken bundle cannot spin CPU.
        if (runtimeInstaller != null
                && runtimeInstaller.bundled()
                && "STOPPED".equals(connectionState)) {
            loadRuntimeOrOffline();
        }
    }

    @Override
    protected void onStop() {
        // The runtime deliberately lives with the app process, NOT with
        // visibility: backgrounding (switching to Chrome, Home, another app)
        // must never stop it. Stopping here was the original "app closes when
        // I enter Chrome" defect. The child is owned by RuntimeInstaller and
        // re-adopted through reuseCurrentRuntime() on the next launch; only a
        // genuinely unhealthy orphan is ever cleaned up (with /proc ownership
        // proof). Rotation keeps the process and the child alike.
        super.onStop();
    }

    @Override
    protected void onResume() {
        super.onResume();
        // Returning from Shizuku (or any other app) must refresh the honest
        // package-presence fact instead of showing a stale launch-time value.
        refreshShizukuStatus();
        if (web != null) {
            web.onResume();
            scheduleCanonicalWatch();
            // Always re-probe on resume. A WebView can still hold a live-origin
            // document after the runtime was stopped in the background, so
            // checking only the URL would trust a cached page as live.
            final String current = web.getUrl();
            new Thread(new Runnable() {
                @Override public void run() {
                    final boolean up = runtimeReachable(runtimeHome());
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (web == null) {
                                return;
                            }
                            boolean showingRuntime = current != null
                                    && current.startsWith(runtimeHome());
                            if (!up && showingRuntime) {
                                // A start requested by onStart/onCreate may
                                // still be booting; a probe that races it must
                                // not paint a live dashboard as dead.
                                String state = connectionState;
                                if ("CHECKING".equals(state)
                                        || "PROVISIONING".equals(state)) {
                                    return;
                                }
                                if ("LIVE".equals(state)) {
                                    // The server vanished while we were away
                                    // (child crashed or process reclaimed):
                                    // exactly one bounded recovery attempt on
                                    // return — never a watchdog loop.
                                    loadRuntimeOrOffline();
                                    return;
                                }
                                connectionState = "STOPPED";
                                connectionDetail = "health probe did not answer";
                                loadOffline("runtime-down", connectionDetail);
                            } else if (up && !showingRuntime) {
                                connectionState = "LIVE";
                                connectionDetail = "";
                                web.loadUrl(runtimeHome());
                            }
                        }
                    });
                }
            }, "xgpt-resume-probe").start();
        }
    }

    @Override
    protected void onPause() {
        if (web != null) {
            web.removeCallbacks(canonicalWatch);
            web.onPause();
        }
        super.onPause();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        // Destroy only the view. The runtime child must outlive a destroyed
        // Activity (the process may still be foregrounded by the runtime
        // service); stopping it here would close the dashboard on any activity
        // recreation. RuntimeInstaller remains the sole owner of the child.
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
