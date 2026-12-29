# XGPT OS — the single-system contract

Owner requirement (2026-12-12): **one repository, one workspace, one app, one
runtime, one gateway.** This page is the short contract; each claim names the
mechanism that enforces it and the evidence that was actually observed.

## 1. One repository

| Fact | Mechanism | Evidence |
|---|---|---|
| One root | `git rev-parse --show-toplevel` | `/data/data/com.termux/files/home/work/XGPT-audit` |
| One remote history | `origin` → `https://github.com/Ily024/XGPT.git` | `git remote -v` |
| One working tree in use | `git worktree list` | the audit root (a detached `silent-harbor` worktree under the agent's cache is not part of the product) |
| No vendored binaries at the root | `git ls-files` | the 3.6 MB `shizuku-13.7.0-thedjchi` was moved to `~/work/artifacts/` with its `.md5` and untracked |

Only `Core/` (Python + React) and `android/` (capsule) live in the tree. Dist
and build outputs are ignored: `/Core/frontend/dist/`, `android/app/build/`,
`*.keystore`.

## 2. One workspace

- Backend: `Core/xgpt_os` (single package, single `create_app()`).
- Frontend: `Core/frontend` only — one `package.json` for the UI
  (`@xgpt/os-web`), one Vite config, one `dist`. `Core/package.json` is only the
  npm workspace root that proxies scripts; it declares no second app.
- Runtime data: one directory, `~/.local/share/xgpt-os` (`XGPT_DATA_DIR`).
- Tests: `Core/tests` (pytest) and `Core/frontend/src/*.test.ts(x)` (vitest).

## 3. One app

- One Android application id: `com.xgpt.os`, one `AndroidManifest.xml`
  (`android/app/src/main/AndroidManifest.xml`).
- The capsule is a **view**: a WebView on `127.0.0.1:41813`, never a second
  backend, database or UI.
- One dashboard build: `Core/frontend/dist`, stamped by
  `Core/frontend/scripts/stamp-build.mjs` with a SHA-256 over `src/**`;
  `runtime_truth.deploy_findings` fails when the stamp and the sources differ.

## 4. One runtime

- One default port: `xgpt_os.config.CANONICAL_PORT = 41813`, read through
  `canonical_port()` / `canonical_base_url()`.
- No module keeps a private copy. The update engine, the terminal welcome line
  and the self-engineering report all resolve the address from that one source,
  so `XGPT_PORT` moves the whole system together.
- The capsule adopts the canonical runtime when it is healthy (HTTP 200 **and**
  body `"service":"xgpt-os"`, `"status":"ok"`), stops its own child and deletes
  its pid file. A duplicate backend is therefore impossible by construction:
  measured after install, `41813=200` and `41814=000`.
- Enforced by `tests/test_single_runtime_identity.py` (address, fallback,
  derived consumers, no stray literal, truthful report) and
  `tests/test_capsule_canonical_runtime.py`.

## 5. One gateway

- `core/policy.py: ExecutionGateway` is the **only** mutation path: typed
  actions, approval bound to action id + params, single use.
- `core/gateway.py: UnifiedGateway` is the **single front door** the routes use;
  it holds no policy and no state of its own, it delegates. `core/provenance.py`
  records that design, and `tests/test_unified_gateway.py` locks it.
- `providers/router.py: ModelRouter` remains the provider authority — one place
  that decides which model may answer, with live state instead of claims.
- Nothing may execute outside that chain. `tests/test_device_security_invariants.py`
  and `tests/test_policy.py` fail if a new path tries to.

## What is *not* yet single (honest list)

1. **Device/OS mutations** still reach `subprocess` in several modules
   (`M.4` closure is planned). The gateway governs typed actions; the closure
   test does not exist yet.
2. **Android tests** are source-level on this device: no Gradle/`android.jar`
   at test time, so `RuntimeInstaller` decisions are reviewed, not unit-tested.
3. **Two Linux execution strategies** remain open (`N.4`): Termux-native vs a
   capsule-owned VM. That is a product decision (`BLOCK-17`), not a hidden
   second runtime.
4. **A second checkout** exists only as an agent worktree under
   `~/.local/share/opencode/worktree/`; it is disposable and not built or
   served. Remove it if it is not in use.

## Verification commands

```bash
# one gateway / one policy
cd Core && .venv/bin/python -m pytest tests/test_policy.py tests/test_approval_flow.py \
  tests/test_device_security_invariants.py tests/test_unified_gateway.py -q

# one runtime address
cd Core && .venv/bin/python -m pytest tests/test_single_runtime_identity.py -q

# one app / one capsule runtime
cd Core && .venv/bin/python -m pytest tests/test_capsule_canonical_runtime.py -q
cd Core && PYTHONPATH=. python3 scripts/xgpt_runtime_verify.py --base http://127.0.0.1:41813

# one dashboard build
cd Core/frontend && npm test && npm run lint && npm run typecheck && npm run build
```
