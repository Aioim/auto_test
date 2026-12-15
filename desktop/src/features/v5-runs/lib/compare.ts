import type { CaseState } from "../../structure/client"

export type CompareKind = "appeared" | "disappeared" | "changed" | "same"

export type CompareRow = {
  nodeid: string
  base?: CaseState
  current?: CaseState
  kind: CompareKind
}

export type ComparableRun = {
  cases: Array<{ nodeid: string; state: CaseState }>
}

export function compareRunCases(
  base: ComparableRun,
  current: ComparableRun
): CompareRow[] {
  const baseStates = new Map(base.cases.map((item) => [item.nodeid, item.state]))
  const currentStates = new Map(
    current.cases.map((item) => [item.nodeid, item.state])
  )
  const nodeids = Array.from(
    new Set([...baseStates.keys(), ...currentStates.keys()])
  ).sort()
  return nodeids.map((nodeid) => {
    const baseState = baseStates.get(nodeid)
    const currentState = currentStates.get(nodeid)
    const kind: CompareKind =
      baseState === undefined
        ? "appeared"
        : currentState === undefined
          ? "disappeared"
          : baseState === currentState
            ? "same"
            : "changed"
    return {
      nodeid,
      base: baseState,
      current: currentState,
      kind,
    }
  })
}

export function deltaText(value: number): string {
  return value > 0 ? `+${value}` : String(value)
}
