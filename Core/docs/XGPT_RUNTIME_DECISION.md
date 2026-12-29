# XGPT Runtime Architecture Decision

**Decision date:** 2026-12-17 · **Status:** proposed, source-aligned; no runtime migration performed.

## Decision

Select **D — Hybrid architecture with one unified XGPT Core, Router and ExecutionGateway**. “Hybrid” means one product core with Android-native lifecycle/UI integration and optional external engineering adapters (Termux, Ubuntu/PRoot, Shizuku, LiteLLM, OpenCode). It does **not** mean multiple competing inference cores. The canonical runtime remains the Python FastAPI Core + React UI/API contract, with Android capsule lifecycle management. External userspaces enhance capabilities; none is required for basic chat/app operation.

`ModelRouter` stays the sole XGPT model-selection/attempt/fallback authority. `UnifiedGateway` stays the Core facade; `ExecutionGateway` remains the one governed mutation boundary. Android should be a client and managed launcher for this core, not a second agent implementation.

## Four alternatives

| Architecture | Android independence | Reliability/startup | Memory/storage/APK | Security | Offline/recovery | Maintenance / DX | Verdict |
|---|---|---|---|---|---|---|---|
| **A. Native XGPT Runtime** (all Kotlin/Android implementation) | High once complete; platform-native lifecycle | Potentially fastest launch after implementation; today would require reimplementing existing Core | Could produce smaller app than bundled Python, but rewrite/testing and model runtimes add risk | Android permission/process model is clear; duplicated auth/tool policy is dangerous | Offline local functionality possible only if models/data are packaged; app process still constrained | Highest rewrite cost; splits behavior and tests | Reject as near-term replacement; selectively use native lifecycle/adapters only |
| **B. XGPT Runtime + Termux adapter** | Low/medium: Termux required for backend if used as runtime | Quick for developer; user bootstrap and external process survival are variable | Small APK, but large external Termux installs | Termux command permission/data boundary; avoid exposing shell as general app authority | Good engineering shell, poor guaranteed product boot/recovery if Termux absent | Excellent owner engineering DX; fragile user production dependence | Keep as optional engineering adapter only |
| **C. XGPT Runtime + Ubuntu/PRoot adapter** | Medium but needs Termux + proot-distro/large rootfs | Slower cold start, apt/bootstrap/service operational complexity | Highest external storage; no APK bundle cost | PRoot is not a security boundary equivalent to Android sandbox; Ubuntu root-inside-proot is not Android root | Broad Linux packages; offline after provision, but failures compound | Strong Linux compatibility, high operations burden | Keep optional developer adapter; never required by APK |
| **D. Unified Core/Router/ExecutionGateway + optional adapters** | Core app can run bundled or connected runtime; external adapters are discovered and optional | One runtime identity, one status truth; Android FGS/watchdog and backend health bounded; startup cost depends on bundle/network | App can ship Python bundle (larger) or remote/Termux dev path; keep adapter packages out of minimal mode | One authorization/policy implementation, adapters capability-scoped; loopback boundary | Base functions local, remote provider optional; recover/reprobe without alternate database/core | Reuses source/tests and allows independently testable adapters | **Choose**, because it evolves existing project, minimizes duplication and honors no-required-Termux/Ubuntu |

“Native” Android here includes the current Java capsule; its embedded CPython startup route is not a native agent core. Building the separate Kotlin companion as a second assistant would violate the single-core decision unless it only acts as a narrow capability adapter.

## Proposed runtime component ownership

```text
Android application
  ├─ app-owned RuntimeController (one process owner/state machine)
  ├─ optional XgptRuntimeService (foreground importance only where allowed)
  ├─ WebView/capsule or future native UI client
  └─ platform capability adapters (only explicit Android APIs/permissions)
       │ loopback, session/CSRF, signed local IPC where needed
       ▼
XGPT Core process (one identity, one data dir, one sqlite DB)
  ├─ FastAPI API + static UI (canonical 41813; isolated fallback ports only)
  ├─ UnifiedGateway / ModelRouter (single route authority)
  ├─ ExecutionGateway / Policy / Approval / permissions (single mutation path)
  ├─ Agent orchestrator + missions + tools
  ├─ capability/evidence/incident registry + diagnostics/repair plan
  └─ adapters: HTTP model APIs, OpenCode CLI, optional LiteLLM, Termux, PRoot,
      Android capability bridge, repository/workspace readers
```

Never let a fallback runtime use a second database and still call it the same session. Before switching the WebView base URL, verify runtime identity, data-dir identity, version and owner; if both 41813 and 41814 answer, do not silently switch to an empty database. Existing `RuntimeInstaller.java` comments explicitly describe canonical vs fallback port distinctions; validate their behavior on device before changing it.

## Lifecycle and state contract

Expose truthful state transitions with timestamp/evidence: `STOPPED → STARTING → RUNNING | DEGRADED | FAILED`; external runtime additionally `EXTERNAL`/`UNKNOWN`. Android foreground service does not prove the Python child is healthy. Health means a bounded `/health` response from expected process identity, canonical data identity and current version. A watchdog may restart only app-owned runtime, under bounded retry/backoff and user-stop semantics. Do not adopt/kill unknown listeners. A bounded FGS is Android 12+ constrained by OS policy; verify Android 16/HyperOS current foreground-service type/start rules through actual build and device test before claiming compliant always-on behavior.

## Technology evaluation (repo evidence vs recommendation)

**Research method / limitation:** Official project GitHub repositories were inspected on 2026-12-17 for OpenCode, LiteLLM, OpenTelemetry Python, Pydantic, HTTPX, FastAPI, pytest, Playwright, AndroidX, Kotlin, Android samples/testing samples, SQLite mirror, Termux app/API and Shizuku. These README/source pages establish project scope/features and exposed status cues, but do not independently validate released binaries, full maintenance cadence, security advisories or current Android policy. Non-GitHub official docs (notably developer.android.com, opencode.ai/docs, docs.litellm.ai, sqlite.org) were not fetched due host restrictions. URLs are official verification pointers; re-check version-specific guidance before changing dependencies or platform behavior.

| Technology | XGPT today | Relevance / compatibility / security / cost | Decision |
|---|---|---|---|
| OpenCode | CLI subprocess bridge + status inspector (`providers/opencode_bridge.py`, `opencode.py`); no declared package | Official repository describes `plan` as read-only, denies edits by default and asks permission before bash; XGPT invokes `--agent plan`, so it is not a general shell tool. Repo page exposes release workflow/package links. Isolated config/workspace and auth behavior need local test; per-call process overhead and prompt in argv remain risks. | Retain optional, keep bridge narrow, verify CLI/auth behavior locally. Sources: `https://github.com/anomalyco/opencode`, `https://opencode.ai/docs/` |
| Arena API / Agent Mode | No runtime/client integration found | This Agent Mode operated on repo in Arena; no basis to assume provider fallback or application runtime behavior. External API integration requires documented auth/quotas/errors and user opt-in | Do not add unless product asks; no automatic fallback claim. Verify `https://arena.ai/` documentation through permitted local access later |
| LiteLLM | Not a package/service in tree; optional provider endpoint and bridge contract only | Official repository describes both a Python SDK and self-hosted proxy/gateway with OpenAI-compatible provider access. This can aggregate providers but adds a second router, process, config, secret, health, alias, retry and prompt path; inappropriate as a required APK component. Current release/security cadence not audited. | Optional adapter only; no Android dependency. Sources: `https://github.com/BerriAI/litellm`, `https://docs.litellm.ai/docs/simple_proxy` |
| OpenTelemetry | Not a declared dependency; correlation middleware exists | Official Python repo identifies API/SDK packages separately and reports traces/metrics/logs stable; production exporters/instrumentations still carry memory, storage, cardinality and sensitive-attribute risk. Existing correlation is a lower-cost first step. | Adopt trace-context concepts; add only API/SDK when end-to-end need is evidenced; local redacted logs/correlation first. Sources: `https://github.com/open-telemetry/opentelemetry-python`, `https://opentelemetry.io/docs/` |
| Pydantic | Used through FastAPI schemas and compatibility shim | Official repo documents V2 as a rewrite with breaking changes and carries V1 compatibility; XGPT's `_pydantic_compat.py` exists for compatibility. Already central for validation/DTO; adding a second validator increases drift. | Retain, pin tested constraints/lock strategy; tighten raw bridge DTO. Sources: `https://github.com/pydantic/pydantic`, `https://docs.pydantic.dev/` |
| HTTPX | Required Core dependency; async provider client | Existing fit for async request/SSE; timeout/retry/connection pool explicit; ensure close/reuse and SSrf validated URL | Retain, no extra HTTP client. `https://www.python-httpx.org/` |
| FastAPI | Required, app and 115 API operations | Existing runtime; API contract/auth middlewares need explicit OpenAPI security and response schemas | Retain, no framework rewrite. `https://fastapi.tiangolo.com/` |
| SQLite + migrations | Built-in `sqlite3`, custom additive schema migration | Lowest footprint/local-first; WAL, FK, busy timeout used; backup/rollback and concurrency need coverage | Retain; make migrations numbered/transactional and test schema upgrade on copies. `https://sqlite.org/` |
| AndroidX | Not established in main Java capsule; companion has limited Android dependencies | Native lifecycle/permission APIs needed; AndroidX can improve lifecycle/FGS where supported but not replace backend | Use only for focused native UI/lifecycle if adopting Kotlin module; avoid migration solely for fashion. Verify `https://developer.android.com/jetpack/androidx` |
| Kotlin | Main app is Java; companion source Kotlin | Kotlin doesn't solve agent runtime or process issues; separate app risks duplicate capability ownership | No core rewrite; separate companion only if kept as a small signed adapter and approved. `https://kotlinlang.org/docs/` |
| Foreground services / process lifecycle | `XgptRuntimeService` exists, `specialUse`, boot receiver optional; source says FGS keeps child important | Required for long-running local runtime where OS permits; user-visible notification/battery/Android version limits; FGS is not uptime guarantee | Retain only as user-controlled bounded mode; test Android 16 + HyperOS and fallback on process death. `https://developer.android.com/develop/background-work/services/foreground-services` |
| Playwright | Frontend source tests use Vitest/RTL; script `xgpt_dom_check.mjs`; not Playwright declared in package | Browser E2E useful for navigation/RTL/real API; browser automation on APK doesn't test Android system integration | Add only a small desktop-web E2E smoke if Vitest misses routing regressions; don't bundle into APK. `https://playwright.dev/docs/intro` |
| pytest | `Core` dev dependency; broad test suite | Best existing backend test harness; temp DB/clients isolate side effects | Retain; split deterministic/slow/live suites, enforce ceilings. `https://docs.pytest.org/` |
| Android instrumentation | Main Android Gradle module has source build/manifest, no evidence here of working instrumentation test suite; companion config has test runner | Needed for WebView, FGS, app install/update/permissions and boot/lifecycle | Add focused instrumentation on a real supported SDK emulator/device before release; local framework/build tools currently not available in sandbox. `https://developer.android.com/training/testing/instrumented-tests` |
| Shizuku | Source adapters plus companion Shizuku API 13.1.6 | Optional privileged shell bridge needs explicit user-granted Shizuku service; high risk/device-variant, memory low when absent | Keep capability opt-in and blocked when not connected; never required for core. Official guidance should be checked at `https://github.com/RikkaApps/Shizuku` |
| Termux APIs | Source shell/API adapter + `RUN_COMMAND` permission in Android manifest | Useful optional bridge; user must install/approve compatible Termux apps; background starts and Android package distribution differ | Retain optional, capability probe only and require explicit consent. `https://github.com/termux/termux-api` |

### Maintenance / version evidence

The official GitHub repositories/pages fetched for this audit are publicly populated and expose CI/release or version signals for the main projects (OpenCode release workflow and npm package, FastAPI/HTTPX/Pydantic/pytest project CI and PyPI links, OpenTelemetry release/status documentation, AndroidX CI, Kotlin TeamCity/Maven, Playwright browser release badges, Termux app/API build workflows, Shizuku developer/API repo). This is evidence of maintained project infrastructure, **not** an independently calculated commit/release cadence or a guarantee of support for XGPT's Android/Python environment. SQLite explicitly describes its GitHub repo as an official source mirror while Fossil is the canonical timeline; treat its website as primary for official release/security guidance. Candidate maintenance/security advisory review should be repeated at implementation time.

The sandbox's temporary Python 3.11 venv resolved current unpinned-compatible packages from PyPI during `pip install -e '.[dev]'`: FastAPI 0.168.2, HTTPX 0.29.0, Pydantic 2.14.4, pytest 9.2.0, pytest-asyncio 1.5.0 and OTel API 1.46.2. These versions were not added to project lock/config and are not proof of Termux/embedded Python compatibility. FastAPI TestClient emitted a Starlette deprecation warning recommending `httpx2`; do not add it without dependency compatibility testing. The repo's broad lower-bound ranges and no Python lockfile mean repeat builds can resolve different dependencies; add a tested constraints lock for reproducible Android runtime builds rather than freezing on a single sandbox resolution.

## Android constraints and open decisions

- Source sets `minSdk=24`, `targetSdk=34`, `compileSdk=34` while user reports Android 16. Compatibility and current target API policy need real SDK documentation/build validation; don't conflate targetSdk=34 with Android 16 support proof.
- `android/build_apk.sh` requires local SDK artifacts, `aapt`, `dx`, `zipalign`, `apksigner`, stable keystore and an embedded runtime produced by `bundle_runtime.sh`; current sandbox lacks attached SDK/Termux assets and source tree has no tracked `runtime.zip`.
- CI `android-native.yml` is workflow_dispatch, calls Gradle to build proof artifact, and its own comment says runtime bundle/signing artifacts are excluded. A passing Gradle proof would not establish the product APK.
- APK target architecture, embedded CPython ABI, extracted native lib launch, cleartext restrictions, special-use foreground service eligibility, Android 16 resource pressure, update signature continuity, backup/restore, WebView keyboard/RTL all require device/emulator proof.

## Acceptance criteria for chosen architecture

1. Exactly one Core process/data root and one UI API base active; no silent split-brain between 41813/41814/41815.
2. Chat and workspace function with no Termux, Ubuntu/PRoot, Shizuku or LiteLLM installed.
3. Provider absence is a truthful optional degradation; local DB, conversation history, approvals and diagnostics remain usable offline.
4. All model-generated privileged actions go through ExecutionGateway and exact approvals; Android capability actions have an independent OS permission gate.
5. Runtime health requires expected process identity + authenticated/loopback readiness, not port-only checks.
6. Startup and foreground service satisfy Android 16/HyperOS rules on a real device, user can stop it, crash loops are bounded, no battery-optimization bypass.
7. External adapters are independently discoverable, disabled/blocked by default as relevant, and failing one cannot invalidate Core.
8. APK build input is reproducible and signed with owner-controlled key; `android/verify_apk.sh --require-runtime` passes; upgrade preserves data and signing identity.
