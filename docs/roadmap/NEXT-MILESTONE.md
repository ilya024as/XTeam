# Next Milestones

This milestone completed **Mission 0 (audit)**, **Mission 1 (target and migration plan)**, and the first safe slice of **Mission 2 (installer foundation)**: the read-only preflight gate. The remaining missions are listed here in order, each with its acceptance criteria and its blockers. Nothing below is claimed as done.

## Status at a glance

| Mission | State | Evidence |
|---|---|---|
| 0 — Repository audit | done | `docs/audit/REPOSITORY_AUDIT.md` |
| 1 — Target architecture and migration plan | done (decisions D1–D5 open) | `docs/architecture/TARGET_STATE.md`, `docs/migrations/MIGRATION_PLAN.md` |
| 2 — Installer foundation | **partial**: preflight only | `scripts/bootstrap/preflight.sh`, `tests/unit/test_preflight.py` |
| 3 — OpenCode engine migration | not started | — |
| 4 — FreeToken source integration and dashboard | not started | pin identified (`a35bcf9`) |
| 5 — FreeToken/OpenCode real API integration | not started | blocked on Mission 4 and on provider credentials |
| 6 — Core, ModelRouter, ExecutionGateway | partial (exists); FreeToken adapter and capability gate missing | `Core/xgpt_os/core/policy.py`, `providers/router.py` |
| 7 — Persian intent and orchestrator | partial; 3 known defects | `Core/tests/test_persian_mission_cases.py` (3 strict xfail) |
| 8 — MCP, Android/Shizuku diagnostics, terminal | not started | F-MCP-1, F-ANDROID-1 |
| 9 — Self-repair, runtime manager | partial (`healing.py`, `runtime.py`); not consolidated | F-RUNTIME-1 |
| 10 — Acceptance matrix on device | BLOCKED | needs the POCO device |

## Milestone M2 — Installer foundation (next)

**Scope**
- `scripts/install/install-xgpt.sh`, `scripts/backup/backup-xgpt.sh`, `scripts/diagnostics/xgpt-doctor.sh`, `scripts/verify/verify-xgpt.sh`, `scripts/repair/repair-xgpt.sh`, `scripts/upgrade/upgrade-xgpt.sh`.
- Each supports `--dry-run` and `--json`, refuses root, writes a manifest for every created path, and never touches `~/work/xgpt-integration`.

**Acceptance (automated, sandbox-runnable)**
- Unit tests with a temporary HOME: create, idempotent re-run (manifest diff empty), rollback removes only created paths, backup keeps SHA-256 and mode.
- Workspace ownership test; redaction test (no secret value in logs or reports).

**Blockers:** none for the sandbox. Device run BLOCKED until the POCO is available.

## Milestone M3 — OpenCode engine migration

**Scope:** Phase 2 of the migration plan.

**Open decision D4:** which OpenCode source and version. Inspect the npm registry (`registry.npmjs.org` is allowlisted) and, on device, the Termux package the user currently has, before pinning. No version is pinned from memory.

**Pre-requisite fix:** `Core/scripts/install-opencode-termux.sh` must not write `~/.config/opencode/cli.json` by default (F-OC-2). Add a test for the default.

**Acceptance**
- Global config checksum identical before and after install (proves no global write).
- `engine --version` equals the pin; the project-scoped config contains no inline secret (test scans the generated file).
- Official schema validation of the generated `opencode.json` (schema at `https://opencode.ai/config.json`, fetched and checked during the milestone).
- Legacy `opencode` command still works after install.

**Blockers:** D4; device verification of the Termux package.

## Milestone M4 — FreeToken source integration and dashboard

**Scope:** Phase 3 of the migration plan. Pinned commit `a35bcf917b95aa95315f473a71fe48ec1d4d9fb8`.

**Required work**
- Fetch by git/archive at the pinned SHA; never run `install.sh`.
- `npm ci` against upstream's lockfile on Node 20.19.2 (device) — Node 20.9+ is the upstream floor.
- Optional config-path override patch with a default-unchanged test (`bin/freetoken.mjs:20`, `:27–30`).
- Secrets generation once, `0600`, never printed, never overwritten.
- `next start` on `127.0.0.1`; V-Run (Electron) explicitly excluded.

**Acceptance**
- `npm run build` succeeds on Node 20.19.2 ARM64 (device) — BLOCKED in the sandbox (x86_64). The sandbox can prove the x86_64 build only.
- Dashboard responds on the loopback port; health endpoint responds.
- Upstream test suite (`npm test`, Vitest) result recorded, not assumed.

**Blockers:** device for ARM64 proof; sandbox build is not evidence for the target.

## Milestone M5 — FreeToken/OpenCode real API integration

**Scope:** Phases 3 (service side) and 5.

**Required tests (each a real call, each recorded in `TEST_EVIDENCE.md`)**
- Model discovery; real generation; `auto-smart` and `auto-fast` routing (which underlying model answered is recorded from the response, not assumed).
- Streaming; tool-call round trip (a real tool definition, a real tool-call response, the tool result returned, a final answer that uses it).
- Persian conversation and Persian intent through the router.
- OpenCode → FreeToken end to end, using the project-scoped config and the file-referenced token.

**Blockers:** provider credentials. FreeToken's free tiers need user-supplied keys (Gemini, Groq, OpenRouter, NVIDIA, Cohere, GitHub Models per upstream README). Without a key, the test reports **BLOCKED** for that provider. No provider is marked free or working without a passing real call on the recorded date.

## Milestone M6 — Core, ModelRouter, ExecutionGateway

- Add `providers/adapters/freetoken.py` (reuses `openai_compatible.py`).
- Capability gate (tool-call probe, not HTTP 200), circuit breaker, bounded fallback (hard hop cap), session affinity, `RouteSwitch` audit rows, actual model attribution in responses.
- Retire `providers/opencode_bridge.py` after the adapter passes the same behavioural tests.
- Typed interfaces from `TARGET_STATE.md` §4, extended in place (`ActionSpec`, `IntentResult`, `ModelRoute` …).

**Acceptance:** unit tests for each rule (breaker opens and half-opens, fallback cannot loop, probe failure excludes a route); existing `Core/tests` for the router still pass.

## Milestone M7 — Persian intent and orchestrator

- Fix F-INTENT-2 (prohibition polarity), F-INTENT-3 (negated destructive phrases), F-INTENT-4 (model-switch intent). Remove each `xfail(strict=True)` marker in `Core/tests/test_persian_mission_cases.py` as its fix lands.
- Add the planner (`core/planner/`): steps, scopes, approvals, expected results; approval required for destructive or sensitive steps.
- Grow the Persian acceptance set: typos, mixed Persian/English, ZWNJ variants, and the question / command / approval / suggestion distinction.

**Acceptance:** all Persian acceptance tests pass with no xfail; new negative tests for every prohibition form.

## Milestone M8 — MCP, Android/Shizuku, terminal

- **MCP:** registry (`Core/xgpt_os/mcp/registry.py`), explicit registration, least-privilege scopes, discovery and invocation tested separately, timeouts, invocation logs, enable/disable. Default disabled.
- **Android:** decide D1; Shizuku state machine (not installed / not running / binder not connected / not granted / granted / API incompatible); ADB and Termux:API diagnostics as read-only probes through the gateway; device-side scripts in `tests/device/`.
- **Terminal:** ZSH, plugins, Persian UTF-8 font, prompt, git status, status line, history search, tmux sessions. Back up every rc file. Never replace Termux binaries or overwrite tmux.

**Blockers:** D1; device for every terminal and Shizuku acceptance test (BLOCKED in sandbox).

## Milestone M9 — Runtime manager and recovery controller

- Consolidate runtime code (F-RUNTIME-1) behind one manager: start, stop, restart, status, health, logs, pid, port, version, provider status, model readiness, recovery state. Tests first.
- Recovery controller: bounded loop (OBSERVE → … → COMMIT/ROLLBACK), backups, approval for sensitive changes, repair history, recovery report. Failures are reported, never hidden.
- Android background limits: the foreground-service design is documented in `TARGET_STATE.md` §9; device verification BLOCKED.

## Milestone M10 — Device acceptance and release

- Run `tests/device/*` on the POCO (Android 17 / HyperOS, Termux, Andronix Debian 13, Shizuku authorised by the user). Results are recorded from the real run with the real exit codes; nothing is pre-filled.
- Every item in the 34-item acceptance matrix in `docs/audit/TEST_EVIDENCE.md` moves from BLOCKED to PASS or FAIL only with observed evidence.

## What the user must provide

1. Answers to decisions **D1–D5** in `docs/migrations/MIGRATION_PLAN.md` §4.
2. Access to the POCO for device-side runs (no screenshots or results are invented in the meantime).
3. Provider keys for FreeToken's upstream providers, if real provider tests are wanted (kept in the secret file, never sent to chat or Git).
4. Confirmation of the target branch name. The mission named `feature/xgpt-os-autonomous-foundation`, but this session is fixed to `arena/6a484a80-xteam`, so work stays on that branch.
5. Confirmation that the mission's truncated section (the text after "MISSION 8" in the brief) should be added, because the brief ends there.
