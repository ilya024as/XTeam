# XGPT Mission 22 — Android Release Report

**Date:** 2026-12-15 · **Pipeline:** canonical Termux ARM64
`android/builder/build_xgpt.sh` (Mission 21) — official SDK/Gradle-wrapper/
AGP and remote-builder paths remain BLOCKED and were not used.

## Version

| Artifact | Before | After |
|---|---|---|
| `Core/xgpt_os/__init__.py` (`__version__` = versionName) | 0.3.1 | **0.3.2** |
| `AndroidManifest.xml` versionCode | 107 | **108** |
| `build.gradle.kts` versionCode | 107 | **108** |
| `Core/package.json`, `Core/frontend/package.json`, `package-lock.json` | 0.3.1 | 0.3.2 |

Consistency enforced by `tests/test_capsule_version.py` (manifest versionName
== runtime `__version__`, manifest/gradle versionCode agree, > 106) and by
`android/verify_apk.sh` at build time.

## Preservation (verified before build)

- `android/app/build/outputs/xgpt.apk` SHA-256
  `8df30ca925dba62b709d1d35a564c94de671e12feaf362058c6957095413e430` (unchanged)
- `android/app/src/main/assets/runtime.zip` SHA-256
  `030f73f03c3e15913b50472895d9e345d9f19e6c001e0e1553570b61457cfbcf`,
  `runtime.version` = `202612122056` (unchanged until the build stages its own bundle)
- Mission 21 APK `…107-20261215183242…` preserved in outputs and Downloads.

## Toolchain (observed 2026-12-15)

`bash android/builder/verify_toolchain.sh` → `TOOLCHAIN VERIFY OK`, RC 0:
java/javac/keytool, aapt, dx, zipalign, apksigner, python3.14, readelf,
unzip, sha256sum, curl present; checksum-verified API-34 `android.jar`
(SHA-256 `6be2218c…813977`); framework-res readable; signing key present
(contents never printed); build-verified marker present from Mission 21.

## Build / validation / delivery (filled after build)

PENDING — updated below with the observed APK name, size, SHA-256, signer
fingerprint, `aapt` badging, `verify_apk.sh` output, and Downloads delivery
checksum. The build refuses to overwrite any existing APK name
(timestamped `XGPT_BUILD_ID`).

## Installation

**Not performed.** Update-install (`pm install -r` preserving data) and any
live service restart require explicit owner approval and Android system
confirmation. Status: `DEVICE_INSTALL = UNVERIFIED`.
Signing identity is unchanged (same debug keystore as Mission 21), so a later
owner-approved update install will preserve app data.
