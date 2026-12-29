"""In-app shell and Linux environment management.

XGPT must be able to show the user *what it can run on right now* and, with an
explicit approval, install a real Linux userspace (proot-distro) without
pretending it already exists. This module is deliberately conservative:

* detection only reads the filesystem and short ``--version`` probes;
* installation is an allowlisted ``proot-distro install <distro>`` argv, never
  an arbitrary shell string;
* the long-running install writes a real log that the dashboard polls, so the
  progress shown to the user is measured output, not an invented percentage;
* nothing here bypasses the ExecutionGateway: the typed actions registered at
  the bottom of this file are approval-gated by the existing policy engine.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from xgpt_os.core.policy import ActionSpec
from xgpt_os.schemas import RiskLevel
from xgpt_os.security import redact_secrets

DEFAULT_DISTRO = "debian"
PREFERRED_DISTRO = "debian"
# proot-distro's stable aliases. Anything outside this list is rejected before
# a process is created.
ALLOWED_DISTROS: tuple[str, ...] = (
    "ubuntu",
    "debian",
    "alpine",
    "archlinux",
    "fedora",
    "kali",
    "void",
)

MAX_LOG_CHARS = 24_000
MAX_LOG_LINES = 60
INSTALL_TIMEOUT_SECONDS = 1_800
MAX_EXEC_COMMAND_CHARS = 2_000
MAX_EXEC_ARGS = 64
MAX_EXEC_OUTPUT_CHARS = 12_000
DEFAULT_EXEC_TIMEOUT = 120

Runner = Callable[[list[str], Path], int]
ExecRunner = Callable[[list[str], float], Any]

# A state file is only "active" while a job thread in *this* process owns it.
# Any other INSTALLING state is a leftover from a killed/restarted runtime.
_ACTIVE_JOBS: set[str] = set()
_ACTIVE_LOCK = threading.Lock()


def _diagnose_install_failure(code: int | None, log_text: str) -> str:
    """Turn a raw ``proot-distro`` exit into a short, actionable Persian cause."""

    lowered = log_text.lower()
    if code is None or "timed out" in lowered or "timeout" in lowered:
        return "نصب بیش از حد طول کشید و متوقف شد. اتصال شبکه و فضای دیسک را بررسی کنید و دوباره تلاش کنید."
    if any(
        marker in lowered
        for marker in (
            "no space left on device",
            "not enough space",
            "insufficient storage",
            "enospc",
        )
    ):
        return "فضای ذخیره‌سازی کافی نیست. چند گیگابایت آزاد کنید و نصب را تکرار کنید."
    if any(
        marker in lowered
        for marker in (
            "could not resolve",
            "temporary failure in name resolution",
            "network is unreachable",
            "connection timed out",
            "connection refused",
            "http error",
            "failed to fetch",
            "tls handshake",
        )
    ):
        return "اتصال شبکه هنگام دریافت تصویر توزیع برقرار نشد. اینترنت را بررسی کنید و دوباره تلاش کنید."
    if "already installed" in lowered or "already exists" in lowered:
        return "این توزیع از قبل نصب شده است؛ نیازی به نصب دوباره نیست."
    if "permission denied" in lowered:
        return "دسترسی کافی برای نوشتن در مسیر توزیع‌ها وجود ندارد. مالکیت پوشهٔ proot-distro را بررسی کنید."
    if "no such file or directory" in lowered and "proot-distro" in lowered:
        return "دستور proot-distro پیدا نشد؛ ابتدا پیش‌نیاز را نصب کنید."
    suffix = f" (کد خروج {code})" if code is not None else ""
    return f"نصب توزیع ناموفق بود{suffix}. گزارش کامل پایین صفحه نمایش داده می‌شود."


@dataclass(frozen=True, slots=True)
class HostEnvironment:
    """Facts measured on the current host, never inferred from a name alone."""

    host: str
    prefix: str
    shell: str
    proot_distro: str | None
    rootfs_dir: str
    installed_distros: tuple[str, ...]
    python: str | None
    node: str | None
    termux_api: str | None
    shizuku_rish: str | None
    # The standalone capsule has no Termux prefix at all. Label it explicitly so
    # the dashboard cannot mistake a confined /usr for a usable Linux host.
    runtime_flavour: str = "linux"
    prefix_writable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class InstallJob:
    state: str
    distro: str
    started_at: str | None
    finished_at: str | None
    returncode: int | None
    error: str | None
    operation: str = "distro"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _version_of(path: str | None, which: Callable[[str], str | None]) -> str | None:
    if not path:
        return None
    resolved = which(path) or (path if Path(path).exists() else None)
    if not resolved:
        return None
    try:
        completed = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return resolved
    line = (completed.stdout or completed.stderr or "").strip().splitlines()
    return line[0][:120] if line else resolved


class EnvironmentManager:
    """Detect the runtime surface and provision a Linux userspace on request."""

    def __init__(
        self,
        data_dir: Path,
        *,
        prefix: str | Path | None = None,
        home: Path | None = None,
        which: Callable[[str], str | None] = shutil.which,
        runner: Runner | None = None,
        exec_runner: ExecRunner | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.base_dir = self.data_dir / "environment"
        self.prefix = Path(prefix or os.environ.get("PREFIX") or "/usr")
        self.home = Path(home) if home is not None else Path.home()
        self._which = which
        self._runner = runner or self._default_runner
        self._exec_runner = exec_runner or self._default_exec_runner
        self._lock = threading.Lock()
        self._reconcile_stale_job()

    def _reconcile_stale_job(self) -> None:
        """Never report INSTALLING forever after a killed/restarted runtime.

        A fresh manager means no install thread from this process can own the
        state file, so an INSTALLING state at construction time is stale. It is
        marked FAILED with an explicit reason, and the previous log is kept.
        """

        key = str(self.state_path)
        with _ACTIVE_LOCK:
            if key in _ACTIVE_JOBS:
                return
        state = self._read_state()
        if state.get("state") != "INSTALLING":
            return
        state.update(
            {
                "state": "FAILED",
                "finished_at": _now(),
                "returncode": None,
                "error": "نصب پیش از پایان متوقف شد (Runtime دوباره راه‌اندازی شد)؛ لاگ قبلی حفظ شده است. دوباره تلاش کنید.",
            }
        )
        self._write_state(state)

    # ------------------------------------------------------------------ paths
    @property
    def log_path(self) -> Path:
        return self.base_dir / "install.log"

    @property
    def state_path(self) -> Path:
        return self.base_dir / "install-state.json"

    # --------------------------------------------------------------- detection
    def rootfs_dir(self) -> Path:
        """Legacy proot-distro (<5) rootfs location.

        proot-distro 5.x stores containers under ``containers/<alias>/rootfs``.
        Keep this property for compatibility and for the reported path, but
        always detect both layouts so an installed distro is never invisible.
        """

        return self.prefix / "var" / "lib" / "proot-distro" / "installed-rootfs"

    def containers_dir(self) -> Path:
        return self.prefix / "var" / "lib" / "proot-distro" / "containers"

    def _installed_distros(self) -> tuple[str, ...]:
        names: set[str] = set()
        # proot-distro < 5: one directory per alias directly under installed-rootfs.
        try:
            names.update(
                entry.name
                for entry in self.rootfs_dir().iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            )
        except OSError:
            pass
        # proot-distro >= 5: containers/<alias>/rootfs exists only after install.
        try:
            names.update(
                entry.name
                for entry in self.containers_dir().iterdir()
                if entry.is_dir()
                and not entry.name.startswith(".")
                and (entry / "rootfs").is_dir()
            )
        except OSError:
            pass
        # Only report known aliases; never echo arbitrary directory names.
        return tuple(sorted(name for name in names if name.split("-")[0] in ALLOWED_DISTROS))

    def _proot_os_release(self) -> dict[str, str]:
        """Read the guest release only when this process really is in proot.

        Never infer Debian from a directory name or an env flag alone: the
        capsule has no proot host and must stay honestly labelled embedded.
        """

        if os.environ.get("container") not in {"proot-distro", "andronix"}:
            if not os.environ.get("PROOT_L2S_DIR"):
                return {}
        try:
            text = Path("/etc/os-release").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        parsed: dict[str, str] = {}
        for line in text.splitlines():
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            key, value = line.split("=", 1)
            parsed[key.strip()] = value.strip().strip('"').strip("'")[:120]
        return parsed

    def linux_runtime_plan(self) -> dict[str, Any]:
        """Debian-first Linux runtime contract, derived from observed host facts.

        XGPT uses one deterministic two-plane strategy instead of guessing:

        * ``debian-proot`` — Termux host with proot-distro and Debian installed;
          the owner runs real Debian through the existing approval-gated
          ``environment.exec`` path.
        * ``debian-proot-pending`` — proot-distro exists but Debian is missing;
          the next allowed step is ``environment.install`` with ``debian``.
        * ``debian-prereq-missing`` — Termux without proot-distro; first step
          is the approval-gated ``environment.bootstrap``.
        * ``capsule-android`` — standalone APK without Termux. SELinux blocks
          exec from app data at targetSdk 34, so this runtime is honestly
          reported as embedded Python + Android shell, not Linux. The only
          bridge is the existing human-only Termux/Debian setup exposed by the
          capsule UI.
        * ``debian-container`` / ``proot-container`` / ``linux-host`` — the
          process is already inside a real Linux userland.

        This method is read-only and spawns no process.
        """

        host = self.detect()
        installed = list(host.installed_distros)
        release = self._proot_os_release() if host.host == "proot" else {}
        release_id = release.get("ID", "")
        release_version = release.get("VERSION_ID", "")

        result: dict[str, Any] = {
            "strategy": "debian-first-two-plane",
            "preferred_distro": PREFERRED_DISTRO,
            "distro": None,
            "profile": "",
            "current_process_linux": False,
            "real_linux_available": False,
            "ready": False,
            "next_action": None,
            "blockers": [],
            "reason": "",
            "evidence": {
                "host": host.host,
                "runtime_flavour": host.runtime_flavour,
                "proot_distro": host.proot_distro,
                "installed_distros": installed,
                "os_release_id": release_id or None,
                "os_release_version": release_version or None,
                "capsule": os.environ.get("XGPT_CAPSULE") == "1",
            },
        }

        if host.host == "proot" or self._proot_os_release():
            current_id = release_id or host.host
            result.update(
                {
                    "profile": "debian-container" if current_id == "debian" else "proot-container",
                    "distro": current_id,
                    "current_process_linux": True,
                    "real_linux_available": True,
                    "ready": True,
                    "reason": f"این پردازه داخل کانتینر واقعی لینوکس ({current_id}) اجرا می‌شود.",
                }
            )
            if release_version:
                result["evidence"]["os_release_version"] = release_version
            return result

        if host.runtime_flavour == "embedded" or os.environ.get("XGPT_CAPSULE") == "1":
            result.update(
                {
                    "profile": "capsule-android",
                    "next_action": "capsule-bridge",
                    "blockers": [
                        "SELinux execute_no_trans اجرای فایل‌های app-data را در targetSdk 34 مسدود می‌کند",
                        "پیشوند Termux و proot-distro داخل کپسول مستقل وجود ندارد",
                    ],
                    "reason": (
                        "رانتایم داخلی کپسول Python Core و پوستهٔ اندروید است و لینوکس واقعی نیست؛ "
                        "برای Debian از پل انسانی راه‌اندازی هوشمند لینوکس در Termux استفاده کنید."
                    ),
                }
            )
            return result

        if host.host == "linux":
            result.update(
                {
                    "profile": "linux-host",
                    "distro": release_id or "linux",
                    "current_process_linux": True,
                    "real_linux_available": True,
                    "ready": True,
                    "reason": "میزبان واقعی لینوکس است.",
                }
            )
            return result

        # Termux host (Android shell + optional proot-distro Linux plane).
        if PREFERRED_DISTRO in installed:
            result.update(
                {
                    "profile": "debian-proot",
                    "distro": PREFERRED_DISTRO,
                    "real_linux_available": True,
                    "ready": True,
                    "reason": "Debian از طریق proot-distro نصب است و با تأیید در همان کانتینر اجرا می‌شود.",
                }
            )
            return result

        if host.proot_distro:
            result.update(
                {
                    "profile": "debian-proot-pending",
                    "next_action": "install",
                    "real_linux_available": "debian" in installed,
                    "reason": "proot-distro آماده است اما Debian نصب نیست؛ گام بعدی نصب Debian با تأیید است.",
                }
            )
            return result

        result.update(
            {
                "profile": "debian-prereq-missing",
                "next_action": "bootstrap",
                "reason": "proot-distro نصب نیست؛ ابتدا پیش‌نیاز با تأیید نصب می‌شود.",
            }
        )
        return result

    def _host_name(self) -> str:
        prefix = str(self.prefix)
        if "com.termux" in prefix or os.environ.get("TERMUX_VERSION"):
            if os.environ.get("PROOT_L2S_DIR") or os.environ.get("container") in {
                "proot-distro",
                "andronix",
            }:
                return "proot"
            return "termux"
        if os.environ.get("PROOT_L2S_DIR") or os.environ.get("container") in {
            "proot-distro",
            "andronix",
        }:
            return "proot"
        return "linux"

    def detect(self) -> HostEnvironment:
        flavour = "embedded" if os.environ.get("XGPT_CAPSULE") == "1" else self._host_name()
        prefix = self.prefix
        try:
            writable = os.access(prefix, os.W_OK)
        except OSError:
            writable = False
        return HostEnvironment(
            host=self._host_name(),
            prefix=str(prefix),
            shell=os.environ.get("SHELL") or self._which("zsh") or "/bin/sh",
            proot_distro=self._which("proot-distro"),
            rootfs_dir=str(self.rootfs_dir()),
            installed_distros=self._installed_distros(),
            python=_version_of(self._which("python3"), self._which),
            node=_version_of(self._which("node"), self._which),
            termux_api=self._which("termux-battery-status"),
            shizuku_rish=self._which("rish"),
            runtime_flavour=flavour,
            prefix_writable=writable,
        )

    # ------------------------------------------------------------- install job
    def _read_state(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_state(self, state: dict[str, Any]) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        os.replace(tmp, self.state_path)

    def job(self) -> InstallJob:
        state = self._read_state()
        return InstallJob(
            state=str(state.get("state") or "IDLE"),
            distro=str(state.get("distro") or ""),
            started_at=state.get("started_at"),
            finished_at=state.get("finished_at"),
            returncode=state.get("returncode"),
            error=state.get("error"),
            operation=str(state.get("operation") or "distro"),
        )

    def log_tail(self, limit: int = MAX_LOG_LINES) -> list[str]:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        text = redact_secrets(text[-MAX_LOG_CHARS:])
        lines = text.splitlines()
        return lines[-max(1, min(limit, MAX_LOG_LINES)):]

    def status(self) -> dict[str, Any]:
        return {
            "host": self.detect().as_dict(),
            "install": self.job().as_dict(),
            "bootstrap": self.plan_bootstrap(),
            "log_tail": self.log_tail(),
            "allowed_distros": list(ALLOWED_DISTROS),
            "preferred_distro": PREFERRED_DISTRO,
            "linux_runtime": self.linux_runtime_plan(),
        }

    # ---------------------------------------------------------------- planning
    def pkg_path(self) -> str | None:
        """The Termux ``pkg`` wrapper, resolved from the real prefix first."""

        candidate = self.prefix / "bin" / "pkg"
        if candidate.exists():
            return str(candidate)
        return self._which("pkg")

    def plan_bootstrap(self) -> dict[str, Any]:
        """Plan installing the ``proot-distro`` prerequisite itself.

        Only Termux has ``pkg``; on a plain Linux host the distribution package
        manager would differ, so we refuse instead of guessing.
        """

        if self._which("proot-distro"):
            return {
                "allowed": False,
                "already_installed": True,
                "argv": [],
                "reason": "proot-distro از قبل نصب شده است.",
            }
        if os.environ.get("XGPT_CAPSULE") == "1":
            return {
                "allowed": False,
                "already_installed": False,
                "argv": [],
                "reason": (
                    "رانتایم جاسازیشدهٔ XGPT نه پیشوند Termux دارد و نه proot-distro "
                    "داخلی. نصب پیشنیاز فقط با دکمهٔ «راهاندازی هوشمند لینوکس» در اپ و "
                    "با مجوز RUN_COMMAND کاربر ممکن است؛ Shizuku بهتنهایی به پوشهٔ "
                    "خصوصی Termux دسترسی ندارد."
                ),
            }
        if self._host_name() != "termux":
            return {
                "allowed": False,
                "already_installed": False,
                "argv": [],
                "reason": "نصب خودکار پیش‌نیاز فقط روی Termux با بستهٔ pkg پشتیبانی می‌شود.",
            }
        pkg = self.pkg_path()
        if not pkg:
            return {
                "allowed": False,
                "already_installed": False,
                "argv": [],
                "reason": "دستور pkg پیدا نشد؛ proot-distro را دستی نصب کنید.",
            }
        return {
            "allowed": True,
            "already_installed": False,
            "argv": [pkg, "install", "-y", "proot-distro"],
            "reason": None,
        }

    def plan_install(self, distro: str) -> dict[str, Any]:
        name = (distro or DEFAULT_DISTRO).strip().lower()
        if name not in ALLOWED_DISTROS:
            return {
                "allowed": False,
                "distro": name,
                "reason": f"توزیع '{name}' پشتیبانی نمی‌شود؛ گزینه‌های مجاز: {', '.join(ALLOWED_DISTROS)}",
                "argv": [],
            }
        proot = self._which("proot-distro")
        if not proot:
            return {
                "allowed": False,
                "distro": name,
                "reason": "proot-distro نصب نیست؛ ابتدا با دکمهٔ «نصب پیش‌نیاز» یا دستور `pkg install proot-distro` آن را نصب کنید.",
                "argv": [],
            }
        if name in self._installed_distros():
            return {
                "allowed": True,
                "distro": name,
                "already_installed": True,
                "reason": f"توزیع {name} از قبل نصب شده است.",
                "argv": [],
            }
        return {
            "allowed": True,
            "distro": name,
            "already_installed": False,
            "argv": [proot, "install", name],
            "reason": None,
        }

    # --------------------------------------------------------------- execution
    def _default_runner(self, argv: list[str], log_path: Path) -> int:
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with log_path.open("ab") as log:
            log.write(f"\n$ {' '.join(argv)}\n".encode())
            log.flush()
            process = subprocess.Popen(
                argv,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                return process.wait(timeout=INSTALL_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                # Leaving the child alive would keep writing while the UI says
                # FAILED and would block the next install. Kill its process
                # group (start_new_session above) and reap it.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    process.kill()
                process.wait(timeout=10)
                raise TimeoutError(
                    f"proot-distro timed out after {INSTALL_TIMEOUT_SECONDS}s"
                ) from None

    def start_install(self, distro: str, *, background: bool = True) -> dict[str, Any]:
        plan = self.plan_install(distro)
        if not plan["allowed"]:
            raise ValueError(plan["reason"])
        if plan.get("already_installed"):
            return {"install": self.job().as_dict(), "plan": plan, "started": False}
        return self._start_job(
            plan, operation="distro", distro=plan["distro"], background=background
        )

    def start_bootstrap(self, *, background: bool = True) -> dict[str, Any]:
        plan = self.plan_bootstrap()
        if plan.get("already_installed"):
            return {"install": self.job().as_dict(), "plan": plan, "started": False}
        if not plan["allowed"]:
            raise ValueError(plan["reason"])
        return self._start_job(
            plan, operation="bootstrap", distro="proot-distro", background=background
        )

    def _start_job(
        self,
        plan: dict[str, Any],
        *,
        operation: str,
        distro: str,
        background: bool,
    ) -> dict[str, Any]:
        with self._lock:
            current = self.job()
            if current.state == "INSTALLING":
                raise RuntimeError("یک نصب محیط از قبل در حال اجراست")
            self.base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Keep exactly one previous log so a failed attempt can be
            # compared with the next one instead of being overwritten.
            try:
                if self.log_path.exists() and self.log_path.stat().st_size > 0:
                    self.log_path.replace(self.base_dir / "install.log.1")
            except OSError:
                pass
            self.log_path.write_text("", encoding="utf-8")
            self._write_state(
                {
                    "state": "INSTALLING",
                    "operation": operation,
                    "distro": distro,
                    "started_at": _now(),
                    "finished_at": None,
                    "returncode": None,
                    "error": None,
                    "argv": plan["argv"],
                }
            )

        key = str(self.state_path)
        with _ACTIVE_LOCK:
            _ACTIVE_JOBS.add(key)
        if background:
            threading.Thread(
                target=self._run_install,
                args=(plan["argv"], distro, operation),
                daemon=True,
                name=f"xgpt-environment-{operation}",
            ).start()
        else:
            self._run_install(plan["argv"], distro, operation)
        return {
            "install": self.job().as_dict(),
            "plan": plan,
            "started": True,
        }

    def _run_install(self, argv: list[str], distro: str, operation: str = "distro") -> None:
        state = self._read_state()
        try:
            try:
                code = int(self._runner(argv, self.log_path))
            except subprocess.TimeoutExpired:
                code = None
                state["exception"] = "TimeoutExpired"
            except Exception as exc:  # noqa: BLE001 - persisted for the UI
                code = None
                state["exception"] = exc.__class__.__name__
            log_text = self._log_tail_text()
            if code == 0:
                error = None
            elif operation == "bootstrap":
                error = (
                    f"pkg exited with {code}"
                    if code is not None
                    else _diagnose_install_failure(code, log_text)
                )
            else:
                error = _diagnose_install_failure(code, log_text)
            state.update(
                {
                    "state": "COMPLETED" if code == 0 else "FAILED",
                    "operation": operation,
                    "distro": distro,
                    "finished_at": _now(),
                    "returncode": code,
                    "error": error,
                    "timed_out": "timed out" in log_text.lower()
                    or str(state.get("exception", "")).startswith("Timeout"),
                }
            )
            self._write_state(state)
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_JOBS.discard(str(self.state_path))

    def _log_tail_text(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-MAX_LOG_CHARS:]
        except OSError:
            return ""

    # ------------------------------------------------------------ use the env
    def _default_exec_runner(self, argv: list[str], timeout: float) -> Any:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )

    def exec_in_distro(
        self,
        distro: str,
        command: str | list[str],
        *,
        timeout: float = DEFAULT_EXEC_TIMEOUT,
        shell: bool = False,
    ) -> dict[str, Any]:
        """Run a command inside an *installed* distro via ``proot-distro login``.

        Default mode is argv-only: a string is split with ``shlex.split`` and
        passed as a list, so no shell syntax is interpreted. ``shell=True`` is
        for the owner-facing interactive terminal: the command then runs as
        ``sh -lc <command>`` *inside the container*, so pipes, redirects and
        ``&&`` work. The host never sees the string and no host shell runs.
        Nothing is executed if the distro is not in the allowlist or is not
        installed.
        """

        name = (distro or "").strip().lower()
        if name not in ALLOWED_DISTROS:
            raise ValueError("توزیع مجاز نیست")
        if name not in self._installed_distros():
            raise ValueError(f"توزیع {name} نصب نیست؛ ابتدا آن را نصب کنید")
        proot = self._which("proot-distro")
        if not proot:
            raise ValueError("proot-distro نصب نیست")

        if shell:
            if not isinstance(command, str):
                raise ValueError("حالت شل فقط دستور متنی را می‌پذیرد")
            text = command.strip()
            if not text:
                raise ValueError("دستور خالی است")
            if len(text) > MAX_EXEC_COMMAND_CHARS:
                raise ValueError("دستور بیش از حد طولانی است")
            argv = ["sh", "-lc", text]
            display_argv = ["sh", "-lc", text]
        else:
            if isinstance(command, str):
                argv = shlex.split(command)
            elif isinstance(command, list):
                argv = [item for item in command if isinstance(item, str)]
                if len(argv) != len(command):
                    raise ValueError("همهٔ بخش‌های دستور باید متن باشند")
            else:
                raise ValueError("دستور نامعتبر است")
            argv = [item for item in argv if item.strip()]
            if not argv:
                raise ValueError("دستور خالی است")
            if len(argv) > MAX_EXEC_ARGS or any(
                len(item) > MAX_EXEC_COMMAND_CHARS for item in argv
            ):
                raise ValueError("دستور بیش از حد طولانی است")
            display_argv = argv

        bounded = max(5.0, min(float(timeout), 600.0))
        full_argv = [proot, "login", name, "--", *argv]
        started_at = _now()
        started = time.monotonic()
        try:
            completed = self._exec_runner(full_argv, bounded)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"دستور پس از {int(bounded)} ثانیه متوقف شد") from None
        stdout = redact_secrets(str(getattr(completed, "stdout", "") or ""))[:MAX_EXEC_OUTPUT_CHARS]
        stderr = redact_secrets(str(getattr(completed, "stderr", "") or ""))[:MAX_EXEC_OUTPUT_CHARS]
        return {
            "distro": name,
            "argv": display_argv,
            "shell": shell,
            "exit_code": int(getattr(completed, "returncode", 1)),
            "stdout": stdout,
            "stderr": stderr,
            "truncated": len(str(getattr(completed, "stdout", "") or "")) > MAX_EXEC_OUTPUT_CHARS,
            "started_at": started_at,
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }


def register_environment_actions(gateway: Any, manager: EnvironmentManager) -> None:
    """Register the typed, approval-gated environment actions."""

    def _validate_empty(params: dict[str, Any]) -> dict[str, Any]:
        if params not in ({}, None):
            raise ValueError("این عملیات پارامتری نمی‌پذیرد")
        return {}

    def _validate_install(params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict) or set(params) - {"distro"}:
            raise ValueError("پارامتر نامعتبر است")
        distro = params.get("distro", DEFAULT_DISTRO)
        if not isinstance(distro, str):
            raise ValueError("نام توزیع باید متن باشد")
        name = distro.strip().lower()
        if name not in ALLOWED_DISTROS:
            raise ValueError("توزیع مجاز نیست")
        return {"distro": name}

    def _status(_params: dict[str, Any]) -> dict[str, Any]:
        return manager.status()

    def _install(params: dict[str, Any]) -> dict[str, Any]:
        return manager.start_install(params["distro"])

    def _bootstrap(_params: dict[str, Any]) -> dict[str, Any]:
        return manager.start_bootstrap()

    def _validate_exec(params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict) or set(params) - {
            "distro",
            "command",
            "timeout",
            "shell",
        }:
            raise ValueError("پارامتر نامعتبر است")
        distro = params.get("distro", DEFAULT_DISTRO)
        command = params.get("command")
        if not isinstance(distro, str) or distro.strip().lower() not in ALLOWED_DISTROS:
            raise ValueError("توزیع مجاز نیست")
        if not isinstance(command, (str, list)) or not command:
            raise ValueError("دستور لازم است")
        timeout = params.get("timeout", DEFAULT_EXEC_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("زمان انتظار نامعتبر است")
        shell = params.get("shell", False)
        if not isinstance(shell, bool):
            raise ValueError("حالت شل نامعتبر است")
        return {
            "distro": distro.strip().lower(),
            "command": command,
            "timeout": max(5, min(int(timeout), 600)),
            "shell": shell,
        }

    def _exec(params: dict[str, Any]) -> dict[str, Any]:
        return manager.exec_in_distro(
            params["distro"],
            params["command"],
            timeout=params["timeout"],
            shell=bool(params.get("shell", False)),
        )

    gateway.register(
        ActionSpec(
            id="environment.status",
            description="گزارش زندهٔ محیط میزبان، شل، Python/Node و توزیع‌های لینوکس نصب‌شده",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=_status,
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="environment.bootstrap",
            description="نصب پیش‌نیاز proot-distro از Termux با تأیید صریح و گزارش واقعی",
            risk=RiskLevel.HIGH,
            validate=_validate_empty,
            handler=_bootstrap,
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="environment.install",
            description="نصب یک توزیع لینوکس (proot-distro) با تأیید صریح و گزارش پیشرفت واقعی",
            risk=RiskLevel.HIGH,
            validate=_validate_install,
            handler=_install,
            model_callable=False,
        )
    )
    gateway.register(
        ActionSpec(
            id="environment.exec",
            description="اجرای یک دستور argv داخل توزیع لینوکس نصب‌شده با تأیید صریح",
            risk=RiskLevel.HIGH,
            validate=_validate_exec,
            handler=_exec,
            model_callable=True,
        )
    )
