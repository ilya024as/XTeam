// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const here = (relative: string): string =>
  fileURLToPath(new URL(relative, import.meta.url));

const read = (relative: string): string => readFileSync(here(relative), 'utf8');

/** Concatenate every `@media (max-width: 740px)` block in source order. */
function phoneCascade(css: string): string {
  const marker = '@media (max-width: 740px)';
  let idx = 0;
  let out = '';
  for (;;) {
    const start = css.indexOf(marker, idx);
    if (start < 0) break;
    const open = css.indexOf('{', start);
    let depth = 0;
    let i = open;
    for (; i < css.length; i += 1) {
      if (css[i] === '{') depth += 1;
      else if (css[i] === '}') {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    out += `${css.slice(open + 1, i)}\n`;
    idx = i + 1;
  }
  return out;
}

/** Last `prop: Npx` declaration for an exact selector (grouped lists split). */
function lastDeclPx(phoneCss: string, selector: string, prop: string): number | null {
  let last: number | null = null;
  const ruleRe = /([^{}]+)\{([^{}]*)\}/g;
  let m: RegExpExecArray | null;
  while ((m = ruleRe.exec(phoneCss)) !== null) {
    const selectors = m[1].split(',').map((s) => s.trim());
    if (!selectors.includes(selector)) continue;
    const decl = new RegExp(`(?:^|;)\\s*${prop}\\s*:\\s*([0-9.]+)px`).exec(m[2]);
    if (decl) last = parseFloat(decl[1]);
  }
  return last;
}

/** Used height on a phone: max(last height, last min-height) — min-height wins when larger. */
function effectiveTouchHeight(phoneCss: string, selector: string): number {
  return Math.max(
    lastDeclPx(phoneCss, selector, 'height') ?? 0,
    lastDeclPx(phoneCss, selector, 'min-height') ?? 0,
  );
}

describe('mobile-first and Persian RTL invariants', () => {
  it('the document declares Persian RTL and a real mobile viewport', () => {
    const html = read('../index.html');
    expect(html).toContain('lang="fa"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('width=device-width');
    expect(html).toContain('initial-scale=1');
    expect(html).toContain('viewport-fit=cover');
    // Zoom must stay available for accessibility.
    expect(html).not.toContain('user-scalable=no');
    expect(html).not.toContain('maximum-scale=1');
  });

  it('the layout cannot scroll horizontally on a phone', () => {
    const css = read('./styles.css');
    expect(css).toMatch(/html,\s*body\s*\{\s*overflow-x:\s*clip;\s*\}/);
    expect(css).toMatch(/html\s*\{\s*min-width:\s*320px;/);
    expect(css).toMatch(/body\s*\{\s*min-width:\s*320px;/);
  });

  it('defines phone and narrow-phone breakpoints plus safe-area padding', () => {
    const css = read('./styles.css');
    expect(css).toContain('@media (max-width: 740px)');
    expect(css).toContain('@media (max-width: 390px)');
    expect(css).toContain('env(safe-area-inset-bottom)');
    expect(css).toContain('@media (prefers-reduced-motion: reduce)');
  });

  it('keeps 44px touch targets inside the phone breakpoint', () => {
    const css = read('./styles.css');
    const phoneBlock = css.slice(css.indexOf('@media (max-width: 740px)'));
    expect(phoneBlock).toMatch(/\.button\s*\{\s*min-height:\s*44px;\s*\}/);
    expect(phoneBlock).toMatch(/\.composer-input\s*\{\s*min-height:\s*44px;/);
    // 16px prevents iOS from zooming the page when an input is focused.
    expect(phoneBlock).toMatch(/\.composer-input\s*\{[^}]*font-size:\s*16px;/);
  });

  it('keeps a cascade-effective 44px touch floor for every phone control (N.26)', () => {
    const phone = phoneCascade(read('./styles.css'));
    const tappable = [
      '.topbar-refresh', '.topbar-menu', '.connection-pill', '.avatar-button',
      '.shell-actions .button', '.shell-run-button', '.message-action',
      '.topbar-actions .pill', '.segmented-tab', '.button-compact',
      '.topbar-search', '.icon-button', '.capability-chip', '.button-primary',
      '.button-send', '.voice-button', '.button-new', '.button',
    ];
    for (const sel of tappable) {
      expect(
        effectiveTouchHeight(phone, sel),
        `${sel} cascade-effective phone height must be >= 44px`,
      ).toBeGreaterThanOrEqual(44);
    }
  });

  it('keeps phone label fonts at or above 10.5px, cascade-effective (N.26)', () => {
    const phone = phoneCascade(read('./styles.css'));
    const labels = [
      '.connection-pill', '.gateway-section-chip span', '.topbar-actions .pill',
      '.eyebrow', '.composer-disclaimer', '.gateway-live-head code',
      '.gateway-live-meta', '.avatar-button', '.shell-output-block',
      '.tool-message-output', '.terminal-window-muted', '.assistant-chat-label',
      '.char-count', '.mobile-nav-item span', '.diagnosis-severity',
      '.upgrade-chip', '.plan-steps li small',
    ];
    for (const sel of labels) {
      const fs = lastDeclPx(phone, sel, 'font-size');
      expect(fs, `${sel} must declare a phone font-size`).not.toBeNull();
      expect(fs as number, `${sel} cascade-effective phone font must be >= 10.5px`)
        .toBeGreaterThanOrEqual(10.5);
    }
  });

  it('keeps every engineering tab visible on a phone', () => {
    const css = read('./styles.css');
    const phoneBlock = css.slice(css.indexOf('@media (max-width: 740px)'));
    expect(phoneBlock).toMatch(/\.segmented-tabs \{[^}]*flex-wrap: wrap;/);
    expect(phoneBlock).toMatch(/\.segmented-tab \{[^}]*flex: 1 1 auto;/);
    expect(phoneBlock).toMatch(/\.topbar \{[^}]*gap: 6px;/);
    // N.26 floor lifted this from 30px to a cascade-effective 44px (see below).
    expect(phoneBlock).toMatch(/\.topbar-actions \.pill \{[^}]*min-height: 44px;/);
    // The chat header sits above a card that fills the rest of the viewport:
    // if the card keeps a fixed full-height, the page scrolls and the
    // «گفت‌وگوی شما» title slides under the topbar. Flex owns the remainder.
    expect(phoneBlock).toMatch(/\.assistant-main-column \{[^}]*display: flex;/);
    expect(phoneBlock).toMatch(/\.assistant-chat-head \{[^}]*flex: 0 0 auto;/);
    expect(phoneBlock).toMatch(/\.conversation-panel \{[^}]*flex: 1 1 auto;/);
    expect(css).toMatch(
      /body:has\(\.main-content--keyboard\) \.assistant-layout \{[^}]*height: calc\(100dvh - 56px - 26px\);/,
    );
    expect(css).toMatch(
      /body:has\(\.main-content--keyboard\) \.conversation-panel \{[^}]*min-height: 0;/,
    );
  });

  it('serves exactly one dashboard entry point', () => {
    const main = read('./main.tsx');
    expect(main.match(/createRoot\(/g) ?? []).toHaveLength(1);
    expect(main).toContain("from './App'");
    expect(main).not.toContain('createRoot(document.getElementById(\'app\')');

    const app = read('./App.tsx');
    // The canonical dashboard is a single App shell, not a router of parallel UIs.
    expect(app.match(/export default function App/g) ?? []).toHaveLength(1);
  });

  it('marks user-authored Persian/English text with dir="auto"', () => {
    // BrainPanel renders stored memory and knowledge-graph content that the
    // user or the model authored; without dir="auto" an English memory title
    // inherits RTL and breaks punctuation order.
    const brain = read('./BrainPanel.tsx');
    expect(brain).toContain('<strong dir="auto">{item.title}</strong>');
    expect(brain).toContain('<p dir="auto">{item.content}</p>');
    expect(brain).toContain('<p dir="auto">{node.summary}</p>');

    for (const file of ['./App.tsx', './ConversationManager.tsx', './MemoryProposalCard.tsx']) {
      expect(read(file), `${file} must keep dir="auto" for user text`).toContain('dir="auto"');
    }
  });

  it('exposes one curated provider rail, hidden duplicate keys and an honest OpenCode boundary', () => {
    const app = read('./App.tsx');
    const view = app.slice(
      app.indexOf('function GatewayView'),
      app.indexOf('function SettingsView'),
    );
    expect(view.match(/<ProviderSetup/g) ?? []).toHaveLength(1);
    expect(view.match(/<ModelCredentials/g) ?? []).toHaveLength(1);
    expect(view).not.toContain('gateway-providers');
    expect(view).toContain('gateway-section-menu');
    expect(view).toContain('<OpenCodeBoundaryCard />');
    expect(view.indexOf('<ProviderSetup')).toBeLessThan(view.indexOf('<ModelCredentials'));
    expect(view.indexOf('gateway-live')).toBeLessThan(view.indexOf('gateway-catalog'));
    expect(app).toMatch(/id: 'gateway', label: '/);
    expect(app).toMatch(/<StatusBadge\s+label={stateView.label}/);

    const setup = read('./ProviderSetup.tsx');
    expect(setup).toContain('checkFailureLabel(check)');
    expect(setup).not.toContain('{check.reason}');

    const credentials = read('./ModelCredentials.tsx');
    expect(credentials).toContain('hiddenEnvVars');
    expect(credentials).toContain('visibleProviders');
    expect(credentials).toContain('type={visible ? \'text\' : \'password\'}');
    expect(credentials).toContain('autoComplete="off"');

    const live = read('./LiveModelsList.tsx');
    expect(live).toContain('formatDate(report.checked_at)');
    expect(live).toContain('rejectionSummary');
    expect(live).not.toContain('model.reason');

    const css = read('./styles.css');
    expect(css).toContain('.gateway-section-menu {');
    expect(css).toContain('.provider-mark {');
    expect(css).toMatch(/@media \(max-width: 740px\)[\s\S]*\.gateway-section-chip \{[^}]*min-height: 44px;/);
    expect(css).toContain('.credential-list { grid-template-columns: 1fr; }');
    expect(css).toContain('.provider-setup-grid { grid-template-columns: 1fr; }');
  });
});
