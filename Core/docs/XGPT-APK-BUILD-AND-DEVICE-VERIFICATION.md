# گزارش ساخت APK و تأیید دستگاه — Mission 18

تاریخ: ۲۰۲۶-۱۲-۱۵

## ۱. APK موجود (بررسی فقط‌خواندنی)
- مسیر: `android/app/build/outputs/xgpt.apk`
- اندازه: `34362495` بایت
- SHA-256: `8df30ca925dba62b709d1d35a564c94de671e12feaf362058c6957095413e430`
- `bash android/verify_apk.sh --require-runtime` اجرا شد: بررسی وجود فایل، سلامت zip، badging با aapt و بررسی runtime از نظر اسکریپت PASS بودند (خروجی کامل در `/data/data/com.termux/files/usr/tmp/opencode/m18-verify-apk.log`).
- badging: package `com.xgpt.os`، versionName `0.3.1`، `versionCode=106`، compileSdk 37، targetSdk 34 (minSdk 24).
- Manifest منبع: `versionCode 107` — ناهماهنگی APK قدیمی با منبع؛ APK فعلی از کد/فرانت/backend جدید ساخته نشده است.
- runtime.zip داخل assets: `34317181` بایت؛ runtime.version: `202612122056`. این بسته نیز نسبت به کد Mission 18 کهنه است.

## ۲. وضعیت Toolchain
- موجود: `java`, `javac`, `aapt`, `dx`, `zipalign`, `apksigner`, `adb`, `python3`, `node`, `npm`, `git`.
- ناموجود/ناقص: `gradle`, `kotlinc`, `aapt2`, `d8`, و `android.jar` محلی در `/data/data/com.termux/files` پیدا نشد؛ مسیر SDK موقت `/data/data/com.termux/files/usr/tmp/opencode/android-sdk` وجود ندارد.
- نتیجه: بازسازی محلی APK در این revision **BLOCKED** است. builder خارجی (طبق `android/builder/BUILDER.md`) **UNVERIFIED** است و اجرا نشد.

## ۳. دستگاه و نصب
- دستگاه شناسایی‌شده: `2412DPC0AG`، Android 17/SDK 37، `aarch64`.
- بستهٔ `com.xgpt.os` نصب است (نسخهٔ نصب‌شده با APK قدیمی هم‌خوان؛ نصب جدید انجام نشد).
- هیچ نصب، امضا، تغییر keystore یا حذف داده انجام نشد؛ این کارها نیازمند تأیید صریح مالک هستند.

## ۴. برای رسیدن به DEVICE VERIFIED
1. تصمیم و تأیید مالک برای versionCode/امضا/نصب.
2. تأمین `android.jar` و runtime.zip تازه (با فرانت build جدید).
3. اجرای build و verify، سپس نصب کنترل‌شده و تست first-launch/workspace/approval روی دستگاه.
