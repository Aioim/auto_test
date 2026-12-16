/**
 * 原生目录选择器（Tauri dialog 插件）。
 *
 * 只在 Tauri 窗口里可用：浏览器预览（`vite dev`）没有 IPC，直接返回 `null`，
 * 调用方据此隐藏「浏览…」而不是给一个点了没反应的按钮。
 */

import { isTauri } from "@tauri-apps/api/core"
import { open } from "@tauri-apps/plugin-dialog"

import { normalizeNativePath } from "./project-view"

export interface PickDirectoryOptions {
  title?: string
  /** 起始目录；目录不存在时系统会退到最近的上级。 */
  defaultPath?: string
}

export async function pickDirectory(
  options: PickDirectoryOptions = {}
): Promise<string | null> {
  if (!isTauri()) return null
  const selected = await open({
    directory: true,
    multiple: false,
    title: options.title,
    defaultPath: options.defaultPath,
  })
  const path =
    typeof selected === "string" ? selected : Array.isArray(selected) ? selected[0] : null
  return path ? normalizeNativePath(path) : null
}
