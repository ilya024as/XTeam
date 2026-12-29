#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT reproducible APK build (Termux ARM64 native pipeline).
#
# Upgrades the canonical android/build_apk.sh flow rather than replacing it:
#   - uses the verified android.jar from android/builder/build_environment.sh
#   - stages a fresh runtime bundle in the cache so the old assets/runtime.zip
#     and old APK are never overwritten
#   - writes a uniquely named, signed, verified APK
#   - records source-to-artifact traceability and a build-verified marker
#
# Device installation is deliberately OUT OF SCOPE (requires owner approval).
# ---------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$ANDROID_DIR/.." && pwd)"
CORE="$ROOT/Core"

SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-${XGPT_ANDROID_SDK:-$HOME/.local/opt/android-sdk}}}"
API="${XGPT_ANDROID_PLATFORM:-android-34}"
CACHE="${XGPT_ANDROID_CACHE:-$HOME/.cache/xgpt-android-build}"
LOG_DIR="${XGPT_BUILD_LOG_DIR:-/data/data/com.termux/files/usr/tmp/opencode}"
if [ ! -d "$LOG_DIR" ] || [ ! -w "$LOG_DIR" ]; then
  mkdir -p "$CACHE/logs"
  LOG_DIR="$CACHE/logs"
fi
mkdir -p "$CACHE"

die() { printf 'BUILD FAILED: %s\n' "$*" >&2; exit 1; }

classify_build_failure() {
  local log="$1"
  if grep -qiE 'No space left on device' "$log"; then
    echo "DISK_FULL"
  elif grep -qiE 'OutOfMemoryError|Cannot allocate memory' "$log"; then
    echo "MEMORY_EXHAUSTED"
  elif grep -qE '\.java:[0-9]+: error:|invalid flag|class file|UnsupportedClassVersion' "$log"; then
    echo "JAVA_VERSION_MISMATCH_OR_COMPILE_FAILURE"
  elif grep -qiE 'Permission denied|EPERM|EACCES' "$log"; then
    echo "PERMISSION_DENIED"
  elif grep -qE 'APK VERIFY FAILED|APK verification failed' "$log"; then
    echo "APK_VALIDATION_FAILURE"
  elif grep -qE 'DOES NOT VERIFY|Failed to sign|apksigner sign' "$log"; then
    echo "SIGNING_FAILURE"
  elif grep -qE 'ERROR: |error: ' "$log"; then
    echo "BUILD_TOOL_ERROR"
  elif grep -qE 'dx --dex|dx:|DEX_FAILURE' "$log"; then
    echo "DEX_FAILURE"
  elif grep -qE 'bundle_runtime|standalone.py|runtime.zip' "$log"; then
    echo "RUNTIME_BUNDLE_FAILURE"
  else
    echo "UNKNOWN_BUILD_FAILURE"
  fi
}

VERSION="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$CORE/xgpt_os/__init__.py" | head -1)"
VERSION_CODE="$(sed -n 's/.*android:versionCode="\([0-9][0-9]*\)".*/\1/p' \
  "$ANDROID_DIR/app/src/main/AndroidManifest.xml" | head -1)"
[ -n "$VERSION" ] || die "could not read product version from Core/xgpt_os/__init__.py"
[ -n "$VERSION_CODE" ] || die "could not read versionCode from AndroidManifest.xml"

HEAD_SHA="$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
HEAD_SHORT="$(git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)"
BUILD_ID="${XGPT_BUILD_ID:-$(date -u +%Y%m%d%H%M%S)-$HEAD_SHORT}"
case "$BUILD_ID" in
  *[!A-Za-z0-9._-]*|"") die "invalid BUILD_ID: $BUILD_ID" ;;
esac

APK_OUT="${XGPT_APK_OUT:-$ANDROID_DIR/app/build/outputs/XGPT-OS-$VERSION-$VERSION_CODE-$BUILD_ID-debug.apk}"
if [ -e "$APK_OUT" ]; then
  die "refusing to overwrite existing APK: $APK_OUT (choose a new XGPT_BUILD_ID/XGPT_APK_OUT)"
fi
mkdir -p "$(dirname "$APK_OUT")"

LOG_FILE="$LOG_DIR/xgpt-android-build-$BUILD_ID.log"
: > "$LOG_FILE"
{
  echo "== XGPT APK build $BUILD_ID =="
  echo "timestamp_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "root=$ROOT"
  echo "head=$HEAD_SHA"
  echo "branch=$(git -C "$ROOT" branch --show-current 2>/dev/null || echo unknown)"
  echo "version=$VERSION versionCode=$VERSION_CODE"
  echo "sdk=$SDK api=$API"
  echo "apk_out=$APK_OUT"
  echo
} >> "$LOG_FILE"

printf '== preflight toolchain ==\n'
if ! bash "$HERE/verify_toolchain.sh" >> "$LOG_FILE" 2>&1; then
  tail -40 "$LOG_FILE" >&2
  die "toolchain verification failed (see $LOG_FILE)"
fi
# Show the verification summary on the console too.
bash "$HERE/verify_toolchain.sh"

export XGPT_ANDROID_SDK="$SDK"
export XGPT_ANDROID_PLATFORM="$API"
export XGPT_APK_OUT="$APK_OUT"
export XGPT_BUILD_WORK="$CACHE/work"
export XGPT_STAGE_RUNTIME="1"
export XGPT_FORCE_RUNTIME_BUNDLE="${XGPT_FORCE_RUNTIME_BUNDLE:-1}"
export XGPT_RUNTIME_VERSION="${XGPT_RUNTIME_VERSION:-$BUILD_ID}"
export XGPT_KEYSTORE="${XGPT_KEYSTORE:-$ANDROID_DIR/keystore/debug.keystore}"

printf '\n== build: android/build_apk.sh (log: %s) ==\n' "$LOG_FILE"
set +e
bash "$ANDROID_DIR/build_apk.sh" 2>&1 | tee -a "$LOG_FILE"
BUILD_RC=${PIPESTATUS[0]}
set -e
echo "BUILD_RC=$BUILD_RC" >> "$LOG_FILE"
if [ "$BUILD_RC" -ne 0 ]; then
  kind="$(classify_build_failure "$LOG_FILE")"
  echo "BUILD_ERROR_CLASS=$kind" >> "$LOG_FILE"
  printf '\nBUILD FAILED: rc=%s class=%s (see %s)\n' "$BUILD_RC" "$kind" "$LOG_FILE" >&2
  exit "$BUILD_RC"
fi
[ -s "$APK_OUT" ] || die "build reported success but APK is missing/empty: $APK_OUT"

printf '\n== post-build verification + source traceability ==\n'
POST_LOG="$LOG_DIR/xgpt-android-verify-$BUILD_ID.log"
if ! bash "$ANDROID_DIR/verify_apk.sh" --require-runtime "$APK_OUT" 2>&1 | tee "$POST_LOG" | tee -a "$LOG_FILE"; then
  die "independent verify_apk.sh failed after build (see $POST_LOG)"
fi

python3 - "$APK_OUT" "$ANDROID_DIR" "$CORE" "$CACHE" "$BUILD_ID" "$VERSION" "$VERSION_CODE" "$HEAD_SHA" <<'PY'
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

apk = Path(sys.argv[1])
android_dir = Path(sys.argv[2])
core = Path(sys.argv[3])
cache = Path(sys.argv[4])
build_id, version, version_code, head = sys.argv[5:9]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"POST_BUILD_VALIDATION_FAILED: {message}")


apk_bytes = apk.read_bytes()
apk_sha = sha256_bytes(apk_bytes)
with zipfile.ZipFile(io.BytesIO(apk_bytes)) as outer:
    names = set(outer.namelist())
    required = {
        "assets/offline.html",
        "assets/runtime.version",
        "assets/runtime.zip",
        "classes.dex",
        "lib/arm64-v8a/libxgptpython.so",
    }
    missing = sorted(required - names)
    if missing:
        fail(f"APK missing entries: {missing}")
    runtime_stamp = outer.read("assets/runtime.version").decode("utf-8", "replace").strip()
    runtime_zip = outer.read("assets/runtime.zip")
runtime_sha = sha256_bytes(runtime_zip)

with zipfile.ZipFile(io.BytesIO(runtime_zip)) as inner:
    inner_names = set(inner.namelist())
    for needed in ("bin/python3", "app/standalone.py", "app/project.tar.gz", "app/xgpt_os/app.py", "app/frontend/dist/index.html"):
        if needed not in inner_names:
            fail(f"runtime bundle missing {needed}")

    # Source-to-artifact traceability: current backend and frontend build must
    # be byte-identical inside the shipped runtime bundle.
    backend_checked = 0
    for src in sorted((core / "xgpt_os").rglob("*")):
        if not src.is_file() or "__pycache__" in src.parts:
            continue
        rel = src.relative_to(core).as_posix()
        entry = "app/" + rel
        if entry not in inner_names:
            fail(f"runtime bundle missing current backend file {entry}")
        if sha256_bytes(src.read_bytes()) != sha256_bytes(inner.read(entry)):
            fail(f"runtime bundle backend drift detected in {entry}")
        backend_checked += 1

    frontend_checked = 0
    for src in sorted((core / "frontend" / "dist").rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(core / "frontend" / "dist").as_posix()
        entry = "app/frontend/dist/" + rel
        if entry not in inner_names:
            fail(f"runtime bundle missing current frontend file {entry}")
        if sha256_bytes(src.read_bytes()) != sha256_bytes(inner.read(entry)):
            fail(f"runtime bundle frontend drift detected in {entry}")
        frontend_checked += 1

    env_entry = inner.read("app/xgpt_os/device/environment.py").decode("utf-8", "replace")
    if 'PREFERRED_DISTRO = "debian"' not in env_entry:
        fail("shipped environment.py does not contain the Debian-first contract")

    # Project snapshot carried for in-app Linux setup must contain current backend too.
    project_bytes = inner.read("app/project.tar.gz")
    with tarfile.open(fileobj=io.BytesIO(project_bytes), mode="r:gz") as tar:
        snapshot_ok = False
        expected = (core / "xgpt_os" / "device" / "environment.py").read_bytes()
        try:
            member = tar.extractfile("./Core/xgpt_os/device/environment.py") or tar.extractfile("Core/xgpt_os/device/environment.py")
        except KeyError:
            member = None
        if member is not None and member.read() == expected:
            snapshot_ok = True
        if not snapshot_ok:
            fail("project.tar.gz snapshot does not match current backend")

badging = subprocess.run(
    ["aapt", "dump", "badging", str(apk)], capture_output=True, text=True, check=False
).stdout
if f"package: name='com.xgpt.os' versionCode='{version_code}' versionName='{version}'" not in badging:
    fail("aapt badging package/version mismatch")
if "sdkVersion:'24'" not in badging or "targetSdkVersion:'34'" not in badging:
    fail("aapt badging min/target SDK mismatch")

certs = subprocess.run(
    ["apksigner", "verify", "--print-certs", str(apk)], capture_output=True, text=True, check=False
).stdout
match = re.search(r"certificate SHA-256 digest:\s*([0-9a-f]{64})", certs)
if not match:
    fail("apksigner did not report a SHA-256 certificate digest")
signer_sha = match.group(1)

old_apk = android_dir / "app" / "build" / "outputs" / "xgpt.apk"
old_signer = None
if old_apk.is_file():
    old_certs = subprocess.run(
        ["apksigner", "verify", "--print-certs", str(old_apk)], capture_output=True, text=True, check=False
    ).stdout
    old_match = re.search(r"certificate SHA-256 digest:\s*([0-9a-f]{64})", old_certs)
    if old_match:
        old_signer = old_match.group(1)
        if old_signer != signer_sha:
            fail(f"signer mismatch with existing APK: old={old_signer} new={signer_sha}")

dirty = subprocess.run(
    ["git", "-C", str(android_dir.parent), "status", "--short"],
    capture_output=True, text=True, check=False,
).stdout
meta = {
    "apk_path": str(apk),
    "apk_sha256": apk_sha,
    "apk_bytes": len(apk_bytes),
    "package": "com.xgpt.os",
    "version_name": version,
    "version_code": int(version_code),
    "min_sdk": 24,
    "target_sdk": 34,
    "build_id": build_id,
    "runtime_version_stamp": runtime_stamp,
    "runtime_zip_sha256": runtime_sha,
    "runtime_zip_bytes": len(runtime_zip),
    "backend_files_verified": backend_checked,
    "frontend_files_verified": frontend_checked,
    "python_interpreter": "bin/python3 (Python 3.14.10 relocated bundle)",
    "native_library": "lib/arm64-v8a/libxgptpython.so",
    "signer_sha256": signer_sha,
    "old_apk_signer_sha256": old_signer,
    "source_head": head,
    "working_tree_dirty": bool(dirty.strip()),
    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}
last = cache / "last-build.json"
last.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
marker = cache / "toolchain-build-verified.json"
marker.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print("POST_BUILD_VERIFY OK")
print(f"APK_PATH={apk}")
print(f"APK_SHA256={apk_sha}")
print(f"APK_BYTES={len(apk_bytes)}")
print(f"RUNTIME_ZIP_SHA256={runtime_sha}")
print(f"RUNTIME_VERSION_STAMP={runtime_stamp}")
print(f"BACKEND_FILES_VERIFIED={backend_checked}")
print(f"FRONTEND_FILES_VERIFIED={frontend_checked}")
print(f"SIGNER_SHA256={signer_sha}")
print(f"OLD_APK_SIGNER={'MATCH' if old_signer == signer_sha else ('not-observed' if old_signer is None else 'MISMATCH')}")
print(f"META_JSON={last}")
PY

printf '\nAPK_BUILD_OK apk=%s\n' "$APK_OUT"
printf 'BUILD_LOG=%s\n' "$LOG_FILE"
