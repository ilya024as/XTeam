#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# Copy a verified XGPT APK to the Android shared Downloads directory.
#
# Read-only on the source; never overwrites an existing file; verifies SHA-256
# and byte size at both ends. If Termux storage is not set up, prints the
# command and exits without bypassing permissions.
# ---------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$ANDROID_DIR/.." && pwd)"
CACHE="${XGPT_ANDROID_CACHE:-$HOME/.cache/xgpt-android-build}"
DOWNLOADS="${XGPT_DOWNLOADS_DIR:-$HOME/storage/downloads}"

die() { printf 'DELIVERY FAILED: %s\n' "$*" >&2; exit 1; }

SRC="${1:-}"
if [ -z "$SRC" ] && [ -f "$CACHE/last-build.json" ]; then
  SRC="$(python3 - "$CACHE/last-build.json" <<'PY'
import json, sys
try:
    print(json.load(open(sys.argv[1], encoding="utf-8")).get("apk_path", ""))
except Exception:
    print("")
PY
)"
fi
[ -n "$SRC" ] || die "no APK path given and no last-build.json available"
[ -f "$SRC" ] || die "source APK not found: $SRC"
[ -s "$SRC" ] || die "source APK is empty: $SRC"

if [ ! -d "$DOWNLOADS" ] || [ ! -w "$DOWNLOADS" ]; then
  printf 'Downloads directory is missing or not writable: %s\n' "$DOWNLOADS" >&2
  printf 'Run this in Termux first (it grants the shared-storage bridge):\n\n' >&2
  printf '  termux-setup-storage\n\n' >&2
  printf 'Then re-run: bash android/builder/deliver_to_downloads.sh %s\n' "$SRC" >&2
  exit 1
fi

src_sha="$(sha256sum "$SRC" | cut -d' ' -f1)"
src_size="$(wc -c < "$SRC")"
base="$(basename "$SRC")"
dest="$DOWNLOADS/$base"
n=2
while [ -e "$dest" ]; do
  dest="$DOWNLOADS/${base%.apk}-$n.apk"
  n=$((n + 1))
done
[ ! -e "$dest" ] || die "destination unexpectedly exists: $dest"

tmp="$DOWNLOADS/.${base%.apk}.$$.part"
trap 'rm -f "$tmp"' EXIT
cp "$SRC" "$tmp"
tmp_sha="$(sha256sum "$tmp" | cut -d' ' -f1)"
tmp_size="$(wc -c < "$tmp")"
if [ "$tmp_sha" != "$src_sha" ] || [ "$tmp_size" != "$src_size" ]; then
  die "copy verification failed before publish (src $src_size/$src_sha, tmp $tmp_size/$tmp_sha)"
fi
[ ! -e "$dest" ] || die "destination appeared concurrently: $dest"
mv "$tmp" "$dest"
trap - EXIT

[ -f "$dest" ] || die "destination file missing after transfer: $dest"
dest_sha="$(sha256sum "$dest" | cut -d' ' -f1)"
dest_size="$(wc -c < "$dest")"
if [ "$dest_sha" != "$src_sha" ] || [ "$dest_size" != "$src_size" ]; then
  die "destination verification failed (src $src_size/$src_sha, dest $dest_size/$dest_sha)"
fi

done_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf 'DOWNLOADS_TRANSFER=VERIFIED\n'
printf 'SOURCE=%s\n' "$SRC"
printf 'DESTINATION=%s\n' "$dest"
printf 'SOURCE_SHA256=%s\n' "$src_sha"
printf 'DESTINATION_SHA256=%s\n' "$dest_sha"
printf 'BYTES=%s\n' "$dest_size"
printf 'TRANSFERRED_AT_UTC=%s\n' "$done_utc"
