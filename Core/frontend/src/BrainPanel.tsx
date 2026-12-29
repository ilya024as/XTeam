import { useEffect, useState, type FormEvent } from 'react';
import {
  api,
  ApiError,
  type BrainSnapshot,
  type KnowledgeGraphSnapshot,
  type KnowledgeSearchResponse,
  type MemoryItem,
  type MemoryVersion,
} from './api';
import { Icon } from './Icon';
import { Tabs } from './components/Tabs';

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

const MEMORY_CATEGORY_LABELS: Record<string, string> = {
  preference: 'ترجیح',
  project: 'پروژه',
  workflow: 'روش کار',
  failure: 'شکست',
  note: 'یادداشت',
};

const MEMORY_KIND_LABELS: Record<string, string> = {
  user: 'زمینهٔ کاربر',
  project: 'مهندسی پروژه',
  execution: 'اجرا و تشخیص',
};

const CHANGE_LABELS: Record<string, string> = {
  update: 'نسخهٔ پیش از ویرایش',
  delete: 'نسخهٔ پیش از حذف',
};

const OPENCODE_STATE_LABELS_FA: Record<string, string> = {
  AVAILABLE: 'در دسترس',
  DEGRADED: 'ناپایدار',
  UNREACHABLE: 'قابل اتصال نیست',
  NO_SERVICE_STATE: 'سرویس تنظیم نشده',
  NOT_INSTALLED: 'نصب نیست',
  INVALID_SERVICE_STATE: 'وضعیت نامعتبر',
  UNSAFE_SERVICE_URL: 'آدرس ناامن',
};

export function BrainPanel() {
  const [brain, setBrain] = useState<BrainSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeTone, setNoticeTone] = useState<'success' | 'danger'>('success');
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [category, setCategory] = useState<'project' | 'preference' | 'workflow' | 'failure' | 'note'>('project');
  const [kind, setKind] = useState<'user' | 'project' | 'execution'>('project');
  const [tags, setTags] = useState('');
  const [confidence, setConfidence] = useState(0.8);
  const [tab, setTab] = useState<'overview' | 'memory' | 'decisions' | 'graph'>('overview');
  const [graph, setGraph] = useState<KnowledgeGraphSnapshot | null>(null);
  const [graphQuery, setGraphQuery] = useState('');
  const [graphResults, setGraphResults] = useState<KnowledgeSearchResponse['results']>([]);
  const [graphSearched, setGraphSearched] = useState(false);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphNotice, setGraphNotice] = useState<string | null>(null);
  // Memory editing is local-first UI over the real typed gateway: the backend
  // keeps a version before every change and soft-deletes, so both the history
  // and the undo below operate on durable data, never a UI-only copy.
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editContent, setEditContent] = useState('');
  const [editTags, setEditTags] = useState('');
  const [editBusy, setEditBusy] = useState(false);
  const [historyFor, setHistoryFor] = useState<string | null>(null);
  const [versions, setVersions] = useState<MemoryVersion[]>([]);
  const [versionsBusy, setVersionsBusy] = useState(false);
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ id: string; title: string } | null>(null);

  const loadGraph = async () => {
    setGraphLoading(true);
    try {
      setGraph(await api.brainGraph(50));
      setGraphNotice(null);
    } catch (error) {
      setGraphNotice(errorText(error));
    } finally {
      setGraphLoading(false);
    }
  };

  const searchGraph = async (event?: FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    const query = graphQuery.trim();
    if (!query) {
      setGraphResults([]);
      setGraphSearched(false);
      return;
    }
    setGraphLoading(true);
    try {
      const response = await api.brainSearch(query, 50);
      setGraphResults(response.results);
      setGraphSearched(true);
      setGraphNotice(null);
    } catch (error) {
      setGraphNotice(errorText(error));
    } finally {
      setGraphLoading(false);
    }
  };

  useEffect(() => {
    if (tab === 'graph' && graph === null) void loadGraph();
  }, [tab, graph]);

  const refresh = async (opts: { keepNotice?: boolean } = {}) => {
    try {
      setBrain(await api.brain());
      // The graph snapshot is a separate endpoint with its own timestamp:
      // drop it so the next graph view refetches instead of showing stale
      // counts next to a fresh summary ("one brain, one clock").
      setGraph(null);
      setGraphNotice(null);
      if (!opts.keepNotice) {
        setNotice(null);
        setNoticeTone('success');
      }
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const save = async () => {
    if (!title.trim() || !content.trim()) return;
    setSaving(true);
    try {
      await api.saveMemory({
        category,
        title: title.trim(),
        content: content.trim(),
        tags: tags.split(',').map((tag) => tag.trim()).filter(Boolean),
        kind,
        confidence,
      });
      setTitle('');
      setContent('');
      setTags('');
      setNoticeTone('success');
      setNotice('حافظه با منبع «ذخیرهٔ صریح کاربر» ثبت شد.');
      await refresh({ keepNotice: true });
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
    } finally {
      setSaving(false);
    }
  };

  const startEdit = (item: MemoryItem) => {
    setEditingId(item.id);
    setEditTitle(item.title);
    setEditContent(item.content);
    setEditTags(item.tags.join(', '));
    setHistoryFor(null);
    setPendingDeleteId(null);
  };

  const saveEdit = async (item: MemoryItem) => {
    if (!editTitle.trim() || !editContent.trim() || editBusy) return;
    setEditBusy(true);
    try {
      await api.updateMemory(item.id, {
        title: editTitle.trim(),
        content: editContent.trim(),
        tags: editTags.split(',').map((tag) => tag.trim()).filter(Boolean),
      });
      setEditingId(null);
      setNoticeTone('success');
      setNotice('ویرایش ذخیره شد؛ نسخهٔ قبلی در تاریخچهٔ همین حافظه مانده است.');
      await refresh({ keepNotice: true });
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
    } finally {
      setEditBusy(false);
    }
  };

  const toggleHistory = async (item: MemoryItem) => {
    if (historyFor === item.id) {
      setHistoryFor(null);
      return;
    }
    setHistoryFor(item.id);
    setVersions([]);
    setVersionsBusy(true);
    try {
      const response = await api.memoryVersions(item.id);
      setVersions(response.versions);
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
      setHistoryFor(null);
    } finally {
      setVersionsBusy(false);
    }
  };

  const remove = async (item: MemoryItem) => {
    setPendingDeleteId(null);
    setUndo(null);
    try {
      await api.deleteMemory(item.id);
      setNoticeTone('success');
      setNotice('حافظه حذف شد؛ تا بازگردانی، در درخواست‌ها استفاده نمی‌شود.');
      setUndo({ id: item.id, title: item.title });
      await refresh({ keepNotice: true });
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
    }
  };

  const restore = async () => {
    if (!undo) return;
    try {
      await api.restoreMemory(undo.id);
      setUndo(null);
      setNoticeTone('success');
      setNotice(`«${undo.title}» بازگردانی شد و دوباره در دسترس است.`);
      await refresh({ keepNotice: true });
    } catch (error) {
      setNoticeTone('danger');
      setNotice(errorText(error));
    }
  };

  if (loading) {
    return (
      <div className="screen-wrap">
        <div className="feed-loading"><span className="spinner" /> در حال خواندن مغز پروژه…</div>
      </div>
    );
  }

  const architecture = (brain?.project?.architecture ?? {}) as Record<string, unknown>;

  return (
    <div className="screen-wrap">
      <div className="section-heading">
        <div>
          <div className="eyebrow">مغز پروژه</div>
          <h1>حافظه، تصمیم‌ها و DNA پروژه</h1>
          <p>
            حافظه سه‌سطحی با منبع، زمان و اطمینان؛ تصمیم‌های خودکار و اصلاح‌های
            ثبت‌شده؛ و ابزارهای واقعی که XGPT می‌تواند اجرا کند.
          </p>
        </div>
        <button type="button" className="button button-quiet" onClick={() => void refresh()}>
          <Icon name="refresh" size={16} /> تازه‌سازی
        </button>
      </div>

      {notice && (
        <div
          className={`inline-notice inline-notice-${noticeTone} inline-notice-action`}
          role={noticeTone === 'danger' ? 'alert' : 'status'}
        >
          <span>{notice}</span>
          {undo && (
            <button
              type="button"
              className="button button-quiet button-compact"
              onClick={() => void restore()}
            >
              <Icon name="refresh" size={14} /> بازگردانی «{undo.title}»
            </button>
          )}
        </div>
      )}

      {brain && (
        <>
          <div className="brain-summary-grid">
            <div className="brain-summary-card">
              <Icon name="memory" size={18} />
              <span>حافظهٔ پایدار</span>
              <strong>{brain.memory.count}</strong>
              <small>{Object.entries(brain.memory.kinds).map(([key, value]) => `${key}: ${value}`).join(' · ') || 'خالی'}</small>
            </div>
            <div className="brain-summary-card">
              <Icon name="shieldCheck" size={18} />
              <span>توانایی‌های زنده</span>
              <strong>{brain.capabilities.available.length} / {brain.capabilities.total}</strong>
              <small>بر اساس آخرین کاوش‌های ثبت‌شده</small>
            </div>
            <div className="brain-summary-card">
              <Icon name="code" size={18} />
              <span>ابزارهای تایپ‌شده</span>
              <strong>{brain.tools.length}</strong>
              <small>ثبت‌شده در درگاه اجرای Core</small>
            </div>
            <div className="brain-summary-card">
              <Icon name="server" size={18} />
              <span>OpenCode</span>
              <strong>
                {OPENCODE_STATE_LABELS_FA[brain.opencode.server.state] ??
                  brain.opencode.server.state}
              </strong>
              <small dir="ltr">
                {brain.opencode.server.backend.connect_url ??
                  brain.opencode.path ??
                  brain.opencode.integration}
              </small>
            </div>
          </div>

          {brain.source && (
            <section className="panel-card brain-provenance-panel">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">منشأ شاهد</span>
                  <h2>منبع واقعی این نمای پروژه</h2>
                  <p>
                    نسخهٔ زندهٔ کد و پایگاه داده؛ فقط خواندنی و بدون نمایش مسیر مطلق یا راز.
                  </p>
                </div>
                <Icon name="file" size={18} />
              </div>
              <div className="brain-provenance-grid">
                <span>
                  <b>نسخهٔ محصول</b>{' '}
                  <code dir="ltr">{brain.source.product_version}</code>
                </span>
                <span>
                  <b>ریویژن</b>{' '}
                  <code dir="ltr">{brain.source.short_revision ?? 'نامشخص'}</code>
                </span>
                <span>
                  <b>شاخه</b>{' '}
                  <code dir="ltr">{brain.source.branch ?? 'نامشخص'}</code>
                </span>
                <span>
                  <b>وضعیت فایل‌ها</b>{' '}
                  {brain.source.dirty === null
                    ? 'نامشخص'
                    : brain.source.dirty
                      ? `${brain.source.dirty_paths ?? 0} تغییر`
                      : 'پاک'}
                </span>
                <span>
                  <b>نسخهٔ پایگاه داده</b>{' '}
                  <code dir="ltr">{brain.source.schema_version ?? '—'}</code>
                </span>
                <span>
                  <b>ماژول‌های کلیدی</b>{' '}
                  {brain.source.canonical_modules_present}/{brain.source.canonical_modules_total}
                </span>
              </div>
            </section>
          )}

          <section className="panel-card opencode-status-panel">
            <div className="panel-heading">
              <div>
                <span className="eyebrow">پشتیبان OpenCode</span>
                <h2>سرویس واقعی، جدا از TUI</h2>
                <p>
                  شواهد از فایل وضعیت محلی و probing فقط-loopback Core میآیند؛ رمز هرگز نمایش داده نمیشود.
                </p>
              </div>
            </div>
            <div className="opencode-status-grid">
              <span><b>نسخه</b> {brain.opencode.server.backend.version ?? 'نامشخص'}</span>
              <span><b>PID / فرایند</b> {brain.opencode.server.backend.pid ?? '—'} · {brain.opencode.server.backend.process_alive ? 'زنده' : 'غیرفعال'}</span>
              <span>
                <b>آدرس اتصال</b>{' '}
                <code dir="ltr">
                  {brain.opencode.server.backend.connect_url ?? '—'}
                </code>
              </span>
              <span><b>پورت</b> {brain.opencode.server.backend.port ?? '—'}</span>
              <span>
                <b>سلامت سرویس</b>{' '}
                {brain.opencode.server.backend.health_state === 'OK'
                  ? 'سالم'
                  : brain.opencode.server.backend.health_state}
                {brain.opencode.server.backend.health_http_status != null
                  ? ` (HTTP ${brain.opencode.server.backend.health_http_status})`
                  : ''}
              </span>
              <span><b>احراز هویت</b> {brain.opencode.server.backend.auth_required ? (brain.opencode.server.backend.authenticated ? 'موفق' : 'ناموفق') : 'لازم نیست'}</span>
              <span><b>مدلها</b> {brain.opencode.server.backend.models_count ?? '—'}</span>
              <span><b>۴۱۸۱۴ قدیمی</b> {brain.opencode.server.legacy_port_41814.reachable ? 'در دسترس' : 'غیرقابل دسترس'}</span>
              <span><b>runit</b> {brain.opencode.server.supervisor.runit_service ? 'تحت نظارت' : 'خود-daemon'}</span>
            </div>
          </section>

          <Tabs
            ariaLabel="بخش‌های مغز پروژه"
            value={tab}
            onChange={(next) => setTab(next as typeof tab)}
            items={[
              { id: 'overview', label: 'نمای کلی', icon: 'project' },
              { id: 'memory', label: 'حافظه', icon: 'memory', count: brain.memory.count },
              { id: 'decisions', label: 'تصمیم‌ها', icon: 'activity', count: brain.decisions.length },
              { id: 'graph', label: 'نقشه دانش', icon: 'project' },
            ]}
          />

          <div className={`brain-columns${tab !== 'overview' ? ' panel-hidden' : ''}`}>
            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">هسته</span>
                  <h2>معماری ثبت‌شده</h2>
                </div>
                <Icon name="project" size={18} />
              </div>
              <div className="architecture-list">
                {Object.entries(architecture).map(([key, value]) => (
                  <div className="architecture-row" key={key}>
                    <span dir="ltr">{key}</span>
                    <p dir="auto">{String(value)}</p>
                  </div>
                ))}
              </div>
              <div className="brain-invariants">
                <strong>قیدهای امنیتی</strong>
                <ul>
                  {(Array.isArray(brain.project.security_invariants)
                    ? brain.project.security_invariants as string[]
                    : []
                  ).map((item) => <li key={item}>{item}</li>)}
                </ul>
              </div>
            </section>

            <section className="panel-card">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">حافظه</span>
                  <h2>ثبت حافظهٔ جدید</h2>
                </div>
                <Icon name="memory" size={18} />
              </div>
              <div className="brain-form">
                <label>
                  عنوان
                  <input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={160} />
                </label>
                <label>
                  متن
                  <textarea value={content} onChange={(event) => setContent(event.target.value)} rows={4} />
                </label>
                <div className="brain-form-row">
                  <label>
                    دسته
                    <select value={category} onChange={(event) => setCategory(event.target.value as typeof category)}>
                      <option value="project">project</option>
                      <option value="preference">preference</option>
                      <option value="workflow">workflow</option>
                      <option value="failure">failure</option>
                      <option value="note">note</option>
                    </select>
                  </label>
                  <label>
                    سطح
                    <select value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}>
                      <option value="user">User Context</option>
                      <option value="project">Project Engineering</option>
                      <option value="execution">Execution & Diagnostics</option>
                    </select>
                  </label>
                </div>
                <label>
                  برچسب‌ها (با کاما جدا کنید)
                  <input value={tags} onChange={(event) => setTags(event.target.value)} placeholder="ترمینال, طراحی, تصمیم" />
                </label>
                <label>
                  اطمینان: {Math.round(confidence * 100)}%
                  <input
                    type="range"
                    min={0.2}
                    max={1}
                    step={0.05}
                    value={confidence}
                    onChange={(event) => setConfidence(Number(event.target.value))}
                  />
                </label>
                <button
                  type="button"
                  className="button button-primary"
                  disabled={saving || !title.trim() || !content.trim()}
                  onClick={() => void save()}
                >
                  <Icon name="plus" size={15} /> {saving ? 'در حال ذخیره…' : 'ذخیره در حافظه'}
                </button>
              </div>
            </section>
          </div>

          <section className={`panel-card${tab !== 'memory' ? ' panel-hidden' : ''}`}>
            <div className="panel-heading">
              <div>
                <span className="eyebrow">حافظهٔ اخیر</span>
                <h2>با منبع، سطح و زمان</h2>
              </div>
              <Icon name="clock" size={18} />
            </div>
            {brain.memory.recent.length === 0 ? (
              <p className="muted-copy">هنوز حافظه‌ای ذخیره نشده است؛ XGPT چیزی را بدون تأیید شما حفظ نمی‌کند.</p>
            ) : (
              <div className="brain-memory-list">
                {brain.memory.recent.map((item) => (
                  <article className="brain-memory-item" key={item.id}>
                    <div className="brain-memory-head">
                      <strong dir="auto">{item.title}</strong>
                      <span>
                        {MEMORY_KIND_LABELS[item.kind] ?? item.kind} ·{' '}
                        {MEMORY_CATEGORY_LABELS[item.category] ?? item.category}
                      </span>
                    </div>
                    <p dir="auto">{item.content}</p>
                    <small>
                      منبع: {item.source} · اطمینان: {Math.round(item.confidence * 100)}% ·{' '}
                      {item.created_at.slice(0, 10)}
                    </small>
                    <div className="brain-memory-actions">
                      <button
                        type="button"
                        className="button button-quiet button-compact"
                        onClick={() => (editingId === item.id ? setEditingId(null) : startEdit(item))}
                      >
                        <Icon name="edit" size={14} /> {editingId === item.id ? 'بستن ویرایش' : 'ویرایش'}
                      </button>
                      <button
                        type="button"
                        className="button button-quiet button-compact"
                        onClick={() => void toggleHistory(item)}
                      >
                        <Icon name="clock" size={14} /> تاریخچه
                      </button>
                      {pendingDeleteId === item.id ? (
                        <>
                          <button
                            type="button"
                            className="button button-danger button-compact"
                            onClick={() => void remove(item)}
                          >
                            مطمئنم، حذف کن
                          </button>
                          <button
                            type="button"
                            className="button button-quiet button-compact"
                            onClick={() => setPendingDeleteId(null)}
                          >
                            انصراف
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          className="button button-quiet button-compact"
                          onClick={() => setPendingDeleteId(item.id)}
                        >
                          <Icon name="trash" size={14} /> حذف
                        </button>
                      )}
                    </div>
                    {editingId === item.id && (
                      <div className="brain-memory-edit">
                        <label>
                          عنوان
                          <input
                            value={editTitle}
                            maxLength={160}
                            onChange={(event) => setEditTitle(event.target.value)}
                          />
                        </label>
                        <label>
                          متن
                          <textarea
                            rows={4}
                            value={editContent}
                            onChange={(event) => setEditContent(event.target.value)}
                          />
                        </label>
                        <label>
                          برچسب‌ها (با کاما جدا کنید)
                          <input
                            value={editTags}
                            onChange={(event) => setEditTags(event.target.value)}
                          />
                        </label>
                        <div className="brain-memory-actions">
                          <button
                            type="button"
                            className="button button-primary button-compact"
                            disabled={editBusy || !editTitle.trim() || !editContent.trim()}
                            onClick={() => void saveEdit(item)}
                          >
                            <Icon name="check" size={14} /> {editBusy ? 'در حال ذخیره…' : 'ذخیرهٔ ویرایش'}
                          </button>
                          <button
                            type="button"
                            className="button button-quiet button-compact"
                            onClick={() => setEditingId(null)}
                          >
                            انصراف
                          </button>
                        </div>
                      </div>
                    )}
                    {historyFor === item.id && (
                      <div className="brain-memory-history">
                        {versionsBusy ? (
                          <small>در حال خواندن تاریخچه…</small>
                        ) : versions.length === 0 ? (
                          <small>هنوز نسخهٔ قبلی ثبت نشده است.</small>
                        ) : (
                          [...versions].reverse().map((version) => (
                            <div className="brain-memory-version" key={version.id}>
                              <span className="brain-memory-version-head">
                                <strong>v{version.version}</strong>
                                <span>{CHANGE_LABELS[version.change_type] ?? version.change_type}</span>
                                <small dir="ltr">
                                  {String(version.changed_at).slice(0, 19).replace('T', ' ')}
                                </small>
                              </span>
                              <p dir="auto">{version.title}</p>
                              <small dir="auto">{version.content.slice(0, 220)}</small>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>

          <section className={`panel-card${tab !== 'decisions' ? ' panel-hidden' : ''}`}>
            <div className="panel-heading">
              <div>
                <span className="eyebrow">تصمیم‌ها</span>
                <h2>تاریخچهٔ خودکار و اصلاح‌ها</h2>
              </div>
              <Icon name="activity" size={18} />
            </div>
            {brain.decisions.length === 0 ? (
              <p className="muted-copy">هنوز تصمیم خودکاری ثبت نشده است.</p>
            ) : (
              <div className="brain-decision-list">
                {brain.decisions.map((decision) => (
                  <div className="brain-decision" key={String(decision.id)}>
                    <code dir="ltr">{String(decision.action)}</code>
                    <span dir="auto">{String(decision.decision)}</span>
                    <small>{String(decision.created_at).slice(0, 19).replace('T', ' ')}</small>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className={`panel-card${tab !== 'graph' ? ' panel-hidden' : ''}`}>
            <div className="panel-heading">
              <div>
                <span className="eyebrow">گراف دانش</span>
                <h2>نقشه دانش پروژه</h2>
                <p>
                  گرهها از فایلهای محلی، نمادها، آزمونها، تصمیمهای ثبتشده و حافظهٔ صریح
                  میآیند؛ جستجو فقط خلاصههای واقعی را نشان میدهد.
                </p>
              </div>
              <Icon name="project" size={18} />
            </div>
            {graphNotice && <div className="inline-notice inline-notice-warning">{graphNotice}</div>}
            <div className="brain-graph-meta">
              <span>گرهها: {graph?.counts.nodes ?? brain.knowledge_graph?.node_count ?? 0}</span>
              <span>یالها: {graph?.counts.edges ?? brain.knowledge_graph?.edge_count ?? 0}</span>
              <span>
                آخرین ساخت:{' '}
                {(graph?.built_at ?? brain.knowledge_graph?.built_at ?? '').slice(0, 19).replace('T', ' ') || '—'}
              </span>
            </div>
            <form className="brain-graph-search" onSubmit={(event) => void searchGraph(event)}>
              <input
                aria-label="جستجوی نقشه دانش"
                value={graphQuery}
                onChange={(event) => setGraphQuery(event.target.value)}
                maxLength={200}
                placeholder="جستجوی فایل، نماد، تصمیم یا حافظه"
              />
              <button type="submit" className="button button-primary" disabled={graphLoading}>
                <Icon name="search" size={15} /> {graphLoading ? 'در حال جستجو…' : 'جستجو'}
              </button>
            </form>
            {graphSearched ? (
              graphResults.length === 0 ? (
                <p className="muted-copy">هیچ گرهای با این عبارت یافت نشد.</p>
              ) : (
                <div className="brain-graph-results">
                  {graphResults.map((item) => (
                    <article className="brain-graph-result" key={item.id}>
                      <div className="brain-memory-head">
                        <strong dir="auto">{item.title}</strong>
                        <span dir="ltr">{item.kind}</span>
                      </div>
                      {item.path && <small dir="ltr">{item.path}</small>}
                      <p dir="auto">{item.summary}</p>
                      {item.related.length > 0 && (
                        <div className="brain-graph-related">
                          <span>مرتبط:</span>
                          {item.related.map((related) => (
                            <code dir="ltr" key={`${related.relation}:${related.id}`}>
                              {related.relation} → {related.id}
                            </code>
                          ))}
                        </div>
                      )}
                    </article>
                  ))}
                </div>
              )
            ) : graphLoading && !graph ? (
              <p className="muted-copy">در حال خواندن نقشهٔ دانش…</p>
            ) : (
              <div className="brain-graph-results">
                {(graph?.nodes ?? []).slice(0, 12).map((node) => (
                  <article className="brain-graph-result" key={node.id}>
                    <div className="brain-memory-head">
                      <strong dir="auto">{node.title}</strong>
                      <span dir="ltr">{node.kind}</span>
                    </div>
                    {node.path && <small dir="ltr">{node.path}</small>}
                    <p dir="auto">{node.summary}</p>
                  </article>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
