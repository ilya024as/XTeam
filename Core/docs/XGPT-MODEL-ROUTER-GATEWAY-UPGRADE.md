# XGPT «مدلها و اتصال» — Upgrade Cycle + 30 Ideas (2026-12-16)

Evidence-first, no fabricated PASS. Runtime chat evidence:
`~/litellm-gateway/evidence/xgpt-runtime-capability-chat.json`.

## 1. What the runtime said when asked about itself

Authenticated chat with the running XGPT runtime via `POST /api/v1/assistant/plan`
(plan-only, never executed) and `GET /api/v1/assistant/capability-model`:

- Intent: `assistant.introduce` — «معرفی خود و قابلیتهای زندهٔ XGPT»، confidence 0.98، fa.
- Steps: `introspect` (read live capability/memory/environment evidence) → `present` (human Persian introduction with real state). `executed=false`, risk LOW, no approval required.
- Capabilities: **21** total — **14 AVAILABLE** (Termux runtime, storage, battery/network/audio/clipboard/feedback/telephony/location/camera/sensors/notifications/torch) and **7 DEGRADED** (all Shizuku bridge capabilities).
- This is why the assistant must say “14 قابلیت زنده و 7 قابلیت Shizuku نیاز به Start دارند” instead of claiming all 21 work.

## 2. Diagnosis of the Models/Connections tab before the upgrade

| Finding | Evidence | Impact |
|---|---|---|
| Live probe fetched once on mount, no periodic refresh | `App.tsx` old effect only `api.liveModels(false,false)` | Stale “زنده” state |
| Provider status had no latency/cause matrix | only `ProviderSetup`/`ModelCredentials` cards | Auth 403 and edge-policy 403 looked identical |
| Catalog ordering ignored live evidence | score used only verified flag, usage, state | Dead routes ranked above live ones |
| No visible decision cycle | hero text only | Owner could not see how Router chooses/falls back |
| 109 routes, 24 shown, no live badge | `visibleRoutes=24`, no live marker | Slow phone UI, unclear which model is actually alive |

## 3. Upgrade cycle executed

1. **Observe** — authenticated before audit: `/dashboard/health` WARN 89, `/selfcheck` DEGRADED 70, gateway ok/17 models; runtime capability chat.
2. **Diagnose** — separate edge_policy/auth/quota/network; identify stale ordering and missing provider matrix.
3. **Implement** — provider health matrix, live-aware ordering, live badge, 5-step Router cycle panel, 60s refresh, forced ping refreshes both reports.
4. **Verify** — typecheck RC0, lint RC0, full `npm test` 216/216 RC0, build RC0 (stamp `9d15134ffa5e73a6`).
5. **Evidence** — served bundle checked for `gateway-health-matrix`, `gateway-cycle-steps`, `model-badge-live`, `gateway/providers/status`.
6. **Record** — this document + verification log; owner-only items stay NEEDS_APPROVAL.

## 4. Thirty ideas for this section (prioritised)

| # | Idea | Impact | Status |
|---|---|---|---|
| 1 | Provider health matrix with real latency + Persian cause | HIGH | IMPLEMENTED |
| 2 | Live-aware catalog ordering (responsive > verified) | HIGH | IMPLEMENTED |
| 3 | «پاسخ زنده» badge per model card | HIGH | IMPLEMENTED |
| 4 | 5-step Router decision cycle with live counts | HIGH | IMPLEMENTED |
| 5 | 60 s refresh aligned with guardian tick | HIGH | IMPLEMENTED |
| 6 | Forced ping updates both live report and provider matrix | MEDIUM | IMPLEMENTED |
| 7 | Same-origin gateway status endpoint (no browser :4000 fetch) | HIGH | IMPLEMENTED (earlier) |
| 8 | Edge-policy vs auth vs quota classification | HIGH | IMPLEMENTED (earlier) |
| 9 | Home gateway card mirroring provider matrix | MEDIUM | IMPLEMENTED (earlier) |
| 10 | Animated radar ping effect with reduced-motion support | MEDIUM | IMPLEMENTED (earlier) |
| 11 | Persist model snapshot in health tick | HIGH | IMPLEMENTED (earlier) |
| 12 | Diagnostics prefer fresh live evidence over stale state | HIGH | IMPLEMENTED (earlier) |
| 13 | Loopback provider allowed as free (local-gateway) | HIGH | IMPLEMENTED (earlier) |
| 14 | OpenCode `litellm-local` provider with 17 models | HIGH | IMPLEMENTED (earlier) |
| 15 | Runtime-first `diagnose_providers.py` script | MEDIUM | IMPLEMENTED (earlier) |
| 16 | Bar chart of successes/failures per provider | MEDIUM | PLANNED |
| 17 | Latency sparkline from stored probes over time | MEDIUM | PLANNED |
| 18 | "Try now" button calling verifyRoute with bounded quota | HIGH | PLANNED |
| 19 | Side-by-side A/B fallback chain preview | MEDIUM | PLANNED |
| 20 | Context-window filter with token-size estimator | MEDIUM | PLANNED |
| 21 | Cost guard warning before selecting paid route | HIGH | PLANNED |
| 22 | Secret-presence check without revealing key | HIGH | PLANNED |
| 23 | Cooldown countdown per provider in matrix | MEDIUM | PLANNED |
| 24 | One-click safe repair plan (read-only preview first) | MEDIUM | PLANNED |
| 25 | Router audit trail viewer (selected model/reason/latency) | HIGH | PLANNED |
| 26 | Provider comparison table (latency × reliability × cost) | MEDIUM | PLANNED |
| 27 | Search by capability (tools/JSON/vision/reasoning) | LOW | PARTIAL (filters exist) |
| 28 | Persist per-owner “favourite route” preference | LOW | PLANNED |
| 29 | Export redacted router report as JSON | MEDIUM | PLANNED |
| 30 | Guided owner wizard for adding a valid key | LOW | NEEDS_APPROVAL |

No idea bypasses quotas, auth or provider terms; none will be marked implemented
without a real command/output in the verification log.

## 5. Security invariants

- Master key and pairing code never rendered in UI/endpoint/logs.
- All new data comes from same-origin XGPT endpoints; the browser never calls `:4000` directly.
- No approval/CSRF boundary weakened; no device mutation performed.
