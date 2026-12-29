# XGPT Model Gateway (v0.4)

The central gateway extends the existing `ModelRouter` — there is no second
router, supervisor, or dashboard. Missions, the API, and future agents call
`app.state.model_router.run(...)`.

## What it does

- **Live discovery**: `GET {base_url}/models` per provider. Only models whose
  live metadata marks them free (`isFree === true`, or absent `isFree` plus zero
  prompt *and* completion pricing) are auto-routed from a gateway catalog. A
  provider may expose a large catalog yet contribute zero free routes when the
  catalog has no authoritative price fields, when the catalog request fails, or
  when the configured key is rejected; the dashboard now shows separate
  `catalog_models`, `catalog_free_count`, `routes_added` and coarse error
  evidence so those causes are not confused.
- **Capability registry**: context window, output budget, modalities, tool and
  JSON support come from provider metadata. Quality claims (inference, Persian,
  JSON, code, tools) are stored only after a real probe succeeds.
- **Task routing**: deterministic scoring by task, language, verified evidence,
  health, latency, failures, and privacy. Models that failed a capability are
  demoted; audio-only and non-text routes are excluded from text tasks.
- **Resilience**: bounded exponential backoff with jitter, per-model circuit
  breaker, 429 cooldown with `Retry-After`, timeout handling, cancellation, and
  verified fallback across up to five candidate routes.
- **Safety**: normalized errors never include bodies, headers, or keys; secrets
  are redacted before text reaches a model or a log. `401/403` is surfaced as an
  auth failure (route marked `AUTH_FAILED`) and is never silently hidden. The
  route is excluded from automatic routing after recovery too; an explicit
  verification is required to trust it again.
- **Accounting**: per-route requests, successes, failures, tokens, latency, and
  last error in memory and SQLite (`model_usage`, `model_probes`).

## Kilo integration

```dotenv
XGPT_ENABLE_KILO_FREE=1
XGPT_KILO_MODEL=kilo-auto/free   # optional seed model
# KILO_API_KEY=...               # optional for free models
```

Base URL: `https://ai-gateway.kilo.ai/api/v1`.

Kilo is appended to any explicit `XGPT_PROVIDERS_JSON` registry; existing
providers are preserved. `kilo-auto/free` is a routing alias that may select a
reasoning-heavy upstream model; the gateway falls back when a model spends its
whole output budget on reasoning and returns empty content.

> **Privacy**: Kilo free catalog entries may set `mayTrainOnYourPrompts: true`.
> The UI marks these routes and the gateway redacts environment secrets before
> sending context. Do not send credentials or private keys to free models.

## Unorouter integration

```dotenv
# Enter this key in the Models tab; XGPT stores it in the private 0600 credential file.
UNOROUTER_API_KEY=...
XGPT_UNOROUTER_MODEL=nemotron-3.5-lightning-30b-a3b:free   # optional seed override
```

Base URL: `https://api.unorouter.com/v1` (the chat path is
`/v1/chat/completions`; only the base URL is stored). Authentication uses the
standard `Authorization: Bearer` header for inference only. Free discovery uses
the public `https://api.unorouter.com/api/pricing/catalog` endpoint **without**
sending the key, and accepts a model only when `is_free === true`,
`online === true`, `chat === true`, and `openai` appears in
`supported_endpoint_types`. A `:free` suffix alone is not trusted. Unorouter
free routes are rate-limited upstream (typically one request per minute per user
and model); `429` is treated as a retryable quota response and is never hidden.

### Provider-hardening fixes (2026-11-28)

- GitHub Models was retired by GitHub on 2026-07-30. It is no longer
  auto-discovered, offered as a setup template, or listed as a CLI preset. Stale
  ids in `user-providers.json` are ignored by `get_template()`, and retired ids
  or base URLs in `XGPT_PROVIDERS_JSON` are skipped by `_load_providers()`.
  Existing `.env`, credential files and stored keys are preserved; only runtime
  activation is skipped. Stored `GITHUB_TOKEN` values are left untouched.
- `check_provider()` fetches the catalog exactly once and applies the same
  payload to routes and evidence; a failed check now records bounded catalog
  evidence too. Re-adding or removing a provider clears cached catalog state so
  an old successful count can never survive a new key or deletion.
- The Models tab shows a catalog line only when a real catalog was read or a
  real catalog error was recorded. It no longer prints `0 models / 0 free` as if
  a check happened when none did.
- Coarse failure categories are rendered in the UI; raw upstream bodies, keys
  and headers are never returned by the check endpoint or shown in the dashboard.

## `/model` — live responsive-model command

Typing `/model` (or `/مدل`) in the assistant chat is handled locally by
`MissionManager._run_model_command()`; it never calls an LLM. The same live
report is available as `GET /api/v1/model` and is rendered by the dashboard's
Model Gateway panel.

For every **free, configured, enabled** route the gateway performs, in this
order: (1) a provider catalog ping (`GET /models`, HTTP 200 + model present,
cached once per provider), then (2) a tiny real completion
(`XGPT-READY`, ≤48 output tokens) whose HTTP status and latency are measured in
that run. A model is shown only when both stages succeed and the text is
non-empty and readable. Paid and unknown-priced routes are excluded *before*
any request, so the probe never creates a billable call. Rejected models are
counted but never listed.

Results are ranked by the deterministic `score_descriptor()` (verified evidence,
capabilities, privacy, provider priority, live latency), and the report shows
rank, HTTP statuses, latency/speed, capabilities, context/output budgets and
score. `/model deep` additionally runs the real capability probes (Persian,
JSON, code, tools) for the top five routes.

- `Core/xgpt_os/providers/router.py` — `ModelRouter.live_models()`
- `Core/xgpt_os/core/model_command.py` — command parsing and Persian report
- `Core/tests/test_model_command.py` — live-probe and end-to-end command tests

## Quota-safe probing (2026-12-02)

Free pools often share one daily/minute quota across every model of a provider,
so probing the whole free catalog was itself the cause of HTTP 429 loops. The
live report is now quota-safe and honest about what it did **not** probe:

1. **Ranked, capped probe budget.** Eligible free routes are sorted by
   `score_descriptor()` (verified evidence first, then family hint), and at most
   `6` routes per provider are probed in a normal report (`12` with `deep=true`).
   The remaining routes are returned in `deferred` with
   `failure_kind="probe_budget"`, `ping_kind="skipped"` and **zero network
   requests**. `excluded.deferred_probe_budget` counts them.
2. **Provider-wide 429 short-circuit.** The first real HTTP 429 from a provider
   (catalog ping or completion) stops the remaining completion probes of that
   provider for this run. Later probes are `skipped` with
   `failure_kind="rate_limited"`; they do not burn the same exhausted quota.
3. **Cooling-down routes stay visible.** A route inside a circuit cooldown is
   reported in `cooling_down` with its real `retry_after_seconds` and
   `ping_kind="skipped"`, never silently dropped and never re-probed.
4. **`/model` labels the reason.** The Persian report distinguishes HTTP 429,
   `Retry-After`, cooldown and deferred-budget rows; the dashboard renders
   cooling-down and deferred sections instead of a misleading empty list.

Evidence: `Core/tests/test_gateway.py` (probe cap, provider 429 short-circuit),
`Core/tests/test_model_command.py` (cooldown/429 labels),
`Core/frontend/src/LiveModelsList.tsx` (`CoolingDown`, `Deferred`). Full backend
suite `EXIT=0`; frontend 109 tests, lint/typecheck/build `EXIT=0` (2026-12-02).

## Automatic selection evidence tiers (2026-12-05)

The Models tab reports three different truths, and AutoRoute selects on the
same evidence instead of on configuration:

1. **Live answer (tier 0).** The route produced a real, usable completion
   within `AVAILABLE_FRESHNESS_SECONDS` (6 hours), and no newer failure was
   recorded. `autoroute.ready_count` counts only these routes.
2. **Catalog/key verified (tier 1).** The provider catalog answered and the
   configured model id was present, or inference was verified previously.
   `autoroute.catalog_ready_count` adds these routes; they are eligible to
   answer but are never labelled "ready".
3. **Configured only (tier 2).** The key/config exists but no current evidence
   does. `autoroute.unverified_count` counts them; they are never claimed as
   live.

`ModelRouter.candidates()` sorts by tier first (`tier 0` before `tier 1` before
`tier 2`) and by the existing deterministic `score_descriptor()` ranking inside
a tier. A successful `live_models()` probe calls `_record_success()`, so a
model that just answered the live ping immediately becomes tier 0 and can win
the next chat. A recorded failure demotes the route even if it answered earlier,
and a stale success older than six hours is not live.

The dashboard now shows «پاسخ زنده» (live answers), the catalog-verified count
and the chosen `best_route` instead of the previous "121 ready routes" label
that counted every configured catalog entry.

Evidence: `Core/tests/test_gateway.py::test_autoroute_counts_only_real_answers_as_ready`,
`::test_catalog_verified_route_beats_stale_success_and_bigger_context`,
`::test_failed_route_is_not_reported_ready_by_an_older_success`;
`Core/frontend/src/App.tsx`, `Core/frontend/src/api.ts`.

## Provider state freshness (2026-12-02)

An `AVAILABLE` flag used to be permanent. Measured on this device: the dashboard
reported `aggregate: AVAILABLE`, "3 مسیر مدل در دسترس است" and a health score of
100 while every real chat answered 403/429, because `kilo-gateway`'s last
successful request was **38.2 hours** old and per-model probe rows kept catalog
routes green indefinitely.

`ModelRouter._reported_state()` now treats a success older than
`AVAILABLE_FRESHNESS_SECONDS` (6 hours) — or an `AVAILABLE` flag with no
recorded success at all — as `DEGRADED`, and `failure_reason` states how old the
evidence is (`آخرین پاسخ موفق این ارائهدهنده حدود 38.2 ساعت پیش بود…`). The
documented contract is unchanged: *any* usable route still keeps the provider
available; only the freshness requirement is new. A real failed request still
flips the route to `DEGRADED` immediately, so the dashboard is never more
optimistic than the last attempt.

The dashboard's `catalog.refresh` repair is the matching action: it re-reads
every provider catalog (measured: 462 Kilo, 433 OpenRouter, 281 Unorouter
models, 10 + 88 free routes added) without pretending that a catalog entry is
proof of inference.

## LiteLLM Proxy — read-only local diagnosis

The XGPT checkout does not install or supervise LiteLLM. For XGPT use, the
Models tab exposes the curated `local-gateway` template; enter the existing
LiteLLM master key there rather than copying it into a shell command or Git.
XGPT stores it in its permission-restricted credential file, registers only the
fixed loopback endpoint, and keeps the model price `unknown` until the catalog
provides evidence. Setup itself does not probe or send a prompt; use the
read-only check after setup.

Keep one routing authority per request path: XGPT chat uses the XGPT
`ModelRouter` (evidence tiers, context fit, quota pacing, circuit-breakers and
bounded fallback), with LiteLLM as an optional OpenAI-compatible upstream.
OpenCode has its own live-model plugin. Do not add a second routing package to
Core or assume OpenCode and LiteLLM aliases are synchronized. Avoid stacking
unbounded retry/fallback policies at both layers, and do not point an OpenCode
profile at a LiteLLM alias that itself delegates back to an OpenCode bridge;
that can recurse. Configure/test those external aliases only in the external
LiteLLM/OpenCode installation.

To check an existing optional proxy from the same Python/user/network namespace
as its service, run:

```sh
python Core/scripts/diagnose_litellm.py
```

The diagnostic probes only loopback `/health/liveliness` and authenticated
`/v1/models` using `LITELLM_MASTER_KEY` from the shell or the listening
process environment. It never prints the key and never submits a completion or
contacts an upstream model. If the key is stored in a config file instead,
the tool reports that it could not find the key; inspect that configuration
locally without copying or replacing the secret. Model IDs are discovered from
the live catalog, not seeded from a hard-coded list; price stays `unknown`
until the catalog provides pricing evidence. A successful health check alone
does not prove that model requests work.

## API

- `GET /api/v1/model` — live ranked responsive free models (`?deep=true`). A
  45-second cache protects the providers' per-minute free quota from repeated
  read-only loads; cached reports are labelled `cached=true` with their original
  `checked_at`. The Models-tab button uses `?force=true` for an explicit fresh
  probe, and key/provider/catalog changes invalidate the cache.
- `GET /api/v1/models` — providers, catalog, usage
- `GET /api/v1/gateway` — gateway snapshot
- `POST /api/v1/models/refresh` — re-read all provider catalogs
- `POST /api/v1/models/verify` — body `{route_key, deep, probe_suite}`; `deep`
  performs a real completion, `probe_suite` also probes Persian, JSON, code, tools.
  Free pools often allow one request per minute per model; the suite stops at the
  first `429` and preserves earlier verified capabilities instead of erasing them
  or claiming a capability that was never actually probed in that run. A `404`
  from a stale catalog id refreshes that provider once and then continues to the
  next verified free candidate instead of failing the whole request
- `POST /api/v1/models/{provider_id}/verify` — provider-level catalog check

All routes require an authenticated session and CSRF for mutations.

## User-supplied keys

- `POST /api/v1/models/credentials` — body
  `{"provider_id": "...", "api_key": "..."}`; stores the key in
  `XGPT_DATA_DIR/provider-credentials.json` with mode `0600` and injects it into
  the process environment. The response contains only provider state, never the
  key. Audit events record the provider id and env-variable name only.
- `DELETE /api/v1/models/credentials/{provider_id}` — removes the stored key and
  the process environment value.
- `GET /api/v1/models/templates` — curated presets (OpenRouter, Unorouter,
  Groq, OpenAI, Kilo) with only public endpoint/model/env-name metadata.
  GitHub Models is excluded because the service was retired upstream.
- `POST /api/v1/models/providers` — body `{"template_id": "...", "api_key": "..."}`;
  registers a preset at runtime, stores the key safely, and supports replacement.
- `DELETE /api/v1/models/providers/{template_id}` — removes the key and the
  runtime provider. Arbitrary base URLs are not accepted.
- `POST /api/v1/models/providers/{template_id}/check` — real bounded catalog
  request that validates the key and reports HTTP status, latency in ms, model
  count, discovered free-model count and a safe failure reason. A successful
  check refreshes that provider's catalog so free-model counts update. It never
  returns the key or a raw provider body.
- All of the above are available from the canonical Models tab; no `.env` or
  `XGPT_PROVIDERS_JSON` edit is needed for the curated presets.
- Both actions are available in the canonical dashboard's Models tab. An
  operator-provided environment variable takes precedence over a stored key on
  startup. Live model availability is never inferred from a stored key: use
  `GET /api/v1/model` to observe real HTTP 200 pings and usable responses.

## Rollback

1. `git checkout 08df407` (or `git switch checkpoint/pre-kilo-gateway` for the
   pre-upgrade working tree) and rebuild the frontend.
2. Or disable Kilo at runtime: set `XGPT_ENABLE_KILO_FREE=0`, remove
   `kilo-gateway` from `XGPT_PROVIDERS_JSON` if present, and restart the service.
3. Existing databases migrate forward only; `model_usage` / `model_probes` tables
   are additive and safe to leave in place.

A pre-upgrade diff is archived at
`/data/data/com.termux/files/usr/tmp/opencode/pre-upgrade-working-tree.diff`.

## Honest failure classification (2026-12-05)

- A `401`/`403` is **not** automatically "invalid API key". `openai_compatible`
  inspects only the safe `error.code`/`error.type`/`error.message` fields and
  classifies:
  - `region_blocked` — e.g. OpenAI's
    `unsupported_country_region_territory`. The network exit is blocked, the
    stored key may be perfectly valid.
  - `policy_blocked` — e.g. OpenRouter's
    `Access denied by security policy.`
  - `auth` — only when the upstream actually rejected the credential.
  Region/policy blocks keep the route `DEGRADED`, never sticky `AUTH_FAILED`,
  so a later network change can recover without re-entering the key.
- Live free-model probing executes **one completion at a time per provider**.
  Several free tiers allow one request per minute for the whole account (not
  per model). A parallel burst used to spend the single window on the first
  call, receive `429` on the rest, and then report every model as dead. Now the
  first `429` sets the provider's cooldown and the remaining routes are reported
  as `skipped`/`rate_limited` without another request.
- The dashboard summarises these as `مسدودی شبکه` and `سهمیه`, not as
  `احراز هویت`, and never echoes the raw upstream body.

## DeepSeek web provider (unofficial, owner token required)

From this network the public DeepSeek API needs a paid key, OpenAI/Groq/
OpenRouter refuse by country or policy, and the Unorouter free tier is
saturated. `chat.deepseek.com` is reachable, so `providers/deepseek_web.py`
drives its private web flow directly:

1. `POST /api/v0/chat_session/create`
2. `POST /api/v0/chat/create_pow_challenge` → solve the WASM proof of work
3. `POST /api/v0/chat/completion` → read the SSE stream

The template id is `deepseek-web` and it uses the credential variable
`DEEPSEEK_WEB_TOKEN`, which is the owner's own `userToken` from a signed-in
`chat.deepseek.com` browser session. It is stored only through the existing
0600 credential store and never returned or logged.

Limits, stated honestly in Persian in the dashboard:

- It is unofficial and can break when DeepSeek changes its web app.
- It does **not** support tool calling or OpenAI `response_format`; such calls
  fail with `unsupported_capability` instead of silently degrading.
- The proof-of-work solver is the MIT `xtekky/deepseek4free` WASM, executed by
  Node's built-in WASI because the `wasmtime` wheel does not load on
  Termux/Android. See `providers/DEEPSEEK_WEB_NOTICE.md`.

## OpenCode Zen free models — opt-in local bridge

OpenCode's free Zen models are refused to every non-OpenCode client: a direct
`POST https://opencode.ai/inference/...` with a stored key returns
`429 FreeUsageLimitError`, while paid models need balance and Go needs a
subscription. XGPT therefore offers an explicit bridge:

- template/provider id `opencode-bridge`, gated by
  `XGPT_ENABLE_OPENCODE_BRIDGE=1` (or enabling the keyless template in Models);
- it runs the owner's already-signed-in local `opencode` binary as one
  `run --standalone --archived --agent plan --format json` turn in a minimal
  temporary `XDG_CONFIG_HOME`, with an argv list (never a shell), a bounded
  prompt and a bounded timeout;
- it parses only assistant `text` events, classifies rate-limit/auth/empty
  failures, and never echoes upstream bodies;
- the public `https://opencode.ai/zen/v1/models` catalog is normalized to the
  gateway metadata shape (context, modalities, capabilities, free pricing), and
  a measured free-model seed keeps routes alive if that request fails;
- only free text chat models are advertised; paid/Go models belong to the
  ordinary `opencode-zen` OpenAI-compatible template (`OPENCODE_API_KEY`,
  base `https://opencode.ai/inference`).

Trade-offs, stated honestly: a bridge answer pays OpenCode's startup cost
(seconds), has no token streaming, and cannot call XGPT tools. The normal path
for a paid key stays direct HTTP.

## OpenCode delegation

`opencode.delegate` is a HIGH-risk action on the ExecutionGateway. It runs
`opencode run --format json --auto "<prompt>"` as an argv list with the project
root as cwd and a bounded timeout, then extracts the readable text. It is
offered to the model but every call stops at an explicit owner approval before
anything executes (`APPROVAL_GATED_MODEL_TOOLS`). This is how XGPT hands real
engineering work to the same OpenCode that develops it, without a second
execution engine or an unapproved shell.

## Free-tier quota management (2026-12-06)

Free pools are small daily allowances, and the way they survive professional
use is accounting and pacing — not more keys. `xgpt_os/providers/free_tier.py`
adds that layer on top of the existing evidence-based router; it changes no
schema, no route and no provider:

1. **Attempts, not successes, consume quota.** `FreeTierLedger.record()`
   counts every call that reached a provider (successes *and* errors); an HTTP
   429 refusal consumes nothing and only sets the cooldown, honouring
   `Retry-After`. Counting successes alone under-reports usage and keeps
   hammering a spent model.
2. **Day-windowed counters with a safety margin.** UTC day buckets match how
   providers count "per day". Ceilings come from `XGPT_FREE_TIER_ATTEMPTS` /
   `XGPT_FREE_TIER_TOKENS`; `0` (default) means "no ceiling" — the report says
   so instead of inventing a remaining figure. `headroom=0.9` stops a route
   slightly before the provider does.
3. **Pacing instead of bursts.** `Pacer` is a per-route token bucket
   (20/min, burst 5, 25% jitter) applied in `ModelRouter.run()` before each
   route attempt; a burst is what turns a healthy provider into a 429.
4. **Failure demotion.** `rank_free()` sits on top of the evidence ordering
   and only ever reorders for a real reason: a cooldown drops the route, a
   failure in the last 5 minutes costs `6 × streak`, spent allowance costs
   `20 × fraction`, an explicitly avoided model goes last, a pinned model is
   kept. With no quota pressure the router's own order is returned untouched.
5. **Exact-match cache (opt-in).** `XGPT_FREE_TIER_DEDUP=1` answers an
   identical prompt from memory for 120 s so a repeated command costs nothing;
   replies with tool calls are never cached.
6. **Honest report.** `GET /models` and `GET /gateway` carry `free_tier`:
   per-route attempts, successes, tokens, cooldown, spent fraction and
   `exhausted`, all derived from requests this process actually made. The
   Models tab renders it as «سهمیهٔ مصرف‌شدهٔ امروز» with cooling-down and
   exhausted routes listed by key.

Persistence reuses the plain-JSON approach of `providers/cooldowns.py`
(`free_tier.json`, next to the cooldown file): no migration, best-effort save,
a corrupt file never blocks a request.

Evidence: `Core/tests/test_free_tier.py` (21 tests: accounting, day rollover,
headroom, token ceiling, pacer, cache, persistence, no secrets in the
snapshot) and `Core/tests/test_free_tier_router.py` (5 tests: ledger fed by
real gateway runs, 429 → cooldown without spend, cache hit skips the provider,
exhausted route dropped from `candidates()`, report carries no credential).
