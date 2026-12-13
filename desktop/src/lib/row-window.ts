/**
 * 列表 / 树的虚拟滚动共用逻辑（纯函数）。
 *
 * 两棵结构树（数据文件树、用例模块树）都按「压平成行 → 只挂视口内的行」渲染，
 * 方向键按行号移动，不依赖目标行是否已经在 DOM 里。
 */

/** 上下 / Home / End 的目标行号（夹取到合法范围；空列表返回 -1）。 */
export function nextRowIndex(
  key: "ArrowDown" | "ArrowUp" | "Home" | "End",
  current: number,
  total: number
): number {
  if (total <= 0) return -1
  if (key === "Home") return 0
  if (key === "End") return total - 1
  if (current < 0) return key === "ArrowDown" ? 0 : total - 1
  const next = current + (key === "ArrowDown" ? 1 : -1)
  return Math.max(0, Math.min(total - 1, next))
}

/**
 * 视口内的行窗口。`pendingIndex` 是键盘刚移到的行：即使它不在当前窗口，
 * 也先把它纳入窗口，等渲染完再聚焦。
 */
export function rowWindow(input: {
  total: number
  scrollTop: number
  viewportHeight: number
  rowHeight: number
  overscan: number
  pendingIndex?: number
}): { start: number; end: number } {
  const { total, scrollTop, viewportHeight, rowHeight, overscan } = input
  if (total <= 0) return { start: 0, end: 0 }
  const viewportRows = Math.max(1, Math.ceil(viewportHeight / rowHeight))
  let start = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan)
  // 折叠 / 筛选会让列表变短，滚动位置可能还停在旧的偏移上。
  start = Math.min(start, total - 1)
  let end = Math.min(total, start + viewportRows + overscan * 2)
  const pending = input.pendingIndex ?? -1
  if (pending >= 0 && (pending < start || pending >= end)) {
    start = Math.max(0, pending - 1)
    end = Math.min(total, pending + 2)
  }
  return { start, end }
}
