# XGPT OS — Architecture Gap Report, Dependency Map, Data Map, Migration Plan

Status: **analysis only**. This document changes no runtime behaviour. Every
claim is tied to a source path, a symbol, or a test that exists in this
repository at the revision below. Anything not observed is marked
`UNVERIFIED` rather than assumed.

- Revision: `23dc84e54d0f100a7498b4e517246894ca124ae8` (`arena/2c1e7357-xgpt`)
- Database: `~/.local/share/xgpt-os/xgpt.sqlite3`, `PRAGMA user_version = 10`
- Port: `41813`; single Core `xgpt_os/app.py:create_app`
- Measured size: **35,367** Python LOC under `Core/xgpt_os`, **88** HTTP routes,
  **68** backend test files, **31** React components, **14** navigation views.

Status vocabulary used below: `WORKING` (source + test prove it), `PARTIAL`
(works for some inputs, with a named limit), `DEMO` (renders/returns but has no
real effect), `ABSENT` (no implementation), `UNVERIFIED` (cannot be proven in
this environment).

---

## 1. Target architecture (what "XGPT OS" must become)

Seven pillars plus two cross-cutting rules:

| # | Pillar | One-line contract |
|---|---|---|
| P1 | **Cognitive Core** | One place assembles context, classifies intent, plans, and decides; every model call goes through it. |
| P2 | **Multi-Agent Engine** | Named agents with roles/limits, a shared blackboard, a critic, and an arbiter; no free-form agent spawning. |
| P3 | **Live Model Fabric** | Every model route carries live, evidenced state (free/paid, healthy, latency); no invented availability. |
| P4 | **Hybrid Linux Runtime** | Termux fallback *or* embedded CPython *or* proot container, supervised by one supervisor with one status source. |
| P5 | **Android Capability Gateway** | Every capability (probe or mutation) is registered, typed, risk-classed and executed through `ExecutionGateway`. |
| P6 | **Project DNA** | Authoritative, derived-from-source facts about the project (revision, schema, modules, tests, dependency edges), versioned so drift is detectable. |
| P7 | **Self Engineering** | Detect degradation → propose fix candidates (ranked, with evidence) → repair only through the allowlist → verify → record. |

Cross-cutting rules required by the owner and checked in this report:

- **C1 — single gateway:** no UI tab, agent or module may bypass
  `ExecutionGateway` for mutations.
- **C2 — single event bus:** every state change is published once and consumed
  by subscribers (UI, audit, guardian), instead of ad-hoc per-feature writes.
- **C3 — no parallel system:** new pillars extend existing modules; no second
  Core, DB, router, dashboard or runtime.
- **C4 — authority of evidence:** displayed status must come from a probed
  source, never from a cached wish.

---

## 2. Pillar-by-pillar gap analysis

Each subsection answers the six required questions.

### P1 — Cognitive Core

1. **Where implemented.** `core/intent.py` (1,522 LOC) — deterministic Persian
   rule engine, `IntentEngine.analyze`; `core/orchestrator.py` (373 LOC) —
   `Orchestrator.plan` produces `OrchestrationPlan` from intent + capability
   descriptors (no model call: verified by absence of `model_router`/`GatewayRequest`
   references in that file); `core/missions.py` (2,212 LOC) — the only module
   that actually calls the model (`router.run` at lines ~1200 and ~1267) after
   `sanitize_for_model`; `core/memory.py` (569), `core/knowledge.py` (809),
   `core/autopilot.py` (1,401).
2. **Actually working.** Intent classification, mission lifecycle, approval
   resume, memory CRUD/lifecycle, knowledge graph build — each has tests
   (`tests/test_missions.py`, `test_autopilot.py`, `test_assistant_scenarios.py`,
   `test_memory_phase15.py`, `test_knowledge_graph.py`).
3. **Partial / demo.** `Orchestrator.plan` is deterministic and never consults
   a model, so "planning" today means "rules → steps". There is **no context
   assembly policy** shared by chat, missions and autopilot: each builds its own
   message list (missions lines ~731, ~2008). There is no reflection,
   consolidation, decay or working-memory tier — memory is a flat table with
   provenance.
4. **Dependencies.** `Database` → `MemoryManager` → `KnowledgeGraph`;
   `IntentEngine` → `Orchestrator` → `ExecutionGateway`; `Missions` →
   `ModelRouter` + `MemoryManager` + approval system.
5. **Needed changes.** Introduce one `ContextAssembler` (reusing
   `memory.retrieve_detailed` + `knowledge` + mission history) used by missions,
   assistant and autopilot; add a planning step that can call the router with a
   strict JSON contract and fall back to deterministic rules; add reflection as
   a post-mission hook that writes memories through the existing
   `MemoryManager` (approval-gated when it mutates).
6. **Proving tests.** New: `test_context_assembler.py` (same request from chat
   and mission yields identical context hash), `test_cognitive_plan_contract.py`
   (invalid model plan falls back deterministically), plus existing
   `test_missions.py` unchanged.

### P2 — Multi-Agent Engine

1. **Where implemented.** **ABSENT as an engine.** Only two fragments exist:
   `core/intent.py:649` emits a plan step named `"critic"`, and
   `core/self_engineering.py:887` has `plan(critics=[...])`. There is no agent
   registry, no role definition, no blackboard, no arbiter, no agent-to-agent
   message type.
2. **Actually working.** The `critic` intents produce read-only inspection
   plans; `self_engineering.plan` ranks critic findings. Both are single-pass
   code paths, not agents.
3. **Partial / demo.** Any claim of "agents that debate" is **not** supported by
   the current source.
4. **Dependencies.** Would sit on P1 (context), P3 (model calls), P5 (tools),
   and must reuse `missions.py` for lifecycle rather than creating a second
   mission engine.
5. **Needed changes.** Add `core/agents/` with: `AgentSpec` (role, allowed
   capabilities, max calls, risk ceiling), `AgentTeam` (fixed roster: planner,
   researcher, implementer, critic, verifier), `Blackboard` (in-memory per
   mission, persisted as mission_events), `Arbiter` (deterministic scoring +
   evidence required for any claim). All model traffic goes through
   `ModelRouter`; all mutations through `ExecutionGateway`; every turn is a
   `mission_events` row so the existing event log stays the single history.
6. **Proving tests.** `test_agent_team_contract.py` (roles cannot exceed
   capability/risk ceiling), `test_arbiter_requires_evidence.py` (an unbacked
   claim loses), `test_agent_team_budget.py` (call budget enforced),
   `test_agent_no_direct_mutation.py` (gateway spy sees every mutation).

### P3 — Live Model Fabric

1. **Where implemented.** `providers/router.py` (2,320 LOC — `ModelRouter`,
   `GatewayRequest/Result`, `candidates`, cooldowns, `list_catalog`);
   `providers/catalog.py` (`is_free_model` — free only when live metadata says
   zero price, unknown ≠ free); `providers/discovery.py`
   (`discover_providers`, `discovery_report`); `providers/health.py`
   (`CircuitBreaker`, `UsageStats`, `RetryPolicy`); `providers/credentials.py`
   (0600 store); `providers/templates.py`, `user_providers.py`;
   adapters `openai_compatible.py`, `deepseek_web.py` (httpx), `unorouter.py`,
   `opencode_bridge.py`. Routes: `/models`, `/models/refresh`, `/models/verify`,
   `/models/credentials`, `/models/templates`, `/models/providers`,
   `/gateway`. UI: `LiveModelsList.tsx`, `ProviderSetup.tsx`,
   `ModelCredentials.tsx`, gateway filters incl. «رایگان».
2. **Actually working.** Route configuration, credential storage, circuit
   breaker, cooldown persistence, catalog shaping, free/paid classification
   logic, CSRF-protected credential endpoints — tests
   `test_model_credentials.py`, `test_model_gateway.py`, and frontend
   `LiveModelsList.test.tsx`, `ProviderSetup.test.tsx`.
3. **Partial.** Live reachability is **externally blocked** in this environment
   (BLOCK-2: WARP exit → 403/429 from OpenAI, OpenRouter, Groq, Kilo,
   Unorouter). So "verified" state cannot be produced here; the UI must keep
   saying `UNVERIFIED` rather than inventing green. There is also a split
   surface: `/models` and `/gateway` present overlapping views of the same
   state, which is drift risk.
4. **Dependencies.** `credentials` → env injection → router adapters; `router`
   → `health` (breaker) → `model_probes`/`model_usage` tables; UI → `/models*`
   and `/gateway`.
5. **Needed changes.** (a) One read model: make `/gateway` the single source and
   have `/models` derive from it (or vice versa) — no duplicated shaping.
   (b) A background prober with a persisted schedule and jitter, writing
   `model_probes`, so free-model status is fresh when the owner opens the tab.
   (c) An explicit `FREE / PAID / UNKNOWN` badge driven only by probe +
   catalog, plus a "why this status" tooltip with evidence timestamp.
   (d) A "model section integrity" check (duplicate route keys, stale
   credentials, provider without adapter) surfaced in the guardian.
6. **Proving tests.** `test_model_fabric_single_source.py` (`/models` and
   `/gateway` agree field-by-field), `test_free_badge_requires_evidence.py`
   (no probe → `UNKNOWN`, never `رایگان`), `test_prober_schedule.py`,
   `test_model_integrity_report.py`.

### P4 — Hybrid Linux Runtime

1. **Where implemented.** `launcher.py` (2,803 LOC — largest module: CLI, boot,
   install, doctor, update); `runtime.py` (577); `server.py`; `device/termux.py`
   (895), `device/environment.py` (773 — `plan_bootstrap`, `plan_install`);
   `Installer.py`; Android capsule `MainActivity.java` +`RuntimeInstaller.java`
   + `XgptRuntimeService`; `android/bundle_runtime.sh`;
   `PROVISION_SCRIPT`/`STATUS_SCRIPT` (6-phase proot flow).
2. **Actually working.** proot container provisioning end-to-end — verified on
   device: `[1/6]…[6/6]`, Debian 13 trixie aarch64, `container exited rc=0 in 40s`,
   idempotent re-run 38s (registry V.8.1–V.8.4, all `VERIFIED`). Foreground
   service keeps the runtime alive when switching apps (witnessed).
3. **Partial.** Three runtimes coexist (Termux, embedded CPython, proot) with
   **no single supervisor** and no unified status: each reports through its own
   path (`/environment`, `/runtime`, panel copy). Boot failure modes are handled
   per-path, so "which runtime is actually serving 41813" is not answerable from
   one API. Container install is currently *manual/one-tap*, not auto-run on
   first launch for every install path.
4. **Dependencies.** `launcher` → `app.create_app`; Android service → binary;
   `Installer.py` → `bundle_runtime.sh`; proot flow → Termux `RUN_COMMAND`
   bridge (needs `allow-external-apps=true`).
5. **Needed changes.** A `RuntimeSupervisor` that enumerates the three backends,
   picks one by policy, exposes one `/runtime/state` contract (backend, pid,
   port, db, uptime, last_error, evidence) and drives auto-bootstrap on first
   launch (with the existing 6 phases), idempotent and approval-free because it
   is the product itself. Keep `Installer.py` as the CLI face of the same
   supervisor.
6. **Proving tests.** `test_runtime_supervisor_selection.py` (deterministic
   backend choice), `test_runtime_state_contract.py` (single payload),
   `test_bootstrap_idempotent.py` (second run performs no installs),
   plus the existing device evidence for the proot phases.

### P5 — Android Capability Gateway

1. **Where implemented.** `device/registry.py` (691), `permissions.py` (536),
   `shizuku.py` (948), `termux.py` (895), `shell.py` (686),
   `terminal_intel.py` (1,063), `actions.py` (535), `evidence.py` (305);
   boundary: `core/policy.py` (375) `ExecutionGateway`/`PolicyEngine`/
   `ApprovalManager`; `core/tools.py` (1,073) tool registry bound to the gateway.
2. **Actually working.** Typed actions, single-use approvals bound to
   action+params, risk classes, read-only probes separated from mutations —
   `test_policy.py`, `test_approval_flow.py`, `test_device_security_invariants.py`.
3. **Partial — real bypasses found.** Direct `subprocess` calls outside the
   device adapters exist in `core/tools.py` (several `subprocess.run` sites),
   `core/self_audit.py`, `core/provenance.py`. These are read-oriented, but they
   are **not** routed through the capability registry, so they are invisible to
   the gateway's audit trail and cannot be risk-classed.
4. **Dependencies.** registry → adapters → shell/shizuku/termux; actions →
   gateway → approvals; UI (`App.tsx` device/operations panels) → `/capabilities*`,
   `/actions/:id/execute`, `/approvals/*`.
5. **Needed changes.** Move every `subprocess` site behind a
   `CapabilityRegistry`-declared read probe (no behaviour change), add a
   static guard test that fails if `subprocess`/`os.system` appears outside
   `device/` + an allowlist, and make the UI call capabilities only through the
   gateway endpoints.
6. **Proving tests.** `test_no_subprocess_outside_device.py` (AST scan),
   `test_capability_registry_covers_tools.py`, existing security invariant suite.

### P6 — Project DNA

1. **Where implemented.** `core/knowledge.py` (809 — graph build/summary),
   `core/provenance.py` (git-derived facts, `subprocess` git call),
   `core/project.py` (`PROJECT_DNA` static), `/brain`, `/brain/graph`,
   `/brain/search` routes.
2. **Actually working.** `/brain` reports live git revision, schema version and
   canonical module presence from read-only source evidence
   (`test_brain_provenance.py`, `test_core_intelligence.py`).
3. **Partial.** DNA is a point-in-time snapshot; there is no stored revision→DNA
   history, so drift ("module disappeared / test removed") is not detectable
   automatically. Dependency edges are shallow (imports are not fully graphed —
   this report's dependency map had to be built by hand).
4. **Dependencies.** `knowledge` → `memories` (active only); `provenance` → git;
   `/brain` → both.
5. **Needed changes.** Persist a DNA snapshot per revision (new additive table
   `dna_snapshots`), diff consecutive snapshots, expose `/brain/drift`, and have
   the guardian consume drift as a FAIL source.
6. **Proving tests.** `test_dna_snapshot_diff.py` (removed module ⇒ drift FAIL),
   `test_brain_drift_route.py`.

### P7 — Self Engineering

1. **Where implemented.** `core/self_audit.py` (1,081 — diagnoses, severity,
   `heal`), `core/self_engineering.py` (1,942 — critics, plan),
   `core/diagnostics.py` (478 — `REPAIRS` allowlist),
   `core/dashboard_health.py` (322 — **section-level health agent**),
   `update_engine.py` (1,121), routes `/diagnostics`, `/selfcheck`,
   `/selfcheck/heal`, `/dashboard/health`, `/dashboard/health/heal`,
   `/engineering`, `/engineering/answer`.
2. **Actually working.** `DashboardHealthAgent.check()` maps 11 dashboard
   sections to real evidence probes and repairs only allowlisted items;
   `heal()` attempts repairs and re-checks. Tests under
   `tests/test_diagnostics*.py`, `test_self_audit*.py`.
3. **Partial — three concrete gaps.**
   (a) `SECTION_SOURCES` mirrors `App.tsx NAV_ITEMS`, but the live nav has 14
   views and a 5-tab mobile bar; sections such as `studio`, `environment`,
   `overview` are not covered, so the "guardian" is blind to exactly the parts
   the owner uses most.
   (b) No scheduler: health is computed on request (15 s cache), never on a
   timer, so degradation is only seen when someone opens the panel.
   (c) No "alternative fix" ranking: `heal()` tries the one allowlisted repair;
   if it fails there is no second candidate and no post-repair verification
   gate.
4. **Dependencies.** `diagnostics` (REPAIRS) → `self_audit.heal`; health agent →
   state attributes (`diagnostics`, `self_audit`, `model_router`,
   `capability_registry`, `execution_gateway`).
5. **Needed changes.** Extend `SECTION_SOURCES` to every real view; add a
   read-only periodic `health_tick` (asyncio task started in `create_app`,
   interval configurable, no mutations) writing the last report to a small
   persisted row; add `FixCandidate` ranking (repair id, cost, risk, expected
   effect) and a post-repair verification that compares before/after status;
   add a "bug agent" that converts FAIL sources with drift evidence into a
   registry task proposal (no auto-edit).
6. **Proving tests.** `test_guardian_covers_all_views.py` (every NAV id has a
   section), `test_health_tick_writes_snapshot.py`, `test_fix_candidates_ranked.py`,
   `test_repair_verified_after_heal.py`.

---

## 3. Cross-cutting findings

| Rule | Finding | Evidence |
|---|---|---|
| **C1 single gateway** | Mostly true, but `core/tools.py`, `core/self_audit.py`, `core/provenance.py` call `subprocess` directly, outside the capability registry. | grep of `subprocess.` outside `device/` |
| **C2 single event bus** | **Absent.** There is no `EventBus` class; state changes are written ad hoc (54 emit/record sites) into `mission_events`, `audit_log`, `model_usage`, `model_probes`. | grep `EventBus` → 0 hits |
| **C3 no parallel system** | True today: one Core, one DB, one router, one dashboard, one port. The capsule is a view, not a second backend. | Master architecture map, verified earlier |
| **C4 evidence only** | Mostly true (`is_free_model` refuses to guess; prober states persisted). Drift risk: `/models` vs `/gateway` shape the same state twice. | `catalog.is_free_model`, route inventory |
| **UI → API coupling** | 14 views call 88 routes directly via fetch; there is no single "gateway" client layer that could enforce C1/C2 on the client side. | `App.tsx`, `api.ts` |
| **Guardian coverage** | 11 health sections vs 14 views + 5 tabs. | `dashboard_health.SECTION_SOURCES` vs `App.tsx NAV_ITEMS` |

---

## 4. Dependency map (backend)

```
Android capsule (MainActivity + service)
        │ HTTP loopback 127.0.0.1:41813
        ▼
app.create_app() ──auth/CSRF──► api/routes.py (88 routes)
        │                              │
        │                              ├─► RuntimeSupervisor (ABSENT — target P4)
        │                              ├─► DashboardHealthAgent (dashboard_health.py)
        │                              └─► frontend (14 views)
        ▼
Database (22 tables, schema v10)
        │
        ├─► MemoryManager ──► KnowledgeGraph ──► /brain (Project DNA)
        │        └─► memory_versions, memories_fts
        ├─► PolicyEngine ──► ApprovalManager ──► ExecutionGateway
        │        └─► typed actions (terminal/workspace/device/memory)
        ├─► MissionManager ──► IntentEngine / Autopilot / Orchestrator
        │        └─► ModelRouter (only model caller)
        ├─► CapabilityRegistry ──► device adapters (termux/shizuku/shell)
        ├─► SelfAudit ──► Diagnostics.REPAIRS ──► heal
        └─► UpdateEngine ──► git sync
```

Known disconnected/duplicate items (already tracked in the master architecture
map, reconfirmed): three secret-pattern sources; two `ShellResult` shapes;
duplicated `_now/_now_iso/_git/_parse_time` helpers. No second Core exists.

---

## 5. Data map (SQLite v9, 21 tables)

| Table | Owner | Purpose | Notes |
|---|---|---|---|
| `conversations`, `messages` | assistant | chat history | |
| `sessions` | auth | session tokens | |
| `missions`, `mission_events` | missions | lifecycle + event log (de facto bus) | candidate substrate for C2 |
| `approvals` | policy | single-use approvals | bound to action+params hash |
| `audit_log` | security/audit | security-relevant actions | ids only, no secrets |
| `memories`, `memory_versions` | memory | semantic memory + history | secret rejection on write |
| `memories_fts*` | memory | FTS5 index | tables exist at v9 |
| `knowledge_nodes`, `knowledge_edges`, `knowledge_meta` | knowledge | derived graph | rebuildable |
| `capability_checks` | device registry | probe evidence | |
| `model_usage`, `model_probes` | router | usage + probe state | source for P3 badges |
| `shell_executions` | shell | execution records | |

Gaps for the target architecture: no `dna_snapshots` (P6 drift), no
`health_snapshots` (P7 periodic guardian), no `agent_turns` (P2 — reuse
`mission_events` instead of a new table where possible).

---

## 6. Gap register (prioritised)

| ID | Gap | Pillar | Severity | Fix shape |
|---|---|---|---|---|
| G-01 | Guardian blind to `overview`, `environment`, `studio` views; no periodic tick; single repair candidate | P7 | High | extend sections, health_tick, ranked candidates |
| G-02 | No EventBus; 54 ad-hoc emit sites | C2 | High | thin bus over `mission_events` + subscribers |
| G-03 | `/models` and `/gateway` shape the same state twice | P3 | High | one read model, other derives |
| G-04 | Free-model badge can go stale; no scheduled prober | P3 | High | persisted prober schedule → `model_probes` |
| G-05 | No multi-agent engine (only critic fragments) | P2 | High | `core/agents/` with roster+arbiter |
| G-06 | `subprocess` outside device adapters | P5 | Medium | read probes via registry + AST guard |
| G-07 | No single runtime status / supervisor | P4 | High | `RuntimeSupervisor` + `/runtime/state` |
| G-08 | No DNA history / drift detection | P6 | Medium | `dna_snapshots` + `/brain/drift` |
| G-09 | No shared context assembler | P1 | Medium | `ContextAssembler` |
| G-10 | UI calls routes directly (no client gateway) | C1 | Low | typed client layer |

---

## 7. Migration plan (reversible, evidence-gated)

Each phase: one owner, additive only, tests before/after, explicit rollback.

### M0 — Baseline lock (1 step)
Record revision, route count, table list, test counts, guardian coverage.
Rollback: none (documentation).
Gate: `pytest -q` exit 0, `git diff --check` exit 0.

### M1 — Guardian completeness (P7, G-01) — **first execution phase**
Extend `SECTION_SOURCES` to every live view; add `health_tick` asyncio task
(persisted last snapshot, no mutation); rank repair candidates and verify after
repair. Reuses `diagnostics.REPAIRS` and `self_audit.heal`.
Gate: `test_guardian_covers_all_views.py`, `test_health_tick_writes_snapshot.py`,
`test_fix_candidates_ranked.py`, `test_repair_verified_after_heal.py`; full suite
green; `/dashboard/health` returns a section for every NAV id.
Rollback: revert the three files (`dashboard_health.py`, `create_app` hook, tests).

### M2 — Single read model for the fabric (P3, G-03/G-04)
Make `/gateway` authoritative; `/models` derives; add scheduled prober writing
`model_probes`; free badge = probe+catalog only.
Gate: `test_model_fabric_single_source.py`, `test_free_badge_requires_evidence.py`,
`test_prober_schedule.py`; UI shows `UNKNOWN` where no probe exists.
Rollback: feature flag `XGPT_FABRIC_SINGLE_SOURCE=0` restores old shaping.

### M3 — EventBus over mission_events (C2, G-02)
Add `core/events.py` with `publish/subscribe`, backed by `mission_events`; wire
missions, approvals, gateway, guardian as publishers/subscribers. No new table.
Gate: `test_event_bus_ordering.py`, `test_event_bus_single_write.py`; existing
mission tests unchanged.
Rollback: subscribers are optional; flag `XGPT_EVENT_BUS=0`.

### M4 — Capability gateway closure (P5, G-06)
Move `subprocess` sites behind registry-declared read probes; AST guard test.
Gate: `test_no_subprocess_outside_device.py`, security invariants green.
Rollback: per-site revert; no data change.

### M5 — RuntimeSupervisor + auto-bootstrap (P4, G-07)
One `/runtime/state`; policy-based backend choice; first-launch bootstrap reuses
the verified 6-phase proot script; idempotent.
Gate: `test_runtime_supervisor_selection.py`, `test_runtime_state_contract.py`,
`test_bootstrap_idempotent.py`; on-device: setup completes with rc=0 and the
service survives app switching.
Rollback: supervisor falls back to current launcher path behind a flag.

### M6 — Context assembler + plan contract (P1, G-09)
One assembler for all model callers; optional model planning with deterministic
fallback.
Gate: `test_context_assembler.py`, `test_cognitive_plan_contract.py`.
Rollback: flag `XGPT_MODEL_PLANNING=0`.

### M7 — Multi-Agent Engine (P2, G-05)
Roster, blackboard, arbiter, budgets; every turn recorded as `mission_events`.
Gate: `test_agent_team_contract.py`, `test_arbiter_requires_evidence.py`,
`test_agent_team_budget.py`, `test_agent_no_direct_mutation.py`.
Rollback: engine is opt-in per mission type.

### M8 — Project DNA drift (P6, G-08)
`dna_snapshots` (additive migration v10), `/brain/drift`, guardian source.
Gate: `test_dna_snapshot_diff.py`, `test_brain_drift_route.py`, migration test.
Rollback: table unused if flag off.

Ordering rationale: M1 first because it gives the owner a real health verdict
before anything else changes; M2/M3 next because they remove duplicated truth;
M4/M5 harden the gateway/runtime; M6/M7 add cognition; M8 closes the loop.

---

## 8. What must NOT change

- `policy.py` semantics (approval ⇒ mutation) — extend only with tests.
- Single port `41813`, single DB path, single `create_app`.
- Termux fallback and the verified proot flow (V.8) — wrap, never replace.
- No deletion of routes/tables/models without a deprecation note and a parity
  test that the replacement returns the same contract.

---

## 9. Current evidence baseline (for regression comparison)

| Check | Result |
|---|---|
| `pytest tests/ -q` | exit 0 — 750 tests, 0 failures |
| `pyflakes xgpt_os tests` | exit 0 — 0 diagnostics |
| `npm test` | 132/132 |
| `npm run lint` / `typecheck` | exit 0 / exit 0 |
| `git diff --check` | exit 0 |
| Docker/device proot setup | rc=0, 6 phases, 40 s (V.8.4) |

---

## 10. Immediate next step

Execute **M1** (guardian completeness) because it is additive, low-risk, and
produces the "health guardian" the owner asked for; then M3 (event bus) and M2
(model fabric single source) in that order. Nothing in M1 touches `policy.py`,
the database schema, or the runtime path.
