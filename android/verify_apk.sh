#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT capsule — independent, read-only APK verification.
#
# Several methods are used on purpose: a signed APK can still be misaligned,
# a well-formed zip can still have a broken manifest, and a valid manifest can
# still be installed with a stale versionCode. Every check prints its own
# exit code and observed evidence; nothing is mutated.
# ---------------------------------------------------------------------------
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# A proof build (CI, no handoff files) legitimately ships no engine, so the
# runtime checks are opt-in. A production build must be checked with
# `--require-runtime` (or XGPT_REQUIRE_RUNTIME=1): without that, an APK whose
# only remaining capability is talking to Termux also prints APK VERIFY OK.
REQUIRE_RUNTIME="${XGPT_REQUIRE_RUNTIME:-0}"
if [ "${1:-}" = "--require-runtime" ]; then
  REQUIRE_RUNTIME=1
  shift
fi
APK="${1:-$HERE/app/build/outputs/xgpt.apk}"
PACKAGE="${XGPT_PACKAGE_ID:-com.xgpt.os}"
fail=0

check() {
  local label="$1"
  shift
  local out code
  out=$("$@" 2>&1)
  code=$?
  if [ "$code" -eq 0 ]; then
    printf '  \033[32mPASS\033[0m  %-22s exit=%s\n' "$label" "$code"
  else
    printf '  \033[31mFAIL\033[0m  %-22s exit=%s\n' "$label" "$code"
    fail=1
  fi
  if [ -n "$out" ]; then
    printf '%s\n' "$out" | head -8 | sed 's/^/         /'
  fi
}

printf '\n== APK verification: %s ==\n' "$APK"
if [ ! -f "$APK" ]; then
  printf '  \033[31mFAIL\033[0m  file exists            (missing)\n'
  exit 1
fi
printf '  \033[32mPASS\033[0m  file exists            %s bytes\n' "$(wc -c < "$APK")"
printf '  sha256                  %s\n' "$(sha256sum "$APK" | cut -d' ' -f1)"

# 1 — archive integrity (a corrupted zip fails here even if it has a good name).
check 'zip integrity' sh -c "unzip -t '$APK' >/dev/null"

# 2 — manifest / badging: the real package identity an installer will parse.
if command -v aapt >/dev/null 2>&1; then
  check 'aapt badging' aapt dump badging "$APK"
  aapt dump badging "$APK" 2>/dev/null | grep -E 'package:|sdkVersion:|targetSdkVersion:|launchable-activity:' | head -5 | sed 's/^/         /'
else
  printf '  \033[33mSKIP\033[0m  aapt badging           (aapt unavailable)\n'
fi

# 2b — the self-start bridge must be compiled into the APK, not just present in
# the source tree. A missing permission or asset silently downgrades the app to
# a read-only offline card, so both are hard build gates.
if command -v aapt >/dev/null 2>&1; then
  check 'RUN_COMMAND declared' sh -c "aapt dump xmltree '$APK' AndroidManifest.xml | grep -q 'com.termux.permission.RUN_COMMAND'"
check 'shizuku visibility' sh -c "aapt dump xmltree '$APK' AndroidManifest.xml | grep -q 'moe.shizuku.privileged.api'"
fi
check 'self-start asset' sh -c "unzip -p '$APK' assets/offline.html | grep -q 'bridge.start()'"
check 'advanced bridge asset' sh -c "unzip -p '$APK' assets/offline.html | grep -q 'bridge.setAdvanced('"
check 'live status chips' sh -c "unzip -p '$APK' assets/offline.html | grep -q 'chipShizuku'"
check 'no stale Xgpt start' sh -c "! unzip -p '$APK' assets/offline.html | grep -q '>Xgpt start<'"
if command -v strings >/dev/null 2>&1; then
  # Multidex: D8 splits the app across classes.dex + classes2.dex, and the
  # bridge literal lives in the second file. Grepping only classes.dex made the
  # external CI APK look like it had no Shizuku bridge (false FAIL on run
  # 49154044274) while the string was provably in classes2.dex.
  check 'shizuku bridge compiled' sh -c "unzip -p '$APK' 'classes*.dex' | strings | grep -q 'RISH_APPLICATION_ID'"
fi

# 2c — one product version. The APK's versionName must equal the runtime's
# __version__; a capsule that reported 0.3.4 while /api/v1/health said 0.3.0
# made the phone and the dashboard disagree about what was installed.
PRODUCT_VERSION="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' \
  "$HERE/../Core/xgpt_os/__init__.py" | head -1)"
if [ -z "$PRODUCT_VERSION" ]; then
  printf '  \033[31mFAIL\033[0m  %-22s (no __version__ in Core/xgpt_os/__init__.py)\n' 'product version'
  fail=1
elif command -v aapt >/dev/null 2>&1; then
  check "versionName = $PRODUCT_VERSION" sh -c \
    "aapt dump badging '$APK' | grep -q \"versionName='$PRODUCT_VERSION'\""
fi

# 2d — a production build must actually ship the engine. Verified on the real
# CI artifact of run 49168754411: `unzip -l` showed only classes*.dex and
# assets/offline.html, no runtime.zip, yet the script printed APK VERIFY OK.
# The first version of this gate compared assets/runtime.version with the
# product __version__, which is wrong: that file is a build stamp (observed
# value `202612122056` inside the device-built APK), not a version number. The
# gate therefore inspects the bundle itself: the interpreter, the entry script
# and the project payload the installer actually extracts.
if [ "$REQUIRE_RUNTIME" = "1" ]; then
  ENGINE_PROBE=$(cat <<'PY'
import io, sys, zipfile

apk = sys.argv[1]
with zipfile.ZipFile(apk) as outer:
    names = set(outer.namelist())
    if "assets/runtime.zip" not in names:
        print("no assets/runtime.zip in the APK")
        raise SystemExit(1)
    stamp = ""
    if "assets/runtime.version" in names:
        stamp = outer.read("assets/runtime.version").decode("utf-8", "replace").strip()
    blob = outer.read("assets/runtime.zip")
with zipfile.ZipFile(io.BytesIO(blob)) as inner:
    entries = set(inner.namelist())

needed = {"bin/python3", "app/standalone.py", "app/project.tar.gz"}
missing = sorted(needed - entries)
print(f"build stamp {stamp or 'MISSING'}; {len(entries)} bundle entries")
if missing:
    print("bundle is missing " + ", ".join(missing))
if not stamp:
    print("bundle has no assets/runtime.version build stamp")

# Bundle hygiene: no secrets, signing material or compiled bytecode caches.
violations = []
for name in entries:
    base = name.rsplit("/", 1)[-1]
    if base in (".env", "handoff.txt") or name.endswith((".pyc", ".pyo")):
        violations.append(name)
    elif "/__pycache__/" in name or name.startswith("__pycache__/"):
        violations.append(name)
    elif name.endswith((".keystore", ".jks")):
        violations.append(name)
try:
    import tarfile
    with zipfile.ZipFile(io.BytesIO(blob)) as inner:
        snapshot = inner.read("app/project.tar.gz")
    with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:gz") as snap:
        for member in snap.getnames():
            clean = member[2:] if member.startswith("./") else member
            base = clean.rsplit("/", 1)[-1]
            parts = clean.split("/")
            if ".git" in parts or "__pycache__" in parts:
                violations.append("snapshot:" + member)
            elif base in (".env", "android/keystore") or base.endswith(
                    (".keystore", ".jks", ".pyc", ".pyo")):
                violations.append("snapshot:" + member)
            elif clean == "android/keystore" or clean.endswith("/keystore"):
                violations.append("snapshot:" + member)
except Exception as snap_error:
    print(f"project snapshot check unavailable: {snap_error}")
if violations:
    print("bundle hygiene violations: " + ", ".join(sorted(set(violations))[:12]))
else:
    print("bundle hygiene clean (no .env/keys/bytecode caches/handoff files)")
raise SystemExit(0 if stamp and not missing and not violations else 1)
PY
)
  check 'runtime bundle shipped' python3 -c "$ENGINE_PROBE" "$APK"
fi

# 3 — zipalign: misaligned APKs are rejected by some installers and slow on all.
if command -v zipalign >/dev/null 2>&1; then
  check 'zipalign -c 4' zipalign -c -p 4 "$APK"
else
  printf '  \033[33mSKIP\033[0m  zipalign -c 4          (zipalign unavailable)\n'
fi

# 4 — signature: every capsule must be signed with a verifiable certificate.
if command -v apksigner >/dev/null 2>&1; then
  check 'apksigner verify' apksigner verify --print-certs "$APK"
else
  printf '  \033[33mSKIP\033[0m  apksigner verify       (apksigner unavailable)\n'
fi

# 5 — installed identity is read-only evidence, never a build gate.
if command -v pm >/dev/null 2>&1; then
  installed="$(pm list packages --show-versioncode "$PACKAGE" 2>/dev/null | grep -o 'versionCode:[0-9]*' | head -1 | cut -d: -f2)"
  if [ -n "$installed" ]; then
    printf '  \033[36mINFO\033[0m  installed versionCode  %s\n' "$installed"
  else
    printf '  \033[33mINFO\033[0m  installed versionCode  not readable from this uid\n'
  fi
fi

if [ "$fail" -eq 0 ]; then
  printf 'APK VERIFY OK\n'
  exit 0
fi
printf 'APK VERIFY FAILED\n' >&2
exit 1
