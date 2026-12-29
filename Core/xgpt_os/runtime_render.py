"""Professional, colour-aware renderer for the XGPT runtime inventory.

Presentation only: every number and status comes from the live health probe,
supervisor and ``/proc``. The renderer never decides what is canonical — that
is the caller's evidence-based job. The same text is emitted without ANSI
escapes when output is redirected to a log.
"""

from __future__ import annotations

import sys
from typing import TextIO

from xgpt_os.update_render import BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW, color_enabled

ROLE_CODES = {
    "CANONICAL": GREEN,
    "EXTRA": RED,
    "WARNING": YELLOW,
    "INFO": CYAN,
}

LABELS = ("Health", "Canonical", "Supervisor", "Port", "XGPT PIDs")


class RuntimeInventoryRenderer:
    """Render an aligned, colour-coded runtime inventory on a real terminal."""

    def __init__(self, stream: TextIO | None = None, *, color: bool | None = None) -> None:
        self.stream: TextIO = stream or sys.stdout
        self.color = color_enabled(self.stream) if color is None else bool(color)

    def _p(self, text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if self.color else text

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def _line(self, text: str = "") -> None:
        self._write(text + "\n")

    def header(self) -> None:
        self._line()
        self._line(self._p("═" * 72, DIM))
        self._line(f"  {self._p('XGPT runtime inventory', BOLD + CYAN)}  ·  live evidence")
        self._line(self._p("─" * 72, DIM))

    def summary(self, values: dict[str, str], codes: dict[str, str] | None = None) -> None:
        codes = codes or {}
        width = max(len(label) for label in LABELS)
        for label in LABELS:
            if label not in values:
                continue
            value = str(values[label])
            code = codes.get(label, "")
            self._line(
                f"  {self._p(f'{label:<{width}}', DIM)}  "
                f"{self._p(value, code) if code else value}"
            )

    def _cell(self, text: str, code: str, width: int) -> str:
        """Left-align on *visible* width, independent of ANSI escape bytes."""

        return self._p(text, code) + " " * max(0, width - len(text))

    def table_header(self) -> None:
        self._line(self._p("─" * 72, DIM))
        self._line(
            "  "
            + self._cell("ROLE", BOLD, 11)
            + self._cell("PID", BOLD, 9)
            + self._cell("STATE", BOLD, 11)
            + "COMMAND"
        )
        self._line(self._p("─" * 72, DIM))

    def row(self, role: str, pid: int, state: str, command: str) -> None:
        code = ROLE_CODES.get(role, "")
        self._line(
            "  "
            + self._cell(role, code, 11)
            + self._cell(str(pid), code, 9)
            + self._cell(state, "", 11)
            + command
        )

    def warning(self, text: str) -> None:
        self._line(f"  {self._p('!', YELLOW)} {self._p(text, YELLOW)}")

    def footer(self, *, canonical: int, extras: int, live: bool, action: str) -> None:
        self._line(self._p("═" * 72, DIM))
        icon = self._p("✔", GREEN) if live and extras == 0 else self._p("!", YELLOW)
        summary = f"{canonical} canonical · {extras} extra · " + (
            "healthy" if live else "health not responding"
        )
        self._line(f"  {icon} {summary}")
        self._line(f"  {self._p('Next', DIM)}     {action}")
        self._line()
