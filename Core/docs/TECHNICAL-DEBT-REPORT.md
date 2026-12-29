# TECHNICAL DEBT & PHASED PLAN — XGPT OS

Date: 2026-12-16. Inputs: `PROJECT-DNA.md`, `ARCHITECTURE-MAP.md`,
`RUNTIME-DEPENDENCY-MAP.md`, `CAPABILITY-REGISTRY-AUDIT.md`, current source
tree (`~/work/XGPT-audit@5d0f9fd`, 86 dirty entries preserved).

No fix in this document has been applied. Every item below is a proposal
pending owner approval. Status labels for debt: `OPEN`, `NEEDS_DECISION`,
`NEEDS_APPROVAL`, `BLOCKED`.

## A. Ranked debt register

| ID | Debt | Severity | Evidence | Status |
| --- | --- | --- | --- | --- |
| D1 | **Split-brain data & ownership**: `auto` adopts Termux 41813 with host DB; `bundled` runs private DB on 41814/15; no mode-exclusive contract, migration, or owner marker | Critical | `RuntimeInstaller.java:51,62,341-343`; `MainActivity.java` mode logic; `config.py:230,422` | NEEDS_DECISION |
| D2 | **APK has no real lifecycle owner**: Activity starts/stops runtime and FGS; `XgptRuntimeService` returns `START_NOT_STICKY`; no boot receiver, watchdog, crash recovery, or `onTaskRemoved`; docs claim otherwise | Critical | `XgptRuntimeService.java:70-83`; `MainActivity.java:450-463,1353-1461`; `AndroidManifest.xml` components | OPEN |
| D3 | **Stale shipped artifacts**: `assets/runtime.zip` Dec 13 (contains `__pycache__`), built APK 0.3.1/107 vs source 0.3.2/108; impossible to validate current code on device | High | `ls -l android/app/src/main/assets`, `android/app/build/outputs/`; `AndroidManifest.xml:9-10`; `build.gradle.kts:29-30` | OPEN (build needs approval) |
| D4 | **Android platform readiness**: targetSdk 34 vs API 36 era; Doze/OEM battery policies; phantom-process/FGS limits; no device or Robolectric evidence for ports, exec, upgrade preserve-data | High | `AndroidManifest.xml:15`; `RuntimeInstaller.startChild`; no android tests found under `android/` | OPEN |
| D5 | **Bundle content hygiene & secret boundary**: `.pyc` included; tarball contains empty `android/keystore` dir entry; no automated check that bundle excludes `.env`, keys, handoff files | High | runtime.zip scan (2026-12-16) | OPEN |
| D6 | **Capability truth in capsule mode**: `termux.*` / `termux_api.*` states must be capsule-aware; docs drifted on count; no backend test asserting `remediate` performs no device mutation; probe storm protection unverified | Medium | `device/registry.py` (21 IDs); `api/routes/capabilities.py` | OPEN |
| D7 | **Documentation drift & duplication**: `android/README.md` overstates lifecycle; multiple conflicting `XGPT-*ARCHITECTURE*`/report docs in `Core/docs`; stale claims from earlier runs | Medium | `Core/docs/` listing; `android/README.md` | OPEN |
| D8 | **God-file / coupling debt**: `MainActivity.java` 1158, `database.py` 1217, `security.py` 1093, `update_engine.py` 1126, `device/terminal_intel.py` 1065, `runtime.py` 947, `app.py` 741, frontend `App.tsx` multi-thousand | Medium | `wc -l` inventory | OPEN (refactor not first) |
| D9 | **Installer/APK pipeline overlap**: `android/build_apk.sh` vs `android/builder/build_xgpt.sh`; two output paths (`xgpt.apk` vs versioned); `Installer._install_standalone_app` hardcodes `build/outputs/xgpt.apk`; version/traceability reconciliation needed | Medium | `Installer.py:2147-2197`; `android/builder/build_xgpt.sh`; outputs dir | OPEN |
| D10 | **Zero-to-ready / no-Termux / no-internet path unproven**: installer prerequisites, npm toolchain on Android, bundled OpenCode bridge default model when CLI absent, offline dashboard behavior | Medium | `Installer.py`, `standalone.py`, `offline.html` | BLOCKED (needs build/device approval) |
| D11 | **Live runtime not on stabilized code**: `:41813` still serves pre-fix code per prior report; live restart requires approval | High (ops) | prior verification log / checkpoint | NEEDS_APPROVAL |
| D12 | **Git hygiene**: 86 dirty entries + untracked audit docs; commit/push requires explicit approval; no branch/checkpoint commit allowed without consent | Medium | `git status --short` | NEEDS_APPROVAL |

## B. Target architecture (proposed)

One product, one owner, one canonical state:

1. **Runtime owner = APK Application-scoped controller** (e.g.
   `XgptApplication` + `RuntimeController` singleton), not Activity.
   - State machine: `STOPPED → EXTRACTING → STARTING → READY(port) → FAILED`.
   - Foreground service holds importance and owns the notification; Activity
     binds/observes state; UI destruction never stops the runtime implicitly.
   - Bounded restart with exponential backoff (e.g. 1s→2s→4s, cap 5 attempts
     per 10 minutes), crash loop reported honestly as `FAILED` with diagnostic.
   - Always-on mode (opt-in, clearly labeled battery impact): boot receiver +
     FGS restart + battery-optimization guidance. Default mode: restart on app
     open; no fake claim of background survival.
2. **Single data root.** APK owns app-private canonical data. Remove silent
   `auto` adoption of a foreign host runtime/DB. Provide explicit, one-time
   "import existing Termux data" or "connect to host runtime" adapter with a
   visible mode indicator, mutually exclusive from bundled mode. Termux runtime
   remains a supported optional host adapter, never a second silent owner.
3. **Ports.** Canonical port 41813 only when the APK runtime owns it; if a host
   adapter is explicitly selected, it must be marked as external and must not
   be mixed with the bundled DB. Document exact port bind/conflict reporting.
4. **Termux/Shizuku optional adapters.** Capability registry reports capsule
   states honestly; Termux:API and Shizuku absent → `NOT_INSTALLED` /
   `PERMISSION_REQUIRED`. Advanced shell remains opt-in approval-gated.
5. **Build & artifact traceability.** One build path (decide between
   `build_apk.sh` and `builder/build_xgpt.sh`), fresh `runtime.zip` built from
   current source with stamp + exclusions (`.env`, `*.keystore`, `.git`,
   `__pycache__`, `*.pyc`, handoff files, test artifacts), version read once
   (`__init__.py`) into manifest/gradle/verify, APK verified by `verify_apk.sh`
   and a bundle-content check.
6. **Docs consolidation.** `android/README.md` rewritten to match code; the
   five Phase 0 docs are the canonical discovery set; historical reports marked
   superseded or archived with approval (never delete without consent).

## C. Phased execution plan (risk-ordered, with approval gates)

| Phase | Goal | Scope | Acceptance gates (real evidence) | Approval needed |
| --- | --- | --- | --- | --- |
| **P0 (done)** | DNA discovery | Five audit docs + this plan | Docs written; facts traced to source lines; no code edits | Done as read-only |
| **P1** | Freeze decisions & baseline | Owner approves architecture (single data root + Application-scoped owner) and "always-on" semantics; record decisions in registry/verification log | Signed decision record in `XGPT-ENGINEERING-REGISTRY.json` + log entry | **Yes — now** |
| **P2** | APK-owned runtime lifecycle | `XgptApplication`, `RuntimeController` state machine, FGS ownership, restart backoff, explicit mode model, remove stop-on-`onStop`; boot/always-on opt-in; reconcile data-root policy; remove silent 41813 adoption or make explicit | New unit/Robolectric tests for state machine/ports/backoff/mode exclusivity; `javac`/assemble + `verify_apk.sh` on freshly built APK with traceability stamp; no live device mutation without separate approval | Yes (code edit) |
| **P3** | Single canonical data/workspace path | Enforce one data root; explicit import/attach adapter; path audit for `config.py`/workspace; no duplicate DBs; preserve existing data (no deletion/migration without backup) | Path-resolution tests; import dry-run on temp data; source-level grep showing no silent second root | Yes |
| **P4** | Build pipeline & bundle hygiene | Pick one build path; fresh runtime bundle; exclude `.pyc/.env/keys/.git`; regenerate versioned APK; reconcile `Installer.py` APK path/version; update `runtime.version` | Reproducible build log + APK hash + `verify_apk.sh` RC=0 + bundle content scan (0 secrets/pyc) | Yes (build writes artifacts) |
| **P5** | Brain/agents/gateway hardening | Verify orchestrator→intent→gateway→missions continuity, provider status single-source, 10-agent team mapping (where implemented), no parallel routers/APIs; add missing tests for routes/probes | Targeted backend pytest + full backend suite + pyflakes/py_compile RC=0; isolated mirror human flows; no live DB mutation | Yes |
| **P6** | Professional UI/UX pass | Consistent 14-view IA already present; polish Android WebView layout/safe areas/offline/error states; accessibility tests; no second frontend | `npm test` (all), lint, typecheck, build RC=0; screenshot/interaction evidence from isolated mirror; a11y test pass | Yes |
| **P7** | Zero-to-ready install | `Installer.py --check/--doctor/--install/--install-app` verify flow on temp isolation (`--command-dir`); no-Termux/no-Shizuku/no-internet scenario matrix; README install steps | Real RC=0 logs for check/doctor/repair; isolated install log; documented device matrix; APK install only with explicit device approval | Yes (device install) |
| **P8** | Evidence & verification | Consolidated verification log entry per phase; registry state updates; no `VERIFIED` without commands | `python3 Core/scripts/xgpt_engineering.py status` shows updated states; log appended with exact commands/RC | Yes for live deploy |
| **P9** | Governance & release | Live `:41813` deploy/restart approval, APK versionCode bump, commit/push approval, release notes | Owner-approved restart/install/commit log; post-deploy health + provider status check | **Yes** |

## D. Immediate next action (await approval)

Recommended approval scope for the next work session (bounded, reversible):

1. Approve target architecture: **APK Application-scoped runtime owner + single
   app-private data root + Termux as optional explicit adapter** (Option A in
   `RUNTIME-DEPENDENCY-MAP.md §7`), including the "always-on is opt-in" rule.
2. Approve Phase P2 code edits in `android/` (lifecycle/controller), without
   device install, without live `:41813` restart, without commit/push.
3. Approve Phase P4 bundle/APK rebuild only after P2/P3 code gates pass, and
   treat device install as a separate explicit approval.

Until approval: no edits, no build, no restart, no commit/push.

## E. Status update — 2026-12-16 (after Phase 1 + Phase 2 implementation)

The debt register above is the Phase 0 baseline; this appendix records what
changed in source with real test/build evidence. Full commands and results are
in `XGPT-VERIFICATION-LOG.md`; task states are in
`XGPT-ENGINEERING-REGISTRY.json`.

- **D2 (runtime lifecycle owner) — implemented in source, TESTING on device.**
  `XgptApplication` + singleton `RuntimeController` now own the runtime with a
  real state machine, 5 s watchdog, bounded crash recovery (max 3 restarts /
  10 min, exponential backoff), zombie/ownership PID checks, opt-in always-on
  FGS + `BootReceiver`; Activity `onStop`/`onDestroy` never stop the runtime.
  APK rebuilt and verified; device crash/reboot/duplicate-runtime tests remain
  unverified pending install approval.
- **D3 (stale artifacts) — addressed for the new artifact.** Fresh APK
  `XGPT-OS-0.3.2-108-20261216200730-p2-team-intel-debug.apk`
  (sha256 `536dcb195b9ac17d2715431843090d35a79ca9ff8ddef2c9e130a463f2ac8f85`,
  24,224,895 bytes) contains current backend (94 files) + dashboard (13 files)
  byte-verified against the working tree, signer MATCH. The legacy
  `assets/runtime.zip` and older `outputs/*.apk` were intentionally not
  overwritten/deleted (owner approval needed); the builder stages fresh
  bundles in cache.
- **D5 (bundle hygiene) — fixed + enforced.** Bundler strips
  `__pycache__`/`.pyc/.pyo` across app/stdlib/site-packages and excludes
  `android/keystore`; `verify_apk.sh --require-runtime` now fails on `.env`,
  handoffs, keystores, `.git`, `__pycache__` or bytecode in bundle/snapshot.
  Final bundle: hygiene clean.
- **D6/D7/D8 — partially addressed / planned.** Android lifecycle contract
  tests updated to the Application-scoped owner; `android/README.md` agrees
  with code; five Phase 0 docs + `AGENT-TEAM.md` + `REPOSITORY-INTELLIGENCE.md`
  are the canonical discovery/design set. God-file refactoring (D8) and old
  overlapping docs cleanup remain deferred (no deletion without approval).
- **D1 (split-brain data ownership) — decision still open.** Current source
  keeps the documented contract: `auto` adopts the owner's healthy canonical
  runtime at `41813` (host owns that data root); `bundled` is an explicit
  owner choice using the app-private root on `41814/41815`; the controller
  never lets both children run and the UI now surfaces the real runtime
  state/mode. Whether the default should switch to APK-owned root only is an
  owner decision and is not changed silently.
- **New Phase 2 capabilities — added.** Ten-role `AgentTeam` coordination board
  on the single orchestrator (roles, dependencies, file-conflict arbitration,
  evidence-only completion, session-protected read-only API) and read-only
  `RepositoryIntelligence` (evidence-based classification + quarantine
  manifest, never deletes, never reads secrets). Both are backend-verified in
  tests; MissionManager/dashboard wiring for the team remains pending.
- **D4/D9/D10/D11/D12 — still open.** targetSdk 34 vs Android 16/API 36
  validation, builder/Installer path reconciliation, zero-to-ready device
  matrix, live `:41813` deploy/restart and commit/push all require explicit
  owner approval and were not performed.

## F. Status update — 2026-12-17 (dashboard consumption of Phase 2 APIs)

- **Agent Team + Repository Intelligence are now visible, read-only surfaces.**
  The Engineering view has a `تیم عامل` tab (ten roles, board, conflicts,
  file claims, verification policy, and a `persisted=false` plan preview) and a
  `هوش مخزن` tab (category counts, review-only quarantine manifest, duplicate
  groups, no cleanup control). Both are ordinary session-protected API clients
  of `/api/v1/agents/team`, `/api/v1/agents/team/plan` and
  `/api/v1/repository/intel`; no duplicate runtime or execution path was added.
- **MissionManager integration remains open (N.28 blocker).** The board is a
  coordination/preview model; live missions still execute through
  `MissionManager` → `ExecutionGateway`. This is stated in the UI and registry.
- **Fresh APK built and verified after the dashboard change:**
  `XGPT-OS-0.3.2-108-20261216212650-p3-dashboard-team-debug.apk`
  (sha256 `a2a31a648beb1a5035cc74bd7ee6b178cd0f662adf9f61122879d849bdbd23d6`,
  24,241,279 bytes); `verify_apk.sh --require-runtime` all PASS, bundle hygiene
  clean, 94 backend + 13 frontend files byte-verified, `OLD_APK_SIGNER=MATCH`.
- **Still unverified / blocked:** device install and Android 16 E2E, real
  quarantine cleanup, live `:41813` deploy/restart, commit/push.
