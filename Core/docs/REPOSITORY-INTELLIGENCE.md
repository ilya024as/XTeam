# REPOSITORY INTELLIGENCE — READ-ONLY CLASSIFICATION & QUARANTINE MANIFEST

Date: 2026-12-16
Source: `Core/xgpt_os/core/repo_intel.py`, wired in `Core/xgpt_os/app.py`,
route in `Core/xgpt_os/api/routes/system.py`, tests in
`Core/tests/test_repo_intel.py`.

## 1. Purpose

Phase 0 found stale generated artifacts, historical documents, duplicate files
and bytecode caches with no evidence-based inventory to guide cleanup. This
module produces that inventory without touching the filesystem.

## 2. Categories and evidence rules

| Category | Rule (evidence recorded per file) |
| --- | --- |
| `GENERATED` | `Core/frontend/dist/**`, `android/app/build/**`, `__pycache__`, `.pyc/.pyo/.class/.idsig`, `assets/runtime.zip`, `runtime.version`, `.tsbuildinfo`, logs outside docs. Dependency/build trees (`node_modules`, `.venv`, `.git`, `android/app/build`) are pruned and counted only. |
| `REQUIRED` | Entrypoints and build/install/runtime config: `Installer.py`, `request.py`, `AGENTS.md`, `Core/pyproject.toml`, requirements, Android manifest/build scripts/res, frontend build config, directories, local secret/signing paths (flagged `sensitive`, content never read). |
| `ACTIVE` | Canonical source, tests, scripts, frontend `src`, Android Java/assets, canonical docs (`PROJECT-DNA`, `ARCHITECTURE-MAP`, `RUNTIME-DEPENDENCY-MAP`, `CAPABILITY-REGISTRY-AUDIT`, `TECHNICAL-DEBT-REPORT`, `XGPT-VERIFICATION-LOG`, `XGPT-ENGINEERING-REGISTRY`, `AGENT-TEAM`, `REPOSITORY-INTELLIGENCE`) and READMEs. |
| `LEGACY` | Backup/old suffixes (`.bak`, `.orig`, `.old`, `.rej`) and superseded `Core/docs/XGPT-*.md` documents. |
| `DUPLICATE` | Identical SHA-256 content where the file shares a basename or lives under `Core/docs`; other identical files keep their base category but record `duplicate_of`. |
| `UNUSED` | Temporary/swap artifacts (`.tmp`, `.part`, `.swp`, `*~`, `.DS_Store`). Not a proof of deletability by itself. |
| `BROKEN` | Broken symlinks, unreadable paths, or `.py` files failing `ast.parse`. |
| `INCOMPLETE` | Zero-byte source/doc/config file (excluding `__init__.py`, `.gitkeep`). |
| `UNKNOWN` | No ownership rule matched; kept for review. |

Sensitive paths (`.env`, `.env.*`, `*.keystore`, `*.jks`, keystore directories,
`.git`) are never read for content, hashing or quarantine proposals.

## 3. Quarantine protocol

The snapshot returns a `quarantine_manifest` only (`action: none ...`,
`deletes_files: false`, `read_only: true`). Candidates from `LEGACY`,
`DUPLICATE`, `UNUSED`, `BROKEN`, `INCOMPLETE` carry reasons,
`requires_review: true` and a suggested path `quarantine/<timestamp>/<rel>`.
No file is moved or deleted by this module or its route.

Actual cleanup requires owner approval and the three-step protocol:
Discovery (this manifest) → Verification (dependency/test proof) → Controlled
Cleanup (move to quarantine, re-run tests).

## 4. API and dashboard

`GET /api/v1/repository/intel` (session required) returns the snapshot for the
configured repository root only; the root cannot be supplied by the caller.

The Engineering view's **هوش مخزن** tab calls the same route and renders the
category counts, skipped directories, review-only quarantine manifest and
duplicate groups. It deliberately exposes no delete/move/cleanup control; the
frontend test asserts that no such button exists and that the manifest action
text says `none (manifest only ...)`.

## 5. Evidence

`Core/tests/test_repo_intel.py` covers category classification, sensitive-file
handling (secret string never appears in output), manifest-only behavior
(directory tree unchanged), and the protected route. Full-suite evidence is in
`XGPT-VERIFICATION-LOG.md`.
