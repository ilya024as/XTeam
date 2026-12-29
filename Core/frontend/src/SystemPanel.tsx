import { useEffect, useState } from 'react';
import {
  api,
  type Capability,
  type DashboardHealth,
  type DeviceProviderState,
  type DiagnosticsSnapshot,
  type HealthFixCandidate,
  type HealthTickSnapshot,
  type BuildCenterSnapshot,
  type BuildVerifyResult,
  type GatewayIntegrity,
  type HealingPlan,
  type LiveModelsReport,
  type SelfAuditDiagnosis,
  type SelfAuditReport,
  type UpgradeStep,
} from './api';
import { Icon } from './Icon';
import { Tabs } from './components/Tabs';
import { errorText } from './shell';

/**
 * Persian names for the evidence keys the guardian reports.
 *
 * The card used to print the raw key ("knowledge", "engineering", "terminal")
 * as the only label above each detail line, which read as an unfinished English
 * subtitle in an otherwise Persian card. The key stays visible (it is evidence
 * and it is what `xgpt status` prints), but it is now the secondary text.
 */
export const SOURCE_LABELS: Record<string, string> = {
  assistant: 'دستیار و مدل',
  capabilities: 'قابلیت‌های دستگاه',
  database: 'پایگاه‌داده',
  disk: 'فضای ذخیره‌سازی',
  engineering: 'مهندسی خودسازمانده',
  environment: 'محیط اجرا',
  gateway: 'دروازهٔ اجرا',
  imports: 'بارگذاری ماژول‌ها',
  knowledge: 'دانش‌نامه',
  memory: 'حافظه',
  missions: 'وظایف',
  port: 'پورت سرویس',
  project: 'پروژه',
  providers: 'ارائه‌دهنده‌ها',
  runtime: 'هم‌خوانی نسخه',
  settings: 'تنظیمات',
  shizuku: 'شیزوکو',
  studio: 'استودیو طراحی',
  terminal: 'ترمینال',
  tools: 'ابزارها',
};

const STATE_LABELS: Record<string, string> = {
  HEALTHY: 'سالم',
  DEGRADED: 'نیازمند توجه',
  ERROR: 'خطا',
};

const CHECK_LABELS: Record<string, string> = {
  ok: 'سالم',
  warning: 'هشدار',
  error: 'خطا',
  info: 'اطلاع',
};

const RISK_LABELS: Record<string, string> = {
  low: 'ریسک کم',
  medium: 'ریسک متوسط',
  high: 'ریسک بالا',
};

const SEVERITY_LABELS: Record<string, string> = {
  critical: 'بحرانی',
  warning: 'هشدار',
  info: 'اطلاع',
};

const RISK_LEVEL_LABELS: Record<number, string> = {
  0: 'کم',
  1: 'متوسط',
  2: 'بالا',
};

const SECTION_STATUS_LABELS: Record<string, string> = {
  PASS: 'سالم',
  WARN: 'هشدار',
  FAIL: 'خراب',
  UNKNOWN: 'نامشخص',
};

const HEALING_LEVEL_LABELS: Record<string, string> = {
  SAFE_AUTO: 'اصلاح خودکار مجاز',
  APPROVAL_REQUIRED: 'نیازمند تأیید مالک',
  OBSERVE: 'فقط مشاهده',
  BLOCKED: 'مسدود / بدون شواهد کامل',
};

/**
 * Owner-action navigation uses the same global event App already listens to
 * (see diagnostics.ts) — the button really moves the owner to the tab where
 * the typed action / provider setup lives; it never pretends to act here.
 */
function goToSection(view: string): void {
  window.dispatchEvent(new CustomEvent('xgpt:navigate', { detail: view }));
}

/** Packages still missing from the Doze allowlist, from the probe evidence. */
function dozeMissingPackages(doze: Capability | null): string[] {
  const detail = doze?.test_detail;
  if (!detail || typeof detail !== 'object') return [];
  const missing = detail.missing;
  if (Array.isArray(missing)) {
    return missing.filter((item): item is string => typeof item === 'string');
  }
  const packages = detail.packages;
  if (packages && typeof packages === 'object' && !Array.isArray(packages)) {
    return Object.entries(packages as Record<string, unknown>)
      .filter(([, allowed]) => !allowed)
      .map(([pkg]) => pkg);
  }
  return [];
}

type ModelRejectionFacts = {
  authProviders: string[];
  rateLimitedCount: number;
  otherRejectedCount: number;
};

/** Precise rejection anatomy from the cached live probe (never raw upstream text). */
function modelRejectionFacts(report: LiveModelsReport | null): ModelRejectionFacts {
  const facts: ModelRejectionFacts = {
    authProviders: [],
    rateLimitedCount: 0,
    otherRejectedCount: 0,
  };
  if (!report) return facts;
  const authProviders = new Set<string>();
  for (const item of report.rejected ?? []) {
    const kind = item.failure_kind ?? '';
    if (kind === 'auth' || item.http_status === 401) {
      if (item.provider_id) authProviders.add(item.provider_id);
    } else if (kind === 'rate_limited' || kind === 'rate_limit' || item.http_status === 429) {
      facts.rateLimitedCount += 1;
    } else {
      facts.otherRejectedCount += 1;
    }
  }
  facts.authProviders = [...authProviders];
  return facts;
}

type SystemTab = 'sections' | 'audit' | 'healing' | 'build' | 'checks' | 'history' | 'logs';

function DiagnosisCard({
  diagnosis,
  busy,
  onRepair,
}: {
  diagnosis: SelfAuditDiagnosis;
  busy: string | null;
  onRepair: (id: string, label: string) => void;
}) {
  return (
    <article className={`diagnosis-card diagnosis-${diagnosis.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[diagnosis.severity] ?? diagnosis.severity}
        </span>
        <strong>{diagnosis.title}</strong>
        <span className="diagnosis-confidence">
          اطمینان {diagnosis.confidence === 'high' ? 'بالا' : 'متوسط'}
        </span>
      </div>
      <p className="diagnosis-cause">
        <b>علت:</b> {diagnosis.cause}
      </p>
      <p className="diagnosis-fix">
        <Icon name="sparkles" size={14} />
        <span><b>راه‌حل:</b> {diagnosis.remediation}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد واقعی · <code dir="ltr">{diagnosis.id}</code></summary>
        <pre dir="ltr">{JSON.stringify(diagnosis.evidence, null, 2)}</pre>
      </details>
      {diagnosis.repair && (
        <button
          type="button"
          className="button button-quiet button-compact"
          disabled={busy !== null}
          onClick={() => onRepair(diagnosis.repair as string, diagnosis.title)}
        >
          <Icon name="refresh" size={15} />
          {busy === diagnosis.repair ? 'در حال اصلاح…' : 'اصلاح خودکار مجاز'}
        </button>
      )}
    </article>
  );
}

function UpgradeStepRow({ step }: { step: UpgradeStep }) {
  return (
    <li className={`upgrade-step upgrade-${step.severity}`}>
      <div className="upgrade-step-head">
        <strong>{step.title}</strong>
        <span className={`upgrade-chip upgrade-chip-${step.risk}`}>{RISK_LABELS[step.risk]}</span>
        <span className={`upgrade-chip ${step.automatic ? 'upgrade-chip-auto' : ''}`}>
          {step.automatic ? 'خودکار مجاز' : 'نیازمند تأیید'}
        </span>
      </div>
      <p>{step.detail}</p>
      {step.command && <code dir="ltr">{step.command}</code>}
    </li>
  );
}

export function SystemPanel() {
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null);
  const [selfcheck, setSelfcheck] = useState<SelfAuditReport | null>(null);
  const [sectionHealth, setSectionHealth] = useState<DashboardHealth | null>(null);
  // Read-only transparency: what the guardian *proposes* to repair, what it
  // last saw, and the real state of each device-access path. None of these
  // three calls executes a repair.
  const [fixes, setFixes] = useState<HealthFixCandidate[]>([]);
  const [tick, setTick] = useState<HealthTickSnapshot | null>(null);
  const [providers, setProviders] = useState<DeviceProviderState[]>([]);
  const [providersBusy, setProvidersBusy] = useState(false);
  // Owner-action evidence (read-only): the Doze capability record and the
  // cached live-model probe, so the two remaining owner decisions can be
  // stated exactly — which package, which provider, which HTTP status —
  // instead of a generic warning. Neither call mutates anything.
  const [doze, setDoze] = useState<Capability | null>(null);
  const [liveModels, setLiveModels] = useState<LiveModelsReport | null>(null);
  const [audit, setAudit] = useState<Array<Record<string, unknown>>>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [healing, setHealing] = useState(false);
  const [tab, setTab] = useState<SystemTab>('sections');
  const [healingPlan, setHealingPlan] = useState<HealingPlan | null>(null);
  const [gatewayIntegrity, setGatewayIntegrity] = useState<GatewayIntegrity | null>(null);
  const [buildCenter, setBuildCenter] = useState<BuildCenterSnapshot | null>(null);
  const [buildBusy, setBuildBusy] = useState(false);
  const [buildResult, setBuildResult] = useState<BuildVerifyResult | null>(null);
  const [notice, setNotice] = useState<{ tone: 'success' | 'warning' | 'danger'; text: string } | null>(null);

  const refresh = async (silent = false) => {
    // allSettled: one failing endpoint must never blank the whole panel
    // (e.g. a runtime still serving an older build without /dashboard/health).
    const results = await Promise.allSettled([
      api.diagnostics(),
      api.audit(),
      api.selfcheck(),
      api.dashboardHealth(),
      api.dashboardHealthFixes(),
      api.dashboardHealthTick(),
      api.deviceProviders(),
      api.capabilities(),
      api.liveModels(),
      api.healingPlan(),
      api.gatewayIntegrity(),
      api.buildCenter(),
    ]);
    const [
      diagnostics,
      auditResponse,
      auditReport,
      healthReport,
      fixesResponse,
      tickResponse,
      providersResponse,
      capabilitiesResponse,
      liveModelsResponse,
      healingResponse,
      gatewayResponse,
      buildResponse,
    ] = results;
    try {
      if (diagnostics.status === 'fulfilled') setSnapshot(diagnostics.value);
      if (auditReport.status === 'fulfilled') setSelfcheck(auditReport.value);
      if (healthReport.status === 'fulfilled') setSectionHealth(healthReport.value);
      if (fixesResponse.status === 'fulfilled') setFixes(fixesResponse.value.candidates);
      if (tickResponse.status === 'fulfilled') {
        setTick(tickResponse.value.last ?? tickResponse.value.current ?? null);
      }
      if (providersResponse.status === 'fulfilled') {
        setProviders(providersResponse.value.providers);
      }
      if (capabilitiesResponse.status === 'fulfilled') {
        setDoze(
          capabilitiesResponse.value.capabilities.find(
            (item) => item.id === 'shizuku.doze.whitelist',
          ) ?? null,
        );
      }
      if (liveModelsResponse.status === 'fulfilled') {
        setLiveModels(liveModelsResponse.value);
      }
      if (healingResponse.status === 'fulfilled') setHealingPlan(healingResponse.value);
      if (gatewayResponse.status === 'fulfilled') setGatewayIntegrity(gatewayResponse.value);
      if (buildResponse.status === 'fulfilled') setBuildCenter(buildResponse.value);
      if (auditResponse.status === 'fulfilled') {
        setAudit(
          auditResponse.value.items.filter((item) => {
            const action = String(item.action ?? '');
            return (
              action.startsWith('diagnostics.repair') ||
              action === 'selfcheck.heal' ||
              action === 'healing.safe.apply' ||
              action === 'mission.autopilot'
            );
          })
        );
      }
      const firstFailure = results.find((item) => item.status === 'rejected');
      if (!silent && firstFailure && firstFailure.status === 'rejected') {
        setNotice({ tone: 'danger', text: errorText(firstFailure.reason) });
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
    // The panel must not freeze at mount-time truth: the backend re-probes
    // every 5 minutes, so mirror it here (visible tab only, silent failures).
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refresh(true);
    }, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const repair = async (id: string, label: string) => {
    setBusy(id);
    try {
      const result = await api.repairDiagnostic(id);
      setSelfcheck(await api.selfcheck(true));
      setNotice({
        tone: 'success',
        text: `${label} اجرا شد: ${result.before} → ${result.after} (${result.duration_ms}ms)`,
      });
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(null);
    }
  };

  const rerun = async () => {
    setBusy('selfcheck');
    try {
      const report = await api.selfcheck(true);
      setSelfcheck(report);
      // A rerun must refresh every judge on screen, not only selfcheck.
      await refresh(true);
      setNotice({
        tone: 'success',
        text: `خودآزمایی کامل شد: ${report.counts.diagnoses} یافته، امتیاز ${report.health_score}`,
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(null);
    }
  };

  const heal = async () => {
    setHealing(true);
    try {
      const result = await api.selfcheckHeal();
      setSelfcheck(result.report);
      // ``ok`` only proves the repair executed; ``changed`` proves it helped.
      // Counting executions as fixes was the old dishonest message.
      const improved = result.performed.filter((item) => item.changed).length;
      const unchanged = result.performed.length - improved;
      setNotice(
        improved
          ? {
              tone: 'success',
              text: `${improved} اصلاح اثر کرد؛ وضعیت جدید: ${result.report.state}${unchanged ? ` (${unchanged} اصلاح اجرا شد اما وضعیت را عوض نکرد)` : ''}`,
            }
          : result.performed.length
            ? {
                tone: 'warning',
                text: `${result.performed.length} اصلاح اجرا شد اما وضعیت عوض نشد؛ تکرار خودکار آن عقب افتاده است. وضعیت: ${result.report.state}`,
              }
            : {
                tone: 'success',
                text: 'موردی برای اصلاح خودکار مجاز وجود نداشت؛ اقدام‌های دستی در کارت‌ها آمده است.',
              },
      );
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setHealing(false);
    }
  };

  const healSections = async () => {
    setHealing(true);
    try {
      const result = await api.dashboardHealthHeal();
      setSectionHealth(result.health);
      // Backend ``verified`` is the post-repair section proof; ``ok`` only
      // means the repair ran. Report both, never executions as fixes.
      const verified = result.attempted.filter((item) => item.verified).length;
      const executedOnly = result.attempted.filter((item) => item.ok && !item.verified).length;
      setNotice(
        result.attempted.length
          ? {
              tone: verified ? 'success' : 'warning',
              text: verified
                ? `${verified} اصلاح روی بخش‌های ناسالم اثر کرد؛ امتیاز جدید ${result.health.score} از ۱۰۰.${executedOnly ? ` (${executedOnly} اصلاح اجرا شد اما وضعیت بخش عوض نشد)` : ''}`
                : `هیچ اصلاحی روی بخش‌های ناسالم اثر نکرد؛ ${executedOnly} اصلاح اجرا شد اما وضعیت بخش عوض نشد؛ امتیاز جدید ${result.health.score} از ۱۰۰.`,
            }
          : {
              tone: 'success',
              text: `هیچ بخشی اصلاح مجاز نخواست؛ امتیاز سلامت بخش‌ها ${result.health.score} از ۱۰۰ است.`,
            },
      );
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setHealing(false);
    }
  };

  const applySafeHealing = async () => {
    setHealing(true);
    try {
      const result = await api.healingApplySafe();
      setHealingPlan(result.plan);
      setNotice(
        result.status === 'no_op'
          ? { tone: 'success', text: result.reason ?? 'هیچ یافته‌ای در فهرست سفید اصلاح خودکار نیست.' }
          : result.verified
            ? { tone: 'success', text: `اصلاح‌های مجاز اجرا و شواهد قبل/بعد تأیید شد؛ تغییر واقعی: ${result.changed ? 'بله' : 'خیر'}.` }
            : { tone: 'warning', text: `اصلاح‌ها اجرا شد اما وضعیت بهتر نشد؛ جزئیات در تاریخچهٔ اصلاح آمده است.` },
      );
      await refresh(true);
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setHealing(false);
    }
  };

  const verifyBuild = async () => {
    setBuildBusy(true);
    try {
      const result = await api.buildCenterVerify(buildCenter?.latest_artifact?.name ?? null);
      setBuildResult(result);
      setNotice({
        tone: result.ok ? 'success' : 'danger',
        text: result.ok
          ? `راستی‌آزمایی APK موفق بود: ${result.artifact ?? ''} (خروجی در مرکز بیلد).`
          : `راستی‌آزمایی APK ناموفق بود (${result.status}${result.exit_code !== undefined ? ` · exit ${result.exit_code}` : ''}).`,
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBuildBusy(false);
    }
  };

  const refreshProviders = async () => {
    setProvidersBusy(true);
    try {
      const response = await api.refreshDeviceProviders();
      setProviders(response.providers);
      const healthy = response.providers.filter((item) => item.healthy).length;
      setNotice({
        tone: 'success',
        text: `${healthy} مسیر دسترسی از ${response.providers.length} سالم پاسخ داد.`,
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setProvidersBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="screen-wrap">
        <div className="feed-loading"><span className="spinner" /> در حال اجرای خودآزمایی رانتایم…</div>
      </div>
    );
  }

  const logCheck = snapshot?.checks.find((check) => check.id === 'logs');
  const logTail = typeof logCheck?.evidence.tail === 'string' ? logCheck.evidence.tail : null;
  const dozeMissing = dozeMissingPackages(doze);
  const dozeOpen = doze?.state === 'PERMISSION_REQUIRED';
  const modelFacts = modelRejectionFacts(liveModels);
  const modelOpen =
    liveModels !== null &&
    liveModels.checked > 0 &&
    liveModels.responsive_count === 0;

  return (
    <div className="screen-wrap">
      <div className="section-heading">
        <div>
          <div className="eyebrow">خودممیزی و ریشه‌یابی</div>
          <h1>سلامت واقعی Runtime</h1>
          <p>
            هر یافته از شواهد زندهٔ همین فرایند می‌آید: بررسی‌های سلامت، امضای خطاهای لاگ،
            یکپارچگی SQLite، تازگی بیلد فرانت، کاوشگر توانایی‌ها، نتیجهٔ مأموریت‌ها، حافظهٔ
            فرایند و مجوز فایل‌ها. اصلاح‌ها فقط از فهرست مجاز اجرا می‌شوند.
          </p>
        </div>
        <button type="button" className="button button-quiet" onClick={() => void rerun()} disabled={busy !== null}>
          <Icon name="refresh" size={16} /> خودآزمایی دوباره
        </button>
      </div>

      {notice && <div className={`inline-notice inline-notice-${notice.tone}`} role="status">{notice.text}</div>}

      {snapshot && selfcheck && (
        <>
          <section className={`diagnostics-hero diagnostics-hero-${snapshot.state.toLowerCase()}`}>
            <div className="diagnostics-hero-main">
              <span className="eyebrow">وضعیت کلی</span>
              <strong>
                {sectionHealth?.rollup
                  ? (SECTION_STATUS_LABELS[sectionHealth.rollup.status] ??
                    sectionHealth.rollup.status)
                  : (STATE_LABELS[snapshot.state] ?? snapshot.state)}
              </strong>
              <small dir="ltr">{snapshot.checked_at} · {snapshot.duration_ms} ms</small>
              {sectionHealth?.rollup && (
                <small>
                  هسته {SECTION_STATUS_LABELS[sectionHealth.rollup.core] ?? sectionHealth.rollup.core}
                  {' '}· مدل {SECTION_STATUS_LABELS[sectionHealth.rollup.model] ?? sectionHealth.rollup.model}
                  {' '}· رانتایم {SECTION_STATUS_LABELS[sectionHealth.rollup.runtime] ?? sectionHealth.rollup.runtime}
                </small>
              )}
              {tick && (
                <small>
                  آخرین نگهبان: <span dir="ltr">{String(tick.checked_at).slice(0, 16).replace('T', ' ')}</span>
                  {' '}· {SECTION_STATUS_LABELS[tick.status] ?? tick.status} (امتیاز آن لحظه {tick.score})
                </small>
              )}
            </div>
            <div className="diagnostics-counts">
              <span><strong>{snapshot.counts.ok}</strong> سالم</span>
              <span><strong>{snapshot.counts.warning}</strong> هشدار</span>
              <span><strong>{snapshot.counts.error}</strong> خطا</span>
            </div>
          </section>

          {(dozeOpen || modelOpen) && (
            <section className="panel-card owner-actions" aria-labelledby="owner-actions-title">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">اقدام مالک</span>
                  <h2 id="owner-actions-title">دو تصمیم فقط با شما کامل می‌شود</h2>
                </div>
                <span className="upgrade-count">
                  {[dozeOpen, modelOpen].filter(Boolean).length} مورد باز
                </span>
              </div>

              {dozeOpen && (
                <article className="owner-action-card">
                  <div className="owner-action-head">
                    <Icon name="battery" size={18} />
                    <strong>معافیت باتری (Doze) کامل نیست</strong>
                    <span className="upgrade-chip dash-chip-warn">منتظر اجازهٔ شما</span>
                  </div>
                  <p>
                    {dozeMissing.length > 0 ? (
                      <>
                        این بسته‌ها هنوز در فهرست معافیت اندروید نیستند:{' '}
                        <code dir="ltr">{dozeMissing.join('، ')}</code>. بدون این معافیت،
                        اندروید XGPT را در پس‌زمینه می‌کشد و اتصال قطع می‌شود.
                      </>
                    ) : (
                      'فهرست معافیت باتری ناقص است و شامل همهٔ بسته‌های حیاتی نمی‌شود. بدون این معافیت، اندروید XGPT را در پس‌زمینه می‌کشد و اتصال قطع می‌شود.'
                    )}
                  </p>
                  <div className="owner-action-buttons">
                    <button
                      type="button"
                      className="button button-primary button-compact"
                      onClick={() => goToSection('capabilities')}
                    >
                      <Icon name="shieldCheck" size={15} />
                      رفتن به تب دستگاه و تأیید معاف‌سازی
                    </button>
                  </div>
                  <details className="owner-action-manual">
                    <summary>روش دستی (بدون XGPT)</summary>
                    <ol>
                      <li>تنظیمات اندروید ← برنامه‌ها ← XGPT</li>
                      <li>باتری ← «بدون محدودیت» را انتخاب کنید</li>
                      <li>برگردید و «بررسی اکنون» را در تب دستگاه بزنید</li>
                    </ol>
                  </details>
                </article>
              )}

              {modelOpen && liveModels && (
                <article className="owner-action-card">
                  <div className="owner-action-head">
                    <Icon name="sparkles" size={18} />
                    <strong>هیچ مسیر مدلی پاسخ نداده است</strong>
                    <span className="upgrade-chip dash-chip-warn">اقدام مالک</span>
                  </div>
                  <p>
                    کاوش زنده: {liveModels.checked} مسیر بررسی شد و {liveModels.responsive_count}{' '}
                    پاسخ کامل ندادند.
                    {modelFacts.authProviders.length > 0 && (
                      <>
                        {' '}
                        کلید این ارائه‌دهنده‌ها از طرف سرور رد شده است (HTTP 401):{' '}
                        <code dir="ltr">{modelFacts.authProviders.join('، ')}</code> — کلید
                        ذخیره‌شده را در تب مدل‌ها اصلاح کنید.
                      </>
                    )}
                    {modelFacts.rateLimitedCount > 0 && (
                      <>
                        {' '}
                        {modelFacts.rateLimitedCount} مسیر به سقف سهمیهٔ رایگان خورده‌اند
                        (HTTP 429) و موقتاً قابل استفاده نیستند.
                      </>
                    )}
                  </p>
                  <div className="owner-action-buttons">
                    <button
                      type="button"
                      className="button button-primary button-compact"
                      onClick={() => goToSection('gateway')}
                    >
                      <Icon name="sparkles" size={15} />
                      رفتن به تب مدل‌ها و تنظیم کلید
                    </button>
                  </div>
                  <details className="owner-action-manual">
                    <summary>دقیقاً چه کاری باید بکنم؟</summary>
                    <ol>
                      <li>در تب مدل‌ها، ارائه‌دهندهٔ ردشده را باز و کلید معتبر وارد کنید.</li>
                      <li>مسیرهای رایگانِ سقف‌خورده خودبه‌خود پس از ریست سهمیه برمی‌گردند؛ نیازی به کاری نیست.</li>
                      <li>برای مسیر پایدار، یک ارائه‌دهنده با کلید شخصی اضافه کنید.</li>
                    </ol>
                  </details>
                </article>
              )}
            </section>
          )}

          <Tabs
            ariaLabel="بخش‌های سلامت"
            value={tab}
            onChange={(next) => setTab(next as SystemTab)}
            items={[
              { id: 'sections', label: 'سلامت بخش‌ها', icon: 'server', count: sectionHealth?.sections.length },
              { id: 'audit', label: 'خودآزمایی', icon: 'activity', count: selfcheck.counts.diagnoses },
              { id: 'healing', label: 'خودترمیمی', icon: 'sparkles', count: healingPlan?.summary.total },
              { id: 'build', label: 'مرکز بیلد', icon: 'cpu' },
              { id: 'checks', label: 'بررسی‌ها', icon: 'shieldCheck', count: snapshot.counts.ok },
              { id: 'history', label: 'تاریخچهٔ اصلاح', icon: 'clock', count: audit.length },
              { id: 'logs', label: 'لاگ', icon: 'file' },
            ]}
          />

          {tab === 'sections' && (
            sectionHealth ? (
              <>
                <section className={`dash-health-hero dash-health-${sectionHealth.status.toLowerCase()}`}>
                  <div className="dash-health-score">
                    <strong>{sectionHealth.score}</strong>
                    <span>امتیاز سلامت بخش‌ها</span>
                  </div>
                  <div className="dash-health-summary">
                    <strong>{SECTION_STATUS_LABELS[sectionHealth.status] ?? sectionHealth.status}</strong>
                    <p dir="rtl">
                      {sectionHealth.sections.filter((item) => item.status === 'PASS').length} بخش سالم از{' '}
                      {sectionHealth.sections.length} · بررسی {sectionHealth.checked_at}
                    </p>
                    <button
                      type="button"
                      className="button button-quiet button-compact"
                      disabled={healing}
                      onClick={() => void healSections()}
                    >
                      <Icon name="sparkles" size={15} />
                      {healing ? 'در حال اصلاح خودکار…' : 'تشخیص و اصلاح خودکار بخش‌های خراب'}
                    </button>
                  </div>
                </section>

                <div className="dash-health-grid">
                  {sectionHealth.sections.map((section) => (
                    <article key={section.id} className={`dash-section dash-${section.status.toLowerCase()}`}>
                      <header className="dash-section-head">
                        <strong>{section.label}</strong>
                        <span className={`upgrade-chip dash-chip-${section.status.toLowerCase()}`}>
                          {SECTION_STATUS_LABELS[section.status] ?? section.status}
                        </span>
                      </header>
                      <ul className="dash-section-sources">
                        {section.sources.map((source) => (
                          <li key={source.id}>
                            <span className="dash-source-head">
                              <strong>{SOURCE_LABELS[source.id] ?? source.id}</strong>
                              <code dir="ltr">{source.id}</code>
                            </span>
                            <span>{source.detail}</span>
                          </li>
                        ))}
                      </ul>
                      {section.repair && (
                        <footer className="dash-section-repair">
                          <Icon name="refresh" size={14} />
                          <span>
                            اصلاح مجاز: <code dir="ltr">{section.repair}</code>
                          </span>
                        </footer>
                      )}
                    </article>
                  ))}
                </div>
              </>
            ) : (
              <div className="inline-notice inline-notice-danger">
                سلامت بخش‌ها در دسترس نیست؛ اگر رانتایم هنوز این نسخه را اجرا نمی‌کند آن را
                به‌روزرسانی کنید.
              </div>
            )
          )}

          {tab === 'audit' && (
            <>
              <section className={`selfcheck-hero selfcheck-${selfcheck.state.toLowerCase()}`}>
                <div className="selfcheck-score">
                  <strong>{selfcheck.health_score}</strong>
                  <span>امتیاز سلامت</span>
                </div>
                <div className="selfcheck-summary">
                  <strong>{STATE_LABELS[selfcheck.state] ?? selfcheck.state}</strong>
                  <p>
                    {selfcheck.counts.critical} بحرانی · {selfcheck.counts.warning} هشدار ·{' '}
                    {selfcheck.counts.info} اطلاع
                  </p>
                  <p className="selfcheck-formula">
                    امتیاز = ۱۰۰ − ۲۵×بحرانی − ۱۰×هشدار؛ پنجرهٔ تاریخی ۲۴ساعتهٔ مأموریت‌ها در این
                    امتیاز شمرده نمی‌شود و جدا نمایش داده می‌شود.
                  </p>
                  {selfcheck.score_basis && (
                    <p className="selfcheck-formula">
                      پایهٔ امتیاز: {selfcheck.score_basis.scored_diagnoses} یافتهٔ همین اجرا
                      {selfcheck.score_basis.excluded_historical > 0
                        ? ` · ${selfcheck.score_basis.excluded_historical} یافتهٔ تاریخی فقط برای مشاهده`
                        : ' · یافتهٔ تاریخی در این اجرا نبود'}
                    </p>
                  )}
                  <small dir="ltr">
                    {selfcheck.checked_at} · {selfcheck.duration_ms} ms
                  </small>
                </div>
                <button
                  type="button"
                  className="button button-primary button-compact"
                  onClick={() => void heal()}
                  disabled={healing || busy !== null || selfcheck.auto_repairs.length === 0}
                  title={
                    selfcheck.auto_repairs.length
                      ? `اصلاح‌های مجاز: ${selfcheck.auto_repairs.join(', ')}`
                      : 'یافته‌ای با اصلاح خودکار مجاز وجود ندارد'
                  }
                >
                  {healing ? <span className="spinner spinner-small" /> : <Icon name="sparkles" size={15} />}
                  {healing ? 'در حال اصلاح…' : 'بهینه‌سازی خودکار'}
                </button>
              </section>

              {selfcheck.health_dimensions && (
                <div className="selfcheck-dimensions">
                  <span>
                    رانتایم اکنون: <b>{selfcheck.health_dimensions.current_runtime.diagnostics_state ?? 'نامشخص'}</b>
                  </span>
                  <span>
                    ارائهدهنده: <b>{selfcheck.health_dimensions.provider.aggregate_state ?? selfcheck.health_dimensions.provider.check_status ?? 'نامشخص'}</b>
                    {selfcheck.health_dimensions.provider.auth_failed_routes.length > 0 &&
                      ` · ${selfcheck.health_dimensions.provider.auth_failed_routes.length} مسیر احراز ناموفق`}
                  </span>
                  <span>
                    مأموریتها (۲۴ ساعت): <b>{selfcheck.health_dimensions.recent_missions.recent_failure_count} شکست</b>
                    {' · '}{selfcheck.health_dimensions.recent_missions.recent_completed_count} موفق
                  </span>
                  <span>
                    تستها: <b>وارد امتیاز نشدهاند</b>
                  </span>
                </div>
              )}

              <div className="selfcheck-coverage">
                <span className="selfcheck-coverage-label">پوشش توانایی/ابزار (نه پوشش تست)</span>
                <span>
                  <strong>{selfcheck.coverage.available}</strong> از {selfcheck.coverage.capabilities} توانایی در دسترس
                </span>
                <span><strong>{selfcheck.coverage.actions}</strong> عملیات تایپ‌شده</span>
                <span><strong>{selfcheck.coverage.tools}</strong> ابزار</span>
                <span title={selfcheck.coverage.never_checked.join(', ')}>
                  <strong>{selfcheck.coverage.never_checked.length}</strong> هرگز کاوش‌نشده
                </span>
                <span title={selfcheck.coverage.probe_only.join(', ')}>
                  <strong>{selfcheck.coverage.probe_only.length}</strong> فقط‌کاوش
                </span>
              </div>

              <section className="panel-card system-fixes">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">پیشنهاد تعمیر</span>
                    <h2>ترتیب واقعی اصلاح‌ها (فقط خواندنی)</h2>
                  </div>
                  <span className="upgrade-count">{fixes.length} نامزد</span>
                </div>
                {fixes.length === 0 ? (
                  <p className="muted-copy">
                    هیچ بخشی تعمیر مجاز پیشنهاد نمی‌کند؛ این فهرست فقط از repairهای موجود ساخته می‌شود.
                  </p>
                ) : (
                  <ol className="system-fix-list">
                    {fixes.map((fix) => (
                      <li
                        key={`${fix.section}:${fix.source}`}
                        className={`system-fix system-fix-${fix.status.toLowerCase()}`}
                      >
                        <span className="system-fix-rank">{fix.rank}</span>
                        <div>
                          <strong>{fix.repair_label}</strong>
                          <small>
                            {fix.section_label} · <span dir="ltr">{fix.source}</span> · ریسک{' '}
                            {RISK_LEVEL_LABELS[fix.risk] ?? fix.risk} · هزینه {fix.cost}
                          </small>
                          <p dir="auto">{fix.expected_effect}</p>
                        </div>
                      </li>
                    ))}
                  </ol>
                )}
                <p className="muted-copy">
                  این فهرست هیچ‌چیز را اجرا نمی‌کند؛ اجرای هر اصلاح فقط از دکمهٔ همان بخش یا
                  خودآزمایی ممکن است.
                </p>
              </section>

              <section className="panel-card upgrade-plan">
                <div className="panel-heading">
                  <div>
                    <span className="eyebrow">نقشهٔ ارتقا</span>
                    <h2>نقشهٔ ارتقا از شواهد فعلی</h2>
                  </div>
                  <span className="upgrade-count">
                    {selfcheck.upgrade_plan.filter((step) => step.automatic).length} خودکار ·{' '}
                    {selfcheck.upgrade_plan.filter((step) => !step.automatic).length} دستی
                  </span>
                </div>
                {selfcheck.upgrade_plan.length === 0 ? (
                  <p className="upgrade-empty">
                    شواهد فعلی گامی برای ارتقا پیشنهاد نمی‌کند؛ گزارش با هر چرخه تازه می‌شود.
                  </p>
                ) : (
                  <ol className="upgrade-list">
                    {selfcheck.upgrade_plan.map((step) => (
                      <UpgradeStepRow key={step.id} step={step} />
                    ))}
                  </ol>
                )}
              </section>

              {selfcheck.diagnoses.length === 0 ? (
                <div className="empty-panel">
                  <Icon name="shieldCheck" size={26} />
                  <strong>هیچ یافته‌ای وجود ندارد</strong>
                  <p>همهٔ شواهد زنده سالم‌اند؛ این گزارش با هر چرخهٔ زمان‌بندی‌شده تازه می‌شود.</p>
                </div>
              ) : (
                <div className="diagnosis-list">
                  {selfcheck.diagnoses.map((diagnosis) => (
                    <DiagnosisCard
                      key={diagnosis.id}
                      diagnosis={diagnosis}
                      busy={busy}
                      onRepair={(id, label) => void repair(id, label)}
                    />
                  ))}
                </div>
              )}
            </>
          )}

          {tab === 'healing' && (
            healingPlan ? (
              <>
                <section className="panel-card healing-plan" aria-label="نقشهٔ خودترمیمی">
                  <div className="panel-heading">
                    <div>
                      <span className="eyebrow">خودترمیمی مبتنی بر شواهد</span>
                      <h2>نقشهٔ اصلاح با سطح اختیار روشن</h2>
                    </div>
                    <span className="upgrade-count">{healingPlan.summary.total} یافته</span>
                  </div>
                  <p className="muted-copy">
                    فقط اصلاح‌های موجود در فهرست سفید ({(healingPlan.policy.safe_allowlist as string[] | undefined)?.join('، ') ?? 'فهرست سفید'}) خودکار اجرا می‌شوند و
                    قبل/بعد آن‌ها ثبت می‌شود. موارد «نیازمند تأیید مالک» هرگز خودکار اجرا نمی‌شوند.
                  </p>
                  <div className="healing-summary">
                    <span><strong>{healingPlan.summary.SAFE_AUTO}</strong> خودکار مجاز</span>
                    <span><strong>{healingPlan.summary.APPROVAL_REQUIRED}</strong> نیازمند تأیید</span>
                    <span><strong>{healingPlan.summary.OBSERVE}</strong> فقط مشاهده</span>
                    <span><strong>{healingPlan.summary.BLOCKED}</strong> مسدود</span>
                  </div>
                  {(gatewayIntegrity || healingPlan.gateway_integrity) && (
                    <p className="muted-copy">
                      یکپارچگی دروازه/مدل: <strong>{(gatewayIntegrity ?? healingPlan.gateway_integrity).state}</strong>
                      {((gatewayIntegrity ?? healingPlan.gateway_integrity).failed?.length ?? 0) > 0 &&
                        ` · ناموفق: ${(gatewayIntegrity ?? healingPlan.gateway_integrity).failed.join('، ')}`}
                    </p>
                  )}
                  <button
                    type="button"
                    className="button button-primary button-compact"
                    disabled={healing || healingPlan.summary.safe_repairs.length === 0}
                    onClick={() => void applySafeHealing()}
                  >
                    <Icon name="sparkles" size={15} />
                    {healing ? 'در حال اجرای اصلاح‌های مجاز…' : 'اجرای اصلاح‌های مجاز خودکار'}
                  </button>
                  {healingPlan.summary.safe_repairs.length > 0 && (
                    <p className="muted-copy">
                      اصلاح‌های آماده: <code dir="ltr">{healingPlan.summary.safe_repairs.join('، ')}</code>
                    </p>
                  )}
                </section>

                {healingPlan.items.length === 0 ? (
                  <div className="empty-panel">
                    <Icon name="shieldCheck" size={26} />
                    <strong>یافته‌ای برای اصلاح وجود ندارد</strong>
                    <p>همهٔ شواهد زنده سالم‌اند؛ نقشه با هر خودآزمایی تازه می‌شود.</p>
                  </div>
                ) : (
                  <div className="healing-list">
                    {healingPlan.items.map((item) => (
                      <article key={item.id} className={`healing-item healing-item-${item.level.toLowerCase()}`}>
                        <div className="healing-item-head">
                          <span className={`upgrade-chip ${item.level === 'SAFE_AUTO' ? 'upgrade-chip-auto' : ''}`}>
                            {HEALING_LEVEL_LABELS[item.level] ?? item.level}
                          </span>
                          <strong>{item.title}</strong>
                          <code dir="ltr">{item.id}</code>
                        </div>
                        {item.cause && <p><b>علت:</b> <span dir="auto">{item.cause}</span></p>}
                        {item.next_step && <p dir="auto">{item.next_step}</p>}
                        {item.repair && (
                          <p>اصلاح مجاز: <code dir="ltr">{item.repair}</code></p>
                        )}
                        {item.approval_required && (
                          <p className="muted-copy">این مورد فقط با تصمیم و تأیید صریح شما پیش می‌رود؛ خودترمیمی آن را اجرا نمی‌کند.</p>
                        )}
                        <details className="diagnosis-evidence">
                          <summary>شواهد واقعی</summary>
                          <pre dir="ltr">{JSON.stringify(item.evidence ?? {}, null, 2)}</pre>
                        </details>
                      </article>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <div className="inline-notice inline-notice-warning" role="status">
                نقشهٔ خودترمیمی در دسترس نیست؛ اگر رانتایم هنوز این نسخه را اجرا نمی‌کند آن را به‌روزرسانی کنید.
              </div>
            )
          )}

          {tab === 'build' && (
            buildCenter ? (
              <>
                <section className="panel-card build-center" aria-label="مرکز بیلد کپسول اندروید">
                  <div className="panel-heading">
                    <div>
                      <span className="eyebrow">مرکز بیلد · فقط خواندنی</span>
                      <h2>وضعیت زنجیرهٔ ساخت کپسول اندروید</h2>
                    </div>
                    <span className={`upgrade-chip ${buildCenter.status === 'PASS' ? 'upgrade-chip-auto' : ''}`}>
                      {buildCenter.status}
                    </span>
                  </div>
                  <p className="muted-copy">
                    این بخش فقط شواهد واقعی دیسک و ابزار را نشان می‌دهد. ساخت APK، تحویل به Downloads و نصب روی دستگاه از این داشبورد انجام نمی‌شود و هرکدام تأیید صریح مالک می‌خواهد.
                  </p>
                  <div className="build-center-meta">
                    <span>نسخهٔ محصول: <code dir="ltr">{buildCenter.product_version}</code></span>
                    <span>versionCode در Manifest: <code dir="ltr">{buildCenter.manifest.version_code ?? '—'}</code></span>
                    <span>versionName: <code dir="ltr">{buildCenter.manifest.version_name ?? '—'}</code></span>
                    <span>بررسی: <code dir="ltr">{buildCenter.generated_at}</code></span>
                  </div>

                  {buildCenter.latest_artifact ? (
                    <div className="build-latest">
                      <strong dir="ltr">{buildCenter.latest_artifact.name}</strong>
                      <span>{buildCenter.latest_artifact.bytes.toLocaleString('en-US')} بایت</span>
                      <code dir="ltr">{buildCenter.latest_artifact.sha256.slice(0, 16)}…</code>
                      <span>
                        versionCode آرتیفکت: <code dir="ltr">{buildCenter.latest_artifact_version.version_code ?? '—'}</code>
                      </span>
                    </div>
                  ) : (
                    <p className="muted-copy">هنوز APK در خروجی بیلد پیدا نشده است.</p>
                  )}

                  <div className="build-actions">
                    <button
                      type="button"
                      className="button button-primary button-compact"
                      disabled={buildBusy || !buildCenter.latest_artifact}
                      onClick={() => void verifyBuild()}
                    >
                      <Icon name="shieldCheck" size={15} />
                      {buildBusy ? 'در حال راستی‌آزمایی…' : 'راستی‌آزمایی آخرین APK'}
                    </button>
                    <span className="muted-copy">
                      فرمان‌های مالک: <code dir="ltr">bash android/builder/build_xgpt.sh</code> ·{' '}
                      <code dir="ltr">bash android/builder/deliver_to_downloads.sh</code>
                    </span>
                  </div>

                  {buildResult && (
                    <details className="diagnosis-evidence" open>
                      <summary>
                        نتیجهٔ راستی‌آزمایی: {buildResult.status}
                        {buildResult.exit_code !== undefined ? ` · exit ${buildResult.exit_code}` : ''}
                      </summary>
                      <pre dir="ltr">{buildResult.output_tail ?? buildResult.reason ?? ''}</pre>
                    </details>
                  )}
                </section>

                <div className="build-checks">
                  {buildCenter.checks.map((check) => (
                    <article key={check.id} className={`build-check build-check-${check.status.toLowerCase()}`}>
                      <header>
                        <strong>{check.label}</strong>
                        <span className="upgrade-chip">{check.status}</span>
                      </header>
                      <p dir="auto">{check.detail}</p>
                    </article>
                  ))}
                </div>

                {buildCenter.artifacts.length > 0 && (
                  <section className="panel-card">
                    <div className="panel-heading">
                      <div><h2>آرتیفکت‌های موجود</h2></div>
                    </div>
                    <ul className="build-artifact-list">
                      {buildCenter.artifacts.slice(0, 6).map((artifact) => (
                        <li key={artifact.name}>
                          <code dir="ltr">{artifact.name}</code>
                          <span>{artifact.bytes.toLocaleString('en-US')} بایت</span>
                          <span dir="ltr">{artifact.modified_at}</span>
                        </li>
                      ))}
                    </ul>
                    {buildCenter.delivered.length > 0 && (
                      <p className="muted-copy">
                        در Downloads: <code dir="ltr">{buildCenter.delivered[0].name}</code>
                      </p>
                    )}
                  </section>
                )}
              </>
            ) : (
              <div className="inline-notice inline-notice-warning" role="status">
                مرکز بیلد در دسترس نیست؛ اگر رانتایم هنوز این نسخه را اجرا نمی‌کند آن را به‌روزرسانی کنید.
              </div>
            )
          )}

          {tab === 'checks' && (
            <>
            <section className="panel-card system-providers">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">مسیرهای دسترسی دستگاه</span>
                  <h2>هر مسیر مستقل سنجیده می‌شود</h2>
                </div>
                <button
                  type="button"
                  className="button button-quiet button-compact"
                  disabled={providersBusy}
                  onClick={() => void refreshProviders()}
                >
                  <Icon name="refresh" size={14} />
                  {providersBusy ? 'در حال کاوش…' : 'کاوش دوباره'}
                </button>
              </div>
              {providers.length === 0 ? (
                <p className="muted-copy">وضعیت مسیرهای دسترسی در دسترس نیست.</p>
              ) : (
                <div className="system-provider-grid">
                  {providers.map((provider) => (
                    <article
                      key={provider.id}
                      className={`system-provider ${provider.healthy ? 'is-healthy' : 'is-down'}`}
                    >
                      <span className="diagnostic-dot" />
                      <strong>{provider.name}</strong>
                      <span>{provider.healthy ? 'سالم' : 'در دسترس نیست'}</span>
                      <small dir="ltr">
                        {provider.last_checked_at
                          ? provider.last_checked_at.slice(0, 19).replace('T', ' ')
                          : '—'}
                      </small>
                      {provider.last_error && (
                        <small className="system-provider-error" dir="auto">
                          {provider.last_error}
                        </small>
                      )}
                      {!provider.healthy && provider.backoff_until && (
                        <small>
                          تلاش بعدی:{' '}
                          <span dir="ltr">
                            {provider.backoff_until.slice(0, 19).replace('T', ' ')}
                          </span>
                        </small>
                      )}
                    </article>
                  ))}
                </div>
              )}
            </section>

            <div className="diagnostics-grid">
              {snapshot.checks.map((check) => (
                <article className={`diagnostic-card diagnostic-${check.status}`} key={check.id}>
                  <div className="diagnostic-head">
                    <span className="diagnostic-dot" />
                    <strong>{check.title}</strong>
                    <span>{CHECK_LABELS[check.status] ?? check.status}</span>
                  </div>
                  <p>{check.detail}</p>
                  {check.repair && (() => {
                    const repairId = check.repair;
                    const label = snapshot.repairs.find((item) => item.id === repairId)?.label ?? repairId;
                    return (
                      <button
                        type="button"
                        className="button button-quiet button-compact"
                        disabled={busy !== null}
                        onClick={() => void repair(repairId, label)}
                      >
                        <Icon name="sparkles" size={15} />
                        {busy === repairId ? 'در حال اصلاح…' : 'اصلاح خودکار'}
                      </button>
                    );
                  })()}
                </article>
              ))}
            </div>
            </>
          )}

          {tab === 'history' && (
            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">تاریخ خودترمیمی</span>
                  <h2>اصلاح‌ها و تصمیم‌های ثبت‌شده</h2>
                </div>
                <Icon name="clock" size={18} />
              </div>
              {audit.length === 0 ? (
                <div className="empty-panel">
                  <Icon name="clock" size={24} />
                  <strong>هنوز اصلاح خودکاری ثبت نشده است</strong>
                  <p>پس از هر اصلاح، نتیجهٔ قبل/بعد در audit ذخیره می‌شود.</p>
                </div>
              ) : (
                <div className="brain-decision-list">
                  {audit.map((item) => (
                    <div className="brain-decision" key={String(item.id)}>
                      <code dir="ltr">{String(item.action)}</code>
                      <span className={`decision-chip decision-${String(item.decision).toLowerCase()}`}>{String(item.decision)}</span>
                      <small dir="ltr">{String(item.created_at).slice(0, 19).replace('T', ' ')}</small>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {tab === 'logs' && (
            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">لاگ سیستم</span>
                  <h2>انتهای لاگ محلی (پاک‌سازی‌شده)</h2>
                </div>
                <Icon name="file" size={18} />
              </div>
              <pre className="log-tail" dir="ltr">{logTail ?? 'لاگ محلی در دسترس نیست.'}</pre>
            </section>
          )}
        </>
      )}
    </div>
  );
}
