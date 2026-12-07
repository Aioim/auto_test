/**
 * 快照通道：唯一的 IPC 出口。
 *
 * 纯浏览器预览（`npm run dev` 不开 Tauri 壳）没有命令可调，这里明确抛
 * `E_NO_PROVIDER`，而不是返回内置快照假装刷新成功——「刷新了但什么都没变」
 * 比直接说「这个环境刷不了」更难排查。
 */

import { invoke, isTauri } from "@tauri-apps/api/core"

import type { ReloadFailure, Snapshot } from "./types"

export class SnapshotError extends Error {
  readonly failure: ReloadFailure

  constructor(failure: ReloadFailure) {
    super(failure.message)
    this.name = "SnapshotError"
    this.failure = failure
  }
}

/** 当前环境是否具备运行时快照通道。 */
export function hasSnapshotChannel(): boolean {
  return isTauri()
}

/**
 * 重新加载整包快照。
 *
 * `since` 传上一份快照的 version：命令层命中缓存会直接返回
 * `unchanged: true`，不启扫描进程，也不重传整包。
 */
export async function requestSnapshot(since?: string | null): Promise<Snapshot> {
  if (!isTauri()) {
    throw new SnapshotError({
      code: "E_NO_PROVIDER",
      stage: "resolve",
      message: "当前为内置快照，无法重新加载",
      detail: "需重新生成索引后重启应用",
    })
  }
  try {
    return await invoke<Snapshot>("reload_snapshot", {
      since: since ?? null,
      scope: "all",
    })
  } catch (raw) {
    throw new SnapshotError(normalizeFailure(raw))
  }
}

/** invoke 的 reject 值是命令返回的 `ReloadError`；不是对象时兜底成 E_IO。 */
function normalizeFailure(raw: unknown): ReloadFailure {
  if (raw && typeof raw === "object" && "code" in raw && "message" in raw) {
    return raw as ReloadFailure
  }
  return {
    code: "E_IO",
    stage: "invoke",
    message: typeof raw === "string" ? raw : "刷新失败",
    detail: null,
  }
}
