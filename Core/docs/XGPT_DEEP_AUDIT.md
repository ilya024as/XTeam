# XGPT OS — ممیزی عمیق و وضعیت واقعی BASELINE

تاریخ: 2026-12-13 (خورشیدی ۱۴۰۵/۰۹/۲۲) — Phase 0 از «دستور شروع» مالک.
روش: خواندن سورس واقعی، تستها، لاگ تست، سرویس زنده و APK. **هیچ قابلیتی بر اساس نام یا کارت UI «آماده» اعلام نشده است.**
تمام وضعیتها از مجموعهٔ دقیق زیر استفاده میکنند:
`EXISTS`, `IMPLEMENTED`, `TESTED`, `DEVICE_VERIFIED`, `BLOCKED`, `MISSING`, `STALE`.

---

## 1. Repository Discovery (دستورات واقعی، خروجی مشاهدهشده)

| مورد | نتیجهٔ مشاهدهشده |
|---|---|
| `pwd` | `/data/data/com.termux/files/home/work/XGPT-audit` |
| `git rev-parse --show-toplevel` | همان مسیر (مسیر قدیمی `~/XGPT` مبنا نیست) |
| `git remote -v` | `origin https://github.com/Ily024/XGPT.git` (fetch/push) |
| `git branch --show-current` | `main` |
| `git rev-parse HEAD` | `60b3585aee021db5230ac420fe59fdb29dfcd61e` |
| آخرین commit | `60b3585` — `ci(release): publish GitHub Releases from tags with one product version` (2026-12-12 05:34 +0330) |
| `git worktree list` | checkout اصلی + worktree جداگانهٔ OpenCode در `~/.local/share/opencode/worktree/d8bf66/silent-harbor` (detached `9f11f2d`) |
| `git status --short` | ۲۶ فایل modified + ۶ فایل untracked (فهرست کامل در ضمیمه) |
| `git diff --check` | RC=0 |
| سرویس 41813 | `GET /api/v1/health` → `status=ok`, `version=0.3.1`, `commit=60b3585`, `pid=31625`, `mode=service`, supervisor `runit xgpt running` |
| پورتهای 41814/41815 | `000` (بسته) — فقط یک پورت canonical |
| نسخهٔ API زنده | `0.3.1` |
| نسخهٔ APK نصبشده | `versionName=0.3.0`, `versionCode=105` — **STALE** نسبت به سورس 0.3.1 |
| نسخهٔ APK ساختهشده | `versionName=0.3.1`, `versionCode=106`, مسیر `android/app/build/outputs/xgpt.apk` — نصب نشده (نیازمند تأیید مالک) |

**پشتیبان منطقی قبل از تغییرات:** `~/work/artifacts/xgpt-pre-blueprint-20261213-001634.patch`,
`…status`, `xgpt-registry-20261213-001634.json`, `xgpt-verification-20261213-001634.md`.
هیچ reset/clean/checkout/stash، migration، حذف داده یا نصب/حذف اپ انجام نشد.

---

## 2. وضعیت تست کامل (طبق دستور صریح مالک)

فایل مطلوب: `/data/data/com.termux/files/usr/tmp/opencode/pytest-full-green2.log`

- نتیجهٔ واقعی:invoke `FULL_RC=1`. **PASS اعلام نمیشود.**
- تنها شکست:
  `tests/test_terminal_sessions.py::test_ctrl_c_interrupts_foreground_command`
  با پیام: `AssertionError: '42' did not appear; output was '$ sleep 30\r\n^Cecho $((40+2))\r\n'`.
- علت: بایت ETX (Ctrl+C) صف ورودی tty را flush میکند؛ فرمانی که در همان burst نوشته شود، echo میشود ولی اجرا نمیشود. این یک **Race در توالی تست** است، نه نقص محصول: دکمهٔ Ctrl+C در UI تنها `\x03` میفرستد.
- اصلاح: تست اکنون منتظر echoٔ قطع میشود و سپس فرمان بعدی را مینویسد؛ ۵ اجرای متوالی تک تست **PASS** شد.
- اجرای `green2` **قبل** از اصلاح تست جمعآوری (collection) شده بود، پس نتیجهٔ آن معتبر برای تست اصلاحشده نیست. اجرای کامل تازه (`pytest-full-green3.log`) در جریان است و تا زمان مشاهدهٔ `FULL_RC` هیچ ادعای PASS برای کلیت بکاند نمیشود.

**تستهای جداگانهٔ مشاهدهشده در همین بازه:**
- فرانت: `npm test` → **35 فایل / 187 تست، RC=0**؛ `npm run typecheck` RC=0؛ `npm run lint` RC=0؛ `npm run build` RC=0 (`srcHash c40f87f0…`, 79 فایل, version 0.3.1).
- امنیت: `pytest tests/test_security.py -q` → **21 تست، RC=0**؛ `pyflakes xgpt_os tests` → RC=0.
- PTY: `pytest tests/test_terminal_sessions.py -q` → 12 تست RC=0؛ تست Ctrl+C اصلاحشده ۵/۵.
- Android Build: `bash android/build_apk.sh` → `BUILD OK`, RC=0؛ `bash android/verify_apk.sh` → `APK VERIFY OK` (zipalign, apksigner, version gate).
- اتصال Runtime: 41813=200، 41814=000، 41815=000، version 0.3.1.

---

## 3. معماری فعلی — نقشهٔ واقعی

چهار ورودی، یک مسیر:
`Xgpt launcher` (`launcher.py:2602`), `python -m xgpt_os` (`__main__.py:11`), `request.py:108`, `server.py:14`
→ `run_server()` (`server.py:14-30`) → **یک** `FastAPI` (`app.py:448`) از `create_app()` (`app.py:87`).
`app.py` در import هیچ اثری ندارد (`__getattr__` جدید، `test_app_import_is_side_effect_free.py`).

هفت «مرجع یگانه» با شواهد:

| اصل | مرجعcanonical | وضعیت |
|---|---|---|
| One Core | `Core/xgpt_os/app.py:87 create_app()` | TESTED |
| One Runtime Manager | `Core/xgpt_os/runtime.py` (`detect_service:299`, `service_action:367`, `detect_runtime:422`) + `launcher.py:1416` | TESTED |
| One Execution Gateway | `core/policy.py:213 ExecutionGateway` + facade `core/gateway.py:55 UnifiedGateway` | TESTED |
| One ModelRouter | `providers/router.py:254 ModelRouter` (یک نمونه در `app.py:109`) | TESTED (مکانیزم) / BLOCKED (Inference زنده) |
| One Database Authority | `database.py:37 Database`, schema v10، تک فایل `~/.local/share/xgpt-os/xgpt.sqlite3` | TESTED |
| One Workspace | `core/tools.py:513 WorkspaceTools` + `device/shell.py:393 ShellService`، ریشهٔ مشترک `REPO_ROOT` | TESTED |
| One Mission Lifecycle | `core/missions.py:417 MissionManager`، `core/autopilot.py:100` | TESTED |
| One Progress/Event System | `core/events.py:224 EventBus` + جدول `mission_events` بهعنوان منبع حقیقت | TESTED |

**هیچ Core، Database، Router، Gateway، MissionManager، EventBus، API router یا Dashboard دومی در سورس یافت نشد.**
کاندیداهای «دوم» همگی facade/adapter/layer یا helper فقطخواندنیاند: `UnifiedGateway`، `UnifiedOrchestrator`،
`ShellTerminal` در برابر `PtyTerminal` (دو کامپوننت، یک manager)، `opencode/plugins/*` (محیط مهندسی، نه محصول)،
`Core/android-companion/` (adapter اندرویدی، نه backend)، `free_tier.py` (ledger سهمیه، نه router).

**تنها استثنای واقعی:** کپسول اندروید هنگام غیاب 41813 میتواند runtime داخلی خود را روی `41814/41815`
با `XGPT_DATA_DIR` اختصاصی (`RuntimeInstaller.java:38-62, 121-152, 329-333`) بالا بیاورد.
این **همان کد Core است نه پیادهسازی دوم**، ولی از نظر فرایند/دیتابیس یک نمونهٔ دوم است.
قواعد محافظتی: adopt-first، handback پس از 15 ثانیه، و عدم تصرف 41813، توسط
`tests/test_capsule_canonical_runtime.py` پوشش داده شدهاند. مستند `MASTER-ARCHITECTURE.md:62-64`
که میگوید کپسول «هیچ backend/دیتابیس próprio ندارد» **STALE** و با سورس تناقض دارد.

---

## 4. Backend (Core و API)

| subsection | وضعیت | شواهد |
|---|---|---|
| Application lifecycle | TESTED | `app.py:87`, `test_app_import_is_side_effect_free.py` |
| API routes (13 ماژول، prefix `/api/v1`) | TESTED | `api/routes/_router.py:12`, `test_views_integrity.py`, `test_security.py` |
| Authentication / session / CSRF | TESTED | `security.py:38-56,440-469`, `test_security.py` 21 تست |
| Memory + Project DNA | TESTED | `core/memory.py:28`, `core/knowledge.py:140`, `core/provenance.py:62`; ۳۴ تست مربوطه |
| Missions + Orchestrator | TESTED | `core/missions.py:417`, `core/autopilot.py:100`, `test_missions.py` و ۵ تست 다른 |
| ExecutionGateway / Policy / Approval | TESTED | `core/policy.py:45,192,213`, `test_policy.py`, `test_approval_flow.py`, `test_device_security_invariants.py` |
| Device adapters (Termux/Termux:API/Shizuku) | IMPLEMENTED | `device/**`; تستها آفلایناند → DEVICE_VERIFIED MISSING |
| Runtime manager | TESTED | `runtime.py`, `test_runtime.py`, `test_single_runtime_identity.py` |
| Shell + PTY sessions | TESTED | `device/pty_sessions.py:391`, `test_terminal_sessions.py` |
| Environment manager / Linux | BLOCKED | PRoot داخل app-data با targetSdk فعلی با SELinux برخورد دارد (N.4) |
| Installer / Update engine | IMPLEMENTED | `Installer.py`, `Xgpt doctor/build/verify`، device-mutating paths تنها با تأیید مالک |
| Progress/Event | TESTED | `events.py:224`, جدول `mission_events`, `test_event_bus.py` 17 تست |

---

## 5. Frontend (تک Dashboard)

صفحات/تبها: `overview, assistant, missions, capabilities, brain, engineering, terminal, environment, studio, tools, system, project, gateway, settings`
(`App.tsx` navigate allowlist). پنلها: BrainPanel, PermissionCenter, ProviderSetup, DiagnosticsPanel,
EnvironmentPanel, SystemPanel, TerminalPanel, StudioPanel, ToolsPanel, OverviewPanel, MemoryProposalCard,
ApprovalRequestCard, KnowledgeGraph/Project DNA views.

| مورد | وضعیت | شواهد |
|---|---|---|
| تک SPA | TESTED | `frontend/index.html:17` → `src/main.tsx:9 createRoot`; فقط source + dist |
| RTL و چیدمان موبایل | IMPLEMENTED / partially TESTED | `styles.css` mobile block، `mobileRtl.test.ts`، `viewportKeyboard.test.ts` |
| Streaming + thinking + cancel | IMPLEMENTED / TESTED (واحد) | `streamReveal.ts`, `ThinkingIndicator.tsx`, `assistantViews.tsx` |
| Approval card | TESTED | `ApprovalRequestCard.test.tsx` |
| Permission Center | TESTED | `PermissionCenter.test.tsx` |
| Capability truth | TESTED | `capabilityEvidence.test.ts`, `capabilitiesView.test.tsx` |
| Toasts / dialogs / loading | IMPLEMENTED | 61 محل `role="dialog"/"status"/spinner`؛ بررسی بصری دستگاه با نشست منقضی نشد |
| Compose native UI | MISSING | در `android/` هیچ Jetpack Compose وجود ندارد؛ فعلاً WebView view |

**OPEN بصری:** برچسبهای تکراری/شبحگونه بالای نوار پایین و پنجرهٔ شناور Chrome هنگام لمس لینک در چت،
تستپذیر نیستند و با شواهد دستگاهی ثبت شدهاند.

---

## 6. Android

| مورد | وضعیت | شواهد |
|---|---|---|
| پکیج `com.xgpt.os`, MainActivity, foreground service | IMPLEMENTED / DEVICE_VERIFIED (تاریخی) | `AndroidManifest.xml`, `MainActivity.java`, `XgptRuntimeService.java`; شواهد قدیمیterior HEAD |
| targetSdk=34, minSdk=24، مجوزهای حداقلی | IMPLEMENTED | `AndroidManifest.xml:15,17-27`، network config loopback-only |
| Runtime داخلی (embedded Python + `app/project.tar.gz`) | IMPLEMENTED | `RuntimeInstaller.java:75-156,217-357`، `standalone.py` همان `create_app` |
| Native `linker64` exec | TESTED (دستگاهی تاریخی) | `RuntimeInstaller.java:308-324` |
| Adopt 41813 اول، fallback 41814/15 | TESTED + DEVICE_VERIFIED (تاریخی) | `RuntimeInstaller.java:96-156`, `test_capsule_canonical_runtime.py` |
| Handoff تکمصرف در `#fragment` | IMPLEMENTED | `MainActivity.java:403-421`, `RuntimeInstaller.java:188-198` |
| WebView bridge با allowlist و origin lock | TESTED (سورس) | `MainActivity.java:247-295,771-953`; `test_capsule_runtime_bridge.py` |
| Termux و Shizuku اختیاری | IMPLEMENTED | `MainActivity.java:504-578,811-816` |
| Linux setup داخل اپ | IMPLEMENTED / runtime BLOCKED | `MainActivity.java:537-660`، وابسته به Termux/proot-distro |
| APK build + verify هشت مرحلهای | TESTED | `BUILD OK`, `APK VERIFY OK`، RC=0 |
| ابزار بیلد بدون Termux | BLOCKED | `build_apk.sh:24-36` به SDK tools، android.jar، framework-res و python3.14 Termux نیاز دارد |
| نصب APK فعلی | STALE | نصبشده 105/0.3.0 در برابر ساختهشده 106/0.3.1 |

---

## 6b. Runtime (هویت، فرایند، PTY، محیط)

| مورد | وضعیت | شواهد |
|---|---|---|
| Runtime identity (PID/port/supervisor) | TESTED | `runtime.py:43,299,367,422,590`; refused duplicate bind `launcher.py:1286-1293,2740-2745` |
| سرویس زنده تکپورت | DEVICE_OBSERVED | `41813=200`, `41814=000`, `41815=000`; version 0.3.1, pid 31625, runit `xgpt` |
| Startup / shutdown / restart / recovery | TESTED | `Xgpt serve/start/restart`, `test_runtime.py`, `test_runtime_cli.py`, `_recover_stopped_runtime` |
| Environment variables و data dir | IMPLEMENTED / TESTED | `Core/.env` (gitignored)، `XGPT_DATA_DIR`؛ `test_config_provider.py` |
| PTY حقیقی، resize، exit code، Ctrl+C | TESTED | `device/pty_sessions.py:391`, `test_terminal_sessions.py` 12 تست + ۵/۵ پس از اصلاح تست |
| Shell policy و workspace confinement | TESTED | `device/shell.py:263-289,393`, `test_shell_service.py` |
| Environment Manager / توزیع لینوکس | BLOCKED | PRoot داخل app-data با targetSdk 34 و SELinux (N.4) |
| رانتایم داخلی APK | IMPLEMENTED | `RuntimeInstaller.java` + embedded Python + `standalone.py` همان `create_app` |
| Preliminary source fingerprint / dist freshness | TESTED | `test_runtime_verify.py` (stamp در temp tree)؛ APK شامل `srcHash c40f87f0…` |

**نکتهٔ صداقت:** رانتایم فعلی تلفن توسط runit/Termux نگهداری میشود و APK در صورت غیاب 41813 وارد میشود؛
«رانتایم تحت مالکیت APK» در سورس پیادهشده است ولی بهعنوان حالت پیشفرض دستگاه DEVICE_VERIFIED نشده است.

## 7. امنیت و مرز مجوزها (جزئیات در REPORT مربوطه)

- `shizuku.doze.whitelist`: `risk=MEDIUM` (`actions.py:530`)، `model_callable=False` (`actions.py:533`) →
  مدل توسط PolicyEngine DENY میشود (`policy.py:198-199`). MEDIUM → `REQUIRE_APPROVAL` (`policy.py:208-209`).
- تأیید به action + دقیق params بسته میشود (`canonical_hash`, `policy.py:34-42,61-64,111-113,161-163`)،
  تکمصرف (TTL 300s)، و `_validate_empty` فقط `{}` را میپذیرد (`actions.py:111-114`).
- ثبت action تنها با `XGPT_ENABLE_TERMUX_ACTIONS=1` **و** وجود `rish` (`app.py:165`, `actions.py:471-473`).
  بررسی زندهٔ شیزوکو **gate ثبت نیست**؛ در زمان اجرا `_require_bridge()` (`actions.py:475-501`) fail-closed است.
  بنابراین «نصب شیزوکو» یا «وجود دکمه» هرگز بهمعنای قابلیت اجرا نیست.
- Permission Center گروه D (`advanced.ops`) هم probe و هم اجرا را وتو میکند و در خطا fail-closed است
  (`permissions.py:171-206,476-511`, `registry.py:331-350`, `policy.py:242-248`).
- `capability.remediate` فقطخواندنی است (`registry.py:665-691`, `capabilities.py:68-97`)؛
  دورزدن قبلی حذف شده است.
- **OPEN (STALE):** دکمهٔ UI پیشتر تنها بر اساس state ذخیرهشده و ثبت action نمایش داده میشد،
  نه شواهد زندهٔ bridge/consent. اصلاح جاری در `remediationPlan` دقیقاً این شکاف را میبندد:
  action تنها وقتی پیشنهاد میشود که مجوز GRANTED، probe وتو نشده و شواهد `rish` زنده باشد.
- DEVICE_VERIFIED برای هیچ عملیات تغییری وجود ندارد؛ فعلاً فقط تستهای آفلاین و source guards داریم.

---

## 8. هوش، حافظه و ModelRouter

- فهم فارسی: نرمالسازی، fuzzy محدود، تجزیهٔintent — TESTED (`core/intent.py:165-290,1248`, `test_intent.py`, `test_intent_routing.py`).
  شکاف واقعی: «گوشیمو بررسی کن» و «گوشیم رو بررس کن» به `general.chat` میافتاد (clitic/typo چندکلمهای).
- Context: در `missions.py` بهصورت ad-hoc مونتاژ میشود؛ **ContextAssembler واحد MISSING** (M.6/N.7 PLANNED).
- Memory/Knowledge: approval-gated، provenance، supersede، FTS — TESTED؛ drift detection `MISSING` (M.8).
- Orchestrator: facade TESTED؛ تیم چندعامله با بودجه/arbiter **MISSING** (M.7).
- ModelRouter: مکانیزم کامل (retry/fallback/circuit/cooldown/streaming) TESTED؛
  **Inference زنده BLOCKED** (`/P.23.26 NEEDS_APPROVAL`)؛ OPENCODE bridge چت متصل، tool schema ناقص.
- Event/Progress: sequence واقعی، correlation، SSE قابل reconnect، بدون درصد ساختگی — TESTED.

---

## 9. قابلیتهای سالم، اثباتنشده و مسدود

**سالم و تستشده:** تک Core/DB/Router/Gateway/Event/Mission؛ auth+CSRF؛ approval؛ memory+KG؛ PTY/shell؛ build+verify APK؛ سرویس تکپورت 0.3.1.
**پیادهشده ولی اثباتنشده روی دستگاه:** تمام عملیات Shizuku/Termux:API، نصب Linux داخل اپ، handoff، رفتار background.
**مسدود:** PRoot مستقل (SELinux/targetSdk)، Inference واقعی providerها (NEEDS_APPROVAL)، Compose migration، multi-agent.
**منسوخ/STALE:** مستند «کپسول بدون backend»، نسخهٔ APK نصبشده، برچسب PARTIALLY_CONNECTED در معماری، برچسب G-02 در GAP-REPORT.

---

## 10. تصمیمات مالک (مبینای اجرا)

1. `XGPT_ENABLE_TERMUX_ACTIONS=1` **فعلاً فعال نمیشود**. ابتدا مسیر امنیتی، مجوزها، Approval Gate و شرایط واقعی شیزوکو بررسی شد (بخش 7).
   `shizuku.doze.whitelist` فقط در شرایط معتبر نمایش داده میشود و اجرای آن نیازمند تأیید کاربر است.
2. اپ اندروید **حذف نمیشود**؛ APK محصول اصلی است و نباید به Termux اجباری وابسته باشد.
3. معماری هدف: One Core / One Runtime Manager / One Execution Gateway / Internal XGPT Runtime /
   Termux Optional Adapter / Shizuku Adapter.
4. Runtime توسط خود APK مدیریت میشود؛ نه سرور مستقل بدون مدیریت و نه داشبورد دوم.
5. تست کامل تا انتها اجرا و نتیجهٔ واقعی از فایل مشخصشده استخراج میشود؛ نتیجهٔ ناقص PASS نمیشود.
6. گزارش جداگانهٔ Backend / Frontend / PTY / امنیت / Android Build / اتصال Runtime.

**هیچ عملیات مخرب، حذف داده، کاهش امنیت، تغییر targetSdk، تغییر مجوز حساس، تغییر RootFS یا نصب/حذف اپ بدون تأیید صریح مالک انجام نشد.**

---

## 11. اولویت اصلاح (کمریسک → پرریسک)

1. **در جریان:** اصلاح نمایش مشروط `shizuku.doze.whitelist` (فقط با مجوز GRANTED، probe وتونشده و شواهد زنده rish) — تست واحد سبز.
2.削 مستند STALE کپسول و برچسبهای قدیمی معماری (فقط مستند).
3. اضافه کردن clitic/typo tolerance محدود به فهم فارسی (`intent.py:_match`) با تست — additive و قابل بازگشت.
4. ContextAssembler واحد، drift detection، multi-agent — نیازمند طراحی و تأیید جداگانه.
5. Runtime feasibility (QEMU/rootfs spike) — فقط با اسپایک ایزوله و اندازهگیری واقعی، بدون تغییر targetSdk.

---

## ضمیمه A — فایلهای تغییریافته (از `git status`)

Modified: `Core/docs/{RELEASE-NOTES,TECHNICAL_DEBT_REGISTER,XGPT-ENGINEERING-REGISTRY,XGPT-VERIFICATION-LOG}.md/json`,
`Core/frontend/{package.json,src/App.tsx,src/assistantViews.tsx,src/capabilitiesView.tsx,src/capabilityEvidence.test.ts,src/capabilityEvidence.ts,src/mobileRtl.test.ts,src/shellChrome.tsx,src/styles.css}`,
`Core/tests/{test_capsule_canonical_runtime.py,test_opencode_bridge.py,test_security.py,test_terminal_sessions.py,test_termux_integration.py}`,
`Core/xgpt_os/{__init__.py,core/events.py,launcher.py,providers/opencode_bridge.py,security.py}`,
`android/app/src/main/{AndroidManifest.xml,assets/offline.html,java/com/xgpt/os/MainActivity.java,java/com/xgpt/os/RuntimeInstaller.java}`.
Untracked: `Core/frontend/src/{ThinkingIndicator.tsx,capabilitiesView.test.tsx,streamReveal.test.ts,streamReveal.ts,viewportKeyboard.test.ts,viewportKeyboard.ts}`.
