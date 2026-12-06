import * as React from "react"

/**
 * 面板关闭后把焦点还给触发元素。
 *
 * 打开时记录 `document.activeElement`（通常是标题栏的 AI 按钮），关闭时恢复；
 * 面板内部自己的自动聚焦（30ms 后 focus 输入框）发生在记录之后，不会覆盖记录。
 * 触发按钮可能因全屏/重建而卸载，此时回退到带 `aria-controls={panelId}` 的按钮。
 * 首次挂载（open=false）不执行归还，避免启动时抢焦点。
 */
export function useFocusReturn(open: boolean, panelId: string) {
  const triggerRef = React.useRef<HTMLElement | null>(null)
  const hasOpened = React.useRef(false)

  React.useEffect(() => {
    if (open) {
      hasOpened.current = true
      const active = document.activeElement
      // body / documentElement 不算可归还的触发元素，否则关闭时 .focus() 无效。
      triggerRef.current =
        active instanceof HTMLElement &&
        active !== document.body &&
        active !== document.documentElement
          ? active
          : null
      return
    }

    if (!hasOpened.current) return
    hasOpened.current = false

    const stored = triggerRef.current
    triggerRef.current = null
    const trigger =
      stored?.isConnected && !stored.matches(":disabled")
        ? stored
        : document.querySelector<HTMLElement>(
            `[aria-controls="${CSS.escape(panelId)}"]`
          )
    trigger?.focus({ preventScroll: true })
  }, [open, panelId])
}
