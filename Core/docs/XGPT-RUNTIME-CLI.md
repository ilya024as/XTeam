# Runtime inventory, code-free re-entry, and capsule integrity

Three bounded capabilities share one principle: **evidence first, mutation
last**. None of them creates a second backend, dashboard, runtime or credential.

## 1. `Xgpt runtime` — professional runtime inventory

```
Xgpt runtime                 # read-only inventory (default)
Xgpt runtime inventory       # explicit form
Xgpt runtime prune           # dry run: list extras, signal nothing
Xgpt runtime prune --apply   # remove ONLY verified extra XGPT runtimes
```

The output is rendered by `Core/xgpt_os/runtime_render.py` with the same
professional style as `Xupdate`: a banner, aligned label/value summary, a
column-aligned PID table and a one-line verdict. Colour is semantic — green
for `CANONICAL`, red for `EXTRA`/unhealthy, yellow for warnings — and is
auto-detected on a TTY (`NO_COLOR=1`, `TERM=dumb` or `XGPT_UPDATE_COLOR=0` keep
logs plain).

The inventory reports: health reachability, canonical PID/version/commit/mode,
supervisor (`runit`/`systemd`/`launchd`) state, port 41813 status, and every PID
that passes `is_xgpt_process()` (identity **and** runtime token; shells, text
tools, recycled PIDs and anything merely mentioning `xgpt_os` are rejected).
Each PID is labelled `CANONICAL` or `EXTRA` with its `/proc` state, STOPPED flag
and redacted command line. A canonical PID that no longer resolves to an XGPT
process is reported as a warning, not silently trusted.

Prune is safe by construction:

- default is a **dry run**; `--apply` is explicit approval;
- a PID is only signalled if it is not canonical **and** still passes
  `is_xgpt_process()` at mutation time (recycled PIDs are skipped);
- SIGTERM → bounded wait → SIGKILL only for verified XGPT PIDs; a SIGSTOP'd
  process is killed directly because SIGTERM stays queued;
- the supervisor PID, the healthy PID, and every foreign/unrelated process are
  never signalled; the PID artifact is cleared only after the operation;
- the command re-probes health and prints the remaining XGPT PIDs afterwards.

## 2. Code-free re-entry for an already-paired device

Two mechanisms, both keeping I8 intact.

**The same live session is transparently renewed** while it is still alive:

- `auth_status` and `require_session` call `security.maybe_renew_session()`;
- renewal happens only in the second half of the session lifetime, at most once
  per hour, and is hard-capped at 7 days from `created_at` (also enforced in
  SQL by `Database.renew_session`);
- the token hash, CSRF hash, HttpOnly/SameSite cookies, Host/Origin checks and
  ownership are unchanged — no new owner, no lost conversation, no JS-visible
  token, no weakening of I8;
- a session older than the absolute cap is never renewed.

**A trusted device credential re-mints the session** once the session is
actually gone (app closed longer than the 8 h TTL, runtime restart, expired
cookie):

- a login that proved ownership (pairing code or launcher handoff) also sets
  HttpOnly `xgpt_trusted` (path `/api/v1`, SameSite=Strict, 30-day sliding
  TTL, absolute one-year cap, at most 8 devices, newest kept);
- only its SHA-256 hash is stored, in `trusted-devices.json` (0600, atomic
  write, private state directory); the raw token exists solely in the cookie;
- `security.trusted_device_upgrade()` runs only when the session is absent,
  unknown or expired — an expired row is revoked on sight first — and mints a
  fresh short-lived session under the same rules; a repeat login from an
  already-trusted browser refreshes its own entry instead of creating a new
  one, so routine `Xgpt open` launches cannot evict another device's entry;
- writes still need a matching CSRF double-submit pair: the upgrade refuses a
  write whose pair does not match, and binds a matching pair into the new
  session, so the request that re-entered passes the identical check;
- logout revokes the credential it presented, so sign-out ends automatic
  re-entry; without the credential the pairing code is required exactly as
  before (a corrupt/unreadable device store fails closed);
- evidence: `tests/test_trusted_device.py`, `tests/test_security.py`.

This is deliberately narrower than a "remember me" token: it covers app
restarts and daily use on the paired device, and keeps auth strength intact.

## 3. Capsule build integrity — `android/verify_apk.sh`

`build_apk.sh` step 7 now runs an independent, read-only verifier with several
methods, each printing its own exit code and evidence:

1. file presence + byte count + SHA-256;
2. archive integrity (`unzip -t`);
3. `aapt dump badging` — package, versionCode/Name, minSdk/targetSdk,
   launchable activity (the identity an installer must parse);
4. `zipalign -c -p 4` — alignment;
5. `apksigner verify --print-certs` — signature and certificate digest;
6. read-only installed versionCode via `pm` (informational, never a build gate).

`Installer.py --install-app` additionally trusts the route-scoped `pm install`
`Success` line and verifies the installed versionCode against the manifest, so
a transient MIUI binder failure in `pm path` can no longer open a redundant
system-installer dialog that reports "There was a problem parsing the package".
