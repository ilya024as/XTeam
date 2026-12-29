// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CapabilitiesView } from './capabilitiesView';
import type { Capability, RegisteredAction } from './api';

afterEach(() => cleanup());

function dozeCapability(overrides: Partial<Capability> = {}): Capability {
  return {
    id: 'shizuku.doze.whitelist',
    name: 'Shizuku — معافیت از بهینه‌سازی باتری',
    description: 'بررسی فهرست Doze و افزودن بسته‌های لازم به فهرست معاف.',
    adapter: 'shizuku-rish',
    state: 'PERMISSION_REQUIRED',
    permission_state: 'PERMISSION_REQUIRED',
    required_platform: 'Termux + Shizuku',
    required_permissions: ['User authorization inside the Shizuku app'],
    supported_operations: ['read doze allowlist'],
    risk: 'MEDIUM',
    user_consent: 'GRANTED',
    last_checked_at: '2026-12-12T16:00:00+00:00',
    last_successful_test_at: null,
    failure_reason: 'این بسته‌ها هنوز از بهینه‌سازی باتری (Doze) معاف نیستند: com.xgpt.os.',
    probe_kind: 'read',
    transport: 'rish',
    test_detail: { missing: ['com.xgpt.os'] },
    ...overrides,
  };
}

function dozeAction(): RegisteredAction {
  return {
    id: 'shizuku.doze.whitelist',
    description: 'افزودن بسته‌های XGPT به فهرست معاف Doze',
    risk: 'MEDIUM',
    requires_approval: true,
    model_callable: false,
  };
}

function view({
  capabilities = [dozeCapability()],
  registeredActions = [] as RegisteredAction[],
  onRunAction = () => {},
}: {
  capabilities?: Capability[];
  registeredActions?: RegisteredAction[];
  onRunAction?: (action: RegisteredAction) => void;
}) {
  return render(
    <CapabilitiesView
      capabilities={capabilities}
      assistantCapabilities={[]}
      assistantInspection={null}
      assistantInspecting={false}
      onAssistantInspect={() => {}}
      checkingId={null}
      checkingAll={false}
      remediatingId={null}
      capabilityDetails={{}}
      registeredActions={registeredActions}
      executingAction={null}
      onCheck={() => {}}
      onCheckAll={() => {}}
      onRemediate={() => {}}
      onRunAction={onRunAction}
      permissionStatus={null}
      permissionBusy={null}
      onGrantPermission={() => {}}
      onDenyPermission={() => {}}
      onRevokePermission={() => {}}
      onCompleteOnboarding={() => {}}
    />,
  );
}

describe('registered action grouping', () => {
  function action(id: string): RegisteredAction {
    return {
      id,
      description: id,
      risk: 'MEDIUM',
      requires_approval: false,
      model_callable: false,
    };
  }

  it('never labels Core actions as device actions', () => {
    view({
      registeredActions: [action('provider.credential.save'), action('memory.save')],
    });

    expect(screen.getByText('مدل، ارائه‌دهنده و مجوز')).toBeTruthy();
    expect(screen.getByText('حافظه، دانش و فضای پروژه')).toBeTruthy();
    expect(screen.queryByText(/^دستگاه —/)).toBeNull();
  });

  it('puts a real device action under the device heading', () => {
    view({ registeredActions: [action('shizuku.doze.whitelist'), action('provider.setup')] });

    expect(screen.getByText('دستگاه — Termux:API، شیزوکو و شل')).toBeTruthy();
    expect(screen.getByText('shizuku.doze.whitelist')).toBeTruthy();
    expect(screen.getByText('provider.setup')).toBeTruthy();
  });

  it('keeps an unknown action visible instead of dropping it', () => {
    view({ registeredActions: [action('future.thing.do')] });

    expect(screen.getByText('سایر عملیات Core')).toBeTruthy();
    expect(screen.getByText('future.thing.do')).toBeTruthy();
  });
});

describe('capability remediation card', () => {
  it('names the real typed action instead of a no-op "fix automatically" button', () => {
    const onRunAction = vi.fn();
    view({ registeredActions: [dozeAction()], onRunAction });

    const button = screen.getByRole('button', { name: /تأیید و اجرا/ });
    fireEvent.click(button);
    expect(onRunAction).toHaveBeenCalledTimes(1);
    expect(onRunAction.mock.calls[0][0].id).toBe('shizuku.doze.whitelist');
    expect(screen.queryByText('رفع خودکار')).toBeNull();
  });

  it('explains a missing device-action registration and offers only a re-check', () => {
    view({ registeredActions: [] });

    // Professional fallback: the real Android battery settings path, not a
    // global flag flip + runtime restart the owner should never need here.
    expect(screen.getByText(/بدون محدودیت/)).toBeTruthy();
    expect(screen.queryByText(/XGPT_ENABLE_TERMUX_ACTIONS=1/)).toBeNull();
    expect(screen.getByRole('button', { name: /بررسی مجدد/ })).toBeTruthy();
    expect(screen.queryByText('رفع خودکار')).toBeNull();
    expect(screen.queryByRole('button', { name: /تأیید و اجرا/ })).toBeNull();
  });
});
