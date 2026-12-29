// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { api } from './api';
import { StudioPanel } from './StudioPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: { uiAudit: vi.fn() },
}));

function snapshot() {
  return {
    score: 82,
    counts: { total: 4, pass: 2, warn: 2, fail: 0 },
    findings: [
      {
        id: 'motion',
        title: 'انیمیشن و ترنزیشن',
        state: 'PASS',
        detail: 'framer-motion',
        recommendation: '',
        priority: 3,
      },
      {
        id: 'lazy',
        title: 'تقسیم کد',
        state: 'WARN',
        detail: 'بدون lazy',
        recommendation: 'پنل‌های سنگین را lazy کنید.',
        priority: 3,
      },
    ],
    recommendations: [
      {
        id: 'lazy',
        title: 'تقسیم کد',
        state: 'WARN',
        priority: 3,
        action: 'پنل‌های سنگین را lazy کنید.',
      },
    ],
    inventory: {
      components: ['App.tsx', 'Panels.tsx'],
      tokens: ['--bg', '--accent'],
      dependencies: ['framer-motion', 'react'],
      tests: ['App.test.tsx'],
    },
  };
}

describe('StudioPanel', () => {
  beforeEach(() => {
    vi.mocked(api.uiAudit).mockResolvedValue(snapshot() as never);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows the measured score, recommendations and inventory', async () => {
    render(<StudioPanel />);

    expect(await screen.findByText('مغز طراحی XGPT')).toBeTruthy();
    expect(await screen.findByText('82')).toBeTruthy();
    expect((await screen.findAllByText('پنل‌های سنگین را lazy کنید.')).length).toBeGreaterThan(0);
    expect((await screen.findAllByText('framer-motion')).length).toBeGreaterThan(0);
    expect((await screen.findAllByText('2')).length).toBeGreaterThan(0);
  });

  it('reports an API failure instead of showing a fake score', async () => {
    vi.mocked(api.uiAudit).mockRejectedValue(new Error('offline'));
    render(<StudioPanel />);

    expect(await screen.findByText('ارتباط با Runtime برقرار نشد.')).toBeTruthy();
    expect(screen.queryByText('82')).toBeNull();
  });
});
