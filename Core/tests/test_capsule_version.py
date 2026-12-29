"""The capsule and the runtime must report one product version.

Live defect (2026-12-12): Android settings and `aapt dump badging` said
`versionName=0.3.4`, while `/api/v1/health` and the dashboard header said
`0.3.0`. Two numbers for one product make an "is my phone on the new build?"
question unanswerable, and the capsule's number was not referenced anywhere in
the repository.

The canonical version is `Core/xgpt_os/__init__.py` (what the API serves).
`versionCode` remains a separate, monotonic install counter.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import xgpt_os

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
VERIFY = REPO_ROOT / "android" / "verify_apk.sh"

_VERSION_CODE = re.compile(r'android:versionCode="(\d+)"')
_VERSION_NAME = re.compile(r'android:versionName="([^"]+)"')


def _manifest() -> str:
    return MANIFEST.read_text(encoding="utf-8")


def test_distribution_metadata_matches_runtime_version() -> None:
    metadata = tomllib.loads((REPO_ROOT / "Core" / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["version"] == xgpt_os.__version__


def test_the_capsule_reports_the_runtime_version() -> None:
    match = _VERSION_NAME.search(_manifest())

    assert match is not None, "AndroidManifest.xml has no android:versionName"
    assert match.group(1) == xgpt_os.__version__, (
        "the APK would report a different product version than /api/v1/health"
    )


def test_the_version_code_stays_a_positive_install_counter() -> None:
    match = _VERSION_CODE.search(_manifest())

    assert match is not None, "AndroidManifest.xml has no android:versionCode"
    # Android rejects non-positive codes, and `pm install -r` needs the new one
    # to be >= the installed one.
    assert int(match.group(1)) >= 1


def test_the_build_gate_compares_the_apk_with_the_runtime_version() -> None:
    script = VERIFY.read_text(encoding="utf-8")

    assert "Core/xgpt_os/__init__.py" in script, (
        "verify_apk.sh must read the canonical version, not a hard-coded string"
    )
    assert "versionName" in script
    # Drift must fail the build, not merely print a note.
    assert "fail=1" in script[script.index("PRODUCT_VERSION") :]


def test_the_manifest_and_gradle_agree_on_one_install_counter() -> None:
    """One install counter, not two that silently drift apart.

    The manifest said 106 while Gradle overrode it with 107, so the hand-rolled
    `aapt` path (android/build_apk.sh) would have shipped the older counter and
    the external CI APK would have disagreed with the checked-in manifest. The
    installed device counter was already 106, so a stale value here is not
    theoretical: `pm install -r` compares against it.
    """
    manifest_code = int(_VERSION_CODE.search(_manifest()).group(1))
    gradle = (REPO_ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    match = re.search(r"versionCode\s*=\s*(\d+)", gradle)
    assert match is not None, "build.gradle.kts declares no versionCode"
    assert int(match.group(1)) == manifest_code, (
        "AndroidManifest.xml and build.gradle.kts disagree on versionCode"
    )
    assert manifest_code > 106, (
        "versionCode must stay above the highest counter ever installed (106)"
    )
