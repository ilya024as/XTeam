// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MissionTelemetryPanel } from './MissionTelemetryPanel';
import type { MissionTelemetry, RuntimeTelemetryHealth } from './api';

const baseTelemetry = (overrides: Partial<MissionTelemetry> = {}): MissionTelemetry => ({
  mission_id: 'm-1',
  status: 'running',
  execution_status: 'RUNNING',
  stage: 'execute',
  stages: ['inspect', 'plan', 'execute'],
  timeline: [
    { id: 1, event_type: 'tool_result', message: 'فایل اصلی ویرایش شد', created_at: '2026-12-17T10:00:00Z' },
  ],
  agent: { status: 'RUNNING', stage: 'execute', provider_id: 'p', model_id: 'm' },
  model: {
    provider_id: 'p',
    model_id: 'm',
    selected_model_id: 'selected-model',
    actual_model_id: 'actual-model',
    retry_count: 2,
    fallback_used: true,
    fallback_reason: 'rate_limited',
  },
  usage: {
    prompt_tokens: 1200,
    completion_tokens: 300,
    total_tokens: 1500,
    context_length: 6000,
    context_utilization_pct: 20,
  },
  provider_health: {
    state: 'DEGRADED',
    route_count: 3,
    providers: [{ provider_id: 'p', model_id: 'm', state: 'OK' }],
  },
  approval: { pending: null, waiting: false },
  changes: {
    available: true,
    changed_files: [
      { path: 'app/main.py', status: 'modified', additions: 4, deletions: 1, scope: 'project' },
    ],
    count: 1,
    diff: '- old line\n+ new line',
    scopes: ['project'],
  },
  tests: {
    status: 'passed',
    results: [{ target: 'tests/test_main.py', ok: true, summary: '1 passed' }],
  },
  rollback: { status: 'not_needed', restored: [], removed: [], failed: [] },
  failure_reason: null,
  created_at: '2026-12-17T10:00:00Z',
  updated_at: '2026-12-17T10:00:05Z',
  ...overrides,
});

const runtimeHealth: RuntimeTelemetryHealth = {
  status: 'ok',
  database: true,
  started_at: 1,
  uptime_seconds: 42,
  pid: 123,
  mission_tasks: 1,
};

afterEach(cleanup);

describe('MissionTelemetryPanel', () => {
  it('renders backend-sourced model, usage, provider, diff, test and rollback truth', () => {
    const { container } = render(
      <MissionTelemetryPanel telemetry={baseTelemetry()} runtimeHealth={runtimeHealth} />,
    );
    expect(container.querySelector('[data-execution-status="RUNNING"]')).toBeTruthy();
    expect(screen.getByText('در حال اجرا')).toBeTruthy();
    expect(screen.getByText('selected-model')).toBeTruthy();
    expect(screen.getByText('actual-model')).toBeTruthy();
    expect(screen.getByText(/rate_limited/)).toBeTruthy();
    expect(screen.getByText('app/main.py')).toBeTruthy();
    expect(screen.getByText('tests/test_main.py')).toBeTruthy();
    expect(screen.getByText('همهٔ آزمون‌ها قبول')).toBeTruthy();
    expect(screen.getByText('نیازی نبود')).toBeTruthy();
    expect(screen.getByText('فایل اصلی ویرایش شد')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'نمایش تفاوت' }));
    expect(screen.getByText(/new line/)).toBeTruthy();
  });

  it.each([
    ['WAITING_APPROVAL', 'در انتظار تأیید'],
    ['DEGRADED', 'تحلیل‌رفته'],
    ['FAILED', 'ناموفق'],
    ['VERIFIED', 'راستی‌آزمایی‌شده'],
  ])('renders the distinct %s state', (state, label) => {
    const { container } = render(
      <MissionTelemetryPanel
        telemetry={baseTelemetry({
          execution_status: state,
          approval:
            state === 'WAITING_APPROVAL'
              ? {
                  waiting: true,
                  pending: {
                    approval_id: 'ap-1',
                    action_id: 'workspace.file.write',
                    call_id: 'call-1',
                    params: {},
                    approval_status: 'PENDING',
                    expires_at: null,
                    source: 'tool',
                  },
                }
              : { waiting: false, pending: null },
        })}
        runtimeHealth={runtimeHealth}
      />,
    );
    expect(container.querySelector(`[data-execution-status="${state}"]`)).toBeTruthy();
    expect(screen.getByText(label)).toBeTruthy();
    if (state === 'WAITING_APPROVAL') {
      expect(screen.getByText('workspace.file.write')).toBeTruthy();
      expect(screen.getByText('در انتظار تصمیم شما')).toBeTruthy();
    }
  });

  it('shows rollback failure evidence when present', () => {
    render(
      <MissionTelemetryPanel
        telemetry={baseTelemetry({
          execution_status: 'FAILED',
          rollback: {
            status: 'partial',
            reason: 'verification_failed',
            restored: ['app/main.py'],
            removed: [],
            failed: [{ path: 'app/other.py', reason: 'restore_failed' }],
          },
        })}
      />,
    );
    expect(screen.getByText('بازگردانی ناقص')).toBeTruthy();
    expect(screen.getByText('بازیابی‌شده: ۱ فایل')).toBeTruthy();
    expect(screen.getByText('ناموفق: ۱ مورد')).toBeTruthy();
  });
});
