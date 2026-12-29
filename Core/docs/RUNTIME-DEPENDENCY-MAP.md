# RUNTIME DEPENDENCY MAP — XGPT OS (APK / Termux / device)

Date: 2026-12-16. Read-only audit of the live tree
(`~/work/XGPT-audit@5d0f9fd`). Owner decision pending: APK-owned runtime is
the target; Termux is at most an optional adapter; Shizuku only for privileged
Android capabilities; no mandatory pairing code on the main APK path.

## 1. Runtime inventory (what exists)

| Runtime | Entry | Port | Data dir | Async/DB | Status |
| --- | --- | --- | --- | --- | --- |
| Termux/Linux canonical | `Xgpt` launcher / `python -m xgpt_os` / `request.py` / runit (`sv`) | 41813 | `~/.local/share/xgpt-os` | one Uvicorn + SQLite | Live and verified previously (see log) |
| APK bundled child | `RuntimeInstaller.startChild()` → `/system/bin/linker64 <nativeLibDir>/libxgptpython.so <files>/runtime/app/standalone.py` (fallback: extracted `bin/python3`) | 41814, then 41815 | app-private `files/.../.local/share/xgpt-os` | same `create_app()` | Implemented in source; stale assets; not device-verified in this pass |
| APK `auto` adopt | Health-probe `127.0.0.1:41813` | 41813 | Termux data dir | same as host | Implemented; creates split-brain with bundled |
| APK `external` | Opens external URL/browser | n/a | n/a | n/a | UI mode only |

Evidence: `android/app/src/main/java/com/xgpt/os/RuntimeInstaller.java:43-62`
(ports, loopback-only rationale), `:300-380` (extract + env + linker64),
`MainActivity.java` (mode read/dialog ~1208-1260, start/stop service ~450-463,
lifecycle 1353-1461), `XgptRuntimeService.java:78-83`.

### Embedded runtime contents (`assets/runtime.zip`, 33 MB, 3087 entries)

- `bin/python3` (relocated CPython 3.14), `lib/libpython3.14.so`,
  `lib/python3.14/` stdlib + site-packages (2865 entries), native libs
  (`libssl`, `libsqlite3`, `libffi`, `libcrypto`, etc.).
- `app/xgpt_os` (168 files) — backend package snapshot.
- `app/standalone.py` — capsule entry (seeds workspace from
  `app/project.tar.gz`, issues handoff token, runs create_app on loopback).
- `app/frontend/dist` (13 files) — built dashboard.
- `app/project.tar.gz` (1.75 MB, 471 entries) — reviewed project snapshot;
  contains `.env.example` only (no `.env`), no real keystore file (only an
  empty `android/keystore/` dir entry), no `.git`.
- Includes `__pycache__/*.pyc` — should be excluded at bundle time.

`runtime.version` = 13 bytes; bundle mtime 2026-12-13 00:26. Source backend and
frontend were modified through 2026-12-16 → **stale bundle**.

## 2. Termux dependency matrix

| Dependency | Where used | Required for APK bundled mode? | Notes / evidence |
| --- | --- | --- | --- |
| Termux app / prefix binaries | Device probes, terminal, package install actions | No (bundled assumption) | `device/termux.py`, `device/environment.py`, JS bridges in `MainActivity`; must degrade to `UNAVAILABLE/NOT_INSTALLED` |
| Termux `RUN_COMMAND` intent + `com.termux.permission.RUN_COMMAND` | Setup helper / running installer scripts from Activity | No for normal bundled start | Manifest permission line 27; `MainActivity` ~591-638; `SetupResultReceiver` (manifest 76-78). Only setup wizard path |
| Termux shared storage | Workspace/tools | No if workspace is app-private `data_dir/shell-workspace` | `config.py:266-274`; `standalone.py ensure_workspace` seeds it from tarball |
| Termux Python/venv | Host runtime only | No | APK ships CPython 3.14 + deps in zip |
| Termux runit (`sv`) | Host runtime supervisor | No | `runtime.py` parses `sv status`; APK supervisor is Java/none |
| shell tools (`bash`, `git`, `node`, `npm`) | Terminal tab, build tools, npm-based features | Partially: available only when embedded or host provides them | `device/shell.py`, `device/pty_sessions.py`; frontend should show honest state |
| `opencode` CLI | Model transport `opencode_bridge` (default on in capsule: model `hy4-flash-free`) | No for app start; Yes for that specific provider | `standalone.py` sets `XGPT_CAPSULE=1`, `XGPT_ENABLE_OPENCODE_BRIDGE=1`; if CLI absent, provider must report unavailable, not fake |
| Android `linker64` + `nativeLibraryDir` | Launching embedded interpreter on targetSdk ≥29 | Yes on modern Android | `RuntimeInstaller.startChild` comment + code |
| Shizuku / `rish` | Privileged capabilities and parts of upgrade/install | No | `device/shizuku.py`, `MainActivity` bridges; only when owner opts in |

## 3. Shizuku dependency matrix

| Capability / action | Mechanism | Mandatory? | Fallback |
| --- | --- | --- | --- |
| `shizuku.device.info`, `shizuku.screen.state`, `shizuku.battery`, `shizuku.storage`, `shizuku.network` | rish probes | No | State shows permission-required/unavailable |
| `shizuku.doze.whitelist` | typed action via gateway + approval (`device/actions.py`) | No | Stays blocked; UI explains requirement |
| APK install via Shizuku (`Installer._install_standalone_app` route 2) | `rish` `pm install -r` | No (alternatives: direct pm if privileged, or system installer) | System installer handoff |
| `advanced_shizuku` pref | sets `XGPT_ENABLE_SHELL_EXEC=1` for child | No, opt-in only | Confined/no advanced shell |

## 4. Data-root & DB split-brain

- Host (Termux) data root: `~/.local/share/xgpt-os` (DB, workspace, pairing,
  approvals, memories, providers).
- APK bundled data root:
  `context.filesDir/.../.local/share/xgpt-os` via explicit `XGPT_DATA_DIR`
  (`RuntimeInstaller.java:341-343`), with `HOME` set to private home
  (`:339`). Runtime extraction preserves that `home` dir across upgrades
  (`:300` `deleteTree` skips `home`).
- APK `auto` mode that adopts 41813 reads the host data root. Switching modes
  changes the effective database/workspace/provider state with no migration,
  warning, or single-owner contract.
- `runtime.py:843` treats `standalone.py`/`XGPT_CAPSULE=1` as capsule
  processes, but no code arbitrates which runtime may own the product state.

**Target model recommended for approval:** one canonical data root per
installation boundary, with the APK as owner. Either:
(A) APK bundled runtime is the only owner and always uses app-private data;
Termux host runtime becomes an optional adapter/client that enters the APK
runtime or shares the same explicit data root (no silent adopt), or
(B) explicit import/hand-off of existing Termux data into APK storage, after
which the APK runtime is authoritative. Silent mode-switch between two DBs must
be removed or made explicitly exclusive with an ownership marker.

## 5. Lifecycle & background reality check

Implemented today:

- `MainActivity` starts `XgptRuntimeService` (foreground, special-use) while
  runtime is alive; service is `START_NOT_STICKY` and does nothing besides
  `startForeground` (`XgptRuntimeService.java:70-83`).
- `MainActivity` `onStart/onResume` re-checks/starts runtime; `onStop/onPause/
  onDestroy` stop the runtime child and service (`MainActivity.java:1353-1461`,
  stop at ~450-463). Owner switching to another app can therefore stop the
  server (and if the process is cached, the child is killed).
- No BOOT_COMPLETED receiver, no `START_STICKY`, no AlarmManager/WorkManager
  watchdog, no supervisor loop that restarts a crashed child, no
  `onTaskRemoved` handling, no battery-optimization exemption request flow in
  the main runtime (the Doze allowlist exists only as a gated Shizuku action).
- No `ProcessLifecycleOwner`/Application subclass; ownership is tightly coupled
  to the single Activity.
- `RuntimeSupervisor` in Core (`core/runtime_supervisor.py`) is readiness
  reporting, not a process supervisor.

Android platform constraints not yet handled:

- targetSdk 34; current Play policy era expects API 35/36 for new submissions
  (Android 16 = API 36). Upgrade requires re-validating FGS types/permissions,
  foreground-service behavior, exact-alarm/restart options, and exec rules.
- Doze/app standby and OEM battery managers can suspend/kill; a background
  restart strategy needs explicit, honest product semantics (e.g. restart on
  next app open vs persistent notification-based FGS vs "always-on" opt-in with
  battery tradeoff), not a claim of unconditional survival.
- Phantom-process limits on Android 12+ kill forked children of cached apps —
  the FGS is the current mitigation, which depends on the process staying
  foreground-service important.

What the docs claim vs source:

| Claim (`android/README.md` / reports) | Source reality |
| --- | --- |
| Server survives app going to background / re-adopts child | Only while Activity/FGS alive; stopped in `onStop`/`onDestroy`; `START_NOT_STICKY` |
| Crash recovery / self-healing runtime | No supervisor/restart in Java; `RuntimeSupervisor` is Core readiness reporting |
| "never a second runtime" | Bundled child + host runtime can both run (41813 + 41814) with separate DBs |
| Ports/ownership details | Mixed comments: RuntimeInstaller says 41813 belongs to owner's Termux runtime, while bundled mode owns 41814/41815 with private data |

## 6. Security-relevant runtime facts

- WebView is loopback-only (`network_security_config.xml` + RuntimeInstaller
  comment). Session is obtained via single-use `#handoff=` token written to
  `root/handoff.txt` (0600) and exchanged through `/api/v1/auth/handoff`.
  File should be deleted/rotated after consumption and excluded from any
  upgrade copy (it lives under runtime `root`, not `home`, so extraction
  deletes it — verify in tests).
- JS bridges expose Termux/Shizuku/setup only; capability probing is read-only;
  mutations go through gateway + approval. Advanced shell requires explicit
  `advanced_shizuku` preference (`XGPT_ENABLE_SHELL_EXEC=1`).
- `runtime.zip` currently contains `.pyc` and a project snapshot; no secrets
  were observed in the snapshot scan (only `.env.example`; no keystore file;
  no `.git`). Keep this invariant and add an automated bundle-content check.

## 7. Phase 1 design options (for approval, not yet implemented)

| Option | Description | Pros | Cons |
| --- | --- | --- | --- |
| A. Java-owned process supervisor + Application class (recommended) | Move runtime ownership out of Activity into an Application-scoped `RuntimeController`; keep FGS as the process-importance anchor; health watchdog with bounded backoff; restart on boot/package-replaced if owner enables "always-on"; explicit state machine; single data root; delete/adopt rules defined | Minimal code, no native JNI complexity, matches current spawn mechanism; deterministic ownership; testable via Robolectric/unit tests + device tests | Requires careful FGS/boot policy for targetSdk 35/36 and battery-optimization UX |
| B. Native/JNI embedded server (libpython via JNI) | Load Python in-process via JNI | No child process overhead | Large complexity, GIL/crash blast radius, ABI/packaging risk; not justified now |
| C. Keep Activity-owned + "restart on open" | Declare runtime active only while app open, remove background claims | Simplest, honest | Does not satisfy independent/always-on runtime requirement for background tasks/missions |

Recommendation: Option A with explicit, honest semantics for "always-on"
(opt-in FGS + boot receiver + battery-optimization guidance), APK-owned data
root as the single source of truth, and Termux demoted to optional adapter.
