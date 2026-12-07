/**
 * 列表内容区的悬浮滚动条（overlay scrollbar）。
 *
 * 早先的做法是原生滚动条 + `scrollbar-gutter: stable`：轨道固定占一条宽度，
 * 行的分隔线画到内容盒右边缘就停住，看着像被裁掉一截；表头还得实测这条宽度
 * 去补右内边距对齐列宽（见已移除的 lib/scroll-gutter.ts）。
 *
 * 这里改成「原生滚动条隐藏 + 自己画一条浮在内容之上」：
 * - 内容宽度等于面板宽度，td 的 border-bottom 一路铺到右边缘，不会再断；
 * - 表头与内容同宽，两张 table 共用 colgroup 就天然对齐，不用再量滚动条；
 * - 滑块平时透明，指针进入列表或滚动 / 拖拽时才淡入，不占位、不压表头。
 *
 * 滚轮、键盘、触控板仍走原生滚动，滑块只是可见性提示与拖拽入口。
 */

import * as React from "react"
import { cn } from "cn"

/** 滑块再短也要够抓：内容极长时按比例算出来的高度会小到点不中。 */
const THUMB_MIN_HEIGHT = 28
/** 滚动停止后滑块再停留一会儿，避免一边滚一边闪。 */
const IDLE_HIDE_MS = 900

type Metrics = {
  scrollable: boolean
  thumb: number
  offset: number
}

const EMPTY_METRICS: Metrics = { scrollable: false, thumb: 0, offset: 0 }

export type OverlayScrollProps = {
  /** 外壳类名：负责 flex / 最小高度，组件内部自己铺满它。 */
  className?: string
  /**
   * 真正可滚动那一层的类名。页面里「选中行滚入视野」靠
   * `document.querySelector('.cat-data-scroll')` 之类的钩子取滚动容器，
   * 这些类名必须落在可滚动元素上，不能挂到外壳。
   */
  scrollClassName?: string
  children: React.ReactNode
}

export function OverlayScroll({
  className,
  scrollClassName,
  children,
}: OverlayScrollProps) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const [metrics, setMetrics] = React.useState<Metrics>(EMPTY_METRICS)
  const [hovered, setHovered] = React.useState(false)
  // 滚动中 / 刚滚完：与 hover 一起决定滑块可见性。
  const [scrolling, setScrolling] = React.useState(false)
  const [dragging, setDragging] = React.useState(false)
  const idleTimer = React.useRef<number | null>(null)
  const dragOrigin = React.useRef<{ y: number; scrollTop: number } | null>(null)

  const measure = React.useCallback(() => {
    const node = scrollRef.current
    if (!node) return

    const { scrollTop, scrollHeight, clientHeight } = node
    const max = scrollHeight - clientHeight

    if (max <= 0) {
      setMetrics((prev) => (prev === EMPTY_METRICS ? prev : EMPTY_METRICS))
      return
    }

    const thumb = Math.max(
      THUMB_MIN_HEIGHT,
      Math.round((clientHeight * clientHeight) / scrollHeight)
    )
    const room = clientHeight - thumb
    const offset = Math.round((room * scrollTop) / max)

    setMetrics((prev) =>
      prev.scrollable && prev.thumb === thumb && prev.offset === offset
        ? prev
        : { scrollable: true, thumb, offset }
    )
  }, [])

  // 首帧就量一次，避免滑块在第二次渲染前闪一下；之后跟容器与内容尺寸重新量。
  React.useLayoutEffect(() => {
    const node = scrollRef.current
    if (!node) return

    measure()
    if (typeof ResizeObserver === "undefined") return

    const observer = new ResizeObserver(measure)
    observer.observe(node)
    const content = node.firstElementChild
    if (content) observer.observe(content)
    return () => observer.disconnect()
  }, [measure])

  React.useEffect(
    () => () => {
      if (idleTimer.current !== null) window.clearTimeout(idleTimer.current)
    },
    []
  )

  const keepVisible = React.useCallback(() => {
    setScrolling(true)
    if (idleTimer.current !== null) window.clearTimeout(idleTimer.current)
    idleTimer.current = window.setTimeout(() => {
      idleTimer.current = null
      setScrolling(false)
    }, IDLE_HIDE_MS)
  }, [])

  const onScroll = () => {
    measure()
    if (dragOrigin.current) return
    keepVisible()
  }

  const onThumbPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const node = scrollRef.current
    if (!node) return

    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragOrigin.current = { y: event.clientY, scrollTop: node.scrollTop }
    setDragging(true)
    if (idleTimer.current !== null) {
      window.clearTimeout(idleTimer.current)
      idleTimer.current = null
    }
  }

  const onThumbPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const node = scrollRef.current
    const origin = dragOrigin.current
    if (!node || !origin) return

    const max = node.scrollHeight - node.clientHeight
    const thumb = Math.max(
      THUMB_MIN_HEIGHT,
      Math.round((node.clientHeight * node.clientHeight) / node.scrollHeight)
    )
    const room = node.clientHeight - thumb
    if (max <= 0 || room <= 0) return

    // 滑块位移按「可滚距离 / 可拖距离」等比换算，拖到底正好滚到底。
    node.scrollTop = origin.scrollTop + ((event.clientY - origin.y) * max) / room
  }

  const onThumbPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!dragOrigin.current) return
    dragOrigin.current = null
    setDragging(false)
    event.currentTarget.releasePointerCapture(event.pointerId)
    if (hovered) keepVisible()
  }

  const visible = metrics.scrollable && (hovered || scrolling || dragging)

  return (
    <div
      className={cn("overlay-scroll", className)}
      onPointerEnter={() => setHovered(true)}
      onPointerLeave={() => {
        setHovered(false)
        if (!dragOrigin.current) setScrolling(false)
      }}
    >
      <div
        ref={scrollRef}
        className={cn("overlay-scroll-body", scrollClassName)}
        onScroll={onScroll}
      >
        {children}
      </div>

      <div className="overlay-scroll-bar" data-visible={visible} aria-hidden="true">
        <div
          className="overlay-scroll-thumb"
          data-dragging={dragging}
          style={{ height: metrics.thumb, transform: `translateY(${metrics.offset}px)` }}
          onPointerDown={onThumbPointerDown}
          onPointerMove={onThumbPointerMove}
          onPointerUp={onThumbPointerUp}
          onPointerCancel={onThumbPointerUp}
        />
      </div>
    </div>
  )
}
