/**
 * 通用竖向分隔条：拖动调整相邻面板宽度，双击恢复默认，左右键也能微调。
 *
 * 只负责把指针位移换算成「目标面板的下一宽度」，具体保存成像素还是比例
 * 由调用方决定；`minNext` 用于给右侧相邻面板留出最小可读宽度。
 */

import * as React from "react"
import { cn } from "cn"

import "./pane-resizer.css"

export type PaneResizerProps = {
  label: string
  /** 被调整宽度的元素；宽度按它的实测宽度计算。 */
  targetRef: React.RefObject<HTMLElement | null>
  /** 目标面板的最小宽度（px）。 */
  min: number
  /** 右侧相邻面板需要保留的最小宽度（px），默认 0。 */
  minNext?: number
  /** 当前宽度，仅用于 aria-valuenow；不传时省略该属性。 */
  value?: number
  onResize: (width: number) => void
  /** 双击 / 键盘恢复默认宽度。 */
  onReset: () => void
  className?: string
}

type DragState = {
  startX: number
  startWidth: number
  maxWidth: number
}

export function PaneResizer({
  label,
  targetRef,
  min,
  minNext = 0,
  value,
  onResize,
  onReset,
  className,
}: PaneResizerProps) {
  const dragRef = React.useRef<DragState | null>(null)
  const [dragging, setDragging] = React.useState(false)

  // 每次开始拖动 / 按方向键前重新量一次：相邻面板可能刚被其他分隔条改过宽度。
  const measure = React.useCallback(() => {
    const target = targetRef.current
    const next = target?.nextElementSibling as HTMLElement | null
    const startWidth = target?.getBoundingClientRect().width ?? 0
    const nextWidth = next?.getBoundingClientRect().width ?? 0
    return {
      startWidth,
      maxWidth: Math.max(min, startWidth + nextWidth - minNext),
    }
  }, [min, minNext, targetRef])

  const clamp = React.useCallback(
    (width: number, maxWidth: number) =>
      Math.max(min, Math.min(maxWidth, Math.round(width))),
    [min]
  )

  // 拖动期间禁止选中文本，避免从代码 / 表格里拖出蓝色选区。
  React.useEffect(() => {
    if (!dragging) return
    document.body.classList.add("pane-resizing")
    return () => document.body.classList.remove("pane-resizing")
  }, [dragging])

  const endDrag = React.useCallback(
    (node: HTMLElement, pointerId: number) => {
      if (!dragRef.current) return
      dragRef.current = null
      setDragging(false)
      if (node.hasPointerCapture(pointerId)) {
        node.releasePointerCapture(pointerId)
      }
    },
    []
  )

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.currentTarget.focus()
    const { startWidth, maxWidth } = measure()
    dragRef.current = { startX: event.clientX, startWidth, maxWidth }
    event.currentTarget.setPointerCapture(event.pointerId)
    setDragging(true)
  }

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag) return
    onResize(clamp(drag.startWidth + event.clientX - drag.startX, drag.maxWidth))
  }

  const onPointerEnd = (event: React.PointerEvent<HTMLDivElement>) => {
    endDrag(event.currentTarget, event.pointerId)
  }

  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return
    event.preventDefault()
    const { startWidth, maxWidth } = measure()
    const step = event.shiftKey ? 32 : 8
    onResize(
      clamp(startWidth + (event.key === "ArrowRight" ? step : -step), maxWidth)
    )
  }

  // 分隔条不进 Tab 序：它只有 6px 宽、没有可见的控件外观，Tab 停在这里
  // 用户看不到任何「切了控件」的反馈，只会觉得 Tab 没响应、还得多按一次。
  // 鼠标按下仍会聚焦（见 onPointerDown），聚焦后 ←/→ 照样能调宽。
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={min}
      aria-valuenow={value}
      tabIndex={-1}
      title="拖动调整宽度，双击恢复默认"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      onLostPointerCapture={onPointerEnd}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      className={cn(
        "pane-resizer",
        dragging && "pane-resizer--dragging",
        className
      )}
    />
  )
}
