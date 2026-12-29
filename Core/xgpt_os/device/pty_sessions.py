"""Interactive PTY sessions for the human terminal.

XGPT has two deliberately separate shell paths:

* :meth:`xgpt_os.device.shell.ShellService.execute` is the *model* path. Every
  command is classified by the policy engine and a write or a device mutation
  needs a human approval first.
* This module is the *human* path. An authenticated browser session opens one
  real pseudo-terminal and types into it directly. No gateway action is
  registered for these sessions, so a model can never borrow the human shell or
  bypass :class:`~xgpt_os.core.policy.ExecutionGateway`.

Both paths share the same workspace, the same shell binary and the same
scrubbed environment, so the assistant and the user see one execution
environment rather than a hidden parallel one.

Sessions are process-local and intentionally ephemeral. Output is kept in a
bounded ring buffer so a slow or disconnected viewer cannot grow memory
without limit; the SSE endpoint hands out byte cursors and the client resends
the cursor when it reconnects.
"""

from __future__ import annotations

import fcntl
import os
import pty
import secrets
import signal
import struct
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids an import cycle
    from xgpt_os.device.shell import ShellService

try:  # pragma: no cover - exercised on platforms without a PTY
    import termios

    PTY_AVAILABLE = True
except ImportError:  # pragma: no cover - Windows
    termios = None  # type: ignore[assignment]
    PTY_AVAILABLE = False


MAX_SESSIONS = 4
MAX_LIFETIME_SECONDS = 4 * 60 * 60
IDLE_TIMEOUT_SECONDS = 30 * 60
FINISHED_RETENTION_SECONDS = 5 * 60
OUTPUT_LIMIT_BYTES = 256 * 1024
READ_CHUNK_BYTES = 65_536
MAX_INPUT_BYTES = 16 * 1024
MIN_COLS, MAX_COLS = 20, 400
MIN_ROWS, MAX_ROWS = 5, 200


class PtyUnavailableError(RuntimeError):
    """Raised when the runtime has no pseudo-terminal support."""


class SessionLimitError(RuntimeError):
    """Raised when the live session budget is exhausted."""


class SessionClosedError(RuntimeError):
    """Raised when writing to a session whose shell has already exited."""


def _utc_iso(timestamp: float | None = None) -> str:
    moment = datetime.fromtimestamp(timestamp, UTC) if timestamp else datetime.now(UTC)
    return moment.isoformat()


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Serializable view of one session (never contains terminal output)."""

    id: str
    pid: int
    shell: str
    cwd: str
    cols: int
    rows: int
    alive: bool
    exit_code: int | None
    signal: int | None
    started_at: str
    last_activity_at: str
    ended_at: str | None
    bytes_out: int
    bytes_in: int


class _OutputBuffer:
    """Bounded byte ring with absolute cursors and a close signal."""

    def __init__(self, limit: int = OUTPUT_LIMIT_BYTES):
        self._limit = max(1024, int(limit))
        self._data = bytearray()
        self._start = 0  # absolute offset of self._data[0]
        self._end = 0  # absolute offset just past the last appended byte
        self._closed = False
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self._condition:
            self._data.extend(chunk)
            self._end += len(chunk)
            overflow = len(self._data) - self._limit
            if overflow > 0:
                del self._data[:overflow]
                self._start += overflow
            self._condition.notify_all()

    def read(self, cursor: int) -> tuple[int, bytes, bool]:
        """Return ``(next_cursor, data, reset)`` for a client cursor.

        ``reset`` is true when the requested cursor fell out of the retained
        window; the caller then receives the whole buffer from the beginning of
        what still exists.
        """

        with self._lock:
            cursor = max(0, int(cursor))
            reset = cursor < self._start or cursor > self._end
            if reset:
                cursor = self._start
            data = bytes(self._data[cursor - self._start :])
            return cursor + len(data), data, reset

    def wait_for_data(self, cursor: int, timeout: float) -> bool:
        with self._condition:
            if cursor < self._end or self._closed:
                return True
            self._condition.wait(max(0.0, timeout))
            return cursor < self._end or self._closed

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def end_offset(self) -> int:
        with self._lock:
            return self._end


class PtySession:
    """One live pseudo-terminal owned by the authenticated human."""

    def __init__(
        self,
        session_id: str,
        pid: int,
        master_fd: int,
        *,
        shell: str,
        cwd: Path,
        cols: int,
        rows: int,
    ):
        self.id = session_id
        self.pid = pid
        self.shell = shell
        self.cwd = cwd
        self.cols = cols
        self.rows = rows
        self.exit_code: int | None = None
        self.signal: int | None = None
        self._master_fd = master_fd
        self._buffer = _OutputBuffer()
        self._write_lock = threading.Lock()
        self._finish_lock = threading.Lock()
        self._finished = threading.Event()
        self._started = time.time()
        self._last_activity = self._started
        self._ended_at: float | None = None
        self._bytes_in = 0
        self._reader = threading.Thread(
            target=self._read_loop, name=f"xgpt-pty-{session_id[:8]}", daemon=True
        )

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._reader.start()

    @property
    def alive(self) -> bool:
        return not self._finished.is_set()

    @property
    def started_at(self) -> float:
        return self._started

    @property
    def last_activity_at(self) -> float:
        return self._last_activity

    @property
    def ended_at(self) -> float | None:
        return self._ended_at

    def _read_loop(self) -> None:
        while True:
            try:
                chunk = os.read(self._master_fd, READ_CHUNK_BYTES)
            except OSError:
                # EIO is the normal end-of-terminal signal on Linux/Android;
                # EBADF/EINVAL happen when the session is being torn down.
                break
            if not chunk:
                break
            self._last_activity = time.time()
            self._buffer.append(chunk)
        self._finish()

    def _wait_child(self) -> tuple[int | None, int | None]:
        """Reap the child, escalating only when it ignores a clean shutdown."""

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                reaped, status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                return self.exit_code, self.signal
            if reaped:
                code = os.waitstatus_to_exitcode(status)
                if code < 0:
                    signum = -code
                    return 128 + signum, signum
                return code, None
            time.sleep(0.02)
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            _, status = os.waitpid(self.pid, 0)
        except ChildProcessError:
            return 137, signal.SIGKILL
        code = os.waitstatus_to_exitcode(status)
        if code < 0:
            return 128 + (-code), -code
        return code, None

    def _finish(self) -> None:
        with self._finish_lock:
            if self._finished.is_set():
                return
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self.exit_code, self.signal = self._wait_child()
            self._ended_at = time.time()
            self._buffer.close()
            self._finished.set()

    # ---------------------------------------------------------------- input
    def write(self, data: str) -> int:
        if not isinstance(data, str) or not data:
            raise ValueError("input must be a non-empty string")
        payload = data.encode("utf-8", "replace")
        if len(payload) > MAX_INPUT_BYTES:
            raise ValueError(f"input is limited to {MAX_INPUT_BYTES} bytes per write")
        if not self.alive:
            raise SessionClosedError("this terminal session has already ended")
        with self._write_lock:
            try:
                written = os.write(self._master_fd, payload)
            except OSError as exc:
                raise SessionClosedError(f"terminal is no longer writable: {exc}") from exc
        self._last_activity = time.time()
        self._bytes_in += written
        return written

    def resize(self, cols: int, rows: int) -> tuple[int, int]:
        self.cols = _clamp(cols, MIN_COLS, MAX_COLS)
        self.rows = _clamp(rows, MIN_ROWS, MAX_ROWS)
        if PTY_AVAILABLE and termios is not None:
            try:
                fcntl.ioctl(
                    self._master_fd,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", self.rows, self.cols, 0, 0),
                )
            except OSError:
                pass
        self._last_activity = time.time()
        return self.cols, self.rows

    # ---------------------------------------------------------------- output
    def read_since(self, cursor: int) -> tuple[int, str, bool]:
        next_cursor, data, reset = self._buffer.read(cursor)
        return next_cursor, data.decode("utf-8", "replace"), reset

    def wait_for_output(self, cursor: int, timeout: float) -> bool:
        return self._buffer.wait_for_data(cursor, timeout)

    @property
    def byte_offset(self) -> int:
        return self._buffer.end_offset

    # --------------------------------------------------------------- control
    def interrupt(self) -> None:
        """Send SIGINT to the foreground process group of this terminal."""

        if not self.alive:
            return
        try:
            os.killpg(self.pid, signal.SIGINT)
        except OSError:
            pass

    def close(self, grace_seconds: float = 0.5) -> None:
        if not self.alive:
            return
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            os.killpg(self.pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.monotonic() + max(0.05, grace_seconds)
        while time.monotonic() < deadline and self.alive:
            time.sleep(0.01)
        if self.alive:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:
                pass
        self._reader.join(timeout=1.0)

    def snapshot(self) -> SessionSnapshot:
        return SessionSnapshot(
            id=self.id,
            pid=self.pid,
            shell=self.shell,
            cwd=str(self.cwd),
            cols=self.cols,
            rows=self.rows,
            alive=self.alive,
            exit_code=self.exit_code,
            signal=self.signal,
            started_at=_utc_iso(self._started),
            last_activity_at=_utc_iso(self._last_activity),
            ended_at=_utc_iso(self._ended_at) if self._ended_at else None,
            bytes_out=self.byte_offset,
            bytes_in=self._bytes_in,
        )

    def to_json(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        return {
            "id": snapshot.id,
            "pid": snapshot.pid,
            "shell": snapshot.shell,
            "cwd": snapshot.cwd,
            "cols": snapshot.cols,
            "rows": snapshot.rows,
            "alive": snapshot.alive,
            "exit_code": snapshot.exit_code,
            "signal": snapshot.signal,
            "started_at": snapshot.started_at,
            "last_activity_at": snapshot.last_activity_at,
            "ended_at": snapshot.ended_at,
            "bytes_out": snapshot.bytes_out,
            "bytes_in": snapshot.bytes_in,
        }


class PtySessionManager:
    """Owns every interactive terminal for one running XGPT process."""

    def __init__(self, shell: ShellService):
        self._shell = shell
        self._lock = threading.RLock()
        self._sessions: dict[str, PtySession] = {}
        self._janitor: threading.Thread | None = None
        self._shutdown = False

    # ------------------------------------------------------------- discovery
    def list(self) -> list[dict[str, Any]]:
        self._reap()
        with self._lock:
            sessions = list(self._sessions.values())
        sessions.sort(key=lambda item: item.started_at)
        return [session.to_json() for session in sessions]

    def get(self, session_id: str) -> PtySession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def require(self, session_id: str) -> PtySession:
        session = self.get(session_id)
        if session is None:
            raise KeyError(session_id)
        return session

    # --------------------------------------------------------------- creation
    def create(
        self,
        *,
        cwd: str | None = None,
        cols: int = 100,
        rows: int = 30,
    ) -> PtySession:
        if not PTY_AVAILABLE or not hasattr(os, "forkpty"):
            raise PtyUnavailableError(
                "این نسخهٔ Runtime از ترمینال تعاملی (PTY) پشتیبانی نمی‌کند."
            )
        self._reap()
        with self._lock:
            if self._shutdown:
                raise PtyUnavailableError("Runtime در حال خاموش شدن است.")
            live = [item for item in self._sessions.values() if item.alive]
            if len(live) >= MAX_SESSIONS:
                raise SessionLimitError(
                    f"حداکثر {MAX_SESSIONS} ترمینال هم‌زمان باز است؛ یکی را ببندید."
                )
            # Finished sessions are retained briefly so their last output and
            # exit code stay readable; evict the oldest one to make room.
            if len(self._sessions) >= MAX_SESSIONS * 2:
                finished = sorted(
                    (item for item in self._sessions.values() if not item.alive),
                    key=lambda item: item.ended_at or 0.0,
                )
                for item in finished[: len(self._sessions) - MAX_SESSIONS + 1]:
                    self._sessions.pop(item.id, None)

        target_cwd = self._shell._resolve_cwd(cwd)  # noqa: SLF001 - same subsystem
        shell_path = self._shell.shell_binary()
        env = self._shell.terminal_environment(target_cwd)
        session_cols = _clamp(cols, MIN_COLS, MAX_COLS)
        session_rows = _clamp(rows, MIN_ROWS, MAX_ROWS)
        session_id = secrets.token_urlsafe(16)

        pid, master_fd = pty.fork()
        if pid == 0:  # pragma: no cover - child process
            try:
                os.chdir(str(target_cwd))
                os.execve(shell_path, [shell_path, "-i"], env)
            except BaseException:
                os._exit(126)

        session = PtySession(
            session_id,
            pid,
            master_fd,
            shell=shell_path,
            cwd=target_cwd,
            cols=session_cols,
            rows=session_rows,
        )
        try:
            session.resize(session_cols, session_rows)
        except OSError:
            pass
        with self._lock:
            self._sessions[session_id] = session
        session.start()
        self._audit(
            "shell.session.create",
            {"session_id": session_id, "pid": pid, "cwd": str(target_cwd)},
        )
        self._ensure_janitor()
        return session

    # --------------------------------------------------------------- closing
    def close(self, session_id: str) -> bool:
        session = self.get(session_id)
        if session is None:
            return False
        session.close()
        self._audit("shell.session.close", {"session_id": session_id})
        with self._lock:
            self._sessions.pop(session_id, None)
        return True

    # --------------------------------------------------------------- janitor
    def _ensure_janitor(self) -> None:
        with self._lock:
            if self._shutdown:
                return
            if self._janitor is not None and self._janitor.is_alive():
                return
            self._janitor = threading.Thread(
                target=self._janitor_loop, name="xgpt-pty-janitor", daemon=True
            )
            self._janitor.start()

    def _janitor_loop(self) -> None:
        while True:
            time.sleep(5.0)
            if self._shutdown:
                return
            with self._lock:
                empty = not self._sessions
            if empty:
                with self._lock:
                    if self._janitor is threading.current_thread():
                        self._janitor = None
                return
            self._reap()

    def _reap(self) -> None:
        now = time.time()
        expired: list[PtySession] = []
        with self._lock:
            for session in list(self._sessions.values()):
                if session.alive:
                    idle = now - session.last_activity_at
                    lived = now - session.started_at
                    if idle > IDLE_TIMEOUT_SECONDS or lived > MAX_LIFETIME_SECONDS:
                        expired.append(session)
                elif now - (session.ended_at or now) > FINISHED_RETENTION_SECONDS:
                    expired.append(session)
        for session in expired:
            if session.alive:
                session.close()
            with self._lock:
                self._sessions.pop(session.id, None)

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown = True
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            try:
                session.close(grace_seconds=0.2)
            except Exception:
                pass

    # ----------------------------------------------------------------- audit
    def _audit(self, action: str, detail: dict[str, Any]) -> None:
        try:
            self._shell.database.add_audit("user", action, "ALLOW", detail)
        except Exception:
            # Auditing a terminal lifecycle must never block opening one.
            pass
