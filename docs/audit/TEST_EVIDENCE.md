# Test Evidence (this milestone)

Every row records what was actually run, with the command, exit code, and observed result. Nothing is pre-filled. A result is valid only for the commit it was run against: the commits in this milestone are listed in section 5.

Status meanings: **PASS** (observed, expected result), **FAIL** (observed failure or the capability does not exist yet), **BLOCKED** (cannot be run in this Arena sandbox; a device-side script is supplied where the test is device-bound).

## 1. Environment of the runs

- Arena sandbox: `x86_64`, Debian GNU/Linux 12 (bookworm), Node 22.22.3, npm 10.9.8, Python 3.11.2, Git 2.39.5.
- Backend venv: `Core/.venv` (created here; git-ignored), `pip install -e ".[dev]"`.
- Target device (POCO X7 Pro, Debian 13 ARM64, Node 20.19.2, Python 3.13.5): **not available in this sandbox. No result below comes from the device.**

## 2. Commands run and their exit codes

| Run ID | Command (working directory) | Exit | Observed |
|---|---|---|---|
| R-01 | `python3 -m unittest discover -s tests/unit` (repo root) | 0 | `Ran 15 tests … OK` |
| R-02 | `pytest tests/test_persian_mission_cases.py tests/test_project_layout.py` (`Core/`) | 0 | `6 passed, 3 xfailed` |
| R-03 | `pytest tests/` (`Core/`), single process, first attempt | killed | stalled at ~25 % twice; not a verdict (see §4) |
| R-04 | per-file loop: `pytest tests/test_<file>.py` for each of the 111 modules, 150 s timeout each (`Core/`) | per file | **110 files exit 0; 1 file exit 1 (`test_project_layout.py`), fixed in C-4 and rerun exit 0 (R-02)**. No timeouts. |
| R-05 | `pytest tests/ --collect-only` (`Core/`) | 0 | `1211 tests collected` |
| R-06 | `ruff check xgpt_os tests ../Installer.py ../request.py` (`Core/`, the CI lint command, ruff from the venv) | 1 | one pre-existing `I001` import-order finding in `xgpt_os/api/routes/local_bridge.py:14`; not touched by this milestone |
| R-07 | `pyflakes tests/unit` and `ruff check tests/test_persian_mission_cases.py` | 0 | clean |
| R-08 | `git diff --check` (repo root) | 0 | clean |
| R-09 | `bash scripts/bootstrap/preflight.sh --workspace <tmp>` (real host, read-only) | 1 | `preflight: blocked` — `architecture: found x86_64, expected aarch64`; `os: Debian 12` (warning) |
| R-10 | `bash tests/device/preflight-on-device.sh` (sandbox, **not the device**) | 1 | `FAIL arm64-architecture`, `FAIL debian-13-identity` — the correct answer for this sandbox |

Exit code 1 for R-06, R-09 and R-10 is the correct, honest result for those checks and is reported as such.

## 3. Acceptance matrix (the 34 items from the mission)

Test IDs are `T-01` … `T-34` in the mission's order. "Command / device script" gives the command that exists today, or the script that must be run on the device.

| ID | Test | Command / device script | Expected | Actual | Exit | Evidence | Status |
|---|---|---|---|---|---|---|---|
| T-01 | Repository integrity | R-02, R-04, R-08 | all tests run and pass; no whitespace errors | 110/111 module runs exit 0 before fix; layout guard fixed and rerun exit 0; `diff --check` clean | 0 | R-02, R-04, R-08 | **PASS** |
| T-02 | Workspace ownership | — (installer not written) | installer creates only owned paths | not implemented | — | — | **FAIL** (not implemented, M2) |
| T-03 | ARM64 detection | `tests/unit` (fake `aarch64` and `x86_64`) + `tests/device/preflight-on-device.sh` on device | PASS on POCO | logic PASS (R-01); real host sandbox x86_64 correctly FAIL (R-10) | 0 / 1 | R-01, R-10 | **BLOCKED** (device run) — logic PASS |
| T-04 | OpenCode binary verification | — | version and checksum verified | not implemented; `Core/xgpt_os/opencode.py` probes only `which` | — | — | **FAIL** (not implemented, M3) |
| T-05 | OpenCode startup | device | engine starts with XGPT config | no managed engine yet | — | — | **BLOCKED** (device, M3) |
| T-06 | FreeToken installation | — | pinned commit installed, `npm ci` ok | not started | — | — | **FAIL** (not started, M4) |
| T-07 | FreeToken dashboard | — | HTTP 200 on loopback | not started | — | — | **FAIL** (not started, M4) |
| T-08 | FreeToken API health | — | health endpoint 200 | not started | — | — | **FAIL** (not started, M4) |
| T-09 | FreeToken models | — | model list returned | not started | — | — | **FAIL** (not started, M4) |
| T-10 | Real text generation | — | non-empty answer from a real provider | no gateway, no credentials | — | — | **BLOCKED** (needs provider keys, M5) |
| T-11 | AutoSmart routing | — | `auto-smart` answered; actual model recorded | not implemented | — | — | **FAIL** (not implemented, M5/M6) |
| T-12 | AutoFast routing | — | `auto-fast` answered | not implemented | — | — | **FAIL** (not implemented, M5/M6) |
| T-13 | OpenCode-to-FreeToken integration | — | OpenCode reaches FreeToken with the file-referenced token | not started | — | — | **FAIL** (not started, M5) |
| T-14 | Streaming | — | streamed tokens arrive incrementally | requires a running gateway | — | — | **BLOCKED** (M5) |
| T-15 | Tool calling | — | real tool call and tool result round trip | requires a running gateway and a tool-capable model | — | — | **BLOCKED** (M5) |
| T-16 | Persian conversation | — | Persian answer from a real model | requires a running model | — | — | **BLOCKED** (M5) |
| T-17 | Persian intent parsing | R-02 (`Core/tests/test_persian_mission_cases.py`) | all 7 mission examples correct | **4 pass, 3 known defects** (F-INTENT-2 "do not touch" → `tool.run`; F-INTENT-3 "without deleting" → `filesystem.delete`; F-INTENT-4 no model switch) | 0 (xfail) | R-02 | **FAIL** |
| T-18 | Multi-step task planning | — | plan with steps, scopes, approvals | no planner module | — | — | **FAIL** (not implemented, M7) |
| T-19 | MCP discovery | — | registered server lists tools | no MCP subsystem (F-MCP-1) | — | — | **FAIL** (not implemented, M8) |
| T-20 | MCP invocation | — | a registered tool runs via the gateway | no MCP subsystem | — | — | **FAIL** (not implemented, M8) |
| T-21 | Shizuku diagnostics | `tests/device/` (to be written, M8) | binder, permission, API state reported | not run on device | — | — | **BLOCKED** (device) |
| T-22 | ADB diagnostics | `tests/device/` (to be written, M8) | adb availability and read-only probe | not run on device | — | — | **BLOCKED** (device) |
| T-23 | Terminal startup | device (Termux + Debian) | terminal opens, shell responds | not run on device | — | — | **BLOCKED** (device, M8) |
| T-24 | Terminal RTL/font rendering | device | Persian renders correctly with Vazirmatn | not run on device; font stack present (`styles.css:3`) | — | — | **BLOCKED** (device, M8) |
| T-25 | Runtime start | device / sandbox after M9 | `start` reaches ready (health probe) | runtime manager not consolidated (F-RUNTIME-1) | — | — | **BLOCKED** (M9) |
| T-26 | Runtime stop | as T-25 | `stop` ends the process and the port | as above | — | — | **BLOCKED** (M9) |
| T-27 | Runtime restart | as T-25 | `restart` returns to ready | as above | — | — | **BLOCKED** (M9) |
| T-28 | Dashboard control | device browser | start/stop from the dashboard shows real state | not run | — | — | **BLOCKED** (device, M9) |
| T-29 | Crash recovery | — | killed child is restarted and reported | no unified recovery controller | — | — | **FAIL** (not implemented, M9) |
| T-30 | Safe repair | — | bounded attempts, backup, verify, rollback | not implemented as a loop | — | — | **FAIL** (not implemented, M9) |
| T-31 | Backup | — | `backup-xgpt.sh` creates a verified backup | script not written; existing `launcher.py:_cmd_backup` not exercised here | — | — | **FAIL** (not implemented, M2) |
| T-32 | Rollback | — | manifest-driven rollback restores files | not implemented | — | — | **FAIL** (not implemented, M2/M3) |
| T-33 | Secret redaction | — | no secret value in logs/reports | mission-level test not written; the existing backend modules pass (R-04) but none is a redaction-specific acceptance test | — | R-04 | **FAIL** (acceptance test missing, M2) |
| T-34 | Workspace preservation | R-01 (`test_existing_installation_is_reported_not_touched`, `test_run_creates_only_the_requested_report`) | existing files and dirs unchanged by preflight | PASS for the preflight; installer-level test pending (M2) | 0 | R-01 | **PASS** (preflight scope) |

Summary: **PASS 2** (T-01, T-34 preflight scope); **BLOCKED 14** (device-bound, needs provider credentials, or a later milestone; T-03 has its logic PASS in R-01); **FAIL 18** (not implemented, or a known defect). The FAIL count is the true size of the remaining work.

## 4. Known issues in the test run itself

- **R-03 stall:** the single-process `pytest tests/` run stalled twice (at ~25 % and ~53 % progress) and was stopped. Every module completed within its own 150 s limit when run per file (R-04). The cause is not identified. Cross-module interaction, or one test waiting on network I/O while others hold a resource, is a possibility that has not been excluded. This must be investigated in M2 before a full-suite verdict is claimed.
- **R-06 pre-existing lint error:** `xgpt_os/api/routes/local_bridge.py` import order. Not introduced here and not fixed here (it is outside this milestone's scope).
- **Layout guard:** `Core/tests/test_project_layout.py` required an explicit approval for root `docs/`, `scripts/`, `tests/`. Approved in commit `83392fb` with the reason in the code comment.

## 5. Commits covered by this evidence

| Commit | Content |
|---|---|
| `239e4ee` | read-only preflight gate and its unit tests |
| `4a73713` | Persian mission acceptance tests with strict known-defect markers |
| `83392fb` | approve root `docs/`, `scripts/`, `tests/` in the layout guard |
| (this milestone, final) | `observed` block in the preflight report, device-side preflight script, and these documents |

R-04 ran on the tree at `4a73713` (before `83392fb`); its one failure, `test_project_layout.py`, passes after `83392fb` (R-02). R-01, R-09 and R-10 were rerun after the final preflight change that added the `observed` block.

## 6. Device-side scripts that must be run on the POCO

| Script | Covers | Run on device | Current result |
|---|---|---|---|
| `tests/device/preflight-on-device.sh` | T-03 (ARM64), T-34 (non-destructive host check) | `bash tests/device/preflight-on-device.sh` | sandbox result only: FAIL (x86_64, Debian 12). Device result pending. |
| `tests/device/` (to be written in M8/M10) | T-21 Shizuku, T-22 ADB, T-23 terminal, T-24 Persian rendering, T-25–T-28 runtime and dashboard | — | not written yet |
