// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { api } from './api';
import { EnvironmentPanel } from './EnvironmentPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    environment: vi.fn(),
    executeAction: vi.fn(),
    approveAction: vi.fn(),
  },
}));

const runtime = {
  state: 'RUNNING',
  mode: 'service',
  healthy: true,
  health_status: 'ok',
  version: '1.0.0',
  pid: 1,
  pid_source: 'runit',
  command: null,
  uptime_seconds: 10,
  port: 41813,
  host: '127.0.0.1',
  port_open: true,
  service: {},
  stale_artifacts: [],
  warnings: [],
} as unknown as Awaited<ReturnType<typeof api.environment>>['runtime'];

const environment = {
  host: {
    host: 'termux',
    prefix: '/data/data/com.termux/files/usr',
    shell: '/data/data/com.termux/files/usr/bin/zsh',
    proot_distro: '/data/data/com.termux/files/usr/bin/proot-distro',
    rootfs_dir: '/data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs',
    // proot-distro 5 layout: both distros are installed, but the old UI
    // defaulted to a distro that was not among them.
    installed_distros: ['debian', 'ubuntu'],
    python: 'Python 3.14.10',
    node: 'v26.13.1',
    termux_api: '/data/data/com.termux/files/usr/bin/termux-battery-status',
    shizuku_rish: '/data/data/com.termux/files/usr/bin/rish',
  },
  install: {
    state: 'COMPLETED',
    operation: 'distro',
    distro: 'debian',
    started_at: null,
    finished_at: null,
    returncode: 0,
    error: null,
  },
  bootstrap: {
    allowed: true,
    already_installed: true,
    argv: ['proot-distro', 'install'],
    reason: null,
  },
  log_tail: [],
  allowed_distros: ['ubuntu', 'debian', 'alpine'],
};

/** The capsule reports an embedded runtime: no Termux prefix, no distro. */
function embeddedEnvironment() {
  return {
    ...environment,
    host: {
      ...environment.host,
      host: 'linux',
      runtime_flavour: 'embedded',
      prefix: '/usr',
      prefix_writable: false,
      proot_distro: null,
      installed_distros: [],
    },
    bootstrap: {
      allowed: false,
      argv: [],
      reason: 'رانتایم جاسازیشده',
    },
  } as unknown as typeof environment;
}

beforeEach(() => {
  vi.mocked(api.environment).mockResolvedValue({ environment, runtime });
  vi.mocked(api.executeAction).mockResolvedValue({
    status: 'executed',
    result: { exit_code: 0, stdout: 'Linux', stderr: '' },
  } as never);
});

afterEach(() => {
  cleanup();
  Reflect.deleteProperty(window, 'XgptRuntime');
});

describe('EnvironmentPanel — installed Linux distributions', () => {
  it('selects an actually installed distro instead of a stale default', async () => {
    render(<EnvironmentPanel />);

    const select = (await screen.findByRole('combobox')) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('debian'));
    expect(screen.getByRole('option', { name: /debian/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /ubuntu/ })).toBeTruthy();
  });

  it('fills the command input from a quick command and runs it on the selected distro', async () => {
    render(<EnvironmentPanel />);
    const select = (await screen.findByRole('combobox')) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('debian'));

    fireEvent.click(screen.getByRole('button', { name: 'نسخهٔ توزیع' }));
    const input = screen.getByPlaceholderText('uname -a') as HTMLInputElement;
    expect(input.value).toBe('cat /etc/os-release');

    fireEvent.click(screen.getByRole('button', { name: /اجرا داخل لینوکس/ }));
    // shell mode is on by default so pipes/redirects work in the container
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
    await waitFor(() =>
      expect(api.executeAction).toHaveBeenCalledWith('environment.exec', {
        distro: 'debian',
        command: 'cat /etc/os-release',
        shell: true,
      }),
    );
  });
});

describe('EnvironmentPanel — standalone Android capsule', () => {
  it('offers the fixed smart-setup bridge and never a fake pkg button', async () => {
    const provision = vi.fn(() => 'requested');
    Object.defineProperty(window, 'XgptRuntime', {
      configurable: true,
      value: { provision, openSettings: vi.fn(() => 'unknown') },
    });
    vi.mocked(api.environment).mockResolvedValue({
      environment: embeddedEnvironment(),
      runtime,
    });

    render(<EnvironmentPanel />);
    const button = await screen.findByRole('button', { name: 'راهاندازی هوشمند لینوکس' });
    expect(screen.queryByRole('button', { name: /نصب خودکار پیشنیاز ممکن نیست/ })).toBeNull();
    fireEvent.click(button);
    expect(provision).toHaveBeenCalledTimes(1);
  });

  it('surfaces the real in-app setup status returned by the capsule', async () => {
    const provision = vi.fn(() => 'requested');
    const transcript = '[6/6] container: environment check passed';
    const setupStatus = vi.fn(() =>
      JSON.stringify({
        result: { state: 'done', exit: 0, at: 1765000000000, stdout: transcript, stderr: '' },
        log: { stdout: transcript, stderr: '' },
      }),
    );
    Object.defineProperty(window, 'XgptRuntime', {
      configurable: true,
      value: {
        provision,
        openSettings: vi.fn(() => 'unknown'),
        setupStatus,
        refreshSetupStatus: vi.fn(() => 'requested'),
      },
    });
    vi.mocked(api.environment).mockResolvedValue({
      environment: embeddedEnvironment(),
      runtime,
    });

    render(<EnvironmentPanel />);
    // The finished run's exit code and real container transcript are shown
    // in-app, without any storage permission and without a fake progress bar.
    expect(await screen.findByText('کد 0', { exact: false })).toBeTruthy();
    expect(await screen.findByText(/environment check passed/)).toBeTruthy();
    expect(provision).not.toHaveBeenCalled();
  });

  it('shows the real controller ownership state and toggles always-on through the bridge', async () => {
    let always = false;
    const setAlwaysOn = vi.fn((next: boolean) => {
      always = next;
    });
    Object.defineProperty(window, 'XgptRuntime', {
      configurable: true,
      value: {
        runtimeState: vi.fn(() => 'RUNNING|41814|'),
        runtimeMode: vi.fn(() => 'bundled'),
        bundledRuntime: vi.fn(() => 'yes'),
        alwaysOn: vi.fn(() => always),
        setAlwaysOn,
      },
    });
    vi.mocked(api.environment).mockResolvedValue({ environment: embeddedEnvironment(), runtime });

    render(<EnvironmentPanel />);
    const card = await screen.findByRole('article', { name: 'وضعیت رانتایم اپ' });
    expect(card.textContent).toContain('در حال اجرا');
    expect(card.textContent).toContain('41814');
    expect(card.textContent).toContain('داخلی APK');
    expect(card.textContent).toContain('خاموش');

    fireEvent.click(await screen.findByRole('button', { name: 'روشن کردن حالت همیشه‌فعال' }));
    expect(setAlwaysOn).toHaveBeenCalledWith(true);
    expect(
      await screen.findByRole('button', { name: 'خاموش کردن حالت همیشه‌فعال' }),
    ).toBeTruthy();
  });

  it('never shows the ownership card outside the Android app', async () => {
    vi.mocked(api.environment).mockResolvedValue({ environment, runtime });
    render(<EnvironmentPanel />);
    await screen.findByRole('heading', { name: 'شل و لینوکس داخل XGPT' });
    await waitFor(() => expect(api.environment).toHaveBeenCalled());
    expect(screen.queryByRole('article', { name: 'وضعیت رانتایم اپ' })).toBeNull();
  });
});
