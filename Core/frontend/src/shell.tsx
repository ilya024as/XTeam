/**
 * Shell primitives shared by every dashboard view.
 *
 * These used to live at the top of `App.tsx`, which forced every extracted
 * panel to either import the god module (a cycle) or duplicate them. They hold
 * no state and take only props, so they move out with no behaviour change.
 */

import type { ReactNode } from 'react';
import { ApiError, type Capability, type RuntimeHealth } from './api';
import { Icon } from './Icon';
import { capabilityState } from './presentation';

export type Notice = {
  title: string;
  message: string;
  tone: 'success' | 'warning' | 'danger';
};
export function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) {
    // Reaching here means the dashboard threw while rendering or parsing a
    // response that arrived fine. Calling that a lost Runtime connection (as
    // this did) sent the owner chasing the network for a client-side bug — the
    // Git Sync panel did exactly that while `GET /update/git-sync` returned 200.
    return `خطای داخلی رابط کاربری: ${error.message}`;
  }
  return 'پاسخ نامشخص از Runtime دریافت شد؛ یک بار صفحه را تازه کنید.';
}

export function StatusBadge({
  label,
  tone,
}: {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral';
}) {
  return (
    <span
      className={`pill pill-${tone}`}
      aria-label={label}
    >
      <span className="pill-dot" /> {label}
    </span>
  );
}

/* BrandMark: one emerald token keeps the mark aligned with the UI accent. */
export function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div
      className={`brand-lockup${compact ? ' brand-compact' : ''}`}
      aria-label="XGPT OS"
    >
      <div className="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 48 48" fill="none">
          <circle cx="24" cy="24" r="17" stroke="var(--brand-primary)" strokeWidth="2.5" />
          <path
            d="m17 17 14 14M31 17 17 31"
            stroke="var(--brand-primary)"
            strokeWidth="3.5"
            strokeLinecap="round"
          />
          <circle cx="24" cy="24" r="2.5" fill="#0f172a" />
        </svg>
      </div>
      <div className="brand-wordmark">
        <span>XGPT <span className="brand-light">OS</span></span>
        {!compact && <small>دستیار شخصی محلی</small>}
      </div>
    </div>
  );
}

export function ConnectionStatus({
  health,
  authenticated,
  backendError,
}: {
  health: RuntimeHealth | null;
  authenticated: boolean;
  backendError?: string | null;
}) {
  // A binary "connected / unknown" pill was dishonest: a degraded runtime was
  // called unknown, and a red error strip could sit under a neutral pill.
  // Every state below maps to a real, observable fact.
  let tone: 'success' | 'warning' | 'danger' | 'neutral' = 'neutral';
  let label = 'در حال بررسی اتصال…';
  let chip = 'waiting';
  if (!authenticated) {
    tone = 'warning';
    label = 'نیازمند ورود';
    chip = 'warning';
  } else if (health?.status === 'ok') {
    tone = 'success';
    label = 'Runtime متصل';
    chip = 'success';
  } else if (health?.status === 'degraded') {
    tone = 'warning';
    label = 'Runtime مختل';
    chip = 'warning';
  } else if (health === null && backendError) {
    tone = 'danger';
    label = 'آفلاین';
    chip = 'danger';
  }
  return (
    <div
      className={`pill pill-${tone}${chip === 'waiting' ? ' pill-waiting' : ''}`}
      title={health?.service ?? backendError ?? 'وضعیت API'}
      role="status"
      aria-live="polite"
    >
      <span className="pill-dot" /> {label}
    </div>
  );
}

/** Read-only Shizuku sensor surface, shared by the desktop and mobile rails. */
export function ShizukuBadge({ capabilities }: { capabilities: Capability[] }) {
  const item = capabilities.find((entry) => entry.id === 'termux.shizuku');
  const state = capabilityState(item?.state ?? 'UNKNOWN');
  return (
    <span
      className={`pill pill-${state.tone} shizuku-rail-badge`}
      title={item?.failure_reason ?? item?.description ?? 'وضعیت اتصال Shizuku'}
      role="status"
      aria-live="polite"
    >
      <span className="pill-dot" /> Shizuku · {state.label}
    </span>
  );
}

export function NoticeBanner({
  notice,
  onClose,
}: {
  notice: Notice;
  onClose?: () => void;
}) {
  return (
    <div
      className={`notice notice-${notice.tone}`}
      role="status"
      aria-live="polite"
    >
      <Icon
        name={notice.tone === 'success' ? 'check' : 'alert'}
        size={17}
      />
      <div>
        <strong>{notice.title}</strong>
        <span>{notice.message}</span>
      </div>
      {onClose && (
        <button
          className="icon-button notice-close"
          onClick={onClose}
          aria-label="بستن پیام"
        >
          <Icon name="close" size={16} />
        </button>
      )}
    </div>
  );
}

export function SectionHeading({
  eyebrow,
  title,
  description,
  trailing,
}: {
  eyebrow: string;
  title: string;
  description: string;
  trailing?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {trailing}
    </div>
  );
}
