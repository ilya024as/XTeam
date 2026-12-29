# XGPT Android build infrastructure

This directory is the repeatable build path for the existing standalone capsule
(`com.xgpt.os`). It **extends** the canonical `android/build_apk.sh` and
`android/bundle_runtime.sh` scripts; it is not a second build system or a
second app.

## Current verified path (Termux ARM64)

Official Android SDK hosts are unreachable from this device
(`dl.google.com` HTTP 404 from Termux, timeout inside Debian PRoot), and
`aapt2`/`d8`/`r8`/Gradle are not installed. The project's existing Termux
pipeline uses native ARM64 tools already installed in Termux:

| Step | Tool | Status |
|---|---|---|
| Resources + generated `R.java` | `aapt` v0.2-android-16.0.0_r4 (`package -m -J`) | build-verified |
| Java compile (Java 8 bytecode) | `javac` 21.0.13.1 against verified `android.jar` | build-verified |
| Dex | `dx` 1.16 | build-verified |
| Align | `zipalign` | build-verified |
| Sign | `apksigner` (v2 + v3, local debug key) | build-verified |
| Runtime + project snapshot | `android/bundle_runtime.sh` (Python 3.14.10) | build-verified |
| Independent gate | `android/verify_apk.sh --require-runtime` | build-verified |

The compile-time `android.jar` is a checked, pinned artifact from Maven Central
(Robolectric `android-all`, Android 14 / API 34), because the official SDK
platform zip is not downloadable here. It is **not** an Android Studio SDK
package and no SDK license is silently accepted.

- URL: `https://repo.maven.apache.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar`
- Size: `137666235` bytes
- SHA-256: `6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977`
- Installed path: `$HOME/.local/opt/android-sdk/platforms/android-34/android.jar`
- Provenance: `$HOME/.local/opt/android-sdk/platforms/android-34/PROVENANCE.txt`
- Cache: `$HOME/.cache/xgpt-android-build`
- Device resource table: `/system/framework/framework-res.apk` (read-only input)
- Signing key: `android/keystore/debug.keystore` (never committed, never printed)

## Scripts

All scripts are idempotent, stop on insufficient disk, write logs, never touch
the live runtime, and never delete or overwrite an existing APK.

```bash
# 1. Verify/obtain the pinned android.jar into $HOME/.local/opt/android-sdk
bash android/builder/build_environment.sh

# 2. Check Installed / Executable / Build-verified toolchain status
bash android/builder/verify_toolchain.sh

# 3. Build a fresh runtime bundle in cache, build a unique APK, verify it
bash android/builder/build_xgpt.sh

# 4. Copy the verified APK to shared Downloads without overwriting anything
bash android/builder/deliver_to_downloads.sh
```

Outputs:

- new APK: `android/app/build/outputs/XGPT-OS-<version>-<versionCode>-<buildId>-debug.apk`
- metadata: `$HOME/.cache/xgpt-android-build/last-build.json`
- build-verified marker: `$HOME/.cache/xgpt-android-build/toolchain-build-verified.json`
- logs: `/data/data/com.termux/files/usr/tmp/opencode/xgpt-android-build-*.log`
  (override with `XGPT_BUILD_LOG_DIR`)

The old `android/app/build/outputs/xgpt.apk` and
`android/app/src/main/assets/runtime.zip` are left untouched. The new runtime
bundle is staged in the cache and only packaged into the new APK.

## Environment overrides

- `XGPT_ANDROID_SDK` / `ANDROID_SDK_ROOT` / `ANDROID_HOME`
- `XGPT_ANDROID_PLATFORM` (default `android-34`)
- `XGPT_ANDROID_CACHE` (default `$HOME/.cache/xgpt-android-build`)
- `XGPT_APK_OUT` (must not already exist)
- `XGPT_BUILD_ID` (unique build identifier)
- `XGPT_DOWNLOADS_DIR` (default `$HOME/storage/downloads`)
- `XGPT_KEYSTORE` / `XGPT_KEYSTORE_PASS` (never print or commit these)

## Build-verified vs installed

`verify_toolchain.sh` deliberately distinguishes:

- **Installed**: file exists
- **Executable**: the binary/script actually runs and reports a version
- **Build-verified**: a real APK was built and validated; shown only when the
  build marker from `build_xgpt.sh` exists

The produced APK is **debug-signed** with the local XGPT debug key for upgrade
continuity; it is not a store/release build. Device installation is a separate
owner-approved step (`DEVICE_INSTALL = UNVERIFIED` until approved). See
`BUILDER.md` for the x86_64 external-builder route, which was **BLOCKED** in
Mission 21 (GitHub repository/API inaccessible and no x86_64 host available).

Full evidence is in `Core/docs/XGPT-ANDROID-SDK-BOOTSTRAP-REPORT.md`.
