import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const source = readFileSync(new URL('./App.tsx', import.meta.url), 'utf8');

function idsIn(block: string): string[] {
  return [...block.matchAll(/\{ id: '([a-z]+)', label:/g)].map((match) => match[1]);
}

const navBlock = source.slice(
  source.indexOf('const NAV_ITEMS'),
  source.indexOf('const NAV_GROUPS'),
);
const navIds = idsIn(navBlock);

const mobileBlock = source.slice(
  source.indexOf('const MOBILE_NAV_IDS'),
  source.indexOf('\n', source.indexOf('const MOBILE_NAV_IDS')),
);
const mobileIds = [...mobileBlock.matchAll(/'([a-z]+)'/g)].map((match) => match[1]);

const groupsBlock = source.slice(
  source.indexOf('const NAV_GROUPS'),
  source.indexOf('const MOBILE_NAV_IDS'),
);
const groupIds = [...groupsBlock.matchAll(/ids: \[([^\]]+)\]/g)].flatMap((match) =>
  [...match[1].matchAll(/'([a-z]+)'/g)].map((item) => item[1]),
);

const primaryBlock = source.slice(
  source.indexOf('const PRIMARY_VIEW_IDS'),
  source.indexOf('\n', source.indexOf('const PRIMARY_VIEW_IDS')),
);
const primaryIds = [...primaryBlock.matchAll(/'([a-z]+)'/g)].map((match) => match[1]);

describe('dashboard information architecture', () => {
  it('keeps exactly three primary mobile destinations: Chat, Workspace, Terminal', () => {
    expect(primaryIds).toEqual(['assistant', 'overview', 'terminal']);
    for (const id of primaryIds) expect(navIds).toContain(id);
  });

  it('keeps every view registered exactly once in the sidebar groups', () => {
    expect(navIds).toHaveLength(14);
    expect([...groupIds].sort()).toEqual([...navIds].sort());
    expect(new Set(groupIds).size).toBe(groupIds.length);
  });

  it('keeps the mobile drawer quick access aligned with the three primary sections', () => {
    expect(mobileIds).toEqual(['assistant', 'overview', 'terminal']);
    for (const id of mobileIds) expect(navIds).toContain(id);
  });
});
