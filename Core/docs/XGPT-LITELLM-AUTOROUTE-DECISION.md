# LiteLLM ↔ OpenCode ↔ XGPT AutoRoute decision (2026-12-16)

## Question
Are LiteLLM models and auto-router fully alive and discovered? Can the user
pick LiteLLM in OpenCode’s model selector and let it auto-select models in
OpenCode and XGPT? Answer with real evidence only.

## Evidence gathered

| Layer | Evidence | Result |
|---|---|---|
| LiteLLM | `/health/liveliness`, `/v1/models` with master key | HTTP 200; **17 models** discovered |
| LiteLLM router | `config.yaml` fallbacks + `context_window_fallbacks` | `default → fallback-openai → fallback-gemini → fallback-deepseek`; context → `long-context/gemini-long` |
| LiteLLM real call | `/v1/chat/completions` `model=default` | upstream `429 no credits remaining`; all fallbacks also failed — honest error, not a proxy bug |
| OpenCode selector | `opencode models` | **17 `litellm-local/*` models** listed |
| OpenCode alias | `opencode.json` | `litellm-local/litellm` alias added; `model` and `small_model` set to it |
| OpenCode real selection | `opencode run -m litellm-local/litellm ping` | request reached LiteLLM and its fallback chain; upstream credit error surfaced |
| XGPT discovery | `Xgpt /models` after refresh | `local-gateway` configured, **17 routes**, 16 free, catalog check HTTP 200 / 17 models |
| XGPT auto-route | `/models` `autoroute` | policy `free_only_verified_first`, `ready_count=0` — no **verified fresh answer**, so no route is claimed ready |

Evidence files: `~/litellm-gateway/evidence/xgpt-autoroute-final.json`,
`.../xgpt-autoroute-after-check.json`, `.../provider-diagnosis.json`,
`.../gateway-providers-status-live.json`.

## Decision taken

1. **OpenCode**: set `model` and `small_model` to `litellm-local/litellm` and
   registered that alias (`modelID=default`). The user now picks one provider —
   LiteLLM — and LiteLLM’s router chooses the concrete deployment and fallback
   chain. The `@s-berdia/opencode-router` plugin entry is preserved.
2. **XGPT**: registered all 17 gateway models as `local-gateway` routes, so the
   auto-router can consider them. Its policy still requires a verified fresh
   answer; therefore it reports `ready_count=0` until an upstream provider can
   actually answer. **No fake “ready” state was set.**
3. **No bypass**: no quota, auth, or provider-term circumvention. No mock route
   was injected into production to manufacture a green result.

## Honest conclusion

- **Discovery and wiring: PASS** — 17 models visible in OpenCode and XGPT,
  LiteLLM health 200, fallbacks configured.
- **Automatic selection mechanics: PASS** — OpenCode default → LiteLLM alias →
  LiteLLM router default → fallback chain; XGPT catalog and auto-route consider
  all 17 local routes.
- **Real response through the chain: BLOCKED (provider-side)** — OpenAI has no
  credits; Groq 403; OpenRouter edge-policy 403; DeepSeek 401. Until the owner
  supplies a working authorized key/credit, no model can be honestly marked
  “ready/live”.

## Local Gateway Home (port 4000) professional upgrade

The served page at `http://127.0.0.1:4000/` now has a left rail with:
- a **live** free-model list fetched from `/gateway/ui/models` (17 names, refreshed every 60 s);
- a real ping button calling `/health/liveliness` and showing measured latency;
- a provider-token status table from `/gateway/ui/state` (configured/empty, real failure classification, never a key value);
- a secure token field (`POST /gateway/ui/credentials`) requiring the master key, validating the env-name allowlist, writing the proot `.env` with mode `0600`, and returning `restart_required` without echoing the value.

Observed: `/gateway/ui/state` returns 8 providers with configured/kind;
`POST` with a wrong master key → HTTP 401; with a correct key but invalid field
→ HTTP 400; `/gateway/ui/models` → 17 live models. No token value appears in
any response. This is the requested "enter token on port 4000" capability.

This is the professional answer: the plumbing is complete and selectable, but
an assistant cannot invent a successful upstream answer.

## 2026-12-16 — Live fix: real completions through LiteLLM + Groq free models

### Root causes found (real evidence)
1. `.env` `GROQ_API_KEY` was invalid (HTTP 401 "Invalid API Key"); the valid Groq key already existed in the XGPT provider credential store. Fixed `.env` (0600, backup kept).
2. `.env` `OPENROUTER_API_KEY` differed from the store key and returned 401 "User not found"; replaced with the authenticated store key (now HTTP 200 `/models`, chat returns 402 "Insufficient credits" — account has no credits; not a gateway bug).
3. Groq `llama-3.3-70b-versatile` no longer exists on this account (HTTP 404). Gateway now uses live Groq models `qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `allam-2-7b`.
4. OpenCode sent `max_tokens` above Groq's 16384 ceiling → HTTP 400. Fixed in two layers: `limit.output=8192` on OpenCode provider models and an `async_pre_call_hook` in the audit callback that clamps `max_tokens`/`max_completion_tokens` to 8192 server-side.
5. `default` routed to OpenAI (no credits). Default is now a live Groq deployment with fallbacks `fallback-groq → fallback-openai → fallback-gemini → fallback-deepseek`; `model_group_alias` added `litellm: default`, `free: groq-fast`, `auto-free: groq-fast`.

### Verification (all real, device-side)
- `GET /health/liveliness` HTTP 200, `/v1/models` count 24 (includes `litellm` alias).
- `GET /gateway/ui/live` → `live_free_count=4` (Groq: qwen/qwen3.8-27b, openai/gpt-oss-120b, openai/gpt-oss-20b, allam-2-7b, each with a real `OK` reply); provider states: openai no_credits, openrouter no_credits, unorouter invalid, deepseek/gemini/anthropic empty, ollama error. `secret_values_returned=false`.
- `POST /v1/chat/completions` proof 10/10 HTTP 200: default, litellm, free, groq-fast, groq-oss-120b, groq-oss-20b, groq-allam, fallback-groq, plus `default` with `max_tokens=64000` and `litellm` with `max_tokens=32000` (clamped). Evidence: `evidence/gateway-live-chat-proof.json`.
- `opencode run -m litellm-local/litellm "Say exactly: Hello from LiteLLM"` → RC=0, output `> build · litellm` / `Hello from LiteLLM`; audit log shows `default → groq/qwen/qwen3.8-27b` at 12:43:33 UTC. Evidence: `evidence/opencode-human-test.txt`, `opencode-litellm-audit.json`, `opencode-litellm-run-success.txt`.
- XGPT after restart + refresh: `POST /models/providers/local-gateway/check` valid HTTP 200, `model_count=24`; `GET /models` autoroute `ready_count=3` (`local-gateway::claude`, `::deepseek`, `::gemini` with `fresh_success=true` because gateway fallbacks reach live Groq); `/gateway/providers/status` local-gateway AVAILABLE, gateway ok. Evidence: `evidence/xgpt-live-after-fix.json`.
- Targeted `pytest tests/test_provider_discovery.py -q` → 10 passed.

### Still honest limitations
- OpenRouter account has no credits (402) and free daily quota exhausted earlier (429 free-models-per-day); OpenAI has no credits (429); UnoRouter key invalid (401); DeepSeek/Gemini/Anthropic keys are empty; Ollama not running. These are account/key states, not gateway defects and are shown as such on port 4000.

## 2026-12-16 (later) — Token entry: instant live validation without restart + provider account diagnosis

### Provider token diagnosis (real API checks)
- **OpenRouter**: token authenticates (`GET /api/v1/key` 200: `is_free_tier=true`, `usage=0`, `limit=null`; `GET /api/v1/credits` 200: `total_credits=0`, `total_usage=0.248659742`). Paid/auto chat → HTTP 402 "Insufficient credits. This account never purchased credits."; free models: `scaledown/*:free` → 400 "requires non-empty tools array"; other `:free` → 429 "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day." **Diagnosis: genuine OpenRouter account state (0 credits, free daily quota used), not a gateway bug.**
- **Unorouter**: public `/v1/models` → 200; public pricing catalog → 200 (70 free online chat OpenAI-compatible models); `/v1/models` with stored key → 401 `Invalid token`; chat with stored key → 401. **Diagnosis: stored UnoRouter key is invalid/revoked; a fresh token from the UnoRouter dashboard is required.**
- **Kilo**: 401 invalid token; **OpenCode Zen**: 402 empty balance. **OpenAI**: earlier 429 no credits; during later probes 403 `unsupported_country_region_territory` (edge geo policy). **Groq**: earlier 200 with 4 live models; during rapid hot-swap probing Cloudflare edge returned 403 `Forbidden` for direct API too (`env` key sha256 still equals valid store key). This is an upstream/edge block, not a config or key corruption.
- Added `unorouter-auto` and `kilo-auto` model groups to LiteLLM config (26 model groups total) so a future valid token is immediately usable; added same to XGPT `LOCAL_GATEWAY_MODELS` and OpenCode provider models.

### Instant auto-validation on token submission
- `POST /gateway/ui/credentials` now: validates master key + allowlist, writes `.env` (0600), sets `os.environ`, hot-applies the new key to every matching deployment via `router.apply(ChangeSet(upsert=...))` + `router.flush_cache()`, then immediately runs `live_report(fresh=True)` and returns the provider's live probe (state/label/latency/model/reply) plus `live_free_count`. No gateway restart required (`restart_required=false` when applied live).
- Home page JS after save automatically displays the applied result and re-renders the live sidebar from the fresh report; no manual refresh/restart. Probe candidates: Groq 4 models; UnoRouter 3 free models; OpenRouter 3 free models; each live state requires at least one real successful chat reply; models list shows every verified reply.
- Mechanism observed live: `POST /gateway/ui/credentials` returned HTTP 200, `applied_live=true`, `deployments_updated=10` (GROQ) / `4` (OPENAI), `apply_errors=[]`, PID `27718 → 27718` (no restart), original valid keys restored (`env` == store). Because external providers were edge-403 during that moment, the valid-vs-invalid response delta could not be end-to-end observed; earlier 12:43/12:44 evidence already proved real Groq replies.
- XGPT refresh after reload: local-gateway check valid HTTP 200, `model_count=26`; `/gateway/providers/status` returns per-provider live classifications. Evidence: `xgpt-live-after-hotfix.json`, `provider-account-diagnosis-20261216.json`, `hot-reload-mechanism-evidence.json`.

### Token field mix-up found (real check)
`UNOROUTER_API_KEY` in `.env` held a token starting `hk-` that is byte-identical to the Kilo token in XGPT's store — a Kilo token had been pasted in the UnoRouter field. Moved it to `KILO_API_KEY` and restored the UniRouter `sk-` token to `UNOROUTER_API_KEY`; both fields hot-applied and immediately probed (deployments_updated=1 each): Kilo → 401 `INVALID_TOKEN`; UniRouter → 401 `Invalid token`. Both tokens are genuinely invalid/expired, so the fix is for the owner to issue fresh tokens; the gateway now stores and validates them in the right provider slot automatically. Evidence: `token-field-diagnosis.json`.

## 2026-12-16 (final fix) — Precise per-token validation, live discovery and single-source status

### Root causes fixed
1. `gateway_ui_live.py` read only 300 KB of OpenRouter `/models` (>800 KB), so JSON parsing silently failed and OpenRouter fell back to one `openrouter/auto` chat call (402) and was mislabeled as a credit problem instead of using `/key` + `/credits` + free models. All list requests now use a 16 MB safe cap and decode the full body.
2. Probes never separated **authentication** from **chat quota**. OpenRouter now checks `GET /api/v1/key` and `/credits` first; Groq/OpenAI/DeepSeek/Gemini/Anthropic use authenticated `/models`; UnoRouter uses keyed `/v1/models` plus the public pricing catalog; Kilo's public `/models` is never treated as auth (chat 401 is). Each provider reports `state`, `token_valid`, per-model results, discovered/free counts, Persian summary/action and account credits.
3. `POST /gateway/ui/credentials` re-probed all providers on every save. It now hot-applies the exact submitted value, writes `.env` atomically (0600), probes **only** the target provider with `only=provider` + `env_override`, merges into the cached live report, logs a sanitized `credential_saved` event, and returns `applied_live`/`restart_required`/`probe` without echoing the value.
4. Kilo was labeled from a single hard-coded model; now uses the public catalog only for discovery and chat auth for `token_valid`. Hard-coded probes for Groq/OpenAI/UnoRouter replaced by dynamic discovery with bounded real chat candidates.
5. XGPT `/gateway/providers/status` showed every provider HTTP 200/ok because direct public `/models` calls were treated as authenticated success. It now maps gateway-backed providers (`GROQ`, `OPENROUTER`, `OPENAI`, `UNOROUTER`, `KILO`, `DEEPSEEK`, `GEMINI`, `ANTHROPIC`) to the gateway live report as the single source of truth (`source=gateway_live`), and `local-gateway` to real gateway health. `provider-diagnosis.json` is written only from the live report; `scripts/diagnose_providers.py` was replaced with a thin wrapper around `GET /gateway/ui/live?fresh=1`.
6. XGPT's credential store still held older OpenAI/OpenRouter tokens. Synced via XGPT's `POST /models/credentials` (no value echoed); store hashes now match gateway `.env` for OpenAI, OpenRouter, Groq, UnoRouter and Kilo.
7. Home page: button now says «ذخیره و تست زنده (بدون ری‌استارت)», shows account/token validity/discovered counts/live model counts, hides discovered catalog counts for invalid tokens (e.g. Kilo public catalog), and renders the immediate saved probe result.

### Controlled hot-swap proof (real, 2026-12-16)
Script: `evidence/hotswap_openrouter_test.py`; result: `evidence/hotswap-openrouter-20261216.json`.
- `POST /gateway/ui/credentials` with a syntactically invalid OpenRouter key → HTTP 200, `applied_live=true`, `restart_required=false`, `deployments_updated=1`, `apply_errors=[]`, `value_echoed=false`, probe `state=invalid`, `token_valid=false`, HTTP 401; gateway request to `openrouter-auto` audit shows OpenRouter 401 `AuthenticationError` then fallback. PID unchanged `22602`.
- Same endpoint with the real OpenRouter key → HTTP 200, `applied_live=true`, `restart_required=false`, `deployments_updated=1`, `value_echoed=false`, probe `state=live`, `token_valid=true`, HTTP 200, 441 discovered models, 13 free, real live replies; gateway request audit shows OpenRouter 402 `Insufficient credits...` (valid key, account credits 0) then fallback. PID still `22602`.
- Original key restored; no secret appears in evidence or logs. Sanitized `logs/live-probe.jsonl` logs probe/save events (state/http/counts only).

### Final observed provider state (evidence: `final-live-verification-20261216.json`, `xgpt-gateway-providers-status-live.json`)
| Provider | State | Token | HTTP | Discovered | Live models |
|---|---|---|---|---|---|
| Groq | live | valid | 200 | 11 | 4: `qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `allam-2-7b` |
| OpenRouter | live (free models) | valid; 0 credits | 200 | 441 (13 free) | up to 4 free models answering (e.g. `nvidia/nemotron-3.5-super-vl:free`, `liquid/lfm-3-1.7b:free`, `nvidia/nemotron-3.5-lightning:free`) |
| OpenAI | no_credits | valid | 429 | 94 | 0 (account has no credits) |
| UnoRouter | invalid | invalid | 401 | 0 | 0 (fresh dashboard token needed) |
| Kilo | invalid | invalid | 401 | 469 public catalog | 0 (fresh dashboard token needed) |
| DeepSeek / Gemini / Anthropic | empty | not set | — | 0 | 0 |
| Ollama | network_error | n/a | 0 | 0 | 0 (not running) |

### Gates
- `pytest tests/test_provider_discovery.py tests/test_gateway_providers_status.py -q` → 12 passed RC0.
- UI: `/` HTTP 200 with updated button/JS; `/gateway/ui/live` and `/state` HTTP 200; credentials without master 401; whitespace/unknown env 400; no secret in UI responses; gateway PID unchanged through hot-swap.
- Secret scan: 178 evidence/log/web/doc files scanned against all current gateway and XGPT secrets → 0 hits.
- `diagnose_providers.py` RC0, source `gateway_ui_live.live_report`.
- Honest limitations: OpenRouter account credits = 0 (free quota may rate-limit); OpenAI account has no credits; UnoRouter and Kilo stored tokens are genuinely invalid/expired; DeepSeek/Gemini/Anthropic keys empty; Ollama not running. No quota/auth bypass, no commit/push.


## 2026-12-16 (final closeout) — Two upgrade methods, XGPT quota-burn guard, honest live/stream results

### Upgrade method 1 — zero-restart credential hot-apply (PASS)
- `POST /gateway/ui/credentials` with the already configured UNOROUTER value: HTTP 200, `applied_live=true`, `deployments_updated=1`, `restart_required=false`, `value_echoed=false`, gateway PID unchanged (`7078`), `.env` mode 0600 and only target provider probed (`logs/live-probe.jsonl` shows unorouter probe + sanitized `credential_saved`, no other provider probe). No secret echoed.
- XGPT credential store synced via pairing session + `POST /api/v1/models/credentials` for `unorouter-auto`; store hash now matches gateway `.env` (`sha8 a34f33d3`).

### Upgrade method 2 — controlled routing/config upgrade + validated restart (PASS for deployment)
- `config.yaml` backed up (`config.yaml.bak-before-upgrade2-20261216`), validated, and deployed with controlled restart (`restart-gateway.sh`): new gateway PID, health 200, 26 models. Final config restored Groq primary (`groq/openai/gpt-oss-120b`) with ordered fail-fast fallbacks after the temporary Pollinations experiment (`config.yaml.bak-with-pollinations-20261216`) proved unreliable upstream (`Invalid model or alias`, timeouts) and was not kept as default (public anonymous provider also requires explicit consent; opt-in only).
- Final gateway state (`evidence/final-state-20261216.json`): gateway PID 32321, health 200, `/v1/models` 26, `.env` 0600, config sha256_16 `c0ef7e58fae3398e`; XGPT PID 19874 health 200; OpenCode default `litellm-local/litellm`, `small_model=litellm-local/litellm`, baseURL `http://127.0.0.1:4000/v1`, provider models 24 (all gateway groups present).

### XGPT quota-burn root cause and fix (PASS)
- Root cause: XGPT `ModelRouter.live_models()` directly probed gateway-managed providers (UnoRouter/OpenRouter/Groq/OpenAI/local gateway), duplicating LiteLLM gateway probes and consuming UnoRouter free per-minute quota.
- Fix: `xgpt_os/providers/router.py` skips `local-gateway` and all `_GATEWAY_MANAGED_ENV_NAMES` providers whenever local gateway is configured, in eligible probe selection, cooling-down, paid count, and provider/model lists, and reports `excluded.gateway_managed`.
- Regression test `test_live_models_skips_gateway_managed_providers` added in `tests/test_model_command.py`.
- Runtime proof (`evidence/xgpt-no-gateway-reprobe-20261216.json`): calling XGPT `/api/v1/gateway/providers/status`, `/api/v1/models` and status again produced **0** new bytes / **0** new probe events in gateway `live-probe.jsonl` (gateway-managed probe events = 0). `single_source=gateway_live`; UnoRouter `kind=quota state=rate_limited token_valid=true`; OpenAI/Groq/OpenRouter `edge_policy` 403; Kilo `auth` invalid 401; local gateway ok 26 routes.
- Targeted tests: `pytest tests/test_model_command.py tests/test_gateway_providers_status.py tests/test_provider_discovery.py tests/test_health_tick_writes_snapshot.py tests/test_diagnostics_live_evidence.py -q` → 35 passed RC0; `py_compile` PASS.

### Real chat + SSE streaming status (honest, not faked)
- Final test evidence `evidence/chat-stream-final-20261216.json` after restore: non-stream `litellm`/`default`/`groq-fast` → HTTP 403 Groq edge `Forbidden`; `gpt-4o-mini`/`smart` → HTTP 403 OpenAI `Country, region, or territory not supported`; `openrouter-auto` → HTTP 403 security policy; `unorouter-auto` → HTTP 429 temporary per-minute limit. SSE streaming `litellm`/`gpt-4o-mini` → same 403 at request start (no chunks). **BLOCKED by current network egress geo-policy and UnoRouter rate limit — not a gateway streaming defect demonstrated.** Do not label PASS.
- UnoRouter 429 messages explicitly say valid key, "Nothing is used up, retry in 60s" (per-minute free limit; token_valid=true); OpenAI network check separately returns `unsupported_country_region_territory` from egress IP `5.121.17.246`.
- Earlier in session, when Groq/OpenRouter were reachable, gateway live report showed live replies and chat 200 (historical evidence preserved); current state is BLOCKED.

### Gates and safety
- `diagnose_providers.py` RC0 after final restart (`evidence/diagnose-final-20261216.log`, `provider-diagnosis.json`, generated_at 2026-12-16T16:00:40Z, source `gateway_ui_live.live_report`).
- Secret scan: 658 files scanned across evidence/docs/web/gateway config/logs against 9 secret values → **0 hits** (`evidence/secret-scan-final-20261216.json`); no secret values printed.
- No commit/push; no DB migration; no Docker; no quota/auth/terms/consent bypass.
