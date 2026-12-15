/**
 * Native picker helpers (Tauri dialog plugin).
 *
 * Only available inside a Tauri window; browser preview returns null so callers
 * can hide "Browse…" instead of presenting a dead button.
 */

import { isTauri } from "@tauri-apps/api/core"
import { open } from "@tauri-apps/plugin-dialog"

export interface PickDirectoryOptions {
  title?: string
  /** Starting directory; the system falls back to its nearest parent. */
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
  if (typeof selected === "string") return selected
  if (Array.isArray(selected)) return selected[0] ?? null
  return null
}

/** Pick one existing file. Used for explicit runtime executable selection. */
export async function pickFile(
  options: PickDirectoryOptions = {}
): Promise<string | null> {
  if (!isTauri()) return null
  const selected = await open({
    directory: false,
    multiple: false,
    title: options.title,
    defaultPath: options.defaultPath,
  })
  if (typeof selected === "string") return selected
  if (Array.isArray(selected)) return selected[0] ?? null
  return null
}
