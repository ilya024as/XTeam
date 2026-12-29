import { useState } from 'react';
import { Icon, type IconName } from './Icon';
import type { MissionTelemetry, RuntimeTelemetryHealth } from './api';

const EXECUTION_STATUS: Record<
  string,
  { label: string; tone: string; icon: IconName; hint: string }
> = {
  RUNNING: {
    label: 'در حال اجرا',
    tone: 'running',
    icon: 'activity',
    hint: 'موتور در حال اجرای واقعی گام‌هاست',
  },
  WAITING_APPROVAL: {
    label: 'در انتظار تأیید',
    tone: 'waiting',
    icon: 'lock',
    hint: 'تا تصمیم شما هیچ تغییری اعمال نمی‌شود',
  },
  DEGRADED: {
    label: 'تحلیل‌رفته',
    tone: 'degraded',
    icon: 'alert',
    hint: 'مسیر مدل یا سرویس با خطا روبه‌رو شده است',
  },
  FAILED: {
    label: 'ناموفق',
    tone: 'failed',
    icon: 'close',
    hint: 'اجرا شکست خورد یا راستی‌آزمایی رد شد',
  },
  VERIFIED: {
    label: 'راستی‌آزمایی‌شده',
    tone: 'verified',
    icon: 'shieldCheck',
    hint: 'تغییرات با آزمون‌های واقعی تأیید شده‌اند',
  },
  COMPLETED: {
    label: 'تکمیل‌شده',
    tone: 'completed',
    icon: 'check',
    hint: 'پاسخ بدون تغییر فایل یا نیاز به آزمون ثبت شد',
  },
};

const STAGE_LABELS: Record<string, string> = {
  inspect: 'بازبینی',
  plan: 'برنامه‌ریزی',
  approval: 'تأیید',
  execute: 'اجرا',
  diff: 'تفاوت فایل‌ها',
  test: 'آزمون',
  verify: 'راستی‌آزمایی',
  complete: 'تکمیل',
};

const ROLLBACK_LABELS: Record<string, string> = {
  not_needed: 'نیازی نبود',
  kept_verified: 'حفظ شد (راستی‌آزمایی‌شده)',
  rolled_back: 'بازگردانده شد',
  nothing_to_rollback: 'چیزی برای بازگردانی نبود',
  partial: 'بازگردانی ناقص',
  failed: 'بازگردانی ناموفق',
  not_rolled_back: 'بازگردانده نشد',
};

const TEST_LABELS: Record<string, string> = {
  passed: 'همهٔ آزمون‌ها قبول',
  failed: 'آزمون ناموفق',
  no_test_target: 'آزمون مرتبطی پیدا نشد',
  no_changes: 'تغییری ثبت نشد',
  not_run: 'آزمونی اجرا نشده',
  recorded: 'نتیجهٔ ثبت‌شده',
};

function faNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toLocaleString('fa-IR');
}

function shortModel(value: string | null | undefined): string {
  const text = (value ?? '').trim();
  if (!text) return '—';
  return text.length > 44 ? `${text.slice(0, 41)}…` : text;
}

/**
 * Backend-backed execution telemetry. Every number, state and diff shown here
 * comes from the Core telemetry endpoint; the UI never invents progress.
 */
export function MissionTelemetryPanel({
  telemetry,
  runtimeHealth,
}: {
  telemetry: MissionTelemetry | null;
  runtimeHealth?: RuntimeTelemetryHealth | null;
}) {
  const [diffOpen, setDiffOpen] = useState(false);
  if (!telemetry) return null;
  const statusMeta = EXECUTION_STATUS[telemetry.execution_status] ?? {
    label: telemetry.execution_status || 'نامشخص',
    tone: 'unknown',
    icon: 'activity' as IconName,
    hint: 'وضعیت از بک‌اند خوانده شده است',
  };
  const model = telemetry.model;
  const usage = telemetry.usage;
  const providerHealth = telemetry.provider_health;
  const changes = telemetry.changes;
  const tests = telemetry.tests;
  const rollback = telemetry.rollback;
  const approval = telemetry.approval;
  const timeline = (telemetry.timeline ?? []).slice(-8);
  const testTone = tests.status === 'passed'
    ? 'success'
    : tests.status === 'failed'
      ? 'danger'
      : 'neutral';
  const rollbackTone = rollback.status === 'rolled_back' || rollback.status === 'kept_verified'
    ? 'success'
    : rollback.status === 'failed' || rollback.status === 'partial'
      ? 'danger'
      : 'neutral';
  const runtimeStatus = runtimeHealth?.status ?? 'unknown';

  return (
    <section
      className={`telemetry-panel telemetry-${statusMeta.tone}`}
      aria-label="تلمتری اجرای ماموریت"
      data-execution-status={telemetry.execution_status}
    >
      <header className="telemetry-head">
        <span className={`telemetry-status telemetry-status-${statusMeta.tone}`}>
          <Icon name={statusMeta.icon} size={15} />
          <strong>{statusMeta.label}</strong>
        </span>
        {telemetry.stage && (
          <span className="telemetry-chip">
            مرحله: {STAGE_LABELS[telemetry.stage] ?? telemetry.stage}
          </span>
        )}
        <span className="telemetry-chip telemetry-chip-quiet">{statusMeta.hint}</span>
      </header>

      <div className="telemetry-grid">
        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="cpu" size={14} /> مدل انتخابی / واقعی
          </div>
          <div className="telemetry-model-pair">
            <span>
              <em>انتخابی</em>
              <code dir="ltr" title={model.selected_model_id ?? ''}>
                {shortModel(model.selected_model_id)}
              </code>
            </span>
            <span>
              <em>واقعی</em>
              <code dir="ltr" title={model.actual_model_id ?? ''}>
                {model.actual_model_id ? shortModel(model.actual_model_id) : 'هنوز پاسخ نداده'}
              </code>
            </span>
          </div>
          <div className="telemetry-meta">
            <span>تلاش دوباره: {faNumber(model.retry_count)}</span>
            <span>
              جایگزین: {model.fallback_used ? (model.fallback_reason || 'بله') : 'خیر'}
            </span>
          </div>
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="activity" size={14} /> مصرف توکن و ظرفیت زمینه
          </div>
          <div className="telemetry-usage-row">
            <span>
              <strong>{faNumber(usage.prompt_tokens)}</strong> ورودی
            </span>
            <span>
              <strong>{faNumber(usage.completion_tokens)}</strong> خروجی
            </span>
            <span>
              <strong>{faNumber(usage.total_tokens)}</strong> کل
            </span>
          </div>
          <div className="telemetry-usage-bar" aria-hidden="true">
            <span
              style={{
                width: `${Math.max(0, Math.min(100, usage.context_utilization_pct ?? 0))}%`,
              }}
            />
          </div>
          <div className="telemetry-meta">
            <span>
              بهره‌برداری زمینه: {usage.context_utilization_pct === null
                ? '—'
                : `${faNumber(usage.context_utilization_pct)}٪`}
            </span>
            {usage.context_length ? (
              <span>سقف: {faNumber(usage.context_length)}</span>
            ) : null}
          </div>
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="shield" size={14} /> سلامت ارائه‌دهنده
          </div>
          <div className="telemetry-meta">
            <span>
              وضعیت مسیر: <strong dir="ltr">{providerHealth.state}</strong>
            </span>
            <span>تعداد مسیرها: {faNumber(providerHealth.route_count)}</span>
          </div>
          {providerHealth.providers.length > 0 && (
            <ul className="telemetry-provider-list">
              {providerHealth.providers.slice(0, 5).map((item) => (
                <li key={`${item.provider_id}/${item.model_id}`}>
                  <code dir="ltr">{shortModel(item.model_id || item.provider_id)}</code>
                  <span className={`telemetry-state telemetry-state-${item.state.toLowerCase()}`}>
                    {item.state}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="lock" size={14} /> مرکز تأیید
          </div>
          {approval.waiting && approval.pending ? (
            <div className="telemetry-approval">
              <strong>در انتظار تصمیم شما</strong>
              <code dir="ltr">{approval.pending.action_id}</code>
              {approval.pending.approval_id && (
                <span className="telemetry-meta">شناسه: {approval.pending.approval_id}</span>
              )}
            </div>
          ) : (
            <div className="telemetry-meta">تأیید معلقی وجود ندارد.</div>
          )}
        </div>

        <div className="telemetry-card telemetry-card-wide">
          <div className="telemetry-label">
            <Icon name="code" size={14} /> فایل‌های تغییرکرده و تفاوت
          </div>
          {changes.changed_files.length === 0 ? (
            <div className="telemetry-meta">تغییری نسبت به نسخهٔ پایه ثبت نشده است.</div>
          ) : (
            <>
              <ul className="telemetry-files">
                {changes.changed_files.slice(0, 8).map((file) => (
                  <li key={`${file.scope}/${file.path}`}>
                    <code dir="ltr">{file.path}</code>
                    <span className={`telemetry-file-status telemetry-file-${file.status}`}>
                      {file.status === 'added'
                        ? 'افزوده'
                        : file.status === 'deleted'
                          ? 'حذف'
                          : 'تغییر'}
                    </span>
                    <span className="telemetry-meta">
                      +{faNumber(file.additions)} / −{faNumber(file.deletions)}
                    </span>
                  </li>
                ))}
              </ul>
              {changes.diff && (
                <>
                  <button
                    type="button"
                    className="button button-quiet telemetry-diff-toggle"
                    aria-expanded={diffOpen}
                    onClick={() => setDiffOpen((value) => !value)}
                  >
                    {diffOpen ? 'بستن تفاوت' : 'نمایش تفاوت'}
                  </button>
                  {diffOpen && (
                    <pre className="telemetry-diff" dir="ltr">
                      {changes.diff}
                    </pre>
                  )}
                </>
              )}
            </>
          )}
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="tasks" size={14} /> نتیجهٔ آزمون‌ها
          </div>
          <span className={`telemetry-pill telemetry-pill-${testTone}`}>
            {TEST_LABELS[tests.status] ?? tests.status}
          </span>
          {tests.results.length > 0 && (
            <ul className="telemetry-tests">
              {tests.results.slice(0, 4).map((item) => (
                <li key={item.target} className={item.ok ? 'is-pass' : 'is-fail'}>
                  <code dir="ltr">{item.target}</code>
                  <span>{item.ok ? 'قبول' : 'ناموفق'}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="refresh" size={14} /> وضعیت بازگردانی
          </div>
          <span className={`telemetry-pill telemetry-pill-${rollbackTone}`}>
            {ROLLBACK_LABELS[rollback.status] ?? rollback.status}
          </span>
          {rollback.removed.length > 0 && (
            <div className="telemetry-meta">
              حذف‌شده: {faNumber(rollback.removed.length)} فایل
            </div>
          )}
          {rollback.restored.length > 0 && (
            <div className="telemetry-meta">
              بازیابی‌شده: {faNumber(rollback.restored.length)} فایل
            </div>
          )}
          {rollback.failed.length > 0 && (
            <div className="telemetry-meta telemetry-danger">
              ناموفق: {faNumber(rollback.failed.length)} مورد
            </div>
          )}
        </div>

        <div className="telemetry-card">
          <div className="telemetry-label">
            <Icon name="activity" size={14} /> سلامت Runtime
          </div>
          <div className="telemetry-meta">
            <span>
              وضعیت: <strong dir="ltr">{runtimeStatus}</strong>
            </span>
            {runtimeHealth?.uptime_seconds !== null && runtimeHealth?.uptime_seconds !== undefined && (
              <span>فعالیت: {faNumber(runtimeHealth.uptime_seconds)} ثانیه</span>
            )}
            {runtimeHealth?.mission_tasks !== undefined && (
              <span>وظایف فعال: {faNumber(runtimeHealth.mission_tasks)}</span>
            )}
          </div>
        </div>
      </div>

      {timeline.length > 0 && (
        <ol className="telemetry-timeline" aria-label="خط زمانی زندهٔ ماموریت">
          {timeline.map((item) => (
            <li key={item.id}>
              <span className="telemetry-timeline-dot" aria-hidden="true" />
              <span>{item.message}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
