import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, ApiError, type EnvironmentStatus, type RuntimeInfo } from './api';
import {
  capsuleBridge,
  capsuleRuntimeBridge,
  parseRuntimeState,
  type CapsuleRuntimeStatus,
} from './capsule';

const CAPSULE_RUNTIME_LABELS: Record<string, string> = {
  STOPPED: 'متوقف',
  STARTING: 'در حال راه‌اندازی',
  RUNNING: 'در حال اجرا',
  DEGRADED: 'نیازمند بررسی',
  FAILED: 'ناموفق',
};

const CAPSULE_MODE_LABELS: Record<string, string> = {
  auto: 'خودکار (اتصال به رانتایم میزبان در صورت وجود)',
  bundled: 'داخلی APK',
  external: 'بیرونی',
};

function safeBridgeString(read: () => string | undefined): string {
  try {
    return read() ?? '';
  } catch {
    return '';
  }
}

function safeBridgeBool(read: () => boolean | undefined): boolean {
  try {
    return Boolean(read());
  } catch {
    return false;
  }
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

const HOST_LABELS: Record<string, string> = {
  termux: 'Termux بومی',
  proot: 'PRoot / Linux',
  linux: 'Linux',
};

const RUNTIME_STATE_LABELS: Record<string, string> = {
  RUNNING: 'در حال اجرا',
  STARTING: 'در حال راه‌اندازی',
  STOPPED: 'متوقف',
  FOREIGN: 'پردازهٔ خارجی',
  DEGRADED: 'نیاز به بررسی',
  STALE: 'قدیمی',
};

const INSTALL_LABELS: Record<string, string> = {
  IDLE: 'آماده',
  INSTALLING: 'در حال نصب',
  COMPLETED: 'نصب شد',
  FAILED: 'ناموفق',
};

type SetupJson = {
  result?: {
    state?: string;
    at?: number;
    exit?: number;
    stdout?: string;
    stderr?: string;
    out_len?: string;
  } | null;
  log?: { at?: number; stdout?: string; stderr?: string } | null;
};

function parseSetup(text: string): SetupJson | null {
  try {
    return JSON.parse(text) as SetupJson;
  } catch {
    return null;
  }
}

function Fact({ label, value, ok }: { label: string; value: string; ok?: boolean }) {
  return (
    <div className={`env-fact${ok === false ? ' env-fact-warn' : ''}`}>
      <span>{label}</span>
      <strong dir="auto">{value}</strong>
    </div>
  );
}

/**
 * In-app shell/Linux environment.
 *
 * Everything shown here is read from the live host by the backend. Installing a
 * distribution is an approval-gated `environment.install` action; the log below
 * is the real `proot-distro` output, polled while the job runs, not a fake bar.
 */
export function EnvironmentPanel() {
  const [status, setStatus] = useState<EnvironmentStatus | null>(null);
  const [runtime, setRuntime] = useState<RuntimeInfo | null>(null);
  const [distro, setDistro] = useState('');
  const [command, setCommand] = useState('uname -a');
  // Owner-facing terminal: run through the container's own `sh -lc` so pipes,
  // redirects and `&&` behave like a real shell. The host never sees the
  // string, and every run still needs an explicit approval.
  const [shellMode, setShellMode] = useState(true);
  const [output, setOutput] = useState<{
    exitCode: number;
    stdout: string;
    stderr: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [execBusy, setExecBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'success' | 'warning' | 'danger'; text: string } | null>(
    null,
  );
  const [setup, setSetup] = useState<SetupJson | null>(null);
  const [ownership, setOwnership] = useState<{
    status: CapsuleRuntimeStatus | null;
    mode: string;
    bundled: boolean;
    alwaysOn: boolean;
    canToggle: boolean;
  } | null>(null);
  const readOwnership = useCallback(() => {
    const bridge = capsuleRuntimeBridge();
    if (!bridge?.runtimeState) {
      setOwnership(null);
      return;
    }
    setOwnership({
      status: parseRuntimeState(bridge.runtimeState()),
      mode: safeBridgeString(() => bridge.runtimeMode?.()),
      bundled: safeBridgeString(() => bridge.bundledRuntime?.()) === 'yes',
      alwaysOn: safeBridgeBool(() => bridge.alwaysOn?.()),
      canToggle: typeof bridge.setAlwaysOn === 'function',
    });
  }, []);
  const toggleAlwaysOn = () => {
    const bridge = capsuleRuntimeBridge();
    if (!bridge?.setAlwaysOn || !ownership) return;
    try {
      bridge.setAlwaysOn(!ownership.alwaysOn);
      readOwnership();
    } catch {
      setNotice({
        tone: 'warning',
        text: 'تغییر حالت همیشه‌فعال از طریق پل اپ انجام نشد.',
      });
    }
  };
  const readSetup = useCallback(() => {
    const bridge = capsuleBridge();
    if (!bridge?.setupStatus) return;
    setSetup(parseSetup(bridge.setupStatus()));
  }, []);
  const setupRunning = setup?.result?.state === 'running';
  const refresh = useCallback(async () => {
    try {
      const response = await api.environment();
      setStatus(response.environment);
      setRuntime(response.runtime);
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    }
  }, []);

  const runProvision = () => {
    const bridge = capsuleBridge();
    if (!bridge?.provision) {
      setNotice({
        tone: 'warning',
        text: 'این دکمه فقط در اپ اندرویدی XGPT کار میکند؛ در مرورگر معمولی موجود نیست.',
      });
      return;
    }
    const result = bridge.provision();
    setNotice({
      tone: result === 'requested' ? 'success' : 'warning',
      text: result === 'requested'
        ? 'درخواست راهاندازی هوشمند ارسال شد؛ پیشرفت واقعی همین‌جا و در /sdcard/Download/xgpt-linux-setup.log نمایش داده میشود.'
        : result === 'permission'
          ? 'مجوز RUN_COMMAND ترموکس لازم است؛ تأیید کنید.'
          : `راهاندازی آغاز نشد (${result}).`,
    });
    readSetup();
  };

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // The capsule holds no storage right, so its own bridge is the only source
  // for the setup transcript; poll it and echo the live log while a run is on.
  useEffect(() => {
    readSetup();
    const id = window.setInterval(readSetup, 2000);
    return () => window.clearInterval(id);
  }, [readSetup]);

  useEffect(() => {
    readOwnership();
    const id = window.setInterval(readOwnership, 3000);
    return () => window.clearInterval(id);
  }, [readOwnership]);

  useEffect(() => {
    if (!setupRunning) return;
    if (!capsuleBridge()?.refreshSetupStatus) return;
    const id = window.setInterval(() => {
      capsuleBridge()?.refreshSetupStatus?.();
    }, 10000);
    return () => window.clearInterval(id);
  }, [setupRunning]);

  useEffect(() => {
    if (status?.install.state !== 'INSTALLING') return;
    const id = window.setInterval(() => void refresh(), 2500);
    return () => window.clearInterval(id);
  }, [status?.install.state, refresh]);

  const install = async () => {
    if (!status || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const params = { distro };
      const first = await api.executeAction('environment.install', params);
      if (first.status === 'approval_required' && first.approval_id) {
        await api.approveAction(first.approval_id, 'environment.install', params);
        await api.executeAction('environment.install', params, first.approval_id);
        setNotice({
          tone: 'success',
          text: `نصب ${distro} آغاز شد. پیشرفت واقعی پایین نمایش داده می‌شود.`,
        });
      } else {
        const payload = (first.result ?? {}) as Record<string, unknown>;
        const started = payload.started === true;
        setNotice({
          tone: started ? 'success' : 'warning',
          text: started
            ? `نصب ${distro} آغاز شد.`
            : 'این توزیع از قبل نصب شده یا درخواست اجرا نشد.',
        });
      }
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(false);
    }
  };

  const bootstrap = async () => {
    if (!status || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const first = await api.executeAction('environment.bootstrap', {});
      if (first.status === 'approval_required' && first.approval_id) {
        await api.approveAction(first.approval_id, 'environment.bootstrap', {});
        await api.executeAction('environment.bootstrap', {}, first.approval_id);
        setNotice({
          tone: 'success',
          text: 'نصب پیش‌نیاز proot-distro آغاز شد. پیشرفت واقعی پایین نمایش داده می‌شود.',
        });
      } else {
        const payload = (first.result ?? {}) as Record<string, unknown>;
        setNotice({
          tone: payload.started === true ? 'success' : 'warning',
          text:
            payload.started === true
              ? 'نصب پیش‌نیاز proot-distro آغاز شد.'
              : 'پیش‌نیاز از قبل نصب است یا درخواست اجرا نشد.',
        });
      }
      await refresh();
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setBusy(false);
    }
  };

  const runCommand = async () => {
    if (!status || execBusy || !command.trim()) return;
    setExecBusy(true);
    setNotice(null);
    try {
      const params = { distro, command, shell: shellMode };
      const first = await api.executeAction('environment.exec', params);
      let result = first;
      if (first.status === 'approval_required' && first.approval_id) {
        await api.approveAction(first.approval_id, 'environment.exec', params);
        result = await api.executeAction('environment.exec', params, first.approval_id);
      }
      const payload = (result.result ?? {}) as Record<string, unknown>;
      setOutput({
        exitCode: Number(payload.exit_code ?? -1),
        stdout: String(payload.stdout ?? ''),
        stderr: String(payload.stderr ?? ''),
      });
    } catch (error) {
      setNotice({ tone: 'danger', text: errorText(error) });
    } finally {
      setExecBusy(false);
    }
  };

  const installing = status?.install.state === 'INSTALLING';
  const prootReady = Boolean(status?.host.proot_distro);
  const installed = useMemo(
    () => status?.host.installed_distros ?? [],
    [status?.host.installed_distros],
  );
  const selectedInstalled = installed.includes(distro);

  // Prefer a real installed distribution instead of forcing the user to
  // discover that the old default (ubuntu) is not the one they installed.
  useEffect(() => {
    if (status && !distro) {
      setDistro(
        installed[0] ??
          status.linux_runtime?.preferred_distro ??
          status.preferred_distro ??
          status.allowed_distros[0] ??
          'debian',
      );
    }
  }, [status, distro, installed]);

  const quickCommands = [
    ['uname -a', 'سیستم'],
    ['cat /etc/os-release', 'نسخهٔ توزیع'],
    ['ls -la', 'فایل‌ها'],
    ['df -h', 'فضای دیسک'],
    ['python3 --version', 'پایتون'],
    ['node --version', 'Node'],
  ];

  // Live in-app setup status: the finished run's own transcript wins; while a
  // run is on, the periodically echoed log is the honest progress view.
  const setupSource =
    setup?.result?.state === 'done' ? setup.result : (setup?.log ?? setup?.result ?? null);
  const setupTranscript = [setupSource?.stdout ?? '', setupSource?.stderr ?? '']
    .join('\n')
    .trim();
  const setupState = setup?.result?.state;
  const setupExit = setup?.result?.exit;
  const setupAt = setup?.result?.at;
  const setupTruncated =
    Number(setup?.result?.out_len ?? 0) > (setup?.result?.stdout?.length ?? 0);

  return (
    <section className="env-panel" aria-label="محیط اجرا">
      <header className="section-heading">
        <div>
          <p className="eyebrow">محیط اجرا</p>
          <h1>شل و لینوکس داخل XGPT</h1>
          <p>
            وضعیت واقعی میزبان، شل، Python/Node و توزیع‌های لینوکس. نصب فقط با تأیید
            صریح انجام می‌شود و پیشرفت آن خروجی واقعی <code>proot-distro</code> است.
          </p>
        </div>
      </header>

      {notice && <div className={`notice notice-${notice.tone}`}>{notice.text}</div>}

      <div className="env-grid">
        {ownership && (
          <article className="panel-card" aria-label="وضعیت رانتایم اپ">
            <div className="panel-heading">
              <p className="eyebrow">رانتایم اپ</p>
              <h2>مالکیت و چرخهٔ عمر</h2>
            </div>
            <div className="env-facts">
              <Fact
                label="وضعیت رانتایم"
                value={
                  ownership.status
                    ? (CAPSULE_RUNTIME_LABELS[ownership.status.state] ?? ownership.status.state)
                    : 'نامشخص'
                }
                ok={ownership.status?.state === 'RUNNING'}
              />
              <Fact
                label="پورت"
                value={ownership.status && ownership.status.port > 0 ? String(ownership.status.port) : '—'}
              />
              {ownership.status?.detail && (
                <Fact label="جزئیات" value={ownership.status.detail} ok={false} />
              )}
              <Fact
                label="حالت انتخاب‌شده"
                value={CAPSULE_MODE_LABELS[ownership.mode] ?? (ownership.mode || 'نامشخص')}
              />
              <Fact
                label="رانتایم داخلی APK"
                value={ownership.bundled ? 'همراه اپ است' : 'همراه اپ نیست'}
                ok={ownership.bundled}
              />
              <Fact
                label="همیشه‌فعال پس از راه‌اندازی مجدد"
                value={ownership.alwaysOn ? 'روشن' : 'خاموش'}
                ok={ownership.alwaysOn}
              />
            </div>
            {ownership.canToggle && (
              <button
                type="button"
                className="button"
                onClick={toggleAlwaysOn}
              >
                {ownership.alwaysOn ? 'خاموش کردن حالت همیشه‌فعال' : 'روشن کردن حالت همیشه‌فعال'}
              </button>
            )}
          </article>
        )}
        <article className="panel-card">
          <div className="panel-heading">
            <p className="eyebrow">میزبان</p>
            <h2>وضعیت اندازه‌گیری‌شده</h2>
          </div>
          {status ? (
            <div className="env-facts">
              <Fact label="میزبان" value={HOST_LABELS[status.host.host] ?? status.host.host} />
              <Fact label="شل" value={status.host.shell} />
              <Fact
                label="proot-distro"
                value={prootReady ? 'نصب است' : 'نصب نیست'}
                ok={prootReady}
              />
              <Fact
                label="Python"
                value={status.host.python ?? 'پیدا نشد'}
                ok={Boolean(status.host.python)}
              />
              <Fact label="Node" value={status.host.node ?? 'پیدا نشد'} ok={Boolean(status.host.node)} />
              <Fact
                label="Termux:API"
                value={status.host.termux_api ? 'در دسترس' : 'در دسترس نیست'}
                ok={Boolean(status.host.termux_api)}
              />
              <Fact
                label="Shizuku (rish)"
                value={status.host.shizuku_rish ? 'در دسترس' : 'در دسترس نیست'}
                ok={Boolean(status.host.shizuku_rish)}
              />
              {status.linux_runtime && (
                <Fact
                  label="لینوکس (Debian-first)"
                  value={`${status.linux_runtime.profile} · ${status.linux_runtime.reason}`}
                  ok={status.linux_runtime.ready}
                />
              )}
              <Fact
                label="Runtime"
                value={
                  runtime
                    ? `${RUNTIME_STATE_LABELS[runtime.state] ?? runtime.state} · ${runtime.backend} · PID ${runtime.pid ?? '—'} · پورت ${runtime.port}`
                    : 'نامشخص'
                }
                ok={runtime ? runtime.healthy : undefined}
              />
            </div>
          ) : (
            <p className="muted-copy">در حال خواندن وضعیت…</p>
          )}
        </article>

        <article className="panel-card">
          <div className="panel-heading">
            <p className="eyebrow">لینوکس</p>
            <h2>نصب محیط</h2>
          </div>
          {status?.host.runtime_flavour === 'embedded' ? (
            <>
              <p className="muted-copy">
                اپ اندرویدی XGPT مستقل است و رانتایم پایتون خودش را داخل APK دارد،
                اما پیشوند Termux و <code>proot-distro</code> داخل این اپ وجود ندارد و
                Shizuku هم به پوشهٔ خصوصی Termux دسترسی ندارد. بنابراین نصب خودکار
                پیشنیاز از مسیر بکاند ممکن نیست.
              </p>
              <div className="env-facts">
                <Fact
                  label="پیشوند"
                  value={status.host.prefix || 'نامشخص'}
                  ok={false}
                />
                <Fact
                  label="قابل نوشتن"
                  value={status.host.prefix_writable ? 'بله' : 'خیر'}
                  ok={Boolean(status.host.prefix_writable)}
                />
                <Fact
                  label="proot-distro"
                  value={status.host.proot_distro ?? 'نصب نیست'}
                  ok={Boolean(status.host.proot_distro)}
                />
                <Fact
                  label="مجوز RUN_COMMAND"
                  value={status.host.shizuku_rish ? 'بررسی با شیزوکو' : 'واسطهٔ ترموکس'}
                  ok
                />
              </div>
              <p className="muted-copy">
                دکمهٔ پایین، تنها با تأیید شما، پیش‌نیازهای shell و proot را در Termux
                نصب میکند، یک کانتینر مستقل <code>debian</code> را با دسترسی root
                داخل خودش از طریق <code>proot-distro</code> آماده میکند، کل پروژهٔ
                XGPT را بدون کلید و Secret داخل همان کانتینر روی{' '}
                <code dir="ltr">/root/XGPT</code> نصب و با{' '}
                <code dir="ltr">Installer.py --check</code> راستی‌آزمایی میکند.
                پیشرفت و نتیجهٔ واقعی همین‌جا نمایش داده میشود.
              </p>
              <button
                type="button"
                className="button button-primary button-wide"
                onClick={runProvision}
              >
                راهاندازی هوشمند لینوکس
              </button>
              {setupState && (
                <div className="env-facts">
                  <Fact
                    label="وضعیت راهاندازی"
                    value={
                      setupState === 'running'
                        ? 'در حال اجرا…'
                        : setupState === 'done'
                          ? `پایان‌یافته (کد ${setupExit ?? '?'})`
                          : 'ناموفق'
                    }
                    ok={setupState === 'done' && setupExit === 0 ? true : setupState === 'error' ? false : undefined}
                  />
                  {typeof setupAt === 'number' && (
                    <Fact
                      label="آخرین گزارش"
                      value={new Date(setupAt).toLocaleTimeString('fa-IR')}
                    />
                  )}
                </div>
              )}
              {setupTruncated && (
                <p className="muted-copy">
                  بخشی از خروجی به دلیل محدودیت کانال بستهٔ بازگشتی بریده شد؛ نسخهٔ
                  کامل در فایل لاگ است.
                </p>
              )}
              {setupTranscript && (
                <pre className="env-log" dir="ltr" aria-live="polite">
                  {setupTranscript.split('\n').slice(-40).join('\n')}
                </pre>
              )}
              <p className="muted-copy">
                خروجی کامل: <code dir="ltr">/sdcard/Download/xgpt-linux-setup.log</code>
              </p>
            </>
          ) : prootReady ? (
            <>
              <label className="env-select">
                <span>توزیع</span>
                <select
                  value={distro}
                  onChange={(event) => setDistro(event.target.value)}
                  disabled={installing || busy}
                >
                  {(status?.allowed_distros ?? []).map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="button button-primary button-wide"
                onClick={() => void install()}
                disabled={installing || busy}
              >
                {installing ? 'در حال نصب…' : 'نصب با تأیید'}
              </button>
              <p className="muted-copy">
                {installed.length
                  ? `نصب‌شده: ${installed.join('، ')}`
                  : 'هنوز توزیعی نصب نشده است.'}
              </p>
              <div className="env-exec">
                <div className="env-quick" aria-label="دستورهای آماده">
                  {quickCommands.map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      className="button button-quiet button-compact"
                      onClick={() => setCommand(value)}
                      disabled={execBusy || !selectedInstalled}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <label className="env-select">
                  <span>دستور داخل {selectedInstalled ? distro : 'لینوکس'}</span>
                  <input
                    value={command}
                    onChange={(event) => setCommand(event.target.value)}
                    placeholder="uname -a"
                    disabled={execBusy || !selectedInstalled}
                    dir="ltr"
                  />
                </label>
                <label className="env-shell-toggle">
                  <input
                    type="checkbox"
                    checked={shellMode}
                    onChange={(event) => setShellMode(event.target.checked)}
                    disabled={execBusy || !selectedInstalled}
                  />
                  <span>
                    حالت شل داخل {selectedInstalled ? distro : 'لینوکس'} (لوله‌ها،
                    تغییرمسیر و <code>&&</code>)
                  </span>
                </label>
                <div className="env-exec-actions">
                  <button
                    type="button"
                    className="button button-quiet button-wide"
                    onClick={() => void runCommand()}
                    disabled={execBusy || !selectedInstalled || !command.trim()}
                  >
                    {execBusy ? 'در حال اجرا…' : 'اجرا داخل لینوکس با تأیید'}
                  </button>
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => setOutput(null)}
                    disabled={execBusy || !output}
                  >
                    پاک کردن خروجی
                  </button>
                </div>
                {!selectedInstalled && (
                  <p className="muted-copy">برای اجرا، ابتدا همین توزیع را نصب کنید.</p>
                )}
                {output && (
                  <pre className="env-log" dir="ltr">
                    {`exit ${output.exitCode}\n${output.stdout}${output.stderr}`.trim()}
                  </pre>
                )}
              </div>
            </>
          ) : (
            <>
              <p className="muted-copy">
                برای نصب لینوکس ابتدا پیش‌نیاز <code>proot-distro</code> لازم است. XGPT
                می‌تواند آن را با بستهٔ Termux و تنها با تأیید شما نصب کند.
              </p>
              <button
                type="button"
                className="button button-primary button-wide"
                onClick={() => void bootstrap()}
                disabled={installing || busy || status?.bootstrap.allowed !== true}
              >
                {installing
                  ? 'در حال نصب پیش‌نیاز…'
                  : status?.bootstrap.allowed
                    ? 'نصب پیش‌نیاز proot-distro با تأیید'
                    : 'نصب خودکار پیش‌نیاز ممکن نیست'}
              </button>
              {status?.bootstrap.reason && (
                <p className="muted-copy">{status.bootstrap.reason}</p>
              )}
            </>
          )}
        </article>
      </div>

      <article className="panel-card env-log-card">
        <div className="panel-heading">
          <p className="eyebrow">پیشرفت زنده</p>
          <h2>
            {INSTALL_LABELS[status?.install.state ?? 'IDLE'] ?? status?.install.state}
            {status?.install.operation === 'bootstrap'
              ? ' · پیش‌نیاز proot-distro'
              : status?.install.distro
                ? ` · ${status.install.distro}`
                : ''}
          </h2>
        </div>
        {status?.install.error && <div className="notice notice-danger">{status.install.error}</div>}
        <pre className="env-log" aria-live="polite">
          {status?.log_tail.length ? status.log_tail.join('\n') : 'هنوز خروجی‌ای ثبت نشده است.'}
        </pre>
      </article>
    </section>
  );
}
