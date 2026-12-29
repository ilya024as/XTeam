package com.xgpt.os;

import android.content.Context;
import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Owns the APK's private Python runtime.
 *
 * The published product is the same XGPT backend, not a second one: the APK
 * ships the measured runtime bundle and extracts it into its own files
 * directory, then starts exactly one loopback server. No Termux path is used
 * for this mode. Lifecycle is deliberately conservative: stale processes are
 * killed only when their /proc cmdline proves they belong to this runtime, the
 * server is never restarted in a loop, and the child is stopped when the
 * activity is destroyed, so the phone cannot be kept hot by orphan runtimes.
 */
final class RuntimeInstaller {

    interface Progress {
        void update(String text);
    }

    static final String ZIP_ASSET = "runtime.zip";
    static final String VERSION_ASSET = "runtime.version";

    private static final String TAG = "XGPT";
    /**
     * Ports for this APK's own bundled child. 41813 is deliberately absent:
     * the canonical runtime belongs to the owner's checkout, and a capsule that
     * took 41813 during a `sv restart` window made the real service fail with
     * "address already in use" (observed live: the dashboard then served the
     * bundled runtime with its own empty database). The capsule is a fallback
     * view, never the owner of the canonical address, so it can always hand
     * back without a fight.
     */
    private static final int[] FALLBACK_PORTS = {41814, 41815};
    /**
     * Localhost health probes were 800 ms, which is fine for an idle server and
     * too short for a phone that is throttling or busy streaming. Observed
     * live: a probe timed out, the capsule started a bundled runtime on 41814
     * while the real runtime was healthy on 41813, and the owner saw the wrong
     * dashboard. Generous timeouts make a slow answer wait, not demote.
     */
    private static final int PROBE_CONNECT_MS = 2500;
    private static final int PROBE_READ_MS = 3000;
    /** The single canonical dashboard of the product; the capsule is a view. */
    private static final int CANONICAL_PORT = 41813;
    private static final long HEALTH_TIMEOUT_MS = 90_000L;

    private final Context context;
    private final File root;
    private final File home;
    private final File pidFile;
    private final File portFile;
    private final Object lock = new Object();

    private volatile Process process;
    private volatile int port = 0;

    RuntimeInstaller(Context context) {
        this.context = context.getApplicationContext();
        this.root = new File(context.getFilesDir(), "runtime");
        this.home = new File(root, "home");
        this.pidFile = new File(root, "runtime.pid");
        this.portFile = new File(root, "runtime.port");
    }

    boolean bundled() {
        try (InputStream ignored = context.getAssets().open(ZIP_ASSET)) {
            return true;
        } catch (IOException missing) {
            return false;
        }
    }

    int port() {
        return port;
    }

    /** True only while this installer owns a live child process. */
    boolean isRunning() {
        Process child = process;
        if (child == null) {
            return false;
        }
        try {
            return child.isAlive();
        } catch (Exception gone) {
            return false;
        }
    }

    /** Ensure exactly one healthy runtime and return the port this app shows. */
    int ensureStarted(Progress progress) throws IOException {
        return ensureStarted(progress, true);
    }

    /**
     * Ensure exactly one healthy runtime and return the port this app shows.
     *
     * <p>{@code allowCanonical=false} is the app-owned mode: the bundled
     * runtime may neither adopt nor wait for the Termux runtime, because the
     * owner asked this app to be its own runtime and a silent adoption would
     * swap the database under them.
     */
    int ensureStarted(Progress progress, boolean allowCanonical) throws IOException {
        synchronized (lock) {
            // The product rule is one runtime: the capsule is a view on the
            // owner's canonical dashboard (127.0.0.1:41813). If that runtime
            // is already up, adopting it is correct even when this APK also
            // carries a bundled copy — otherwise the phone showed an old
            // dashboard from a second backend while the real one answered
            // on 41813 (observed live: 41813 and 41814 both healthy).
            if (allowCanonical && adoptCanonical(progress)) {
                return port;
            }
            if (reuseCurrentRuntime()) {
                return port;
            }
            // A canonical runtime that is merely restarting (runit, autoupdate,
            // an owner rebuild) is not an absent runtime. Bounded wait first,
            // so a two-second gap cannot demote the real dashboard to a
            // fallback child with a different database.
            if (allowCanonical && awaitCanonical(progress)) {
                return port;
            }
            provision(progress);
            stopStale();
            File log = new File(root, "server.log");
            IOException last = null;
            for (int candidate : FALLBACK_PORTS) {
                if (portOpen(candidate)) {
                    last = new IOException("port " + candidate + " is already in use");
                    continue;
                }
                progress.update("راه‌اندازی رانتایم داخلی روی پورت " + candidate + "…");
                Process child = startChild(candidate, log);
                process = child;
                port = candidate;
                writeText(pidFile, String.valueOf(pidOf(child)));
                writeText(portFile, String.valueOf(candidate));
                if (waitHealthy(candidate, child, progress)) {
                    // Last look: if the owner's runtime came back while this
                    // child booted, adopt it and stop the child. Two backends
                    // on one phone is never the intended outcome.
                    if (allowCanonical && canonicalHealthy(CANONICAL_PORT)) {
                        stopChild(child);
                        process = null;
                        port = 0;
                        deleteQuietly(pidFile);
                        deleteQuietly(portFile);
                        if (adoptCanonical(progress)) return port;
                    }
                    return candidate;
                }
                stopChild(child);
                process = null;
                port = 0;
                deleteQuietly(pidFile);
                deleteQuietly(portFile);
                last = new IOException("رانتایم داخلی بالا نیامد: " + tail(log));
            }
            throw last == null ? new IOException("هیچ پورت آزادی برای رانتایم داخلی نبود")
                    : last;
        }
    }

    /** Start from the offline card without re-extracting when already provisioned. */
    int restart(Progress progress) throws IOException {
        synchronized (lock) {
            stop();
            return ensureStarted(progress);
        }
    }

    /**
     * Stream the reviewed, secret-free project snapshot that the in-app Linux
     * setup publishes for the container: the already-extracted copy first, or
     * the same entry straight out of the shipped runtime.zip when extraction
     * has not run yet. The APK carries no top-level assets/project.tar.gz.
     */
    InputStream openProjectSnapshot() throws IOException {
        File snapshot = new File(root, "app/project.tar.gz");
        if (snapshot.isFile()) {
            return new FileInputStream(snapshot);
        }
        ZipInputStream zip = new ZipInputStream(context.getAssets().open(ZIP_ASSET));
        ZipEntry entry;
        while ((entry = zip.getNextEntry()) != null) {
            if ("app/project.tar.gz".equals(entry.getName())) {
                return zip; // the caller closes the archive with the entry open
            }
        }
        zip.close();
        throw new IOException("project snapshot missing from runtime bundle");
    }

    /** Single-use sign-in token written by standalone.py, or "" when absent. */
    String takeHandoffToken() {
        File file = new File(root, "handoff.txt");
        try {
            String token = readText(file).trim();
            deleteQuietly(file);
            return token;
        } catch (IOException missing) {
            return "";
        }
    }

    /** Stop only the child this object owns plus stale children of this runtime. */
    void stop() {
        synchronized (lock) {
            Process child = process;
            process = null;
            port = 0;
            if (child != null) {
                stopChild(child);
            }
            stopStale();
            deleteQuietly(pidFile);
            deleteQuietly(portFile);
        }
    }

    // ---------------------------------------------------------------- provision

    private void provision(Progress progress) throws IOException {
        String version = assetVersion();
        File marker = new File(root, ".ready");
        if (marker.isFile() && version.equals(readText(marker).trim())) {
            return;
        }
        progress.update("استخراج رانتایم داخلی XGPT برای اولین اجرا…");
        wipeRuntimeFiles();
        home.mkdirs();
        int files = 0;
        try (ZipInputStream zip = new ZipInputStream(context.getAssets().open(ZIP_ASSET))) {
            ZipEntry entry;
            byte[] buffer = new byte[64 * 1024];
            while ((entry = zip.getNextEntry()) != null) {
                File target = safeTarget(entry.getName());
                if (entry.isDirectory()) {
                    target.mkdirs();
                    continue;
                }
                File parent = target.getParentFile();
                if (parent != null) {
                    parent.mkdirs();
                }
                try (OutputStream out = new FileOutputStream(target)) {
                    int read;
                    while ((read = zip.read(buffer)) > 0) {
                        out.write(buffer, 0, read);
                    }
                }
                files++;
                if (files % 400 == 0) {
                    progress.update("استخراج رانتایم داخلی… " + files + " فایل");
                }
            }
        }
        File python = new File(root, "bin/python3");
        if (!python.isFile()) {
            throw new IOException("runtime bundle has no bin/python3");
        }
        makeExecutable(python);
        File bin = new File(root, "bin");
        File[] tools = bin.listFiles();
        if (tools != null) {
            for (File tool : tools) {
                makeExecutable(tool);
            }
        }
        writeText(marker, version + "\n");
        progress.update("رانتایم داخلی آماده شد (" + files + " فایل).");
    }

    private File safeTarget(String name) throws IOException {
        File target = new File(root, name);
        String canonicalRoot = root.getCanonicalPath() + File.separator;
        if (!target.getCanonicalPath().startsWith(canonicalRoot)) {
            throw new IOException("unsafe runtime entry: " + name);
        }
        return target;
    }

    private String assetVersion() {
        try {
            try (InputStream in = context.getAssets().open(VERSION_ASSET)) {
                return readStream(in).trim();
            }
        } catch (IOException missing) {
            return "1";
        }
    }

    private void wipeRuntimeFiles() {
        File[] entries = root.listFiles();
        if (entries == null) {
            return;
        }
        for (File entry : entries) {
            if (entry.equals(home)) {
                continue; // user data and database survive a runtime upgrade
            }
            deleteTree(entry);
        }
    }

    // ------------------------------------------------------------------- child

    private Process startChild(int candidate, File log) throws IOException {
        File python = new File(root, "bin/python3");
        File script = new File(root, "app/standalone.py");
        File tmp = new File(root, "tmp");
        tmp.mkdirs();
        home.mkdirs();
        // targetSdk >= 29 forbids execve() from the app's writable data dir.
        // nativeLibraryDir is the one location the framework keeps executable;
        // the interpreter ships there as libxgptpython.so and is entered via
        // the system linker. Older devices (or a Termux-only build without the
        // native entry) still use the extracted interpreter directly.
        File nativePython = new File(
                context.getApplicationInfo().nativeLibraryDir, "libxgptpython.so");
        ProcessBuilder builder;
        if (nativePython.isFile() && new File("/system/bin/linker64").isFile()) {
            builder = new ProcessBuilder(
                    "/system/bin/linker64", nativePython.getAbsolutePath(),
                    script.getAbsolutePath());
            Log.i(TAG, "embedded python via linker64: " + nativePython);
        } else {
            builder = new ProcessBuilder(python.getAbsolutePath(), script.getAbsolutePath());
            Log.i(TAG, "embedded python extracted: " + python);
        }
        builder.directory(root);
        builder.redirectErrorStream(true);
        builder.environment().put("HOME", home.getAbsolutePath());
        builder.environment().put("TMPDIR", tmp.getAbsolutePath());
        builder.environment().put("XGPT_DATA_DIR",
                new File(home, ".local/share/xgpt-os").getAbsolutePath());
        builder.environment().put("XGPT_HANDOFF_FILE",
                new File(root, "handoff.txt").getAbsolutePath());
        builder.environment().put("STANDALONE_PORT", String.valueOf(candidate));
        builder.environment().put("PYTHONHOME", root.getAbsolutePath());
        builder.environment().put("PYTHONPATH",
                new File(root, "app").getAbsolutePath()
                        + File.pathSeparator
                        + new File(root, "lib/python3.14/site-packages").getAbsolutePath());
        builder.environment().put("LD_LIBRARY_PATH", new File(root, "lib").getAbsolutePath());
        builder.environment().put("PATH",
                new File(root, "bin").getAbsolutePath() + ":/system/bin");
        builder.environment().put("LANG", "C.UTF-8");
        builder.environment().put("PYTHONUNBUFFERED", "1");
        // Tell the canonical backend it is running inside the capsule, so the
        // Environment tab stops reporting a writable Linux host that does not
        // exist. The confined shell is exposed only after the owner has
        // enabled the advanced permission scope.
        builder.environment().put("XGPT_CAPSULE", "1");
        boolean advanced = context.getSharedPreferences("xgpt-capsule", android.content.Context.MODE_PRIVATE)
                .getBoolean("advanced_shizuku", false);
        if (advanced) {
            builder.environment().put("XGPT_ENABLE_SHELL_EXEC", "1");
        }
        Process child = builder.start();
        pump(child, log);
        return child;
    }

    private boolean waitHealthy(int candidate, Process child, Progress progress)
            throws IOException {
        long deadline = System.currentTimeMillis() + HEALTH_TIMEOUT_MS;
        while (System.currentTimeMillis() < deadline) {
            if (!child.isAlive()) {
                return false;
            }
            if (healthy(candidate)) {
                return true;
            }
            try {
                Thread.sleep(400);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return false;
    }

    /**
     * Give the canonical address back as soon as the owner's runtime returns.
     *
     * Called while the app is resumed. When this app is already on the
     * canonical port there is nothing to do; when it is running its own
     * fallback child, the child is stopped first (our process only) and the
     * WebView is pointed at the canonical runtime. That keeps exactly one
     * backend alive and returns the owner to the real database.
     *
     * @return the port this app should show now
     */
    int yieldToCanonical() {
        synchronized (lock) {
            if (port == CANONICAL_PORT) {
                return port;
            }
            if (!canonicalHealthy(CANONICAL_PORT)) {
                return port;
            }
            stop();
            port = CANONICAL_PORT;
            deleteQuietly(pidFile); // that process belongs to the owner
            try {
                writeText(portFile, String.valueOf(port));
            } catch (IOException ignored) {
                // The port file is a hint for the next launch, not ownership.
            }
            return port;
        }
    }

    private boolean awaitCanonical(Progress progress) throws IOException {
        // A restart window (runit, autoupdate, owner rebuild) is seconds, not
        // milliseconds. Waiting here is always better than showing a second
        // backend with a different database.
        for (int attempt = 0; attempt < 10; attempt++) {
            if (attempt > 0) progress.update("منتظر رانتایم اصلی XGPT روی 41813…");
            if (canonicalHealthy(CANONICAL_PORT)) {
                return adoptCanonical(progress);
            }
            try {
                Thread.sleep(1500L);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return false;
    }

    /**
     * Adopt the owner's canonical runtime at 127.0.0.1:41813 when it is a
     * healthy XGPT service. Identity matters: a 200 from some other local
     * server must never be rendered as XGPT, and our own bundled child is
     * stopped so the device cannot end up with two backends at once.
     */
    private boolean adoptCanonical(Progress progress) throws IOException {
        if (!canonicalHealthy(CANONICAL_PORT)) {
            return false;
        }
        stop();
        port = CANONICAL_PORT;
        writeText(portFile, String.valueOf(port));
        deleteQuietly(pidFile); // that process belongs to the owner, not this app
        progress.update("اتصال به رانتایم اصلی XGPT روی پورت " + port + "…");
        return true;
    }

    /**
     * A 200 is not enough: the body must be this product, and healthy.
     *
     * `Proxy.NO_PROXY` is essential, not defensive. This phone runs a VPN whose
     * active network advertises an HTTP proxy on 127.0.0.1:10808; the default
     * `HttpURLConnection` proxy selector then sent a request to *our own*
     * localhost runtime through that proxy, which never answered, so every
     * probe timed out (observed live: `runtime probe: SocketTimeoutException`
     * while `curl 127.0.0.1:41813` answered in 7 ms). Localhost must never
     * leave the device.
     */
    private static boolean canonicalHealthy(int candidate) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(
                    "http://127.0.0.1:" + candidate + "/api/v1/health").openConnection(Proxy.NO_PROXY);
            connection.setConnectTimeout(PROBE_CONNECT_MS);
            connection.setReadTimeout(PROBE_READ_MS);
            connection.setUseCaches(false);
            if (connection.getResponseCode() != 200) {
                return false;
            }
            StringBuilder body = new StringBuilder();
            try (InputStream stream = connection.getInputStream()) {
                byte[] buffer = new byte[1024];
                int read;
                while ((read = stream.read(buffer)) > 0 && body.length() < 4096) {
                    body.append(new String(buffer, 0, read, StandardCharsets.UTF_8));
                }
            }
            String json = body.toString().replace(" ", "");
            return json.contains("\"service\":\"xgpt-os\"")
                    && json.contains("\"status\":\"ok\"");
        } catch (Exception down) {
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private boolean reuseCurrentRuntime() {
        try {
            int savedPort = Integer.parseInt(readText(portFile).trim());
            int savedPid = Integer.parseInt(readText(pidFile).trim());
            if (processAlive(savedPid) && ownsRuntime(savedPid) && healthy(savedPort)) {
                port = savedPort;
                return true;
            }
        } catch (Exception ignored) {
            // no reusable runtime; fall through to a clean start
        }
        return false;
    }

    private void stopStale() {
        try {
            int saved = Integer.parseInt(readText(pidFile).trim());
            killOwned(saved);
        } catch (Exception ignored) {
            // no pid file
        }
        File proc = new File("/proc");
        File[] entries = proc.listFiles();
        if (entries == null) {
            return;
        }
        for (File entry : entries) {
            String name = entry.getName();
            if (!name.matches("[0-9]+")) {
                continue;
            }
            int pid;
            try {
                pid = Integer.parseInt(name);
            } catch (NumberFormatException bad) {
                continue;
            }
            if (pid == android.os.Process.myPid()) {
                continue;
            }
            if (ownsRuntime(pid)) {
                killOwned(pid);
            }
        }
    }

    private boolean ownsRuntime(int pid) {
        try {
            String cmdline = readText(new File("/proc/" + pid + "/cmdline")).replace('\0', ' ');
            if (!cmdline.contains(root.getAbsolutePath() + "/app/standalone.py")) {
                return false;
            }
            String status = readText(new File("/proc/" + pid + "/status"));
            String uidLine = null;
            for (String line : status.split("\n")) {
                if (line.startsWith("Uid:")) {
                    uidLine = line;
                    break;
                }
            }
            if (uidLine == null) {
                return false;
            }
            String[] parts = uidLine.trim().split("\\s+");
            return parts.length > 1
                    && Integer.parseInt(parts[1]) == android.os.Process.myUid();
        } catch (Exception unavailable) {
            return false;
        }
    }

    private void killOwned(int pid) {
        if (pid <= 0 || !processAlive(pid) || !ownsRuntime(pid)) {
            return;
        }
        try {
            android.os.Process.killProcess(pid);
            Log.i(TAG, "stopped stale in-app runtime pid=" + pid);
        } catch (Exception denied) {
            Log.w(TAG, "could not stop stale runtime pid=" + pid);
        }
    }

    private static boolean processAlive(int pid) {
        if (pid <= 0) {
            return false;
        }
        File proc = new File("/proc/" + pid);
        if (!proc.isDirectory()) {
            return false;
        }
        // A zombie still has a /proc/<pid> directory but is not a runtime.
        try {
            String stat = readText(new File(proc, "stat"));
            int close = stat.lastIndexOf(')');
            if (close > 0 && close + 2 < stat.length() && stat.charAt(close + 2) == 'Z') {
                return false;
            }
        } catch (IOException ignored) {
            // fall through: ownership check still verifies cmdline + uid
        }
        return true;
    }

    private static int pidOf(Process child) {
        try {
            java.lang.reflect.Field field = child.getClass().getDeclaredField("pid");
            field.setAccessible(true);
            return field.getInt(child);
        } catch (Exception unavailable) {
            return -1;
        }
    }

    private static void stopChild(Process child) {
        try {
            child.destroy();
            for (int i = 0; i < 30 && child.isAlive(); i++) {
                Thread.sleep(100);
            }
            if (child.isAlive()) {
                int pid = pidOf(child);
                child.destroy();
                if (pid > 0) {
                    try {
                        android.os.Process.killProcess(pid);
                    } catch (Exception ignored) {
                        // already gone or not ours
                    }
                }
            }
        } catch (Exception ignored) {
            // best effort; stale scan runs next
        }
    }

    // ------------------------------------------------------------------- health

    static boolean healthy(int candidate) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(
                    "http://127.0.0.1:" + candidate + "/api/v1/health").openConnection(Proxy.NO_PROXY);
            connection.setConnectTimeout(PROBE_CONNECT_MS);
            connection.setReadTimeout(PROBE_READ_MS);
            connection.setUseCaches(false);
            return connection.getResponseCode() == 200;
        } catch (Exception down) {
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private static boolean portOpen(int candidate) {
        Socket socket = new Socket();
        try {
            socket.connect(new InetSocketAddress("127.0.0.1", candidate), 300);
            return true;
        } catch (IOException closed) {
            return false;
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
                // nothing to do
            }
        }
    }

    // -------------------------------------------------------------------- files

    private static String readText(File file) throws IOException {
        try (InputStream in = new FileInputStream(file)) {
            return readStream(in);
        }
    }

    private static String readStream(InputStream in) throws IOException {
        byte[] buffer = new byte[8192];
        StringBuilder text = new StringBuilder();
        int read;
        while ((read = in.read(buffer)) > 0) {
            text.append(new String(buffer, 0, read, StandardCharsets.UTF_8));
        }
        return text.toString();
    }

    private static void writeText(File file, String text) throws IOException {
        File parent = file.getParentFile();
        if (parent != null) {
            parent.mkdirs();
        }
        try (OutputStream out = new FileOutputStream(file)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private static void makeExecutable(File file) {
        file.setReadable(true, true);
        file.setExecutable(true, true);
    }

    private static void deleteQuietly(File file) {
        if (file != null) {
            file.delete();
        }
    }

    private static void deleteTree(File file) {
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children != null) {
                for (File child : children) {
                    deleteTree(child);
                }
            }
        }
        file.delete();
    }

    private static void pump(final Process child, final File log) {
        Thread thread = new Thread(new Runnable() {
            @Override public void run() {
                try (InputStream in = child.getInputStream();
                     FileOutputStream out = new FileOutputStream(log, true)) {
                    byte[] buffer = new byte[8192];
                    int read;
                    while ((read = in.read(buffer)) > 0) {
                        out.write(buffer, 0, read);
                    }
                } catch (IOException ignored) {
                    // the child is gone; waitHealthy observes the exit
                }
            }
        }, "xgpt-runtime-log");
        thread.setDaemon(true);
        thread.start();
    }

    private static String tail(File log) {
        try {
            String text = readText(log);
            int start = Math.max(0, text.length() - 1800);
            return text.substring(start).replace('\n', ' ').trim();
        } catch (IOException missing) {
            return "no log";
        }
    }
}
