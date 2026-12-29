"""Read-only Build Center evidence for the XGPT Android capsule (Mission 22).

The Build Center never starts a build, installs an APK or prints signing
material. It inventories the canonical build scripts, toolchain availability,
version consistency and existing APK artifacts under ``android/app/build/
outputs`` and the verified marker produced by ``android/builder/build_xgpt.sh``.
A real verification can be requested through ``verify_artifact()``, which
delegates to the existing read-only ``android/verify_apk.sh`` script.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from xgpt_os import __version__

EXPECTED_ANDROID_JAR_SHA256 = (
    "6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977"
)
_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9._-]+\.apk$")
_VERSION_CODE = re.compile(r'android:versionCode="(\d+)"')
_VERSION_NAME = re.compile(r'android:versionName="([^"]+)"')
_PACKAGE = re.compile(r'package="([^"]+)"')


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class BuildCenter:
    """Inventory of the Android build pipeline and its artifacts (read-only)."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.android_dir = self.repo_root / "android"
        self.outputs_dir = self.android_dir / "app" / "build" / "outputs"
        self.cache_dir = Path(
            os.environ.get(
                "XGPT_ANDROID_CACHE",
                str(Path.home() / ".cache" / "xgpt-android-build"),
            )
        )
        self.sdk_dir = Path(
            os.environ.get(
                "XGPT_ANDROID_SDK",
                os.environ.get(
                    "ANDROID_SDK_ROOT",
                    os.environ.get(
                        "ANDROID_HOME",
                        str(Path.home() / ".local" / "opt" / "android-sdk"),
                    ),
                ),
            )
        )
        self._hash_cache: dict[str, tuple[int, int, str]] = {}

    # ----------------------------------------------------------------- helpers
    def _cached_sha256(self, path: Path) -> str:
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size, str(path))
        cached = self._hash_cache.get(str(path))
        if cached is not None and cached[0] == key[0] and cached[1] == key[1]:
            return cached[2]
        digest = _sha256(path)
        self._hash_cache[str(path)] = (key[0], key[1], digest)
        return digest

    def _read_manifest(self) -> dict[str, Any]:
        manifest = self.android_dir / "app" / "src" / "main" / "AndroidManifest.xml"
        if not manifest.is_file():
            return {"exists": False}
        text = manifest.read_text(encoding="utf-8", errors="replace")
        code = _VERSION_CODE.search(text)
        name = _VERSION_NAME.search(text)
        package = _PACKAGE.search(text)
        return {
            "exists": True,
            "version_code": int(code.group(1)) if code else None,
            "version_name": name.group(1) if name else None,
            "package": package.group(1) if package else None,
        }

    def _read_json(self, path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _runtime_asset(self) -> dict[str, Any]:
        assets = self.android_dir / "app" / "src" / "main" / "assets"
        version_file = assets / "runtime.version"
        zip_file = assets / "runtime.zip"
        return {
            "version_stamp": (
                version_file.read_text(encoding="utf-8", errors="replace").strip()
                if version_file.is_file()
                else None
            ),
            "zip_exists": zip_file.is_file(),
            "zip_bytes": zip_file.stat().st_size if zip_file.is_file() else None,
            "zip_sha256": (
                self._cached_sha256(zip_file) if zip_file.is_file() else None
            ),
        }

    def _scripts(self) -> list[dict[str, Any]]:
        names = [
            ("build_xgpt", self.android_dir / "builder" / "build_xgpt.sh"),
            (
                "build_environment",
                self.android_dir / "builder" / "build_environment.sh",
            ),
            ("verify_toolchain", self.android_dir / "builder" / "verify_toolchain.sh"),
            (
                "deliver_to_downloads",
                self.android_dir / "builder" / "deliver_to_downloads.sh",
            ),
            ("build_apk", self.android_dir / "build_apk.sh"),
            ("verify_apk", self.android_dir / "verify_apk.sh"),
        ]
        return [
            {
                "id": name,
                "path": str(path.relative_to(self.repo_root)),
                "exists": path.is_file(),
                "executable": os.access(path, os.X_OK),
            }
            for name, path in names
        ]

    def _toolchain(self) -> dict[str, Any]:
        commands = [
            "java",
            "javac",
            "keytool",
            "aapt",
            "dx",
            "zipalign",
            "apksigner",
            "python3.14",
            "readelf",
            "unzip",
            "sha256sum",
        ]
        available = {name: shutil.which(name) is not None for name in commands}
        android_jar = self.sdk_dir / "platforms" / "android-34" / "android.jar"
        provenance = self._read_json_text(
            self.sdk_dir / "platforms" / "android-34" / "PROVENANCE.txt"
        )
        installed_sha = provenance.get("installed_sha256")
        jar_verified = bool(
            android_jar.is_file()
            and installed_sha == EXPECTED_ANDROID_JAR_SHA256
        )
        keystore = Path(
            os.environ.get(
                "XGPT_KEYSTORE",
                str(self.android_dir / "keystore" / "debug.keystore"),
            )
        )
        framework_res = Path(
            os.environ.get(
                "XGPT_FRAMEWORK_RES", "/system/framework/framework-res.apk"
            )
        )
        marker = self._read_json(self.cache_dir / "toolchain-build-verified.json")
        return {
            "commands": available,
            "missing_commands": sorted(name for name, ok in available.items() if not ok),
            "android_jar": {
                "path": str(android_jar),
                "exists": android_jar.is_file(),
                "expected_sha256": EXPECTED_ANDROID_JAR_SHA256,
                "verified_provenance": jar_verified,
            },
            "framework_res": {"path": str(framework_res), "readable": os.access(framework_res, os.R_OK)},
            "signing_key_present": keystore.is_file(),
            "build_verified_marker": marker,
        }

    @staticmethod
    def _read_json_text(path: Path) -> dict[str, str]:
        if not path.is_file():
            return {}
        result: dict[str, str] = {}
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
        except OSError:
            return {}
        return result

    def artifacts(self) -> list[dict[str, Any]]:
        if not self.outputs_dir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for path in sorted(
            self.outputs_dir.glob("*.apk"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        ):
            stat = path.stat()
            rows.append(
                {
                    "name": path.name,
                    "bytes": stat.st_size,
                    "modified_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)
                    ),
                    "sha256": self._cached_sha256(path),
                    "idsig": path.with_name(f"{path.name}.idsig").is_file(),
                }
            )
        return rows

    def _delivered(self) -> list[dict[str, Any]]:
        downloads = Path(
            os.environ.get(
                "XGPT_DOWNLOADS_DIR",
                str(Path.home() / "storage" / "downloads"),
            )
        )
        if not downloads.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for path in sorted(
            downloads.glob("XGPT-OS-*.apk"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )[:10]:
            stat = path.stat()
            rows.append(
                {
                    "name": path.name,
                    "bytes": stat.st_size,
                    "delivered_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)
                    ),
                }
            )
        return rows

    @staticmethod
    def _artifact_version(name: str) -> tuple[int | None, str | None]:
        match = re.match(r"^XGPT-OS-([^-]+)-(\d+)-", name)
        if not match:
            return None, None
        return int(match.group(2)), match.group(1)

    # ------------------------------------------------------------------ public
    def select_artifact(self, name: str | None = None) -> Path:
        """Resolve one existing APK name under outputs; reject any path input."""

        if name:
            if "/" in name or "\\" in name or not _ARTIFACT_NAME.match(name):
                raise ValueError("artifact name is not a plain output APK name")
            candidate = (self.outputs_dir / name).resolve()
            if candidate.parent != self.outputs_dir or not candidate.is_file():
                raise ValueError("artifact not found in build outputs")
            return candidate
        artifacts = self.artifacts()
        if not artifacts:
            raise ValueError("no APK artifacts found in build outputs")
        return self.outputs_dir / artifacts[0]["name"]

    async def verify_artifact(self, name: str | None = None) -> dict[str, Any]:
        """Run the existing read-only APK verifier on one allowlisted artifact."""

        import asyncio

        try:
            target = self.select_artifact(name)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        script = self.android_dir / "verify_apk.sh"
        if not script.is_file():
            return {
                "status": "unavailable",
                "artifact": target.name,
                "reason": "android/verify_apk.sh is missing",
                "ok": False,
            }

        def _run() -> dict[str, Any]:
            started = time.monotonic()
            completed = subprocess.run(
                ["bash", str(script), "--require-runtime", str(target)],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            output = (completed.stdout or "") + (completed.stderr or "")
            return {
                "status": "verified" if completed.returncode == 0 else "failed",
                "ok": completed.returncode == 0,
                "artifact": target.name,
                "exit_code": completed.returncode,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "output_tail": output[-4000:],
                "verified_at": _utc_now(),
            }

        try:
            return await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "ok": False,
                "artifact": target.name,
                "reason": "verify_apk.sh exceeded 120s",
            }

    def snapshot(self) -> dict[str, Any]:
        manifest = self._read_manifest()
        runtime_asset = self._runtime_asset()
        scripts = self._scripts()
        toolchain = self._toolchain()
        artifacts = self.artifacts()
        last_build = self._read_json(self.cache_dir / "last-build.json")
        latest = artifacts[0] if artifacts else None
        latest_code, latest_version = (
            self._artifact_version(latest["name"]) if latest else (None, None)
        )
        product_version = __version__
        version_consistent = bool(
            manifest.get("exists")
            and manifest.get("version_name") == product_version
        )
        artifact_matches_version = bool(
            latest and manifest.get("version_code") == latest_code
        )
        checks: list[dict[str, Any]] = []

        def add(check_id: str, label: str, status: str, detail: str) -> None:
            checks.append(
                {"id": check_id, "label": label, "status": status, "detail": detail}
            )

        add(
            "version_consistency",
            "یکپارچگی نسخهٔ محصول و Manifest",
            "PASS" if version_consistent else "FAIL",
            f"__version__={product_version}; manifest versionName={manifest.get('version_name')}",
        )
        add(
            "script_inventory",
            "اسکریپت‌های بیلد کانونی",
            "PASS" if all(item["exists"] for item in scripts) else "FAIL",
            f"{sum(1 for item in scripts if item['exists'])}/{len(scripts)} اسکریپت موجود است",
        )
        add(
            "toolchain_commands",
            "فرمان‌های زنجیرهٔ ابزار",
            "PASS" if not toolchain["missing_commands"] else "FAIL",
            (
                "همهٔ فرمان‌ها در PATH هستند"
                if not toolchain["missing_commands"]
                else "ناموجود: " + ", ".join(toolchain["missing_commands"])
            ),
        )
        add(
            "android_jar",
            "android.jar تأییدشده (API 34)",
            "PASS"
            if toolchain["android_jar"]["exists"]
            and toolchain["android_jar"]["verified_provenance"]
            else (
                "WARN"
                if toolchain["android_jar"]["exists"]
                else "FAIL"
            ),
            (
                "فایل و provenance مطابق checksum ثبت‌شده است"
                if toolchain["android_jar"]["verified_provenance"]
                else "فایل موجود است اما provenance تأییدشده دیده نشد"
                if toolchain["android_jar"]["exists"]
                else "android.jar در SDK محلی موجود نیست"
            ),
        )
        add(
            "signing_key",
            "کلید امضای بیلد",
            "PASS" if toolchain["signing_key_present"] else "FAIL",
            "فایل کلید موجود است (محتوا هرگز نمایش داده نمی‌شود)"
            if toolchain["signing_key_present"]
            else "کلید امضا در مسیر مورد انتظار موجود نیست",
        )
        add(
            "artifact_present",
            "آخرین APK ساخته‌شده",
            "PASS" if latest else "FAIL",
            (
                f"{latest['name']} · {latest['bytes']} بایت"
                if latest
                else "هیچ APK در android/app/build/outputs موجود نیست"
            ),
        )
        add(
            "artifact_version",
            "هم‌خوانی versionCode آخرین APK با Manifest",
            "PASS" if artifact_matches_version else "WARN",
            (
                f"manifest={manifest.get('version_code')} · artifact={latest_code}"
                if latest
                else "آخرین APK برای مقایسه موجود نیست"
            ),
        )
        add(
            "runtime_asset",
            "بستهٔ Runtime دارایی‌های Android",
            "PASS"
            if runtime_asset["zip_exists"] and runtime_asset["version_stamp"]
            else "FAIL",
            (
                f"runtime.version={runtime_asset['version_stamp']}"
                if runtime_asset["zip_exists"]
                else "assets/runtime.zip موجود نیست"
            ),
        )
        status = (
            "FAIL"
            if any(item["status"] == "FAIL" for item in checks)
            else "WARN"
            if any(item["status"] == "WARN" for item in checks)
            else "PASS"
        )
        return {
            "engine": "BuildCenter",
            "read_only": True,
            "generated_at": _utc_now(),
            "status": status,
            "product_version": product_version,
            "manifest": manifest,
            "runtime_asset": runtime_asset,
            "scripts": scripts,
            "toolchain": toolchain,
            "artifacts": artifacts,
            "latest_artifact": latest,
            "latest_artifact_version": {
                "version_code": latest_code,
                "version_name": latest_version,
            },
            "last_build": last_build,
            "delivered": self._delivered(),
            "checks": checks,
            "policy": {
                "build_from_ui_allowed": False,
                "install_allowed": False,
                "requires_owner_approval_for": [
                    "building a new APK",
                    "installing/updating on device",
                    "delivering to shared Downloads",
                ],
                "build_command": "bash android/builder/build_xgpt.sh",
                "delivery_command": "bash android/builder/deliver_to_downloads.sh",
                "verify_script": "bash android/verify_apk.sh --require-runtime <apk>",
            },
        }
