/**
 * 原生滚动条的「指针进入才浮现」。
 *
 * 列表里的滑块由 components/overlay-scroll.tsx 画，天然能做到默认透明、hover 才
 * 出现；其余面板走的是原生滚动条，没法跟 CSS `:hover` 联动 —— Chromium 不会因为
 * 元素 hover 状态变化去重绘 `::-webkit-scrollbar` 伪元素（实测
 * `.x:hover::-webkit-scrollbar-thumb` 在 WebView2 里没有任何效果，改 class / 属性
 * 才会重绘）。
 *
 * 所以这里做一次全局指针跟踪：把「指针所在的所有可滚动祖先」标上
 * `data-scroll-hot`，样式在 src/index.css 里只认这个属性。
 *
 * 只监听 pointerover：指针每换一个元素就重算一次，换到滚动条上时命中对象仍是
 * 滚动容器本身；离开窗口 / 失焦时再统一清掉。不用 pointerout 收尾 —— 它在新旧
 * 元素间成对触发，relatedTarget 为空的情况（指针离开窗口、移进原生滚动条）反而
 * 容易把刚点亮的标记清掉，滑块会闪一下。
 */

const HOT_ATTR = "data-scroll-hot"
const SCROLLABLE = /^(auto|scroll|overlay)$/

let marked: HTMLElement[] = []
/** 上一次命中的目标；指针在同一个元素内部移动时不重算。 */
let lastTarget: EventTarget | null = null
/** 同一帧内的多次 pointerover 只算最后一次，避免逐行移动时反复触发样式计算。 */
let pendingTarget: EventTarget | null = null
let frame = 0

function isScrollable(el: Element): el is HTMLElement {
  if (!(el instanceof HTMLElement)) return false
  const style = getComputedStyle(el)
  if (!SCROLLABLE.test(style.overflowY)) return false
  // 滑块被刻意隐藏的滚动区（列表、左侧导航）不用点亮。
  if (style.scrollbarWidth === "none") return false
  return el.scrollHeight > el.clientHeight + 1
}

/** 指针所在元素往上，所有真正能纵向滚动的祖先。 */
function collect(target: EventTarget | null): HTMLElement[] {
  const found: HTMLElement[] = []
  let node: Element | null = target instanceof Element ? target : null
  while (node && node !== document.documentElement) {
    if (isScrollable(node)) found.push(node)
    node = node.parentElement
  }
  return found
}

function apply(target: EventTarget | null) {
  const next = collect(target)
  for (const el of marked) {
    if (!next.includes(el)) el.removeAttribute(HOT_ATTR)
  }
  for (const el of next) {
    if (!el.hasAttribute(HOT_ATTR)) el.setAttribute(HOT_ATTR, "")
  }
  marked = next
}

/** 合并到下一帧执行；同一元素内的连续 pointerover 直接跳过。 */
function schedule(target: EventTarget | null): void {
  if (target === lastTarget) return
  pendingTarget = target
  if (frame) return
  frame = window.requestAnimationFrame(() => {
    frame = 0
    lastTarget = pendingTarget
    apply(pendingTarget)
  })
}

/** 指针离开文档 / 窗口失焦：立即清空，不等下一帧（此时可能没有帧可等）。 */
function clear(): void {
  if (frame) {
    window.cancelAnimationFrame(frame)
    frame = 0
  }
  pendingTarget = null
  lastTarget = null
  apply(null)
}

export function installScrollHover(): void {
  if (typeof window === "undefined") return

  document.addEventListener("pointerover", (event) => schedule(event.target), true)
  // 只有指针离开整个文档时才清空：pointerleave 会在离开任意子元素时也触发，
  // 挂在 document 的捕获阶段会把刚点亮、还没换元素的标记一起清掉。
  document.documentElement.addEventListener("pointerleave", clear)
  window.addEventListener("blur", clear)
}
