# XGPT LiteLLM Audit — optional upstream, not an installed dependency

**Audit date:** 2026-12-17 · revision `347e9a9`.

## Executive finding

The checked-in XGPT Core does **not install, launch, supervise or bundle LiteLLM**. LiteLLM is not in `Core/pyproject.toml`, `Core/requirements.txt`, `Core/package.json` / lock, nor the Android source dependency list for the principal capsule. No LiteLLM service config, runit/systemd service, startup script, health client or logs are tracked as runtime artifacts. Current repository support is an optional XGPT provider descriptor and a small reverse bridge endpoint. Therefore this audit cannot assert that the owner's Ubuntu/PRoot LiteLLM server is installed, running, healthy, or correctly configured.

The word “LiteLLM” appears in checked-in historical architecture/verification material and the source-level `local-gateway` config. Those are not evidence of a running proxy in this sandbox. Historical reports refer to owner-controlled files/processes and states from specific earlier sessions; they may no longer match the device.

## What source actually implements

### Optional local gateway provider

`Core/xgpt_os/providers/discovery.py` declares:

- Provider ID `local-gateway` / label “XGPT Local LiteLLM Gateway”.
- Base `http://127.0.0.1:4000/v1`.
- Model seed `default`, plus several named aliases (e.g. `litellm`, `auto-free`, `openrouter-auto`, `groq-fast`).
- Key variable name `LITELLM_MASTER_KEY`.

`discover_providers()` activates the entry only when the environment variable is non-empty; no implicit default service is started. `Settings.from_env()` may instead consume explicit `XGPT_PROVIDERS_JSON`, and `providers/user_providers.py` adds curated provider config. `ModelRouter` owns all XGPT selection above the adapter.

### Reverse compatibility bridge

`Core/xgpt_os/api/routes/local_bridge.py` defines `POST /api/v1/local-bridge/v1/chat/completions`. It checks constant-time Bearer token against `XGPT_LOCAL_BRIDGE_TOKEN` or `LITELLM_MASTER_KEY`, parses an OpenAI-like body, maps role/content/messages into `ChatMessage`, and invokes this same XGPT ModelRouter limited to `opencode-bridge`. Responses are shaped as OpenAI completion JSON.

Important details / limits:

- This route has shared-key auth, not the normal browser session. It is not listed with `Depends(require_session)`; global request-size/security/correlation middlewares still apply.
- The handler calls ModelRouter with `stream=False`. If the caller asks for `stream`, it first waits for a complete response and only then emits text in synthetic chunks. It is **not true upstream token streaming** and first-byte latency is full response latency.
- The reverse bridge is a distinct direction (LiteLLM → XGPT). It does not prove XGPT can reach a LiteLLM service.
- The current bridge request body is hand-parsed; unknown roles become user, content can be string/list, and max_tokens/temperature coercion falls back. It does not forward arbitrary tool calls, response_format or model alias semantics.
- Shared-key expectation can be empty only to reject every request; no permissive no-auth behavior is intended.

## Configuration, security and loopback considerations

- XGPT's configured endpoint is fixed to loopback by discovery; URL validation in `config.py` disallows non-loopback plaintext HTTP. A proxy process in a PRoot guest may or may not share the same network namespace/loopback semantics as the calling Termux/host process. Verify from the actual process namespace with `curl` run inside the calling environment. Do not assume `127.0.0.1:4000` resolves across Android, Termux, Ubuntu PRoot, or an APK-contained runtime.
- A local API key is still a secret: verify mode 0600, owner and no log/config spill. Never send its value in chat, evidence, command output, or report. Check only presence/length/hash prefix locally if needed (prefer presence only).
- Loopback binding lowers network exposure but does not replace authentication. Confirm LiteLLM process binds `127.0.0.1`, the master key is required, and health/model routes are not exposed to Wi-Fi.
- Separate LiteLLM credentials from upstream provider credentials; do not duplicate keys in Android assets or Git.
- XGPT's credential store is private-file mode 0600 and loads only registered env names, with operator env overriding stored credentials. This storage code is not proof a proot LiteLLM `.env` is protected.

## Actual installation/process/config findings

| Question | Finding from this checkout |
|---|---|
| Is LiteLLM a declared dependency? | No in Core requirements/pyproject or frontend packages. |
| Is the proxy process created by XGPT? | No process launcher/supervisor found in tracked Core or `android/`. |
| Are deployment aliases deployed? | Source has local provider alias seeds, not proof of an external config's model list/deployments. |
| Is a master key available? | Not in sandbox; secrets not inspected. `.env.example` leaves it unset. |
| Is LiteLLM health endpoint checked? | No direct service manager/health route in repository; `models.py` reports through existing Core integration, and historical docs mention external probes. |
| Are real logs present? | No LiteLLM runtime logs in this checkout; historical evidence notes point outside the repo and are not accessible/verified. |
| Is LiteLLM fallback active in runtime? | XGPT does its own route selection; LiteLLM may be configured as an OpenAI-compatible route. Its internal routing/retry is external and not statically known here. |
| Does LiteLLM stream through XGPT reverse bridge? | No; bridge buffers the XGPT completion before producing SSE chunks. |

## Historical evidence (attributed, not current)

`Core/docs/XGPT-VERIFICATION-LOG.md` contains 2026-12-16 records from a device/Ubuntu environment claiming LiteLLM `1.113.5`, a runit service, `GET /health/liveliness` 200, gateway model list counts, OpenCode config aliases, provider error states and successful responses in earlier states. It also contains contradictory point-in-time outcomes: subsequent final chat/stream records report provider 403/429 and blocked response. These are owner-authored prior-run assertions; no live process or log from them was accessible in this checkout. The records are valuable reproduction pointers, not a substitute for local rerun.

## Local verification procedure (OpenCode handoff)

Perform read-only checks first; do not print secrets or overwrite credentials/config:

1. Determine namespace: `command -v litellm`, `python -m pip show litellm` inside Ubuntu PRoot and in Termux, and exact Python executable. Record version/package origin only.
2. Inspect process command line without environment: `pgrep -af 'litellm|proxy'` and process owner. Inspect service status (`sv status litellm` only if service exists; do not restart it). Record the unit/script path; redact key flags.
3. Inspect listener: `ss -lntp` or available equivalent for port 4000 and confirm loopback-only bind. Never copy full process environment.
4. Read config read-only; report provider IDs, deployment aliases, base URLs, retry/timeout settings, auth enabled and log destinations; redact all key values and prompt-bearing fields.
5. Probe locally from the same process namespace: health/liveliness; authenticated `/v1/models` with a secret-safe tool using env injection; record status/latency/model IDs, not headers/key. No upstream chat probe until owner consents because it sends a prompt and may consume quota.
6. Run one low-risk completion only after consent. Record request/trace ID, route/actual provider/model, status, elapsed time, usage, fallback reason and sanitized error classification. Run stream separately and record time-to-first-chunk/chunk count.
7. Compare LiteLLM alias selection with actual backend route. Check retry counts in redacted logs; assert XGPT retry budget plus proxy retry budget are bounded. Do not restart or change deployment config as part of diagnosis.
8. Only after evidence, propose a minimal, backed-up config change. Key replacement remains user-only; package install and service restart require explicit approval.

## Recommendation

Keep this integration optional. XGPT should remain functional without Termux, Ubuntu, or LiteLLM. If the owner depends on LiteLLM, expose it as one XGPT provider with a live health/auth probe and route-level result; avoid making its internal alias count equal “model available.” Prefer current XGPT Router as the single authority and configure LiteLLM internal retries conservatively/off when this prevents nested retry storms. Do not add a LiteLLM package to Android.

**Acceptance:** with no proxy, normal XGPT reports `NOT_CONFIGURED`/`BLOCKED` but chat may use any independently verified provider; with a valid optional proxy, XGPT proves `/models` plus one actual completion and records actual model/usage; proxy outage has bounded timeout and fallback; secrets never appear in UI/logs; no duplicate upstream health probe storm; bridge streaming status explicitly says buffered until genuine streaming is implemented.
