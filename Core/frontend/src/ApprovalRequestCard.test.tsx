// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { InChatApproval } from './approval';
import { ApprovalRequestCard } from './assistantViews';

afterEach(cleanup);

const LONG_COMMAND =
  'find /data/data/com.termux/files/home -maxdepth 3 -name "*.log" -newermt 2026-12-01 ' +
  '-exec sha256sum {} \\; | sort -k2 | head -50 > /sdcard/Download/logs.txt';

function approval(overrides: Partial<InChatApproval> = {}): InChatApproval {
  return {
    approvalId: 'apr_abcdef1234567890',
    actionId: 'termux.shell.exec',
    description: 'اجرای فرمان پوسته در محیط ترمینال',
    command: LONG_COMMAND,
    params: { command: LONG_COMMAND, cwd: '/sdcard', timeout_seconds: 30 },
    paramsSummary: 'command=find …',
    risk: 'MEDIUM',
    expiresAt: '2026-12-09T12:30:00Z',
    source: 'tool',
    ...overrides,
  };
}

function renderCard(overrides: Partial<InChatApproval> = {}, busy = false) {
  const onApprove = vi.fn();
  const onDeny = vi.fn();
  const view = render(
    <ApprovalRequestCard
      approval={approval(overrides)}
      busy={busy}
      onApprove={onApprove}
      onDeny={onDeny}
    />,
  );
  return { ...view, onApprove, onDeny };
}

describe('the in-chat approval request', () => {
  it('shows the whole command instead of a truncated one', () => {
    renderCard();
    const command = screen.getByText(LONG_COMMAND);
    expect(command.tagName).toBe('PRE');
    expect(command.textContent).toHaveLength(LONG_COMMAND.length);
  });

  it('names the action, its description and a readable risk level', () => {
    renderCard({ risk: 'HIGH' });
    expect(screen.getByText('termux.shell.exec')).toBeTruthy();
    expect(screen.getByText('اجرای فرمان پوسته در محیط ترمینال')).toBeTruthy();
    expect(screen.getByText('زیاد')).toBeTruthy();
    expect(screen.getByText('زیاد').className).toContain('tool-risk-high');
  });

  it('exposes every parameter, not just a summary', () => {
    renderCard();
    expect(screen.getByText(/جزئیات کامل درخواست \(3 پارامتر\)/)).toBeTruthy();
    const json = screen.getByText(/"timeout_seconds": 30/);
    expect(json.tagName).toBe('PRE');
    expect(json.textContent).toContain('"cwd": "/sdcard"');
  });

  it('states that nothing runs before approval, once, and until when', () => {
    renderCard();
    expect(screen.getByText(/تا تأیید شما هیچ‌چیز اجرا نمی‌شود/)).toBeTruthy();
    expect(screen.getByText(/این تأیید یک‌بارمصرف است/)).toBeTruthy();
    expect(screen.getByText(/مهلت تأیید:/)).toBeTruthy();
  });

  it('runs a medium-risk action on one tap', async () => {
    const user = userEvent.setup();
    const { onApprove } = renderCard();
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /تأیید و اجرا/ });
    expect(button.disabled).toBe(false);
    await user.click(button);
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('requires an explicit acknowledgement for a high-risk action', async () => {
    const user = userEvent.setup();
    const { onApprove } = renderCard({ risk: 'HIGH' });
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /تأیید و اجرا/ });
    expect(button.disabled).toBe(true);

    await user.click(screen.getByRole('checkbox'));
    expect(button.disabled).toBe(false);
    await user.click(button);
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('does not carry an acknowledgement across two different approvals', async () => {
    const user = userEvent.setup();
    const { rerender } = renderCard({ risk: 'HIGH' });
    await user.click(screen.getByRole('checkbox'));
    expect(
      screen.getByRole<HTMLButtonElement>('button', { name: /تأیید و اجرا/ }).disabled,
    ).toBe(false);

    const onApprove = vi.fn();
    rerender(
      <ApprovalRequestCard
        approval={approval({ approvalId: 'apr_other', risk: 'HIGH' })}
        busy={false}
        onApprove={onApprove}
        onDeny={vi.fn()}
      />,
    );
    expect(screen.getByRole<HTMLInputElement>('checkbox').checked).toBe(false);
    expect(
      screen.getByRole<HTMLButtonElement>('button', { name: /تأیید و اجرا/ }).disabled,
    ).toBe(true);
  });

  it('lets the user deny, and blocks both buttons while busy', async () => {
    const user = userEvent.setup();
    const { onDeny } = renderCard();
    await user.click(screen.getByRole('button', { name: /رد کردن/ }));
    expect(onDeny).toHaveBeenCalledTimes(1);

    cleanup();
    renderCard({}, true);
    expect(screen.getByRole<HTMLButtonElement>('button', { name: /رد کردن/ }).disabled).toBe(true);
    expect(
      screen.getByRole<HTMLButtonElement>('button', { name: /تأیید و اجرا/ }).disabled,
    ).toBe(true);
  });

  it('omits the JSON block when the command is the only parameter', () => {
    renderCard({ params: { command: LONG_COMMAND } });
    expect(screen.queryByText(/جزئیات کامل درخواست/)).toBeNull();
  });
});
