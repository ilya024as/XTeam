# XGPT — Security & Data-Flow Audit (Phase Zero)

Evidence-based. No secret values are reproduced — only variable **names** and
file paths. Uncertainties marked `[UNCERTAIN]`.

## 1. Trust boundaries (verified)

```
[Browser / Android WebView]  ── loopback only ──►  [FastAPI :41813]
   origin+CSRF+session                         │
                                               ▼
                                   SecurityHeaders / BrowserSecurity
                                               │
                                        require_session (I8)
                                               │
                                     ┌─────────┴──────────┐
                                     ▼                    ▼
                              ExecutionGateway        ModelRouter
                              (policy/approval)       (providers)
                                     │                    │
                                     ▼                    ▼
                          device/shell/workspace    external HTTPS providers
```

## 2. Authentication, CSRF, ownership (I8) — verified

- `security.py:374 require_session`: HttpOnly `xgpt_session` cookie (path
  `/api/v1`), SHA-256 token digest, expiry check, transparent renewal with
  absolute cap (`maybe_renew_session`, line 329).
- CSRF: readable `xgpt_csrf` cookie must equal `x-csrf-token` header and match
  stored `csrf_hash` on unsafe methods (lines 392-401).
- `BrowserSecurityMiddleware` (line 433): rejects non-loopback `Host` (421),
  unexpected `Origin` (403), requires Origin on unsafe methods; **no CORS
  enabled** (deny-by-default).
- `SecurityHeadersMiddleware` (line 487): CSP `default-src 'self'`,
  `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, `no-store` on
  `/api/*`.
- `RequestSizeLimitMiddleware` (558) + `InMemoryRateLimitMiddleware` (600).
- Pairing: one-time code, constant-time compare, file deleted on redeem;
  handoff token in URL **fragment** only (line 172).
- Trusted device (automatic re-entry): a login that already proved ownership
  (pairing or handoff) also receives HttpOnly `xgpt_trusted` (path `/api/v1`,
  30-day sliding TTL, absolute one-year cap, at most 8 devices). Only its
  SHA-256 hash is stored, in `trusted-devices.json` (0600, private state
  directory) — the raw token never touches disk. When the short-lived session
  is absent, unknown or expired, `trusted_device_upgrade` mints a fresh
  session under the same rules: CSRF double-submit is still required for
  writes (an upgrade refuses a write whose pair does not match), logout also
  revokes the credential it presented, an explicit revocation is never
  resurrected, and without the credential the pairing code is required
  exactly as before. Evidence: `Core/tests/test_trusted_device.py`.

## 3. Single mutation path (I1) — verified

`policy.py:212 ExecutionGateway`:
- `execute()` (model), `execute_user()` / `execute_user_async()` (owner,
  CSRF-checked route, `source: user_direct` audit).
- Permission gate **fail-closed** (lines 236-247): if `PermissionCenter.gate`
  raises, the operation is refused.
- `PolicyEngine.decide` (192): model actors only run `model_callable=True`;
  `RESTRICTED`→DENY; `MEDIUM/HIGH`→approval.
- `ApprovalManager` (44): single-use, `action_id`+`canonical_hash(params)` bound,
  TTL, `deny` is irreversible (127).

**No bypass found:** every privileged path (shell, device, file write, memory,
provider setup, mission lifecycle) registers an `ActionSpec` on this gateway
(registration points in `app.py:108-146`, `tools.py:815`, `user_actions.py`).

## 4. Secrets (I7/I11) — verified

- Pattern list: `security._SECRET_PATTERNS` (line 49) — bearer, api-key/token/
  secret/password, `sk-`, `gsk_`, GitHub PATs, Slack, Stripe, AWS, JWT, `AIza`,
  private keys.
- `contains_secret` (105) / `redact_secrets` (118) / `sanitize_for_model` (136).
  `redact_secrets` also scrubs env values whose names match
  `_SECRET_ENV_HINTS` (`KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL`).
- Credential store: `providers/credentials.py` — 0600 file in private data dir,
  `load_into_environ` at startup, never echoed; only ids/env-names audited.
- `.env` / `.env.example` contain **only `XGPT_*` configuration keys**
  (host/port/data-dir/providers-json/tuning flags) — no provider API keys.
  Provider keys live in env vars named by `api_key_env` / `XGPT_PROVIDERS_JSON`.
- **SSRF guard:** `config.validate_provider_url` (87) — absolute http(s) only,
  no userinfo/query/fragment, non-loopback must be HTTPS; dashboard setup
  accepts only **curated template ids**, never a user-supplied `base_url`.

## 5. Device / shell (I2/I5) — verified

- Model shell surface is typed: `termux.shell.exec` runs through
  `classify_command`, confined to the shell workspace, `RESTRICTED` denied,
  approval for anything that writes/reads-private/spawns/changes-state.
- `device.optimize` proposal-only; `registry.remediate` read-only re-probe.
- Android capsule: loopback-only WebView, foreign origin → system browser,
  `allowBackup=false`, `usesCleartextTraffic=false`, `network_security_config`,
  `MIXED_CONTENT_NEVER_ALLOW` (per manifest + `MainActivity`), no credentials
  stored.

## 6. Direct process execution — inventory

`subprocess`/`Popen`/`os.system` sites observed in: `Installer.py` (many),
`request.py`, `launcher.py` (update/repair/inventory), `providers/opencode_bridge.py`
(local `opencode` transport), `device/shell.py`, `device/shizuku.py`,
`device/termux.py`, `device/environment.py`, `core/self_engineering.py`,
`core/tools.py` (git/test/build). **All model-facing ones are gateway-gated.**
`Installer.py`/`launcher.py` run as the **owner**, not via gateway — acceptable
(owner-initiated) but `[UNCERTAIN]` whether every installer path is allowlisted.

## 7. Data-flow: chat → provider → back (verified)

1. `POST /api/v1/missions` (session+CSRF) → `MissionManager.create` (202).
2. `_process` → intent analysis → `_run_assistant_loop`.
3. Memory retrieval (`use_memory`) injected as **untrusted** reference (I6);
   `sanitize_for_model` before prompt.
4. `ModelRouter.run/_invoke` → adapter `stream_events` → `on_delta`.
5. Tool calls validated against typed registry → gateway (approval if MEDIUM+).
6. Events → `mission_events` table → SSE → frontend.
7. Audit rows via `add_audit`; secrets redacted everywhere.

**Leak points checked:** provider errors are normalized (`ProviderFailure` — no
raw bodies/headers/keys); memory `memory_retrieved` event carries no raw content;
diagnostics use `redact_secrets`.

## 8. Findings / gaps

| ID | Finding | Severity | Evidence |
|---|---|---|---|
| S1 | `Installer.py`/`launcher.py` execute subprocess as owner outside gateway — owner-initiated, but not typed/audited like gateway actions. | Medium | `Installer.py`, `launcher.py` |
| S2 | `opencode_bridge` puts the **prompt in a process argument** (visible in same-device `ps`). Documented, local-trusted only. | Low | `opencode_bridge.py:1-20` |
| S3 | Rate limiter is **in-memory per process** — resets on restart, not persisted. | Low | `security.py:600` |
| S4 | Companion app (`ai.xgpt.companion`) declares an `AccessibilityService` — high-privilege — but it is an **unbuilt foundation, not connected to Core, no APK built** (`XGPT-OS-0.3.0-RELEASE.md:27`); source-contract tests keep it minimal/loopback-only. | Low-Med | `android-companion/.../XgptAccessibilityService.kt`, `tests/test_android_contract.py` |
| S5 | No correlation IDs / idempotency keys at gateway → replay/dedup relies solely on approval single-use. | Low | `policy.py` (grep: none) |
| S6 | Frontend `App.tsx` is a 6,215-line god module — increases chance of a future auth check being skipped in a panel. | Medium | `App.tsx` |

## 9. Verdict

The **core security invariants (I1-I11) hold in source**: one mutation path,
typed actions, single-use approvals, model/proposal separation, session+CSRF,
secret redaction, SSRF-safe providers, loopback-only device access. No evidence
of a bypass. The main risks are **peripheral** (owner-run subprocess in
installer/launcher, the companion app's Accessibility privilege, and god-module
maintainability), not the gateway itself.

*Prepared: 2026-12-08 · revision `b6429c15`.*
