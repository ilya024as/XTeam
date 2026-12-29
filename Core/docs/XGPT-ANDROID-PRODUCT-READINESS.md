# آمادگی محصول اندروید — Mission 18

تاریخ: ۲۰۲۶-۱۲-۱۵

## وضعیت فعلی (واقعی)
- ماژول `android/` یک کپسول WebView/Java روی همان داشبورد است؛ backend داخلی Python از طریق `libxgptpython.so` + `linker64` یا مفسر استخراج‌شده اجرا می‌شود.
- `RuntimeInstaller.java`: نصب runtime خصوصی در `filesDir/runtime`، خانهٔ کاربر در `home`، نشانگر `.ready` نسخه، عدم پاک‌کردن `home`، پورت‌های جایگزین 41814/41815 و پذیرش پورت canonical 41813 در صورت سلامت.
- `MainActivity.java`: پل محدود `RuntimeBridge`؛ هیچ دستور دلخواه از WebView به اندروید اجرا نمی‌شود.
- APK موجود: `com.xgpt.os`, versionName `0.3.1`، manifest `versionCode 107` ولی APK ساخته‌شده `versionCode 106`؛ بستهٔ runtime داخل دارایی‌ها نسبت به کد فعلی کهنه است.
- `RuntimeSupervisor` جدید فقط‌خواندنی readiness را از سمت Core گزارش می‌دهد (`/api/v1/runtime/supervisor`) و Bootstrap واقعی همچنان در `RuntimeInstaller` + `standalone.py` است.

## شکاف‌های صادقانه
1. بازسازی runtime.zip با کد/فرانت فعلی و سپس APK نیاز به toolchain کامل دارد؛ در محیط فعلی `android.jar` محلی، Gradle/Kotlin/aapt2/d8 موجود نیستند. وضعیت: BLOCKED برای build محلی، UNVERIFIED برای builder خارجی.
2. نصب/به‌روزرسانی روی دستگاه `2412DPC0AG` انجام نشد (نیازمند تأیید صریح مالک) و امضای `android/keystore/debug.keystore` تغییر نکرده است.
3. بار اول (first-launch) در سطح کد موجود است ولی روی build جدید/دستگاه واقعی اثبات تازه ندارد؛ شواهد قبلی historical هستند: UNVERIFIED برای این revision.
4. Debian Linux capsule در Android 17/targetSdk 34 با محدودیت SELinux در `execute_no_trans` مسدود است؛ گزینه‌های QEMU system VM (A3) یا fallbackها (A4/A5) تصمیم و هزینهٔ جداگانه لازم دارند. ادعای «Linux» برای runtime فعلی مجاز نیست.

## گام بعدی پیشنهادی
- تصمیم مالک برای تأیید rebuild/versionCode/install یا استفاده از builder خارجی.
- در صورت تأیید، ابتدا `bash android/bundle_runtime.sh`، سپس `bash android/build_apk.sh` و `bash android/verify_apk.sh --require-runtime`، سپس نصب کنترل‌شده و تست first-launch روی دستگاه.
