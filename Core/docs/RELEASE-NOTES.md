# XGPT OS 0.3.2 — سخت‌سازی هستهٔ مهندسی خودمختار (N.33)

این انتشار وضعیت واقعی N.33 را روی همان معماری واحد XGPT منتشر می‌کند: یک هسته، یک Runtime، یک Model Gateway، یک مسیر اجرا. هیچ Router/MissionManager/ExecutionGateway موازی اضافه نشده و داده/DB زندهٔ کاربر دست‌نخورده باقی مانده است.

## چه چیزی در این به‌روزرسانی واقعی شد

- **اجرای کم‌دسترسی OpenCode:** `opencode.delegate` فقط مجوزهای معتبر (`read/edit/test/shell/install_packages/git_push`) را می‌پذیرد، کانفیگ/محیط ایزوله می‌سازد، خروجی را محدود و redact می‌کند، و در timeout/cancel کل process-group را می‌بندد.
- **حقیقت Model Gateway:** Router فقط مسیر tool-capable را برای کار عملیاتی انتخاب می‌کند، تناسب context window را بررسی می‌کند، retry نماییِ محدود با jitter دارد، fallback را فقط برای خطاهای قابل‌بازیابی انجام می‌دهد، و `selected_model_id`/`actual_model_id`/دلیل fallback را ثبت می‌کند.
- **چرخهٔ عمر مأموریت و بازیابی:** مراحل `inspect → plan → approval → execute → diff → test → verify → complete` با رویداد پایدار ثبت می‌شوند؛ قبل از تغییر فایل baseline گرفته می‌شود؛ تست/راستی‌آزمایی ناموفق باعث rollback محدودِ فایل‌های همان مأموریت می‌شود؛ restart مأموریت‌های نیمه‌کاره را `interrupted` می‌کند.
- **تله‌متری Backend-محور در UI:** endpoint جدید `GET /api/v1/missions/{id}/telemetry` و پنل فارسی RTL موبایل‌محور «Mission Telemetry» وضعیت واقعی مأموریت، مدل انتخابی/واقعی، مصرف توکن/زمینه، سلامت ارائه‌دهنده، retry/fallback، approval، diff، تست، rollback و سلامت runtime را نشان می‌دهد.

## شواهد راستی‌آزمایی (بدون ادعای جعلی)

- Backend هدفمند: 113 passed؛ سناریوهای N.33: 7 passed؛ reliability: 11 passed؛ batch گسترده runtime/security/router: 264 passed؛ batch اضافه app/config/model/free-tier/mission22: 61 passed؛ layout: 2 passed.
- Frontend: 40 فایل تست / 229 تست pass، `typecheck` و `lint` با RC=0.
- ایستا: `compileall`، `pyflakes` فایل‌های تغییرکرده، و `git diff --check` با RC=0.
- شواهد زندهٔ ایزوله: OpenCode اجازهٔ read/edit/test داد و دسترسی `.env`/shell/git push/pip/external را رد کرد؛ cancel/timeout فرزند را kill کرد؛ bugfix واقعی `calc.py` با pytest سبز تأیید شد؛ مسیر Core Router → LiteLLM برای `groq-oss-20b` پاسخ `OK` با selected==actual داد.

## محدودیت‌های صادقانه

- این commit شامل کارهای WIP/N.32/N.33 در درخت محلی است؛ سرویس زندهٔ `:41813` restart/deploy نشده و DB زنده تغییر نکرده است.
- APK امضاشدهٔ موجود دست‌نخورده باقی مانده؛ ساخت/نصب APK جدید و E2E دستی Android 16 در این مرحله اجرا نشده.
- مسیر بیرونی LiteLLM `pollinations-free` به‌دلیل مدل upstream منقضی (`openai/gpt-6-luna:classic`) همچنان HTTP 400 می‌دهد و خارج از دامنهٔ این patch است.
- commit/push با تأیید صریح مالک انجام شده است.
