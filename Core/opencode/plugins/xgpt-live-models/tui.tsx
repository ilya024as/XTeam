import { Plugin } from "@opencode/plugin/tui"
import { createSignal } from "solid-js"
import {
  ago,
  bestLive,
  capabilities,
  duration,
  historyScore,
  isFreeChatModel,
  latency,
  mergeHistory,
  modelKey,
  modelRef,
  qualityLabel,
  qualityScore,
  sameModel,
  sortForMenu,
  statusFor,
  summarizeStats,
} from "./lib.ts"
import type { History, LiveModel, Measurements, Reason } from "./lib.ts"

/**
 * XGPT Auto Router — live, honest model availability for the OpenCode terminal.
 *
 * 1. Discovery uses the real OpenCode catalog (`client.model.list`) and every
 *    configured provider (`client.provider.list`), never a hard-coded list.
 *    Cached location data is only a fallback after an explicit sync.
 * 2. "Live" means a stateless `experimental.generate.text` ping returned a
 *    usable answer. No chat session is created, so no quota is burned twice and
 *    no "Session failed" noise is produced.
 * 3. Opening the menu is instant: it renders the last verified scan and starts
 *    a fresh scan in the background. `ctrl+r` re-pings and reopens the menu.
 * 4. Menu order is deterministic: live models first, then strongest family,
 *    then the lowest measured ping. Latency never outranks a frontier model.
 * 5. Every failure is reported with its real cause (quota, auth, region,
 *    overload, timeout) and the real retry window; silent models are not shown
 *    as usable.
 */

const PROBE_PROMPT = "Reply with exactly: XGPT-READY"
const PROBE_TIMEOUT_MS = 6_000
const STARTUP_BUDGET_MS = 9_000
const MENU_BUDGET_MS = 18_000
const WORKERS = 4
const MENU_LIMIT = 80
const FRESH_MS = 60_000

const IGNORED_PROVIDERS = new Set(["unorouter-live"])
/** After a real HTTP 429, never re-probe that provider until it cools down. */
const MIN_COOLDOWN_MS = 60_000

const cooldowns = new Map<string, number>()

function cooldownRemaining(providerID: string): number {
  return Math.max(0, (cooldowns.get(providerID) ?? 0) - Date.now())
}

function startCooldown(providerID: string, retryAfterMs?: number): number {
  const wait = Math.max(retryAfterMs ?? 0, MIN_COOLDOWN_MS)
  cooldowns.set(providerID, Date.now() + wait)
  return wait
}

const GLYPH = /[\u00ad\u200b\u200d-\u200f\u202a-\u202e\u2060-\u2064\ufeff\ufdd0-\ufdef\ue000-\uf8ff\ufff0-\uffff]/gu

type Probe = { model: LiveModel; ms: number }
type Stats = Record<string, number>

type ProviderStatus = {
  id: string
  name?: string
  total: number
  checked: number
  live: number
  reason?: Reason
  ms?: number
}

type Scan = {
  running: boolean
  total: number
  providerTotal: number
  providers: ProviderStatus[]
  checked: number
  found: Probe[]
  stats: Stats
  reason?: Reason
  measured: Measurements
  activeID: string
  activeName: string
  finishedAt?: number
}

function emptyScan(): Scan {
  return {
    running: false,
    total: 0,
    providerTotal: 0,
    providers: [],
    checked: 0,
    found: [],
    stats: {},
    measured: { reasons: {}, timings: {} },
    activeID: "",
    activeName: "—",
  }
}

function usable(text: unknown): boolean {
  if (typeof text !== "string") return false
  const value = text.trim()
  if (value.length < 2) return false
  const letters = Array.from(value).filter((ch) => /[\p{L}\p{N}]/u.test(ch)).length
  const glyphs = (value.match(GLYPH) ?? []).length
  return letters > 0 && glyphs < 8 && glyphs <= letters
}

function reasonOf(error: any): Reason {
  let payload = ""
  try {
    payload = JSON.stringify(error?.data ?? error ?? {})
  } catch {
    payload = String(error ?? "")
  }
  const raw = `${payload} ${String(error?.message ?? "")} ${String(error?.status ?? "")}`.toLowerCase()
  if (/consent|give it once/i.test(raw)) return "consent"
  if (/overloaded|no provider|billing group/i.test(raw)) return "overloaded"
  if (/not available in your country|country|region|geo/i.test(raw)) return "region"
  if (/rate|limit|429|quota|busy right now|free usage/i.test(raw)) return "rate_limit"
  if (/security policy|not allowed|403|forbidden|access denied/i.test(raw)) return "blocked"
  if (/invalid jwt|invalid api key|unauthorized|401|credential/i.test(raw)) return "auth"
  if (/timeout|timed|abort/i.test(raw)) return "timeout"
  if (/404|not_found|unavailable/i.test(raw)) return "unavailable"
  return "error"
}

function retryOf(error: any): number | undefined {
  const value = error?.data?.retryAfterMs ?? error?.retryAfterMs ?? error?.retryAfter
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : undefined
}

function bump(stats: Stats, reason: Reason): void {
  stats[reason] = (stats[reason] ?? 0) + 1
}

async function listModels(context: any): Promise<LiveModel[]> {
  const location = context.location ?? context.data?.location?.default?.()
  try {
    const response: any = await context.client.model.list({ location })
    const rows = Array.isArray(response) ? response : response?.data ?? []
    if (rows.length) return rows
  } catch {
    // Cached data is the fallback, but only after an explicit sync.
  }
  try {
    await context.data?.location?.model?.sync?.(location)
  } catch {
    // Keep the empty result instead of inventing models.
  }
  return context.data?.location?.model?.list?.(location) ?? []
}

async function listProviders(
  context: any,
): Promise<Array<{ id: string; name?: string }>> {
  const location = context.location ?? context.data?.location?.default?.()
  try {
    const response: any = await context.client.provider.list({ location })
    const rows = Array.isArray(response) ? response : response?.data ?? []
    if (rows.length) return rows.map((p: any) => ({ id: p.id, name: p.name }))
  } catch {
    // fall through
  }
  try {
    await context.data?.location?.provider?.sync?.(location)
  } catch {
    // fall through
  }
  const cached = context.data?.location?.provider?.list?.(location) ?? []
  return cached.map((p: any) => ({ id: p.id, name: p.name }))
}

function freeChatModels(models: LiveModel[]): LiveModel[] {
  return models.filter(
    (m) => m && !IGNORED_PROVIDERS.has(m.providerID) && isFreeChatModel(m),
  )
}

type Outcome = { probe: Probe } | { reason: Reason; retryAfterMs?: number }

async function probeOne(
  context: any,
  model: LiveModel,
  deadline: number,
  stats: Stats,
): Promise<Outcome> {
  const started = Date.now()
  const remaining = deadline - started
  const timeout = Math.min(PROBE_TIMEOUT_MS, Math.max(800, remaining))
  if (timeout < 800) {
    bump(stats, "timeout")
    return { reason: "timeout" }
  }
  try {
    const result: any = await context.client.experimental.generate.text(
      { prompt: PROBE_PROMPT, model: modelRef(model) },
      { signal: AbortSignal.timeout(timeout) },
    )
    const text = result?.data?.text ?? result?.text
    if (!usable(text)) {
      bump(stats, "error")
      return { reason: "error" }
    }
    return { probe: { model, ms: Date.now() - started } }
  } catch (error) {
    const reason = reasonOf(error)
    bump(stats, reason)
    return { reason, retryAfterMs: retryOf(error) }
  }
}

type ScanResult = {
  checked: number
  found: Probe[]
  stats: Stats
  reason?: Reason
  measured: Measurements
}

async function scan(
  context: any,
  queue: LiveModel[],
  budgetMs: number,
  stats: Stats,
  onProgress?: (checked: number, found: Probe[]) => void,
): Promise<ScanResult> {
  const deadline = Date.now() + budgetMs
  const found: Probe[] = []
  const reasons: Record<string, Reason> = {}
  const timings: Record<string, number> = {}
  const blockedProviders = new Set<string>()
  let checked = 0
  let firstReason: Reason | undefined

  const worker = async () => {
    while (Date.now() < deadline) {
      const model = queue.shift()
      if (!model) return
      const key = modelKey(model)

      // A provider that already answered 429 for this scan must not be probed
      // for its other models: that would burn the same exhausted quota.
      if (blockedProviders.has(model.providerID)) {
        reasons[key] = "rate_limit"
        checked++
        firstReason = firstReason ?? "rate_limit"
        onProgress?.(checked, [...found])
        continue
      }
      if (cooldownRemaining(model.providerID) > 0) {
        reasons[key] = "rate_limit"
        checked++
        firstReason = firstReason ?? "rate_limit"
        onProgress?.(checked, [...found])
        continue
      }

      const outcome = await probeOne(context, model, deadline, stats)
      checked++
      if ("probe" in outcome) {
        found.push(outcome.probe)
        reasons[key] = "live"
        timings[key] = outcome.probe.ms
      } else {
        reasons[key] = outcome.reason
        firstReason = firstReason ?? outcome.reason
        if (outcome.reason === "rate_limit") {
          blockedProviders.add(model.providerID)
          startCooldown(model.providerID, outcome.retryAfterMs)
        }
      }
      onProgress?.(checked, [...found])
    }
  }

  await Promise.all(Array.from({ length: Math.min(WORKERS, queue.length) }, worker))
  return {
    checked,
    found,
    stats,
    reason: firstReason,
    measured: { reasons, timings },
  }
}

function buildProviders(
  catalog: Array<{ id: string; name?: string }>,
  pool: LiveModel[],
  result?: ScanResult,
): ProviderStatus[] {
  const byProvider = new Map<string, LiveModel[]>()
  for (const m of pool) {
    const list = byProvider.get(m.providerID) ?? []
    list.push(m)
    byProvider.set(m.providerID, list)
  }
  return [...byProvider.keys()]
    .map((id) => {
      const models = byProvider.get(id) ?? []
      const measured = models
        .map((m) => ({ m, reason: result?.measured.reasons[modelKey(m)] }))
        .find((row) => row.reason)
      return {
        id,
        name: catalog.find((p) => p.id === id)?.name,
        total: models.length,
        checked: result ? models.filter((m) => result.measured.reasons[modelKey(m)]).length : 0,
        live: result ? models.filter((m) => result.measured.reasons[modelKey(m)] === "live").length : 0,
        reason: measured?.reason,
        ms: measured ? result?.measured.timings[modelKey(measured.m)] : undefined,
      }
    })
    .sort((a, b) => b.live - a.live || b.total - a.total || a.id.localeCompare(b.id))
}

/** Best-first probe queue, with a per-provider cap to avoid quota burn. */
function probeQueue(pool: LiveModel[], active?: LiveModel, history?: History): LiveModel[] {
  const out: LiveModel[] = []
  const seen = new Set<string>()
  if (active) {
    out.push(active)
    seen.add(modelKey(active))
  }
  const capFor = (providerID: string): number =>
    providerID === "unorouter" || providerID === "openrouter"
      ? 6
      : providerID === "opencode"
        ? 5
        : providerID.startsWith("console-")
          ? 4
          : 3
  const perProvider = new Map<string, number>()
  const ranked = [...pool].sort(
    (a, b) =>
      qualityScore(b) +
      historyScore(history?.[modelKey(b)], Date.now()) -
      (qualityScore(a) + historyScore(history?.[modelKey(a)], Date.now())),
  )
  for (const model of ranked) {
    const key = modelKey(model)
    if (seen.has(key)) continue
    const used = perProvider.get(model.providerID) ?? 0
    if (used >= capFor(model.providerID)) continue
    perProvider.set(model.providerID, used + 1)
    seen.add(key)
    out.push(model)
  }
  return out
}

function badgeText(scan: Scan): string {
  if (scan.running) return `AI ● ${scan.checked}/${scan.total} pinging`
  if (scan.found.length > 0) {
    const fastest = Math.min(...scan.found.map((probe) => probe.ms))
    return `AI ● ${scan.found.length} live / ${scan.total} free · ${latency(fastest)}`
  }
  if (scan.finishedAt) {
    const wait = scan.providers
      .map((p) => cooldownRemaining(p.id))
      .reduce((max, value) => Math.max(max, value), 0)
    if (wait > 0) return `AI ○ 0/${scan.total} free · quota ${duration(wait)}`
    const reason = scan.reason ? (summarizeStats(scan.stats).split(" · ")[0] ?? "") : ""
    return `AI ○ 0/${scan.total} free${reason ? ` · ${reason}` : ""}`
  }
  return scan.total ? `AI · ${scan.total} free · Ctrl+X M` : "AI · Ctrl+X M"
}

function badgeColor(scan: Scan): string {
  if (scan.running) return "#f2cc60"
  if (scan.found.length > 0) return "#7ee787"
  if (scan.finishedAt) return "#ff9b72"
  return "#8b949e"
}

function AiRouterBadge(props: { scan: () => Scan }) {
  return <text fg={badgeColor(props.scan())}>{badgeText(props.scan())}</text>
}

export default Plugin.define({
  id: "xgpt.ai-router",
  setup(context) {
    let disposed = false
    let scanning = false
    let inflight: Promise<Scan> | undefined
    const [scanState, setScanState] = createSignal<Scan>(emptyScan())
    const [history, setHistory] = context.storage.store("model-history", {
      initial: {} as History,
    })

    context.ui.slot({
      append: "home.footer.status",
      render: () => <AiRouterBadge scan={scanState} />,
    })
    context.ui.slot({
      append: "prompt.footer.status",
      render: () => <AiRouterBadge scan={scanState} />,
    })

    const activeModel = (): LiveModel | undefined => {
      const current: any = context.ui.model?.current?.()
      const ref = current?.model ?? current
      const id = String(ref?.modelID || ref?.id || "")
      const providerID = String(ref?.providerID || "")
      if (!id || !providerID) return undefined
      return { id, modelID: id, providerID, name: current?.name }
    }

    const labelFor = (active: LiveModel | undefined, pool: LiveModel[]): string => {
      if (!active) return "—"
      const match = pool.find((m) => sameModel(m, active))
      return match?.name || active.name || active.modelID || active.id
    }

    const refreshCatalog = async () => {
      const [models, providers] = await Promise.all([listModels(context), listProviders(context)])
      const pool = freeChatModels(models)
      const active = activeModel()
      return { models, providers, pool, active }
    }

    const commit = (
      pool: LiveModel[],
      catalog: Array<{ id: string; name?: string }>,
      active: LiveModel | undefined,
      result?: ScanResult,
      running = false,
    ) => {
      if (disposed) return
      setScanState({
        running,
        total: pool.length,
        providerTotal: catalog.length,
        providers: buildProviders(catalog, pool, result),
        checked: result?.checked ?? 0,
        found: result?.found ?? [],
        stats: result?.stats ?? {},
        reason: result?.reason,
        measured: result?.measured ?? emptyScan().measured,
        activeID: active ? modelKey(active) : "",
        activeName: labelFor(active, pool),
        finishedAt: result && !running ? Date.now() : undefined,
      })
    }

    const applyModel = async (model: LiveModel): Promise<boolean> => {
      const current: any = context.ui.router?.current?.()
      let sessionID: string | undefined =
        current?.type === "session" ? current.sessionID : current?.sessionID
      if (!sessionID) {
        // On the home screen there is no router context yet. Use the newest
        // real session instead of failing, so ctrl+x a still activates a model.
        try {
          const raw: any = await context.client.session.list({})
          const list: any[] = Array.isArray(raw)
            ? raw
            : raw?.data ?? raw?.sessions ?? raw?.items ?? []
          const newest = list
            .filter((item) => typeof item?.id === "string")
            .sort((a, b) => {
              const at = Date.parse(String(a?.time?.updated ?? a?.updatedAt ?? 0)) || 0
              const bt = Date.parse(String(b?.time?.updated ?? b?.updatedAt ?? 0)) || 0
              return bt - at
            })[0]
          sessionID = newest?.id
        } catch {
          sessionID = undefined
        }
      }
      if (!sessionID) {
        context.ui.toast.show({
          message: "No session yet — open a chat once, then ctrl+x a applies the live model",
          variant: "warning",
        })
        return false
      }
      try {
        await context.client.session.switchModel({ sessionID, model: modelRef(model) })
        const ms = scanState().measured.timings[modelKey(model)]
        context.ui.toast.show({
          message: `${model.name || model.id} activated${ms ? ` · ${latency(ms)}` : ""}`,
          variant: "success",
        })
        return true
      } catch (error: any) {
        context.ui.toast.show({
          message: `Could not switch model: ${error?.message ?? "request failed"}`,
          variant: "error",
        })
        return false
      }
    }

    const refreshLive = async (opts: {
      pool?: LiveModel[]
      active?: LiveModel
      providers?: Array<{ id: string; name?: string }>
      toast?: boolean
      startup?: boolean
    } = {}): Promise<Scan> => {
      if (disposed) return scanState()
      if (scanning) return inflight ?? scanState()
      scanning = true
      const task = (async (): Promise<Scan> => {
      try {
        let pool = opts.pool
        let active = opts.active
        let providers = opts.providers
        if (!pool || !providers) {
          const catalog = await refreshCatalog()
          pool = catalog.pool
          providers = catalog.providers
          active = catalog.active
        }
        if (disposed) return scanState()
        commit(pool, providers ?? [], active, undefined, true)

        const queue = probeQueue(pool, active, history)
        const stats: Stats = {}
        const result = await scan(
          context,
          queue,
          opts.startup ? STARTUP_BUDGET_MS : MENU_BUDGET_MS,
          stats,
          (checked, found) => {
            if (disposed) return
            setScanState((prev) => ({ ...prev, checked, found }))
          },
        )
        if (disposed) return scanState()
        commit(pool, providers ?? [], active, result)
        try {
          setHistory((draft: History) => {
            const next = mergeHistory(draft, result.measured, result.found, Date.now())
            for (const key of Object.keys(draft)) delete draft[key]
            Object.assign(draft, next)
          })
        } catch {
          // History is an optimisation, never a reason to hide live results.
        }
        if (opts.toast) {
          const live = result.found.length
          context.ui.toast.show({
            message: live
              ? `${live} free model${live === 1 ? "" : "s"} answered a real ping`
              : `No free model answered · ${summarizeStats(stats)}`,
            variant: live ? "success" : "warning",
          })
        }
        return scanState()
      } finally {
        scanning = false
        inflight = undefined
      }
      })()
      inflight = task
      return task
    }

    const autoRoute = async (pool?: LiveModel[], active?: LiveModel): Promise<void> => {
      let models = pool
      let current = active
      if (!models) {
        const catalog = await refreshCatalog()
        models = catalog.pool
        current = catalog.active
      }
      let state = scanState()
      if (!state.finishedAt || Date.now() - state.finishedAt > FRESH_MS) {
        state = await refreshLive({ pool: models, active: current, toast: true })
      }
      const best = bestLive(models, state.measured, Date.now())
      if (!best) {
        context.ui.toast.show({
          message: `Auto-route found no live free model · ${summarizeStats(state.stats)}`,
          variant: "warning",
        })
        return
      }
      await applyModel(best)
    }

    const showMenu = async (
      pool: LiveModel[],
      providers: Array<{ id: string; name?: string }>,
      active: LiveModel | undefined,
    ) => {
      const state = scanState()
      const now = Date.now()
      // While a scan is running, include the live probes it already found so the
      // menu is useful immediately, not only after the whole batch finishes.
      const measurements: Measurements = {
        reasons: { ...state.measured.reasons },
        timings: { ...state.measured.timings },
      }
      if (state.running) {
        for (const probe of state.found) {
          const key = modelKey(probe.model)
          measurements.reasons[key] = "live"
          measurements.timings[key] = probe.ms
        }
      }
      const sorted = sortForMenu(pool, measurements, history, active, now)
      // The menu is a promise, not a catalog: show only models that answered a
      // real ping. Anything else stays invisible instead of pretending to work.
      const liveModels = sorted.filter(
        (model) => measurements.reasons[modelKey(model)] === "live",
      )
      const liveCount = liveModels.length
      const scanned = state.finishedAt ? ago(state.finishedAt, now) : "not pinged yet"
      const failure = summarizeStats(state.stats)
      const livePerProvider = new Map<string, number>()
      for (const model of liveModels) {
        livePerProvider.set(
          model.providerID,
          (livePerProvider.get(model.providerID) ?? 0) + 1,
        )
      }
      const providerSummary = providers
        .filter((provider) => livePerProvider.has(provider.id))
        .map(
          (provider) =>
            `${provider.name || provider.id} ${livePerProvider.get(provider.id)}`,
        )
        .join(" · ")
      const skippedProviders = providers.length - livePerProvider.size

      if (!liveCount) {
        await context.ui.dialog.alert({
          title: "XGPT Auto Router · هیچ مدل زنده‌ای نیست",
          message: [
            state.running
              ? `در حال پینگ ${state.checked}/${state.total || pool.length}…`
              : `هیچ‌کدام از ${pool.length} مدل رایگان به پینگ واقعی پاسخ ندادند.`,
            providerSummary ? `زنده: ${providerSummary}` : "",
            skippedProviders > 0
              ? `${skippedProviders} ارائه‌دهنده بدون مدل زنده (توکن/سهمیه/منطقه).`
              : "",
            failure,
            "با ctrl+r دوباره پینگ کنید؛ فقط مدل‌های واقعاً پاسخ‌دهنده نمایش داده می‌شوند.",
          ]
            .filter(Boolean)
            .join("\n"),
        })
        return
      }

      const options: any[] = liveModels.slice(0, MENU_LIMIT).map((model, index) => {
        const key = modelKey(model)
        const status = statusFor(
          model,
          measurements,
          active,
          history[key],
          cooldownRemaining(model.providerID),
          now,
        )
        const q = qualityScore(model)
        const ms = measurements.timings[key]
        return {
          title: `${index + 1}. ${model.name || model.id} — ${status.label}`,
          value: modelRef(model),
          description: `${model.providerID} · ${capabilities(model)} · ${qualityLabel(q)} ${q}${ms ? ` · ${latency(ms)}` : ""}`,
          category: model.providerID,
          footer: status.footer,
        }
      })
      options.unshift({
        title: `★ Auto-route — best of ${liveCount} live free model${liveCount === 1 ? "" : "s"}`,
        value: { auto: true } as any,
        description: providerSummary
          ? `Live: ${providerSummary}`
          : "Strongest family first, then the lowest real ping",
        category: "Auto",
        footer: "AUTO",
      })

      const head = state.running
        ? `pinging ${state.checked}/${state.total || pool.length} · ${liveCount} live so far`
        : `${liveCount} live / ${pool.length} free`
      const chosen: any = await context.ui.dialog.select({
        title: `XGPT Auto Router · ${head}`,
        description: `Real ping · ${scanned} · ${providers.length} provider(s) · ${failure}`,
        options,
        actions: [
          {
            bind: "ctrl+r",
            title: "Re-ping live",
            selection: "none" as const,
            onTrigger: () => {
              context.ui.dialog.clear()
              void (async () => {
                await refreshLive({ pool, active, providers, toast: true })
                await showMenu(pool, providers, active)
              })()
            },
          },
          {
            bind: "ctrl+a",
            title: "Auto-route best",
            selection: "none" as const,
            onTrigger: () => {
              context.ui.dialog.clear()
              void autoRoute(pool, active)
            },
          },
        ],
      })
      if (!chosen) return
      if (chosen?.auto) {
        await autoRoute(pool, active)
        return
      }
      await applyModel(chosen as LiveModel)
    }

    const openMenu = async () => {
      const { pool, providers, active } = await refreshCatalog()
      if (disposed) return
      if (!pool.length) {
        await context.ui.dialog.alert({
          title: "XGPT Auto Router",
          message: "No zero-cost chat models are exposed by the connected providers.",
        })
        return
      }
      const state = scanState()
      const fresh = !!state.finishedAt && Date.now() - state.finishedAt < FRESH_MS
      if (!fresh && !scanning) {
        // Never block the menu on the network: show last-known state now and
        // let the badge/toast report the fresh scan when it finishes.
        void refreshLive({ pool, active, providers, toast: true })
      }
      await showMenu(pool, providers, active)
    }

    context.keymap.layer(() => ({
      mode: "global",
      priority: 100,
      commands: [
        {
          id: "xgpt.liveModels",
          title: "XGPT Auto Router — free models with a real ping",
          group: "XGPT",
          bind: "<leader>m",
          palette: true,
          slash: { name: "ai-router", aliases: ["xgpt-models"] },
          run: () => openMenu(),
        },
        {
          id: "xgpt.autoRoute",
          title: "XGPT Auto Router — auto-route the best live free model",
          group: "XGPT",
          bind: "<leader>a",
          palette: true,
          slash: { name: "auto-route", aliases: ["xgpt-auto"] },
          run: () => autoRoute(),
        },
        {
          id: "xgpt.liveModels.alt",
          title: "XGPT Auto Router — live free models",
          group: "XGPT",
          bind: "ctrl+alt+m",
          palette: false,
          run: () => openMenu(),
        },
      ],
      bindings: ["xgpt.liveModels", "xgpt.autoRoute", "xgpt.liveModels.alt"],
    }))

    const kickoff = setTimeout(() => {
      if (disposed) return
      void refreshLive({ startup: true })
    }, 250)

    return () => {
      disposed = true
      clearTimeout(kickoff)
    }
  },
})
