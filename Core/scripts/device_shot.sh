#!/data/data/com.termux/files/usr/bin/sh
# Capture what the owner actually sees on the phone — read-only.
#
# This exists so "I looked at the UI" is evidence, not a claim. It runs
# `screencap` (which only reads the framebuffer) through Shizuku/rish and copies
# the result to Termux. It never taps, types, installs, changes a setting or
# mutates app data. The optional second argument only brings an *already
# installed* package to the foreground with its own launcher intent, so the
# capture shows that app instead of whatever was open.
#
# Usage:
#   scripts/device_shot.sh [output.png] [package-to-front]
#
#   scripts/device_shot.sh                       # capture whatever is on screen
#   scripts/device_shot.sh /tmp/app.png com.xgpt.os
#
# Requirements: rish + Shizuku running, RISH_APPLICATION_ID defaults to
# com.termux. If Shizuku is not running the script fails loudly instead of
# silently producing a blank image.
set -eu

OUT="${1:-${TMPDIR:-/data/data/com.termux/files/usr/tmp}/xgpt-device-shot.png}"
PACKAGE="${2:-}"
: "${RISH_APPLICATION_ID:=com.termux}"
export RISH_APPLICATION_ID

if ! command -v rish >/dev/null 2>&1; then
  echo "device_shot: rish not found on PATH" >&2
  exit 1
fi

# Shared storage is the only channel that carries a PNG intact; piping a
# multi-megabyte binary through rish truncates it.
SHARED="/sdcard/Download/.xgpt-device-shot.png"

if [ -n "$PACKAGE" ]; then
  rish -c "monkey -p $PACKAGE -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 || true" \
    || true
  sleep 4
fi

rish -c "screencap -p $SHARED" >/dev/null
mkdir -p "$(dirname "$OUT")"
cp "$SHARED" "$OUT"
rm -f "$SHARED"

if [ ! -s "$OUT" ]; then
  echo "device_shot: capture is empty (is Shizuku running?)" >&2
  exit 1
fi

# A PNG starts with the 8-byte signature; anything else means a broken transfer.
if [ "$(head -c 8 "$OUT" | od -An -tx1 | tr -d ' \n')" != "89504e470d0a1a0a" ]; then
  echo "device_shot: $OUT is not a PNG" >&2
  exit 1
fi

echo "captured $(wc -c <"$OUT" | tr -d ' ') bytes -> $OUT"
