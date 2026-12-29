# XGPT Runtime & Core Integration

This document describes how XGPT detects its local runtime, how the CLI, API,
service supervisor, and dashboard stay in sync, and how to operate them safely.

## Single command surface

Every entry point now executes the same launcher:

| Entry point | Delegates to |
| --- | --- |
| `Xgpt …` / `xgpt …` | `xgpt_os.launcher:main` |
| `python -m xgpt_os …` | `xgpt_os.launcher:main` |
| `python request.py …` | `xgpt_os.launcher:main` (`run → serve`) |
| runit service `xgpt` | `Xgpt serve` → `xgpt_os.server.run_server` |

`xgpt_os/server.py` is the only place that starts Uvicorn, and it loads
`Core/.env` before reading settings, so foreground, daemon, and service modes
all see identical provider/gateway configuration.

## Precise runtime detection (`xgpt_os/runtime.py`)

Detection reconciles four independent sources instead of trusting one:

1. **API self-report** — `GET /api/v1/health` now returns `pid`,
   `uptime_seconds`, `started_at`, `mode`, and `supervisor`.
2. **Supervisor state** — runit (`sv status xgpt`), systemd, or launchd.
3. **PID artifact** — `Core/.xgpt-runtime.pid`, validated against `/proc`.
4. **Port probe** — a TCP connect to the configured loopback port.

A PID is only accepted when the process is alive **and** its command line
belongs to an XGPT runtime (`xgpt_os … serve/launcher`). This prevents a
recycled PID from being treated as the runtime or being killed by `Xgpt stop`.

The command line must also belong to an interpreter or the XGPT binary:
a shell or text tool whose *arguments* merely mention `xgpt_os` or
`launcher` (for example `zsh -c 'grep -n xgpt_os launcher.py'`) is never
treated as the runtime, so a recycled PID cannot be signalled by
`Xgpt stop`/`Xgpt restart`.

Reconciled states:

| State | Meaning |
| --- | --- |
| `RUNNING` | API answered `ok`. |
| `DEGRADED` | API answered but reports a problem. |
| `STARTING` | Supervisor says running, no API process found yet. |
| `STALE` | An XGPT process is alive but its API is not responding. |
| `FOREIGN` | The port is open but did not answer as an XGPT API. |
| `STOPPED` | No runtime, no listener. |

Modes: `service` (supervisor-owned), `daemon` (background PID file),
`foreground`, `external`, `none`.

`GET /api/v1/runtime` (authenticated) returns the full reconciled view,
including `warnings` and `stale_artifacts`. `/api/v1/system` embeds the same
view under `runtime`.

`/api/v1/system` reports derived state, not literals: `api.state` is `SERVING`
with `origin_policy` read from the live settings, `supervisor.state` is `RUNNING`
or `IDLE` from the real in-process task registry (`active_tasks`), and `policy`
reports the number of registered gateway actions.

## Startup side effects

Two startup tasks are enhancements, never correctness gates, and both are
explicitly controllable:

| Variable | Default | Effect |
| --- | --- | --- |
| `XGPT_CATALOG_REFRESH_ON_START` | `1` | Probe provider catalogs once at startup (20 s budget). |
| `XGPT_STARTUP_CAPABILITY_PROBE` | `1` | Run the real Termux/Shizuku capability check and the 300 s self-heal watcher. Costs real device probes on every start, so tests and CI set `0`. |

Neither task can fail startup: the app logs a warning and the dashboard falls
back to on-demand checks.

## Supervisor-aware lifecycle

* `Xgpt stop` asks the supervisor to stop first (`sv down xgpt`), then signals
  the process only if it is still an XGPT process. This avoids runit instantly
  respawning a killed process.
* `Xgpt restart` uses `sv restart xgpt` when the service is running, waits for
  health, and only then reports success. Otherwise it falls back to the normal
  stop/start path.
* `Xgpt status` / `Xgpt doctor` print state, mode, PID, uptime, supervisor,
  port ownership, and any stale PID artifacts.

## Dashboard

The sidebar/mobile drawer runtime card and the Project view now show the
reconciled runtime mode, PID, uptime, and warning count from `/api/v1/system`.
The frontend types live in `frontend/src/api.ts` (`RuntimeHealth`,
`RuntimeInfo`).

## Interactive terminal (human PTY)

The Terminal tab's shell is a real pseudo-terminal, not a one-shot command box.
It is the *human* path and is deliberately separate from the model path.

- `POST /api/v1/shell/sessions` opens one PTY in `data_dir/shell-workspace`
  with the same shell binary and the same scrubbed environment as the model
  path. The response carries the session id, pid, cwd, size and liveness.
- `GET /api/v1/shell/sessions/{id}/stream?cursor=N` is a bounded SSE stream
  (25 s by default). Output is JSON-escaped, so ANSI sequences and UTF-8 survive
  intact; the client reconnects with the last byte cursor. A 256 KiB ring
  buffer bounds memory and reports `reset: true` when a cursor falls out.
- `POST /api/v1/shell/sessions/{id}/input` writes raw UTF-8 bytes. Ctrl+C is a
  literal `\x03` byte, which the tty line discipline turns into SIGINT for the
  foreground process group.
- `POST /api/v1/shell/sessions/{id}/resize` applies `TIOCSWINSZ`;
  `DELETE /api/v1/shell/sessions/{id}` closes the session (SIGHUP, then
  SIGTERM, then SIGKILL if needed).
- `GET /api/v1/shell/sessions` lists live and recently finished sessions with
  their real exit code (signal deaths are reported as `128 + signum`).

Limits: at most 4 live sessions, 30 minutes of input idle, 4 hours absolute
lifetime; finished sessions are retained for 5 minutes so their last output
and exit code remain readable.

Two independent gates:

| Gate | Default | Controls |
|---|---|---|
| `XGPT_ENABLE_TERMINAL_SESSIONS` | `1` | the authenticated human PTY |
| `XGPT_ENABLE_SHELL_EXEC` | `1` on Termux, `0` elsewhere | the model's policy-gated `termux.shell.exec` |

The model has no registered action for PTY sessions: it cannot type into the
user's terminal or read its output. Enabling the human terminal never widens
the model's authority, and `advanced_shizuku` in the capsule only affects the
model shell. Both paths still share one workspace, one shell binary and the
same `_safe_env` scrub (keys containing `KEY`, `TOKEN`, `SECRET`, `XGPT_`,
`DSN`, `AUTH`, … are removed).

On the capsule, `standalone.py` seeds `shell-workspace` once from the shipped
`app/project.tar.gz` (about 1.4 MB, secret-free). Extraction uses
`filter="data"` and never overwrites an existing workspace, so the terminal
opens on a real project instead of an empty directory.

## Safety invariants

* Runtime detection never sends secrets anywhere; it only inspects local
  process state and the loopback API.
* `Xgpt stop` will never signal a PID that is not an XGPT runtime.
* The API remains loopback-only; no public binding is introduced.
* Provider credentials stay in `Core/.env` / the service environment and are
  never exposed through health/runtime endpoints.

## Rollback

The changes are additive. To revert:

```sh
git checkout -- Core/xgpt_os/launcher.py Core/xgpt_os/app.py \
  Core/xgpt_os/api/routes/ Core/xgpt_os/__main__.py request.py \
  Core/frontend/src/App.tsx Core/frontend/src/api.ts
git revert <commit-sha>   # never `rm` Core/xgpt_os/server.py or
                          # runtime.py: server.py is a canonical entry
                          # point (AGENTS.md §3) and test_runtime.py is
                          # its regression gate
sv restart xgpt
```
