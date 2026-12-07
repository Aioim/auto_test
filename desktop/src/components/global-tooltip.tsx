"use client"

import * as React from "react"

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"

/**
 * 全局 tooltip 层。
 *
 * 目标是把「哪里需要 tooltip、用哪个组件」从各个页面收口到一处：
 *
 * 1. **内容未显示完整**：被 `truncate` / `line-clamp` 截断的元素，悬停显示完整文本；
 * 2. **非文字的操作按钮**：只有图标、没有可见文字的操作按钮，悬停显示 `aria-label`；
 * 3. **作者显式写了 `title`**：沿用 `title` 的文案，但改用 shadcn 的 Tooltip 渲染，
 *    并在悬停期间摘掉 `title`，避免再出现浏览器原生提示。
 *
 * 所有提示都走 `@/components/ui/tooltip`（Radix + shadcn 样式），不再使用原生
 * `title` 气泡，也没有第二套自绘 tooltip。规则挂在 document 上，页面里新加的
 * 表格、树、按钮自动生效，不需要逐个包 `<Tooltip>`。
 *
 * 触发方式：鼠标悬停（延迟 `HOVER_DELAY`）与键盘 focus；点击、滚动、窗口缩放、
 * 焦点移出即收起。内容仍是纯文本，富文本提示请继续显式使用 `<Tooltip>`。
 */

const TOOLTIP_ID = "app-global-tooltip"
const HOVER_DELAY = 320
const CLOSE_DELAY = 80
/** 点击后短时间内不因 focus 再弹一次。 */
const CLICK_SUPPRESS_MS = 350

type Tip = {
  x: number
  y: number
  height: number
  text: string
}

type Candidate = {
  el: HTMLElement
  text: string
  title: string | null
}

type OpenState = {
  el: HTMLElement
  title: string | null
  describedBy: string | null
}

const ACTION_SELECTOR =
  "button, a[href], [role='button'], [role='link'], [role='menuitem']"

function isEditable(el: Element): boolean {
  return Boolean(
    el.closest("input, textarea, select, [contenteditable='true']")
  )
}

/** 跳过 `sr-only`、`aria-hidden` 与不可见节点，只取用户能看到的文字。 */
function visibleText(el: Element): string {
  let out = ""
  const visit = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      out += node.nodeValue ?? ""
      return
    }
    if (!(node instanceof Element)) return
    if (node.getAttribute("aria-hidden") === "true") return
    if (node.classList.contains("sr-only")) return
    const style = window.getComputedStyle(node)
    if (style.display === "none" || style.visibility === "hidden") return
    node.childNodes.forEach(visit)
  }
  visit(el)
  return out.replace(/\s+/g, " ").trim()
}

function isClipped(el: HTMLElement): boolean {
  const style = window.getComputedStyle(el)
  const clamp = style.getPropertyValue("-webkit-line-clamp")
  if (clamp && clamp !== "none" && el.scrollHeight > el.clientHeight + 1) {
    return true
  }
  const clipsX = style.overflowX === "hidden" || style.overflowX === "clip"
  return (
    clipsX &&
    style.textOverflow === "ellipsis" &&
    el.scrollWidth > el.clientWidth + 1
  )
}

function findCandidate(node: Element | null): Candidate | null {
  let el: HTMLElement | null =
    node instanceof HTMLElement ? node : (node?.parentElement ?? null)
  let depth = 0

  // 只向上找几层：避免把一个被裁切的大容器（整页、整表）当成 tooltip 目标。
  while (el && depth < 6) {
    // 已经显式包了 shadcn Tooltip 的元素不重复处理。
    if (el.closest("[data-slot='tooltip-trigger']")) return null
    if (isEditable(el)) return null

    const title = el.getAttribute("title")?.trim() || null

    // 图标按钮优先用 aria-label：它通常比 title 更具体（例如带上用例名）。
    if (el.matches(ACTION_SELECTOR) && el.getAttribute("aria-disabled") !== "true") {
      const label = el.getAttribute("aria-label")?.trim()
      const isChoice =
        el.matches("[role='checkbox'], [role='radio'], [role='switch']")
      if (label && !isChoice && !visibleText(el)) {
        return { el, text: label, title }
      }
    }

    if (title) return { el, text: title, title }

    if (isClipped(el)) {
      const text = visibleText(el)
      if (text) return { el, text, title: null }
    }

    el = el.parentElement
    depth += 1
  }

  return null
}

/**
 * 把目标元素折算成 Radix 的定位锚点。
 *
 * 锚点用 1px 宽、与元素同高的竖线：`side="top"` 时气泡落在元素上方，
 * 顶部空间不足被 Radix 翻到下方时，落点是元素下方而不是元素内部。
 * 如果只把锚点放在元素顶部（高度 1px），翻转到下方后气泡会盖住元素
 * 和鼠标指针，指针事件在气泡与元素之间反复进出，提示会一闪一闪。
 */
function anchorOf(
  el: HTMLElement
): { x: number; y: number; height: number } | null {
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return null
  return {
    x: rect.left + rect.width / 2,
    y: rect.top,
    height: Math.max(1, rect.height),
  }
}

function isVisible(el: HTMLElement): boolean {
  if (!el.isConnected) return false
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return false
  const style = window.getComputedStyle(el)
  return style.visibility !== "hidden" && style.display !== "none"
}

export function GlobalTooltip() {
  const [tip, setTip] = React.useState<Tip | null>(null)
  // `open` 与 `tip` 分开：关闭时保留最后一条 `tip`（位置与文案），
  // 让 Radix 的退场动画在原位淡出。若同时把 `tip` 置空，退场中的气泡
  // 会先丢掉文案、再跟着被拉回 (0,0) 的锚点，缩成左上角一个小方块。
  const [open, setOpen] = React.useState(false)
  const openTimer = React.useRef<number | null>(null)
  const closeTimer = React.useRef<number | null>(null)
  const hovered = React.useRef<HTMLElement | null>(null)
  const focused = React.useRef<HTMLElement | null>(null)
  const opened = React.useRef<OpenState | null>(null)
  const pointerDownAt = React.useRef(0)

  const clearTimers = React.useCallback(() => {
    if (openTimer.current !== null) {
      window.clearTimeout(openTimer.current)
      openTimer.current = null
    }
    if (closeTimer.current !== null) {
      window.clearTimeout(closeTimer.current)
      closeTimer.current = null
    }
  }, [])

  const close = React.useCallback(() => {
    clearTimers()
    const state = opened.current
    if (state) {
      // 还原文案与 aria-describedby，保证下一次悬停/读屏仍能拿到原生信息。
      if (state.title !== null) state.el.setAttribute("title", state.title)
      if (state.describedBy === null) {
        state.el.removeAttribute("aria-describedby")
      } else {
        state.el.setAttribute("aria-describedby", state.describedBy)
      }
    }
    opened.current = null
    // 只收起，不清空 `tip`：退场动画需要继续使用最后的位置和文本。
    setOpen(false)
  }, [clearTimers])

  const show = React.useCallback(
    (candidate: Candidate) => {
      if (!isVisible(candidate.el)) return
      const anchor = anchorOf(candidate.el)
      if (!anchor) return

      // 复用同一个目标时只更新内容，避免重复闪烁。
      if (opened.current && opened.current.el === candidate.el) {
        setTip((prev) =>
          prev && prev.text === candidate.text
            ? prev
            : { ...anchor, text: candidate.text }
        )
        setOpen(true)
        return
      }

      close()

      const describedBy = candidate.el.getAttribute("aria-describedby")
      // 悬停期间摘掉 title：原生气泡不能让它在 shadcn tooltip 之外再出现。
      if (candidate.title !== null) candidate.el.removeAttribute("title")
      candidate.el.setAttribute(
        "aria-describedby",
        [describedBy, TOOLTIP_ID].filter(Boolean).join(" ")
      )

      opened.current = {
        el: candidate.el,
        title: candidate.title,
        describedBy,
      }
      setTip({ ...anchor, text: candidate.text })
      setOpen(true)
    },
    [close]
  )

  const scheduleOpen = React.useCallback(
    (candidate: Candidate) => {
      clearTimers()
      openTimer.current = window.setTimeout(() => {
        openTimer.current = null
        // 指针已移走就不再弹。
        if (hovered.current !== candidate.el && focused.current !== candidate.el) {
          return
        }
        show(candidate)
      }, HOVER_DELAY)
    },
    [clearTimers, show]
  )

  const scheduleClose = React.useCallback(() => {
    clearTimers()
    closeTimer.current = window.setTimeout(() => {
      closeTimer.current = null
      // 只保留「当前这条 tooltip 自己的目标仍被悬停/聚焦」的情况；
      // 焦点停在别的按钮上时，不能在离开悬停目标后把它继续钉住。
      const state = opened.current
      if (
        state &&
        (hovered.current === state.el || focused.current === state.el)
      ) {
        return
      }
      close()
    }, CLOSE_DELAY)
  }, [clearTimers, close])

  React.useEffect(() => {
    const onPointerOver = (event: PointerEvent) => {
      if (event.pointerType === "touch") return
      const candidate = findCandidate(event.target as Element | null)
      if (!candidate) {
        hovered.current = null
        scheduleClose()
        return
      }
      if (hovered.current === candidate.el && opened.current?.el === candidate.el) {
        return
      }
      hovered.current = candidate.el
      scheduleOpen(candidate)
    }

    const onPointerOut = (event: PointerEvent) => {
      if (event.pointerType === "touch") return
      const related = event.relatedTarget as Node | null
      if (hovered.current && related && hovered.current.contains(related)) return
      hovered.current = null
      scheduleClose()
    }

    const onPointerDown = () => {
      pointerDownAt.current = Date.now()
      close()
    }

    const onFocusIn = (event: FocusEvent) => {
      const candidate = findCandidate(event.target as Element | null)
      if (!candidate) return
      // 鼠标点击也会触发 focus：这种情况下不重复弹提示。
      if (Date.now() - pointerDownAt.current < CLICK_SUPPRESS_MS) return
      focused.current = candidate.el
      clearTimers()
      show(candidate)
    }

    const onFocusOut = (event: FocusEvent) => {
      const related = event.relatedTarget as Node | null
      if (focused.current && related && focused.current.contains(related)) return
      focused.current = null
      scheduleClose()
    }

    const onLeaveWindow = () => {
      hovered.current = null
      focused.current = null
      close()
    }

    const onScrollOrResize = () => close()

    document.addEventListener("pointerover", onPointerOver, true)
    document.addEventListener("pointerout", onPointerOut, true)
    document.addEventListener("pointerdown", onPointerDown, true)
    document.addEventListener("focusin", onFocusIn, true)
    document.addEventListener("focusout", onFocusOut, true)
    document.addEventListener("scroll", onScrollOrResize, true)
    window.addEventListener("resize", onScrollOrResize)
    window.addEventListener("blur", onLeaveWindow)

    return () => {
      document.removeEventListener("pointerover", onPointerOver, true)
      document.removeEventListener("pointerout", onPointerOut, true)
      document.removeEventListener("pointerdown", onPointerDown, true)
      document.removeEventListener("focusin", onFocusIn, true)
      document.removeEventListener("focusout", onFocusOut, true)
      document.removeEventListener("scroll", onScrollOrResize, true)
      window.removeEventListener("resize", onScrollOrResize)
      window.removeEventListener("blur", onLeaveWindow)
      clearTimers()
    }
  }, [clearTimers, close, scheduleClose, scheduleOpen, show])

  return (
    <Tooltip
      open={open}
      onOpenChange={(next) => {
        if (!next) close()
      }}
    >
      <TooltipTrigger asChild>
        <span
          aria-hidden="true"
          style={{
            position: "fixed",
            left: tip?.x ?? 0,
            top: tip?.y ?? 0,
            width: 1,
            height: tip?.height ?? 1,
            pointerEvents: "none",
          }}
        />
      </TooltipTrigger>
      <TooltipContent
        id={TOOLTIP_ID}
        side="top"
        align="center"
        sideOffset={8}
        collisionPadding={8}
        className="pointer-events-none max-w-[min(22rem,calc(100vw-2rem))] text-left"
      >
        <span className="block min-w-0 text-left break-all whitespace-pre-line">
          {tip?.text}
        </span>
      </TooltipContent>
    </Tooltip>
  )
}

