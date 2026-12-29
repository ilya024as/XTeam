"""Evidence-based audit of the single dashboard's design and tooling.

XGPT should be able to answer "what does the dashboard still lack, and what
should I do next?" from measurements of the real frontend tree, not from a
guess. This module inventories the dashboard sources (components, tokens,
dependencies, tests, bundle) and turns the observations into deterministic
findings with a concrete recommendation and a priority.

It is read-only. It never edits files, installs packages, or runs a build; the
only execution path is the existing repository tooling that a human can call
separately.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from xgpt_os.core.policy import ActionSpec
from xgpt_os.schemas import RiskLevel

_TOKEN = re.compile(r"^\s*(--[a-z0-9-]+)\s*:", re.MULTILINE)
_MEDIA = re.compile(r"@media\b")
_KEYFRAMES = re.compile(r"@keyframes\b")
_ARIA = re.compile(r"aria-[a-z]+=")
_TEST_HINT = re.compile(r"(test|spec)\.(tsx?|jsx?)$")

# Libraries XGPT considers part of a professional, animated, accessible
# dashboard. The audit reports whether each one is present, not whether it is
# mandatory for correctness.
PROFESSIONAL_LIBRARIES: dict[str, str] = {
    "framer-motion": "انیمیشن و ترنزیشنهای نرم",
    "clsx": "ترکیب امن کلاسها",
    "date-fns": "زمان نسبی و تاریخ محلی",
    "react-error-boundary": "جداسازی خطای هر بخش",
    "axe-core": "بررسی دسترسپذیری",
}

MAX_FILES = 400
MAX_RECOMMENDATIONS = 12


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    title: str
    state: str  # PASS | WARN | FAIL
    detail: str
    recommendation: str
    priority: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class UIAudit:
    """Measure the dashboard and explain what is missing in priority order."""

    def __init__(self, frontend_dir: Path) -> None:
        self.frontend_dir = Path(frontend_dir)
        self.src = self.frontend_dir / "src"
        self.styles = self.src / "styles.css"
        self.package = self.frontend_dir / "package.json"
        self.index = self.frontend_dir / "index.html"
        self.dist = self.frontend_dir / "dist" / "assets"

    # ------------------------------------------------------------ measurements
    def _sources(self) -> list[Path]:
        try:
            files = [
                item
                for item in self.src.rglob("*")
                if item.is_file() and item.suffix in {".ts", ".tsx", ".css"}
            ]
        except OSError:
            return []
        return sorted(files)[:MAX_FILES]

    def _read(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _dependencies(self) -> dict[str, str]:
        try:
            payload = json.loads(self.package.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        merged: dict[str, str] = {}
        for key in ("dependencies", "devDependencies"):
            section = payload.get(key)
            if isinstance(section, dict):
                merged.update({str(k): str(v) for k, v in section.items()})
        return merged

    def _tokens(self) -> list[str]:
        return sorted(set(_TOKEN.findall(self._read(self.styles))))

    def _largest_bundle(self) -> tuple[str | None, int]:
        try:
            candidates = [
                item
                for item in self.dist.glob("*.js")
                if item.is_file() and not item.name.endswith(".map")
            ]
        except OSError:
            return None, 0
        if not candidates:
            return None, 0
        largest = max(candidates, key=lambda item: item.stat().st_size)
        return largest.name, largest.stat().st_size

    def _all_source(self) -> str:
        return "\n".join(self._read(path) for path in self._sources())

    # ---------------------------------------------------------------- findings
    def findings(self) -> list[Finding]:
        deps = self._dependencies()
        source = self._all_source()
        styles = self._read(self.styles)
        index = self._read(self.index)
        tokens = self._tokens()
        tests = [path for path in self._sources() if _TEST_HINT.search(path.name)]
        bundle_name, bundle_bytes = self._largest_bundle()

        results: list[Finding] = []

        def add(
            id_: str,
            title: str,
            ok: bool,
            detail: str,
            recommendation: str,
            priority: int,
            *,
            hard: bool = False,
        ) -> None:
            state = "PASS" if ok else ("FAIL" if hard else "WARN")
            results.append(
                Finding(id_, title, state, detail, "" if ok else recommendation, priority)
            )

        add(
            "motion",
            "انیمیشن و ترنزیشن",
            "framer-motion" in deps or bool(_KEYFRAMES.search(styles)),
            "framer-motion" if "framer-motion" in deps else "CSS keyframes",
            "یک کتابخانهٔ انیمیشن (framer-motion) یا keyframes هدفمند اضافه کنید.",
            3,
        )
        add(
            "reduced-motion",
            "احترام به کاهش حرکت",
            "prefers-reduced-motion" in styles,
            "در CSS بررسی می‌شود" if "prefers-reduced-motion" in styles else "پوشش داده نشده",
            "با @media (prefers-reduced-motion: reduce) انیمیشن‌ها را برای کاربر حساس خاموش کنید.",
            4,
        )
        add(
            "rtl",
            "راست‌به‌چپ",
            'dir="rtl"' in index or "direction: rtl" in styles,
            "RTL تنظیم شده" if ('dir="rtl"' in index or "direction: rtl" in styles) else "نامشخص",
            "صفحه و استایل را صریحاً RTL کنید.",
            5,
            hard=True,
        )
        add(
            "tokens",
            "توکن‌های طراحی",
            len(tokens) >= 12,
            f"{len(tokens)} توکن CSS",
            "پالت، شعاع و سایه را به توکن‌های مشترک منتقل کنید تا ظاهر یکدست بماند.",
            4,
        )
        add(
            "responsive",
            "ریسپانسیو",
            len(_MEDIA.findall(styles)) >= 4,
            f"{len(_MEDIA.findall(styles))} media query",
            "برای موبایل، تبلت و دسکتاپ breakpointهای صریح اضافه کنید.",
            3,
        )
        add(
            "accessibility",
            "دسترس‌پذیری",
            bool(_ARIA.search(source)) and "axe-core" in deps,
            "aria + axe-core" if (bool(_ARIA.search(source)) and "axe-core" in deps) else "ناقص",
            "برای کنترل‌های تعاملی aria-label بگذارید و axe-core را در تست‌ها فعال کنید.",
            5,
        )
        add(
            "error-boundary",
            "مرز خطا",
            "react-error-boundary" in deps and "ErrorBoundary" in source,
            "react-error-boundary" if "react-error-boundary" in deps else "وجود ندارد",
            "هر بخش را در ErrorBoundary بگذارید تا خطای یک پنل کل داشبورد را سفید نکند.",
            5,
        )
        add(
            "lazy",
            "تقسیم کد",
            "lazy(" in source or "import(" in source,
            "dynamic import" if ("lazy(" in source or "import(" in source) else "بدون lazy",
            "پنل‌های سنگین را با React.lazy/import() جدا کنید تا بار اول سبک‌تر باشد.",
            3,
        )
        add(
            "tests",
            "تست رابط",
            len(tests) >= 5,
            f"{len(tests)} فایل تست",
            "برای پنل‌های اصلی تست رندر و حالت خالی/خطا اضافه کنید.",
            4,
        )
        add(
            "bundle",
            "اندازهٔ باندل",
            0 < bundle_bytes <= 550_000,
            f"{bundle_name or '—'} · {bundle_bytes // 1024} KB" if bundle_bytes else "باندل ساخته نشده",
            "باندل اصلی بزرگ است؛ پنل‌های غیرضروری را lazy-load کنید یا کتابخانه‌های سنگین را حذف کنید.",
            4,
        )

        for library, purpose in PROFESSIONAL_LIBRARIES.items():
            present = library in deps
            results.append(
                Finding(
                    f"lib:{library}",
                    f"کتابخانهٔ {library}",
                    "PASS" if present else "WARN",
                    purpose if present else "نصب نشده",
                    "" if present else f"{library} را برای «{purpose}» اضافه کنید.",
                    2,
                )
            )

        return results

    def snapshot(self) -> dict[str, Any]:
        findings = self.findings()
        total = len(findings)
        passed = sum(1 for item in findings if item.state == "PASS")
        score = round(100 * passed / total) if total else 0
        recommendations = [
            {
                "id": item.id,
                "title": item.title,
                "state": item.state,
                "priority": item.priority,
                "action": item.recommendation,
            }
            for item in sorted(
                (f for f in findings if f.state != "PASS"),
                key=lambda f: (-f.priority, f.id),
            )
        ][:MAX_RECOMMENDATIONS]
        return {
            "score": score,
            "counts": {
                "total": total,
                "pass": passed,
                "warn": sum(1 for item in findings if item.state == "WARN"),
                "fail": sum(1 for item in findings if item.state == "FAIL"),
            },
            "findings": [item.as_dict() for item in findings],
            "recommendations": recommendations,
            "inventory": {
                "components": sorted(
                    path.name for path in self._sources() if path.suffix == ".tsx"
                ),
                "tokens": self._tokens(),
                "dependencies": sorted(self._dependencies()),
                "tests": sorted(path.name for path in self._sources() if _TEST_HINT.search(path.name)),
            },
        }


def register_ui_actions(gateway: Any, audit: UIAudit) -> None:
    """Expose the read-only audit to the assistant and the dashboard."""

    def _validate_empty(params: dict[str, Any]) -> dict[str, Any]:
        if params not in ({}, None):
            raise ValueError("این عملیات پارامتری نمی‌پذیرد")
        return {}

    def _snapshot(_params: dict[str, Any]) -> dict[str, Any]:
        return audit.snapshot()

    gateway.register(
        ActionSpec(
            id="ui.audit",
            description="گزارش اندازه‌گیری‌شده از طراحی، کتابخانه‌ها، انیمیشن و شکاف‌های داشبورد",
            risk=RiskLevel.LOW,
            validate=_validate_empty,
            handler=_snapshot,
            model_callable=True,
        )
    )
