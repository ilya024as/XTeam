# XGPT Root-Cause Report — evidence ledger

**As of:** 2026-12-17 · **Revision:** `347e9a97321297ca08a14fc6955b1171490e03d2` on `arena/7cba36f4-xgpt`.

## Scope and confidence discipline

No credentials or physical device were available in this sandbox. Therefore this report separates (1) defects reproduced against this checkout, (2) source-supported design facts, and (3) historical observations in the owner's checked-in logs. Historical device/network evidence may explain the report but is not a live reproduction against this checkout. “Root cause” below is reserved for directly supported causes; all others are hypotheses or blocked.

## Findings summary

| ID | Symptom | Evidence / reproduction | Cause status | Impact / repair | Verification |
|---|---|---|---|---|---|
| RCA-01 | Frontend CI/test command exits 1 although 229 assertions passed | `npm test -- --run` in `Core`; Vitest reported 40 files, 229 passed plus 1 unhandled rejection. `WorkspacePanel.tsx:58` calls `api.gatewayProviders()`. `api.ts:1662` defines it, but `WorkspacePanel.test.tsx` mocked `api` without that function. | **Confirmed test fixture omission** | Add `gatewayProviders: vi.fn()` to the mock and assert loading/error behavior. Does not establish a production API defect. | Test should exit 0 with no unhandled rejection; run all tests. |
| RCA-02 | Python lint gate fails | `.venv/bin/python -m ruff check xgpt_os tests ../Installer.py ../request.py` flags `I001` at `api/routes/local_bridge.py:14`. | **Confirmed formatting/lint issue** | Sort imports with Ruff; no functional defect proven. | Same Ruff command exits 0. |
| RCA-03 | “Access denied by security policy” from OpenCode | `opencode_bridge.py:_classify_failure()` explicitly maps that phrase to non-retryable `policy_blocked`; `tests/test_opencode_bridge.py::test_bridge_security_policy_denial_is_not_retried_and_hides_raw_output` covers this exact case. Historical `XGPT-LIVE-DEVICE-RUNTIME-AUDIT.md` says the earlier implementation classified it as generic retryable `bridge_error`; this branch contains a fix. | **Historical root cause fixed in this source; live upstream refusal unverified** | UI should render provider/policy denial and switch to verified alternatives; never retry it as transient or weaken OpenCode security. | Focused bridge tests passed in sandbox. A live account denial still needs local confirmation. |
| RCA-04 | OpenRouter selected but no confirmed successful inference | Source: canonical OpenRouter base URL is `https://openrouter.ai/api/v1`, model seed is `meta-llama/llama-3.1-8b-instruct:free`; configured only when key is present (or explicit provider JSON); current user has not supplied a key to this sandbox. Historical checked-in verification log records 403 security-policy egress and later a valid key with 0 credits/free models/429 periods, but those were other runtime/network states. | **User observation plausible; current cause BLOCKED/unverified** | Distinguish missing key, invalid key, 402/credit, 429/quota, 403 policy/region and stale model using request evidence. Do not claim current network block. | User-run, consented authenticated model request plus `/models` and chat completion; record redacted status/body class and trace. |
| RCA-05 | “Default model” fails / no fallback | `.env.example` states optional registry and no provider configured by default. `discover_providers()` enables providers only if key/explicit gate is present; explicit `XGPT_PROVIDERS_JSON` suppresses auto-discovery. Provider defaults are candidate IDs, not successful-response proof. | **Strong code-backed explanation for blank fresh installs; actual owner config unknown** | UI should show `NOT_CONFIGURED` until a provider is configured; do not show a default route as verified. Audit actual `XGPT_PROVIDERS_JSON`, environment, credential file metadata locally (never print values). | Isolated tests for empty env and actual deployment status; real inference required for VERIFIED. |
| RCA-06 | LiteLLM proxy unreliable / unclear whether LiteLLM exists | No `litellm` dependency in `pyproject.toml`, `requirements.txt`, npm manifests/lockfile, and no LiteLLM service launcher/config in this tracked tree. There is `local-gateway` config and authenticated `local-bridge` route. | **Confirmed: XGPT does not install/start LiteLLM; actual external proot installation/process cannot be observed here** | Treat LiteLLM as optional external adapter, not the primary authority. Verify service/config/health in Ubuntu manually; XGPT bridge route is not proof LiteLLM runs. | Local operator checks, documented in `XGPT_LITELLM_AUDIT.md`. |
| RCA-07 | Session / OpenCode security-policy errors confused with workspace permissions | `OpenCodeBridgeProvider` invokes isolated `opencode run --standalone --archived --agent plan --format json --model ...` with `cwd` under a private temp root and separate `XDG_CONFIG_HOME`; bridge surface only generates a text answer and advertises no tools. `xgpt_os/opencode.py` separately inspects local OpenCode CLI/server status. | **Confirmed separation of execution paths; whether isolated config contains required auth is UNKNOWN** | Do not diagnose a `plan`/Zen upstream refusal as XGPT ExecutionGateway permission denial. Verify CLI version/auth/config precedence locally. | Run CLI command manually in a disposable test directory as logged-in owner, without XGPT tool access. |
| RCA-08 | Streaming/fallback not behaving as expected | ModelRouter invokes provider `stream_events` for its stream requests. By contrast, `/local-bridge/v1/chat/completions` obtains a complete response with `stream=False` and then splits the completed text into SSE chunks. | **Confirmed behavior difference** | Do not claim the LiteLLM bridge streams upstream tokens. Either expose true streaming through ModelRouter or label bridge as buffered response; ensure client cancellation propagates. | Test first-byte latency, chunk timing, cancellation and upstream failure on both paths. |
| RCA-09 | App/runtime/device availability may be overstated by status | No APK, `runtime.zip`, or Android install is tracked in this checkout; no physical device/Termux/Ubuntu services attached. Android manifest/build sources targetSdk 34 and code comments describe runtime lifecycle but are not execution proof. | **Confirmed audit boundary, no runtime defect inferred** | Capability reports must say `NOT_TESTED`/`UNKNOWN` for those runtime facts here. | Build, install, exercise on Android 16 / target HyperOS locally. |

## Symptom-by-symptom evidence

### OpenCode bridge and shell tools

- The bridge is a provider adapter, not an OpenCode session controller: `Core/xgpt_os/providers/opencode_bridge.py` invokes a non-interactive `plan` turn, serializes conversation into a bounded prompt, uses an isolated working directory, and exposes no XGPT tool schemas to the bridge. It does not request shell or arbitrary workspace access in its `complete()` path.
- Current tests explicitly prove security-policy, region, auth, quota and transport errors are normalized and avoid leaking raw output. Current code maps `Access denied by security policy` to `policy_blocked` and non-retryable. This is evidence of a code fix, not proof the remote service will permit a current request.
- There is no evidence from this environment about the user's installed OpenCode version, server/session creation, user config, auth DB or real permission prompt. A separate status probe is `Core/xgpt_os/opencode.py`; it inspects standard local state and historical 41814 status. **Blocked**: collect sanitized `opencode --version`, `opencode auth list` (do not share tokens), XDG paths, `opencode run --help`, sanitized logs, and a harmless `plan` turn in a scratch directory.
- Do not add `--allow-all`, disable trust checks, or grant shell tools as a response to upstream policy denial.

### ModelRouter / response validity

Source implements route candidates, task/capability filters, configured model and catalogs, selected/actual model IDs, per-route circuit state, bounded retry, auth block state, 404 catalog refresh, 429 `Retry-After` + cooldown, fallback reasons, SSE adapter path, garbled/empty response rejection, model usage and probe persistence. Existing tests include router/gateway/cooldown cases and passed in the focused Python run recorded in `XGPT_TEST_STRATEGY.md` (the command exited 0; this audit did not record a reliable collected-test count).

Remaining questions are operational: the real provider key/model catalog, provider-specific function/tool compatibility, current account limits, upstream egress policy and actual status/error response. The repository cannot turn a model catalog entry into proof of an answering model. Verify configured selection with one real inference request, not a models-list success.

### OpenRouter

- Source defaults: exact base and seed are in `providers/discovery.py`; no OpenRouter key is committed. The provider only enters automatic discovery when `OPENROUTER_API_KEY` exists; a named model override may replace the seed.
- Historical `XGPT-VERIFICATION-LOG.md` entries (2026-12-16) record OpenRouter security-policy 403 without credentials and a subsequent authenticated state with `token_valid=true`, 441 catalog items (13 marked free), zero credits, and rate limits. These statements are attributed to the historical evidence there; they cannot be re-run here and are not evidence for today's sandbox egress or key.
- Correct classification: a 403 must be inspected for provider/network policy vs auth; a 401/auth rejection is not quota; 402/credit and 429 are not invalid credentials. A model tagged `:free` is not a guarantee of present eligibility/availability.

### LiteLLM

- Source provides an optional `local-gateway` descriptor at `http://127.0.0.1:4000/v1` using `LITELLM_MASTER_KEY`, and a shared-key OpenAI-compatible API route at `/api/v1/local-bridge/v1/chat/completions`. A local gateway is discovered only if the key is configured; `XGPT_PROVIDERS_JSON` can change that.
- There is no binary/package/service install or owned process supervisor for LiteLLM in this checkout. The current API is not an independent proxy; it calls XGPT's ModelRouter filtered to `opencode-bridge`, and the returned SSE is chunked after the full completion.
- Thus proxy failure may be external configuration/process/model-map/auth/health, or may instead be a Core bridge dependency. Root cause requires local process and log evidence, not inference from the UI badge.

## Distinguishing status states

`CONFIGURED` = explicit config/credential presence only; `AVAILABLE` = dependency probe responds; `VERIFIED` = an operation representative of capability succeeded recently; `DEGRADED` = partial success/stale proof; `FAILED` = checked operation failed; `BLOCKED` = permission/policy/region precondition; `UNKNOWN` = insufficient evidence; `NOT_TESTED` = no active probe. Never translate these automatically to an unqualified green badge. See `XGPT_SELF_AWARE_ENGINE.md`.

## Highest-priority verified repairs

1. Fix WorkspacePanel Vitest API mock (`api.gatewayProviders`) and test both successful/error loads.
2. Sort `local_bridge.py` imports; get Ruff clean.
3. Preserve non-retryable `policy_blocked` behavior for OpenCode; add telemetry evidence only after redaction.
4. On blank provider config, provide guided setup instead of selecting nonexistent defaults.
5. Add incident IDs, provider route/request IDs, and typed provider failure classes to Persian message + actionable help + redacted engineering view.
6. Do not edit provider credentials, configs, database, Android settings, or service state automatically in this audit.
