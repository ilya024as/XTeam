import { Plugin } from "@opencode/plugin/tui"
import { createSignal } from "solid-js"
import {
  fmtUptime,
  retryWaitSeconds,
  stripColor,
  stripText,
} from "./lib.ts"
import type { Health } from "./lib.ts"

/**
 * XGPT HUD — a calm, live status strip for the OpenCode terminal.
 *
 * It answers three questions at a glance, without opening any dialog:
 *   1. Is the canonical XGPT runtime on 127.0.0.1:41813 reachable right now?
 *   2. Which branch is this session working on?
 *   3. Which model and reasoning variant is the prompt bound to?
 *
 * The strip is intentionally one `<text>` node so it can never break the host
 * layout. A provider retry is shown as a quiet counter and a recovery toast,
 * instead of leaving the user staring at a raw socket error.
 */

const HEALTH_URL = "http://127.0.0.1:41813/api/v1/health"
const POLL_MS = 10_000

async function probe(): Promise<Health> {
  try {
    const res = await fetch(HEALTH_URL, { signal: AbortSignal.timeout(2500) })
    if (!res.ok) return { state: "down" }
    const body: any = await res.json()
    if (body?.status !== "ok") return { state: "down" }
    return {
      state: "up",
      version: body?.version,
      pid: body?.pid,
      uptime: body?.uptime_seconds,
    }
  } catch {
    return { state: "down" }
  }
}

export default Plugin.define({
  id: "xgpt.hud",
  setup(context) {
    let disposed = false
    let timer: ReturnType<typeof setInterval> | undefined
    const [health, setHealth] = createSignal<Health>({ state: "checking" })
    // Session-local toggle: a TUI plugin must never fail because a persisted
    // preference file is missing or malformed.
    const [hudEnabled, setHudEnabled] = createSignal(true)
    // A provider retry is a normal, self-healing event. Showing it as a calm
    // counter replaces the raw "ECONNRESET … attempt 2" socket text.
    const [retry, setRetry] = createSignal(0)

    const currentSession = (): string | undefined => {
      try {
        const current: any = (context.ui as any).router?.current?.()
        if (!current) return undefined
        if (current.type === "session") return current.sessionID
        return current.sessionID
      } catch {
        return undefined
      }
    }

    const modelLabel = (): string => {
      try {
        const selected: any = context.ui.model.current()
        const ref = selected?.model ?? selected
        const name =
          selected?.name ||
          ref?.name ||
          ref?.modelID ||
          ref?.id ||
          ""
        const variant = selected?.variant ? `:${selected.variant}` : ""
        return name ? `${name}${variant}` : "—"
      } catch {
        return "—"
      }
    }

    const color = (): string => stripColor(health())

    const strip = (): string => {
      const cost = (() => {
        try {
          const id = currentSession()
          if (!id) return undefined
          return context.data.session.cost(id) || undefined
        } catch {
          return undefined
        }
      })()
      const branch = (() => {
        try {
          const info = context.data.location.vcs.info(context.location)
          return info?.branch?.current || undefined
        } catch {
          return undefined
        }
      })()
      return stripText({
        health: health(),
        model: modelLabel(),
        branch,
        cost,
        retry: retry(),
      })
    }

    const refresh = async (announce: boolean) => {
      const next = await probe()
      if (disposed) return
      const previous = health()
      setHealth(next)
      if (!announce) return
      if (previous.state === "down" && next.state === "up") {
        context.ui.toast.show({
          title: "XGPT runtime",
          message:
            "رانتایم دوباره وصل شد" +
            (next.version ? ` · نسخه ${next.version}` : ""),
          variant: "success",
          duration: 2500,
        })
      } else if (previous.state === "up" && next.state === "down") {
        context.ui.toast.show({
          title: "XGPT runtime",
          message: "رانتایم قطع شد · از /runtime برای بررسی و روشن کردن استفاده کنید",
          variant: "warning",
          duration: 3500,
        })
      }
    }

    const StatusStrip = () => {
      if (!hudEnabled()) return null
      return (
        <text fg={color()}>{strip()}</text>
      )
    }

    context.ui.slot({ append: "home.footer.status", render: () => <StatusStrip /> })
    context.ui.slot({ append: "prompt.footer.status", render: () => <StatusStrip /> })

    context.keymap.layer(() => ({
      mode: "global",
      commands: [
        {
          id: "xgpt.runtime.show",
          title: "XGPT: وضعیت رانتایم",
          group: "XGPT",
          slash: { name: "runtime" },
          palette: true,
          suggested: true,
          run: async () => {
            const next = await probe()
            setHealth(next)
            const where = (() => {
              try {
                return context.data.location.vcs.info(context.location)?.branch?.current || "—"
              } catch {
                return "—"
              }
            })()
            const spend = (() => {
              try {
                const id = currentSession()
                return id ? context.data.session.cost(id) : undefined
              } catch {
                return undefined
              }
            })()
            const common =
              `مدل: ${modelLabel()}\n` +
              `شاخه: ${where}\n` +
              (spend ? `هزینهٔ نشست: $${spend.toFixed(3)}\n` : "")
            if (next.state === "up") {
              await context.ui.dialog.alert({
                title: "وضعیت XGPT",
                message:
                  `رانتایم: متصل · نسخه ${next.version ?? "?"}` +
                  (next.uptime ? ` · ${fmtUptime(next.uptime)}` : "") +
                  (next.pid ? ` · pid ${next.pid}` : "") +
                  "\n" +
                  common,
              })
              return
            }
            await context.ui.dialog.alert({
              title: "وضعیت XGPT",
              message:
                "رانتایم: قطع (127.0.0.1:41813 پاسخ نمیدهد)\n" +
                common +
                "\nروشهای روشن کردن:\n" +
                "1. از اپ کپسول XGPT دکمهٔ «روشن کردن رانتایم» را بزنید.\n" +
                "2. یا در Termux این دستور را اجرا کنید:\n     sv up xgpt",
            })
          },
        },
        {
          id: "xgpt.hud.toggle",
          title: "XGPT: نمایش/پنهان کردن نوار وضعیت",
          group: "XGPT",
          slash: { name: "hud" },
          palette: true,
          run: async () => {
            const next = !hudEnabled()
            setHudEnabled(next)
            context.ui.toast.show({
              message: next ? "نوار وضعیت نمایش داده میشود" : "نوار وضعیت پنهان شد",
              duration: 1600,
            })
          },
        },
      ],
      bindings: ["xgpt.runtime.show"],
    }))

    // A retry is the system healing itself, not a dead end. Replace the raw
    // socket text with a short, honest counter and confirm recovery.
    let hadRetry = false
    const stopRetry = context.data.on("session.retry.scheduled", (event: any) => {
      const attempt = Number(event?.data?.attempt ?? 1)
      const wait = retryWaitSeconds(Number(event?.data?.at ?? 0), Date.now())
      hadRetry = true
      setRetry(attempt)
      context.ui.toast.show({
        title: "XGPT · اتصال مدل",
        message:
          `تلاش دوباره ${attempt}` +
          (wait ? ` · ${wait} ثانیه` : "") +
          " · درخواست از دست نمیرود",
        variant: "warning",
        duration: 2200,
      })
    })
    const settle = () => {
      setRetry(0)
      if (!hadRetry) return
      hadRetry = false
      context.ui.toast.show({
        title: "XGPT · اتصال مدل",
        message: "اتصال دوباره برقرار شد و کار ادامه پیدا کرد",
        variant: "success",
        duration: 2000,
      })
    }
    const stopOk = context.data.on("session.execution.succeeded", settle)
    const stopFailed = context.data.on("session.execution.failed", () => {
      setRetry(0)
      hadRetry = false
    })

    void refresh(false)
    timer = setInterval(() => {
      void refresh(true)
    }, POLL_MS)

    return () => {
      disposed = true
      if (timer) clearInterval(timer)
      stopRetry()
      stopOk()
      stopFailed()
    }
  },
})
