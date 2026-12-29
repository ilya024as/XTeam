import { test } from "node:test"
import assert from "node:assert/strict"

import {
  fmtUptime,
  retryWaitSeconds,
  runtimeText,
  stripColor,
  stripText,
} from "./lib.ts"

test("uptime stays compact and never invents a unit", () => {
  assert.equal(fmtUptime(undefined), "")
  assert.equal(fmtUptime(0), "")
  assert.equal(fmtUptime(-5), "")
  assert.equal(fmtUptime(42), "42s")
  assert.equal(fmtUptime(60), "1m")
  assert.equal(fmtUptime(17 * 60 + 30), "17m")
  assert.equal(fmtUptime(3 * 3600 + 7 * 60), "3h07m")
})

test("runtime text reflects the real health state", () => {
  assert.equal(runtimeText({ state: "checking" }), "runtime …")
  assert.equal(runtimeText({ state: "down" }), "runtime off")
  assert.equal(runtimeText({ state: "up", version: "0.3.0" }), "runtime v0.3.0")
  assert.equal(
    runtimeText({ state: "up", version: "0.3.0", uptime: 600 }),
    "runtime v0.3.0 10m",
  )
  // No version from the server still reads honestly, never "vundefined".
  assert.equal(runtimeText({ state: "up" }), "runtime up")
})

test("strip text is one deterministic line", () => {
  assert.equal(stripText({ health: { state: "down" } }), "○ runtime off · —")
  assert.equal(
    stripText({
      health: { state: "up", version: "0.3.0", uptime: 42 },
      model: "deepseek-v4.1-flash-free",
      branch: "main",
      cost: 0.0421,
    }),
    "● runtime v0.3.0 42s $0.042 main · deepseek-v4.1-flash-free",
  )
})

test("zero and missing costs are hidden", () => {
  const base = { health: { state: "up" as const }, model: "m" }
  assert.equal(stripText(base), "● runtime up · m")
  assert.equal(stripText({ ...base, cost: 0 }), "● runtime up · m")
})

test("retry counter appears only while a retry is pending", () => {
  const base = { health: { state: "up" as const }, model: "m" }
  assert.equal(stripText(base), "● runtime up · m")
  assert.equal(stripText({ ...base, retry: 2 }), "● runtime up · m ⟳2")
  assert.equal(stripText({ ...base, retry: 0 }), "● runtime up · m")
})

test("strip colour follows runtime health", () => {
  assert.equal(stripColor({ state: "up" }), "#7ee787")
  assert.equal(stripColor({ state: "checking" }), "#f2cc60")
  assert.equal(stripColor({ state: "down" }), "#ff7b72")
})

test("retry wait is a non-negative whole number of seconds", () => {
  assert.equal(retryWaitSeconds(0, 1000), 0)
  assert.equal(retryWaitSeconds(4000, 1000), 3)
  assert.equal(retryWaitSeconds(1500, 1000), 1)
  assert.equal(retryWaitSeconds(Number.NaN, 1000), 0)
})
