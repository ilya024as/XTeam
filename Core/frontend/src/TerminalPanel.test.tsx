// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { TerminalPanel } from './TerminalPanel';

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 80;
    rows = 24;
    loadAddon() {}
    open() {}
    onData() { return { dispose() {} }; }
    onResize() { return { dispose() {} }; }
    write() {}
    reset() {}
    clear() {}
    focus() {}
    dispose() {}
  },
}));

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit() {}
  },
}));

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  streamShellSession: vi.fn(),
  api: {
    terminal: vi.fn(),
    terminalProfile: vi.fn(),
    executeAction: vi.fn(),
    approveAction: vi.fn(),
    shellWorkspace: vi.fn(async () => ({
      workspace: '/data/data/com.termux/files/home',
    })),
    shellHistory: vi.fn(async () => ({ items: [] })),
    executeShell: vi.fn(),
    createShellSession: vi.fn(),
    closeShellSession: vi.fn(),
    shellSessionInput: vi.fn(),
    resizeShellSession: vi.fn(),
  },
}));

const audit = {
  state: 'AVAILABLE',
  generated_at: '2026-12-01T00:00:00Z',
  shell: {
    path: '/data/data/com.termux/files/usr/bin/zsh',
    name: 'zsh',
    version: '5.9',
    zsh_available: true,
  },
  environment: {},
  tools: {},
  configs: [],
  startup_ms: 12,
  termux: { properties_exists: true, font_exists: true, font_bytes: 128 },
  profile: {},
  recommendations: [],
  profiles: [],
};

beforeEach(() => {
  vi.mocked(api.terminal).mockResolvedValue({ audit, profiles: [] });
});

afterEach(cleanup);

describe('TerminalPanel — shell tab', () => {
  it('renders the shell tab alongside the existing terminal tabs', async () => {
    render(<TerminalPanel />);
    const tabs = await screen.findAllByRole('tab');
    const labels = tabs.map((tab) => tab.textContent);
    expect(labels).toContain('پوسته');
    // the three pre-existing tabs are still there (nothing lost by the move)
    expect(labels).toContain('نمای کلی');
    expect(labels).toContain('پروفایل‌ها');
    expect(labels).toContain('پیکربندی');
  });

  it('defaults to the real interactive PTY and keeps the gated mode one tap away', async () => {
    render(<TerminalPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: 'پوسته' }));

    expect(await screen.findByText('ترمینال تعاملی')).toBeTruthy();
    expect(
      screen.getByRole('button', { name: /ترمینال تعاملی/ }).getAttribute('aria-pressed'),
    ).toBe('true');
    // No session is opened while Core has not confirmed the shell gate.
    expect(
      await screen.findByText(/تا مشخص شدن وضعیت، نشستی باز/),
    ).toBeTruthy();
    expect(api.createShellSession).not.toHaveBeenCalled();
  });

  it('shows a real error when the gated shell state cannot be read', async () => {
    vi.mocked(api.shellWorkspace).mockRejectedValueOnce(new Error('offline'));
    render(<TerminalPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: 'پوسته' }));
    fireEvent.click(await screen.findByRole('button', { name: /دستور با تأیید/ }));

    expect(await screen.findByText(/وضعیت پوسته خوانده نشد/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /تلاش دوباره/ })).toBeTruthy();
  });

  it('loads the live shell workspace and history in the gated mode', async () => {
    render(<TerminalPanel />);
    fireEvent.click(await screen.findByRole('tab', { name: 'پوسته' }));
    fireEvent.click(await screen.findByRole('button', { name: /دستور با تأیید/ }));

    expect(await screen.findByText('پوستهٔ مستقیم')).toBeTruthy();
    expect(screen.getByText('اجرای دستور با تأیید شما')).toBeTruthy();
    expect(api.shellWorkspace).toHaveBeenCalledTimes(1);
    expect(api.shellHistory).toHaveBeenCalledTimes(1);
    // workspace comes from the Core (full path in the tooltip, tail in the label)
    expect(screen.getByTitle('/data/data/com.termux/files/home')).toBeTruthy();
    expect(screen.getByText('home')).toBeTruthy();
  });
});
