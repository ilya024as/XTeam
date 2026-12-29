# XGPT UX Reconstruction — Persian-first RTL mobile

**Source review only:** `Core/frontend/src` was inspected; no installed Android APK, browser preview, screenshot or physical display was accessed. This is a product reconstruction plan based on React source, API wiring and tests, not a visual usability verdict.

## Current product structure observed

`App.tsx` defines 14 view IDs (`overview`, `assistant`, `missions`, `gateway`, `capabilities`, `brain`, `engineering`, `terminal`, `environment`, `studio`, `tools`, `system`, `project`, `settings`) and four desktop navigation groups. The same source separately defines `PRIMARY_VIEW_IDS` as `assistant`, `overview`, `terminal`; desktop/mobile shell/drawer and command palette expose secondary areas. Thus source already intends three mobile primary destinations and contextual advanced features, despite a large number of available views. Do not rewrite navigation blindly or delete functionality.

`WorkspacePanel.tsx` is a workspace overview that combines files/path, quick links and live model/gateway status; `App.tsx` loads it as a primary overview. This is a potentially useful hub but duplicates model/status info shown in `gateway`, `system`, `overview` and provider-specific panels. The current Vitest test mock omits `api.gatewayProviders` though the component calls it, causing an unhandled failure after the visible assertion passes (confirmed in sandbox). This is test isolation debt, not evidence the actual API wrapper is missing.

Existing source includes typed API helpers, Persian error mapping, connection status, retry/load states in many panels, accessible labels, responsive/RTL tests, keyboard viewport logic, focusable sheets, 44px target rules and three-destination nav tests. Do not claim these make the whole installed APK visually verified.

## UX issues supported by source-level evidence

1. **Surface area / cognitive burden (confirmed structurally):** 14 view IDs, many diagnostic/system/model panels and multi-feature workspace shortcuts. Mobile limits primary destinations but secondary drawer and command palette still expose depth; simplify the first-run surface and group advanced sections.
2. **Repeated status payload (confirmed structurally):** model status is fetched/displayed in WorkspacePanel and separate model/gateway and system views; live provider UI also exists in `LiveModelsList`, `FreeTierBar`, `SystemPanel`. Establish one capability status object and avoid multiple incompatible badges.
3. **Status semantics risk (source-level):** UI has generic state helpers and provider displays. The backend distinguishes configured/recent probe/real inference and stale freshness. Ensure labels say “configured”, “catalog found”, “tested reply” and “last checked”, not one generic “online”.
4. **Incomplete test mocks (confirmed):** WorkspacePanel test's mocked `api` does not include called `gatewayProviders()`. Add a stable mock and assertions for partial/all failures; unhandled promise errors should fail CI as errors, not be missed after assertions.
5. **Desktop and mobile complexity:** both full `NAV_ITEMS` and groups remain in App.tsx; a 3-item primary shell alone does not prove no hidden duplication or navigation inconsistency. Consolidate access through one typed nav registry and test each contextual shortcut.
6. **Engineering detail may leak into user language:** provider diagnostics, raw IDs and paths are needed for maintainers but should be nested. Existing tests cover selected error/secret masking; audit all panels for raw provider errors, IDs and absolute private paths.

Not established from source alone: actual keyboard overlap on target HyperOS WebView, dynamic island/status bars, font legibility, tap ergonomics, focus/rotor behavior, contrast, animation jank, screen-reader order, broken installed routes, fake progress, all error/loading/empty states, or color/visual hierarchy. Requires real device/manual review.

## Proposed information architecture

### Primary bottom navigation — exactly three destinations

1. **گفتگو (Chat):** recent conversation, message composer, attachment/voice actions only if supported, concise model selector and capability note, clear connection state.
2. **فضای کار (Workspace):** project/workspace summary, one live status line, pending approvals, active incidents/repair plans, model/runtime shortcuts, project DNA and contextual diagnostics.
3. **ترمینال (Terminal):** real interactive PTY (existing `PtyTerminal` / `TerminalPanel`), workspace cwd indicator, interrupt/exit/reconnect status, execution policy and approval details.

Use the existing `assistant`, `overview`/`WorkspacePanel`, `terminal` views as starting points; do not create an alternative set of panels. Make a secondary Workspace directory/“همه ابزارها” drawer for: Runtime, Models, Diagnostics, Incidents, Project DNA, Approvals/Permissions, Memory/Knowledge, Environment adapters, Build/QA and Settings. Deep features should be linked from the relevant incident/capability/action rather than repeated as top-level tabs.

### Chat user journey

- Start with current conversation, one composer, clear ready/degraded/not-configured state.
- Sending Persian content shows a real operation state sourced from mission events; do not fake a countdown or infer provider progress. Model fallback changes should show “route changed” with a short reason and actual responding model when known.
- Streaming label appears only when token deltas actually arrive. Buffered LiteLLM local-bridge reply uses “در حال دریافت پاسخ” until complete, not streaming animation.
- Tool action appears as an approval card with action, target/scope, risk, why, duration and exact one-time approve/deny. After action show actual result and new evidence.
- Error views use three layers: (1) concise Persian symptom, (2) actionable next step and retry condition, (3) expandable redacted engineering evidence (code, provider/model, time, request/trace ref, status, fallback history). Raw stack traces/secrets stay inaccessible to normal UI.

### Workspace summary

Top-to-bottom order:

1. Project and canonical runtime identity (version, connection and last verified time).
2. One health summary row (API, runtime, model route; not one badge per duplicate subsystem).
3. Pending user approvals and owner actions.
4. Active incidents with severity and known-vs-hypothesis tags.
5. Provider/model cards with explicit `CONFIGURED / AVAILABLE / VERIFIED / DEGRADED / FAILED / BLOCKED / UNKNOWN / NOT_TESTED`, exact “last tested” timestamp, selected model and one action.
6. Workspace files / location shown only as user-facing name by default; details/path expandable.
7. Project DNA and diagnostics as evidence-rich advanced cards, not another navigation wall.

### Terminal safety and interaction

The terminal remains a real PTY, not a command form. Show shell, working folder, session status, running command only when policy allows, output cap/truncation, exit code and reconnect cursor. Keep direct interactive terminal distinct from assistant-initiated `termux.shell.exec` actions. Explain any approval before executing a command; hide sensitive environment values and raw session identifiers. Screen keyboard: composer/terminal input stays visible with `visualViewport`, focus restoration, safe-area insets and no forced auto-scroll that loses context.

## State design

- **Loading:** skeleton only for the specific data being fetched; keep other actions usable; show operation start time when long-running.
- **Empty:** say no conversation/provider/incident exists, then one setup action. “No data yet” is not “healthy”.
- **Stale:** retain last-known value but visually label timestamp and “نیازمند بررسی”; no green freshness illusion.
- **Partial/degraded:** say what works and what is blocked. E.g. “API local is connected; no verified provider response yet.”
- **Failed:** Persian symptom and repair instructions; preserve the same request ID across retry and support details.
- **Offline:** distinguish no local API, local API but no Internet, provider refused, and provider rate-limited.
- **Approval pending:** persistent, context-specific affordance; do not claim the agent is progressing while waiting.
- **Success:** show actual action/model result and evidence time, not generic “done”.

## RTL/accessibility and responsive behavior

Retain `dir="rtl"` for Persian layout and `dir="ltr"` for code, URLs, paths, IDs, model names, terminal output. Use `dir="auto"` for authored text. Keep numbers/model IDs stable in mixed BiDi strings; use isolated LTR chips. Test right/left icons and action order semantically, not via visual assumptions. Ensure target sizes ≥44px, keyboard-safe viewport, visible focus, label/description for icon controls, reduced motion, screen-reader status announcements and correct error-summary focus. Preserve 320px floor only if supported target minimum; test actual Android font scale/Display size.

## Data and UI/API truth rules

- The UI must consume actual API facts through `api.ts`, never hand-construct “online” or success states.
- One central capability/status view-model transforms backend evidence into Persian labels; panels should not independently reinterpret `DEGRADED`, `AUTH_FAILED` or `UNVERIFIED`.
- Keep API request IDs/trace IDs in details, not primary prose. Never reveal cookies, API keys, credential paths, config contents, provider response bodies or raw Python tracebacks.
- A list of registered tools is not proof that execution is available; show required permission and policy status.
- A “Repair” CTA opens a preview showing plan, exact preconditions, permission, snapshot/rollback and test—not immediate mutation.
- Provider selection should distinguish selected, tested/responding and actual model; fallback disclosure is visible in the answer trace.

## Implementation sequence and acceptance

1. Fix WorkspacePanel test mock and add `gatewayProviders` response/error tests; ensure Vitest returns clean exit 0.
2. Build one nav map; snapshot all 14 contextual routes but only 3 primary actions; no route removed.
3. Create shared `CapabilityStatusCard`/state formatter that uses evidence timestamps and explicit status vocabulary. Replace duplicate badge semantics in WorkspacePanel/model/system panels.
4. Make Workspace a truly concise hub, move diagnostics/QA/Environment/Studio/Brain deep links to contextual “More”. Do not remove APIs or features.
5. Add Persian three-layer error component and tests for auth, missing provider, policy/region, rate-limit, no-model, API offline and permission block.
6. Add loading/empty/stale/offline/approval test for each critical flow, API test to assert endpoint handlers return real state.
7. Run browser E2E only after component tests; then real APK installation tests and a manual device UX matrix (RTL, keyboard, scroll, screen reader, small/large font, dark/light, interruption/resume).

**Acceptance:** exactly 3 primary navigation destinations; each workspace module has one canonical API state; no duplicated contradictory health badges; test failures surface as failure; all actionable errors provide Persian recovery plus details; fake progress none; terminal remains interactive and permission-gated; no secrets/path details in normal UI; target Android 16 / HyperOS manual review captured with device/OS/app revision.
