import { useEffect, useState } from 'react';
import {
  api,
  type EnvironmentStatus,
  type GatewayProvidersReport,
  type LiveModelsReport,
  type Mission,
  type ModelsResponse,
  type RuntimeHealth,
  type RuntimeInfo,
  type ViewIntegrity,
} from './api';
import { Icon, type IconName } from './Icon';
import { errorText } from './shell';

export type OverviewView =
  | 'assistant'
  | 'missions'
  | 'capabilities'
  | 'project'
  | 'gateway'
  | 'brain'
  | 'engineering'
  | 'terminal'
  | 'environment'
  | 'studio'
  | 'tools'
  | 'system'
  | 'settings';

const ACTIVE_STATUSES = new Set([
  'queued',
  'classifying',
  'running',
  'verifying',
]);

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return 'شب بخیر';
  if (hour < 12) return 'صبح بخیر';
  if (hour < 17) return 'بعدازظهر بخیر';
  return 'شب بخیر';
}

function humanUptime(seconds?: number): string {
  if (!seconds || seconds <= 0) return '—';
  const total = Math.floor(seconds);
  const d = Math.floor(total / 86_400);
  const h = Math.floor((total % 86_400) / 3_600);
  const m = Math.floor((total % 3_600) / 60);
  if (d) return `${d} روز ${h} ساعت`;
  if (h) return `${h} ساعت ${m} دقیقه`;
  return `${m} دقیقه`;
}

function stateTone(state: string): { tone: string; label: string } {
  const normalized = state.toUpperCase();
  if (
    ['AVAILABLE', 'READY', 'VERIFIED', 'LIVE', 'ACTIVE', 'ALLOW', 'GRANTED', 'HEALTHY', 'OK'].includes(
      normalized,
    )
  ) {
    return { tone: 'good', label: 'آماده' };
  }
  if (['COOLING', 'COOLDOWN', 'DEGRADED', 'UNVERIFIED', 'PENDING', 'STALE'].includes(normalized)) {
    return { tone: 'warn', label: 'نیازمند بررسی' };
  }
  if (
    ['AUTH_FAILED', 'BLOCKED', 'FAILED', 'NOT_CONFIGURED', 'UNAVAILABLE', 'ERROR', 'OPEN'].includes(
      normalized,
    )
  ) {
    return { tone: 'bad', label: 'مسدود' };
  }
  return { tone: 'muted', label: state || 'نامشخص' };
}

function StatCard({
  icon,
  label,
  value,
  detail,
  tone,
  onClick,
}: {
  icon: IconName;
  label: string;
  value: string;
  detail: string;
  tone?: 'good' | 'warn' | 'bad' | 'accent' | 'muted';
  onClick?: () => void;
}) {
  const Tag = onClick ? 'button' : 'div';
  return (
    <Tag
      className={`ov-stat ov-stat-${tone ?? 'accent'}${onClick ? ' ov-stat-click' : ''}`}
      {...(onClick ? { type: 'button' as const, onClick } : {})}
    >
      <span className="ov-stat-icon">
        <Icon name={icon} size={18} />
      </span>
      <span className="ov-stat-body">
        <span className="ov-stat-label">{label}</span>
        <strong className="ov-stat-value">{value}</strong>
        <span className="ov-stat-detail">{detail}</span>
      </span>
    </Tag>
  );
}

/**
 * The landing surface of XGPT OS.
 *
 * Every number here is read from the canonical API; nothing is invented. When a
 * section cannot be reached the card says so instead of showing a green state.
 */
export function OverviewPanel({
  onNavigate,
}: {
  onNavigate: (view: OverviewView) => void;
}) {
  const [health, setHealth] = useState<RuntimeHealth | null>(null);
  const [runtimeInfo, setRuntimeInfo] = useState<RuntimeInfo | null>(null);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [, setLive] = useState<LiveModelsReport | null>(null);
  const [gatewayStatus, setGatewayStatus] = useState<GatewayProvidersReport | null>(null);
  const [pinging, setPinging] = useState(false);
  const [missions, setMissions] = useState<Mission[]>([]);
  const [environment, setEnvironment] = useState<EnvironmentStatus | null>(null);
  const [views, setViews] = useState<ViewIntegrity | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [runtimeBusy, setRuntimeBusy] = useState<'start' | 'restart' | null>(null);
  const [notice, setNotice] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null);

  const runtimeRunning = runtimeInfo?.state === 'RUNNING' || health?.status === 'ok';

  const refreshRuntimeStatus = async () => {
    const [h, r] = await Promise.allSettled([api.health(), api.runtime()]);
    if (h.status === 'fulfilled') setHealth(h.value);
    else setHealth(null);
    if (r.status === 'fulfilled') setRuntimeInfo(r.value);
    else setRuntimeInfo(null);
  };

  const handleRuntimeStart = async () => {
    setRuntimeBusy('start');
    try {
      const result = await api.runtimeStart();
      setNotice({
        tone: result.status === 'started' ? 'success' : 'danger',
        text: result.status === 'started' ? 'رانتایم در حال راه‌اندازی است…' : 'شروع رانتایم انجام نشد.',
      });
      await refreshRuntimeStatus();
    } catch (e) {
      setNotice({ tone: 'danger', text: `شروع رانتایم ناموفق: ${errorText(e)}` });
    } finally {
      setRuntimeBusy(null);
    }
  };

  const handleRuntimeRestart = async () => {
    const previousPid = runtimeInfo?.pid ?? health?.pid ?? null;
    setRuntimeBusy('restart');
    try {
      const result = await api.runtimeRestart();
      if (result.status !== 'restarting') {
        setNotice({
          tone: 'danger',
          text: `ری‌استارت انجام نشد: ${result.detail ?? 'سوپروایزر در دسترس نیست'}`,
        });
        return;
      }
      setNotice({ tone: 'success', text: 'ری‌استارت زمان‌بندی شد؛ منتظر بازگشت هسته…' });
      // `sv restart` kills the process that answered this request, so the page
      // proves the outcome itself instead of trusting a "done" string.
      for (let attempt = 0; attempt < 20; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        let next: RuntimeHealth | null = null;
        try {
          next = await api.health();
        } catch {
          continue; // the process is expected to refuse while it restarts
        }
        if (next.status === 'ok' && next.pid !== previousPid) {
          setHealth(next);
          setNotice({ tone: 'success', text: `هسته دوباره بالا آمد (PID ${next.pid}).` });
          await refreshRuntimeStatus();
          return;
        }
      }
      setNotice({ tone: 'danger', text: 'ری‌استارت تأیید نشد؛ هسته در ۲۰ ثانیه پاسخ نداد.' });
    } catch (e) {
      setNotice({ tone: 'danger', text: `ری‌استارت ناموفق: ${errorText(e)}` });
    } finally {
      setRuntimeBusy(null);
    }
  };

  useEffect(() => {
    let alive = true;
    const load = async () => {
      const [h, r, m, mi, env, v, lv, gs] = await Promise.allSettled([
        api.health(),
        api.runtime(),
        api.models(),
        api.missions(),
        api.environment(),
        api.viewIntegrity(),
        api.liveModels(false, false),
        api.gatewayProviders(),
      ]);
      if (!alive) return;
      if (h.status === 'fulfilled') setHealth(h.value);
      if (r.status === 'fulfilled') setRuntimeInfo(r.value);
      if (m.status === 'fulfilled') setModels(m.value);
      if (mi.status === 'fulfilled') setMissions(mi.value.missions);
      if (env.status === 'fulfilled') setEnvironment(env.value.environment);
      if (v.status === 'fulfilled') setViews(v.value);
      if (lv.status === 'fulfilled') setLive(lv.value);
      if (gs.status === 'fulfilled') setGatewayStatus(gs.value);
      setFailed([h, r, m, mi, env, v].some((entry) => entry.status === 'rejected'));
      setLoading(false);
    };
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden' || !alive) return;
      void refreshRuntimeStatus();
    }, 5000);
    // Live model pings were fetched once on mount and then went stale, so the
    // Home tab kept showing an old "alive" state. Re-read the cached report on
    // the same cadence the gateway health tick uses.
    const liveTimer = window.setInterval(() => {
      if (document.visibilityState === 'hidden' || !alive) return;
      void api.liveModels(false, false).then(setLive).catch(() => undefined);
    }, 60_000);
    const refreshLive = () => {
      if (!alive) return;
      setPinging(true);
      void Promise.allSettled([api.liveModels(false, true), api.gatewayProviders()])
        .then(([l, g]) => {
          if (!alive) return;
          if (l.status === 'fulfilled') setLive(l.value);
          if (g.status === 'fulfilled') setGatewayStatus(g.value);
        })
        .finally(() => {
          if (alive) setPinging(false);
        });
    };
    (window as unknown as { xgptRefreshLive?: () => void }).xgptRefreshLive = refreshLive;
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.clearInterval(liveTimer);
      delete (window as unknown as { xgptRefreshLive?: () => void }).xgptRefreshLive;
    };
  }, []);

  const activeMissions = missions.filter((mission) => ACTIVE_STATUSES.has(mission.status));
  const runtimeOk = health?.status === 'ok';
  const readyRoutes = models?.autoroute?.ready_count ?? 0;
  const totalRoutes = models?.catalog?.length ?? 0;
  const catalogReadyRoutes = models?.autoroute?.catalog_ready_count ?? readyRoutes;
  const unverifiedRoutes =
    models?.autoroute?.unverified_count ?? Math.max(0, totalRoutes - catalogReadyRoutes);
  const configuredProviders = (models?.models ?? []).filter((item) => item.configured);
  const installed = environment?.host.installed_distros ?? [];
  const providerRows = (models?.models ?? [])
    .slice()
    .sort((a, b) => Number(b.configured) - Number(a.configured) || a.name.localeCompare(b.name))
    .slice(0, 5);
  const gatewayRoutes = (models?.catalog ?? []).filter((item) => item.provider_id === 'local-gateway');
  // Local-gateway routes are gateway-managed and therefore intentionally
  // absent from the direct /model live report; use the gateway's own status.
  const gatewayOnline = gatewayStatus?.gateway.status === 'ok';

  const quick: Array<{ id: OverviewView; label: string; icon: IconName; hint: string }> = [
    { id: 'assistant', label: 'دستیار', icon: 'messages', hint: 'گفتگو و اجرای وظیفه' },
    { id: 'missions', label: 'وظایف', icon: 'tasks', hint: 'پیگیری اجراها' },
    { id: 'environment', label: 'محیط اجرا', icon: 'server', hint: 'شل و لینوکس' },
    { id: 'studio', label: 'استودیو', icon: 'sparkles', hint: 'مغز طراحی' },
    { id: 'capabilities', label: 'دستگاه', icon: 'shield', hint: 'Shizuku و Termux' },
    { id: 'gateway', label: 'مدل‌ها', icon: 'activity', hint: 'اتصال و مسیرها' },
    { id: 'system', label: 'سلامت', icon: 'server', hint: 'خودآزمایی و تعمیر' },
  ];

  return (
    <section className="ov-panel ov-enter" aria-label="مرکز فرمان">
      <header className="ov-hero">
        <div className="ov-hero-copy">
          <p className="eyebrow">{greeting()}</p>
          <h1>مرکز فرمان XGPT</h1>
          <p className="ov-hero-sub">
            وضعیت زندهٔ هستهٔ محلی، مدل‌ها، وظایف و محیط اجرا — همه از API واقعی و
            بدون عدد ساختگی.
          </p>
          <div className="ov-hero-actions">
            <button
              type="button"
              className="button button-primary"
              onClick={() => onNavigate('assistant')}
            >
              <Icon name="messages" size={16} /> شروع گفتگو
            </button>
            <button
              type="button"
              className="button button-quiet"
              onClick={() => onNavigate('environment')}
            >
              <Icon name="server" size={16} /> محیط اجرا
            </button>
          </div>
        </div>
        <div className={`ov-hero-status${runtimeOk ? ' ov-status-good' : ' ov-status-bad'}`}>
          <span className="ov-pulse" />
          <div>
            <strong>{runtimeOk ? 'هستهٔ محلی فعال' : loading ? 'در حال بررسی' : 'هسته پاسخ نمی‌دهد'}</strong>
            <small>
              {health
                ? `پورت ${health.port} · ${health.mode ?? 'runtime'}`
                : failed
                  ? 'اتصال به API برقرار نشد'
                  : 'در حال خواندن وضعیت…'}
            </small>
            {runtimeInfo && (
              <small dir="ltr">
                {`${runtimeInfo.state} · PID ${runtimeInfo.pid ?? '—'} · ${runtimeInfo.service?.state ?? runtimeInfo.service?.manager ?? ''}`}
              </small>
            )}
          </div>
          <div className="ov-runtime-controls">
            <button
              type="button"
              className="button button-quiet button-compact"
              disabled={runtimeBusy !== null || runtimeRunning}
              onClick={handleRuntimeStart}
              title={runtimeRunning ? 'هسته در حال اجرا است' : 'شروع هستهٔ محلی'}
            >
              <Icon name="sparkles" size={14} />
              {runtimeBusy === 'start' ? 'در حال شروع…' : 'شروع'}
            </button>
            <button
              type="button"
              className="button button-quiet button-compact"
              disabled={runtimeBusy !== null || !runtimeRunning}
              onClick={handleRuntimeRestart}
              title={
                runtimeRunning
                  ? 'ری‌استارت هستهٔ محلی؛ تنظیمات و داده دست‌نخورده می‌مانند'
                  : 'هسته پاسخ نمی‌دهد'
              }
            >
              <Icon name="refresh" size={14} />
              {runtimeBusy === 'restart' ? 'در حال ری‌استارت…' : 'ری‌استارت'}
            </button>
          </div>
        </div>
      </header>

      {notice && (
        <div className={`inline-notice inline-notice-${notice.tone}`} role="status">
          {notice.text}
        </div>
      )}

      {failed && (
        <div className="notice notice-warning">
          بخشی از داده‌ها در دسترس نبود؛ کارت‌های مربوطه مقدار «—» نشان می‌دهند.
        </div>
      )}

      {views && (
        <article className="panel-card">
          <div className="panel-heading">
            <p className="eyebrow">وضعیت تبها</p>
            <h2>هر بخش واقعاً کار میکند؟</h2>
          </div>
          <p className="muted-copy">
            {views.summary.working} کارآمد · {views.summary.read_only} فقطخواندنی · {views.summary.demo} نمایشی —
            بر اساس endpoint و اکشن ثبتشده در Core، نه حدس.
          </p>
          <div className="env-facts">
            {views.views.map((view) => (
              <span key={view.id}>
                <b>{view.label}</b>:{' '}
                {view.status === 'WORKING'
                  ? `کارآمد · ${view.action_count} اکشن`
                  : view.status === 'READ_ONLY'
                    ? 'فقط خواندن'
                    : 'نمایشی / بدون endpoint'}
              </span>
            ))}
          </div>
        </article>
      )}

      <div className="ov-stats">
        <StatCard
          icon="server"
          label="هستهٔ محلی"
          value={runtimeOk ? 'سالم' : loading ? '…' : 'قطع'}
          detail={health ? `پورت ${health.port} · ${humanUptime(health.uptime_seconds)}` : 'بدون پاسخ'}
          tone={runtimeOk ? 'good' : 'bad'}
          onClick={() => onNavigate('system')}
        />
        <StatCard
          icon="activity"
          label="مسیرهای آمادهٔ مدل"
          value={`${readyRoutes}${totalRoutes ? ` / ${totalRoutes}` : ''}`}
          detail={
            totalRoutes
              ? `${catalogReadyRoutes} با شاهد کاتالوگ · ${unverifiedRoutes} بدون شاهد`
              : configuredProviders.length
                ? `${configuredProviders.length} ارائه‌دهنده تنظیم‌شده`
                : 'ارائه‌دهنده‌ای تنظیم نشده'
          }
          tone={readyRoutes > 0 ? 'good' : 'warn'}
          onClick={() => onNavigate('gateway')}
        />
        <StatCard
          icon="tasks"
          label="وظایف فعال"
          value={String(activeMissions.length)}
          detail={`${missions.length} وظیفه در تاریخچه`}
          tone={activeMissions.length ? 'accent' : 'muted'}
          onClick={() => onNavigate('missions')}
        />
        <StatCard
          icon="code"
          label="محیط لینوکس"
          value={installed.length ? `${installed.length} توزیع` : environment?.host.proot_distro ? 'آمادهٔ نصب' : 'پیش‌نیاز لازم'}
          detail={environment ? environment.host.host : 'در حال بررسی'}
          tone={installed.length ? 'good' : 'warn'}
          onClick={() => onNavigate('environment')}
        />
      </div>

      <div className="ov-grid">
        <article className="panel-card ov-providers">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">شبکه</p>
              <h2>آمادگی ارائه‌دهنده‌ها</h2>
            </div>
            <button
              type="button"
              className="button button-quiet ov-mini-button"
              onClick={() => onNavigate('gateway')}
            >
              مدیریت
            </button>
          </div>
          {providerRows.length === 0 ? (
            <p className="muted-copy">هنوز ارائه‌دهنده‌ای ثبت نشده است.</p>
          ) : (
            <ul className="ov-list">
              {providerRows.map((provider) => {
                const status = stateTone(provider.state);
                return (
                  <li key={provider.id} className="ov-list-row">
                    <span className={`ov-dot ov-dot-${status.tone}`} />
                    <span className="ov-list-main">
                      <strong dir="auto">{provider.name}</strong>
                      <small dir="auto">
                        {provider.configured
                          ? provider.failure_reason
                            ? provider.failure_reason.slice(0, 70)
                            : `${provider.model_count} مدل · ${provider.free_model_count} رایگان در کاتالوگ`
                          : 'کلید تنظیم نشده'}
                      </small>
                    </span>
                    <span className={`ov-chip ov-chip-${status.tone}`}>{status.label}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </article>

        <article className="panel-card ov-gateway">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">مدل و اتصال (یکپارچه)</p>
              <h2>وضعیت واقعی ارائه‌دهنده‌ها</h2>
            </div>
            <div className="ov-gateway-actions">
              <button
                type="button"
                className={`button button-quiet ov-mini-button ${pinging ? 'ov-pinging' : ''}`}
                disabled={pinging}
                onClick={() =>
                  (window as unknown as { xgptRefreshLive?: () => void }).xgptRefreshLive?.()
                }
              >
                {pinging ? 'در حال پینگ…' : 'پینگ زنده'}
              </button>
              <button
                type="button"
                className="button button-quiet ov-mini-button"
                onClick={() => onNavigate('gateway')}
              >
                مدیریت
              </button>
            </div>
          </div>
          <div className={`ov-radar ${pinging ? 'ov-radar-active' : ''}`} aria-hidden="true">
            <span className="ov-radar-core" />
            <span className="ov-radar-ring" />
          </div>
          {gatewayStatus?.gateway.status === 'ok' ? (
            <p className="muted-copy ov-gateway-url" dir="ltr">gateway: local (live)</p>
          ) : (
            <p className="muted-copy ov-gateway-url">وضعیت اتصال مدل‌ها از همین هسته گزارش می‌شود.</p>
          )}
          <div className="ov-gateway-state">
            <span className={`ov-dot ov-dot-${gatewayOnline ? 'good' : 'warn'}`} />
            <span>
              gateway {gatewayStatus?.gateway.status ?? '—'} · {gatewayStatus?.gateway.model_count ?? 0} مدل ·{' '}
              {gatewayStatus?.gateway.latency_ms != null ? `${gatewayStatus.gateway.latency_ms}ms` : 'بدون پینگ'}
            </span>
          </div>
          <ul className="ov-list ov-provider-status">
            {(gatewayStatus?.providers ?? []).slice(0, 8).map((provider) => {
              const tone =
                provider.kind === 'ok'
                  ? 'good'
                  : provider.kind === 'quota'
                    ? 'warn'
                    : provider.configured
                      ? 'bad'
                      : 'muted';
              const width = Math.max(4, Math.min(100, (provider.latency_ms ?? 800) / 8));
              return (
                <li key={provider.id} className="ov-list-row">
                  <span className={`ov-dot ov-dot-${tone}`} />
                  <span className="ov-list-main">
                    <strong dir="auto">{provider.name}</strong>
                    <small dir="auto">
                      {provider.configured ? provider.reason_fa : 'کلید تنظیم نشده'}
                      {provider.latency_ms != null ? ` · ${provider.latency_ms}ms` : ''}
                    </small>
                    <span className="ov-latency-track">
                      <span className={`ov-latency-fill ov-latency-${tone}`} style={{ width: `${width}%` }} />
                    </span>
                  </span>
                  <span className={`ov-chip ov-chip-${tone}`}>
                    {provider.kind === 'ok' ? 'زنده' : provider.reason_fa.slice(0, 16)}
                  </span>
                </li>
              );
            })}
          </ul>
          {gatewayRoutes.length > 0 && (
            <p className="muted-copy ov-gateway-models" dir="auto">
              مدلهای Gateway: {gatewayRoutes.slice(0, 6).map((route) => route.name).join(' · ')}
            </p>
          )}
        </article>

        <article className="panel-card ov-missions">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">اجرا</p>
              <h2>وظایف فعال</h2>
            </div>
            <button
              type="button"
              className="button button-quiet ov-mini-button"
              onClick={() => onNavigate('missions')}
            >
              همه
            </button>
          </div>
          {activeMissions.length === 0 ? (
            <p className="muted-copy">در این لحظه وظیفه‌ای در حال اجرا نیست.</p>
          ) : (
            <ul className="ov-list">
              {activeMissions.slice(0, 5).map((mission) => (
                <li key={mission.id} className="ov-list-row">
                  <span className="ov-dot ov-dot-accent" />
                  <span className="ov-list-main">
                    <strong>{mission.title}</strong>
                    <small>
                      {mission.intent} · {mission.status}
                    </small>
                  </span>
                  <span className="ov-chip ov-chip-warn">{mission.status}</span>
                </li>
              ))}
            </ul>
          )}
        </article>
      </div>

      <div className="ov-grid">
        <article className="panel-card ov-env">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">میزبان</p>
              <h2>محیط اندازه‌گیری‌شده</h2>
            </div>
          </div>
          {environment ? (
            <div className="ov-facts">
              <span>
                میزبان <strong>{environment.host.host}</strong>
              </span>
              <span>
                شل <strong>{environment.host.shell}</strong>
              </span>
              <span>
                Python <strong>{environment.host.python ? 'موجود' : 'نیست'}</strong>
              </span>
              <span>
                Node <strong>{environment.host.node ? 'موجود' : 'نیست'}</strong>
              </span>
              <span>
                proot-distro <strong>{environment.host.proot_distro ? 'نصب' : 'نصب نیست'}</strong>
              </span>
              <span>
                نصب جاری{' '}
                <strong>
                  {environment.install.state === 'IDLE'
                    ? 'آماده'
                    : `${environment.install.state}${environment.install.distro ? ` · ${environment.install.distro}` : ''}`}
                </strong>
              </span>
            </div>
          ) : (
            <p className="muted-copy">در حال خواندن محیط…</p>
          )}
        </article>

        <article className="panel-card ov-quick">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">میان‌بر</p>
              <h2>دسترسی سریع</h2>
            </div>
          </div>
          <div className="ov-quick-grid">
            {quick.map((item) => (
              <button
                key={item.id}
                type="button"
                className="ov-quick-item"
                onClick={() => onNavigate(item.id)}
              >
                <span className="ov-quick-icon">
                  <Icon name={item.icon} size={18} />
                </span>
                <span>
                  <strong>{item.label}</strong>
                  <small>{item.hint}</small>
                </span>
              </button>
            ))}
          </div>
        </article>
      </div>
    </section>
  );
}
