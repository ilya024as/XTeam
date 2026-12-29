from __future__ import annotations

from typing import Any

from xgpt_os.core.intent import IntentEngine


def test_intent_recognises_self_introduction_requests() -> None:
    engine = IntentEngine()
    for text in (
        "خودت را معرفی کن",
        "چیکار میتونی بکنی؟",
        "قابلیت های مخصوص خودت رو بگو",
        "what can you do?",
    ):
        result = engine.analyze(text)
        assert result.id == "assistant.introduce", (text, result.id)


def test_introduction_is_human_and_grounded_in_live_state(app: Any) -> None:
    autopilot = app.state.autopilot
    intent = {
        "id": "assistant.introduce",
        "normalized": "خودت را معرفی کن",
        "autonomous": True,
    }
    assert autopilot.handles(intent) is True

    result = autopilot._introduce(intent)
    report = result.report

    assert result.status == "completed"
    assert result.data["verified"] is True and result.data["read_only"] is True
    assert "XGPT OS" in report
    assert "وضعیت زنده" in report
    assert "قابلیت ثبتشده" in report
    assert "دروازهٔ اجرا" in report
    assert "بدون شاهد" in report
    # No private paths or secret material leaks into a conversational answer.
    assert "/data/data/" not in report
    assert "TOKEN" not in report
    assert "API_KEY" not in report
    # The final nudge is a real capability the engine can answer next.
    assert "قابلیتهای اختصاصیات" in report
