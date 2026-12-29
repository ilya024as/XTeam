import { Icon } from './Icon';
import type {
  LiveModel,
  LiveModelsReport,
  LiveProviderPing,
  ProfessionalModel,
} from './api';
import { formatDate } from './presentation';

type Props = { report: LiveModelsReport };

function latency(value: number | null | undefined): string {
  if (value === null || value === undefined || value <= 0) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
}

/** Stable Persian labels for backend failure kinds; raw upstream text is never shown. */
const FAILURE_KIND_FA: Record<string, string> = {
  auth: 'احراز هویت',
  rate_limited: 'محدودیت نرخ',
  rate_limit: 'محدودیت نرخ',
  region_blocked: 'مسدودی منطقهٔ شبکه',
  policy_blocked: 'سیاست امنیتی ارائه‌دهنده',
  timeout: 'مهلت',
  empty_content: 'پاسخ خالی',
  catalog: 'کاتالوگ',
  network: 'شبکه',
  not_found: 'یافت نشد',
  provider_error: 'خطای ارائه‌دهنده',
  pow_unavailable: 'حل‌کنندهٔ اثبات کار در دسترس نیست',
  unsupported_capability: 'قابلیت پشتیبانی‌نشده در این مسیر',
  other: 'سایر',
};

function failureKindLabel(kind: string | null | undefined): string | null {
  if (!kind) return null;
  return FAILURE_KIND_FA[kind] ?? null;
}

/** Coarse categories only: raw upstream error text is never shown to the user. */
function rejectionSummary(rejected: LiveModel[]): string[] {
  const counts = { auth: 0, quota: 0, timeout: 0, blocked: 0, other: 0 };
  for (const item of rejected) {
    const kind = item.failure_kind ?? '';
    const text = `${kind} ${item.reason ?? ''} ${item.http_status ?? ''} ${item.ping_http_status ?? ''}`.toLowerCase();
    // A 403 can be a country/network block, not a bad key. Classify the field
    // the backend actually observed before falling back to status matching.
    if (kind === 'region_blocked' || kind === 'policy_blocked') counts.blocked += 1;
    else if (kind === 'auth' || /401|403|unauthor|forbidden|auth|invalid key/.test(text)) counts.auth += 1;
    else if (kind === 'rate_limited' || /429|quota|rate limit/.test(text)) counts.quota += 1;
    else if (kind === 'timeout' || /timeout|timed out/.test(text)) counts.timeout += 1;
    else counts.other += 1;
  }
  const summary: string[] = [];
  if (counts.auth) summary.push(`احراز هویت: ${counts.auth}`);
  if (counts.quota) summary.push(`سهمیه: ${counts.quota}`);
  if (counts.blocked) summary.push(`مسدودی شبکه: ${counts.blocked}`);
  if (counts.timeout) summary.push(`تایم‌اوت: ${counts.timeout}`);
  if (counts.other) summary.push(`سایر: ${counts.other}`);
  return summary;
}

function retryNote(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || seconds <= 0) return null;
  return `تلاش مجدد پس از ${Math.ceil(seconds)} ثانیه`;
}

/** Compact provider ping cards: HTTP status + latency, animated live dot. */
function ProviderPings({ providers }: { providers: LiveProviderPing[] }) {
  if (providers.length === 0) return null;
  const okCount = providers.filter((row) => row.ok).length;
  return (
    <div className="gateway-provider-pings" aria-label="پینگ ارائه‌دهنده‌ها">
      <div className="gateway-pings-head">
        <strong>پینگ ارائه‌دهنده‌ها</strong>
        <span className="gateway-pings-count">
          {okCount} از {providers.length} پاسخ‌گو
        </span>
      </div>
      <ul className="gateway-ping-grid">
        {providers.map((row) => (
          <li
            key={row.provider_id}
            className={`gateway-ping-card ${row.ok ? 'is-ok' : 'is-error'}`}
            dir="ltr"
            title={row.ok ? 'پاسخ HTTP سالم' : row.auth_error ? 'رد احراز هویت' : 'خطا'}
          >
            <span className="gateway-ping-dot" aria-hidden="true" />
            <code>{row.provider_id}</code>
            <span className="gateway-ping-status">
              {row.http_status === null ? '—' : `HTTP ${row.http_status}`}
            </span>
            <span className="gateway-ping-latency">{latency(row.latency_ms)}</span>
            {row.ok ? (
              <span className="model-badge model-badge-verified">سالم</span>
            ) : (
              <span className="model-badge">{row.auth_error ? 'رد احراز هویت' : 'خطا'}</span>
            )}
            {retryNote(row.retry_after_seconds) && (
              <span className="gateway-ping-retry">{retryNote(row.retry_after_seconds)}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Collapsible secondary group: keeps the screen calm until the owner opens it. */
function FoldSection({
  className,
  label,
  title,
  count,
  tone,
  children,
}: {
  className: string;
  label: string;
  title: string;
  count: number;
  tone: 'warn' | 'danger' | 'muted';
  children: React.ReactNode;
}) {
  if (count === 0) return null;
  return (
    <details className={`gateway-live-fold gateway-fold-${tone} ${className}`}>
      <summary aria-label={label}>
        <span className="gateway-fold-title">{title}</span>
        <span className="gateway-fold-count">{count.toLocaleString('fa-IR')}</span>
        <span className="gateway-fold-chevron" aria-hidden="true">
          <Icon name="chevron" size={14} />
        </span>
      </summary>
      {children}
    </details>
  );
}

/** Professional (paid) models: real catalog ping only, never a billable call. */
function ProfessionalModels({ models }: { models: ProfessionalModel[] }) {
  if (models.length === 0) return null;
  return (
    <FoldSection
      className="gateway-professional"
      label="مدل‌های حرفه‌ای"
      title="مدل‌های حرفه‌ای (پینگ کاتالوگ — بدون فراخوانی پولی)"
      count={models.length}
      tone="muted"
    >
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span>پینگ HTTP {model.ping_http_status ?? '—'}</span>
                <span>تأخیر {latency(model.ping_latency_ms)}</span>
                {failureKindLabel(model.failure_kind) && (
                  <span>وضعیت: {failureKindLabel(model.failure_kind)}</span>
                )}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </FoldSection>
  );
}

/** Routes whose credential upstream rejected: visible, never hidden. */
function AuthBlocked({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <FoldSection
      className="gateway-auth-blocked"
      label="مسیرهای ردشده با احراز هویت"
      title="مسیرهای ردشده با احراز هویت (بدون تلاش مجدد)"
      count={models.length}
      tone="danger"
    >
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span className="model-badge">احراز هویت</span>
                <span>
                  مدارک این مسیر توسط ارائه‌دهنده رد شده است؛ تا اصلاح کلید
                  استفاده نمی‌شود.
                </span>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </FoldSection>
  );
}

/** Free routes waiting out a real 429 cooldown: honest countdown, no probe. */
function CoolingDown({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <FoldSection
      className="gateway-cooling"
      label="مسیرهای در حال خنک‌سازی محدودیت نرخ"
      title="در حال خنک‌سازی محدودیت نرخ (بدون درخواست تازه)"
      count={models.length}
      tone="warn"
    >
      <ul className="gateway-live-list">
        {models.map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span className="model-badge">محدودیت نرخ</span>
                {retryNote(model.retry_after_seconds) && (
                  <span>{retryNote(model.retry_after_seconds)}</span>
                )}
                <span>پس از پایان شمارش معکوس دوباره بررسی می‌شود.</span>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </FoldSection>
  );
}

/** Free catalog routes skipped to protect a provider's remaining quota. */
function Deferred({ models }: { models: LiveModel[] }) {
  if (models.length === 0) return null;
  return (
    <FoldSection
      className="gateway-deferred"
      label="مدل‌های بررسی‌نشده به‌دلیل سهمیه"
      title="بررسی‌نشده در این اجرا (سهمیهٔ پینگ)"
      count={models.length}
      tone="muted"
    >
      <ul className="gateway-live-list">
        {models.slice(0, 8).map((model) => (
          <li className="gateway-live-item" key={model.route_key}>
            <div className="gateway-live-body">
              <div className="gateway-live-head">
                <strong dir="auto">{model.name}</strong>
                <code dir="ltr">{model.route_key}</code>
              </div>
              <div className="gateway-live-meta">
                <span>آزاد و در کاتالوگ؛ برای دیدن نتیجه، «تشخیص زنده» با حالت عمیق اجرا شود.</span>
              </div>
            </div>
          </li>
        ))}
        {models.length > 8 ? (
          <li className="gateway-live-empty">… و {models.length - 8} مدل دیگر</li>
        ) : null}
      </ul>
    </FoldSection>
  );
}

/** Compact, RTL-aware cards for the live responsive/free-model report. */
export function LiveModelsList({ report }: Props) {
  const rejections = rejectionSummary(report.rejected ?? []);
  const authBlocked = report.auth_blocked ?? [];
  const coolingDown = report.cooling_down ?? [];
  const deferred = report.deferred ?? [];
  const professional = report.professional ?? [];
  const providerPings = report.providers ?? [];
  const liveCount = report.models.length;

  return (
    <>
      <div className="gateway-live-summary" role="status" aria-live="polite">
        <span className="gateway-stat gateway-stat-live">
          <span className="gateway-live-beacon" aria-hidden="true" />
          زنده
        </span>
        <span className="gateway-stat gateway-stat-ok">پاسخگو: {report.responsive_count}</span>
        <span className="gateway-stat">بررسی شد: {report.checked}</span>
        <span className="gateway-stat">حذف شده: {report.excluded.paid_or_unknown_price} پولی/ناشناخته</span>
        <span className="gateway-stat">حذف شده: {report.excluded.non_responsive} بی‌پاسخ</span>
        {report.excluded.auth_blocked ? (
          <span className="gateway-stat gateway-stat-warn">
            رد احراز هویت: {report.excluded.auth_blocked}
          </span>
        ) : null}
        {report.excluded.professional_catalog_only ? (
          <span className="gateway-stat">مدل حرفه‌ای: {report.excluded.professional_catalog_only}</span>
        ) : null}
        {coolingDown.length ? (
          <span className="gateway-stat gateway-stat-warn">در خنک‌سازی نرخ: {coolingDown.length}</span>
        ) : null}
        {deferred.length ? (
          <span className="gateway-stat">بررسی‌نشده (سهمیه): {deferred.length}</span>
        ) : null}
        {rejections.map((item) => (
          <span className="gateway-stat gateway-stat-danger" key={item}>
            ردشده · {item}
          </span>
        ))}
        {report.cached ? (
          <span className="gateway-stat gateway-stat-muted">
            کش‌شده ({Math.round(report.cache_age_seconds ?? 0)}s)
          </span>
        ) : null}
        <span className="gateway-stat gateway-stat-time" dir="ltr">
          {formatDate(report.checked_at)}
        </span>
      </div>
      <ProviderPings providers={providerPings} />
      {liveCount === 0 ? (
        <div className="gateway-live-empty gateway-live-empty-card">
          <span className="gateway-live-empty-icon" aria-hidden="true">
            <Icon name="activity" size={18} />
          </span>
          <p>
            {coolingDown.length
              ? 'همهٔ مسیرهای رایگان در دورهٔ خنک‌سازی محدودیت نرخ (HTTP 429) هستند؛ این خطا نیست و پس از پایان شمارش معکوس دوباره پاسخ می‌دهند.'
              : rejections.length || authBlocked.length
                ? 'هیچ مدل رایگان پاسخگویی یافت نشد؛ دلایل رد در خلاصه نمایش داده شد.'
                : 'هیچ مدل رایگان پاسخگویی یافت نشد. کلید ارائه‌دهنده را بررسی کنید، سپس دوباره «تشخیص زنده» را اجرا کنید.'}
          </p>
        </div>
      ) : (
        <ol className="gateway-live-list gateway-live-responsive">
          {report.models.map((model: LiveModel) => (
            <li className="gateway-live-item gateway-live-item-live" key={model.route_key}>
              <div className="gateway-live-rank" aria-hidden="true">{model.rank ?? '—'}</div>
              <div className="gateway-live-body">
                <div className="gateway-live-head">
                  <strong dir="auto">{model.name}</strong>
                  <code dir="ltr">{model.route_key}</code>
                </div>
                <div className="gateway-live-meta">
                  <span className="gateway-meta-pill">پینگ HTTP {model.ping_http_status ?? '—'}</span>
                  <span className="gateway-meta-pill">پاسخ HTTP {model.http_status ?? '—'}</span>
                  <span className="gateway-meta-pill">تأخیر {latency(model.latency_ms)}</span>
                  <span className="gateway-meta-pill">امتیاز {model.score}</span>
                  {failureKindLabel(model.failure_kind) && (
                    <span className="gateway-meta-pill gateway-meta-pill-warn">
                      دلیل: {failureKindLabel(model.failure_kind)}
                    </span>
                  )}
                  {retryNote(model.retry_after_seconds) && (
                    <span className="gateway-meta-pill">{retryNote(model.retry_after_seconds)}</span>
                  )}
                </div>
                <div className="gateway-model-badges">
                  {model.is_free && (
                    <span className="model-badge model-badge-free">
                      <Icon name="sparkles" size={11} /> رایگان
                    </span>
                  )}
                  {model.supports_tools && <span className="model-badge">ابزار</span>}
                  {model.supports_json && <span className="model-badge">JSON</span>}
                  {model.supports_reasoning && <span className="model-badge">استدلال</span>}
                  {model.input_modalities.includes('image') && <span className="model-badge">بینایی</span>}
                  {model.verified.persian && (
                    <span className="model-badge model-badge-verified">فارسی ✓</span>
                  )}
                  {model.verified.code && (
                    <span className="model-badge model-badge-verified">کد ✓</span>
                  )}
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
      <CoolingDown models={coolingDown} />
      <Deferred models={deferred} />
      <AuthBlocked models={authBlocked} />
      <ProfessionalModels models={professional} />
    </>
  );
}
