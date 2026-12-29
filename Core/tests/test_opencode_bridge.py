from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from xgpt_os.config import ProviderConfig
from xgpt_os.providers import discovery, templates
from xgpt_os.providers.base import ChatMessage, ProviderFailure
from xgpt_os.providers.opencode_bridge import (
    OpenCodeBridgeProvider,
    build_prompt,
    extract_text,
    normalize_zen_catalog,
)


def _config() -> ProviderConfig:
    return ProviderConfig(
        id="opencode-bridge",
        name="OpenCode Free Bridge",
        base_url="https://opencode.ai/zen",
        model="deepseek-v4.1-flash-free",
        api_key_env="",
        cost_class="free",
        priority=8,
        key_optional=True,
        enabled=True,
    )


def _zen_payload() -> dict:
    return {
        "data": [
            {
                "id": "deepseek-v4.1-flash-free",
                "name": "DeepSeek Free",
                "type": "chat",
                "modalities": {"input": ["text", "image/png"], "output": ["text"]},
                "capabilities": {
                    "tools": {"supported": True},
                    "reasoning": {"supported": True},
                    "structured_output": True,
                },
                "limit": {"context": 200000, "output": 32000},
                "cost": {
                    "text": {
                        "input": {"price": 0},
                        "output": {"price": 0},
                    }
                },
            },
            {
                "id": "paid-model",
                "name": "Paid",
                "type": "chat",
                "modalities": {"input": ["text"], "output": ["text"]},
                "cost": {
                    "text": {
                        "input": {"price": 1.0},
                        "output": {"price": 2.0},
                    }
                },
            },
            {
                "id": "text-embedding-3-small",
                "name": "Embedding",
                "type": "embedding",
                "modalities": {"input": ["text"], "output": ["text"]},
                "cost": {"text": {"input": {"price": 0.0}, "output": {"price": 0.0}}},
            },
        ]
    }


def test_catalog_keeps_only_free_chat_models_and_maps_capabilities() -> None:
    models = normalize_zen_catalog(_zen_payload())
    assert [model["id"] for model in models] == ["deepseek-v4.1-flash-free"]
    model = models[0]
    assert model["isFree"] is True
    assert model["context_length"] == 200000
    assert model["max_completion_tokens"] == 32000
    # The bridge drops tools/response_format/reasoning_effort, so it must not
    # advertise them even if the nested OpenCode model supports them.
    assert model["supported_parameters"] == []
    assert "tools" not in model["supported_parameters"]
    assert "response_format" not in model["supported_parameters"]
    assert "reasoning" not in model["supported_parameters"]
    assert "image/png" in model["input_modalities"]


def test_prompt_labels_system_and_keeps_recent_turns() -> None:
    prompt = build_prompt(
        [
            ChatMessage("system", "Answer in Persian."),
            ChatMessage("user", "سلام"),
            ChatMessage("assistant", "سلام!"),
            ChatMessage("tool", "exit 0"),
        ]
    )
    assert prompt.startswith("System instructions")
    assert "User: سلام" in prompt
    assert "Assistant: سلام!" in prompt
    assert "Tool result: exit 0" in prompt


def test_extract_text_ignores_noise_and_metadata() -> None:
    raw = "\n".join(
        [
            json.dumps({"type": "step_start"}),
            json.dumps({"type": "text", "part": {"text": "قسمت اول "}}),
            json.dumps({"type": "text", "part": {"text": "دوم"}}),
            "not json",
            json.dumps({"type": "step_finish", "cost": 0}),
        ]
    )
    assert extract_text(raw) == "قسمت اول دوم"


def test_extract_text_strips_transport_retry_logs_from_the_answer() -> None:
    # The CLI sometimes emits an undici retry line inside a text part. It is a
    # transport log, never the assistant's answer, so it must be dropped whole.
    raw = "\n".join(
        [
            json.dumps(
                {"type": "text", "part": {"text": "Retry due to: ECONNRESET attempt 1\n"}}
            ),
            json.dumps({"type": "text", "part": {"text": "پاسخ واقعی"}}),
        ]
    )
    assert extract_text(raw) == "پاسخ واقعی"


def test_transport_failure_is_retryable_and_never_becomes_an_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _stub_binary(
        tmp_path,
        "echo 'Retry due to: ECONNRESET attempt 1' >&2\nexit 1\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))

    error = caught.value
    assert error.kind == "transport"
    assert error.retryable is True
    assert error.retry_after == 5.0
    assert "ECONNRESET" not in error.message


def test_noise_only_output_is_a_transport_failure_not_empty_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _stub_binary(
        tmp_path,
        "printf '%s\\n' "
        "'{\"type\":\"text\",\"part\":{\"text\":\"fetch failed ECONNRESET\"}}'\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))

    assert caught.value.kind == "transport"
    assert caught.value.retryable is True


def _stub_binary(tmp_path: Path, body: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "opencode"
    stub.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    stub.chmod(0o755)
    return bin_dir


def test_complete_runs_isolated_read_only_bridge_and_parses_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args_file = tmp_path / "args.txt"
    bin_dir = _stub_binary(
        tmp_path,
        'printf "%s\\n" "$@" > "$ARGS_FILE"\n'
        "printf '%s\\n' '{\"type\":\"text\",\"part\":{\"text\":\"پاسخ پل\"}}'\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("ARGS_FILE", str(args_file))
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    result = asyncio.run(
        provider.complete([ChatMessage("user", "سلام، جواب بده")])
    )

    assert result.text == "پاسخ پل"
    assert result.model == "opencode/deepseek-v4.1-flash-free"
    args = args_file.read_text(encoding="utf-8").splitlines()
    assert args[0] == "run"
    assert "--standalone" in args
    assert "--agent" in args and args[args.index("--agent") + 1] == "plan"
    assert args[args.index("--model") + 1] == "opencode/deepseek-v4.1-flash-free"
    assert args[-1].startswith("User: سلام")


def test_bridge_security_policy_denial_is_not_retried_and_hides_raw_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _stub_binary(
        tmp_path,
        "echo 'AI.Error: Access denied by security policy. secret-route' >&2\nexit 1\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))

    error = caught.value
    assert error.kind == "policy_blocked"
    assert error.retryable is False
    assert error.auth_error is False
    assert "security policy" in error.message
    assert "secret-route" not in error.message


def test_bridge_region_denial_is_not_retried_and_has_a_clean_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _stub_binary(
        tmp_path,
        "echo 'AI.Error: This model is not available in your country' >&2\nexit 1\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))

    error = caught.value
    assert error.kind == "region_blocked"
    assert error.retryable is False
    assert error.auth_error is False
    assert "region" in error.message
    assert "country" not in error.message


def test_bridge_rate_limit_is_retryable_and_never_echoes_the_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _stub_binary(
        tmp_path,
        "echo 'Free usage limit reached: secret-output' >&2\nexit 1\n",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XGPT_OPENCODE_BRIDGE_DIR", str(tmp_path / "state"))

    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))

    error = caught.value
    assert error.kind == "rate_limit"
    assert error.retryable is True
    assert error.retry_after == 120.0
    assert "secret-output" not in error.message


def test_missing_binary_is_an_honest_unavailable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    provider = OpenCodeBridgeProvider(_config(), timeout_seconds=60)
    assert provider.configured is False
    with pytest.raises(ProviderFailure) as caught:
        asyncio.run(provider.complete([ChatMessage("user", "hi")]))
    assert caught.value.kind == "bridge_unavailable"
    assert caught.value.retryable is False


def test_discovery_requires_explicit_bridge_opt_in() -> None:
    ids = {config.id for config in discovery.discover_providers({})}
    assert "opencode-bridge" not in ids
    ids = {
        config.id
        for config in discovery.discover_providers(
            {"XGPT_ENABLE_OPENCODE_BRIDGE": "1"}
        )
    }
    assert "opencode-bridge" in ids


def test_zen_console_is_discovered_from_its_own_key() -> None:
    configs = {
        config.id: config
        for config in discovery.discover_providers({"OPENCODE_API_KEY": "oc_test"})
    }
    assert "opencode-zen" in configs
    assert configs["opencode-zen"].base_url == "https://opencode.ai/inference"


def test_both_templates_are_public_and_keyless_bridge_has_no_env_var() -> None:
    bridge = templates.get_template("opencode-bridge")
    zen = templates.get_template("opencode-zen")
    assert bridge is not None and bridge.key_optional is True
    assert bridge.env_var == ""
    assert zen is not None and zen.env_var == "OPENCODE_API_KEY"
