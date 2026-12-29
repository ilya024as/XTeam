import { describe, expect, it } from 'vitest';
import { sectionFromSaved } from './App';

/**
 * The capsule re-opens the dashboard on every launch and after every runtime
 * restart. It used to land on the assistant regardless of where the owner was.
 * Restoring is only safe when the stored id still exists as a real view.
 */
describe('restoring the last dashboard view', () => {
  it('returns a stored view that the navigation still has', () => {
    expect(sectionFromSaved('system')).toBe('system');
    expect(sectionFromSaved('settings')).toBe('settings');
  });

  it('falls back to the assistant for nothing, junk, or a removed view', () => {
    expect(sectionFromSaved(null)).toBe('assistant');
    expect(sectionFromSaved('')).toBe('assistant');
    expect(sectionFromSaved('not-a-view')).toBe('assistant');
    expect(sectionFromSaved('__proto__')).toBe('assistant');
  });
});
