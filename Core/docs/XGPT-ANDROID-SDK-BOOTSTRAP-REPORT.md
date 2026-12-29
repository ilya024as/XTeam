# XGPT Mission 21 — Android SDK Engineering Bootstrap + Real APK Build + Download Delivery

**Date:** 2026-12-15 (UTC evidence through 18:33Z; local 22:03 +0330)
**Repository:** `/data/data/com.termux/files/home/work/XGPT-audit` (origin `https://github.com/Ily024/XGPT.git`)
**Branch / HEAD:** `main` / `5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9`
**Working tree:** DIRTY (uncommitted Mission 18 / 18B / 20 work preserved; Mission 21 adds builder scripts + this report; no commit/push)
**Result:** **REAL DEBUG APK BUILT, VERIFIED, AND DELIVERED TO ANDROID DOWNLOADS**
**Device install:** **UNVERIFIED — not installed; requires explicit owner approval**

---

## 1. Final deliverable (quick read)

| Item | Value |
|---|---|
| APK path (repo output) | `/data/data/com.termux/files/home/work/XGPT-audit/android/app/build/outputs/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk` |
| **Downloads path** | **`/data/data/com.termux/files/home/storage/downloads/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk`** |
| Downloads real path | `/storage/emulated/0/Download/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk` |
| **APK SHA-256** | **`79d46444db02c8ce4b806eab035a60fafd8d61047ea6de7e1645e3eb1a8c43a3`** |
| APK size | `35144831` bytes (matches old zero check: non-zero) |
| Package / version | `com.xgpt.os` / `versionCode=107` / `versionName=0.3.1` |
| minSdk / targetSdk | `24` / `34` (both match `AndroidManifest.xml`) |
| Build type / signature | debug-signed with existing local XGPT debug key (v2 + v3), **not release/store-ready** |
| Build ID / runtime stamp | `20261215183242-5d0f9fd77f21` |
| Runtime zip inside APK | `35092954` bytes, SHA-256 `cab9dfcdd0a94c4e0eaf1aa77c9d672ecd36a3c03c8a1b4812da9e87c6ae91d6` |
| Downloads transfer | verified SHA-256 + byte size at `2026-12-15T18:33:31Z`; no existing file overwritten |
| Build Exit Code | `0` (first attempt failed `rc=1`; root cause fixed, see §5) |

The status names **debug** and **DEVICE_INSTALL = UNVERIFIED** are intentional. Nothing was installed, uninstalled, data-cleared, restarted, committed, or pushed.

---

## 2. Preservation and Git state

No destructive Git or filesystem action was run. Pre-existing uncommitted Mission 18/18B/20 changes were left in place; Mission 20's `FAIL` report remains unchanged.

### 2.1 Git identity observed

```text
git rev-parse --show-toplevel  -> /data/data/com.termux/files/home/work/XGPT-audit
git branch --show-current      -> main
git rev-parse HEAD             -> 5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9
git diff --check               -> RC 0
```

Mission 21 changes (uncommitted):

- modified: `android/README.md`, `android/build_apk.sh`, `android/bundle_runtime.sh`
- added: `android/builder/README.md`, `android/builder/build_environment.sh`, `android/builder/verify_toolchain.sh`, `android/builder/build_xgpt.sh`, `android/builder/deliver_to_downloads.sh`, `Core/docs/XGPT-ANDROID-SDK-BOOTSTRAP-REPORT.md` (this report)

Pre-existing modified tracked files remain untouched (20 modified total after Mission 21), including `Core/xgpt_os/device/environment.py`, `Core/xgpt_os/config.py`, `Core/xgpt_os/app.py`, frontend files, and Mission 20 docs. Pre-existing untracked Mission 18/20 files also remain. No commit or push was performed.

### 2.2 Existing artifacts preserved

| Artifact | Before Mission 21 | After build | Status |
|---|---|---|---|
| `android/app/build/outputs/xgpt.apk` | size `34362495`, SHA-256 `8df30ca925dba62b709d1d35a564c94de671e12feaf362058c6957095413e430`, versionCode 106 | identical SHA-256/size | **untouched** |
| `android/app/src/main/assets/runtime.zip` | size `34317181`, SHA-256 `030f73f03c3e15913b50472895d9e345d9f19e6c001e0e1553570b61457cfbcf` | identical SHA-256/size | **untouched** |
| `android/app/src/main/assets/runtime.version` | `202612122056` | unchanged | **untouched** |
| New APK | — | `XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk` | **new independent path** |

Old `runtime.zip` was found stale for the current tree (its embedded `environment.py` still had `DEFAULT_DISTRO = "ubuntu"`). The new build staged a fresh runtime in `$HOME/.cache/xgpt-android-build/work/assets/` and left the old in-tree asset intact.

---

## 3. Environment discovery

### 3.1 Host and tool facts

| Environment | OS / kernel / arch / libc | Java / Gradle / SDK | Tools / memory / storage / network | Classification |
|---|---|---|---|---|
| **A. Termux ARM64** (actual build host) | Android `17` / API `37`; `arm64-v8a`; kernel `6.6.118-android15-8-g0908354dac1b-ab16143355-4k`; Termux `0.118.3`; Bionic (`/system/bin/linker64`) | Java `openjdk 21.0.13.1`, `javac 21.0.13.1`, `keytool 21.0.13.1`; Gradle: **missing**; Android SDK initially: **missing** (now verified alternate `android.jar` at `$HOME/.local/opt/android-sdk/platforms/android-34/android.jar`) | Native ARM64: `aapt` v0.2-android-16.0.0_r4, `dx` 1.16, `zipalign`, `apksigner` 0.9 (android-tools 37.0.1), Python `3.14.10`; RAM `11Gi` total (~`4.0Gi` available); disk `375G` free; Maven Central HTTP 200, Gradle dist HTTP 200, `dl.google.com` HTTP 404, `developer.android.com/studio` HTTP 403 | **Installed + Executable + Build-verified** (after successful build marker) |
| **B. Debian 13 ARM64 in PRoot** | `Debian GNU/Linux 13 (trixie)`; kernel `6.17.0-PRoot-Distro`; `aarch64`; glibc `2.41-12+deb13u5` | `/usr/bin/java`: **missing**; `java` resolves through inherited PATH to Termux `/data/data/com.termux/files/usr/bin/java` (OpenJDK 21.0.13.1); Debian Gradle: **missing**; `ANDROID_HOME` unset | Free root disk `375G`; MemAvailable ~`4.2GB`; Maven HTTP 200 (slow; 8s timeout during large request), `dl.google.com` timeout, `services.gradle.org` HTTP 307/200; read-only probe under `proot-distro login debian` executed `java/javac/aapt/dx/apksigner/zipalign/python3.14` via Termux PATH and saw repo + SDK jar | **Tool execution under PRoot: VERIFIED (read-only probe RC 0)**; **native SDK/Gradle build: BLOCKED/not used**; full build ran in Termux native |
| **C. Android internal capsule** (`com.xgpt.os`) | Installed package `com.xgpt.os versionCode:107` (`pm list packages --show-versioncode`; subsequent cross-user permission note is device uid restriction) | No compiler/Gradle/SDK inside capsule | No build performed in capsule; live runtime untouched | **Not usable as builder; NOT modifed/installed by Mission 21** |
| **D. Remote Linux x86_64 builder** | Not available in this session | No x86_64 host/SSH/runner access | GitHub API `https://api.github.com/repos/Ily024/XGPT` returned `HTTP 404 Not Found`; local `.github/workflows/android-native.yml` exists only as `workflow_dispatch` proof workflow (ships no runtime bundle) and could not be dispatched anonymously | **BLOCKED** |
| **E. GitHub Actions** | Repo/API inaccessible anonymously (`404`), no authorized dispatch/build here | No remote run performed | No workflow dispatch, no secrets inspected/printed | **BLOCKED** |

### 3.2 Three-level classification of required tools

| Tool | Installed | Executable | Build-verified |
|---|---|---|---|
| `java` / `javac` / `keytool` (OpenJDK 21.0.13.1) | yes (`/data/data/com.termux/files/usr/bin`) | yes (`java -version`, `javac -version`, `keytool -version`) | **yes** — compiled `MainActivity.java`, `RuntimeInstaller.java`, `SetupResultReceiver.java`, `XgptRuntimeService.java` + generated `R.java`; APK signed |
| `aapt` (v0.2-android-16.0.0_r4) | yes | yes | **yes** — packaged resources/assets + generated `R.java` (`-m -J`) |
| `dx` (1.16) | yes | yes | **yes** — dexed compiled classes (`classes.dex` 61,528 bytes) |
| `zipalign` | yes | yes (usage RC 2, expected) | **yes** — `zipalign -c -p 4` passed on new APK |
| `apksigner` (0.9) | yes | yes | **yes** — signed v2+v3; `apksigner verify -v` passes |
| `python3.14` (3.14.10) | yes | yes | **yes** — produced deterministic `runtime.zip` (3,190 entries) and `project.tar.gz` |
| `readelf`, `unzip`, `sha256sum`, `curl` | yes | yes | **yes** — used in bundle/runtime verification and download/checksum gates |
| `aapt2`, `d8`, `r8`, `gradle`, `gradlew`/wrapper jar | **no** | — | **not required by canonical `android/build_apk.sh`; Gradle/AGP path BLOCKED** |

`android/builder/verify_toolchain.sh` writes/reads the Build-verified marker only after `build_xgpt.sh` succeeds. Current marker: `$HOME/.cache/xgpt-android-build/toolchain-build-verified.json` (timestamp `2026-12-15T18:33:11Z`).

---

## 4. Dependency resolver (from project files, no guessed versions)

| Dependency | Required by project | Installed / selected | Architecture / source | Verification | Status |
|---|---|---|---|---|---|
| Gradle Wrapper | `android/gradle/wrapper/gradle-wrapper.properties` pins `gradle-8.10.2-bin.zip` | **no `gradlew` / `gradle-wrapper.jar` / `gradle` binary** | — | wrapper properties present only | **BLOCKED (not used)** |
| Android Gradle Plugin | `android/build.gradle.kts` `8.5.2` | not installed | Google Maven (not reachable for full build here) | not run | **NOT USED / BLOCKED** |
| Kotlin Plugin | none declared in Android build files | not installed | — | project is Java-only | **NOT REQUIRED** |
| JDK | OpenJDK 21 (project existing Termux JDK) | `21.0.13.1` | ARM64 AArch64, Termux `/data/data/com.termux/files/usr/bin/java` | version + real compile + keytool signing | **VERIFIED** |
| `compileSdk` | `34` (`android/app/build.gradle.kts`, manifest target platform) | API 34 compile classpath artifact | Robolectric `org.robolectric:android-all:14-robolectric-10818077` from Maven Central | 137,666,235 bytes; SHA-256 `6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977` matches expected and `.sha256` | **VERIFIED (alternate verified toolchain)** |
| `targetSdk` | `34` | `34` in manifest and APK badging | project manifest | `aapt dump badging` shows `targetSdkVersion:'34'` | **VERIFIED** |
| `minSdk` | `24` | `24` in manifest and APK badging | project manifest | `aapt dump badging` shows `sdkVersion:'24'` | **VERIFIED** |
| `versionName` / `versionCode` | `0.3.1` (`Core/xgpt_os/__init__.py`) / `107` (`AndroidManifest.xml` + Gradle) | `0.3.1` / `107` | project source | APK badging and verify gate agree | **VERIFIED** |
| Build-tools (`aapt`, `dx`, `zipalign`, `apksigner`) | canonical hand-rolled Termux pipeline in `android/build_apk.sh` | aapt `16.0.0.4-4`, dx `1:1.16-7`, android-tools `37.0.1` (zipalign/apksigner 0.9) | ARM64 Termux packages | actual build + independent verify | **VERIFIED** |
| `aapt2` / `d8` / `R8` | not used by canonical `build_apk.sh`; required only for AGP | not installed | — | — | **NOT REQUIRED / Gradle path BLOCKED** |
| NDK / CMake | not required by this project (no app native C/C++ build) | not installed | — | — | **NOT REQUIRED** |
| `android.jar` | compile classpath for `javac` in `build_apk.sh` | `$HOME/.local/opt/android-sdk/platforms/android-34/android.jar` | Maven Central URL (`https://repo.maven.apache.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar`) | downloaded 137,666,235 bytes; actual SHA-256 equals expected and `.sha256`; provenance file written | **VERIFIED** |
| `framework-res.apk` | `aapt -I` resource table | `/system/framework/framework-res.apk` (`32969005` bytes) | device read-only | readable and used in real aapt packaging | **VERIFIED** |
| Signing keystore | local debug identity for upgrade continuity | `android/keystore/debug.keystore` (2666 bytes, existing) | local ignored file; material never printed | APK signer digest matches old APK signer digest | **VERIFIED** |

---

## 5. Installation strategy, errors, and recovery

### 5.1 Method selection

- **Method A — Official Android Command-Line Tools:** **BLOCKED.** `dl.google.com` returned `HTTP 404` for `repository2-1.xml`, `commandlinetools-linux-13114758_latest.zip`, `commandlinetools-linux-11076708_latest.zip`, `platform-34_r02.zip`, `platform-35_r02.zip`, and build-tools URLs; `developer.android.com/studio` returned `HTTP 403`. No SDK license was accepted or fabricated.
- **Method B — Debian packages:** **not selected.** Debian 13 PRoot has no `/usr/bin/java`, no Debian Gradle, and no Android SDK; `dl.google.com` also timed out there. Debian apt candidates for OpenJDK/Gradle were not installed because the official SDK path was blocked and no Debian build was needed.
- **Method C — Alternate verified toolchain:** **SELECTED and SUCCEEDED.** The existing canonical Termux ARM64 pipeline (`android/build_apk.sh`) was upgraded (not replaced) to use a checksum-pinned compile-time `android.jar` from Maven Central and to generate `R.java` with the native `aapt`. The project README already documented this hand-rolled pipeline because `dl.google.com` is unreachable on this device.
- **Method D — Remote x86_64 builder / GitHub Actions:** **BLOCKED.** No remote host/credentials; GitHub API returns 404; workflow cannot be dispatched here. Existing `.github/workflows/android-native.yml` is a `workflow_dispatch` **proof** build that ships no `runtime.zip` and would still need handoff files/keystore; not used.

### 5.2 Intelligent error recovery log

| # | Observed error | Classification | Root cause / minimal fix | Before → After |
|---|---|---|---|---|
| E1 | `dl.google.com` HTTP 404 (`1449`-byte Google error page) on SDK indexes/tools/platforms; `developer.android.com/studio` HTTP 403; Debian `dl.google.com` timeout | `HTTP_NOT_FOUND` / `HTTP_TIMEOUT` | Official SDK host/artifact path unavailable from this network. Followed Method C: pinned Maven Central `android-all` API-34 `android.jar` with official-URL provenance + SHA-256 verification, no unknown mirror, no license click-through forged | Official SDK: BLOCKED; verified alternate jar downloaded/verified: RC 0 |
| E2 | `verify_toolchain.sh` initially reported false FAILs for `javac`, `keytool`, `readelf`, `unzip`, `zipalign` | `BUILD_TOOLS_MISSING` false positive (script bug) | Version-check helper passed shell redirections as literal arguments; fixed to execute argv directly, print first line, and accept `zipalign` usage exit `2` as executable (real `zipalign` gate is in `verify_apk.sh`) | `VERIFY_TOOLCHAIN_RC=1` → `RC=0` (`m21-verify-toolchain.log` → `m21-verify-toolchain-after.log`) |
| E3 | First full build: `javac` failed with 21 errors `package R does not exist` in `MainActivity.java` | `JAVA_COMPILE_FAILURE` (resource/generated source missing) | Existing `build_apk.sh` packaged resources with `aapt` but never generated `R.java`. Minimal fix: add `-m -J "$WORK/gen"` to `aapt package`, include generated `R.java` in `javac` sources. Re-ran the same build command | `BUILD_SCRIPT_RC=1` (log `xgpt-android-build-20261215183132-5d0f9fd77f21.log`) → `BUILD_SCRIPT_RC=0` (log `xgpt-android-build-20261215183242-5d0f9fd77f21.log`) |

The builder scripts also classify download/build failures (`DNS_FAILURE`, `TLS_FAILURE`, `HTTP_RATE_LIMIT/NOT_FOUND`, `DOWNLOAD_TRUNCATED`, `CHECKSUM_MISMATCH`, `ARCH_MISMATCH`, `ELF_INTERPRETER_MISSING`, `DISK_FULL`, `MEMORY_EXHAUSTED`, `PERMISSION_DENIED`, `APK_VALIDATION_FAILURE`, `SIGNING_FAILURE`, `BUILD_TOOL_ERROR`, `DEX_FAILURE`, `RUNTIME_BUNDLE_FAILURE`). Download retry is bounded (max 3 attempts in `build_environment.sh`, `--retry 2` inside each attempt); no silent `|| true` gates; no random version changes.

### 5.3 Download verification record

- Source URL: `https://repo.maven.apache.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar`
- Maven metadata `.sha256`: `6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977`
- Downloaded bytes: `137666235`
- Actual SHA-256: `6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977` (match)
- Partial download path used: `$HOME/.cache/xgpt-android-build/downloads/android-all-14-robolectric-10818077.jar.part`; installed only after checksum match via `mv`
- Installed path: `$HOME/.local/opt/android-sdk/platforms/android-34/android.jar`
- Provenance: `$HOME/.local/opt/android-sdk/platforms/android-34/PROVENANCE.txt`
- Download log: `/data/data/com.termux/files/usr/tmp/opencode/m21-android-jar-download.log` (`CURL_RC=0`, `ANDROID_JAR_READY`, `DOWNLOAD_OUTER_RC=0`)

---

## 6. Build pipeline and persistent infrastructure

### 6.1 Canonical upgrade (no parallel build system)

- `android/bundle_runtime.sh`: added `XGPT_RUNTIME_OUT` and `XGPT_RUNTIME_VERSION_FILE` overrides so Mission 21 stages a fresh bundle in cache without overwriting the old in-tree `assets/runtime.zip` / `runtime.version`; default behavior for existing callers unchanged.
- `android/build_apk.sh`: now defaults to persistent `$HOME/.local/opt/android-sdk` + `android-34` (configurable), supports `XGPT_BUILD_WORK`, `XGPT_APK_OUT`, `XGPT_STAGE_RUNTIME`, `XGPT_FORCE_RUNTIME_BUNDLE`; refuses to overwrite an explicitly requested `XGPT_APK_OUT`; generates `R.java`; runs `verify_apk.sh --require-runtime`; preserves the exact keystore/formula expected by existing tests.
- New scripts under `android/builder/`:
  - `build_environment.sh` — idempotent host/disk/tool preflight, pinned/checksummed `android.jar` bootstrap with bounded retry and provenance; cached second run RC 0.
  - `verify_toolchain.sh` — Installed / Executable / Build-verified classification with `TOOLCHAIN VERIFY OK`.
  - `build_xgpt.sh` — unique output path, staged fresh runtime bundle, full log, failure classifier, independent verify, post-build metadata + source traceability + marker.
  - `deliver_to_downloads.sh` — storage bridge check, collision-safe unique destination, hash/size verification, no overwrite, no permission bypass.
  - `README.md` — usage, paths, overrides, pinned artifact, honest Gradle/PRoot/remote status.
- `android/README.md` updated to point at the new persistent builder flow and API-34 alternate `android.jar` path.

### 6.2 Actual build command and exit code

```bash
cd /data/data/com.termux/files/home/work/XGPT-audit
bash android/builder/build_xgpt.sh
# outer capture: BUILD_SCRIPT_RC=0
```

Key build log lines:

```text
runtime.zip: 35092954 bytes
version: 20261215183242-5d0f9fd77f21
== 1/7 aapt: package manifest + resources + assets + R.java
== 2/7 javac: compile MainActivity + generated R against android.jar (Java 8 bytecode)
== 3/7 dx: dex the compiled classes
== 4/7 aapt: add classes.dex into the APK (as classes.dex at the root)
== 4b/7 native launcher: interpreter into lib/arm64-v8a
== 5/7 zipalign
== 6/7 sign (stable local key, generated once and kept outside build/)
== 7/7 verify (independent multi-method check)
APK VERIFY OK
BUILD OK
POST_BUILD_VERIFY OK
APK_BUILD_OK
BUILD_RC=0
```

Log files:

- Full build log (success): `/data/data/com.termux/files/usr/tmp/opencode/xgpt-android-build-20261215183242-5d0f9fd77f21.log`
- Console capture (success): `/data/data/com.termux/files/usr/tmp/opencode/m21-build-xgpt-console-2.log`
- Independent post-build verify log: `/data/data/com.termux/files/usr/tmp/opencode/xgpt-android-verify-20261215183242-5d0f9fd77f21.log`
- Failed first attempt log: `/data/data/com.termux/files/usr/tmp/opencode/xgpt-android-build-20261215183132-5d0f9fd77f21.log`
- Bootstrap log: `/data/data/com.termux/files/usr/tmp/opencode/m21-build-environment.log` (RC 0)
- Toolchain logs: `m21-verify-toolchain.log` (before fix RC 1), `m21-verify-toolchain-after.log` (RC 0)
- Delivery log: `m21-deliver-downloads.log` (RC 0)
- Script/source regression checks: `m21-builder-script-tests.log` (48 passed RC 0) and `m21-extra-script-tests.log` (20 passed RC 0)

### 6.3 Pre-build configuration checks

- `Core/xgpt_os/__init__.py`: `__version__ = "0.3.1"`; manifest `versionName="0.3.1"`, `versionCode="107"`; `build.gradle.kts` `versionCode = 107`, `compileSdk = 34`, `minSdk = 24`, `targetSdk = 34` — all agree.
- `Core/frontend/dist` timestamp `2026-12-15 20:43:52` is newer than Mission 18 UI source (`App.tsx`, `WorkspacePanel.tsx` at 20:03) and was included in the bundle; post-build check confirmed all 13 dist files match source.
- Old runtime bundle was stale (`DEFAULT_DISTRO = "ubuntu"`); staged new bundle contains `DEFAULT_DISTRO`/`PREFERRED_DISTRO = "debian"` and all current backend/frontend files. The snapshot in `app/project.tar.gz` was checked against current `Core/xgpt_os/device/environment.py`.

---

## 7. APK verification (all 12 gates)

New APK: `/data/data/com.termux/files/home/work/XGPT-audit/android/app/build/outputs/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk`

| # | Check | Observed evidence | Result |
|---|---|---|---|
| 1 | File exists / non-zero | `35144831` bytes | PASS |
| 2 | SHA-256 | `79d46444db02c8ce4b806eab035a60fafd8d61047ea6de7e1645e3eb1a8c43a3` | computed |
| 3 | Zip readable | `unzip -t` exit 0; `aapt dump badging` exit 0 | PASS |
| 4 | Package ID | `package: name='com.xgpt.os'` | PASS |
| 5 | Version code/name | `versionCode='107' versionName='0.3.1'` | PASS |
| 6 | min/target SDK vs manifest | `sdkVersion:'24'`, `targetSdkVersion:'34'`; manifest matches | PASS |
| 7 | Native library | `lib/arm64-v8a/libxgptpython.so` (`4632` bytes) present | PASS |
| 8 | Runtime assets | `assets/runtime.zip` (`35092954` bytes), `assets/runtime.version` (`20261215183242-5d0f9fd77f21`), `assets/offline.html` (`15292` bytes); inner bundle 3190 entries incl. `bin/python3`, `app/standalone.py`, `app/project.tar.gz`, `app/xgpt_os/app.py`, `app/frontend/dist/index.html` | PASS |
| 9 | Signature | `apksigner verify -v --print-certs`: v2 `true`, v3 `true`; DN `CN=XGPT Debug, O=XGPT, C=IR`; cert SHA-256 `99428bc60bd543004d0152c44807d8343457f7c7b94916355702f7017c24cdbd`; matches old APK signer (`OLD_APK_SIGNER=MATCH`) | PASS |
| 10 | zipalign | `zipalign -c -v -p 4` → `Verification successful` | PASS |
| 11 | Source ownership | build stamp `20261215183242-5d0f9fd77f21`; `BACKEND_FILES_VERIFIED=88`; `FRONTEND_FILES_VERIFIED=13`; project snapshot backend match; build metadata `source_head=5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9`, `working_tree_dirty=true` | PASS (traceable to HEAD + current dirty tree snapshot) |
| 12 | Independent gate | `bash android/verify_apk.sh --require-runtime <new.apk>` → `APK VERIFY OK` RC 0 | PASS |

Notes:

- `aapt dump badging` prints `platformBuildVersionName='17' platformBuildVersionCode='37' compileSdkVersion='37'` because the Termux `aapt` reads the device's Android 17 `framework-res.apk`; the app's manifest/Gradle compile/target SDK is `targetSdk=34`/`compileSdk=34` and `minSdk=24`. This is a tooling/platform-resource artifact, not a manifest mismatch.
- The APK is **debug-signed**, not release/store-ready.
- **DEVICE_INSTALL = UNVERIFIED** — no install was performed.

---

## 8. Downloads delivery

Termux shared-storage bridge check (no bypass):

```text
~/.local/files/storage/downloads -> /storage/emulated/0/Download (exists, writable)
```

Delivery command and output (`DELIVER_RC=0`):

```bash
bash android/builder/deliver_to_downloads.sh \
  android/app/build/outputs/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk
```

```text
DOWNLOADS_TRANSFER=VERIFIED
DESTINATION=/data/data/com.termux/files/home/storage/downloads/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk
SOURCE_SHA256=79d46444db02c8ce4b806eab035a60fafd8d61047ea6de7e1645e3eb1a8c43a3
DESTINATION_SHA256=79d46444db02c8ce4b806eab035a60fafd8d61047ea6de7e1645e3eb1a8c43a3
BYTES=35144831
TRANSFERRED_AT_UTC=2026-12-15T18:33:31Z
```

Destination listing confirmed: `-rw-rw---- 1 u0_a278 media_rw 35144831 .../XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk`. Existing files in Downloads (including `xgpt-os.apk`) were not overwritten.

---

## 9. Acceptance gates

| Gate | Expected | Observed result |
|---|---|---|
| SDK download (official Google SDK) | VERIFIED | **BLOCKED** — `dl.google.com` HTTP 404 from Termux, timeout inside Debian PRoot; `developer.android.com/studio` HTTP 403; no license accepted |
| SDK download (verified alternate `android.jar`) | VERIFIED | **VERIFIED** — Maven Central Robolectric `android-all` API 34, `137666235` bytes, SHA-256 `6be2218c…` matches expected + `.sha256`; provenance saved |
| SDK checksum | VERIFIED | **VERIFIED** — expected == actual (`6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977`); provenance file |
| JDK execution | VERIFIED | **VERIFIED** — OpenJDK 21.0.13.1 `java`/`javac`/`keytool`; real compile + signing succeeded |
| Gradle wrapper | VERIFIED | **BLOCKED / NOT USED** — `gradle-wrapper.properties` pins 8.10.2 but repo has no `gradlew`/`gradle-wrapper.jar`; no Gradle binary; `:app:assembleDebug` not executed; canonical project pipeline `build_apk.sh` was upgraded and used |
| Android platform | VERIFIED | **VERIFIED (alternate)** — API 34 `android.jar` checksum-verified; manifest/Gradle `compileSdk=34`, `targetSdk=34`, `minSdk=24`; official SDK platform zip blocked |
| Build-tools | VERIFIED | **VERIFIED** — ARM64 `aapt` 16.0.0.4-4, `dx` 1.16, `zipalign`, `apksigner` 0.9 (android-tools 37.0.1) build-verified; `aapt2`/`d8`/`R8` absent but not used by canonical pipeline |
| ARM64 PRoot compatibility | VERIFIED or BLOCKED | **VERIFIED for tool execution** — read-only Debian 13 PRoot probe executed `java/javac/aapt/dx/apksigner/zipalign/python3.14` via Termux PATH and saw repo/SDK (RC 0); **Debian PRoot full build not run**; build ran natively in Termux; Debian Gradle/Android SDK absent |
| Remote builder | VERIFIED or BLOCKED | **BLOCKED** — GitHub API repo `404 Not Found`; no authorized dispatch/remote x86_64 host; local `android-native.yml` proof workflow not runnable here and ships no runtime |
| APK assemble | PASS | **PASS** — `bash android/builder/build_xgpt.sh` RC 0; `BUILD OK`; new unique debug APK `35144831` bytes |
| APK package validation | PASS | **PASS** — `verify_apk.sh --require-runtime` → `APK VERIFY OK` RC 0; badging/package/version/SDK/native/assets/bundle checks pass; source file match 88 backend + 13 frontend; snapshot match |
| APK signature | PASS | **PASS** — v2+v3 verified; signer cert SHA-256 `99428bc6…`; matches existing APK signer for upgrade continuity (debug key) |
| Downloads transfer | PASS | **PASS** — unique destination in shared Downloads; source/dest SHA-256 + size match; `DOWNLOADS_TRANSFER=VERIFIED`; no overwrite |
| Source SHA traceability | VERIFIED | **VERIFIED** — HEAD `5d0f9fd77f21cd90af5a488486065e5ca6d3fbc9`, branch `main`, dirty working tree recorded (`working_tree_dirty=true`); build ID/stamp embeds short HEAD `5d0f9fd77f21`; metadata `last-build.json`; source-to-artifact hash checks pass; uncommitted work not committed |
| Device install | فقط با اجازه (only with approval) | **NOT PERFORMED / DEVICE_INSTALL = UNVERIFIED** — awaiting explicit owner approval; no uninstall/data clear/runtime restart |

**Overall Mission 21 build outcome: PASS for APK build, validation, signature, traceability, and Downloads delivery — with the Gradle/official-SDK path honestly recorded as BLOCKED and replaced by the project's upgraded verified Termux pipeline. Device install remains UNVERIFIED / awaiting approval.**

---

## 10. Remaining blockers and honest limitations

1. **Official Android SDK / Gradle Wrapper / `assembleDebug` path remains BLOCKED.** `dl.google.com` returns HTTP 404 (Debian timeout), repo has no `gradlew` or wrapper jar, and `aapt2`/`d8`/`R8`/Gradle are not installed. The APK was built by the project's canonical Termux hand-rolled pipeline using native ARM64 tools + checksum-verified Robolectric API-34 `android.jar`; it is not an AGP/Gradle build.
2. **Remote x86_64 / GitHub Actions builder was not available.** `https://api.github.com/repos/Ily024/XGPT` returned 404; no workflow dispatch or remote host was used.
3. **APK is debug-signed, not release/store-ready.** Signing identity matches the existing installed build's debug certificate (`CN=XGPT Debug`), which is good for an upgrade, but this is not a production release signature.
4. **DEVICE_INSTALL = UNVERIFIED.** No APK was installed; no existing app/data was removed or modified; no live runtime was restarted. Installation is a separate step requiring explicit owner approval.
5. **Uncommitted source / Mission 20 findings remain.** The APK was built from the current dirty working tree (`5d0f9fd` + uncommitted Mission 18/18B/20 changes and Mission 21 builder changes). Mission 20's open issues F3/F1/F2 were not fixed by Mission 21 and remain in the source base; no commit/push was performed. Live runtime still serves its older commit and was not restarted.
6. **No Android SDK license was accepted.** The alternate artifact is a Maven Central Robolectric jar with pinned SHA-256; no Google SDK license flow was bypassed because no official SDK package was downloaded.
7. **First build failed then passed.** The first build (`BUILD_SCRIPT_RC=1`) failed on missing generated `R.java`; the minimal pipeline fix was applied and the same build command succeeded (`BUILD_SCRIPT_RC=0`). Both logs are retained.

---

## 11. Evidence index

| Evidence | Path |
|---|---|
| This report | `Core/docs/XGPT-ANDROID-SDK-BOOTSTRAP-REPORT.md` |
| Builder documentation | `android/builder/README.md` |
| New APK | `android/app/build/outputs/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk` |
| Downloads copy | `$HOME/storage/downloads/XGPT-OS-0.3.1-107-20261215183242-5d0f9fd77f21-debug.apk` |
| Build metadata | `$HOME/.cache/xgpt-android-build/last-build.json` |
| Build-verified marker | `$HOME/.cache/xgpt-android-build/toolchain-build-verified.json` |
| SDK provenance | `$HOME/.local/opt/android-sdk/platforms/android-34/PROVENANCE.txt` |
| Download log | `/data/data/com.termux/files/usr/tmp/opencode/m21-android-jar-download.log` |
| Bootstrap / toolchain logs | `.../m21-build-environment.log`, `.../m21-verify-toolchain.log`, `.../m21-verify-toolchain-after.log` |
| Successful build logs | `.../xgpt-android-build-20261215183242-5d0f9fd77f21.log`, `.../m21-build-xgpt-console-2.log`, `.../xgpt-android-verify-20261215183242-5d0f9fd77f21.log` |
| Failed first build logs | `.../xgpt-android-build-20261215183132-5d0f9fd77f21.log`, `.../m21-build-xgpt-console.log` |
| Delivery log | `/data/data/com.termux/files/usr/tmp/opencode/m21-deliver-downloads.log` |
| Script regression tests | `.../m21-builder-script-tests.log` (48 passed, RC 0), `.../m21-extra-script-tests.log` (20 passed, RC 0) |
| Environment discovery logs | `.../m21-discovery-summary.log`, `.../m21-debian-proot-probe.log` |
| Git check | `git diff --check` → RC 0; no commit/push/install/restart |
