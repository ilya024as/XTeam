import { useCallback, useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { ApiError, api, streamShellSession, type ShellSession, type ShellStreamEvent } from './api';
import { Icon } from './Icon';
import { terminalNotice } from './capabilityEvidence';

type PtyStatus = 'idle' | 'connecting' | 'ready' | 'exited' | 'error' | 'disabled';

const TERMINAL_THEME = {
  background: '#05070d',
  foreground: '#d7e3f4',
  cursor: '#38bdf8',
  cursorAccent: '#05070d',
  selectionBackground: 'rgba(56, 189, 248, 0.28)',
  black: '#0b1220',
  red: '#fb7185',
  green: '#34d399',
  yellow: '#fbbf24',
  blue: '#60a5fa',
  magenta: '#c084fc',
  cyan: '#22d3ee',
  white: '#d7e3f4',
  brightBlack: '#64748b',
  brightRed: '#fda4af',
  brightGreen: '#6ee7b7',
  brightYellow: '#fde68a',
  brightBlue: '#93c5fd',
  brightMagenta: '#d8b4fe',
  brightCyan: '#67e8f9',
  brightWhite: '#f8fafc',
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return 'ارتباط با ترمینال برقرار نشد.';
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

/**
 * Real interactive terminal backed by one server-side PTY.
 *
 * The session is opened by the authenticated browser (human authority), never
 * by the model. Output streams over a bounded SSE connection that reconnects
 * with the last byte cursor; keystrokes are batched and written to the PTY.
 */
export function PtyTerminal({ enabled }: { enabled?: boolean | null }) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const terminalRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const sessionRef = useRef<ShellSession | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const cursorRef = useRef(0);
  const finishedRef = useRef(false);
  const queueRef = useRef('');
  const flushTimerRef = useRef<number | null>(null);
  const inputChainRef = useRef<Promise<void>>(Promise.resolve());
  const resizeTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  const [status, setStatus] = useState<PtyStatus>('idle');
  const [notice, setNotice] = useState<string | null>(null);
  const [session, setSession] = useState<ShellSession | null>(null);
  const [exitCode, setExitCode] = useState<number | null>(null);
  const [fontSize, setFontSize] = useState(13);
  const [copied, setCopied] = useState(false);

  const writeBanner = useCallback((text: string) => {
    terminalRef.current?.write(`\r\n\x1b[38;5;245m${text}\x1b[0m\r\n`);
  }, []);

  const handleEvent = useCallback((event: ShellStreamEvent) => {
    const terminal = terminalRef.current;
    if (!terminal) return;
    if (event.type === 'output') {
      if (event.reset) {
        terminal.reset();
      }
      if (event.data) terminal.write(event.data);
      if (event.cursor > cursorRef.current) cursorRef.current = event.cursor;
      return;
    }
    if (event.type === 'exit') {
      if (event.cursor > cursorRef.current) cursorRef.current = event.cursor;
      finishedRef.current = true;
      setExitCode(event.exit_code);
      setStatus('exited');
      setSession((current) => (current ? { ...current, alive: false, exit_code: event.exit_code } : current));
      const code = event.exit_code ?? 0;
      writeBanner(`[فرآیند با کد ${code} پایان یافت — برای ادامه نشست تازه باز کنید]`);
      abortRef.current?.abort();
      return;
    }
    if (event.cursor > cursorRef.current) cursorRef.current = event.cursor;
  }, [writeBanner]);

  const connect = useCallback(async (sessionId: string, signal: AbortSignal) => {
    let failures = 0;
    while (!signal.aborted && !finishedRef.current) {
      try {
        await streamShellSession(sessionId, cursorRef.current, signal, handleEvent);
        failures = 0;
      } catch {
        if (signal.aborted) return;
        failures += 1;
        if (failures >= 5) {
          setStatus('error');
          setNotice('جریان خروجی ترمینال قطع شد؛ نشست هنوز روی سرور باز است.');
          return;
        }
        await sleep(Math.min(2000, 250 * failures));
      }
    }
  }, [handleEvent]);

  const closeSession = useCallback(async () => {
    abortRef.current?.abort();
    abortRef.current = null;
    const current = sessionRef.current;
    sessionRef.current = null;
    if (!current) return;
    try {
      await api.closeShellSession(current.id);
    } catch {
      // The server also reaps idle sessions; a failed close is not fatal.
    }
  }, []);

  const startSession = useCallback(async () => {
    if (enabled !== true) return;
    await closeSession();
    finishedRef.current = false;
    cursorRef.current = 0;
    setExitCode(null);
    setNotice(null);
    setStatus('connecting');
    terminalRef.current?.reset();
    const cols = terminalRef.current?.cols ?? 80;
    const rows = terminalRef.current?.rows ?? 24;
    try {
      const response = await api.createShellSession({ cols, rows });
      if (!mountedRef.current) {
        void api.closeShellSession(response.session.id).catch(() => undefined);
        return;
      }
      sessionRef.current = response.session;
      setSession(response.session);
      setStatus('ready');
      fitRef.current?.fit();
      terminalRef.current?.focus();
      const controller = new AbortController();
      abortRef.current = controller;
      void connect(response.session.id, controller.signal);
    } catch (error) {
      if (!mountedRef.current) return;
      setStatus('error');
      setNotice(errorText(error));
    }
  }, [closeSession, connect, enabled]);

  const flushInput = useCallback(() => {
    flushTimerRef.current = null;
    const payload = queueRef.current;
    queueRef.current = '';
    const current = sessionRef.current;
    if (!payload || !current || !current.alive) return;
    inputChainRef.current = inputChainRef.current
      .then(async () => {
        await api.shellSessionInput(current.id, payload);
      })
      .catch((error: unknown) => {
        if (mountedRef.current) setNotice(errorText(error));
      });
  }, []);

  const queueInput = useCallback((data: string) => {
    queueRef.current += data;
    if (flushTimerRef.current === null) {
      flushTimerRef.current = window.setTimeout(flushInput, 24);
    }
  }, [flushInput]);

  // The terminal instance lives for the whole mounted component; a session may
  // be opened, closed and reopened underneath it.
  useEffect(() => {
    mountedRef.current = true;
    const host = hostRef.current;
    if (!host) return;
    const terminal = new Terminal({
      theme: TERMINAL_THEME,
      fontFamily: "'JetBrains Mono', 'Fira Code', ui-monospace, monospace",
      fontSize: 13,
      lineHeight: 1.25,
      cursorBlink: true,
      scrollback: 5_000,
      convertEol: false,
      allowProposedApi: false,
    });
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(host);
    terminalRef.current = terminal;
    fitRef.current = fit;
    try {
      fit.fit();
    } catch {
      // The host may not be laid out yet; the ResizeObserver fits again.
    }

    const dataListener = terminal.onData(queueInput);
    const resizeListener = terminal.onResize(({ cols, rows }) => {
      if (resizeTimerRef.current !== null) {
        window.clearTimeout(resizeTimerRef.current);
      }
      resizeTimerRef.current = window.setTimeout(() => {
        resizeTimerRef.current = null;
        const current = sessionRef.current;
        if (!current || !current.alive) return;
        void api.resizeShellSession(current.id, cols, rows).catch(() => undefined);
      }, 220);
    });

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => {
        try {
          fit.fit();
        } catch {
          // ignore a transient zero-size layout
        }
      });
      observer.observe(host);
    }

    return () => {
      mountedRef.current = false;
      observer?.disconnect();
      dataListener.dispose();
      resizeListener.dispose();
      if (flushTimerRef.current !== null) window.clearTimeout(flushTimerRef.current);
      if (resizeTimerRef.current !== null) window.clearTimeout(resizeTimerRef.current);
      void closeSession();
      terminal.dispose();
      terminalRef.current = null;
      fitRef.current = null;
    };
  }, [closeSession, queueInput]);

  useEffect(() => {
    if (enabled === false) {
      setStatus('disabled');
      return;
    }
    if (enabled !== true) return;
    void startSession();
    return () => {
      void closeSession();
    };
  }, [closeSession, enabled, startSession]);

  useEffect(() => {
    const terminal = terminalRef.current;
    if (!terminal) return;
    if (terminal.options) terminal.options.fontSize = fontSize;
    try { fitRef.current?.fit(); } catch { /* transient layout */ }
  }, [fontSize]);

  const copySelection = async () => {
    const terminal = terminalRef.current;
    const selection = terminal?.getSelection() ?? '';
    if (!selection || !terminal) {
      setNotice('برای کپی، ابتدا بخشی از خروجی را در ترمینال انتخاب کنید.');
      return;
    }
    try {
      await navigator.clipboard.writeText(selection);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setNotice('کپی خودکار در این مرورگر ممکن نشد؛ انتخاب را دستی کپی کنید.');
    }
  };

  const sendInterrupt = () => {
    queueRef.current += '\x03';
    flushInput();
    terminalRef.current?.focus();
  };

  const restart = () => {
    void startSession();
  };

  const statusLabel =
    status === 'ready' && session
      ? `متصل · PID ${session.pid}`
      : status === 'connecting'
        ? 'در حال باز کردن نشست…'
        : status === 'exited'
          ? `پایان‌یافته${exitCode !== null ? ` · کد ${exitCode}` : ''}`
          : status === 'error'
            ? 'خطا در نشست'
            : status === 'disabled'
              ? 'غیرفعال'
              : 'آماده';

  const gateNotice = terminalNotice(enabled);

  return (
    <section className="pty-card" aria-label="ترمینال تعاملی">
      <header className="pty-bar">
        <span className={`pty-status pty-status-${status}`} aria-hidden="true" />
        <strong>ترمینال زنده</strong>
        <span className="pty-meta" dir="ltr">
          {statusLabel}
        </span>
        <div className="pty-actions">
          <button
            type="button"
            className="button button-quiet button-compact"
            onClick={sendInterrupt}
            disabled={status !== 'ready'}
            title="ارسال Ctrl+C به فرآیند جلوی ترمینال"
          >
            <Icon name="stop" size={13} /> Ctrl+C
          </button>
          <button
            type="button"
            className="button button-quiet button-compact"
            onClick={() => terminalRef.current?.clear()}
            disabled={status === 'disabled'}
          >
            پاک کردن
          </button>
          <button
            type="button"
            className="button button-quiet button-compact"
            onClick={() => void copySelection()}
            disabled={status === 'disabled'}
            title="کپی انتخاب فعلی ترمینال"
          >
            <Icon name="file" size={13} /> {copied ? 'کپی شد' : 'کپی انتخاب'}
          </button>
          <span className="pty-font-controls" role="group" aria-label="اندازهٔ قلم ترمینال">
            <button
              type="button"
              className="button button-quiet button-compact"
              onClick={() => setFontSize((v) => Math.max(10, v - 1))}
              disabled={fontSize <= 10}
              title="قلم کوچک‌تر"
              aria-label="قلم کوچک‌تر"
            >A−</button>
            <span dir="ltr" className="pty-font-size">{fontSize}px</span>
            <button
              type="button"
              className="button button-quiet button-compact"
              onClick={() => setFontSize((v) => Math.min(20, v + 1))}
              disabled={fontSize >= 20}
              title="قلم بزرگ‌تر"
              aria-label="قلم بزرگ‌تر"
            >A+</button>
          </span>
          <button
            type="button"
            className="button button-primary button-compact"
            onClick={restart}
            disabled={enabled !== true || status === 'connecting'}
          >
            <Icon name="refresh" size={13} /> نشست تازه
          </button>
        </div>
      </header>

      {gateNotice && (
        <div className="inline-notice inline-notice-warning" role="status">
          {gateNotice}
        </div>
      )}
      {notice && (
        <div className="inline-notice inline-notice-danger" role="status">
          {notice}
        </div>
      )}

      <div className="pty-host" ref={hostRef} dir="ltr" />

      <footer className="pty-foot">
        <span>
          <Icon name="lock" size={12} /> نشست متعلق به همین دستگاه است؛ مدل به آن دسترسی ندارد.
        </span>
        {session && (
          <code dir="ltr" title={session.cwd}>
            {session.cwd}
          </code>
        )}
      </footer>
    </section>
  );
}
