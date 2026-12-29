# OpenCode terminal — XGPT Auto Router (`Ctrl+X M`)

This is an **OpenCode-side** customization, not a second XGPT dashboard and not
an XGPT-to-OpenCode shell integration. XGPT itself still never shells into
OpenCode (see `Core/xgpt_os/opencode.py`).

## Files

Live install:

- `~/.config/opencode/plugins/xgpt-live-models/tui.tsx` — the TUI plugin. It
  registers a high-priority global command bound to `<leader>m` (default
  leader = `ctrl+x`, so **`Ctrl+X M`**), a second command on `<leader>a`
  (auto-route), a fallback `Ctrl+Alt+M`, and the slash commands `/ai-router`
  and `/auto-route`.
- `~/.config/opencode/plugins/xgpt-live-models/lib.ts` — pure ranking, free
  detection, status and history helpers.
- `~/.config/opencode/plugins/xgpt-live-models/lib.test.ts` — 11 Node tests.
- `~/.config/opencode/cli.json` — loads the TUI parts with
  `plugins: ["./plugins/xgpt-live-models", "./plugins/xgpt-hud"]` and sets
  `keybinds["model.list"] = "none"` so the old static model dialog cannot
  compete with the new binding.
- `~/.config/opencode/plugins/xgpt-hud/` — companion status strip
  (`/runtime`, `/hud`, retry counter, runtime health). See
  `Core/docs/OPENCODE-TERMINAL-HUD.md`.

**The TUI loads plugins at startup.** After changing these files, quit OpenCode
and run `opencode` again; `opencode reload` only refreshes the server.

## Behavior

The badge lives in the home and prompt footer and is always live:

- `AI ● 2/51 pinging` — a real scan is in progress.
- `AI ● 2 live / 51 free · 412ms` — two free models answered; best ping shown.
- `AI ○ 0/51 free · quota 11h 6m` — nothing usable, with the real retry window.
- `AI · 51 free · Ctrl+X M` — catalog loaded, no scan yet.

### `Ctrl+X M` — live model menu

1. The menu opens **immediately** with the last verified scan; a fresh scan
   starts in the background and updates the badge/toast. It never blocks the
   UI for the network.
2. `GET /api/model` lists OpenCode's real catalog. The pool is every enabled
   zero-cost *chat* model (`:free`/`-free` or price `0/0`). Zero-cost utility
   endpoints (speaker detection, video detectors, safety guards, translators,
   embeddings, TTS/ASR, …) are excluded because they cannot hold a chat.
3. Each candidate gets a stateless `POST /api/experimental/generate/text`
   probe with a 6 s hard timeout and 4 workers (18 s menu budget, 9 s startup
   budget). No chat session is created, so no quota is burned twice and no
   "Session failed" toast is produced.
4. Only a readable answer counts as **LIVE**. Real HTTP 429, 401/403, 404,
   overload, region block and timeout are reported with their own labels and
   the provider is put on cooldown for the real `retryAfterMs`.
5. The menu shows **only live models** — a catalog row that did not answer a
   real ping is never selectable. When none are live the menu explains the
   checked/total count, how many providers have no live model, the real failure
   summary and the `Ctrl+R` hint instead of listing silent models.
6. Order is deterministic: strongest model family, then the lowest measured
   ping. Latency is only a tie-breaker; a small model never outranks a frontier
   family just because it answered 50 ms faster.
7. The header summarizes live models per provider, so you can see which of the
   providers you configured actually answered.
8. Selecting a model switches the active session through
   `POST /api/session/{id}/model`. From the home screen, with no router context,
   the newest real session is used instead of failing silently.

Dialog actions:

- `Ctrl+R` — re-ping and reopen with fresh measurements.
- `Ctrl+A` — auto-route the best live free model (strongest family, then the
  lowest ping). With no live model it says exactly why and switches nothing.
- The first row, when at least one model is live, is
  `★ Auto-route — best of N live`.

### `Ctrl+X A` — auto-route

Runs a fresh scan if the last one is older than 60 s, then switches to the
best live free model. If none answered, it shows the real failure summary
(e.g. `6 access denied · 4 invalid credentials · 3 quota exhausted`) instead of
pretending a model works.

### History

Successful pings are persisted with an EWMA latency and a success/failure
count in OpenCode's plugin storage (`model-history`). Recent failures move a
model down; recent successes move it up. History never overrides the live
flag or the quality tier.

No API key, credential, response body or header is printed or stored by the
plugin. It only calls the local OpenCode server through its typed client.

## Verification observed on 2026-12-04

- `opencode --version` → `v2.3.2`; `opencode plugin list` discovers
  `~/.config/opencode/plugins/xgpt-live-models`.
- `node --test lib.test.ts` → **11 passed, 0 failed** (free detection, utility
  filtering, quality tiers, menu order, active-group order, history decay,
  best-live choice, status labels, EWMA merge, duration text, rank score).
- Real TUI run in a pseudo-terminal (110×32):
  - startup badge: `AI ● … pinging`, then `AI ○ 0/51 free · quota 11h 7m`;
  - `Ctrl+X` then `M` opened
    `XGPT Auto Router · 0 live / 51 free` with rows
    `1. DeepSeek V4.1 Flash Free — ACTIVE`,
    `2. Kimi K3.1 Pro — quota exhausted · retry …`,
    `7. Nemotron 3 Ultra 550B A55B — quota exhausted`, and `Ctrl+R` /
    `Ctrl+A` actions;
  - menu was visible within the same second as the key chord (no 18 s wait);
  - `Ctrl+A` produced `Auto-route found no live free model · 6 access denied ·
    4 invalid credentials · 3 quota exhausted · 3 timeout` and did not switch;
  - `Ctrl+X A` produced the same honest toast without opening the menu.
- Real probes through the same endpoint on 2026-12-04:
  - `opencode/hy4-flash-free` → 429, `retryAfterMs` ≈ 11.3 h;
  - `openrouter/liquid/lfm-3-1.7b:free` → 403 security policy;
  - `console-nvidia/moonshotai/kimi-k3.1-pro` → 401 invalid JWT;
  - `unorouter/glm-4.5-flash:free` → rate limit; `gemma-4-31b-it:free` →
    overloaded/no provider.
  These are current device/provider states, not plugin defects. **0 free
  models were live at verification time.**
- The earlier plugin silently stopped after startup because
  `context.storage.store()` returns a Solid store proxy, not an accessor
  (`history is not a function`). The fixed version reads `history` directly and
  mutates the draft inside `setHistory`; the unhandled rejection is gone from
  the log after the fix.
- The live switch itself was **not** observed during this verification because
  no free model answered. The selection logic is covered by unit tests and the
  `switchModel` API signature was verified from the running server.

## Rollback

1. Remove `~/.config/opencode/plugins/xgpt-live-models/` and restore the saved
   `cli.json` backup from `/data/data/com.termux/files/usr/tmp/opencode/`.
2. Or run `opencode reload` after restoring: the built-in `<leader>m` dialog
   returns immediately.

## Repository copy

The plugin source is tracked under
`Core/opencode/plugins/xgpt-live-models/` so it is not lost with the home
directory. Copy `tui.tsx`, `lib.ts` and `lib.test.ts` to
`~/.config/opencode/plugins/xgpt-live-models/` and restart the TUI.

No XGPT source, database, or git state was changed by this integration.
