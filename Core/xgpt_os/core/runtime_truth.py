"""Read-only facts about whether a running XGPT is current.

Everything here is pure or read-only: no database writes, no service control,
no device commands, no secrets. It exists because the dashboard can be fully
green in tests while the process on the port serves a bundle from a *different
tree* — and the update engine cannot see that, because it compares the served
file with the same ``dist`` it just built.

Two callers share these helpers so the rules cannot drift apart:

* ``scripts/xgpt_runtime_verify.py`` — an operator-facing truth report that
  compares the served bytes with *this* repository.
* ``DashboardHealthAgent`` — an in-process probe that reports "I am stale"
  (no git, failing auto-update, old build, schema mismatch) inside the
  dashboard, without any network call to itself.

Finding shape is ``(status, key, detail)`` where ``status`` is one of
``PASS`` / ``WARN`` / ``FAIL``, ``key`` is a stable identifier used for
translation, and ``detail`` is English technical evidence.
"""

from __future__ import annotations

import hashlib
import json
import re
import signal
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import Any

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

ASSET_REF = re.compile(r'(?:src|href)="/assets/([^"]+)"')
SCHEMA_MARKER = re.compile(r"PRAGMA user_version=(\d+)")

Finding = tuple[str, str, str]


# --------------------------------------------------------------- primitives


def asset_refs(html: str) -> list[str]:
    """Asset filenames the dashboard shell references, in document order."""

    return ASSET_REF.findall(html)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_bytes(url: str, timeout: float = 5.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "xgpt-runtime-verify"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def signal_name(number: int) -> str:
    """A POSIX signal as ``SIGTERM (15)`` — the name the shell prints too."""

    try:
        return f"{signal.Signals(number).name} ({number})"
    except ValueError:
        return f"signal {number}"


def newest_mtime(root: Path, suffixes: Iterable[str]) -> float:
    wanted = tuple(suffixes)
    newest = 0.0
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in wanted:
            continue
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest


DIST_SUFFIXES = (".ts", ".tsx", ".css")


def src_fingerprint(src: Path) -> str | None:
    """Hash the dashboard sources exactly like ``frontend/scripts/stamp-build``.

    Timestamps cannot tell whether a ``dist`` was built from *this* text: a
    rebuilt-then-edited tree, a restored checkout or a copied build all keep a
    plausible mtime. This content hash closes that gap. ``None`` means the
    source tree is missing, so the caller must not claim the build is current.
    """

    if not src.is_dir():
        return None
    files = sorted(
        path
        for path in src.rglob("*")
        if path.is_file() and path.suffix in DIST_SUFFIXES
    )
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(src).as_posix()
        try:
            body = path.read_bytes()
        except OSError:
            return None
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(len(body)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(body)
        digest.update(b"\0")
    return digest.hexdigest()


def build_stamp(core: Path) -> dict[str, Any] | None:
    """The build stamp written into ``dist`` by the production build, if any."""

    path = core / "frontend" / "dist" / "build-info.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def database_version(path: Path) -> int | None:
    """Read ``PRAGMA user_version`` without importing the app or writing."""

    if not path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else None
    except sqlite3.Error:
        return None
    finally:
        connection.close()


def code_schema_version(database_py: Path) -> int | None:
    if not database_py.is_file():
        return None
    text = database_py.read_text(encoding="utf-8", errors="replace")
    match = SCHEMA_MARKER.search(text)
    return int(match.group(1)) if match else None


def last_autoupdate(log: Path) -> dict[str, Any] | None:
    """Parse the most recent block of the auto-update log."""

    if not log.is_file():
        return None
    text = log.read_text(encoding="utf-8", errors="replace")
    starts = [m.start() for m in re.finditer(r"auto-update starting", text)]
    if not starts:
        return None
    # The timestamp lives on the same line, before the marker, so start at the
    # beginning of that line rather than at the match.
    block = text[text.rfind("\n", 0, starts[-1]) + 1 :]
    started = re.search(r"\[([0-9T:\-Z]+)\] XGPT independent auto-update starting", block)
    finished = re.search(r"finished with exit=(\d+)", block)
    # Prefer the line that actually explains the failure. The log has a generic
    # "Git fetch failed:" header followed by git's own "fatal: ..." message;
    # reporting the header alone tells the operator nothing.
    lines = [line.strip() for line in block.splitlines()]
    reason = next((line[:160] for line in lines if line.startswith("fatal:")), None)
    if reason is None:
        reason = next((line[:160] for line in lines if "failed" in line.lower()), None)
    exit_code = int(finished.group(1)) if finished else None
    if reason is None and exit_code is not None and exit_code >= 128:
        # 128+n means the process was killed by signal n, so the run never got
        # to write a report. Name the signal and the stage it died in; the old
        # output was "exited 143: no reason logged", which told the owner
        # nothing about what was happening.
        number = exit_code - 128
        name = signal_name(number)
        stage = next(
            (line[2:].strip()[:120] for line in reversed(lines) if line.startswith("→ ")),
            None,
        )
        reason = f"terminated by {name} during «{stage}» before it could report" if stage else (
            f"terminated by {name} before it could report"
        )
    return {
        "started_at": started.group(1) if started else None,
        "exit": exit_code,
        "reason": reason,
    }


# ------------------------------------------------------------ deploy checks


def repo_root(core: Path) -> Path:
    """The git root that owns ``Core/`` (``core`` is ``<root>/Core``)."""

    return core.parent


def deploy_findings(core: Path, data_dir: Path | None) -> list[Finding]:
    """Cheap, disk-only evidence that this deployment is behind or broken.

    Deliberately conservative: it never claims a problem it cannot prove from
    a file. Auto-update is only judged when it is installed, so a tree that
    never enabled it is not reported as degraded.
    """

    findings: list[Finding] = []
    root = repo_root(core)

    # 1. A deployed tree without git can never auto-update, which is how a
    #    live runtime silently freezes at an old commit.
    if not (root / ".git").exists():
        findings.append(
            (WARN, "git", f"no .git under {root} — auto-update cannot work")
        )

    # 2. The last automatic update must not have failed.
    #
    #    Only checked when auto-update is actually installed. A tree that never
    #    enabled it has nothing to be broken, and calling that a warning would
    #    make the health section permanently amber for a deliberate choice.
    #    `Xgpt autoupdate enable` writes this script, so its presence is the
    #    evidence that a scheduled update is supposed to be running.
    if data_dir is not None:
        installed = (Path(data_dir) / "autoupdate.sh").is_file()
        record = last_autoupdate(Path(data_dir) / "autoupdate.log")
        if record is None:
            if installed:
                findings.append(
                    (WARN, "autoupdate", "installed but has never logged a run")
                )
            else:
                findings.append((PASS, "autoupdate", "not installed"))
        elif record["exit"] is None:
            findings.append(
                (WARN, "autoupdate", f"last run {record['started_at']} never finished")
            )
        elif record["exit"] != 0:
            findings.append(
                (
                    FAIL,
                    "autoupdate",
                    f"last run {record['started_at']} exited {record['exit']}: "
                    f"{record['reason'] or 'no reason logged'}",
                )
            )
        else:
            findings.append(
                (PASS, "autoupdate", f"last run {record['started_at']} exited 0")
            )

    # 3. The built frontend must come from exactly these sources.
    dist_index = core / "frontend" / "dist" / "index.html"
    src = core / "frontend" / "src"
    if not dist_index.is_file():
        findings.append((FAIL, "dist", "frontend/dist/index.html is missing"))
    else:
        built = dist_index.stat().st_mtime
        newest_src = newest_mtime(src, (".ts", ".tsx", ".css")) if src.is_dir() else 0.0
        stamp = build_stamp(core)
        current = src_fingerprint(src) if src.is_dir() else None
        stamped = str(stamp.get("srcHash") or "") if stamp is not None else ""
        try:
            index_html = dist_index.read_text(encoding="utf-8", errors="replace")
        except OSError:
            index_html = ""
        missing_assets = [
            ref
            for ref in asset_refs(index_html)
            if not (core / "frontend" / "dist" / "assets" / ref).is_file()
        ]
        if missing_assets:
            findings.append(
                (
                    FAIL,
                    "dist",
                    "dist references assets that are missing: "
                    + ", ".join(missing_assets[:3]),
                )
            )
        elif stamped and current and stamped != current:
            # Content proof beats mtime: this build came from other sources.
            findings.append(
                (
                    FAIL,
                    "dist",
                    "dist was built from different sources "
                    f"(stamp {stamped[:12]} vs src {current[:12]}) — rebuild needed",
                )
            )
        elif stamped and current and stamped == current:
            # Content proof beats mtime in both directions. An editor that
            # rewrites a file with identical bytes (or a `touch`, a checkout, a
            # restored backup) bumps the timestamp without changing the build
            # input; reporting "rebuild needed" there contradicts the update
            # engine, which correctly calls the bundle UNCHANGED.
            note = ""
            if newest_src > built:
                note = " (a source timestamp is newer but its content is identical)"
            findings.append(
                (
                    PASS,
                    "dist",
                    f"dist matches these sources ({current[:12]}, "
                    f"built {time.strftime('%Y-%m-%d %H:%M', time.localtime(built))}){note}",
                )
            )
        elif newest_src > built:
            # No stamp at all: mtime is the only evidence available.
            findings.append(
                (
                    WARN,
                    "dist",
                    f"src is {int(newest_src - built)}s newer than dist — rebuild needed",
                )
            )
        else:
            # Older builds carry no stamp; mtime is the only evidence left.
            findings.append(
                (PASS, "dist", f"dist built {time.strftime('%Y-%m-%d %H:%M', time.localtime(built))}")
            )

    # 4. The live schema must match the marker in the code that is running.
    if data_dir is not None:
        live = database_version(Path(data_dir) / "xgpt.sqlite3")
        code = code_schema_version(core / "xgpt_os" / "database.py")
        if live is not None and code is not None:
            findings.append(
                (
                    PASS if live == code else WARN,
                    "schema",
                    f"live v{live} vs code v{code}",
                )
            )

    return findings


def worst(findings: list[Finding]) -> str:
    rank = {PASS: 0, WARN: 1, FAIL: 2}
    if not findings:
        return PASS
    return max((status for status, _, _ in findings), key=lambda s: rank[s])


def bundle_diff(base: str, dist: Path, timeout: float = 5.0) -> list[Finding]:
    """Compare every asset the served shell references with ``dist``.

    This is the check the update engine cannot do for itself: it compares the
    *served* bytes with *this* tree, so a runtime serving another checkout (or
    another machine's build) is caught.
    """

    findings: list[Finding] = []
    try:
        html = fetch_bytes(f"{base.rstrip('/')}/", timeout).decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        return [(FAIL, "dashboard", f"cannot read / ({type(exc).__name__})")]
    refs = asset_refs(html)
    if not refs:
        return [(FAIL, "dashboard", "served shell references no built assets")]
    for ref in refs:
        local = dist / "assets" / ref
        if not local.is_file():
            findings.append(
                (
                    FAIL,
                    "dashboard",
                    f"{ref} is served but does not exist in this repo  <- different tree",
                )
            )
            continue
        try:
            served = fetch_bytes(f"{base.rstrip('/')}/assets/{ref}", timeout)
        except (urllib.error.URLError, OSError) as exc:
            findings.append(
                (FAIL, "dashboard", f"{ref} fetch failed ({type(exc).__name__})")
            )
            continue
        expected, actual = sha256(local.read_bytes()), sha256(served)
        findings.append(
            (
                PASS if expected == actual else FAIL,
                "dashboard",
                f"{ref} {'matches' if expected == actual else 'DIFFERS from'} this repo ({actual[:12]})",
            )
        )
    return findings
