# XGPT Standalone Capsule (`com.xgpt.os`)

A minimal, security-bound Android app that renders the **canonical XGPT
dashboard** served by the local runtime at `http://127.0.0.1:41813`. It adds
no second backend, no second dashboard and no competing runtime: the app is a
*view* on the product that already exists in this repository.

## What it is (and is not)

| | |
|---|---|
| ✅ Does | Ship and run the canonical XGPT backend inside its own private storage, open the same dashboard, survive rotation, hand external links to the system browser, show a Persian self-healing card, stop its server when not visible |
| ❌ Does not | Ship a second backend or second UI, store credentials, bypass `ExecutionGateway` / `PolicyEngine` / `ApprovalManager`, or keep a background server running while the app is closed |

## Standalone runtime (default)

The APK is self-contained. `android/bundle_runtime.sh` produces
`assets/runtime.zip` from the **same verified environment** used by Termux:

- `bin/python3` (relocated CPython) and its stdlib;
- the exact runtime dependencies from `Core/.venv` (test tooling removed);
- `app/xgpt_os` — the canonical backend;
- `app/frontend/dist` — the one existing dashboard;
- every shared library those ELF files need.

`RuntimeInstaller.java` extracts that archive into `filesDir/runtime` on first
launch (or when `runtime.version` changes), preserves `runtime/home` across
upgrades, starts exactly one loopback server for the app-owned child on the
first free port of 41814–41815, waits up to 90 s for `/api/v1/health`, and
opens the dashboard with a single-use `#handoff=` token in the URL fragment.
Port 41813 is the canonical Termux/host address and is only adopted in
`auto`/`external` mode after a verified XGPT health probe; bundled mode never
spawns on top of a healthy 41813 runtime. The token never reaches the server
logs; the dashboard exchanges it once for an HttpOnly cookie.

Lifecycle is owned by `XgptApplication` → `RuntimeController` (one instance
per app process), not by the Activity. `onStop` and `onDestroy` never stop the
server — switching to Chrome, pressing Home, or activity recreation keeps the
dashboard running. `RuntimeController` implements an explicit state machine
(`STOPPED → STARTING → RUNNING / DEGRADED / FAILED`): it reuses a healthy owned
child from `runtime.pid`/`runtime.port`, reaps stale children only when
`/proc/<pid>/cmdline` points at this runtime's `standalone.py` **and**
`/proc/<pid>/status` shows the app's own uid (zombies are rejected), and
supervises the child with a 5 s health watchdog. An unexpected child exit is
recovered with bounded exponential backoff (max 3 restarts per 10 minutes),
then reported as `FAILED` instead of looping. Adopted external runtimes are
health-monitored and reported `DEGRADED` if they disappear — the app never
spawns a duplicate child silently.

Because Android 12+ kills forked children of *cached* apps as "phantom
processes", the capsule holds a silent foreground service
(`XgptRuntimeService`, type `specialUse`) only while the app-owned child is
alive. Default behaviour is restart on next app open (non-sticky FGS). An
explicit opt-in **always-on** preference (`always_on`, exposed to the WebView
via `XgptRuntime.alwaysOn()/setAlwaysOn()`) makes the service `START_STICKY`
and allows `BootReceiver` to re-arm the runtime after boot/package-replace;
it is off by default and never applies to external mode.

`runtime.zip` and `runtime.version` are generated artifacts and are
git-ignored. `build_apk.sh` rebuilds them automatically when missing or
older than `Core/xgpt_os` / `Core/frontend/dist`. Bundle hygiene is enforced
by `verify_apk.sh --require-runtime`: no `.env`, keystores, `.git`,
`__pycache__`, `.pyc/.pyo` or handoff files inside the shipped runtime or the
project snapshot. The embedded bundle must not be treated as current until
rebuilt from the current tree (`builder/build_xgpt.sh` stages it in cache).

## Security boundaries

- WebView loads **only** loopback (`127.0.0.1` / `localhost`) on the
  runtime's chosen port (41813–41815); any other origin is opened in the
  system browser, never rendered in-app.
- File / content / universal access from the page is disabled.
- Cleartext is permitted **only** to loopback via
  `res/xml/network_security_config.xml`; every other host must use TLS.
- Mixed content is refused (`MIXED_CONTENT_NEVER_ALLOW`).
- `allowBackup=false` so the capsule never exports app data.

## Build (Termux, reproducible)

```bash
# recommended: persistent, non-overwriting builder flow (see builder/README.md)
bash android/builder/build_environment.sh
bash android/builder/verify_toolchain.sh
bash android/builder/build_xgpt.sh
bash android/builder/deliver_to_downloads.sh

# or the original canonical entry point (writes app/build/outputs/xgpt.apk)
cd android && ./build_apk.sh
# → app/build/outputs/xgpt.apk   (zipaligned, v2+v3 signed, debug key)
```

`build_xgpt.sh` upgrades the same canonical `build_apk.sh` pipeline: it stages
a fresh runtime bundle in the cache (leaving the old assets untouched), writes
a uniquely named APK, verifies source-to-artifact content, and refuses to
overwrite an existing artifact. `bundle_runtime.sh` can still be run alone
after backend/dashboard changes; `build_apk.sh` does it automatically when the
bundle is stale.

The script prints `BUILD OK` and the package badging on success. The
compile-time `android.jar` is expected at
`$HOME/.local/opt/android-sdk/platforms/android-34/android.jar` (override with
`XGPT_ANDROID_SDK`); `android/builder/build_environment.sh` installs the
checksum-verified Robolectric API-34 artifact when the official SDK host is
unreachable. The `aapt package -m -J` step generates `R.java` locally for
`javac`.

### Why a hand-rolled pipeline instead of `gradle assembleDebug`?

`dl.google.com` — the host for the Android SDK and the Android Gradle
Plugin — is unreachable from this device (verified: HTTP 404 for the
repository index, with and without a browser User-Agent). AGP therefore
cannot provision `build-tools` or `platforms` here.

The standard Gradle module files are still present
(`settings.gradle.kts`, `build.gradle.kts`, `app/build.gradle.kts`,
`gradle/wrapper/gradle-wrapper.properties`) so the project opens normally in
Android Studio on a machine with SDK access. The Termux pipeline uses the
same sources with the tools already installed:

| step | tool | input |
|---|---|---|
| resources | `aapt` | manifest, `res/`, `assets/`, `-I` the **device's own** `/system/framework/framework-res.apk` |
| compile | `javac --release 8` | `android.jar` (Robolectric `android-all`, 53k classes) |
| dex | `dx` | compiled classes |
| package | `aapt add` | `classes.dex` at the APK root |
| align | `zipalign -p 4` | — |
| sign | `apksigner` (v2+v3) | locally generated debug key (never committed) |

Inputs are external to the repository:
- `android.jar` → `$XGPT_ANDROID_SDK/platforms/android-34/android.jar`
  (default `$HOME/.local/opt/android-sdk/…`, verified Robolectric API-34
  artifact via `android/builder/build_environment.sh`)
- `framework-res.apk` → `$XGPT_FRAMEWORK_RES` (default `/system/framework/…`)

## Install (device action — requires user approval)

```bash
# one command: build from source, install, verify the upgrade happened
python3 Installer.py --install-app

# or manually
adb install -r app/build/outputs/xgpt.apk      # or copy + `pm install`
```

`--install-app` tries three routes and stops at the first one that is
**witnessed** (the package manager's own `Success` for that command, plus a
moved `lastUpdateTime` when it is readable):

1. `pm install -r` directly — works on stock devices; on this MIUI build it
   fails with `SecurityException: MANAGE_USERS … XSpaceManagerServiceImpl`;
2. Shizuku `rish` → APK shipped as base64 to `/data/local/tmp` → `pm install`
   — **this is the route that succeeds here**;
3. `termux-open` hands the APK to the system installer (one tap).

A pre-existing install can never make a failed route look successful: the
check compares `lastUpdateTime` before/after rather than mere presence.

Installing on a device other than the one used for the recorded evidence has
**not** been verified in this session; the build, signing, package metadata,
install, upgrade and relaunch on this device were.

## Offline behaviour and self-start

Before loading anything, the capsule probes the real
`http://127.0.0.1:41813/api/v1/health` endpoint (1.2 s timeout) from a background
thread. A cached dashboard is never shown as if the runtime were alive: WebView
cache mode is `LOAD_NO_CACHE`, and `onResume` re-probes whenever the current
page is not the runtime origin.

When a bundled runtime is present the card's **روشن کردن رانتایم** starts
the in-app server directly (no Termux involved). Without a bundle the card
falls back to the reviewed Termux start paths below. In both cases the card
keeps a copyable command as a last resort.

### Termux fallback (only when the APK has no bundle)

Both strategies run the same constant, reviewed command — never a
user-editable shell string:

```sh
export PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export PATH="$PREFIX/bin:$PATH"
if [ -d "$PREFIX/var/service/xgpt" ] && command -v sv >/dev/null 2>&1; then
  sv up xgpt
else
  Xgpt dashboard --daemon --no-browser
fi
```

### Standard strategy (least privilege)

The app calls the official Termux `RUN_COMMAND` service.
`RUN_COMMAND_BACKGROUND=true` keeps the command out of a visible Termux window.
The dangerous `com.termux.permission.RUN_COMMAND` permission is requested **only
when the user taps start** (never at launch), and the result is awaited by real
health polling up to 30 s. A denial fails closed; the card keeps the copyable
command. Termux needs `allow-external-apps=true` in
`~/.termux/termux.properties`.

### Advanced strategy (Shizuku through Termux, user-granted)

Android forbids one app from reading another app's private `/data/data` prefix,
so the capsule cannot execute Termux's `rish` directly. Instead, when the user
enables the switch, the **same approved `RUN_COMMAND` bridge** asks Termux to
run a constant advanced script:

```sh
export RISH_APPLICATION_ID=com.termux
rish -c 'export PREFIX=...; ... sv up xgpt ...'
```

This uses the Shizuku/root (or ADB shell) privilege the user already granted to
**Termux** in the Shizuku app. Shizuku's screen is opened only when the user
taps **اجازه Shizuku**; the capsule never asks for root or ADB access itself.
If Shizuku is not installed the advanced start fails closed. Both strategies
still require the one explicit `RUN_COMMAND` approval and run the same canonical
runtime; no command, path or argument from the page can reach either bridge.

Without a bundled runtime the runtime still lives in Termux and on port 41813.
This is a better *connection* to the canonical runtime, not a second backend.

### Live status card (v2)

The offline card no longer shows a decorative amber dot in every state. It
renders four coloured chips — runtime, Shizuku, selected path and last check
time — with `aria-live="polite"`, and pulses only while checking/starting
(`prefers-reduced-motion` is respected). Shizuku is re-read on resume and every
five seconds; the permission shortcut stays visible whenever Shizuku is
installed, not only in advanced mode. The app deliberately says that root/ADB
privilege and Termux's grant **cannot** be verified from the capsule, and ADB
mode cannot read `/data/data/com.termux` in the advanced script.

The advanced precondition is now shared by both entry points (`start()` and
`onRequestPermissionsResult()`), so a late `RUN_COMMAND` grant cannot bypass it.

### Verification history

- 2026-12-04 (standard path, previous revision): with `sv down xgpt`, the
  offline card was visible in the accessibility tree; one tap brought runit up
  (new PID, health `status=ok`, port 41813) and the app showed
  `API محلی پاسخ میدهد · xgpt-os · نسخه 0.3.0`.
- `android/build_apk.sh` gates on the compiled artifact: manifest permission,
  start/advanced assets, no stale `Xgpt start`, and the compiled Shizuku bridge.
  Rebuilt 2026-12-04 after the advanced bridge and live chips: `BUILD OK`, `APK VERIFY OK`,
  sha256 `d60d24df39e60bea8e6975ae553d9ab1e0994fe6553a01ff18322433de9df4dd`,
  installed via `Installer.py --install-app` through Shizuku.
- `Core/tests/test_capsule_runtime_bridge.py` holds 10 source-level guards,
  including the embedded runtime contract and bundle builder.
- 2026-12-05 (embedded runtime, on-device): the installed build launched
  without Termux. `ps` showed `linker64
  /data/app/…/lib/arm64/libxgptpython.so …/standalone.py` as the app's own
  uid (10356), `ss` showed `LISTEN 127.0.0.1:41813`, `/api/v1/health` returned
  `status=ok`, and `uiautomator dump` captured the signed-in dashboard
  («مدل و اتصال», «XSMART AUTOROUTE»), not the offline card. Pressing HOME
  stopped the server (`000`, port closed); relaunching started a new pid and
  health returned ok. This is the standalone acceptance.
- Android 10+ blocks `execve` from app data. The interpreter now also ships
  as `lib/arm64-v8a/libxgptpython.so` (`extractNativeLibs=true`) and runs via
  `/system/bin/linker64`; the direct extracted path remains a fallback.
- Install route: the old Shizuku base64 argv hit `E2BIG` at 26 MB. Route 2 now
  installs the single public `Download/xgpt-os.apk` copy, and a silent `rish`
  success is witnessed by a moved `lastUpdateTime` + matching `versionCode`
  (`Installer.py::_wait_for_install_witness`).
- Honest limit: the app's handoff sign-in was proven by the rendered
  authenticated dashboard; direct cookie introspection was not performed.
  Shizuku mutation paths remain outside this evidence.
- 2026-12-05: auto-update runit cadence reduced from 180 s to 86,400 s
  (`AUTOUPDATE_INTERVAL_SECONDS`), because reloading the updater every three
  minutes kept the CPU warm. Live service restarted with `INTERVAL="86400"`;
  regression `tests/test_autoupdate_script.py` covers the low-power default.
- The advanced path has not yet been observed end-to-end on-device: the screen
  locked before the final UI check, and Shizuku access to `com.xgpt.os` has not
  been granted by the user. The standard path was verified on the previous
  revision; no lock-screen bypass or silent permission grant was attempted.

## Smart Linux setup («راه‌اندازی هوشمند لینوکس»)

One tap in the dashboard's *محیط اجرا* panel provisions the **whole project
inside an independent `proot-distro` debian container** — never into the
Termux home — with every prerequisite handled automatically and the real
result shown back inside the app.

### Flow (six phases, one constant script)

| phase | where | what |
|---|---|---|
| 1/6 | Termux | ensure `proot-distro` (`pkg install -y proot-distro` only when missing) |
| 2/6 | Termux | ensure the single allowlisted distro (`proot-distro list 2>&1 \| grep -q debian \|\| proot-distro install debian`; stderr is never discarded) |
| 3/6 | container | sanitised `PATH` (`/usr/local/sbin:…:/sbin:/bin`), `HOME=/root`; apt deps (`python3 python3-venv python3-pip nodejs npm curl ca-certificates xz-utils`) installed only when `python3`/`node`/`npm` are absent |
| 4/6 | container | unpack the secret-free snapshot to `/root/XGPT` |
| 5/6 | container | `python3 Installer.py --install --yes --skip-frontend` (reuses the measured dashboard build shipped in the snapshot) |
| 6/6 | container | `python3 Installer.py --check` — a real environment verification, not a claimed one |

The recipe is the constant `PROVISION_SCRIPT` in `MainActivity.java`, executed
as the Termux UID through the approved `RUN_COMMAND` bridge
(`bash -lc`, background, zero page-supplied argv). The inner container script
travels on stdin (`proot-distro login debian -- bash -s <<'XGPT_INNER'`), so
the page can never inject a command, path or distro. Re-runs are idempotent:
each phase re-checks before acting. Distinct exit codes (2, 3, 11–17) make
failures diagnosable. The full transcript is written to
`/sdcard/Download/xgpt-linux-setup.log` **and** echoed to stdout.

### Snapshot transport

The APK ships no top-level `assets/project.tar.gz`. The publish source is the
runtime's own reviewed copy — `filesDir/runtime/app/project.tar.gz`, streamed
by `RuntimeInstaller.openProjectSnapshot()` (with the `runtime.zip` entry as
the first-launch fallback) — written to the fixed
`/sdcard/Download/xgpt-project.tar.gz`. On scoped-storage devices the direct
path is refused, so the fallback is MediaStore's Downloads collection
(no permission required on API 29+). The container reads the same fixed path;
`tar -xzf` failing is the integrity check, so a truncated publish fails
honestly instead of installing a partial tree.

### In-app result (no storage permission needed)

The capsule deliberately holds **no** storage permission, so it cannot read
the shared log itself. Both recipes attach the documented
`com.termux.RUN_COMMAND_PENDING_INTENT` (mutable, one-shot, unique execution
id — Termux ≥ 0.109 fills `result` with `stdout`, `stderr`, `exitCode` and
the original lengths). `SetupResultReceiver` (not exported) serialises that
bundle into the capsule's private preferences; the WebView bridge exposes it
as `setupStatus()`, and `refreshSetupStatus()` asks Termux to echo the live
log back while a run is in progress. The *محیط اجرا* panel polls both and
renders the phase transcript, the exit code and honest truncation notices
— the real output, never a fake progress bar.
