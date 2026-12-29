# OpenCode terminal — XGPT HUD

This is an **OpenCode-side** terminal customization, not a second XGPT
dashboard and not an XGPT-to-OpenCode integration. The canonical product
dashboard is still `Core/frontend` served by the runtime on
`127.0.0.1:41813`; the HUD only *reads* that runtime's health endpoint.

## Why it exists

A provider socket reset is normal: OpenCode retries the request and usually
recovers. The default transcript renders the raw Bun error
(`Retry due attempt 2 ECONNRESET …`), which reads like a dead end and hides the
fact that work continues. The HUD replaces that experience with:

- a live footer strip (runtime, cost, branch, model, retry counter);
- a calm toast when a retry is scheduled (`تلاش دوباره ۲ · 3 ثانیه`);
- a success toast once the retried request actually continues.

It never hides the truth: if the runtime is down the strip says `runtime off`,
and if a request finally fails OpenCode still shows its own error.

## Files

Live install (global OpenCode config):

- `~/.config/opencode/plugins/xgpt-hud/tui.tsx` — TUI plugin
  (`id: xgpt.hud`). Polls `GET /api/v1/health` every 10 s with a 2.5 s timeout,
  appends one `<text>` node to `home.footer.status` and
  `prompt.footer.status`, and listens to `session.retry.scheduled`,
  `session.execution.succeeded`, `session.execution.failed`.
- `~/.config/opencode/plugins/xgpt-hud/lib.ts` — pure formatting helpers.
- `~/.config/opencode/plugins/xgpt-hud/lib.test.ts` — 7 Node tests.
- `~/.config/opencode/cli.json` — registers `./plugins/xgpt-hud` after
  `./plugins/xgpt-live-models`, and holds the modernized terminal settings.

Repository mirror: `Core/opencode/plugins/xgpt-hud/` (must stay byte-identical
to the live install).

## Commands

| Command | What it does |
| --- | --- |
| `/runtime` | One fresh health probe. Shows version, uptime, pid, or the exact `sv up xgpt` hint when the runtime is off. |
| `/hud` | Shows or hides the status strip for this TUI process. |

## Strip format

```
● runtime v0.3.0 41m $0.042 main · deepseek-v4.1-flash-free ⟳2
○ runtime off · —
```

- `●` healthy, `◐` checking, `○` unreachable.
- The cost segment is omitted when it rounds to zero.
- The branch is omitted outside a VCS checkout.
- `⟳N` appears only while retry `N` is scheduled for the active session.

## Terminal settings applied in `cli.json`

- `theme: vercel (dark)`, block blinking cursor, animations on.
- `session`: scrollbar, tps, grouping `auto`, thinking hidden, markdown
  rendered, permissions `autoaccept` (the user's explicit choice).
- `tabs`: always on, global scope, status indicators.
- `diffs`: branch scope, file tree, word wrap.
- `attention`: notifications plus quiet sounds (volume 0.35).
- `debug.timing` off; the noisy debug bar no longer covers the screen.
- Agent cycle stays on `Tab` / `Shift+Tab`; the legacy static model dialog
  stays disabled because `Ctrl+X M` is the live model menu.

## Verification

```bash
node --test ~/.config/opencode/plugins/xgpt-hud/lib.test.ts   # 7 pass
```

Plugin loading is verified in an isolated TUI, never against the user's live
session:

```bash
cd /data/data/com.termux/files/usr/tmp/opencode/hudtest
timeout 20 script -qec "opencode --standalone --print-logs --log-level warn" /dev/null
# expect: no "crashed in slot" lines, and "● runtime v0.3.0 …" in the frames
```

**The TUI loads plugins at startup.** Android has no filesystem watcher here
(`watcher backend not supported`), so a running TUI does not hot-reload these
files: quit OpenCode and start it again after editing the plugin.
