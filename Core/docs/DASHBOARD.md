# Dashboard information architecture

XGPT OS has exactly one dashboard: `Core/frontend` (React + TypeScript), served
by the canonical runtime on port `41813`. This document describes the current
structure so a second dashboard is never introduced.

## Landing surface: «مرکز فرمان» (Command Center)

`Core/frontend/src/OverviewPanel.tsx` is the default view (`overview`). It is a
read-only summary and never invents a number:

- **Runtime** — `/api/v1/health` (status, port, uptime).
- **Model routes** — `/api/v1/models` (`autoroute.ready_count`, catalog size,
  configured providers and their reported state/failure reason).
- **Missions** — `/api/v1/missions` (only the four active statuses are counted
  as active; history total is shown separately).
- **Environment** — `/api/v1/environment` (host, shell, Python/Node,
  `proot-distro`, installed distros, current install job).

If any call fails, the panel shows a warning strip and the affected cards stay
honest instead of turning green. The panel is covered by
`OverviewPanel.test.tsx` (measured facts, quick-action navigation, partial
failure).

## Navigation

| Group | Views |
| --- | --- |
| کار روزمره | `overview`, `assistant`, `missions` |
| دستگاه و پروژه | `capabilities`, `project` |
| پیشرفته | `gateway`, `brain`, `engineering`, `terminal`, `environment`, `studio`, `tools`, `system` |
| تنظیمات | `settings` |

The mobile bottom bar keeps `overview`, `assistant`, `missions`, `environment`;
«بیشتر» opens the full drawer. The desktop sidebar keeps the grouped list, the
mission list, and the live runtime card.

## Visual system

- Global tokens live at the top of `src/styles.css` (`--bg`, `--surface`,
  `--accent`, brand palette, radii).
- The Command Center adds scoped `.ov-*` styles: gradient hero, measured stat
  cards, provider/mission lists, environment facts and a quick-action grid.
- Everything is RTL-first, works down to 320px, and uses the existing Vazirmatn
  stack. No second design framework was added.
- Motion: the landing entrance is CSS-only, while the lazy-loaded Design Studio
  uses `framer-motion`. Both are neutralised under
  `@media (prefers-reduced-motion: reduce)`.

## Design Studio: «استودیو طراحی»

`Core/xgpt_os/core/ui_audit.py` is XGPT's own design/tooling intelligence. It
measures the real `Core/frontend` tree and returns findings with a priority and a
concrete action:

- components, tests, CSS tokens, dependencies and largest bundle chunk;
- animation, reduced-motion, RTL, responsive, accessibility, error-boundary and
  code-splitting coverage;
- presence of the professional libraries (`framer-motion`, `clsx`, `date-fns`,
  `react-error-boundary`, `axe-core`).

The audit is exposed as:

- `GET /api/v1/ui-audit` (session-protected, read-only);
- the low-risk, model-callable `ui.audit` action so the assistant can explain
  what is missing and what to do next;
- the **استودیو طراحی** view (`StudioPanel.tsx`, lazy-loaded), which shows the
  score, prioritized actions, every check and the dependency inventory.

It never edits files or installs packages; it only reports measured evidence.

## Professional libraries

| Library | Purpose |
| --- | --- |
| `framer-motion` | animated Studio (lazy chunk) |
| `clsx` | safe class composition |
| `date-fns` | relative/localised dates |
| `react-error-boundary` | one panel's error cannot blank the dashboard |
| `axe-core` | accessibility checks in tests |

`npm audit` reports 0 vulnerabilities after the install.

## What this is not

- It is not a second backend, port, database or frontend framework.
- It does not remove the specialised views; it replaces the *old landing
  experience* with a live command center and keeps every existing panel
  reachable from the same application shell.
