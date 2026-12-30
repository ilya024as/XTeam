#!/usr/bin/env bash
# XGPT OS preflight: a READ-ONLY environment gate.
#
# It inspects the host and reports whether XGPT can be installed safely here.
# It installs nothing, edits no file, never reads secret or database content,
# and never prints environment variable values. Its only write is the optional
# JSON report that the caller asks for with --json.
#
# Exit codes:
#   0  every required check passed (warnings are allowed)
#   1  at least one required check failed
#   2  usage error, or the script refused to run (for example as root)
#
# Every probe reads an overridable source so the unit tests can drive it
# without a real device:
#   XGPT_PREFLIGHT_ARCH        (default: uname -m)
#   XGPT_PREFLIGHT_OS_RELEASE  (default: /etc/os-release)
#   XGPT_PREFLIGHT_EUID        (default: id -u)
#   XGPT_PREFLIGHT_MIN_FREE_MB (default: 2048)
#   XGPT_PREFLIGHT_WORKSPACE   (default: $HOME/work)
#   XGPT_PREFLIGHT_PATH        (default: $PATH) used to locate tools
set -Eeuo pipefail

readonly EXPECTED_ARCH="aarch64"
readonly EXPECTED_OS_ID="debian"
readonly EXPECTED_OS_MAJOR="13"
readonly MIN_NODE_MAJOR=20
readonly MIN_NODE_MINOR=9          # FreeToken's documented floor (Node 20.9+)
readonly MIN_PY_MINOR=11           # Core/pyproject.toml: requires-python >=3.11

JSON_PATH=""
QUIET=0

usage() {
  cat <<'EOF'
Usage: preflight.sh [--json <path>] [--workspace <dir>] [--quiet]

Read-only checks for an XGPT OS install on Debian ARM64.
  --json <path>     write a machine-readable report (creates parent dirs)
  --workspace <dir> workspace root to inspect (default: $HOME/work)
  --quiet           print only the summary line
  -h, --help        show this help
EOF
}

WORKSPACE="${XGPT_PREFLIGHT_WORKSPACE:-${HOME:-/nonexistent}/work}"
while (($#)); do
  case "$1" in
    --json)
      [[ $# -ge 2 ]] || { echo "preflight: --json needs a path" >&2; exit 2; }
      JSON_PATH="$2"; shift 2 ;;
    --workspace)
      [[ $# -ge 2 ]] || { echo "preflight: --workspace needs a path" >&2; exit 2; }
      WORKSPACE="$2"; shift 2 ;;
    --quiet) QUIET=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "preflight: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- check store
# Each check is one record: id|level|status|detail. level is required|advisory.
# status is pass|warn|fail|skip. Details never contain secret values.
CHECKS=()
add_check() { CHECKS+=("$1|$2|$3|$4"); }

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\t'/\\t}"
  printf '%s' "$s"
}

# Walk the search path explicitly. A PATH prefix on `command -v` is not
# reliable across bash builds, so the lookup must not depend on it.
find_tool() {
  local name="$1" dir
  local -a dirs
  IFS=':' read -r -a dirs <<< "${XGPT_PREFLIGHT_PATH:-$PATH}"
  for dir in "${dirs[@]}"; do
    [[ -n "$dir" && -f "$dir/$name" && -x "$dir/$name" ]] && { printf '%s' "$dir/$name"; return 0; }
  done
  return 0
}

# --------------------------------------------------------------- identity
EUID_VALUE="${XGPT_PREFLIGHT_EUID:-$(id -u)}"
if [[ "$EUID_VALUE" == "0" ]]; then
  # Refuse outright: XGPT installs into the user's home, never as root.
  add_check root_user required fail "running as root; run as the normal user (ily)"
  ROOT_REFUSED=1
else
  add_check root_user required pass "running as a non-root user"
  ROOT_REFUSED=0
fi

# ------------------------------------------------------------ architecture
ARCH="${XGPT_PREFLIGHT_ARCH:-$(uname -m)}"
if [[ "$ARCH" == "$EXPECTED_ARCH" ]]; then
  add_check architecture required pass "$ARCH"
else
  add_check architecture required fail "found $ARCH, expected $EXPECTED_ARCH"
fi

# ------------------------------------------------------------- OS identity
OS_RELEASE="${XGPT_PREFLIGHT_OS_RELEASE:-/etc/os-release}"
OS_ID=""; OS_VERSION_ID=""; OS_PRETTY=""
if [[ -r "$OS_RELEASE" ]]; then
  while IFS='=' read -r key value; do
    value="${value%\"}"; value="${value#\"}"
    case "$key" in
      ID) OS_ID="$value" ;;
      VERSION_ID) OS_VERSION_ID="$value" ;;
      PRETTY_NAME) OS_PRETTY="$value" ;;
    esac
  done < "$OS_RELEASE"
fi
if [[ "$OS_ID" == "$EXPECTED_OS_ID" && "${OS_VERSION_ID%%.*}" == "$EXPECTED_OS_MAJOR" ]]; then
  add_check os required pass "${OS_PRETTY:-$OS_ID $OS_VERSION_ID}"
elif [[ -n "$OS_ID" ]]; then
  # Other OSes are not blocked, but the validated target is Debian 13.
  add_check os advisory warn "found ${OS_PRETTY:-$OS_ID $OS_VERSION_ID}; validated target is Debian $EXPECTED_OS_MAJOR"
else
  add_check os required fail "cannot read $OS_RELEASE"
fi

# ------------------------------------------------------------- toolchain
NODE_BIN="$(find_tool node)"
if [[ -z "$NODE_BIN" ]]; then
  add_check node required fail "node not found on PATH"
else
  NODE_VER="$("$NODE_BIN" -p 'process.versions.node' 2>/dev/null || echo "")"
  NODE_MAJOR="${NODE_VER%%.*}"
  NODE_REST="${NODE_VER#*.}"; NODE_MINOR="${NODE_REST%%.*}"
  if [[ "$NODE_MAJOR" =~ ^[0-9]+$ && "$NODE_MINOR" =~ ^[0-9]+$ ]] \
     && { ((NODE_MAJOR > MIN_NODE_MAJOR)) || { ((NODE_MAJOR == MIN_NODE_MAJOR)) && ((NODE_MINOR >= MIN_NODE_MINOR)); }; }; then
    add_check node required pass "node $NODE_VER"
  else
    add_check node required fail "node ${NODE_VER:-unknown}; need >= ${MIN_NODE_MAJOR}.${MIN_NODE_MINOR}"
  fi
fi

NPM_BIN="$(find_tool npm)"
if [[ -n "$NPM_BIN" ]]; then
  add_check npm required pass "npm $("$NPM_BIN" --version 2>/dev/null || echo unknown)"
else
  add_check npm required fail "npm not found on PATH"
fi

PY_BIN="$(find_tool python3)"
if [[ -z "$PY_BIN" ]]; then
  add_check python required fail "python3 not found on PATH"
else
  PY_VER="$("$PY_BIN" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || echo "")"
  PY_MINOR="${PY_VER#*.}"; PY_MINOR="${PY_MINOR%%.*}"
  if [[ "$PY_MINOR" =~ ^[0-9]+$ ]] && ((PY_MINOR >= MIN_PY_MINOR)) && [[ "${PY_VER%%.*}" == "3" ]]; then
    add_check python required pass "python $PY_VER"
  else
    add_check python required fail "python ${PY_VER:-unknown}; need >= 3.${MIN_PY_MINOR}"
  fi
fi

GIT_BIN="$(find_tool git)"
if [[ -n "$GIT_BIN" ]]; then
  add_check git required pass "$("$GIT_BIN" --version 2>/dev/null | awk '{print $3}')"
else
  add_check git required fail "git not found on PATH"
fi

# ------------------------------------------------------------- disk space
MIN_FREE_MB="${XGPT_PREFLIGHT_MIN_FREE_MB:-2048}"
PROBE_DIR="$WORKSPACE"
[[ -d "$PROBE_DIR" ]] || PROBE_DIR="$(dirname "$PROBE_DIR")"
FREE_MB=""
if [[ -d "$PROBE_DIR" ]]; then
  FREE_MB="$(df -Pm "$PROBE_DIR" 2>/dev/null | awk 'NR==2 {print $4}')"
fi
if [[ "$FREE_MB" =~ ^[0-9]+$ ]]; then
  if ((FREE_MB >= MIN_FREE_MB)); then
    add_check disk_space required pass "${FREE_MB} MB free (need ${MIN_FREE_MB} MB)"
  else
    add_check disk_space required fail "${FREE_MB} MB free; need ${MIN_FREE_MB} MB"
  fi
else
  add_check disk_space required fail "cannot measure free space under $PROBE_DIR"
fi

# --------------------------------------------------------------- workspace
if [[ -d "$WORKSPACE" ]]; then
  if [[ -w "$WORKSPACE" ]]; then
    add_check workspace required pass "$WORKSPACE exists and is writable"
  else
    add_check workspace required fail "$WORKSPACE exists but is not writable"
  fi
else
  add_check workspace advisory pass "$WORKSPACE does not exist yet (the installer creates it)"
fi

# ------------------------------------------------- existing installations
# Presence only. Contents, credentials and databases are never read.
HOME_DIR="${HOME:-/nonexistent}"
EXISTING=()
[[ -d "$WORKSPACE/XGPT" ]] && EXISTING+=("xgpt_workspace")
[[ -d "$WORKSPACE/xgpt-integration" ]] && EXISTING+=("xgpt_integration_preserved")
[[ -d "$HOME_DIR/XGPT" ]] && EXISTING+=("home_checkout")
[[ -f "$HOME_DIR/.local/share/xgpt-os/xgpt.sqlite3" ]] && EXISTING+=("xgpt_database")
[[ -n "$(find_tool opencode)" ]] && EXISTING+=("opencode_binary")
[[ -d "$HOME_DIR/.config/opencode" ]] && EXISTING+=("opencode_user_config")
if ((${#EXISTING[@]})); then
  add_check existing_installs advisory warn "found: $(IFS=,; echo "${EXISTING[*]}"); installer will preserve them"
else
  add_check existing_installs advisory pass "no existing XGPT or OpenCode installation detected"
fi

# ------------------------------------------------------------ summary
REQUIRED_FAILS=0; WARNS=0
for record in "${CHECKS[@]}"; do
  IFS='|' read -r _id level status _detail <<< "$record"
  [[ "$status" == "fail" && "$level" == "required" ]] && REQUIRED_FAILS=$((REQUIRED_FAILS + 1))
  [[ "$status" == "warn" ]] && WARNS=$((WARNS + 1))
done
OVERALL="ready"
if ((REQUIRED_FAILS > 0)); then OVERALL="blocked"; elif ((WARNS > 0)); then OVERALL="ready_with_warnings"; fi

if ((QUIET == 0)); then
  for record in "${CHECKS[@]}"; do
    IFS='|' read -r id level status detail <<< "$record"
    printf '[%-4s] %-18s %s\n' "$status" "$id" "$detail"
  done
fi
printf 'preflight: %s (required_failures=%d warnings=%d)\n' "$OVERALL" "$REQUIRED_FAILS" "$WARNS"

if [[ -n "$JSON_PATH" ]]; then
  mkdir -p "$(dirname "$JSON_PATH")"
  {
    printf '{\n'
    printf '  "schema": "xgpt.preflight.v1",\n'
    printf '  "overall": "%s",\n' "$OVERALL"
    printf '  "required_failures": %d,\n' "$REQUIRED_FAILS"
    printf '  "warnings": %d,\n' "$WARNS"
    printf '  "target": {"arch": "%s", "os": "%s %s", "node_min": "%d.%d", "python_min": "3.%d"},\n' \
      "$EXPECTED_ARCH" "$EXPECTED_OS_ID" "$EXPECTED_OS_MAJOR" "$MIN_NODE_MAJOR" "$MIN_NODE_MINOR" "$MIN_PY_MINOR"
    printf '  "observed": {"arch": "%s", "os_id": "%s", "os_version_id": "%s"},\n' \
      "$(json_escape "$ARCH")" "$(json_escape "$OS_ID")" "$(json_escape "$OS_VERSION_ID")"
    printf '  "checks": [\n'
    total=${#CHECKS[@]}; n=0
    for record in "${CHECKS[@]}"; do
      n=$((n + 1))
      IFS='|' read -r id level status detail <<< "$record"
      printf '    {"id": "%s", "level": "%s", "status": "%s", "detail": "%s"}' \
        "$id" "$level" "$status" "$(json_escape "$detail")"
      if ((n < total)); then printf ',\n'; else printf '\n'; fi
    done
    printf '  ]\n}\n'
  } > "$JSON_PATH"
fi

if ((ROOT_REFUSED == 1)); then exit 2; fi
if ((REQUIRED_FAILS > 0)); then exit 1; fi
exit 0
