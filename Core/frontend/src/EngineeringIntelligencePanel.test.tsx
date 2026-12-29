// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from './api';
import { EngineeringIntelligencePanel } from './EngineeringIntelligencePanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    engineering: vi.fn(async () => ({})),
    engineeringAnswer: vi.fn(async () => ({})),
    agentTeam: vi.fn(async () => ({})),
    agentTeamPlan: vi.fn(async () => ({})),
    repositoryIntel: vi.fn(async () => ({})),
  },
}));

const snapshot = {
  generated_at: '2026-11-27T13:00:00Z',
  cache: 'miss',
  read_only: true,
  engine: 'SelfEngineeringEngine',
  knowledge_graph: {
    generated_at: '2026-11-27T13:00:00Z',
    source: 'live AST scan + canonical registries + database evidence',
    counts: { claims: 2, source_modules: 42, test_files: 20 },
    claims: [
      {
        id: 'component:missions',
        category: 'component',
        subject: 'Core/xgpt_os/core/missions.py',
        statement: 'classes=1',
        source: 'Core/xgpt_os/core/missions.py (AST source scan)',
        verification_status: 'SOURCE_VERIFIED',
        confidence: 'high',
        runtime_state: null,
        last_validated_at: '2026-11-27T13:00:00Z',
      },
    ],
    components: [],
    imports: {},
    tests: {},
    derived_knowledge: {},
  },
  self_critic: [
    {
      id: 'critic:evidence-gap',
      severity: 'critical',
      what: '1 مأموریت عملیاتی بدون شاهد اجرا',
      where: 'missions + mission_events',
      why: 'متن مدل شماره شاهد نیست',
      impact: 'گزارش موفقیت بدون شاهد اجرا',
      repair: 'الزام tool_result',
      dependencies: ['MissionManager'],
      measurement: 'تست رگرسیون',
      evidence: ['mission_events:tool_result'],
      confidence: 'high',
    },
  ],
  innovations: [
    {
      id: 'innovation:evidence-reliability-score',
      title: 'شاخص اعتماد مبتنی بر شاهد اجرا',
      composition: ['MissionLearningEngine'],
      user_value: 'high',
      technical_feasibility: 'high',
      architectural_compatibility: 'high',
      required_components: [],
      required_permissions: [],
      implementation_cost: 'medium',
      reliability_risks: [],
      security_implications: 'read-only',
      measurable_benefit: 'کاهش موفقیت بدون شاهد',
      status: 'PROPOSED',
      evidence: [],
    },
  ],
  improvements: [],
  mission_learning: { sample_size: 3, patterns: [] },
  development: null,
  healing: [],
  safety: { model_prose_is_not_evidence: true },
  environment_diagnosis: {
    generated_at: '2026-11-28T00:00:00Z',
    read_only: true,
    state: 'DEGRADED',
    engine: 'SelfEngineeringEngine + SelfAudit + PermissionCenter',
    dimensions: [
      {
        id: 'process_dashboard',
        title: 'پردازش و داشبورد',
        state: 'VERIFIED',
        source: 'SelfAccessDiagnostic + SelfAudit/diagnostics.port',
        evidence: ['bind=127.0.0.1:41813'],
        can_prove: 'پورت تک داشبورد را نشان میدهد.',
        cannot_prove: 'نمایش فیزیکی صفحه را اثبات نمیکند.',
        approval_required: false,
      },
      {
        id: 'tests',
        title: 'وضعیت آزمونها',
        state: 'NOT_COLLECTED',
        source: 'SelfAudit health_dimensions.tests',
        evidence: ['collected=false'],
        can_prove: 'فقدان شاهد آزمون را نشان میدهد.',
        cannot_prove: 'سبز بودن آزمونها را اثبات نمیکند.',
        approval_required: false,
      },
    ],
    findings: [
      {
        id: 'diagnosis:provider-state',
        severity: 'warning',
        title: 'دروازه مدل DEGRADED است',
        detail: 'برخی مسیرها نامعتبراند.',
        remediation: 'کلیدها را بررسی کن.',
        auto_fixable: false,
        requires_approval: true,
      },
    ],
    limits: ['اجرای شل در این اسکن انجام نمیشود.'],
    evidence_rule: 'States come from cached live evidence only.',
  },
};

const teamSnapshot = {
  state: 'IDLE',
  role_count: 10,
  task_count: 1,
  state_counts: { IN_PROGRESS: 1 },
  roles: [
    {
      id: 'chief_orchestrator',
      name: 'Chief Orchestrator',
      name_fa: 'هماهنگ‌کنندهٔ ارشد',
      responsibility: 'Owns assignment order and the final report.',
      intents: ['general.chat'],
      keywords: ['orchestrate'],
    },
    {
      id: 'android_engineer',
      name: 'Android Engineer',
      name_fa: 'مهندس اندروید',
      responsibility: 'Owns the APK lifecycle and device adapters.',
      intents: ['device.inspect'],
      keywords: ['android'],
    },
  ],
  tasks: [
    {
      id: 'T1',
      title: 'بررسی وضعیت گوشی',
      role: 'android_engineer',
      step_id: 'probe',
      depends_on: [],
      files: [],
      state: 'IN_PROGRESS',
      block_reason: '',
      evidence: [],
      created_at: 0,
      updated_at: 0,
    },
  ],
  file_claims: [],
  conflicts: [],
  verification_policy: {
    completed_requires_core_evidence: true,
    evidence_shape: 'list of {verified: true, detail|command|source|summary}',
    execution_path: 'ExecutionGateway + PolicyEngine + ApprovalManager (unchanged)',
  },
};

const teamPlan = {
  intent_id: 'device.inspect',
  label: 'بررسی امن و زندهٔ گوشی',
  risk_level: 'LOW',
  requires_approval: false,
  persisted: false,
  task_count: 1,
  tasks: [
    {
      id: 'T1',
      title: 'بررسی محیط اجرا',
      role: 'android_engineer',
      step_id: 'probe',
      depends_on: [],
      files: [],
      state: 'PENDING',
      block_reason: '',
      evidence: [],
      created_at: 0,
      updated_at: 0,
    },
  ],
  conflicts: [],
  roles_used: ['android_engineer'],
  note: 'هماهنگی فقط برنامه‌ریزی می‌کند؛ اجرا همچنان از مسیر ExecutionGateway است.',
};

const intelSnapshot = {
  root: '/repo',
  generated_at: 0,
  read_only: true,
  deletes_files: false,
  summary: {
    categories: { ACTIVE: 12, REQUIRED: 3, LEGACY: 1, GENERATED: 4, UNKNOWN: 0 },
    scanned_paths: 20,
    truncated: false,
    skipped_directories: 2,
    max_files: 5000,
  },
  categories: {
    ACTIVE: [],
    REQUIRED: [],
    LEGACY: [
      {
        path: 'Core/docs/XGPT-OLD-REPORT.md',
        size: 10,
        category: 'LEGACY',
        reasons: ['historical backup/superseded document'],
        sensitive: false,
      },
    ],
    DUPLICATE: [],
    UNUSED: [],
    BROKEN: [],
    INCOMPLETE: [],
    GENERATED: [],
    UNKNOWN: [],
  },
  duplicates: [],
  quarantine_manifest: {
    action: 'none (manifest only; owner approval required)',
    timestamp: '20261217-000000',
    candidate_count: 1,
    candidates: [
      {
        path: 'Core/docs/XGPT-OLD-REPORT.md',
        category: 'LEGACY',
        reasons: ['historical backup/superseded document'],
        requires_review: true,
        suggested_quarantine_path: 'quarantine/20261217-000000/Core/docs/XGPT-OLD-REPORT.md',
      },
    ],
    excluded_sensitive: true,
  },
  skipped_directories_sample: ['node_modules'],
};

beforeEach(() => {
  vi.mocked(api.engineering).mockResolvedValue(snapshot as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('EngineeringIntelligencePanel', () => {
  it('shows source-bound claims and evidence-bound weaknesses', async () => {
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    expect(screen.getByText('live AST scan + canonical registries + database evidence')).toBeTruthy();
    expect(screen.getByText(/SOURCE_VERIFIED/)).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: /ضعفها/ }));
    expect(await screen.findByText(/مأموریت عملیاتی بدون شاهد اجرا/)).toBeTruthy();
    expect(screen.getByText(/mission_events:tool_result/)).toBeTruthy();
    expect(api.engineering).toHaveBeenCalledWith(false);
  });

  it('marks a resolved historical finding instead of showing it as current', async () => {
    const historical = JSON.parse(JSON.stringify(snapshot));
    historical.self_critic = [
      {
        ...snapshot.self_critic[0],
        id: 'critic:repeated-failure:general.chat',
        severity: 'low',
        what: 'intent=general.chat failed 3 times (تاریخی)',
        active: false,
        last_seen_at: '2026-11-25T00:00:00Z',
        occurrences_recent: 0,
        succeeded_since: true,
        recency_window_hours: 72,
      },
    ];
    vi.mocked(api.engineering).mockResolvedValue(historical as never);
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('tab')[1]);
    expect(await screen.findByText('تاریخی')).toBeTruthy();
    expect(screen.getByText(/پس از آن موفقیت ثبت شده/)).toBeTruthy();
  });

  it('explains the live environment without offering a repair action', async () => {
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: /تشخیص محیط/ }));
    expect(await screen.findByText(/پردازش و داشبورد/)).toBeTruthy();
    expect(screen.getByText(/127.0.0.1:41813/)).toBeTruthy();
    expect(screen.getByText(/نمایش فیزیکی صفحه را اثبات نمیکند/)).toBeTruthy();
    expect(screen.getByText(/دروازه مدل DEGRADED است/)).toBeTruthy();
    expect(screen.getByText(/مرزهای صداقت تشخیص/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /اعمال|اجرا|repair|heal/ })).toBeNull();
    expect(api.engineering).toHaveBeenCalledWith(false);
  });

  it('shows the ten-role team board and previews a plan without persisting it', async () => {
    vi.mocked(api.agentTeam).mockResolvedValue(teamSnapshot as never);
    vi.mocked(api.agentTeamPlan).mockResolvedValue(teamPlan as never);
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: /تیم عامل/ }));
    expect(await screen.findByText(/هماهنگ‌کنندهٔ ارشد/)).toBeTruthy();
    expect((await screen.findAllByText(/مهندس اندروید/)).length).toBeGreaterThan(0);
    expect(api.agentTeam).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText('متن درخواست برای پیش‌نمایش تیم'), {
      target: { value: 'وضعیت گوشی را بررسی کن' },
    });
    fireEvent.click(screen.getByRole('button', { name: /پیش‌نمایش تخصیص نقش‌ها/ }));
    expect(await screen.findByText('بررسی امن و زندهٔ گوشی')).toBeTruthy();
    expect(api.agentTeamPlan).toHaveBeenCalledWith('وضعیت گوشی را بررسی کن');
    expect(screen.getByText(/روی برد ثبت نشده است/)).toBeTruthy();
    expect(screen.getByText(/از مسیر ExecutionGateway است/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /اجرا|اعمال|حذف/ })).toBeNull();
  });

  it('shows the repository intel manifest as review-only with no cleanup action', async () => {
    vi.mocked(api.repositoryIntel).mockResolvedValue(intelSnapshot as never);
    render(<EngineeringIntelligencePanel />);

    expect(await screen.findByText('هوش مهندسی خودسازمانده')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: /هوش مخزن/ }));
    const occurrences = await screen.findAllByText('Core/docs/XGPT-OLD-REPORT.md');
    expect(occurrences.length).toBeGreaterThan(1);
    expect(screen.getByText(/اقدام: none \(manifest only/)).toBeTruthy();
    expect(screen.getByText(/مسیرهای حساس حذف‌شده: بله/)).toBeTruthy();
    expect(api.repositoryIntel).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: /حذف|پاک‌سازی|cleanup/ })).toBeNull();
  });
});
