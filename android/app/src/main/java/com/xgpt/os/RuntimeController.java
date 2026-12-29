package com.xgpt.os;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.util.Log;

import java.io.IOException;

/**
 * Single application-scoped owner of the XGPT runtime process.
 *
 * <p>Responsibilities:
 * <ul>
 *   <li>one runtime per app process (single instance, singleton controller);</li>
 *   <li>explicit state machine: STOPPED → STARTING → RUNNING / DEGRADED / FAILED;</li>
 *   <li>health watchdog with bounded crash recovery (exponential backoff,
 *       capped attempts per window) for the app-owned child;</li>
 *   <li>honest status for the Activity/WebView — never a guessed RUNNING;</li>
 *   <li>optional always-on mode: foreground service is sticky and a boot
 *       receiver may re-arm it; default behavior is restart on next open.</li>
 * </ul>
 *
 * <p>The controller does not adopt foreign runtimes and never starts a second
 * process while the owned child is alive.
 */
final class RuntimeController {

    static final String STATE_STOPPED = "STOPPED";
    static final String STATE_STARTING = "STARTING";
    static final String STATE_RUNNING = "RUNNING";
    static final String STATE_DEGRADED = "DEGRADED";
    static final String STATE_FAILED = "FAILED";

    static final String PREFS = "xgpt-capsule";
    static final String PREF_ALWAYS_ON = "always_on";
    static final String PREF_RUNTIME_MODE = "runtime_mode";
    static final String MODE_BUNDLED = "bundled";
    static final String MODE_EXTERNAL = "external";

    private static final String TAG = "XGPT";
    private static final int MAX_RESTARTS = 3;
    private static final long RESTART_WINDOW_MS = 10 * 60 * 1000L;
    private static final long WATCH_INTERVAL_MS = 5_000L;

    private static volatile RuntimeController instance;

    private final Context context;
    private final RuntimeInstaller installer;
    private final Object lock = new Object();

    private volatile String state = STATE_STOPPED;
    private volatile String detail = "";
    private volatile int port = 0;
    private volatile boolean userStopped = false;
    private volatile boolean monitoring = false;
    private volatile boolean allowCanonical = true;
    private Thread monitor;
    private int restarts = 0;
    private long restartWindowStart = 0L;

    private RuntimeController(Context context) {
        this.context = context.getApplicationContext();
        this.installer = new RuntimeInstaller(this.context);
    }

    static RuntimeController get(Context context) {
        RuntimeController local = instance;
        if (local == null) {
            synchronized (RuntimeController.class) {
                local = instance;
                if (local == null) {
                    local = new RuntimeController(context);
                    instance = local;
                }
            }
        }
        return local;
    }

    RuntimeInstaller installer() {
        return installer;
    }

    boolean bundled() {
        return installer.bundled();
    }

    String state() {
        return state;
    }

    String detail() {
        return detail;
    }

    int port() {
        return port;
    }

    boolean alwaysOn() {
        return prefs().getBoolean(PREF_ALWAYS_ON, false);
    }

    void setAlwaysOn(boolean enabled) {
        prefs().edit().putBoolean(PREF_ALWAYS_ON, enabled).apply();
        if (enabled) {
            startRuntimeService();
        } else {
            stopRuntimeService();
        }
    }

    boolean isAppOwnedMode() {
        String mode = prefs().getString(PREF_RUNTIME_MODE, "auto");
        return !MODE_EXTERNAL.equals(mode);
    }

    private SharedPreferences prefs() {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /**
     * Ensure exactly one healthy runtime and start supervision.
     *
     * @param progress optional UI progress callback
     * @param allowCanonical whether adopting an explicitly selected external
     *                       canonical runtime is allowed (auto mode)
     */
    int start(RuntimeInstaller.Progress progress, boolean allowCanonical)
            throws IOException {
        synchronized (lock) {
            this.allowCanonical = allowCanonical;
            if (STATE_RUNNING.equals(state) && installer.isRunning() && installer.port() > 0) {
                return installer.port();
            }
            userStopped = false;
            state = STATE_STARTING;
            detail = "";
            final RuntimeInstaller.Progress relay = progress;
            try {
                int chosen = installer.ensureStarted(new RuntimeInstaller.Progress() {
                    @Override public void update(String text) {
                        detail = text == null ? "" : text;
                        if (relay != null) {
                            relay.update(text);
                        }
                    }
                }, allowCanonical);
                port = chosen;
                if (installer.isRunning()) {
                    state = STATE_RUNNING;
                } else {
                    // Adopted owner's canonical runtime or healthy orphan.
                    state = STATE_RUNNING;
                }
                detail = "";
                startMonitorLocked();
                if (installer.isRunning()) {
                    // App-owned child: hold foreground importance so Android
                    // does not trim the phantom process.
                    startRuntimeService();
                } else {
                    // Adopted external runtime: this app has no child to keep
                    // important, so its own notification must not linger.
                    stopRuntimeService();
                }
                return chosen;
            } catch (IOException error) {
                port = installer.port();
                state = STATE_FAILED;
                detail = error.getMessage() == null
                        ? "runtime start failed" : error.getMessage();
                throw error;
            }
        }
    }

    /** Explicit stop requested by the owner/mode switch; watchdog stays off. */
    void stop(boolean byUser) {
        synchronized (lock) {
            monitoring = false;
            if (byUser) {
                userStopped = true;
            }
            Thread watcher = monitor;
            monitor = null;
            if (watcher != null) {
                watcher.interrupt();
            }
            installer.stop();
            port = 0;
            state = STATE_STOPPED;
            detail = "";
            stopRuntimeService();
        }
    }

    /** Current honest snapshot for the WebView bridge. */
    String snapshot() {
        return state + "|" + port + "|" + detail;
    }

    /**
     * Start used by the boot receiver / sticky service restart. Runs off the
     * main thread and starts the foreground service first.
     */
    void requestBackgroundStart(final String reason) {
        if (!bundled() || !isAppOwnedMode()) {
            return;
        }
        startRuntimeService();
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    boolean allow = !MODE_BUNDLED.equals(
                            prefs().getString(PREF_RUNTIME_MODE, "auto"));
                    start(null, allow);
                    Log.i(TAG, "runtime background start ok via " + reason + " port=" + port);
                } catch (Exception error) {
                    Log.e(TAG, "runtime background start failed via " + reason + ": " + error);
                    stopRuntimeService();
                }
            }
        }, "xgpt-bg-start").start();
    }

    // ------------------------------------------------------------ supervision

    private void startMonitorLocked() {
        monitoring = true;
        restartWindowStart = System.currentTimeMillis();
        restarts = 0;
        if (monitor != null && monitor.isAlive()) {
            return;
        }
        monitor = new Thread(new Runnable() {
            @Override public void run() {
                watchLoop();
            }
        }, "xgpt-runtime-watchdog");
        monitor.setDaemon(true);
        monitor.start();
    }

    private void watchLoop() {
        while (monitoring) {
            try {
                Thread.sleep(WATCH_INTERVAL_MS);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return;
            }
            if (!monitoring) {
                return;
            }
            try {
                observeOnce();
            } catch (Exception error) {
                Log.w(TAG, "runtime watchdog observation: " + error);
            }
        }
    }

    private void observeOnce() {
        final int currentPort = port;
        final boolean owned = installer.isRunning();
        final boolean healthy = currentPort > 0 && RuntimeInstaller.healthy(currentPort);

        if (owned) {
            if (healthy) {
                if (!STATE_RUNNING.equals(state)) {
                    state = STATE_RUNNING;
                    detail = "";
                }
                return;
            }
            if (installer.isRunning()) {
                state = STATE_DEGRADED;
                detail = "رانتایم زنده است اما پاسخ سلامت ندارد";
                return;
            }
            recoverAfterCrash("پردازش رانتایم به‌طور غیرمنتظره متوقف شد");
            return;
        }

        // No owned child: either adopted canonical runtime or nothing.
        synchronized (lock) {
            if (userStopped) {
                return;
            }
        }
        if (healthy) {
            if (!STATE_RUNNING.equals(state)) {
                state = STATE_RUNNING;
                detail = "";
            }
        } else if (STATE_RUNNING.equals(state) || STATE_DEGRADED.equals(state)) {
            state = STATE_DEGRADED;
            detail = "رانتایم خارجی در دسترس نیست";
            if (allowCanonical && !STATE_STARTING.equals(state)) {
                // Never spawn a duplicate child silently: report DEGRADED and
                // let the next user action or app open decide.
                Log.i(TAG, "canonical runtime became unreachable; reporting DEGRADED");
            }
        }
    }

    private void recoverAfterCrash(String why) {
        int attempt;
        long backoffMs;
        synchronized (lock) {
            if (userStopped || !monitoring) {
                return;
            }
            long now = System.currentTimeMillis();
            if (now - restartWindowStart > RESTART_WINDOW_MS) {
                restartWindowStart = now;
                restarts = 0;
            }
            if (restarts >= MAX_RESTARTS) {
                state = STATE_FAILED;
                detail = why + " — سقف راه‌اندازی مجدد در ۱۰ دقیقه پر شد";
                Log.e(TAG, "runtime crash loop capped: " + why);
                return;
            }
            restarts++;
            attempt = restarts;
            backoffMs = 1000L * (1L << Math.min(3, attempt - 1));
            state = STATE_STARTING;
            detail = why + " — تلاش بازیابی " + attempt + "/" + MAX_RESTARTS;
            Log.w(TAG, "runtime recovery scheduled attempt=" + attempt + " backoff=" + backoffMs);
        }
        try {
            Thread.sleep(backoffMs);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return;
        }
        synchronized (lock) {
            if (userStopped || !monitoring) {
                return;
            }
        }
        try {
            int chosen = installer.ensureStarted(new RuntimeInstaller.Progress() {
                @Override public void update(String text) {
                    detail = text == null ? "" : text;
                }
            }, allowCanonical && !MODE_BUNDLED.equals(
                    prefs().getString(PREF_RUNTIME_MODE, "auto")));
            synchronized (lock) {
                port = chosen;
                state = STATE_RUNNING;
                detail = "";
            }
            Log.i(TAG, "runtime recovered on port " + chosen);
        } catch (IOException error) {
            synchronized (lock) {
                state = STATE_FAILED;
                detail = "بازیابی رانتایم ناموفق بود: " + error.getMessage();
            }
            Log.e(TAG, "runtime recovery failed: " + error);
        }
    }

    // ------------------------------------------------------------ FGS helpers

    private void startRuntimeService() {
        try {
            Intent service = new Intent(context, XgptRuntimeService.class);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(service);
            } else {
                context.startService(service);
            }
        } catch (Exception denied) {
            Log.w(TAG, "runtime importance service: " + denied);
        }
    }

    private void stopRuntimeService() {
        try {
            context.stopService(new Intent(context, XgptRuntimeService.class));
        } catch (Exception ignored) {
            // nothing to stop
        }
    }
}
