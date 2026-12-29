"""Precise local runtime detection for XGPT OS.

This module is the single source of truth for answering four operational
questions without guessing:

* Is an XGPT API process actually running (and is it *our* process, not a
  recycled PID)?
* Who owns the configured loopback port?
* Which supervisor launched it (runit / systemd / launchd / none)?
* Are the on-disk runtime artifacts (PID file) stale or contradictory?

It is deliberately dependency-free and safe to import from the API process,
the CLI launcher, and tests. Detection never trusts a PID file on its own: the
recorded PID must still be alive *and* have an XGPT command line.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from xgpt_os import __version__

SERVICE_NAME = "xgpt"
CORE = Path(__file__).resolve().parent.parent
PID_FILE = CORE / ".xgpt-runtime.pid"

_RUNIT_RUN = re.compile(
    r"^run:\s+(?P<name>[^:]+):\s+\(pid\s+(?P<pid>\d+)\)\s+(?P<uptime>[\d.]+)s",
    re.MULTILINE,
)
_RUNIT_DOWN = re.compile(r"^(?:down|fail):\s+(?P<name>[^:]+):", re.MULTILINE)
_RUNIT_SUPERVISE = re.compile(r"^supervise:\s+(?P<name>[^:]+):", re.MULTILINE)


@dataclass(slots=True)
class ServiceInfo:
    """State reported by the process supervisor, when one is installed."""

    manager: str = "none"  # runit | systemd | launchd | none
    name: str = SERVICE_NAME
    state: str = "unknown"  # running | stopped | failed | not-installed | unknown
    pid: int | None = None
    uptime_seconds: float | None = None
    detail: str | None = None

    @property
    def managed(self) -> bool:
        return self.manager != "none" and self.state not in {"not-installed", "unknown"}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RuntimeInfo:
    """A reconciled view of the local runtime."""

    state: str = "STOPPED"  # RUNNING | DEGRADED | STARTING | STALE | FOREIGN | STOPPED
    mode: str = "none"  # service | daemon | foreground | external | none
    backend: str = "unknown"  # embedded | termux | proot | local | unknown
    healthy: bool = False
    health_status: str | None = None
    version: str | None = None
    pid: int | None = None
    pid_source: str | None = None  # health | service | pid-file | proc-scan
    command: str | None = None
    uptime_seconds: float | None = None
    port: int = 0
    host: str = "127.0.0.1"
    port_open: bool = False
    service: ServiceInfo = field(default_factory=ServiceInfo)
    stale_artifacts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["service"] = self.service.as_dict()
        return payload


# ---------------------------------------------------------------------------
# Process inspection (Linux / Android / Termux)
# ---------------------------------------------------------------------------


def _proc(pid: int, name: str) -> Path:
    return Path("/proc") / str(pid) / name


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_cmdline(pid: int) -> str:
    try:
        raw = _proc(pid, "cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()


def process_state(pid: int) -> str | None:
    """Return the single-letter scheduler state from ``/proc/<pid>/stat``.

    ``None`` means the process is gone or /proc is unavailable. Field 2 (the
    command name) is parenthesized and may itself contain spaces or ')', so the
    state must be read after the *last* closing parenthesis rather than by
    splitting the whole record on whitespace.
    """

    if pid <= 0:
        return None
    try:
        record = _proc(pid, "stat").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    end = record.rfind(")")
    if end == -1:
        return None
    fields = record[end + 1 :].split()
    return fields[0] if fields else None


def is_process_stopped(pid: int) -> bool:
    """True when the process exists but is stopped by SIGSTOP/SIGTSTP.

    A stopped process keeps its listening socket, so the port looks occupied
    while the API cannot answer health checks. SIGTERM stays queued until
    SIGCONT, which makes naive cleanup time out — cleanup must use SIGKILL.
    """

    return process_state(pid) in {"T", "t"}


_RUNTIME_BINARIES = {"xgpt", "xgpt-os", "xgpt.py", "xgpt_os"}
_SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "mksh", "tcsh", "csh"}
_TEXT_TOOLS = {
    "grep",
    "egrep",
    "rg",
    "ag",
    "sed",
    "awk",
    "cat",
    "tail",
    "head",
    "less",
    "more",
    "vi",
    "vim",
    "nvim",
    "nano",
    "code",
    "ps",
    "pgrep",
    "pkill",
    "kill",
    "sv",
    "runsv",
    "systemctl",
    "journalctl",
    "logcat",
    "git",
    "npm",
    "node",
    "curl",
    "wget",
}


def _runtime_argv(command: str) -> list[str]:
    """Split a command line and skip an ``env VAR=value`` prefix."""

    tokens = command.split()
    if tokens and os.path.basename(tokens[0]) == "env":
        tokens = tokens[1:]
        while tokens and ("=" in tokens[0] or tokens[0].startswith("-")):
            tokens = tokens[1:]
    return tokens


# Launcher verbs that do one bounded job and exit. They run real XGPT code, but
# they are not the long-lived runtime, and classifying them as one is
# destructive: ``detect_runtime`` may hand such a PID to ``Xgpt stop`` (or to
# ``runtime prune --apply``), which then sends it SIGTERM. That is how an
# auto-update died with ``exit=143`` in the middle of its own activation stage —
# the restart it triggered picked the running updater as "the runtime".
# ``serve`` and ``dashboard`` are the only verbs that start a second runtime.
_LAUNCHER_ONESHOT_VERBS = frozenset(
    {
        "open",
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
    }
)


def _launcher_verb(argv: list[str]) -> str | None:
    """The launcher subcommand, or ``None`` when this process runs a server.

    ``Xgpt`` is a shell wrapper that ``exec``s ``python -m xgpt_os.launcher
    <verb>``, so the verb is the first token after the module. A flag there
    (``Xgpt --daemon``) means the default command, which is ``dashboard``.
    """

    for index, token in enumerate(argv):
        base = os.path.basename(token)
        if base in _RUNTIME_BINARIES or base.endswith("xgpt_os.launcher"):
            rest = argv[index + 1 :]
            if not rest or rest[0].startswith("-"):
                return None
            return rest[0]
    return None


def is_xgpt_process(pid: int) -> bool:
    """True only for a live process whose command line is an XGPT runtime.

    This is the guard that prevents a recycled PID from being treated as the
    runtime (and, more importantly, from being killed by ``Xgpt stop``). A
    shell or a text tool whose arguments merely mention ``xgpt_os``/``launcher``
    (for example ``zsh -c 'grep -n xgpt_os launcher.py'``) is not a runtime and
    must never be signalled.
    """

    if not process_alive(pid):
        return False
    command = read_cmdline(pid).lower()
    if not command:
        return False
    argv = _runtime_argv(command)
    if not argv:
        return False
    program = os.path.basename(argv[0])
    if program in _SHELLS or program in _TEXT_TOOLS:
        return False
    if not (program.startswith("python") or program in _RUNTIME_BINARIES):
        return False
    identifies_xgpt = "xgpt_os" in command or "xgpt-os" in command
    if not identifies_xgpt and re.search(r"(^|[/\s])xgpt(?:\.py)?(\s|$)", command):
        identifies_xgpt = True
    if _launcher_verb(argv) in _LAUNCHER_ONESHOT_VERBS:
        return False
    runs_runtime = any(token in command for token in ("serve", "launcher", "uvicorn", "xgpt_os.app"))
    return identifies_xgpt and runs_runtime


def scan_xgpt_pids(*, exclude: int | None = None) -> list[int]:
    """Return live XGPT runtime PIDs found in /proc, newest scan order."""

    proc = Path("/proc")
    if not proc.is_dir():
        return []
    skip = {os.getpid()} if exclude is None else {exclude}
    found: list[int] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in skip:
            continue
        if is_xgpt_process(pid):
            found.append(pid)
    return sorted(found)


def read_pid_file(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Port inspection
# ---------------------------------------------------------------------------


def port_is_open(host: str, port: int, *, timeout: float = 0.35) -> bool:
    if port <= 0:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Supervisor detection
# ---------------------------------------------------------------------------


def _run(command: list[str], *, timeout: float = 2.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _runit_service_dir(name: str) -> Path | None:
    override = os.getenv("XGPT_RUNIT_SERVICE_DIR")
    if override:
        # Tests and isolated installs must never inspect or mutate the live
        # device supervisor directory.
        candidate = Path(override) / name
        return candidate if candidate.is_dir() else None
    prefix = os.getenv("PREFIX") or "/data/data/com.termux/files/usr"
    candidates = [Path(prefix) / "var" / "service" / name, Path("/var/service") / name]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def detect_service(name: str = SERVICE_NAME) -> ServiceInfo:
    """Detect the active supervisor and its view of the XGPT service."""

    sv = shutil.which("sv")
    service_dir = _runit_service_dir(name)
    if sv and service_dir is not None:
        result = _run([sv, "status", name])
        output = ((result.stdout if result else "") + (result.stderr if result else "")).strip()
        info = ServiceInfo(manager="runit", name=name, detail=str(service_dir))
        run_match = _RUNIT_RUN.search(output)
        if run_match:
            info.state = "running"
            info.pid = int(run_match.group("pid"))
            try:
                info.uptime_seconds = float(run_match.group("uptime"))
            except ValueError:
                info.uptime_seconds = None
        elif _RUNIT_DOWN.search(output):
            info.state = "failed" if output.startswith("fail:") else "stopped"
        elif _RUNIT_SUPERVISE.search(output):
            info.state = "unknown"
        elif result is not None and result.returncode != 0 and "unsupervised" in output:
            info.state = "stopped"
        return info

    systemctl = shutil.which("systemctl")
    if systemctl:
        result = _run([systemctl, "--user", "is-active", name])
        state = (result.stdout or "").strip() if result else ""
        if state:
            info = ServiceInfo(
                manager="systemd",
                name=name,
                state="running" if state == "active" else "stopped",
            )
            show = _run([systemctl, "--user", "show", "-p", "MainPID", "--value", name])
            if show and show.stdout.strip().isdigit():
                info.pid = int(show.stdout.strip())
            return info

    launchctl = shutil.which("launchctl")
    if launchctl:
        result = _run([launchctl, "list"])
        output = result.stdout if result else ""
        if re.search(rf"\b{re.escape(name)}\b", output or ""):
            return ServiceInfo(manager="launchd", name=name, state="running")
        return ServiceInfo(manager="launchd", name=name, state="stopped")

    return ServiceInfo(manager="none", name=name, state="not-installed")


def clear_down_marker(name: str = SERVICE_NAME) -> bool:
    """Remove the on-disk runit down marker before an explicit start.

    Returns True when a runit service directory exists, regardless of whether
    the marker itself was present.
    """

    service_dir = _runit_service_dir(name)
    if service_dir is None:
        return False
    try:
        (service_dir / "down").unlink()
    except OSError:
        pass
    return True


def watchdog_revive_marker_path(data_dir: Path) -> Path:
    """Where the watchdog leaves proof of a revival.

    The env override exists so tests (and a non-default data dir) can point
    the watchdog and the app at the same file without touching the real state
    directory.
    """

    override = os.environ.get("XGPT_WATCHDOG_REVIVE_MARKER", "").strip()
    return Path(override) if override else data_dir / "watchdog-revive.json"


def consume_watchdog_revive(database: Any, data_dir: Path) -> dict[str, Any] | None:
    """Audit the watchdog's last revival and clear its marker.

    A dead runtime cannot write its own audit trail, so the watchdog — which
    runs outside the process — leaves a marker instead. Startup consumes it
    exactly once, making a revived outage visible in the product's own audit
    log rather than silently forgotten. Any failure returns None without
    blocking startup; an audit failure keeps the marker so the event is
    retried instead of lost.
    """

    path = watchdog_revive_marker_path(data_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            payload = {"value": payload}
    except ValueError:
        payload = {"unparsable": True, "size": len(raw)}
    try:
        database.add_audit(
            "watchdog",
            "system.runtime.watchdog_revive",
            "ALLOW",
            payload,
        )
    except Exception:  # noqa: BLE001 - never block startup; the marker stays
        return None
    try:
        path.unlink()
    except OSError:
        # Worst case is one duplicate audit row on the next start, which is
        # honest; dropping the event would not be.
        pass
    return payload


@dataclass(slots=True)
class ServiceActionResult:
    """What asking the supervisor actually achieved.

    ``service_action`` used to answer ``True`` whenever the supervisor command
    merely *ran*, so a failing ``sv up`` produced a success message. The reason
    is carried here so the API can report the truth instead of a constant.
    """

    ok: bool
    action: str
    manager: str
    reason: str  # ok | unmanaged | no_command | exit:<code> | spawn_error
    returncode: int | None = None

    @property
    def detail(self) -> str:
        return f"service_action.{self.action}.{self.reason}"


def _command_ran(command: list[str], action: str, manager: str) -> ServiceActionResult:
    """Run one supervisor command and turn its exit status into a result."""

    completed = _run(command)
    if completed is None:
        return ServiceActionResult(False, action, manager, "spawn_error", None)
    code = getattr(completed, "returncode", None)
    if code is None:
        # A stubbed/shimmed runner that reports no status cannot prove success.
        return ServiceActionResult(False, action, manager, "spawn_error", None)
    if code == 0:
        return ServiceActionResult(True, action, manager, "ok", 0)
    return ServiceActionResult(False, action, manager, f"exit:{code}", int(code))


def service_action_report(
    action: str, name: str = SERVICE_NAME
) -> ServiceActionResult:
    """Ask the supervisor to act, and report what really happened.

    This is the honest variant used by ``/runtime/start|stop``: the exit status
    of ``sv``/``systemctl``/``launchctl`` decides the outcome. ``service_action``
    keeps its boolean contract for the launcher's fallback logic.
    """

    if action not in {"up", "down", "restart", "status"}:
        raise ValueError(f"unsupported service action: {action}")
    info = detect_service(name)
    if not info.managed:
        return ServiceActionResult(False, action, info.manager, "unmanaged", None)
    if info.manager == "runit":
        sv = shutil.which("sv")
        if not sv:
            return ServiceActionResult(False, action, "runit", "no_command", None)
        service_dir = _runit_service_dir(name)
        # runit keeps "down" in memory, not on disk; the on-disk marker is what
        # Termux:Boot checks. Without it an explicit `Xgpt stop` silently came
        # back on the next reboot.
        if action == "down" and service_dir is not None:
            try:
                (service_dir / "down").write_text("", encoding="utf-8")
            except OSError:
                pass
        elif action in {"up", "restart"}:
            clear_down_marker(name)
        return _command_ran([sv, action, name], action, "runit")
    if info.manager == "systemd":
        systemctl = shutil.which("systemctl")
        if not systemctl:
            return ServiceActionResult(False, action, "systemd", "no_command", None)
        return _command_ran([systemctl, "--user", action, name], action, "systemd")
    if info.manager == "launchd":
        launchctl = shutil.which("launchctl")
        if not launchctl:
            return ServiceActionResult(False, action, "launchd", "no_command", None)
        if action == "restart":
            stopped = _command_ran([launchctl, "stop", name], action, "launchd")
            if not stopped.ok:
                return stopped
            action = "start"
        return _command_ran([launchctl, action, name], action, "launchd")
    return ServiceActionResult(False, action, info.manager, "unmanaged", None)


def service_action(action: str, name: str = SERVICE_NAME) -> bool:
    """Ask the active supervisor to start/stop/restart the service.

    Returns False when no supervisor manages XGPT or when the supervisor command
    failed, so callers can fall back to direct process control instead of
    assuming the action happened.
    """

    return service_action_report(action, name).ok


@dataclass(slots=True)
class ScheduledServiceAction:
    """A supervisor action that has to run *after* the response is delivered.

    ``sv restart`` terminates the process that serves the request, so it can
    never be awaited inline: the browser would see a dropped connection and no
    answer at all. The action is detached behind a short delay instead, and the
    only honest report is "scheduled" — the caller must confirm with a fresh
    health probe. Answering "restarted" here would be the same class of lie as
    the old constant "started" (see ``ServiceActionResult``).
    """

    scheduled: bool
    action: str
    manager: str
    reason: str  # scheduled | unmanaged | no_command | spawn_error
    delay_seconds: float = 0.0

    @property
    def detail(self) -> str:
        return f"service_action.{self.action}.{self.reason}"


def _spawn_detached(argv: list[str]) -> bool:
    """Start a process in its own session so it outlives this one."""

    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    return True


def _local_host(host: str) -> str:
    """Connectable loopback name for a bind address such as ``0.0.0.0``."""

    return "127.0.0.1" if host in {"", "0.0.0.0", "::", "localhost"} else host


def health_pid(host: str, port: int, *, timeout: float = 1.0) -> int | None:
    """PID advertised by the live XGPT health endpoint, or ``None``.

    Only a well-formed XGPT payload counts: a foreign service on the port, or
    a payload without a positive integer pid, proves nothing about ownership.
    """

    try:
        with urllib.request.urlopen(
            f"http://{_local_host(host)}:{port}/api/v1/health", timeout=timeout
        ) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(8_192))
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("service") != "xgpt-os":
        return None
    pid = payload.get("pid")
    return pid if isinstance(pid, int) and pid > 0 else None


def stop_diverged_runtime_owner(
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    wait_seconds: float = 10.0,
) -> int | None:
    """Stop a serving XGPT process that the supervisor does not own.

    Divergence is the observed restart race: a detached daemon
    (``python -m xgpt_os serve``, started by an earlier ``--daemon`` launch)
    owns the port while runit supervises a different child. ``sv restart``
    then restarts the supervised child, which refuses to bind ("already
    serving"), exits, and is respawned every second — the restart silently
    keeps serving the old code while the log floods.

    Returns the stopped pid, or ``None`` when there is nothing to stop. The
    owner is signalled only when all three facts hold: health advertises it,
    the supervisor names a *different* pid, and its command line is positively
    an XGPT runtime (``is_xgpt_process``). Anything unproven is left alone:
    no signal is ever sent on a guess.
    """

    if port <= 0:
        return None
    owner = health_pid(host, port)
    if owner is None:
        return None
    service = detect_service()
    if service.pid is None or service.pid == owner:
        return None
    if not is_xgpt_process(owner):
        return None
    try:
        os.kill(owner, signal.SIGTERM)
    except OSError:
        return None
    deadline = time.monotonic() + max(0.0, wait_seconds)
    while port_is_open(_local_host(host), port) and time.monotonic() < deadline:
        time.sleep(0.2)
    return owner


# Bootstrap for the detached restart helper. The logic itself lives in
# ``_detached_restart`` below so it stays importable and unit-testable; this
# one-liner only puts the checkout on sys.path for a bare interpreter.
_RESTART_BOOTSTRAP = (
    f"import sys; sys.path.insert(0, {str(CORE)!r}); "
    "from xgpt_os.runtime import _detached_restart; _detached_restart(sys.argv[1:])"
)


def _detached_restart(argv: list[str]) -> None:
    """Delayed, divergence-aware ``sv restart`` for a dying request process.

    Runs detached (see ``schedule_service_action``): wait for the response to
    be delivered, stop a diverged port owner if one exists, then replace this
    process with ``sv restart`` so the supervisor's exit is the last word.
    """

    delay = float(argv[0]) if argv else 1.5
    host = argv[1] if len(argv) > 1 else "127.0.0.1"
    port = int(argv[2]) if len(argv) > 2 else 0
    sv = argv[3] if len(argv) > 3 else "sv"
    name = argv[4] if len(argv) > 4 else SERVICE_NAME
    if delay > 0:
        time.sleep(delay)
    try:
        stop_diverged_runtime_owner(host, port)
    except Exception:  # noqa: BLE001 - a failed probe must not block the restart
        pass
    try:
        os.execv(sv, [sv, "restart", name])
    except OSError:
        subprocess.run([sv, "restart", name], check=False)


def schedule_service_action(
    action: str = "restart",
    name: str = SERVICE_NAME,
    *,
    delay_seconds: float = 1.5,
) -> ScheduledServiceAction:
    """Queue one supervisor action and report only that it was queued."""

    if action != "restart":
        raise ValueError(f"unsupported scheduled action: {action}")
    info = detect_service(name)
    if not info.managed:
        return ScheduledServiceAction(False, action, info.manager, "unmanaged")
    if info.manager != "runit":
        # Only runit is a deployed target; refusing is better than pretending a
        # restart was queued on a supervisor this path has never exercised.
        return ScheduledServiceAction(False, action, info.manager, "unmanaged")
    sv = shutil.which("sv")
    if not sv:
        return ScheduledServiceAction(False, action, "runit", "no_command")
    # A restart implies "up": a leftover `down` marker would make runit keep it
    # down, which is the opposite of what the owner asked for.
    clear_down_marker(name)
    # The detached helper first stops a diverged, unsupervised port owner
    # (see stop_diverged_runtime_owner) and only then execs `sv restart`;
    # a bare `sv restart` cannot replace a process runit does not supervise.
    from xgpt_os.config import canonical_port

    argv = [
        sys.executable,
        "-c",
        _RESTART_BOOTSTRAP,
        f"{float(delay_seconds):.2f}",
        "127.0.0.1",
        str(canonical_port()),
        sv,
        name,
    ]
    if not _spawn_detached(argv):
        return ScheduledServiceAction(False, action, "runit", "spawn_error")
    return ScheduledServiceAction(
        True, action, "runit", "scheduled", float(delay_seconds)
    )


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _as_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def detect_runtime(
    settings: Any,
    *,
    health: dict[str, Any] | None = None,
    pid_file: Path | None = PID_FILE,
    service: ServiceInfo | None = None,
    clean_stale_pid_file: bool = False,
) -> RuntimeInfo:
    """Reconcile API health, supervisor state, PID artifacts, and the port.

    ``health`` is the payload of ``GET /api/v1/health`` when already fetched;
    passing it avoids a second HTTP request and makes the result authoritative.
    """

    info = RuntimeInfo(
        host=getattr(settings, "host", "127.0.0.1"),
        port=int(getattr(settings, "port", 0)),
    )
    info.service = service or detect_service()
    pid_file = Path(pid_file) if pid_file is not None else None

    health_pid = _as_int(health.get("pid")) if health else None
    health_owned = bool(health and str(health.get("service", "")) == "xgpt-os")
    if health_pid is not None and is_xgpt_process(health_pid):
        info.pid, info.pid_source = health_pid, "health"
    elif health_pid is not None and health_owned and health and health.get("status") == "ok":
        # On Android the API process often cannot read another process's
        # /proc/<pid>/cmdline even though it is the same app. A healthy
        # xgpt-os payload is still authoritative evidence for its own PID.
        info.pid, info.pid_source = health_pid, "health"
        info.warnings.append(
            "PID comes from the live health payload; /proc cmdline is not "
            "readable from this runtime uid"
        )
    elif info.service.state == "running" and info.service.pid and is_xgpt_process(info.service.pid):
        info.pid, info.pid_source = info.service.pid, "service"

    file_pid = read_pid_file(pid_file) if pid_file is not None else None
    if info.pid is None and file_pid is not None and is_xgpt_process(file_pid):
        info.pid, info.pid_source = file_pid, "pid-file"

    # A PID file is a disposable runtime artifact, not user data. Once health
    # or the supervisor has identified the authoritative live PID, a dead or
    # recycled file record can be removed safely; otherwise it keeps showing
    # up as a stale warning in the System Health tab forever.
    if (
        clean_stale_pid_file
        and pid_file is not None
        and info.pid is not None
        and info.pid_source in {"health", "service"}
        and file_pid is not None
        and file_pid != info.pid
        and (not process_alive(file_pid) or not is_xgpt_process(file_pid))
    ):
        try:
            pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        file_pid = None

    if info.pid is None:
        scanned = scan_xgpt_pids()
        if scanned:
            info.pid, info.pid_source = scanned[0], "proc-scan"
        if len(scanned) > 1:
            info.warnings.append(
                f"{len(scanned)} XGPT runtime processes detected: "
                + ", ".join(str(pid) for pid in scanned)
            )

    if info.pid is not None:
        info.command = read_cmdline(info.pid) or None
        command = (info.command or "").lower()
        if "standalone.py" in command or os.getenv("XGPT_CAPSULE") == "1":
            info.backend = "embedded"
        elif "proot" in command:
            info.backend = "proot"
        elif "/data/data/com.termux" in command:
            info.backend = "termux"
        elif not command and Path("/data/data/com.termux/files/usr/bin/python3").is_file():
            info.backend = "termux"
        else:
            info.backend = "local"
        if is_process_stopped(info.pid):
            info.warnings.append(
                f"XGPT process PID {info.pid} is stopped by SIGSTOP/SIGTSTP; "
                "it cannot answer health checks"
            )

    info.port_open = health is not None or port_is_open(info.host, info.port)
    if health is not None:
        info.healthy = health.get("status") == "ok"
        info.health_status = str(health.get("status", "unknown"))
        info.version = str(health["version"]) if health.get("version") else None
        uptime = health.get("uptime_seconds")
        if isinstance(uptime, (int, float)):
            info.uptime_seconds = float(uptime)
    if info.uptime_seconds is None and info.service.uptime_seconds is not None:
        info.uptime_seconds = info.service.uptime_seconds

    # --- stale artifacts ---------------------------------------------------
    if pid_file is not None and pid_file.exists():
        if file_pid is None:
            info.stale_artifacts.append(f"{pid_file.name}: unreadable PID record")
        elif not process_alive(file_pid):
            info.stale_artifacts.append(f"{pid_file.name}: PID {file_pid} is no longer running")
        elif not is_xgpt_process(file_pid):
            info.stale_artifacts.append(
                f"{pid_file.name}: PID {file_pid} belongs to a non-XGPT process"
            )
        elif info.pid is not None and file_pid != info.pid:
            info.warnings.append(
                f"PID file says {file_pid} but the runtime is PID {info.pid}"
            )

    if info.service.state == "running" and info.service.pid and info.pid:
        if info.service.pid != info.pid:
            info.warnings.append(
                f"Supervisor reports PID {info.service.pid} but the runtime is PID {info.pid}"
            )
    if info.service.state == "stopped" and info.pid is not None:
        info.warnings.append("Supervisor says the service is stopped but an XGPT process is alive")

    # --- state -------------------------------------------------------------
    if info.healthy:
        info.state = "RUNNING"
    elif health is not None:
        info.state = "DEGRADED"
    elif info.pid is not None:
        # A known XGPT process holding the port is our own stale runtime, not a
        # foreign owner. Classifying it as FOREIGN hid the real recovery path.
        info.state = "STALE"
        info.warnings.append("An XGPT process is alive but its API is not responding")
    elif info.port_open:
        info.state = "FOREIGN"
        info.warnings.append(
            f"Port {info.port} is accepting connections but did not answer as an XGPT API"
        )
    elif info.service.state == "running":
        info.state = "STARTING"
        info.warnings.append("The supervisor reports a running service but no XGPT API process was found")
    else:
        info.state = "STOPPED"

    if info.version and info.version != __version__:
        info.warnings.append(
            f"Running API version {info.version} differs from installed code {__version__}"
        )

    # --- mode --------------------------------------------------------------
    if (
        info.service.state == "running"
        and info.service.pid is not None
        and info.service.pid == info.pid
    ):
        info.mode = "service"
    elif info.pid is None:
        info.mode = "none"
    elif info.pid_source == "pid-file":
        info.mode = "daemon"
    elif info.pid_source in {"health", "service"}:
        info.mode = "external"
    else:
        info.mode = "foreground"

    return info


def runtime_mode_for_self(*, pid: int | None = None, service: ServiceInfo | None = None) -> str:
    """Cheap mode classification for the API process itself (no /proc scan)."""

    pid = os.getpid() if pid is None else pid
    service = service or ServiceInfo()
    if service.state == "running" and service.pid == pid:
        return "service"
    if read_pid_file(PID_FILE) == pid:
        return "daemon"
    return "foreground"
