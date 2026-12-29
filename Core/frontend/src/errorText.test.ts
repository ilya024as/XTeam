import { describe, expect, it } from 'vitest';
import { ApiError } from './api';
import { errorText } from './shell';

describe('errorText tells the truth about where a failure happened', () => {
  it('passes through a service error message', () => {
    expect(errorText(new ApiError(503, 'Runtime پاسخ نداد'))).toBe('Runtime پاسخ نداد');
  });

  it('does not blame the connection for a client-side bug', () => {
    // Live defect (2026-12-12): the Git Sync panel read `r.git_sync.username`
    // off a bare object and threw a TypeError while every request had returned
    // 200; the owner was told to check the Runtime connection.
    const text = errorText(new TypeError("Cannot read properties of undefined (reading 'username')"));

    expect(text).toContain('خطای داخلی رابط کاربری');
    expect(text).toContain('username');
    expect(text).not.toContain('اتصال Runtime را بررسی کنید');
  });

  it('still asks for a refresh when nothing is known at all', () => {
    const text = errorText(undefined);

    expect(text).toContain('تازه');
  });
});
