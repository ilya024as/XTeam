import { describe, expect, it } from 'vitest';
import {
  availabilityLabel,
  bridgeEvidence,
  remediationPlan,
  runtimeEnvironmentLabel,
  shizukuGuidance,
  shellExecNotice,
  terminalNotice,
} from './capabilityEvidence';
import type { AssistantCapability } from './api';
import type { RemediationCapability } from './capabilityEvidence';

function dozePlanInput(
  overrides: Partial<RemediationCapability> = {},
): RemediationCapability {
  return {
    id: 'shizuku.doze.whitelist',
    state: 'PERMISSION_REQUIRED',
    probe_refused: undefined,
    user_consent: 'GRANTED',
    transport: 'rish',
    test_detail: { packages: {}, missing: ['com.xgpt.os'] },
    ...overrides,
  };
}

function bridge(
  availability: AssistantCapability['availability'],
  environment: string,
  evidence: Record<string, unknown> | null,
  runtimeEnvironment = environment,
): AssistantCapability {
  return {
    capability_id: 'termux.shizuku',
    name: 'Shizuku bridge',
    provider: 'shizuku-rish',
    environment: 'Android System / Shizuku',
    runtime_environment: runtimeEnvironment,
    availability,
    permission_status: 'GRANTED',
    last_verified_at: null,
    evidence,
    error: null,
    supported_actions: [],
    risk_level: 'LOW',
  };
}

describe('evidence-backed runtime presentation', () => {
  it('uses canonical environment labels and keeps native/PRoot distinct', () => {
    expect(runtimeEnvironmentLabel('NATIVE_TERMUX')).toBe('Termux بومی');
    expect(runtimeEnvironmentLabel('UBUNTU_PROOT')).toBe('Ubuntu / PRoot');
    expect(runtimeEnvironmentLabel('termux')).toBe('Termux بومی');
    expect(runtimeEnvironmentLabel('proot')).toBe('Ubuntu / PRoot');
    expect(runtimeEnvironmentLabel(null)).toBe('نامشخص');
    expect(runtimeEnvironmentLabel('NATIVE_TERMUX')).not.toBe(
      runtimeEnvironmentLabel('UBUNTU_PROOT'),
    );
  });

  it('reads bridge environment and uid only from probe evidence', () => {
    const evidence = bridge(
      'AVAILABLE',
      'NATIVE_TERMUX',
      { bridge: 'rish', environment: 'NATIVE_TERMUX', uid: 'uid=2000(shell)' },
    );
    const result = bridgeEvidence([evidence]);
    expect(result).toEqual({
      environment: 'NATIVE_TERMUX',
      label: 'Termux بومی',
      uid: 'uid=2000(shell)',
      available: true,
      availability: 'AVAILABLE',
    });
    expect(bridgeEvidence([])).toBeNull();
    expect(availabilityLabel('UNKNOWN')).toBe('نامشخص');
  });

  it('does not call an unchecked bridge disconnected', () => {
    const guidance = shizukuGuidance(
      { state: 'UNKNOWN' },
      null,
      null,
    );
    expect(guidance?.tone).toBe('info');
    expect(guidance?.text).toContain('نامشخص');
    expect(guidance?.text).not.toContain('Start');
  });

  it('explains the PRoot writable-DEX false positive instead of restarting Shizuku', () => {
    const guidance = shizukuGuidance(
      { state: 'DISCONNECTED' },
      'On Android 14+, app_process cannot load writable dex',
      { environment: 'UBUNTU_PROOT' },
    );
    expect(guidance?.tone).toBe('info');
    expect(guidance?.text).toContain('app_process');
    expect(guidance?.text).not.toContain('Start را بزنید');
  });

  it('tells the truth when the shell gateway is disabled or unknown', () => {
    expect(shellExecNotice(true)).toBeNull();
    expect(shellExecNotice(false)).toContain('XGPT_ENABLE_SHELL_EXEC=1');
    expect(shellExecNotice(false)).toContain('غیرفعال');
    expect(shellExecNotice(null)).toContain('هنوز');
  });

  it('uses a separate, honest gate for the human terminal', () => {
    expect(terminalNotice(true)).toBeNull();
    expect(terminalNotice(false)).toContain('XGPT_ENABLE_TERMINAL_SESSIONS=1');
    expect(terminalNotice(false)).not.toContain('XGPT_ENABLE_SHELL_EXEC');
    expect(terminalNotice(null)).toContain('هنوز');
  });

  it('keeps concrete remediation guidance for a genuinely blocked bridge', () => {
    expect(
      shizukuGuidance({ state: 'AVAILABLE' }, null, { environment: 'NATIVE_TERMUX' }),
    ).toBeNull();
    const guidance = shizukuGuidance(
      { state: 'BLOCKED_BY_SYSTEM' },
      'Request timeout',
      { environment: 'NATIVE_TERMUX' },
    );
    expect(guidance?.tone).toBe('warning');
    expect(guidance?.text).toContain('Start');
    expect(guidance?.text).toContain('Request timeout');
  });

  it('offers the typed Doze action only when all real conditions hold', () => {
    const plan = remediationPlan(dozePlanInput(), ['shizuku.doze.whitelist', 'vibrate']);
    expect(plan).toEqual({
      kind: 'action',
      actionId: 'shizuku.doze.whitelist',
      label: 'تأیید و اجرا',
    });
  });

  it('withholds the action when the Permission Center vetoed the probe', () => {
    const plan = remediationPlan(
      dozePlanInput({ probe_refused: 'شما این گروه را مسدود کرده اید' }),
      ['shizuku.doze.whitelist'],
    );
    expect(plan.kind).toBe('inactive');
    if (plan.kind !== 'inactive') throw new Error('expected inactive plan');
    expect(plan.text).toContain('مسدود کرده اید');
  });

  it('withholds the action without granted consent or live Shizuku evidence', () => {
    const noConsent = remediationPlan(dozePlanInput({ user_consent: 'NOT_REQUESTED' }), [
      'shizuku.doze.whitelist',
    ]);
    expect(noConsent.kind).toBe('inactive');

    const noProbe = remediationPlan(
      dozePlanInput({ state: 'UNKNOWN', transport: 'none', test_detail: null }),
      ['shizuku.doze.whitelist'],
    );
    expect(noProbe.kind).toBe('inactive');
    if (noProbe.kind !== 'inactive') throw new Error('expected inactive plan');
    expect(noProbe.text).toContain('شواهد زندهای');
  });

  it('gives manual Android steps when the typed action is not registered', () => {
    const plan = remediationPlan(dozePlanInput(), ['vibrate']);
    expect(plan.kind).toBe('unregistered');
    if (plan.kind !== 'unregistered') throw new Error('expected unregistered plan');
    expect(plan.actionId).toBe('shizuku.doze.whitelist');
    // The old text sent the owner to flip a global env flag and restart the
    // runtime; the professional fallback is the real Android settings path.
    expect(plan.text).not.toContain('XGPT_ENABLE_TERMUX_ACTIONS=1');
    expect(plan.text).toContain('بدون محدودیت');
    expect(plan.text).toContain('rish');
  });

  it('never invents a mutation action for other capabilities', () => {
    // No typed action exists for this capability and it waits on a real
    // permission: a bare recheck button would be a dead end, so the plan
    // names the permission gate instead of inventing an action.
    const plan = remediationPlan({ ...dozePlanInput(), id: 'shizuku.network' }, [
      'shizuku.doze.whitelist',
    ]);
    expect(plan.kind).toBe('inactive');
    if (plan.kind !== 'inactive') throw new Error('expected inactive plan');
    expect(plan.text).toContain('منتظر اجازهٔ واقعی');
    expect(remediationPlan(dozePlanInput({ state: 'AVAILABLE' }), [])).toEqual({
      kind: 'recheck',
      label: 'بررسی مجدد',
    });
  });
});
