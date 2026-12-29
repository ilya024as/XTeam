"""
XGPT OS canonical terminal command & Termux control plane.

Supported commands:
  Xgpt                 Open the dashboard in foreground (default)
  Xgpt dashboard       Open the dashboard (pass --daemon for background + wake-lock)
  Xgpt open            Open the dashboard URL in Android/desktop browser
  Xgpt serve           Run only the API runtime
  Xgpt status          Check if the runtime is healthy
  Xgpt doctor          Run comprehensive diagnostic report
  Xgpt repair          Self-heal .venv, dependencies, frontend build, and launcher paths
  Xgpt pairing-code    Show (or copy with --copy) the one-time pairing code
  Xgpt termux          Inspect or invoke safe Termux capabilities (info, battery, wifi,
                       notify, toast, vibrate, tts, wakelock, shizuku, optimize,
                       shortcuts, boot)
  Xgpt provider        Configure/inspect providers; 'detect' scans credential env vars
  Xgpt verify          Run full cryptographic & functional build proof (fingerprint + smoke test)
  Xgpt update          Fast-forward update from Git, verify, and roll back on failure
                       (use `Xgpt update --check` to only check)
                       Dashboard Git sync is opt-in: unreviewed work is never
                       committed or pushed unless XGPT_UPDATE_CHECK=1 is set
                       explicitly. Explicit `Xgpt update` stays available.
  Xgpt autoupdate      Enable/disable the independent daily self-update job
  Xgpt restart         Stop and restart the runtime
  Xgpt stop            Stop the running runtime & release wake-lock
  Xgpt logs            Show recent runtime logs
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.error import URLError
from urllib.request import urlopen

CORE = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = CORE / "frontend" / "dist" / "index.html"
PID_FILE = CORE / ".xgpt-runtime.pid"
LOG_FILE = CORE / ".xgpt-runtime.log"

if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from xgpt_os import runtime as runtime_state  # noqa: E402

if TYPE_CHECKING:
    from xgpt_os.config import Settings

# NOTE: single backslash \Z for end-of-string regex anchor!
_PAIRING_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")


def _version() -> str:
    from xgpt_os import __version__

    return __version__


def _is_termux() -> bool:
    return bool(
        os.getenv("TERMUX_VERSION")
        or "/com.termux/" in os.getenv("PREFIX", "")
        or os.getenv("TERMUX_APP_PID") is not None
    )


def dashboard_url(settings: Settings) -> str:
    host = settings.host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{settings.port}/"


def health_url(settings: Settings) -> str:
    return f"{dashboard_url(settings).rstrip('/')}/api/v1/health"


def probe_health(
    settings: Settings, *, timeout: float = 1.0, attempts: int = 2
) -> dict[str, object] | None:
    """Return the live health payload, retrying a transport failure once.

    A single 1-second timeout was observed to report ``STALE`` / ``stopped``
    while the runtime was busy with its startup catalog refresh, even though the
    API answered immediately afterwards. A bounded retry keeps the status honest
    without masking a genuinely stopped service (which fails every attempt).
    Malformed-but-received payloads are not retried: they will not heal.
    """
    tries = max(1, int(attempts))
    for attempt in range(tries):
        try:
            with urlopen(health_url(settings), timeout=timeout) as response:
                if response.status != 200:
                    return None
                payload = json.loads(response.read(8_192))
        except (OSError, URLError, TimeoutError):
            if attempt + 1 < tries:
                time.sleep(0.15)
                continue
            return None
        except (ValueError, UnicodeError):
            return None
        if not isinstance(payload, dict) or payload.get("service") != "xgpt-os":
            return None
        return payload
    return None


def _load_settings() -> Settings:
    from dotenv import load_dotenv

    from xgpt_os.config import Settings

    load_dotenv(CORE / ".env", override=False)
    return Settings.from_env()


def _open_browser(url: str) -> bool:
    """Open URL cleanly on Termux (`termux-open-url` / `am` / Shizuku) or desktop."""
    for cmd_builder in (
        lambda u: [c, u] if (c := shutil.which("termux-open-url")) else None,
        lambda u: [c, u] if (c := shutil.which("termux-open")) else None,
        lambda u: (
            [c, "start", "-a", "android.intent.action.VIEW", "-d", u]
            if _is_termux() and (c := shutil.which("am"))
            else None
        ),
    ):
        built = cmd_builder(url)
        if built:
            try:
                result = subprocess.run(
                    built,
                    check=False,
                    capture_output=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                continue
    if _is_termux():
        # Shizuku's rish runs as Android's shell UID, so it can start a browser
        # activity even when Termux:API is missing or background launches are
        # restricted. This is the key fallback for a fully automatic launch.
        try:
            from xgpt_os.device.shizuku import ShizukuRishAdapter

            if ShizukuRishAdapter().open_url(url):
                return True
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    try:
        return webbrowser.open(url, new=2)
    except (OSError, webbrowser.Error):
        return False


def _termux_wake_lock(enable: bool) -> bool:
    """Acquire or release Termux CPU wake-lock when available."""
    if not _is_termux():
        return False
    binary = shutil.which("termux-wake-lock" if enable else "termux-wake-unlock")
    if not binary:
        return False
    try:
        res = subprocess.run([binary], check=False, capture_output=True, timeout=4)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to Termux or system clipboard if a clipboard binary exists."""
    clip = shutil.which("termux-clipboard-set")
    if clip:
        try:
            res = subprocess.run(
                [clip],
                input=text,
                text=True,
                check=False,
                capture_output=True,
                timeout=4,
            )
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def _read_pid() -> int | None:
    if not PID_FILE.is_file():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None


def _write_pid(pid: int) -> None:
    try:
        PID_FILE.write_text(str(pid), encoding="utf-8")
    except OSError:
        pass


def _clear_pid() -> None:
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _is_process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _scan_proc_for_xgpt() -> int | None:
    """Pure-Python /proc scan so we never rely on `pgrep` or interfere with `subprocess.Popen`."""
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    my_pid = os.getpid()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore")
        if "xgpt_os" in cmdline and "serve" in cmdline and _is_process_alive(pid):
            return pid
    return None


def _find_running_pid() -> int | None:
    """Find the PID of a live XGPT runtime, rejecting recycled PIDs.

    A PID file is only a hint: the recorded process must still be alive and its
    command line must belong to XGPT. The detector also reconciles the
    supervisor and a /proc scan, so a lost PID file cannot hide the runtime.

    This process itself is never "a running runtime": under a supervisor,
    ``sv status`` reports the PID of the child that is still starting, which is
    this process. Returning it made a booting runtime treat itself as a stale
    duplicate, ask the supervisor to stop the service (leaving the runit
    ``down`` marker behind) and send itself SIGTERM.
    """
    settings = _load_settings()
    info = runtime_state.detect_runtime(settings, pid_file=PID_FILE)
    if info.pid == os.getpid():
        return None
    if info.pid is not None:
        if runtime_state.read_pid_file(PID_FILE) != info.pid:
            _write_pid(info.pid)
        return info.pid
    _clear_pid()
    return None


def _stop_runtime(timeout: float = 10.0) -> bool:
    """Stop the running XGPT runtime and release any Termux wake-lock."""
    pid = _find_running_pid()
    _termux_wake_lock(False)
    _NotificationWatchdog_clear()
    # Only ask the supervisor to stop when it actually owns the runtime.
    # Bringing a healthy service down just because a CLI daemon existed used
    # to create a split-brain lifecycle.
    service = runtime_state.detect_service()
    if service.state == "running" and service.pid == pid:
        runtime_state.service_action("down")
    elif service.managed and service.state in {"stopped", "failed"}:
        # Already down, but make the intent explicit on disk so Termux:Boot
        # does not resurrect it on the next reboot.
        runtime_state.service_action("down")
    if pid is None:
        _clear_pid()
        return True
    if not runtime_state.is_xgpt_process(pid):
        # Never signal a recycled PID that no longer belongs to XGPT.
        _clear_pid()
        return True
    if runtime_state.is_process_stopped(pid):
        # SIGTERM stays queued until SIGCONT, so a stopped process cannot run
        # its shutdown handler. SIGKILL is the only reliable way to release a
        # wedged runtime that still holds the listening socket.
        print(f"Clearing stopped XGPT runtime (PID {pid})…", flush=True)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            _clear_pid()
            return True
        time.sleep(0.3)
        if _is_process_alive(pid):
            return False
        _clear_pid()
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        _clear_pid()
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_process_alive(pid):
            _clear_pid()
            return True
        time.sleep(0.25)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    time.sleep(0.3)
    if _is_process_alive(pid):
        return False
    _clear_pid()
    return True


def _recover_stopped_runtime(settings: Settings, *, timeout: float = 3.0) -> bool:
    """Clear stopped XGPT processes wedged on the canonical port.

    A SIGSTOP'd serve process keeps its listening socket, so ``port_is_open``
    reports an occupied port while the API never answers health checks. Without
    this recovery, ``Xgpt serve`` refuses to start forever with a misleading
    "non-XGPT process" message. Only processes positively identified as XGPT
    and positively observed in stopped state are cleared; genuinely foreign
    port owners are left untouched.
    """

    stopped = [
        pid for pid in runtime_state.scan_xgpt_pids() if runtime_state.is_process_stopped(pid)
    ]
    if not stopped:
        return False
    for pid in stopped:
        print(f"Stale runtime detected (PID {pid}) is stopped; clearing it…", flush=True)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            continue
    _clear_pid()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not runtime_state.port_is_open(settings.host, settings.port):
            break
        time.sleep(0.2)
    return True


def _git(repo_root: Path, *args: str, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _update_branch(repo_root: Path) -> str:
    override = os.getenv("XGPT_UPDATE_BRANCH", "").strip()
    if override:
        return override
    result = _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    branch = result.stdout.strip() if result.returncode == 0 else ""
    return branch if branch and branch != "HEAD" else "main"


# NOTE: the old updater used ``git reset --hard`` to roll back. Destructive
# repository operations are forbidden. The canonical update engine in
# ``xgpt_os.update_engine`` preflights every stage and reports an exact BLOCKED
# / FAILED reason instead of discarding user work.


# The old ``_restart_after_update`` helper claimed a restart without waiting
# for health. Runtime activation is now performed by the canonical engine via
# the supported `launcher restart --daemon --no-browser` path and verified with
# real HTTP evidence (new PID + health + served dist/index.html).


class _GitUpdateState(NamedTuple):
    branch: str
    ahead: int
    behind: int
    dirty: bool
    # The remote's default branch is reported separately. A checkout can be
    # perfectly up to date on its own branch while origin/main has advanced;
    # silently printing "up to date" hides that, which is exactly the case
    # where a user says "Xupdate does not see my GitHub changes".
    default_branch: str = ""
    default_ahead: int = 0
    default_behind: int = 0


# The dashboard offer must never hold startup for a slow remote. Explicit
# `Xgpt update` keeps the longer timeout used by the verified update flow.
_DASHBOARD_UPDATE_FETCH_TIMEOUT = 10.0

# The dashboard auto-update is intentionally read-only with respect to the
# working tree: it never commits, pushes, stashes or overwrites user work.
# Publishing is a separate, explicitly approved engineering action.


def _git_update_state(
    repo_root: Path,
    *,
    branch_override: str | None = None,
    fetch_timeout: float = 120.0,
    skip_fetch_when_dirty: bool = False,
) -> _GitUpdateState | None:
    """Inspect the configured branch without changing the working tree.

    Shared by `Xgpt update --check` and the dashboard's automatic update check.
    Returns None after printing a diagnostic when Git cannot be queried.
    """
    try:
        branch = (branch_override or "").strip() or _update_branch(repo_root)
        status = _git(
            repo_root,
            "status",
            "--porcelain",
            "--untracked-files=no",
            timeout=fetch_timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        print(
            f"Could not inspect the Git checkout: {error.__class__.__name__}",
            file=sys.stderr,
        )
        return None
    if status.returncode != 0:
        print(f"Could not inspect the Git checkout:\n{status.stderr}", file=sys.stderr)
        return None
    dirty = bool(status.stdout.strip())
    if dirty and skip_fetch_when_dirty:
        return _GitUpdateState(branch=branch, ahead=0, behind=0, dirty=True)

    print(f"Checking origin/{branch} for updates…", flush=True)
    try:
        fetched = _git(
            repo_root, "fetch", "--prune", "origin", branch, timeout=fetch_timeout
        )
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Git fetch failed: {error.__class__.__name__}", file=sys.stderr)
        return None
    if fetched.returncode != 0:
        print(f"Git fetch failed:\n{fetched.stdout}\n{fetched.stderr}", file=sys.stderr)
        return None

    remote_ref = f"origin/{branch}"
    try:
        counts = _git(
            repo_root,
            "rev-list",
            "--left-right",
            "--count",
            f"HEAD...{remote_ref}",
            timeout=fetch_timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        print(
            f"Could not compare local and remote commits: {error.__class__.__name__}",
            file=sys.stderr,
        )
        return None
    if counts.returncode != 0:
        print(f"Could not compare local and remote commits:\n{counts.stderr}", file=sys.stderr)
        return None
    try:
        ahead_text, behind_text = counts.stdout.split()
        ahead, behind = int(ahead_text), int(behind_text)
    except (ValueError, TypeError):
        print(f"Unexpected git rev-list output: {counts.stdout!r}", file=sys.stderr)
        return None

    default_branch, default_ahead, default_behind = _default_branch_drift(
        repo_root, branch, fetch_timeout=fetch_timeout
    )
    return _GitUpdateState(
        branch=branch,
        ahead=ahead,
        behind=behind,
        dirty=dirty,
        default_branch=default_branch,
        default_ahead=default_ahead,
        default_behind=default_behind,
    )


_DEFAULT_BRANCH_FETCHED: set[tuple[str, str]] = set()


def _default_branch_drift(
    repo_root: Path, branch: str, *, fetch_timeout: float
) -> tuple[str, int, int]:
    """Compare HEAD with the remote's default branch, read-only.

    Returns ``(default_branch, ahead, behind)`` where *ahead*/*behind* describe
    HEAD relative to ``origin/<default_branch>``. Returns ``("", 0, 0)`` when the
    default branch is the tracked branch or cannot be read. Nothing is merged.
    """

    try:
        head = _git(repo_root, "rev-parse", "--abbrev-ref", "origin/HEAD", timeout=15)
        name = (head.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return "", 0, 0
    if head.returncode != 0 or not name.startswith("origin/"):
        return "", 0, 0
    default_branch = name.split("/", 1)[1].strip()
    if not default_branch or default_branch == branch:
        return "", 0, 0
    key = (str(repo_root), default_branch)
    if key not in _DEFAULT_BRANCH_FETCHED:
        try:
            fetched = _git(
                repo_root,
                "fetch",
                "--prune",
                "origin",
                default_branch,
                timeout=fetch_timeout,
            )
        except (OSError, subprocess.SubprocessError):
            return default_branch, 0, 0
        if fetched.returncode != 0:
            return default_branch, 0, 0
        _DEFAULT_BRANCH_FETCHED.add(key)
    try:
        counts = _git(
            repo_root,
            "rev-list",
            "--left-right",
            "--count",
            f"HEAD...origin/{default_branch}",
            timeout=15,
        )
        ahead_text, behind_text = counts.stdout.split()
        return default_branch, int(ahead_text), int(behind_text)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return default_branch, 0, 0


def _default_branch_note(state: _GitUpdateState) -> str | None:
    """Human, actionable sentence when origin's default branch differs."""

    if not state.default_branch or state.default_branch == state.branch:
        return None
    if state.default_behind == 0:
        return None
    return (
        f"Note: the repository's default branch '{state.default_branch}' has "
        f"{state.default_behind} commit(s) that this checkout "
        f"('{state.branch}') does not include. Xupdate tracks '{state.branch}'. "
        f"Run `Xgpt update --branch {state.default_branch}` only if those "
        f"histories should be reconciled deliberately."
    )


def _update_check_disabled() -> bool:
    """Automatic update detection is on by default for `Xgpt`.

    The check is strictly read-only until a safe fast-forward is possible. It
    never commits or pushes local work. ``XGPT_UPDATE_CHECK=0`` is the hard
    kill switch used by unattended boot/startup paths.
    """

    return os.getenv("XGPT_UPDATE_CHECK", "").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }


def _auto_sync_before_dashboard() -> None:
    """Detect updates before `Xgpt` and apply them only when completely safe.

    This is deliberately read-only with respect to user work: no commit, push,
    stash, checkout or overwrite. A dirty/diverged tree is reported and the
    dashboard still opens with the installed code.
    """

    if _update_check_disabled():
        return
    repo_root = CORE.parent
    if not (repo_root / ".git").is_dir() or shutil.which("git") is None:
        return
    status = _git(
        repo_root,
        "status",
        "--porcelain",
        "--untracked-files=no",
        timeout=_DASHBOARD_UPDATE_FETCH_TIMEOUT,
    )
    if status.returncode == 0 and status.stdout.strip():
        count = len([line for line in status.stdout.splitlines() if line.strip()])
        print(
            f"Auto-update skipped: {count} tracked local change(s) preserved. "
            "Commit them or run `Xgpt update` explicitly.",
            file=sys.stderr,
        )
        return
    state = _git_update_state(
        repo_root, fetch_timeout=_DASHBOARD_UPDATE_FETCH_TIMEOUT
    )
    if state is None:
        return
    note = _default_branch_note(state)
    if note:
        print(note)
    if state.ahead and state.behind:
        print(
            f"Auto-update skipped: histories diverged ({state.ahead} local, "
            f"{state.behind} remote commit(s)). Nothing was merged.",
            file=sys.stderr,
        )
        return
    if state.ahead:
        print(
            f"Auto-update skipped: {state.ahead} local commit(s) are ahead; "
            "nothing was pushed.",
            file=sys.stderr,
        )
        return
    if state.behind == 0:
        print(f"XGPT is up to date on '{state.branch}'.", flush=True)
        return
    print(
        f"XGPT update detected on '{state.branch}': {state.behind} new commit(s). "
        "Applying safely…",
        flush=True,
    )
    if _update_dashboard(prefetched_state=state) != 0:
        print(
            "Auto-update did not complete; continuing with the installed code. "
            "Run `Xupdate` for the exact reason.",
            file=sys.stderr,
        )


def _auto_update_before_dashboard(
    *, prefetched_state: _GitUpdateState | None = None
) -> None:
    """Fast-forward the current branch before `Xgpt`, but only when it is safe.

    Verification failure, a diverged branch or an impossible fast-forward is
    never overwritten. The caller continues with the installed code in every case.
    """

    if _update_check_disabled() and prefetched_state is None:
        return
    repo_root = CORE.parent
    if not (repo_root / ".git").is_dir() or shutil.which("git") is None:
        return
    state = prefetched_state or _git_update_state(
        repo_root,
        fetch_timeout=_DASHBOARD_UPDATE_FETCH_TIMEOUT,
        skip_fetch_when_dirty=True,
    )
    if state is None:
        return
    if state.dirty:
        print(
            "Local tracked files have changes; refusing to update.\n"
            "Commit/stash them, then run `Xgpt update`.",
            file=sys.stderr,
        )
        return
    if state.behind == 0:
        return
    if state.ahead:
        print(
            f"origin/{state.branch} has {state.behind} new commit(s), but this branch "
            f"also has {state.ahead} local commit(s). Refusing automatic update; "
            "push or reconcile them, then run `Xgpt update`.",
            file=sys.stderr,
        )
        return

    print(
        f"XGPT update available on '{state.branch}': {state.behind} new commit(s); "
        f"{state.ahead} local commit(s) ahead.",
        flush=True,
    )
    print("Applying the automatic XGPT update…", flush=True)
    if _update_dashboard(prefetched_state=state) != 0:
        print(
            "The update did not complete; continuing with the installed code.\n"
            "You can retry with `Xgpt update`.",
            file=sys.stderr,
        )


def _capsule_source_version() -> str | None:
    """VersionName declared by this checkout's android/ manifest (read-only)."""

    manifest = CORE.parent / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    try:
        text = manifest.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'android:versionName="([^"]+)"', text)
    return match.group(1) if match else None


def _capsule_source_version_code() -> str | None:
    """VersionCode declared by this checkout's android/ manifest (read-only)."""

    manifest = CORE.parent / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    try:
        text = manifest.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'android:versionCode="(\d+)"', text)
    return match.group(1) if match else None


def _capsule_installed_version() -> str | None:
    """Installed versionCode from the package manager (read-only)."""

    try:
        result = subprocess.run(
            ["pm", "list", "packages", "--show-versioncode", "com.xgpt.os"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"package:com\.xgpt\.os\s+versionCode:(\d+)", result.stdout or "")
    return match.group(1) if match else None


def _offer_capsule_install(
    *, confirm: Callable[[str], str] | None = None, runner: Callable[[list[str]], int] | None = None
) -> int:
    """Ask once at the end of an interactive ``Xupdate`` and install on 'y'.

    A non-interactive update (cron, service boot, redirected output) is never
    blocked on a prompt: it prints how to install manually. ``XGPT_UPDATE_APK_PROMPT=0``
    disables the question entirely. The install itself goes through the same
    intelligent installer used by ``python3 Installer.py --install-app``.
    """
    flag = os.getenv("XGPT_UPDATE_APK_PROMPT", "").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return 0
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if confirm is None and not interactive:
        print("APK install skipped (non-interactive). "
              "Run `python3 Installer.py --install-app` to install it.")
        return 0

    source = _capsule_source_version()
    source_code = _capsule_source_version_code()
    installed = _capsule_installed_version()
    label = source or "unknown"
    state = f"installed v{installed}" if installed else "not installed"
    print(f"\nAndroid capsule: com.xgpt.os {label} ({state}).")
    ask = confirm or input
    try:
        answer = ask("Install/upgrade the Android capsule now? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nAPK install cancelled.")
        return 0
    if not answer.startswith("y"):
        print("APK install skipped.")
        return 0

    command = [sys.executable or "python3", str(CORE.parent / "Installer.py"), "--install-app"]
    print(f"Running: {' '.join(command)}", flush=True)
    run = runner or (lambda argv: subprocess.call(argv, cwd=str(CORE.parent)))
    try:
        code = run(command)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"APK install FAILED: {exc}")
        return 1
    after = _capsule_installed_version()
    if code == 0 and after and source_code and after == source_code:
        print(f"APK install OK — verified installed versionCode {after} matches source {source_code} ({label}).")
        return 0
    print(
        f"APK install FAILED — installer exit {code}, installed versionCode "
        f"{after or 'unknown'} (source {source_code or label}). "
        "Run `python3 Installer.py --install-app` for the full diagnosis."
    )
    return 1


def _update_dashboard(
    *,
    check_only: bool = False,
    prefetched_state: _GitUpdateState | None = None,
    live: bool = False,
    branch: str | None = None,
) -> int:
    """Self-update from the canonical branch via the canonical update engine."""
    repo_root = CORE.parent
    if not (repo_root / ".git").is_dir():
        print("XGPT is not installed from a Git checkout; cannot update.", file=sys.stderr)
        return 1
    if shutil.which("git") is None:
        print("git is not installed; run `pkg install git` in Termux.", file=sys.stderr)
        return 1

    # An explicit update always fetches (read-only) so it can tell whether a
    # dirty tree actually blocks a fast-forward; only then is it refused.
    state = prefetched_state or _git_update_state(
        repo_root, branch_override=branch, skip_fetch_when_dirty=False
    )
    if state is None:
        return 1
    # A dirty tree only blocks when a fast-forward would overwrite it. When
    # already up to date, the engine can still verify the installation without
    # touching user work.
    if state.dirty and state.behind and not check_only:
        print(
            "Local tracked files have changes; refusing to overwrite user work.\n"
            "Commit/stash them, then run `Xgpt update` again.",
            file=sys.stderr,
        )
        note = _default_branch_note(state)
        if note:
            print(note, file=sys.stderr)
        return 1

    if check_only:
        if state.behind == 0:
            print(f"XGPT is up to date on '{state.branch}' ({state.ahead} local commit(s) ahead).")
        else:
            print(f"{state.behind} new commit(s) available on origin/{state.branch}.", flush=True)
        note = _default_branch_note(state)
        if note:
            print(note)
        return 0

    note = _default_branch_note(state)
    if note:
        print(note)

    # The canonical engine owns the whole state machine (fetch -> safe sync ->
    # dependency repair -> frontend build -> verification -> live runtime proof).
    # It is deliberately lazy to avoid a circular import and to keep the
    # dashboard auto-sync helpers above backwards compatible.
    from xgpt_os.update_engine import UpdateEngine

    # `Xupdate` is interactive: stream real stage progress, a colour-coded
    # progress bar and a per-file ledger. The read-only dashboard auto-check
    # stays quiet so opening Xgpt is not noisy.
    renderer: Any | None = None
    if live:
        from xgpt_os.update_render import LiveUpdateRenderer

        renderer = LiveUpdateRenderer(repo_root=repo_root)

    prefetched: dict[str, Any] | None = None
    if prefetched_state is not None:
        prefetched = {
            "branch": prefetched_state.branch,
            "ahead": prefetched_state.ahead,
            "behind": prefetched_state.behind,
            "dirty": prefetched_state.dirty,
        }

    engine = UpdateEngine(
        repo_root,
        branch=state.branch,
        git_fn=_git,
        print_report=renderer is None,
        prefetched=prefetched,
        renderer=renderer,
    )
    code = engine.run()
    if live and code == 0:
        # Last question of an interactive Xupdate: install the capsule? The
        # read-only dashboard auto-check never reaches this path.
        _offer_capsule_install()
    return code


def _print_pairing_code(settings: Settings, *, copy_clip: bool = False) -> bool:
    from datetime import UTC, datetime

    from xgpt_os.security import mint_pairing_code, read_live_pairing_code

    code_path = settings.data_dir / "pairing-code.json"
    live = read_live_pairing_code(code_path)
    if live is None:
        # The service mints its code once at boot; a long-lived Runtime would
        # otherwise leave the owner locked out until a restart.
        live = mint_pairing_code(code_path, settings.pairing_ttl_seconds)
        print(
            "The stored pairing code had expired; a fresh one was minted. "
            "The running Runtime adopts it on the next pairing attempt.",
            flush=True,
        )
    code, expires_at = live
    if not _PAIRING_CODE_PATTERN.fullmatch(code):
        print("The local pairing-code file has an invalid format; it was not displayed.")
        return False
    print("\n┌─────────────────────────────────────────────────────────────┐", flush=True)
    print("│  XGPT One-Time Pairing Code (private — enter only in your   │", flush=True)
    print("│  own XGPT dashboard. Code expires after use.)               │", flush=True)
    print("├─────────────────────────────────────────────────────────────┤", flush=True)
    print(f"│  {code:<59}│", flush=True)
    print("└─────────────────────────────────────────────────────────────┘", flush=True)
    minutes = max(0, round((expires_at - datetime.now(UTC)).total_seconds() / 60))
    local = expires_at.astimezone().strftime("%H:%M")
    print(f"Valid for about {minutes} more minute(s), until {local}.", flush=True)
    print("A restart keeps this code; it is deleted the moment it is used.\n", flush=True)
    if copy_clip and _copy_to_clipboard(code):
        print("✓ Pairing code copied to Termux clipboard.", flush=True)
    return True


AUTOUPDATE_JOB_ID = "4213"
# Android JobScheduler minimum period is 15 minutes; use it for near-sync.
AUTOUPDATE_PERIOD_MS = 15 * 60 * 1000
# The runit loop used to reload the whole updater every 3 minutes. That kept
# the CPU busy and the phone warm for no benefit; a self-update check only
# needs to happen once a day. Operators can override it explicitly.
AUTOUPDATE_INTERVAL_SECONDS = 24 * 60 * 60


def _autoupdate_script(settings: Settings) -> Path:
    return settings.data_dir / "autoupdate.sh"


def _autoupdate_log(settings: Settings) -> Path:
    return settings.data_dir / "autoupdate.log"


AUTOUPDATE_LOG_MAX_BYTES = 1024 * 1024
AUTOUPDATE_LOG_KEEP_BYTES = 256 * 1024


def _autoupdate_script_text(log: Path, xgpt_bin: str) -> str:
    """Return the managed auto-update script body.

    Two operational guarantees live here: one updater at a time (a concurrent
    run exits immediately, a dead owner's lock is reclaimed) and a bounded log
    (the operator log never grows without limit). Kept as a pure string builder
    so it can be reviewed and syntax-checked without touching the device.
    """

    return (
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        "# Managed by `Xgpt autoupdate enable`.\n"
        "set -u\n"
        'export PATH="/data/data/com.termux/files/usr/bin:$PATH"\n'
        f'LOG={shlex.quote(str(log))}\n'
        'LOCK="$LOG.lock"\n'
        'mkdir -p "$(dirname "$LOG")"\n'
        "if [ -f \"$LOCK\" ]; then\n"
        "  owner=$(cat \"$LOCK\" 2>/dev/null || true)\n"
        '  if [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null; then\n'
        "    exit 0\n"
        "  fi\n"
        "fi\n"
        "printf '%s\\n' \"$$\" > \"$LOCK\"\n"
        "trap 'rm -f \"$LOCK\"' EXIT INT TERM\n"
        'if [ -f "$LOG" ]; then\n'
        '  size=$(wc -c <"$LOG" 2>/dev/null || echo 0)\n'
        f'  if [ "$size" -gt {AUTOUPDATE_LOG_MAX_BYTES} ]; then\n'
        f'    tail -c {AUTOUPDATE_LOG_KEEP_BYTES} "$LOG" > "$LOG.rot" '
        '&& mv "$LOG.rot" "$LOG"\n'
        "  fi\n"
        "fi\n"
        "{\n"
        "  printf '\\n[%s] XGPT independent auto-update starting\\n' "
        '"$(date -u +%FT%TZ)"\n'
        f"  sh {shlex.quote(xgpt_bin)} update\n"
        "  rc=$?\n"
        "  printf '[%s] finished with exit=%s\\n' "
        '"$(date -u +%FT%TZ)" "$rc"\n'
        '} >>"$LOG" 2>&1\n'
        'exit "$rc"\n'
    )


def _autoupdate_run_text(script: Path, interval: str) -> str:
    """Return the runit loop: one update check per interval, then sleep.

    Kept pure so tests can prove the default cadence stays low-power rather
    than spawning a full updater every few minutes.
    """

    return (
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        "exec 2>&1\n"
        'export PATH="/data/data/com.termux/files/usr/bin:$PATH"\n'
        f'INTERVAL="{interval}"\n'
        "while true; do\n"
        f"  /data/data/com.termux/files/usr/bin/sh {shlex.quote(str(script))}\n"
        '  sleep "$INTERVAL"\n'
        "done\n"
    )


def _cmd_autoupdate(action: str) -> int:
    """Enable, disable, or inspect the independent scheduled self-update job."""
    settings = _load_settings()
    script = _autoupdate_script(settings)
    log = _autoupdate_log(settings)
    scheduler = shutil.which("termux-job-scheduler")

    if action in {"status", ""}:
        pending_text = ""
        scheduled = False
        if scheduler:
            try:
                pending = subprocess.run(
                    [scheduler, "--pending"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                pending_text = (pending.stdout or "") + "\n" + (pending.stderr or "")
            except subprocess.TimeoutExpired:
                pending_text = ""
        scheduled = AUTOUPDATE_JOB_ID in pending_text
        sv = shutil.which("sv")
        runit_state = "unknown"
        if sv:
            try:
                r = subprocess.run([sv, "status", "xgpt-autoupdate"], check=False, capture_output=True, text=True, timeout=5)
                runit_state = (r.stdout or r.stderr or "").strip() or "unknown"
            except Exception:
                runit_state = "unknown"
        print(f"Scheduler:       {scheduler or 'not installed (Termux:API)'}")
        print(f"Termux job:      {'SCHEDULED (15m min period)' if scheduled else 'not scheduled'}")
        print(f"runit service:   {runit_state}")
        print(f"Script:          {script} ({'present' if script.is_file() else 'missing'})")
        print(f"Log:             {log}")
        if log.is_file():
            tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
            if tail:
                print("\nRecent auto-update log:")
                for line in tail:
                    print(f"  {line}")
        return 0

    if action == "disable":
        if scheduler:
            result = subprocess.run(
                [scheduler, "--cancel", AUTOUPDATE_JOB_ID],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            print((result.stdout or result.stderr).strip() or "Auto-update job cancelled.")
        try:
            script.unlink()
        except FileNotFoundError:
            pass
        print("✓ Independent auto-update disabled.")
        return 0

    if action == "enable":
        xgpt_bin = shutil.which("Xgpt") or shutil.which("xgpt")
        if not xgpt_bin:
            print(
                "The Xgpt launcher is not on PATH; run `python3 Installer.py "
                "--install --yes --add-to-path` first.",
                file=sys.stderr,
            )
            return 1
        script.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        script.write_text(
            _autoupdate_script_text(log, xgpt_bin),
            encoding="utf-8",
        )
        script.chmod(0o700)
        # Prefer runit service in Termux: persistent, not constrained by 15m JobScheduler.
        sv = shutil.which("sv")
        prefix = Path(os.environ.get("PREFIX", "/data/data/com.termux/files/usr"))
        svc = prefix / "var" / "service" / "xgpt-autoupdate"
        if sv and (prefix / "var" / "service").is_dir():
            svc.mkdir(parents=True, exist_ok=True)
            (svc / "log").mkdir(parents=True, exist_ok=True)
            interval = os.environ.get(
                "XGPT_AUTOUPDATE_INTERVAL_SECONDS", str(AUTOUPDATE_INTERVAL_SECONDS)
            )
            run = svc / "run"
            run.write_text(
                _autoupdate_run_text(script, interval),
                encoding="utf-8",
            )
            run.chmod(0o755)
            log_run = svc / "log" / "run"
            svlog = settings.data_dir / "autoupdate-svlog"
            svlog.mkdir(parents=True, exist_ok=True)
            log_run.write_text(
                "#!/data/data/com.termux/files/usr/bin/sh\n"
                f'exec svlogd -tt "{svlog}"\n',
                encoding="utf-8",
            )
            log_run.chmod(0o755)
            # sv will supervise it; ensure enabled
            subprocess.run([sv, "up", "xgpt-autoupdate"], check=False, capture_output=True, text=True, timeout=10)
        # Best-effort Termux job as fallback/wake-up.
        job_ok = False
        if scheduler:
            result = subprocess.run(
                [scheduler, "--script", str(script), "--job-id", AUTOUPDATE_JOB_ID,
                 "--period-ms", str(AUTOUPDATE_PERIOD_MS), "--network", "any",
                 "--battery-not-low", "true", "--persisted", "true"],
                check=False, capture_output=True, text=True, timeout=20,
            )
            job_ok = result.returncode == 0
        print("✓ XGPT auto-update enabled.")
        print(f"  runit:  {'active' if sv and svc.exists() else 'not available'}")
        print(f"  job:    {'scheduled' if job_ok else 'not scheduled'}")
        print(f"  Script: {script}")
        print(f"  Log:    {log}")
        print(
            "  It fast-forwards only when safe, then verifies the launcher; the "
            "full test suite is a separate QA gate. No stash/reset is performed."
        )
        return 0

    if action == "run":
        script = _autoupdate_script(settings)
        if not script.is_file():
            print("Auto-update script is missing; run `Xgpt autoupdate enable` first.", file=sys.stderr)
            return 1
        result = subprocess.run(
            ["/data/data/com.termux/files/usr/bin/sh", str(script)],
            check=False,
            text=True,
        )
        return result.returncode

    print(f"Unknown autoupdate action: {action}", file=sys.stderr)
    return 1


def _show_dashboard(settings: Settings, *, no_browser: bool) -> None:
    url = dashboard_url(settings)
    # Termux pipes stdout through a wrapper; without flush the URL is buffered
    # until exit and the user sees an apparently dead CLI.
    print(f"\nXGPT dashboard: {url}", flush=True)
    if no_browser:
        print(
            "Auto sign-in is ready. Run `Xgpt open` (or tap the dashboard "
            "notification) to open a signed-in session.",
            flush=True,
        )
        return
    # A one-time token in the URL fragment is exchanged by the PWA for an
    # HttpOnly session cookie. Fragments are never sent to the server, so the
    # code never appears in HTTP logs, and the user types nothing.
    from xgpt_os.security import issue_handoff_token

    token = issue_handoff_token(settings.data_dir)
    signed_in_url = f"{url}#handoff={token}"
    if _open_browser(signed_in_url):
        print("✓ Dashboard opened and signed in automatically.", flush=True)
    else:
        print(
            "Could not open a browser automatically. Run `Xgpt open` to retry.\n"
            f"Fallback URL: {url}",
            flush=True,
        )


def _wait_for_health(
    settings: Settings,
    process: Any,
    timeout: float,
) -> dict[str, object] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None
        health = probe_health(settings, timeout=min(1.0, timeout))
        if health is not None:
            return health
        time.sleep(0.25)
    return None


def _stop_child(process: Any) -> None:
    if process.poll() is not None:
        return
    try:
        process.send_signal(signal.SIGTERM)
    except (ProcessLookupError, AttributeError):
        return
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def _positive_timeout(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be a number of seconds") from error
    if not 1 <= value <= 120:
        raise argparse.ArgumentTypeError("timeout must be between 1 and 120 seconds")
    return value


def _port_is_in_use(host: str, port: int) -> bool:
    import socket

    target = "127.0.0.1" if host in {"localhost", ""} else host
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex((target, port)) == 0


def _pick_free_port(host: str, preferred_port: int) -> int:
    if not _port_is_in_use(host, preferred_port):
        return preferred_port
    for candidate in range(preferred_port + 1, preferred_port + 25):
        if not _port_is_in_use(host, candidate):
            return candidate
    return preferred_port


def _run_dashboard(
    settings: Settings,
    *,
    no_browser: bool,
    timeout: float,
    daemon: bool = False,
) -> int:
    existing = probe_health(settings)
    if existing is None and _find_running_pid() is not None:
        # Smart recovery: a supervised runtime that is "running" but not
        # answering health is stale (e.g. code replaced under a live process).
        # Restart it through its supervisor instead of starting a second
        # backend on another port. With no known XGPT process there is nothing
        # to recover here; the normal startup path below handles that case.
        service = runtime_state.detect_service()
        if service.state == "running":
            print(
                f"XGPT service {service.name} is running but the API is not healthy; "
                "restarting it through its supervisor…",
                flush=True,
            )
            if runtime_state.service_action("restart"):
                for _ in range(12):
                    existing = probe_health(settings)
                    if existing is not None:
                        break
                    time.sleep(0.25)
    if existing is not None:
        state = existing.get("status", "unknown")
        if state != "ok":
            print(f"XGPT is already running but reports status {state}.", file=sys.stderr)
            return 1
        print("XGPT is already running; opening its dashboard.")
        _show_dashboard(settings, no_browser=no_browser)
        return 0

    existing_pid = _find_running_pid()
    if existing_pid is not None:
        print(f"Stale runtime detected (PID {existing_pid}); cleaning up…")
        _stop_runtime()

    # One canonical port. Never silently start a second backend on 41814+.
    if _pick_free_port(settings.host, settings.port) != settings.port:
        print(
            f"Port {settings.port} is still occupied. Refusing to start a second "
            "XGPT runtime on a different port.",
            file=sys.stderr,
        )
        return 1

    # An explicit start clears the "stopped on purpose" boot marker. Otherwise a
    # user who stopped XGPT earlier, then started it manually, would find it
    # silently skipped on the next reboot. This touches only the marker file;
    # it must not ask `sv` for status before Popen() is mocked in unit tests.
    runtime_state.clear_down_marker()

    if not FRONTEND_INDEX.is_file():
        installer = CORE.parent / "Installer.py"
        if shutil.which("npm") is not None and installer.is_file():
            print("The dashboard build is missing; building frontend…", flush=True)
            try:
                subprocess.run(
                    [sys.executable, str(installer), "--install", "--yes"],
                    cwd=CORE.parent,
                    check=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                print(
                    f"Could not build the dashboard ({error.__class__.__name__}). "
                    f"Run `python3 {installer} --install --yes` manually, then try again.",
                    file=sys.stderr,
                )
                return 2
            print("Dashboard build completed.", flush=True)
        else:
            print(
                "WARNING: Frontend dist/ is missing and npm is not installed. "
                "API will start; install nodejs (`pkg install nodejs`) and run `Xgpt repair` "
                "to build the web UI.",
                file=sys.stderr,
            )

    # Children inherit this marker so /api/v1/health advertises the exact
    # commit they loaded; the CLI can then detect a stale runtime reliably.
    os.environ["XGPT_BUILD_COMMIT"] = _build_commit()
    command = [sys.executable, "-m", "xgpt_os", "serve"]
    try:
        if daemon:
            log_stream = open(LOG_FILE, "ab", buffering=0)
            process = subprocess.Popen(
                command,
                cwd=CORE,
                stdout=log_stream,
                stderr=log_stream,
                start_new_session=True,
            )
            log_stream.close()
        else:
            # Keep exact Popen(command, cwd=CORE) signature compatibility for foreground mode
            process = subprocess.Popen(command, cwd=CORE)
    except OSError as error:
        print(f"Could not start the XGPT runtime ({error.__class__.__name__}).", file=sys.stderr)
        return 1

    pid = getattr(process, "pid", None)
    if isinstance(pid, int):
        _write_pid(pid)

    if _is_termux():
        if _termux_wake_lock(True):
            print("Termux wake-lock acquired (prevents Android Doze sleep).")

    print("Starting the local XGPT runtime…", flush=True)
    try:
        health = _wait_for_health(settings, process, timeout)
        if health is None:
            exit_code = process.poll()
            if exit_code is None:
                print(f"XGPT did not become healthy within {timeout:g} seconds.", file=sys.stderr)
                _stop_child(process)
            else:
                print(f"XGPT exited during startup (code {exit_code}).", file=sys.stderr)
            _termux_wake_lock(False)
            return 1
        if health.get("status") != "ok":
            print(
                f"XGPT started but reports status {health.get('status', 'unknown')}.",
                file=sys.stderr,
            )
            _stop_child(process)
            _termux_wake_lock(False)
            return 1

        if daemon:
            print(f"XGPT is running in background (PID {pid}). Stop anytime with: Xgpt stop")
            _NotificationWatchdog_notify(settings.port, pid)
            _show_dashboard(settings, no_browser=no_browser)
            return 0

        print("XGPT is ready. Press Ctrl+C here to stop it.")
        _show_dashboard(settings, no_browser=no_browser)
        return_code = process.wait()
        if return_code:
            print(f"XGPT stopped with exit code {return_code}.", file=sys.stderr)
        return return_code
    except KeyboardInterrupt:
        _stop_child(process)
        print("\nXGPT stopped.")
        return 0
    finally:
        if not daemon:
            _termux_wake_lock(False)
            _clear_pid()


def _format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    total = max(0, int(seconds))
    days, rem = divmod(total, 86_400)
    hours, rem = divmod(rem, 3_600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _cmd_runtime(settings: Settings, action: str, *, apply: bool = False) -> int:
    """Inventory XGPT runtime processes and remove only verified extras.

    Detection is evidence-first: a PID is canonical only when the healthy API,
    the supervisor or the PID file agrees on it. Every candidate is checked
    with ``is_xgpt_process`` (identity + runtime token, shells/text tools
    rejected) before any signal is sent. No foreign or unrelated process is
    ever touched, and the default is a read-only dry run.
    """
    from xgpt_os.update_engine import redact

    health = probe_health(settings, timeout=2.0, attempts=1)
    health_pid = health.get("pid") if health else None
    service = runtime_state.detect_service()
    pid_file_pid = runtime_state.read_pid_file(PID_FILE)
    canonical = (
        health_pid
        if health_pid
        else (service.pid if service.managed and service.pid else pid_file_pid)
    )
    candidates = runtime_state.scan_xgpt_pids()
    extras = [pid for pid in candidates if pid != canonical]
    port_open = runtime_state.port_is_open(settings.host, settings.port)

    from xgpt_os.runtime_render import GREEN, RED, RuntimeInventoryRenderer

    renderer = RuntimeInventoryRenderer(sys.stdout)
    renderer.header()
    renderer.summary(
        {
            "Health": "LIVE" if health else "not responding",
            "Canonical": (
                f"PID {health_pid} · version {health.get('version', '?')} · "
                f"commit {str(health.get('commit', '?'))[:12]} · mode {health.get('mode', '?')}"
                if health
                else f"PID {canonical or 'unknown'} (from supervisor/PID file)"
            ),
            "Supervisor": f"{service.name} via {service.manager} — {service.state}",
            "Port": f"{settings.port}: {'open' if port_open else 'closed'}",
            "XGPT PIDs": f"{len(candidates)} ({', '.join(str(p) for p in candidates) or 'none'})",
        },
        {"Health": GREEN if health else RED},
    )
    renderer.table_header()
    for pid in candidates:
        role = "CANONICAL" if pid == canonical else "EXTRA"
        cmd = redact(runtime_state.read_cmdline(pid))[:180]
        try:
            state = runtime_state.process_state(pid) or "?"
        except OSError:
            state = "?"
        if runtime_state.is_process_stopped(pid):
            state += "/STOPPED"
        renderer.row(role, pid, state, cmd)
    if canonical is not None and canonical not in candidates:
        renderer.warning(f"canonical PID {canonical} no longer matches an XGPT process")

    if not extras:
        renderer.footer(canonical=1, extras=0, live=bool(health), action="Xgpt runtime")
        print("  No extra XGPT runtime detected.")
        return 0

    print(f"  Extra runtime(s): {', '.join(str(p) for p in extras)}")
    renderer.footer(canonical=1, extras=len(extras), live=bool(health), action="Xgpt runtime prune --apply")
    if action != "prune":
        print("  Read-only inventory. Run `Xgpt runtime prune --apply` to remove extras.")
        return 0
    if not apply:
        print("  Dry run: no process signalled. Add --apply to confirm removal.")
        return 0

    removed: list[int] = []
    for pid in extras:
        # Re-check identity at mutation time: a PID may have been recycled.
        if pid == canonical or not runtime_state.is_xgpt_process(pid):
            print(f"  SKIP PID {pid}: no longer a verified XGPT runtime")
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as exc:
            print(f"  SKIP PID {pid}: {exc}")
            continue
        for _ in range(20):
            if not runtime_state.process_alive(pid):
                break
            time.sleep(0.1)
        if runtime_state.process_alive(pid):
            if runtime_state.is_process_stopped(pid):
                # SIGTERM stays queued for a SIGSTOP'd process.
                os.kill(pid, signal.SIGKILL)
                time.sleep(0.2)
            elif runtime_state.is_xgpt_process(pid):
                os.kill(pid, signal.SIGKILL)
        if not runtime_state.process_alive(pid):
            removed.append(pid)
            print(f"  REMOVED PID {pid} (verified extra XGPT runtime)")
        else:
            print(f"  FAILED PID {pid}: still alive")
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    after = probe_health(settings, timeout=2.0, attempts=1)
    print(
        f"  After: health {'LIVE' if after else 'not responding'}, "
        f"XGPT PIDs {runtime_state.scan_xgpt_pids()}"
    )
    print(f"  Removed {len(removed)} extra runtime(s).")
    return 0


def _cmd_status(settings: Settings) -> int:
    health = probe_health(settings)
    pid = _find_running_pid()
    service = runtime_state.detect_service()
    service_label = f"{service.name} via {service.manager}"
    if service.manager == "none":
        service_label = "not installed"

    if health is None:
        if pid is not None:
            print(
                f"XGPT API: not responding (stale process PID {pid}) · "
                f"{dashboard_url(settings)}"
            )
            print(f"Service: {service_label} — {service.state}")
            return 1
        print(f"XGPT is not running at {dashboard_url(settings)}.")
        print(f"  Service:   {service_label} — {service.state}")
        if runtime_state.port_is_open(settings.host, settings.port):
            print(
                f"  Port {settings.port}: in use by a non-XGPT process "
                "(another app or a stale runtime)"
            )
        else:
            print(f"  Port {settings.port}: closed")
        stale = _stale_pid_artifact()
        if stale:
            print(f"  PID file:  {stale}")
        return 1

    state = health.get("status", "unknown")
    version = health.get("version", "unknown")
    uptime = health.get("uptime_seconds")
    if not isinstance(uptime, (int, float)):
        uptime = service.uptime_seconds
    mode = "service" if service.state == "running" and service.pid == pid else (
        "daemon" if runtime_state.read_pid_file(PID_FILE) == pid else "foreground"
    )
    pid_str = f" · PID {pid}" if pid else ""
    print(
        f"XGPT Runtime: {'RUNNING' if state == 'ok' else state.upper()} · "
        f"{mode} · up {_format_duration(uptime)}{pid_str}"
    )
    print(f"API: {state} · version {version} · {dashboard_url(settings)}")
    print(f"Service: {service_label} — {service.state}")
    print(f"Port {settings.port}: open (verified XGPT API)")
    runtime_info = runtime_state.detect_runtime(
        settings, health=health, pid_file=PID_FILE
    )
    for warning in runtime_info.warnings:
        print(f"Warning: {warning}")
    stale = _stale_pid_artifact()
    if stale:
        print(f"Warning: {stale}")
    if version != _version():
        print(
            f"Warning: running API version {version} differs from installed code {_version()}; "
            "restart with `Xgpt restart`."
        )
    running_commit = str(health.get("commit", "unknown"))
    installed_commit = _build_commit()
    if (
        running_commit not in {"unknown", ""}
        and installed_commit not in {"unknown", ""}
        and running_commit != installed_commit
    ):
        print(
            f"Warning: running commit {running_commit[:12]} differs from installed "
            f"{installed_commit[:12]}; restart with `Xgpt restart`."
        )
    return 0 if state == "ok" else 1


def _stale_pid_artifact() -> str | None:
    if not PID_FILE.exists():
        return None
    recorded = runtime_state.read_pid_file(PID_FILE)
    if recorded is None:
        return "unreadable PID record"
    if not runtime_state.process_alive(recorded):
        return f"stale record for PID {recorded} (process is gone)"
    if not runtime_state.is_xgpt_process(recorded):
        return f"stale record for PID {recorded} (process is not XGPT)"
    return None


def _python_in_venv() -> Path:
    if sys.platform == "win32":
        return CORE / ".venv" / "Scripts" / "python.exe"
    return CORE / ".venv" / "bin" / "python"


def _build_commit() -> str:
    """Read-only git HEAD marker attached to every runtime we start.

    Read the ref files directly: this never spawns a subprocess, so it cannot
    interfere with launcher unit tests or start-up on a constrained device.
    """

    git_dir = CORE.parent / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            return (git_dir / ref).read_text(encoding="utf-8").strip() or "unknown"
        return head or "unknown"
    except (OSError, UnicodeError):
        return "unknown"


def _provider_source() -> str:
    if os.getenv("XGPT_PROVIDERS_JSON", "").strip():
        return "explicit XGPT_PROVIDERS_JSON"
    from xgpt_os.providers.discovery import discover_providers

    if discover_providers(os.environ):
        return "environment auto-discovery"
    return "none (export UNOROUTER_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY / OPENAI_API_KEY)"


def _cmd_doctor() -> int:
    is_termux = _is_termux()
    print("=" * 60)
    print("XGPT Doctor — Runtime & Environment Diagnostic")
    print("=" * 60)
    print(f"Version:          {_version()}")
    print(f"Repository:       {CORE.parent}")
    print(f"Core/:            {'OK' if CORE.is_dir() else 'MISSING'} ({CORE})")
    print(f"Python:           {sys.version.splitlines()[0]} ({sys.executable})")
    print(f"Platform:         {sys.platform} ({platform.machine()})")
    print(f"Termux:           {'yes' if is_termux else 'no'}")
    print(f"Frontend build:   {'OK' if FRONTEND_INDEX.is_file() else 'MISSING'}")

    py = _python_in_venv()
    print(f"Venv Python:      {py} ({'exists' if py.exists() else 'MISSING'})")

    which_upper = shutil.which("Xgpt")
    which_lower = shutil.which("xgpt")
    print(f"Command Xgpt:     {which_upper or 'not on PATH'}")
    print(f"Command xgpt:     {which_lower or 'not on PATH'}")

    if py.exists():
        print("\nCritical imports:")
        for package, module in (
            ("python-dotenv", "dotenv"),
            ("fastapi", "fastapi"),
            ("httpx", "httpx"),
            ("uvicorn", "uvicorn"),
            ("pydantic", "pydantic"),
        ):
            res = subprocess.run(
                [str(py), "-c", f"import {module}"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            status = "OK" if res.returncode == 0 else "MISSING"
            print(f"  {package:<16} {status}")

    settings = _load_settings()
    pid = _find_running_pid()
    health = probe_health(settings)
    service = runtime_state.detect_service()
    if health is not None:
        runtime_state_label = (
            "RUNNING" if health.get("status") == "ok" else str(health.get("status", "unknown")).upper()
        )
        uptime = health.get("uptime_seconds")
    else:
        runtime_state_label = "STALE" if pid else "STOPPED"
        uptime = service.uptime_seconds
    if not isinstance(uptime, (int, float)):
        uptime = service.uptime_seconds
    if service.state == "running" and service.pid == pid:
        mode = "service"
    elif runtime_state.read_pid_file(PID_FILE) == pid and pid is not None:
        mode = "daemon"
    elif pid is not None:
        mode = "foreground"
    else:
        mode = "none"
    print(f"\nRuntime state:    {runtime_state_label} ({mode})")
    print(f"Runtime PID:      {pid if pid else 'not running'}")
    print(f"API Health:       {health.get('status', 'unknown') if health else 'stopped'}")
    print(f"API Uptime:       {_format_duration(uptime)}")
    print(
        f"Service:          {service.name} via {service.manager} — {service.state}"
        + (f" (PID {service.pid})" if service.pid else "")
    )
    print(
        f"Port {settings.port}:"
        + (
            " open"
            if health is not None
            or runtime_state.port_is_open(settings.host, settings.port)
            else " closed"
        )
    )
    stale = _stale_pid_artifact()
    if stale:
        print(f"PID file:         {stale}")
    print(f"Dashboard URL:    {dashboard_url(settings)}")
    print(f"Configured LLMs:  {len(settings.provider_configs)} provider(s)")
    print(f"Provider source:  {_provider_source()}")

    if is_termux:
        print("\nTermux capabilities:")
        for binary in (
            "termux-open-url",
            "termux-battery-status",
            "termux-wifi-connectioninfo",
            "termux-notification",
            "termux-toast",
            "termux-vibrate",
            "termux-tts-speak",
            "termux-clipboard-set",
            "termux-wake-lock",
            "termux-job-scheduler",
            "rish",
        ):
            present = shutil.which(binary) is not None
            state = "OK" if present else "missing (pkg install termux-api)"
            print(f"  {binary:<26} {state}")

        from xgpt_os.device.shizuku import ShizukuRishAdapter

        shizuku = ShizukuRishAdapter()
        shizuku_state = shizuku.probe()
        shizuku_uid = (shizuku_state.detail or {}).get("uid") if shizuku_state.detail else None
        shizuku_detail = f" ({shizuku_uid})" if shizuku_uid else ""
        print(f"\nShizuku rish bridge:  {shizuku_state.state}{shizuku_detail}")
        if not shizuku_state.successful and shizuku_state.failure_reason:
            print(f"  reason: {shizuku_state.failure_reason}")

    print("=" * 60)
    return 0


def _cmd_verify() -> int:
    """Print cryptographic build proof & run an in-process FastAPI smoke check."""
    import hashlib

    repo_root = CORE.parent
    git_rev = "unknown"
    git_branch = "unknown"
    if (repo_root / ".git").is_dir():
        r_rev = subprocess.run(
            ["git", "rev-parse", "--short=10", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        r_br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if r_rev.returncode == 0:
            git_rev = r_rev.stdout.strip()
        if r_br.returncode == 0:
            git_branch = r_br.stdout.strip()

    key_files = [
        repo_root / "Installer.py",
        CORE / "xgpt_os" / "launcher.py",
        CORE / "xgpt_os" / "device" / "termux.py",
        CORE / "xgpt_os" / "device" / "actions.py",
    ]
    digest = hashlib.sha256()
    for path in key_files:
        if path.is_file():
            digest.update(path.read_bytes())
    fingerprint = digest.hexdigest()[:16]

    launcher_bin = shutil.which("Xgpt")
    self_heal_enabled = False
    if launcher_bin:
        try:
            self_heal_enabled = "resolve_repo_root" in Path(launcher_bin).read_text(
                encoding="utf-8"
            )
        except OSError:
            self_heal_enabled = False

    # In-process ASGI app instantiation & database health check
    import tempfile

    from xgpt_os.app import create_app
    from xgpt_os.config import Settings
    from xgpt_os.device.registry import CapabilityRegistry

    smoke_ok = False
    cap_count = 0
    action_count = 0
    with tempfile.TemporaryDirectory(prefix="xgpt-verify-") as tmp:
        test_settings = Settings(
            environment="test",
            data_dir=Path(tmp) / "state",
            enable_termux_actions=True,
        )
        test_app = create_app(test_settings, pairing_code="verify-pairing-code-01")
        db_ok = test_app.state.database.health()
        reg: CapabilityRegistry = test_app.state.capability_registry
        cap_count = len(reg.list())
        action_count = len(test_app.state.execution_gateway.actions)
        smoke_ok = db_ok and cap_count >= 12 and action_count >= 8

    heal_status = (
        f"ACTIVE ({(launcher_bin or '')[-26:]})"
        if self_heal_enabled
        else "PENDING (run Xgpt repair)"
    )
    pwa_status = "BUILT" if FRONTEND_INDEX.is_file() else "MISSING"
    smoke_status = "PASSED (100%)" if smoke_ok else "FAILED"

    print("┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓")
    print("┃           XGPT OS — CRYPTOGRAPHIC & RUNTIME PROOF          ┃")
    print("┣━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┫")
    print(f"┃  Engine Version     : {_version():<37}┃")
    print(f"┃  Git Branch         : {git_branch:<37}┃")
    print(f"┃  Git Commit         : {git_rev:<37}┃")
    print(f"┃  Code Fingerprint   : {fingerprint:<37}┃")
    print(f"┃  Python Runtime     : {sys.version.split()[0]:<37}┃")
    print(f"┃  Self-Heal Launcher : {heal_status:<37}┃")
    print(f"┃  PWA Dist Bundle    : {pwa_status:<37}┃")
    print(f"┃  Registered Probes  : {str(cap_count) + ' capabilities':<37}┃")
    print(f"┃  Termux Actions     : {str(action_count) + ' policy-gated actions':<37}┃")
    print(f"┃  Core Smoke Test    : {smoke_status:<37}┃")
    print("┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛")
    return 0 if smoke_ok else 1


def _cmd_repair() -> int:
    """Self-heal XGPT installation, rebuild broken .venv, and rewrite launchers."""
    installer = CORE.parent / "Installer.py"
    if not installer.is_file():
        print(f"Installer.py not found at {installer}", file=sys.stderr)
        return 1
    sys_py = shutil.which("python3") or sys.executable
    cmd = [sys_py, str(installer), "--repair", "--add-to-path"]
    print("Running XGPT self-repair…")
    res = subprocess.run(cmd, cwd=CORE.parent, check=False)
    return res.returncode


def _cmd_stop() -> int:
    if _stop_runtime():
        print("XGPT stopped.")
        return 0
    print("Could not stop XGPT runtime.", file=sys.stderr)
    return 1


def _cmd_logs(lines: int = 50) -> int:
    if not LOG_FILE.is_file():
        print("No background log file found yet (run `Xgpt --daemon` for background logging).")
        return 0
    try:
        with open(LOG_FILE, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = 1024
            data = b""
            while size > 0 and data.count(b"\n") < lines:
                read_size = min(block, size)
                fh.seek(size - read_size)
                data = fh.read(read_size) + data
                size -= read_size
            text = data.decode("utf-8", errors="replace")
            for line in text.splitlines()[-lines:]:
                print(line)
    except OSError as exc:
        print(f"Could not read logs: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_restart(settings: Settings, *, no_browser: bool, timeout: float, daemon: bool) -> int:
    service = runtime_state.detect_service()
    if service.state == "running":
        # The supervisor owns the lifecycle: restart through it so it does not
        # race us by respawning the process we just killed. First retire a
        # diverged unsupervised owner if one holds the port — `sv restart`
        # alone cannot replace a process runit does not supervise, and the
        # supervised child would only refuse to bind and loop.
        diverged = runtime_state.stop_diverged_runtime_owner(
            settings.host, settings.port
        )
        if diverged:
            print(
                f"Stopped diverged runtime PID {diverged} outside {service.manager}; "
                "the supervised service takes over on restart.",
                flush=True,
            )
        print(f"Restarting {service.name} through {service.manager}…", flush=True)
        if not runtime_state.service_action("restart"):
            print(
                f"Could not ask {service.manager} to restart {service.name}.",
                file=sys.stderr,
            )
            return 1
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            health = probe_health(settings)
            if health is not None and health.get("status") == "ok":
                print("XGPT is healthy again.", flush=True)
                _show_dashboard(settings, no_browser=no_browser)
                return 0
            time.sleep(0.4)
        print(f"XGPT did not become healthy within {timeout:g} seconds.", file=sys.stderr)
        return 1
    _stop_runtime()
    return _run_dashboard(settings, no_browser=no_browser, timeout=timeout, daemon=daemon)


# ---------------------------------------------------------------------------
# Termux native integration subcommands (`Xgpt termux ...`)
# ---------------------------------------------------------------------------


def _install_termux_shortcuts() -> int:
    """Create 1-tap Termux:Widget home-screen shortcuts in ~/.shortcuts/."""
    shortcuts_dir = Path.home() / ".shortcuts"
    icons_dir = shortcuts_dir / "icons"
    shortcuts_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    icons_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    quoted_bin = shlex.quote(xgpt_bin)

    scripts: dict[str, str] = {
        "XGPT-Dashboard.sh": (
            f"#!/bin/sh\n"
            f"# Launch XGPT OS in background & open Android browser\n"
            f"exec {quoted_bin} dashboard --daemon\n"
        ),
        "XGPT-Stop.sh": (
            f"#!/bin/sh\n"
            f"exec {quoted_bin} stop\n"
        ),
        "XGPT-Status.sh": (
            f"#!/bin/sh\n"
            f"{quoted_bin} status\n"
            f"printf '\\nPress Enter to close…'\n"
            f"read -r _\n"
        ),
        "XGPT-Update.sh": (
            f"#!/bin/sh\n"
            f"{quoted_bin} update\n"
            f"printf '\\nPress Enter to close…'\n"
            f"read -r _\n"
        ),
    }

    for filename, content in scripts.items():
        path = shortcuts_dir / filename
        path.write_text(content, encoding="utf-8")
        path.chmod(0o700)

    print(f"✓ Installed {len(scripts)} Termux:Widget shortcuts in {shortcuts_dir}:")
    for name in scripts:
        print(f"  - {name}")
    print("Add the Termux:Widget widget to your Android home screen for 1-tap control.")
    return 0


def _install_termux_boot() -> int:
    """Create a Termux:Boot auto-start script in ~/.termux/boot/.

    The script starts the runit service when termux-services is available, so a
    runtime killed by Android's low-memory killer comes back by itself. The
    unsupervised daemon is only a fallback for Termux installs without runit.
    """
    prefix = Path(os.getenv("PREFIX") or "/data/data/com.termux/files/usr")
    service_dir = prefix / "var" / "service" / "xgpt"
    if not service_dir.is_dir() and (prefix / "var" / "service").is_dir():
        # Install the runit definition first so supervision is the default path.
        _install_termux_service()
    boot_dir = Path.home() / ".termux" / "boot"
    boot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    boot_script = boot_dir / "start-xgpt.sh"
    content = (
        "#!/bin/sh\n"
        "# Auto-start XGPT OS local API on Android boot (Termux:Boot)\n"
        "command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock\n"
        "# Unattended boot must never commit or push unreviewed project work.\n"
        "XGPT_UPDATE_CHECK=0\n"
        "export XGPT_UPDATE_CHECK\n"
        "\n"
        'PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"\n'
        'export SVDIR="$PREFIX/var/service"\n'
        'export LOGDIR="$PREFIX/var/log"\n'
        "\n"
        'if [ -d "$SVDIR/xgpt" ] && command -v sv >/dev/null 2>&1; then\n'
        "    # Respect an explicit `Xgpt stop`: the down file survives reboots.\n"
        '    [ -f "$SVDIR/xgpt/down" ] && exit 0\n'
        "    # Supervision first: runit restarts the runtime if Android kills it.\n"
        "    sv status xgpt >/dev/null 2>&1 || {\n"
        '        "$PREFIX/bin/service-daemon" start >/dev/null 2>&1 || true\n'
        "        sleep 2\n"
        "    }\n"
        "    sv up xgpt >/dev/null 2>&1\n"
        "    exit 0\n"
        "fi\n"
        "\n"
        f"exec {shlex.quote(xgpt_bin)} dashboard --daemon --no-browser\n"
    )
    boot_script.write_text(content, encoding="utf-8")
    boot_script.chmod(0o700)
    print(f"✓ Installed Termux:Boot startup script at {boot_script}")
    return 0


def _install_termux_service() -> int:
    """Install a runit daemon definition under $PREFIX/var/service/xgpt (termux-services)."""
    prefix = os.getenv("PREFIX", "/data/data/com.termux/files/usr")
    service_root = Path(prefix) / "var" / "service"
    if not service_root.is_dir():
        service_root = Path.home() / ".config" / "xgpt" / "runit-service"
    svc_dir = service_root / "xgpt"
    log_dir = svc_dir / "log"
    svc_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
    log_dir.mkdir(parents=True, exist_ok=True, mode=0o755)

    xgpt_bin = shutil.which("Xgpt") or str(Path(prefix) / "bin" / "Xgpt")
    run_script = svc_dir / "run"
    shebang = (
        "#!/data/data/com.termux/files/usr/bin/sh\n"
        if Path("/data/data/com.termux/files/usr/bin/sh").exists()
        else "#!/bin/sh\n"
    )
    run_script.write_text(
        shebang
        + "exec 2>&1\n"
        + f"exec {shlex.quote(xgpt_bin)} serve\n",
        encoding="utf-8",
    )
    run_script.chmod(0o755)

    log_run = log_dir / "run"
    svlogd = shutil.which("svlogger") or shutil.which("svlogd")
    if svlogd:
        log_run.write_text(
            f"#!/bin/sh\nexec {shlex.quote(svlogd)} .\n",
            encoding="utf-8",
        )
        log_run.chmod(0o755)

    # The watchdog is supervised by runit as its own service: it revives an
    # XGPT that is down without the owner's on-disk `down` marker (an
    # interrupted `sv restart` or a stray `sv down` leaves exactly that, and a
    # dead runtime cannot alarm about itself). An intentional stop always
    # carries the marker and is respected. See Core/scripts/xgpt-watchdog.sh
    # for the full contract.
    watchdog_dir = service_root / "xgpt-watchdog"
    watchdog_log = watchdog_dir / "log"
    watchdog_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
    watchdog_log.mkdir(parents=True, exist_ok=True, mode=0o755)
    watchdog_src = CORE / "scripts" / "xgpt-watchdog.sh"
    if watchdog_src.is_file():
        watchdog_script = watchdog_dir / "watchdog.sh"
        watchdog_script.write_text(
            watchdog_src.read_text(encoding="utf-8"), encoding="utf-8"
        )
        watchdog_script.chmod(0o755)
        revive_marker = (
            Path.home() / ".local" / "share" / "xgpt-os" / "watchdog-revive.json"
        )
        sh_bin = shutil.which("sh") or "/bin/sh"
        watchdog_dir_run = watchdog_dir / "run"
        watchdog_dir_run.write_text(
            shebang
            + "exec 2>&1\n"
            + f"XGPT_SERVICE_DIR={shlex.quote(str(svc_dir))}\n"
            + f"XGPT_SV={shlex.quote(shutil.which('sv') or str(Path(prefix) / 'bin' / 'sv'))}\n"
            + f"XGPT_REVIVE_MARKER={shlex.quote(str(revive_marker))}\n"
            + "XGPT_INTERVAL=30\n"
            + "export XGPT_SERVICE_DIR XGPT_SV XGPT_REVIVE_MARKER XGPT_INTERVAL\n"
            + f"exec {shlex.quote(sh_bin)} {shlex.quote(str(watchdog_script))}\n",
            encoding="utf-8",
        )
        watchdog_dir_run.chmod(0o755)
        if svlogd:
            watchdog_log_run = watchdog_log / "run"
            watchdog_log_run.write_text(
                f"#!/bin/sh\nexec {shlex.quote(svlogd)} .\n",
                encoding="utf-8",
            )
            watchdog_log_run.chmod(0o755)
        print(f"✓ Installed XGPT watchdog at {watchdog_dir}")
    else:
        print(
            f"⚠ Watchdog script missing at {watchdog_src}; "
            "a stray stop would stay down unnoticed."
        )

    print(f"✓ Installed Termux runit service at {svc_dir}")
    if shutil.which("sv-enable"):
        print("  Enable auto-supervision anytime with: sv-enable xgpt && sv up xgpt")
    else:
        print("  Tip: install `pkg install termux-services` in Termux to use `sv up xgpt`.")
    return 0


def _install_termux_extra_keys() -> int:
    """Configure professional Termux touch keyboard extra-keys in ~/.termux/termux.properties."""
    termux_dir = Path.home() / ".termux"
    termux_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    props = termux_dir / "termux.properties"
    existing = props.read_text(encoding="utf-8") if props.is_file() else ""
    marker = "# >>> XGPT Termux Extra Keys >>>"
    if marker not in existing:
        block = (
            f"\n{marker}\n"
            "extra-keys = [ \\\n"
            "  ['ESC','/','-','HOME','UP','END','PGUP'], \\\n"
            "  ['TAB','CTRL','ALT','LEFT','DOWN','RIGHT','PGDN'] \\\n"
            "]\n"
            "# <<< XGPT Termux Extra Keys <<<\n"
        )
        props.write_text(existing.rstrip() + "\n" + block, encoding="utf-8")
    reload_bin = shutil.which("termux-reload-settings")
    if reload_bin:
        subprocess.run([reload_bin], check=False, capture_output=True, timeout=4)
    print(f"✓ Configured Termux developer extra-keys in {props}")
    return 0


def _install_shell_aliases() -> int:
    """Add convenient shell aliases (`xg`, `xgs`, `xgv`, `xgr`) to ~/.bashrc & ~/.zshrc."""
    xgpt_bin = shutil.which("Xgpt") or str(
        (Path(os.getenv("PREFIX", "")) / "bin" / "Xgpt")
        if os.getenv("PREFIX")
        else (Path.home() / ".local" / "bin" / "Xgpt")
    )
    marker_start = "# >>> XGPT smart shell aliases >>>"
    marker_end = "# <<< XGPT smart shell aliases <<<"
    q_bin = shlex.quote(xgpt_bin)
    block = (
        f"{marker_start}\n"
        f"alias xgpt={q_bin}\n"
        f"alias xg='{xgpt_bin} --daemon'\n"
        f"alias xgs='{xgpt_bin} status'\n"
        f"alias xgv='{xgpt_bin} verify'\n"
        f"alias xgr='{xgpt_bin} repair'\n"
        f"{marker_end}\n"
    )
    updated: list[str] = []
    for rc_name in (".bashrc", ".zshrc"):
        rc = Path.home() / rc_name
        content = rc.read_text(encoding="utf-8") if rc.is_file() else ""
        if marker_start in content:
            continue
        merged = (content.rstrip() + "\n\n" + block) if content.strip() else block
        rc.write_text(merged, encoding="utf-8")
        updated.append(str(rc))
    if updated:
        targets = ", ".join(updated)
        print(f"✓ Installed smart shell shortcuts (`xg`, `xgs`, `xgv`, `xgr`) in {targets}")
    else:
        print("✓ Smart shell shortcuts already configured.")
    return 0


def _NotificationWatchdog_notify(port: int, pid: int | None) -> bool:
    """Post a persistent Android status notification with quick-info when running on Termux."""
    if not _is_termux():
        return False
    notif_bin = shutil.which("termux-notification")
    if not notif_bin:
        return False
    url = f"http://127.0.0.1:{port}/"
    xgpt_bin = shutil.which("Xgpt") or shutil.which("xgpt") or "Xgpt"
    # `Xgpt open` mints a fresh handoff token at tap time, so the notification
    # always opens an already-signed-in dashboard (no stale/expired code).
    open_cmd = f"{shlex.quote(xgpt_bin)} open"
    stop_cmd = f"{shlex.quote(xgpt_bin)} stop"
    args = [
        notif_bin,
        "--id",
        "xgpt-daemon",
        "--title",
        f"XGPT OS فعال است (پورت {port})",
        "--content",
        f"نشانی داشبورد: {url}" + (f" · PID {pid}" if pid else ""),
        "--ongoing",
        "--button1",
        "باز کردن داشبورد",
        "--button1-action",
        open_cmd,
        "--button2",
        "توقف سرویس",
        "--button2-action",
        stop_cmd,
    ]
    try:
        res = subprocess.run(args, check=False, capture_output=True, timeout=5)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _NotificationWatchdog_clear() -> None:
    if not _is_termux():
        return
    rm_bin = shutil.which("termux-notification-remove")
    if rm_bin:
        try:
            subprocess.run([rm_bin, "xgpt-daemon"], check=False, capture_output=True, timeout=4)
        except (OSError, subprocess.SubprocessError):
            pass


def _cmd_termux(action: str, message: str | None) -> int:
    from xgpt_os.device.termux import TermuxAPIAdapter, TermuxRuntimeAdapter

    adapter = TermuxAPIAdapter()
    runtime = TermuxRuntimeAdapter()

    if action == "info":
        rt = runtime.detect()
        storage = adapter.probe_storage_info()
        battery = adapter.probe_battery()
        wifi = adapter.probe_wifi()
        print(
            json.dumps(
                {
                    "runtime": {"state": rt.state, "detail": rt.detail},
                    "storage": {"state": storage.state, "detail": storage.detail},
                    "battery": {
                        "state": battery.state,
                        "detail": battery.detail,
                        "reason": battery.failure_reason,
                    },
                    "wifi": {
                        "state": wifi.state,
                        "detail": wifi.detail,
                        "reason": wifi.failure_reason,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if action == "battery":
        res = adapter.probe_battery()
        if not res.successful:
            print(f"Battery unavailable: {res.failure_reason}", file=sys.stderr)
            return 1
        print(json.dumps(res.detail, ensure_ascii=False, indent=2))
        return 0

    if action == "wifi":
        res = adapter.probe_wifi()
        if not res.successful:
            print(f"Wi-Fi unavailable: {res.failure_reason}", file=sys.stderr)
            return 1
        print(json.dumps(res.detail, ensure_ascii=False, indent=2))
        return 0

    if action == "toast":
        text = (message or "XGPT OS آماده است").strip()
        try:
            out = adapter.show_toast(message=text)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Toast failed: {exc}", file=sys.stderr)
            return 1

    if action == "notify":
        text = (message or "سرویس محلی XGPT OS فعال است").strip()
        try:
            out = adapter.send_notification(title="XGPT OS", content=text)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Notification failed: {exc}", file=sys.stderr)
            return 1

    if action == "vibrate":
        try:
            out = adapter.vibrate(duration_ms=250)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"Vibrate failed: {exc}", file=sys.stderr)
            return 1

    if action == "tts":
        text = (message or "سلام، دستیار ایکس جی پی تی آماده به کار است").strip()
        lang = "fa" if re.search(r"[\u0600-\u06ff]", text) else "en"
        try:
            out = adapter.speak_tts(text=text, language=lang)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        except RuntimeError as exc:
            print(f"TTS failed: {exc}", file=sys.stderr)
            return 1

    if action == "wakelock-on":
        if _termux_wake_lock(True):
            print("✓ Termux wake-lock enabled.")
            return 0
        print("termux-wake-lock is not available in this environment.", file=sys.stderr)
        return 1

    if action == "wakelock-off":
        if _termux_wake_lock(False):
            print("✓ Termux wake-lock released.")
            return 0
        print("termux-wake-unlock is not available in this environment.", file=sys.stderr)
        return 1

    if action == "shizuku":
        from xgpt_os.device.shizuku import ShizukuRishAdapter

        shizuku = ShizukuRishAdapter()
        result = shizuku.probe()
        print(
            json.dumps(
                {
                    "state": result.state,
                    "permission_state": result.permission_state,
                    "successful": result.successful,
                    "reason": result.failure_reason,
                    "rish": shizuku.rish_path(),
                    "detail": result.detail,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if result.successful else 1

    if action == "optimize":
        from xgpt_os.device.shizuku import ShizukuRishAdapter

        shizuku = ShizukuRishAdapter()
        result = shizuku.probe_doze_whitelist()
        print(
            json.dumps(
                {
                    "state": result.state,
                    "permission_state": result.permission_state,
                    "successful": result.successful,
                    "reason": result.failure_reason,
                    "detail": result.detail,
                    "mutation_executed": False,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        print(
            "تغییر فهرست Doze فقط از داشبورد XGPT و با تأیید یک‌بارمصرف انجام می‌شود؛ "
            "این فرمان هیچ تنظیمی را تغییر نداد."
        )
        return 0 if result.successful else 1

    if action == "shortcuts":
        return _install_termux_shortcuts()

    if action == "boot":
        return _install_termux_boot()

    if action == "service":
        return _install_termux_service()

    if action == "keys":
        return _install_termux_extra_keys()

    if action == "aliases":
        return _install_shell_aliases()

    if action == "opencode":
        script = CORE / "scripts" / "install-opencode-termux.sh"
        bash_bin = shutil.which("bash") or "/bin/sh"
        if not script.is_file():
            print(f"OpenCode installer script missing at {script}", file=sys.stderr)
            return 1
        res = subprocess.run([bash_bin, str(script)], check=False)
        return res.returncode

    if action == "setup-all":
        _install_termux_shortcuts()
        _install_termux_boot()
        _install_termux_service()
        _install_termux_extra_keys()
        _install_shell_aliases()
        return 0

    print(f"Unknown termux action: {action}", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# Provider preset setup (`Xgpt provider ...`)
# ---------------------------------------------------------------------------

_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "ollama": {
        "id": "local-ollama",
        "name": "Local Ollama (Termux / Loopback)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:3b",
        "api_key_env": "",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 10,
    },
    "unorouter": {
        "id": "unorouter-auto",
        "name": "Unorouter Free",
        "base_url": "https://api.unorouter.com/v1",
        "model": "nemotron-3.5-lightning-30b-a3b:free",
        "api_key_env": "UNOROUTER_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "unknown",
        "priority": 32,
    },
    "openrouter": {
        "id": "openrouter-auto",
        "name": "OpenRouter (Free Tier)",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.1-8b-instruct:free",
        "api_key_env": "OPENROUTER_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 30,
    },
    "groq": {
        "id": "groq-fast",
        "name": "Groq Cloud",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "api_key_env": "GROQ_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "free",
        "priority": 25,
    },
    # Reachable from networks where OpenAI/Groq/OpenRouter answer 403 by
    # country policy. Measured on-device: api.deepseek.com answers in <1s.
    "deepseek": {
        "id": "deepseek-auto",
        "name": "DeepSeek (OpenAI-compatible)",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
        "tasks": ["chat", "analysis", "code"],
        "cost_class": "unknown",
        "priority": 20,
    },
}


def _cmd_provider(preset: str | None, model_override: str | None) -> int:
    settings = _load_settings()
    if preset == "detect":
        from xgpt_os.providers.discovery import discovery_report

        print("XGPT OS — environment credential detection (values are never shown)")
        active = {row["env_var"] for row in discovery_report() if row["present"]}
        for row in discovery_report():
            state = "SET" if row["present"] else "not set"
            detail = (
                f" -> {row['provider_id']} ({row['model']})" if row["provider_id"] else ""
            )
            print(f"  {row['env_var']:<52} {state}{detail}")
        if os.getenv("XGPT_PROVIDERS_JSON", "").strip():
            print("\nNOTE: explicit XGPT_PROVIDERS_JSON is set and takes precedence.")
        if not active:
            print(
                "\nNo credential variable found. Export one in the Termux shell, e.g.:\n"
                "  export UNOROUTER_API_KEY='...'  # or GROQ_API_KEY / OPENROUTER_API_KEY"
            )
        print(f"\nActive providers: {len(settings.provider_configs)} (restart XGPT after changes).")
        return 0

    if not preset or preset == "list":
        from xgpt_os.providers.credentials import load_into_environ

        # Keys saved from the dashboard live in a 0600 file, not in the shell
        # environment. Without this the CLI reported "missing $KEY" for
        # providers that the running service was already using successfully.
        stored = (
            load_into_environ(settings.data_dir, settings.provider_configs)
            if getattr(settings, "data_dir", None) is not None
            else 0
        )
        print("Configured providers (environment + private credential store):")
        if not settings.provider_configs:
            print("  (none configured yet)")
        for cfg in settings.provider_configs:
            key_state = (
                "no key needed"
                if not cfg.api_key_env
                else (
                    "key set"
                    if cfg.api_key
                    else (
                        "no key needed (optional key unset)"
                        if cfg.key_optional
                        else f"missing ${cfg.api_key_env}"
                    )
                )
            )
            print(f"  - {cfg.id}: {cfg.name} · model={cfg.model} ({key_state})")
        if stored:
            print(
                f"  ({stored} key(s) loaded from the private credential store; "
                "values are never shown)"
            )
        print("\nAvailable quick presets (`Xgpt provider <preset> [--model NAME]`):")
        for name, item in _PROVIDER_PRESETS.items():
            env_hint = f" (uses ${item['api_key_env']})" if item["api_key_env"] else " (local)"
            print(f"  - {name:<12} {item['name']} [{item['model']}]{env_hint}")
        return 0

    template = _PROVIDER_PRESETS.get(preset.lower())
    if template is None:
        print(
            f"Unknown preset '{preset}'. Choose from: {', '.join(_PROVIDER_PRESETS)}",
            file=sys.stderr,
        )
        return 1

    entry = dict(template)
    if model_override:
        entry["model"] = model_override.strip()

    existing = [
        {
            "id": c.id,
            "name": c.name,
            "base_url": c.base_url,
            "model": c.model,
            "api_key_env": c.api_key_env,
            "tasks": list(c.tasks),
            "cost_class": c.cost_class,
            "priority": c.priority,
            "enabled": c.enabled,
        }
        for c in settings.provider_configs
        if c.id != entry["id"]
    ]
    existing.append(entry)

    env_path = CORE / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
    encoded = json.dumps(existing, ensure_ascii=False, separators=(",", ":"))
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith("XGPT_PROVIDERS_JSON="):
            new_lines.append(f"XGPT_PROVIDERS_JSON={encoded}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"XGPT_PROVIDERS_JSON={encoded}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    print(f"✓ Added/updated provider '{entry['id']}' ({entry['model']}) in {env_path}")
    if entry["api_key_env"]:
        print(
            f"  Remember to export your secret key before starting XGPT:\n"
            f"    export {entry['api_key_env']}='your-api-key'"
        )
    print("  Restart XGPT (`Xgpt restart`) for changes to take effect.")
    return 0


def _cmd_backup(destination_text: str | None, settings: Settings) -> int:
    """Create a verified SQLite backup of the canonical database."""

    destination = (
        Path(destination_text).expanduser()
        if destination_text
        else settings.data_dir
        / "backups"
        / f"xgpt-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.sqlite3"
    )
    try:
        import sqlite3

        from xgpt_os.database import Database

        result = Database(settings.database_path).backup_to(destination)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Backup failed: {error}", file=sys.stderr)
        return 1
    print(f"Verified backup: {result}")
    return 0


def _cmd_import_legacy(path_text: str | None, settings: Settings) -> int:
    """Import user data from an older SQLite file without touching the source."""

    if not path_text:
        print("Usage: Xgpt import-legacy <path-to-old-xgpt.sqlite3>", file=sys.stderr)
        return 1
    source = Path(path_text).expanduser()
    if not source.is_file():
        print(f"Legacy database not found: {source}", file=sys.stderr)
        return 1
    try:
        import sqlite3

        from xgpt_os.database import Database

        result = Database(settings.database_path).import_legacy_database(source)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Legacy import failed: {error}", file=sys.stderr)
        return 1
    summary = ", ".join(f"{name}={count}" for name, count in result.items() if count)
    print(f"Legacy import complete: {summary or 'nothing new'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="Xgpt",
        description="XGPT OS — Local-First AI Assistant & Termux Control CLI.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=(
            "dashboard",
            "open",
            "serve",
            "status",
            "runtime",
            "doctor",
            "verify",
            "repair",
            "pairing-code",
            "termux",
            "provider",
            "update",
            "autoupdate",
            "restart",
            "stop",
            "logs",
            "backup",
            "import-legacy",
        ),
        default="dashboard",
        help=(
            "dashboard (default), open, serve, status, runtime, doctor, verify, "
            "repair, pairing-code, termux, provider, update, autoupdate, restart, "
            "stop, logs, backup, import-legacy"
        ),
    )
    parser.add_argument(
        "subarg",
        nargs="?",
        default=None,
        help=(
            "optional sub-action for 'termux' (info, battery, wifi, toast, notify, "
            "vibrate, tts, wakelock-on, wakelock-off, shizuku, optimize, shortcuts, "
            "boot, service, keys, aliases, opencode, setup-all), 'provider' (list, "
            "detect, ollama, github, openrouter, groq), 'runtime' (inventory, prune), "
            "or 'autoupdate' (enable, disable, status)"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="with 'runtime prune': confirm removal of extra XGPT runtimes (default: dry run)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="print the local dashboard URL without opening a browser",
    )
    parser.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="run the XGPT runtime detached in the background (with Termux wake-lock)",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="copy pairing code to Termux clipboard (with pairing-code)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "with 'update': only report whether new commits are available; "
            "dashboard Git sync runs only with XGPT_UPDATE_CHECK=1"
        ),
    )
    parser.add_argument(
        "--branch",
        default=None,
        metavar="NAME",
        help=(
            "with 'update': track this remote branch instead of the current one "
            "(for example --branch main); never merges diverged history"
        ),
    )
    parser.add_argument(
        "--message",
        "-m",
        default=None,
        help="message text for 'Xgpt termux toast|notify|tts'",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="override model ID when configuring a provider preset",
    )
    parser.add_argument(
        "--startup-timeout",
        type=_positive_timeout,
        default=30,
        metavar="SECONDS",
        help="maximum time to wait for the local API (default: 30; maximum: 120)",
    )
    parser.add_argument(
        "--lines",
        type=int,
        default=50,
        metavar="N",
        help="number of log lines to show (with 'logs' command)",
    )
    parser.add_argument("--version", action="version", version=f"XGPT OS {_version()}")
    args = parser.parse_args(argv)

    # Only the default `Xgpt` dashboard command auto-syncs Git before opening
    # the app. Other commands (status, serve, update, ...) never touch the remote.
    if args.command == "dashboard":
        _auto_sync_before_dashboard()

    if args.command == "verify":
        return _cmd_verify()

    if args.command == "repair":
        return _cmd_repair()

    if args.command == "serve":
        serve_settings = _load_settings()
        existing = probe_health(serve_settings)
        if existing is not None:
            print(
                f"XGPT is already serving on port {serve_settings.port} "
                f"(PID {existing.get('pid', 'unknown')}); refusing to start a duplicate.",
                file=sys.stderr,
            )
            return 1
        # A stopped XGPT process keeps the port open but cannot answer health
        # checks. Clear only positively identified stopped XGPT processes before
        # deciding the port is owned by a foreign application.
        _recover_stopped_runtime(serve_settings)
        if runtime_state.port_is_open(serve_settings.host, serve_settings.port):
            print(
                f"Port {serve_settings.port} is occupied by a non-XGPT process.",
                file=sys.stderr,
            )
            return 1
        # Managed services (runit) start through this path directly, so stamp
        # the build commit here as well as in the daemon launch path.
        os.environ.setdefault("XGPT_BUILD_COMMIT", _build_commit())
        from xgpt_os.server import run_server

        run_server()
        return 0

    settings = _load_settings()

    if args.command == "open":
        if probe_health(settings) is None:
            print("XGPT is not running; starting it in the background…", flush=True)
            return _run_dashboard(
                settings,
                no_browser=False,
                timeout=args.startup_timeout,
                daemon=True,
            )
        _show_dashboard(settings, no_browser=False)
        return 0
    if args.command == "status":
        return _cmd_status(settings)
    if args.command == "runtime":
        return _cmd_runtime(settings, args.subarg or "inventory", apply=args.apply)
    if args.command == "doctor":
        return _cmd_doctor()
    if args.command == "pairing-code":
        return 0 if _print_pairing_code(settings, copy_clip=args.copy or _is_termux()) else 1
    if args.command == "termux":
        return _cmd_termux(args.subarg or "info", args.message)
    if args.command == "provider":
        return _cmd_provider(args.subarg, args.model)
    if args.command == "update":
        return _update_dashboard(check_only=args.check, live=True, branch=args.branch)
    if args.command == "autoupdate":
        return _cmd_autoupdate(args.subarg or "status")
    if args.command == "stop":
        return _cmd_stop()
    if args.command == "logs":
        return _cmd_logs(args.lines)
    if args.command == "restart":
        return _cmd_restart(
            settings,
            no_browser=args.no_browser,
            timeout=args.startup_timeout,
            daemon=args.daemon,
        )
    if args.command == "backup":
        return _cmd_backup(args.subarg, settings)
    if args.command == "import-legacy":
        return _cmd_import_legacy(args.subarg, settings)

    return _run_dashboard(
        settings,
        no_browser=args.no_browser,
        timeout=args.startup_timeout,
        daemon=args.daemon,
    )


if __name__ == "__main__":
    raise SystemExit(main())
