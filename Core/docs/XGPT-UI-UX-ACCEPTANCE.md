# پذیرش UI/UX — Mission 18

تاریخ: ۲۰۲۶-۱۲-۱۵

## ۱. تغییرات اعمال‌شده
- ناوبری اصلی موبایل دقیقاً سه بخش: **گفتگو (assistant)**، **فضای کار (overview)**، **ترمینال (terminal)**؛ همهٔ ۱۴ نما همچنان در drawer/command palette و میان‌برها موجودند.
- لندینگ «فضای کار» اکنون `WorkspacePanel` است: نمایش مسیر واقعی workspace، نشان «مشترک» بر اساس پاسخ backend (`shared`)، فهرست امن فایل‌ها از `GET /api/v1/workspace`، حالت خالی/خطا/تلاش دوباره، و میان‌برهای دسترسی به پروژه، مأموریت‌ها، دستگاه، دانش پروژه، مدل/اتصال، مهندسی، محیط، استودیو، ابزارها، سلامت سیستم و تنظیمات.
- `WorkspacePanel` بعد از کارت فضای کار، `OverviewPanel` را با props `onNavigate` رندر می‌کند تا قابلیت‌های قبلی مرکز فرمان حفظ شوند.
- `TerminalPanel` prop جدید `initialTab` دارد؛ هنگام ورود از بخش ترمینال، تب `shell` فعال باز می‌شود (رفتار PTY واقعی/حالت gated حفظ شده است).
- برچسب `overview` در `dashboard_health.py` و `API /views/integrity` به «فضای کار» هم‌راستا شد؛ تست‌های health از همان `SECTION_LABELS` استفاده می‌کنند.
- استایل‌های موبایل‌اول (RTL، حداقل لمس ۴۴px، خوانایی) برای WorkspacePanel اضافه شد.

## ۲. شواهد
| بررسی | نتیجه | شاهد |
|---|---|---|
| Frontend unit/integration | PASS — 38 files / 214 tests | `m18-frontend-full.log` |
| ESLint | PASS RC0 | `m18-frontend-lint2.log` |
| TypeScript (`tsc -b`) | PASS RC0 | `m18-frontend-typecheck2.log` |
| Production build | PASS RC0، stamp `2006e0ac8d70fcfb` | `m18-frontend-build.log` |
| Backend views/guardian/health tests | PASS (در مجموعهٔ هدف + تست‌های جدید) | `m18-backend-target.log`, `m18-newtests2.log` |
| تست جدید WorkspacePanel | PASS | `WorkspacePanel.test.tsx` |
| بررسی بصری روی دستگاه/مرورگر واقعی | UNVERIFIED | انجام نشد |
| نصب/APK جدید UI | UNVERIFIED | build APK مسدود |

## ۳. نکتهٔ صداقت
تست‌ها و build و mock دامنه را پوشش می‌دهند، اما عکس/تعامل واقعی روی دستگاه یا مرورگر واقعی در این دور گرفته نشده؛ بنابراین UI visual = UNVERIFIED.
