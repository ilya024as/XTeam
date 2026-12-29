// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { FreeTierReport } from './api';
import { FreeTierBar } from './FreeTierBar';

const report = (overrides: Partial<FreeTierReport> = {}): FreeTierReport => ({
  enabled: true,
  daily_attempts_limit: 0,
  daily_tokens_limit: 0,
  headroom: 0.9,
  dedup_enabled: false,
  pacing: { rate_per_minute: 20, burst: 5, tokens: {} },
  cache: null,
  routes: [
    {
      route_key: 'groq/llama',
      provider_id: 'groq',
      model_id: 'llama',
      is_free: true,
      attempts: 3,
      successes: 2,
      tokens: 120,
      cooldown_remaining_seconds: 0,
      spent_fraction: 0.1,
      exhausted: false,
    },
  ],
  checked_at: '2026-12-06T00:00:00Z',
  ...overrides,
});

afterEach(cleanup);

describe('FreeTierBar', () => {
  it('renders the attempts this process actually made, not a provider limit', () => {
    render(<FreeTierBar report={report()} />);
    expect(screen.getByTestId('free-tier-report').textContent).toContain(
      'سهمیهٔ مصرف‌شدهٔ امروز: 3 تلاش'
    );
  });

  it('shows the configured ceiling when one exists and hides the fallback line', () => {
    render(<FreeTierBar report={report({ daily_attempts_limit: 100 })} />);
    const text = screen.getByTestId('free-tier-report').textContent ?? '';
    expect(text).toContain('3 تلاش از 100');
    expect(text).not.toContain('سقف روزانه‌ای تنظیم نشده');
  });

  it('says so when no ceiling is configured instead of inventing a remainder', () => {
    render(<FreeTierBar report={report()} />);
    expect(screen.getByTestId('free-tier-report').textContent).toContain(
      'سقف روزانه‌ای تنظیم نشده'
    );
  });

  it('lists cooling-down and exhausted routes by key', () => {
    render(
      <FreeTierBar
        report={report({
          daily_attempts_limit: 50,
          routes: [
            {
              route_key: 'groq/llama',
              provider_id: 'groq',
              model_id: 'llama',
              is_free: true,
              attempts: 49,
              successes: 40,
              tokens: 900,
              cooldown_remaining_seconds: 42,
              spent_fraction: 0.98,
              exhausted: true,
            },
            {
              route_key: 'openrouter/x',
              provider_id: 'openrouter',
              model_id: 'x',
              is_free: true,
              attempts: 0,
              successes: 0,
              tokens: 0,
              cooldown_remaining_seconds: 12,
              spent_fraction: 0,
              exhausted: false,
            },
          ],
        })}
      />
    );
    const text = screen.getByTestId('free-tier-report').textContent ?? '';
    expect(text).toContain('در خنک‌سازی:');
    expect(text).toContain('groq/llama, openrouter/x');
    expect(text).toContain('تمام‌شده:');
    expect(text).toContain('groq/llama');
  });

  it('renders nothing when the feature is off or there is no report', () => {
    const { container: empty } = render(<FreeTierBar report={null} />);
    expect(empty.querySelector('[data-testid="free-tier-report"]')).toBeNull();
    cleanup();
    const { container: disabled } = render(<FreeTierBar report={report({ enabled: false })} />);
    expect(disabled.querySelector('[data-testid="free-tier-report"]')).toBeNull();
  });
});
