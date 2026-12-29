# XGPT Verification and Test Strategy

**Audit checkout:** `arena/7cba36f4-xgpt` @ `347e9a97321297ca08a14fc6955b1171490e03d2`. This record separates commands actually executed in the Arena sandbox from owner historical evidence and required local/device checks.

## Verification gates observed during this audit

| Gate | Command / scope | Result | Interpretation |
|---|---|---|---|
| OpenAPI route generation | Isolated test `Settings`, `create_app()`, `app.openapi()` | PASS: 106 paths / 115 operations | Source contract discovery only; no server/device/provider calls. Endpoint table is in `XGPT_API_SECURITY_AUDIT.md`. |
| Focused Python provider/router | `.venv/bin/python -m pytest tests/test_opencode_bridge.py tests/test_provider_cooldowns.py tests/test_config_provider.py tests/test_gateway.py tests/test_unified_gateway.py tests/test_local_bridge.py -q` | PASS, process exit 0 | OpenCode bridge, config, provider cooling/router/gateway, local bridge unit/integration scope. No actual external provider call. |
| Full Python suite | `.venv/bin/python -m pytest -q` | INCOMPLETE / tool timeout at 600 s; output reached about 48% collection execution | No pass/fail total can be claimed. Likely slow/hanging case(s) must be isolated; rerun groups with duration logging and process deadline. |
| Ruff | `.venv/bin/python -m ruff check xgpt_os tests ../Installer.py ../request.py` | FAIL: one `I001` import ordering in `xgpt_os/api/routes/local_bridge.py:14` | Existing tracked source needs import normalization. Not repaired in this audit. |
| Frontend tests | `npm ci --no-audit --no-fund && npm test -- --run` | FAIL: Vitest 40 files / 229 tests passed, one unhandled rejection, process exit 1 | `WorkspacePanel.test.tsx` mock omits `api.gatewayProviders()` while component calls it; failure appears post-assertion. Add mock + test error cases, then rerun. |
| TypeScript | `npm run typecheck` | PASS | Compile-time only; tests show incomplete mock escapes type checks. |
| ESLint | `npm run lint` | PASS | No lint errors on current front-end sources. |
| Frontend production build | `npm run build` | PASS, with large chunk warning | Main JS bundle 640.40 kB minified exceeds Vite's 500 kB warning threshold. Main `App.tsx` contains many sections; code-split high-level feature routes. |
| Android build/APK | Not run | BLOCKED | No SDK/Gradle artifact/runtime bundle/signing key/device supplied; repo tracks no `runtime.zip` nor APK. CI is a workflow dispatch proof build, not APK/device proof. |
| Live external providers / LiteLLM / OpenCode | Not run | BLOCKED | No owner key, binaries, process or local Ubuntu/Termux environment available. No network test fabricated. |
| Android 16 / HyperOS acceptance | Not run | BLOCKED | No physical device access. |

The sandbox needed a local `.venv` because initial system Python had neither FastAPI nor pytest and is PEP 668 externally managed. Installed declared development dependencies inside ignored `Core/.venv`; `npm ci` populated ignored node_modules. This is test tooling, not product modification.

## Test layers and exit criteria

| Layer | Harness | Primary guarantees | Required split / exit criterion |
|---|---|---|---|
| Python unit | pytest, pure objects/temp paths | config parsing, policy decisions, provider failures, router/circuit, intent, schema, parsers, redaction | all deterministic tests pass; run with `--durations`; no live network by default |
| Database/migrations | pytest `tmp_path` + sqlite | schema version, FK, transaction, upgrade from each supported fixture, backup/rollback, isolation | restore from backup fixture and assert data/hash; no live DB touched |
| API integration | FastAPI TestClient / ASGI transport with temp DB | auth/CSRF, ownership, idempotency, body validation, route side effects, event streams | every mutation denied before approval; cross-session data hidden; stable status/error schema |
| API contract | Generated OpenAPI snapshot + client wrappers | route method/path, request/response model, security metadata, error codes, SSE docs | all 115 current operations accounted for; removals/version changes reviewed |
| Provider adapter fixtures | HTTPX MockTransport / fake CLI | payload/auth, exact status handling, Retry-After, malformed JSON/SSE, empty/garbled results, streaming cancellation | no raw secrets/body leak; no double retry; one valid answer marks VERIFIED |
| Live provider tests | separately opted in, protected credentials | actual auth, model availability, chat, usage, fallback/quota/network evidence | non-sensitive prompt, user consent, limited call count, separate report; do not run in standard CI |
| Router resilience | fake deterministic providers / clock | candidate ordering, fallback, circuit, cooldown persistence, Retry-After, attempts/deadline | maximum total attempts fixed; auth/policy no retry; cooldown prevents burst; after restart expiry correct |
| Frontend unit/component | Vitest + Testing Library | API state rendering, RTL, keyboard, errors, approvals, nav, terminal controls | no unhandled rejections; all states represented; 3 primary nav items; real API wrappers mocked completely |
| Static frontend | `tsc`, ESLint, Vite build | types, lint, packaged PWA assets | all pass; bundle warning tracked; service worker cannot serve stale API/UI contract |
| Browser E2E | optional Playwright | real navigation, session pairing, chat UI, SSE, workspace to incident deep link | desktop and mobile viewport; use deterministic local fake provider and a separate consented live lane |
| Android instrumentation | AndroidX runner / emulator | WebView loopback, runtime lifecycle, permission dialogs, process restart, offline page, FGS | actual target SDK and API 35+/Android 16 image; assert no second DB/runtime takeover |
| APK build/install | `android/build_apk.sh`, `verify_apk.sh --require-runtime`, signing checks | contents/runtime manifest/version/signature/update compatibility | build product bundle from exact revision, expected signer, install-over-existing, data preservation |
| Device acceptance | Android 16 / HyperOS / non-root owner phone | cold start, lifecycle, network, keyboard/RTL, actual providers, manual permission | user confirms installation/provider tests; collect redacted logs, never claim device verification remotely |

## Real user journey matrix

| Journey | Automated verification | Live/local verification | Pass condition |
|---|---|---|---|
| Start app | runtime state machine, offline bootstrap, web health tests | Android cold start + process identity | single expected runtime, API state honest, no duplicate DB |
| Pair/authenticate | pairing/handoff, CSRF, trusted reentry, expiry/logout tests | WebView cookie/session after app restart | user authenticated, writes CSRF protected, no token exposed |
| Persian message → real model answer | mission integration against deterministic fake adapter; parser/RTL tests | explicit opted-in real provider call on user network | valid Persian response, correct selected/actual model, status and evidence timestamp |
| Change provider | credential save/no echo/config/schema tests | owner enters key then verifies actual completion | credential stored safely; auth vs inference distinguished; no key shown |
| Fallback | fake sequence 429/auth/404/empty/transient + success | optional live after no-credit/policy scenario only if consented | fallback reason/provider evidence; no retry storm or false success |
| Run agent/tool | orchestration and typed tool schema tests | actual harmless READ action, then approval fixture | tool call only from registered schema; no arbitrary shell by model |
| Request permission | permission grant/deny/revoke and approval replay tests | owner interacts with Termux/Shizuku/OS dialog | OS grant and app consent shown independently; denied state blocks action |
| Workspace access | traversal/symlink/read/write temp fixture | inspect actual app workspace after explicit consent | same canonical root for file tools/shell/PTy; no source/home escape |
| Terminal | PTY lifecycle/input/resize/SSE/reconnect/interrupt tests | start harmless command in real app, interrupt and close | real output/exit code; bounded process; approval semantics visible |
| Diagnostics/reproduce | deterministic injected fault -> incident + evidence | reproduce one controlled provider/runtime fault | measured symptom linked to request/trace, hypothesis not mislabeled confirmed |
| Safe recovery | precondition/snapshot/approval/rollback failure tests | owner approves a reversible config repair in backup copy | targeted regression + re-probe pass; rollback recorded |
| App process recovery | runtime controller restart caps/unit tests | background/foreground/force-stop and reopen on device | bounded recoverable behavior; no unknown process kill; owner stop respected |

## Provider fault-injection matrix

1. Empty registry / missing credential → `NOT_TESTED` or `BLOCKED`, no fake default.
2. Malformed credentials: HTTP 401 and provider-specific 403 → `AUTH_FAILED` only when evidence supports auth; no retry same route.
3. 403 policy/region text vs opaque 403 → separate `policy_blocked`, `region_blocked`, `unclassified_403`.
4. 402 / credit exhausted → quota/billing state, not invalid secret.
5. 429 with numeric or HTTP-date `Retry-After`, missing/huge Retry-After → clamp, cool down, no immediate repeated probes.
6. 404 model removed → one catalog refresh; avoid retry old route indefinitely.
7. timeout/connect reset/5xx → bounded retry if budget/time remains then fallback.
8. HTTP 200 empty/malformed JSON, empty choice, unreadable glyphs → invalid response; fall back without showing fabricated answer.
9. SSE malformed, partial JSON, duplicate deltas, finish reason, usage-only final chunk, disconnect/cancel → no lost/corrupted text and prompt process cancellation.
10. Nested LiteLLM retries/fallback → instrument total attempts across layers; never silently multiply XGPT attempts by proxy attempts.
11. OpenCode CLI not installed, auth missing, free limit, policy/region block, noisy stderr, timeout, empty result → safe typed failure, no raw output or secret in user message.

## Security test requirements

- Fuzz route path ids, message sizes, JSON depth, model names and `Retry-After` values within bounded tests.
- Try shell metacharacters only against fake/harmless test handlers; no destructive host commands.
- Traversal + symlink swap races for workspace; resolved path must stay inside root.
- CSRF absent/mismatch, origin mismatch, expired session, cross-session conversation/mission/PTY, approval replay/params mismatch, pairing brute-force throttling.
- Secret scans over captured logs/errors, UI snapshots, OpenAPI, build artifacts and evidence fixtures; never scan or print actual owner secret values in shared output.
- Request size/rate/concurrency and SSE stream max-duration/cancel tests.
- No raw process environment, absolute private data paths, SQL body or Python stack trace to unauthenticated client.

## Required next commands / gates

After the test fixture and lint-only defects are repaired (in a separately approved implementation task):

```bash
cd Core
.venv/bin/python -m ruff check xgpt_os tests ../Installer.py ../request.py
.venv/bin/python -m pytest tests/test_opencode_bridge.py tests/test_provider_cooldowns.py tests/test_config_provider.py tests/test_gateway.py tests/test_unified_gateway.py tests/test_local_bridge.py -q
.venv/bin/python -m pytest --durations=30 -q
npm run typecheck && npm run lint && npm test && npm run build
```

The full-suite command needs a per-test diagnosis and a suitable runtime budget. Do not hide a slow/failing test by raising CI timeout indefinitely. Put real external provider probes in an explicit `live-provider` profile and Android tests in a separately labeled lane.

## Local OpenCode/owner verification handoff

OpenCode on the owner's actual Termux/Ubuntu setup should run the Android/API test and live provider matrix only with explicit owner consent. Capture `Xgpt --version`, `git rev-parse HEAD`, `git status`, service/process identity, health status, provider IDs/model IDs/key-presence only, OpenCode binary/version/config path/auth-present flag, LiteLLM service version/listener/model aliases, and Android OS/build/app version. Never capture token contents, full environment, prompt, personal paths/file contents, or unredacted server logs. The local report must label absent tools/device as `BLOCKED`, not PASS.
