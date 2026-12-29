# XGPT Dashboard Interaction Matrix

Static interaction audit for the Next-Gen directive (N.2). It records what
each primary view reads, which controls exist, and what those controls do.
It is deliberately a **source-level** audit: no browser automation is installed
on this device, so it does not claim a runtime click-through.

- Revision: `23dc84e54d0f100a7498b4e517246894ca124ae8` (working tree, uncommitted)
- Date: 2026-12-06
- Sources scanned: `Core/frontend/src/*.tsx`, `*.ts`, `Core/xgpt_os/api/routes.py`
- Counts at scan time: 14 views, 178 `<button>` elements, 94 `api.*` methods,
  96 route decorators (88 distinct paths)

## 1. View matrix

| View (`NAV_ITEMS` id) | Component | Reads | Primary controls → real effect | Failure surfacing |
|---|---|---|---|---|
| `overview` | `OverviewPanel` | `health`, `missions`, `environment`, `models` | navigate to a view; refresh-all in the command palette | panel-level error state; no fake success |
| `assistant` | `AssistantView` + `App` state | mission stream (`EventSource`), messages, approvals | send, voice, stop/cancel, retry, approve/deny, recheck providers | notice banner; stream retries with backoff |
| `missions` | `MissionsView` | `missions`, selected mission + events | select, cancel, delete (confirm), approve, resume/retry, open gateway | action notice; buttons disable while busy |
| `capabilities` | `CapabilitiesView` | capabilities, assistant inspection, permissions, registered actions | check, check-all, remediate, run registered action, grant/deny/revoke, onboarding | per-row status + notice; no optimistic "available" |
| `project` | `ProjectView` | `system`, project snapshot from `App` | navigate to environment/settings | inherited system state |
| `gateway` | `GatewayView` | providers, catalog, usage, free tier, diagnostics | refresh catalog, verify route, provider setup/credential, auto-route toggle | per-route verification result; provider notices |
| `brain` | `BrainPanel` | `brain`, `brainGraph`, `brainSearch` | search, save memory, refresh graph | local error state; empty vs. failed search distinguished |
| `engineering` | `EngineeringIntelligencePanel` | `engineering` | refresh, query the engineering assistant | request error shown; no invented answer |
| `terminal` | `TerminalPanel` | terminal audit/profiles, shell workspace/history, PTY sessions | interactive PTY (default): new session, input, resize, Ctrl+C, clear; gated one-shot: run, approve, history | PTY status dot + exit code + reconnect notice; gated mode shows load/run errors |
| `environment` | `EnvironmentPanel` | `environment` | install/repair actions via the execution gateway + approval | live log and exit code; disabled state explained |
| `studio` | `StudioPanel` (lazy) | studio APIs via its own module | generate/apply design actions | loading fallback; action results shown |
| `tools` | `ToolsPanel` | `tools` | run tool, approve, copy result | error banner; copy failure is visible |
| `system` | `SystemPanel` | `health`, `audit`, `diagnostics`, `selfcheck`, dashboard health | refresh, selfcheck, heal, repair allowlisted diagnostics | per-check state; heal result is verified server-side |
| `settings` | `SettingsView` | providers, system, auth expiry | verify provider, logout, notices | notice callback; no silent credential write |

The mobile bottom bar exposes `overview`, `assistant`, `missions`,
`environment`; the fifth control opens the more-drawer. Every other view stays
reachable from the drawer, so consolidation in N.6 can reduce primary tabs
without removing capability.

## 2. Bare `catch {` classification

28 occurrences were found. They fall into three groups.

### A. Intentional fallback (safe, documented)

| Location | Why it is safe |
|---|---|
| `App.tsx:745` | JSON parse of a tool result falls back to raw text |
| `App.tsx:880` | clipboard permission denied; no state to report |
| `App.tsx:3987` | conversation refresh after an action; 401 is handled by `api.ts` |
| `App.tsx:4015` | event-history replay failure keeps the live stream |
| `App.tsx:4702` | malformed SSE payload is skipped |
| `App.tsx:5161` | post-approval capability refresh; next check persists |
| `App.tsx:5428` | logout clears the local view even if the API is down |
| `App.tsx:5504` | microphone start failure sets an explicit notice |
| `PtyTerminal.tsx:105` | stream failure retries, then shows a reconnect notice |
| `PtyTerminal.tsx:126` | session close is best-effort; the server reaps idle sessions |
| `PtyTerminal.tsx:208` | input write failure is surfaced via `setNotice` |
| `PtyTerminal.tsx:230` | resize is advisory; a lost resize is retried by the next one |
| `TerminalPanel.tsx:43`, `ToolsPanel.tsx:156` | clipboard failure resets the copied flag |
| `EnvironmentPanel.tsx:38` | optional setup JSON parse returns `null` |
| `api.ts:1119` | network failure becomes a typed `ApiError` |
| `api.ts:1134` | malformed error body is never surfaced raw |
| `api.ts:1458` | malformed SSE frame is skipped |
| `capsule.ts:46` | native bridge absence returns `false` |
| `components/Tabs.tsx:21,30` | `localStorage` is optional |
| `diagnostics.ts:63,71` | capability probes default to supported |
| `toolSchema.ts:68` | invalid JSON becomes a user-facing validation error |
| `ProviderSetup.tsx:95` | automatic provider check; the manual test button remains |

### B. Background sync (no user action to fail)

- `App.tsx:4029` — `syncMission()` returns `null` when the refresh fails;
  callers are post-approval background syncs and the live event stream remains
  the source of truth. Classified as acceptable, not a success claim.

### C. User-facing silent failures (fixed in this pass)

- `ShellTerminal.tsx:38,46` previously turned a failed workspace/history read
  into `null`/`[]`, which looked like "no workspace" and "no history". They now
  keep the real error in `loadError`, render it, and offer a retry button.
  Regression coverage: `ShellTerminal` is exercised through
  `TerminalPanel.test.tsx` (gated mode still loads workspace/history).

## 3. API methods without a UI consumer

Eight methods on the typed client are currently unused by any view:

`runtime`, `gateway`, `assistantPlan`, `shellSessions`, `messages`,
`analyzeIntent`, `engineeringAnswer`, `opencode`.

`shellSessions` is the list endpoint; `PtyTerminal` creates/closes/streams
directly and does not need the list yet. The others are either superseded by a
richer endpoint (`gateway` vs. `models`), exposed only to the engineering
assistant, or intentionally external (`opencode`). This is recorded, not
silently deleted: removal needs a call-site review.

## 4. Open items

- Runtime click-through is **not** claimed: no Playwright/Puppeteer/Cypress is
  installed, and installing a browser stack is a separate, reviewable change.
- `N.2.2` therefore remains `IMPLEMENTING`; this document is the static half of
  its evidence.
- A future pass should assert that every `<button>` has either an `onClick`, a
  `type="submit"` inside a form, or is disabled by design.
