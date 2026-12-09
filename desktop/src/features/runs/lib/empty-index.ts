import type { RunIndex } from "../types"

/** 运行记录尚未加载时的空索引；页面用真实空态而不是 `undefined`。 */
export const EMPTY_RUN_INDEX: RunIndex = {
  generatedAt: "",
  source: {
    kind: "allure",
    dir: "output/allure-results",
    resultFiles: 0,
    containerFiles: 0,
    results: 0,
    runs: 0,
    gapSeconds: 600,
    maxRuns: 20,
  },
  repo: { branch: null, commit: null, generatedAt: null },
  runs: [],
  notes: [],
}
