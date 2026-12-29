# XGPT OS — نقشهٔ محصول مستقل اندروید (Blueprint)

تاریخ: 2026-12-13 — مبتنی بر `XGPT_DEEP_AUDIT.md` و تصمیمات صریح مالک.
این سند «طرح» است، نه گواهی اجرا. هر قابلیت تا زمانی که با تست و شواهد دستگاهی اثبات نشود，
وضعیت واقعی خود را از سند ممیزی میگیرد.

---

## 0. اصول غیرقابل مذاکره (از تصمیمات مالک)

1. `XGPT_ENABLE_TERMUX_ACTIONS=1` فعلاً **فعال نمیشود**. بررسی امنیتی/مجوز/Approval/شرایط شیزوکو قبل از فعالسازی انجام شد.
2. اپ اندروید **حذف نمیشود**؛ APK محصول اصلی است و نباید به Termux اجباری وابسته باشد.
3. معماری: **One Core / One Runtime Manager / One Execution Gateway / Internal XGPT Runtime /
   Termux Optional Adapter / Shizuku Adapter**.
4. Runtime توسط خود APK مدیریت میشود؛ نه سرور مستقل بدون مدیریت، نه dashboard دوم، نه دیتاب이스 دوم.
5. هیچ تغییر مخرب، حذف داده، کاهش امنیت، تغییر targetSdk/مجوز حساس/RootFS یا نصب/حذف اپ بدون تأیید صریح مالک.

---

## 1. معماری فعلی (خلاصهٔ اثباتشده)

چهار ورودی → `run_server()` → **یک** `FastAPI` (`app.py:448`) → **یک** `create_app()`.
هفت مرجع یگانه (Core, RuntimeManager, ExecutionGateway, ModelRouter, Database, Workspace, Mission/Event)
همگی TESTEDاند. تنها استثنا: کپسول در غیاب 41813، نمونهای از همان Core را با دیتابیس جداگانه روی
41814/41815 بالا میآورد (`RuntimeInstaller.java`) — adopt-first و handback توسط تست محافظت میشود،
اما مستند قدیمی «کپسول بدون backend» STALE است.

## 2. معماری هدف (نقشهٔ منطقی، نه سرویسهای جداگانه)

```
XGPT Android Application
 └─ Native Application Shell            (فعلاً WebView view →target: Jetpack Compose)
 └─ XGPT Core                           (Core/xgpt_os/app.py — one create_app)
     ├─ Intent & Context Engine
     ├─ Memory / Project DNA
     ├─ Mission Planner
     ├─ Agent Orchestrator              (facade →target: fixed roster + arbiter)
     ├─ ModelRouter                     (تنها router)
     ├─ Progress Engine                 (events.py + mission_events)
     └─ ExecutionGateway                (policy + approvals + permission gate)
         ├─ Runtime Manager             (one identity, APK-owned)
         │   ├─ Android Native Shell / PTY
         │   ├─ Process Manager
         │   └─ Environment Manager → Linux Runtime Adapter (BLOCKED → adaptive)
         ├─ Android Capability Manager
         │   ├─ Native Android APIs
         │   ├─ Shizuku Adapter (optional, allowlisted)
         │   └─ Termux / Termux:API Adapter (optional)
         ├─ Single Workspace
         └─ Single Database
```

**قانون:** هر جعبهٔ بالا یک «مسئولیت» است، نه لزوماً یک پردازش. اضافه کردن FastAPI، SQLite، Router،
Shell manager، Mission lifecycle یا Dashboard دوم ممنوع است.

## 3. قابلیتهای موجود (اثباتشده)

Core/API/DB/Event/Mission/Auth+CSRF/Approval/Gateway/Memory+KG/PTY/Shell — TESTED.
APK build+verify با هشت مرحله — TESTED. سرویس تکپورت 41813، نسخهٔ 0.3.1 — DEVICE_OBSERVED (امروز).
رانتایم داخلی کپسول (embedded Python+linker64+project snapshot) — IMPLEMENTED، DEVICE_VERIFIEDhistorical.

## 4. قابلیتهای مفقود (با وضعیت دقیق)

| مورد | وضعیت |
|---|---|
| Jetpack Compose native shell | MISSING |
| ContextAssembler واحد | MISSING (M.6/N.7 PLANNED) |
| Multi-agent roster/arbiter/budget | MISSING (M.7 PLANNED) |
| Project DNA drift detection / `/brain/drift` | MISSING (M.8 PLANNED) |
| Linux مستقل داخل APK (PRoot/QEMU/rootfs) | BLOCKED (N.4؛ SELinux/targetSdk) |
| Setup Wizard با SHA-256/Resume/idempotency | MISSING |
| `xgpkg` facade (pkg/apt/apk) | MISSING |
| Clitic/typo tolerance چندکلمهای فارسی | MISSING (D13) |
| Inference زندهٔ provider | BLOCKED / NEEDS_APPROVAL (P.23.26) |
| DEVICE_VERIFIED برای عملیات Shizuku | MISSING |
| Handoff خودکار در رانتایم canonical Termux | IMPLEMENTED (CLI mint) / DEVICE screenshot MISSING |

## 5. Runtime feasibility و تصمیم Linux

- **واقعیت فعلی:** کپسول همان `create_app` را با embedded Python اجرا میکند؛ Termux وابستگی اجباری اجرا **نیست**.
- **اما:** قابلیتهای پیشرفته (Shizuku `rish`) و provisioning لینوکس (`proot-distro`) از Termux میگذرند →
  استقلال کامل «در همهٔ قابلیتها» هنوز اثبات نشده است.
- **PRoot داخل app-data:** با targetSdk فعلی با SELinux برخورد دارد (N.4). مخفیانه targetSdk bases降低 نمیشود.
- **QEMU user-mode:** فقط اسپایک ایزولهٔ minimal. معیار عبور: `/bin/sh`, Python, Node, نصب بسته، خواندن/نوشتن workspace،
  همزمانی، RAM/CPU/زمان startup/حجم، بقا در background. تا اثبات، وضعیت `BLOCKED` باقی میماند.
- **تصمیم فعلی:** Android Native Shell بهعنوان shell پایه حفظ میشود (نباید «Ubuntu» نامیده شود)؛
  Termux Linux فقط Adapter اختیاری است و هرگز «Runtime داخلی» معرفی نمیشود.

## 6. Android permissions و Capability System

مجوزهای فعلی حداقلاند (INTERNET, ACCESS_NETWORK_STATE, FOREGROUND_SERVICE, RUN_COMMAND) و cleartext فقط loopback است.
Capability Registry موجود است، ولی فاقد برخی فیلدهای پیشنهادی مالک (منبع تشخیص، وابستگی، امکان فعالسازی،
خطر عملیات و Approval requirement بهصورت ساختاریافته) است.

**Shizuku:** فقط نصب بودن کافی نیست. زنجیرهٔ معتبر:
`XGPT_ENABLE_TERMUX_ACTIONS=1` → وجود `rish` → probe زنده (`uid`, server state, permission) →
ثبت typed action → Permission Center (`advanced.ops` GRANTED) → approval MEDIUM تکمصرف در ExecutionGateway
→ `_require_bridge()` مجدداً در لحظهٔ اجرا. دکمهٔ UI فقط زمانی ظاهر میشود که تمام این شرایط با شواهد زنده برقرار باشد
(`remediationPlan` در frontend). **هیچ self-approval وجود ندارد.**

**Accessibility:** مجوز عمومی کنترل گوشی نیست؛ فقط کاربرد مشخص، محدود، قابل توضیح و با افشای صریح.

## 7. مهاجرت UI (WebView → Compose) — مسیر مرحلهای

مالک تجربهٔ native میخواهد؛ BUT حذف WebView تنها پس از **برابری عملکردی اثباتشده** مجاز است:

1. فهرست صفحات/APIها/احراز هویت/RTL/حافظه/رویدادها را بهعنوان ماتریس قرارداد ثبت کن.
2. هر صفحهٔ Compose را در برابر همان endpointها و همان شواهد تست کن (قراردادها تغییر نمیکنند).
3. WebView بهعنوان fallback باقی میماند تا parity کامل DEVICE_VERIFIED شود.
4. سپس با تأیید مالک، WebView از تجربهٔ اصلی حذف میشود.
5. **هیچ dashboard دوم ساخته نمیشود** — Compose جایگزین همان view است، نه رابط موازی.

## 8. ModelRouter

مکانیزم TESTED (retry/backoff/cooldown/circuit/fallback/streaming/error classification). READY منوط به Inference واقعی است؛
تست Catalog با Inference یکی نیست. OPENCODE bridge چت متصل است؛ tool schema ناقص است (N.11). کلیدها فقط در Credential Store،
بدون افشا در UI/log/event/shell.

## 9. Agent system

فعلاً `UnifiedOrchestrator` facade است (TESTED). هدف: roster ثابت با role/objective/allowed tools/budget/timeout/
retry/cancellation/evidence/status، Supervisor review، موازیسازی فقط برای کار مستقل با مالکیت فایل مشخص،
همه از یک ModelRouter. **هیچ Agent خارج از ExecutionGateway عملیات حساس نمیکند.**

## 10. Progress architecture

`core/events.py` + جدول `mission_events` منبع حقیقتاند؛ sequence/correlation/timestamp/sanitized payload موجود است.
درصد ساختگی ممنوع؛ مراحل وزندار قابل اثبات، در غیر این صورت indeterminate. تفکیک لازم: مدل در حال تولید،
Agent در حال اجرا، ابزار در حال اجرا، دانلود، نصب، تست، انتظار تأیید.

## 11. Installer

یک دستور واحد (`Xgpt doctor/audit/repair/build/verify/release`) در همان Installer/Engine.
قابلیتهای موجود حفظ، موارد مفقود (Android SDK detection، resume، backup) مرحلهای اضافه میشوند.
اسکریپت موازی نساز؛ قبل از تغییر سیستم، Impact اعلام شود.

## 12. Security

Default deny، least privilege، typed actions، approval تکمصرف وابسته به action+params، workspace confinement،
Secret redaction، audit trail، timeout/cancellation. جدایی کامل ترمینال انسانی از ابزار مدل.
`execute_user` تنها مسیر مستقیم مالک است و action id literal دارد؛ `shizuku.doze.whitelist` در آن نیست.

## 13. Acceptance tests (از دستور مالک)

۲۷ سناریو در سند سرچشمه ذکر شدهاند. وضعیت فعلی:
- PASS با شواهد تست: تک Core/پورت، auth/CSRF/approval، PTY/exit code/Ctrl+C (پس از اصلاح تست)، workspace مشترک،
  فارسی/RTL واحد، version consistency در بیلد.
- NOT_VERIFIED: اپ بدون Termux (روی دستگاه)، بقا در background، Python/Node داخل Linux مستقل،
  نصب قابل توقف/ادامه، Shizuku نصبشده بدون مجوز،inference واقعی، progress زنده، recovery بعد restart،
  install/verify امضای APK، رفتار Android 16.
- BLOCKED: Linux مستقل، Compose parity، multi-agent.

## 14. Implementation order (کمریسک → پرریسک)

| Phase | کار | ریسک | تأیید مالک |
|---|---|---|---|
| 0 | Baseline + audit + blueprint + تست کامل |low| خیر |
| 1 | بستن Device Action truth (در جریان: نمایش مشروط Doze action) |low| خیر |
| 1b | اصلاح مستندات STALE کپسول/معماری |low| خیر |
| 2 | Clitic/typo فارسی + تست |low| خیر |
| 2b | ShellResult parity test (بدون refactor) |low| خیر |
| 3 | ContextAssembler واحد |medium| بله (طرح) |
| 4 | QEMU/rootfs spike ایزوله + اندازهگیری |medium| بله (اسپایک) |
| 5 | Compose parity ماتریسی |high| بله |
| 6 | Multi-agent / DNA drift / Linux wizard |high| بله |

**هیچ Phaseای فقط با نوشتن مستند «تکمیلشده» اعلام نمیشود.**

---

## ضمیمه — منابع شواهد

`XGPT_DEEP_AUDIT.md`, `XGPT-VERIFICATION-LOG.md`, `XGPT-ENGINEERING-REGISTRY.json`,
`pytest-full-green2.log` (RC=1، ناقص/منسوخ برای تست اصلاحشده)، `pytest-full-green3.log` (در جریان)،
`fe-test-final.log`, `apk-build2.log`, `/api/v1/health` زنده.
