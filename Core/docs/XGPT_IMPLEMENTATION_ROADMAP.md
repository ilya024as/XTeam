# XGPT Implementation Roadmap — independent engineering synthesis

**Prepared:** 2026-12-17 · **Evidence base:** source checkout HEAD `347e9a97321297ca08a14fc6955b1171490e03d2` plus explicitly attributed, older owner-authored reports. This is a proposed order, not an authorization to execute user-data/credential/device changes.

## Executive decision

Preserve XGPT as one existing product. Keep a unified Core and a single source of truth for runtime identity, model routing and privileged execution. Keep Termux, Ubuntu/PRoot, LiteLLM, OpenCode and Shizuku optional adapters. Do not create a second Core, make Ubuntu a prerequisite, replace current router before evidence, or autonomously mutate config/secrets/database.

Current source has a robust foundation: FastAPI/Pydantic/HTTPX, SQLite, `UnifiedGateway`, `ModelRouter`, evidence/health/cooldown paths, `ExecutionGateway`, session/CSRF, typed capabilities, agent orchestration, React mobile-first shell and Android Java capsule. The actual gap is scattered truth/UI/API contract, stale external deployment unknowns, and current failing test/lint gates—not absence of all agent infrastructure.

## Team role findings (consolidated)

| Role | Finding | Near-term action |
|---|---|---|
| Software Architecture | Core composition root and one model/policy path exist; Java capsule plus Kotlin companion could invite second-core drift | ratify decision D in `XGPT_RUNTIME_DECISION.md`, forbid duplicate authority |
| Android Runtime | Tracked capsule launches Python bundle/external runtime with fallback ports; no current APK/runtime bundle/device evidence | verify bundle/build, identity and Android 16 lifecycle locally before UI/runtime claims |
| AI Model Routing | `ModelRouter` already handles selection/capability, retries/fallback, streaming, usage, cooldown | test edge classes and expose clear evidence states; no replacement now |
| Provider/LiteLLM | optional local gateway descriptor and reverse bridge exist; LiteLLM itself not installed by project | locally verify external process/config/auth; bound nested retries; buffered bridge disclosed |
| API/Backend | one `/api/v1` router, 106 paths/115 operations; auth is mostly decorators + middleware | typed response/error/security schemas; CI contract coverage |
| Agent Orchestration | intent→mission/tool flow and single ExecutionGateway approval system exist | incident/recovery tool lifecycle uses existing gateway, not model-authorized edits |
| Security | session/CSRF/ownership, key-store mode, URL validation and approval exist in source | penetration-style tests path/shell/auth/bridge/logging; preserve blocked actions |
| Frontend/UX | three primary mobile views intended, many contextual views; duplicated status surfaces | unify state vocabulary and 3-section information architecture; fix mocks |
| QA/Reliability | broad Python/TS suites; sandbox ran focused green but full timed out; vitest exits nonzero, Ruff fails | fix test/lint, isolate slow tests, separate live/device test lanes |
| DevOps/Build | CI has Python/frontend gates and separate manual Android proof build; production assets/sign key are external | reproducible artifact contract, signing/runtime gates and local install acceptance |

## Confirmed defects / immediate fixes

### P0 — establish green, trustworthy verification

1. **Vitest test fixture causes exit 1.** `WorkspacePanel` calls `api.gatewayProviders`; its mocked `api` in `WorkspacePanel.test.tsx` omits it. Add an async fixture, exercise partial failure and all-failed status states, require zero unhandled rejections. No product runtime defect is established by this test failure.
2. **Ruff import ordering.** `Core/xgpt_os/api/routes/local_bridge.py` has `I001`. Sort imports; no behavior change.
3. **Full pytest suite did not finish within 600s.** At ~48% output on sandbox it timed out. Split by durations and isolate; do not report green or change timeout without root analysis.
4. **Main frontend JS bundle warning.** Build succeeds, 640.40 kB minified main chunk over 500 kB threshold. Lazy-load secondary routes/components where measurement supports it; avoid wide rewrite.

**Exit:** Ruff full source gate PASS; all Vitest files pass with no unhandled rejection; full pytest returns 0 within documented budget; typecheck/lint/build pass and chunk budget is either met or explicitly approved/tracked.

### P1 — evidence and state contract

1. Define a shared capability state DTO using the eight required states; map provider auth, catalog and inference separately.
2. Add stable incident records/hypotheses/evidence refs; connect provider `GatewayError`, runtime/health, permission and UI API failures through correlation ID.
3. Replace unsupported/default “available” badges with state + `last_checked_at`/freshness + exact probe kind. Empty provider configuration is unconfigured/not tested.
4. Add typed error response shape and OpenAPI security requirements. Replace local bridge raw `Request` parsing with validated body DTO without breaking OpenAI-compatible clients.
5. Improve `/local-bridge` true streaming or label current completion as buffered and document first-byte latency.
6. Add one API contract/OpenAPI snapshot test across 115 ops and route auth/side-effect coverage.

### P2 — runtime/device proof

1. Owner/device team checks actual `XGPT_HOST`, port, data directory, active runtime PID, supervisor, package/runtime version and no split brain.
2. Produce current runtime bundle from exact checkout on supported Termux or external builder path; verify ABI and content; never commit generated secrets/signing key.
3. Build a signed APK with stable owner key and `--require-runtime`; compare package/version/signature before install.
4. On Android 16 / HyperOS, test lifecycle/background/FGS restriction, WebView keyboard/RTL, offline, process death, fallback ports and data continuity; do not enable always-on mode by default.
5. Keep PRoot/Ubuntu installation and Shizuku permission as optional, separate tested capability.

### P3 — polish/efficiency

- UX: consistent Persian three-layer error, one status model, compact workspace/diagnostics; 3 primary sections, contextual advanced tools.
- Tracing: reuse correlation IDs now, optionally OTel after redaction/cardinality/overhead threat review.
- Frontend route lazy-load and set asset/chunk budget; add small Playwright smoke only where component tests fail to represent real navigation.
- SQLite: preserve additive migration; add backup-copy/restore test prior to any production schema work.

## Workstreams and dependency order

| Phase | Scope | Deliverables | Prerequisite | Exit criteria |
|---|---|---|---|---|
| 0. Audit closeout (now) | no product mutation; preserve exact branch; docs and results | ten engineering documents; branch/diff evidence | none | no device/credential claims; clean evidence links |
| 1. CI trust repair | Vitest mock, lint, slow test diagnosis | green unit/integration gate | owner assigns implementation | all fast deterministic tests green; test timing report |
| 2. Contract truth | API error/auth schema, capability status mapping, incident schema migration design | versioned DTO/DB proposal + contract tests | Phase 1 and DB backup tests | old clients preserved; exact response and auth tests |
| 3. Router reliability | classifier matrix, one attempt budget, actual model evidence, live probe separation, bridge streaming decision | deterministic fake provider tests + optional live test harness | Phase 2 telemetry | no nested retry storms; no false AVAILABLE |
| 4. Self-Aware Engine | registry/evidence/incident/hypothesis/repair plan service; UI evidence drawer | safe auto diagnostics and Class 2 preview/approval, no autonomous config edits | Phase 2/3 and migration plan | every state links timestamped evidence; no repair without authorization |
| 5. UX consolidation | 3-section primary shell, one canonical status card, simplified Persian errors | component/a11y/mobile tests | stable capability/error DTO | no duplicate badges; UI remains API-backed |
| 6. Android lifecycle | bundle reproducibility, identity, process handling and FGS validation | installable APK + instrumentation + device acceptance | phases 1/3/5; owner SDK/key | exact build and device matrix PASS |
| 7. Optional adapters | LiteLLM/OpenCode/Termux/PRoot/Shizuku integration contract and fault isolation | opt-in adapters, capability cards and runbooks | core paths reliable without adapters | no adapter required for app startup/chat UI; fail independently |

## Repair policy / execution gate

- **Safe automatic only:** GET health, local listener/process identity without killing, bounded static checks, config parse without exposing values, fake-provider tests, inspect runtime package presence, redacted status probes. Provider connectivity checks can consume quota or send data; classify as external-data action and require user consent when a real prompt is sent.
- **Approval required:** config file edit with snapshot, package install, service restart, external inference test, DB migration, build/signing changes, app update, workspace write, adapter provisioning.
- **Blocked/user-only:** replacing/revoking secrets, deletion/reset, signing key replacement, unrestricted shell/root, granting Android permission/Doze exemption, disabling trust/CORS/security, uninstall-to-force upgrade.

Every action uses exact plan hash, preconditions, backup/snapshot, approval token and audit record. If a precondition changes, abort; if post-check fails, attempt only a verified rollback and report actual result. No self-rewriting code or unbounded command.

## Priority, risk and acceptability

| Risk | Likelihood / impact | Evidence status | Mitigation / acceptance |
|---|---|---|---|
| Provider config present but key/model cannot answer | High / high product impact | user observation + source distinction; current credentials unknown | real inference evidence, status semantics, no untested default; fallback tested |
| External network/region/quota policy | Medium-high / high availability | historical device logs; not current network-tested | classify separately; user network test; no policy bypass |
| LiteLLM absent/misconfigured/alias mismatch | High if owner expects it / high | no in-tree package or process management; external deployment unknown | optional adapter health/auth/inference verification runbook |
| Duplicate runtime or database on fallback port | Medium / high data consistency | Android source comments record prior observed risks in historical notes | one identity, process ownership, expected DB check, never silent swap |
| Unsafe shell/path or elevated action | Medium / critical | code security controls exist; broad subprocess surface warrants test | ExecutionGateway only, workspace resolution and adversarial tests, approvals |
| Secret/prompt exposure | Medium / high | private key handling in source; bridge prompt argv risk documented | redaction, data minimization, explicit egress consent, no secrets in traces |
| Fake/stale capability status | Medium-high / high trust | source maintains freshness; UI semantics need single contract | evidence timestamps and states, stale transition, independent inference test |
| Android service termination / FGS policy changes | Medium / high | no device proof; targetSdk 34 source | test Android 16/HyperOS; bounded recovery, clear always-on opt-in |
| API surface auth/schema drift | Medium / high | 115 ops inventoried, OpenAPI security largely implicit | contract and auth mapping tests, explicit DTO/errors |
| Test gate false positive / slow suite | Confirmed current / medium-high | Vitest nonzero, Ruff fail, pytest timeout | fix two narrow findings; isolate slow pytest; never call green |

## Acceptance gates for professional release

- **Functional:** install → pair → send Persian chat → actual nonempty answer → actual responding model shown → change provider → use fallback after controlled fake failure → no secret exposed.
- **Agent:** mission plan → typed action → permission/approval pending → deny path no side effect / approve exact plan → action result and evidence → regression test.
- **Workspace/terminal:** list exact workspace; escape traversal denied; interactive PTY input/output/resize/Ctrl-C/exit and reconnect work; assistant execution remains separately gated.
- **Self-awareness:** offline/unconfigured/blocked/stale/available/verified states accurately represented and evidence linked; root-cause hypothesis remains hypothesis until reproduced.
- **Repair:** plan shows exact edit and rollback; no mutation before approval; snapshot, transaction/audit, post-tests and rollback result captured.
- **Android:** build reproducibly, verify required runtime and signature, upgrade existing install without uninstall and preserve test data, test Android 16 / HyperOS lifecycle/keyboard/RTL/permissions/force-stop recovery.
- **Security:** auth, CSRF, owner isolation, credential redaction, CORS, path/shell/size/rate limits, secrets scans pass.
- **Quality:** backend, frontend, API contract, browser, instrumentation and real device gates each report PASS/BLOCKED with revision, exact command and evidence artifact. External provider checks are separate and consented.

## Handoff gates and evidence locations

- Architecture: `XGPT_ARCHITECTURE_MAP.md`, `XGPT_RUNTIME_DECISION.md`.
- Current causes: `XGPT_ROOT_CAUSE_REPORT.md`, provider details `XGPT_PROVIDER_FORENSICS.md`, proxy `XGPT_LITELLM_AUDIT.md`.
- API: `XGPT_API_SECURITY_AUDIT.md` (106/115 OpenAPI inventory).
- Engine/recovery: `XGPT_SELF_AWARE_ENGINE.md`.
- UX: `XGPT_UX_REDESIGN.md`.
- Verification: `XGPT_TEST_STRATEGY.md`.
- Older device/provider log: `Core/docs/XGPT-VERIFICATION-LOG.md`; treat each dated entry as prior-run evidence, not current runtime state.

## OpenCode execution handoff (local-only steps)

OpenCode should begin with a read-only environment capture at the owner's `~/work/XGPT` (the path supplied by the owner; repository docs refer to other historical clone paths): current `git status`, `git rev-parse HEAD`, package/app version, running XGPT process and port owner, canonical data-dir identity (do not read database contents), provider ID/model/key-presence metadata only, OpenCode version/auth-present status, LiteLLM version/process/listener/config alias list with secrets removed, Android SDK/Gradle/runtime bundle presence, and device API/build target. Do not run `Xgpt repair`, `apt install`, `pip install` globally, config changes, provider completion probes, service restart, database migration, APK install/uninstall, or secret replacement without owner approval.

Then run deterministic local tests and logs specified in `XGPT_TEST_STRATEGY.md`; diagnose pytest slow case with `--durations=30`. Verify OpenCode bridge against a harmless scratch `plan` request (not workspace/shell tools) and classify any response based on actual status/output. Verify LiteLLM health and `/v1/models` from same namespace with server-side key; do not print key. Ask before a single real provider completion because it transmits prompt and can use quota. Build current APK only when SDK/runtime/signing input is present and owner has explicitly authorized generation/install. Report unprovided environment/device steps as **BLOCKED**, include redacted reproducible evidence, and stop before any destructive/privileged action.
