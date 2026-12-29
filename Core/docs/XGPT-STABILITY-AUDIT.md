# XGPT OS — Stability & Intelligence Audit (2026-12-16)

Method: runtime-first evidence, no fabricated PASS. Before/after JSON snapshots
are stored at `~/litellm-gateway/evidence/xgpt-live-audit-before.json` and
`.../xgpt-live-audit-after.json`. OpenCode config, project docs and databases
were not deleted or reset; no commit/push was performed.

## 1. Weakness register (one place)

| ID | Symptom (observed) | Real root cause | Severity | Decision | Fix / next step | Status |
|---|---|---|---|---|---|---|
| W1 | Dashboard/selfcheck: «0 مسیر مدل در دسترس» and `check:providers` warning while `/gateway/providers/status` showed `local-gateway` HTTP 200 and 4 responsive models | `SystemDiagnostics._providers()` used only stale `aggregate_state()/list_models()`; a fresh `live_models` report existed in the router cache but was ignored | HIGH | Fix now | `ModelRouter.live_report_snapshot()` + diagnostics prefer real `models[].responsive` / `providers[].ok` evidence over stale state | VERIFIED: dashboard `providers` WARN → PASS; `0 مسیر مدل` → `6 ارائهدهنده زنده`; dashboard score 89 → 93; selfcheck score 70 → 80; `check:providers` diagnosis removed; targeted RC0 |
| W2 | Health-tick `models` field disappeared when a plain dashboard GET called `health_tick()` | Read-only tick overwrote the guardian snapshot; probe ran after the write | HIGH | Fixed earlier this session | Probe before tick + carry forward a <600 s cached model snapshot; regression tests | VERIFIED (live tick contains `models`) |
| W3 | OpenRouter models/chat return `403 Access denied by security policy` even **unauthenticated** | Edge/network policy block, not an API key problem | MEDIUM | Do not bypass | Honest `edge_policy` classification; owner may use a different network/approved account | DOCUMENTED / owner network |
| W4 | Groq `403 Forbidden`, OpenAI `429 no credits`, DeepSeek `401` | Account credential/permission/quota state | MEDIUM | Do not bypass | Owner adds valid key or credits; gateway fallback already bounded | DOCUMENTED / owner action |
| W5 | 7 Shizuku capabilities `DISCONNECTED` (`capabilities.recheck`) | Shizuku server not running on device | MEDIUM | No device mutation without approval | Owner opens Shizuku → Start → «بررسی دوباره» | NEEDS_APPROVAL |
| W6 | Full backend suite was cancelled by a tool-server restart, then stopped by owner at 18% | Device time, not a product regression | LOW | Stop + record honestly | Targeted suites cover every changed backend file (RC0); full suite UNVERIFIED | UNVERIFIED (owner choice) |
| W7 | Stale APK / native app / Mission 20 findings F1/F2 remain open from prior audits | Needs owner build/install/approval decisions | LOW | Out of scope of this pass | Track in registry; no silent claim | DEFERRED |

## 2. Step-by-step upgrade plan executed

1. Before snapshot: authenticated live audit of `/health`, `/dashboard/health`, `/selfcheck`, `/runtime/supervisor`, `/environment`, `/gateway/providers/status`.
2. Root-cause separation: network/edge vs auth vs quota vs stale-state bug (no key ever read into a report).
3. Smallest safe code change for W1: read-only snapshot accessor + diagnostics evidence override; regression tests for both fresh-evidence and no-evidence cases.
4. Restart supervised XGPT runtime; repeat the same authenticated audit as the after snapshot.
5. Re-run targeted backend/frontend gates, `pyflakes`, `git diff --check`; record real RC.
6. Update this table with after evidence; leave owner-only items honestly open.

## 3. Security invariants kept

- No API key, pairing code or token value appears in this document, logs, the endpoint response or the frontend bundle.
- No approval/auth/CSRF boundary was weakened; no Shizuku/ADB mutation performed.
- No destructive Git operation; no database migration; no fake PASS.
