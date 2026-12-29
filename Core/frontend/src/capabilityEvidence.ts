import type { AssistantCapability, Capability } from './api';

/**
 * Evidence helpers for the assistant/device tabs.
 *
 * The dashboard never guesses a runtime from its own path: every label below is
 * derived from a probe's own `environment` / `uid` fields. Native Termux and
 * Ubuntu/PRoot stay distinct, and an unchecked capability is reported as
 * unchecked rather than as a broken Shizuku bridge.
 */

const RUNTIME_LABELS: Record<string, string> = {
  NATIVE_TERMUX: 'Termux بومی',
  UBUNTU_PROOT: 'Ubuntu / PRoot',
  OTHER: 'محیط دیگر',
  UNKNOWN: 'نامشخص',
  // Historic lowercase values, kept so older saved evidence stays readable.
  termux: 'Termux بومی',
  proot: 'Ubuntu / PRoot',
};

export function runtimeEnvironmentLabel(value: unknown): string {
  const key = String(value ?? '').trim().toUpperCase();
  if (key === 'TERMUX') return RUNTIME_LABELS.NATIVE_TERMUX;
  if (key === 'PROOT') return RUNTIME_LABELS.UBUNTU_PROOT;
  return RUNTIME_LABELS[key] ?? RUNTIME_LABELS.UNKNOWN;
}

export type BridgeEvidence = {
  environment: string;
  label: string;
  uid: string | null;
  available: boolean;
  availability: string;
};

export function bridgeEvidence(
  capabilities: AssistantCapability[],
): BridgeEvidence | null {
  const bridge = capabilities.find((item) => item.capability_id === 'termux.shizuku');
  if (!bridge) return null;
  const evidence = bridge.evidence ?? {};
  const rawEnvironment = evidence.environment ?? bridge.runtime_environment;
  const uid = typeof evidence.uid === 'string' && evidence.uid.startsWith('uid=')
    ? evidence.uid
    : null;
  return {
    environment: String(rawEnvironment ?? 'UNKNOWN'),
    label: runtimeEnvironmentLabel(rawEnvironment),
    uid,
    available: bridge.availability === 'AVAILABLE',
    availability: bridge.availability,
  };
}

const AVAILABILITY_LABELS: Record<string, string> = {
  AVAILABLE: 'در دسترس',
  DEGRADED: 'مختل',
  BLOCKED: 'مسدود',
  UNAVAILABLE: 'در دسترس نیست',
  UNKNOWN: 'نامشخص',
};

export function availabilityLabel(value: string): string {
  return AVAILABILITY_LABELS[value] ?? value;
}

/**
 * The terminal panel is visible even when Core has not registered the shell
 * action. Say so explicitly instead of letting every command fail with 403.
 */
export function shellExecNotice(enabled: boolean | null | undefined): string | null {
  if (enabled === true) return null;
  if (enabled === false) {
    return 'درگاه shell در این Runtime غیرفعال است. هیچ دستوری اجرا نمیشود. '
      + 'برای فعالسازی آگاهانه، متغیر XGPT_ENABLE_SHELL_EXEC=1 تنظیم و Runtime را '
      + 'راهاندازی دوباره کنید؛ XGPT آن را خودکار تغییر نمیدهد.';
  }
  return 'وضعیت درگاه shell هنوز از Core خوانده نشده است؛ تا مشخص شدن وضعیت، اجرای دستور متوقف است.';
}

/**
 * The interactive PTY has its own gate. It must never reuse the model-shell
 * copy: enabling a human terminal and enabling the model's shell are two
 * different decisions with different environment variables.
 */
export function terminalNotice(enabled: boolean | null | undefined): string | null {
  if (enabled === true) return null;
  if (enabled === false) {
    return 'ترمینال تعاملی در این Runtime غیرفعال است. برای فعال‌سازی آگاهانه، '
      + 'متغیر XGPT_ENABLE_TERMINAL_SESSIONS=1 تنظیم و Runtime را دوباره راه‌اندازی کنید.';
  }
  return 'وضعیت ترمینال هنوز از Core خوانده نشده است؛ تا مشخص شدن وضعیت، نشستی باز نمی‌شود.';
}

/**
 * Capabilities whose only real fix is a typed Core action. A re-probe can never
 * change them, so the card must offer the action or explain why it is absent.
 */
const MUTATION_ACTIONS: Record<string, string> = {
  'shizuku.doze.whitelist': 'shizuku.doze.whitelist',
};

export type RemediationCapability = Pick<
  Capability,
  'id' | 'state' | 'probe_refused' | 'user_consent' | 'transport' | 'test_detail'
>;

export type RemediationPlan =
  | { kind: 'action'; actionId: string; label: string }
  | { kind: 'unregistered'; actionId: string; text: string }
  | { kind: 'inactive'; actionId: string; text: string }
  | { kind: 'recheck'; label: string };

/**
 * Canonical Dashboard guidance for a blocked capability.
 *
 * `shizuku.doze.whitelist` is registered only when device actions are enabled
 * (`XGPT_ENABLE_TERMUX_ACTIONS=1`). Before this check the card offered a
 * "fix automatically" button that only re-probed, so the owner could tap it
 * forever while nothing changed. The plan now names the exact action, or the
 * exact reason the action does not exist.
 */
export function remediationPlan(
  capability: RemediationCapability,
  registeredActionIds: readonly string[],
): RemediationPlan {
  const actionId = MUTATION_ACTIONS[capability.id];
  const recheck: RemediationPlan = { kind: 'recheck', label: 'بررسی مجدد' };
  if (capability.state === 'PERMISSION_REQUIRED' && !actionId) {
    // Without a typed remediation action a bare "recheck" button is a dead
    // end: re-probing can never grant the Android permission. Name the real
    // gate; the card's recheck stays useful only after the owner grants it.
    // (Capabilities WITH a typed action keep the action path below — e.g.
    // the Doze exemption, which is exactly the permission being granted.)
    return {
      kind: 'inactive',
      actionId: capability.id,
      text:
        'این قابلیت منتظر اجازهٔ واقعی شماست (مثل مجوز اندروید یا معافیت از '
        + 'بهینه‌سازی باتری) و عملیات تایپ‌شده‌ای برای اعطای خودکار آن ثبت '
        + 'نشده است. از مرکز مجوزها اقدام کنید؛ سپس «بررسی مجدد» نتیجه را '
        + 'تازه می‌کند.',
    };
  }
  if (!actionId || capability.state === 'AVAILABLE') return recheck;

  if (!registeredActionIds.includes(actionId)) {
    return {
      kind: 'unregistered',
      actionId,
      text:
        'عملیات تایپ‌شدهٔ معاف‌سازی در این Runtime ثبت نشده است، چون پل شیزوکو (rish) '
        + 'در دسترس نیست. روش دستی: تنظیمات اندروید ← برنامه‌ها ← XGPT ← باتری ← '
        + '«بدون محدودیت»؛ برای Termux و Shizuku هم همین مسیر. سپس «بررسی مجدد» نتیجه '
        + 'را تازه می‌کند. این قابلیت هیچ‌وقت بدون تأیید یک‌بارمصرف شما اجرا نمی‌شود.',
    };
  }
  if (capability.probe_refused) {
    return {
      kind: 'inactive',
      actionId,
      text: `مرکز مجوزها اجازهٔ بررسی این قابلیت را رد کرده است: ${capability.probe_refused}`,
    };
  }
  if (capability.user_consent !== 'GRANTED') {
    return {
      kind: 'inactive',
      actionId,
      text:
        'گروه «عملیات پیشرفته» در مرکز مجوزها تأیید نشده است. تا زمانی که مالک '
        + 'آن را تأیید نکند عملیات قابل اجرا نیست و XGPT آن را خودکار فعال نمیکند.',
    };
  }
  const detail = capability.test_detail ?? {};
  const detailTransport = typeof detail.transport === 'string' ? detail.transport : null;
  const liveProbe =
    capability.state !== 'UNKNOWN'
    && (capability.transport === 'rish' || detailTransport === 'rish');
  if (!liveProbe) {
    return {
      kind: 'inactive',
      actionId,
      text:
        'هیچ شواهد زندهای از اتصال شیزوکو برای این قابلیت ثبت نشده است. '
        + 'اپ Shizuku را باز کنید، Start بزنید و مجوز Termux/XGPT را تأیید کنید، '
        + 'سپس «بررسی مجدد» را بزنید؛ تا آن زمان دکمهای برای اجرا نمایش داده نمیشود.',
    };
  }
  return { kind: 'action', actionId, label: 'تأیید و اجرا' };
}

export type ShizukuGuidance = {
  tone: 'info' | 'warning';
  text: string;
};

function shortReason(reason: string | null | undefined): string {
  const text = String(reason ?? '').replace(/\s+/g, ' ').trim();
  return text ? ` ${text.slice(0, 160)}` : '';
}

/**
 * Professional, evidence-aware guidance. It never claims a missing bridge when
 * the capability has not been probed yet, and it explains the PRoot DEX false
 * positive instead of asking the user to restart a working Shizuku service.
 */
export function shizukuGuidance(
  capability: Pick<Capability, 'state'> | null | undefined,
  reason: string | null | undefined,
  detail: Record<string, unknown> | null | undefined,
): ShizukuGuidance | null {
  const state = String(capability?.state ?? 'UNKNOWN');
  if (state === 'AVAILABLE') return null;

  const environment = String(detail?.environment ?? '').toUpperCase();
  const message = shortReason(reason);

  if (state === 'UNKNOWN') {
    return {
      tone: 'info',
      text:
        'هنوز بررسی زندهای برای پل شیزوکو ثبت نشده است. با دکمهٔ «بررسی زندهٔ گوشی» '
        + 'یا «بررسی اکنون» شواهد را جمعآوری کنید؛ تا آن زمان وضعیت نامشخص است، نه قطع.',
    };
  }

  if (
    environment === 'UBUNTU_PROOT'
    && /writable|dex|app_process|rish/i.test(`${reason ?? ''}`)
  ) {
    return {
      tone: 'info',
      text:
        'در Ubuntu/PRoot لانچر رسمی rish مجوز فایل DEX را نادرست تشخیص میدهد. '
        + 'XGPT از همان ShizukuShellLoader با /system/bin/app_process استفاده میکند '
        + 'و نیازی به راهاندازی دوبارهٔ سرویس نیست.' + message,
    };
  }

  if (
    state === 'BLOCKED_BY_SYSTEM'
    || state === 'DISCONNECTED'
    || state === 'NOT_CONFIGURED'
    || state === 'PERMISSION_REQUIRED'
    || state === 'NOT_INSTALLED'
  ) {
    return {
      tone: 'warning',
      text:
        'اپ Shizuku را باز کنید و Start را بزنید، سپس مجوز دسترسی به Termux را تأیید '
        + 'کنید. در MIUI اگر لازم است محدودیت باتری Termux/Shizuku را بردارید و دوباره '
        + 'بررسی کنید. XGPT هیچ تنظیمی را خودکار تغییر نمیدهد.' + message,
    };
  }

  return { tone: 'warning', text: `پل شیزوکو پاسخ نداد.${message}` };
}
