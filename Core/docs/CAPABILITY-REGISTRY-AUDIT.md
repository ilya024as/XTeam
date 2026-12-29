# CAPABILITY REGISTRY AUDIT — XGPT OS

Date: 2026-12-16. Sources: `Core/xgpt_os/device/registry.py`,
`Core/xgpt_os/device/actions.py`, `Core/xgpt_os/api/routes/capabilities.py`,
`Core/xgpt_os/app.py`, `Core/xgpt_os/core/intent.py`, `core/policy.py`,
`core/orchestrator.py`, frontend `capabilitiesView.tsx` /
`capabilityEvidence.ts`, `capabilitiesView.test.tsx`.

## 1. Registry model

- `CapabilityRegistry` holds 21 capability definitions
  (`registry.py` IDs), each with probe kind/transport and honest states:
  `AVAILABLE`, `CONNECTED`, `PERMISSION_REQUIRED`, `NOT_CONFIGURED`,
  `UNSUPPORTED`, `DISCONNECTED`, `BLOCKED_BY_SYSTEM`, `NOT_INSTALLED`,
  `DEGRADED`, `UNKNOWN`.
- Probes dispatch through three device providers registered in `app.py:214-216`:
  `native_termux`, `termux_api`, `shizuku_rish`.
- API (`api/routes/capabilities.py`):
  - `GET /api/v1/capabilities` (session required) → list.
  - `GET /api/v1/device/providers`, `POST /api/v1/device/providers/refresh`
    (session required; refresh with backoff `force=True`).
  - `POST /api/v1/capabilities/{id}/check` → runs probe, writes
    `capability_checks` + audit (`probe_refused` recorded as DENY).
  - `POST /api/v1/capabilities/{id}/remediate` → **read-only re-probe only**;
    never mutates device. Doze allowlist changes only through typed action
    `shizuku.doze.whitelist` via ExecutionGateway + one-time approval.
- Capability checks are evidence; model prose never sets `verified=True`
  (`core/orchestrator.py`). UI must show evidence/unknown honestly
  (`capabilityEvidence.ts` + tests).

## 2. Capability inventory (21 IDs, authoritative from `registry.py`)

Termux host (2):
`termux.runtime`, `termux.storage`.

Termux:API reads/tools (12):
`termux_api.battery.read`, `termux_api.wifi.read`, `termux_api.audio.read`,
`termux_api.clipboard`, `termux_api.feedback`, `termux_api.telephony.read`,
`termux_api.location.read`, `termux_api.camera.info`,
`termux_api.sensors.read`, `termux_api.notifications.read`,
`termux_api.storage.read`, `termux_api.torch.capability`.

Shizuku bridge (1): `termux.shizuku`.

Shizuku probes/capabilities (6):
`shizuku.device.info`, `shizuku.screen.state`, `shizuku.battery`,
`shizuku.storage`, `shizuku.network`, `shizuku.doze.whitelist`.

Total: 2 + 12 + 1 + 6 = 21 definitions (verified by extracting `"id": "..."`
from `registry.py`).

## 3. Truth table (evidence status)

Statuses below are about the audit/evidence, not a fresh device probe (none was
run in this read-only pass). Device probe results must come from real
`check` calls.

| Area | Source wired? | Approval-gated mutation? | APK bundled behavior | Verification status |
| --- | --- | --- | --- | --- |
| `termux.runtime` / `termux.storage` | Yes | No | Should report capsule/private state rather than pretending host; relies on `XGPT_CAPSULE=1` handling | Needs device/mirror evidence for capsule state |
| `termux_api.*` (12 IDs) | Yes, registered when `enable_termux_actions` | Reads only; tools go via gateway/policy | Termux:API absent in bundled-only install → must be `NOT_INSTALLED`/`UNSUPPORTED`, no fake | Source-level only |
| `termux.shizuku` | Yes | No (presence probe) | Only `AVAILABLE` if owner has rish configured | Source-level only |
| `shizuku.*` probes | Yes | Read-only | Absent Shizuku → `PERMISSION_REQUIRED`/`UNKNOWN` | Source-level only |
| `shizuku.doze.whitelist` | Yes, typed action + `register_shizuku_doze_action` registered even when Termux actions flag off (`app.py` comment) | Yes: one-time approval, operation-bound | Must stay blocked without Shizuku/approval | Source-level only; action tests exist? check registry |
| Typed actions/tools | `device/actions.py`, `core/tools.py`, `workspace_tools`, `repository_reader`, memory actions, UI actions registered in `app.py` | Yes, via ExecutionGateway + PolicyEngine + ApprovalManager | Same | Prior backend targeted tests passed (record in log) |

## 4. Action & intent coverage (device-facing)

`core/intent.py` defines intents incl. `device.diagnose`, `device.inspect`,
`device.optimize`, `terminal.profile.optimize`, `terminal.profile.audit`,
`assistant.introduce`, `device.capabilities`, `self.access`,
`self.engineering`, `project.audit`, `memory.save`, `memory.update`, and more.
`device.optimize` references typed action `shizuku.doze.whitelist`
(`intent.py:440`); `terminal.profile.*` references backup/rollback actions.
`WorkspacePanel` / `TerminalPanel` / `StudioPanel` / `EnvironmentPanel` /
`SystemPanel` / `GatewaysPanel` surface these in frontend with tests
(14 panel test files + `capabilitiesView.test.tsx`).

## 5. Gaps and risks

1. **Registry count drift in docs**: some reports claim a different count
   (21 is authoritative from `registry.py`). Any doc claiming "all capabilities
   verified on device" without per-ID check evidence violates I10 (no fake
   status). Add a generated inventory test/table.
2. **No APK-mode-specific probe story confirmed**: `termux.*` capability
   probes in bundled mode need explicit capsule semantics so the UI does not
   present Termux APIs as available when only the APK runtime exists. Source
   changes need device/mirror test evidence.
3. **Provider health coupling**: `DeviceProviders.refresh_all(force=True)` is
   session-protected, but needs rate-limit/backoff verification under repeated
   UI refresh (frontend timer) to avoid probe storms.
4. **Remediation clarity**: `remediate` is read-only and the UI must not imply
   it fixes anything except in the typed-approval path; tests cover some of
   this (`capabilitiesView.test.tsx`) but a backend route test asserting no
   device mutation on remediate is required.
5. **Shizuku/rish dependency isolation**: `register_shizuku_doze_action` is
   registered unconditionally; confirm the action refuses cleanly when rish is
   missing and never leaks command output with secrets (I7/I11).
6. **Bundle/registry sync**: embedded `runtime.zip` (Dec 13) contains an older
   `xgpt_os` snapshot; any capability changes since then are absent from the
   APK. Rebuild bundle only after approval and verify traceability stamp.
