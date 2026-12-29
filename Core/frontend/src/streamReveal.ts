import { useEffect, useRef, useState } from 'react';

/**
 * Smooth reveal for a stream that arrives in coarse chunks.
 *
 * Providers hand the backend a token at a time, but the browser receives the
 * mission stream through a 250 ms poll and an 80 ms buffer, so the text lands
 * in uneven clumps. Painting those clumps directly makes the answer "jump".
 * This module paces the reveal at a human reading speed and lets it sprint
 * when the backlog grows, so the writing looks continuous even when the
 * underlying transport is not.
 */

/**
 * Characters to reveal in `elapsedMs`.
 *
 * Pure so the pacing can be tested without a browser. The rate grows with the
 * backlog: a small lead stays calm (about 20 cps), while a large lead is
 * caught up quickly (up to roughly 500 cps) so the animation never lags behind
 * a finished answer.
 */
export function revealAdvance(
  current: number,
  target: number,
  elapsedMs: number,
  reducedMotion = false,
): number {
  if (target <= current) return Math.max(0, target);
  if (reducedMotion) return target;
  const backlog = target - current;
  const perMs = 0.02 + Math.min(0.48, backlog / 260);
  const step = Math.floor(Math.max(0, elapsedMs) * perMs);
  // Always make progress: a stalled frame would look frozen.
  return Math.min(target, current + Math.max(1, step));
}

/**
 * Reveal `text` progressively and return the visible slice.
 *
 * Resets immediately when the stream restarts (target shrinks), which is what
 * the dashboard does between missions.
 */
export function useSmoothReveal(text: string, reducedMotion = false): string {
  const [count, setCount] = useState(text.length);
  const countRef = useRef(text.length);
  const targetRef = useRef(text);
  const frameRef = useRef<number | null>(null);
  const lastTickRef = useRef(0);

  useEffect(() => {
    targetRef.current = text;
    if (text.length < countRef.current) {
      // A different stream: show its first characters at once instead of
      // animating an erase.
      countRef.current = Math.min(text.length, 1);
      setCount(countRef.current);
    }
    if (reducedMotion || text.length === countRef.current) return;

    const tick = (now: number) => {
      const elapsed = lastTickRef.current ? now - lastTickRef.current : 16;
      lastTickRef.current = now;
      const next = revealAdvance(
        countRef.current,
        targetRef.current.length,
        elapsed,
        reducedMotion,
      );
      if (next !== countRef.current) {
        countRef.current = next;
        setCount(next);
      }
      if (next < targetRef.current.length) {
        frameRef.current = window.requestAnimationFrame(tick);
      } else {
        frameRef.current = null;
        lastTickRef.current = 0;
      }
    };

    if (frameRef.current === null) {
      lastTickRef.current = 0;
      frameRef.current = window.requestAnimationFrame(tick);
    }
    return () => {
      if (frameRef.current !== null) {
        window.cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
    };
  }, [text, reducedMotion]);

  return text.slice(0, Math.min(count, text.length));
}

/** Minimal shape needed to rebuild stream text from durable history. */
export type StreamHistoryEvent = { event_type: string; data?: unknown };

const STREAM_TERMINAL_EVENTS = new Set([
  'mission_completed',
  'mission_failed',
  'mission_cancelled',
  'mission_denied',
  'mission_needs_tool_execution',
  'mission_finalized_from_tool_evidence',
  'mission_plan_ready',
  'provider_unavailable',
]);

function streamChunkText(event: StreamHistoryEvent): string {
  const data = event.data;
  if (data && typeof data === 'object' && 'text' in data) {
    const value = (data as { text: unknown }).text;
    if (typeof value === 'string') return value;
  }
  return '';
}

/**
 * Rebuild the ephemeral live text from durable history after a reconnect.
 *
 * Streamed deltas are deliberately kept out of the milestone list, but they
 * are the only record of a half-finished answer. Replaying them here (only
 * while the mission is still active) makes a reload or SSE drop resumable
 * instead of blanking everything until the final answer lands. Once a
 * terminal event exists the persisted final message is authoritative, so
 * callers must ignore the reconstruction.
 */
export function reconstructStreamText(events: readonly StreamHistoryEvent[]): {
  text: string;
  reasoning: string;
  terminal: boolean;
} {
  let text = '';
  let reasoning = '';
  let terminal = false;
  for (const event of events) {
    if (STREAM_TERMINAL_EVENTS.has(event.event_type)) terminal = true;
    if (event.event_type === 'assistant_delta') text += streamChunkText(event);
    else if (event.event_type === 'assistant_reasoning') reasoning += streamChunkText(event);
  }
  return { text, reasoning: reasoning.slice(-6000), terminal };
}

/** Whether the reader asked the OS to calm animations down. */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}
