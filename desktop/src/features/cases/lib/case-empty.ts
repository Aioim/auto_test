/**
 * 用例页空态的文案与出口。
 *
 * 这一页的「空」有好几种原因，处理方式完全不同：
 * - 没有可用引擎：什么都没法分析，要去配置里绑引擎；
 * - 引擎清单不声明 `analysis.provides: cases`：这不是数据问题，是引擎能力问题，
 *   要么换引擎，要么改引擎包（应用不写引擎包）；
 * - 引擎提供了 cases，但项目没声明用例根、或根里没有用例文件：去补根 / 新建。
 *
 * 以前最后两种都落到「当前引擎不提供用例」，用户照着一句「预期行为」就走进死胡同。
 * 这里只产出文案和动作种类（纯函数、不碰 React、不写文件），由页面决定跳哪一页。
 */

/** 盖在用例列表上的整页门：还没到「看列表」这一步。 */
export type CaseGateMode =
  | "pending"
  | "failed"
  | "untrusted"
  | "no-engine"
  | "no-cases"

/** 动作只声明去向，页面各自绑定回调；缺回调时该按钮不渲染。 */
export type CaseGateActionKind = "retry" | "projects"

export interface CaseGateAction {
  kind: CaseGateActionKind
  label: string
}

export interface CaseGateNotice {
  title: string
  body: string
  /** 需要等宽展示的定位信息（引擎清单路径）。 */
  path?: string
  /** 第二段：下一步怎么做。 */
  note?: string
  actions: CaseGateAction[]
}

export interface CaseGateInput {
  mode: CaseGateMode
  engineId?: string | null
  engineRoot?: string | null
  /** `workspace.get(cases)` 的失败原因；只有 failed 用。 */
  errorMessage?: string | null
}

const PROJECTS: CaseGateAction = { kind: "projects", label: "去项目配置" }

/** 引擎包里的清单路径（POSIX 展示，不查磁盘）。 */
export function engineManifestPath(engineRoot?: string | null): string | null {
  const root = (engineRoot ?? "").trim().replace(/\\/g, "/").replace(/\/+$/, "")
  if (!root) return null
  return `${root}/autotest.engine.yaml`
}

export function caseGateNotice(input: CaseGateInput): CaseGateNotice {
  switch (input.mode) {
    case "pending":
      return {
        title: "正在收集用例索引…",
        body: "测试数据已可用；用例收集完成后这一页会自动更新。",
        actions: [],
      }
    case "failed":
      return {
        title: "用例索引加载失败",
        body:
          input.errorMessage?.trim() ||
          "测试数据列表仍可用；可以重新收集一次用例索引。",
        note: "若反复失败，检查「项目配置」里的用例根与 Python 解释器。",
        actions: [{ kind: "retry", label: "重试收集" }],
      }
    case "untrusted":
      return {
        title: "内置引擎未受信任",
        body: "内置引擎由应用随包信任；当前状态异常，不会启动分析，所以这里没有用例索引。",
        note: "重启应用（或重新打开项目）后重试；恢复信任前项目保持只读。",
        actions: [{ kind: "retry", label: "重新打开" }],
      }
    case "no-engine":
      return {
        title: "这个项目还没有运行引擎",
        body:
          "只支持 pytest：打开一个 pytest 项目会自动绑定内置引擎；非 pytest 目录按只读打开。",
        note:
          "确认目录里有 pytest 用例（pytest.ini / conftest.py / test_*.py），" +
          "再到「项目配置」核对用例根与解释器。",
        actions: [PROJECTS],
      }
    case "no-cases": {
      const id = input.engineId?.trim() || "当前引擎"
      return {
        title: "当前引擎没有返回用例",
        body: `「${id}」没有返回用例索引；内置 pytest 引擎通常意味着解释器无法导入 pytest，或用例根为空。`,
        note:
          "在「项目配置」核对 Python 解释器与用例根，然后重新打开项目；" +
          "解释器缺少 pytest 时，运行前体检也会给出提示。",
        actions: [PROJECTS],
      }
    }
  }
}

/** 列表本身为空时的替代文案；null 表示沿用表格默认的「没有匹配的用例」。 */
export interface CaseListEmptyNotice {
  title: string
  hint: string
  actionLabel: string
  action: "projects" | "create"
}

/** 根路径列表的展示：项目根写成「项目根」，最多三条。 */
export function describeCaseRoots(paths: string[]): string {
  const labels = paths
    .map((path) => (path.trim() === "" || path.trim() === "." ? "项目根" : path))
    .slice(0, 3)
  const extra = paths.length - labels.length
  return extra > 0 ? `${labels.join("、")} 等 ${paths.length} 条` : labels.join("、")
}

/**
 * 用例索引确实是 0 条（不是被筛选筛空）时该说什么。
 *
 * 有根：多半是根里没有用例文件（新建或从 Git 恢复）；
 * 没根：引擎不会去猜目录，只能在项目配置里补一条。
 */
export function caseListEmpty(input: {
  total: number
  caseRoots: string[]
}): CaseListEmptyNotice | null {
  if (input.total > 0) return null
  if (input.caseRoots.length === 0) {
    return {
      title: "项目配置里还没有用例根",
      hint: "引擎只分析项目配置里声明的根。现在没有任何用途为「用例」的根，所以列表是空的——到「项目配置」添加一条（例如 qa/tests）。",
      actionLabel: "去项目配置",
      action: "projects",
    }
  }
  return {
    title: "当前项目没有用例",
    hint: `用例根（${describeCaseRoots(input.caseRoots)}）里没有引擎能识别的用例文件。可以用右上角「新建」按引擎模板创建；文件若是误删的，从 Git 恢复后重新扫描就会回来。`,
    actionLabel: "新建用例",
    action: "create",
  }
}
