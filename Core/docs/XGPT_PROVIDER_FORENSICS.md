# XGPT Provider Forensics and Routing Decision

**Snapshot:** 2026-12-17 · HEAD `347e9a97321297ca08a14fc6955b1171490e03d2`.

## Verdict

Keep **one authoritative XGPT `ModelRouter`**, reached through `UnifiedGateway`. Use provider adapters beneath it (OpenAI-compatible HTTPX, OpenCode CLI, and existing specialized integrations). Treat LiteLLM as an optional explicitly configured upstream provider layer/gateway, never a second XGPT model-selection authority. This matches existing repo direction and preserves XGPT policy/approval, evidence, persistence, diagnostics and Persian status.

Do not promise fallback between providers based on Arena API/Agent Mode. XGPT does its own candidate selection and fallback; Arena Agent Mode is not called by runtime code and no Arena fallback behavior was verified for this mission. Any future Arena integration must be a distinct adapter with its own verified response contract.

## Providers present in source

Known discovery registry is `Core/xgpt_os/providers/discovery.py`; `config.py` applies precedence and provider validation. The list below means source support, not current availability or successful authentication.

| ID | Source endpoint / scheme | Enablement | Model seed / notes | Current proof in sandbox |
|---|---|---|---|---|
| `local-gateway` | loopback `http://127.0.0.1:4000/v1`; `LITELLM_MASTER_KEY` | Key present; subject to explicit `XGPT_PROVIDERS_JSON` override | `default`, static alias seeds; external gateway not in repo | Config source only; service not probed |
| `kilo-gateway` | Kilo AI Gateway HTTPS | Explicit opt-in `XGPT_ENABLE_KILO_FREE=1` or key | `kilo-auto/free`; live catalog discovery | No live call |
| `pollinations` | `https://text.pollinations.ai` | explicit enable env / curated provider | `openai-fast`; anonymous/public data-egress consent matters | No live call |
| `groq-auto` | `https://api.groq.com/openai/v1` | API key | Seed `qwen/qwen3.8-27b` (model availability can drift) | No live call |
| `openrouter-auto` | `https://openrouter.ai/api/v1` | API key | Seed `meta-llama/llama-3.1-8b-instruct:free`; catalog dynamic | No live call |
| `unorouter-auto` | `https://api.unorouter.com/v1` | API key | Model seed; quota/availability dynamic | No live call |
| `openai-auto` | `https://api.openai.com/v1` | API key | `gpt-4o-mini` seed | No live call |
| `deepseek-auto` | `https://api.deepseek.com/v1` | API key | `deepseek-chat` seed | No live call |
| `opencode-bridge` | Local `opencode` executable, OpenCode Zen through CLI | Explicit opt-in | Catalog seed; selected run uses non-interactive `plan` | Unit tests only; binary/auth unavailable |
| `opencode-zen` | `https://opencode.ai/inference` | API key | Console/inference route separate from free CLI bridge | No live call |
| `deepseek-web` | Unofficial web session | `DEEPSEEK_WEB_TOKEN` | Web-session adapter; elevated maintenance/security sensitivity | No live call |
| `custom-auto` | Operator URL under `XGPT_CUSTOM_*` | URL/model and optional named-key conditions | URL validation restricts non-loopback to HTTPS | No live call |

`discover_providers()` excludes retired GitHub Models, enables only explicitly configured sources, and never reports availability solely from config. The OpenRouter/others defaults in source are model seeds, not an installed preset. In the checked-in `.env.example`, provider registry and key are unset and explicitly optional.

## Request / selection / failure chain

1. `ModelRouter.run(GatewayRequest)` collects route candidates for task/language/needs and context size; it uses candidate diagnostics and excludes routes without required tool capability. Optional metadata may limit to provider IDs.
2. Routing honors model descriptors, live verification, free-tier ranking/quota ledger, recent success/latency, health/circuit/cooldown. Route keys are stable `provider::model` identifiers.
3. HTTP adapter constructs OpenAI-compatible endpoint and headers; errors normalize to `ProviderFailure` without raw headers/body/secret. Provider body/catalog compatibility must still be verified live.
4. Empty/garbled output is a failure, auth failures are marked and stop retrying the same route; 404 can refresh catalog once; 429 honors retry-after and persists cooldown; transient retry uses exponential bounded jitter; fallback proceeds only when permitted and candidates remain.
5. Normal stream requests go through adapter streaming events; selected/actual model IDs, latency, attempts, usage and fallback reason are reported/persisted. Token/cost reporting depends on provider usage/pricing data and is incomplete where upstream omits it.

Evidence: `providers/router.py` `ModelRouter.run`, candidate selection, `_invoke`, live model probes; `providers/health.py`; `providers/cooldowns.py`; `providers/openai_compatible.py`; `providers/base.py`; `database.py` (`model_usage`, `model_probes`); tests `test_gateway.py`, `test_provider_cooldowns.py`, `test_gateway_providers_status.py`, `test_model_command.py`, `test_opencode_bridge.py`.

## State semantics and failure UX

- `CONFIGURED`: named key/model/config detected; says nothing about key correctness.
- `AVAILABLE`: endpoint health/catalog or bounded probe worked; not necessarily completion.
- `VERIFIED`: actual representative inference returned parseable, nonempty answer; store `checked_at`, model and evidence ref.
- `DEGRADED`: stale successful inference, route partial/cooldown, unavailable optional feature.
- `AUTH_FAILED`: preserve invalid/rejected key state; don't call it a region block.
- `BLOCKED`: policy, unsupported region or OS permission, and no retry loop.
- `FAILED`: last representative request failed; include typed reason/time.
- `UNKNOWN` / `NOT_TESTED`: no evidence / no probe performed.

For the user: Persian summary and one next step. For support: HTTP status class, provider/model ID, request/trace ID, timestamp, duration, fallback path and redacted error class. Never render credentials, full prompts, response bodies, local secret file contents or raw stack traces by default.

## OpenRouter forensic status

**Repository facts:** correct API base URL is in `discovery.py`; API key is `OPENROUTER_API_KEY`; default model ID is a free-tier seed. Model catalog discovery is dynamic. No key is tracked in Git. Source supports curated provider configuration and saved key store in the private data directory.

**Historical device evidence (not re-tested):** `Core/docs/XGPT-VERIFICATION-LOG.md` has 2026-12-16 entries recording (a) unauthenticated endpoint 403 `Access denied by security policy`, and (b) later a valid OpenRouter token, full catalog discovery and zero account credits / free-model limits. Those are distinct conditions; neither shows a bug in current code or current network. Avoid treating stale notes from earlier snapshots as current deployment state.

**Blocked checks:** current API authentication, actual model existence/eligibility, geo/policy restrictions, per-model free quotas, price, context, tool-call behavior, streaming and latency. Operator must perform a user-authorized test request; the sandbox has no provider keys and did no network test.

## Retry/fallback review and improvement requests

**Strengths seen in source:** retry ceiling configured; one router controls candidate iteration; fallback visibility; circuits and cooldowns; provider Retry-After handling; no retry of auth or explicit region/policy; 429 backoff; in-process per-route usage plus SQLite and persisted cooldown; streaming transport for HTTP providers; text validation; cancellation handling.

**Risks / gaps to verify or fix:**

1. **Nested retries:** LiteLLM and OpenCode may independently retry/fallback beneath XGPT. Repository does not enforce gateway-specific retry disabled. Configure one retry authority per call path and carry a budget/deadline.
2. **429 semantics:** current `record_rate_limit` applies `max(retry_after, configured base)`. Confirm adapter parses both numeric and date-form `Retry-After` and cap extremely large values; tests must show no immediate retry storm.
3. **Concurrency:** route health/cooldown state is process local and persistence may race under simultaneous requests; stress under multiple missions and restart. No distributed coordination is expected for single-device app; file/data writes must remain atomic.
4. **Streaming correctness:** non-stream provider call wrapped as SSE by local bridge is buffered; normal ModelRouter streams. Tests must prevent UI from calling first buffered response a live token stream.
5. **Model truth:** static seed IDs and cost class can become outdated; catalog and test response update state with timestamp. No free/paid label without dated source evidence.
6. **Usage/cost:** token count is recorded only when provider returns usage; currency pricing not assured. Display `unknown` rather than zero cost when unavailable.
7. **OpenCode subprocess:** prompt is command-line argument (same-device process inspection risk), serial lock avoids memory storms, no token streaming. Limit concurrency and don't send secrets. CLI process/auth/config precedence needs device validation.
8. **LiteLLM no direct probing:** `router.py` contains a set of gateway-managed env names intended to avoid duplicate probes when gateway configuration exists; test this exact branch with configured key and explain gateway status source. Avoid duplicate upstream catalog/chat probes burning quota.

## Architecture comparison: existing Router vs LiteLLM choices

| Alternative | Strengths | Weaknesses / risk | Decision |
|---|---|---|---|
| A. Existing XGPT Router authority | Already used by missions/tools/diagnostics; typed capability requirements, XGPT error taxonomy, evidence store, streaming and one Core policy boundary; no new always-on service | Large (`providers/router.py`), catalog/adapters and provider quirks remain custom; need integration tests and focused refactor | **Choose**; modularize internally but preserve one authority |
| B. Replace XGPT authority with LiteLLM | Mature independent proxy may provide unified upstream model APIs, aliases, provider adapters and its own telemetry | Not in repo/dependency; adds Python process/config/secrets/supervision/RAM/storage/network assumptions; then XGPT loses one selection path unless proxy is mandatory; failure correlation and Android no-proxy state become more complex | Reject as mandatory runtime / core replacement |
| C. XGPT Router + LiteLLM provider layer | XGPT retains route policy; LiteLLM can aggregate providers remotely/locally behind one OpenAI-compatible route | Nested routers/retries/aliases obscure actual model/usage; loopback address mismatch possible across Termux/PRoot/Android; prompts cross additional process; optional gateway health should not imply model availability | Optional adapter only, if single owner contract and exact health/auth tests exist |

## Priority verification steps

1. Record safe config facts (provider IDs, model aliases, env var presence only) and runtime identity, never values.
2. Probe local gateway health and `/v1/models` with server-side secret; don't probe upstream again if gateway is source of truth.
3. Validate credential/auth independently from chat inference where official endpoint supports it; report this distinction.
4. Perform one bounded non-stream real chat and one stream; verify response choices/content, finish reason, reported model and usage; redact prompt/secret.
5. Exercise error fixtures for auth, 403 policy/region, 402 quota/credit, 429 with Retry-After, 404 retired model, 5xx/timeout, empty response, malformed JSON and cancel.
6. Exercise fallback with deterministic fake providers, assert each provider called no more than configured attempt count and no nested loop.
7. Persist route state/incident and verify restart behavior without spending live quota.
