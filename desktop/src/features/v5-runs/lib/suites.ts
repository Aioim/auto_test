export type SuiteCase = {
  nodeid: string
}

export type RunCaseSuite<T extends SuiteCase = SuiteCase> = {
  file: string
  cases: T[]
}

export function fileOfNodeId(nodeid: string): string {
  const separator = nodeid.indexOf("::")
  return separator > 0 ? nodeid.slice(0, separator) : nodeid
}

export function groupRunCasesByFile<T extends SuiteCase>(
  cases: T[]
): Array<RunCaseSuite<T>> {
  const groups = new Map<string, T[]>()
  for (const item of cases) {
    const file = fileOfNodeId(item.nodeid)
    const existing = groups.get(file)
    if (existing) existing.push(item)
    else groups.set(file, [item])
  }
  return Array.from(groups.entries()).map(([file, grouped]) => ({
    file,
    cases: grouped,
  }))
}
