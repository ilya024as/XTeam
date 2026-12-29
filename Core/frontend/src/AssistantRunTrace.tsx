import { useMemo, useState } from 'react';
import { Icon, type IconName } from './Icon';
import type { MissionEvent } from './api';
import {
  formatElapsed,
  runTraceRows,
  traceElapsedMs,
  traceStages,
  traceSummary,
  type TraceKind,
} from './runTrace';

const ICONS: Record<TraceKind, IconName> = {
  intent: 'search',
  memory: 'memory',
  thinking: 'sparkles',
  model: 'cpu',
  provider: 'activity',
  tool: 'code',
  result: 'check',
  approval: 'lock',
  verify: 'shieldCheck',
  mission: 'tasks',
  other: 'activity',
};

function clock(at: string): string {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString('fa-IR', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

/**
 * Visible proof of the engine's work: every intent, model choice, provider
 * call, tool execution and verification step, live while the mission runs.
 */
export function AssistantRunTrace({
  events,
  running,
}: {
  events: MissionEvent[];
  running: boolean;
}) {
  // Stages, elapsed and counts come from the FULL event list; only the
  // rendered list is bounded, so a long run never "unlights" its intent.
  const allRows = useMemo(() => runTraceRows(events, 500), [events]);
  const rows = useMemo(() => allRows.slice(-16), [allRows]);
  const summary = useMemo(() => traceSummary(allRows), [allRows]);
  const stages = useMemo(() => traceStages(allRows, running), [allRows, running]);
  const elapsedMs = useMemo(() => traceElapsedMs(allRows), [allRows]);
  const [open, setOpen] = useState(true);
  if (!rows.length && !running) return null;

  return (
    <section
      className={`run-trace${running ? ' run-trace-live' : ''}`}
      aria-label="ردیابی اجرای دستیار"
    >
      <button
        type="button"
        className="run-trace-head"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="run-trace-title">
          <span className={`run-trace-dot ${running ? 'is-live' : ''}`} aria-hidden="true" />
          <Icon name="activity" size={15} />
          <strong>{running ? 'اجرای زنده' : 'ردیابی اجرا'}</strong>
          {elapsedMs !== null && (
            <span className="run-trace-chip run-trace-chip-speed">
              ⏱ {formatElapsed(elapsedMs)}
            </span>
          )}
          {summary.tools > 0 && <span className="run-trace-chip">{summary.tools} گام ابزار</span>}
          {summary.failures > 0 && (
            <span className="run-trace-chip run-trace-chip-danger">
              {summary.failures} خطا
            </span>
          )}
        </span>
        <span className="run-trace-toggle">
          {open ? 'بستن' : `${rows.length} رویداد`}
          <Icon name="chevron" size={14} />
        </span>
      </button>
      {open && (
        <>
          <ol className="run-trace-stages" aria-label="مراحل اجرا">
            {stages.map((stage) => (
              <li
                key={stage.id}
                className={`run-trace-stage is-${stage.state}`}
                aria-current={stage.state === 'active' ? 'step' : undefined}
              >
                <span className="run-trace-stage-dot" aria-hidden="true" />
                <span className="run-trace-stage-label">{stage.label}</span>
              </li>
            ))}
          </ol>
          <ol className="run-trace-list">
          {rows.map((row) => (
            <li key={row.id} className={`run-trace-row run-trace-${row.tone}`}>
              <span className="run-trace-icon" aria-hidden="true">
                <Icon name={ICONS[row.kind]} size={14} />
              </span>
              <span className="run-trace-body">
                <span className="run-trace-label">{row.label}</span>
                {row.detail && (
                  <code className="run-trace-detail" dir="auto">
                    {row.detail}
                  </code>
                )}
              </span>
              <span className="run-trace-meta">
                {row.meta.map((item) => (
                  <span key={item} className="run-trace-tag">
                    {item}
                  </span>
                ))}
                <time dateTime={row.at}>{clock(row.at)}</time>
              </span>
            </li>
          ))}
          </ol>
        </>
      )}
    </section>
  );
}
