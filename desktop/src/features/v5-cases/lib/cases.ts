/**
 * Pure view-model helpers for the V5 case browser.
 *
 * Kept separate from the page so they can be tested without a DOM/React runtime.
 */

import type { CaseState, RunRecord } from "@/features/structure/client"

export interface UiCase {
  key: string
  title: string
  file: string
  line: number
  endLine: number
  tags: string[]
  params: string[]
  fixtures: string[]
  decorators: string[]
  skip: string | null
  feature: string | null
  story: string | null
  severity: string | null
  doc: string | null
  signature: string
  defLine: string[]
  resultKeys: string[]
  runTarget: string
}

export type CaseSuite = "api" | "e2e" | "unit" | "other"
export type CaseAsset = "business" | "sample" | "framework"

export const SUITE_LABELS: Record<CaseSuite, string> = {
  api: "API",
  e2e: "E2E",
  unit: "单元",
  other: "其他",
}

export const ASSET_LABELS: Record<CaseAsset, string> = {
  business: "业务标签",
  sample: "示例",
  framework: "框架自测",
}

export function suiteOf(item: Pick<UiCase, "file" | "tags">): CaseSuite {
  const markers = new Set(item.tags)
  if (markers.has("e2e")) return "e2e"
  if (markers.has("api")) return "api"
  if (markers.has("unit")) return "unit"
  for (const segment of item.file.split("/")) {
    const lower = segment.toLowerCase()
    if (lower === "api" || lower === "e2e" || lower === "unit") {
      return lower
    }
  }
  return "other"
}

export function assetOf(
  item: Pick<UiCase, "file" | "tags" | "feature" | "story">
): CaseAsset {
  if (item.feature || item.story) return "business"
  return suiteOf(item) === "e2e" ? "sample" : "framework"
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : null
}

function text(value: unknown): string {
  return typeof value === "string" ? value : ""
}

function number(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0
}

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : []
}

function skipText(value: unknown): string | null {
  const record = asRecord(value)
  if (!record) return null
  const reason = text(record.reason)
  const source = text(record.source)
  if (!reason && !source) return null
  return source ? `${reason}（${source}）` : reason
}

export function parseCase(
  raw: Record<string, unknown>,
  fallbackFile: string
): UiCase | null {
  const key = text(raw.key)
  if (!key) return null
  const locator = asRecord(raw.locator)
  const traits = asRecord(raw.traits)
  const file = text(locator?.uri).replace(/^file:/, "") || fallbackFile
  return {
    key,
    title: text(raw.title) || key.split("::").pop() || key,
    file,
    line: number(locator?.line),
    endLine: number(locator?.endLine) || number(locator?.line),
    tags: strings(traits?.tags),
    params: strings(traits?.params),
    fixtures: strings(traits?.fixtures),
    decorators: strings(traits?.decorators),
    skip: skipText(traits?.skip),
    feature: text(traits?.feature) || null,
    story: text(traits?.story) || null,
    severity: text(traits?.severity) || null,
    doc: text(traits?.doc) || null,
    signature: text(traits?.signature),
    defLine: strings(traits?.defLine),
    resultKeys: strings(raw.resultKeys),
    runTarget: text(raw.runTarget) || key,
  }
}

export function caseStateOf(
  run: RunRecord | null,
  key: string
): CaseState | null {
  if (!run) return null
  return run.cases.find((item) => item.nodeid === key)?.state ?? null
}
