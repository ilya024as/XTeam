# XGPT OS — معماری نهایی (Mission 18)

تاریخ: ۲۰۲۶-۱۲-۱۵
وضعیت شاهد: تغییرات Mission 18 به‌صورت uncommitted روی `main`/`5d0f9fd`؛ نصب دستگاه انجام نشده است.

## ۱. هویت واحد (تغییرناپذیر)
- یک Core: `Core/xgpt_os/app.py` → `create_app()`؛ نسخهٔ فعلی `0.3.1`.
- یک Backend و یک ModelRouter/ExecutionGateway/ApprovalManager/Database.
- یک فضای کار: `Settings.workspace_dir` = `data_dir / "shell-workspace"` (نام قدیمی حفظ شده تا دادهٔ کاربر از دست نرود). `shell_workspace` فقط alias سازگاری است.
- `WorkspaceTools` در `app.py` اکنون با ریشهٔ `settings.workspace_dir` ساخته می‌شود و در `app.state.workspace_tools` قرار دارد؛ همان ریشهٔ `ShellService` و نشست‌های PTY است.
- پوستهٔ Android فقط WebView روی همان داشبورد `127.0.0.1:41813` است؛ backend دوم نیست.

## ۲. جریان داده و اجرا
- درخواست کاربر → SPA (`Core/frontend`) → API نسخه‌دار `/api/v1` → `UnifiedGateway` → `ExecutionGateway`.
- ابزارهای فایل AI (`workspace.file.read/list/search/write/...`) و شل/PTY هر دو روی یک پوشهٔ خصوصی کار می‌کنند؛ مسیرهای ممنوع، فایل‌های راز و دایرکتوری‌های build/VCS در فهرست‌گیری امن فیلتر می‌مانند.
- نوشتن فایل همچنان از مسیر تأیید تک‌مصرف (approval) عبور می‌کند؛ مسیر جدید فقط خواندنی است.
- `RuntimeSupervisor` (`Core/xgpt_os/core/runtime_supervisor.py`) یک facade فقط‌خواندنی روی وضعیت زنده است: پلتفرم، پوشهٔ داده، اشتراک workspace بین AI و shell، سلامت DB، بستهٔ داشبورد و bind لوپ‌بک. هیچ فایل/DB/تنظیمی را تغییر نمی‌دهد و backend دوم راه نمی‌اندازد.
- APIهای جدید: `GET /api/v1/workspace` (نیازمند session؛ فهرست امن + `shared`) و `GET /api/v1/runtime/supervisor` (نیازمند session؛ checks و `ready`/`state`).

## ۳. مرز امنیتی
- احراز هویت/CSRF/ownership/approval/gateway تضعیف نشدند.
- شل/PTY در workspace محدود می‌مانند؛ `HOME` و cwd نشست‌ها همان workspace است.
- Android bootstrap در `RuntimeInstaller` (Java) و `standalone.py` باقی است؛ تغییر Java انجام نشد چون ابزار build محلی کامل نیست و بدون تست واقعی نباید ادعای تغییر کرد.

## ۴. وضعیت واقعی مؤلفه‌ها
| مؤلفه | وضعیت | شاهد |
|---|---|---|
| Workspace واحد AI+Shell+PTY | IMPLEMENTED / TESTED (backend) | `test_mission18_runtime.py` RC0 |
| API فهرست امن workspace | IMPLEMENTED / TESTED | تست session/401/فیلتر راز + frontend mock |
| RuntimeSupervisor فقط‌خواندنی | IMPLEMENTED / TESTED (backend) | تست 401/checks/idempotent read |
| UI سه‌بخش Chat/Workspace/Terminal | IMPLEMENTED / TESTED (unit/frontend) | `npm test` 214/214، lint/typecheck/build RC0 |
| Debian Linux capsule | BLOCKED | SELinux `execute_no_trans` در targetSdk 34؛ A2 شکست خورد؛ A3/A4/A5 تصمیم مالک |
| APK بازسازی/نصب | UNVERIFIED / NEEDS_APPROVAL | SDK/android.jar/Gradle ناقص؛ APK فعلی قدیمی‌تر از manifest؛ نصب انجام نشد |
