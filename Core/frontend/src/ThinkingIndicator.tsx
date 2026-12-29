import { useEffect, useMemo, useState } from 'react';
import { type MissionEvent } from './api';

/**
 * The moment between "sent" and "first token":
 *
 * A local model can take several seconds to answer, and a bare spinner made
 * that wait feel like a hang. This card narrates what the runtime is actually
 * doing — the last real mission milestone, not a decorative guess — with a
 * calm orb so the wait reads as work rather than as latency.
 */

const STAGE_BY_EVENT: Record<string, string> = {
  request_received: 'دریافت درخواست',
  intent_classified: 'درک نیت',
  intent_recognized: 'تشخیص نیت',
  memory_retrieved: 'یادآوری حافظه',
  model_selected: 'انتخاب مدل',
  route_skipped: 'مسیریابی',
  fallback_selected: 'مسیر جایگزین',
  provider_request_started: 'اتصال به ارائه‌دهنده',
  provider_retry: 'تلاش دوباره',
  provider_succeeded: 'پاسخ از ارائه‌دهنده',
  tool_call: 'اجرای ابزار',
  tool_result: 'جمع‌بندی نتیجهٔ ابزار',
  verification_started: 'بررسی صحت',
  verification_passed: 'تأیید صحت',
  verification_failed: 'بازبینی لازم است',
  mission_plan_ready: 'آماده‌سازی طرح',
  assistant_reasoning: 'فکر کردن',
  thinking_summary: 'خلاصهٔ فکر',
  mission_awaiting_approval: 'انتظار تأیید شما',
  autopilot_awaiting_approval: 'انتظار تأیید شما',
};

/** Idle narration used before the first milestone arrives. */
const WARMUP_LINES = [
  'در حال خواندن درخواست…',
  'بررسی بافت و حافظه…',
  'انتخاب بهترین مسیر پاسخ…',
  'آماده‌سازی پاسخ…',
];

const WARMUP_EVERY_MS = 2800;

function faDigits(value: string): string {
  return value.replace(/\d/g, (digit) => '۰۱۲۳۴۵۶۷۸۹'[Number(digit)]);
}

export function ThinkingIndicator({
  events,
  active,
  reducedMotion = false,
}: {
  events: MissionEvent[];
  active: boolean;
  reducedMotion?: boolean;
}) {
  const [warmup, setWarmup] = useState(0);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    if (!active) {
      setSeconds(0);
      return;
    }
    const started = Date.now();
    const timer = window.setInterval(() => {
      setSeconds(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [active]);

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(
      () => setWarmup((value) => (value + 1) % WARMUP_LINES.length),
      WARMUP_EVERY_MS,
    );
    return () => window.clearInterval(timer);
  }, [active]);

  const latest = useMemo(() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (event.event_type === 'assistant_delta') continue;
      if (event.event_type === 'assistant_reasoning') continue;
      if (event.event_type === 'request_received') continue;
      return event;
    }
    return null;
  }, [events]);

  if (!active) return null;

  const stage = latest ? STAGE_BY_EVENT[latest.event_type] ?? null : null;
  const title = stage ?? WARMUP_LINES[warmup];
  const detail =
    latest?.event_type === 'thinking_summary'
      ? String(latest.data?.summary ?? latest.message ?? '').trim()
      : latest?.message?.trim();
  const showDetail = Boolean(detail) && detail !== title;

  return (
    <div
      className={`thinking-card${reducedMotion ? ' thinking-card-calm' : ''}`}
      role="status"
      aria-live="polite"
      aria-label={`${title}${showDetail ? `، ${detail}` : ''}`}
    >
      <span className="thinking-orb" aria-hidden="true">
        <i />
        <i />
        <b />
      </span>
      <div className="thinking-copy">
        <strong>{title}</strong>
        {showDetail && <small dir="auto">{detail}</small>}
      </div>
      {seconds > 0 && <span className="thinking-time">{faDigits(String(seconds))} ثانیه</span>}
    </div>
  );
}
