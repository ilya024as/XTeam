import type { MissionEvent } from './api';

/**
 * Live execution trace for the assistant tab.
 *
 * The dashboard must show what the engine is actually doing — intent, model
 * selection, provider calls, tool execution, approvals and verification — not
 * only the final answer. This module is pure so the ordering, labels and tone
 * are unit-tested without a browser.
 */

export type TraceKind =
  | 'intent'
  | 'memory'
  | 'thinking'
  | 'model'
  | 'provider'
  | 'tool'
  | 'result'
  | 'approval'
  | 'verify'
  | 'mission'
  | 'other';

export type TraceTone = 'info' | 'success' | 'warning' | 'danger';

export type TraceRow = {
  id: number;
  kind: TraceKind;
  label: string;
  detail: string;
  tone: TraceTone;
  meta: string[];
  at: string;
};

/** Events that only carry the streamed answer are rendered as text, not steps. */
const HIDDEN_EVENTS = new Set(['assistant_delta', 'request_received']);

const KIND_BY_EVENT: Record<string, TraceKind> = {
  intent_classified: 'intent',
  intent_recognized: 'intent',
  mode_auto_switched: 'intent',
  memory_retrieved: 'memory',
  assistant_reasoning: 'thinking',
  thinking_summary: 'thinking',
  model_selected: 'model',
  fallback_selected: 'model',
  route_skipped: 'model',
  model_probe_started: 'model',
  model_probe_completed: 'model',
  model_probe_failed: 'model',
  provider_request_started: 'provider',
  provider_succeeded: 'provider',
  provider_failed: 'provider',
  provider_retry: 'provider',
  provider_auth_failed: 'provider',
  provider_unavailable: 'provider',
  provider_failed_after_tool: 'provider',
  provider_call_skipped: 'provider',
  tool_call: 'tool',
  tool_result: 'result',
  tool_execution_failed: 'result',
  mission_awaiting_approval: 'approval',
  autopilot_awaiting_approval: 'approval',
  approval_applied: 'approval',
  mission_denied: 'approval',
  verification_started: 'verify',
  verification_passed: 'verify',
  verification_failed: 'verify',
  autopilot_started: 'mission',
  autopilot_handled: 'mission',
  mission_plan_ready: 'mission',
  mission_completed: 'mission',
  mission_failed: 'mission',
  mission_cancelled: 'mission',
  mission_needs_tool_execution: 'mission',
  mission_finalized_from_tool_evidence: 'mission',
};

const TOOL_STATUS_LABELS: Record<string, string> = {
  executed: 'اجرا شد',
  denied: 'رد شد',
  failed: 'ناموفق',
  invalid: 'ورودی نامعتبر',
  pending: 'در انتظار تأیید',
};

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function number(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function duration(ms: number | null): string | null {
  if (ms === null) return null;
  if (ms < 1000) return `${Math.max(1, Math.round(ms))}ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}s`;
}

function shortCommand(command: string, limit = 90): string {
  const single = command.replace(/\s+/g, ' ').trim();
  return single.length > limit ? `${single.slice(0, limit - 1)}…` : single;
}

export function traceKind(eventType: string): TraceKind {
  return KIND_BY_EVENT[eventType] ?? 'other';
}

export function traceTone(event: MissionEvent): TraceTone {
  const type = event.event_type;
  const status = text(event.data?.status);
  if (type === 'tool_result') {
    if (status === 'executed') return 'success';
    if (status === 'denied' || status === 'failed' || status === 'invalid') return 'danger';
    return 'info';
  }
  if (
    type === 'tool_execution_failed' ||
    type === 'provider_failed' ||
    type === 'provider_failed_after_tool' ||
    type === 'provider_auth_failed' ||
    type === 'provider_unavailable' ||
    type === 'mission_failed' ||
    type === 'mission_cancelled' ||
    type === 'verification_failed' ||
    type === 'model_probe_failed' ||
    type === 'mission_needs_tool_execution'
  ) {
    return 'danger';
  }
  if (
    type === 'provider_retry' ||
    type === 'provider_call_skipped' ||
    type === 'route_skipped' ||
    type === 'mission_awaiting_approval' ||
    type === 'autopilot_awaiting_approval' ||
    type === 'mission_denied'
  ) {
    return 'warning';
  }
  if (
    type === 'provider_succeeded' ||
    type === 'mission_completed' ||
    type === 'verification_passed' ||
    type === 'approval_applied' ||
    type === 'model_probe_completed' ||
    type === 'mission_finalized_from_tool_evidence'
  ) {
    return 'success';
  }
  return 'info';
}

function labelFor(event: MissionEvent): string {
  const data = event.data ?? {};
  switch (event.event_type) {
    case 'tool_call': {
      const command = text(data.command);
      return command ? shortCommand(command) : text(data.action_id, 'اجرای ابزار');
    }
    case 'tool_result':
    case 'tool_execution_failed': {
      const status = text(data.status, event.event_type === 'tool_execution_failed' ? 'failed' : '');
      return TOOL_STATUS_LABELS[status] ?? (status || 'نتیجهٔ ابزار');
    }
    case 'assistant_reasoning':
      return 'فرایند فکر مدل';
    case 'thinking_summary':
      return 'خلاصهٔ فکر مدل';
    case 'model_selected':
    case 'fallback_selected':
      return event.message || 'انتخاب مدل';
    default:
      return event.message || event.event_type;
  }
}

function metaFor(event: MissionEvent): string[] {
  const data = event.data ?? {};
  const meta: string[] = [];
  const ms = duration(number(data.duration_ms));
  if (ms) meta.push(ms);
  const exitCode = number(data.exit_code);
  if (exitCode !== null) meta.push(`exit ${exitCode}`);
  const action = text(data.action_id);
  if (action && event.event_type !== 'tool_call') meta.push(action);
  const model = text(data.model_id);
  if (model) meta.push(model);
  const provider = text(data.provider_id);
  if (provider) meta.push(provider);
  return meta;
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

/** Human one-liners for rows whose payload actually carries a reason. */
function intentDetail(data: Record<string, unknown>): string {
  const rationale = stringList(data.rationale)[0];
  if (rationale) return shortCommand(rationale, 160);
  const plan = data.plan;
  if (Array.isArray(plan) && plan.length > 0) {
    const first = plan[0] as Record<string, unknown>;
    const title = text(first?.title);
    if (title) return shortCommand(title, 160);
  }
  return '';
}

function memoryDetail(data: Record<string, unknown>): string {
  const ids = Array.isArray(data.memory_ids) ? data.memory_ids.length : 0;
  const conflicts = Array.isArray(data.conflicts) ? data.conflicts.length : 0;
  if (!ids && !conflicts) return '';
  const parts = [`${ids} خاطرهٔ مرتبط`];
  if (conflicts) parts.push(`${conflicts} تعارض`);
  return parts.join(' · ');
}

function detailFor(event: MissionEvent): string {
  const data = event.data ?? {};
  switch (event.event_type) {
    case 'tool_call': {
      const action = text(data.action_id);
      const command = text(data.command);
      if (command) return action;
      return action;
    }
    case 'tool_result':
    case 'tool_execution_failed': {
      const preview = text(data.preview);
      if (preview) return shortCommand(preview, 160);
      const target = text(data.target);
      if (target) return shortCommand(target, 120);
      const command = text(data.command);
      return command ? shortCommand(command) : '';
    }
    case 'assistant_reasoning':
      return shortCommand(text(data.text), 140);
    case 'thinking_summary':
      return shortCommand(text(data.summary), 200);
    case 'intent_recognized':
      return intentDetail(data);
    case 'memory_retrieved':
      return memoryDetail(data);
    case 'provider_failed':
    case 'provider_unavailable':
      return text(data.kind) || text(data.reason);
    case 'route_skipped':
      return text(data.route_key);
    default:
      // Skip the generic summary when it repeats the label.
      return '';
  }
}

/** Newest-last execution rows, bounded so a long run stays readable. */
export function runTraceRows(events: MissionEvent[], limit = 16): TraceRow[] {
  // intent_classified only restates what intent_recognized proves with the
  // label/rationale/plan; showing both is a duplicate row for the owner.
  const hasRecognizedIntent = events.some(
    (event) => event.event_type === 'intent_recognized',
  );
  // The summary is the human one-liner for the same reasoning; keeping the
  // raw chunk rows next to it would put the transcript back on screen.
  const hasThinkingSummary = events.some(
    (event) => event.event_type === 'thinking_summary',
  );
  const rows: TraceRow[] = [];
  for (const event of events) {
    if (HIDDEN_EVENTS.has(event.event_type)) continue;
    if (hasRecognizedIntent && event.event_type === 'intent_classified') continue;
    if (hasThinkingSummary && event.event_type === 'assistant_reasoning') continue;
    rows.push({
      id: Number(event.id) || rows.length,
      kind: traceKind(event.event_type),
      label: labelFor(event),
      detail: detailFor(event),
      tone: traceTone(event),
      meta: metaFor(event),
      at: event.created_at,
    });
  }
  return rows.slice(-Math.max(1, limit));
}

export type TraceStageState = 'done' | 'active' | 'pending';

export type TraceStage = {
  id: string;
  label: string;
  state: TraceStageState;
};

/** The pipeline the owner watches while a mission runs, in execution order. */
const TRACE_STAGES: Array<{ id: string; label: string; kinds: TraceKind[] }> = [
  { id: 'intent', label: 'درک نیت', kinds: ['intent'] },
  { id: 'memory', label: 'حافظه', kinds: ['memory'] },
  { id: 'model', label: 'انتخاب مدل', kinds: ['model', 'provider'] },
  { id: 'thinking', label: 'پردازش مدل', kinds: ['thinking'] },
  { id: 'tool', label: 'ابزارها', kinds: ['tool', 'approval'] },
  { id: 'verify', label: 'راستی‌آزمایی', kinds: ['verify'] },
  { id: 'result', label: 'نتیجه', kinds: ['result', 'mission'] },
];

/**
 * Stage progress derived only from real trace rows: a stage is never shown
 * done/active unless the engine actually emitted an event for it.
 */
export function traceStages(rows: TraceRow[], running: boolean): TraceStage[] {
  const present = new Set(rows.map((row) => row.kind));
  const stageHasRow = TRACE_STAGES.map((stage) =>
    stage.kinds.some((kind) => present.has(kind)),
  );
  const lastPresent = stageHasRow.lastIndexOf(true);
  return TRACE_STAGES.map((stage, index) => {
    if (!stageHasRow[index]) {
      return {
        id: stage.id,
        label: stage.label,
        state: running && lastPresent === -1 && index === 0 ? 'active' : 'pending',
      };
    }
    return {
      id: stage.id,
      label: stage.label,
      state: running && index === lastPresent ? 'active' : 'done',
    };
  });
}

/** Wall-clock span of the visible trace (first → last event), in ms. */
export function traceElapsedMs(rows: TraceRow[]): number | null {
  if (rows.length < 2) return null;
  const first = Date.parse(rows[0].at);
  const last = Date.parse(rows[rows.length - 1].at);
  if (Number.isNaN(first) || Number.isNaN(last) || last < first) return null;
  return last - first;
}

const FA_NUMBER = new Intl.NumberFormat('fa-IR');

/** Persian human duration for a millisecond span (speed readout). */
export function formatElapsed(ms: number): string {
  if (ms < 1000) return `${FA_NUMBER.format(Math.round(ms))} میلی‌ثانیه`;
  const totalSeconds = Math.round(ms / 1000);
  if (totalSeconds < 60) return `${FA_NUMBER.format(totalSeconds)} ثانیه`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return seconds
    ? `${FA_NUMBER.format(minutes)} دقیقه و ${FA_NUMBER.format(seconds)} ثانیه`
    : `${FA_NUMBER.format(minutes)} دقیقه`;
}

export function traceSummary(rows: TraceRow[]): { tools: number; failures: number } {
  return rows.reduce(
    (acc, row) => {
      if (row.kind === 'tool' || row.kind === 'result') acc.tools += 1;
      if (row.tone === 'danger') acc.failures += 1;
      return acc;
    },
    { tools: 0, failures: 0 },
  );
}
