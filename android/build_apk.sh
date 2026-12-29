#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT standalone capsule — reproducible APK build (no Android SDK download).
#
# Why a hand-rolled pipeline: dl.google.com (the Android SDK/AGP host) is not
# reachable from this device, so the Android Gradle Plugin cannot provision
# build-tools. Every tool we need is already installed from Termux:
#   aapt, dx, zipalign, apksigner, javac/keytool (OpenJDK 21)
# plus two local inputs:
#   - android.jar  (Robolectric android-all: 53k framework classes)
#   - framework-res.apk read from the device itself (resources.arsc)
#
# Output: android/app/build/outputs/xgpt.apk  (zipaligned + debug-signed)
# ---------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="$(cd "$HERE/../Core" && pwd)"
SRC="$HERE/app/src/main"
BUILD="$HERE/app/build"
OUT="$BUILD/outputs"
WORK="${XGPT_BUILD_WORK:-$BUILD/work}"
APK_OUT="${XGPT_APK_OUT:-$OUT/xgpt.apk}"

SDK="${XGPT_ANDROID_SDK:-$HOME/.local/opt/android-sdk}"
ANDROID_PLATFORM="${XGPT_ANDROID_PLATFORM:-android-34}"
ANDROID_JAR="$SDK/platforms/$ANDROID_PLATFORM/android.jar"
FRAMEWORK_RES="${XGPT_FRAMEWORK_RES:-/system/framework/framework-res.apk}"
KEYSTORE="${XGPT_KEYSTORE:-$HERE/keystore/debug.keystore}"

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die()  { printf 'BUILD FAILED: %s\n' "$*" >&2; exit 1; }

for tool in aapt dx javac keytool zipalign apksigner; do
  command -v "$tool" >/dev/null 2>&1 || die "missing tool: $tool"
done
[ -f "$ANDROID_JAR" ]   || die "android.jar not found at $ANDROID_JAR (set XGPT_ANDROID_SDK)"
[ -f "$FRAMEWORK_RES" ] || die "framework-res.apk not found at $FRAMEWORK_RES"

# The product ships a real runtime, not a Termux shortcut. (Re)build the
# measured bundle when it is missing or the backend/dashboard changed since it
# was produced, so one command still yields a current standalone APK.
SOURCE_ASSETS="$SRC/assets"
ASSETS_DIR="$SOURCE_ASSETS"
RUNTIME_ZIP="$SOURCE_ASSETS/runtime.zip"
RUNTIME_VERSION_FILE="$SOURCE_ASSETS/runtime.version"
NEEDS_BUNDLE=0
if [ "${XGPT_FORCE_RUNTIME_BUNDLE:-0}" = "1" ] || [ ! -f "$RUNTIME_ZIP" ]; then
  NEEDS_BUNDLE=1
elif find "$CORE/xgpt_os" "$CORE/frontend/dist" "$HERE/bundle_runtime.sh" -type f -newer "$RUNTIME_ZIP" -print -quit | grep -q .; then
  NEEDS_BUNDLE=1
fi

rm -rf "$WORK"
mkdir -p "$WORK" "$OUT" "$(dirname "$APK_OUT")"
if [ "${XGPT_STAGE_RUNTIME:-0}" = "1" ]; then
  ASSETS_DIR="$WORK/assets"
  mkdir -p "$ASSETS_DIR"
  cp -a "$SOURCE_ASSETS/." "$ASSETS_DIR/"
  RUNTIME_ZIP="$ASSETS_DIR/runtime.zip"
  RUNTIME_VERSION_FILE="$ASSETS_DIR/runtime.version"
fi
if [ "$NEEDS_BUNDLE" -eq 1 ]; then
  step "0/7  bundle: measured Python runtime + backend + dashboard"
  if [ "$ASSETS_DIR" = "$SOURCE_ASSETS" ]; then
    "$HERE/bundle_runtime.sh"
  else
    XGPT_RUNTIME_OUT="$RUNTIME_ZIP" \
      XGPT_RUNTIME_VERSION_FILE="$RUNTIME_VERSION_FILE" \
      "$HERE/bundle_runtime.sh"
  fi
fi
[ -f "$RUNTIME_ZIP" ] || die "runtime.zip not found at $RUNTIME_ZIP"
[ -f "$RUNTIME_VERSION_FILE" ] || die "runtime.version not found at $RUNTIME_VERSION_FILE"
if [ -n "${XGPT_APK_OUT:-}" ] && [ -e "$APK_OUT" ]; then
  die "output APK already exists: $APK_OUT (refusing to overwrite; choose a new XGPT_APK_OUT)"
fi

step "1/7  aapt: package manifest + resources + assets + R.java"
mkdir -p "$WORK/gen"
aapt package -f -m \
  -J "$WORK/gen" \
  -0 zip \
  -M "$SRC/AndroidManifest.xml" \
  -S "$SRC/res" \
  -A "$ASSETS_DIR" \
  -I "$FRAMEWORK_RES" \
  -F "$WORK/base.apk"

step "2/7  javac: compile MainActivity + generated R against android.jar (Java 8 bytecode)"
mkdir -p "$WORK/classes"
javac --release 8 -Xlint:-options \
  -classpath "$ANDROID_JAR" \
  -d "$WORK/classes" \
  $(find "$WORK/gen" "$SRC/java" -name '*.java')

step "3/7  dx: dex the compiled classes"
dx --dex --output="$WORK/classes.dex" "$WORK/classes"

step "4/7  aapt: add classes.dex into the APK (as classes.dex at the root)"
# aapt keeps the file's own name: run it from inside $WORK so the entry is
# exactly "classes.dex" — a full path would make the runtime unable to load it.
(cd "$WORK" && aapt add base.apk classes.dex >/dev/null)

# Android 10+ refuses to execve() a binary stored in the app's writable data
# directory (EACCES for targetSdk >= 29). The only executable location the
# framework provides is nativeLibraryDir, so the interpreter is also shipped
# as a native library and started through /system/bin/linker64.
PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
step "4b/7 native launcher: interpreter into lib/arm64-v8a"
[ -x "$PREFIX/bin/python3.14" ] || die "missing $PREFIX/bin/python3.14 (set PREFIX)"
mkdir -p "$WORK/lib/arm64-v8a"
cp -aL "$PREFIX/bin/python3.14" "$WORK/lib/arm64-v8a/libxgptpython.so"
(cd "$WORK" && aapt add base.apk lib/arm64-v8a/libxgptpython.so >/dev/null)

step "5/7  zipalign"
zipalign -f -p 4 "$WORK/base.apk" "$WORK/aligned.apk"

step "6/7  sign (stable local key, generated once and kept outside build/)"
# A debug key inside app/build/ vanishes with every clean build, which changes
# the app's signing identity and makes `pm install -r` fail with
# INSTALL_FAILED_UPDATE_INCOMPATIBLE — the only remaining "fix" is uninstall,
# which deletes the owner's local data. Keep the identity in android/keystore/.
if [ ! -f "$KEYSTORE" ]; then
  mkdir -p "$(dirname "$KEYSTORE")"
  keytool -genkeypair -keystore "$KEYSTORE" \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass android -keypass android \
    -dname "CN=XGPT Debug, O=XGPT, C=IR" >/dev/null 2>&1
fi
apksigner sign \
  --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --out "$APK_OUT" "$WORK/aligned.apk"

step "7/7  verify (independent multi-method check)"
bash "$HERE/verify_apk.sh" --require-runtime "$APK_OUT" || die "APK verification failed"

printf '\nAPK: %s (%s bytes)\n' "$APK_OUT" "$(wc -c < "$APK_OUT")"
printf 'BUILD OK\n'
