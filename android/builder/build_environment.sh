#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT Android build environment bootstrap (Termux ARM64, idempotent).
#
# Official Android SDK command-line tools / platforms on dl.google.com are
# unreachable from this device (verified HTTP 404, and timeout inside Debian
# PRoot). The existing canonical Termux pipeline (android/build_apk.sh) needs
# only:
#   - javac/keytool (Termux OpenJDK 21, installed)
#   - aapt, dx, zipalign, apksigner (Termux native packages, installed)
#   - android.jar: compile-time framework classes
#   - /system/framework/framework-res.apk: device resource table
#
# This bootstrap pins a verified compile-time android.jar from Maven Central
# (Robolectric android-all, Android 14 / API 34) with a SHA-256 check, stores
# it under $HOME/.local/opt/android-sdk, and keeps the download in
# $HOME/.cache/xgpt-android-build. No Android SDK license acceptance is
# fabricated; this artifact is not an Android Studio SDK package.
# ---------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$ANDROID_DIR/.." && pwd)"

SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-${XGPT_ANDROID_SDK:-$HOME/.local/opt/android-sdk}}}"
API="${XGPT_ANDROID_PLATFORM:-android-34}"
CACHE="${XGPT_ANDROID_CACHE:-$HOME/.cache/xgpt-android-build}"
ANDROID_JAR="$SDK/platforms/$API/android.jar"
FRAMEWORK_RES="${XGPT_FRAMEWORK_RES:-/system/framework/framework-res.apk}"

JAR_URL="https://repo.maven.apache.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar"
JAR_SHA256="6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977"
JAR_BYTES="137666235"
PART="$CACHE/downloads/android-all-14-robolectric-10818077.jar.part"
LOG_DIR="${XGPT_BUILD_LOG_DIR:-/data/data/com.termux/files/usr/tmp/opencode}"
if [ ! -d "$LOG_DIR" ] || [ ! -w "$LOG_DIR" ]; then
  LOG_DIR="$CACHE/logs"
fi

log_line() { printf '%s\n' "$*"; }

classify_curl_rc() {
  case "$1" in
    6)  echo "DNS_FAILURE" ;;
    7)  echo "CONNECT_FAILURE" ;;
    18) echo "DOWNLOAD_TRUNCATED" ;;
    22) echo "HTTP_NOT_FOUND_OR_RATE_LIMIT" ;;
    28) echo "HTTP_TIMEOUT" ;;
    35|60) echo "TLS_FAILURE" ;;
    23) echo "DISK_FULL_OR_WRITE_ERROR" ;;
    *)  echo "DOWNLOAD_FAILURE" ;;
  esac
}

die_typed() {
  local kind="$1"; shift
  printf 'BOOTSTRAP FAILED [%s]: %s\n' "$kind" "$*" >&2
  exit 1
}

log_line "== XGPT Android environment bootstrap =="
log_line "ROOT=$ROOT"
log_line "SDK=$SDK"
log_line "API=$API"
log_line "CACHE=$CACHE"

# Host check: this bootstrap targets the existing Termux ARM64 native pipeline.
if [ "$(uname -m)" != "aarch64" ] || [ ! -x "${PREFIX:-/data/data/com.termux/files/usr}/bin/python3.14" ]; then
  die_typed "ARCH_MISMATCH" "expected Termux aarch64 with python3.14; got $(uname -s) $(uname -m). On x86_64 Linux use android/builder/build_on_builder.sh."
fi
[ -r "$FRAMEWORK_RES" ] || die_typed "RESOURCE_LINK_FAILURE" "device resource table missing: $FRAMEWORK_RES"
[ -x "${PREFIX:-/data/data/com.termux/files/usr}/bin/python3.14" ] || die_typed "ELF_INTERPRETER_MISSING" "missing Termux python3.14"

mkdir -p "$SDK/platforms/$API" "$CACHE/downloads" "$LOG_DIR"

# Disk guard: need room for download + staging/APK (~137 MB + ~150 MB).
avail_kb="$(df -Pk "$CACHE" 2>/dev/null | awk 'NR==2 {print $4}')"
if [ -z "$avail_kb" ] || [ "$avail_kb" -lt 1048576 ]; then
  die_typed "DISK_FULL" "need at least 1 GiB free under $CACHE; observed ${avail_kb:-unknown} KiB"
fi
log_line "free space: $((avail_kb / 1024)) MiB"

# Verify build tools before spending time on the large download.
for tool in java javac keytool aapt dx zipalign apksigner python3.14 readelf unzip curl sha256sum; do
  command -v "$tool" >/dev/null 2>&1 || die_typed "BUILD_TOOLS_MISSING" "missing required command: $tool"
done

write_provenance() {
  local installed_sha="$1" installed_size="$2" mode="$3"
  cat > "$SDK/platforms/$API/PROVENANCE.txt" <<EOF
source_url=$JAR_URL
source_coordinate=org.robolectric:android-all:14-robolectric-10818077
android_api=34
android_release=14
expected_sha256=$JAR_SHA256
installed_sha256=$installed_sha
bytes=$installed_size
verified_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
mode=$mode
purpose=compile-time android.jar for existing Termux hand-rolled APK pipeline
EOF
}

if [ -f "$ANDROID_JAR" ]; then
  actual_sha="$(sha256sum "$ANDROID_JAR" | cut -d' ' -f1)"
  actual_size="$(wc -c < "$ANDROID_JAR")"
  if [ "$actual_sha" = "$JAR_SHA256" ]; then
    log_line "ANDROID_JAR_ALREADY_VERIFIED path=$ANDROID_JAR bytes=$actual_size sha256=$actual_sha"
    write_provenance "$actual_sha" "$actual_size" "cached-verified"
    bash "$HERE/verify_toolchain.sh"
    echo "ENVIRONMENT BOOTSTRAP OK (cached)"
    exit 0
  fi
  die_typed "CHECKSUM_MISMATCH" "existing $ANDROID_JAR has sha256 $actual_sha (expected $JAR_SHA256); refusing to overwrite an unverified artifact"
fi

log_line "download source: $JAR_URL"
log_line "expected sha256: $JAR_SHA256"
log_line "expected bytes : $JAR_BYTES"
log_line "partial path   : $PART"
log_line "install path   : $ANDROID_JAR"

attempt=1
max_attempts=3
curl_rc=1
while [ "$attempt" -le "$max_attempts" ]; do
  log_line "download attempt $attempt/$max_attempts"
  set +e
  curl -fL --retry 2 --retry-delay 5 --connect-timeout 20 -C - -o "$PART" "$JAR_URL"
  curl_rc=$?
  set -e
  if [ "$curl_rc" -eq 0 ]; then
    break
  fi
  kind="$(classify_curl_rc "$curl_rc")"
  log_line "download failed: rc=$curl_rc class=$kind attempt=$attempt"
  attempt=$((attempt + 1))
  if [ "$attempt" -le "$max_attempts" ]; then
    sleep 5
  fi
done
if [ "$curl_rc" -ne 0 ]; then
  die_typed "$(classify_curl_rc "$curl_rc")" "download failed after $max_attempts attempts; partial file kept at $PART"
fi

actual_sha="$(sha256sum "$PART" | cut -d' ' -f1)"
actual_size="$(wc -c < "$PART")"
log_line "downloaded bytes: $actual_size"
log_line "downloaded sha256: $actual_sha"
if [ "$actual_sha" != "$JAR_SHA256" ] || [ "$actual_size" != "$JAR_BYTES" ]; then
  die_typed "CHECKSUM_MISMATCH" "downloaded artifact is invalid (bytes=$actual_size sha256=$actual_sha); partial kept at $PART and not installed"
fi

if [ -e "$ANDROID_JAR" ]; then
  die_typed "PERMISSION_DENIED" "destination appeared concurrently: $ANDROID_JAR; refusing to overwrite"
fi
mv "$PART" "$ANDROID_JAR"
chmod 0644 "$ANDROID_JAR"

write_provenance "$actual_sha" "$actual_size" "downloaded-verified"

log_line "ANDROID_JAR_INSTALLED path=$ANDROID_JAR bytes=$actual_size sha256=$actual_sha"
bash "$HERE/verify_toolchain.sh"
echo "ENVIRONMENT BOOTSTRAP OK"
