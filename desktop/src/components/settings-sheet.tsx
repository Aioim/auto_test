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
import { invoke, isTauri } from "@tauri-apps/api/core"

import { useTheme } from "@/components/theme-provider"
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
  status?: AdapterStatus
  message?: string
}

interface AdapterStatus {
  status: string
  pid?: number | null
  engineId?: string | null
  engineVersion?: string | null
  protocol?: string | null
  error?: { message?: string } | null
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
    isTauri() ? { phase: "checking" } : { phase: "unavailable" }
  )
  const [restarting, setRestarting] = React.useState(false)
  const engineSeq = React.useRef(0)

  const probe = React.useCallback(async () => {
    const seq = ++engineSeq.current
    if (!isTauri()) return
    try {
      const status = await invoke<AdapterStatus>("host_adapter_status")
      if (seq !== engineSeq.current) return
      setEngine(
        status.status === "ready"
          ? { phase: "ready", status }
          : status.status === "idle"
            ? { phase: "idle" }
            : status.status === "starting"
              ? { phase: "checking" }
              : {
                  phase: "error",
                  message: status.error?.message ?? "适配器未运行",
                }
      )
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

  const restart = React.useCallback(async () => {
    if (!isTauri() || restarting) return
    const seq = ++engineSeq.current
    setRestarting(true)
    setEngine({ phase: "checking" })
    try {
      const status = await invoke<AdapterStatus>("host_adapter_restart")
      if (seq !== engineSeq.current) return
      setEngine({ phase: "ready", status })
      toast.success("引擎已就绪", {
        description: `pid ${status.pid ?? "-"} · protocol ${status.protocol ?? "-"}`,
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
    engine.phase === "ready" && engine.status
      ? `pid ${engine.status.pid ?? "-"} · protocol ${engine.status.protocol ?? "-"} · ${engine.status.engineId ?? "engine"} ${engine.status.engineVersion ?? ""}`.trim()
      : engine.phase === "checking"
        ? "正在检查…"
        : engine.phase === "idle"
          ? "首次调用时自动启动"
          : engine.phase === "unavailable"
            ? "浏览器预览没有宿主通道"
            : engine.message ?? "适配器未运行"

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
                <p className="text-sm font-medium">引擎适配器</p>
                <p className="truncate font-mono text-xs text-muted-foreground">
                  宿主直连 · JSON-RPC 2.0
                </p>
                <p
                  className="truncate font-mono text-[11px] text-muted-foreground/80"
                  title={engineDetail}
                >
                  {engineDetail}
                </p>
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
                disabled={!isTauri() || restarting}
                title={
                  isTauri()
                    ? "重启引擎适配器"
                    : "浏览器预览没有宿主通道"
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
                <dt className="text-muted-foreground">引擎版本</dt>
                <dd className="font-mono text-xs">
                  {engine.status?.engineVersion ?? "—"}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">技术栈</dt>
                <dd className="text-xs">Tauri 2 · React 19 · shadcn/ui</dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">引擎</dt>
                <dd className="text-xs">Python 适配器 · v2 分析器协议</dd>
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
