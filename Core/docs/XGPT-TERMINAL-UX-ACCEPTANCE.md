# XGPT Mission 22 — Terminal UX Acceptance

**Date:** 2026-12-15 · **Scope:** `PtyTerminal.tsx`, `TerminalPanel.tsx`, PTY routes in `Core/xgpt_os/api/routes/shell.py`.

## What the owner sees

- **Real interactive PTY**, not a simulated transcript: one server-side PTY
  session per owner browser, output streamed over bounded SSE with byte-cursor
  resume (survives mobile doze / backgrounded WebView), keystrokes batched to
  the PTY, resize propagated (debounced) to the server session.
- **Status line:** connecting / connected with real PID / exited with real
  exit code / error / gated-off — always from backend session state.
- **Toolbar:** Ctrl+C (sends `\x03` to the foreground process), clear,
  copy-selection (xterm selection → clipboard, with an honest notice when
  nothing is selected or clipboard is unavailable), font-size A−/A+ (10–20px,
  applied live to the xterm instance and refit), and «نشست تازه» restart.
- **Assistant boundary stated in the UI footer:** the session belongs to this
  device; the model has no access to it. The model-facing shell remains the
  typed, classified `termux.shell.exec` gateway action.
- **Gate honesty:** while Core has not confirmed the shell gate, no session is
  opened and the panel says so (`terminalNotice`); gated (non-interactive)
  mode stays one tap away in `TerminalPanel`.

## Security acceptance (F2)

| Requirement | Evidence |
|---|---|
| Anonymous cannot list/create sessions | `GET /shell/sessions` → 401; POST refused (403 CSRF-first), zero sessions created — `test_terminal_sessions.py`, `test_mission22_fixes.py::test_f2_anonymous_cannot_touch_pty` |
| CSRF-less authenticated write refused | POST without `X-CSRF-Token` → 403 — `test_f2_csrf_less_post_creates_no_session` |
| No model-callable PTY action | No registered action id contains `pty`; model-actor `pty.session.create` / `shell.session.create` denied — `test_f2_no_model_callable_pty_action_is_registered` |
| Workspace confinement + session limit + real exit codes + Ctrl+C + resize | `test_terminal_sessions.py` (unchanged, passing) |
| Environment scrubbed for the PTY process | `test_environment_is_scrubbed_and_terminal_is_real` |

## UX acceptance checks observed

- `TerminalPanel.test.tsx` passes: shell tab present alongside
  overview/profiles/config; defaults to the real PTY; gated mode one tap away;
  error state when the gated shell state cannot be read; live workspace +
  history in gated mode.
- Full frontend suite: 38 files / 216 tests PASS, lint PASS, typecheck PASS.
- Touch targets: PTY action buttons are `min-height: 44px` on phone widths
  (Mission 22 CSS); `mobileRtl.test.ts` cascade floors still pass.
- Reduced motion: transitions disabled under `prefers-reduced-motion`.

## Not verified (honest limits)

- No browser/Chromium/Playwright exists in this Termux environment, so no
  screenshot or real-device WebView rendering of the terminal was captured.
  Visual verification on the phone after APK update-install remains pending
  owner approval (`DEVICE_INSTALL = UNVERIFIED`).
- Clipboard copy uses the standard async clipboard API; in a plain-HTTP
  loopback WebView it may be denied — the UI then shows an honest notice
  instead of claiming success (manual copy still works via selection).
