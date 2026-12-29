// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { api } from './api';
import { WorkspacePanel } from './WorkspacePanel';

vi.mock('./OverviewPanel', () => ({
  OverviewPanel: () => null,
}));

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    workspace: vi.fn(async () => ({
      workspace: '/data/private/shell-workspace',
      ai_root: '/data/private/shell-workspace',
      shared: true,
      entries: [
        { name: 'Core', type: 'dir', bytes: null },
        { name: 'notes.txt', type: 'file', bytes: 42 },
      ],
      truncated: false,
    })),
    health: vi.fn(async () => ({ status: 'ok', version: '0.3.1', service: 'xgpt-os' })),
    runtime: vi.fn(async () => ({ state: 'RUNNING', pid: 1, port: 41813 })),
    models: vi.fn(async () => ({
      routes: [],
      autoroute: {
        ready_count: 0,
        catalog_ready_count: 1,
        unverified_count: 0,
        ready_routes: [],
        best_route: {
          route_key: 'catalog::model',
          provider_id: 'catalog',
          model_id: 'model',
          state: 'UNVERIFIED',
          tier: 1,
          verified_inference: false,
          fresh_success: false,
          catalog_verified: true,
          latency_ms: null,
        },
        blocked_auth_providers: [],
        cooling_providers: [],
        policy: 'free_only_verified_first',
      },
    })),
    gatewayProviders: vi.fn(async () => ({
      gateway: { status: 'unknown', latency_ms: null, model_count: 0 },
      providers: [],
      responsive_count: 0,
      checked_count: 0,
      single_source: 'xgpt_probe',
    })),
    missions: vi.fn(async () => ({ missions: [], total: 0 })),
    environment: vi.fn(async () => ({ environment: {}, runtime: {} })),
    viewIntegrity: vi.fn(async () => ({ views: [], summary: { total: 0, working: 0, read_only: 0, demo: 0 } })),
  },
}));

afterEach(cleanup);

describe('WorkspacePanel — canonical shared workspace', () => {
  it('renders the real shared workspace path, entries and shortcut access', async () => {
    render(<WorkspacePanel onNavigate={() => undefined} />);
    expect(await screen.findByText('فایل‌ها، دستیار و ترمینال روی یک پوشه')).toBeTruthy();
    expect(await screen.findByText('/data/private/shell-workspace')).toBeTruthy();
    expect(screen.getByText('ابزارهای هوش مصنوعی و پوسته مشترک‌اند')).toBeTruthy();
    expect(screen.getByText('Core')).toBeTruthy();
    expect(screen.getByText('notes.txt')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /پروژه/ }).length).toBeGreaterThanOrEqual(1);
    expect(api.workspace).toHaveBeenCalledTimes(1);
    expect(api.gatewayProviders).toHaveBeenCalledTimes(1);
    expect(screen.getByText('نامزد برتر بر پایهٔ کاتالوگ؛ پاسخ واقعی تازه ثبت نشده')).toBeTruthy();
  });
});
