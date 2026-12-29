#!/usr/bin/env bash
# Full verification gate for XGPT: backend suite, frontend build/tests, and a
# live contract smoke test against the supervised service.
#
# The backend suite needs exclusive access to the local database, so the
# service is stopped first and always restored on exit.
set -euo pipefail

cd "$(dirname "$0")/.."

BASE="${XGPT_BASE:-http://127.0.0.1:41813}"
SERVICE_WAS_RUNNING=0
SERVICE_RESTARTED=0
CORE_DIR="$(pwd)"
PYTHON_BIN="$CORE_DIR/.venv/bin/python"
GATE_TOOL="$CORE_DIR/scripts/xgpt_gates.py"
GATE_DATA_DIR="${XGPT_QA_DATA_DIR:-$HOME/.local/share/xgpt-os}"
GATE_RUN_ID="${XGPT_GATE_RUN_ID:-verify-$(date +%Y%m%d-%H%M%S)}"

# Every gate runs through the smart streamer: it writes an atomic metadata
# sidecar, captures the real exit code, avoids PID-reuse ambiguity, and makes
# the live state visible to Core API and OpenCode while the command is running.
run_gate() {
  gate="$1"
  shift
  "$PYTHON_BIN" "$GATE_TOOL" run-gate \
    --data-dir "$GATE_DATA_DIR" \
    --run-id "$GATE_RUN_ID" \
    --gate "$gate" \
    -- "$@"
}

echo "== smart gate stream: run=$GATE_RUN_ID logs=$GATE_DATA_DIR/qa"

restart_service() {
  if [ "$SERVICE_WAS_RUNNING" = 1 ] && [ "$SERVICE_RESTARTED" = 0 ]; then
    SERVICE_RESTARTED=1
    sv up xgpt >/dev/null 2>&1 || true
    for _ in $(seq 1 30); do
      if curl -fsS --max-time 2 "$BASE/api/v1/health" >/dev/null 2>&1; then
        return 0
      fi
      sleep 1
    done
    echo "service did not become healthy at $BASE" >&2
    return 1
  fi
}

on_exit() {
  status=$?
  restart_service || true
  exit "$status"
}
trap on_exit EXIT

if sv status xgpt 2>/dev/null | grep -q '^run:'; then
  SERVICE_WAS_RUNNING=1
  echo "== stopping xgpt for exclusive database access"
  sv down xgpt >/dev/null 2>&1 || true
  sleep 1
fi

echo "== backend test suite"
run_gate backend-tests .venv/bin/python -m pytest -o addopts="" -p no:warnings -q

echo "== frontend checks"
(
  cd frontend
  echo "== frontend lint"
  run_gate frontend-lint npm run lint
  run_gate frontend-typecheck npm run typecheck
  echo "== frontend unit tests"
  run_gate frontend-tests npm test
  echo "== frontend production build"
  run_gate frontend-build npm run build
)

echo "== starting service for live checks"
if [ "$SERVICE_RESTARTED" = 0 ]; then
  SERVICE_RESTARTED=1
  sv up xgpt >/dev/null 2>&1 || true
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 "$BASE/api/v1/health" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi
curl -fsS --max-time 3 "$BASE/api/v1/health" >/dev/null

echo "== live contract smoke (read-only)"
run_gate live-smoke .venv/bin/python scripts/live_smoke.py --base "$BASE"

echo "== smart stream summary"
"$PYTHON_BIN" "$GATE_TOOL" --data-dir "$GATE_DATA_DIR" --run-id "$GATE_RUN_ID"

echo
echo "verification gate passed"
