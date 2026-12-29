#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT Termux ARM64 build toolchain verification (read-only).
#
# Classifies every dependency in three separate levels:
#   Installed       - file/package is present on disk
#   Executable      - the binary/script actually runs and returns a version
#   Build-verified  - a real successful build signed/badged this exact tree
#
# A version string alone is never treated as build proof. The Build-verified
# marker is written only by build_xgpt.sh after a successful APK validation.
# ---------------------------------------------------------------------------
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$ANDROID_DIR/.." && pwd)"

SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-${XGPT_ANDROID_SDK:-$HOME/.local/opt/android-sdk}}}"
API="${XGPT_ANDROID_PLATFORM:-android-34}"
ANDROID_JAR="$SDK/platforms/$API/android.jar"
FRAMEWORK_RES="${XGPT_FRAMEWORK_RES:-/system/framework/framework-res.apk}"
KEYSTORE="${XGPT_KEYSTORE:-$ANDROID_DIR/keystore/debug.keystore}"
CACHE="${XGPT_ANDROID_CACHE:-$HOME/.cache/xgpt-android-build}"
EXPECTED_JAR_SHA="${XGPT_ANDROID_JAR_SHA256:-6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977}"
MARKER="$CACHE/toolchain-build-verified.json"
fail=0

ok()   { printf '  PASS  %-18s %s\n' "$1" "$2"; }
bad()  { printf '  FAIL  %-18s %s\n' "$1" "$2"; fail=1; }
info() { printf '  INFO  %-18s %s\n' "$1" "$2"; }

echo "== XGPT Android toolchain verification =="
echo "root       : $ROOT"
echo "android    : $ANDROID_DIR"
echo "sdk        : $SDK"
echo "platform   : $API"
echo "cache      : $CACHE"

echo
echo "-- Build host --"
if [ -d "${PREFIX:-/data/data/com.termux/files/usr}" ] && command -v getprop >/dev/null 2>&1; then
  ok "host" "Termux $(getprop ro.build.version.release 2>/dev/null || echo '?') / API $(getprop ro.build.version.sdk 2>/dev/null || echo '?') / $(uname -m)"
else
  info "host" "non-Termux $(uname -s) $(uname -m) (this native pipeline expects Termux ARM64; use build_on_builder.sh on x86_64)"
fi

echo
echo "-- Required commands (Installed / Executable) --"
check_cmd() {
  local name="$1"; shift
  local path out first rc
  path="$(command -v "$name" 2>/dev/null || true)"
  if [ -z "$path" ]; then
    bad "$name" "not installed"
    return
  fi
  out="$("$@" 2>&1)"; rc=$?
  first="${out%%$'\n'*}"
  # zipalign prints its usage and exits 2 when invoked with no arguments; its
  # real build use is exercised by build_xgpt.sh / verify_apk.sh.
  if { [ "$rc" -eq 0 ] || { [ "$name" = "zipalign" ] && [ "$rc" -eq 2 ]; }; } && [ -n "$first" ]; then
    ok "$name" "$path | $first"
  else
    bad "$name" "$path installed but executable check failed rc=$rc: $first"
  fi
}

check_cmd java java -version
check_cmd javac javac -version
check_cmd keytool keytool -version
check_cmd aapt aapt version
check_cmd dx dx --version
check_cmd zipalign zipalign
check_cmd apksigner apksigner version
check_cmd python3.14 python3.14 --version
check_cmd readelf readelf --version
check_cmd unzip unzip -v
check_cmd sha256sum sha256sum --version
check_cmd curl curl --version

echo
echo "-- Optional tools not used by the canonical Termux pipeline --"
for optional in aapt2 d8 r8 gradle; do
  if command -v "$optional" >/dev/null 2>&1; then
    info "$optional" "present at $(command -v "$optional") (not required by build_apk.sh)"
  else
    info "$optional" "not installed (not required by build_apk.sh; AGP/wrapper path is blocked)"
  fi
done
if [ -f "$ANDROID_DIR/gradlew" ] && [ -f "$ANDROID_DIR/gradle/wrapper/gradle-wrapper.jar" ]; then
  info "gradle wrapper" "present"
else
  info "gradle wrapper" "absent (wrapper properties pin 8.10.2; no gradlew/jar in repo)"
fi

echo
echo "-- Verified SDK substitute and resource input --"
if [ -f "$ANDROID_JAR" ]; then
  actual_sha="$(sha256sum "$ANDROID_JAR" | cut -d' ' -f1)"
  size="$(wc -c < "$ANDROID_JAR")"
  if [ "$actual_sha" = "$EXPECTED_JAR_SHA" ]; then
    ok "android.jar" "$ANDROID_JAR | $size bytes | sha256 $actual_sha"
  else
    bad "android.jar" "checksum mismatch at $ANDROID_JAR: expected $EXPECTED_JAR_SHA got $actual_sha"
  fi
else
  bad "android.jar" "missing $ANDROID_JAR (run android/builder/build_environment.sh)"
fi

if [ -r "$FRAMEWORK_RES" ]; then
  ok "framework-res" "$FRAMEWORK_RES | $(wc -c < "$FRAMEWORK_RES") bytes"
else
  bad "framework-res" "missing or unreadable $FRAMEWORK_RES"
fi

if [ -f "$KEYSTORE" ]; then
  ok "signing key" "$KEYSTORE (exists; material never printed)"
else
  bad "signing key" "missing $KEYSTORE"
fi

echo
echo "-- Storage --"
avail_kb="$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {print $4}')"
if [ -n "$avail_kb" ] && [ "$avail_kb" -ge 1048576 ]; then
  ok "free disk" "$((avail_kb / 1024)) MiB available on repository filesystem"
else
  bad "free disk" "less than 1 GiB available (${avail_kb:-unknown} KiB)"
fi

echo
echo "-- Build-verified proof --"
if [ -f "$MARKER" ]; then
  ok "build marker" "$MARKER"
  python3 - "$MARKER" <<'PY' 2>/dev/null || true
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print("  INFO  build-verified     ", json.dumps({
        "apk": data.get("apk_path"),
        "sha256": data.get("apk_sha256"),
        "build_id": data.get("build_id"),
        "timestamp": data.get("timestamp"),
    }, ensure_ascii=False))
except Exception as exc:
    print(f"  INFO  build-verified      marker unreadable: {exc}")
PY
else
  info "build marker" "none yet (Installed/Executable only; Build-verified requires a successful build_xgpt.sh run)"
fi

echo
if [ "$fail" -eq 0 ]; then
  echo "TOOLCHAIN VERIFY OK"
  exit 0
fi
echo "TOOLCHAIN VERIFY FAILED"
exit 1
