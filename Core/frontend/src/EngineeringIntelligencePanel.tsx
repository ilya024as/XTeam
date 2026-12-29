import { type FormEvent, useCallback, useEffect, useState } from 'react';
import {
  api,
  ApiError,
  type AgentTeamPlan,
  type AgentTeamSnapshot,
  type EngineeringFinding,
  type EngineeringImprovement,
  type EngineeringProposal,
  type EngineeringSnapshot,
  type EnvironmentDiagnosisDimension,
  type EnvironmentDiagnosisFinding,
  type RepositoryIntelItem,
  type RepositoryIntelSnapshot,
} from './api';
import { Icon } from './Icon';
import { Tabs, type TabItem } from './components/Tabs';

type EngineeringTab =
  | 'overview'
  | 'weaknesses'
  | 'innovations'
  | 'plans'
  | 'learning'
  | 'environment'
  | 'team'
  | 'repository';

const SEVERITY_LABELS: Record<string, string> = {
  critical: 'بحرانی',
  high: 'بالا',
  medium: 'متوسط',
  low: 'کم',
};

const TASK_STATE_LABELS: Record<string, string> = {
  PENDING: 'در انتظار',
  BLOCKED: 'مسدود',
  READY: 'آماده',
  IN_PROGRESS: 'در حال انجام',
  AWAITING_VERIFICATION: 'در انتظار شاهد',
  COMPLETED: 'تکمیل‌شده',
  FAILED: 'ناموفق',
};

const INTEL_CATEGORY_LABELS: Record<string, string> = {
  ACTIVE: 'فعال',
  REQUIRED: 'الزامی',
  LEGACY: 'قدیمی',
  DUPLICATE: 'تکراری',
  UNUSED: 'بلااستفاده',
  BROKEN: 'خراب',
  INCOMPLETE: 'ناقص',
  GENERATED: 'تولیدشده',
  UNKNOWN: 'نامشخص',
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با موتور مهندسی خودسازمانده برقرار نشد.';
}

function FindingCard({ finding }: { finding: EngineeringFinding }) {
  return (
    <article className={`diagnosis-card diagnosis-${finding.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[finding.severity] ?? finding.severity}
        </span>
        <strong dir="auto">{finding.what}</strong>
        <span className="diagnosis-confidence">{finding.confidence}</span>
        {typeof finding.active === 'boolean' && (
          <span
            className="diagnosis-confidence"
            title={
              finding.last_seen_at
                ? `آخرین مشاهده: ${finding.last_seen_at.slice(0, 10)}`
                : undefined
            }
          >
            {finding.active ? 'فعال' : 'تاریخی'}
          </span>
        )}
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>محل شواهد:</b> {finding.where}
      </p>
      <p className="diagnosis-cause" dir="auto">
        <b>علت:</b> {finding.why}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>اثر:</b> {finding.impact}</span>
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="cpu" size={14} />
        <span><b>اصلاح:</b> {finding.repair}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد · <code dir="ltr">{finding.id}</code></summary>
        <div dir="auto">
          <p>معیار موفقیت: {finding.measurement}</p>
          <p>وابستگی‌ها: {finding.dependencies.join('، ') || '—'}</p>
          {typeof finding.active === 'boolean' && (
            <p>
              وضعیت: {finding.active ? 'فعال' : 'تاریخی'}
              {finding.last_seen_at
                ? ` · آخرین مشاهده: ${finding.last_seen_at.slice(0, 10)}`
                : ''}
              {typeof finding.occurrences_recent === 'number'
                ? ` · تکرار در پنجرهٔ ${finding.recency_window_hours ?? 72} ساعته: ${finding.occurrences_recent}`
                : ''}
              {finding.succeeded_since ? ' · پس از آن موفقیت ثبت شده' : ''}
            </p>
          )}
          <ul>
            {finding.evidence.map((item) => (
              <li key={item} dir="ltr">{item}</li>
            ))}
          </ul>
        </div>
      </details>
    </article>
  );
}

function ProposalCard({ proposal }: { proposal: EngineeringProposal }) {
  return (
    <article className="diagnosis-card diagnosis-info">
      <div className="diagnosis-head">
        <span className="diagnosis-severity">پیشنهاد</span>
        <strong dir="auto">{proposal.title}</strong>
        <span className="diagnosis-confidence">{proposal.status}</span>
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>ترکیب:</b> {proposal.composition.join(' + ')}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>سود قابل اندازهگیری:</b> {proposal.measurable_benefit}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>ارزیابی طراحی · <code dir="ltr">{proposal.id}</code></summary>
        <div dir="auto">
          <p>ارزش کاربر: {proposal.user_value} · امکانپذیری: {proposal.technical_feasibility}</p>
          <p>سازگاری معماری: {proposal.architectural_compatibility} · هزینه: {proposal.implementation_cost}</p>
          <p>امنیت: {proposal.security_implications}</p>
          <p>ریسکها: {proposal.reliability_risks.join('، ') || '—'}</p>
        </div>
      </details>
    </article>
  );
}

function PlanCard({ plan }: { plan: EngineeringImprovement }) {
  return (
    <article className={`upgrade-step upgrade-${plan.severity}`}>
      <div className="upgrade-step-head">
        <strong dir="auto">{plan.id}</strong>
        <span className={`upgrade-chip upgrade-chip-${plan.severity === 'critical' ? 'high' : 'medium'}`}>
          {SEVERITY_LABELS[plan.severity] ?? plan.severity}
        </span>
        <span className="upgrade-chip">{plan.priority}</span>
      </div>
      <p dir="auto"><b>علت ریشهای:</b> {plan.root_cause}</p>
      <p dir="auto"><b>پیادهسازی:</b> {plan.implementation_plan}</p>
      <p dir="auto"><b>آزمون:</b> {plan.test_plan}</p>
      <p dir="auto"><b>بازگشت:</b> {plan.rollback_plan}</p>
      <p dir="auto"><b>تأیید:</b> {plan.approval_requirements}</p>
      <code dir="ltr">{plan.files_likely_change}</code>
    </article>
  );
}

const DIAGNOSIS_LABELS_FA: Record<string, string> = {
  HEALTHY: 'سالم',
  DEGRADED: 'نیازمند توجه',
  ERROR: 'خطا',
  UNKNOWN: 'نامشخص',
  NOT_COLLECTED: 'جمع‌آوری نشده',
  DENIED: 'رد شده',
  NOT_FOUND: 'یافت نشد',
  VERIFIED: 'تأییدشده',
};

function diagnosisLabel(state: string): string {
  return DIAGNOSIS_LABELS_FA[state.toUpperCase()] ?? state;
}

function diagnosisTone(state: string): string {
  const value = state.toUpperCase();
  if (value.includes('VERIFIED') || value === 'HEALTHY') return 'info';
  if (value.includes('ERROR') || value.includes('DENIED') || value.includes('NOT_FOUND')) {
    return 'critical';
  }
  if (value.includes('DEGRADED') || value.includes('NOT_COLLECTED') || value.includes('UNKNOWN')) {
    return 'medium';
  }
  return 'low';
}

function EnvironmentDimensionCard({ item }: { item: EnvironmentDiagnosisDimension }) {
  return (
    <article className={`diagnosis-card diagnosis-${diagnosisTone(item.state)}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">{diagnosisLabel(item.state)}</span>
        <strong dir="auto">{item.title}</strong>
        <span className="diagnosis-confidence">{item.approval_required ? 'نیازمند تأیید' : 'فقطخواندنی'}</span>
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>منبع:</b> <code dir="ltr">{item.source}</code>
      </p>
      <p className="diagnosis-cause" dir="auto">
        <b>اثبات میکند:</b> {item.can_prove}
      </p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="shield" size={14} />
        <span><b>اثبات نمیکند:</b> {item.cannot_prove}</span>
      </p>
      <details className="diagnosis-evidence">
        <summary>شواهد زنده · <code dir="ltr">{item.id}</code></summary>
        <ul>
          {item.evidence.map((evidence, index) => (
            <li key={`${item.id}-${index}`} dir="auto">{evidence}</li>
          ))}
        </ul>
      </details>
    </article>
  );
}

function EnvironmentFindingCard({ finding }: { finding: EnvironmentDiagnosisFinding }) {
  return (
    <article className={`diagnosis-card diagnosis-${finding.severity}`}>
      <div className="diagnosis-head">
        <span className="diagnosis-severity">
          {SEVERITY_LABELS[finding.severity] ?? finding.severity}
        </span>
        <strong dir="auto">{finding.title}</strong>
        <span className="diagnosis-confidence">
          {finding.requires_approval ? 'تأیید لازم' : 'خودکار'}
        </span>
      </div>
      <p className="diagnosis-cause" dir="auto">{finding.detail}</p>
      <p className="diagnosis-fix" dir="auto">
        <Icon name="sparkles" size={14} />
        <span><b>اصلاح:</b> {finding.remediation}</span>
      </p>
      <code dir="ltr">{finding.id}</code>
    </article>
  );
}

function roleLabel(team: AgentTeamSnapshot | null, roleId: string): string {
  const role = team?.roles.find((item) => item.id === roleId);
  return role ? `${role.name_fa} (${role.id})` : roleId;
}

function AgentTaskRow({
  task,
  team,
}: {
  task: AgentTeamPlan['tasks'][number];
  team: AgentTeamSnapshot | null;
}) {
  return (
    <li>
      <div className="diagnosis-head">
        <strong dir="auto">{task.title}</strong>
        <span className="diagnosis-confidence">
          {TASK_STATE_LABELS[task.state] ?? task.state}
        </span>
      </div>
      <p className="diagnosis-cause" dir="auto">
        <b>نقش:</b> {roleLabel(team, task.role)}
        {task.depends_on.length > 0 && ` · وابسته به: ${task.depends_on.join('، ')}`}
      </p>
      {task.files.length > 0 && (
        <p className="diagnosis-cause" dir="ltr">
          {task.files.join(' · ')}
        </p>
      )}
      {task.block_reason && (
        <p className="diagnosis-fix" dir="auto">
          <Icon name="alert" size={14} />
          <span>{task.block_reason}</span>
        </p>
      )}
    </li>
  );
}

function RepositoryItemRow({ item }: { item: RepositoryIntelItem }) {
  return (
    <li>
      <strong dir="ltr">{item.path}</strong>
      <span>
        {INTEL_CATEGORY_LABELS[item.category] ?? item.category}
        {item.sensitive ? ' · حساس (محتوا خوانده نشد)' : ''}
        {item.duplicate_of ? ` · تکراری از ${item.duplicate_of}` : ''}
      </span>
      <span dir="auto">{item.reasons.join('؛ ')}</span>
    </li>
  );
}

export function EngineeringIntelligencePanel() {
  const [snapshot, setSnapshot] = useState<EngineeringSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<EngineeringTab>('overview');
  const [team, setTeam] = useState<AgentTeamSnapshot | null>(null);
  const [teamError, setTeamError] = useState<string | null>(null);
  const [teamLoading, setTeamLoading] = useState(false);
  const [intel, setIntel] = useState<RepositoryIntelSnapshot | null>(null);
  const [intelError, setIntelError] = useState<string | null>(null);
  const [intelLoading, setIntelLoading] = useState(false);
  const [planText, setPlanText] = useState('');
  const [plan, setPlan] = useState<AgentTeamPlan | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planLoading, setPlanLoading] = useState(false);

  const refresh = useCallback(async (fresh = false, silent = false) => {
    if (!silent) {
      setLoading(true);
      setError(null);
    }
    try {
      setSnapshot(await api.engineering(fresh));
    } catch (caught) {
      if (!silent) setError(errorText(caught));
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    // The backend refreshes the read-only engineering snapshot on its audit
    // cadence; mirror it here while the tab is visible instead of freezing
    // at mount-time truth (same rule as the system health panel).
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      void refresh(false, true);
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const loadTeam = useCallback(async () => {
    setTeamLoading(true);
    setTeamError(null);
    try {
      setTeam(await api.agentTeam());
    } catch (caught) {
      setTeamError(errorText(caught));
    } finally {
      setTeamLoading(false);
    }
  }, []);

  const loadIntel = useCallback(async () => {
    setIntelLoading(true);
    setIntelError(null);
    try {
      setIntel(await api.repositoryIntel());
    } catch (caught) {
      setIntelError(errorText(caught));
    } finally {
      setIntelLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === 'team' && !team) void loadTeam();
    if (tab === 'repository' && !intel) void loadIntel();
  }, [tab, team, intel, loadTeam, loadIntel]);

  const previewPlan = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = planText.trim();
    if (!text) {
      setPlanError('متن درخواست را وارد کنید.');
      return;
    }
    setPlanLoading(true);
    setPlanError(null);
    try {
      setPlan(await api.agentTeamPlan(text));
    } catch (caught) {
      setPlanError(errorText(caught));
    } finally {
      setPlanLoading(false);
    }
  };

  if (loading && !snapshot) {
    return (
      <div className="screen-wrap">
        <div className="feed-loading"><span className="spinner" />در حال اسکن منبع و شواهد…</div>
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div className="screen-wrap">
        <div className="inline-notice inline-notice-danger">{error ?? 'دادهای در دسترس نیست.'}</div>
        <button type="button" className="button button-quiet" onClick={() => void refresh(true)}>
          <Icon name="refresh" size={15} /> تلاش دوباره
        </button>
      </div>
    );
  }

  const graph = snapshot.knowledge_graph;
  const learning = snapshot.mission_learning as {
    sample_size?: number;
    patterns?: Array<{ id: string; pattern: string; count: number }>;
  };
  const environment = snapshot.environment_diagnosis;
  const tabs: TabItem[] = [
    { id: 'overview', label: 'نمای کلی', icon: 'activity', count: graph.counts.claims ?? 0 },
    { id: 'weaknesses', label: 'ضعفها', icon: 'shield', count: snapshot.self_critic.length },
    { id: 'innovations', label: 'قابلیتهای پیشنهادی', icon: 'sparkles', count: snapshot.innovations.length },
    { id: 'plans', label: 'اولویتها', icon: 'tasks', count: snapshot.improvements.length },
    { id: 'learning', label: 'یادگیری', icon: 'memory', count: learning.patterns?.length ?? 0 },
    {
      id: 'environment',
      label: 'تشخیص محیط',
      icon: 'activity',
      count: environment?.dimensions.length ?? 0,
    },
    { id: 'team', label: 'تیم عامل', icon: 'server', count: team?.task_count ?? 0 },
    {
      id: 'repository',
      label: 'هوش مخزن',
      icon: 'project',
      count: intel?.quarantine_manifest.candidate_count ?? 0,
    },
  ];

  return (
    <div className="screen-wrap">
      <header className="section-heading">
        <p className="eyebrow">خودمهندسی</p>
        <h1>هوش مهندسی خودسازمانده</h1>
        <p>
          مدل خودشناسی فقطخواندنی از منبع زنده، قابلیتهای ثبتشده، سلامت ارائهدهنده و رویدادهای واقعی مأموریت.
        </p>
        <button
          type="button"
          className="button button-quiet"
          onClick={() => void refresh(true)}
          disabled={loading}
          aria-busy={loading}
        >
          <Icon name="refresh" size={15} /> {loading ? 'در حال اسکن…' : 'اسکن تازه'}
        </button>
      </header>
      {error && <div className="inline-notice inline-notice-warning">{error}</div>}
      <div className="brain-summary-grid">
        <div className="brain-summary-card"><span>ماژولهای منبع</span><strong>{graph.counts.source_modules ?? 0}</strong></div>
        <div className="brain-summary-card"><span>ادعاهای دارای منبع</span><strong>{graph.counts.claims ?? 0}</strong></div>
        <div className="brain-summary-card"><span>ضعفهای یافتشده</span><strong>{snapshot.self_critic.length}</strong></div>
        <div className="brain-summary-card"><span>پیشنهادهای جدید</span><strong>{snapshot.innovations.length}</strong></div>
      </div>
      <Tabs ariaLabel="بخشهای هوش مهندسی" value={tab} onChange={(next) => setTab(next as EngineeringTab)} items={tabs} />
      <section className={`panel-card${tab !== 'overview' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading"><h2>منبع و اعتبارسنجی</h2><span>{graph.source}</span></div>
        <p dir="auto">هر ادعا دارای منبع، وضعیت اعتبارسنجی، سطح اطمینان و زمان آخرین اعتبارسنجی است.</p>
        <ul className="brain-memory-list">
          {graph.claims.slice(0, 24).map((claim) => (
            <li key={claim.id}>
              <strong dir="auto">{claim.subject}</strong>
              <code dir="ltr">{claim.source}</code>
              <span dir="auto">{claim.verification_status} · {claim.confidence}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className={`diagnosis-list${tab !== 'weaknesses' ? ' panel-hidden' : ''}`}>
        {snapshot.self_critic.length ? (
          snapshot.self_critic.map((finding) => <FindingCard key={finding.id} finding={finding} />)
        ) : (
          <div className="empty-panel">ضعف قابل اثباتی یافت نشد.</div>
        )}
      </section>
      <section className={`diagnosis-list${tab !== 'innovations' ? ' panel-hidden' : ''}`}>
        {snapshot.innovations.map((proposal) => <ProposalCard key={proposal.id} proposal={proposal} />)}
      </section>
      <section className={`upgrade-plan${tab !== 'plans' ? ' panel-hidden' : ''}`}>
        <ol className="upgrade-list">
          {snapshot.improvements.map((plan) => <PlanCard key={plan.id} plan={plan} />)}
        </ol>
      </section>
      <section className={`panel-card${tab !== 'learning' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading"><h2>یادگیری از اجرا</h2><span>{learning.sample_size ?? 0} مأموریت</span></div>
        <p dir="auto">تنها رویدادهای ثبتشدهٔ Core بهعنوان شاهد اجرا پذیرفته میشوند، نه متن مدل.</p>
        <ul className="brain-memory-list">
          {(learning.patterns ?? []).map((pattern) => (
            <li key={pattern.id}>
              <strong dir="auto">{pattern.pattern}</strong>
              <code dir="ltr">{pattern.id}</code>
              <span>{pattern.count}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className={`panel-card${tab !== 'environment' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading">
          <h2>تشخیص حرفهای محیط</h2>
          <span>{diagnosisLabel(environment?.state ?? 'UNKNOWN')}</span>
        </div>
        <p dir="auto">
          {environment?.evidence_rule ??
            'هیچ شاهد محیطی در اسکن جاری موجود نیست.'}
        </p>
        {environment ? (
          <>
            <div className="brain-summary-grid">
              <div className="brain-summary-card">
                <span>ابعاد بررسیشده</span><strong>{environment.dimensions.length}</strong>
              </div>
              <div className="brain-summary-card">
                <span>یافتههای واقعی</span><strong>{environment.findings.length}</strong>
              </div>
              <div className="brain-summary-card">
                <span>فقطخواندنی</span><strong>{environment.read_only ? 'بله' : 'خیر'}</strong>
              </div>
              <div className="brain-summary-card">
                <span>زمان اسکن</span><code dir="ltr">{environment.generated_at}</code>
              </div>
              <div className="brain-summary-card">
                <span>سن snapshot خودآزمایی</span>
                <strong>
                  {typeof environment.audit_age_seconds === 'number'
                    ? `${environment.audit_age_seconds}s`
                    : '—'}
                </strong>
              </div>
            </div>
            <div className="diagnosis-list">
              {environment.dimensions.map((item) => (
                <EnvironmentDimensionCard key={item.id} item={item} />
              ))}
            </div>
            {environment.findings.length > 0 && (
              <>
                <h3>یافتههای SelfAudit</h3>
                <div className="diagnosis-list">
                  {environment.findings.map((finding) => (
                    <EnvironmentFindingCard key={finding.id} finding={finding} />
                  ))}
                </div>
              </>
            )}
            <details className="diagnosis-evidence">
              <summary>مرزهای صداقت تشخیص</summary>
              <ul>
                {environment.limits.map((limit) => (
                  <li key={limit} dir="auto">{limit}</li>
                ))}
              </ul>
            </details>
          </>
        ) : (
          <div className="empty-panel">شاهد محیطی در اسکن جاری یافت نشد.</div>
        )}
      </section>
      <section className={`panel-card${tab !== 'team' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading">
          <h2>تیم ده‌نقشهٔ مهندسی</h2>
          <span>
            {team ? `${team.role_count} نقش · ${team.task_count} وظیفه` : 'فقط‌خواندنی'}
          </span>
        </div>
        <p dir="auto">
          هماهنگی روی همان orchestrator واحد انجام می‌شود؛ هیچ ابزار، مدل یا رانتایم دومی اجرا نمی‌شود.
          وظیفه فقط با شاهد واقعی Core تکمیل می‌شود و متن مدل شاهد نیست.
        </p>
        {teamLoading && (
          <div className="feed-loading"><span className="spinner" />در حال خواندن برد تیم…</div>
        )}
        {teamError && <div className="inline-notice inline-notice-warning">{teamError}</div>}
        {team && (
          <>
            <div className="brain-summary-grid">
              <div className="brain-summary-card"><span>نقش‌ها</span><strong>{team.role_count}</strong></div>
              <div className="brain-summary-card"><span>وظایف برد</span><strong>{team.task_count}</strong></div>
              <div className="brain-summary-card"><span>تعارض فایل</span><strong>{team.conflicts.length}</strong></div>
              <div className="brain-summary-card"><span>وضعیت</span><strong>{team.state}</strong></div>
            </div>
            <form className="brain-graph-search" onSubmit={(event) => void previewPlan(event)}>
              <input
                aria-label="متن درخواست برای پیش‌نمایش تیم"
                value={planText}
                onChange={(event) => setPlanText(event.target.value)}
                maxLength={2000}
                placeholder="مثلاً: وضعیت گوشی را بررسی کن و سپس تست‌ها را اجرا کن"
              />
              <button type="submit" className="button button-primary" disabled={planLoading}>
                <Icon name="sparkles" size={15} />
                {planLoading ? 'در حال تخصیص…' : 'پیش‌نمایش تخصیص نقش‌ها'}
              </button>
            </form>
            {planError && <div className="inline-notice inline-notice-warning">{planError}</div>}
            {plan && (
              <article className="diagnosis-card diagnosis-info">
                <div className="diagnosis-head">
                  <strong dir="auto">{plan.label || plan.intent_id}</strong>
                  <span className="diagnosis-confidence">{plan.risk_level}</span>
                  <span className="diagnosis-confidence">
                    {plan.requires_approval ? 'تأیید لازم' : 'بدون تأیید'}
                  </span>
                </div>
                <p className="diagnosis-cause" dir="auto">
                  پیش‌نمایش فقط‌خواندنی است و روی برد ثبت نشده است ({String(plan.persisted)}).
                  {' '}نقش‌های دخیل: {plan.roles_used.map((role) => roleLabel(team, role)).join('، ')}
                </p>
                <ul className="brain-memory-list">
                  {plan.tasks.map((task) => (
                    <AgentTaskRow key={task.id} task={task} team={team} />
                  ))}
                </ul>
                <p className="muted-copy" dir="auto">{plan.note}</p>
              </article>
            )}
            <h3>نقش‌ها</h3>
            <ul className="brain-memory-list">
              {team.roles.map((role) => (
                <li key={role.id}>
                  <strong dir="auto">{role.name_fa} <code dir="ltr">{role.id}</code></strong>
                  <span dir="auto">{role.responsibility}</span>
                  <span dir="ltr">{role.intents.join(' · ') || '—'}</span>
                </li>
              ))}
            </ul>
            <h3>برد وظایف</h3>
            {team.tasks.length > 0 ? (
              <ul className="brain-memory-list">
                {[...team.tasks].reverse().slice(0, 12).map((task) => (
                  <AgentTaskRow key={task.id} task={task} team={team} />
                ))}
              </ul>
            ) : (
              <div className="empty-panel">هنوز وظیفه‌ای روی برد ثبت نشده است؛ اجرای ماموریت‌ها همچنان از مسیر MissionManager است.</div>
            )}
            <details className="diagnosis-evidence">
              <summary>سیاست تأیید و مسیر اجرا</summary>
              <div dir="auto">
                <p>تکمیل فقط با شاهد Core: {String(team.verification_policy.completed_requires_core_evidence)}</p>
                <p dir="ltr">{team.verification_policy.evidence_shape}</p>
                <p dir="ltr">{team.verification_policy.execution_path}</p>
              </div>
            </details>
          </>
        )}
      </section>
      <section className={`panel-card${tab !== 'repository' ? ' panel-hidden' : ''}`}>
        <div className="panel-heading">
          <h2>هوش مخزن و Manifest قرنطینه</h2>
          <span>{intel ? `${intel.summary.scanned_paths} مسیر اسکن‌شده` : 'فقط‌خواندنی'}</span>
        </div>
        <p dir="auto">
          طبقه‌بندی بر پایهٔ شواهد واقعی فایل است. این بخش هیچ فایلی را حذف، جابه‌جا یا بازنویسی نمی‌کند؛
          Manifest فقط پیشنهاد برای بازبینی مالک است.
        </p>
        {intelLoading && (
          <div className="feed-loading"><span className="spinner" />در حال اسکن مخزن…</div>
        )}
        {intelError && <div className="inline-notice inline-notice-warning">{intelError}</div>}
        {intel && (
          <>
            <div className="brain-summary-grid">
              <div className="brain-summary-card"><span>مسیرهای اسکن‌شده</span><strong>{intel.summary.scanned_paths}</strong></div>
              <div className="brain-summary-card"><span>فقط‌خواندنی</span><strong>{intel.read_only ? 'بله' : 'خیر'}</strong></div>
              <div className="brain-summary-card"><span>حذف فایل</span><strong>{intel.deletes_files ? 'بله' : 'خیر'}</strong></div>
              <div className="brain-summary-card"><span>پوشه‌های ردشده</span><strong>{intel.summary.skipped_directories}</strong></div>
              <div className="brain-summary-card"><span>کاندید قرنطینه</span><strong>{intel.quarantine_manifest.candidate_count}</strong></div>
            </div>
            <div className="brain-summary-grid">
              {Object.entries(intel.summary.categories)
                .filter(([cat]) => cat !== 'ACTIVE' && cat !== 'REQUIRED')
                .map(([category, count]) => (
                  <div
                    className="brain-summary-card"
                    key={category}
                    title={INTEL_CATEGORY_LABELS[category] ?? category}
                  >
                    <span>{INTEL_CATEGORY_LABELS[category] ?? category}</span>
                    <strong>{count}</strong>
                  </div>
                ))}
            </div>
            <div className="inline-notice inline-notice-warning" dir="auto">
              اقدام: {intel.quarantine_manifest.action} · مسیرهای حساس حذف‌شده: {intel.quarantine_manifest.excluded_sensitive ? 'بله' : 'خیر'}
            </div>
            <h3>کاندیدهای قرنطینه (نیازمند بازبینی)</h3>
            {intel.quarantine_manifest.candidates.length > 0 ? (
              <ul className="brain-memory-list">
                {intel.quarantine_manifest.candidates.slice(0, 20).map((candidate) => (
                  <li key={candidate.path}>
                    <strong dir="ltr">{candidate.path}</strong>
                    <span>{INTEL_CATEGORY_LABELS[candidate.category] ?? candidate.category}</span>
                    <span dir="auto">{candidate.reasons.join('؛ ')}</span>
                    <code dir="ltr">{candidate.suggested_quarantine_path}</code>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty-panel">کاندید قرنطینه‌ای یافت نشد.</div>
            )}
            <h3>نمونهٔ طبقه‌بندی</h3>
            <ul className="brain-memory-list">
              {Object.values(intel.categories)
                .flat()
                .filter((item) => item.category !== 'ACTIVE' && item.category !== 'REQUIRED')
                .slice(0, 24)
                .map((item) => (
                  <RepositoryItemRow key={item.path} item={item} />
                ))}
            </ul>
            {intel.duplicates.length > 0 && (
              <details className="diagnosis-evidence">
                <summary>گروه‌های محتوای یکسان ({intel.duplicates.length})</summary>
                <ul>
                  {intel.duplicates.slice(0, 10).map((group) => (
                    <li key={group.sha256} dir="ltr">
                      {group.paths.join(' ↔ ')} ({group.size} B)
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </section>
    </div>
  );
}
