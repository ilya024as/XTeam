// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from './api';

/**
 * The seven backend endpoints that existed but had no client wrapper:
 * memory update/versions/restore, device provider health + forced probe, and
 * the read-only repair-plan/guardian views. Each one must call its real path
 * with the real method — a wrapper that only "looks wired" is a lie.
 */

const okResponse = () => ({
  ok: true,
  status: 200,
  json: async () => ({ ok: true }),
});

describe('orphan endpoint wiring', () => {
  beforeEach(() => {
    document.cookie = 'xgpt_csrf=csrf-token; path=/';
    vi.stubGlobal('fetch', vi.fn(async () => okResponse()));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('edits a memory, reads its durable versions and restores a soft delete', async () => {
    await api.updateMemory('mem 1', { title: 'عنوان تازه', tags: ['a', 'b'] });
    await api.memoryVersions('mem 1');
    await api.restoreMemory('mem 1');

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[0][0]).toBe('/api/v1/memory/mem%201');
    expect(calls[0][1]?.method).toBe('PUT');
    expect(JSON.parse(String(calls[0][1]?.body))).toEqual({
      title: 'عنوان تازه',
      tags: ['a', 'b'],
    });
    expect(calls[1][0]).toBe('/api/v1/memory/mem%201/versions');
    expect(calls[1][1]?.method ?? 'GET').toBe('GET');
    expect(calls[2][0]).toBe('/api/v1/memory/mem%201/restore');
    expect(calls[2][1]?.method).toBe('POST');
  });

  it('reads device provider health and runs the forced probe only on request', async () => {
    await api.deviceProviders();
    await api.refreshDeviceProviders();

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[0][0]).toBe('/api/v1/device/providers');
    expect(calls[0][1]?.method ?? 'GET').toBe('GET');
    expect(calls[1][0]).toBe('/api/v1/device/providers/refresh');
    expect(calls[1][1]?.method).toBe('POST');
  });

  it('reads the repair plan and the last guardian tick without executing a repair', async () => {
    await api.dashboardHealthFixes();
    await api.dashboardHealthTick();

    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[0][0]).toBe('/api/v1/dashboard/health/fixes');
    expect(calls[1][0]).toBe('/api/v1/dashboard/health/tick');
    // Both are read-only GETs: a candidate list is never an execution.
    expect(calls.every((call) => (call[1]?.method ?? 'GET') === 'GET')).toBe(true);
  });
});
