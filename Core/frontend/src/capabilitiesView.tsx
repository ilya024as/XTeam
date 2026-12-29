import { Fragment, useMemo, useState } from 'react';

import {
  type AssistantCapability,
  type AssistantInspection,
  type Capability,
  type PermissionCenterStatus,
  type RegisteredAction,
} from './api';
import { Icon } from './Icon';
import { PermissionCenter } from './PermissionCenter';
import { Tabs } from './components/Tabs';
import {
  availabilityLabel,
  bridgeEvidence,
  remediationPlan,
  runtimeEnvironmentLabel,
  shizukuGuidance,
} from './capabilityEvidence';
import { capabilityState, formatAge, formatDate } from './presentation';
import { SectionHeading, StatusBadge } from './shell';

const PERMISSION_STATE_LABELS_FA: Record<string, string> = {
  GRANTED: 'داده شده',
  NOT_REQUIRED: 'نیاز نیست',
  DENIED: 'رد شده',
  UNKNOWN: 'نامشخص',
};

export function friendlyCapabilityReason(item: Capability): string | null {
  // The Permission Center vetoed this probe: show the real refusal instead
  // of a state-derived hint for a probe that never ran.
  if (item.probe_refused) return item.probe_refused;
  if (item.id.startsWith('shizuku.')) {
    if (item.state === 'AVAILABLE') return null;
    if (item.state === 'PERMISSION_REQUIRED') {
      return (
        item.failure_reason ??
        'برای این قابلیت باید بسته‌های Termux از بهینه‌سازی باتری معاف شوند.'
      );
    }
    if (item.state === 'BLOCKED_BY_SYSTEM') {
      return 'پل شیزوکو فعال نیست یا اندروید آن را در پس‌زمینه متوقف کرده است. اپ Shizuku را باز کنید و Start را بزنید؛ سپس «بررسی اکنون» را بزنید.';
    }
    if (item.state === 'NOT_INSTALLED') {
      return 'فایل‌های rish و rish_shizuku.dex نصب نیستند. آن‌ها را از اپ Shizuku داخل $PREFIX/bin کپی کنید.';
    }
    if (item.state === 'DISCONNECTED') {
      return 'پل شیزوکو پاسخ نمی‌دهد. وضعیت سرور Shizuku و اتصال آن به Termux را بررسی کنید.';
    }
    return item.failure_reason;
  }
  if (item.state === 'BLOCKED_BY_SYSTEM') {
    if (item.id === 'termux.shizuku') {
      return 'شیزوکو نصب است، اما سرور آن در دسترس نیست یا اندروید اتصال را در پس‌زمینه متوقف کرده است. «رفع خودکار» ابتدا اتصال را دوباره آزمایش می‌کند و در صورت دسترسی، برنامه‌ها را از محدودیت باتری معاف می‌کند.';
    }
    return 'پل سوکت Termux:API پاسخ نمی‌دهد. علت رایج: توقف اپ توسط اندروید یا تفاوت برچسب SELinux بین ترمینال و اپ (نسخه‌های ناسازگار). XGPT داده‌های فقط‌خواندنی را خودکار از مسیر شیزوکو می‌خواند؛ «رفع خودکار» دوباره تلاش می‌کند و در صورت دسترسی، مجوزها را اعمال می‌کند.';
  }
  if (item.state === 'DISCONNECTED' && item.id === 'termux.shizuku') {
    return 'پل شیزوکو در دسترس نیست. اگر سرور شیزوکو را روشن کنید، Core به‌صورت خودکار اتصال را برقرار و مجوزها را اعمال می‌کند.';
  }
  if (item.state === 'NOT_INSTALLED') {
    return 'ابزار لازم نصب نیست. با نصب بستهٔ مربوطه، بررسی خودکار بعدی آن را فعال می‌کند.';
  }
  if (item.state === 'DEGRADED') {
    return 'پاسخ دستگاه دریافت شد اما ساختار آن با انتظار XGPT همخوانی نداشت؛ این وضعیت به‌عنوان موفقیت ثبت نمی‌شود.';
  }
  return item.failure_reason;
}

function capabilityGroup(item: Capability): string {
  if (item.id.startsWith('shizuku.') || item.id === 'termux.shizuku') return 'شیزوکو و کنترل سیستم';
  if (item.id.startsWith('termux_api.')) return 'Termux:API';
  if (item.id === 'termux.runtime' || item.id === 'termux.storage') return 'هستهٔ Termux';
  return 'سایر';
}

// Actions are grouped by the prefix they really carry. A device action only
// appears under «دستگاه» when a device action exists: with termux actions
// disabled the remaining Core actions used to be listed under a heading that
// claimed Termux:API and Shizuku, which read as if the device was controllable.
const ACTION_GROUPS: Array<{ key: string; label: string; prefixes: string[] }> = [
  { key: 'device', label: 'دستگاه — Termux:API، شیزوکو و شل', prefixes: ['device.', 'shizuku.', 'termux.', 'shell.'] },
  { key: 'runtime', label: 'ترمینال و محیط اجرا', prefixes: ['terminal.', 'environment.'] },
  { key: 'work', label: 'گفتگو، وظیفه و همکاری', prefixes: ['conversation.', 'mission.', 'opencode.'] },
  { key: 'memory', label: 'حافظه، دانش و فضای پروژه', prefixes: ['memory.', 'workspace.'] },
  { key: 'access', label: 'مدل، ارائه‌دهنده و مجوز', prefixes: ['provider.', 'permission.'] },
  { key: 'design', label: 'طراحی رابط', prefixes: ['ui.'] },
];

function actionGroups(actions: RegisteredAction[]): Array<{ key: string; label: string; items: RegisteredAction[] }> {
  const groups = ACTION_GROUPS.map((group) => ({
    key: group.key,
    label: group.label,
    items: actions.filter((action) => group.prefixes.some((prefix) => action.id.startsWith(prefix))),
  }));
  const known = new Set(ACTION_GROUPS.flatMap((group) => group.prefixes));
  const rest = actions.filter(
    (action) => ![...known].some((prefix) => action.id.startsWith(prefix)),
  );
  if (rest.length > 0) groups.push({ key: 'other', label: 'سایر عملیات Core', items: rest });
  return groups.filter((group) => group.items.length > 0);
}

function AssistantDeviceCard({
  capabilities,
  inspection,
  inspecting,
  onInspect,
}: {
  capabilities: AssistantCapability[];
  inspection: AssistantInspection | null;
  inspecting: boolean;
  onInspect: () => void;
}) {
  const counts = capabilities.reduce<Record<string, number>>((current, item) => {
    current[item.availability] = (current[item.availability] ?? 0) + 1;
    return current;
  }, {});
  const tone = inspection
    ? inspection.verified
      ? 'success'
      : 'warning'
    : capabilities.length
      ? 'neutral'
      : 'warning';
  const bridge = bridgeEvidence(capabilities);
  const runtimeEnvironments = Array.from(
    new Set(
      capabilities
        .filter((item) => item.runtime_environment && item.runtime_environment !== 'UNKNOWN')
        .map((item) => runtimeEnvironmentLabel(item.runtime_environment)),
    ),
  );
  return (
    <section className="panel-card" style={{ marginBottom: '16px' }}>
      <div className="panel-heading">
        <div>
          <span className="eyebrow">لایهٔ دستیار — مدل یکپارچهٔ قابلیت‌ها</span>
          <h2>دستگاه از نگاه XGPT</h2>
        </div>
        <StatusBadge
          label={
            inspection
              ? inspection.verified
                ? 'گزارش تأییدشده'
                : 'گزارش ناقص'
              : `${capabilities.length} قابلیت ثبتشده`
          }
          tone={tone}
        />
      </div>
      <p className="capability-description">
        XGPT وضعیت واقعی هر درگاه را از Core میخواند: محیط اجرا، مجوز، آخرین
        آزمون و شواهد آن. بررسی زنده فقط از کاوشگرهای کمخطر و فقطخواندنی استفاده
        میکند و وارد مکان، کلیپبورد یا محتوای اعلانها نمیشود.
      </p>
      <div className="tag-row" style={{ marginTop: '8px' }}>
        {(['AVAILABLE', 'DEGRADED', 'BLOCKED', 'UNAVAILABLE', 'UNKNOWN'] as const).map(
          (availability) => (
            <span key={availability} className="pill pill-neutral">
              {availability}: {counts[availability] ?? 0}
            </span>
          ),
        )}
      </div>
      <div className="capability-warning" style={{ marginTop: '12px' }}>
        <Icon name="shield" size={16} />
        <p dir="auto">
          <strong>محیط براساس شواهد:</strong>{' '}
          {runtimeEnvironments.length ? runtimeEnvironments.join(' · ') : 'نامشخص'}
          {bridge && (
            <>
              {' · '}پل شیزوکو: {availabilityLabel(bridge.availability)} ({bridge.label}
              {bridge.uid ? `، ${bridge.uid}` : ''})
            </>
          )}
        </p>
      </div>
      <div style={{ marginTop: '12px' }}>
        <button
          className="button button-primary"
          onClick={onInspect}
          disabled={inspecting}
        >
          {inspecting ? (
            <span className="spinner spinner-small" />
          ) : (
            <Icon name="activity" size={14} />
          )}
          بررسی زندهٔ گوشی
        </button>
      </div>
      {inspection && (
        <div className="capability-warning" style={{ marginTop: '12px' }}>
          <Icon name="sparkles" size={17} />
          <div style={{ minWidth: 0, flex: 1 }}>
            <p><strong>گزارش فارسی بر اساس شواهد واقعی:</strong></p>
            <pre className="tool-message-output" style={{ whiteSpace: 'pre-wrap' }}>
              {inspection.report}
            </pre>
          </div>
        </div>
      )}
    </section>
  );
}

export function CapabilitiesView({
  capabilities,
  assistantCapabilities,
  assistantInspection,
  assistantInspecting,
  onAssistantInspect,
  checkingId,
  checkingAll,
  remediatingId,
  capabilityDetails,
  registeredActions,
  executingAction,
  onCheck,
  onCheckAll,
  onRemediate,
  onRunAction,
  permissionStatus,
  permissionBusy,
  onGrantPermission,
  onDenyPermission,
  onRevokePermission,
  onCompleteOnboarding,
}: {
  capabilities: Capability[];
  assistantCapabilities: AssistantCapability[];
  assistantInspection: AssistantInspection | null;
  assistantInspecting: boolean;
  onAssistantInspect: () => void;
  checkingId: string | null;
  checkingAll: boolean;
  remediatingId: string | null;
  capabilityDetails: Record<string, Record<string, unknown> | null>;
  registeredActions: RegisteredAction[];
  executingAction: string | null;
  onCheck: (id: string) => void;
  onCheckAll: () => void;
  onRemediate: (id: string) => void;
  onRunAction: (action: RegisteredAction) => void;
  permissionStatus: PermissionCenterStatus | null;
  permissionBusy: string | null;
  onGrantPermission: (id: string) => void;
  onDenyPermission: (id: string) => void;
  onRevokePermission: (id: string) => void;
  onCompleteOnboarding: () => void;
}) {
  const shizukuBridge = capabilities.find((item) => item.id === 'termux.shizuku');
  const bridge = bridgeEvidence(assistantCapabilities);
  const [filter, setFilter] = useState<'all' | 'available' | 'attention'>('all');
  const [query, setQuery] = useState('');
  const availableCount = capabilities.filter((item) => item.state === 'AVAILABLE').length;
  const attentionCount = capabilities.length - availableCount;
  const visibleCapabilities = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return capabilities
      .filter((item) => {
        if (filter === 'available' && item.state !== 'AVAILABLE') return false;
        if (filter === 'attention' && item.state === 'AVAILABLE') return false;
        if (!needle) return true;
        return `${item.name} ${item.id} ${item.description} ${item.adapter}`
          .toLowerCase()
          .includes(needle);
      })
      .sort((left, right) => {
        const rank = (value: Capability) => {
          if (value.id.startsWith('shizuku.') || value.id === 'termux.shizuku') return 0;
          if (value.id.startsWith('termux_api.')) return 1;
          return 2;
        };
        return rank(left) - rank(right) || left.name.localeCompare(right.name, 'fa');
      });
  }, [capabilities, filter, query]);
  const registeredActionIds = registeredActions.map((action) => action.id);
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="وضعیت مبتنی بر شواهد"
        title="توانایی‌های دستگاه، Termux و شیزوکو"
        description="هر کارت یک کاوشگر واقعی دارد؛ نصب، اتصال، مجوز و آزمون موفق جداگانه گزارش می‌شوند. اگر شیزوکو خاموش باشد، دلیل و راه‌حل همان‌جا نوشته می‌شود."
        trailing={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            <span className="subtle-count">
              {capabilities.filter((item) => item.state === 'AVAILABLE').length} تأییدشده
            </span>
            <button
              className="button button-quiet"
              onClick={onCheckAll}
              disabled={checkingAll}
            >
              {checkingAll ? (
                <span className="spinner spinner-small" />
              ) : (
                <>
                  <Icon name="refresh" size={15} />
                  بررسی یکجای دستگاه
                </>
              )}
            </button>
          </div>
        }
      />
      <AssistantDeviceCard
        capabilities={assistantCapabilities}
        inspection={assistantInspection}
        inspecting={assistantInspecting}
        onInspect={onAssistantInspect}
      />
      <div className="capability-warning">
        <Icon name="shield" size={17} />
        <p>
          <strong>هیچ کارت نمایشی وجود ندارد.</strong> کاوشگرهای Termux فقط فرمان‌های ثابت
          داخل <code dir="ltr">$PREFIX/bin</code> را بدون shell عمومی اجرا می‌کنند.
          قابلیت‌های شیزوکو هم فقط از پل رسمی <code dir="ltr">rish</code> و با مجوز خود شما
          کار می‌کنند.
        </p>
      </div>
      {(() => {
        const guidance = shizukuGuidance(
          shizukuBridge ?? null,
          shizukuBridge?.failure_reason,
          capabilityDetails['termux.shizuku'] ?? shizukuBridge?.test_detail ?? null,
        );
        if (!guidance) return null;
        return (
          <div
            className="capability-warning"
            style={
              guidance.tone === 'warning'
                ? { borderColor: 'rgba(245, 158, 11, 0.4)' }
                : undefined
            }
          >
            <Icon name="shield" size={17} />
            <div>
              <p dir="auto">
                <strong>شیزوکو — راهنمای مبتنی بر شواهد:</strong> {guidance.text}
              </p>
              <button
                type="button"
                className="button button-quiet button-check"
                style={{ marginTop: '8px' }}
                onClick={() => onCheck('termux.shizuku')}
                disabled={checkingId === 'termux.shizuku'}
              >
                {checkingId === 'termux.shizuku' ? (
                  <span className="spinner spinner-small" />
                ) : (
                  <>
                    <Icon name="refresh" size={15} />
                    بررسی دوبارهٔ شیزوکو
                  </>
                )}
              </button>
            </div>
          </div>
        );
      })()}
      <div className="capability-toolbar">
        <Tabs
          ariaLabel="فیلتر توانایی‌ها"
          value={filter}
          onChange={(next) => setFilter(next as typeof filter)}
          items={[
            { id: 'all', label: 'همه', count: capabilities.length },
            { id: 'available', label: 'در دسترس', count: availableCount },
            { id: 'attention', label: 'نیازمند توجه', count: attentionCount, tone: attentionCount ? 'warning' : undefined },
          ]}
        />
        <label className="capability-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجو در نام، شناسه یا آداپتر…"
            aria-label="جستجوی توانایی"
          />
        </label>
      </div>
      <PermissionCenter
        status={permissionStatus}
        busy={permissionBusy}
        onGrant={(id) => void onGrantPermission(id)}
        onDeny={(id) => void onDenyPermission(id)}
        onRevoke={(id) => void onRevokePermission(id)}
        onComplete={() => void onCompleteOnboarding()}
        onRecheck={(capabilityId) => {
          if (capabilityId) onCheck(capabilityId);
        }}
      />
      {registeredActions.length > 0 && (
        <section className="panel-card" style={{ marginBottom: '16px' }}>
          <div className="panel-heading">
            <div>
              <span className="eyebrow">درگاه اجرای تایپ‌شدهٔ Core</span>
              <h2>عملیات ثبت‌شده</h2>
            </div>
            <StatusBadge label={`${registeredActions.length} عملیات ثبت‌شده`} tone="success" />
          </div>
          {actionGroups(registeredActions).map((group) => (
            <div key={group.key} className="action-group">
              <span className="action-group-label">{group.label}</span>
              <div className="tag-row" style={{ gap: '8px', marginTop: '8px' }}>
                {group.items.map((act) => (
                  <button
                    key={act.id}
                    className="button button-quiet"
                    disabled={executingAction === act.id}
                    onClick={() => onRunAction(act)}
                    title={act.description}
                  >
                    {executingAction === act.id ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <Icon name={act.requires_approval ? 'lock' : 'sparkles'} size={14} />
                    )}
                    <code dir="ltr">{act.id}</code>
                    {act.requires_approval && <small>(با تأیید)</small>}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </section>
      )}
      {capabilities.length === 0 ? (
        <div className="empty-panel">
          <span className="spinner" />
          در حال خواندن وضعیت از Core…
        </div>
      ) : visibleCapabilities.length === 0 ? (
        <div className="empty-panel">
          <Icon name="search" size={24} />
          <strong>توانایی‌ای با این فیلتر پیدا نشد</strong>
          <p>عبارت جستجو را کوتاه‌تر کنید یا فیلتر را به «همه» برگردانید.</p>
        </div>
      ) : (
        <div className="capability-grid">
          {visibleCapabilities.map((item, index) => {
            const group = capabilityGroup(item);
            const previous =
              index > 0 ? capabilityGroup(visibleCapabilities[index - 1]) : null;
            const state = capabilityState(item.state);
            const detail = capabilityDetails[item.id] ?? item.test_detail;
            const evidenceTransport =
              item.transport !== 'none'
                ? item.transport
                : typeof detail?.transport === 'string'
                  ? detail.transport
                  : null;
            const reason = friendlyCapabilityReason(item);
            const needsFix =
              item.state === 'BLOCKED_BY_SYSTEM' ||
              item.state === 'PERMISSION_REQUIRED' ||
              (item.state === 'DISCONNECTED' &&
                (item.id === 'termux.shizuku' || item.id.startsWith('shizuku.')));
            const plan = needsFix ? remediationPlan(item, registeredActionIds) : null;
            const battery =
              typeof detail?.percentage === 'number' ? detail.percentage : null;
            return (
              <Fragment key={item.id}>
                {group !== previous && (
                  <div className="capability-group-heading">
                    <strong>{group}</strong>
                    <span>
                      {visibleCapabilities.filter((entry) => capabilityGroup(entry) === group).length} مورد
                    </span>
                  </div>
                )}
                <article className="capability-card">
                <div className="capability-card-head">
                  <span className="capability-icon">
                    <Icon
                      name={
                        item.id.includes('battery')
                          ? 'battery'
                          : item.id.includes('shizuku')
                            ? 'shield'
                            : 'server'
                      }
                      size={19}
                    />
                  </span>
                  <StatusBadge label={state.label} tone={state.tone} />
                </div>
                <h2>{item.name}</h2>
                <p className="capability-description">
                  {item.description}
                </p>
                <div className="capability-fields">
                  <div>
                    <span>آداپتر</span>
                    <code dir="ltr">{item.adapter}</code>
                  </div>
                  <div>
                    <span>بستر لازم</span>
                    <small>{item.required_platform}</small>
                  </div>
                  <div>
                    <span>مجوز</span>
                    <small>
                      {PERMISSION_STATE_LABELS_FA[item.permission_state] ??
                        item.permission_state}
                    </small>
                  </div>
                </div>
                {item.required_permissions.length > 0 && (
                  <div className="permission-list">
                    <span>نیازمندی‌ها</span>
                    {item.required_permissions.map((permission) => (
                      <small key={permission}>
                        <Icon name="lock" size={12} />
                        {permission}
                      </small>
                    ))}
                  </div>
                )}
                {item.supported_operations.length > 0 && (
                  <div className="tag-row">
                    {item.supported_operations.map((operation) => (
                      <span
                        className="operation-tag"
                        key={operation}
                      >
                        {operation}
                      </span>
                    ))}
                  </div>
                )}
                {battery !== null && (
                  <div className="battery-result">
                    <Icon name="battery" size={15} />
                    آزمون موفق خواندن باتری: <strong>{battery}٪</strong>
                    {typeof detail?.temperature_c === 'number' && (
                      <span> · دمای {detail.temperature_c}°C</span>
                    )}
                  </div>
                )}
                {typeof detail?.free_gb === 'number' && typeof detail?.total_gb === 'number' && (
                  <div className="battery-result">
                    <Icon name="server" size={15} />
                    فضای آزاد: <strong>{detail.free_gb} GB</strong> از {detail.total_gb} GB
                  </div>
                )}
                {typeof detail?.supplicant_state === 'string' && (
                  <div className="battery-result">
                    <Icon name="activity" size={15} />
                    وضعیت Wi-Fi: <strong dir="ltr">{detail.supplicant_state}</strong>
                    {typeof detail?.ip === 'string' && <span dir="ltr"> · {detail.ip}</span>}
                  </div>
                )}
                {typeof detail?.model === 'string' && (
                  <div className="battery-result">
                    <Icon name="server" size={15} />
                    {String(detail.manufacturer ?? '')} {detail.model} · اندروید{' '}
                    {String(detail.android_version ?? '?')} (API {String(detail.sdk ?? '?')})
                  </div>
                )}
                {detail?.packages !== null &&
                  typeof detail?.packages === 'object' &&
                  !Array.isArray(detail?.packages) && (
                    <div className="battery-result">
                      <Icon name="shield" size={15} />
                      معاف از Doze:{' '}
                      <strong>
                        {
                          Object.values(detail.packages as Record<string, unknown>).filter(
                            Boolean
                          ).length
                        }
                      </strong>{' '}
                      از{' '}
                      {Object.keys(detail.packages as Record<string, unknown>).length} بستهٔ
                      حیاتی
                    </div>
                  )}
                {typeof detail?.wakefulness === 'string' && (
                  <div className="battery-result">
                    <Icon name="activity" size={15} />
                    وضعیت صفحه:{' '}
                    <strong>{detail.wakefulness === 'Awake' ? 'روشن' : 'خاموش'}</strong>
                    {typeof detail?.interactive === 'boolean' && (
                      <span> · تعاملی: {detail.interactive ? 'بله' : 'خیر'}</span>
                    )}
                  </div>
                )}
                {evidenceTransport && evidenceTransport !== 'none' && (
                  <div className="battery-result">
                    <Icon name="shield" size={15} />
                    مسیر بررسی: {evidenceTransport} · نوع: {item.probe_kind}
                  </div>
                )}
                {(item.id === 'termux.shizuku' || item.id.startsWith('shizuku.')) && bridge && (
                  <div className="battery-result">
                    <Icon name="shield" size={15} />
                    محیط پل: {bridge.label}
                    {bridge.uid && (
                      <> · هویت تأییدشده: <code dir="ltr">{bridge.uid}</code></>
                    )}
                  </div>
                )}
                <div className="capability-evidence">
                  <span>
                    <Icon name="clock" size={13} />
                    آخرین بررسی: {formatAge(item.last_checked_at)}
                  </span>
                  <span>
                    <Icon name="check" size={13} />
                    آخرین آزمون موفق:{' '}
                    {formatDate(item.last_successful_test_at)}
                  </span>
                </div>
                {reason && (
                  <p className="capability-failure" dir="auto">
                    {reason}
                  </p>
                )}
                {plan?.kind === 'action' && (
                  <div className="capability-fix">
                    <button
                      type="button"
                      className="button button-quiet button-check"
                      onClick={() => {
                        const action = registeredActions.find(
                          (entry) => entry.id === plan.actionId,
                        );
                        if (action) onRunAction(action);
                      }}
                      disabled={executingAction === plan.actionId}
                    >
                      {executingAction === plan.actionId ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="lock" size={15} />
                          {plan.label}
                        </>
                      )}
                    </button>
                    <small>تأیید یک‌بارمصرف؛ اجرا فقط از درگاه تایپ‌شدهٔ Core.</small>
                  </div>
                )}
                {(plan?.kind === 'unregistered' || plan?.kind === 'inactive') && (
                  <div className="capability-fix">
                    <p className="capability-failure" dir="auto">
                      {plan.text}
                    </p>
                    <code dir="ltr">{plan.actionId}</code>
                    <button
                      type="button"
                      className="button button-quiet button-check"
                      onClick={() => onRemediate(item.id)}
                      disabled={remediatingId === item.id}
                    >
                      {remediatingId === item.id ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="refresh" size={15} />
                          بررسی مجدد
                        </>
                      )}
                    </button>
                  </div>
                )}
                {plan?.kind === 'recheck' && (
                  <button
                    type="button"
                    className="button button-quiet button-check"
                    onClick={() => onRemediate(item.id)}
                    disabled={remediatingId === item.id}
                  >
                    {remediatingId === item.id ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <>
                        <Icon name="refresh" size={15} />
                        {plan.label}
                      </>
                    )}
                  </button>
                )}
                <div className="capability-footer">
                  <span className={`risk-label risk-${item.risk.toLowerCase()}`}>
                    ریسک{' '}
                    {item.risk === 'LOW'
                      ? 'پایین'
                      : item.risk === 'MEDIUM'
                        ? 'متوسط'
                        : item.risk === 'HIGH'
                          ? 'بالا'
                          : 'محدود'}
                  </span>
                  {(item.id.startsWith('termux') || item.id.startsWith('shizuku')) && (
                    <button
                      className="button button-quiet button-check"
                      onClick={() => onCheck(item.id)}
                      disabled={checkingId === item.id}
                    >
                      {checkingId === item.id ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="refresh" size={15} />
                          بررسی اکنون
                        </>
                      )}
                    </button>
                  )}
                </div>
              </article>
              </Fragment>
            );
          })}
        </div>
      )}
      <div className="capability-footnote">
        <Icon name="alert" size={16} />
        <span>
        فرمانها فقط از طریق درگاه تایپشده Core و با تأیید تکمصرف اجرا میشوند؛ کنترل مخفی صفحه و Accessibility وجود ندارد.
        </span>
      </div>
    </div>
  );
}
