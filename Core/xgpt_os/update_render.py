"""Professional live terminal renderer for ``Xupdate``.

The update engine owns the evidence; this module only *presents* it.  All
external effects are injectable (``stream``/``color``/``watched``), so the
renderer is fully unit-testable and never touches the repository or runtime.

Colour is enabled only on a real interactive terminal (Termux included), unless
``XGPT_UPDATE_COLOR=1`` forces it or ``NO_COLOR``/``TERM=dumb`` disables it.
When output is redirected (logs, tests, cron) the same information is printed
as plain text with no escape codes.
"""

from __future__ import annotations

import os
import sys
from typing import Any, TextIO

GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
RED = "\x1b[31m"
CYAN = "\x1b[36m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
RESET = "\x1b[0m"

STAGES: tuple[str, ...] = (
    "CHECKING",
    "FETCHING",
    "UPDATING",
    "INSTALLING",
    "BUILDING",
    "VERIFYING",
    "ACTIVATING",
)
# Seven real stages plus the final evidence summary (same denominator the
# engine uses for its honest progress percentage).
TOTAL_SLOTS = len(STAGES) + 1
SUCCESS = {"COMPLETED", "UP_TO_DATE", "SKIPPED"}
FAILURES = {"FAILED", "BLOCKED"}

# Canonical files shown as "unchanged" (yellow) when an update did not touch
# them.  Only files that actually exist are displayed.
WATCHED: tuple[str, ...] = (
    "Core/xgpt_os/update_engine.py",
    "Core/xgpt_os/launcher.py",
    "Core/xgpt_os/api/routes/__init__.py",
    "Core/xgpt_os/core/git_sync.py",
    "Core/xgpt_os/providers/templates.py",
    "Core/frontend/src/App.tsx",
    "Core/frontend/src/shell.tsx",
    "Core/frontend/src/assistantViews.tsx",
    "Core/frontend/src/missionStates.ts",
    "Core/frontend/src/capabilitiesView.tsx",
    "Core/frontend/src/shellChrome.tsx",
    "Core/frontend/dist/index.html",
    "Core/tests/test_update_engine.py",
    "Core/docs/XGPT-UPDATE-ENGINE.md",
    "Installer.py",
    "android/app/src/main/AndroidManifest.xml",
)


def color_enabled(stream: TextIO | None = None) -> bool:
    """Decide whether ANSI colours are safe for this output stream."""

    if os.getenv("NO_COLOR"):
        return False
    forced = os.getenv("XGPT_UPDATE_COLOR", "").strip()
    if forced in {"1", "true", "yes", "on"}:
        return True
    if forced in {"0", "false", "no", "off"}:
        return False
    if (os.getenv("TERM") or "").lower() in {"dumb", ""}:
        return False
    target = stream or sys.stdout
    return bool(getattr(target, "isatty", lambda: False)())


class LiveUpdateRenderer:
    """Render stage progress, detection and per-file state as it happens."""

    def __init__(
        self,
        stream: TextIO | None = None,
        *,
        color: bool | None = None,
        watched: tuple[str, ...] | None = None,
        bar_width: int = 24,
        repo_root: Any = None,
    ) -> None:
        self.stream: TextIO = stream or sys.stdout
        self.color = color_enabled(self.stream) if color is None else bool(color)
        self.watched = tuple(WATCHED if watched is None else watched)
        self.bar_width = max(8, int(bar_width))
        self.repo_root = repo_root
        self.done = 0
        self.failed = False
        self._bar_visible = False
        self._printed_files: set[str] = set()
        self._detected = False

    # -- low-level writing --------------------------------------------------

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def _tty(self) -> bool:
        return self.color and bool(getattr(self.stream, "isatty", lambda: False)())

    def _paint(self, text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if self.color else text

    def _clear_bar(self) -> None:
        if self._bar_visible and self._tty():
            self._write("\r\x1b[2K")

    def _bar(self, done: int | None = None) -> str:
        done = self.done if done is None else done
        done = max(0, min(TOTAL_SLOTS, int(done)))
        filled = int(self.bar_width * done / TOTAL_SLOTS)
        bar = "█" * filled + "░" * (self.bar_width - filled)
        percent = int(done * 100 / TOTAL_SLOTS)
        code = RED if self.failed else (GREEN if done >= TOTAL_SLOTS else YELLOW)
        return f"[{self._paint(bar, code)}] {percent:>3}%"

    def _draw_bar(self) -> None:
        line = "  " + self._bar()
        if self._tty():
            self._write("\r\x1b[2K" + line)
        else:
            self._write(line + "\n")
        self._bar_visible = True

    def _line(self, text: str = "") -> None:
        self._clear_bar()
        self._write(text + "\n")
        # On a TTY the bar lives on the last line and is redrawn in place after
        # every message. In a log/redirected stream that would spam one bar per
        # line, so callers redraw it only at stage boundaries instead.
        if self._bar_visible and self._tty():
            self._draw_bar()

    # -- public event API ---------------------------------------------------

    def start(self, report: Any) -> None:
        title = self._paint("XGPT UPDATE ENGINE", BOLD + CYAN)
        self._write(
            "\n"
            + self._paint("═" * 68, DIM)
            + "\n"
            + f"  {title}  ·  live stream\n"
            + f"  {self._paint('Project', DIM)}  {getattr(report, 'repo_root', '')}\n"
            + f"  {self._paint('Branch', DIM)}    {getattr(report, 'branch', '') or 'detecting…'}\n"
            + self._paint("─" * 68, DIM)
            + "\n"
        )
        self._draw_bar()

    def activity(self, label: str) -> None:
        """Show which long-running operation is in progress right now."""

        self._line("  " + self._paint("→", CYAN) + f" {label}…")

    def detected(self, report: Any) -> None:
        """Report the real fetch result as a prominent, coloured status."""

        if self._detected:
            return
        self._detected = True
        ahead = int(getattr(report, "ahead", 0) or 0)
        behind = int(getattr(report, "behind", 0) or 0)
        if behind:
            text = f"YES — {behind} new commit(s) on origin/{getattr(report, 'branch', '')}"
            self._line("  Detected Update : " + self._paint(text, BOLD + YELLOW))
        elif ahead:
            text = f"NO — local HEAD is {ahead} commit(s) ahead; nothing was pushed"
            self._line("  Detected Update : " + self._paint(text, BOLD + GREEN))
        else:
            head = str(getattr(report, "local_head", "") or "")[:12] or "unknown"
            self._line("  Detected Update : " + self._paint(f"NO — already current at {head}", BOLD + GREEN))

    def stage(self, stage: Any, report: Any) -> None:
        status = str(getattr(stage, "status", ""))
        name = str(getattr(stage, "name", ""))
        if status in FAILURES:
            self.failed = True
            icon, code = "✖", RED
        elif status == "UP_TO_DATE":
            icon, code = "•", YELLOW
        elif status == "SKIPPED":
            icon, code = "•", YELLOW
        else:
            icon, code = "✔", GREEN
            self.done = min(TOTAL_SLOTS, max(self.done, STAGES.index(name) + 1 if name in STAGES else self.done))
        if name == "FETCHING":
            self.detected(report)
        detail = str(getattr(stage, "detail", "") or "")
        seconds = getattr(stage, "seconds", 0.0)
        self._line(
            f"  {self._paint(icon, code)} {self._field(name, code, 11)} "
            f"{float(seconds or 0):>6.1f}s  {detail}"
        )
        if name in {"CHECKING", "UPDATING"}:
            self.files(report)
        self._draw_bar()

    def files(self, report: Any) -> None:
        """Print a coloured, one-per-line ledger of file states."""

        statuses: dict[str, str] = {}
        for path in getattr(report, "changed_files", None) or ():
            statuses[str(path)] = "UPDATED"
        for path in getattr(report, "dirty_paths", None) or ():
            statuses[str(path)] = "MISMATCH"
        root = self.repo_root
        for path in self.watched:
            if path in statuses:
                continue
            if root is not None:
                try:
                    if not (root / path).is_file():
                        continue
                except (OSError, TypeError):
                    continue
            statuses[path] = "SAME"
        if not statuses and not int(getattr(report, "untracked_count", 0) or 0):
            return
        self._line("  " + self._paint("Files:", BOLD))
        for path, state in statuses.items():
            if path in self._printed_files:
                continue
            self._printed_files.add(path)
            icon, code, label = {
                "UPDATED": ("✔", GREEN, "UPDATED"),
                "SAME": ("•", YELLOW, "SAME"),
                "MISMATCH": ("✖", RED, "MISMATCH"),
            }[state]
            self._line(f"    {self._paint(icon, code)} {self._field(label, code, 9)}  {path}")
        untracked = int(getattr(report, "untracked_count", 0) or 0)
        if untracked and "__untracked__" not in self._printed_files:
            self._printed_files.add("__untracked__")
            self._line(
                f"    {self._paint('✖', RED)} {self._paint('MISMATCH', RED):<9}  "
                f"{untracked} untracked path(s) outside the repository"
            )

    def finish(self, report: Any) -> None:
        self._clear_bar()
        if not self.failed:
            self.done = TOTAL_SLOTS
        self._line()
        self._line(self._paint("═" * 68, DIM))
        final = str(getattr(report, "final", "FAILED"))
        code = GREEN if final in {"COMPLETED", "UP_TO_DATE"} else RED
        self._line(f"  {self._paint('XGPT UPDATE — ' + final, BOLD + code)}")
        self._line(f"  {self._paint('Elapsed', DIM)}   {float(getattr(report, 'elapsed', 0) or 0):.1f}s")
        reason = str(getattr(report, "reason", "") or "")
        if reason:
            self._line(f"  {self._paint('Reason', DIM)}    {reason}")
        self.detected(report)
        # Keep every separate status visible in live mode, including the APK
        # line — the static report showed these before the live renderer existed.
        results = getattr(report, "results", {}) or {}
        labels = (
            ("git", "Git sync"),
            ("backend", "Backend install"),
            ("frontend", "Frontend build"),
            ("backend_verify", "Backend verify"),
            ("runtime", "Runtime activation"),
            ("dashboard", "Dashboard served"),
            ("apk", "APK status"),
        )
        for key, label in labels:
            value = str(results.get(key, "") or "")
            if not value:
                continue
            code = (
                GREEN
                if value.startswith(("UP_TO_DATE", "HEALTHY", "UNCHANGED", "PASSED", "LIVE", "CURRENT", "FAST_FORWARD"))
                else YELLOW
                if value.startswith(("NOT_INSTALLED", "STALE", "AHEAD", "NOT_RUNNING"))
                else RED
                if value.startswith(("FAILED", "BLOCKED"))
                else DIM
            )
            self._line(f"  {self._paint(label + ':', DIM):<21} {self._paint(value, code)}")
        self._line(self._paint("═" * 68, DIM))
        self._draw_bar()
        # Consume the bar line so a following plain print does not overwrite it.
        self._bar_visible = False

    def _field(self, text: str, code: str, width: int) -> str:
        """Left-align painted text using its *visible* width, not ANSI bytes."""

        painted = self._paint(text, code)
        return f"{painted:<{width + len(painted) - len(text)}}"

