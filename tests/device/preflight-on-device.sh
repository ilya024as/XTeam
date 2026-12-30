#!/usr/bin/env bash
# Device-side acceptance test: run the XGPT preflight on the real target.
#
# Run this on the POCO inside Andronix Debian 13 (ARM64), from the repository
# checkout:
#   bash tests/device/preflight-on-device.sh
#
# It is read-only. It prints one line per check with PASS, FAIL, or BLOCKED,
# and exits 0 only when every required check passes on aarch64 Debian 13.
# It never prints secrets: the preflight report contains no environment values.
set -u

HERE="$(cd "$(dirname "$0")/../.." && pwd)"
PREFLIGHT="$HERE/scripts/bootstrap/preflight.sh"
TMP_REPORT="$(mktemp "${TMPDIR:-/tmp}/xgpt-preflight-XXXXXX.json")"
trap 'rm -f "$TMP_REPORT"' EXIT

if [[ ! -r "$PREFLIGHT" ]]; then
  echo "BLOCKED preflight-script-missing: $PREFLIGHT not found (is this the repository checkout?)"
  exit 2
fi

bash "$PREFLIGHT" --json "$TMP_REPORT" --quiet
rc=$?

if [[ "$rc" -eq 2 ]]; then
  echo "FAIL preflight-refused: exit 2 (usage error or root). Run as the normal user, not root."
  exit 1
fi

# Read the structured "observed" block; never scrape human-readable text.
read -r arch os_id os_version < <(python3 - "$TMP_REPORT" <<'PY'
import json, sys
observed = json.load(open(sys.argv[1], encoding="utf-8"))["observed"]
print(observed["arch"], observed["os_id"] or "unknown", observed["os_version_id"] or "unknown")
PY
)

fail=0
check() {
  local label="$1" ok="$2" detail="$3"
  if [[ "$ok" == "1" ]]; then
    echo "PASS $label: $detail"
  else
    echo "FAIL $label: $detail"
    fail=1
  fi
}

check "arm64-architecture" "$([[ "$arch" == "aarch64" ]] && echo 1 || echo 0)" "uname -m reports '$arch'"
check "debian-13-identity" "$([[ "$os_id" == "debian" && "$os_version" == "13" ]] && echo 1 || echo 0)" "$os_id $os_version"
check "preflight-required-checks" "$([[ "$rc" -eq 0 ]] && echo 1 || echo 0)" "preflight exit code $rc"

if [[ "$fail" -eq 0 ]]; then
  echo "RESULT PASS: host is the validated XGPT target"
  exit 0
fi
echo "RESULT FAIL: host is not the validated XGPT target (see lines above)"
exit 1
