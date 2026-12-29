# گزارش استقلال Runtime — Mission 18

تاریخ: ۲۰۲۶-۱۲-۱۵

## ۱. یافته‌های معماری و کد
- `Core/xgpt_os/standalone.py` (تولیدشده در بستهٔ runtime) یک workspace خصوصی `settings.shell_workspace` را در بار اول از `app/project.tar.gz` seed می‌کند؛ بسته `.env`، `.git`، venv، node_modules و keystore را حذف می‌کند.
- `RuntimeInstaller.java` مالک استخراج runtime/private home و تشخیص healthy port است؛ پورت 41813 را ترجیح می‌دهد و در صورت اشغال به 41814/41815 می‌رود. این رفتار همان runtime واحد را حفظ می‌کند.
- `RuntimeSupervisor` جدید (فقط‌خواندنی) بررسی می‌کند: platform (android-capsule/android-termux/linux/...)، نوشتنی‌بودن data_dir، یکسان‌بودن ریشهٔ WorkspaceTools و ShellService، سلامت DB، وجود `frontend/dist/index.html` و bind لوپ‌بک. خروجی `READY`/`NOT_READY` + `checks` است و هیچ mutation انجام نمی‌دهد.
- وابستگی‌های خارجی: provider/network behavior روی این محیط `UNVERIFIED`؛ Shizuku/rish `BLOCKED`؛ CI از راه دور `UNVERIFIED`.

## ۲. وضعیت Debian/Linux (صادقانه)
- پیشنهاد N4: گزینهٔ A2 (proot+QEMU در کپسول) شکست خورده؛ مانع اصلی SELinux `execute_no_trans` برای targetSdk 34 است.
- گزینهٔ باقی‌مانده A3 (QEMU system VM) سنگین/کند است و نیاز به تصمیم مالک دارد؛ A4/A5 فقط fallback هستند و نباید «Linux environment» نامیده شوند.
- بنابراین استقلال runtime فعلی به معنی «Python Core داخلی + پوستهٔ Android» است، نه Debian Linux کامل: **BLOCKED** برای Debian اجرایی داخل این کپسول.

## ۳. اثبات‌های اجراشده در این دور
- Backend هدف: `tests/test_mission18_runtime.py` + مجموعه‌های workspace/shell/terminal/runtime/views/dashboard/capsule/runtime_routes → RC0.
- Frontend: `npm test` 214/214، `npm run lint` RC0، `npm run typecheck` RC0، `npm run build` RC0.
- Backend full suite: اجرای کامل در این دور ناتمام ماند (timeout ابزار در ۱۲۰ ثانیه، خروجی ناقص)؛ بنابراین فقط مجموعه‌های هدف/جدید TESTED هستند و full-suite این revision `UNVERIFIED` است.
- `git diff --check` و pyflakes جداگانه ثبت شده‌اند.
