"""Unit tests for scripts/bootstrap/preflight.sh.

Every probe is driven through the script's documented overrides, against fake
toolchains in a temporary HOME. The tests never read or change the real host,
and they assert the gate is read-only (the only file it may create is the
JSON report that the caller asks for).

Run: python3 -m unittest discover -s tests/unit -v
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "bootstrap" / "preflight.sh"

GOOD_OS_RELEASE = 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\n'


def _fake_tool(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class PreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home" / "ily"
        self.home.mkdir(parents=True)
        self.workspace = self.home / "work"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.os_release = self.root / "os-release"
        self.os_release.write_text(GOOD_OS_RELEASE, encoding="utf-8")
        self._install_good_toolchain()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install_good_toolchain(self, *, node: str = "20.19.2") -> None:
        _fake_tool(self.bin, "node", f'echo "{node}"')
        _fake_tool(self.bin, "npm", 'echo "9.2.0"')
        _fake_tool(self.bin, "python3", 'echo "3.13.5"')
        _fake_tool(self.bin, "git", 'echo "git version 2.47.3"')

    def _env(self, **overrides: str) -> dict[str, str]:
        env = {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "XGPT_PREFLIGHT_ARCH": "aarch64",
            "XGPT_PREFLIGHT_OS_RELEASE": str(self.os_release),
            "XGPT_PREFLIGHT_EUID": "1000",
            "XGPT_PREFLIGHT_MIN_FREE_MB": "1",
            "XGPT_PREFLIGHT_WORKSPACE": str(self.workspace),
            "XGPT_PREFLIGHT_PATH": str(self.bin),
        }
        env.update(overrides)
        return env

    def _run(self, *args: str, **env_overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            env=self._env(**env_overrides),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def _report(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def _status(self, report: dict, check_id: str) -> str:
        matches = [c["status"] for c in report["checks"] if c["id"] == check_id]
        self.assertEqual(len(matches), 1, f"expected exactly one check named {check_id}")
        return matches[0]

    # ------------------------------------------------------------ happy path
    def test_target_host_is_ready_and_exits_zero(self) -> None:
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("preflight: ready", result.stdout)

    def test_json_report_is_valid_and_complete(self) -> None:
        report_path = self.root / "reports" / "preflight.json"
        result = self._run("--json", str(report_path), "--quiet")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = self._report(report_path)
        self.assertEqual(report["schema"], "xgpt.preflight.v1")
        self.assertEqual(report["overall"], "ready")
        self.assertEqual(report["required_failures"], 0)
        expected_ids = {
            "root_user", "architecture", "os", "node", "npm", "python",
            "git", "disk_space", "workspace", "existing_installs",
        }
        self.assertEqual({c["id"] for c in report["checks"]}, expected_ids)
        self.assertEqual(
            report["observed"],
            {"arch": "aarch64", "os_id": "debian", "os_version_id": "13"},
        )

    def test_observed_block_reports_the_real_host_even_when_blocked(self) -> None:
        report_path = self.root / "observed.json"
        result = self._run("--json", str(report_path), XGPT_PREFLIGHT_ARCH="x86_64")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self._report(report_path)["observed"]["arch"], "x86_64")

    # ------------------------------------------------------------- blockers
    def test_root_is_refused_with_exit_code_two(self) -> None:
        report_path = self.root / "root.json"
        result = self._run("--json", str(report_path), XGPT_PREFLIGHT_EUID="0")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self._status(self._report(report_path), "root_user"), "fail")

    def test_wrong_architecture_blocks(self) -> None:
        report_path = self.root / "arch.json"
        result = self._run("--json", str(report_path), XGPT_PREFLIGHT_ARCH="x86_64")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self._status(self._report(report_path), "architecture"), "fail")

    def test_node_below_floor_blocks(self) -> None:
        self._install_good_toolchain(node="18.20.4")
        report_path = self.root / "node.json"
        result = self._run("--json", str(report_path))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self._status(self._report(report_path), "node"), "fail")

    def test_node_at_floor_passes(self) -> None:
        self._install_good_toolchain(node="20.9.0")
        report_path = self.root / "node-floor.json"
        result = self._run("--json", str(report_path))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self._status(self._report(report_path), "node"), "pass")

    def test_missing_git_blocks(self) -> None:
        (self.bin / "git").unlink()
        report_path = self.root / "git.json"
        result = self._run("--json", str(report_path))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self._status(self._report(report_path), "git"), "fail")

    def test_disk_requirement_is_enforced(self) -> None:
        report_path = self.root / "disk.json"
        result = self._run("--json", str(report_path), XGPT_PREFLIGHT_MIN_FREE_MB="999999999")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self._status(self._report(report_path), "disk_space"), "fail")

    def test_wrong_os_is_a_warning_not_a_blocker(self) -> None:
        self.os_release.write_text('ID=ubuntu\nVERSION_ID="24.04"\n', encoding="utf-8")
        report_path = self.root / "os.json"
        result = self._run("--json", str(report_path))
        self.assertEqual(result.returncode, 0, result.stdout)
        report = self._report(report_path)
        self.assertEqual(self._status(report, "os"), "warn")
        self.assertEqual(report["overall"], "ready_with_warnings")

    # ------------------------------------------------- existing installations
    def test_existing_installation_is_reported_not_touched(self) -> None:
        legacy = self.workspace / "xgpt-integration"
        legacy.mkdir(parents=True)
        marker = legacy / "PRESERVE.txt"
        marker.write_text("user data", encoding="utf-8")
        report_path = self.root / "existing.json"
        result = self._run("--json", str(report_path))
        self.assertEqual(result.returncode, 0, result.stdout)
        report = self._report(report_path)
        self.assertEqual(self._status(report, "existing_installs"), "warn")
        detail = next(c["detail"] for c in report["checks"] if c["id"] == "existing_installs")
        self.assertIn("xgpt_integration_preserved", detail)
        self.assertEqual(marker.read_text(encoding="utf-8"), "user data")

    # ------------------------------------------------------------ read-only
    def test_run_creates_only_the_requested_report(self) -> None:
        before = sorted(p.relative_to(self.home) for p in self.home.rglob("*"))
        report_path = self.root / "out" / "report.json"
        self._run("--json", str(report_path), "--quiet")
        after = sorted(p.relative_to(self.home) for p in self.home.rglob("*"))
        self.assertEqual(before, after, "preflight must not modify HOME")
        self.assertTrue(report_path.exists())
        self.assertFalse(self.workspace.exists(), "preflight must not create the workspace")

    def test_report_never_contains_secret_values(self) -> None:
        secret = "xgpt-test-secret-7f3a9c"
        report_path = self.root / "secrets.json"
        self._run(
            "--json", str(report_path),
            XGPT_TEST_API_KEY=secret,
            XGPT_PREFLIGHT_ARCH="aarch64",
        )
        text = report_path.read_text(encoding="utf-8")
        self.assertNotIn(secret, text)
        self.assertNotIn(str(self.bin), text, "tool search path must not leak into the report")

    # ------------------------------------------------------------ CLI shape
    def test_unknown_option_is_usage_error(self) -> None:
        result = self._run("--definitely-not-an-option")
        self.assertEqual(result.returncode, 2)

    def test_help_exits_zero(self) -> None:
        result = self._run("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("READ-ONLY", SCRIPT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
