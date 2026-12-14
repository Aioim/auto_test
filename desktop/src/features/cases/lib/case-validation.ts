import type { EditDiagnostic } from "../../editing/client"

export interface CaseDiagnosticRow {
  key: string
  text: string
}

/**
 * Format at most `limit` saved-file diagnostics for the code-panel banner.
 * The full list still contributes to the hidden count.
 */
export function validationSummary(
  diagnostics: readonly EditDiagnostic[],
  limit = 3
): { shown: CaseDiagnosticRow[]; hidden: number } {
  const shown = diagnostics.slice(0, limit).map((diagnostic, index) => {
    const line = diagnostic.line ?? 0
    const column = diagnostic.column ?? 0
    const location = line
      ? `第 ${line} 行${column ? `第 ${column} 列` : ""}：`
      : ""
    return {
      key: `${line}:${column}:${index}`,
      text: `${location}${diagnostic.message}`,
    }
  })
  return { shown, hidden: Math.max(0, diagnostics.length - limit) }
}
