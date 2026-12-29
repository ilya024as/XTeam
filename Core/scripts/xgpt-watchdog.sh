#!/data/data/com.termux/files/usr/bin/sh
# XGPT OS watchdog: revive a runtime that is down without an owner's stop.
#
# runit deliberately keeps an explicitly stopped service down, and a dead
# runtime cannot report its own death. Without an external observer an
# interrupted `sv restart` or a stray `sv down` becomes a silent outage
# (observed live on 2026-12-14: 28 minutes, no marker, no audit, no alarm).
# This script is that observer; it is supervised by runit itself.
#
# Contract:
#   * An intentional stop always carries the runit `down` marker on disk
#     (service_action_report("down") writes it) -> respected, never revived.
#   * Down WITHOUT the marker on two consecutive checks -> `sv up`, then
#     leave XGPT_REVIVE_MARKER for the app to audit at its next startup.
#   * Two checks XGPT_INTERVAL apart make the short down-window of a normal
#     `sv restart` impossible to mistake for an outage.
#
# Every knob is env-overridable so the tests can drive it against a fake `sv`.

XGPT_SV=${XGPT_SV:-sv}
XGPT_SERVICE_NAME=${XGPT_SERVICE_NAME:-xgpt}
XGPT_SERVICE_DIR=${XGPT_SERVICE_DIR:-${SVDIR:-/data/data/com.termux/files/usr/var/service}/xgpt}
XGPT_REVIVE_MARKER=${XGPT_REVIVE_MARKER:-${HOME:-/data/data/com.termux/files/home}/.local/share/xgpt-os/watchdog-revive.json}
XGPT_INTERVAL=${XGPT_INTERVAL:-30}
PENDING="${XGPT_REVIVE_MARKER}.pending"

once=0
[ "$1" = "--once" ] && once=1

while :; do
    if [ -d "$XGPT_SERVICE_DIR" ] && command -v "$XGPT_SV" >/dev/null 2>&1; then
        if [ -f "$XGPT_SERVICE_DIR/down" ]; then
            # Owner intent (`Xgpt stop` / /runtime/stop): never fight it, and
            # drop any stale pending proof so a later stray stop still has to
            # survive two checks of its own.
            rm -f "$PENDING"
        else
            status=$("$XGPT_SV" status "$XGPT_SERVICE_NAME" 2>&1)
            case "$status" in
                run:*)
                    rm -f "$PENDING"
                    ;;
                *)
                    if [ -f "$PENDING" ]; then
                        if "$XGPT_SV" up "$XGPT_SERVICE_NAME" >/dev/null 2>&1; then
                            mkdir -p "$(dirname "$XGPT_REVIVE_MARKER")" 2>/dev/null
                            printf '{"service":"%s","revived_at":"%s","observed":"%s"}\n' \
                                "$XGPT_SERVICE_NAME" \
                                "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
                                "${status%% *}" \
                                > "$XGPT_REVIVE_MARKER" 2>/dev/null
                            echo "watchdog: revived $XGPT_SERVICE_NAME (observed ${status%% *})"
                        fi
                        rm -f "$PENDING"
                    else
                        mkdir -p "$(dirname "$PENDING")" 2>/dev/null
                        printf '%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$PENDING" 2>/dev/null
                        echo "watchdog: $XGPT_SERVICE_NAME down without marker, watching"
                    fi
                    ;;
            esac
        fi
    fi
    [ "$once" = 1 ] && exit 0
    sleep "$XGPT_INTERVAL"
done
