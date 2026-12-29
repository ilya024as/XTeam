import { describe, expect, it } from 'vitest';
import { nextKeyboardState, type KeyboardState } from './viewportKeyboard';

/**
 * Regression: the capsule WebView resizes its layout with the keypad, so the
 * old `visualViewport.height < innerHeight` test never fired, the bottom bar
 * stayed on screen and the composer ended up behind it.
 */
describe('keyboard detection', () => {
  const empty: KeyboardState = { baseline: { width: 0, height: 0 }, open: false };

  it('learns the viewport on the first reading and reports no keyboard', () => {
    expect(nextKeyboardState(empty, { width: 412, height: 892 })).toEqual({
      baseline: { width: 412, height: 892 },
      open: false,
    });
  });

  it('detects a keypad that shrinks the whole viewport', () => {
    const first = nextKeyboardState(empty, { width: 412, height: 892 });
    expect(nextKeyboardState(first, { width: 412, height: 520 }).open).toBe(true);
  });

  it('ignores a small reflow but keeps the tallest baseline', () => {
    const first = nextKeyboardState(empty, { width: 412, height: 892 });
    const small = nextKeyboardState(first, { width: 412, height: 860 });
    expect(small.open).toBe(false);
    expect(small.baseline.height).toBe(892);
  });

  it('treats a rotation as a new baseline, not a keyboard', () => {
    const first = nextKeyboardState(empty, { width: 412, height: 892 });
    const rotated = nextKeyboardState(first, { width: 892, height: 412 });
    expect(rotated.open).toBe(false);
    expect(rotated.baseline).toEqual({ width: 892, height: 412 });
  });

  it('reports the keyboard closed when the viewport grows back', () => {
    const first = nextKeyboardState(empty, { width: 412, height: 892 });
    const typing = nextKeyboardState(first, { width: 412, height: 520 });
    expect(nextKeyboardState(typing, { width: 412, height: 892 }).open).toBe(false);
  });
});
