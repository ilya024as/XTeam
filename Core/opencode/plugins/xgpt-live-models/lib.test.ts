import { test } from "node:test"
import assert from "node:assert/strict"
import {
  ago,
  bestLive,
  duration,
  effectiveLatency,
  groupOf,
  historyScore,
  isChatModel,
  isFree,
  isFreeChatModel,
  mergeHistory,
  modelKey,
  qualityLabel,
  qualityScore,
  rankScore,
  sortForMenu,
  statusFor,
} from "./lib.ts"

const free = (id: string, providerID = "opencode") => ({
  id,
  modelID: id,
  providerID,
  cost: [{ input: 0, output: 0 }],
  type: "chat",
  capabilities: { tools: true, input: ["text"], output: ["text"] } as any,
  limit: { context: 200_000 },
  enabled: true,
  status: "active",
})

test("free detection follows id suffix and real zero pricing", () => {
  assert.equal(isFree(free("deepseek-v4.1-flash-free")), true)
  assert.equal(isFree({ ...free("x"), cost: [{ input: 1, output: 2 }] }), false)
  assert.equal(isFree({ ...free("y"), cost: [] }), false)
  assert.equal(isFree(free("paid-model")), true) // explicit zero cost
})

test("chat filter rejects zero-cost utility endpoints", () => {
  assert.equal(isChatModel(free("active-speaker-detection")), false)
  assert.equal(isChatModel(free("synthetic-video-detector")), false)
  assert.equal(isChatModel(free("riva-translate-4b-instruct-v2")), false)
  assert.equal(isChatModel(free("studiovoice")), false)
  assert.equal(isChatModel(free("nemotron-3.5-super-vl-120b")), true)
  assert.equal(isChatModel({ ...free("embedding-3"), type: "embedding" }), false)
  assert.equal(isFreeChatModel({ ...free("paid"), cost: [{ input: 2, output: 3 }] }), false)
})

test("quality ranking prefers frontier families over small free models", () => {
  const deepseek = qualityScore(free("deepseek-v4.1-flash-free"))
  const kimi = qualityScore(free("moonshotai/kimi-k3.1-pro"))
  const lfm = qualityScore(free("liquid/lfm-3-1.7b:free", "openrouter"))
  const lightning = qualityScore(free("nvidia/nemotron-3.5-lightning-30b-a3b"))
  assert.ok(deepseek > lfm, `${deepseek} > ${lfm}`)
  assert.ok(kimi > lightning, `${kimi} > ${lightning}`)
  assert.equal(qualityLabel(100), "frontier")
})

test("menu sort puts live models first, then quality, then measured latency", () => {
  const a = free("liquid/lfm-3-1.7b:free", "openrouter")
  const b = free("deepseek-v4.1-flash-free")
  const c = free("moonshotai/kimi-k3.1-pro")
  const d = free("nvidia/nemotron-3.5-lightning-30b-a3b")
  const pool = [a, b, c, d]
  const measurements = {
    reasons: {
      [modelKey(a)]: "live" as const,
      [modelKey(b)]: "live" as const,
      [modelKey(c)]: "rate_limit" as const,
    },
    timings: { [modelKey(a)]: 200, [modelKey(b)]: 900 },
  }
  const sorted = sortForMenu(pool, measurements, {}, undefined, 1_000)
  assert.equal(modelKey(sorted[0]), modelKey(b)) // live + better family
  assert.equal(modelKey(sorted[1]), modelKey(a)) // live + faster
  assert.ok([modelKey(c), modelKey(d)].includes(modelKey(sorted[2])))
})

test("active model is ranked above untested catalog entries", () => {
  const a = free("liquid/lfm-3-1.7b:free", "openrouter")
  const b = free("deepseek-v4.1-flash-free")
  const sorted = sortForMenu([a, b], { reasons: {}, timings: {} }, {}, b, 1_000)
  assert.equal(modelKey(sorted[0]), modelKey(b))
  assert.equal(groupOf(b, undefined, b, undefined, 1_000), 1)
})

test("history gives recency credit and decays failures", () => {
  const now = 10_000_000
  assert.ok(historyScore({ lastOk: now - 1_000, ok: 5 }, now) > 0)
  assert.ok(historyScore({ lastFail: now - 1_000, fail: 5 }, now) < 0)
  assert.equal(historyScore({ lastFail: now - 3_600_000 }, now), 0)
  assert.equal(effectiveLatency({ ewmaMs: 420 }, 300), 300)
  assert.equal(effectiveLatency({ ewmaMs: 420 }, undefined), 420)
})

test("best live model is the strongest family, then the fastest ping", () => {
  const lfm = free("liquid/lfm-3-1.7b:free", "openrouter")
  const kimi = free("moonshotai/kimi-k3.1-pro")
  const deepseek = free("deepseek-v4.1-flash-free")
  const deepseekSlow = { ...deepseek, providerID: "unorouter", id: deepseek.id + "2" }
  const measurements = {
    reasons: {
      [modelKey(lfm)]: "live" as const,
      [modelKey(kimi)]: "auth" as const,
      [modelKey(deepseek)]: "live" as const,
      [modelKey(deepseekSlow)]: "live" as const,
    },
    timings: { [modelKey(lfm)]: 50, [modelKey(deepseek)]: 400, [modelKey(deepseekSlow)]: 150 },
  }
  const best = bestLive([lfm, kimi, deepseek, deepseekSlow], measurements, 1_000)
  assert.equal(modelKey(best!), modelKey(deepseekSlow))
})

test("status is truthful for live, quota, auth and unpinged models", () => {
  const m = free("deepseek-v4.1-flash-free")
  const now = 1_000_000
  assert.equal(statusFor(m, { reasons: { [modelKey(m)]: "live" }, timings: { [modelKey(m)]: 412 } }, undefined, undefined, 0, now).footer, "LIVE 412ms")
  assert.match(statusFor(m, { reasons: { [modelKey(m)]: "rate_limit" }, timings: {} }, undefined, undefined, 40_000_000, now).label, /retry 11h/)
  assert.equal(statusFor(m, { reasons: { [modelKey(m)]: "auth" }, timings: {} }, undefined, undefined, 0, now).footer, "NO ACCESS")
  assert.equal(statusFor(m, { reasons: {}, timings: {} }, undefined, undefined, 0, now).footer, "NOT PINGED")
  assert.equal(statusFor(m, { reasons: {}, timings: {} }, undefined, { lastOk: now - 60_000, ewmaMs: 380 }, 0, now).footer, "LAST 380ms")
})

test("mergeHistory accumulates EWMA, success and failure counters", () => {
  const m = free("deepseek-v4.1-flash-free")
  const n = free("liquid/lfm-3-1.7b:free", "openrouter")
  const measurements = {
    reasons: { [modelKey(m)]: "live" as const, [modelKey(n)]: "rate_limit" as const },
    timings: { [modelKey(m)]: 400 },
  }
  const first = mergeHistory({}, measurements, [{ model: m, ms: 400 }], 5_000)
  assert.equal(first[modelKey(m)].ewmaMs, 400)
  assert.equal(first[modelKey(m)].ok, 1)
  assert.equal(first[modelKey(n)].fail, 1)
  const second = mergeHistory(first, { reasons: { [modelKey(m)]: "live" }, timings: { [modelKey(m)]: 600 } }, [{ model: m, ms: 600 }], 6_000)
  assert.equal(second[modelKey(m)].ewmaMs, 480)
  assert.equal(second[modelKey(m)].ok, 2)
})

test("duration and ago are human readable", () => {
  assert.equal(duration(11 * 60 * 60 * 1000), "11h")
  assert.equal(duration(90_000), "2m")
  assert.equal(ago(1_000, 4_000), "just now")
  assert.equal(ago(1_000, 61_000), "1m ago")
})

test("rankScore rewards live and low latency without hiding quality", () => {
  const good = free("moonshotai/kimi-k3.1-pro")
  const small = free("liquid/lfm-3-1.7b:free", "openrouter")
  const now = 1_000
  assert.ok(rankScore(good, "live", 900, undefined, now) > rankScore(small, "live", 100, undefined, now))
})
