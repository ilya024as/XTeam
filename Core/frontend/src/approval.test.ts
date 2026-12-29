import { describe, expect, it } from 'vitest';
import { approvalReply, deriveInChatApproval, needsApprovalAttention } from './approval';
import type { Mission, MissionEvent, RegisteredAction } from './api';

const mission = (status: Mission['status'] = 'awaiting_review'): Mission => ({
  id: 'm-1',
  conversation_id: 'c-1',
  title: 'test',
  intent: 'test',
  mode: 'assistant',
  status,
  language: 'fa',
  task_kind: 'chat',
  provider_id: null,
  model_id: null,
  result: null,
  failure_reason: null,
  plan: null,
  understanding: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
});

const event = (eventType: string, data: Record<string, unknown>): MissionEvent => ({
  id: 7,
  mission_id: 'm-1',
  event_type: eventType,
  message: 'pending',
  data,
  created_at: '2026-01-01T00:00:00Z',
});

const actions: RegisteredAction[] = [
  {
    id: 'terminal.profile.apply',
    description: 'Apply a terminal profile',
    risk: 'HIGH',
    requires_approval: true,
    model_callable: false,
  },
];

describe('approval replies typed in chat', () => {
  it('recognizes explicit Persian and English confirmations', () => {
    for (const text of ['بله', 'بله، اجرا شود', 'تأیید میکنم', 'اجرا کن', 'ادامه بده', 'yes', 'approve']) {
      expect(approvalReply(text)).toBe('approve');
    }
  });

  it('recognizes explicit rejection without treating it as a new request', () => {
    for (const text of ['نه', 'خیر', 'رد شد', 'لغو کن', 'no', 'cancel']) {
      expect(approvalReply(text)).toBe('deny');
    }
  });

  it('does not consume an unrelated sentence', () => {
    expect(approvalReply('یک شعر کوتاه بنویس')).toBeNull();
    expect(approvalReply('وضعیت گوشیم چطوره؟')).toBeNull();
    expect(approvalReply('')).toBeNull();
  });
});

describe('in-chat approval derivation', () => {
  it('renders an autopilot approval with action, risk and bounded params', () => {
    const approval = deriveInChatApproval(
      mission(),
      [
        event('autopilot_awaiting_approval', {
          approval_id: 'approval-1',
          action_id: 'terminal.profile.apply',
          params: { profile_id: 'zsh', note: 'x'.repeat(500) },
          evidence: { verified: false },
        }),
      ],
      actions,
    );

    expect(approval).not.toBeNull();
    expect(approval?.approvalId).toBe('approval-1');
    expect(approval?.actionId).toBe('terminal.profile.apply');
    expect(approval?.source).toBe('autopilot');
    expect(approval?.risk).toBe('HIGH');
    expect(approval?.paramsSummary).toContain('profile_id=zsh');
    expect(approval?.paramsSummary.length).toBeLessThan(160);
  });

  it('renders a model tool approval and prefers its command', () => {
    const approval = deriveInChatApproval(
      mission(),
      [
        event('mission_awaiting_approval', {
          approval_id: 'approval-2',
          action_id: 'termux.shell.exec',
          command: 'ls > out.txt',
          params: { command: 'ls > out.txt' },
        }),
      ],
      actions,
    );

    expect(approval?.source).toBe('tool');
    expect(approval?.command).toBe('ls > out.txt');
    expect(approval?.approvalId).toBe('approval-2');
  });

  it('treats Core pending_tool as authoritative over a stale event', () => {
    const stale = event('mission_awaiting_approval', {
      approval_id: 'stale-approval',
      action_id: 'termux.shell.exec',
      command: 'old-command',
      params: { command: 'old-command' },
    });
    const live = deriveInChatApproval(
      {
        ...mission(),
        pending_tool: {
          approval_id: 'live-approval',
          action_id: 'terminal.profile.apply',
          call_id: 'call-live',
          params: { profile: 'zsh' },
          approval_status: 'PENDING',
          expires_at: '2026-01-02T00:00:00Z',
          source: 'autopilot',
        },
      },
      [stale],
      actions,
    );

    expect(live?.approvalId).toBe('live-approval');
    expect(live?.source).toBe('autopilot');
    expect(live?.paramsSummary).toContain('profile=zsh');
  });

  it('hides a stale card when Core reports no live approval', () => {
    const stale = event('mission_awaiting_approval', {
      approval_id: 'stale-approval',
      action_id: 'termux.shell.exec',
      params: { command: 'ls > out.txt' },
    });
    expect(
      deriveInChatApproval({ ...mission(), pending_tool: null }, [stale], actions),
    ).toBeNull();
    expect(
      deriveInChatApproval(
        {
          ...mission(),
          pending_tool: {
            approval_id: 'expired-approval',
            action_id: 'termux.shell.exec',
            call_id: 'call-expired',
            params: { command: 'ls > out.txt' },
            approval_status: 'EXPIRED',
            expires_at: '2020-01-01T00:00:00Z',
            source: 'tool',
          },
        },
        [stale],
        actions,
      ),
    ).toBeNull();
  });

  it('ignores unrelated events and non-awaiting missions', () => {
    expect(
      deriveInChatApproval(
        mission(),
        [event('tool_call', { approval_id: 'a', action_id: 'termux.shell.exec' })],
        actions,
      ),
    ).toBeNull();
    expect(
      deriveInChatApproval(
        mission('running'),
        [
          event('mission_awaiting_approval', {
            approval_id: 'a',
            action_id: 'termux.shell.exec',
          }),
        ],
        actions,
      ),
    ).toBeNull();
    expect(
      deriveInChatApproval(
        mission(),
        [event('mission_awaiting_approval', { action_id: 'termux.shell.exec' })],
        actions,
      ),
    ).toBeNull();
  });
});

describe('approval details the user needs before deciding', () => {
  it('carries the action description and the Core expiry into the card', () => {
    const approval = deriveInChatApproval(
      {
        ...mission(),
        pending_tool: {
          approval_id: 'approval-3',
          action_id: 'terminal.profile.apply',
          call_id: 'call-3',
          params: { profile: 'zsh' },
          approval_status: 'PENDING',
          expires_at: '2026-01-02T00:00:00Z',
          source: 'tool',
        },
      },
      [],
      actions,
    );

    expect(approval?.description).toBe('Apply a terminal profile');
    expect(approval?.expiresAt).toBe('2026-01-02T00:00:00Z');
  });

  it('never truncates the command the user is being asked to approve', () => {
    const long = `find /sdcard -name "*.txt" ${'-exec sha256sum {} \\; '.repeat(20)}`;
    const approval = deriveInChatApproval(
      {
        ...mission(),
        pending_tool: {
          approval_id: 'approval-4',
          action_id: 'termux.shell.exec',
          call_id: 'call-4',
          params: { command: long },
          approval_status: 'PENDING',
          expires_at: null,
          source: 'tool',
        },
      },
      [],
      actions,
    );

    expect(long.length).toBeGreaterThan(300);
    expect(approval?.command).toBe(long);
  });

  it('reports no expiry when only a durable event is available', () => {
    const approval = deriveInChatApproval(
      mission(),
      [
        event('mission_awaiting_approval', {
          approval_id: 'approval-5',
          action_id: 'termux.shell.exec',
          params: { command: 'ls' },
        }),
      ],
      actions,
    );

    expect(approval?.expiresAt).toBeNull();
    expect(approval?.description).toBe('');
  });
});

describe('approval attention', () => {
  it('lights up only the chat destination while a decision is pending', () => {
    const pending = deriveInChatApproval(
      mission(),
      [event('mission_awaiting_approval', { approval_id: 'a1', action_id: 'termux.shell.exec', params: { command: 'ls' } })],
      actions,
    );
    expect(pending).not.toBeNull();
    expect(needsApprovalAttention('assistant', pending)).toBe(true);
    expect(needsApprovalAttention('system', pending)).toBe(false);
    expect(needsApprovalAttention('assistant', null)).toBe(false);
  });
});
