"""The builder handoff must prove the two things an APK can silently lack.

Observed on the real CI artifact of run 49168754411 (`9a40c6e`): the APK carried
only `classes*.dex` and `assets/offline.html`, no `assets/runtime.zip`, and its
certificate was the runner's `CN=Android Debug` — yet `verify_apk.sh` printed
`APK VERIFY OK`. Both facts mean the same product-level failure: the file cannot
replace the installed app and cannot run without Termux. These tests pin the
gates that make those two failures impossible to hand off as a product.
"""

from __future__ import annotations

import io
import re
import subprocess
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
VERIFY = REPO / "android" / "verify_apk.sh"
BUILDER = REPO / "android" / "builder" / "build_on_builder.sh"


def _script(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _fake_capsule(
    tmp_path: Path,
    *,
    bundle: str = "complete",
    stamp: str | None = "202612122056",
) -> Path:
    """A zip shaped like the proof APK, optionally with a real inner engine."""
    apk = tmp_path / "app-debug.apk"
    html = (
        "<script>bridge.start(); bridge.setAdvanced(true);</script>"
        "<span id='chipShizuku'></span>"
    )
    with zipfile.ZipFile(apk, "w") as zf:
        zf.writestr("assets/offline.html", html)
        zf.writestr("classes.dex", "RISH_APPLICATION_ID")
        zf.writestr("classes2.dex", "com.xgpt.os.MainActivity")
        if bundle == "none":
            return apk
        entries = {"bin/python3": b"#interp", "app/standalone.py": b"#entry"}
        if bundle == "complete":
            entries["app/project.tar.gz"] = b"\x1f\x8b\x08\x00"
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as izf:
            for name, data in entries.items():
                izf.writestr(name, data)
        zf.writestr("assets/runtime.zip", inner.getvalue())
        if stamp is not None:
            zf.writestr("assets/runtime.version", stamp + "\n")
    return apk


def _verify(apk: Path, *args: str) -> str:
    proc = subprocess.run(
        ["bash", str(VERIFY), *args, str(apk)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout + proc.stderr)


def test_a_shell_only_apk_passes_without_the_runtime_gate(tmp_path: Path) -> None:
    # This is the proof-build contract, and it is exactly why the gate exists:
    # the script has nothing to say about a missing engine unless asked. Other
    # checks legitimately fail on a synthetic zip (aapt cannot parse one), so
    # only the absence of the runtime gate is asserted here.
    text = _verify(_fake_capsule(tmp_path, bundle="none"))
    assert "runtime bundle shipped" not in text


def test_the_runtime_gate_rejects_a_shell_only_apk(tmp_path: Path) -> None:
    text = _verify(_fake_capsule(tmp_path, bundle="none"), "--require-runtime")
    assert "FAIL" in text and "runtime bundle shipped" in text
    assert "no assets/runtime.zip" in text
    assert "APK VERIFY OK" not in text


def test_the_runtime_gate_accepts_a_shipped_engine(tmp_path: Path) -> None:
    text = _verify(_fake_capsule(tmp_path), "--require-runtime")
    assert re.search(r"PASS\s+runtime bundle shipped", text)
    assert "build stamp 202612122056" in text


def test_the_gate_rejects_a_bundle_without_the_entry_payload(tmp_path: Path) -> None:
    # A zip named runtime.zip that lacks the project payload would extract into
    # a runtime that starts nothing, which is worse than a red gate.
    text = _verify(_fake_capsule(tmp_path, bundle="partial"), "--require-runtime")
    assert re.search(r"FAIL\s+runtime bundle shipped", text)
    assert "app/project.tar.gz" in text


def test_the_gate_rejects_a_bundle_without_a_build_stamp(tmp_path: Path) -> None:
    text = _verify(_fake_capsule(tmp_path, stamp=None), "--require-runtime")
    assert re.search(r"FAIL\s+runtime bundle shipped", text)
    assert "build stamp" in text


def test_the_builder_signs_with_the_handoff_keystore() -> None:
    """Gradle's debug key is the runner's; an upgrade needs the phone's key."""
    script = _script(BUILDER)
    assert 'apksigner" sign' in script
    assert '--ks "$KEYSTORE"' in script
    assert 'apksigner" verify --print-certs' in script
    assert 'grep -qF "$EXPECTED_DN"' in script
    # The keystore must be used, not merely checked for existence.
    assert script.index('--ks "$KEYSTORE"') > script.index("assembleDebug")


def test_the_builder_refuses_an_apk_without_the_engine() -> None:
    """The production path runs the same gate as the phone, not a weaker copy."""
    script = _script(BUILDER)
    assert 'bash "$ANDROID_DIR/verify_apk.sh" --require-runtime "$SIGNED"' in script
    assert "die \"signed APK failed verification" in script


def test_both_scripts_parse_as_bash() -> None:
    for path in (VERIFY, BUILDER):
        proc = subprocess.run(
            ["bash", "-n", str(path)], capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, f"{path.name}: {proc.stderr.strip()}"
