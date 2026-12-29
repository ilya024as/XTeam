// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { api } from './api';
import { BrainPanel } from './BrainPanel';

vi.mock('./api', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    brain: vi.fn(),
    brainGraph: vi.fn(async () => ({})),
    brainSearch: vi.fn(async () => ({ results: [] })),
    saveMemory: vi.fn(async () => ({})),
    updateMemory: vi.fn(async () => ({})),
    memoryVersions: vi.fn(async () => ({ versions: [] })),
    restoreMemory: vi.fn(async () => ({ restored: true })),
    deleteMemory: vi.fn(async () => ({ deleted: true })),
  },
}));

const memory = {
  id: 'mem-1',
  category: 'preference' as const,
  title: 'پاسخ کوتاه',
  content: 'پاسخ‌ها را کوتاه بنویس',
  tags: ['style'],
  source: 'user',
  confidence: 0.9,
  kind: 'user' as const,
  created_at: '2026-12-14T00:00:00Z',
  updated_at: '2026-12-14T00:00:00Z',
};

const brain = {
  project: {
    name: 'XGPT',
    purpose: 'دستیار شخصی',
    architecture: {},
    security_invariants: [],
    languages: {},
  },
  product_stage: 'Phase 3',
  source: {
    source: 'git',
    product_version: '0.3.0',
    revision: 'abc',
    short_revision: 'abc1234',
    branch: 'main',
    dirty: false,
    dirty_paths: 0,
    schema_version: 10,
    canonical_core: 'Core/xgpt_os/app.py',
    canonical_modules: [],
    canonical_modules_present: 0,
    canonical_modules_total: 0,
  },
  knowledge_graph: {
    node_count: 0,
    edge_count: 0,
    kinds: {},
    relations: {},
    built_at: null,
    roots: [],
    source: 'scan',
  },
  memory: {
    count: 1,
    kinds: { user: 1 },
    categories: { preference: 1 },
    recent: [memory],
  },
  decisions: [],
  capabilities: { available: [], total: 0 },
  tools: [],
  opencode: {
    installed: false,
    path: null,
    integration: 'legacy',
    server: {
      state: 'NOT_INSTALLED',
      backend: {
        version: null,
        pid: null,
        process_alive: false,
        connect_url: null,
        port: 52031,
        health_state: 'UNKNOWN',
        health_http_status: null,
        auth_required: false,
        authenticated: false,
        models_count: null,
      },
      legacy_port_41814: { reachable: false },
      supervisor: { runit_service: false },
    },
  },
};

function memoryArticle() {
  return screen.getByText('پاسخ کوتاه').closest('article') as HTMLElement;
}

describe('BrainPanel memory actions', () => {
  beforeEach(() => {
    vi.mocked(api.brain).mockResolvedValue(brain as never);
    vi.mocked(api.updateMemory).mockResolvedValue({
      item: { ...memory, title: 'عنوان ویرایش‌شده' },
    } as never);
    vi.mocked(api.memoryVersions).mockResolvedValue({
      versions: [
        {
          id: 1,
          memory_id: 'mem-1',
          version: 1,
          category: 'preference',
          title: 'پاسخ کوتاه',
          content: 'پاسخ‌ها را کوتاه بنویس',
          tags_json: '["style"]',
          confidence: 0.9,
          kind: 'user',
          state: 'active',
          sensitivity: 'normal',
          change_type: 'update',
          changed_at: '2026-12-14T00:00:00Z',
          changed_by: 'user',
        },
      ],
    } as never);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('edits through the typed gateway and shows the durable version history', async () => {
    render(<BrainPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /حافظه/ }, { timeout: 5000 }));
    expect(await screen.findByText('پاسخ کوتاه')).toBeTruthy();

    const article = memoryArticle();
    fireEvent.click(within(article).getByRole('button', { name: /ویرایش/ }));
    const titleInput = within(article).getByLabelText('عنوان') as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: 'عنوان تازه' } });
    fireEvent.click(within(article).getByRole('button', { name: /ذخیرهٔ ویرایش/ }));

    expect(api.updateMemory).toHaveBeenCalledWith('mem-1', {
      title: 'عنوان تازه',
      content: 'پاسخ‌ها را کوتاه بنویس',
      tags: ['style'],
    });

    fireEvent.click(within(memoryArticle()).getByRole('button', { name: /تاریخچه/ }));
    expect(await screen.findByText('v1')).toBeTruthy();
    expect(screen.getByText('نسخهٔ پیش از ویرایش')).toBeTruthy();
  });

  it('soft-deletes and offers a real restore instead of silently destroying data', async () => {
    render(<BrainPanel />);

    fireEvent.click(await screen.findByRole('tab', { name: /حافظه/ }, { timeout: 5000 }));
    const article = await screen.findByText('پاسخ کوتاه');
    const item = article.closest('article') as HTMLElement;

    fireEvent.click(within(item).getByRole('button', { name: /^حذف$/ }));
    fireEvent.click(within(item).getByRole('button', { name: /مطمئنم/ }));
    expect(api.deleteMemory).toHaveBeenCalledWith('mem-1');
    expect(
      await screen.findByText(/حافظه حذف شد؛ تا بازگردانی/),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /بازگردانی «پاسخ کوتاه»/ }));
    expect(api.restoreMemory).toHaveBeenCalledWith('mem-1');
    expect(await screen.findByText(/بازگردانی شد/)).toBeTruthy();
  });
});
