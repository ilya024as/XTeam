# استراتژی لینوکس XGPT — Debian-first Two-Plane Runtime

تاریخ: ۲۰۲۶-۱۲-۱۵
وضعیت: IMPLEMENTED/TESTED در سطح Core؛ APK rebuild/install و اثبات Debian روی دستگاه `UNVERIFIED` / نیازمند تأیید.

## چرا این روش
روش قبلی (proot داخل کپسول مستقل) در `targetSdk 34` توسط SELinux (`execute_no_trans` روی app-data) مسدود است. XGPT به‌جای تضعیف `targetSdk` یا ادعای دروغ «لینوکس»، یک قرارداد قطعی و مخصوص همین پروژه پیاده کرد: **Debian-first Two-Plane**.

## دو صفحهٔ اجرا
1. **Plane A — کپسول مستقل اندروید (همیشه در دسترس):**
   - Python Core داخل APK (`libxgptpython.so` + `linker64`) + پوستهٔ اندروید + Workspace خصوصی مشترک.
   - صادقانه با profile `capsule-android` گزارش می‌شود؛ هرگز «Linux» نامیده نمی‌شود.
   - پل انسانی موجود «راه‌اندازی هوشمند لینوکس» (RUN_COMMAND به Termux) یک کانتینر Debian و پروژه را در Termux آماده می‌کند.
2. **Plane B — لینوکس واقعی Debian (اختیاری روی میزبان Termux):**
   - `proot-distro` + توزیع `debian` (اکنون `DEFAULT_DISTRO` و `PREFERRED_DISTRO`).
   - نصب/اجرا فقط از مسیرهای تایپ‌شدهٔ `environment.bootstrap` / `environment.install` / `environment.exec` با تأیید تک‌مصرف؛ خروجی واقعی `proot-distro` در UI.
   - نصب‌ها idempotent هستند، لاگ قبلی چرخشی حفظ می‌شود و state گیرکرده در startup به FAILED سازگار تبدیل می‌شود.

## قرارداد ماشین‌خوان (`EnvironmentManager.linux_runtime_plan()`)
خروجی فقط‌خواندنی در `GET /api/v1/environment` (`environment.linux_runtime`) و `GET /api/v1/runtime/supervisor` (`linux`):
- `capsule-android` → `ready=false`, `next_action=capsule-bridge`, دلایل واقعی SELinux/عدم وجود prefix.
- `debian-prereq-missing` → `next_action=bootstrap`.
- `debian-proot-pending` → `next_action=install`.
- `debian-proot` → `ready=true`, `real_linux_available=true`, `current_process_linux=false`.
- `debian-container` / `proot-container` / `linux-host` → `current_process_linux=true`.

`RuntimeSupervisor` این وضعیت را در check با id=`linux` گزارش می‌کند (WARN وقتی لینوکس واقعی در دسترس نیست؛ critical نیست تا کپسول مستقل همچنان READY باشد).

## شواهد این revision
- تست‌های `test_mission18_runtime.py` (شامل قرارداد پنج‌حالته) + `test_environment.py` + `test_capsule_model_env.py` → RC0.
- Frontend target 4 فایل/12 تست + lint/typecheck/build → RC0.
- APK/دستگاه: بدون rebuild/install؛ وضعیت قبلی در `XGPT-APK-BUILD-AND-DEVICE-VERIFICATION.md`.
