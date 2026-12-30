from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_repository_root_exposes_only_approved_project_entries() -> None:
    visible_entries = {
        path.name for path in REPOSITORY_ROOT.iterdir() if not path.name.startswith(".")
    }
    # Exact set: any new top-level entry must be approved here on purpose.
    # `android` is the standalone capsule (com.xgpt.os) — a first-class
    # deliverable with its own toolchain, so it sits beside Core rather than
    # inside the Python package.
    # `docs`, `scripts` and `tests` were approved by the XGPT OS foundation
    # milestone: root-level read-only installer gates (scripts/bootstrap/),
    # repository-level audit and architecture docs (docs/), and device-side
    # and root-script tests (tests/). Backend tests stay in Core/tests/.
    assert visible_entries == {
        "request.py",
        "Installer.py",
        "Core",
        "AGENTS.md",
        "android",
        "docs",
        "scripts",
        "tests",
    }
    assert (REPOSITORY_ROOT / "Core").is_dir()
    assert (REPOSITORY_ROOT / "request.py").is_file()
    assert (REPOSITORY_ROOT / "Installer.py").is_file()
    assert (REPOSITORY_ROOT / "AGENTS.md").is_file()

    # The approved android entry must be a real source tree, not clutter:
    # manifest + build entrypoint + ignore rules, and no signing material
    # or Gradle state at its top level.
    android = REPOSITORY_ROOT / "android"
    assert (android / "app/src/main/AndroidManifest.xml").is_file()
    assert (android / "build_apk.sh").is_file()
    assert (android / "README.md").is_file()
    ignore = (android / ".gitignore").read_text(encoding="utf-8")
    assert "build/" in ignore
    assert "*.keystore" in ignore
    top_level = {p.name for p in android.iterdir() if not p.name.startswith(".")}
    assert not top_level & {"build", ".gradle", "local.properties"}
    # No signing material may ever be committed. A local key must exist on a
    # developer machine to sign releases and must survive a clean build (where
    # app/build/ is deleted), so presence on disk is not the risk — being
    # tracked by git is. Any key that does exist must also be ignored.
    for pattern in ("*.keystore", "*.jks"):
        tracked = subprocess.run(
            ["git", "ls-files", "--", pattern],
            cwd=REPOSITORY_ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert tracked.returncode == 0, tracked.stderr
        assert tracked.stdout.strip() == "", f"signing material is tracked: {tracked.stdout}"

    generated = {"build", ".gradle"}
    for pattern in ("*.keystore", "*.jks"):
        for path in android.rglob(pattern):
            if generated & set(path.parts):
                continue
            ignored = subprocess.run(
                ["git", "check-ignore", "-q", str(path)],
                cwd=REPOSITORY_ROOT,
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert ignored.returncode == 0, f"{path} is neither tracked nor ignored"


def test_root_request_entrypoint_shows_help_without_starting_the_runtime() -> None:
    result = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "request.py"), "--help"],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0
    assert "{run,status,pairing-code}" in result.stdout
