import * as React from "react"
import {
  MonitorIcon,
  MoonIcon,
  RotateCwIcon,
  Settings2Icon,
  SunIcon,
} from "lucide-react"
import { cn } from "cn"
import { toast } from "sonner"

import { useTheme } from "@/components/theme-provider"
import {
  hasSidecarChannel,
  onSidecarStatus,
  restartSidecar,
  rpc,
  sidecarStatus,
  type SidecarPing,
} from "@/lib/rpc"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"

const THEME_OPTIONS = [
  { value: "light", label: "浅色", icon: SunIcon },
  { value: "dark", label: "深色", icon: MoonIcon },
  { value: "system", label: "跟随系统", icon: MonitorIcon },
] as const

type EnginePhase = "checking" | "idle" | "ready" | "error" | "unavailable"

interface EngineState {
  phase: EnginePhase
  ping?: SidecarPing
  message?: string
}

const ENGINE_META: Record<
  EnginePhase,
  { label: string; dot: string; text: string }
> = {
  checking: {
    label: "检查中",
    dot: "bg-amber-500 animate-pulse",
    text: "text-muted-foreground",
  },
  idle: {
    label: "未启动",
    dot: "bg-muted-foreground/50",
    text: "text-muted-foreground",
  },
  ready: {
    label: "已就绪",
    dot: "bg-emerald-500",
    text: "text-emerald-600 dark:text-emerald-400",
  },
  error: {
    label: "连接失败",
    dot: "bg-destructive",
    text: "text-destructive",
  },
  unavailable: {
    label: "浏览器预览",
    dot: "bg-muted-foreground/40",
    text: "text-muted-foreground",
  },
}

function Section({
  title,
  description,
  children,
}: {
  title: string
  description?: string
  children: React.ReactNode
}) {
  return (
    <section className="space-y-3">
      <div className="space-y-0.5">
        <h2 className="text-sm font-medium">{title}</h2>
        {description ? (
          <p className="text-xs text-muted-foreground">{description}</p>
        ) : null}
      </div>
      {children}
    </section>
  )
}

function ShortcutRow({ label, keys }: { label: string; keys: string[] }) {
  return (
    <div className="flex items-center justify-between gap-4 py-1">
      <span className="text-sm text-muted-foreground">{label}</span>
      <span className="flex items-center gap-1">
        {keys.map((key) => (
          <kbd
            key={key}
            className="rounded-md border border-border bg-muted px-1.5 py-0.5 font-sans text-xs text-muted-foreground"
          >
            {key}
          </kbd>
        ))}
      </span>
    </div>
  )
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export type SettingsSheetProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function SettingsSheet({ open, onOpenChange }: SettingsSheetProps) {
  const { theme, setTheme } = useTheme()
  const [engine, setEngine] = React.useState<EngineState>(() =>
    hasSidecarChannel() ? { phase: "checking" } : { phase: "unavailable" }
  )
  const [restarting, setRestarting] = React.useState(false)
  const engineSeq = React.useRef(0)

  const probe = React.useCallback(async () => {
    const seq = ++engineSeq.current
    if (!hasSidecarChannel()) {
      return
    }
    try {
      const status = await sidecarStatus()
      if (seq !== engineSeq.current) return
      if (status.status !== "ready") {
        setEngine(
          status.status === "idle"
            ? { phase: "idle" }
            : { phase: "error", message: status.reason ?? "sidecar 未运行" }
        )
        return
      }
      const ping = await rpc<SidecarPing>("ping", {}, 5000)
      if (seq !== engineSeq.current) return
      setEngine({ phase: "ready", ping })
    } catch (error) {
      if (seq === engineSeq.current) {
        setEngine({ phase: "error", message: errorMessage(error) })
      }
    }
  }, [])

  React.useEffect(() => {
    if (!open) return
    // Defer the async probe one task: the effect itself must not schedule a
    // synchronous state update when the sheet opens.
    const timer = window.setTimeout(() => {
      void probe()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      engineSeq.current += 1
    }
  }, [open, probe])

  React.useEffect(() => {
    if (!open || !hasSidecarChannel()) return
    let cancelled = false
    let unlisten: (() => void) | undefined
    void onSidecarStatus((status) => {
      if (cancelled || status.status !== "down") return
      setEngine((current) =>
        current.phase === "ready"
          ? { phase: "error", message: status.reason ?? "sidecar 已退出" }
          : current
      )
    }).then((fn) => {
      if (cancelled) fn()
      else unlisten = fn
    })
    return () => {
      cancelled = true
      unlisten?.()
    }
  }, [open])

  const restart = React.useCallback(async () => {
    if (!hasSidecarChannel() || restarting) return
    const seq = ++engineSeq.current
    setRestarting(true)
    setEngine({ phase: "checking" })
    try {
      await restartSidecar()
      if (seq !== engineSeq.current) return
      const ping = await rpc<SidecarPing>("ping", {}, 15000)
      if (seq !== engineSeq.current) return
      setEngine({ phase: "ready", ping })
      toast.success("引擎已就绪", {
        description: `pid ${ping.pid} · protocol ${ping.protocolVersion}`,
      })
    } catch (error) {
      const message = errorMessage(error)
      if (seq === engineSeq.current) setEngine({ phase: "error", message })
      toast.error("引擎启动失败", { description: message })
    } finally {
      // Reset even if the sheet was closed mid-restart; otherwise reopening
      // would show a permanently disabled button.
      setRestarting(false)
    }
  }, [restarting])

  const engineMeta = ENGINE_META[engine.phase]
  const engineDetail =
    engine.phase === "ready" && engine.ping
      ? `pid ${engine.ping.pid} · protocol ${engine.ping.protocolVersion} · v${engine.ping.appVersion}`
      : engine.phase === "checking"
        ? "正在检查…"
        : engine.phase === "idle"
          ? "首次调用时自动启动"
          : engine.phase === "unavailable"
            ? "浏览器预览没有 stdio 通道"
            : engine.message ?? "sidecar 未运行"

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-[26rem]">
        <SheetHeader className="border-b border-border/70 px-5 py-4">
          <SheetTitle className="flex items-center gap-2 text-base">
            <Settings2Icon className="size-4 text-muted-foreground" />
            设置
          </SheetTitle>
          <SheetDescription>外观、引擎与快捷键</SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-5">
          <Section title="外观" description="主题跟随系统，或固定为浅色 / 深色">
            <ToggleGroup
              type="single"
              variant="outline"
              size="sm"
              spacing={0}
              aria-label="主题"
              value={theme}
              onValueChange={(value) => {
                if (value === "light" || value === "dark" || value === "system") {
                  setTheme(value)
                }
              }}
              className="w-full"
            >
              {THEME_OPTIONS.map(({ value, label, icon: Icon }) => (
                <ToggleGroupItem
                  key={value}
                  value={value}
                  className="flex-1 justify-center gap-1.5 data-[state=on]:bg-accent"
                >
                  <Icon className="size-3.5" />
                  {label}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          </Section>

          <Separator />

          <Section title="引擎" description="本地 Python 引擎通过 stdio 与客户端通信">
            <div className="flex items-center justify-between gap-3 rounded-lg border border-border/70 bg-muted/30 px-3 py-2.5">
              <div className="min-w-0 space-y-0.5">
                <p className="text-sm font-medium">Sidecar 引擎</p>
                <p className="truncate font-mono text-xs text-muted-foreground">
                  autotest-core · JSON-RPC 2.0
                </p>
                <p
                  className="truncate font-mono text-[11px] text-muted-foreground/80"
                  title={engineDetail}
                >
                  {engineDetail}
                </p>
                {engine.phase === "ready" && engine.ping?.project?.engineRoot ? (
                  <p
                    className="truncate font-mono text-[11px] text-muted-foreground/60"
                    title={engine.ping.project.engineRoot}
                  >
                    {engine.ping.project.engineRoot}
                  </p>
                ) : null}
              </div>
              <Badge
                variant="outline"
                className={cn("shrink-0 gap-1 font-normal", engineMeta.text)}
              >
                <span className={cn("size-1.5 rounded-full", engineMeta.dot)} />
                {engineMeta.label}
              </Badge>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground">
                首次调用时懒启动 · 重启会终止运行
              </span>
              <Button
                type="button"
                variant="outline"
                size="xs"
                disabled={!hasSidecarChannel() || restarting}
                title={
                  hasSidecarChannel()
                    ? "重启 autotest-core sidecar"
                    : "浏览器预览没有 sidecar 通道"
                }
                onClick={() => void restart()}
              >
                <RotateCwIcon
                  data-icon="inline-start"
                  className={restarting ? "animate-spin" : undefined}
                />
                {restarting
                  ? "启动中…"
                  : engine.phase === "ready"
                    ? "重启引擎"
                    : "启动引擎"}
              </Button>
            </div>
          </Section>

          <Separator />

          <Section title="快捷键">
            <div className="divide-y divide-border/60">
              <ShortcutRow label="切换侧边栏" keys={["Ctrl", "B"]} />
              <ShortcutRow label="展开 / 收起 AI 面板" keys={["Ctrl", "J"]} />
              <ShortcutRow label="打开设置" keys={["Ctrl", ","]} />
            </div>
          </Section>

          <Separator />

          <Section title="关于">
            <dl className="space-y-1.5 text-sm">
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">版本</dt>
                <dd className="font-mono text-xs">
                  {engine.ping?.appVersion ?? "—"}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">技术栈</dt>
                <dd className="text-xs">Tauri 2 · React 19 · shadcn/ui</dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">引擎</dt>
                <dd className="text-xs">Python 侧车 · v2 分析器协议</dd>
              </div>
            </dl>
          </Section>
        </div>

        <SheetFooter className="flex-row justify-end border-t border-border/70 px-5 py-3">
          <Button type="button" size="sm" onClick={() => onOpenChange(false)}>
            完成
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}
