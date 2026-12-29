# XGPT external builder handoff (Route A)

Owner decision 2026-12-13: native builds run on an **external x86_64 builder**
(local machine or GitHub Actions `ubuntu-latest`), not on the phone. This kit
is preparation only — **UNVERIFIED** until someone actually runs it on x86_64
and the resulting APK passes `android/verify_apk.sh` back on the device.

## Inputs the builder needs (never commit these)

| Input | Why | Current device source |
|---|---|---|
| `runtime.zip` (~33 MB) | Python Core bundle the APK ships | `android/app/src/main/assets/runtime.zip` (device-built; transferring the file is the Route A handoff) |
| Signing keystore | Upgrade continuity: a different key breaks `pm install -r` and uninstall loses the private DB | `android/keystore/debug.keystore` (gitignored; transfer out-of-band only) |
| Repo checkout | Sources + Gradle files | this repository at the agreed revision |

The Termux-measured Python 3.14 bundle is carried over as a file; cross-building
it from scratch on the builder is a separate, unproven infra task — do not
attempt it silently.

## Builder environment (pin exactly)

- x86_64 Linux, JDK 21 (matches the device OpenJDK 21.0.13).
- Android SDK: `platforms;android-35`, `build-tools;35.0.0`
  (`compileSdk 34` in the current module also works with platform 34; 35 is
  what the hand pipeline's `android.jar` targets).
- Gradle wrapper generated on the builder against **8.10.2**
  (`android/gradle/wrapper/gradle-wrapper.properties` already pins it; there is
  no `gradlew`/wrapper jar in the repo today).
- AGP **8.5.2** as declared in `android/build.gradle.kts`. Kotlin/Compose
  plugin + BOM versions are pinned when the native scaffold lands (Phase 1) —
  not before, and never guessed here.

## Build (manual)

```bash
export XGPT_RUNTIME_ZIP=/path/to/runtime.zip
export XGPT_KEYSTORE=/path/to/debug.keystore
# Optional, default android / androiddebugkey / "CN=XGPT Debug":
# export XGPT_KEYSTORE_PASS=... XGPT_KEYSTORE_ALIAS=... XGPT_EXPECTED_SIGNER_DN=...
bash android/builder/build_on_builder.sh   # inputs, wrapper, Gradle, re-sign, gates
```

The script does **not** trust Gradle's output as-is. Gradle's `debug` buildType
signs with whatever auto-generated key the builder happens to have, which is the
runner's identity, not the phone's: such an APK passes every content check and
still cannot be installed over the installed app (`pm install -r` →
`INSTALL_FAILED_UPDATE_INCOMPATIBLE`, and the only "fix" is uninstall, which
deletes the owner's private database). So the script re-aligns (`zipalign`) and
re-signs (`apksigner --ks "$XGPT_KEYSTORE"`) with the handoff key, then fails
unless `apksigner verify --print-certs` reports the expected DN. Finally it runs
`android/verify_apk.sh --require-runtime` on the signed file, so "green build,
missing engine" cannot be handed off: that gate opens `assets/runtime.zip` and
requires `bin/python3`, `app/standalone.py`, `app/project.tar.gz` and a
non-empty `assets/runtime.version` build stamp (the file is a stamp — the
device-built APK carries `202612122056` — not a product version).

Equivalent CI: `.github/workflows/android-native.yml` (`workflow_dispatch`
only) proves the external Gradle build of the current module on
`ubuntu-latest` and uploads the APK as a run artifact. It consumes no secrets
and ships no `runtime.zip`, so it is a **proof build**: run 49168754411 on
`9a40c6e` produced `APK VERIFY OK` with 13/13 checks, `versionName 0.3.1`,
`versionCode 107`, certificate `CN=Android Debug` (the runner's), and no
`assets/runtime.zip` in the archive. That is exactly why the production path
needs the handoff files and the `--require-runtime` gate below.

## Back on the device (acceptance, unchanged)

1. `bash android/verify_apk.sh --require-runtime <builder-apk>` → must print
   `APK VERIFY OK`. Without `--require-runtime` (or
   `XGPT_REQUIRE_RUNTIME=1`) the script checks the capsule shell only, which is
   right for a proof build and wrong for a product build; the flag opens the
   shipped `assets/runtime.zip` and requires `bin/python3`, `app/standalone.py`,
   `app/project.tar.gz` and a non-empty build stamp.
2. Install/upgrade only through the witnessed routes in
   `Installer.py --install-app` and only with explicit owner approval.
3. Signing identity must match the installed app (`CN=XGPT Debug` today);
   any mismatch = stop, never uninstall-to-force.
