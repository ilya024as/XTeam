import type { FreeTierReport } from './api';

/**
 * Quota reality from the local ledger, never a provider's advertised limit.
 *
 * Every number here was counted by this process: attempts it made, routes it
 * is cooling down, routes it already spent.  With no configured ceiling the
 * bar says so instead of inventing a "remaining" figure, because a made-up
 * number is exactly how a free user ends up surprised by a 429.
 */
export function FreeTierBar({ report }: { report: FreeTierReport | null }) {
  if (!report || !report.enabled) return null;

  const attempts = report.routes.reduce((sum, route) => sum + route.attempts, 0);
  const cooling = report.routes.filter((route) => route.cooldown_remaining_seconds > 0);
  const exhausted = report.routes.filter((route) => route.exhausted);
  const noCeiling = report.daily_attempts_limit === 0 && report.daily_tokens_limit === 0;

  return (
    <div className="gateway-free-tier" data-testid="free-tier-report">
      <span>
        سهمیهٔ مصرف‌شدهٔ امروز: {attempts} تلاش
        {report.daily_attempts_limit > 0 && ` از ${report.daily_attempts_limit}`}
      </span>
      {cooling.length > 0 && (
        <span>
          {' '}
          · در خنک‌سازی:{' '}
          <span dir="ltr">{cooling.map((route) => route.route_key).join(', ')}</span>
        </span>
      )}
      {exhausted.length > 0 && (
        <span>
          {' '}
          · تمام‌شده:{' '}
          <span dir="ltr">{exhausted.map((route) => route.route_key).join(', ')}</span>
        </span>
      )}
      {noCeiling && <span> · سقف روزانه‌ای تنظیم نشده؛ فقط آرام‌سازی و خنک‌سازی فعال است.</span>}
    </div>
  );
}
