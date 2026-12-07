import { invoke } from "@tauri-apps/api/core"

export type WindowChromeMode = "custom" | "native" | "browser"

function isTauriRuntime() {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window
}

/**
 * 模块级激活缓存：用例页与数据目录页常驻挂载、各自渲染标题栏，
 * 必须在整个文档里只调用一次 `activate_window_chrome`，否则插件会被重复激活。
 * 失败时清空缓存，允许后续重试。
 */
let activation: Promise<WindowChromeMode> | null = null

function activate(): Promise<WindowChromeMode> {
  activation ??= invoke<WindowChromeMode>("activate_window_chrome").catch(
    (error: unknown) => {
      activation = null
      throw error
    }
  )
  return activation
}

/**
 * 激活应用内窗口装饰（tauri-plugin-decoration）。
 *
 * 成功返回 `custom`（原生窗口控件由插件绘制），失败时 Rust 侧会恢复原生标题栏并返回
 * `native`；纯浏览器预览不会触发窗口操作，直接返回 `browser`。
 */
export function initializeWindowChrome(): Promise<WindowChromeMode> {
  if (!isTauriRuntime()) return Promise.resolve("browser")
  return activate()
}

/**
 * 丢弃上一次结果并重新激活。
 *
 * `activate_decoration()` 是带 5 秒截止的异步事务，首帧抖动（开发态首屏、
 * 插件样式表还没落地）会让它偶发超时并回退原生。这种失败重启应用即可恢复，
 * 所以回退后允许再试一次，而不是把「原生 + 自绘」两条标题栏固化在整个进程生命周期里。
 */
export function retryWindowChrome(): Promise<WindowChromeMode> {
  if (!isTauriRuntime()) return Promise.resolve("browser")
  activation = null
  return activate()
}
