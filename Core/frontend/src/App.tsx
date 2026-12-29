import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import {
  api,
  ApiError,
  createMissionEventSource,
  type AssistantCapability,
  type AssistantInspection,
  type Capability,
  type MemoryItem,
  type Message,
  type Mission,
  type MissionTelemetry,
  type RuntimeTelemetryHealth,
  type GatewayUsage,
  type MissionEvent,
  type ModelRoute,
  type OpenCodeStatus,
  type Provider,
  type ProviderTemplate,
  type RegisteredAction,
  type PermissionCenterStatus,
  type RuntimeHealth,
  type LiveModelsReport,
  type GatewayProvidersReport,
} from './api';
import { Icon, type IconName } from './Icon';
import {
  BrandMark,
  ConnectionStatus,
  NoticeBanner,
  SectionHeading,
  ShizukuBadge,
  StatusBadge,
  errorText,
  type Notice,
} from './shell';
import { AssistantView, MissionsView } from './assistantViews';
import { CapabilitiesView, friendlyCapabilityReason } from './capabilitiesView';
import { MobileSidebarDrawer, NoticeOutlet, SidebarMissions } from './shellChrome';
import { TERMINAL_MISSION_STATES } from './missionStates';
import { nextKeyboardState, type KeyboardState } from './viewportKeyboard';
import { reconstructStreamText } from './streamReveal';
import { CommandPalette, type PaletteEntry } from './components/CommandPalette';
import { ConversationManager } from './ConversationManager';
import { Sheet } from './components/Sheet';
import { DiagnosticsPanel } from './DiagnosticsPanel';
import { BrainPanel } from './BrainPanel';
import { EngineeringIntelligencePanel } from './EngineeringIntelligencePanel';
import { TerminalPanel } from './TerminalPanel';
import { ToolsPanel } from './ToolsPanel';
import { SystemPanel } from './SystemPanel';
import { EnvironmentPanel } from './EnvironmentPanel';
import { WorkspacePanel } from './WorkspacePanel';
import { FreeTierBar } from './FreeTierBar';

// The Design Studio pulls in framer-motion; load it only when the user opens it
// so the first mobile paint stays light.
const StudioPanel = lazy(() =>
  import('./StudioPanel').then((module) => ({ default: module.StudioPanel })),
);
import { ErrorBoundary } from 'react-error-boundary';
import {
  collectDiagnostics,
  type Diagnostic,
  type DiagnosticSection,
} from './diagnostics';
import {
  capabilityState,
  formatAge,
  formatDate,
  providerAvailabilityNotice,
  providerState,
  shorten,
} from './presentation';
import {
  approvalReply,
  deriveInChatApproval,
  needsApprovalAttention,
  type InChatApproval,
} from './approval';
import { parseToolParams, toolSchemaDefaults } from './toolSchema';
import { ModelCredentials } from './ModelCredentials';
import { ProviderSetup } from './ProviderSetup';
import { LiveModelsList } from './LiveModelsList';
import {
  memoryApprovalNotice,
  memoryProposalKind,
} from './memoryProposal';
import { announceMemoryChanged, onMemoryChanged } from './memoryEvents';

export type View =
  | 'overview'
  | 'assistant'
  | 'missions'
  | 'gateway'
  | 'capabilities'
  | 'brain'
  | 'engineering'
  | 'terminal'
  | 'environment'
  | 'studio'
  | 'tools'
  | 'system'
  | 'project'
  | 'settings';
type SpeechRecognitionLike = {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult:
    | ((
        event: {
          results: ArrayLike<ArrayLike<{ transcript?: string }>>;
        }
      ) => void)
    | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;
type ActionPrompt =
  | { action: RegisteredAction; kind: 'torch' | 'wake_lock' }
  | { action: RegisteredAction; kind: 'clipboard'; text: string }
  | { action: RegisteredAction; kind: 'params'; text: string };
type ApprovalPrompt = {
  action: RegisteredAction;
  params: Record<string, unknown>;
  approvalId: string;
};

const NAV_ITEMS: Array<{ id: View; label: string; icon: IconName }> = [
  { id: 'overview', label: 'فضای کار', icon: 'project' },
  { id: 'assistant', label: 'دستیار', icon: 'messages' },
  { id: 'missions', label: 'وظایف', icon: 'tasks' },
  { id: 'capabilities', label: 'دستگاه', icon: 'shield' },
  { id: 'project', label: 'پروژه', icon: 'project' },
  { id: 'gateway', label: 'مدل و اتصال', icon: 'activity' },
  { id: 'brain', label: 'دانش پروژه', icon: 'memory' },
  { id: 'engineering', label: 'مهندسی خودسازمانده', icon: 'cpu' },
  { id: 'terminal', label: 'ترمینال پیشرفته', icon: 'code' },
  { id: 'environment', label: 'محیط اجرا', icon: 'server' },
  { id: 'studio', label: 'استودیو طراحی', icon: 'sparkles' },
  { id: 'tools', label: 'ابزارها', icon: 'cpu' },
  { id: 'system', label: 'سلامت سیستم', icon: 'server' },
  { id: 'settings', label: 'تنظیمات', icon: 'settings' },
];

const NAV_GROUPS: Array<{ label: string; ids: View[] }> = [
  { label: 'فضای کار', ids: ['overview', 'assistant', 'terminal', 'project'] },
  { label: 'ساخت و دانش', ids: ['missions', 'capabilities', 'brain', 'engineering'] },
  { label: 'مدل و ابزار', ids: ['gateway', 'environment', 'studio', 'tools', 'system'] },
  { label: 'تنظیمات', ids: ['settings'] },
];

// The mobile bar keeps the four daily destinations named in the product
// direction (Home / Assistant / Terminal / Workspace); «بیشتر» opens the full
// drawer, so consolidation never removes a capability.
const MOBILE_NAV_IDS: View[] = ['assistant', 'overview', 'terminal'];
const MOBILE_NAV_ITEMS = NAV_ITEMS.filter((item) => MOBILE_NAV_IDS.includes(item.id));

// Product mobile shell: exactly three primary sections (Chat / Workspace /
// Terminal). Every other capability stays reachable under the workspace
// shortcuts, the topbar menu drawer, and the command palette.
const PRIMARY_VIEW_IDS: View[] = ['assistant', 'overview', 'terminal'];
const PRIMARY_LABELS: Partial<Record<View, string>> = {
  assistant: 'گفتگو',
  overview: 'فضای کار',
  terminal: 'ترمینال',
};
const PRIMARY_NAV_ITEMS = NAV_ITEMS
  .filter((item) => PRIMARY_VIEW_IDS.includes(item.id))
  .map((item) => ({ ...item, label: PRIMARY_LABELS[item.id] ?? item.label }));

function PairingScreen({
  health,
  backendError,
  onPair,
  busy,
  notice,
}: {
  health: RuntimeHealth | null;
  backendError: string | null;
  onPair: (code: string) => Promise<void>;
  busy: boolean;
  notice: Notice | null;
}) {
  const [code, setCode] = useState('');
  const [copied, setCopied] = useState(false);
  const connected = health?.status === 'ok';

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void onPair(code.trim());
  };

  const copyTerminalCommand = () => {
    navigator.clipboard.writeText('Xgpt pairing-code');
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="pairing-page">
      <div className="pairing-glow" />
      <div className="pairing-card">
        <BrandMark />
        <div className="pairing-hero-mark">
          <Icon name="lock" size={26} />
        </div>
        <div className="eyebrow">ورود خصوصی به XGPT</div>
        <h1>فعال‌سازی دستیار</h1>
        <p className="pairing-copy">
          XGPT کاملاً روی همین گوشی اجرا می‌شود. برای اتصال داشبورد به رانتایم،
          کد یک‌بارمصرف زیر را از ترمینال کپی کنید و در اینجا وارد کنید.
        </p>

        <div
          className={`runtime-check${connected ? ' runtime-check-ok' : ''}`}
        >
          <span className="runtime-check-icon">
            <Icon name={connected ? 'server' : 'alert'} size={18} />
          </span>
          <div>
            <strong>
              {connected ? 'API محلی پاسخ می‌دهد' : 'اتصال API تایید نشده'}
            </strong>
            <small>
              {connected
                ? `${health?.service ?? 'XGPT'} · نسخه ${health?.version ?? 'نامشخص'}`
                : backendError ?? 'سرویس محلی را اجرا و دوباره تلاش کنید.'}
            </small>
          </div>
          <span className="runtime-pulse" />
        </div>

        {notice && <NoticeBanner notice={notice} />}

        <div className="terminal-command">
          <div className="terminal-command-header">
            <span className="terminal-step">۱</span>
            <span>کد را از ترمینال بگیرید</span>
          </div>
          <div className="terminal-command-box">
            <code dir="ltr">Xgpt pairing-code</code>
            <button
              className="button button-quiet button-copy"
              onClick={copyTerminalCommand}
              title="کپی کردن دستور"
              aria-label="کپی کردن دستور pairing-code"
            >
              {copied ? 'کپی شد' : 'کپی'}
            </button>
          </div>
          <small className="terminal-hint">
            اجرا کنید در ترمینالی که Xgpt در آن اجرا شده است.
          </small>
        </div>

        <form onSubmit={submit} className="pairing-form">
          <label htmlFor="pairing-code">کد یک‌بارمصرف</label>
          <div className="input-group">
            <input
              id="pairing-code"
              className="text-input pairing-input"
              type="password"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              maxLength={128}
              dir="ltr"
              placeholder="کد یک‌بارمصرف را اینجا بزنید"
              aria-describedby="pairing-help"
            />
            <button
              type="button"
              className="button button-outline"
              onClick={(event) => {
                event.preventDefault();
                submit(event as unknown as React.FormEvent<HTMLFormElement>);
              }}
              disabled={busy || !code.trim() || !connected}
              aria-label="تایید کد"
            >
              تایید
            </button>
          </div>
          <small id="pairing-help" className="field-help">
            کد یک‌بارمصرف است؛ پس از استفاده حذف می‌شود و در مرورگر ذخیره نمی‌شود.
          </small>
          <button
            className="button button-primary button-wide"
            type="submit"
            disabled={!code.trim() || busy || !connected}
          >
            {busy ? (
              <span className="spinner" />
            ) : (
              <>
                <Icon name="lock" size={17} />
                <span>اتصال امن</span>
                <Icon name="arrow" size={17} />
              </>
            )}
          </button>
        </form>

        <div className="pairing-footnote">
          <Icon name="shieldCheck" size={15} />
          <span>
            نشست کوتاه‌عمر · کوکی امن · کنترل CSRF · ورود خودکار فقط روی همین
            دستگاه (با «خروج» قطع می‌شود)
          </span>
        </div>
      </div>
      <div className="pairing-bottom-note">
        <span className="brand-dot" /> طراحی محلی؛ کنترل در دست شماست
      </div>
    </div>
  );
}

/** Backend state codes shown to the owner as Persian words, never raw. */
function projectStateLabel(state: unknown): string {
  switch (String(state ?? '')) {
    case 'RUNNING':
      return 'در حال اجرا';
    case 'AVAILABLE':
      return 'در دسترس';
    case 'ACTIVE':
      return 'فعال';
    case 'IDLE':
      return 'آرام';
    case 'DEGRADED':
      return 'نیاز به بررسی';
    case 'STALE':
      return 'قدیمی';
    case 'UNVERIFIED':
      return 'تأییدنشده';
    case 'NOT_CONFIGURED':
      return 'پیکربندی‌نشده';
    case 'ERROR':
      return 'خطا';
    case 'STARTING':
      return 'در حال راه‌اندازی';
    case 'STOPPED':
      return 'متوقف';
    case 'FOREIGN':
      return 'پردازهٔ خارجی';
    case 'NO_ACTIONS_REGISTERED':
      return 'عملیاتی ثبت نشده';
    default:
      return String(state ?? 'نامشخص');
  }
}

/** Exact backend DNA strings (project.py) rendered as Persian, raw as fallback. */
const PROJECT_TEXT_FA: Record<string, string> = {
  'Local-first personal AI assistant with a Persian-first mobile interface.':
    'دستیار شخصی محلی‌محور با رابط موبایل فارسی‌محور؛ داده روی همین دستگاه می‌ماند.',
  'single PWA; Android companion is an optional separate native module':
    'یک PWA واحد؛ اپ اندروید همراه، ماژول نیتیو اختیاری و جداگانه است.',
  'FastAPI application served on loopback':
    'اپلیکیشن FastAPI روی اینترفیس لوکال (loopback).',
  'intent classification, policy, mission lifecycle, and opt-in memory':
    'تشخیص نیت، سیاست Core، چرخهٔ حیات مأموریت و حافظهٔ اختیاری.',
  'SQLite owned by the XGPT runtime': 'SQLite محلی تحت مالکیت رانتایم XGPT.',
  'in-process mission task lifecycle; when termux-services is installed, one optional runit service supervises the single canonical local API':
    'چرخهٔ مأموریت داخل پردازه؛ با نصب termux-services، یک سرویس runit اختیاری بر تنها API محلی نظارت می‌کند.',
  'exact-parameter, expiring, single-use approval records':
    'تأییدهای دقیقِ پارامتری، زمان‌دار و یک‌بارمصرف.',
  'typed allowlist only; every registered action passes the Core policy and exact, single-use approval gateway; arbitrary shell is not exposed to models':
    'فقط فهرست تایپ‌شدهٔ مجاز؛ هر اکشن از سیاست Core و درگاه تأییدِ دقیق و یک‌بارمصرف می‌گذرد؛ شل آزاد به مدل‌ها داده نمی‌شود.',
  'fixed-command Termux:API probes and bounded Shizuku read-only fallbacks; a unified capability model reports real environment, permission and evidence':
    'پروب‌های فرمان‌ثابت Termux:API و جایگزین‌های فقط‌خواندنی محدود Shizuku؛ مدل یکپارچهٔ قابلیت، محیط، مجوز و شاهد واقعی را گزارش می‌کند.',
  'model output is untrusted and never grants authorization':
    'خروجی مدل قابل‌اعتماد نیست و هرگز مجوز ایجاد نمی‌کند.',
  'unknown actions are denied': 'اکشن‌های ناشناخته رد می‌شوند.',
  'device operations do not bypass the Core policy or execution gateway':
    'عملیات دستگاه، سیاست Core و درگاه اجرا را دور نمی‌زند.',
  'provider credentials stay in server environment variables':
    'کلیدهای ارائه‌دهنده فقط در متغیرهای محیطی سرور می‌مانند.',
  'device and provider availability is reported only after evidence':
    'دسترس‌پذیری دستگاه و ارائه‌دهنده فقط پس از شاهد واقعی گزارش می‌شود.',
  foundation: 'پایه',
};

function projectTextFa(value: unknown): string {
  const text = String(value ?? '');
  return PROJECT_TEXT_FA[text] ?? text;
}

function ProjectView({
  project,
  system,
}: {
  project: Record<string, unknown> | null;
  system: Record<string, unknown> | null;
}) {
  const architecture = (project?.architecture ?? {}) as Record<string, unknown>;
  const invariants = Array.isArray(project?.security_invariants)
    ? (project.security_invariants as string[])
    : [];
  // /project already embeds a full system snapshot (verified_runtime);
  // fall back to it so a failed /system fetch never blanks every card.
  const verifiedRuntime = (project?.verified_runtime ?? {}) as Record<string, unknown>;
  const effectiveSystem = (system ?? verifiedRuntime) as Record<string, unknown>;
  const runtime = (effectiveSystem.runtime ?? {}) as Record<string, unknown>;
  const runtimePid = typeof runtime.pid === 'number' ? runtime.pid : null;
  const runtimeUptime =
    typeof runtime.uptime_seconds === 'number' ? runtime.uptime_seconds : null;
  const runtimeWarningCount = Array.isArray(runtime.warnings) ? runtime.warnings.length : 0;
  const runtimeDetail = [
    `${String(runtime.host ?? '—')}:${String(runtime.port ?? '—')}`,
    runtimePid ? `PID ${runtimePid}` : '',
    runtimeUptime !== null ? formatUptime(runtimeUptime) : '',
    runtimeWarningCount ? `${runtimeWarningCount} هشدار` : '',
  ]
    .filter(Boolean)
    .join(' · ');
  const database = (effectiveSystem.database ?? {}) as Record<string, unknown>;
  const policy = (effectiveSystem.policy ?? {}) as Record<string, unknown>;
  const gateway = (effectiveSystem.execution_gateway ?? {}) as Record<string, unknown>;
  const supervisor = (effectiveSystem.supervisor ?? {}) as Record<string, unknown>;
  const router = (effectiveSystem.model_router ?? {}) as Record<string, unknown>;
  const architectureItems: Array<[string, unknown]> = [
    ['تجربه', architecture.experience],
    ['API مرجع', architecture.canonical_api],
    ['Core', architecture.core],
    ['ذخیره‌سازی', architecture.persistence],
    ['نظارت پردازه', architecture.supervision],
    ['درگاه اجرا', architecture.execution],
    ['تأییدها', architecture.approvals],
    ['دستگاه', architecture.device],
  ];
  const liveVersion = String(
    verifiedRuntime.version ?? runtime.version ?? '',
  );
  const supervisorActiveTasks =
    typeof supervisor.active_tasks === 'number' ? supervisor.active_tasks : null;
  const supervisorIsCalm =
    supervisor.state === 'IDLE' || supervisor.state === 'RUNNING';
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="DNA پروژه · ناظر XGPT"
        title="XGPT OS"
        description={projectTextFa(
          project?.purpose ?? 'دستیار شخصی محلی با رابط فارسی‌محور.',
        )}
        trailing={
          <span className="foundation-chip">
            <span />
            {liveVersion ? `نسخهٔ زندهٔ ${liveVersion}` : `مرحلهٔ ${projectTextFa(project?.product_stage ?? 'نامشخص')}`}
          </span>
        }
      />
      <div className="project-health-grid">
        <HealthCard
          icon="server"
          label="رانتایم"
          value={projectStateLabel(runtime.state)}
          detail={runtimeDetail}
          tone={
            runtime.state === 'RUNNING' && runtimeWarningCount === 0
              ? 'success'
              : runtimeWarningCount > 0 || runtime.state === 'DEGRADED' || runtime.state === 'STALE'
                ? 'warning'
                : 'neutral'
          }
        />
        <HealthCard
          icon="database"
          label="پایگاه داده"
          value={projectStateLabel(database.state)}
          detail="SQLite محلی"
          tone={database.state === 'AVAILABLE' ? 'success' : 'neutral'}
        />
        <HealthCard
          icon="cpu"
          label="مسیریاب مدل"
          value={projectStateLabel(router.state)}
          detail="فقط ارائه‌دهنده‌های پیکربندی‌شده"
          tone={router.state === 'AVAILABLE' ? 'success' : 'neutral'}
        />
        <HealthCard
          icon="shieldCheck"
          label="سیاست Core"
          value={projectStateLabel(policy.state)}
          detail={`عملیات ناشناخته: ${policy.unknown_operations === 'DENY' ? 'رد می‌شود' : String(policy.unknown_operations ?? 'نامشخص')}`}
          tone={policy.state === 'ACTIVE' || policy.state === 'RUNNING' ? 'success' : 'neutral'}
        />
      </div>
      <div className="project-columns">
        <section className="panel-card architecture-panel">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">معماری</span>
              <h2>یک مرجع برای هر اختیار</h2>
            </div>
            <Icon name="code" size={18} />
          </div>
          <div className="architecture-list">
            {architectureItems.map(([label, value]) => (
              <div className="architecture-row" key={label}>
                <span>{label}</span>
                <p>{projectTextFa(value ?? 'در این نسخه ثبت نشده')}</p>
              </div>
            ))}
          </div>
          <div className="gateway-status">
            <span className="gateway-icon">
              <Icon name="lock" size={17} />
            </span>
            <div>
              <strong>درگاه اجرای تایپ‌شده</strong>
              <p>
                  {projectStateLabel(gateway.state)} · اقدام‌ها فقط از طریق درگاه تایپ‌شده و با تأیید اجرا می‌شوند
              </p>
            </div>
                <StatusBadge label="shell تایپشده" tone="neutral" />
          </div>
        </section>
        <section className="panel-card supervisor-panel">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">ناظر</span>
              <h2>وضعیت پردازه</h2>
            </div>
            <Icon name="activity" size={18} />
          </div>
          <div className="supervisor-state">
            <span className="supervisor-pulse" />
            <div>
              <strong>
                {supervisor.state === 'IDLE'
                  ? supervisorActiveTasks
                    ? `در حال مدیریت ${supervisorActiveTasks} مأموریت`
                    : 'آرام — مأموریت فعالی نیست'
                  : projectStateLabel(supervisor.state)}
              </strong>
              <p>
                {supervisor.owner === 'MissionManager in the current Uvicorn process'
                  ? 'مدیر مأموریت‌ها داخل همین پردازه'
                  : String(supervisor.owner ?? 'مالک پردازه در دسترس نیست')}
              </p>
            </div>
            <StatusBadge
              label={supervisorIsCalm ? 'سالم' : 'در انتظار'}
              tone={supervisorIsCalm ? 'success' : 'warning'}
            />
          </div>
          <div className="architecture-row">
            <span>ناظر بیرونی</span>
            <p>
              {supervisor.external_supervisor === 'not configured'
                ? 'پیکربندی نشده — همان پردازه کافی است'
                : String(supervisor.external_supervisor ?? 'نامشخص')}
            </p>
          </div>
          <div className="architecture-row">
            <span>مرحلهٔ محصول</span>
            <p>{projectTextFa(project?.product_stage ?? 'نامشخص')}</p>
          </div>
          <div className="history-warning">
            <Icon name="alert" size={15} />
            <span>
              هیچ کد Phase 09 یا قابلیت تاریخی بازیابی‌شده‌ای ادعا نمی‌شود.
            </span>
          </div>
        </section>
      </div>
      <section className="panel-card invariants-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">ثابت‌های امنیتی</span>
            <h2>قواعدی که نباید دور زده شوند</h2>
          </div>
          <Icon name="shieldCheck" size={18} />
        </div>
        <div className="invariant-grid">
          {invariants.map((item, index) => (
            <div className="invariant-item" key={item}>
              <span>{String(index + 1).padStart(2, '0')}</span>
              <p>{projectTextFa(item)}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

function HealthCard({
  icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: IconName | 'database';
  label: string;
  value: string;
  detail: string;
  tone: 'success' | 'warning' | 'neutral';
}) {
  const iconName: IconName = icon === 'database' ? 'server' : icon;
  return (
    <div className="health-card">
      <div className="health-card-top">
        <span className="health-card-icon">
          <Icon name={iconName} size={17} />
        </span>
        <StatusBadge label={tone === 'success' ? 'فعال' : value} tone={tone} />
      </div>
      <span className="health-card-label">{label}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  );
}


type GatewayFilter =
  | 'all'
  | 'free'
  | 'tools'
  | 'json'
  | 'vision'
  | 'verified'
  | 'long_context';

const GATEWAY_FILTERS: Array<{ id: GatewayFilter; label: string }> = [
  { id: 'all', label: 'همه' },
  { id: 'verified', label: 'راستی‌آزمایی‌شده' },
  { id: 'free', label: 'رایگان' },
  { id: 'tools', label: 'ابزار' },
  { id: 'json', label: 'JSON' },
  { id: 'vision', label: 'بینایی' },
  { id: 'long_context', label: 'زمینهٔ بلند' },
];

function formatCompact(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '۰';
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(value >= 10_000 ? 0 : 1)}K`;
  return String(Math.round(value));
}

function formatLatency(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
}

function formatUptime(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.floor(seconds);
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}

function runtimeModeLabel(mode: string): string {
  if (mode === 'service') return 'سرویس';
  if (mode === 'daemon') return 'پس‌زمینه';
  if (mode === 'foreground') return 'پیش‌زمینه';
  if (mode === 'external') return 'بیرونی';
  return 'نامشخص';
}

function OpenCodeBoundaryCard() {
  const [status, setStatus] = useState<OpenCodeStatus | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .opencode()
      .then((result) => {
        if (alive) setStatus(result);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <section className="panel-card opencode-boundary" aria-labelledby="opencode-boundary-title">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">مرز هوشمند OpenCode Zen</span>
          <h2 id="opencode-boundary-title">وضعیت واقعی، نه کلید جعلی</h2>
        </div>
        <StatusBadge label="فقط وضعیت و probe" tone="neutral" />
      </div>
      <div className="opencode-boundary-facts">
        <div>
          <span>نصبشده</span>
          <strong>{status ? (status.installed ? 'بله' : 'خیر') : 'نامشخص'}</strong>
        </div>
        <div>
          <span>وضعیت سرویس</span>
          <strong>
            {status
              ? status.state === 'AVAILABLE'
                ? 'در دسترس'
                : status.state
              : failed
                ? 'probe ناموفق'
                : '—'}
          </strong>
        </div>
        <div>
          <span>آدرس اتصال</span>
          <strong dir="ltr">
            {status?.backend.connect_url ?? '—'}
          </strong>
        </div>
        <div>
          <span>مدلهای کشفشده</span>
          <strong>{status?.backend.models_count ?? '—'}</strong>
        </div>
      </div>
      <p>
        مدلهای رایگان Zen به داخل OpenCode نیاز دارند و یک harness خارجی حتی با کلید
        Console برای آنها HTTP 403 میگیرد. بنابراین XGPT در اینجا فقط وضعیت سرویس را
        نشان میدهد؛ نه کلید OpenCode Zen ذخیره میکند و نه مدلهای رایگان آن را تبلیغ مینماید.
      </p>
    </section>
  );
}

function gatewayTone(state: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (state === 'AVAILABLE') return 'success';
  if (state === 'DEGRADED' || state === 'AUTH_FAILED') return 'danger';
  if (state === 'UNVERIFIED' || state === 'COOLDOWN' || state === 'OPEN') return 'warning';
  return 'neutral';
}

function gatewayHeroTitle(state: string): string {
  const titles: Record<string, string> = {
    AVAILABLE: 'مسیرها آمادهاند',
    NOT_CONFIGURED: 'کلید یا مسیر فعالی ثبت نشده',
    AUTH_FAILED: 'احراز هویت ارائهدهنده ناموفق است',
    DEGRADED: 'برخی مسیرها دچار اختلالاند',
    COOLDOWN: 'مسیرها در دورهٔ خنک سازیاند',
    OPEN: 'قطعکنندهٔ مسیر باز است',
    UNVERIFIED: 'مسیرها کشف شدهاند؛ پاسخ واقعی آزمایش نشده',
  };
  return titles[state] ?? 'وضعیت مسیرها نامشخص است';
}

function GatewayView({
  providers,
  catalog,
  usage,
  gatewayState,
  autoRoute,
  freeTier,
  refreshing,
  verifyingRoute,
  diagnostics,
  onRefresh,
  onVerify,
  onProvidersUpdated,
  onCatalogReload,
}: {
  providers: Provider[];
  catalog: ModelRoute[];
  usage: GatewayUsage;
  gatewayState: string;
  autoRoute: import('./api').AutoRouteSnapshot | null;
  freeTier: import('./api').FreeTierReport | null;
  refreshing: boolean;
  verifyingRoute: string | null;
  diagnostics: Diagnostic[];
  onRefresh: () => void;
  onVerify: (routeKey: string) => void;
  onProvidersUpdated: (providers: Provider[]) => void;
  onCatalogReload: () => void;
}) {
  const [filter, setFilter] = useState<GatewayFilter>('all');
  const [query, setQuery] = useState('');
  const [live, setLive] = useState<LiveModelsReport | null>(null);
  const [liveBusy, setLiveBusy] = useState(false);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [gatewayStatus, setGatewayStatus] = useState<GatewayProvidersReport | null>(null);
  const [curatedEnvVars, setCuratedEnvVars] = useState<string[]>([]);
  // 109 discovered routes rendered as 109 full cards made the Models tab feel
  // frozen on a phone. Show the most useful ones first and let the owner ask
  // for more; the filter still searches the whole catalog.
  const [visibleRoutes, setVisibleRoutes] = useState(24);

  const handleTemplatesLoaded = useCallback((templates: ProviderTemplate[]) => {
    setCuratedEnvVars(templates.map((item) => item.env_var));
  }, []);

  const runLive = async () => {
    if (liveBusy) return;
    setLiveBusy(true);
    setLiveError(null);
    try {
      // The button is an explicit user request, so it must not return a cached
      // point-in-time report.
      const [report, health] = await Promise.all([
        api.liveModels(false, true),
        api.gatewayProviders(),
      ]);
      setLive(report);
      setGatewayStatus(health);
    } catch (error) {
      setLive(null);
      setLiveError(errorText(error));
    } finally {
      setLiveBusy(false);
    }
  };

  // Live liveness without a manual tap: the backend re-probes models on its
  // 5-minute tick and caches for 45 s, so a non-force read here is cheap and
  // never burns provider quota on every mount. The button stays for a
  // forced fresh probe.
  useEffect(() => {
    let alive = true;
    const refresh = async () => {
      const [report, health] = await Promise.allSettled([
        api.liveModels(false, false),
        api.gatewayProviders(),
      ]);
      if (!alive) return;
      if (report.status === 'fulfilled') setLive(report.value);
      if (health.status === 'fulfilled') setGatewayStatus(health.value);
    };
    void refresh();
    // The provider matrix follows the same rear-guard cadence as the server
    // health tick; it stays honest without spending quota on every render.
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden' || !alive) return;
      void refresh();
    }, 60_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const verifiedCount = catalog.filter((route) => route.verified.inference).length;
  const freeCount = catalog.filter((route) => route.is_free).length;
  const stateView = providerState(gatewayState, false);
  // /model skips routes managed by the local gateway (they are probed there),
  // so the direct report and the gateway live matrix cover disjoint scopes.
  // Present one reconciled total and name each scope instead of showing two
  // contradictory "responsive" numbers on the same screen.
  const gatewayLiveSource = gatewayStatus?.single_source === 'gateway_live';
  const directResponsive = live?.responsive_count ?? 0;
  const gatewayResponsive = gatewayStatus?.responsive_count ?? 0;
  const combinedResponsive = gatewayStatus
    ? gatewayLiveSource
      ? gatewayResponsive + directResponsive
      : Math.max(gatewayResponsive, directResponsive)
    : directResponsive || (autoRoute?.ready_count ?? 0);
  const gatewayManagedExcluded = live?.excluded?.gateway_managed ?? 0;

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return catalog.filter((route) => {
      if (needle) {
        const haystack = `${route.name} ${route.model_id} ${route.provider_id}`.toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      if (filter === 'free') return route.is_free;
      if (filter === 'tools') return route.supports_tools;
      if (filter === 'json') return route.supports_json;
      if (filter === 'vision') return route.input_modalities.includes('image');
      if (filter === 'verified') return route.verified.inference === true;
      if (filter === 'long_context') return route.context_length >= 100_000;
      return true;
    });
  }, [catalog, filter, query]);

  const orderedRows = useMemo(() => {
    // A live, usable completion outranks an old "verified" flag. Provider HTTP
    // evidence comes from the same-origin status endpoint, never the browser.
    const liveRoutes = new Set(
      (live?.models ?? [])
        .filter((item) => item.responsive)
        .map((item) => item.route_key),
    );
    const healthyProviders = new Set(
      (gatewayStatus?.providers ?? [])
        .filter((item) => item.kind === 'ok')
        .map((item) => item.id),
    );
    const score = (route: ModelRoute) =>
      (liveRoutes.has(route.route_key) ? 32 : 0) +
      (healthyProviders.has(route.provider_id) ? 8 : 0) +
      (route.verified.inference ? 8 : 0) +
      ((route.usage?.successes ?? 0) > 0 ? 4 : 0) +
      (route.state === 'AVAILABLE' ? 2 : 0) +
      (route.is_free ? 1 : 0);
    return [...rows].sort((a, b) => {
      const delta = score(b) - score(a);
      if (delta !== 0) return delta;
      const traffic = (b.usage?.requests ?? 0) - (a.usage?.requests ?? 0);
      if (traffic !== 0) return traffic;
      return a.name.localeCompare(b.name);
    });
  }, [rows, live, gatewayStatus]);

  useEffect(() => {
    setVisibleRoutes(24);
  }, [filter, query]);

  const shownRows = orderedRows.slice(0, visibleRoutes);
  const noneVerified = orderedRows.length > 0 && !orderedRows.some((route) => route.verified.inference);
  const liveRouteKeys = new Set(
    (live?.models ?? []).filter((item) => item.responsive).map((item) => item.route_key),
  );

  return (
    <div className="screen-wrap gateway-screen">
      <SectionHeading
        eyebrow="دروازهٔ مدل مرکزی"
        title="مدلها و ارائهدهندگان XGPT"
        description="کشف زندهٔ کاتالوگ، مسیریابی بر پایهٔ قابلیت راستی‌آزمایی‌شده، قطع‌کنندهٔ خطا و جایگزینی خودکار."
        trailing={
          <button
            className="button button-quiet"
            onClick={onRefresh}
            disabled={refreshing}
          >
            {refreshing ? <span className="spinner spinner-small" /> : <Icon name="refresh" size={15} />}
            به‌روزرسانی کاتالوگ
          </button>
        }
      />
      <DiagnosticsPanel issues={diagnostics} />

      <section className={`gateway-hero gateway-${gatewayTone(gatewayState)}`}>
        <div className="gateway-orbit" aria-hidden="true">
          <span className="orbit-ring orbit-ring-a" />
          <span className="orbit-ring orbit-ring-b" />
          <span className="orbit-core">
            <Icon name="activity" size={22} />
          </span>
        </div>
        <div className="gateway-hero-copy">
          <span className="eyebrow">XSMART AutoRoute · وضعیت لحظه‌ای</span>
          <div className="gateway-hero-title">
            <h2>{gatewayHeroTitle(gatewayState)}</h2>
            <StatusBadge label={stateView.label} tone={stateView.tone} />
          </div>
          <p>
            مسیریابی فقط بر اساس شاهد واقعی است: کلید معتبر، پینگ/کاتالوگ موفق، نبود ۴۰۳ احراز هویت، نبود خنک‌سازی، و اولویت با استنتاج واقعی تأییدشدهٔ تازه. مدل صرفاً تنظیم‌شده «آماده» شمرده نمی‌شود و هیچ مدل پولی/نامشخص بدون شاهد انتخاب نمی‌شود.
          </p>
          {autoRoute && (
            <div className="gateway-autoroute-note">
              <strong>{autoRoute.ready_count.toLocaleString('fa-IR')}</strong> مسیر آماده در مسیریاب
              {typeof autoRoute.catalog_ready_count === 'number' && (
                <span> · {autoRoute.catalog_ready_count.toLocaleString('fa-IR')} مسیر با کاتالوگ/کلید تأییدشده</span>
              )}
              {autoRoute.best_route && (
                <span>
                  {' '}· {autoRoute.best_route.fresh_success ? 'نامزد برتر با پاسخ موفق تازه' : 'نامزد برتر بر پایهٔ کاتالوگ؛ پاسخ واقعی تازه ثبت نشده'}: <span dir="ltr">{autoRoute.best_route.provider_id}/{autoRoute.best_route.model_id}</span>
                </span>
              )}
              {autoRoute.blocked_auth_providers.length > 0 && (
                <span> · مسدودِ احراز هویت: <span dir="ltr">{autoRoute.blocked_auth_providers.join(', ')}</span></span>
              )}
              {autoRoute.cooling_providers.length > 0 && (
                <span> · در خنک‌سازی: <span dir="ltr">{autoRoute.cooling_providers.join(', ')}</span></span>
              )}
            </div>
          )}
        </div>
        <div className="gateway-hero-stats">
          <div><strong>{catalog.length}</strong><span>مسیر کشف‌شده</span></div>
          <div><strong>{freeCount}</strong><span>مدل رایگان</span></div>
          <div><strong>{verifiedCount}</strong><span>راستی‌آزمایی‌شده</span></div>
          <div><strong>{combinedResponsive}</strong><span>پاسخ زنده</span></div>
        </div>
        {freeTier && <FreeTierBar report={freeTier} />}
      </section>

      <nav className="gateway-section-menu" aria-label="منوی بخش مدلها">
        {[
          { id: 'gateway-connect', label: 'اتصالها', meta: `${providers.length} ارائهدهنده` },
          {
            id: 'gateway-live',
            label: 'پینگ زنده',
            meta: live || gatewayStatus ? `${combinedResponsive} پاسخگو` : 'اجرا نشده',
          },
          { id: 'gateway-catalog', label: 'کاتالوگ', meta: `${catalog.length} مسیر` },
        ].map((item) => (
          <button
            key={item.id}
            type="button"
            className="gateway-section-chip"
            onClick={() =>
              document.getElementById(item.id)?.scrollIntoView({
                behavior: 'smooth',
                block: 'start',
              })
            }
          >
            <strong>{item.label}</strong>
            <span>{item.meta}</span>
          </button>
        ))}
      </nav>

      <div id="gateway-connect" className="gateway-anchor">
        <ProviderSetup
          providers={providers}
          onUpdated={onProvidersUpdated}
          onCatalogReload={onCatalogReload}
          onTemplatesLoaded={handleTemplatesLoaded}
        />
        <ModelCredentials
          providers={providers}
          hiddenEnvVars={curatedEnvVars}
          onUpdated={onProvidersUpdated}
        />
        <OpenCodeBoundaryCard />

        <section className="panel-card gateway-health-matrix" aria-label="وضعیت سلامت ارائهدهندگان">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">تشخیص رانتایم · بدون افشای کلید</span>
              <h2>ماتریس سلامت ارائهدهندگان</h2>
              <p className="gateway-live-note">
                وضعیت از همان endpoint محلی Gateway خوانده میشود؛ latency واقعی و علت خطا نمایش
                داده میشود، نه یک چراغ سبز ساختگی.
              </p>
            </div>
            <StatusBadge
              label={gatewayStatus?.gateway.status === 'ok' ? 'Gateway زنده' : 'Gateway نامشخص'}
              tone={gatewayStatus?.gateway.status === 'ok' ? 'success' : 'warning'}
            />
          </div>
          <div className="gateway-health-summary" dir="auto">
            {gatewayStatus ? (
              <>
                {gatewayStatus.gateway.model_count} مدل ثبتشده · {gatewayStatus.responsive_count} پاسخگو ·{' '}
                {gatewayStatus.checked_count} بررسیشده ·{' '}
                {gatewayStatus.gateway.latency_ms != null
                  ? `تأخیر Gateway ${gatewayStatus.gateway.latency_ms}ms`
                  : 'تأخیر نامشخص'}
              </>
            ) : (
              'در انتظار نخستین بررسی زنده…'
            )}
          </div>
          <ul className="gateway-health-list">
            {(gatewayStatus?.providers ?? []).map((provider) => {
              const tone =
                provider.kind === 'ok'
                  ? 'good'
                  : provider.kind === 'quota'
                    ? 'warn'
                    : provider.configured
                      ? 'bad'
                      : 'muted';
              const width = Math.max(4, Math.min(100, (provider.latency_ms ?? 900) / 9));
              return (
                <li key={provider.id} className="gateway-health-row">
                  <span className={`ov-dot ov-dot-${tone}`} />
                  <div className="gateway-health-name">
                    <strong dir="auto">{provider.name}</strong>
                    <small dir="ltr">{provider.id}</small>
                  </div>
                  <div className="gateway-health-latency">
                    <span className="ov-latency-track">
                      <span className={`ov-latency-fill ov-latency-${tone}`} style={{ width: `${width}%` }} />
                    </span>
                    <small>{provider.latency_ms != null ? `${provider.latency_ms}ms` : '—'}</small>
                  </div>
                  <span className={`ov-chip ov-chip-${tone}`} dir="auto">
                    {provider.configured ? provider.reason_fa : 'بدون کلید'}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>

        <section className="panel-card gateway-router-cycle" aria-label="چرخه مسیریاب مدل">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">XGPT Model Router · چرخهٔ پنجمرحلهای</span>
              <h2>چرخه تصمیمگیری مدل</h2>
            </div>
          </div>
          <ol className="gateway-cycle-steps">
            <li><strong>کشف</strong><span>{catalog.length} مسیر از کاتالوگ و Gateway</span></li>
            <li><strong>صلاحیت</strong><span>{freeCount} رایگان · {verifiedCount} تأییدشده</span></li>
            <li>
              <strong>پینگ</strong>
              <span>
                {combinedResponsive} پاسخگوی واقعی
                {gatewayLiveSource && directResponsive > 0
                  ? ` (${gatewayResponsive} زندهٔ Gateway + ${directResponsive} مستقیم)`
                  : ''}
              </span>
            </li>
            <li><strong>مسیرگیری</strong><span>{autoRoute?.ready_count ?? 0} مسیر آماده</span></li>
            <li><strong>جایگزینی و ممیزی</strong><span>{usage.totals.failures} خطای ثبتشده</span></li>
          </ol>
        </section>
      </div>

      <div className="gateway-metrics">
        <div className="metric-card">
          <span className="metric-icon"><Icon name="send" size={16} /></span>
          <div>
            <small>درخواست‌ها</small>
            <strong>{formatCompact(usage.totals.requests)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon"><Icon name="check" size={16} /></span>
          <div>
            <small>پاسخ موفق</small>
            <strong>{formatCompact(usage.totals.successes)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon metric-icon-warn"><Icon name="alert" size={16} /></span>
          <div>
            <small>خطا و جایگزینی</small>
            <strong>{formatCompact(usage.totals.failures)}</strong>
          </div>
        </div>
        <div className="metric-card">
          <span className="metric-icon"><Icon name="cpu" size={16} /></span>
          <div>
            <small>توکن مصرف‌شده</small>
            <strong>{formatCompact(usage.totals.total_tokens)}</strong>
          </div>
        </div>
      </div>

      <section id="gateway-live" className="panel-card gateway-live">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">دستور /model · تشخیص زنده</span>
            <h2>بهترین مدلهای پاسخگو</h2>
            <p className="gateway-live-note">
              پینگ ۲۰۰ و پاسخ واقعی هر مدل در همان لحظه سنجیده می‌شود؛ مدل‌های پولی و
              بی‌پاسخ نمایش داده نمی‌شوند. دامنهٔ این بررسی مسیرهای غیرمدیریتی است
              {gatewayManagedExcluded > 0
                ? `؛ ${gatewayManagedExcluded} مسیر مدیریت‌شده توسط Gateway در ماتریس سلامت بالا سنجیده می‌شود.`
                : '؛ مسیرهای مدیریت‌شده توسط Gateway در ماتریس سلامت بالا سنجیده می‌شوند.'}
            </p>
          </div>
          <button
            className="button button-outline"
            onClick={() => void runLive()}
            disabled={liveBusy}
          >
            {liveBusy ? <span className="spinner spinner-small" /> : <Icon name="activity" size={15} />}
            تشخیص زنده
          </button>
        </div>
        {liveError && <div className="gateway-live-empty">خطا: {liveError}</div>}
        {live && (
          <>
            <LiveModelsList report={live} />
          </>
        )}
      </section>

      <section id="gateway-catalog" className="panel-card gateway-catalog">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">شاهد کاتالوگ و قابلیت</span>
            <h2>مسیرهای مدل</h2>
          </div>
          <div className="gateway-search">
            <Icon name="search" size={14} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="جست‌وجوی مدل یا ارائه‌دهنده…"
              aria-label="جست‌وجوی مدل"
            />
          </div>
        </div>
        <div className="gateway-filters" role="tablist" aria-label="فیلتر مسیرها">
          {GATEWAY_FILTERS.map((item) => (
            <button
              key={item.id}
              role="tab"
              aria-selected={filter === item.id}
              className={`gateway-filter${filter === item.id ? ' gateway-filter-active' : ''}`}
              onClick={() => setFilter(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {noneVerified && (
          <p className="gateway-catalog-note">
            <Icon name="alert" size={13} />
            این {orderedRows.length.toLocaleString('fa-IR')} مسیر فقط از کاتالوگ کشف شده‌اند و هنوز
            پاسخ واقعی نداده‌اند؛ با «تشخیص زنده» یا راستی‌آزمایی هر مسیر تأیید می‌شوند. تا آن
            زمان، هیچ‌کدام «در دسترس» شمرده نمی‌شوند.
          </p>
        )}
        {rows.length === 0 ? (
          <div className="provider-empty">
            <div className="empty-icon"><Icon name="cpu" size={20} /></div>
            <div>
              <strong>مسیری با این فیلتر پیدا نشد</strong>
              <p>کاتالوگ را به‌روزرسانی کنید یا فیلتر را تغییر دهید.</p>
            </div>
          </div>
        ) : (
          <div className="gateway-model-grid">
            {shownRows.map((route) => {
              const status = providerState(route.state, route.catalog_verified);
              const busy = verifyingRoute === route.route_key;
              return (
                <article
                  className={`gateway-model-card${route.is_free ? ' is-free' : ''}${route.verified.inference ? ' is-verified' : ''}`}
                  key={route.route_key}
                >
                  <div className="gateway-model-head">
                    <div>
                      <strong>{route.name}</strong>
                      <code dir="ltr">{route.model_id}</code>
                    </div>
                    <StatusBadge label={status.label} tone={status.tone} />
                  </div>
                  <div className="gateway-model-badges">
                    {route.is_free && (
                      <span
                        className="model-badge model-badge-free"
                        title={
                          route.verified.inference
                            ? 'قیمت رایگان از کاتالوگ؛ این مسیر پاسخ واقعی ثبت‌شده دارد.'
                            : 'قیمت رایگان فقط از کاتالوگ خوانده شده؛ هنوز پاسخ واقعی برای این مسیر ثبت نشده است.'
                        }
                      >
                        <Icon name="sparkles" size={11} /> رایگان
                        {route.verified.inference ? '' : ' (کاتالوگ)'}
                      </span>
                    )}
                    {liveRouteKeys.has(route.route_key) && (
                      <span className="model-badge model-badge-live">
                        <Icon name="activity" size={11} /> پاسخ زنده
                      </span>
                    )}
                    {route.verified.inference && (
                      <span className="model-badge model-badge-verified">
                        <Icon name="check" size={11} /> تأیید استنتاج
                      </span>
                    )}
                    {route.supports_tools && <span className="model-badge">ابزار</span>}
                    {route.supports_json && <span className="model-badge">JSON</span>}
                    {route.input_modalities.includes('image') && <span className="model-badge">بینایی</span>}
                    {route.supports_reasoning && <span className="model-badge">استدلال</span>}
                    {route.context_length >= 100_000 && (
                      <span className="model-badge">
                        زمینهٔ {formatCompact(route.context_length)}
                      </span>
                    )}
                  </div>
                  <dl className="gateway-model-meta">
                    <div>
                      <dt>ارائه‌دهنده</dt>
                      <dd dir="ltr">{route.provider_id}</dd>
                    </div>
                    <div>
                      <dt>میانگین تأخیر</dt>
                      <dd>{formatLatency(route.usage?.average_latency_ms ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>درخواست</dt>
                      <dd>{formatCompact(route.usage?.requests ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>آخرین بررسی</dt>
                      <dd title={formatDate(route.last_checked_at)}>
                        {formatAge(route.last_checked_at)}
                      </dd>
                    </div>
                  </dl>
                  {route.circuit.state !== 'CLOSED' && (
                    <div className={`gateway-circuit gateway-circuit-${route.circuit.state.toLowerCase()}`}>
                      <Icon name="alert" size={13} />
                      قطع‌کننده: {route.circuit.state}
                      {route.circuit.cooldown_remaining_seconds > 0
                        ? ` · ${Math.ceil(route.circuit.cooldown_remaining_seconds)}s`
                        : ''}
                    </div>
                  )}
                  {route.may_train_on_prompts && (
                    <div className="gateway-privacy-flag">
                      <Icon name="shield" size={13} />
                      ممکن است اعلان‌ها برای بهبود سرویس بالادستی ثبت شوند؛ دادهٔ حساس ارسال نکنید.
                    </div>
                  )}
                  {route.failure_reason && (
                    <div className="provider-failure">
                      <Icon name="alert" size={13} />
                      {shorten(route.failure_reason, 180)}
                    </div>
                  )}
                  <button
                    className="button button-quiet gateway-verify"
                    onClick={() => onVerify(route.route_key)}
                    disabled={busy}
                  >
                    {busy ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <Icon name="shieldCheck" size={14} />
                    )}
                    {route.verified.inference ? 'راستی‌آزمایی دوباره' : 'راستی‌آزمایی استنتاج'}
                  </button>
                </article>
              );
            })}
          </div>
        )}
        {shownRows.length < orderedRows.length && (
          <div className="gateway-catalog-more">
            <span>
              نمایش {shownRows.length.toLocaleString('fa-IR')} از{' '}
              {orderedRows.length.toLocaleString('fa-IR')} مسیر — مرتب‌شده بر اساس شاهد واقعی
            </span>
            <button
              className="button button-quiet"
              onClick={() => setVisibleRoutes((current) => current + 36)}
            >
              <Icon name="chevron" size={14} />
              نمایش مسیرهای بیشتر
            </button>
          </div>
        )}
        <div className="provider-hint">
          <Icon name="lock" size={16} />
          <span>
            کلیدها فقط در محیط Runtime می‌مانند. متن ارسالی به مدل‌های آزاد پیش از خروج،
            از نظر رازهای محیطی پاک‌سازی می‌شود.
          </span>
        </div>
      </section>
    </div>
  );
}

function GitSyncPanel({ onNotice }: { onNotice: (notice: Notice) => void }) {
  const [status, setStatus] = useState<import('./api').GitSyncStatus | null>(null);
  const [token, setToken] = useState('');
  const [username, setUsername] = useState('');
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  useEffect(() => { void api.gitSync().then(r=>{setStatus(r.git_sync); setUsername(r.git_sync.username||'');}).catch(e=>onNotice({title:'وضعیت Git Sync خوانده نشد',message:errorText(e),tone:'warning'})); }, [onNotice]);
  const save = async () => { if (!token.trim()) return; setBusy(true); try { const r = await api.configureGitSync({ token: token.trim(), username: username.trim(), enabled: true }); setStatus(r.git_sync); setToken(''); onNotice({title:'توکن Git ذخیره شد',message:'توکن فقط محلی (chmod 600) ذخیره شد و در لاگ/API نمایش داده نمی‌شود.',tone:'success'}); } catch(e){ onNotice({title:'ذخیره نشد',message:errorText(e),tone:'danger'});} finally{setBusy(false);} };
  const test = async () => { setTesting(true); try { const r = await api.testGitSync(); onNotice({title:r.ok?'اتصال Git تایید شد':'اتصال Git ناموفق',message:r.ok?(r.stdout||'دسترسی خواندن remote تایید شد.'):(r.stderr||r.stdout||'خطا'),tone:r.ok?'success':'warning'});} catch(e){ onNotice({title:'تست ناموفق',message:errorText(e),tone:'danger'});} finally{setTesting(false);} };
  const clear = async () => { setBusy(true); try { const r = await api.clearGitSync(); setStatus(r.git_sync); setToken(''); onNotice({title:'توکن Git حذف شد',message:'همگام‌سازی خودکار تا تنظیم مجدد متوقف می‌شود.',tone:'success'});} catch(e){ onNotice({title:'حذف نشد',message:errorText(e),tone:'danger'});} finally{setBusy(false);} };
  return (
    <section className="panel-card">
      <div className="panel-heading"><div><span className="eyebrow">همگام‌سازی خودکار مخزن</span><h2>GitHub Sync</h2></div><StatusBadge label={status?.configured ? 'پیکربندی شده' : 'نیازمند تنظیم'} tone={status?.configured ? 'success' : 'warning'} /></div>
      <p className="panel-copy">برای آپدیت خودکار هنگام تغییر مخزن، GitHub Personal Access Token وارد کنید (ترجیحاً fine-grained، دسترسی read). رمز عبور GitHub ذخیره نمی‌شود؛ توکن محلی با chmod 600 نگه داشته می‌شود.</p>
      <div className="field-grid">
        <label className="field"><span>نام کاربری (اختیاری)</span><input dir="ltr" value={username} onChange={(e)=>setUsername(e.target.value)} placeholder="x-access-token" autoComplete="off" /></label>
        <label className="field"><span>GitHub Token / PAT</span><input dir="ltr" type="password" value={token} onChange={(e)=>setToken(e.target.value)} placeholder={status?.configured ? `تنظیم شده: ${status.token_masked}` : 'ghp_... / github_pat_...'} autoComplete="new-password" /></label>
      </div>
      <div className="action-row" style={{marginTop:'12px', display:'flex', gap:'8px', flexWrap:'wrap'}}>
        <button className="button button-primary" onClick={()=>void save()} disabled={busy || !token.trim()}>{busy ? <span className="spinner spinner-small" /> : <Icon name="lock" size={14} />}ذخیره امن توکن</button>
        <button className="button button-quiet" onClick={()=>void test()} disabled={testing || !status?.configured}>{testing ? <span className="spinner spinner-small" /> : <Icon name="activity" size={14} />}تست اتصال واقعی</button>
        <button className="button button-quiet" onClick={()=>void clear()} disabled={busy || !status?.configured}><Icon name="trash" size={14} />حذف توکن</button>
      </div>
      <small className="subtle-note" style={{display:'block', marginTop:'10px'}}>auto-update با سرویس runit هر <code dir="ltr">XGPT_AUTOUPDATE_INTERVAL_SECONDS</code> (پیش‌فرض ۱۸۰ ثانیه) بررسی می‌کند؛ اگر فایل محلی dirty باشد برای حفاظت از کار شما اعمال نمی‌شود.</small>
    </section>
  );
}

function SettingsView({
  providers,
  system,
  authExpires,
  verifyingId,
  onVerify,
  onLogout,
  onNotice,
}: {
  providers: Provider[];
  system: Record<string, unknown> | null;
  authExpires: string | null;
  verifyingId: string | null;
  onVerify: (provider: Provider) => void;
  onLogout: () => void;
  onNotice: (notice: Notice) => void;
}) {
  const modelRouter = (system?.model_router ?? {}) as Record<string, unknown>;
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="کنترل و حریم خصوصی"
        title="تنظیمات"
        description="وضعیت و اتصال را مدیریت کنید؛ کلید ارائه‌دهنده در مرورگر نمایش داده نمی‌شود."
      />
      <GitSyncPanel onNotice={onNotice} />
      <div className="settings-grid">
        <section className="panel-card settings-session">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">نشست</span>
              <h2>ورود امن</h2>
            </div>
            <span className="session-shield">
              <Icon name="lock" size={19} />
            </span>
          </div>
          <div className="settings-row">
            <div>
              <strong>نشست فعال</strong>
              <p>کوکی نشست HttpOnly؛ توکن در Web Storage ذخیره نمی‌شود.</p>
            </div>
            <StatusBadge label="احراز هویت‌شده" tone="success" />
          </div>
          <div className="settings-row">
            <div>
              <strong>پایان نشست</strong>
              <p>{formatDate(authExpires)}</p>
            </div>
            <Icon name="clock" size={16} />
          </div>
          <button
            className="button button-danger-quiet"
            onClick={onLogout}
          >
            <Icon name="logout" size={16} />
            خروج و لغو نشست
          </button>
        </section>
        <section className="panel-card settings-model-summary">
          <div className="panel-heading">
            <div>
              <span className="eyebrow">مسیریابی</span>
              <h2>ارائه‌دهنده‌ها</h2>
            </div>
            <Icon name="cpu" size={18} />
          </div>
          <div className="settings-row">
            <div>
              <strong>وضعیت کلی</strong>
              <p>
                {providers.filter((provider) => provider.state === 'AVAILABLE').length} از{' '}
                {providers.length} ارائه‌دهنده با پاسخ واقعی تأیید شده است
              </p>
            </div>
            <StatusBadge
              label={providerState(String(modelRouter.state ?? ''), false).label}
              tone={providerState(String(modelRouter.state ?? ''), false).tone}
            />
          </div>
          {providers.length > 0 &&
            providers.every((provider) => provider.state !== 'AVAILABLE') && (
              <p className="settings-note settings-note-alert">
                هیچ مسیری پاسخ واقعی نداده است؛ وضعیت «در دسترس» فقط با یک درخواست موفق
                تازه تأیید می‌شود. اگر همهٔ مسیرها خطای ۴۰۳ یا ۴۲۹ می‌دهند، مشکل شبکه یا
                سهمیهٔ حساب است، نه پیکربندی XGPT.
              </p>
            )}
          <p className="settings-note">
            هیچ ارائه‌دهنده‌ای پیش‌فرض نیست. سهمیه، رایگان‌بودن و سازگاری فقط با شواهد معتبر اعلام می‌شود.
          </p>
        </section>
      </div>
      <section className="panel-card providers-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">ثبت‌شده در Runtime</span>
            <h2>مدل‌ها و ارائه‌دهنده‌ها</h2>
          </div>
          <span className="count-chip">
            <Icon name="cpu" size={14} />
            {providers.length}
          </span>
        </div>
        {providers.length === 0 ? (
          <div className="provider-empty">
            <div className="empty-icon">
              <Icon name="cpu" size={20} />
            </div>
            <div>
              <strong>ارائه‌دهنده‌ای پیکربندی نشده</strong>
              <p>
                از محیط خصوصی Runtime،{' '}
                <code dir="ltr">XGPT_PROVIDERS_JSON</code> را تنظیم و کلید را فقط در متغیر محیطی تعیین کنید؛ سپس سرویس را راه‌اندازی دوباره کنید.
              </p>
            </div>
          </div>
        ) : (
          <div className="provider-list">
            {providers.map((provider) => {
              const status = providerState(provider.state, provider.catalog_verified);
              return (
                <article className="provider-row" key={provider.id}>
                  <div className="provider-row-main">
                    <span className="provider-orb">
                      <Icon name="cpu" size={19} />
                    </span>
                    <div>
                      <div className="provider-name-row">
                        <strong>{provider.name}</strong>
                        <code dir="ltr">{provider.id}</code>
                      </div>
                      <div className="provider-model" dir="ltr">
                        {provider.model}
                      </div>
                      <div className="provider-pills">
                        <StatusBadge label={status.label} tone={status.tone} />
                        <span className="provider-credential">
                          <Icon
                            name={provider.credential_configured ? 'lock' : 'alert'}
                            size={12}
                          />
                          کلید{' '}
                          {provider.credential_configured
                            ? 'تنظیم شده'
                            : provider.configured
                              ? 'نیاز نیست'
                              : 'تنظیم نشده'}
                        </span>
                        <span className="provider-cost">
                          هزینه: {provider.cost_class === 'free'
                            ? 'ادعای پیکربندی'
                            : provider.cost_class === 'paid'
                              ? 'پیکربندی پرداختی'
                              : 'نامشخص'}
                          · تأیید مستقل نشده
                        </span>
                      </div>
                    </div>
                  </div>
                  <div className="provider-row-actions">
                    <div className="provider-times">
                      <small title={formatDate(provider.last_checked_at)}>
                        آخرین بررسی: {formatAge(provider.last_checked_at)}
                      </small>
                      <small title={formatDate(provider.last_successful_request_at)}>
                        پاسخ موفق: {formatAge(provider.last_successful_request_at)}
                      </small>
                    </div>
                    <button
                      className="button button-quiet"
                      onClick={() => onVerify(provider)}
                      disabled={verifyingId === provider.id || !provider.configured}
                    >
                      {verifyingId === provider.id ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <>
                          <Icon name="refresh" size={15} />
                          بررسی کاتالوگ
                        </>
                      )}
                    </button>
                  </div>
                  {provider.failure_reason && (
                    <div className="provider-failure">
                      <Icon name="alert" size={14} />
                      {provider.failure_reason}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
        <div className="provider-hint">
          <Icon name="shieldCheck" size={16} />
          <span>
            عملیات شبکه فقط از Runtime انجام می‌شود. رازهای API در UI، گزارش رویداد یا پاسخ API برگردانده نمی‌شوند.
          </span>
        </div>
      </section>
      <MemoryPanel onNotice={onNotice} />
      <section className="panel-card privacy-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">حریم خصوصی</span>
            <h2>داده و نگهداری</h2>
          </div>
          <Icon name="shield" size={18} />
        </div>
        <div className="privacy-grid">
          <div>
            <strong>
              <Icon name="memory" size={15} />
              گفت‌وگوها
            </strong>
            <p>در SQLite محلی ذخیره می‌شوند؛ از دکمهٔ حذف ماموریت می‌توانید تاریخچه را پاک کنید.</p>
          </div>
          <div>
            <strong>
              <Icon name="eye" size={15} />
              حافظه
            </strong>
            <p>فقط با ذخیرهٔ صریح شما ثبت می‌شود و برای هر درخواست جداگانه می‌توانید استفاده از آن را خاموش کنید.</p>
          </div>
          <div>
            <strong>
              <Icon name="lock" size={15} />
              آفلاین
            </strong>
            <p>Service Worker فقط پوسته و دارایی عمومی را نگه می‌دارد؛ API و پاسخ خصوصی cache نمی‌شوند.</p>
          </div>
        </div>
      </section>
      <div className="settings-footer">
        XGPT OS · پیاده‌سازی تازه بر پایهٔ قرارداد محصول · نسخهٔ{' '}
        {String(system?.version ?? 'نامشخص')}
      </div>
    </div>
  );
}

function MemoryPanel({ onNotice }: { onNotice: (notice: Notice) => void }) {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [category, setCategory] = useState<MemoryItem['category']>('note');
  const [pendingDelete, setPendingDelete] = useState<MemoryItem | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await api.memories();
      setItems(response.items);
    } catch (error) {
      onNotice({
        title: 'حافظه بارگذاری نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setLoading(false);
    }
  }, [onNotice]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => onMemoryChanged(() => void refresh()), [refresh]);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!title.trim() || !content.trim() || saving) return;
    setSaving(true);
    try {
      const response = await api.saveMemory({
        category,
        title: title.trim(),
        content: content.trim(),
        tags: [],
      });
      setItems((current) => [response.item, ...current]);
      setTitle('');
      setContent('');
      onNotice({
        title: 'حافظه ذخیره شد',
        message: 'فقط برای درخواست‌هایی استفاده می‌شود که گزینهٔ حافظه را روشن کنید.',
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'ذخیره انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSaving(false);
    }
  };

  const remove = async (item: MemoryItem) => {
    setPendingDelete(null);
    try {
      await api.deleteMemory(item.id);
      setItems((current) =>
        current.filter((entry) => entry.id !== item.id)
      );
      onNotice({
        title: 'حافظه حذف شد',
        message: 'مورد از پایگاه دادهٔ محلی پاک شد.',
        tone: 'success',
      });
    } catch (error) {
      onNotice({
        title: 'حذف انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    }
  };

  return (
    <section className="panel-card memory-panel">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">حافظهٔ پایدار</span>
          <h2>مواردی که خودتان ذخیره کرده‌اید</h2>
        </div>
        <span className="count-chip">
          <Icon name="memory" size={14} />
          {items.length}
        </span>
      </div>
      <div className="memory-panel-layout">
        <form className="memory-form" onSubmit={(event) => void save(event)}>
          <label htmlFor="memory-category">دسته</label>
          <select
            id="memory-category"
            value={category}
            onChange={(event) =>
              setCategory(event.target.value as MemoryItem['category'])
            }
          >
            <option value="note">یادداشت</option>
            <option value="preference">ترجیح</option>
            <option value="project">پروژه</option>
            <option value="workflow">روال‌کار</option>
            <option value="failure">تجربهٔ ناموفق</option>
          </select>
          <label htmlFor="memory-title">عنوان</label>
          <input
            id="memory-title"
            className="text-input"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={160}
            placeholder="مثلاً پاسخ کوتاه"
          />
          <label htmlFor="memory-content">محتوا</label>
          <textarea
            id="memory-content"
            className="memory-textarea"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            maxLength={12_000}
            rows={3}
            placeholder="اطلاعاتی که می‌خواهید در درخواست‌های منتخب استفاده شود…"
          />
          <button
            className="button button-primary"
            type="submit"
            disabled={!title.trim() || !content.trim() || saving}
          >
            {saving ? (
              <span className="spinner spinner-small" />
            ) : (
              <>
                <Icon name="plus" size={16} />
                ذخیرهٔ صریح
              </>
            )}
          </button>
          <p>ذخیره‌شده در SQLite محلی؛ هیچ موردی بدون این فرم افزوده نمی‌شود.</p>
        </form>
        <div className="memory-list-wrap">
          <div className="memory-list-heading">
            <strong>ذخیره‌شده‌ها</strong>
            {!loading && <span>{items.length} مورد</span>}
          </div>
          {loading ? (
            <div className="memory-loading">
              <span className="spinner spinner-small" />
              در حال بارگذاری
            </div>
          ) : items.length === 0 ? (
            <div className="memory-empty">
              <Icon name="memory" size={21} />
              <span>حافظه خالی است</span>
            </div>
          ) : (
            <div className="memory-list">
              {items.map((item) => (
                <article className="memory-item" key={item.id}>
                  <div className="memory-item-top">
                    <span className="memory-category">
                      {item.category}
                    </span>
                    <button
                      className="icon-button delete-memory"
                      onClick={() => setPendingDelete(item)}
                      aria-label={`حذف حافظه ${item.title}`}
                    >
                      <Icon name="trash" size={15} />
                    </button>
                  </div>
                  <strong>{item.title}</strong>
                  <p dir="auto">{item.content}</p>
                  <small>{formatDate(item.updated_at)}</small>
                </article>
              ))}
            </div>
          )}
        </div>
      </div>

      <Sheet
        open={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        eyebrow="حذف حافظه"
        title="این مورد حذف شود؟"
        description="این حافظه از پایگاه دادهٔ محلی پاک می‌شود و دیگر در درخواست‌ها استفاده نخواهد شد."
        tone="danger"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setPendingDelete(null)}>
              انصراف
            </button>
            <button
              type="button"
              className="button button-danger-quiet"
              onClick={() => {
                if (pendingDelete) void remove(pendingDelete);
              }}
            >
              <Icon name="trash" size={15} /> حذف قطعی
            </button>
          </>
        }
      >
        {pendingDelete && (
          <div className="tool-confirm-block">
            <strong>{pendingDelete.title}</strong>
            <p dir="auto">{shorten(pendingDelete.content, 160)}</p>
          </div>
        )}
      </Sheet>
    </section>
  );
}


function takeHandoffToken(): string | null {
  if (!window.location.hash) return null;
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get('handoff');
  if (!token) return null;
  // Remove the single-use secret from the address bar & history immediately.
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
  return token;
}

/**
 * The view the owner was last on.
 *
 * The capsule is a view on this dashboard, and every launch (or a runtime
 * restart that reloads the WebView) used to drop the owner back on the
 * assistant no matter what they were doing. Restoring the last view is safe
 * because the id is validated against the real navigation list. Tests keep the
 * plain default so a stored value from another test cannot leak in.
 */
const SECTION_STORAGE_KEY = 'xgpt.last-section';

/** Resolve a stored section id to a real view; anything else is the default. */
export function sectionFromSaved(saved: string | null): View {
  if (saved && NAV_ITEMS.some((item) => item.id === saved)) return saved as View;
  return 'assistant';
}

function initialSection(): View {
  if (import.meta.env.MODE === 'test') return 'assistant';
  try {
    return sectionFromSaved(window.localStorage.getItem(SECTION_STORAGE_KEY));
  } catch {
    // Private mode / disabled storage: the default view is still fine.
    return 'assistant';
  }
}

export default function App() {
  const [section, setSection] = useState<View>(initialSection);
  useEffect(() => {
    if (import.meta.env.MODE === 'test') return;
    try {
      window.localStorage.setItem(SECTION_STORAGE_KEY, section);
    } catch {
      // Storage is a convenience here; the dashboard works without it.
    }
  }, [section]);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [approvingMission, setApprovingMission] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Mission | null>(null);
  const [actionPrompt, setActionPrompt] = useState<ActionPrompt | null>(null);
  const [approvalPrompt, setApprovalPrompt] = useState<ApprovalPrompt | null>(null);
  const [clipboardText, setClipboardText] = useState('XGPT OS');
  const [health, setHealth] = useState<RuntimeHealth | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [authenticated, setAuthenticated] = useState(false);
  const [authExpires, setAuthExpires] = useState<string | null>(null);
  const [booting, setBooting] = useState(true);
  const [pairingBusy, setPairingBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [system, setSystem] = useState<Record<string, unknown> | null>(null);
  const [project, setProject] = useState<Record<string, unknown> | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [catalog, setCatalog] = useState<ModelRoute[]>([]);
  const [gatewayUsage, setGatewayUsage] = useState<GatewayUsage>({
    totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
    routes: [],
  });
  const [gatewayState, setGatewayState] = useState('NOT_CONFIGURED');
  const [autoRoute, setAutoRoute] = useState<import('./api').AutoRouteSnapshot | null>(null);
  const [freeTier, setFreeTier] = useState<import('./api').FreeTierReport | null>(null);
  const [refreshingGateway, setRefreshingGateway] = useState(false);
  const [verifyingRoute, setVerifyingRoute] = useState<string | null>(null);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [assistantCapabilities, setAssistantCapabilities] = useState<AssistantCapability[]>([]);
  const [assistantInspection, setAssistantInspection] = useState<AssistantInspection | null>(null);
  const [assistantInspecting, setAssistantInspecting] = useState(false);
  const [registeredActions, setRegisteredActions] = useState<RegisteredAction[]>([]);
  const [permissionStatus, setPermissionStatus] = useState<PermissionCenterStatus | null>(null);
  const [permissionBusy, setPermissionBusy] = useState<string | null>(null);
  const [gitSyncStatus, setGitSyncStatus] = useState<import('./api').GitSyncStatus | null>(null);
  const promptedNoKeyRef = useRef(false);
  const promptedGitSyncRef = useRef(false);
  const [checkingAll, setCheckingAll] = useState(false);
  const [executingAction, setExecutingAction] = useState<string | null>(null);
  const [missions, setMissions] = useState<Mission[]>([]);
  const [missionTotal, setMissionTotal] = useState(0);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversationManagerOpen, setConversationManagerOpen] = useState(false);
  const [activeMissionId, setActiveMissionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [missionEvents, setMissionEvents] = useState<MissionEvent[]>([]);
  const [missionTelemetry, setMissionTelemetry] = useState<MissionTelemetry | null>(null);
  const [telemetryRuntimeHealth, setTelemetryRuntimeHealth] =
    useState<RuntimeTelemetryHealth | null>(null);
  const [liveText, setLiveText] = useState('');
  const [liveReasoning, setLiveReasoning] = useState('');
  const liveBufferRef = useRef('');
  const liveTimerRef = useRef<number | null>(null);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [input, setInput] = useState('');
  const [mode, setMode] = useState<'assistant' | 'plan'>('assistant');
  const [useMemory, setUseMemory] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [remediatingId, setRemediatingId] = useState<string | null>(null);
  const autoCapabilityChecked = useRef(false);
  const [capabilityDetails, setCapabilityDetails] = useState<
    Record<string, Record<string, unknown> | null>
  >({});
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceOutputAccepted, setVoiceOutputAccepted] = useState(false);
  const [voicePrompt, setVoicePrompt] = useState<
    | { kind: 'input' }
    | { kind: 'output'; text: string; language: string }
    | null
  >(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [newChatKey, setNewChatKey] = useState(0);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  // Baseline for keyboard detection. `visualViewport.height < innerHeight` is
  // not usable in the capsule: with an adjust-resize WebView both shrink
  // together, so the keypad went undetected and the bottom bar covered the
  // composer. Compare against the tallest height seen instead.
  const keyboardStateRef = useRef<KeyboardState>({
    baseline: { width: 0, height: 0 },
    open: false,
  });
  const [approvalDismissed, setApprovalDismissed] = useState(false);
  const [approvingTool, setApprovingTool] = useState(false);
  const approvalBusyRef = useRef(false);
  const [streamRetry, setStreamRetry] = useState(0);
  const streamErrorsRef = useRef(0);
  const streamRetryTimerRef = useRef<number | null>(null);
  const streamMissionRef = useRef<string | null>(null);
  const eventCursorRef = useRef(0);
  const eventCursorMissionRef = useRef<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  const activeMission = useMemo(
    () => missions.find((mission) => mission.id === activeMissionId) ?? null,
    [missions, activeMissionId]
  );

  // Execution telemetry is fetched from the Core endpoint only: the UI never
  // derives progress, tokens, diffs or test status on its own. Poll while a
  // mission is active and refresh once whenever its event stream changes.
  useEffect(() => {
    const missionId = activeMissionId;
    if (!missionId) {
      setMissionTelemetry(null);
      setTelemetryRuntimeHealth(null);
      return;
    }
    let cancelled = false;
    const load = async () => {
      try {
        const response = await api.missionTelemetry(missionId);
        if (cancelled) return;
        setMissionTelemetry(response.telemetry);
        setTelemetryRuntimeHealth(response.runtime_health);
      } catch {
        // Keep the last backend-sourced snapshot; never invent state.
      }
    };
    void load();
    const activeStatus = activeMission?.status;
    const terminal = activeStatus
      ? TERMINAL_MISSION_STATES.has(activeStatus)
      : false;
    const timer = terminal ? null : window.setInterval(() => void load(), 2500);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearInterval(timer);
    };
  }, [activeMissionId, activeMission?.status, missionEvents.length]);

  const refreshConversationMessages = useCallback(
    async (targetId?: string | null) => {
      const target = targetId ?? conversationId;
      if (!target) return;
      try {
        const response = await api.conversationMessages(target);
        setMessages(response.messages);
      } catch {
        // Missing or expired sessions are handled centrally by the API layer.
      }
    },
    [conversationId]
  );

  const hydrateMissionEvents = useCallback(async (missionId: string) => {
    try {
      const { events } = await api.missionEventHistory(missionId);
      eventCursorRef.current = events.reduce(
        (max, event) => Math.max(max, Number(event.id) || 0),
        0,
      );
      eventCursorMissionRef.current = missionId;
      setMissionEvents((current) => {
        const merged = new Map<number, MissionEvent>();
        for (const event of current) {
          if (event.mission_id === missionId) merged.set(event.id, event);
        }
        for (const event of events) {
          // Deltas are streaming text, not milestones: replaying them would
          // flood the event list with repeated "دریافت پاسخ" rows.
          if (event.event_type === 'assistant_delta') continue;
          merged.set(event.id, event);
        }
        return [...merged.values()].sort((a, b) => a.id - b.id).slice(-40);
      });
      // Reconnect-safe stream: deltas stay out of the milestone list above,
      // but a reload/SSE drop mid-answer must not blank the partial text.
      // Restore it only while the mission is active; after a terminal event
      // the persisted final message is authoritative.
      const rebuilt = reconstructStreamText(events);
      if (!rebuilt.terminal) {
        if (rebuilt.text) {
          setLiveText((current) =>
            rebuilt.text.length > current.length ? rebuilt.text : current,
          );
        }
        if (rebuilt.reasoning) {
          setLiveReasoning((current) =>
            rebuilt.reasoning.length > current.length ? rebuilt.reasoning : current,
          );
        }
      }
    } catch {
      // Keep whatever the live stream already delivered.
    }
  }, []);

  const syncMission = useCallback(async (missionId: string) => {
    try {
      const { mission } = await api.mission(missionId);
      setMissions((current) =>
        current.some((item) => item.id === missionId)
          ? current.map((item) => (item.id === missionId ? mission : item))
          : [mission, ...current],
      );
      return mission;
    } catch {
      return null;
    }
  }, []);

  const circuitState = useMemo(() => {
    const open = providers.find(
      (provider) => provider.circuit?.state === 'OPEN'
    );
    return open?.circuit?.state ?? null;
  }, [providers]);

  const unreadActiveCount = useMemo(
    () =>
      missions.filter(
        (mission) => !TERMINAL_MISSION_STATES.has(mission.status)
      ).length,
    [missions]
  );

  const runtimeMeta = useMemo(() => {
    const runtime = (system?.runtime ?? {}) as Record<string, unknown>;
    const mode = String(runtime.mode ?? '');
    const pid = typeof runtime.pid === 'number' ? runtime.pid : null;
    const uptime =
      typeof runtime.uptime_seconds === 'number' ? runtime.uptime_seconds : null;
    const parts = [
      mode ? runtimeModeLabel(mode) : '',
      pid ? `PID ${pid}` : '',
      uptime !== null ? formatUptime(uptime) : '',
    ].filter(Boolean);
    return parts.join(' · ');
  }, [system]);

  const startNewMission = useCallback(async () => {
    setSection('assistant');
    setNewChatKey((key) => key + 1);
    if (!authenticated) return;
    try {
      const { conversation } = await api.createConversation();
      setConversationId(conversation.id);
      setActiveMissionId(null);
      setMessages([]);
      setMissionEvents([]);
      setLiveText('');
      setLiveReasoning('');
      setNotice({
        title: 'گفتگوی تازه',
        message: 'تاریخچهٔ گفتگوی قبل حفظ شد و گفتگوی جدید در Core ایجاد گردید.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'گفتگوی تازه ایجاد نشد',
        message: errorText(error),
        tone: 'warning',
      });
    }
  }, [authenticated]);

  const shellEnabled = useMemo(() => {
    if (!system) return null;
    const gateway = (system.execution_gateway ?? {}) as {
      shell_exec?: { enabled?: boolean };
    };
    return gateway.shell_exec?.enabled ?? false;
  }, [system]);

  const pendingApproval = useMemo<InChatApproval | null>(
    () => deriveInChatApproval(activeMission, missionEvents, registeredActions),
    [activeMission, missionEvents, registeredActions],
  );

  const displayedApproval =
    pendingApproval && !approvalDismissed ? pendingApproval : null;

  useEffect(() => {
    setApprovalDismissed(false);
  }, [activeMission?.id]);

  useEffect(() => {
    if (!activeMissionId || activeMission?.status !== 'awaiting_review') return;
    void hydrateMissionEvents(activeMissionId);
  }, [activeMissionId, activeMission?.status, hydrateMissionEvents]);

  const approvalErrorText = (error: unknown): string => {
    if (error instanceof ApiError && error.code) {
      return `${error.code}: ${error.message}`;
    }
    return errorText(error);
  };

  const approvePendingTool = async () => {
    if (!activeMission || approvalBusyRef.current) return;
    const approvalId = displayedApproval?.approvalId ?? null;
    const memoryKind = displayedApproval
      ? memoryProposalKind(displayedApproval.actionId)
      : null;
    approvalBusyRef.current = true;
    setApprovingTool(true);
    try {
      const result = await api.approveToolMission(activeMission.id, approvalId);
      setApprovalDismissed(true);
      setMissions((current) =>
        current.map((item) => (item.id === result.mission.id ? result.mission : item)),
      );
      void hydrateMissionEvents(result.mission.id);
      if (memoryKind) {
        announceMemoryChanged();
        const notice = memoryApprovalNotice(memoryKind);
        setNotice(
          result.already_applied
            ? {
                title: 'قبلاً تأیید شده است',
                message: 'این تأیید پیشتر اجرا شده بود؛ حافظه دوباره تغییر نکرد.',
                tone: 'success',
              }
            : { ...notice, tone: 'success' },
        );
      } else {
        setNotice({
          title: result.already_applied ? 'قبلاً تأیید شده است' : 'دستور اجرا شد',
          message: result.already_applied
            ? 'این تأیید پیشتر اجرا شده بود؛ اقدام دوباره‌ای نشد.'
            : 'ماموریت پس از تأیید ادامه می‌یابد.',
          tone: 'success',
        });
      }
      void refreshConversationMessages();
    } catch (error) {
      void syncMission(activeMission.id);
      void hydrateMissionEvents(activeMission.id);
      setNotice({
        title: 'تأیید انجام نشد',
        message: approvalErrorText(error),
        tone: 'warning',
      });
    } finally {
      approvalBusyRef.current = false;
      setApprovingTool(false);
    }
  };

  const denyPendingTool = async () => {
    if (!activeMission || approvalBusyRef.current) return;
    const approvalId = displayedApproval?.approvalId ?? null;
    const memoryKind = displayedApproval
      ? memoryProposalKind(displayedApproval.actionId)
      : null;
    approvalBusyRef.current = true;
    setApprovingTool(true);
    try {
      const result = await api.denyToolMission(activeMission.id, approvalId);
      setApprovalDismissed(true);
      setMissions((current) =>
        current.map((item) => (item.id === result.mission.id ? result.mission : item)),
      );
      void hydrateMissionEvents(result.mission.id);
      if (memoryKind) {
        setNotice({
          title: result.already_denied ? 'قبلاً رد شده است' : 'پیشنهاد حافظه رد شد',
          message: result.already_denied
            ? 'این پیشنهاد پیشتر رد شده بود.'
            : 'هیچ تغییری در حافظه اعمال نشد.',
          tone: 'success',
        });
      } else {
        setNotice({
          title: result.already_denied ? 'قبلاً رد شده است' : 'درخواست رد شد',
          message: 'دستوری اجرا نشد و ماموریت متوقف گردید.',
          tone: 'success',
        });
      }
      void refreshMissions();
    } catch (error) {
      void syncMission(activeMission.id);
      void hydrateMissionEvents(activeMission.id);
      setNotice({
        title: 'رد کردن انجام نشد',
        message: approvalErrorText(error),
        tone: 'warning',
      });
    } finally {
      approvalBusyRef.current = false;
      setApprovingTool(false);
    }
  };

  useEffect(() => {
    const refreshOnReturn = () => {
      if (document.visibilityState !== 'visible' || !activeMissionId) return;
      void syncMission(activeMissionId);
      void hydrateMissionEvents(activeMissionId);
    };
    document.addEventListener('visibilitychange', refreshOnReturn);
    return () => document.removeEventListener('visibilitychange', refreshOnReturn);
  }, [activeMissionId, hydrateMissionEvents, syncMission]);

  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport || typeof viewport.addEventListener !== 'function') return;
    const measure = () => {
      keyboardStateRef.current = nextKeyboardState(keyboardStateRef.current, {
        width: viewport.width,
        height: viewport.height,
      });
      setKeyboardOpen(keyboardStateRef.current.open);
    };
    measure();
    viewport.addEventListener('resize', measure);
    window.addEventListener('orientationchange', measure);
    return () => {
      viewport.removeEventListener('resize', measure);
      window.removeEventListener('orientationchange', measure);
    };
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const value = await api.health();
      setHealth(value);
      setBackendError(value.status === 'ok' ? null : 'پایگاه دادهٔ محلی در وضعیت سالم نیست.');
    } catch (error) {
      setHealth(null);
      setBackendError(errorText(error));
    }
  }, []);

  const diagnostics = useMemo(
    () =>
      collectDiagnostics({
        section: section as DiagnosticSection,
        healthStatus: health?.status ?? 'unknown',
        authenticated,
        missionsCount: missions.length,
        unreadActiveCount,
        providerCount: providers.length,
        catalogCount: catalog.length,
        circuitState,
        shellEnabled,
        refreshHealth,
      }),
    [
      section,
      health?.status,
      authenticated,
      missions.length,
      unreadActiveCount,
      providers.length,
      catalog.length,
      circuitState,
      shellEnabled,
      refreshHealth,
    ]
  );

  const refreshMissions = useCallback(async () => {
    if (!authenticated) return;
    try {
      const response = await api.missions();
      setMissionTotal(response.total);
      setMissions((current) => {
        const next = response.missions;
        const unchanged =
          current.length === next.length &&
          current.every(
            (mission, index) =>
              mission.id === next[index].id &&
              mission.status === next[index].status &&
              mission.updated_at === next[index].updated_at &&
              mission.failure_reason === next[index].failure_reason
          );
        return unchanged ? current : next;
      });
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) {
        setNotice({
          title: 'ماموریت‌ها به‌روز نشدند',
          message: errorText(error),
          tone: 'warning',
        });
      }
    }
  }, [authenticated]);

  const loadCore = useCallback(async () => {
    if (!authenticated) return;
    const [
      systemResult,
      projectResult,
      modelResult,
      capabilityResult,
      assistantCapabilityResult,
      actionsResult,
      permissionsResult,
    ] = await Promise.allSettled([
      api.system(),
      api.project(),
      api.models(),
      api.capabilities(),
      api.assistantCapabilityModel(),
      api.actions(),
      api.permissions(),
    ]);
    if (systemResult.status === 'fulfilled') setSystem(systemResult.value);
    if (projectResult.status === 'fulfilled') setProject(projectResult.value);
    if (modelResult.status === 'fulfilled') {
      setProviders(modelResult.value.models);
      setCatalog(modelResult.value.catalog ?? []);
      setGatewayUsage(
        modelResult.value.usage ?? {
          totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
          routes: [],
        }
      );
      setGatewayState(modelResult.value.state);
      setAutoRoute(modelResult.value.autoroute ?? null);
      setFreeTier(modelResult.value.free_tier ?? null);
    }
    if (capabilityResult.status === 'fulfilled')
      setCapabilities(capabilityResult.value.capabilities);
    if (assistantCapabilityResult.status === 'fulfilled')
      setAssistantCapabilities(assistantCapabilityResult.value.capabilities);
    if (actionsResult.status === 'fulfilled')
      setRegisteredActions(actionsResult.value.actions);
    if (permissionsResult.status === 'fulfilled')
      setPermissionStatus(permissionsResult.value);
    const failed = [
      systemResult,
      projectResult,
      modelResult,
      capabilityResult,
    ].find((item) => item.status === 'rejected');
    if (failed?.status === 'rejected' && !(failed.reason instanceof ApiError && failed.reason.status === 401)) {
      setNotice({
        title: 'اطلاعات Runtime کامل نیست',
        message: errorText(failed.reason),
        tone: 'warning',
      });
    }
  }, [authenticated]);

  const inspectWithAssistant = useCallback(async () => {
    if (assistantInspecting) return;
    setAssistantInspecting(true);
    try {
      const result = await api.assistantInspect();
      setAssistantInspection(result);
      setNotice({
        title: result.verified ? 'بررسی دستگاه تأیید شد' : 'بررسی دستگاه ناقص بود',
        message: result.verified
          ? `${result.checked.length} کاوشگر فقطخواندنی پاسخ دادند و گزارش بر اساس شواهد Core تهیه شد.`
          : 'برخی کاوشگرها شواهد کافی ندادند؛ جزئیات در گزارش آمده است.',
        tone: result.verified ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی دستگاه انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setAssistantInspecting(false);
    }
  }, [assistantInspecting]);

  useEffect(() => {
    let mounted = true;
    const boot = async () => {
      const handoffToken = takeHandoffToken();
      let handoffResult: { authenticated: boolean; expires_at: string } | null = null;
      let handoffError: unknown = null;
      if (handoffToken) {
        try {
          handoffResult = await api.handoff(handoffToken);
        } catch (error) {
          handoffError = error;
        }
      }
      const [healthResult, authResult] = await Promise.allSettled([
        api.health(),
        handoffResult ? Promise.resolve(handoffResult) : api.authStatus(),
      ]);
      if (!mounted) return;
      if (healthResult.status === 'fulfilled') {
        setHealth(healthResult.value);
        setBackendError(
          healthResult.value.status === 'ok'
            ? null
            : 'پایگاه دادهٔ محلی در وضعیت سالم نیست.'
        );
      } else {
        setHealth(null);
        setBackendError(errorText(healthResult.reason));
      }
      if (authResult.status === 'fulfilled') {
        setAuthenticated(authResult.value.authenticated);
        setAuthExpires(authResult.value.expires_at);
      } else {
        setAuthenticated(false);
      }
      if (handoffResult) {
        setNotice({
          title: 'ورود خودکار انجام شد',
          message: 'داشبورد بدون کد و بدون ورود دستی باز شد.',
          tone: 'success',
        });
      } else if (handoffError) {
        setNotice({
          title: 'ورود خودکار انجام نشد',
          message: errorText(handoffError),
          tone: 'warning',
        });
      }
      setBooting(false);
    };
    void boot();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refreshHealth();
    }, 30_000);
    let recoveringSession = false;
    const sessionExpired = () => {
      // The session may have aged out while this device's credential is
      // still valid: /auth/status silently re-mints it, so the owner is
      // never thrown to the pairing screen on their own machine. Only a
      // device without that credential lands there — never fake a login.
      if (recoveringSession) return;
      recoveringSession = true;
      void (async () => {
        try {
          const status = await api.authStatus();
          if (status.authenticated) {
            setAuthenticated(true);
            setAuthExpires(status.expires_at);
            setNotice({
              title: 'ورود خودکار انجام شد',
              message: 'نشست این دستگاه بدون کد دوباره فعال شد؛ گفتگوی باز حفظ شد.',
              tone: 'success',
            });
            return;
          }
        } catch {
          // Fall through to the pairing screen below.
        }
        setAuthenticated(false);
        setAuthExpires(null);
        setConversationId(null);
        setMessages([]);
        setNotice({
          title: 'نشست پایان یافت',
          message: 'برای ادامه دوباره با کد یک‌بارمصرف وارد شوید.',
          tone: 'warning',
        });
      })().finally(() => {
        recoveringSession = false;
      });
    };
    window.addEventListener('xgpt:session-expired', sessionExpired);
    const navigate = (event: Event) => {
      const target = (event as CustomEvent<View>).detail;
      if (
        [
          'overview',
          'assistant',
          'missions',
          'capabilities',
          'brain',
          'engineering',
          'terminal',
          'environment',
          'studio',
          'tools',
          'system',
          'project',
          'gateway',
          'settings',
        ].includes(target)
      ) {
        setSection(target);
      }
    };
    window.addEventListener('xgpt:navigate', navigate);
    return () => {
      mounted = false;
      window.clearInterval(timer);
      window.removeEventListener('xgpt:session-expired', sessionExpired);
      window.removeEventListener('xgpt:navigate', navigate);
    };
  }, [refreshHealth]);

  useEffect(() => {
    if (!authenticated) return;
    void loadCore();
    void refreshMissions();
    void api.gitSync().then((r) => setGitSyncStatus(r.git_sync)).catch(() => undefined);
    const coreTimer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void loadCore();
      void api.gitSync().then((r) => setGitSyncStatus(r.git_sync)).catch(() => undefined);
    }, 60_000);
    const missionTimer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refreshMissions();
    }, 8_000);
    return () => {
      window.clearInterval(coreTimer);
      window.clearInterval(missionTimer);
    };
  }, [authenticated, loadCore, refreshMissions]);

  useEffect(() => {
    if (!authenticated) {
      setConversationId(null);
      return;
    }
    let current = true;
    void api
      .currentConversation()
      .then(({ conversation, messages: history }) => {
        if (!current) return;
        setConversationId(conversation.id);
        setMessages(history);
        setActiveMissionId(null);
      })
      .catch((error: unknown) => {
        if (current && !(error instanceof ApiError && error.status === 401)) {
          setNotice({
            title: 'گفتگو بارگذاری نشد',
            message: errorText(error),
            tone: 'warning',
          });
        }
      });
    return () => {
      current = false;
    };
  }, [authenticated]);

  useEffect(() => {
    if (activeMissionId && !missions.some((mission) => mission.id === activeMissionId)) {
      setActiveMissionId(null);
    }
  }, [missions, activeMissionId]);

  useEffect(() => {
    if (!authenticated || !conversationId) {
      setMessages([]);
      setMissionEvents([]);
      setLiveText('');
      setLiveReasoning('');
      return;
    }
    let current = true;
    setLoadingMessages(true);
    setMissionEvents([]);
    setLiveText('');
    setLiveReasoning('');
    void api
      .conversationMessages(conversationId)
      .then((response) => {
        if (current) setMessages(response.messages);
      })
      .catch((error: unknown) => {
        if (current && !(error instanceof ApiError && error.status === 401)) {
          setNotice({
            title: 'گفتگو بارگذاری نشد',
            message: errorText(error),
            tone: 'warning',
          });
        }
      })
      .finally(() => {
        if (current) setLoadingMessages(false);
      });
    return () => {
      current = false;
    };
  }, [authenticated, conversationId]);

  const missionStreamId = activeMission?.id;
  const missionStreamStatus = activeMission?.status;

  useEffect(() => {
    if (
      !authenticated ||
      !missionStreamId ||
      !missionStreamStatus ||
      TERMINAL_MISSION_STATES.has(missionStreamStatus)
    )
      return;
    const missionId = missionStreamId;
    if (streamMissionRef.current !== missionId) {
      streamMissionRef.current = missionId;
      streamErrorsRef.current = 0;
    }
    if (eventCursorMissionRef.current !== missionId) {
      eventCursorMissionRef.current = missionId;
      eventCursorRef.current = 0;
    }
    const source = createMissionEventSource(missionId, eventCursorRef.current);
    const flushLive = () => {
      if (liveTimerRef.current !== null) {
        window.clearTimeout(liveTimerRef.current);
        liveTimerRef.current = null;
      }
      const chunk = liveBufferRef.current;
      if (!chunk) return;
      liveBufferRef.current = '';
      setLiveText((current) => current + chunk);
    };
    const queueLive = (text: string) => {
      liveBufferRef.current += text;
      if (liveTimerRef.current !== null) return;
      liveTimerRef.current = window.setTimeout(() => {
        liveTimerRef.current = null;
        flushLive();
      }, 80);
    };
    const refreshMission = () => {
      void api
        .mission(missionId)
        .then(({ mission }) => {
          setMissions((current) =>
            current.some((item) => item.id === missionId)
              ? current.map((item) => (item.id === missionId ? mission : item))
              : [mission, ...current]
          );
        })
        .catch(() => undefined);
    };
    const eventNames = [
      'request_received',
      'intent_classified',
      'intent_recognized',
      'memory_retrieved',
      'assistant_delta',
      'assistant_reasoning',
      'autopilot_started',
      'autopilot_awaiting_approval',
      'mission_awaiting_approval',
      'mission_denied',
      'mission_needs_tool_execution',
      'mission_finalized_from_tool_evidence',
      'tool_call',
      'tool_result',
      'tool_execution_failed',
      'approval_applied',
      'model_selected',
      'route_skipped',
      'fallback_selected',
      'provider_request_started',
      'provider_succeeded',
      'provider_failed',
      'provider_retry',
      'provider_auth_failed',
      'provider_unavailable',
      'model_probe_started',
      'model_probe_failed',
      'model_probe_completed',
      'verification_started',
      'verification_passed',
      'verification_failed',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
    ];
    const refreshNames = new Set([
      'intent_recognized',
      'autopilot_started',
      'model_selected',
      'provider_failed',
      'provider_auth_failed',
      'provider_unavailable',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
      'mission_denied',
      'mission_awaiting_approval',
      'autopilot_awaiting_approval',
      'mission_needs_tool_execution',
      'mission_finalized_from_tool_evidence',
      'tool_result',
      'tool_execution_failed',
    ]);
    const approvalNames = new Set([
      'mission_awaiting_approval',
      'autopilot_awaiting_approval',
    ]);
    const terminalNames = new Set([
      'provider_unavailable',
      'mission_plan_ready',
      'mission_completed',
      'mission_failed',
      'mission_cancelled',
      'mission_denied',
      'mission_needs_tool_execution',
      'mission_finalized_from_tool_evidence',
    ]);
    const listeners = eventNames.map((eventName) => {
      const listener = (event: Event) => {
        let payload: MissionEvent;
        try {
          payload = JSON.parse(
            (event as MessageEvent<string>).data
          ) as MissionEvent;
        } catch {
          return;
        }
        eventCursorRef.current = Math.max(
          eventCursorRef.current,
          Number(payload.id) || 0,
        );
        if (eventName !== 'assistant_delta') {
          setMissionEvents((current) => {
            const next = current.filter((entry) => entry.id !== payload.id);
            return [...next, payload].slice(-40);
          });
        }
        if (eventName === 'assistant_delta' && typeof payload.data?.text === 'string') {
          queueLive(String(payload.data.text));
        }
        if (
          eventName === 'assistant_reasoning' &&
          typeof payload.data?.text === 'string'
        ) {
          const delta = String(payload.data.text);
          setLiveReasoning((current) => (current + delta).slice(-6000));
        }
        if (approvalNames.has(eventName)) {
          void hydrateMissionEvents(missionId);
        }
        if (refreshNames.has(eventName)) refreshMission();
        if (terminalNames.has(eventName)) {
          source.close();
          flushLive();
          // Refetch first, then drop the live copy in the same batch so the
          // final answer is never wiped before it lands (no blank flash).
          void refreshConversationMessages().then(() => setLiveText(''));
        }
      };
      source.addEventListener(eventName, listener as EventListener);
      return { eventName, listener };
    });
    source.onerror = () => {
      source.close();
      if (streamErrorsRef.current >= 5) {
        setNotice({
          title: 'جریان رویداد قطع شد',
          message: 'ارتباط با Core قطع شد؛ دوباره تلاش کنید.',
          tone: 'warning',
        });
        return;
      }
      streamErrorsRef.current += 1;
      // Exponential backoff instead of hammering a dying connection.
      const delay = Math.min(8000, 400 * 2 ** streamErrorsRef.current);
      if (streamRetryTimerRef.current !== null) {
        window.clearTimeout(streamRetryTimerRef.current);
      }
      streamRetryTimerRef.current = window.setTimeout(() => {
        streamRetryTimerRef.current = null;
        setStreamRetry((key) => key + 1);
      }, delay);
    };
    return () => {
      flushLive();
      source.close();
      if (streamRetryTimerRef.current !== null) {
        window.clearTimeout(streamRetryTimerRef.current);
        streamRetryTimerRef.current = null;
      }
      for (const { eventName, listener } of listeners) {
        source.removeEventListener(
          eventName,
          listener as EventListener
        );
      }
    };
  }, [
    authenticated,
    missionStreamId,
    missionStreamStatus,
    hydrateMissionEvents,
    refreshConversationMessages,
    streamRetry,
  ]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    };
  }, []);

  const pair = async (code: string) => {
    if (!code || pairingBusy) return;
    setPairingBusy(true);
    try {
      const result = await api.pair(code);
      setAuthenticated(true);
      setAuthExpires(result.expires_at);
      setNotice({
        title: 'نشست امن ایجاد شد',
        message: 'کد یک‌بارمصرف استفاده و از فایل محلی حذف شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ورود انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setPairingBusy(false);
    }
  };

  const send = async () => {
    const intent = input.trim();
    if (!intent || submitting) return;
    if (displayedApproval) {
      const reply = approvalReply(intent);
      if (reply === 'approve') {
        setInput('');
        await approvePendingTool();
        return;
      }
      if (reply === 'deny') {
        setInput('');
        await denyPendingTool();
        return;
      }
    }
    setSubmitting(true);
    try {
      const response = await api.createMission(intent, useMemory, mode, conversationId);
      setConversationId(response.mission.conversation_id);
      setMissions((current) => [
        response.mission,
        ...current.filter((item) => item.id !== response.mission.id),
      ]);
      setActiveMissionId(response.mission.id);
      setInput('');
      setNotice({
        title: mode === 'plan' ? 'درخواست طرح ثبت شد' : 'درخواست ثبت شد',
        message: 'وضعیت بر اساس رویدادهای واقعی Core به‌روزرسانی می‌شود.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'درخواست ثبت نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const retryMission = async (mission: Mission) => {
    if (submitting) return;
    setSubmitting(true);
    try {
      const response = await api.createMission(
        mission.intent,
        useMemory,
        mission.mode,
        mission.conversation_id || conversationId
      );
      setConversationId(response.mission.conversation_id);
      setMissions((current) => [
        response.mission,
        ...current.filter((item) => item.id !== response.mission.id),
      ]);
      setActiveMissionId(response.mission.id);
      setNotice({
        title: 'درخواست دوباره ثبت شد',
        message: 'همان متن با یک مسیر تازه به Core فرستاده شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ارسال دوباره نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const selectMission = (mission: Mission, destination?: View) => {
    setActiveMissionId(mission.id);
    setConversationId(mission.conversation_id || conversationId);
    setMissionEvents([]);
    setLiveText('');
    setLiveReasoning('');
    if (mission.conversation_id && mission.conversation_id !== conversationId) {
      void api
        .activateConversation(mission.conversation_id)
        .catch(() => undefined);
    }
    void hydrateMissionEvents(mission.id);
    void refreshConversationMessages(mission.conversation_id || conversationId);
    if (destination) setSection(destination);
  };

  const cancelMission = async (mission: Mission) => {
    try {
      await api.cancelMission(mission.id);
      await refreshMissions();
      setNotice({
        title: 'ماموریت لغو شد',
        message: 'وضعیت لغو از Core دریافت شد.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'لغو انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    }
  };

  const deleteMission = async (mission: Mission) => {
    try {
      await api.deleteMission(mission.id);
      setMissions((current) =>
        current.filter((item) => item.id !== mission.id)
      );
      if (activeMissionId === mission.id) {
        setActiveMissionId(null);
        setMissionEvents([]);
      }
      if (conversationId === mission.conversation_id) {
        void refreshConversationMessages();
      }
      setNotice({
        title: 'تاریخچه حذف شد',
        message: 'پیام‌ها و رویدادهای مرتبط از SQLite پاک شدند.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'حذف انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    }
  };

  const confirmDeleteMission = async () => {
    const mission = deleteTarget;
    setDeleteTarget(null);
    if (mission) await deleteMission(mission);
  };

  const approveMission = async (mission: Mission) => {
    setApprovingMission(true);
    try {
      await api.approveToolMission(mission.id);
      setApprovalDismissed(true);
      setNotice({
        title: 'تأیید ثبت شد',
        message: 'عملیات با تأیید تک‌مصرف اجرا شد؛ وضعیت از Core دوباره خوانده می‌شود.',
        tone: 'success',
      });
      await refreshMissions();
      if (conversationId === mission.conversation_id) {
        void refreshConversationMessages();
      }
    } catch (error) {
      setNotice({
        title: 'تأیید انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setApprovingMission(false);
    }
  };

  const checkCapability = async (id: string) => {
    setCheckingId(id);
    try {
      const result = await api.checkCapability(id);
      setCapabilities((current) =>
        current.map((item) =>
          item.id === id ? result.capability : item
        )
      );
      setCapabilityDetails((current) => ({
        ...current,
        [id]: result.test_detail,
      }));
      const state = capabilityState(result.capability.state);
      setNotice({
        title: `بررسی: ${state.label}`,
        message:
          friendlyCapabilityReason(result.capability) ?? 'نتیجهٔ بررسی زنده ثبت شد.',
        tone:
          result.capability.state === 'AVAILABLE' ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setCheckingId(null);
    }
  };

  const checkAllCapabilities = async () => {
    setCheckingAll(true);
    try {
      const response = await api.checkAllCapabilities();
      setCapabilities(response.capabilities);
      const nextDetails: Record<string, Record<string, unknown> | null> = {};
      for (const entry of response.checked) {
        nextDetails[entry.capability.id] = entry.detail;
      }
      setCapabilityDetails((current) => ({ ...current, ...nextDetails }));
      const availableCount = response.checked.filter(
        (item) => item.capability.state === 'AVAILABLE'
      ).length;
      setNotice({
        title: 'بررسی یکجای دستگاه انجام شد',
        message: `${availableCount} قابلیت از ${response.checked.length} کاوشگر دستگاه در دسترس است.`,
        tone: availableCount > 0 ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی یکجا انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setCheckingAll(false);
    }
  };

  const remediateCapability = async (id: string) => {
    setRemediatingId(id);
    try {
      const result = await api.remediateCapability(id);
      setCapabilities((current) =>
        current.map((item) => (item.id === id ? result.capability : item))
      );
      if (result.test_detail) {
        setCapabilityDetails((current) => ({ ...current, [id]: result.test_detail }));
      }
      const state = capabilityState(result.capability.state);
      setNotice({
        title: `رفع خودکار: ${state.label}`,
        message:
          result.capability.state === 'AVAILABLE'
            ? 'قابلیت با موفقیت فعال و ثبت شد.'
            : (friendlyCapabilityReason(result.capability) ??
              'نتیجهٔ تلاش خودکار ثبت شد.'),
        tone: result.capability.state === 'AVAILABLE' ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'رفع خودکار انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setRemediatingId(null);
    }
  };

  useEffect(() => {
    if (section !== 'capabilities' || autoCapabilityChecked.current) return;
    autoCapabilityChecked.current = true;
    // The backend already runs a bounded auto-check at startup; this covers
    // the first visit after an upgrade or a runtime restart.
    if (capabilities.some((item) => !item.last_checked_at)) {
      void checkAllCapabilities();
    }
  }, [section, capabilities]);

  useEffect(() => {
    if (section !== 'capabilities') return;
    // The backend self-heals blocked capabilities (startup check + periodic
    // watcher + remediation). Refresh the persisted evidence so an open tab
    // reflects recovery without a manual reload.
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void api
        .capabilities()
        .then((response) => setCapabilities(response.capabilities))
        .catch(() => undefined);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [section]);

  const mutatePermission = async (
    kind: 'grant' | 'deny' | 'revoke' | 'complete',
    grantId?: string,
    acknowledge = true,
  ) => {
    const busyKey = kind === 'complete' ? 'onboarding' : (grantId ?? kind);
    setPermissionBusy(busyKey);
    try {
      let next: PermissionCenterStatus;
      if (kind === 'grant') next = (await api.grantPermission(grantId!, acknowledge)).permissions;
      else if (kind === 'deny') next = (await api.denyPermission(grantId!)).permissions;
      else if (kind === 'revoke') next = (await api.revokePermission(grantId!)).permissions;
      else next = await api.completePermissionOnboarding();
      setPermissionStatus(next);
      const label =
        kind === 'grant'
          ? 'اجازه ثبت شد'
          : kind === 'complete'
            ? 'راه‌اندازی بسته شد'
            : 'مجوز لغو شد';
      setNotice({
        title: label,
        message:
          kind === 'grant'
            ? 'XGPT این پاسخ را یک بار ذخیره کرد و دیگر همین مجوز را نمی‌پرسد. تأیید عملیات حساس همچنان سر جای خود است.'
            : kind === 'complete'
              ? 'در ورودهای بعدی فقط وضعیت بررسی می‌شود، نه درخواست دوباره.'
              : 'عملیات مربوط به این گروه اکنون در Core با دلیل صریح متوقف می‌شود.',
        tone: kind === 'revoke' || kind === 'deny' ? 'warning' : 'success',
      });
    } catch (error) {
      setNotice({
        title: 'ثبت مجوز انجام نشد',
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setPermissionBusy(null);
    }
  };

  const finishRegisteredAction = async (
    action: RegisteredAction,
    result: Record<string, unknown> | undefined,
  ) => {
    setNotice({
      title: `عملیات ${action.id} اجرا شد`,
      message: JSON.stringify(result ?? {}),
      tone: 'success',
    });
    if (action.id === 'shizuku.doze.whitelist') {
      try {
        const refreshed = await api.checkCapability('shizuku.doze.whitelist');
        setCapabilities((current) =>
          current.map((item) =>
            item.id === refreshed.capability.id ? refreshed.capability : item
          )
        );
        if (refreshed.test_detail) {
          setCapabilityDetails((current) => ({
            ...current,
            [refreshed.capability.id]: refreshed.test_detail,
          }));
        }
      } catch {
        // The allowlist action succeeded; the next capability check will persist it.
      }
    }
  };

  const executeRegisteredAction = async (
    action: RegisteredAction,
    params: Record<string, unknown>,
  ) => {
    setExecutingAction(action.id);
    try {
      const initial = await api.executeAction(action.id, params);
      if (initial.status === 'approval_required' && initial.approval_id) {
        setApprovalPrompt({ action, params, approvalId: initial.approval_id });
        return;
      }
      await finishRegisteredAction(
        action,
        initial.result as Record<string, unknown> | undefined,
      );
    } catch (error) {
      setNotice({
        title: `اجرای ${action.id} ناموفق بود`,
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setExecutingAction(null);
    }
  };

  const declineRegisteredApproval = async () => {
    const current = approvalPrompt;
    if (!current) return;
    setApprovalPrompt(null);
    try {
      await api.denyAction(current.approvalId, current.action.id);
      setNotice({
        title: 'تأیید رد شد',
        message: 'عملیات بدون اجرا متوقف گردید.',
        tone: 'success',
      });
    } catch (error) {
      setNotice({
        title: 'رد کردن تأیید ناموفق بود',
        message: errorText(error),
        tone: 'warning',
      });
    }
  };

  const confirmRegisteredApproval = async () => {
    const current = approvalPrompt;
    if (!current) return;
    setApprovalPrompt(null);
    setExecutingAction(current.action.id);
    try {
      await api.approveAction(current.approvalId, current.action.id, current.params);
      const final = await api.executeAction(
        current.action.id,
        current.params,
        current.approvalId,
      );
      await finishRegisteredAction(
        current.action,
        final.result as Record<string, unknown> | undefined,
      );
    } catch (error) {
      setNotice({
        title: `اجرای ${current.action.id} ناموفق بود`,
        message: errorText(error),
        tone: 'danger',
      });
    } finally {
      setExecutingAction(null);
    }
  };

  const runRegisteredAction = async (action: RegisteredAction) => {
    let params: Record<string, unknown> = {};
    if (action.id === 'termux.toast') {
      params = { message: 'XGPT OS آماده است', short: true };
    } else if (action.id === 'termux.vibrate') {
      params = { duration_ms: 200, force: false };
    } else if (action.id === 'termux.tts.speak') {
      params = { text: 'سلام، دستیار ایکس جی پی تی فعال است', language: 'fa', rate: 1.0 };
    } else if (action.id === 'termux.notification') {
      params = {
        title: 'XGPT OS',
        content: 'اعلان آزمایشی از درگاه اجرای تایپ‌شدهٔ Core',
        notification_id: 'xgpt-test',
        priority: 'default',
      };
    } else if (action.id === 'termux.torch') {
      setActionPrompt({ action, kind: 'torch' });
      return;
    } else if (action.id === 'termux.wake_lock') {
      setActionPrompt({ action, kind: 'wake_lock' });
      return;
    } else if (action.id === 'termux.clipboard.set') {
      setActionPrompt({ action, kind: 'clipboard', text: clipboardText });
      return;
    }
    const hasProperties = Object.keys(action.parameters?.properties ?? {}).length > 0;
    if (hasProperties && Object.keys(params).length === 0) {
      // Core declares a real parameter schema for this action. Never fire an
      // empty payload that can only fail validation: ask for the input first.
      setActionPrompt({
        action,
        kind: 'params',
        text: JSON.stringify(
          toolSchemaDefaults({ id: action.id, parameters: action.parameters ?? {} }),
          null,
          2,
        ),
      });
      return;
    }
    await executeRegisteredAction(action, params);
  };

  const submitActionPrompt = async (enabled?: boolean) => {
    const current = actionPrompt;
    if (!current) return;
    setActionPrompt(null);
    if (current.kind === 'params') {
      const parsed = parseToolParams(current.text);
      if (!parsed.ok) {
        setNotice({
          title: 'ورودی معتبر نیست',
          message: parsed.error,
          tone: 'danger',
        });
        return;
      }
      await executeRegisteredAction(current.action, parsed.params);
      return;
    }
    if (current.kind === 'clipboard') {
      const text = current.text.trim();
      if (!text) {
        setNotice({
          title: 'متنی وارد نشد',
          message: 'برای کپی، یک متن غیرخالی لازم است.',
          tone: 'warning',
        });
        return;
      }
      await executeRegisteredAction(current.action, { text });
      return;
    }
    await executeRegisteredAction(current.action, { enabled: Boolean(enabled) });
  };

  const verifyProvider = async (provider: Provider) => {
    setVerifyingId(provider.id);
    try {
      const result = await api.verifyModel(provider.id);
      setProviders((current) =>
        current.map((item) =>
          item.id === provider.id ? result : item
        )
      );
      setNotice({
        title: result.catalog_verified
          ? 'کاتالوگ مدل بررسی شد'
          : 'مدل راستی‌آزمایی نشد',
        message: result.catalog_verified
          ? 'فقط وجود مدل در کاتالوگ تأیید شد؛ پاسخ واقعی هنوز آزمایش نشده است.'
          : result.failure_reason ?? 'شاهد کافی برای تأیید نداریم.',
        tone: result.catalog_verified ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'بررسی ارائه‌دهنده انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setVerifyingId(null);
    }
  };

  const reloadGatewayView = useCallback(async () => {
    const snapshot = await api.models();
    setProviders(snapshot.models ?? []);
    setCatalog(snapshot.catalog ?? []);
    setGatewayUsage(
      snapshot.usage ?? {
        totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
        routes: [],
      },
    );
    setGatewayState(snapshot.state);
    setAutoRoute(snapshot.autoroute ?? null);
    setFreeTier(snapshot.free_tier ?? null);
  }, []);

  const refreshGatewayCatalog = async () => {
    setRefreshingGateway(true);
    try {
      const snapshot = await api.refreshCatalog();
      setProviders(snapshot.providers ?? []);
      setCatalog(snapshot.catalog ?? []);
      setGatewayUsage(
        snapshot.usage ?? {
          totals: { requests: 0, successes: 0, failures: 0, total_tokens: 0 },
          routes: [],
        }
      );
      setGatewayState(snapshot.state);
      setAutoRoute(snapshot.autoroute ?? null);
      setFreeTier(snapshot.free_tier ?? null);
      const failures = Object.entries(snapshot.refreshed ?? {}).filter(
        ([, value]) =>
          typeof value === 'object' &&
          value !== null &&
          Boolean((value as Record<string, unknown>).error)
      );
      setNotice({
        title: failures.length ? 'کاتالوگ با هشدار به‌روز شد' : 'کاتالوگ به‌روز شد',
        message: failures.length
          ? 'برخی ارائه‌دهنده‌ها پاسخ معتبر ندادند؛ مسیرهای سالم حفظ شدند.'
          : 'فهرست مدل‌ها و مدل‌های رایگان از منبع زنده بازخوانی شد.',
        tone: failures.length ? 'warning' : 'success',
      });
    } catch (error) {
      setNotice({
        title: 'به‌روزرسانی کاتالوگ انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setRefreshingGateway(false);
    }
  };

  const verifyGatewayRoute = async (routeKey: string) => {
    setVerifyingRoute(routeKey);
    try {
      const result = await api.verifyRoute(routeKey, true, false);
      setCatalog((current) =>
        current.map((route) => (route.route_key === routeKey ? result : route))
      );
      const passed = Boolean(result.verified?.inference);
      setNotice({
        title: passed ? 'استنتاج واقعی تأیید شد' : 'استنتاج تأیید نشد',
        message: passed
          ? 'مدل یک پاسخ واقعی برگرداند و اکنون در مسیریابی این نشست شاهد دارد.'
          : result.failure_reason ?? 'شاهد کافی برای تأیید پاسخ مدل وجود ندارد.',
        tone: passed ? 'success' : 'warning',
      });
    } catch (error) {
      setNotice({
        title: 'راستی‌آزمایی مسیر انجام نشد',
        message: errorText(error),
        tone: 'warning',
      });
    } finally {
      setVerifyingRoute(null);
    }
  };

  const logout = async () => {
    try {
      await api.logout();
    } catch {
      // Clear the local view even if the backend is unreachable; the server still expires the session.
    }
    setAuthenticated(false);
    setAuthExpires(null);
    setSystem(null);
    setProject(null);
    setProviders([]);
    setCapabilities([]);
    setAssistantCapabilities([]);
    setAssistantInspection(null);
    setMissions([]);
    setConversationId(null);
    setMessages([]);
    setActiveMissionId(null);
    setNotice(null);
  };

  const startVoice = () => {
    const host = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    if (!(host.SpeechRecognition ?? host.webkitSpeechRecognition)) {
      setNotice({
        title: 'ورودی گفتار پشتیبانی نمی‌شود',
        message: 'در این مرورگر API تشخیص گفتار موجود نیست؛ متن را دستی وارد کنید.',
        tone: 'warning',
      });
      return;
    }
    setVoicePrompt({ kind: 'input' });
  };

  const beginVoice = () => {
    const host = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    const Constructor = host.SpeechRecognition ?? host.webkitSpeechRecognition;
    if (!Constructor) {
      setNotice({
        title: 'ورودی گفتار پشتیبانی نمی‌شود',
        message: 'در این مرورگر API تشخیص گفتار موجود نیست؛ متن را دستی وارد کنید.',
        tone: 'warning',
      });
      return;
    }
    const recognition = new Constructor();
    recognition.lang = 'fa-IR';
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      const transcript = Array.from(event.results)
        .map((result) => result[0]?.transcript ?? '')
        .join(' ')
        .trim();
      if (transcript)
        setInput((current) => [current.trim(), transcript].filter(Boolean).join(' '));
    };
    recognition.onerror = () => {
      setListening(false);
      setNotice({
        title: 'گفتار دریافت نشد',
        message: 'مجوز میکروفن یا دسترس‌پذیری سرویس گفتار را بررسی کنید.',
        tone: 'warning',
      });
    };
    recognition.onend = () => {
      setListening(false);
      recognitionRef.current = null;
    };
    recognitionRef.current = recognition;
    try {
      recognition.start();
      setListening(true);
    } catch {
      setListening(false);
      setNotice({
        title: 'میکروفن آغاز نشد',
        message: 'مرورگر اجازه یا قابلیت لازم را فراهم نکرد.',
        tone: 'warning',
      });
    }
  };

  const stopVoice = () => {
    recognitionRef.current?.stop();
    setListening(false);
  };

  const speak = (text: string, language: string) => {
    if (!('speechSynthesis' in window) || !text.trim()) {
      setNotice({
        title: 'خواندن صوتی در دسترس نیست',
        message: 'مرورگر یا دستگاه قابلیت گفتار ندارد.',
        tone: 'warning',
      });
      return;
    }
    if (!voiceOutputAccepted) {
      setVoicePrompt({ kind: 'output', text, language });
      return;
    }
    speakNow(text, language);
  };

  const speakNow = (text: string, language: string) => {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = language === 'fa' ? 'fa-IR' : 'en-US';
    utterance.onerror = () =>
      setNotice({
        title: 'خواندن صوتی ناموفق بود',
        message: 'صدای مناسب در دستگاه در دسترس نیست.',
        tone: 'warning',
      });
    window.speechSynthesis.speak(utterance);
  };

  useEffect(() => {
    const handler = (event: globalThis.KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPaletteOpen((current) => !current);
      } else if (event.key === 'Escape') {
        setPaletteOpen(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  // First-run professional prompts.
  useEffect(() => {
    if (!authenticated || !permissionStatus) return;
    // If no provider key configured, guide to Models tab once.
    const hasConfigured = providers.some((p) => p.configured);
    if (!hasConfigured && !promptedNoKeyRef.current && permissionStatus.onboarding_completed) {
      promptedNoKeyRef.current = true;
      setNotice({ title: 'کلید API تنظیم نشده', message: 'برای فعال شدن پاسخ هوشمند، یک کلید API وارد کنید. شما را به تب «مدل و اتصال» می‌بریم.', tone: 'warning' });
      setSection('gateway');
    }
  }, [authenticated, permissionStatus, providers]);

  useEffect(() => {
    if (!authenticated) return;
    if (gitSyncStatus && !gitSyncStatus.configured && !promptedGitSyncRef.current && permissionStatus?.onboarding_completed) {
      promptedGitSyncRef.current = true;
      setNotice({ title: 'همگام‌سازی خودکار Git تنظیم نیست', message: 'برای اینکه با تغییر مخزن، XGPT ترموکس هم خودکار آپدیت شود، توکن GitHub را در تنظیمات ثبت کنید.', tone: 'warning' });
    }
  }, [authenticated, gitSyncStatus, permissionStatus]);

  if (booting) {
    return (
      <div className="boot-screen">
        <BrandMark />
        <span className="spinner" />
        <p>در حال بررسی اتصال محلی…</p>
        <ConnectionStatus
          health={health}
          authenticated={authenticated}
          backendError={backendError}
        />
      </div>
    );
  }

  if (!authenticated) {
    return (
      <PairingScreen
        health={health}
        backendError={backendError}
        onPair={pair}
        busy={pairingBusy}
        notice={notice}
      />
    );
  }

  const activeMissionCount = missions.filter((mission) =>
    ['queued', 'classifying', 'running', 'verifying', 'awaiting_review'].includes(mission.status),
  ).length;

  const paletteEntries: PaletteEntry[] = [
    ...NAV_ITEMS.map((item) => ({
      id: `view-${item.id}`,
      label: item.label,
      hint: 'رفتن به این بخش',
      group: 'ناوبری',
      icon: item.icon,
      run: () => setSection(item.id),
    })),
    {
      id: 'new-chat',
      label: 'گفتگوی تازه',
      hint: 'شروع یک ماموریت خالی',
      group: 'اقدام‌ها',
      icon: 'plus',
      run: startNewMission,
    },
    {
      id: 'conversation-history',
      label: 'تاریخچهٔ گفتگوها',
      hint: 'جستجو، ادامه، آرشیو و بازیابی',
      group: 'اقدام‌ها',
      icon: 'messages',
      run: () => setConversationManagerOpen(true),
    },
    {
      id: 'refresh-all',
      label: 'تازه‌سازی همهٔ داده‌ها',
      hint: 'سلامت، هسته و ماموریت‌ها',
      group: 'اقدام‌ها',
      icon: 'refresh',
      run: () => {
        void refreshHealth();
        void loadCore();
        void refreshMissions();
      },
    },
  ];


  const providerNotice = providerAvailabilityNotice(providers);

  const gatewayConfig = system?.execution_gateway as Record<string, unknown> | undefined;
  const shellConfig = gatewayConfig?.shell_exec as Record<string, unknown> | undefined;
  const shellExecEnabled = typeof shellConfig?.enabled === 'boolean'
    ? shellConfig.enabled
    : null;
  const terminalConfig = gatewayConfig?.terminal as Record<string, unknown> | undefined;
  const terminalEnabled = typeof terminalConfig?.enabled === 'boolean'
    ? terminalConfig.enabled
    : null;

  const sectionView =
    section === 'overview' ? (
      <WorkspacePanel onNavigate={(view) => setSection(view)} />
    ) : section === 'assistant' ? (
      <AssistantView
        activeMission={activeMission}
        messages={messages}
        liveText={liveText}
        liveReasoning={liveReasoning}
        events={missionEvents}
        loadingMessages={loadingMessages}
        input={input}
        setInput={setInput}
        mode={mode}
        setMode={setMode}
        useMemory={useMemory}
        setUseMemory={setUseMemory}
        submitting={submitting}
        listening={listening}
        onSend={() => void send()}
        onVoice={startVoice}
        onStopVoice={stopVoice}
        onCancel={(mission) => void cancelMission(mission)}
        onRetry={(mission) => void retryMission(mission)}
        onSpeak={speak}
        onSuggestion={setInput}
        newChatKey={newChatKey}
        onNewMission={startNewMission}
        modelState={gatewayState}
        approval={displayedApproval}
        approvalBusy={approvingTool}
        onApproveApproval={() => void approvePendingTool()}
        onDenyApproval={() => void denyPendingTool()}
        providerNotice={providerNotice}
        onRecheckProviders={() => void refreshGatewayCatalog()}
        recheckingProviders={refreshingGateway}
        telemetry={
          missionTelemetry && missionTelemetry.mission_id === activeMissionId
            ? missionTelemetry
            : null
        }
        runtimeHealth={telemetryRuntimeHealth}
      />
    ) : section === 'missions' ? (
      <MissionsView
        missions={missions}
        total={missionTotal}
        selected={activeMission}
        events={missionEvents}
        onSelect={(mission) => selectMission(mission, 'missions')}
        onCancel={(mission) => void cancelMission(mission)}
        onDelete={(mission) => setDeleteTarget(mission)}
        onApprove={(mission) => void approveMission(mission)}
        onResume={(mission) => void retryMission(mission)}
        onRetry={(mission) => void retryMission(mission)}
        onOpenGateway={() => setSection('gateway')}
        approving={approvingMission}
        retrying={submitting}
        telemetry={
          missionTelemetry && missionTelemetry.mission_id === activeMission?.id
            ? missionTelemetry
            : null
        }
        runtimeHealth={telemetryRuntimeHealth}
      />
    ) : section === 'gateway' ? (
      <GatewayView
        providers={providers}
        catalog={catalog}
        usage={gatewayUsage}
        gatewayState={gatewayState}
        autoRoute={autoRoute}
        freeTier={freeTier}
        refreshing={refreshingGateway}
        verifyingRoute={verifyingRoute}
        diagnostics={diagnostics}
        onRefresh={() => void refreshGatewayCatalog()}
        onVerify={(routeKey) => void verifyGatewayRoute(routeKey)}
        onProvidersUpdated={setProviders}
        onCatalogReload={reloadGatewayView}
      />
    ) : section === 'capabilities' ? (
      <CapabilitiesView
        capabilities={capabilities}
        assistantCapabilities={assistantCapabilities}
        assistantInspection={assistantInspection}
        assistantInspecting={assistantInspecting}
        onAssistantInspect={() => void inspectWithAssistant()}
        checkingId={checkingId}
        checkingAll={checkingAll}
        remediatingId={remediatingId}
        capabilityDetails={capabilityDetails}
        registeredActions={registeredActions}
        executingAction={executingAction}
        onCheck={(id) => void checkCapability(id)}
        onCheckAll={() => void checkAllCapabilities()}
        onRemediate={(id) => void remediateCapability(id)}
        onRunAction={(action) => void runRegisteredAction(action)}
        permissionStatus={permissionStatus}
        permissionBusy={permissionBusy}
        onGrantPermission={(id) => void mutatePermission('grant', id, true)}
        onDenyPermission={(id) => void mutatePermission('deny', id)}
        onRevokePermission={(id) => void mutatePermission('revoke', id)}
        onCompleteOnboarding={() => void mutatePermission('complete')}
      />
    ) : section === 'brain' ? (
      <BrainPanel />
    ) : section === 'engineering' ? (
      <EngineeringIntelligencePanel />
    ) : section === 'terminal' ? (
      <TerminalPanel
        shellExecEnabled={shellExecEnabled}
        terminalEnabled={terminalEnabled}
        initialTab="shell"
      />
    ) : section === 'environment' ? (
      <EnvironmentPanel />
    ) : section === 'studio' ? (
      <Suspense fallback={<p className="muted-copy">در حال باز کردن استودیو…</p>}>
        <StudioPanel onNavigate={(view) => setSection(view)} />
      </Suspense>
    ) : section === 'tools' ? (
      <ToolsPanel />
    ) : section === 'system' ? (
      <SystemPanel />
    ) : section === 'project' ? (
      <ProjectView project={project} system={system} />
    ) : (
      <SettingsView
        providers={providers}
        system={system}
        authExpires={authExpires}
        verifyingId={verifyingId}
        onVerify={(provider) => void verifyProvider(provider)}
        onLogout={() => void logout()}
        onNotice={setNotice}
      />
    );

  return (
    <div className="app-frame">
      <aside className="desktop-sidebar">
        <BrandMark />
        <nav className="sidebar-nav" aria-label="بخش‌های برنامه">
          {NAV_GROUPS.map((group) => (
            <div className="nav-group" key={group.label}>
              <div className="sidebar-section-label">{group.label}</div>
              {group.ids.map((id) => {
                const item = NAV_ITEMS.find((entry) => entry.id === id);
                if (!item) return null;
                return (
                  <button
                    key={item.id}
                    className={`nav-item${section === item.id ? ' nav-active' : ''}`}
                    onClick={() => setSection(item.id)}
                    aria-current={section === item.id ? 'page' : undefined}
                  >
                    <span className="nav-icon">
                      <Icon name={item.icon} size={18} />
                    </span>
                    <span>{item.label}</span>
                    {item.id === 'missions' && activeMissionCount > 0 && (
                      <span className="nav-count">{Math.min(activeMissionCount, 99)}</span>
                    )}
                    {section === item.id && <span className="nav-active-mark" />}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
        <SidebarMissions
          missions={missions}
          activeMissionId={activeMissionId}
          onSelect={(mission) => selectMission(mission)}
          onNewMission={startNewMission}
          onViewAll={() => setSection('missions')}
        />
        <div className="sidebar-bottom">
          <div className="sidebar-runtime-card">
            <span className="runtime-card-symbol">
              <Icon name="server" size={17} />
            </span>
            <div>
              <strong>هستهٔ محلی</strong>
              <small>
                {health?.status === 'ok'
                  ? runtimeMeta
                    ? `API پاسخ می‌دهد · ${runtimeMeta}`
                    : 'API پاسخ می‌دهد'
                  : health?.status === 'degraded'
                    ? 'API مختل است'
                    : 'اتصال برقرار نشده'}
              </small>
              <ShizukuBadge capabilities={capabilities} />
            </div>
            <span
              className={`sidebar-runtime-dot${
                health?.status === 'ok' ? ' dot-good' : ''
              }`}
            />
          </div>
          <div className="sidebar-version">
            XGPT OS <span>·</span>
            {String(system?.version ?? '0.3.0')}
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="topbar-mobile-brand">
            <BrandMark compact />
            <span className="topbar-page-title">
              {NAV_ITEMS.find((item) => item.id === section)?.label ?? 'دستیار'}
            </span>
          </div>
          <div className="topbar-breadcrumb">
            <span>فضای کار</span>
            <Icon name="chevron" size={14} />
            <strong>
              {NAV_ITEMS.find((item) => item.id === section)?.label ??
                'دستیار'}
            </strong>
          </div>
          <div className="topbar-actions">
            <button
              type="button"
              className="topbar-search"
              onClick={() => setPaletteOpen(true)}
              aria-label="جستجوی سریع"
              title="جستجوی سریع (Ctrl+K)"
            >
              <Icon name="search" size={16} />
              <span>جستجوی سریع…</span>
              <kbd>⌘K</kbd>
            </button>
            <button
              className="icon-button topbar-conversations"
              aria-label="تاریخچهٔ گفتگوها"
              title="تاریخچهٔ گفتگوها"
              onClick={() => setConversationManagerOpen(true)}
            >
              <Icon name="messages" size={17} />
            </button>
            <button
              className="icon-button topbar-menu"
              aria-label="منوی ناوبری"
              title="منوی ناوبری"
              onClick={() => setMenuOpen(true)}
            >
              <Icon name="menu" size={17} />
            </button>
            <button
              className="icon-button topbar-refresh"
              aria-label="به‌روزرسانی داده‌ها"
              title="دریافت دوباره از API"
              onClick={() => {
                void refreshHealth();
                void loadCore();
                void refreshMissions();
              }}
            >
              <Icon name="refresh" size={17} />
            </button>
            <ConnectionStatus
              health={health}
              authenticated={authenticated}
              backendError={backendError}
            />
            <button
              className="avatar-button"
              aria-label="باز کردن تنظیمات نشست"
              title="تنظیمات نشست و جفت‌سازی"
              onClick={() => setSection('settings')}
            >
              <span>ش</span>
            </button>
          </div>
        </header>
        {backendError && (
          <div className="runtime-error-strip">
            <Icon name="alert" size={15} />
            {backendError}
            <button onClick={() => void refreshHealth()}>تلاش دوباره</button>
          </div>
        )}
        <main
          className={
            keyboardOpen
              ? 'main-content main-content--keyboard'
              : 'main-content'
          }
          key={section}
        >
          <ErrorBoundary
            resetKeys={[section]}
            fallbackRender={({ resetErrorBoundary }) => (
              <div className="panel-card st-crash">
                <strong>این بخش بارگذاری نشد</strong>
                <p className="muted-copy">
                  خطای یک پنل بقیهٔ داشبورد را متوقف نمی‌کند. دوباره تلاش کنید یا بخش
                  دیگری را باز کنید.
                </p>
                <button
                  type="button"
                  className="button button-quiet"
                  onClick={resetErrorBoundary}
                >
                  تلاش دوباره
                </button>
              </div>
            )}
          >
            {sectionView}
          </ErrorBoundary>
        </main>
        <nav className="mobile-bottom-nav" aria-label="ناوبری اصلی">
          {PRIMARY_NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className={`mobile-nav-item${section === item.id ? ' mobile-nav-active' : ''}${
                needsApprovalAttention(item.id, pendingApproval) ? ' mobile-nav-alert' : ''
              }`}
              onClick={() => {
                if (item.id === 'assistant') setApprovalDismissed(false);
                setSection(item.id);
              }}
              aria-current={section === item.id ? 'page' : undefined}
              aria-label={
                needsApprovalAttention(item.id, pendingApproval)
                  ? `${item.label} — یک تأیید در انتظار شماست`
                  : item.label
              }
            >
              <Icon name={item.icon} size={19} />
              <span>{item.label}</span>
              {needsApprovalAttention(item.id, pendingApproval) && (
                <span className="nav-attention" aria-hidden="true" />
              )}
            </button>
          ))}
        </nav>
        <MobileSidebarDrawer
          open={menuOpen}
          onClose={() => setMenuOpen(false)}
          section={section}
          mobileNavItems={MOBILE_NAV_ITEMS}
          navItems={NAV_ITEMS}
          navGroups={NAV_GROUPS}
          onNavigate={(next) => {
            // Returning to chat must be able to re-open a card the owner
            // closed earlier; otherwise a pending decision becomes invisible.
            if (next === 'assistant') setApprovalDismissed(false);
            setSection(next);
          }}
          missions={missions}
          activeMissionId={activeMissionId}
          onSelectMission={(mission) => selectMission(mission)}
          onNewMission={startNewMission}
          health={health}
          capabilities={capabilities}
          version={String(system?.version ?? '0.3.0')}
          runtimeMeta={runtimeMeta}
          approvalWaiting={Boolean(pendingApproval)}
        />
      </div>
      <Sheet
        open={voicePrompt !== null}
        onClose={() => setVoicePrompt(null)}
        eyebrow="حریم خصوصی صدا"
        title={
          voicePrompt?.kind === 'input'
            ? 'ورودی گفتار از سرویس مرورگر استفاده می‌کند'
            : 'خواندن صوتی از موتور سیستم استفاده می‌کند'
        }
        description={
          voicePrompt?.kind === 'input'
            ? 'تشخیص گفتار در برخی مرورگرها به سرویس سازنده ارسال می‌شود و محلی‌بودن آن تضمین نشده است. اگر نمی‌خواهید صدا خارج شود، متن را دستی وارد کنید.'
            : 'موتور گفتار مرورگر یا سیستم‌عامل ممکن است متن را خارج از دستگاه پردازش کند. XGPT هیچ صدایی را ذخیره یا ارسال نمی‌کند.'
        }
        tone="warning"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setVoicePrompt(null)}>
              انصراف
            </button>
            <button
              type="button"
              className="button button-primary"
              onClick={() => {
                const current = voicePrompt;
                setVoicePrompt(null);
                if (!current) return;
                if (current.kind === 'input') {
                  beginVoice();
                } else {
                  setVoiceOutputAccepted(true);
                  speakNow(current.text, current.language);
                }
              }}
            >
              <Icon name={voicePrompt?.kind === 'input' ? 'mic' : 'volume'} size={15} />
              {voicePrompt?.kind === 'input' ? 'شروع شنیدن' : 'خواندن صوتی'}
            </button>
          </>
        }
      >
        <div className="voice-consent-note">
          <Icon name="shieldCheck" size={16} />
          <span>این اجازه فقط در همین نشست نگه داشته می‌شود و با بازخوانی صفحه از شما دوباره پرسیده خواهد شد.</span>
        </div>
      </Sheet>

      <Sheet
        open={actionPrompt !== null}
        onClose={() => setActionPrompt(null)}
        eyebrow="عملیات دستگاه"
        title={actionPrompt?.action.id ?? ''}
        description={actionPrompt?.action.description}
        footer={
          actionPrompt?.kind === 'clipboard' ? (
            <>
              <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
                انصراف
              </button>
              <button type="button" className="button button-primary" onClick={() => void submitActionPrompt()}>
                <Icon name="copy" size={15} /> کپی در کلیپ‌بورد
              </button>
            </>
          ) : actionPrompt?.kind === 'params' ? (
            <>
              <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
                انصراف
              </button>
              <button
                type="button"
                className="button button-primary"
                onClick={() => void submitActionPrompt()}
                disabled={executingAction !== null}
              >
                {executingAction !== null ? (
                  <span className="spinner spinner-small" />
                ) : (
                  <Icon name="send" size={15} />
                )}{' '}
                اجرای این عملیات
              </button>
            </>
          ) : (
            <button type="button" className="button button-quiet" onClick={() => setActionPrompt(null)}>
              انصراف
            </button>
          )
        }
      >
        {actionPrompt?.kind === 'clipboard' ? (
          <textarea
            className="tool-param-editor"
            rows={4}
            value={clipboardText}
            onChange={(event) => {
              setClipboardText(event.target.value);
              setActionPrompt({ ...actionPrompt, text: event.target.value });
            }}
            aria-label="متن برای کلیپ‌بورد"
          />
        ) : actionPrompt?.kind === 'params' ? (
          <>
            <div className="tool-param-head">
              <strong>ورودی این عملیات</strong>
              <span className={`tool-risk tool-risk-${actionPrompt.action.risk.toLowerCase()}`}>
                {actionPrompt.action.risk}
              </span>
            </div>
            <textarea
              className="tool-param-editor"
              dir="ltr"
              rows={9}
              value={actionPrompt.text}
              onChange={(event) =>
                setActionPrompt({ ...actionPrompt, text: event.target.value })
              }
              aria-label="ورودی JSON عملیات"
            />
            <details className="tool-schema">
              <summary>طرح ورودی ثبت‌شده در Core</summary>
              <pre dir="ltr">{JSON.stringify(actionPrompt.action.parameters ?? {}, null, 2)}</pre>
            </details>
          </>
        ) : (
          <div className="action-choice-row">
            <button type="button" className="button button-primary" onClick={() => void submitActionPrompt(true)}>
              <Icon name="check" size={15} /> روشن کردن
            </button>
            <button type="button" className="button button-quiet" onClick={() => void submitActionPrompt(false)}>
              <Icon name="close" size={15} /> خاموش کردن
            </button>
          </div>
        )}
      </Sheet>

      <Sheet
        open={approvalPrompt !== null}
        onClose={() => setApprovalPrompt(null)}
        eyebrow="تأیید تک‌مصرف"
        title="این عملیات تأیید می‌خواهد"
        description="تأیید فقط برای همین عملیات و همین پارامترها معتبر است."
        tone="warning"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => void declineRegisteredApproval()}>
              رد کردن
            </button>
            <button type="button" className="button button-primary" onClick={() => void confirmRegisteredApproval()}>
              <Icon name="lock" size={15} /> تأیید و اجرا
            </button>
          </>
        }
      >
        {approvalPrompt && (
          <div className="tool-confirm-block">
            <code dir="ltr">{approvalPrompt.action.id}</code>
            <p>{approvalPrompt.action.description}</p>
            <pre dir="ltr">{JSON.stringify(approvalPrompt.params, null, 2)}</pre>
          </div>
        )}
      </Sheet>

      <ConversationManager
        open={conversationManagerOpen}
        activeId={conversationId}
        onClose={() => setConversationManagerOpen(false)}
        onActivate={(id) => {
          setConversationId(id || null);
          setActiveMissionId(null);
          setLiveText('');
          setLiveReasoning('');
          if (id) void refreshConversationMessages(id);
          else setMessages([]);
        }}
        onChanged={() => void refreshMissions()}
      />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} entries={paletteEntries} />
      <Sheet
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        eyebrow="حذف تاریخچه"
        title="این ماموریت حذف شود؟"
        description="پیام‌ها و رویدادهای وابسته از پایگاه دادهٔ محلی پاک می‌شوند. این کار قابل بازگشت نیست."
        tone="danger"
        footer={
          <>
            <button type="button" className="button button-quiet" onClick={() => setDeleteTarget(null)}>
              انصراف
            </button>
            <button type="button" className="button button-danger-quiet" onClick={() => void confirmDeleteMission()}>
              <Icon name="trash" size={15} /> حذف قطعی
            </button>
          </>
        }
      >
        {deleteTarget && (
          <div className="tool-confirm-block">
            <code dir="ltr">{deleteTarget.id}</code>
            <p dir="auto">{shorten(deleteTarget.title || deleteTarget.intent, 140)}</p>
          </div>
        )}
      </Sheet>
      <NoticeOutlet
        notice={notice}
        onClose={() => setNotice(null)}
        aboveComposer={section === 'assistant'}
      />
    </div>
  );
}

// Default export is declared with the component above (single App shell).
