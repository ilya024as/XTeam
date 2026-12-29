import type { Mission, MissionEvent, PendingTool, RegisteredAction } from './api';

export type InChatApproval = {
  approvalId: string;
  actionId: string;
  /** Human description of the action, from the registered catalogue. */
  description: string;
  command: string;
  params: Record<string, unknown>;
  paramsSummary: string;
  risk: string;
  /** When Core stops honouring this approval; null when it does not say. */
  expiresAt: string | null;
  source: 'tool' | 'autopilot';
};

const APPROVAL_EVENTS = new Set([
  'mission_awaiting_approval',
  'autopilot_awaiting_approval',
]);

const LIVE_APPROVAL_STATUSES = new Set(['PENDING', 'APPROVED']);

const APPROVE_REPLY = /^(بله|باله|آره|اره|تایید|تأیید|اوکی|ok|okay|yes|confirm|approve|اجرا|اعمال|ادامه|انجام)([\s،,.!؟?]+|$)/i;
const APPROVE_PHRASE = /^(اجرا|اعمال|ادامه|انجام)\s+(شود|کن|بده|ده)/i;
const DENY_REPLY = /^(خیر|نخیر|نه|رد|لغو|انصراف|no|cancel|deny|reject)([\s،,.!؟?]+|$)/i;

/**
 * A destination should draw attention when the owner's decision is the only
 * thing blocking work. Chat is where the approval card lives, so that is the
 * one place a waiting decision may light up.
 */
export function needsApprovalAttention(
  view: string,
  pending: InChatApproval | null,
): boolean {
  return view === 'assistant' && pending !== null;
}

/**
 * Classify a short chat reply to a live approval card. Only an explicit reply
 * is consumed; an unrelated sentence must still start a new request so the
 * pending operation is never silently replaced.
 */
export function approvalReply(text: string): 'approve' | 'deny' | null {
  const normalized = text.trim().replace(/\s+/g, ' ');
  if (!normalized) return null;
  if (APPROVE_REPLY.test(normalized) || APPROVE_PHRASE.test(normalized)) return 'approve';
  if (DENY_REPLY.test(normalized)) return 'deny';
  return null;
}

function shortenText(value: string, limit: number): string {
  return value.length > limit ? `${value.slice(0, 3)}…${value.slice(-limit + 3)}` : value;
}

function makeApproval(
  approvalId: string,
  actionId: string,
  params: Record<string, unknown>,
  source: 'tool' | 'autopilot',
  actions: RegisteredAction[],
  expiresAt: string | null = null,
): InChatApproval {
  const commandValue = params.command;
  const command = typeof commandValue === 'string' && commandValue ? commandValue : '';
  const summary = Object.entries(params)
    .slice(0, 3)
    .map(([key, value]) => {
      const text = typeof value === 'string' ? value : JSON.stringify(value) ?? '';
      return `${key}=${shortenText(text, 60)}`;
    })
    .join(' · ');
  const action = actions.find((item) => item.id === actionId);
  return {
    approvalId,
    actionId,
    description: action?.description ?? '',
    // The approval card must show what will actually run, so the command is
    // kept whole; the card's <pre> scrolls instead of truncating.
    command,
    params,
    paramsSummary: summary,
    risk: action?.risk ?? '',
    expiresAt,
    source,
  };
}

function fromCorePendingTool(
  pending: PendingTool | null | undefined,
  actions: RegisteredAction[],
): InChatApproval | null {
  if (!pending || !LIVE_APPROVAL_STATUSES.has(pending.approval_status)) return null;
  if (!pending.approval_id || !pending.action_id) return null;
  const params =
    pending.params && typeof pending.params === 'object'
      ? pending.params
      : {};
  return makeApproval(
    pending.approval_id,
    pending.action_id,
    params,
    pending.source === 'autopilot' ? 'autopilot' : 'tool',
    actions,
    pending.expires_at ?? null,
  );
}

/**
 * Derive the in-chat approval card. Core's live pending_tool is authoritative;
 * durable events are only a compatibility fallback for older backend payloads.
 */
export function deriveInChatApproval(
  mission: Mission | null,
  events: MissionEvent[],
  actions: RegisteredAction[],
): InChatApproval | null {
  if (!mission || mission.status !== 'awaiting_review') return null;
  if (mission.pending_tool !== undefined) {
    return fromCorePendingTool(mission.pending_tool, actions);
  }
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    if (!APPROVAL_EVENTS.has(event.event_type)) continue;
    const data = event.data;
    const approvalId = data.approval_id;
    const actionId = data.action_id;
    if (typeof approvalId !== 'string' || !approvalId) continue;
    if (typeof actionId !== 'string' || !actionId) continue;
    const params =
      data.params && typeof data.params === 'object'
        ? (data.params as Record<string, unknown>)
        : {};
    return makeApproval(
      approvalId,
      actionId,
      params,
      event.event_type === 'autopilot_awaiting_approval' ? 'autopilot' : 'tool',
      actions,
    );
  }
  return null;
}
