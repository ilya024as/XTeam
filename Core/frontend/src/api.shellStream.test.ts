import { describe, expect, it } from 'vitest';
import { parseShellSseBuffer } from './api';

function frame(name: string, payload: unknown): string {
  return `event: ${name}\ndata: ${JSON.stringify(payload)}\n\n`;
}

describe('parseShellSseBuffer', () => {
  it('parses output frames and keeps an incomplete tail for the next chunk', () => {
    const complete = frame('output', {
      cursor: 12,
      data: 'سلام\r\n',
      reset: false,
      alive: true,
    });
    const partial = 'event: output\ndata: {"cursor":18';

    const first = parseShellSseBuffer(complete + partial);
    expect(first.events).toEqual([
      { type: 'output', cursor: 12, data: 'سلام\r\n', reset: false, alive: true },
    ]);
    expect(first.rest).toContain('"cursor":18');

    const second = parseShellSseBuffer(
      `${first.rest},"data":"next","reset":false,"alive":true}\n\n` +
        frame('exit', { cursor: 18, exit_code: 7, signal: null }),
    );
    expect(second.events).toEqual([
      { type: 'output', cursor: 18, data: 'next', reset: false, alive: true },
      { type: 'exit', cursor: 18, exit_code: 7, signal: null },
    ]);
    expect(second.rest).toBe('');
  });

  it('ignores keep-alive comments and malformed JSON without throwing', () => {
    const parsed = parseShellSseBuffer(
      ': keep-alive\n\n' + 'event: output\ndata: {not-json}\n\n' + frame('end', { cursor: 3, alive: true }),
    );
    expect(parsed.events).toEqual([{ type: 'end', cursor: 3, alive: true }]);
  });

  it('treats a reset chunk as a full redraw', () => {
    const parsed = parseShellSseBuffer(
      frame('output', { cursor: 99, data: 'fresh', reset: true, alive: false }),
    );
    expect(parsed.events[0]).toMatchObject({ type: 'output', reset: true, cursor: 99 });
  });
});
