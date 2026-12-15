import * as React from "react"
import {
  MonitorIcon,
  MoonIcon,
  Settings2Icon,
  SunIcon,
} from "lucide-react"

import { useTheme } from "@/components/theme-provider"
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

export type SettingsSheetProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function SettingsSheet({ open, onOpenChange }: SettingsSheetProps) {
  const { theme, setTheme } = useTheme()

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-[26rem]">
        <SheetHeader className="border-b border-border/70 px-5 py-4">
          <SheetTitle className="flex items-center gap-2 text-base">
            <Settings2Icon className="size-4 text-muted-foreground" />
            设置
          </SheetTitle>
          <SheetDescription>外观与快捷键</SheetDescription>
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

          <Section title="快捷键">
            <div className="divide-y divide-border/60">
              <ShortcutRow label="切换侧边栏" keys={["Ctrl", "B"]} />
              <ShortcutRow label="打开设置" keys={["Ctrl", ","]} />
            </div>
          </Section>

          <Separator />

          <Section title="关于">
            <dl className="space-y-1.5 text-sm">
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">技术栈</dt>
                <dd className="text-xs">Tauri 2 · React 19 · shadcn/ui</dd>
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
