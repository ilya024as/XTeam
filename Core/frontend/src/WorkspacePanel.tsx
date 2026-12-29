import { useCallback, useEffect, useState } from 'react';
import { api, type GatewayProvidersReport, type ModelsResponse, type WorkspaceSnapshot } from './api';
import { Icon, type IconName } from './Icon';
import { OverviewPanel, type OverviewView } from './OverviewPanel';
import { errorText } from './shell';

const SHORTCUTS: Array<{ id: OverviewView; label: string; icon: IconName }> = [
  { id: 'project', label: 'پروژه', icon: 'project' },
  { id: 'missions', label: 'مأموریت‌ها', icon: 'tasks' },
  { id: 'capabilities', label: 'دستگاه', icon: 'shield' },
  { id: 'brain', label: 'دانش پروژه', icon: 'memory' },
  { id: 'gateway', label: 'مدل و اتصال', icon: 'activity' },
  { id: 'engineering', label: 'مهندسی', icon: 'cpu' },
  { id: 'environment', label: 'محیط اجرا', icon: 'server' },
  { id: 'studio', label: 'استودیو', icon: 'sparkles' },
  { id: 'tools', label: 'ابزارها', icon: 'code' },
  { id: 'system', label: 'سلامت سیستم', icon: 'server' },
  { id: 'settings', label: 'تنظیمات', icon: 'settings' },
];

function sizeLabel(bytes: number | null): string {
  if (bytes === null) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Workspace tab: the one canonical workspace shared by AI file tools, the
 * gated shell and the human PTY. It reads the same safe listing endpoint the
 * backend exposes; it never invents files or a second working directory.
 */
export function WorkspacePanel({
  onNavigate,
}: {
  onNavigate: (view: OverviewView) => void;
}) {
  const [snapshot, setSnapshot] = useState<WorkspaceSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [gateway, setGateway] = useState<GatewayProvidersReport | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setSnapshot(await api.workspace());
      setError(null);
    } catch (cause) {
      setSnapshot(null);
      setError(errorText(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshStatus = useCallback(async () => {
    const [m, g] = await Promise.allSettled([api.models(), api.gatewayProviders()]);
    if (m.status === 'fulfilled') setModels(m.value);
    if (g.status === 'fulfilled') setGateway(g.value);
    if (m.status === 'rejected' && g.status === 'rejected') {
      setStatusError('وضعیت زندهٔ مدل‌ها در دسترس نیست.');
    } else {
      setStatusError(null);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    void refreshStatus();
    const timer = window.setInterval(() => { void refreshStatus(); }, 20000);
    return () => window.clearInterval(timer);
  }, [refreshStatus]);

  return (
    <div className="workspace-screen">
      <section className="panel-card workspace-card" aria-label="فضای کار مشترک">
        <div className="workspace-card-head">
          <div>
            <div className="eyebrow">فضای کار واحد</div>
            <h1>فایل‌ها، دستیار و ترمینال روی یک پوشه</h1>
          </div>
          <button
            type="button"
            className="button button-quiet button-compact"
            onClick={() => void refresh()}
          >
            <Icon name="refresh" size={14} /> تازه‌سازی
          </button>
        </div>

        {snapshot && (
          <div className="workspace-path-row">
            <code dir="ltr" title={snapshot.workspace}>{snapshot.workspace}</code>
            <span
              className={`workspace-shared-chip${snapshot.shared ? ' workspace-shared-ok' : ' workspace-shared-bad'}`}
            >
              <Icon name={snapshot.shared ? 'check' : 'alert'} size={13} />
              {snapshot.shared ? 'ابزارهای هوش مصنوعی و پوسته مشترک‌اند' : 'ریشهٔ ابزارها جدا است'}
            </span>
          </div>
        )}

        <div className="panel-card" style={{ marginTop: 12, marginBottom: 12 }} aria-label="وضعیت زنده مدل‌ها">
          <div className="panel-heading">
            <p className="eyebrow">مدل‌ها و اتصال (زنده)</p>
            <h3 style={{ margin: 0, fontSize: '1rem' }}>وضعیت واقعی مسیرها</h3>
          </div>
          <div className="env-facts">
            <span><b>Gateway</b>: {gateway?.gateway?.status ?? 'نامشخص'}</span>
            <span><b>مدل‌های Gateway</b>: {gateway?.gateway?.model_count ?? 0}</span>
            <span><b>مسیر آماده</b>: {models?.autoroute?.ready_count ?? 0}</span>
            <span><b>کاتالوگ</b>: {models?.catalog?.length ?? 0}</span>
          </div>
          {models?.autoroute?.best_route ? (
            <p className="muted-copy" style={{ marginTop: 8 }}>
              <span>{models.autoroute.best_route.fresh_success ? 'نامزد برتر با پاسخ موفق تازه' : 'نامزد برتر بر پایهٔ کاتالوگ؛ پاسخ واقعی تازه ثبت نشده'}</span>: <code dir="ltr">{models.autoroute.best_route.provider_id}/{models.autoroute.best_route.model_id}</code>
            </p>
          ) : (
            <p className="muted-copy" style={{ marginTop: 8 }}>مسیر آمادهٔ تأییدشده‌ای ثبت نشده است.</p>
          )}
          {statusError ? <p className="muted-copy" style={{ marginTop: 8 }}>{statusError}</p> : null}
          <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
            <button type="button" className="button button-quiet button-compact" onClick={() => void refreshStatus()}>
              <Icon name="refresh" size={14} /> به‌روزرسانی وضعیت مدل
            </button>
            <button type="button" className="button button-quiet button-compact" onClick={() => onNavigate('gateway')}>
              <Icon name="activity" size={14} /> مدیریت مدل‌ها
            </button>
          </div>
        </div>

        {error && (
          <div className="shell-error" role="status">
            <Icon name="alert" size={15} />
            <span dir="auto">فهرست فضای کار خوانده نشد: {error}</span>
            <button type="button" className="button button-quiet button-compact" onClick={() => void refresh()}>
              تلاش دوباره
            </button>
          </div>
        )}

        {loading && <p className="muted-copy">در حال خواندن فضای کار…</p>}

        {snapshot && !loading && (
          <ul className="workspace-file-list">
            {snapshot.entries.length === 0 ? (
              <li className="workspace-empty">
                فضای کار هنوز خالی است؛ فایل‌های ساخته‌شده توسط دستیار یا ترمینال اینجا دیده می‌شوند.
              </li>
            ) : (
              snapshot.entries.map((entry) => (
                <li key={entry.name} className="workspace-file-row">
                  <span className="workspace-file-icon">
                    <Icon name={entry.type === 'dir' ? 'project' : 'file'} size={16} />
                  </span>
                  <span className="workspace-file-name" dir="ltr">{entry.name}</span>
                  <span className="workspace-file-meta">
                    {entry.type === 'dir' ? 'پوشه' : sizeLabel(entry.bytes)}
                  </span>
                </li>
              ))
            )}
          </ul>
        )}

        {snapshot?.truncated && (
          <p className="muted-copy">فهرست کوتاه شده است؛ فقط ۲۰۰ ورودی اول نمایش داده می‌شود.</p>
        )}

        <nav className="workspace-shortcuts" aria-label="دسترسی به بخش‌ها">
          {SHORTCUTS.map((item) => (
            <button
              key={item.id}
              type="button"
              className="workspace-shortcut"
              onClick={() => onNavigate(item.id)}
            >
              <Icon name={item.icon} size={16} />
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
      </section>
      <OverviewPanel onNavigate={onNavigate} />
    </div>
  );
}
