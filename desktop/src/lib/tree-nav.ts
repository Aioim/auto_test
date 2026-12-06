/**
 * 树组件的最小键盘导航工具。
 *
 * 两棵结构树（用例模块、数据域）行数不多，不需要虚拟滚动；
 * 这里只做 WAI-ARIA tree 的常见行为：上下/Home/End 移动焦点，左右展开折叠由调用方处理。
 */
export function treeItems(root: HTMLElement | null): HTMLElement[] {
  if (!root) return []
  return Array.from(
    root.querySelectorAll<HTMLElement>('[role="treeitem"]')
  ).filter((item) => item.getClientRects().length > 0)
}

export function treeItemOf(target: EventTarget | null): HTMLElement | null {
  return (
    (target as HTMLElement | null)?.closest<HTMLElement>('[role="treeitem"]') ??
    null
  )
}

/** 把焦点移动到目标行，返回新的活动行（供调用方同步 roving tabindex）。 */
export function moveTreeFocus(
  root: HTMLElement | null,
  current: HTMLElement | null,
  key: "ArrowDown" | "ArrowUp" | "Home" | "End"
): HTMLElement | null {
  const items = treeItems(root)
  if (!items.length) return null

  const index = current ? items.indexOf(current) : -1
  let next: number
  if (key === "Home") next = 0
  else if (key === "End") next = items.length - 1
  else if (key === "ArrowDown") next = index < 0 ? 0 : index + 1
  else next = index < 0 ? items.length - 1 : index - 1

  const target = items[Math.min(items.length - 1, Math.max(0, next))]
  if (!target) return null
  target.focus()
  return target
}
