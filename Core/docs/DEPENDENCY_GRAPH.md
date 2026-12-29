# XGPT — Dependency Graph (Phase Zero)

## 1. Python package graph (`Core/xgpt_os/`, internal)

Edges derived from `from xgpt_os…` / `import xgpt_os…` statements (observed).

```
__main__ ─► launcher
request.py ─► launcher          (root, delegates)
server ─► config
app ─► api.routes, config, core.{autopilot,dashboard_health,diagnostics,intent,
        knowledge,memory,missions,orchestrator,policy,self_audit,self_engineering,tools},
        database, device.{registry,shell,terminal_intel,termux}, opencode,
        providers.{credentials,router}, runtime, security
api.routes ─► config, core.{git_sync,provenance,knowledge,memory,policy,project,tools},
        database, device.{permissions,pty_sessions,registry,shell,terminal_intel},
        providers.{templates,user_providers,credentials}, runtime, schemas, security, update_engine
core.missions ─► config, core.{autopilot,intent,memory,model_command,policy,tools},
        database, device.shell, providers.{base,router}, schemas, security
core.autopilot ─► config, core.{memory,policy,tools}, database, device.{registry,terminal_intel}
core.orchestrator ─► core.intent, device.registry
core.policy ─► database, schemas
core.memory ─► database, schemas, security, core.policy (register_memory_actions)
core.knowledge ─► database, security
core.tools ─► core.policy, device.terminal_intel, schemas
core.self_engineering ─► security (+ injected deps)
core.diagnostics / self_audit / dashboard_health ─► config, core.tools, database,
        device.*, providers.router, security
device.actions ─► core.policy, device.{shell,shizuku,termux}, schemas, security
device.registry ─► database, device.{evidence,permissions,shizuku,termux}
device.shell ─► config, database, device.pty_sessions, schemas, security
config ─► providers.{discovery,user_providers}
providers.router ─► config, providers.{base,catalog,cooldowns,deepseek_web,free_tier,
        health,openai_compatible,opencode_bridge,unorouter}
providers.{openai_compatible,opencode_bridge,unorouter,deepseek_web,free_tier,health}
        ─► providers.base (ChatMessage/CompletionResult/StreamEvent/ProviderFailure)
providers.credentials ─► config
security ─► config, database
database ─► (stdlib only)
schemas ─► _pydantic_compat
```

Layering is generally clean: `database` and `schemas` are leaves; `security`
depends only on `config`+`database`; `core.policy` depends only on
`database`+`schemas`. No cycles detected among these.

## 2. External Python dependencies

From `Core/pyproject.toml` `[project.dependencies]`:
`fastapi>=0.115,<1`, `httpx>=0.27,<1`, `python-dotenv>=1,<2`,
`uvicorn[standard]>=0.30,<1`.
Dev: `pytest`, `pytest-asyncio`, `pyflakes`, `ruff`.
No ORM, no vector DB, no task queue — SQLite + asyncio only.

## 3. Node / frontend graph

`Core/package.json`: `react@19.3.1`, `react-dom`, `@xterm/xterm`+`addon-fit`,
`framer-motion`, `clsx`, `date-fns`, `react-error-boundary`.
Dev: `vite@8.3.8`, `vitest@5.1.1`, `typescript@5.9.3`, `eslint@10.15.0`,
`@testing-library/react`, `jsdom`, `axe-core`, `@vitejs/plugin-react`.
Build: `tsc -b && vite build`.

## 4. Android / build graph

- `android/`: Gradle wrapper **8.10.2**, but **AGP is not used** —
  `build_apk.sh` hand-rolls aapt/javac/dx/zipalign/apksigner (no network).
  Input `android.jar` (platforms/android-35) + device `framework-res.apk`.
  Runtime bundle produced by `bundle_runtime.sh` (Python 3.14 + deps + backend +
  `frontend/dist` + project snapshot → `runtime.zip`).
- `Core/android-companion/`: **separate** Gradle project (AGP/Kotlin),
  `dev.rikka.shizuku:api:13.1.6`, `compileSdk 35`. Not referenced by
  `android/build_apk.sh`. `[UNCERTAIN]` build integration.
- `Installer.py`: orchestrates venv, `npm ci`, frontend build, launcher install,
  APK build/install (`--install-app`); many `subprocess` invocations.

## 5. Entrypoint → runtime convergence

```
Xgpt ─┐
python -m xgpt_os ─┼─► launcher.main ─► server.run_server ─► uvicorn("xgpt_os.app:app")
request.py ────────┘                         │
                                             └► app.create_app()
Android standalone.py ─► app.create_app(settings)  (same composition root)
```

**One Core, one composition root, one port (41813), one DB.** Verified.

*Prepared: 2026-12-08 · revision `b6429c15`.*
