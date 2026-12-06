/**
 * 复制文本：优先 Clipboard API，失败时回退到隐藏 textarea + execCommand。
 * 返回值只表示是否尝试成功，调用方仍应给出 toast 反馈。
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 某些 WebView / 非安全上下文会拒绝 Clipboard API，继续走兜底。
  }

  // 兜底会短暂抢走焦点：复制后必须把焦点还给原元素，避免键盘用户丢失位置。
  const previous = document.activeElement as HTMLElement | null
  const textarea = document.createElement("textarea")
  textarea.value = text
  textarea.setAttribute("readonly", "")
  textarea.setAttribute("aria-hidden", "true")
  textarea.tabIndex = -1
  textarea.style.position = "fixed"
  textarea.style.left = "-9999px"
  textarea.style.top = "0"
  textarea.style.opacity = "0"
  textarea.style.pointerEvents = "none"

  try {
    document.body.appendChild(textarea)
    textarea.select()
    return document.execCommand("copy")
  } catch {
    return false
  } finally {
    textarea.remove()
    previous?.focus({ preventScroll: true })
  }
}
