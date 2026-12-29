/**
 * Assistant and mission views, extracted from `App.tsx` (D3).
 *
 * This subtree is closed: nothing inside it calls a helper that still lives in
 * `App.tsx`, so it moves out without a circular import. Every component here
 * is prop-driven and keeps its own local UI state only.
 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import {
  api,
  type IntentResult,
  type Message,
  type Mission,
  type MissionEvent,
  type MissionTelemetry,
  type ModelsResponse,
  type RuntimeInfo,
  type RuntimeTelemetryHealth,
} from './api';
import { AssistantRunTrace } from './AssistantRunTrace';
import { MissionTelemetryPanel } from './MissionTelemetryPanel';
import { Icon } from './Icon';
import { ThinkingIndicator } from './ThinkingIndicator';
import { prefersReducedMotion, useSmoothReveal } from './streamReveal';
import { MemoryProposalCard } from './MemoryProposalCard';
import { Tabs } from './components/Tabs';
import { SectionHeading, StatusBadge } from './shell';
import { type InChatApproval } from './approval';
import { formatDate, missionState, shorten } from './presentation';
import { deriveMemoryProposal } from './memoryProposal';
import {
  ACTIVE_MISSION_STATES,
  RETRYABLE_MISSION_STATES,
  STREAM_ACTIVITY_EVENTS,
  TERMINAL_MISSION_STATES,
} from './missionStates';

export function MissionCard({
  mission,
  selected,
  onSelect,
}: {
  mission: Mission;
  selected: boolean;
  onSelect: (mission: Mission) => void;
}) {
  const presentation = missionState(mission.status);
  return (
    <button
      className={`mission-card${selected ? ' mission-card-selected' : ''}`}
      onClick={() => onSelect(mission)}
    >
      <div className="mission-card-head">
        <span className="mission-card-icon">
          <Icon
            name={mission.mode === 'plan' ? 'tasks' : 'messages'}
            size={17}
          />
        </span>
        <StatusBadge label={presentation.label} tone={presentation.tone} />
      </div>
      <strong className="mission-card-title" dir="auto">
        {shorten(mission.title || mission.intent, 66)}
      </strong>
      <span className="mission-card-sub" dir="auto">
        {shorten(mission.intent, 90)}
      </span>
      {RETRYABLE_MISSION_STATES.has(mission.status) && mission.failure_reason && (
        <span className="mission-card-failure" dir="auto">
          <Icon name="alert" size={13} />
          {shorten(mission.failure_reason, 84)}
        </span>
      )}
      <span className="mission-card-meta">
        <Icon name="clock" size={13} /> {formatDate(mission.updated_at)}
      </span>
    </button>
  );
}

export function PlanPreview({ plan }: { plan: NonNullable<Mission['plan']> }) {
  return (
    <div className="plan-card">
      <div className="plan-card-head">
        <span className="plan-icon">
          <Icon name="tasks" size={18} />
        </span>
        <div>
          <strong>طرح پیشنهادی</strong>
          <small>فقط برای بازبینی · هیچ مرحله‌ای اجرا نشده</small>
        </div>
        <StatusBadge label="اجرا نشده" tone="warning" />
      </div>
      <p className="plan-goal">{plan.goal}</p>
      <ol className="plan-steps">
        {plan.steps.map((step, index) => (
          <li key={step.id}>
            <span className="plan-step-index">
              {String(index + 1).padStart(2, '0')}
            </span>
            <div>
              <strong>{step.title}</strong>
              <p>{step.description}</p>
              {!!step.required_capabilities.length && (
                <div className="tag-row">
                  {step.required_capabilities.map((item) => (
                    <code key={item} dir="ltr">
                      {item}
                    </code>
                  ))}
                </div>
              )}
              <small>
                {step.requires_approval ? 'نیازمند تأیید انسانی' : 'بدون اجرای خودکار'}
              </small>
            </div>
          </li>
        ))}
      </ol>
      {!!plan.open_questions.length && (
        <div className="plan-questions">
          <strong>پرسش‌های باز</strong>
          {plan.open_questions.map((question, index) => (
            <p key={`${index}-${question}`}>{question}</p>
          ))}
        </div>
      )}
    </div>
  );
}

export function UnderstandingCard({ understanding }: { understanding: IntentResult }) {
  const [open, setOpen] = useState(false);
  const percent = Math.round(understanding.confidence * 100);
  return (
    <div className={`understanding-card${understanding.autonomous ? ' understanding-autonomous' : ''}`}>
      <button
        type="button"
        className="understanding-head"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <Icon name="sparkles" size={15} />
        <strong>{understanding.label}</strong>
        <span className="understanding-confidence">اطمینان {percent}%</span>
        {understanding.context_used && <span className="understanding-chip">از زمینهٔ گفت‌وگو</span>}
        {understanding.autonomous && <span className="understanding-chip understanding-chip-auto">اجرای خودکار</span>}
        <Icon name={open ? 'chevron' : 'arrow'} size={14} />
      </button>
      {open && (
        <div className="understanding-body">
          {understanding.rationale.length > 0 && (
            <div>
              <strong>چرا این‌طور فهمیدم</strong>
              <ul>
                {understanding.rationale.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
          {understanding.plan.length > 0 && (
            <div>
              <strong>برنامهٔ اجرا</strong>
              <ol>
                {understanding.plan.map((step) => (
                  <li key={step.id}>
                    {step.title}
                    {step.capabilities.length > 0 && (
                      <small dir="ltr"> · {step.capabilities.join(', ')}</small>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function AssistantChatHead({
  activeMission,
  modelState,
  onNewMission,
}: {
  activeMission: Mission | null;
  modelState: string;
  onNewMission: () => void;
}) {
  const currentStatus = activeMission ? missionState(activeMission.status) : null;
  const label = activeMission
    ? activeMission.mode === 'plan'
      ? 'طرح'
      : 'گفت‌وگوی محلی'
    : 'گفت‌وگوی جدید';

  // Pulse animation for status when mission is active
  const statusPulse = activeMission ? 'pulse-slow' : '';
  // /models reports a live provider aggregate as AVAILABLE; older callers use
  // READY / VERIFIED. All three mean the model route has real evidence.
  const modelLive = ['READY', 'VERIFIED', 'AVAILABLE'].includes(modelState);

  return (
    <div className="assistant-chat-head">
      <div className="assistant-chat-head-main">
        <span className="assistant-chat-head-status">
          <Icon
            name={
              activeMission
                ? activeMission.mode === 'plan'
                  ? 'tasks'
                  : 'messages'
                : 'messages'
            }
            size={16}
            className={activeMission ? statusPulse : ''}
          />
          <span className="assistant-chat-label">{label}</span>
          {currentStatus && (
            <StatusBadge label={currentStatus.label} tone={currentStatus.tone} />
          )}
          <StatusBadge
            label={modelLive ? 'هوش زنده' : 'هوش تأیید نشده'}
            tone={modelLive ? 'success' : 'warning'}
          />
        </span>
        <strong>
          {activeMission
            ? shorten(activeMission.title || activeMission.intent, 46)
            : 'گفت‌وگوی شما'}
        </strong>
      </div>
      <button
        type="button"
        className="button button-quiet button-new"
        onClick={onNewMission}
        aria-label="گفت‌وگوی جدید"
      >
        <Icon name="plus" size={14} />
        <span>جدید</span>
      </button>
    </div>
  );
}

export function parseToolMessage(content: string): {
  actionId: string;
  command: string;
  exitCode: number | null;
  stdout: string;
  stderr: string;
  backgrounded: boolean;
  raw: string | null;
} {
  try {
    const parsed = JSON.parse(content) as {
      status?: string;
      action_id?: string;
      result?: {
        command?: string;
        exit_code?: number;
        stdout?: string;
        stderr?: string;
        backgrounded?: boolean;
      };
    };
    if (parsed && parsed.status === 'executed' && parsed.result) {
      return {
        actionId: parsed.action_id ?? 'shell.exec',
        command: parsed.result.command ?? '',
        exitCode:
          typeof parsed.result.exit_code === 'number'
            ? parsed.result.exit_code
            : null,
        stdout: parsed.result.stdout ?? '',
        stderr: parsed.result.stderr ?? '',
        backgrounded: parsed.result.backgrounded === true,
        raw: null,
      };
    }
  } catch {
    // Fall through: display the raw text.
  }
  return {
    actionId: 'tool',
    command: '',
    exitCode: null,
    stdout: '',
    stderr: '',
    backgrounded: false,
    raw: content,
  };
}

export function ToolResultMessage({ message }: { message: Message }) {
  const parsed = parseToolMessage(message.content);
  return (
    <div className="tool-message" aria-label="نتیجهٔ ابزار">
      <div className="tool-message-head">
        <span className="tool-message-icon">
          <Icon name="cpu" size={15} />
        </span>
        <strong>{parsed.command || parsed.actionId}</strong>
        {parsed.exitCode !== null && (
          <StatusBadge
            label={`exit ${parsed.exitCode}`}
            tone={parsed.exitCode === 0 ? 'success' : 'danger'}
          />
        )}
        {parsed.backgrounded && <span className="tool-message-detached">در پس‌زمینه ادامه یافت</span>}
      </div>
      {parsed.stdout ? (
        <pre className="tool-message-output"><code>{parsed.stdout}</code></pre>
      ) : null}
      {parsed.stderr ? (
        <pre className="tool-message-output tool-message-output-error"><code>{parsed.stderr}</code></pre>
      ) : null}
      {parsed.raw ? (
        <pre className="tool-message-output tool-message-raw-output"><code>{parsed.raw}</code></pre>
      ) : null}
    </div>
  );
}

const RISK_LABELS: Record<string, string> = {
  LOW: 'کم',
  MEDIUM: 'متوسط',
  HIGH: 'زیاد',
  RESTRICTED: 'محدود',
  CRITICAL: 'بحرانی',
};

/** Risks that ask for a second, explicit acknowledgement before running. */
const CONFIRM_RISKS = new Set(['HIGH', 'RESTRICTED', 'CRITICAL']);

/**
 * The full approval request, in the conversation.
 *
 * The card must answer "what exactly will run?" before asking for a decision:
 * the whole command, every parameter, the risk level and the expiry. Nothing
 * here approves anything by itself — the two buttons are the only path, and a
 * high-risk action additionally needs the acknowledgement checkbox.
 */
export function ApprovalRequestCard({
  approval,
  busy,
  onApprove,
  onDeny,
}: {
  approval: InChatApproval;
  busy: boolean;
  onApprove: () => void;
  onDeny: () => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  // A new approval must never inherit a previous one's acknowledgement.
  useEffect(() => setConfirmed(false), [approval.approvalId]);

  const risk = (approval.risk || '').toUpperCase();
  const riskLabel = RISK_LABELS[risk] ?? (approval.risk || 'نامشخص');
  const needsConfirm = CONFIRM_RISKS.has(risk);
  const params = approval.params ?? {};
  const paramKeys = Object.keys(params);
  const extraKeys = paramKeys.filter((key) => key !== 'command');
  const command = approval.command || (typeof params.command === 'string' ? params.command : '');

  return (
    <div className="approval-card" role="group" aria-label="درخواست تأیید اجرا">
      <div className="approval-card-head">
        <Icon name="lock" size={16} />
        <strong>درخواست اجرا — منتظر تأیید شما</strong>
        <span className={`tool-risk tool-risk-${risk.toLowerCase()}`}>{riskLabel}</span>
      </div>

      <div className="approval-action-line">
        <code dir="ltr">{approval.actionId}</code>
        {approval.description && <span dir="auto">{approval.description}</span>}
      </div>

      {command && (
        <div className="approval-block">
          <span className="approval-block-label">دستوری که اجرا می‌شود</span>
          <pre className="approval-code" dir="ltr">{command}</pre>
        </div>
      )}

      {extraKeys.length > 0 && (
        <details className="approval-details">
          <summary>جزئیات کامل درخواست ({paramKeys.length} پارامتر)</summary>
          <pre className="approval-code" dir="ltr">{JSON.stringify(params, null, 2)}</pre>
        </details>
      )}

      <ul className="approval-facts">
        <li><Icon name="lock" size={13} /> تا تأیید شما هیچ‌چیز اجرا نمی‌شود.</li>
        <li><Icon name="check" size={13} /> این تأیید یک‌بارمصرف است.</li>
        {approval.expiresAt && (
          <li><Icon name="clock" size={13} /> مهلت تأیید: {formatDate(approval.expiresAt)}</li>
        )}
      </ul>

      {needsConfirm && (
        <label className="approval-confirm">
          <input
            type="checkbox"
            checked={confirmed}
            disabled={busy}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          <span>مسئولیت اجرای این عملیات با سطح خطر «{riskLabel}» را می‌پذیرم.</span>
        </label>
      )}

      <div className="approval-card-actions">
        <button
          className="button button-primary"
          type="button"
          onClick={onApprove}
          disabled={busy || (needsConfirm && !confirmed)}
        >
          {busy ? (
            <span className="spinner spinner-small" />
          ) : (
            <Icon name="check" size={15} />
          )}
          <span>تأیید و اجرا</span>
        </button>
        <button
          className="button button-quiet"
          type="button"
          onClick={onDeny}
          disabled={busy}
        >
          <Icon name="close" size={15} />
          <span>رد کردن</span>
        </button>
      </div>

      <p className="approval-hint">می‌توانید در چت هم «تأیید» یا «رد» بنویسید.</p>
    </div>
  );
}

function UnifiedStatusStrip() {
  const [runtime, setRuntime] = useState<RuntimeInfo | null>(null);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [project, setProject] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      const [r, m, p] = await Promise.allSettled([api.runtime(), api.models(), api.project()]);
      if (!alive) return;
      if (r.status === 'fulfilled') setRuntime(r.value);
      if (m.status === 'fulfilled') setModels(m.value);
      if (p.status === 'fulfilled') setProject(p.value);
      const failed = r.status === 'rejected' && m.status === 'rejected';
      setErr(failed ? 'وضعیت زنده در دسترس نیست' : null);
    };
    void load();
    const timer = window.setInterval(() => { void load(); }, 20000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const runtimeOk = runtime?.state === 'RUNNING';
  const ready = models?.autoroute?.ready_count ?? 0;
  const total = models?.catalog?.length ?? 0;
  const configured = (models?.models ?? []).filter((x) => x.configured).length;
  const live = (project?.live as Record<string, unknown> | undefined) ?? undefined;
  const ws = (live?.workspace as Record<string, unknown> | undefined) ?? undefined;
  const workspace = typeof ws?.path === 'string' ? ws.path : '—';
  const modelText =
    ready > 0
      ? `${ready}/${total || ready} مسیر آماده`
      : configured > 0
        ? `${configured} ارائه‌دهنده تنظیم‌شده (بدون مسیر تأییدشده)`
        : 'مدلی پیکربندی/تأیید نشده';

  return (
    <div className="panel-card" style={{ marginBottom: 12 }} aria-label="وضعیت یکپارچه">
      <div className="panel-heading">
        <p className="eyebrow">وضعیت یکپارچه (شواهد زنده)</p>
        <h3 style={{ margin: 0 }}>هسته، مدل، اتصال و فضای کار</h3>
      </div>
      <div className="env-facts">
        <span>
          <b>رانتایم</b>: {runtimeOk ? `فعال (${runtime?.mode ?? 'runtime'})` : runtime?.state ?? 'نامشخص'}
        </span>
        <span>
          <b>مدل/اتصال</b>: {modelText}
        </span>
        <span>
          <b>فضای کار</b>: <span dir="ltr">{workspace}</span>
        </span>
      </div>
      {models?.autoroute?.best_route ? (
        <p className="muted-copy" style={{ marginTop: 8 }}>
          <span>{models.autoroute.best_route.fresh_success ? 'نامزد برتر با پاسخ موفق تازه' : 'نامزد برتر بر پایهٔ کاتالوگ؛ پاسخ واقعی تازه ثبت نشده'}</span>: <code dir="ltr">{models.autoroute.best_route.provider_id}/{models.autoroute.best_route.model_id}</code>
        </p>
      ) : null}
      {err ? <p className="muted-copy">{err}</p> : null}
    </div>
  );
}

export function AssistantView({
  activeMission,
  messages,
  liveText,
  liveReasoning,
  events,
  loadingMessages,
  input,
  setInput,
  mode,
  setMode,
  useMemory,
  setUseMemory,
  submitting,
  listening,
  onSend,
  onVoice,
  onStopVoice,
  onCancel,
  onRetry,
  onSpeak,
  onSuggestion,
  newChatKey,
  onNewMission,
  modelState,
  approval,
  approvalBusy,
  onApproveApproval,
  onDenyApproval,
  providerNotice,
  onRecheckProviders,
  recheckingProviders,
  telemetry = null,
  runtimeHealth = null,
}: {
  activeMission: Mission | null;
  messages: Message[];
  liveText: string;
  liveReasoning: string;
  events: MissionEvent[];
  telemetry?: MissionTelemetry | null;
  runtimeHealth?: RuntimeTelemetryHealth | null;
  loadingMessages: boolean;
  input: string;
  setInput: (value: string) => void;
  mode: 'assistant' | 'plan';
  setMode: (mode: 'assistant' | 'plan') => void;
  useMemory: boolean;
  setUseMemory: (enabled: boolean) => void;
  submitting: boolean;
  listening: boolean;
  onSend: () => void;
  onVoice: () => void;
  onStopVoice: () => void;
  onCancel: (mission: Mission) => void;
  onRetry: (mission: Mission) => void;
  onSpeak: (content: string, language: string) => void;
  onSuggestion: (value: string) => void;
  newChatKey: number;
  onNewMission: () => void;
  modelState: string;
  approval: InChatApproval | null;
  approvalBusy: boolean;
  onApproveApproval: () => void;
  onDenyApproval: () => void;
  providerNotice: string | null;
  onRecheckProviders: () => void;
  recheckingProviders: boolean;
}) {
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const feedRef = useRef<HTMLDivElement | null>(null);
  // Streams arrive in coarse transport chunks; both the answer and the model's
  // thinking are paced out so the writing looks continuous on a phone.
  const reducedMotion = useMemo(() => prefersReducedMotion(), []);
  const visibleLive = useSmoothReveal(liveText, reducedMotion);
  const visibleReasoning = useSmoothReveal(liveReasoning, reducedMotion);
  // The backend turns the raw reasoning stream into one Persian line; prefer
  // it over the transcript when present (older runtimes only send raw chunks).
  const thinkingSummary = useMemo(() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (event.event_type !== 'thinking_summary') continue;
      const summary = typeof event.data?.summary === 'string' ? event.data.summary : '';
      if (summary) return summary;
    }
    return '';
  }, [events]);
  // Reader is at the bottom by default; streaming follows only while pinned.
  const pinnedRef = useRef(true);
  const [copiedMessageId, setCopiedMessageId] = useState<string | number | null>(null);
  // Server truth wins over the toggle: if the backend auto-switched a
  // plan mission to execution (the owner said "do it"), reflect that in
  // the composer instead of making them flip it by hand. Once per mission.
  const syncedMissionRef = useRef<string | null>(null);
  useEffect(() => {
    const mission = activeMission;
    if (!mission || syncedMissionRef.current === mission.id) return;
    syncedMissionRef.current = mission.id;
    if (mission.mode === 'assistant') setMode('assistant');
  }, [activeMission, setMode]);
  const [showJump, setShowJump] = useState(false);
  useEffect(() => {
    const node = feedRef.current;
    if (!node) return;
    // Auto-follow only while the reader is already near the bottom: during
    // streaming, a forced scroll would fight anyone reading older text.
    if (pinnedRef.current) node.scrollTop = node.scrollHeight;
  }, [messages, visibleLive]);

  const jumpToLatest = () => {
    const node = feedRef.current;
    if (!node) return;
    node.scrollTo({ top: node.scrollHeight, behavior: 'smooth' });
    pinnedRef.current = true;
    setShowJump(false);
  };

  const copyMessage = async (content: string, id: string | number) => {
    if (!navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopiedMessageId(id);
      window.setTimeout(() => setCopiedMessageId(null), 1800);
    } catch {
      // Clipboard access is unavailable; nothing to do.
    }
  };

  useEffect(() => {
    if (newChatKey <= 0) return;
    setInput('');
    composerRef.current?.focus();
  }, [newChatKey, setInput]);

  const currentStatus = activeMission ? missionState(activeMission.status) : null;
  const hasActiveTask =
    activeMission && !TERMINAL_MISSION_STATES.has(activeMission.status);
  const memoryProposal = approval ? deriveMemoryProposal(approval) : null;
  // Newest human-readable milestone (tool, provider, verification…) for the
  // live progress line; deltas and request bookkeeping are not milestones.
  const lastActivity = (() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (event.event_type === 'assistant_delta') continue;
      if (event.event_type === 'request_received') continue;
      return STREAM_ACTIVITY_EVENTS.has(event.event_type) ? event : null;
    }
    return null;
  })();

  const keyHandler = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!submitting && input.trim()) onSend();
    }
  };

  return (
    <div className="assistant-layout">
      <div className="assistant-main-column">
        <AssistantChatHead
          activeMission={activeMission}
          modelState={modelState}
          onNewMission={onNewMission}
        />
        <UnifiedStatusStrip />
        {activeMission?.understanding && (
          <UnderstandingCard understanding={activeMission.understanding} />
        )}
      <section className="conversation-panel" aria-label="گفت‌وگو">
          <div
            className="conversation-feed"
            ref={feedRef}
            aria-live="polite"
            aria-relevant="additions text"
            onScroll={(event) => {
              const node = event.currentTarget;
              const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
              const nearBottom = distance <= 80;
              pinnedRef.current = nearBottom;
              setShowJump(distance > 180);
            }}
          >
            {loadingMessages && (
              <div className="feed-loading">
                <span className="spinner" /> در حال دریافت تاریخچه…
              </div>
            )}
            {providerNotice && (
              <div className="inline-notice inline-notice-warning" role="status">
                <strong>مسیر مدل پاسخ واقعی نمی‌دهد</strong>
                <p>{providerNotice}</p>
                <button
                  type="button"
                  className="button button-quiet"
                  disabled={recheckingProviders}
                  onClick={onRecheckProviders}
                >
                  <Icon name="refresh" size={14} />
                  {recheckingProviders ? 'در حال بررسی…' : 'بررسی دوبارهٔ مسیرها'}
                </button>
              </div>
            )}
            <MissionTelemetryPanel telemetry={telemetry} runtimeHealth={runtimeHealth} />
            {hasActiveTask ? (
              <AssistantRunTrace events={events} running />
            ) : (
              <details className="assistant-trace-drawer">
                <summary>شواهد اجرا ({events.length.toLocaleString('fa-IR')})</summary>
                <AssistantRunTrace events={events} running={false} />
              </details>
            )}
            {!loadingMessages && messages.length === 0 && !activeMission && (
              <div className="welcome-state">
                <div className="welcome-orbit">
                  <span />
                  <Icon name="sparkles" size={26} />
                  <span />
                </div>
                <h2>دستیار شما، با اختیار شما</h2>
                <p>
                  متن بفرستید یا یک طرح بازبینی‌پذیر بخواهید. هیچ قابلیت
                  دستگاهی بدون اتصال و اجازهٔ واقعی فرض نمی‌شود.
                </p>
                <div className="suggestion-grid">
                  <button
                    onClick={() =>
                      onSuggestion('یک برنامهٔ ساده برای امروز پیشنهاد بده')
                    }
                  >
                    <Icon name="clock" size={16} />
                    <span>برنامه‌ریزی روز</span>
                  </button>
                  <button
                    onClick={() =>
                      onSuggestion(
                        'این ایده را به چند گام امن و قابل بازبینی تبدیل کن'
                      )
                    }
                  >
                    <Icon name="tasks" size={16} />
                    <span>ساخت طرح امن</span>
                  </button>
                  <button
                    onClick={() =>
                      onSuggestion(
                        'وضعیت اتصال مدل و توانایی‌های دستگاه را خلاصه کن'
                      )
                    }
                  >
                    <Icon name="shield" size={16} />
                    <span>بررسی وضعیت</span>
                  </button>
                  <button onClick={() => onSuggestion('گوشیم رو بررسی کن')}>
                    <Icon name="activity" size={16} />
                    <span>بررسی گوشی</span>
                  </button>
                  <button onClick={() => onSuggestion('/model')}>
                    <Icon name="cpu" size={16} />
                    <span>مدلهای پاسخگو</span>
                  </button>
                </div>
              </div>
            )}
            {!loadingMessages && activeMission && messages.length === 0 && (
              <div className="message-row message-user">
                <div className="message-avatar user-avatar">ش</div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>شما</strong>
                    <span>{formatDate(activeMission.created_at)}</span>
                  </div>
                  <div className="message-text" dir="auto">
                    {activeMission.intent}
                  </div>
                </div>
              </div>
            )}
            {messages.map((message) => {
              if (message.role === 'tool') {
                return <ToolResultMessage key={message.id} message={message} />;
              }
              return (
              <div
                key={message.id}
                className={`message-row ${
                  message.role === 'user' ? 'message-user' : 'message-assistant'
                }`}
              >
                <div className={`message-avatar ${
                  message.role === 'user' ? 'user-avatar' : 'assistant-avatar'
                }`}>
                  {message.role === 'user' ? 'ش' : (
                    <Icon name="sparkles" size={16} />
                  )}
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>{message.role === 'user' ? 'شما' : 'XGPT'}</strong>
                    <span>{formatDate(message.created_at)}</span>
                    {message.role === 'assistant' && (
                      <>
                        <button
                          className="message-action"
                          aria-label={
                            copiedMessageId === message.id
                              ? 'پاسخ کپی شد'
                              : 'کپی پاسخ در کلیپ‌بورد'
                          }
                          onClick={() => void copyMessage(message.content, message.id)}
                        >
                          <Icon
                            name={
                              copiedMessageId === message.id ? 'check' : 'copy'
                            }
                            size={15}
                          />
                        </button>
                        <button
                          className="message-action"
                          aria-label="خواندن پاسخ با صدای دستگاه"
                          onClick={() =>
                            onSpeak(
                              message.content,
                              activeMission?.language ?? 'fa'
                            )
                        }
                        >
                          <Icon name="volume" size={15} />
                        </button>
                      </>
                    )}
                  </div>
                  <div className="message-text" dir="auto">
                    {message.content}
                  </div>
                </div>
              </div>
              );
            })}
            {approval &&
              (memoryProposal ? (
                <MemoryProposalCard
                  approval={approval}
                  proposal={memoryProposal}
                  busy={approvalBusy}
                  onApprove={onApproveApproval}
                  onDeny={onDenyApproval}
                />
              ) : (
                <ApprovalRequestCard
                  approval={approval}
                  busy={approvalBusy}
                  onApprove={onApproveApproval}
                  onDeny={onDenyApproval}
                />
              ))}
            {!!(thinkingSummary || liveReasoning) && (
              <details className="reasoning-card" open={Boolean(hasActiveTask)}>
                <summary>
                  <Icon name="sparkles" size={15} />
                  <span>{thinkingSummary ? 'خلاصهٔ فکر مدل' : 'فرایند فکر مدل'}</span>
                  {hasActiveTask && <span className="streaming-dot" />}
                </summary>
                <div className="reasoning-text" dir="auto">
                  {thinkingSummary || visibleReasoning}
                  {hasActiveTask && !thinkingSummary && <span className="typing-cursor" />}
                </div>
              </details>
            )}
            {!!liveText && (
              <div className="message-row message-assistant message-streaming">
                <div className="message-avatar assistant-avatar">
                  <Icon name="sparkles" size={16} />
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>XGPT</strong>
                    <span>
                      <span className="streaming-dot" />
                      دریافت واقعی از ارائه‌دهنده
                    </span>
                  </div>
                  <div className="message-text" dir="auto">
                    {visibleLive}<span className="typing-cursor" />
                  </div>
                </div>
              </div>
            )}
            {activeMission?.plan && <PlanPreview plan={activeMission.plan} />}
            {activeMission?.failure_reason &&
            TERMINAL_MISSION_STATES.has(activeMission.status) &&
            activeMission.status !== 'completed' && (
              <div className="mission-outcome mission-outcome-warning">
                <Icon name="alert" size={18} />
                <div>
                  <strong>{currentStatus?.label}</strong>
                  <p dir="auto">{activeMission.failure_reason}</p>
                  <button
                    type="button"
                    className="button button-quiet button-compact"
                    onClick={() => onRetry(activeMission)}
                    disabled={submitting}
                  >
                    <Icon name="refresh" size={14} />
                    {submitting ? 'در حال ارسال…' : 'تلاش دوباره با همان متن'}
                  </button>
                </div>
              </div>
            )}
            {!loadingMessages &&
            activeMission?.status === 'completed' &&
            !messages.length &&
            activeMission.result && (
              <div className="message-row message-assistant">
                <div className="message-avatar assistant-avatar">
                  <Icon name="sparkles" size={16} />
                </div>
                <div className="message-bubble">
                  <div className="message-meta">
                    <strong>XGPT</strong>
                    <span>پاسخ آماده</span>
                    <button
                      className="message-action"
                      aria-label="کپی پاسخ در کلیپ‌بورد"
                      onClick={() =>
                        void copyMessage(activeMission.result ?? '', activeMission.id)
                    }
                    >
                      <Icon
                        name={copiedMessageId === activeMission.id ? 'check' : 'copy'}
                        size={15}
                      />
                    </button>
                    <button
                      className="message-action"
                      aria-label="خواندن پاسخ با صدای دستگاه"
                      onClick={() =>
                        onSpeak(activeMission.result ?? '', activeMission.language)
                    }
                    >
                      <Icon name="volume" size={15} />
                    </button>
                  </div>
                  <div className="message-text" dir="auto">
                    {activeMission.result}
                  </div>
                </div>
              </div>
            )}
            {activeMission?.mode !== 'plan' &&
            hasActiveTask &&
            lastActivity && (
              <div className="timeline-note" role="status">
                <Icon name="activity" size={15} />
                {lastActivity.message}
              </div>
            )}
            {activeMission?.mode !== 'plan' &&
            hasActiveTask &&
            !liveText && (
              <ThinkingIndicator
                events={events}
                active={Boolean(hasActiveTask)}
                reducedMotion={reducedMotion}
              />
            )}
          </div>

          {showJump && (
            <button type="button" className="jump-latest" onClick={jumpToLatest}>
              <Icon name="arrow" size={15} /> آخرین پیام‌ها
            </button>
          )}

          {/* Animated divider */}
          <div style={{
            height: 1,
            margin: "8px 0",
            background: "linear-gradient(90deg, transparent, var(--brand-primary), transparent)",
            opacity: 0.5
          }} />

          <div className="composer-area">
            <div className="composer-mode-row">
              <div className="mode-switch" role="group" aria-label="شیوهٔ درخواست">
                <button
                  className={mode === 'assistant' ? 'mode-active' : ''}
                  onClick={() => setMode('assistant')}
                  type="button"
                >
                  <Icon name="messages" size={15} />
                  پاسخ
                </button>
                <button
                  className={mode === 'plan' ? 'mode-active' : ''}
                  onClick={() => setMode('plan')}
                  type="button"
                >
                  <Icon name="tasks" size={15} />
                  طرح امن
                </button>
              </div>
              <label className="memory-toggle">
                <input
                  type="checkbox"
                  checked={useMemory}
                  onChange={(event) =>
                    setUseMemory(event.target.checked)
                  }
                />
                <span className="toggle-track" />
                <span>استفاده از حافظه</span>
              </label>
            </div>
            {useMemory && (
              <div className="memory-consent-note">
                <Icon name="memory" size={13} />
                موارد ذخیره‌شده ممکن است همراه درخواست به ارائه‌دهندهٔ تنظیم‌شده ارسال شوند.
              </div>
            )}
            <form
              className="composer-form"
              onSubmit={(event) => {
                event.preventDefault();
                onSend();
              }}
            >
              <textarea
                ref={composerRef}
                className="composer-input"
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={keyHandler}
                maxLength={20_000}
                rows={2}
                placeholder={
                  mode === 'plan'
                    ? 'هدف را بنویسید؛ طرح فقط برای بازبینی ساخته می‌شود…'
                    : 'پیامتان را بنویسید…'
                }
                aria-label="متن درخواست"
                dir="auto"
                enterKeyHint={mode === 'plan' ? 'done' : 'send'}
                autoCapitalize="sentences"
              />
              <div className="composer-controls">
                <div className="composer-left-actions">
                  <button
                    className={`icon-button voice-button${listening ? ' voice-active' : ''}`}
                    type="button"
                    onClick={listening ? onStopVoice : onVoice}
                    aria-label={listening ? 'توقف ورودی صوتی' : 'ورودی صوتی'}
                    title="ورودی گفتار؛ پس از تأیید شما"
                  >
                    <Icon name={listening ? 'stop' : 'mic'} size={18} />
                  </button>
                </div>
                <div className="composer-right-actions">
                  {input.length >= 18_000 && (
                    <span className="char-count" dir="ltr">
                      {input.length}/20k
                    </span>
                  )}
                  {hasActiveTask && activeMission && (
                    <button
                      className="button button-quiet button-cancel"
                      type="button"
                      onClick={() => onCancel(activeMission)}
                    >
                      <Icon name="stop" size={15} />
                      لغو ماموریت
                    </button>
                  )}
                  <button
                    className="button button-send"
                    type="submit"
                    disabled={!input.trim() || submitting}
                    aria-label="ارسال پیام"
                  >
                    {submitting ? (
                      <span className="spinner spinner-small" />
                    ) : (
                      <>
                        <Icon name="send" size={17} />
                        <span>ارسال</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>
            <div className="composer-disclaimer">
              پاسخ مدل مستقل از نظر صحت محتوا راستی‌آزمایی نمی‌شود. هیچ فرمانی از چت اجرا نمی‌شود.
            </div>
          </div>
        </section>
      </div>

    </div>
  );
}

export function MissionsView({
  missions,
  total,
  selected,
  events,
  onSelect,
  onCancel,
  onDelete,
  onApprove,
  onResume,
  onRetry,
  onOpenGateway,
  approving,
  retrying,
  telemetry = null,
  runtimeHealth = null,
}: {
  missions: Mission[];
  total: number;
  selected: Mission | null;
  events: MissionEvent[];
  telemetry?: MissionTelemetry | null;
  runtimeHealth?: RuntimeTelemetryHealth | null;
  onSelect: (mission: Mission) => void;
  onCancel: (mission: Mission) => void;
  onDelete: (mission: Mission) => void;
  onApprove: (mission: Mission) => void;
  onResume: (mission: Mission) => void;
  onRetry: (mission: Mission) => void;
  onOpenGateway: () => void;
  approving: boolean;
  retrying: boolean;
}) {
  const [filter, setFilter] = useState<'all' | 'active' | 'done'>('all');
  const [query, setQuery] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const selectedState = selected ? missionState(selected.status) : null;
  const selectedIsActive =
    selected && !TERMINAL_MISSION_STATES.has(selected.status);
  const activeCount = missions.filter((mission) => ACTIVE_MISSION_STATES.has(mission.status)).length;
  const doneCount = missions.length - activeCount;
  const visibleMissions = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return missions.filter((mission) => {
      if (filter === 'active' && !ACTIVE_MISSION_STATES.has(mission.status)) return false;
      if (filter === 'done' && ACTIVE_MISSION_STATES.has(mission.status)) return false;
      if (!needle) return true;
      return `${mission.title} ${mission.intent} ${mission.result ?? ''} ${mission.failure_reason ?? ''}`
        .toLowerCase()
        .includes(needle);
    });
  }, [missions, filter, query]);
  const openMission = (mission: Mission) => {
    onSelect(mission);
    setDetailOpen(true);
  };
  return (
    <div className="screen-wrap">
      <SectionHeading
        eyebrow="صف کار"
        title="ماموریت‌ها"
        description="وضعیت، رویداد و نتیجه‌ای که Core واقعاً ثبت کرده است."
        trailing={
          <span className="count-chip">
            <Icon name="tasks" size={15} />
            {missions.length} از {total} مورد
          </span>
        }
      />
      <div className="mission-toolbar">
        <Tabs
          ariaLabel="فیلتر ماموریت‌ها"
          value={filter}
          onChange={(next) => setFilter(next as typeof filter)}
          items={[
            { id: 'all', label: 'همه', count: missions.length },
            { id: 'active', label: 'در جریان', count: activeCount, tone: activeCount ? 'warning' : undefined },
            { id: 'done', label: 'پایان‌یافته', count: doneCount },
          ]}
        />
        <label className="mission-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجو در درخواست، نتیجه یا خطا…"
            aria-label="جستجوی ماموریت"
          />
        </label>
      </div>
      {missions.length === 0 ? (
        <div className="empty-panel">
          <div className="empty-icon">
            <Icon name="tasks" size={24} />
          </div>
          <h2>هنوز کاری ثبت نشده</h2>
          <p>
            از صفحهٔ دستیار یک درخواست بفرستید یا یک طرح بازبینی‌پذیر بسازید.
          </p>
        </div>
      ) : (
        <div className="mission-board">
          <div className="mission-board-list">
            <div className="list-heading">
              <span>
                {filter === 'active'
                  ? 'ماموریت‌های در جریان'
                  : filter === 'done'
                    ? 'ماموریت‌های پایان‌یافته'
                    : 'همهٔ ماموریت‌ها'}
              </span>
              <span>
                {visibleMissions.length}
                {total > missions.length ? ` از ${total}` : ''}
              </span>
            </div>
            {visibleMissions.length === 0 ? (
              <div className="mission-empty-inline">
                <Icon name="search" size={20} />
                <strong>ماموریتی با این فیلتر پیدا نشد</strong>
                <p>عبارت جستجو را کوتاه‌تر کنید یا فیلتر را به «همه» برگردانید.</p>
              </div>
            ) : (
              visibleMissions.map((mission) => (
                <MissionCard
                  key={mission.id}
                  mission={mission}
                  selected={mission.id === selected?.id}
                  onSelect={openMission}
                />
              ))
            )}
          </div>
          {detailOpen && (
            <button
              type="button"
              className="mission-detail-backdrop"
              aria-label="بستن جزئیات"
              onClick={() => setDetailOpen(false)}
            />
          )}
          <div className={`mission-detail-panel${detailOpen ? ' mission-detail-open' : ''}`}>
            {!selected ? (
              <div className="detail-empty">
                یک ماموریت را برای دیدن جزئیات انتخاب کنید.
              </div>
            ) : (
              <>
                <div className="detail-head">
                  <div>
                    <div className="eyebrow">جزئیات ماموریت</div>
                    <h2 dir="auto">
                      {selected.title || shorten(selected.intent, 70)}
                    </h2>
                  </div>
                  <div className="detail-head-actions">
                    <StatusBadge
                      label={selectedState?.label ?? 'نامشخص'}
                      tone={selectedState?.tone ?? 'neutral'}
                    />
                    <button
                      type="button"
                      className="icon-button mission-detail-close"
                      aria-label="بستن جزئیات"
                      onClick={() => setDetailOpen(false)}
                    >
                      <Icon name="close" size={17} />
                    </button>
                  </div>
                </div>
                <div className="detail-meta-row">
                  <span>
                    <Icon name="clock" size={14} />
                    ایجاد {formatDate(selected.created_at)}
                  </span>
                  <span>
                    <Icon name="refresh" size={14} />
                    به‌روزرسانی {formatDate(selected.updated_at)}
                  </span>
                </div>
                <div className="detail-section">
                  <div className="detail-label">درخواست</div>
                  <p className="detail-intent" dir="auto">
                    {selected.intent}
                  </p>
                </div>
                <MissionTelemetryPanel telemetry={telemetry} runtimeHealth={runtimeHealth} />
                {selected.failure_reason && (
                  <div className="mission-outcome mission-outcome-warning">
                    <Icon name="alert" size={18} />
                    <div>
                      <strong>{selectedState?.label}</strong>
                      <p dir="auto">{selected.failure_reason}</p>
                    </div>
                  </div>
                )}
                {selected.status === 'awaiting_review' && (
                  <div className="mission-approval-inline">
                    <span className="mission-approval-icon">
                      <Icon name="lock" size={18} />
                    </span>
                    <div>
                      <strong>این ماموریت منتظر تأیید شماست</strong>
                      <p>
                        تغییر پیشنهادی تا تأیید تک‌مصرف اجرا نمی‌شود. تأیید فقط برای
                        همین ماموریت و همین پارامترها معتبر است.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={approving}
                      onClick={() => onApprove(selected)}
                    >
                      {approving ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <Icon name="check" size={15} />
                      )}
                      {approving ? 'در حال اجرا…' : 'تأیید و اجرا'}
                    </button>
                  </div>
                )}
                {selected.status === 'interrupted' && (
                  <div className="mission-approval-inline">
                    <span className="mission-approval-icon">
                      <Icon name="refresh" size={18} />
                    </span>
                    <div>
                      <strong>این ماموریت توسط توقف Runtime قطع شد</strong>
                      <p>
                        هیچ نتیجهای خودکار دوباره اجرا نمیشود. با «ادامهٔ صریح»،
                        ماموریت تازهای با همان درخواست آغاز میشود و ماموریت قطعشده
                        برای بایگانی باقی میماند.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="button button-primary"
                      onClick={() => onResume(selected)}
                    >
                      <Icon name="refresh" size={15} />
                      ادامهٔ صریح
                    </button>
                  </div>
                )}
                {selected.result && (
                  <div className="detail-section">
                    <div className="detail-label">پاسخ ثبت‌شده</div>
                    <div className="detail-result" dir="auto">
                      {selected.result}
                    </div>
                  </div>
                )}
                {selected.plan && <PlanPreview plan={selected.plan} />}
                {(selected.provider_id || selected.model_id) && (
                  <div className="detail-technical">
                    <span>ارائه‌دهنده</span>
                    <code dir="ltr">
                      {selected.provider_id ?? '—'}
                    </code>
                    <span>مدل</span>
                    <code dir="ltr">
                      {selected.model_id ?? '—'}
                    </code>
                  </div>
                )}
                {!!events.length && (
                  <div className="detail-section">
                    <div className="detail-label">رویدادهای زنده</div>
                    <div className="event-list">
                      {events.slice(-8).map((event) => (
                        <div
                          className="event-row"
                          key={event.id}
                        >
                          <span className="event-line" />
                          <div>
                            <strong>{event.message}</strong>
                            <small>{formatDate(event.created_at)}</small>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                <div className="detail-actions">
                  {selected.status === 'blocked_provider' && (
                    <button
                      type="button"
                      className="button button-quiet"
                      onClick={onOpenGateway}
                    >
                      <Icon name="settings" size={16} />
                      بررسی تنظیمات مدل
                    </button>
                  )}
                  {RETRYABLE_MISSION_STATES.has(selected.status) && (
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={retrying}
                      onClick={() => onRetry(selected)}
                    >
                      {retrying ? (
                        <span className="spinner spinner-small" />
                      ) : (
                        <Icon name="refresh" size={16} />
                      )}
                      {retrying ? 'در حال ارسال…' : 'تلاش دوباره'}
                    </button>
                  )}
                  {selectedIsActive && (
                    <button
                      className="button button-quiet"
                      onClick={() => onCancel(selected)}
                    >
                      <Icon name="stop" size={16} />
                      لغو ماموریت
                    </button>
                  )}
                  <button
                    className="button button-danger-quiet"
                    onClick={() => onDelete(selected)}
                  >
                    <Icon name="trash" size={16} />
                    حذف تاریخچه
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
