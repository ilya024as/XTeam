"""Persian acceptance cases from the XGPT OS mission (Mission 7 seed).

These are real Persian sentences that the product must understand. Cases that
the current ``IntentEngine`` gets wrong are kept as ``xfail(strict=True)``: the
defect stays visible in every run, and the suite fails (XPASS) as soon as the
defect is fixed, which is the signal to drop the marker.

Evidence for each xfail is recorded in
``docs/audit/REPOSITORY_AUDIT.md`` (finding F-INTENT-*).
"""

from __future__ import annotations

import pytest

from xgpt_os.core.intent import IntentContext, IntentEngine

MUTATING_IDS = {
    "filesystem.delete",
    "filesystem.write",
    "filesystem.edit",
    "filesystem.create",
    "tool.run",
    "shell.execute",
    "git.modify",
    "code.modify",
    "memory.delete",
}

_ENGINE = IntentEngine()


def _analyze(text: str, context: IntentContext | None = None):
    return _ENGINE.analyze(text, context or IntentContext())


def test_self_repair_request_is_engineering_intent() -> None:
    result = _analyze("خودت مشکل رو پیدا کن و درستش کن")
    assert result.id in {"self.engineering", "self.repair"}
    assert result.language == "fa"


def test_shizuku_connection_question_is_device_diagnosis() -> None:
    result = _analyze("ببین چرا شیزوکو وصل نمیشه")
    assert result.id == "device.diagnose"


def test_terminal_request_stays_in_terminal_domain() -> None:
    result = _analyze("ترمینال رو از داخل برنامه بالا بیار")
    assert result.id.startswith("terminal")


@pytest.mark.xfail(
    strict=True,
    reason="F-INTENT-2: 'do not touch these files' is mapped to tool.run (a mutating intent)",
)
def test_do_not_touch_constraint_is_not_a_mutating_intent() -> None:
    result = _analyze("این فایل‌ها رو دست نزن")
    assert result.id not in MUTATING_IDS


@pytest.mark.xfail(
    strict=True,
    reason="F-INTENT-3: negation 'بدون پاک کردن' is ignored; resolves to filesystem.delete",
)
def test_negated_delete_does_not_resolve_to_delete() -> None:
    result = _analyze("بدون پاک کردن پروژه، خطا رو رفع کن")
    assert result.id != "filesystem.delete"


@pytest.mark.xfail(
    strict=True,
    reason="F-INTENT-4: no model/provider switch intent exists; falls back to general.chat",
)
def test_next_free_model_request_is_not_plain_chat() -> None:
    result = _analyze("مدل رایگان بعدی رو امتحان کن")
    assert result.id != "general.chat"


def test_previous_step_continuation_uses_context() -> None:
    context = IntentContext(last_intent="device.diagnose")
    result = _analyze("مرحله قبلی رو ادامه بده", context)
    assert result.id == "device.diagnose"
    assert result.context_used is True
