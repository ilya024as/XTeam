// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { SystemPanel } from './SystemPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    diagnostics: vi.fn(async () => ({})),
    audit: vi.fn(async () => ({ items: [] })),
    selfcheck: vi.fn(async () => ({})),
    healSelfcheck: vi.fn(async () => ({})),
    selfcheckHeal: vi.fn(async () => ({})),
    dashboardHealth: vi.fn(async () => ({})),
    dashboardHealthHeal: vi.fn(async () => ({})),
    dashboardHealthFixes: vi.fn(async () => ({ candidates: [] })),
    dashboardHealthTick: vi.fn(async () => ({
      last: null,
      current: {
        checked_at: '2026-11-25T00:00:00Z',
        status: 'PASS',
        score: 100,
        cache: 'fresh',
        sections: [],
        tick: 'manual',
      },
    })),
    deviceProviders: vi.fn(async () => ({ providers: [] })),
    refreshDeviceProviders: vi.fn(async () => ({ providers: [] })),
    capabilities: vi.fn(async () => ({
      capabilities: [
        {
          id: 'shizuku.doze.whitelist',
          state: 'AVAILABLE',
          test_detail: { missing: [], packages: {} },
        },
      ],
    })),
    healingPlan: vi.fn(async () => ({
      generated_at: '2026-11-25T00:00:00Z',
      read_only: true,
      engine: 'SelfHealingCoordinator',
      levels: [],
      policy: { safe_allowlist: ['catalog.refresh'] },
      summary: { SAFE_AUTO: 0, APPROVAL_REQUIRED: 0, OBSERVE: 0, BLOCKED: 0, total: 0, safe_repairs: [], needs_approval: 0 },
      items: [],
      router_integrity: { state: 'PASS', checks: {} },
      gateway_integrity: { state: 'PASS', checks: {}, failed: [], model_router: { state: 'PASS', checks: {}, failed: [] } },
      audit_state: 'HEALTHY',
      health_score: 100,
      auto_repairs: [],
    })),
    healingApplySafe: vi.fn(async () => ({ status: 'no_op', changed: false, verified: false, before: {}, after: {}, performed: [], skipped: [], plan: {} })),
    gatewayIntegrity: vi.fn(async () => ({ state: 'PASS', checks: {}, failed: [], model_router: { state: 'PASS', checks: {}, failed: [] } })),
    buildCenter: vi.fn(async () => ({ status: 'PASS', product_version: '0.3.2', manifest: { exists: true, version_code: 108, version_name: '0.3.2', package: 'com.xgpt.os' }, latest_artifact: { name: 'XGPT-OS-0.3.2-108-test-debug.apk', bytes: 1234, modified_at: '2026-12-15T00:00:00Z', sha256: 'abcdef0123456789', idsig: true }, latest_artifact_version: { version_code: 108, version_name: '0.3.2' }, artifacts: [], delivered: [], checks: [{ id: 'artifact_present', label: 'آخرین APK ساخته‌شده', status: 'PASS', detail: 'موجود است' }], generated_at: '2026-11-25T00:00:00Z' })),
    buildCenterVerify: vi.fn(async () => ({ status: 'verified', ok: true, artifact: 'XGPT-OS-0.3.2-108-test-debug.apk', exit_code: 0, output_tail: 'APK VERIFY OK' })),
    liveModels: vi.fn(async () => ({
      checked_at: '2026-11-25T00:00:00Z',
      cached: true,
      checked: 0,
      responsive_count: 0,
      excluded: { paid_or_unknown_price: 0, non_responsive: 0 },
      models: [],
      rejected: [],
      professional: [],
      providers: [],
      auth_blocked: [],
      cooling_down: [],
      deferred: [],
    })),
  },
}));

const snapshot = {
  state: 'HEALTHY',
  checked_at: '2026-11-25T00:00:00Z',
  duration_ms: 12,
  counts: { total: 12, ok: 12, warning: 0, error: 0 },
  checks: [],
  repairs: [],
};

const report = {
  state: 'DEGRADED',
  checked_at: '2026-11-25T00:00:00Z',
  duration_ms: 34,
  health_score: 90,
  counts: { critical: 0, warning: 1, info: 0, diagnoses: 1 },
  score_basis: {
    scored_diagnoses: 1,
    excluded_historical: 0,
    excluded_ids: [],
    note: 'پنجرهٔ تاریخی در امتیاز شمرده نمی‌شود.',
  },
  diagnoses: [
    {
      id: 'missions:recent-failures',
      severity: 'warning',
      title: '8 مأموریت historical ناموفق',
      cause: 'شکستهای ۲۴ ساعت اخیر',
      remediation: 'وضعیت فعلی ارائهدهنده را ببینید',
      evidence: {
        total: 8,
        window: { hours: 24, basis: 'updated_at' },
        last_completed_at: '2026-11-25T00:00:00Z',
      },
      repair: null,
      auto_fixable: false,
      confidence: 'medium',
    },
  ],
  upgrade_plan: [],
  coverage: {
    capabilities: 12,
    available: 12,
    never_checked: [],
    actions: 23,
    tools: 23,
    with_actions: [],
    probe_only: [],
  },
  evidence: {},
  auto_repairs: [],
  health_dimensions: {
    current_runtime: {
      diagnostics_state: 'HEALTHY',
      supervisor_state: 'running',
      database_state: 'ok',
    },
    provider: {
      check_status: 'ok',
      aggregate_state: 'AVAILABLE',
      available_routes: ['kilo-gateway'],
      auth_failed_routes: [],
    },
    recent_missions: {
      window: { hours: 24, basis: 'updated_at' },
      recent_failure_count: 8,
      recent_completed_count: 1,
      last_completed_at: '2026-11-25T00:00:00Z',
      newest_outcome: { status: 'completed' },
      failures_after_last_success: false,
      success_after_last_failure: true,
    },
    tests: { collected: false, reason: 'suites run separately' },
  },
};

// Mirrors Core/xgpt_os/core/dashboard_health.py SECTION_SOURCES (NAV order).
const NAV_SECTIONS: Array<[string, string]> = [
  ['assistant', 'دستیار'],
  ['missions', 'وظایف'],
  ['capabilities', 'دستگاه'],
  ['project', 'پروژه'],
  ['gateway', 'مدل و اتصال'],
  ['brain', 'دانش پروژه'],
  ['engineering', 'مهندسی خودسازمانده'],
  ['terminal', 'ترمینال پیشرفته'],
  ['tools', 'ابزارها'],
  ['system', 'سلامت سیستم'],
  ['settings', 'تنظیمات'],
];

const sectionHealth = {
  checked_at: '2026-11-25T00:00:00Z',
  status: 'PASS' as const,
  score: 100,
  cache: 'fresh' as const,
  sections: NAV_SECTIONS.map(([id, label]) => ({
    id,
    label,
    status: 'PASS' as const,
    repair: null as string | null,
    sources: [{ id, status: 'PASS' as const, detail: 'شواهد زندهٔ سوند', repair: null as string | null }],
  })),
  repairs: [{ id: 'catalog.refresh', label: 'تازه‌سازی کاتالوگ مدل‌ها' }],
};

beforeEach(() => {
  vi.mocked(api.diagnostics).mockResolvedValue(snapshot as never);
  vi.mocked(api.audit).mockResolvedValue({ items: [] } as never);
  vi.mocked(api.selfcheck).mockResolvedValue(report as never);
  vi.mocked(api.dashboardHealth).mockResolvedValue(sectionHealth as never);
  vi.mocked(api.dashboardHealthHeal).mockResolvedValue({
    attempted: [{ id: 'catalog.refresh', section: 'gateway', ok: true, verified: true }],
    audit: null,
    health: { ...sectionHealth, status: 'WARN', score: 70, cache: 'fresh' },
  } as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('SystemPanel selfcheck intelligence', () => {
  it('keeps the warning score but labels every evidence dimension', async () => {
    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /خودآزمایی/ }));
    expect((await screen.findAllByText('90')).length).toBeGreaterThan(0);
    expect(screen.getByText('نیازمند توجه')).toBeTruthy();
    expect(screen.getByText(/امتیاز = ۱۰۰/)).toBeTruthy();
    expect(screen.getByText(/رانتایم اکنون/)).toBeTruthy();
    expect(screen.getAllByText(/ارائهدهنده/).length).toBeGreaterThan(0);
    expect(screen.getByText(/مأموریتها \(۲۴ ساعت\)/)).toBeTruthy();
    expect(screen.getByText(/وارد امتیاز نشدهاند/)).toBeTruthy();
    expect(screen.getByText(/پوشش توانایی\/ابزار/)).toBeTruthy();
    expect(screen.getByText(/هرگز کاوش‌نشده/)).toBeTruthy();
    expect(screen.queryByText(/هرگز آزمون‌نشده/)).toBeNull();
  });

  it('reports an unchanged selfcheck repair as executed, not fixed', async () => {
    vi.mocked(api.selfcheck).mockResolvedValue({
      ...report,
      auto_repairs: ['capabilities.recheck'],
    } as never);
    vi.mocked(api.selfcheckHeal).mockResolvedValue({
      performed: [
        {
          repair: 'capabilities.recheck',
          ok: true,
          changed: false,
          verified: false,
          outcome: 'unchanged',
          before: 'DEGRADED',
          after: 'DEGRADED',
        },
      ],
      skipped: [],
      report: { ...report, state: 'DEGRADED' },
    } as never);
    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /خودآزمایی/ }));
    fireEvent.click(await screen.findByRole('button', { name: /بهینه‌سازی خودکار/ }));
    expect(await screen.findByText(/اجرا شد اما وضعیت عوض نشد/)).toBeTruthy();
  });
});

describe('SystemPanel section health agent', () => {
  it('renders every navigation section with live status by default', async () => {
    render(<SystemPanel />);

    // The sections tab is the default view of the panel.
    expect(await screen.findByText('امتیاز سلامت بخش‌ها')).toBeTruthy();
    for (const [, label] of NAV_SECTIONS) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(screen.getByText(/11 بخش سالم از 11/)).toBeTruthy();
    expect(api.dashboardHealth).toHaveBeenCalled();
  });

  it('detects and auto-repairs broken sections through the allowlisted heal', async () => {
    render(<SystemPanel />);

    const healButton = await screen.findByRole('button', {
      name: /تشخیص و اصلاح خودکار/,
    });
    fireEvent.click(healButton);
    expect(await screen.findByText(/اصلاح روی بخش‌های ناسالم اثر کرد/)).toBeTruthy();
    expect(api.dashboardHealthHeal).toHaveBeenCalledTimes(1);
    // the notice carries the healed payload (score comes from the heal result)
    expect(screen.getByText(/امتیاز جدید 70/)).toBeTruthy();
  });

  it('reports an executed-but-unverified section repair honestly, not as a fix', async () => {
    vi.mocked(api.dashboardHealthHeal).mockResolvedValue({
      attempted: [{ id: 'catalog.refresh', section: 'gateway', ok: true, verified: false }],
      audit: null,
      health: { ...sectionHealth, status: 'WARN', score: 70, cache: 'fresh' },
    } as never);
    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('button', { name: /تشخیص و اصلاح خودکار/ }));
    expect(await screen.findByText(/اجرا شد اما وضعیت بخش عوض نشد/)).toBeTruthy();
    expect(screen.queryByText(/اثر کرد؛ امتیاز/)).toBeNull();
  });

  it('shows the allowlisted repair key on unhealthy sections', async () => {
    vi.mocked(api.dashboardHealth).mockResolvedValue({
      ...sectionHealth,
      status: 'FAIL',
      score: 40,
      sections: sectionHealth.sections.map((section) =>
        section.id === 'gateway'
          ? {
              ...section,
              status: 'FAIL' as const,
              repair: 'catalog.refresh',
              sources: [
                { id: 'providers', status: 'FAIL' as const, detail: 'پاسخی از مدل نمی‌آید', repair: 'catalog.refresh' },
              ],
            }
          : section,
      ),
    } as never);

    render(<SystemPanel />);

    expect(await screen.findByText('خراب', { selector: 'span' })).toBeTruthy();
    expect(screen.getByText(/catalog\.refresh/)).toBeTruthy();
  });

  it('shows the present-tense score basis instead of the old history claim', async () => {
    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /خودآزمایی/ }));
    expect(
      await screen.findByText(/پنجرهٔ تاریخی ۲۴ساعتهٔ مأموریت‌ها در این/),
    ).toBeTruthy();
    expect(screen.getByText(/پایهٔ امتیاز: 1 یافتهٔ همین اجرا/)).toBeTruthy();
    expect(screen.queryByText(/در همین امتیاز محاسبه می‌شوند/)).toBeNull();
  });

  it('shows read-only repair candidates and probes device paths only on demand', async () => {
    vi.mocked(api.dashboardHealthFixes).mockResolvedValue({
      candidates: [
        {
          rank: 1,
          section: 'gateway',
          section_label: 'مدل و اتصال',
          source: 'gateway',
          status: 'WARN',
          repair: 'catalog.refresh',
          repair_label: 'تازه‌سازی کاتالوگ مدل‌ها',
          risk: 2,
          cost: 2,
          expected_effect: 'کاتالوگ قدیمی است',
        },
      ],
    } as never);
    vi.mocked(api.deviceProviders).mockResolvedValue({
      providers: [
        {
          id: 'native_termux',
          name: 'Native Termux / PRoot',
          healthy: true,
          consecutive_failures: 0,
          last_checked_at: '2026-11-25T00:00:00Z',
          last_success_at: '2026-11-25T00:00:00Z',
          backoff_until: null,
          last_error: null,
        },
        {
          id: 'shizuku_rish',
          name: 'Shizuku (rish)',
          healthy: false,
          consecutive_failures: 2,
          last_checked_at: '2026-11-25T00:00:00Z',
          last_success_at: null,
          backoff_until: '2026-11-25T00:00:10Z',
          last_error: 'rish not paired',
        },
      ],
    } as never);
    vi.mocked(api.refreshDeviceProviders).mockResolvedValue({
      providers: [],
    } as never);

    render(<SystemPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /بررسی‌ها/ }));
    expect(await screen.findByText('Native Termux / PRoot')).toBeTruthy();
    // The probe is explicit, never automatic; loading itself must not call it.
    expect(api.refreshDeviceProviders).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /کاوش دوباره/ }));
    expect(api.refreshDeviceProviders).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('tab', { name: /خودآزمایی/ }));
    expect(await screen.findByText('تازه‌سازی کاتالوگ مدل‌ها')).toBeTruthy();
    // Read-only list: it never offers an execute button for a candidate.
    expect(screen.queryByRole('button', { name: /اجرای تعمیر/ })).toBeNull();
  });

  it('shows the two owner actions precisely and navigates to the real fix tabs', async () => {
    vi.mocked(api.capabilities).mockResolvedValue({
      capabilities: [
        {
          id: 'shizuku.doze.whitelist',
          state: 'PERMISSION_REQUIRED',
          test_detail: {
            missing: ['com.xgpt.os'],
            packages: {
              'com.termux': true,
              'com.termux.api': true,
              'com.xgpt.os': false,
              'moe.shizuku.privileged.api': true,
            },
          },
        },
      ],
    } as never);
    vi.mocked(api.liveModels).mockResolvedValue({
      checked_at: '2026-11-25T00:00:00Z',
      cached: true,
      checked: 24,
      responsive_count: 0,
      excluded: { paid_or_unknown_price: 3, non_responsive: 24 },
      models: [],
      rejected: [
        { provider_id: 'kilo-gateway', model_id: 'kilo-auto/free', failure_kind: 'auth', http_status: 401 },
        { provider_id: 'kilo-gateway', model_id: 'x/free', failure_kind: 'auth', http_status: 401 },
        { provider_id: 'groq-auto', model_id: 'g1', failure_kind: 'rate_limit', http_status: 429 },
      ],
      professional: [],
      providers: [],
      auth_blocked: [],
      cooling_down: [],
      deferred: [],
    } as never);

    const navigations: string[] = [];
    const listener = (event: Event) => {
      navigations.push(String((event as CustomEvent).detail ?? ''));
    };
    window.addEventListener('xgpt:navigate', listener);
    try {
      render(<SystemPanel />);

      expect(await screen.findByText('دو تصمیم فقط با شما کامل می‌شود')).toBeTruthy();
      // Doze: the exact missing package, in code direction.
      expect(screen.getByText(/com\.xgpt\.os/)).toBeTruthy();
      expect(screen.getByText(/بدون محدودیت/)).toBeTruthy();
      // Models: exact rejected provider + counts, no generic warning.
      expect(screen.getByText(/kilo-gateway/)).toBeTruthy();
      expect(screen.getByText(/HTTP 401/)).toBeTruthy();
      expect(screen.getByText(/۲۹|429|سقف سهمیه/)).toBeTruthy();

      fireEvent.click(
        screen.getByRole('button', { name: /رفتن به تب دستگاه/ }),
      );
      fireEvent.click(
        screen.getByRole('button', { name: /رفتن به تب مدل‌ها/ }),
      );
      expect(navigations).toEqual(['capabilities', 'gateway']);
    } finally {
      window.removeEventListener('xgpt:navigate', listener);
    }
  });

  it('hides the owner-action panel once both decisions are resolved', async () => {
    vi.mocked(api.capabilities).mockResolvedValue({
      capabilities: [
        {
          id: 'shizuku.doze.whitelist',
          state: 'AVAILABLE',
          test_detail: { missing: [], packages: { 'com.xgpt.os': true } },
        },
      ],
    } as never);
    vi.mocked(api.liveModels).mockResolvedValue({
      checked_at: '2026-11-25T00:00:00Z',
      cached: true,
      checked: 0,
      responsive_count: 0,
      excluded: { paid_or_unknown_price: 0, non_responsive: 0 },
      models: [],
      rejected: [],
      professional: [],
      providers: [],
      auth_blocked: [],
      cooling_down: [],
      deferred: [],
    } as never);

    render(<SystemPanel />);

    // Default mocks: doze AVAILABLE, live probe checked=0 — nothing is owed.
    await screen.findByRole('tab', { name: /خودآزمایی/ });
    expect(screen.queryByText('دو تصمیم فقط با شما کامل می‌شود')).toBeNull();
  });
});

describe('Mission 22 self-healing and build center', () => {
  it('shows the healing plan with authority levels and no unsafe auto action', async () => {
    render(<SystemPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: /خودترمیمی/ }));
    expect(await screen.findByText('نقشهٔ اصلاح با سطح اختیار روشن')).toBeTruthy();
    expect(screen.getByText(/فقط اصلاح‌های موجود در فهرست سفید/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /اجرای اصلاح‌های مجاز خودکار/ })).toBeTruthy();
    expect(api.healingPlan).toHaveBeenCalled();
  });

  it('shows Build Center evidence and verifies the latest APK on demand only', async () => {
    render(<SystemPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: /مرکز بیلد/ }));
    expect(await screen.findByText('وضعیت زنجیرهٔ ساخت کپسول اندروید')).toBeTruthy();
    expect(screen.getByText(/XGPT-OS-0\.3\.2-108-test-debug\.apk/)).toBeTruthy();
    expect(api.buildCenterVerify).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /راستی‌آزمایی آخرین APK/ }));
    expect(await screen.findByText(/APK VERIFY OK/)).toBeTruthy();
  });
});
