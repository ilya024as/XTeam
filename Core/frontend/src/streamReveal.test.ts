import { describe, expect, it } from 'vitest';
import { reconstructStreamText, revealAdvance } from './streamReveal';

/**
 * The answer is revealed a few characters at a time instead of appearing in
 * transport-sized clumps. These cases pin the two properties that matter:
 * visible progress on every frame, and no permanent lag behind a finished
 * stream.
 */
describe('revealAdvance', () => {
  it('reveals something on every frame while text is pending', () => {
    expect(revealAdvance(0, 1, 1)).toBe(1);
    expect(revealAdvance(10, 11, 1)).toBe(11);
  });

  it('moves faster when the backlog is larger', () => {
    const small = revealAdvance(0, 40, 16) - 0;
    const large = revealAdvance(0, 4000, 16) - 0;
    expect(large).toBeGreaterThan(small * 2);
  });

  it('never runs past the target and never goes backwards', () => {
    expect(revealAdvance(0, 5, 10_000)).toBe(5);
    expect(revealAdvance(5, 5, 16)).toBe(5);
    expect(revealAdvance(9, 3, 16)).toBe(3);
  });

  it('skips the animation entirely when motion is reduced', () => {
    expect(revealAdvance(0, 900, 16, true)).toBe(900);
  });
});

describe('reconstructStreamText', () => {
  it('rebuilds a half-finished answer and reasoning from history deltas', () => {
    const rebuilt = reconstructStreamText([
      { event_type: 'assistant_delta', data: { text: 'سلام ' } },
      { event_type: 'assistant_reasoning', data: { text: 'فکر ' } },
      { event_type: 'assistant_delta', data: { text: 'دنیا' } },
      { event_type: 'assistant_reasoning', data: { text: 'کردن' } },
    ]);
    expect(rebuilt).toEqual({ text: 'سلام دنیا', reasoning: 'فکر کردن', terminal: false });
  });

  it('marks terminal missions so callers keep the persisted final answer', () => {
    const rebuilt = reconstructStreamText([
      { event_type: 'assistant_delta', data: { text: 'پاسخ' } },
      { event_type: 'mission_completed', data: {} },
    ]);
    expect(rebuilt.terminal).toBe(true);
  });

  it('ignores malformed chunks instead of throwing during reconnect', () => {
    const rebuilt = reconstructStreamText([
      { event_type: 'assistant_delta', data: { text: 42 } },
      { event_type: 'assistant_delta' },
      { event_type: 'assistant_delta', data: null },
      { event_type: 'assistant_delta', data: { text: 'ok' } },
    ]);
    expect(rebuilt.text).toBe('ok');
  });
});
