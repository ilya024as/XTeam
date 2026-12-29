# XGPT Native App Plan — Kotlin standalone app, HTML dashboard retirement

**Date:** 2026-12-13 · **Status:** PLANNED (owner-directed; no native code written yet)
**Owner direction (normalized by `fa_intent.py`, SELFTEST_OK RC=0):** XGPT becomes a
real standalone native Android app built with Kotlin — not a web app and not the
current Java WebView capsule. The APK carries and manages its own runtime, every
XGPT capability (API, runtime, gateway, brain, memory, approvals, settings) is
reachable from the native UI, the current HTML dashboard is deleted at parity,
and the new UI/UX is a completely new professional AI-like experience (streaming,
calm effects, clear sectioning, Persian RTL), with bugs fixed and performance
upgraded along the way.

## 1. Current state (observed 2026-12-13, live repo main@705e5b9)

- `android/` capsule is **Java-only** (2,041 lines): `MainActivity.java` (WebView
  shell rendering `http://127.0.0.1:41813`), `RuntimeInstaller.java` (extracts the
  bundled Python runtime, adopts canonical 41813 first, falls back to 41814/41815),
  `XgptRuntimeService.java` (foreground service keeping the child alive),
  `SetupResultReceiver.java` (Termux RUN_COMMAND bridge).
- Build is hand-rolled (`build_apk.sh`: aapt → javac → dx → zipalign → apksigner)
  because `dl.google.com` is unreachable from this device. The Python interpreter
  ships as `lib/arm64-v8a/libxgptpython.so` and is started via the linker
  (Android 10+ W^X rule). Runtime bundle measured by the packaging audit:
  `runtime.zip` ~33 MB compressed / ~88 MB uncompressed (3,087 entries) with the
  same Core + built `frontend/dist` + a 1.75 MB `project.tar.gz` source snapshot
  inside; APK itself ~33 MB, arm64-only, V3-signed with the local debug key.
- Gradle files exist (`build.gradle.kts`, AGP 8.5.2, wrapper properties for
  Gradle 8.10.2) but there is **no `gradlew` script and no wrapper jar**, and the
  app module declares no Kotlin plugin, no Compose, Java 8 compatibility, and
  stale version data (`versionCode 104 / 0.3.4` in `app/build.gradle.kts` vs
  manifest `106 / 0.3.1` vs product `__version__` — `verify_apk.sh` only gates the
  manifest one).
- Toolchain on PATH today: OpenJDK 21 present; `gradle`, `kotlinc`, `sdkmanager`,
  `aapt2`, `d8` **absent**; `aapt`, `dx`, `zipalign`, `apksigner`, `adb` present.
  The default SDK path in `build_apk.sh` points into
  `/data/.../usr/tmp/opencode/android-sdk`, which an OpenCode server restart wiped
  (directory observed missing) — so even the current Java pipeline cannot rebuild
  until the SDK input is restored somewhere persistent.
- Signing: stable local debug key in `android/keystore/` (gitignored), kept
  outside `build/` after the 2026-12-12 signature-drift incident. No release
  keystore, no AAB/store pipeline yet.
- Live system: single Core `create_app()`, port 41813, one SQLite DB, one React
  dashboard (`Core/frontend`, Persian RTL). Constitution/architecture currently
  mandate exactly that ("no second dashboard") — the native UI must **replace**
  the dashboard at parity, not become a second one. Docs/AGENTS get updated only
  at the deletion gate (Section 6), never before.

## 2. Target architecture (One Core preserved)

```
 Kotlin native app (com.xgpt.os)
 ├── Compose UI (preferred, see §4 gate) — Persian RTL, chat-centric, sectioned
 ├── App client: same REST/SSE API as today's dashboard (api.ts contract)
 │     session pairing/handoff cookies, CSRF, honest Persian errors
 ├── RuntimeManager (foreground service)
 │     extract runtime.zip → private versioned dir, start/stop child Core,
 │     health-probe with backoff, bounded crash restart, desired-state persist
 └── XgptRuntimeService (existing FGS, hardened lifecycle + notification actions)
        └── loopback HTTP 127.0.0.1:41813 ── Python Core (unchanged)
              create_app / ExecutionGateway / PolicyEngine / ApprovalManager
              brain · memory · missions · capabilities · shell · audit
```

- **No second backend, DB, gateway, or port.** The native UI is a client of the
  same Core; mutations still pass `ExecutionGateway` + approvals. Runtime
  start/stop is app-owned lifecycle (service), not a gateway bypass.
- **Bundled-primary target, honest mode:** the end state owns its runtime —
  the app starts its bundled Core in private storage by default (the owner's
  "APK independent runtime" requirement). Today's capsule is adopt-first
  (healthy 41813 wins, 15 s hand-back watch); that behavior risks **orphaning
  data written on the fallback private DB** when canonical reappears, so the
  migration must invert ownership (bundled-primary flag) and make any
  Termux-canonical use an explicit user-chosen mode («متصل به ران‌تایم ترموکس»),
  never a silent switch after writes. Data continuity/migration between the
  Termux DB and the APK-private DB is a separate, approval-gated design.
- **Native transport requirements (from security/packaging audits):** persistent
  encrypted cookie jar (HttpOnly session + CSRF across restarts — platform
  KeyStore AES-GCM, never logged); mutations need the exact loopback `Origin`
  the middleware allows plus CSRF double-submit, sent natively or via a reviewed
  capsule-only Core allowance (decision recorded in Phase 1, no weakening of
  Host/Origin allowlists); all loopback calls with `Proxy.NO_PROXY` (device VPN
  proxy lesson); manual SSE with `after=` cursor reconnect + event-history
  replay fallback. Only two SSE endpoints exist today (mission events, shell
  stream) — there is no token-stream endpoint, so streaming UX builds on those.
- **First-run model transport (suspected dead path):** `standalone.py` enables
  the OpenCode CLI bridge, but the bundle ships no `opencode` binary, so a fresh
  standalone install may have no live model until the owner adds a provider key.
  Provider onboarding is therefore a first-run critical path, and any dead
  transport must surface honestly («مدلی پیکربندی نشده») rather than chat
  failing mysteriously.
- **Standalone proof:** fresh install with Termux force-stopped must reach
  `health ok`, pairing/handoff session, a completed Persian mission, and a clean
  app-controlled stop/start cycle — with no WebView anywhere in the path.
- Capsule Linux/proot (registry N.4, BLOCKED by SELinux W^X at targetSdk 34) is a
  **different** problem and stays out of scope: the standalone runtime here is the
  Python Core via the linker-launched interpreter, as already proven.

## 3. Parity checklist (dashboard → native)

Navigation today: مرکز فرمان، دستیار، وظایف، دستگاه، پروژه، مدل و اتصال،
دانش پروژه، مهندسی خودسازمانده، ترمینال پیشرفته، محیط اجرا، استودیو طراحی،
ابزارها، سلامت سیستم، تنظیمات. Native IA consolidates to five sections
(خانه/فرمان، دستیار، وظایف، دانش، بیشتر) with دستگاه/مدل/ابزار/پروژه/مهندسی/
ترمینال/محیط/استودیو/سلامت/تنظیمات under «بیشتر».

API surface to cover (from `Core/frontend/src/api.ts`): health, auth
(status/pair/handoff/logout), runtime (+start/stop), system, environment,
ui-audit, project, models + live catalog + provider setup/verify/credentials,
git-sync, gateway snapshot/refresh/verify, capabilities (+remediate/check),
actions + execute, shell (workspace/history/sessions/stream), permissions,
approvals (tool + action), conversations CRUD + messages, missions CRUD + cancel
+ SSE events, memory CRUD, audit, brain snapshot/graph/search, engineering
status/answer, terminal audit/profiles, tools list, diagnostics + dashboard
health/heal, OpenCode status, selfcheck/heal, repair.

Each item is done only when the native screen performs the real API effect
(registry N.2 interaction-matrix rule), with loading/empty/error states distinct
— never fake zeros (human-QA finding C6).

## 4. Toolchain unblock (Phase 0, approval-gated installs)

1. **Persistent SDK:** restore `android-34/35` platform + `android.jar` under
   `~/.local/share/xgpt-os/android-sdk/` (never tmp again); point
   `XGPT_ANDROID_SDK` default there in `build_apk.sh`.
2. **Gradle wrapper:** generate/commit `gradlew` + `gradle-wrapper.jar`
   (Gradle 8.10.2 per existing properties), or install a local Gradle and cache
   the distribution in persistent storage.
3. **Kotlin + Compose deps — route decision (owner chose Route A, 2026-12-13):**
   external x86_64 builder (own machine or GitHub Actions `ubuntu-latest`).
   Handoff kit prepared in-repo: `android/builder/BUILDER.md` +
   `build_on_builder.sh` (syntax-clean; on-device guard correctly refuses
   aarch64 with RC=1) and manual-dispatch proof workflow
   `.github/workflows/android-native.yml`. No x86_64 host/`gh` exists in the
   phone session, so the first real external build still needs either the
   owner's builder machine or a commit/push approval to run CI — stated
   plainly, never claimed as done. A fresh
   HEAD probe today returned 200 from `dl.google.com` (SDK repository) and
   Maven Central, 307 from Gradle services — the old "unreachable" comment in
   `build_apk.sh`/`android/README.md` is stale. Two routes, decided by one
   arch probe (this device: aarch64, ~3.6 GiB RAM available of 11.3 GiB):
   - **Route A (external builder, recommended by audit):** an x86_64 host/CI
     with the full SDK runs Gradle 8.10.2 + AGP + Kotlin/Compose pinned by BOM;
     the Termux-measured Python runtime bundle is carried over as an asset and
     the same signing key is used. No on-device Gradle/Kotlin-daemon OOM risk.
   - **Route B (on-device Termux hand pipeline):** `pkg install kotlin aapt2 d8`
     (owner approval required), restore `android.jar` (SDK platform-35 zip or
     Robolectric android-all) into persistent storage, then kotlinc → D8 →
     aapt2 → existing keystore. Proves Compose on-device but fights the RAM
     budget (Gradle heap `-Xmx2048m` + Kotlin daemon on 3.6 GiB available).
   Downloads/installs for either route are a targeted owner-approval item;
   the deciding experiment is the aapt2 arch check before touching
   `MainActivity`. Runtime layer (`RuntimeInstaller`, `XgptRuntimeService`,
   `SetupResultReceiver`) has zero WebView coupling and stays unchanged in
   Phase 1 — the first Compose shell may embed the existing dashboard via
   `AndroidView(WebView)` while native screens land behind parity tests.
4. **Single version source:** generate manifest/gradle `versionName`+`versionCode`
   from `Core/xgpt_os/__init__.py` + monotonic counter at build time; delete the
   stale `0.3.4/104` gradle values (drift already observed).
5. **Signing identity:** keep the stable local key for sideload upgrades; a
   release keystore/AAB arrives only with an owner custody decision. Secrets are
   never committed. Continuity is existential for upgrades: any replacement APK
   signed with a different key fails `pm install -r`
   (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`), and uninstalling to force it deletes
   the app-private DB (`allowBackup=false`). The key is therefore never
   regenerated; existing-APK integrity was re-verified 2026-12-13
   (`verify_apk.sh` RC=0, signer `CN=XGPT Debug`, versionName 0.3.1).

## 5. UX design (professional AI-like, calm)

- Persian RTL everywhere (logical start/end, `dir=rtl`, bidi-safe user content),
  system Arabic-script font first; bundled font only if licensing is clean.
- Chat-centric assistant: streaming text with buffered reveal, separate
  reasoning/tool-trace/answer surfaces, collapsible execution trace, approval
  cards bound to the real single-use approval flow, plain-Persian error banners
  with a retry action (fixes human-QA C1–C4 class bugs in the new client:
  422 arrays mapped to Persian field hints, SSE error counter reset on first
  successful event, stale-conversation recovery).
- Calm motion only: 140–220 ms transitions, a restrained typing/stream caret,
  progress shimmer solely while work is active; reduced-motion setting honored;
  no perpetual decorative animation draining battery.
- Honest status surfaces: runtime hero, device capabilities with
  installed/available/blocked + reason, provider quota errors distinguished
  (quota vs auth vs timeout), empty-vs-error states never conflated.
- Performance budget: cold start to first frame fast, list virtualization for
  missions/memory/audit, SSE coalescing on the client, DB/API payloads unchanged
  unless a measured bug demands otherwise.

## 6. Phases and deletion gate

- **Phase 0 — Toolchain + standalone hardening:** §4 items, proven by a
  clean-account build in persistent storage; bundled-primary flag in
  `standalone.py`; staged atomic extraction (`runtime.new` → rename only after
  health passes) with DB backup before schema bumps and one-boot rollback to the
  previous `.ready` runtime; prune the bundle by import audit (wholesale venv
  copy currently ships unused packages); deterministic zip (timestamp version
  + preserved mtimes break reproducibility today). Evidence: build RC +
  `verify_apk.sh` output + fresh no-Termux cold start healthy <90 s.
- **Phase 1 — Native skeleton:** Kotlin app launches, RuntimeManager starts the
  bundled Core (bundled-primary; canonical only as explicit external mode),
  health/session work, one read-only and one mutating API journey end-to-end on
  device, native `Origin`/CSRF/cookie transport proven. WebView capsule and HTML
  dashboard remain the fallback; nothing user-facing is removed.
- **Phase 2 — Parity:** §3 checklist built section by section with tests
  (Kotlin unit + instrumented/UI tests where the toolchain supports them);
  backend bug batch applied first (Persian 422/pairing UX, SSE reset semantics,
  handoff-token lock, `sv` returncode + failure reason) since the native client
  consumes the same contracts. Full backend suite must show `FULL_RC=0`.
- **Phase 3 — Device acceptance:** fresh-install standalone proof (§2), kill/
  restart recovery, airplane-mode local flows, narrow-phone Persian review with
  captures. Install/upgrade on device only with explicit owner approval.
- **Phase 4 — Retirement (separate approved change, only after Phase 3):**
  delete `Core/frontend` dashboard build path from the runtime bundle, the
  WebView shell and offline HTML, then update constitution/architecture/AGENTS/
  registry so "native app = the one UI" becomes the single source of truth.
  Until this gate, deletion claims are prohibited in reports.

## 7. Blockers and risks

- SDK/Gradle/Kotlin/Compose provisioning: repositories probed reachable
  2026-12-13 (HEAD 200/200/307), but downloads and any `pkg install` still need
  targeted owner approval; on-device Route B additionally risks OOM (aarch64,
  ~3.6 GiB available) — Route A avoids it. Even today's Java pipeline cannot
  rebuild until `android.jar` is restored out of tmp-wiped storage.
- Cookie/session storage in native code must be encrypted at rest (platform
  KeyStore, AES-GCM) and never logged — design before Phase 1 auth work.
- Foreground-service rules (Android 12–16 phantom-process kills, special-use FGS
  declaration already in manifest) bound long-running reliability; lifecycle
  must be witnessed on device, not assumed.
- Version/signing drift (observed) can strand upgrades; §4.4–4.5 close it early.
- Full-suite `FULL_RC` for the current revision is still pending at plan time;
  backend fixes stay withheld until it lands, per evidence discipline.
- Split-brain data risk during transition (hand-back orphaning, §2) and
  upgrade atomicity (wipe-in-place extraction today, no rollback) are P0 exit
  criteria, not Phase 4 cleanup.
- Release shape today is sideload-debug only: targetSdk 34, arm64-only, no AAB,
  no Play signing. Store readiness (targetSdk bump, release key custody,
  possible `x86_64` slice — cross-building the Termux-measured Python 3.14
  bundle off-device is the hardest infra unknown) is a Phase 3/4 decision and
  must not destabilize the working sideload identity.
