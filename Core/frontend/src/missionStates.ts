/**
 * Mission lifecycle vocabulary shared by the shell and the assistant views.
 *
 * These four sets used to sit in `App.tsx`; both `App` and the extracted
 * views read them, so they live in one place rather than being duplicated.
 */

export const ACTIVE_MISSION_STATES = new Set([
  'queued',
  'classifying',
  'running',
  'verifying',
  'awaiting_review',
]);

export const TERMINAL_MISSION_STATES = new Set([
  'completed',
  'blocked_provider',
  'awaiting_review',
  'failed',
  'cancelled',
  'interrupted',
  'needs_tool_execution',
]);

/** Finished without an answer; the owner can re-send the same intent. */
export const RETRYABLE_MISSION_STATES = new Set([
  'failed',
  'blocked_provider',
  'needs_tool_execution',
]);

/** Milestone events worth surfacing as live "progress" while a mission runs. */
export const STREAM_ACTIVITY_EVENTS = new Set([
  'intent_classified',
  'intent_recognized',
  'memory_retrieved',
  'assistant_reasoning',
  'autopilot_started',
  'mission_needs_tool_execution',
  'mission_plan_ready',
  'model_selected',
  'fallback_selected',
  'route_skipped',
  'provider_request_started',
  'provider_retry',
  'tool_call',
  'tool_result',
  'tool_execution_failed',
  'approval_applied',
  'verification_started',
  'verification_passed',
  'verification_failed',
  'mission_finalized_from_tool_evidence',
  'model_probe_started',
  'model_probe_failed',
  'model_probe_completed',
]);
