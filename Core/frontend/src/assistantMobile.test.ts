// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const here = (relative: string): string =>
  fileURLToPath(new URL(relative, import.meta.url));

const read = (relative: string): string => readFileSync(here(relative), 'utf8');

/**
 * The assistant tab is the screen the owner types into, so its mobile
 * contract is pinned at source level: a tap must act immediately, the chat
 * must not drag the page with it, and the keyboard must offer "send" instead
 * of "return". These are behaviours a screenshot cannot prove.
 */
describe('assistant tab mobile contract', () => {
  it('tells the mobile keyboard that the composer sends', () => {
    const view = read('./assistantViews.tsx');
    expect(view).toContain('enterKeyHint={mode === \'plan\' ? \'done\' : \'send\'}');
    // Persian/English text must keep auto direction.
    expect(view).toContain('dir="auto"');
  });

  it('dispatches taps immediately instead of waiting for a double-tap zoom', () => {
    const css = read('./styles.css');
    expect(css).toMatch(
      /button,\s*input,\s*textarea,\s*select,\s*a,\s*\[role='button'\]\s*\{\s*touch-action:\s*manipulation;\s*\}/,
    );
  });

  it('keeps the conversation scroll inside the conversation', () => {
    const css = read('./styles.css');
    const feed = css.slice(
      css.indexOf('.conversation-feed {'),
      css.indexOf('.feed-loading'),
    );
    expect(feed).toContain('overscroll-behavior: contain;');
  });

  it('keeps the phone composer at real thumb size', () => {
    const css = read('./styles.css');
    const phoneBlock = css.slice(css.indexOf('@media (max-width: 740px)'));
    expect(phoneBlock).toMatch(/\.mode-switch button \{[^}]*min-height: 44px;/);
    expect(phoneBlock).toMatch(/\.memory-toggle \{[^}]*min-height: 44px;/);
    // A drag-to-resize handle inside a fixed-height panel only breaks layout.
    expect(phoneBlock).toMatch(/\.composer-input \{[^}]*resize: none;/);
  });
});
