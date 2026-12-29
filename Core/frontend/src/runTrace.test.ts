import { describe, expect, it } from 'vitest';
import type { MissionEvent } from './api';
import {
  formatElapsed,
  runTraceRows,
  traceElapsedMs,
  traceStages,
  traceTone,
} from './runTrace';

function event(overrides: Partial<MissionEvent>): MissionEvent {
  return {
    id: 1,
    mission_id: 'm1',
    event_type: 'tool_result',
    message: '',
    data: {},
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  } as MissionEvent;
}

describe('runTrace', () => {
  it('renders tool steps with command, exit code and duration', () => {
    const rows = runTraceRows([
      event({
        id: 1,
        event_type: 'tool_call',
        data: { action_id: 'termux.shell.exec', command: 'git status --short' },
      }),
      event({
        id: 2,
        event_type: 'tool_result',
        data: {
          action_id: 'termux.shell.exec',
          status: 'executed',
          command: 'git status --short',
          exit_code: 0,
          duration_ms: 142,
        },
      }),
    ]);
    expect(rows).toHaveLength(2);
    expect(rows[0].label).toBe('git status --short');
    expect(rows[1].tone).toBe('success');
    expect(rows[1].meta).toContain('142ms');
    expect(rows[1].meta).toContain('exit 0');
  });

  it('hides streamed answer text but keeps reasoning steps', () => {
    const rows = runTraceRows([
      event({ id: 1, event_type: 'assistant_delta', data: { text: 'سلام' } }),
      event({ id: 2, event_type: 'assistant_reasoning', data: { text: 'بررسی' } }),
    ]);
    expect(rows).toHaveLength(1);
    expect(rows[0].kind).toBe('thinking');
    expect(rows[0].label).toBe('فرایند فکر مدل');
  });

  it('marks failures and denials as danger', () => {
    expect(
      traceTone(event({ event_type: 'tool_result', data: { status: 'denied' } })),
    ).toBe('danger');
    expect(
      traceTone(event({ event_type: 'provider_failed', data: { kind: 'timeout' } })),
    ).toBe('danger');
    expect(
      traceTone(event({ event_type: 'mission_awaiting_approval', data: {} })),
    ).toBe('warning');
  });

  it('lights only the stages the engine actually reached', () => {
    const rows = runTraceRows([
      event({ id: 1, event_type: 'intent_classified' }),
      event({ id: 2, event_type: 'model_selected' }),
    ]);
    const live = traceStages(rows, true);
    expect(live.find((s) => s.id === 'intent')?.state).toBe('done');
    expect(live.find((s) => s.id === 'model')?.state).toBe('active');
    expect(live.find((s) => s.id === 'tool')?.state).toBe('pending');
    const finished = traceStages(rows, false);
    expect(finished.find((s) => s.id === 'model')?.state).toBe('done');
    expect(traceStages([], true)[0].state).toBe('active');
    expect(traceStages([], false)[0].state).toBe('pending');
  });

  it('measures real elapsed time and formats it in Persian', () => {
    const rows = runTraceRows([
      event({ id: 1, created_at: '2026-01-01T00:00:00Z' }),
      event({ id: 2, created_at: '2026-01-01T00:01:05Z' }),
    ]);
    expect(traceElapsedMs(rows)).toBe(65000);
    expect(traceElapsedMs(rows.slice(0, 1))).toBeNull();
    expect(formatElapsed(65000)).toContain('دقیقه');
    expect(formatElapsed(400)).toContain('میلی‌ثانیه');
    expect(formatElapsed(5000)).toContain('ثانیه');
  });

  it('shows the human reason for intent and memory rows', () => {
    const rows = runTraceRows([
      event({
        id: 1,
        event_type: 'intent_classified',
        data: { language: 'fa', task_kind: 'chat' },
      }),
      event({
        id: 2,
        event_type: 'intent_recognized',
        data: { rationale: ['چون کاربر سؤال عمومی پرسید'], plan: [{ title: 'پاسخ' }] },
      }),
      event({
        id: 3,
        event_type: 'memory_retrieved',
        data: { memory_ids: ['a', 'b'], conflicts: ['x'], duration_ms: 12 },
      }),
    ]);
    // intent_classified is dropped once intent_recognized proves the same
    expect(rows.map((r) => r.kind)).toEqual(['intent', 'memory']);
    expect(rows[0].detail).toContain('سؤال عمومی');
    expect(rows[1].detail).toContain('۲ خاطرهٔ مرتبط'.replace('۲', '2'));
    expect(rows[1].detail).toContain('تعارض');
  });

  it('maps autopilot and post-tool provider events instead of raw other', () => {
    const rows = runTraceRows([
      event({ id: 1, event_type: 'autopilot_started' }),
      event({ id: 2, event_type: 'provider_failed_after_tool' }),
      event({ id: 3, event_type: 'provider_call_skipped' }),
    ]);
    expect(rows.map((r) => r.kind)).toEqual(['mission', 'provider', 'provider']);
    expect(rows.map((r) => r.tone)).toEqual(['info', 'danger', 'warning']);
  });

  it('bounds the list to the newest rows', () => {
    const rows = runTraceRows(
      Array.from({ length: 20 }, (_, index) =>
        event({ id: index + 1, event_type: 'provider_succeeded' }),
      ),
      5,
    );
    expect(rows.map((row) => row.id)).toEqual([16, 17, 18, 19, 20]);
  });
});
