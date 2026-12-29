/**
 * Pure helpers for the XGPT Auto Router TUI plugin.
 *
 * Kept free of OpenCode/OpenTUI imports so the ranking, free-model detection,
 * status labels and history maths can be unit-tested with Node directly.
 */

export type ModelCost = { input?: number; output?: number }

export type LiveModel = {
  id: string
  modelID?: string
  providerID: string
  name?: string
  cost?: ModelCost[]
  status?: string
  enabled?: boolean
  type?: string
  limit?: { context?: number; output?: number }
  capabilities?: { tools?: boolean; input?: string[]; output?: string[] }
}

export type Reason =
  | "live"
  | "rate_limit"
  | "consent"
  | "overloaded"
  | "auth"
  | "region"
  | "blocked"
  | "timeout"
  | "unavailable"
  | "error"

export type HistoryEntry = {
  ok?: number
  fail?: number
  ewmaMs?: number
  lastOk?: number
  lastFail?: number
  lastReason?: Reason
}

export type History = Record<string, HistoryEntry>

export type Measurements = {
  reasons: Record<string, Reason>
  timings: Record<string, number>
}

export type ModelStatus = {
  label: string
  footer: string
  live: boolean
  tone: "live" | "active" | "quota" | "failure" | "idle"
}

/** Endpoints that are zero-cost but cannot hold a chat conversation. */
const UTILITY =
  /(active-speaker|synthetic-video|video-detector|content-safety|safety-guard|calibration|translate|paligemma|studiovoice|bevformer|streampetr|sparsedrive|\bembed|rerank|moderation|\btts\b|\basr\b)/i

/** Curated quality tiers; higher is stronger. First match wins. */
const TIERS: Array<{ re: RegExp; score: number }> = [
  {
    re: /claude.*(opus|sonnet)|gpt-5(?:\.\d+)?(?!.*mini)|gemini-3(?:\.\d+)?-pro|deepseek|kimi.*(?:k3|pro)|glm-5|nemotron.*ultra|mistral-large|qwen.*(?:max|plus)|minimax-m[34](?!.*flash)/i,
    score: 100,
  },
  {
    re: /claude|gemini|gpt|glm|kimi|minimax|gemma|step|nemotron|mistral|mixtral|qwen/i,
    score: 88,
  },
  {
    re: /flash|lightning|bolt|mini|small|nano|lfm|laguna|inkling|ernie|llama|paligemma/i,
    score: 74,
  },
]

export function modelKey(model: LiveModel): string {
  return `${model.providerID}/${model.modelID || model.id}`
}

export function modelRef(model: LiveModel) {
  return { id: model.modelID || model.id, providerID: model.providerID }
}

export function sameModel(a?: LiveModel, b?: LiveModel): boolean {
  return !!a && !!b && modelKey(a) === modelKey(b)
}

export function isFree(model: LiveModel): boolean {
  const id = String(model.id || model.modelID || "")
  if (/:(?:free)$|-(?:free)$/i.test(id)) return true
  const costs = Array.isArray(model.cost) ? model.cost : []
  return costs.some((c) => Number(c?.input) === 0 && Number(c?.output) === 0)
}

export function isChatModel(model: LiveModel): boolean {
  const id = String(model.modelID || model.id || "")
  if (UTILITY.test(id)) return false
  if (model.type !== undefined && model.type !== "chat") return false
  if (model.capabilities?.output && !model.capabilities.output.includes("text")) return false
  return true
}

export function isFreeChatModel(model: LiveModel): boolean {
  return (
    !!model &&
    model.enabled !== false &&
    model.status !== "deprecated" &&
    isChatModel(model) &&
    isFree(model)
  )
}

/** Deterministic quality score from the model family and advertised limits. */
export function qualityScore(model: LiveModel): number {
  const id = String(model.modelID || model.id || "")
  let score = 70
  for (const tier of TIERS) {
    if (tier.re.test(id)) {
      score = tier.score
      break
    }
  }
  const context = Number(model.limit?.context ?? 0)
  if (context >= 1_000_000) score += 4
  else if (context >= 200_000) score += 2
  if (model.capabilities?.tools) score += 3
  if ((model.capabilities?.input ?? []).includes("image")) score += 2
  return score
}

export function qualityLabel(score: number): string {
  if (score >= 100) return "frontier"
  if (score >= 90) return "strong"
  if (score >= 80) return "capable"
  if (score >= 70) return "light"
  return "basic"
}

export function effectiveLatency(entry: HistoryEntry | undefined, measured?: number): number | undefined {
  if (typeof measured === "number" && measured > 0) return measured
  if (entry && typeof entry.ewmaMs === "number" && entry.ewmaMs > 0) return entry.ewmaMs
  return undefined
}

export function historyScore(entry: HistoryEntry | undefined, now: number): number {
  if (!entry) return 0
  let score = 0
  if (entry.lastOk) {
    const age = Math.max(0, now - entry.lastOk)
    if (age < 10 * 60_000) score += 6 - Math.min(6, age / 100_000)
  }
  if (entry.lastFail) {
    const age = Math.max(0, now - entry.lastFail)
    if (age < 5 * 60_000) score -= 5
  }
  const ok = entry.ok ?? 0
  const fail = entry.fail ?? 0
  const attempts = ok + fail
  if (attempts >= 3) score += ((ok / attempts) - 0.5) * 6
  return score
}

export function latency(ms?: number): string {
  if (!ms || ms <= 0) return "—"
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`
}

export function category(ms?: number): string {
  if (!ms || ms <= 0) return "unknown"
  return ms < 1800 ? "fast" : ms < 4000 ? "medium" : "slow"
}

export function ago(ms: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - ms) / 1000))
  if (seconds < 5) return "just now"
  if (seconds < 60) return `${seconds}s ago`
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  return `${Math.round(minutes / 60)}h ago`
}

export function duration(ms?: number): string {
  if (!ms || ms <= 0) return ""
  if (ms < 60_000) return `${Math.ceil(ms / 1000)}s`
  const minutes = Math.ceil(ms / 60_000)
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `${hours}h ${rest}m` : `${hours}h`
}

export function capabilities(model: LiveModel): string {
  const c = model.capabilities ?? {}
  const parts: string[] = []
  if (c.tools) parts.push("tools")
  if ((c.input ?? []).includes("image")) parts.push("vision")
  if (model.limit?.context) parts.push(`${Math.round(model.limit.context / 1000)}K`)
  return parts.length ? parts.join(" · ") : "text"
}

/** Ranking used by both the menu and auto-route. Higher is better. */
export function rankScore(
  model: LiveModel,
  reason: Reason | undefined,
  timing: number | undefined,
  entry: HistoryEntry | undefined,
  now: number,
): number {
  let score = qualityScore(model) + historyScore(entry, now)
  // Measured latency is a tie-breaker, not a quality claim: max 8 points.
  const measured = effectiveLatency(entry, timing)
  if (measured && measured > 0) score += Math.max(0, 8 - measured / 500)
  if (reason === "live") score += 100
  return score
}

/** Group 0 = live, 1 = current, 2 = recent success, 3 = untested. */
export function groupOf(
  model: LiveModel,
  reason: Reason | undefined,
  active: LiveModel | undefined,
  entry: HistoryEntry | undefined,
  now: number,
): number {
  if (reason === "live") return 0
  if (sameModel(model, active)) return 1
  if (entry?.lastOk && now - entry.lastOk < 10 * 60_000) return 2
  return 3
}

export function sortForMenu(
  pool: LiveModel[],
  measurements: Measurements,
  history: History,
  active: LiveModel | undefined,
  now = Date.now(),
): LiveModel[] {
  const decorated = pool.map((model) => {
    const key = modelKey(model)
    const reason = measurements.reasons[key]
    const entry = history[key]
    const group = groupOf(model, reason, active, entry, now)
    const score = rankScore(model, reason, measurements.timings[key], entry, now)
    const latencyMs = effectiveLatency(entry, measurements.timings[key]) ?? Number.POSITIVE_INFINITY
    return { model, group, score, latencyMs }
  })
  decorated.sort(
    (a, b) =>
      a.group - b.group ||
      b.score - a.score ||
      a.latencyMs - b.latencyMs ||
      a.model.providerID.localeCompare(b.model.providerID) ||
      String(a.model.modelID || a.model.id).localeCompare(String(b.model.modelID || b.model.id)),
  )
  return decorated.map((item) => item.model)
}

/** Best model that answered a real ping right now. Quality first, then ping. */
export function bestLive(
  pool: LiveModel[],
  measurements: Measurements,
  now = Date.now(),
): LiveModel | undefined {
  const live = pool.filter((model) => measurements.reasons[modelKey(model)] === "live")
  if (!live.length) return undefined
  return live.sort(
    (a, b) =>
      qualityScore(b) - qualityScore(a) ||
      (measurements.timings[modelKey(a)] ?? 1 << 30) - (measurements.timings[modelKey(b)] ?? 1 << 30) ||
      modelKey(a).localeCompare(modelKey(b)),
  )[0]
}

export const REASON_LABEL: Record<Reason, string> = {
  live: "live",
  rate_limit: "quota exhausted",
  consent: "consent required",
  overloaded: "no capacity",
  auth: "invalid credentials",
  region: "region blocked",
  blocked: "access denied",
  timeout: "timeout",
  unavailable: "unavailable",
  error: "provider error",
}

export function statusFor(
  model: LiveModel,
  measurements: Measurements,
  active: LiveModel | undefined,
  entry: HistoryEntry | undefined,
  cooldownMs: number,
  now = Date.now(),
): ModelStatus {
  const key = modelKey(model)
  const reason = measurements.reasons[key]
  const measured = measurements.timings[key]
  const isActive = sameModel(model, active)

  if (reason === "live") {
    const ms = effectiveLatency(entry, measured)
    return {
      label: `PING ${latency(ms)} · ${category(ms)}`,
      footer: `LIVE ${latency(ms)}`,
      live: true,
      tone: "live",
    }
  }
  if (isActive) {
    return {
      label: measured ? `ACTIVE · last ping ${latency(measured)}` : "ACTIVE · current session",
      footer: "ACTIVE",
      live: false,
      tone: "active",
    }
  }
  if (reason === "rate_limit") {
    const wait = cooldownMs > 0 ? duration(cooldownMs) : ""
    return {
      label: wait ? `quota exhausted · retry ${wait}` : "quota exhausted",
      footer: "QUOTA",
      live: false,
      tone: "quota",
    }
  }
  if (reason) {
    return {
      label: REASON_LABEL[reason],
      footer: reason === "auth" || reason === "blocked" ? "NO ACCESS" : "DOWN",
      live: false,
      tone: "failure",
    }
  }
  const last = effectiveLatency(entry, undefined)
  if (last) {
    return {
      label: `last ok ${latency(last)}${entry?.lastOk ? ` · ${ago(entry.lastOk, now)}` : ""}`,
      footer: `LAST ${latency(last)}`,
      live: false,
      tone: "idle",
    }
  }
  return { label: "not pinged yet", footer: "NOT PINGED", live: false, tone: "idle" }
}

export function summarizeStats(stats: Record<string, number>): string {
  const parts = Object.entries(stats)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1])
    .map(([key, count]) => `${count} ${REASON_LABEL[key as Reason] ?? key}`)
  return parts.length ? parts.join(" · ") : "no failures recorded"
}

export function mergeHistory(history: History, measurements: Measurements, found: Array<{ model: LiveModel; ms: number }>, now = Date.now()): History {
  const next: History = { ...history }
  for (const probe of found) {
    const key = modelKey(probe.model)
    const prev = next[key] ?? {}
    next[key] = {
      ...prev,
      ok: (prev.ok ?? 0) + 1,
      ewmaMs: prev.ewmaMs ? Math.round(prev.ewmaMs * 0.6 + probe.ms * 0.4) : probe.ms,
      lastOk: now,
      lastReason: "live",
    }
  }
  for (const [key, reason] of Object.entries(measurements.reasons)) {
    if (reason === "live") continue
    const prev = next[key] ?? {}
    next[key] = {
      ...prev,
      fail: (prev.fail ?? 0) + 1,
      lastFail: now,
      lastReason: reason,
    }
  }
  return next
}
