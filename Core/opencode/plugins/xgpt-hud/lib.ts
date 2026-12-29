/**
 * Pure helpers for the XGPT HUD TUI plugin.
 *
 * Kept free of OpenCode/OpenTUI imports so the formatting rules that the
 * status strip relies on can be unit-tested with Node directly.
 */

export type Health = {
  state: "checking" | "up" | "down"
  version?: string
  pid?: number
  uptime?: number
}

export type StripInput = {
  health: Health
  model?: string
  branch?: string
  cost?: number
  retry?: number
}

/** Compact uptime: 42s, 17m, 3h07m. Negative or missing values render empty. */
export function fmtUptime(seconds?: number): string {
  if (!seconds || seconds < 0) return ""
  const s = Math.floor(seconds)
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m`
  return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`
}

/** The runtime segment only, without the leading dot. */
export function runtimeText(health: Health): string {
  if (health.state === "checking") return "runtime …"
  if (health.state === "down") return "runtime off"
  const version = health.version ? `v${health.version}` : "up"
  const uptime = fmtUptime(health.uptime)
  return `runtime ${version}${uptime ? " " + uptime : ""}`
}

/**
 * One deterministic line for the footer slot. Costs below one cent are hidden
 * so a productive session never shows a noisy `$0.000`.
 */
export function stripText(input: StripInput): string {
  const dot =
    input.health.state === "up" ? "●" : input.health.state === "checking" ? "◐" : "○"
  const cost = input.cost && input.cost > 0 ? ` $${input.cost.toFixed(3)}` : ""
  const branch = input.branch ? ` ${input.branch}` : ""
  const model = input.model ? input.model : "—"
  const retry = input.retry && input.retry > 0 ? ` ⟳${input.retry}` : ""
  return `${dot} ${runtimeText(input.health)}${cost}${branch} · ${model}${retry}`
}

/** Colour for the whole strip, chosen from the runtime state. */
export function stripColor(health: Health): string {
  if (health.state === "up") return "#7ee787"
  if (health.state === "checking") return "#f2cc60"
  return "#ff7b72"
}

/** Seconds until the scheduled retry, floored at zero. */
export function retryWaitSeconds(at: number, now: number): number {
  if (!Number.isFinite(at) || at <= now) return 0
  return Math.max(1, Math.round((at - now) / 1000))
}
