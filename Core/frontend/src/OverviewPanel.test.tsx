// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { api } from './api';
import { OverviewPanel } from './OverviewPanel';

vi.mock('./api', () => ({
  api: {
    health: vi.fn(),
    runtime: vi.fn(),
    runtimeStart: vi.fn(),
    runtimeStop: vi.fn(),
    runtimeRestart: vi.fn(),
    models: vi.fn(),
    liveModels: vi.fn(),
    gatewayProviders: vi.fn(),
    missions: vi.fn(),
    environment: vi.fn(),
    viewIntegrity: vi.fn(),
  },
}));

function health() {
  return {
    service: 'xgpt-os',
    version: '0.3.0',
    status: 'ok',
    bind: '127.0.0.1',
    port: 41813,
    pid: 4242,
    uptime_seconds: 3_720,
    mode: 'service',
  };
}

function runtime() {
  return {
    state: 'RUNNING',
    mode: 'service',
    backend: 'runit',
    healthy: true,
    health_status: 'ok',
    version: '0.3.1',
    pid: 4242,
    pid_source: 'health',
    command: 'python -m xgpt_os.launcher serve',
    uptime_seconds: 3_720,
    port: 41813,
    host: '127.0.0.1',
    port_open: true,
    service: { manager: 'runit', name: 'xgpt', state: 'running' },
    stale_artifacts: [],
    warnings: [],
  };
}

function models() {
  return {
    state: 'READY',
    models: [
      {
        id: 'openrouter',
        name: 'OpenRouter',
        model: 'free',
        models: ['free'],
        api_key_env: 'OPENROUTER_API_KEY',
        tasks: ['chat'],
        cost_class: 'free',
        cost_evidence_url: null,
        cost_verified: false,
        configured: true,
        credential_configured: true,
        key_optional: false,
        catalog_discovery: true,
        catalog_verified: true,
        state: 'READY',
        last_checked_at: null,
        last_successful_check_at: null,
        last_successful_request_at: null,
        failure_reason: null,
        model_count: 2,
        free_model_count: 1,
        circuit: null,
        usage: null,
      },
    ],
    catalog: [{}, {}],
    usage: { routes: [] },
    autoroute: { ready_count: 2, ready_routes: [], blocked_auth_providers: [] },
  };
}

function missions() {
  return {
    missions: [
      {
        id: 'm1',
        conversation_id: 'c1',
        title: 'بررسی محیط',
        intent: 'chat',
        mode: 'assistant',
        status: 'running',
        language: 'fa',
        task_kind: 'chat',
        provider_id: null,
        model_id: null,
        result: null,
        failure_reason: null,
        plan: null,
      },
    ],
    total: 1,
  };
}

function environment() {
  return {
    host: {
      host: 'termux',
      prefix: '/data/data/com.termux/files/usr',
      shell: 'zsh',
      proot_distro: '/usr/bin/proot-distro',
      rootfs_dir: '/rootfs',
      installed_distros: ['ubuntu'],
      python: 'Python 3.12',
      node: null,
      termux_api: null,
      shizuku_rish: null,
    },
    install: {
      state: 'IDLE',
      operation: 'distro',
      distro: '',
      started_at: null,
      finished_at: null,
      returncode: null,
      error: null,
    },
    bootstrap: { allowed: false, already_installed: true, argv: [], reason: null },
    log_tail: [],
    allowed_distros: ['ubuntu'],
  };
}

describe('OverviewPanel', () => {
  beforeEach(() => {
    vi.mocked(api.health).mockResolvedValue(health() as never);
    vi.mocked(api.runtime).mockResolvedValue(runtime() as never);
    vi.mocked(api.runtimeStart).mockResolvedValue({ status: 'started' } as never);
    vi.mocked(api.runtimeStop).mockResolvedValue({ status: 'stopped' } as never);
    vi.mocked(api.runtimeRestart).mockResolvedValue({
      status: 'restarting',
      detail: 'service_action.restart.scheduled',
    } as never);
    vi.mocked(api.models).mockResolvedValue(models() as never);
    vi.mocked(api.missions).mockResolvedValue(missions() as never);
    vi.mocked(api.viewIntegrity).mockResolvedValue({
      views: [],
      summary: { total: 0, working: 0, read_only: 0, demo: 0 },
    } as never);
    vi.mocked(api.environment).mockResolvedValue({
      environment: environment(),
      runtime: { port: 41813 },
    } as never);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows measured runtime, model and environment facts', async () => {
    const navigate = vi.fn();
    render(<OverviewPanel onNavigate={navigate} />);

    expect(await screen.findByText('مرکز فرمان XGPT')).toBeTruthy();
    expect(await screen.findByText('2 / 2')).toBeTruthy();
    expect(await screen.findByText('OpenRouter')).toBeTruthy();
    expect(await screen.findByText('بررسی محیط')).toBeTruthy();
    expect(await screen.findByText('1 توزیع')).toBeTruthy();
    expect((await screen.findAllByText(/پورت 41813/)).length).toBeGreaterThan(0);
    // Catalog pricing is not reachability evidence; the card says which is which.
    expect(await screen.findByText('2 با شاهد کاتالوگ · 0 بدون شاهد')).toBeTruthy();
    expect(await screen.findByText(/رایگان در کاتالوگ/)).toBeTruthy();
  });

  it('never hides unverified routes behind a catalog count', async () => {
    const snapshot = models();
    snapshot.autoroute = {
      ready_count: 0,
      catalog_ready_count: 11,
      unverified_count: 99,
      ready_routes: [],
      blocked_auth_providers: [],
    } as never;
    snapshot.catalog = Array.from({ length: 110 }, () => ({}));
    vi.mocked(api.models).mockResolvedValue(snapshot as never);
    render(<OverviewPanel onNavigate={() => undefined} />);

    expect(await screen.findByText('0 / 110')).toBeTruthy();
    expect(
      await screen.findByText('11 با شاهد کاتالوگ · 99 بدون شاهد'),
    ).toBeTruthy();
  });

  it('navigates from a quick action', async () => {
    const navigate = vi.fn();
    render(<OverviewPanel onNavigate={navigate} />);

    const button = await screen.findByRole('button', { name: /دستیار/ });
    button.click();

    expect(navigate).toHaveBeenCalledWith('assistant');
  });

  it('says when part of the data could not be read instead of faking it', async () => {
    vi.mocked(api.models).mockRejectedValue(new Error('offline'));
    render(<OverviewPanel onNavigate={() => undefined} />);

    expect(
      await screen.findByText(/بخشی از داده‌ها در دسترس نبود/),
    ).toBeTruthy();
  });

  it('restarts the runtime instead of offering a stop this page cannot undo', async () => {
    render(<OverviewPanel onNavigate={() => undefined} />);

    const start = await screen.findByRole('button', { name: 'شروع' });
    const restart = await screen.findByRole('button', { name: /استارت/ });
    expect((start as HTMLButtonElement).disabled).toBe(true);
    expect((restart as HTMLButtonElement).disabled).toBe(false);
    expect(await screen.findByText(/RUNNING · PID 4242/)).toBeTruthy();
    // The page is served by the runtime it would stop, so a stop control is a
    // dead end: nothing would be left to press "start".
    expect(screen.queryByRole('button', { name: /توقف/ })).toBeNull();

    // A restart returns with a new process; the page must prove that itself.
    vi.mocked(api.health).mockResolvedValue({ ...health(), pid: 5000 } as never);
    restart.click();

    expect(await screen.findByText(/منتظر بازگشت هسته/)).toBeTruthy();
    expect(api.runtimeRestart).toHaveBeenCalledOnce();
    expect(api.runtimeStop).not.toHaveBeenCalled();
    expect(await screen.findByText(/هسته دوباره بالا آمد \(PID 5000\)/, undefined, {
      timeout: 5000,
    })).toBeTruthy();
  }, 15000);

  it('reports a refused restart instead of claiming success', async () => {
    vi.mocked(api.runtimeRestart).mockResolvedValue({
      status: 'failed',
      detail: 'service_action.restart.unmanaged',
    } as never);
    render(<OverviewPanel onNavigate={() => undefined} />);

    const restart = await screen.findByRole('button', { name: /استارت/ });
    restart.click();

    expect(
      await screen.findByText(/service_action\.restart\.unmanaged/),
    ).toBeTruthy();
    expect(screen.queryByText(/منتظر بازگشت هسته/)).toBeNull();
  });
});
