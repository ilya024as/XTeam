#!/usr/bin/env bash
# XGPT Route A builder (x86_64 host). UNVERIFIED until run on x86_64 and the
# output APK passes android/verify_apk.sh on the device. See BUILDER.md.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "$HERE/.." && pwd)"
cd "$ANDROID_DIR"

die() { printf 'BUILDER FAILED: %s\n' "$*" >&2; exit 1; }

arch="$(uname -m)"
[ "$arch" = "x86_64" ] || die "expected x86_64 builder, got $arch (the phone is aarch64; use BUILDER.md Route A host)"
command -v java >/dev/null 2>&1 || die "missing java (need JDK 21)"
java -version 2>&1 | head -1

RUNTIME_ZIP="${XGPT_RUNTIME_ZIP:-$ANDROID_DIR/app/src/main/assets/runtime.zip}"
[ -f "$RUNTIME_ZIP" ] || die "runtime.zip not found at $RUNTIME_ZIP (handoff file required; see BUILDER.md)"
KEYSTORE="${XGPT_KEYSTORE:-$ANDROID_DIR/keystore/debug.keystore}"
[ -f "$KEYSTORE" ] || die "keystore not found at $KEYSTORE (handoff file required; never commit it)"

if [ -z "${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}" ]; then
  die "ANDROID_HOME unset: install the Android SDK on the builder first (platforms;android-35, build-tools;35.0.0)"
fi
SDK_ROOT="${ANDROID_HOME:-$ANDROID_SDK_ROOT}"
[ -f "$SDK_ROOT/platforms/android-35/android.jar" ] || \
  die "missing $SDK_ROOT/platforms/android-35/android.jar (sdkmanager 'platforms;android-35')"
BUILD_TOOLS_NAME="$(ls "$SDK_ROOT/build-tools/" 2>/dev/null | grep '^35\.' | sort -V | tail -1 || true)"
[ -n "$BUILD_TOOLS_NAME" ] || \
  die "missing build-tools 35.x under $SDK_ROOT/build-tools (sdkmanager 'build-tools;35.0.0')"
BUILD_TOOLS="$SDK_ROOT/build-tools/$BUILD_TOOLS_NAME"
[ -x "$BUILD_TOOLS/apksigner" ] || die "missing $BUILD_TOOLS/apksigner (build-tools 35.x is incomplete)"
[ -x "$BUILD_TOOLS/zipalign" ] || die "missing $BUILD_TOOLS/zipalign (build-tools 35.x is incomplete)"

GRADLE_BIN=""
if [ -x "$ANDROID_DIR/gradlew" ]; then
  GRADLE_BIN="$ANDROID_DIR/gradlew"
elif command -v gradle >/dev/null 2>&1; then
  gradle --version >/dev/null 2>&1 || die "gradle present but not runnable"
  [ -f "$ANDROID_DIR/gradle/wrapper/gradle-wrapper.jar" ] || \
    gradle wrapper --gradle-version 8.10.2 --distribution-type bin
  GRADLE_BIN="$ANDROID_DIR/gradlew"
else
  die "no gradlew and no gradle on PATH: install Gradle 8.10.2 on the builder, then rerun"
fi

printf 'runtime.zip : %s (%s bytes)\n' "$RUNTIME_ZIP" "$(wc -c < "$RUNTIME_ZIP")"
printf 'keystore    : %s\n' "$KEYSTORE"
printf 'gradle      : %s\n' "$GRADLE_BIN"
rm -f "$ANDROID_DIR/app/build/outputs/xgpt.apk"
"$GRADLE_BIN" :app:assembleDebug --no-daemon
APK="$(find "$ANDROID_DIR/app/build/outputs" -name '*.apk' | head -1)"
[ -n "$APK" ] || die "Gradle reported success but no APK was produced"

# Gradle's debug buildType signs with whatever auto-generated key the builder
# happens to have (~/.android/debug.keystore), i.e. the runner's identity, not
# the phone's. Such an APK passes every content check and still cannot be
# installed over the existing app: `pm install -r` rejects it with
# INSTALL_FAILED_UPDATE_INCOMPATIBLE, and the only remaining "fix" is uninstall,
# which deletes the owner's private database. So: re-align and re-sign with the
# handoff keystore, then prove the certificate.
KS_PASS="${XGPT_KEYSTORE_PASS:-android}"
KS_ALIAS="${XGPT_KEYSTORE_ALIAS:-androiddebugkey}"
EXPECTED_DN="${XGPT_EXPECTED_SIGNER_DN:-CN=XGPT Debug}"
ALIGNED="$ANDROID_DIR/app/build/work/xgpt-aligned.apk"
SIGNED="$ANDROID_DIR/app/build/outputs/xgpt.apk"
mkdir -p "$(dirname "$ALIGNED")"
printf '\nsigning with the handoff keystore (alias %s)\n' "$KS_ALIAS"
"$BUILD_TOOLS/zipalign" -f -p 4 "$APK" "$ALIGNED"
"$BUILD_TOOLS/apksigner" sign \
  --ks "$KEYSTORE" --ks-key-alias "$KS_ALIAS" \
  --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" \
  --out "$SIGNED" "$ALIGNED"
"$BUILD_TOOLS/apksigner" verify --print-certs "$SIGNED" | grep -qF "$EXPECTED_DN" || \
  die "signed APK does not carry the expected signer '$EXPECTED_DN'; upgrading the installed app would fail"

# The handoff build is the production build: run the same gate the phone runs.
# A proof build legitimately has no engine; this one must, or it is only a
# Termux client. Single source of truth: android/verify_apk.sh --require-runtime.
bash "$ANDROID_DIR/verify_apk.sh" --require-runtime "$SIGNED" || \
  die "signed APK failed verification (see the FAIL lines above)"

printf '\nBUILDER OK: %s (%s bytes)\n' "$SIGNED" "$(wc -c < "$SIGNED")"
printf 'sha256    : %s\n' "$(sha256sum "$SIGNED" | cut -d' ' -f1)"
printf 'Next: transfer this single file to the phone and run\n'
printf '      bash android/verify_apk.sh --require-runtime <builder-apk>\n'
