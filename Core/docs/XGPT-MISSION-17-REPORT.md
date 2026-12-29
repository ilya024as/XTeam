# XGPT — گزارش Mission 17: یکپارچگی API، مغز خودمختار و آمادگی انتشار

تاریخ: 2026-12-15 (زمان محلی +03:30)
مخزن: `/data/data/com.termux/files/home/work/XGPT-audit`
شاخه: `main`
مبنای شروع: `0edb829`
کامیت‌های انجام‌شده در این مأموریت:

- `f1f7fde` — رفع Finding 4، طبقه‌بندی خطاهای Provider، تست‌های Runtime و گزارش‌های ممیزی.
- `fd4433d` — استریم هوشمند گیت‌های تأیید، API/SSE در Core و رفع خطاهای Ruff مورد CI.

هیچ reset/clean/checkout مخربی انجام نشد. هیچ نوشتن مستقیم در دیتابیس زنده یا
mutation دستگاه انجام نشد. ری‌استارت سرویس فقط با اجازهٔ صریح مالک انجام شد.

---

## ۱. یافته‌های اصلاح‌شده

### Finding 4 — `/openapi.json` به‌جای JSON، HTML صفحهٔ SPA برمی‌گرداند

**وضعیت: اصلاح‌شده و روی Runtime زنده تأیید شد.**

تغییرات `Core/xgpt_os/app.py`:

- `openapi_url="/openapi.json"` همیشه فعال است (نه فقط development).
- مستندات تعاملی فقط در development روی `/api/docs` می‌مانند.
- fallback عمومی برای مسیرهای رزرو‌شدهٔ `openapi.json`, `docs`, `redoc`
  به‌جای HTML، پاسخ JSON 404 می‌دهد.
- مسیرهای `api/*` بدون route همچنان JSON 404 می‌گیرند.
- هیچ authentication/authorization روی routeهای محافظت‌شده تغییر نکرد؛
  schema فقط توضیح endpointهاست و دسترسی نمی‌دهد.

تست‌های regression در `Core/tests/test_frontend_fallback.py` (۳ تست جدید):

- schema معتبر و Content-Type درست؛
- مرز احراز هویت routeهای محافظت‌شده حفظ شده؛
- رفتار production برای `/docs` و SPA بدون overlap.

شواهد زنده پس از ری‌استارت:

```text
/openapi.json  HTTP 200  application/json  size 62689
openapi 3.1.0  paths=93  qa_gates=True  qa_stream=True
/docs          HTTP 404  application/json
/api/v1/qa/gates         HTTP 401
/api/v1/qa/gates/stream  HTTP 401
```

### Finding 1/2 (Mission 16) — طبقه‌بندی خطای Provider

**وضعیت: اصلاح‌شده در کد، با تست جداشده؛ اثبات زندهٔ رخداد واقعی `UNVERIFIED`.**

- `Access denied by security policy` → `policy_blocked` غیرقابل‌تکرار.
- `This model is not available in your country` و نشانگرهای منطقه‌ای →
  `region_blocked` غیرقابل‌تکرار.
- پیام‌های فارسی امن و قابل‌اقدام در `router._safe_failure_message`.
- تست‌های `tests/test_opencode_bridge.py` و `tests/test_gateway.py`:
  **۶۸ تست، RC=0**.

محدودیت: مشاهدهٔ زندهٔ یک پاسخ واقعی مسدودشده در زمان این مأموریت اجباری نشد.

---

## ۲. گزارش مغز خودمختار (Mission 15)

فایل `Core/docs/XGPT-AUTONOMOUS-BRAIN-REPORT.md` ساخته شد و بخش‌های A–O را
بر اساس کد واقعی، تست‌های موجود و شواهد زنده مستند می‌کند. خلاصه:

- هستهٔ قطعی + مدل + ابزارهای سیاست‌گذاری‌شده واقعی است.
- نیت فارسی، مأموریت‌ها، حلقهٔ ابزار، تأیید یک‌بارمصرف، حافظه/گراف دانش،
  مسیریابی مدل با fallback/cooldown و خودمهندسی خواندنی پیاده‌سازی شده‌اند.
- خودمختاری نامحدود، یادگیری خودکار از هر گفتگو، کنترل کامل Shizuku و اصلاح
  خودکار کد ادعا نمی‌شوند؛ برچسب‌های `PARTIAL`/`BLOCKED`/`UNVERIFIED` دارند.

---

## ۳. تست یکپارچگی Runtime واقعی

فایل: `Core/tests/test_runtime_integration.py` — **۳ تست، RC=0**

### زنجیرهٔ کامل AI → تأیید → PTY → AI

1. مأموریت از API واقعی ساخته می‌شود.
2. مدل (FakeToolRouter برای کنترل سناریو) `termux.shell.exec` را برای نوشتن
   فایل صدا می‌زند؛ `classify_command` آن را `MEDIUM` می‌کند.
3. مأموریت قبل از تأیید در `awaiting_review` می‌ماند و فایل ساخته نمی‌شود.
4. تأیید یک‌بارمصرف از `POST /api/v1/missions/{id}/approve-tool` اعمال می‌شود.
5. فایل واقعی در Workspace شل ساخته می‌شود.
6. PTY واقعی فایل را می‌خواند و سپس با دستور واقعی تغییر می‌دهد.
7. مأموریت ادامه می‌یابد و ابزار مدل `cat` محتوای به‌روزشده را به‌عنوان شاهد
   ابزار می‌خواند.
8. وضعیت مأموریت `completed`، `failure_reason=None`، رخدادهای
   `approval_applied` و `tool_result` ثبت می‌شوند.

### هویت Runtime / Workspace

- `/api/v1/health` → `status=ok`, `pid` با پروسهٔ تست یکسان.
- `/api/v1/runtime` و `/api/v1/system` با همان PID/پورت سازگارند.
- `/api/v1/shell/workspace` داخل `data_dir` است و با Workspace سرویس شل
  یکسان است.
- PTY با `cwd: "/"` با HTTP 400 رد می‌شود.

### مالکیت پروسه

- پروسهٔ فرزند مأموریت با `/proc/<pid>/stat` بررسی شد: والد همان PID Runtime.
- `cmdline` شامل دستور اجراشده بود.
- `cancel_mission` پروسه را خاتمه داد.

---

## ۴. استریم هوشمند گیت‌های تأیید (تحویل اضافه)

برای اینکه مالک مجبور به `tail` دستی نباشد و وضعیت تست‌ها قابل‌اعتماد و
قابل‌مشاهده باشد، این اجزا اضافه شدند:

| جزء | مسیر | نقش |
|---|---|---|
| موتور پارس/وضعیت | `Core/xgpt_os/core/qa_gates.py` | خواندن فقط‌خواندنی لاگ‌ها، پارس pytest/Vitest، تشخیص PID واقعی، جلوگیری از PID reuse |
| Runner/CLI | `Core/scripts/xgpt_gates.py` | اجرای گیت با متادیتای اتمیک، خروجی زنده، JSON/NDJSON |
| API | `Core/xgpt_os/api/routes/qa.py` | `GET /api/v1/qa/gates` و SSE `/api/v1/qa/gates/stream`، نیازمند نشست، بدون لاگ خام/مسیر محلی |
| OpenCode | `.opencode/commands/xgpt-gates.md` | استریم زنده بدون دست زدن مالک |
| ورک‌فلوی تأیید | `Core/scripts/verify.sh` | هر گیت از runner عبور می‌کند و exit code واقعی ذخیره می‌شود |
| مستند دستور | `.opencode/commands/xgpt-verify.md` | استفاده از استریم/runner در فرآیند تأیید |

روش‌های مقاوم‌سازی:

1. **تشخیص پروسه با `/proc` و start ticks** به‌جای اتکا به PID یا mtime.
2. **متادیتای اتمیک** (`tmp` + `os.replace`) برای جلوگیری از فایل نیمه‌نوشته.
3. **پارس محدود به ۱MiB انتهایی** با `errors="replace"` برای لاگ بزرگ/ناقص.
4. **حالت‌های RUNNING/STALLED/UNKNOWN/PASSED/FAILED** با دلیل شاهد.
5. **SSE کران‌دار** با heartbeat، پایان در حالت terminal و محافظت نشست.
6. **حذف مسیر/لاگ خام از API** و اعتبارسنجی `run_id` برای جلوگیری از path traversal.
7. **سازگاری با لاگ‌های قدیمی** (بدون metadata) و لاگ‌های جدید runner.
8. **خروجی حرفه‌ای TTY/غیرTTY و JSON** برای CLI/OpenCode/اتوماسیون.

تست‌ها: `Core/tests/test_qa_gates.py` — **۶ تست، RC=0**، شامل:
پارس زنده/پایان pytest، FAILED و exit code، لاگ کهنه، PID reuse، Vitest،
runner واقعی، API محافظت‌شده و SSE، و عدم افشای مسیر/لاگ.

شواهد زنده پس از ری‌استارت:

```text
XGPT SMART GATES  run=mission17  overall=RUNNING  passed=1 failed=0 running=1 total=5
  ● RUNNING backend-tests      [########..]  85%
  ✓ PASSED  frontend-tests     [##########] 100%  tests=213/213 files=37/37
  logs: ~/.local/share/xgpt-os/qa
```

پس از ری‌استارت:
`GET /api/v1/qa/gates` و `/stream` از OpenAPI حذف نشده‌اند و بدون نشست 401
می‌دهند؛ در محیط تست جداشده، پاسخ authenticated و SSE واقعاً دریافت شد.

---

## ۵. نتیجهٔ گیت‌های اجراشده

| گیت | دستور | نتیجه |
|---|---|---|
| Ruff (دقیقاً CI) | `.venv/bin/python -m ruff check xgpt_os tests ../Installer.py ../request.py` | **All checks passed — RC=0** |
| Pyflakes | `.venv/bin/python -m pyflakes xgpt_os tests` | **RC=0** |
| تست‌های هدفمند Mission 17 | `pytest tests/test_qa_gates.py tests/test_runtime_integration.py tests/test_frontend_fallback.py tests/test_device_security_invariants.py -q` | **RC=0** |
| Runtime/Security | `pytest tests/test_runtime_routes.py tests/test_security.py tests/test_security_headers.py tests/test_single_runtime_identity.py -q` | **RC=0** |
| Provider/Gateway | `pytest tests/test_opencode_bridge.py tests/test_gateway.py -q` | **۶۸ passed — RC=0** |
| Frontend tests | `npm test` (از `Core/frontend`) | **۲۱۳/۲۱۳ — RC=0** |
| Frontend lint | `npm run lint` | **RC=0** |
| Frontend typecheck | `npm run typecheck` | **RC=0** |
| `git diff --check` | از ریشه | **RC=0** |
| Full backend (نسخهٔ قبل از استریم) | `pytest tests/ -q` → `mission17-pytest-full.log` | **FULL_RC=0** (برای commit `f1f7fde`؛ شامل تست‌های جدید استریم نیست) |
| Full backend (نسخهٔ جاری `fd4433d`) | `pytest tests/ -q` → `mission17b-pytest-full.log` | **FULL_RC=0** — شامل تست‌های جدید استریم هوشمند |

### ری‌استارت و سلامت زنده

- `sv restart xgpt` → **RC=0**
- PID جدید `26847`، `mode=service`، `supervisor=running`
- `/api/v1/health` → `status=ok`، commit لودشده `fd4433d`
- `/openapi.json` → JSON معتبر با ۹۳ مسیر
- `/docs` → JSON 404 در production
- endpointهای QA بدون نشست → 401

---

## ۶. کارهای اجرانشده / تأییدنشده

| مورد | وضعیت |
|---|---|
| مشاهدهٔ بصری UI با مرورگر/اسکرین‌شات | `UNVERIFIED` — ابزار در دسترس نبود |
| فراخوانی authenticated زندهٔ `/api/v1/qa/gates` روی دیتابیس زنده | انجام نشد؛ برای پرهیز از نوشتن session در DB زنده. معادل آن در TestClient جداشده با نشست واقعی تست شد. |
| اثبات زندهٔ classification `policy_blocked`/`region_blocked` روی پاسخ واقعی Provider | `UNVERIFIED` — تست جداشده سبز است |
| Shizuku/rish | `BLOCKED` — پروسه/شناسهٔ معتبر وجود ندارد |
| APK محصول | `BLOCKED` — نسخه/ابزار/امضا و تصمیم مالک |
| CI از راه دور GitHub | `UNVERIFIED` — API عمومی 404 داد؛ اما دستور محلی دقیق CI RC=0 است |
| Full suite جاری | **انجام شد: FULL_RC=0** (`qa/mission17b-pytest-full.log`) |

---

## ۷. ریسک‌های باقی‌مانده

- متن `Autopilot._introduce` بعضی توانمندی‌ها را بدون قید شرایط زنده بیان می‌کند
  (ریسک صداقت محصولی؛ گزارش مغز آن را مستند کرده است).
- ریشهٔ `WorkspaceTools` (ریشهٔ مخزن) با `ShellService`/PTY
  (`data_dir/shell-workspace`) یکی نیست؛ باید در UI و مستندات روشن بماند.
- استریم گیت‌ها فقط خواندنی است و لاگ/متادیتا را از مسیر QA می‌خواند؛ نباید
  به یک مسیر دلخواه قابل‌کنترل توسط کاربر تبدیل شود (اعتبارسنجی run_id و
  فیلتر مسیر implemented است).
- نتیجهٔ full suite باید برای commit فعلی جداگانه تأیید شود؛ نتیجهٔ سبز
  نسخهٔ قبلی به‌عنوان شاهد نسخهٔ جاری استفاده نمی‌شود.

---

## ۸. آمادگی کامیت

- تغییرات اصلی در دو commit تمیز `f1f7fde` و `fd4433d` کامیت و پوش شده‌اند.
- هیچ تغییر کامیت‌نشدهٔ مربوط به کد در زمان نگارش وجود ندارد؛ فقط این گزارش
  و به‌روزرسانی‌های دفتر شاهد در صورت ثبت، تغییر جدید خواهند بود.
- پیش از هر commit بعدی: نتیجهٔ full suite جاری، `ruff`، `pyflakes` و
  `git diff --check` باید دوباره بررسی شود.
- هیچ commit/push جدیدی بدون تأیید صریح مالک انجام نمی‌شود.
