/**
 * YAML 原文的运行时来源。
 *
 * `data/file-sources.ts` 是构建期快照；刷新成功后由快照 store 换成运行时扫描到的
 * 原文。YAML 面板只认这个入口，避免「索引换了、源码还是旧的」。
 */

import { DATA_FILE_SOURCES } from "../data/file-sources"

let active: Record<string, string> = DATA_FILE_SOURCES

export function setActiveFileSources(files: Record<string, string>): void {
  active = files
}

/** 丢弃运行时原文，回到打包进 bundle 的编译期快照。 */
export function resetActiveFileSources(): void {
  active = DATA_FILE_SOURCES
}

export function activeFileSources(): Record<string, string> {
  return active
}
