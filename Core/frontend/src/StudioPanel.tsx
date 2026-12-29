import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { api, ApiError, type UIAuditSnapshot, type UIFinding } from './api';
import { Icon } from './Icon';

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با Runtime برقرار نشد.';
}

const STATE_LABELS: Record<string, string> = {
  PASS: 'سالم',
  WARN: 'نیازمند بهبود',
  FAIL: 'خراب',
};

const STATE_TONE: Record<string, string> = {
  PASS: 'good',
  WARN: 'warn',
  FAIL: 'bad',
};

const PRIORITY_LABELS: Record<number, string> = {
  5: 'بحرانی',
  4: 'بالا',
  3: 'متوسط',
  2: 'کم',
  1: 'اختیاری',
};

function ScoreRing({ score }: { score: number }) {
  const tone = score >= 85 ? '#10b981' : score >= 60 ? '#f59e0b' : '#ef4444';
  return (
    <div
      className="st-ring"
      style={{
        background: `conic-gradient(${tone} ${score * 3.6}deg, rgba(148,163,184,0.16) 0deg)`,
      }}
      role="img"
      aria-label={`امتیاز طراحی ${score} از ۱۰۰`}
    >
      <div className="st-ring-inner">
        <strong>{score}</strong>
        <span>از ۱۰۰</span>
      </div>
    </div>
  );
}

function FindingRow({ finding }: { finding: UIFinding }) {
  return (
    <li className={`st-finding st-finding-${STATE_TONE[finding.state] ?? 'muted'}`}>
      <span className={`st-finding-dot st-dot-${STATE_TONE[finding.state] ?? 'muted'}`} />
      <div className="st-finding-main">
        <div className="st-finding-head">
          <strong>{finding.title}</strong>
          <span className={`st-badge st-badge-${STATE_TONE[finding.state] ?? 'muted'}`}>
            {STATE_LABELS[finding.state] ?? finding.state}
          </span>
        </div>
        <small dir="auto">{finding.detail}</small>
        {finding.state !== 'PASS' && finding.recommendation && (
          <p className="st-finding-action">{finding.recommendation}</p>
        )}
      </div>
    </li>
  );
}

/**
 * «استودیو» — the dashboard's own design and tooling audit.
 *
 * This is XGPT explaining what the interface still lacks, measured from the real
 * repository tree (components, tokens, dependencies, tests, bundle) rather than
 * from a generic checklist.
 */
export function StudioPanel({ onNavigate }: { onNavigate?: (view: 'gateway') => void }) {
  const [audit, setAudit] = useState<UIAuditSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    api
      .uiAudit()
      .then((snapshot) => {
        if (alive) setAudit(snapshot);
      })
      .catch((thrown) => {
        if (alive) setError(errorText(thrown));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const tone = audit ? (audit.score >= 85 ? 'good' : audit.score >= 60 ? 'warn' : 'bad') : 'muted';

  return (
    <motion.section
      className="st-panel"
      aria-label="استودیو طراحی"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: 'easeOut' }}
    >
      <header className="st-hero">
        <div className="st-hero-copy">
          <p className="eyebrow">استودیو</p>
          <h1>مغز طراحی XGPT</h1>
          <p>
            اندازه‌گیری واقعی از کد داشبورد: کتابخانه‌ها، توکن‌ها، انیمیشن، دسترس‌پذیری،
            تست‌ها و باندل. هر پیشنهاد یک اقدام مشخص دارد، نه یک شعار.
          </p>
        </div>
        {audit && (
          <div className={`st-score st-score-${tone}`}>
            <ScoreRing score={audit.score} />
            <div className="st-score-meta">
              <strong>
                {tone === 'good' ? 'آمادهٔ ارائه' : tone === 'warn' ? 'در حال بلوغ' : 'نیازمند کار'}
              </strong>
              <span>
                {audit.counts.pass} سالم · {audit.counts.warn} هشدار · {audit.counts.fail} خراب
              </span>
            </div>
          </div>
        )}
      </header>

      {error && <div className="notice notice-danger">{error}</div>}
      {loading && !audit && <p className="muted-copy">در حال اندازه‌گیری داشبورد…</p>}

      {audit && (
        <>
          <section className="st-section">
            <div className="panel-heading">
              <div>
                <p className="eyebrow">اولویت‌ها</p>
                <h2>چه چیزی باید بعد انجام شود</h2>
              </div>
              <span className="st-count">{audit.recommendations.length} اقدام</span>
            </div>
            {audit.recommendations.length === 0 ? (
              <p className="muted-copy">هیچ شکاف اندازه‌گیری‌شده‌ای باقی نمانده است.</p>
            ) : (
              <ol className="st-actions">
                {audit.recommendations.map((item, index) => (
                  <motion.li
                    key={item.id}
                    className={`st-action st-action-${STATE_TONE[item.state] ?? 'muted'}`}
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ duration: 0.25, delay: index * 0.04 }}
                  >
                    <span className="st-action-index">{index + 1}</span>
                    <div className="st-action-main">
                      <div className="st-action-head">
                        <strong>{item.title}</strong>
                        <span className={`st-badge st-badge-${STATE_TONE[item.state] ?? 'muted'}`}>
                          {PRIORITY_LABELS[item.priority] ?? `اولویت ${item.priority}`}
                        </span>
                      </div>
                      <p>{item.action}</p>
                    </div>
                  </motion.li>
                ))}
              </ol>
            )}
          </section>

          <div className="st-grid">
            <section className="panel-card st-findings-card">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">شواهد</p>
                  <h2>همهٔ بررسی‌ها</h2>
                </div>
              </div>
              <ul className="st-findings">
                {audit.findings.map((item) => (
                  <FindingRow key={item.id} finding={item} />
                ))}
              </ul>
            </section>

            <section className="panel-card st-inventory">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">موجودی</p>
                  <h2>ابزارها و اجزا</h2>
                </div>
              </div>
              <div className="st-inventory-stats">
                <span>
                  <strong>{audit.inventory.components.length}</strong>
                  کامپوننت
                </span>
                <span>
                  <strong>{audit.inventory.tests.length}</strong>
                  فایل تست
                </span>
                <span>
                  <strong>{audit.inventory.tokens.length}</strong>
                  توکن طراحی
                </span>
              </div>
              <p className="st-inventory-label">کتابخانه‌ها</p>
              <div className="st-chips">
                {audit.inventory.dependencies.map((dep) => (
                  <span key={dep} className="st-chip" dir="ltr">
                    {dep}
                  </span>
                ))}
              </div>
              {onNavigate && (
                <button
                  type="button"
                  className="button button-quiet button-wide st-manage"
                  onClick={() => onNavigate('gateway')}
                >
                  <Icon name="activity" size={15} /> مدیریت اتصال مدل‌ها
                </button>
              )}
            </section>
          </div>
        </>
      )}
    </motion.section>
  );
}
