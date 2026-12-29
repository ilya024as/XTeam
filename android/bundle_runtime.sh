#!/data/data/com.termux/files/usr/bin/bash
# Build the self-contained Python runtime that the standalone APK ships.
#
# The XGPT backend is Python. A real standalone app cannot call Termux, so the
# APK carries a relocated runtime (Python + stdlib + runtime dependencies +
# the backend package + the built dashboard) and extracts it into its own
# private storage on first launch. This script produces that archive from the
# same, already-verified Termux/venv environment; it never invents a second
# runtime or a second dashboard.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="${XGPT_CORE:-$(cd "$HERE/../Core" && pwd)}"
PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
PY="$PREFIX/bin/python3.14"
ASSETS="$HERE/app/src/main/assets"
# Outputs may be redirected into the builder scratch/cache directory so a
# current build does not overwrite a previously measured runtime.zip. Defaults
# remain the in-tree assets for the canonical build_apk.sh path.
OUT="${XGPT_RUNTIME_OUT:-$ASSETS/runtime.zip}"
VERSION_FILE="${XGPT_RUNTIME_VERSION_FILE:-$ASSETS/runtime.version}"
VERSION="${XGPT_RUNTIME_VERSION:-$(date -u +%Y%m%d%H%M)}"
WORK="$(mktemp -d "${TMPDIR:-$PREFIX/tmp}/xgpt-runtime.XXXXXX")"
RT="$WORK/runtime"
trap 'rm -rf "$WORK"' EXIT

[ -x "$PY" ] || { echo "missing Python: $PY" >&2; exit 1; }
[ -d "$CORE/xgpt_os" ] || { echo "missing backend: $CORE/xgpt_os" >&2; exit 1; }
[ -f "$CORE/frontend/dist/index.html" ] || { echo "missing dashboard build: $CORE/frontend/dist" >&2; exit 1; }
command -v readelf >/dev/null || { echo "missing readelf (pkg install binutils)" >&2; exit 1; }

mkdir -p "$RT/bin" "$RT/lib" "$RT/lib/python3.14" "$RT/app/frontend" "$RT/home"

echo "== 1/5  Python interpreter + stdlib"
cp -aL "$PY" "$RT/bin/python3"
cp -aL "$PREFIX/lib/libpython3.14.so" "$RT/lib/"
cp -a "$PREFIX/lib/python3.14/." "$RT/lib/python3.14/"
# Developer-only or GUI-only stdlib trees are not used by the server.
for junk in test idlelib tkinter turtledemo ensurepip lib2to3; do
  rm -rf "$RT/lib/python3.14/$junk"
done

echo "== 2/5  runtime dependencies"
SITE="$CORE/.venv/lib/python3.14/site-packages"
cp -a "$SITE/." "$RT/lib/python3.14/site-packages/"
# Dev/test tooling must never be shipped inside the product runtime.
SITE_OUT="$RT/lib/python3.14/site-packages"
for junk in _pytest pytest pytest_asyncio pyflakes pygments pluggy iniconfig pip setuptools pkg_resources wheel; do
  rm -rf "$SITE_OUT/$junk" "$SITE_OUT/$junk"-*.dist-info
done
rm -f "$SITE_OUT/__editable__"* "$SITE_OUT"/*.pth

echo "== 3/5  backend + dashboard"
cp -a "$CORE/xgpt_os" "$RT/app/"
cp -a "$CORE/frontend/dist/." "$RT/app/frontend/dist/"
# Bytecode caches are never part of the product artifact: they bloat the APK
# and can shadow newer Python sources. Clean them from the copied backend,
# stdlib and site-packages so the shipped runtime contains only reviewed files.
find "$RT/app" "$RT/lib/python3.14" -type d -name '__pycache__' -prune -exec rm -rf {} +
find "$RT/app" "$RT/lib/python3.14" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete

# A reviewed, secret-free source snapshot travels with the APK so a fresh
# install can provision the full project into the owner's Linux environment
# without asking them to type commands in Termux. Credentials, virtualenvs,
# generated builds and signing material are never bundled.
echo "== 3b/5  project snapshot for in-app Linux setup"
ROOT="$(cd "$HERE/.." && pwd)"
SNAP="$WORK/project"
mkdir -p "$SNAP"
tar -cf - -C "$ROOT" \
  --exclude='Core/.venv' \
  --exclude='Core/node_modules' \
  --exclude='Core/frontend/node_modules' \
  --exclude='Core/.env' \
  --exclude='android/app/build' \
  --exclude='android/local.properties' \
  --exclude='android/keystore' \
  --exclude='android/app/src/main/assets/runtime.zip' \
  --exclude='android/app/src/main/assets/project.tar.gz' \
  --exclude='*.jks' --exclude='*.keystore' \
  --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='.git' \
  Core Installer.py android \
  | tar -xf - -C "$SNAP"
tar -czf "$RT/app/project.tar.gz" -C "$SNAP" .
ls -lh "$RT/app/project.tar.gz"
cat > "$RT/app/standalone.py" <<'PY'
"""Start the canonical XGPT app from the APK's private runtime.

This is the same ``create_app`` used by Termux; it only differs in how it is
invoked and where its data lives. A single-use handoff token is written next to
the data so the capsule can open the dashboard already signed in.
"""

from __future__ import annotations

import os
import shutil
import sys
import tarfile
from dataclasses import replace
from pathlib import Path

import uvicorn

# The capsule ships no API keys. The owner's already-authenticated local
# OpenCode CLI is the only live model transport available there; enable the
# reviewed bridge with the model that was actually probed on device.
os.environ.setdefault("XGPT_CAPSULE", "1")
os.environ.setdefault("XGPT_ENABLE_OPENCODE_BRIDGE", "1")
os.environ.setdefault("XGPT_OPENCODE_BRIDGE_MODEL", "hy4-flash-free")

from xgpt_os.app import create_app
from xgpt_os.config import Settings
from xgpt_os.security import issue_handoff_token


def ensure_workspace(settings: Settings) -> None:
    """Seed the terminal workspace from the reviewed project snapshot once.

    The capsule already carries ``app/project.tar.gz`` for the in-app Linux
    setup; the same snapshot gives the interactive terminal a real project
    instead of an empty directory. Extraction is idempotent, never overwrites
    an existing workspace, and uses ``filter="data"`` so archive paths cannot
    escape the staging directory.
    """

    workspace = settings.shell_workspace
    if workspace.is_dir() and any(workspace.iterdir()):
        return
    snapshot = Path(__file__).resolve().parent / "project.tar.gz"
    if not snapshot.is_file():
        return
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = workspace.with_name(f"{workspace.name}.extracting")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, mode=0o700)
    try:
        with tarfile.open(snapshot, "r:gz") as archive:
            try:
                archive.extractall(staging, filter="data")
            except TypeError:  # Python < 3.12 has no extraction filters
                archive.extractall(staging)
        for entry in staging.iterdir():
            target = workspace / entry.name
            if not target.exists():
                shutil.move(str(entry), str(target))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main() -> int:
    port = int(os.environ.get("STANDALONE_PORT", "41813"))
    settings = replace(Settings.from_env(), port=port)
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    ensure_workspace(settings)
    app = create_app(settings)
    token = issue_handoff_token(settings.data_dir)
    marker = Path(os.environ["XGPT_HANDOFF_FILE"])
    marker.write_text(token, encoding="utf-8")
    os.chmod(marker, 0o600)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
PY

echo "== 4/5  shared libraries ($(find "$RT" -type f | wc -l) files)"
python3 - "$RT" "$PREFIX/lib" <<'PY'
import os
import re
import shutil
import subprocess
import sys

root, libdir = sys.argv[1], sys.argv[2]
skip = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libz.so", "libstdc++.so"}


def needed(path):
    try:
        with open(path, "rb") as handle:
            if handle.read(4) != b"\x7fELF":
                return []
    except OSError:
        return []
    try:
        out = subprocess.run(
            ["readelf", "-d", path], capture_output=True, text=True, timeout=10
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return re.findall(r"Shared library: \[([^\]]+)\]", out)


def is_elf(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


queue = []
for base, _dirs, files in os.walk(root):
    for name in files:
        path = os.path.join(base, name)
        if is_elf(path):
            queue.append(path)
seen = set()
while queue:
    current = queue.pop()
    if current in seen:
        continue
    seen.add(current)
    for name in needed(current):
        if name in skip:
            continue
        target = os.path.join(root, "lib", name)
        if not os.path.exists(target):
            source = os.path.join(libdir, name)
            if not os.path.exists(source):
                continue
            shutil.copy2(os.path.realpath(source), target)
        if target not in seen:
            queue.append(target)
print(f"shared libraries: {len(os.listdir(os.path.join(root, 'lib')))}")
PY

echo "== 5/5  deterministic zip"
# No symlinks: Java's ZipInputStream is not a tar/symlink extractor.
while IFS= read -r link; do
  cp -L "$link" "$link.tmp" && rm -f "$link" && mv "$link.tmp" "$link"
done < <(find "$RT" -type l)
python3 - "$RT" "$OUT" <<'PY'
import os
import sys
import zipfile

root, out = sys.argv[1], sys.argv[2]
os.makedirs(os.path.dirname(out), exist_ok=True)
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(base, name)
            arc = os.path.relpath(path, root)
            info = zipfile.ZipInfo.from_file(path, arc)
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as src, zf.open(info, "w") as dst:
                while True:
                    chunk = src.read(1024 * 256)
                    if not chunk:
                        break
                    dst.write(chunk)
print(out)
PY
printf '%s\n' "$VERSION" > "$VERSION_FILE"
printf 'runtime.zip: %s bytes\nversion: %s\n' "$(wc -c < "$OUT")" "$VERSION"
