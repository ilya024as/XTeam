# XGPT — Target Architecture: Unified XGPT Core (Phase 1 Design)

Design derived from the Phase Zero audit at revision `b6429c15`. It maps every
target layer onto **existing modules** (reuse) versus **new modules** (build),
so no working subsystem is replaced for elegance. Security invariants I1–I11
are constraints, not negotiable goals.

## 0. Non-negotiable constraints carried forward

- One Core (`app.py: create_app`), one DB (v9), one port (41813), one dashboard.
- Every mutation still crosses `ExecutionGateway` (I1) with typed actions (I2),
  single-use hash-bound approvals (I3), model/proposal separation (I4).
- Session+CSRF (I8), secret redaction (I7/I11), SSRF-safe providers, loopback-only.
- No fake status (I10): unavailable stays unavailable.

## A. Experience Layer

| Capability | Target | Reuse (existing) | Build (new) |
|---|---|---|---|
| Chat + streaming | mission-driven SSE | `MissionManager`, `mission_events`, `routes.py:1577` | — |
| Voice / multimodal | capture + route | `providers` task kinds `voice/vision` (`config.py:12`) | frontend capture component; intent hook |
| Project workspace | files/terminal/git/build | `WorkspaceTools` (`core/tools.py:460`), `PtySessionManager`, `TerminalPanel` | dependency/lifecycle index (D11) |
| Agent timeline | execution trace | `mission_events`, `AssistantRunTrace.tsx`, `runTrace.ts` | — |
| Settings/permissions/models/diagnostics | panels | `PermissionCenter`, `ModelCredentials`, `DiagnosticsPanel` | — |

Debt to clear first: **D3** split `App.tsx` (6,215 LOC) into panel components
over the existing `api.ts` contract. No API change.

## B. Intent and Context Engine

Reuse `core/intent.py: IntentEngine.analyze` (deterministic Persian rules,
`INTENTS`, `PlannedStep`). Extend (bounded):

1. **Complexity estimate** — add `IntentResult.complexity ∈ {trivial, normal,
   multi_stage}` from step count + capability weight (no LLM call).
2. **Clarify only when essential** — `_follow_up` already detects follow-ups;
   add a `needs_clarification` flag when a required slot (target path, device,
   project) is absent **and** the intent mutates state. Ordinary chat never
   clarifies.
3. **Agent-team gating** — only `multi_stage` intents spawn the
   `_process_plan` path; ordinary chat runs a single completion. Enforced in
   `MissionManager._process`, not by the model.

Intent remains **non-authoritative**: it never mutates (existing rule).

## C. Unified Gateway

**Problem (D1):** three authorities — `ExecutionGateway`, `ModelRouter`,
`MissionManager` — called directly by 96 routes.

**Design:** one facade `core/gateway.py: UnifiedGateway` that *delegates*; it
is not a god object and contains no business logic.

```python
class UnifiedGateway:
    def __init__(self, *, actions: ExecutionGateway, models: ModelRouter,
                 missions: MissionManager, events: EventBus): ...
    async def chat(self, req: ChatRequest) -> ChatHandle      # → missions
    def execute(self, req: ActionRequest) -> ActionResponse    # → actions.execute*
    async def complete(self, req: ModelRequest) -> ModelResponse  # → models.run
    def subscribe(self, cid: CorrelationId) -> AsyncIterator[Event]  # → events
```

Contracts (new, small):
- **`correlation_id`** (uuid) attached to every request, propagated into
  `audit_log` and `mission_events` (D10).
- **`Idempotency-Key`** on POSTs; a replayed key returns the first result
  instead of re-running (stored in a small `idempotency` table).
- **Timeouts / cancellation / retry budgets** — already exist in
  `Settings.provider_*` and `ModelRouter`; the facade *exposes* them uniformly.
- **Structured errors** — reuse `GatewayError`/`ProviderFailure` kinds; add a
  stable `code` enum for routes.

Migration is **facade-first, behavior-preserving**: routes call
`UnifiedGateway`, which calls the same three services. Invariant tests
(`test_device_security_invariants`, `test_user_actions_gateway`,
`test_memory_gateway`) must pass unchanged.

**STATUS (2026-12-08): spec C DONE — both contracts and the facade.**

**Idempotency — done.** `xgpt_os/api/idempotency.py`
(`IdempotencyMiddleware`, pure ASGI, registered **innermost**) + the
`idempotency` table (schema bumped **v9 → v10**). Opt-in per request via the
`Idempotency-Key` header on `POST`/`PUT`/`PATCH` under `/api/`. Only `2xx`,
non-streaming, cookie-free, redacted bodies are stored; errors and
`Set-Cookie` responses are never stored so a retry can always re-run; the
same key with a different payload is `409`; records are scoped by a digest of
the session cookie so sessions can never replay each other; concurrent
duplicates are serialised per key.

**Correlation id — done, and the earlier half-state is closed.** The first
cut was gateway-level only: no route passed an id, no request had one, and
nothing reached `mission_events`, while the tests stayed green. Now the id of
the in-flight request lives in a `ContextVar` (`core/correlation.py`) bound by
an **outermost** `api/correlation.py: CorrelationIdMiddleware`, so all 53
`app.state.*` call sites inherit it without being edited (verified: anyio
copies the context into the sync-route threadpool). Stamped at the two
chokepoints — `Database.add_audit` (single audit sink) and
`MissionManager._event` (single `mission_events` publish point) — plus the 6
gateway methods. Inbound `X-Correlation-ID` is accepted only as
`[A-Za-z0-9._:-]{1,64}` and echoed back on every response.

Evidence: `tests/test_idempotency.py` (22) + `tests/test_correlation.py`
(14); full suite **848 passed, exit 0**; `pyflakes` 0; audit 17/17. Details
in `XGPT-VERIFICATION-LOG.md` (2026-12-08).

**Facade — done.** `core/gateway.py: UnifiedGateway`, registered as
`app.state.unified_gateway` and adopted by **all 53** raw call sites across
the 8 route modules; `grep` for the raw authorities under `api/routes/`
returns nothing. Operation methods `execute` / `execute_user` /
`execute_user_async` / `chat` cover what routes drive; the `execution` /
`models` / `missions` properties are the documented escape hatch (named
`execution`, not `actions`, because `ExecutionGateway` already has an
`.actions` registry). `subscribe` and `complete` are **absent on purpose**
(D4 EventBus / no caller) and a test locks them out of looking implemented.
The facade proves it does not weaken approval, DENY or the revocation gate,
and two guards (a spy on `app.state.unified_gateway` plus a static sweep of
every route module) stop routes reaching past it again.

Evidence: `tests/test_unified_gateway.py` (13); full suite **861 passed,
exit 0**; route table **101 (method, path) unchanged**; audit 17/17.

**Still open for spec C:** the dashboard sends neither `X-Correlation-ID` nor
`Idempotency-Key` — `frontend/src/api.ts:request()` has no retry loop, so a
per-call random key or id would be cosmetic; adopting them needs the "same
logical request" boundary decided first. `UnifiedGateway.subscribe` waits on
D4 `EventBus`.

## D. Model Intelligence & Arena

Reuse `providers/router.py`: `ModelRoute`, `candidates()`, `run()`, `probe()`,
`live_models()`, `autoroute_snapshot()`, `usage_snapshot()`, cooldowns,
circuit breaker, `StreamEvent`.

Build (bounded, offline, no device mutation):
1. **Capability registry** — extend `ModelRoute.tasks` → `capabilities`
   (tools/vision/long-context) persisted beside `model_probes`.
2. **Head-to-head A/B eval** — `arena.py`: run the *same* prompt set over N
   routes, score by existing signals (latency, finish_reason, tool-call
   validity, garbled-text detector `_looks_garbled`), emit a report. Reads-only
   against providers; results → `model_usage`/`model_probes`.
3. **Cost/token estimation** — extend `_persist_usage` with per-route token
   totals already captured in `CompletionResult.usage`.

Everything here is measurable and never fabricates a winner (I10).

## E. Stateful Orchestration, Streaming, Resumability, Approval

Already present and preserved: `MissionManager._process`/`_run_assistant_loop`,
SSE `mission_events` with last-id replay, `resume_mission`/`_resume`,
interrupted-mission re-marking on startup, tool approval
(`approve_pending_tool`/`deny_pending_tool`).

**EventBus — done (D4).** `core/events.py: EventBus` is bounded (512-event
window), thread-safe and **in-process only**. Publishing happens at the two
single writers that already existed — `Database.add_audit` and
`Database.add_event` — so no call site changed, and a row is published **after**
its transaction commits (a reader woken by the bus always finds the record).
Reader side is `UnifiedGateway.subscribe()`; the first real consumer is the
mission SSE stream, which used to sleep 0.25 s and now waits on the bus while
still replaying from SQLite, so **the tables remain the store** and a lost
signal costs latency, never an event.

Scope was decided from the readers, not from the table list: only
`audit_log` and `mission_events` are event streams. `model_probes`,
`capability_checks`, `shell_executions` and `model_usage` are state/report
tables — publishing them would be noise with no consumer — and the terminal
PTY stream is excluded on purpose (a high-frequency byte stream with its own
cursor and backpressure would flood the window). No HTTP endpoint serves bus
traffic yet; doing so needs an already-authorised scope plus the normal
session/CSRF checks (invariant **I12**).

Evidence: `tests/test_event_bus.py` (13); full suite **874 passed, exit 0**.

## F. Runtime Independence & Managed Runtime

The Android capsule already ships a real runtime (`bundle_runtime.sh`,
`RuntimeInstaller.java`, `standalone.py → create_app`). Preserve it.

**Open decision (D5):** `Core/android-companion` (`ai.xgpt.companion`,
Shizuku + Accessibility) is an **unbuilt foundation — not connected to Core,
no APK built** (`XGPT-OS-0.3.0-RELEASE.md:27`). It competes only *conceptually*
with the capsule's device adapters, not at runtime. Options:
(a) fold its Shizuku/Accessibility adapters into the capsule,
(b) keep as a separate privileged helper with a documented contract,
(c) retire it. **Requires owner approval** — not started.

**Deployment truth (D16, 2026-12-09):** runtime independence only helps if the
owner can tell *which* build is running. The live service was serving
`index-DWQdGl4o.js` — byte-identical to a copy inside a proot Debian tree with
no `.git`, and absent from this repository — while every test was green. The
update engine could not see it because its "served matches dist" check compares
the served file with the same `dist` it just built. Shipped, read-only:
`xgpt_os/core/runtime_truth.py` (git presence, the real `fatal:` auto-update
reason, dist-vs-src freshness, read-only schema marker, served-bytes SHA-256
comparison), `scripts/xgpt_runtime_verify.py` (operator report, exit 1 on
FAIL), and a `runtime` source inside `DashboardHealthAgent`'s `system` section
so «سلامت بخش‌ها» reports a stale deployment. Replacing the deployed tree is
**not** part of this: it needs owner approval (BLOCK-18).

## G. Unified Project Workspace

Extend `WorkspaceTools` with read-only **dependency + lifecycle index**
(package manifests, git history, build outputs) exposed as gateway actions
`workspace.index.*`. No new dashboard; reuse the existing workspace/terminal
panels.

**Delivered (2026-12-08):** `workspace.file.diff` — a read-only, LOW-risk,
model-callable review primitive (working tree vs index, or index vs HEAD)
behind the existing `ExecutionGateway`. It reuses the `read` path safety gate
(`_resolve`: no traversal/VCS internals/secret names), runs `git diff` as an
argv list, and scrubs output through `security.redact_secrets` (a diff is
where a freshly-added credential would surface). This supplies the "inspect
the actual diff" step of the engineering loop; the dependency/lifecycle index
(`workspace.index.*`) remains open under D11.

## H. D2 execution plan — splitting `api/routes.py` (move-only)

**STATUS: DONE 2026-12-08** — executed exactly as planned below: package
conversion + 12 domain modules + thin `__init__`; route table proven
**96/96 IDENTICAL** to the pre-split source; the two I1 source guards
converted to the shared `all_route_sources` fixture (self-verifying, cannot
go vacuous); all path couplings fixed (`xgpt_engineering` audit 17/17);
full suite **816 passed, exit 0**; `pyflakes` 0. Evidence in
`XGPT-VERIFICATION-LOG.md` (2026-12-08, "D2 complete"). The plan text below
is retained as the record of the constraints that mattered.

Evidence gathered 2026-12-08: `routes.py` is 1,945 LOC / 96 routes; one
`router = APIRouter(prefix="/api/v1")` created at `routes.py:77`, included
once at `app.py:419`. Importers of `xgpt_os.api.routes`: `app.py:17`
(`router`), `core/diagnostics.py:36` (module-name string in
`REQUIRED_IMPORTS`), and two tests via `from xgpt_os.api import routes`.

**Design (no path or behavior change):**

1. `git mv xgpt_os/api/routes.py xgpt_os/api/routes/__init__.py`, so the
   dotted name `xgpt_os.api.routes` and `from ... import router` keep working
   for every existing importer.
2. New `xgpt_os/api/routes/_router.py` holds the single
   `APIRouter(prefix="/api/v1")`. Domain submodules import it from there
   (never from `__init__`, which imports them — avoids a cycle).
3. `__init__.py` = `router` re-export + side-effect imports of every domain
   submodule + re-export of any symbol tests import by name.
4. Domain modules by route prefix (96 routes): `auth`, `models`,
   `capabilities` (+assistant), `permissions` (+approvals/actions), `shell`
   (+pty/sessions), `git_sync`, `conversations`, `missions`, `memory` (+audit),
   `brain` (+intent), `system` (health/runtime/environment/selfcheck/
   diagnostics/dashboard/engineering/ui-audit), `misc` (opencode/project-dna/
   tools/update). Shared helpers (`_set_session_cookies`, `_runtime_snapshot`,
   `_conversation_payload`, `_owned_mission`, `_pty_manager`, `_sse`) move to
   `routes/_common.py`.

**Security-test constraint (must not be weakened):** two I1 source guards do
`inspect.getsource(routes)` and assert forbidden mutation strings are absent
(`tests/test_memory_gateway.py:213`,
`tests/test_user_actions_gateway.py:288`). After the split, `getsource` on
the package returns only `__init__` — the guards would pass **vacuously**.
The split must change them to walk every submodule
(`pkgutil.iter_modules` + `getsource`) so coverage stays total. A split that
makes these tests silent is a regression even if green.

**Definition of done for adding any new gateway action** (learned from the
2026-12-08 `workspace.file.diff` failures — all four are contract tables):
1. register the `ActionSpec` + `TOOL_SCHEMAS` entry in `core/tools.py`;
2. add the id to the exact model-tool set in
   `tests/test_core_intelligence.py::test_model_tool_schemas_expose_only_low_risk_registered_tools`
   (if model-callable);
3. add the id to `action_ids` of the right grant in
   `xgpt_os/device/permissions.py` (`ACTION_TO_GRANT`), otherwise
   `permission_center.coverage()` reports it `uncovered`;
4. bump the snapshot count in
   `tests/test_permission_center.py::test_every_registered_action_is_explained_by_a_grant_scope`
   (`coverage["registered"]`).
Also update `tests/test_workspace_tools.py`'s registration set.

## Migration sequence (each step green before the next)

1. **Baseline** — ✅ done 2026-12-08: backend **807 tests exit 0**; frontend
   **145/145, lint 0, typecheck 0**; `pyflakes` 0; `git diff --check` 0
   (`XGPT-VERIFICATION-LOG.md`).
2. **D7/D8/D9** low-risk dedup — ✅ done with evidence: D7 *largely resolved*
   (`memory` → `security.contains_secret`; `knowledge._redact` composes
   `security.redact_secrets`); D8 and D9 marked **do-not-unify** (separate
   contracts/consumers; intentional precision differences). No code change
   needed beyond D7's already-landed state.
3. **D2** split `api/routes.py` into `api/routes/*` (move-only, same router).
4. **C** add `UnifiedGateway` facade + correlation/idempotency; routes adopt it.
   — ✅ **complete 2026-12-08**: correlation ids on `ExecutionGateway`
   (gateway level, then request level via a `ContextVar` + outermost
   middleware, stamped into `audit_log` **and** `mission_events`);
   `Idempotency-Key` middleware + `idempotency` table (schema **v10**);
   `UnifiedGateway` facade adopted by all **53** route call sites. Evidence:
   `tests/test_correlation.py` (14), `tests/test_idempotency.py` (22),
   `tests/test_unified_gateway.py` (13); full suite **861 passed, exit 0**.
5. **D4** `EventBus` behind existing writes.
   — ✅ **complete 2026-12-09**: `core/events.py: EventBus` published from
   `Database.add_audit`/`add_event`; `UnifiedGateway.subscribe()`; mission SSE
   consumes it (`wait` + `drain`, table still the store). Evidence:
   `tests/test_event_bus.py` (13); full suite **874 passed, exit 0**.
6. **D3** split `App.tsx`.
   — **in progress 2026-12-09**: three move-only slices
   (`shell.tsx`, `assistantViews.tsx`, `missionStates.ts`), `App.tsx`
   6215 → **4799**; every moved block byte-identical to `HEAD` modulo
   `export `. Remaining: `App()` itself (61 `useState` / 16 `useEffect`),
   then the capabilities cluster and shell chrome. Evidence: frontend
   **149 tests / 28 files**, typecheck 0, lint 0, build OK; full suite
   **874 passed** (frontend-only change, count unchanged).
7. **B/D/G** feature depth (complexity, arena, workspace index).

Steps 2–5 are safe, bounded, and test-gated. Steps 6–7 are larger. **D5, the
deployed-tree replacement (D16/BLOCK-18), and real provider/device verification
(D15) are blocked on owner approval / external access.** The live DB is now
**v10** (D14 resolved: an additive `idempotency` table was created by a real
app start, 0 rows).

*Prepared: 2026-12-08 · revision `b6429c15`.*
