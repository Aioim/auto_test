# 前端代码审视报告（desktop）

- 日期：2026-12-06
- 范围：`desktop/src`（89 个文件，约 21,300 行；其中 TS/TSX 16,773 行、CSS 4,518 行）、`desktop/src-tauri` 中前端相关配置、`browser-extension/manifest.json`
- 方法：逐文件静态阅读 + `tsc -p tsconfig.app.json --noEmit` + `npm run lint` + `npm run build`
- 限制：未接 sidecar，页面数据全部是前端演示数据；本次未做真实浏览器交互测试，交互类结论以代码路径为准

---

## 1. 结论与基线

### 1.1 当前状态

| 检查项 | 结果 |
|---|---|
| `tsc -p tsconfig.app.json --noEmit` | 0 error（但 `strict` 未开启） |
| `npm run lint`（oxlint） | 0 error / 9 warning（116 条规则） |
| `npm run build` | 成功；JS 618.54 kB（gzip 183.94 kB），CSS 183.59 kB（gzip 29.43 kB），单 chunk 超 500 kB 告警 |
| 前端测试 | 无（无 vitest / testing-library / 组件测试） |
| 前端 CI | 无（`.github/workflows/ci.yml` 只有 Python 任务） |
| pre-commit | `desktop/` 被整体排除 |

### 1.2 做得好的地方

- 目录按 `features/<domain>/{components,data,lib,hooks}` 组织，领域类型集中在 `types.ts`，边界清晰，后续替换演示数据时定位成本低。
- 语义色 token（`--success/--warning/--critical/--violet` 及明暗两套）已经沉淀在 `index.css`，比散落硬编码色更可持续。
- 窗口标题栏、主题、复制、焦点恢复等细节有认真处理：`WindowTitleBar` 的声明式 actions、`ThemeProvider` 避免 next-themes 的 SSR 脚本、`Sheet` 的 `onCloseAutoFocus` 焦点归还都体现了意识。
- 安全基线不错：Tauri capability 最小化、CSP 配置、无 `dangerouslySetInnerHTML`（AI 富文本用 `AiInline` 结构表达）、剪贴板有兜底。
- 快捷键、ARIA label、`sr-only` 标题、键盘行导航等无障碍工作已经起步，不是从零开始。

### 1.3 总体判断

这是一个**完成度较高、视觉接近原型的演示前端**，但当前形态离可接入真实 sidecar 的客户端还有明显距离。核心问题不在“页面写得好不好看”，而在四类结构性风险：

1. **状态没有归属**：页面切换即卸载，草稿、筛选、运行状态全部丢失；真实数据接入后这是数据丢失级问题。
2. **演示值冒充真实状态**：计数、运行结果、Sidecar 状态、基线日期既有真值又有硬编码值，同屏互相矛盾。
3. **两份页面大量复制**：`cases` 与 `catalog` 在筛选、详情、树、AI、快捷键、布局上高度同构，已出现行为分叉（如标签筛选语义、快捷键支持范围）。
4. **输入/生成缺少边界校验**：用例 ID 未规范化、YAML/契约直接拼字符串，复制出去的内容可能与真实文件不等价。

下面按严重度列出问题。每条都给出可落地的最小修复方向。

### 1.4 优先修复 Top 10

| 优先级 | 问题 | 章节 |
|---|---|---|
| 1 | 切页卸载导致草稿/运行状态丢失 | 2.1 |
| 2 | 用例 ID 未规范化 + DOM 查询异常 | 2.2 |
| 3 | YAML/契约未转义，生成非法内容 | 2.3 |
| 4 | 批量执行选项不生效 | 2.4 |
| 5 | 新建用例模板不生效 | 2.5 |
| 6 | 执行模型无法表达失败 | 2.6 |
| 7 | 深色主题勾选框不可见 | 4.1 |
| 8 | 中文输入法回车误发送 | 3.3 |
| 9 | 计数与列表不同源 | 3.10 |
| 10 | 两页大量重复、已开始分叉 | 6.1 |

---

## 2. P0：高危问题（接入真实数据前必须修）

### 2.1 切换页面会卸载整页，草稿与运行状态静默丢失

- **位置**：`desktop/src/App.tsx:14-22`；`desktop/src/features/cases/case-management-page.tsx:450-461`；`desktop/src/features/cases/hooks/use-case-runner.ts:164`
- **问题**：`App` 用三元表达式在 `catalog` / `cases` 间切换，两个页面互斥挂载。用例页里“数据目录”入口（详情 Sheet 的数据需求区、AI 面板）会直接调用 `onOpenCatalog()`，导致 `CaseManagementPage` 整体卸载；新建的草稿只存在于该页面的 `useState` 中，返回后消失。运行中的 `useCaseRunner` 定时器也会在卸载时被清理，运行任务无提示中断。
- **影响**：用户“新建草稿 → 查看数据目录 → 返回用例”这一正常路径会丢数据；执行中的任务切页即消失。当前是演示数据所以看不出来，接真实 `git.case.create_draft` 后是数据丢失事故。
- **建议**：
  - 最小改法：把两个页面同时挂载，用 `hidden`/`display:none` 切换，避免卸载（注意 Radix portal 与 body class 的清理）。
  - 正确改法：把草稿列表、筛选、当前选中项、运行快照提升到 `App` 或独立 store（Zustand/Jotai/Context + reducer），页面组件只负责渲染；路由改用真实 router，让 URL/路由状态可恢复。
  - 运行中的任务应提升到全局层（`RunProvider`），与页面生命周期解耦。

### 2.2 用例 ID 未规范化：非法文件路径、大小写覆盖、DOM 查询异常

- **位置**：`desktop/src/features/cases/components/new-case-dialog.tsx:157-167`；`desktop/src/features/cases/lib/case-factory.ts:42-43,60`；`desktop/src/features/cases/case-management-page.tsx:214-222`；`desktop/src/features/cases/lib/case-factory.ts:11-21`
- **问题**：
  - 对话框对用户输入的“用例 ID”只做 `trim()`，未做字符白名单；`createDraftCase` 直接用它拼文件名：`` path: `${directory}/${id.replace(/\./g, "_").toLowerCase()}.case.yaml` ``。`..` 虽被替换成 `_`，但 `/`、空格、中文都会进入路径，可造出嵌套目录或非法文件名。
  - `uniqueCaseId` 在冲突时静默改成 `xxx.copy`，而对话框明写“全局唯一，创建后不可修改”，用户看到的 ID 与输入不一致。
  - 路径统一 `toLowerCase()`，但 `id` 保留大小写：`User.Create` 与 `user.create` 会生成同一个文件路径，UI 主键却不同。
  - 关闭详情时 `focusRow(activeId)` 用 `` `tr[data-case-id="${id}"]` `` 查询；ID 含 `"` 时 `querySelector` 抛 `SyntaxError`，焦点恢复中断（无 ErrorBoundary）。
- **影响**：现在只是路径字符串，接真实写盘/索引后是非法路径与文件互相覆盖；ID 与文件名不一致会让 Git 侧索引对不上；含引号的 ID 会制造可复现的前端异常。
- **建议**：
  - 在对话框内实时规范化并显示“最终 ID”预览：`^[a-z0-9][a-z0-9._-]*$`、强制小写、禁 `..` 与 `/`；冲突时显示可见错误，不静默改名。
  - 抽出唯一入口 `casePath(id, directory)`，所有展示/复制/写盘都走它，并配单测。
  - `focusRow` 改用 `ref` 映射或 `CSS.escape`，不要拼裸 selector。
  - 把 `uniqueCaseId` 的“改名”改为显式返回冲突结果，让调用方决定。

### 2.3 YAML 源码与 catalog 契约未做转义，生成内容可能是非法 YAML

- **位置**：`desktop/src/features/cases/lib/yaml-source.ts:41-51,55-68`；`desktop/src/features/cases/data/demo-cases.ts:231`；`desktop/src/features/catalog/lib/catalog-contract.ts:19-48`
- **问题**：所有值直接拼进 YAML，没有引号/转义。演示数据自身就触发了：登录流程步骤 `path: "#username / #password"` 被渲染成 `target: #username / #password`，`#` 之后整段成为注释，值变为 `null`。名称、断言、说明里出现 `: `、`#`、`[`、`{`、`&`、前导 `-` 时同样会解析失败或变形。catalog 契约还把随环境变化的 `version`、`baseline.current`、`checked_at` 写进“catalog.yaml”片段，与 `docs/sme-test-data-solution.md` 定义的 `datasets.<id>` 结构不一致。
- **影响**：详情页“源码”Tab 支持复制源码（`case-detail-sheet.tsx:372-379`），复制出去的内容与真实用例文件不等价；接 sidecar 写文件后等于生成非法 YAML，且失败是静默的。契约页标着 `catalog.yaml#id`，用户会把它当真实条目。
- **建议**：
  - 加 `yamlScalar()`：`'${value.replace(/'/g, "''")}'`；对 `id/name/path/assert/owner/desc/tags/types` 统一使用。条件允许时直接用 `yaml` 包序列化对象，避免手写模板。
  - 为生成的 YAML 增加 round-trip 测试：生成 → `parse()` → 断言字段值等于原对象。
  - `buildDatasetContract` 只输出文件内容（`class/table/natural_key/cleanup.strategy/isolation.mode/ttl/depends_on`），环境派生值放在概览卡或注释行，不要混入文件片段。

### 2.4 批量执行的四个选项是“装饰控件”，不参与执行

- **位置**：`desktop/src/features/cases/components/batch-run-dialog.tsx:156-205,224-233`
- **问题**：环境、数据配置、并发、失败策略四个 `<select>` 全部 `defaultValue` 非受控，`onStart` 只传 `runnable.map(id)`，这些值从未被读取；对话框却明确展示“执行前先校验数据需求和阻塞项”“Git commit 已 pin”“Secret 引用可用”等检查结论。
- **影响**：用户以为选择了 staging / 并发 4 / 遇失败即停，实际执行完全忽略。接 `run.start_batch` 时若照抄这个 `onStart(ids)` 签名，参数会永久丢失。
- **建议**：定义 `RunOptions { env, dataProfile, concurrency, failurePolicy }`，把四个 select 改成受控 state，`onStart(ids, options)` 一并传出；后端未实现前，至少禁用未接线的选项并在 UI 标注“演示”。

### 2.5 新建用例的“模板”选择被丢弃，所有草稿都不可运行

- **位置**：`desktop/src/features/cases/components/new-case-dialog.tsx:47,222-241`；`desktop/src/features/cases/types.ts:115-123`；`desktop/src/features/cases/lib/case-factory.ts:37-70`
- **问题**：对话框维护 `template` 并放入 `DraftInput`，但 `createDraftCase` 从未读取 `input.template`，生成的草稿固定 `steps: 0`、`stepsList: []`。而 `isRunnable` 要求 `steps > 0`，所以新建的用例永远不可运行，用户必须去编辑器补步骤。
- **影响**：模板控件是假的；用户选“API 请求 + 断言”后得到空用例，第一体验就是“新建完不能跑”。
- **建议**：`createDraftCase` 按模板预填 `stepsList` 并同步 `steps`；若模板功能暂不实现，移除下拉框，避免留下无效控件。

### 2.6 执行结果模型无法表达失败，UI 却固定输出“全部通过 · 0 失败”

- **位置**：`desktop/src/features/cases/types.ts:102-113`；`desktop/src/features/cases/hooks/use-case-runner.ts:83-113`；`desktop/src/features/cases/components/case-run-strip.tsx:41`
- **问题**：`RunSnapshot` 只有 `finished/total`，没有 `passed/failed/skipped`；`useCaseRunner` 的每一步都固定 `onPass`，没有失败分支；`CaseRunStrip` 完成态直接写 `` `${run.finished} 通过 · 0 失败 · ${elapsed}` ``。同时 `case-management-page.tsx:144-162` 的 `onPass` 还会用 `Math.random()` 生成耗时，与真实执行无关。
- **影响**：现在只模拟通过所以看不出问题；接真实 `run.status` 后，只要有失败也会显示“N 通过 · 0 失败”，完成态文案整体失真。`finished` 也不等于 `passed`。
- **建议**：扩展 `RunSnapshot`：`passed/failed/skipped`（或 `results: RunResult[]`）；runner 增加失败分支；运行条按字段渲染；`onPass` 的耗时改为使用执行器返回的真实 `durationMs`。

### 2.7 批量选择后，所有队列用例同时显示“运行中”

- **位置**：`desktop/src/features/cases/hooks/use-case-runner.ts:77-79`；`desktop/src/features/cases/types.ts:15`；`desktop/src/features/cases/components/case-table.tsx:282`
- **问题**：`begin()` 把 `ids` 中每一项都设为 `"running"`，而 `RunChipState` 只有 `running | passed`，没有“排队中”。表格每行都会渲染 `RunChip`，于是 10 个用例同时显示运行态，实际只有一个在推进。
- **影响**：运行进度不可信，用户无法判断哪些已跑、哪些在排队、哪些还没开始。
- **建议**：`RunChipState` 增加 `queued`；`begin` 时全部置 `queued`，定时器推进到当前项时再置 `running`，完成后置 `passed/failed`。

---

## 3. P1：中危问题（影响可信度与效率）

### 3.1 标签筛选是 AND，与注释、类型/负责人筛选的 OR 语义相反

- **位置**：`desktop/src/features/cases/lib/case-filters.ts:35,75-87`
- **问题**：注释写“类型内部取并集，标签/负责人内部取并集”，实现中 `types` 用 `.some`、`owners` 用 `.includes`，唯独 `tags` 用 `.every`。勾选两个标签通常得到 0 条。
- **影响**：同一排 facet chip 行为不一致，用户会认为筛选坏了；后续把筛选下推到 sidecar 时两边语义更容易分叉。
- **建议**：统一为 OR（`.some`）；若产品确实要“同时满足”，改注释并在 UI 上明确写“同时包含”。

### 3.2 AI 面板的“打开源码/复制建议”写死 `auth.login.lockout`

- **位置**：`desktop/src/features/cases/components/case-ai-panel.tsx:141-148`；`desktop/src/features/cases/data/ai-content.ts`
- **问题**：`handleAction("open-source")` 固定打开 `auth.login.lockout`；`COPY_MESSAGE` 也固定复制该用例的断言建议。而 `createAnswer` 给出的失败清单可能是 `order.refund.partial`、`file.upload`，消息 `refs` 指向别的用例。
- **影响**：点“打开用例源码”打开错误用例；复制的修复建议与当前回答无关，贴进 PR/工单会误导。
- **建议**：给 `AiAction` 增加 `payload`（`caseId`/`copyText`），由 `createAnswer` 按实际引用生成；`open-source` 使用 `message.refs?.[0]?.caseId`，不要用模块常量。

### 3.3 中文输入法回车确认候选词会直接发送消息

- **位置**：`desktop/src/features/cases/components/case-ai-panel.tsx:332-337`；`desktop/src/features/catalog/components/catalog-ai-panel.tsx:351-356`
- **问题**：两个 AI 输入框的 `onKeyDown` 都只判断 `Enter && !shiftKey`，没有 `event.nativeEvent.isComposing`（全仓库 grep 无 `isComposing`）。
- **影响**：中文用户用拼音输入“为什么失败”，按 Enter 选词会被当作发送，发出半截拼音或候选词；中文优先产品的必现缺陷。
- **建议**：`if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { ... }`；可再配合 `onCompositionStart/End` 维护 ref，兼容 WebView。

### 3.4 快捷键只在用例页完整生效，但设置页宣称全局

- **位置**：`desktop/src/components/settings-sheet.tsx:156-161`；`desktop/src/features/cases/case-management-page.tsx:523-527`；`desktop/src/features/catalog/catalog-page.tsx:424-477`
- **问题**：设置面板列出“切换侧边栏 Ctrl+B / AI 面板 Ctrl+J / 打开设置 Ctrl+,”；数据目录页的键盘处理没有 `,` 分支，`Ctrl+,` 在默认入口页完全无效。两页对 `Esc` 的优先级也不同（catalog 先关详情，case 直接 return 交给 Radix）。
- **影响**：用户按文档操作无反应；两页行为不一致，后续每加一个快捷键都要改两处。
- **建议**：抽 `useAppHotkeys()` 统一注册/注销（含 `isComposing`、输入框判断、弹层打开判断），页面只声明业务动作；快捷键文案按平台显示 `⌘`/`Ctrl`。

### 3.5 硬编码假状态与真实计数同屏矛盾

- **位置**：`desktop/src/features/catalog/catalog-page.tsx:600-604`；`desktop/src/components/settings-sheet.tsx:124-135`；`desktop/src/features/cases/case-management-page.tsx:197`；`desktop/src/features/cases/components/case-sidebar.tsx:163,170,186,201`；`desktop/src/features/cases/components/case-page-head.tsx:55`
- **问题**：
  - 数据目录底部状态栏固定显示“Sidecar 正常”，设置面板同时显示“未连接”，同一应用内两个相反结论。
  - `runCount = runner.run.active ? 4 : 3`，与真实 `recentRuns` 数量无关；侧栏“数据目录”固定 `count: 12`；`baseline_2026_12_05` 固定；`诊断：doctor 检查全部通过`、`清理：0 条待清理残留`、`Git 索引已同步 · 2 个变更` 均无来源。
  - 用例详情固定显示“数据目录已同步 · baseline_2026_12_05”，切环境也不变。
- **影响**：用户无法判断哪些结论可信；接 RPC 前这些字符串容易被当作真实状态保留下来。
- **建议**：为“未接入”的能力提供统一 `demo` 标记或禁用态；所有计数从数据派生（见 3.10）；Sidecar 状态读取真实连接状态（当前可统一为“未连接”）。

### 3.6 AI 面板关闭后焦点丢到 `body`

- **位置**：`desktop/src/features/cases/components/case-ai-panel.tsx:186-197`；`desktop/src/features/catalog/components/catalog-ai-panel.tsx:220-222`；`desktop/src/features/cases/components/case-titlebar.tsx:42-49`
- **问题**：面板关闭时通过 `hidden`/`inert` 让内部元素从渲染树消失，被聚焦的输入框消失后焦点回落到 `document.body`；没有任何代码把焦点还给标题栏的 AI 触发按钮（该按钮有 `aria-controls="case-ai-panel"`，具备归还条件）。
- **影响**：键盘用户关掉面板后要从文档开头重新 Tab（穿过侧栏、工具栏、表格）。
- **建议**：在 `open` 由 true→false 时聚焦 `[aria-controls="case-ai-panel"]`；或在页面层保存 trigger ref 传入面板。面板容器加 `tabIndex={-1}` 兜底。

### 3.7 数据目录树在搜索状态下仍允许“折叠”，点击无视觉变化但状态被修改

- **位置**：`desktop/src/features/catalog/components/catalog-domain-tree.tsx:109,125-133`
- **问题**：`const isExpanded = q ? true : expanded.has(entry.key)`，搜索时强制展开；但折叠按钮仍渲染、`aria-label` 仍写“折叠”，点击仍修改 `expanded`。
- **影响**：搜索时点“折叠”界面毫无变化，读屏仍报 expanded；清空搜索后该分组突然变成折叠，用户会当成随机 bug。
- **建议**：`q` 非空时隐藏/禁用折叠按钮，或让 `onToggleGroup` 在搜索态直接 return；退出搜索时恢复“全部展开”。

### 3.8 分组名回退成小写目录名，AI 上下文显示 “api”

- **位置**：`desktop/src/features/cases/lib/case-filters.ts:23-26`；`desktop/src/features/cases/data/demo-cases.ts:25-52`
- **问题**：`MODULE_LABELS` 只有叶子目录，没有 `tests/api` / `tests/e2e`；`moduleLabel` 回退到 `path.split("/").pop()`，点选“API”组后 `filters.module = "tests/api"`，得到 `"api"`。页面把它用作 `contextLabel`（`case-management-page.tsx:205`）。
- **影响**：AI 面板上下文标签与回答里的模块名错误。
- **建议**：优先查 `MODULE_GROUPS.find(g => g.path === path)?.label`；或把分组补进 `MODULE_LABELS`，并让三套模块常量合并为一张表。

### 3.9 复制兜底会泄漏隐藏 textarea，并抢走焦点

- **位置**：`desktop/src/features/cases/lib/clipboard.ts:15-29`
- **问题**：`textarea.select()` 后 `execCommand("copy")` 若抛错，`catch` 直接 `return false`，节点不会 `remove()`；`select()` 把焦点移到不可见 textarea，移除后焦点落到 body，来源控件（AI 输入框/详情按钮）失去键盘位置。
- **影响**：长会话里反复失败的复制会累积隐藏节点；键盘用户复制后需重新 Tab 回去。
- **建议**：`try { ... } finally { textarea.remove(); prevFocus?.focus?.() }`，保存并恢复 `document.activeElement`。

### 3.10 计数与列表不同源：总数 128、模块 34，表格只有 10 行

- **位置**：`desktop/src/features/cases/data/demo-cases.ts:7-23`；`desktop/src/features/cases/case-management-page.tsx:78-80,399-407`；`desktop/src/features/cases/lib/case-filters.ts:128-141`
- **问题**：`CASE_TOTALS.all = 128`、`MODULE_COUNTS["tests/api/user"] = 34`，而 `DEMO_CASES` 只有 10 条；页面把 `totals/moduleCounts` 作为独立 state，新建时手动 `+1`，删除/导入后必然漂移。`rangeLabel` 用 `totals[tab]` 作为分母，出现“1–10 / 128”。
- **影响**：树上的 34 与表格 2 行对不上；任何以 `cases` 为源的操作都会让“计数”越来越假。
- **建议**：删除 `CASE_TOTALS`/`MODULE_COUNTS` 状态，改为 `useMemo(() => deriveTotals(cases), [cases])`；`rangeLabel` 直接使用派生值；分页在真实实现时由查询返回 `total`。

### 3.11 新建草稿的负责人固定为“张倩 / ZQ / violet”

- **位置**：`desktop/src/features/cases/lib/case-factory.ts:52-54`
- **问题**：工厂硬编码归属人，不来自 Git 用户/登录态；所有新用例都归到同一个人。
- **影响**：PR/审计信息错误；后续接入 Git 作者时要清洗历史数据。
- **建议**：`DraftInput` 增加 `owner`（或由页面从设置/Git 配置注入），工厂不猜默认值；无信息时显示“未分配”。

---

## 4. P2：可访问性与体验

### 4.1 深色主题下用例勾选框“白底白勾”，选中态几乎不可见（高）

- **位置**：`desktop/src/features/cases/components/case-badges.tsx:369-372`；`desktop/src/index.css:135`
- **问题**：选中态用 `border-foreground bg-foreground` 作底色、外层 `text-white` 作勾/横线颜色。深色主题 `--foreground` 是 `oklch(0.985 0 0)`（近白），于是白底白勾，对比度接近 1:1。
- **影响**：深色下全选/行选状态不可见，批量选择核心流程失去反馈。
- **建议**：改为成对 token：`bg-primary text-primary-foreground` 或 `border-foreground bg-foreground text-background`；在明暗两套主题下截图验收。

### 4.2 表格行使用 `aria-selected`，但表格没有 grid 语义，且每行都是 Tab 停靠点

- **位置**：`desktop/src/features/cases/components/case-table.tsx:252-266`；`desktop/src/features/catalog/components/catalog-table.tsx:183-190`
- **问题**：`<tr tabIndex={0} aria-selected={...}>` 放在普通 `<table>` 中；`aria-selected` 只在 `role="row"` 属于 grid/treegrid 时有效。每一行都可 Tab 聚焦（演示 10 行已是 10 个停靠点，真实 128 行就是 128 个）。
- **影响**：读屏读不出“当前选中行”；键盘用户要按几十次 Tab；鼠标拖选单元格文本会触发 `onClick` 意外打开详情。
- **建议**：二选一——给 `table` 加 `role="grid"` + 单行 roving `tabIndex=0`（`aria-selected` 才生效），或去掉 `aria-selected` 改用 `aria-current`/`data-selected` 并把 `tabIndex` 收到行内操作按钮上；点击处理里判断是否处于文本选择状态。

### 4.3 模块树/数据域树的 ARIA tree 只在视觉上成立

- **位置**：`desktop/src/features/cases/components/case-module-tree.tsx:53-67,92-151`；`desktop/src/features/catalog/components/catalog-domain-tree.tsx:94-181`
- **问题**：`role="tree"` 只处理 Enter/Space，没有 ↑↓/←→/Home/End 与 roving tabindex；组节点内嵌了可聚焦的展开按钮，子项没有 `role="group"`，也没有 `aria-level`；每个 treeitem 都是 `tabIndex={0}`。
- **影响**：键盘用户要按十几次 Tab 穿过树；读屏层级丢失；ARIA tree 模式不完整时部分读屏不会正确朗读。
- **建议**：按 APG tree 模式实现：容器/项 roving tabindex、方向键移动、`role="group"` + `aria-level`；展开箭头改为树项上的 Left/Right 行为或 `aria-hidden` 图标。两页共用同一个树组件。

### 4.4 详情 Sheet 的 tablist 不是完整 tab 模式

- **位置**：`desktop/src/features/cases/components/case-detail-sheet.tsx:721-754`；`desktop/src/features/catalog/components/catalog-detail-sheet.tsx:622-651`
- **问题**：有 `role="tablist"` / `role="tab"`，但内容容器没有 `role="tabpanel"`、`id`/`aria-controls`；4 个 tab 全在 Tab 序里，没有 ←/→/Home/End。
- **影响**：读屏宣告“tab 1/4”，但按 Tab 是在 tab 之间跳而不是进入面板；方向键无效。
- **建议**：补 `id`/`aria-controls`/`role="tabpanel"`，选中 tab 才 `tabIndex=0`，复用 `catalog-toolbar.tsx:79-94` 已实现的方向键逻辑。

### 4.5 运行条把计时文本放在 `role="status"` 里，每 200ms 播报一次

- **位置**：`desktop/src/features/cases/components/case-run-strip.tsx:45-46,75-77,80-83`；`desktop/src/features/cases/hooks/use-case-runner.ts:115-124`
- **问题**：容器 `role="status"`（隐式 `aria-live="polite"`、`aria-atomic="true"`），内部渲染每 200ms 变化的 `elapsed`；进度条反而 `aria-hidden`。
- **影响**：执行期间读屏每秒多次朗读整条状态，无法操作页面；AT 用户只剩噪音。
- **建议**：计时文本移出 live region（`aria-live="off"` 或 `aria-hidden`）；只在开始/完成/停止时用独立 `role="status"` 播报一次；进度条补 `role="progressbar"` + `aria-valuenow/max`。

### 4.6 其他无障碍/中文界面细节

- 共享弹层关闭按钮混用英文：`sheet.tsx:82` 的 `Close`、`sidebar.tsx:274,286` 的 `Toggle Sidebar`，在 `lang="zh-CN"` 界面中会被读屏读成英文。
- 全局 `text-sm` 被改成 12px（`index.css:12-17`），正文 12px 对桌面端偏小；同时 `text-sm` 与 `text-xs` 语义重合，会让后续引入的 shadcn 组件默认字号失真。建议保留 Tailwind 语义，另建 `text-ui` 工具类，或把根字号提到 14px 重新标定。
- `catalog-page.css:87-92` 的 `.cat-page button { border:0; background:none; color:inherit }` 是无 layer 规则，在 CSS 级联中会压过 Tailwind utilities；当前 catalog 内部都用 `cat-*` 类所以没暴露，但以后往 `.cat-page` 里放 shadcn `<Button>` 会出现“样式不生效”的难查问题。建议改 `:where(.cat-page) button` 或只作用于 `[class^="cat-"]`。
- 焦点样式不统一：case 侧栏 `NavRow` 没有 `focus-visible`，catalog 全局 outline 对比度偏低（约 2.2:1，低于 WCAG 1.4.11 的 3:1）。

---

## 5. P3：性能与构建

### 5.1 单 chunk 618 kB，未做路由级/面板级拆包

- **位置**：`desktop/vite.config.ts`；构建输出
- **问题**：`index-*.js` 618.54 kB（gzip 183.94 kB），超过 Vite 500 kB 告警线；`App.tsx` 静态导入两个大页面，AI 面板、详情 Sheet 也都在首包。
- **影响**：Tauri WebView 冷启动解析成本增加；首屏只用一个页面却加载两份业务代码。
- **建议**：`React.lazy` 拆 `catalog`/`cases` 两个页面与 AI 面板；`manualChunks` 拆 react/radix/lucide vendor；用 `build.chunkSizeWarningLimit` 只是压制告警，不要当作修复。

### 5.2 runner 每 200ms 触发整页重渲染，表格未 memo

- **位置**：`desktop/src/features/cases/hooks/use-case-runner.ts:115-124`；`desktop/src/features/cases/case-management-page.tsx:654-701`
- **问题**：`elapsedMs` 与 `chips` 在同一个 `run`/`chips` state 中，200ms tick 会让 `CaseManagementPage` 及其整棵子树重渲染，`CaseTable` 每次都重新 `map` 所有行；没有 `React.memo`/虚拟化。
- **影响**：演示 10 行无感；真实 200+ 行时执行期间会明显掉帧，输入搜索也会卡。
- **建议**：把计时拆成独立组件（自己持有 timer/state），或用 `useSyncExternalStore` 让只有读 elapsed 的叶子订阅；`CaseTable`/`CaseRow` 用 `memo` + 稳定回调；行数超过阈值时接 `@tanstack/react-virtual` 或服务端分页。

### 5.3 68 kB 手写 CSS、41 条 `!important`、重复媒体查询

- **位置**：`desktop/src/features/catalog/catalog-page.css`（3,734 行 / 68 kB，22 条 `!important`）；`desktop/src/features/cases/case-page.css`（564 行 / 19 条 `!important`）
- **问题**：
  - catalog 自建 51 个 `--cat-*` 变量、43 处 hex，暗色覆盖堆在文件末尾；`--cat-*` 与 shadcn token 语义重复，新增组件容易只改一边。
  - Toast 避让用 `body.*-sheet-open [data-sonner-toaster] { right: 478px !important }` 等 10+7 条规则，数值由“sheet 宽 + 18px”手算，绕过了 sonner 的 `offset` 机制。
  - 隐藏列同时写 `display:none` 与 `width:0 !important`；两文件都有大量重复选择器声明（各约 40–50 处重复，catalog 更集中在 3295–3611 的断点覆盖段），断点 1080/1119/1180/1220/1320/1350/1439/1599 两页不一致。
- **影响**：改一个宽度要在两文件十几处同步；`!important` 让主题/布局调整无法覆盖；两页在同一窗口宽度下信息密度跳变。
- **建议**：统一走 Tailwind + 少量语义 token；Toast 用 `<Toaster offset={{ right: paneWidth + 18 }}` 或 `--pane-width` 变量；删除 `width:0 !important`；断点统一为 1024/1180/1280/1440 并抽共享文件；`--cat-*` 直接映射 `var(--background/card/border/...)`，逐步删除中间层。

### 5.4 用 DOM 查询 + `setTimeout(30)` 做焦点管理

- **位置**：`desktop/src/features/cases/case-management-page.tsx:254-269`；`desktop/src/features/catalog/catalog-page.tsx:229-245`；`desktop/src/features/catalog/catalog-page.tsx:86,96-100`
- **问题**：详情切换后用 `setTimeout(..., 30)` 查 `[aria-label="下一条用例"]` 再 focus；`focusRow` 用字符串拼 selector；catalog 的 `timers` 数组只 push 不清理。
- **影响**：时序竞态（慢机器 30ms 不够、快速连点堆积多个 timer）；ID 含特殊字符时查询异常；长会话 timer id 数组持续增长。
- **建议**：用 ref 保存导航按钮，`useLayoutEffect`/`useEffect` 在 `activeId` 变化后聚焦；`focusRow` 用 `id → HTMLElement` 的 ref Map；`timers` 在回调执行后从数组移除。

---

## 6. P4：架构与工程化

### 6.1 两个页面结构高度同构，大量逻辑逐行重复并已开始分叉

- **位置**：`desktop/src/features/cases/case-management-page.tsx`（780 行）与 `desktop/src/features/catalog/catalog-page.tsx`（680 行）
- **重复内容**：`notify`、`copy`、`focusSearch`、`focusRow`、`syncActive`、`applyFilters`、`stepCase/stepDataset`、Escape/快捷键处理、body class 切换、详情 Sheet 的“上一条/下一条 + 焦点恢复”、AI 面板的 typing/timer、树组件、工具条 chips。
- **已分叉的证据**：标签筛选 AND/OR 不一致；`Ctrl+,` 只在 case 页生效；Escape 优先级不同；AI 动作一个写死 case id、一个用 `Date.now()` 生成消息 id。
- **建议**：抽出共享层：
  - `useListDetailPage<T>`：filters/activeId/detailOpen/detailTab/syncActive/step/焦点恢复；
  - `<ListPageShell>`、`<FilterBar>`、`<ModuleTree>`、`<DetailSheet>`、`<AiPanel>` 五个通用组件；
  - `useCopy`、`useHotkeys`、`useBodyClass` 三个 hook。
  先抽“行为”再抽“样式”，避免一次重写两页。

### 6.2 演示数据与派生状态没有单一来源

- **位置**：`desktop/src/features/cases/data/demo-cases.ts`；`desktop/src/features/catalog/data/demo-datasets.ts`；两页的 `useState`
- **问题**：`CASE_TOTALS`、`MODULE_COUNTS`、`ENV_CHECKED`、`ENV_BASELINE`、AI 文案里的统计数字各自维护；`CaseItem.steps` 与 `stepsList.length` 双份；`LastRun.id` 在阻塞用例里被填成数据需求名（`demo-cases.ts:244-250`）。
- **建议**：所有计数/标签由 `cases`/`datasets` 派生（selector 层）；`steps` 改为 `stepsList.length`；`LastRun` 拆成 `RunResult`，不承载数据需求；把 `demo-*.ts` 限定在 `data/` 并标注“仅演示”。

### 6.3 没有 service 层，“演示成功”与“真实成功”无法区分

- **位置**：两页的 `notify(...)` 调用（如 `catalog-page.tsx:497-499`、`case-management-page.tsx:433`）
- **问题**：发布基线、检查、同步、运行、打开编辑器、打开 PR 等全部直接 toast，没有 loading/error/结果状态；用户无法知道哪些操作真的发生了。
- **建议**：建立 `src/services/`：`CatalogService`、`CasesService`、`RunService`、`AiService`，接口先返回 demo 实现；页面只调用 service，统一处理 loading/error/empty；演示动作加 `demo` 标记或禁用。sidecar 接入时替换实现即可，页面不动。

### 6.4 样式双轨制

- **位置**：`catalog-page.css`（`--cat-*` + 大量类）vs `case-page.css`/TSX（Tailwind + shadcn token）
- **问题**：同一产品两套主题机制；catalog 的浅色硬编码色板在暗色下靠尾部覆盖，已出现漏网（`.cat-dialog` 的白 20% 边框在浅色下几乎不可见、AI 头像渐变未重算）。
- **建议**：短期先统一 token（`--cat-*` 映射到语义 token），中期把 catalog 样式迁到 Tailwind/CSS Modules；如果保留 CSS，使用 `@layer` 并禁止在 feature CSS 里重新定义颜色。

### 6.5 TypeScript 非 strict、无测试、无前端 CI

- **位置**：`desktop/tsconfig.app.json`（无 `"strict": true`）；`.github/workflows/ci.yml`；`.pre-commit-config.yaml`（`desktop/` 被排除）
- **问题**：`tsc` 通过是因为空值检查关闭；`item!` 之类断言散落；没有单元测试覆盖 filters/factory/YAML/runner；CI 只跑 Python，前端回归无门禁。
- **建议**：
  1. 开启 `strict: true`（可分目录逐步），先修 `case-factory.ts:34` 的 `item!` 等断言；
  2. 引入 vitest + @testing-library/react，先覆盖纯函数（`applyCaseFilters`、`createDraftCase`、`buildYamlSource`、`visibleDatasets`、`useCaseRunner`）；
  3. CI 增加 `desktop` job：`npm ci` → `tsc --noEmit` → `oxlint --deny-warnings` → `vitest run` → `vite build`；
  4. 格式化加 Biome/Prettier（当前引号/缩进风格不统一）。

### 6.6 3,300+ 行模板死代码与冗余依赖

- **位置**：`desktop/src/app/dashboard/page.tsx` 及其依赖：`data-table.tsx`、`chart-area-interactive.tsx`、`section-cards.tsx`、`app-sidebar.tsx`、`nav-*.tsx`、`ai-side-panel.tsx`，以及只被它们使用的 `ui/{tabs,select,checkbox,drawer,card,chart,breadcrumb,avatar,table,label,textarea}.tsx`、`lib/utils.ts`、`app/dashboard/data.json`
- **量化**：约 3,358 行 / 105 kB（未计 `data.json`），`src` 中无任何入口 import 它们；对应依赖 `recharts`、`@tanstack/react-table`、`zod`、`@dnd-kit/{core,modifiers,sortable,utilities}`、`vaul` 约 14 MB `node_modules`。Vite 构建已 tree-shake 掉，但 `tsc -b`（include `src`）仍全量类型检查，依赖审计面也变大。
- **建议**：删除（或移到 `docs/template-dashboard/` 后从 tsconfig 排除）；跑 `npx knip`/grep 复核无引用后移除依赖；`sidebar.tsx` 中十余个当前未被使用的导出（`SidebarTrigger/Rail/Input/MenuSub…`）一并精简。

### 6.7 浏览器扩展目录不完整

- **位置**：`browser-extension/manifest.json`
- **问题**：manifest 引用 `sidepanel/index.html`、`content/content.js`、`service/worker.js`，但目录下只有 `manifest.json` 与 3 个图标；Chrome 加载会因资源缺失失败。`host_permissions: ["<all_urls>"]` + `scripting` 权限也偏宽。
- **影响**：该子项目当前不可用；若随仓库发布会造成“加载失败”的负面印象。
- **建议**：补齐最小骨架（sidepanel HTML + content script + service worker）或先移除目录；权限收敛到实际需要的站点。

---

## 7. 优化路线图

### 第 0 阶段：半天内可完成的“止血”（不改架构）

1. 修复深色主题勾选框（`bg-foreground text-background`）。
2. YAML/契约加 `yamlScalar()`，并给 demo 的 `#username / #password` 加测试。
3. 标签筛选统一为 OR（或明确改文案）。
4. AI 输入框加 `isComposing` 判断。
5. AI 动作去掉写死的 `auth.login.lockout`，改为消息携带的 caseId。
6. 关闭 AI 面板时归还焦点到触发按钮。
7. 把“Sidecar 正常”改为真实状态，统一“未连接”。
8. 删除 `runCount` 的 3/4、侧栏 `12`、`baseline_2026_12_05` 等硬编码，改为派生或“演示”标记。

### 第 1 阶段：1 周（状态与执行链路）

1. 页面改为同时挂载/隐藏或引入全局 store，保证草稿、筛选、运行不丢。
2. 用例 ID 规范化 + 冲突可见错误 + `casePath()` 单入口 + 单测。
3. `RunSnapshot` 增加 `passed/failed/skipped`、`queued` chip、真实耗时；运行条按字段渲染。
4. 批量执行选项改成受控并透传 `RunOptions`。
5. 新建用例按模板生成步骤，或删除模板控件。
6. 抽 `useHotkeys`/`useCopy`/`useBodyClass`，先消除两页最明显的重复。

### 第 2 阶段：2–3 周（结构、样式、工程化）

1. 抽 `useListDetailPage` + `ListPageShell/FilterBar/ModuleTree/DetailSheet/AiPanel`，两页复用。
2. 计数全部改为 selector 派生，删除 `CASE_TOTALS`/`MODULE_COUNTS` 状态。
3. 建立 `services/` 演示实现，页面接 service，不再直接 `notify` 假成功。
4. 样式收口：Toast 改用 `offset`，删除 `!important`，统一断点与 `--cat-*` 映射。
5. 拆包（路由级 lazy + vendor manualChunks），验证 < 500 kB/chunk。
6. 删除模板死代码与 8 个无用依赖，`tsc` 覆盖范围同步缩小。
7. 开启 `strict`、加 vitest、加前端 CI job、加格式化。
8. 树/表格/tablist 按 APG 重做无障碍，补 `prefers-reduced-motion` 全局覆盖。

### 验收标准（建议写入 PR 模板）

- [ ] 新建用例 → 切到数据目录 → 返回，草稿与筛选仍在。
- [ ] 任意 ID（含中文、`/`、`"`、大小写变体）不会生成非法/冲突路径，不会让 UI 抛异常。
- [ ] 生成的 YAML 能被 `yaml.parse()` 解析，字段值与原对象一致。
- [ ] 批量执行选择的 env/并发/失败策略在 `onStart` 中可见（即使后端未实现）。
- [ ] 执行失败时运行条显示“X 失败”，而不是固定 0。
- [ ] 深色/浅色下勾选框、焦点环、Toast 位置均正常。
- [ ] `tsc --noEmit`（strict）0 error、`oxlint --deny-warnings` 0 warning、vitest 全绿、build 无大 chunk 告警。
- [ ] 键盘可完成：搜索、切换 tab、打开详情、上下条、关闭并回到原行。

---

## 8. 附录

### 8.1 本次执行的校验命令与结果

```powershell
cd desktop
npx tsc -p tsconfig.app.json --noEmit   # exit 0
npm run lint                            # 0 error / 9 warning
npm run build                           # 成功；JS 618.54 kB / CSS 183.59 kB
```

oxlint 的 9 条 warning 集中在 fast-refresh 导出结构与 `set-state-in-effect` 一类问题（如 `use-mobile.ts`、`chart-area-interactive.tsx`），未发现业务逻辑错误。

### 8.2 量化数据

| 项目 | 数值 |
|---|---|
| `src` 文件 / 总行数 | 89 / 21,291 |
| TS/TSX 行数 | 16,773 |
| CSS 行数 | 4,518（catalog 3,734、case 564、index 220） |
| `!important` | 41（catalog 22、case 19） |
| feature CSS 硬编码 hex | catalog 43、case 0 |
| 重复选择器声明 | 两文件各约 40–50 处（按选择器文本去重估算） |
| 不可达模板代码 | 约 3,358 行 / 105 kB |
| 可删除 npm 依赖 | 8 个（约 14 MB node_modules） |
| dist | JS 618.54 kB（gzip 183.94）、CSS 183.59 kB（gzip 29.43） |

### 8.3 建议优先阅读的文件

- 状态与页面编排：`desktop/src/App.tsx`、`desktop/src/features/cases/case-management-page.tsx`、`desktop/src/features/catalog/catalog-page.tsx`
- 数据生成：`desktop/src/features/cases/lib/{case-factory,yaml-source,case-filters}.ts`、`desktop/src/features/catalog/lib/{catalog-factory,catalog-contract,catalog-filters}.ts`
- 执行链路：`desktop/src/features/cases/hooks/use-case-runner.ts`、`components/case-run-strip.tsx`
- 样式：`desktop/src/index.css`、`desktop/src/features/*/*.css`

### 8.4 其他低优先级问题（未单列）

- **数据目录的 `branch` 是死状态**：`catalog-page.tsx:76` 只有 `const [branch] = useState("main")`，没有 setter；`onBranch` 只 toast“当前分支 main · catalog.yaml 已同步”（`:520-522`）。建议要么接 Git 真实分支，要么去掉可点击外观。
- **`openUses` 绕过 `syncActive`**：`catalog-page.tsx:247-259` 先 `setFilters` 再 `setActiveId("sys_dict")`，若当前 tab/domain 过滤把 `sys_dict` 排除，详情会显示 `index = -1 / total`。建议复用 `applyFilters` + `syncActive`。
- **`runCheck` 的 800ms 闭包捕获旧 env**：`catalog-page.tsx:271-302` 在等待期间切换环境，结果会写到旧环境，toast 也用旧环境文案。建议用 ref 或在回调里读取最新 env。
- **`publishBaseline` 不更新排序权重**：`catalog-page.tsx:327-358` 只改 `updated: "刚刚"`，不改 `order`；按“最近更新”排序时不会前移，刷新后顺序不一致。
- **分页是纯 toast**：`case-management-page.tsx:680-683` 的上一页/下一页只提示“已经是第一页/第 2 页”；`case-table.tsx:476-492` 的上一页还是 `disabled`。接真实列表时建议直接换成分页参数。
- **窗口装饰可能被重复激活**：`window-title-bar.tsx:123-157` 的去重 ref 是组件实例级的，切页会新建实例再次调用 `activate_window_chrome`（`lib.rs:18-29`）。插件是否幂等未验证，建议把 activation promise 提升到模块级或 `App` 层，只调用一次。
- **`catalog-page.css` 的 `.cat-page button` 重置**：见 4.6，当前未暴露，但属于“埋雷”级样式规则。
- **`catalog-page.css` 状态栏 `:nth-of-type` 永不命中**：`footer` 全是 `<span>`，`.cat-status-item:nth-of-type(4)` 实际是分隔符；1080px 下的隐藏规则无效，建议改用 `:nth-child` 或 `data-slot`。

### 8.5 说明

本次为静态代码审视，交互类结论来自代码路径推导；建议在修复 P0 后配合一次真实 Tauri 窗口的键盘/读屏走查，并补一条 Playwright/WebDriver 冒烟用例覆盖“新建 → 切页 → 返回 → 运行”主链路。

---

## 9. 实施对照（2026-12-06）

> 本次只改 `desktop/src`、`desktop/README.md`、`.github/workflows/ci.yml` 与本文。
> `desktop/` 在 git 中整体未跟踪，变更以文件清单 + `%TEMP%` 基线备份为准。

### 9.1 已修

| 报告条目 | 落点 |
|---|---|
| 切页卸载整页 → 草稿/运行状态丢失 | `App.tsx` 双页常驻 + `active` 门控；两个页面各自门控 body class 与全局快捷键 |
| 用例 ID 只 `trim()`、大小写合并、选择器可注入 | `case-factory.ts` 的 `normalizeCaseId` / `casePath` / `checkDraftId`；`new-case-dialog.tsx` 实时预览与判重；`focusRow` 用 `CSS.escape` |
| YAML 未加引号 → `#username` 变注释、值变 null | `yaml-source.ts` 的 `yamlScalar`；tokenizer 支持引号值与列表标量 |
| 批量执行 4 个选项是装饰控件 | `batch-run-dialog.tsx` 受控 + `onStart(ids, options)`；runner 使用并发与失败策略 |
| 模板不生效、新建草稿永远不可运行 | `TEMPLATE_SPECS` 生成初始步骤；模板与运行时双向联动 |
| 运行结果模型无法表达失败 | `types.ts` / `use-case-runner.ts`：`queued/running/passed/failed/skipped` + `resolveOutcome` 注入；运行条数字全部来自快照 |
| 深色主题勾选框白底白勾 | `case-badges.tsx` 改用 `text-background`，并补键盘焦点环 |
| 标签筛选 AND 与注释不符 | `case-filters.ts` 改 `some`，注释同步为"同维度并集、跨维度交集" |
| AI 动作写死 case id / 中文输入法回车误发 / 关闭不还焦点 | `case-ai-panel.tsx`、`catalog-ai-panel.tsx`、`hooks/use-focus-return.ts` |
| 假状态：`runCount 3/4`、运行中时长、`Sidecar 正常`、`0 失败` | 分别改为派生值、纯历史记录、`Sidecar 未连接 · 演示数据`、快照计数 |
| 树/表格/详情 tab 的键盘与 ARIA | `lib/tree-nav.ts`、两棵树、`case-table.tsx`、两个详情 Sheet |
| 剪贴板兜底泄漏节点、抢焦点 | `clipboard.ts` `finally` 清理 + 焦点归还 |
| 类型不严格、死代码与无用依赖 | `tsconfig*.json` 开 `strict`；删除 23 个模板文件/数据；`package.json` 去 8 个依赖并加 `typecheck`/`check`；CI 加 desktop job |
| 快捷键 effect 依赖整个 runner 对象 | 拆成 `runActive/runDone/runStopped/dismissRun` 基本值 |
| 双页常驻后标题栏重复激活窗口装饰 | `window-chrome.ts` 模块级激活缓存（失败可重试），`window-title-bar.tsx` 去掉实例级 ref |

### 9.2 部分修 / 有意保留

- 运行仍是定时器模拟：`resolveOutcome` 是演示策略（数据未发布 = 失败、不可执行 = 跳过，见 `demoRunOutcome`）。演示数据里只有 `auth.login.lockout` 一条 `missing`，选中它即可触发"失败 / 失败中止"链路；默认批量只勾可执行用例时仍是全通过。
- `CASE_TOTALS` 仍为 128，未从 12 条演示用例派生：与"第 1 页 / 共 128"的演示叙事绑定，需要先做分页或全量数据。
- 表格只把行改成 roving tabindex + `aria-current`，未做完整 grid 语义（每行仍有复选框与操作按钮两个 Tab 停靠点）。
- 环境/数据配置只写入运行记录、不参与模拟结果，批量对话框已用文案说明。
- 运行进度只播报开始/结束/中止，不逐条播报（避免 200ms 计时和 `concurrency > 1` 时刷屏）；`RunChip` 补了 `aria-label` 供逐个查询。
- 全屏时标题栏被卸载、AI 触发按钮不存在，关闭面板无法把焦点还回去（已用 `aria-controls` 回退覆盖重挂载场景）；这是已知限制，等标题栏常驻后再补。

### 9.3 未做（沿用本文建议）

- 页面骨架抽取（`useListDetailPage` / `ListPageShell` / `FilterBar` / `ModuleTree` / `DetailSheet` / `AiPanel`）。
- `catalog-page.css` 收口（3,734 行、`!important`、hex、`--cat-*` 与语义 token 合并）。
- 真实 sidecar service 层、运行中心页面、catalog 契约对齐 `docs/sme-test-data-solution.md`。
- 前端测试基建（vitest/jsdom 未安装，需联网加 devDependencies）。
- `browser-extension` 缺失文件；8.4 中除标签筛选/焦点/状态文案外的低优先级问题。

### 9.4 验证记录

| 检查 | 结果 |
|---|---|
| `npm run typecheck`（strict） | 0 error |
| `npm run lint` | 0 error / 6 warning（均为 shadcn `only-export-components`；删模板后比审视前少 3 条） |
| `npm run build` | 成功；CSS 183.59 → 148.35 kB，JS 618.54 → 631.90 kB（仍 >500 kB 告警） |
| ID 规则 | `User.Create→user.create`、`../x→x`、`a..b→a.b`、`NUL→case.nul`、超长截断 80、中文名 → 稳定 `case.<hash>`、重复 → error、目录穿越被过滤 |
| 草稿工厂 | 返回 `{ item, error }`；空名/重复 ID 有错误；模板决定 runtime（flow→E2E、2 步） |
| YAML 样本 | 标量按需引号、`#username / #password` 保留、空数组 `[]`、`\t`/`\u0085`/`\u2028` 转义 |
| 运行条渲染 | SSR 渲染校验 active/done/有失败/中止/停止 五种文案与图标语义 |
| CI YAML | `yaml.safe_load` 通过，desktop job 与独立 `working-directory` 正确 |
| 浏览器/Tauri 交互 | 未执行（本机无 GUI 自动化），需人工走查 |

人工走查清单：

1. 新建草稿 → 切到数据目录 → 切回：草稿、选中行、筛选仍在。
2. 运行中切页再回：运行条与进度继续，不重置。
3. 暗色主题勾选框：选中为深底浅勾。
4. 中文输入法在 AI 输入框按回车选词：不发送。
5. 批量执行选"遇到失败即停止" + 并发 2：运行条按批推进，失败后出现"执行中止"。
6. 键盘：模块树 `↑↓←→ Home End`、详情 tab 左右键、AI 面板 `Esc` 关闭后焦点回到标题栏按钮。

### 9.5 独立复核后的补修（第二轮）

按独立复核（只读）结论修复，未发现 P1；以下每条都可定位：

| 复核问题 | 修法 |
|---|---|
| 详情 Sheet 走 Radix Portal，不随 `active` 关闭，切页后遮罩残留 | 两个详情 Sheet、`SettingsSheet`、新建/批量对话框的 `open` 都加 `active`；`openDataCatalog` 切页前先 `setDetailOpen(false)` |
| 从 AI 面板打开的用例不在 `visibleCases` → 详情 `0 / N`、翻页全禁、关闭丢焦点 | 新增 `navigationCases`：活动用例不在可见列表时退回全量（同排序）；`focusRow` 未命中退回搜索框 |
| 默认策略下有失败仍显示绿色"执行完成" | 运行条新增 `warn` 态与"执行完成：有失败"标题；`onFinish` 在有失败时用 warning toast |
| 手动停止后 chips 与快照口径不一致 | 停止时把未完成用例统一记为 `skipped`，`finished = total`，保证 `finished = passed+failed+skipped` |
| `failed` 分支在演示数据下不可达 | 抽出 `demoRunOutcome`（数据缺失优先判失败）供页面与批量对话框共用；对话框同步展示"失败或跳过"数量 |
| 树 roving 停靠点可能指向被折叠/过滤掉的行 | `renderedPaths` / `renderedKeys` 兜底回退到"全部"；树行补 `aria-level` |
| 表格 roving 只跟 `activeId` 不跟焦点 | 两个表格增加 `focusedId`（`onFocus` 同步），停靠点 = 焦点行 → 详情行 → 首行 |
| 源码页空行高度 0 导致行号错位 | `tokenizeYamlLine` 对空行返回 `[]`，渲染走 `" "` 分支保留行高 |
| YAML 双引号标量保留 DEL/C1/NEL/U+2028 | `yamlQuote` 逐字符转义：`\t\n\r`、0x85、U+2028/2029 转义，其余控制字符丢弃 |
| ID 可能撞 Windows 保留设备名 / 无长度上限 | `normalizeCaseId` 加 `case.` 前缀规避 `con/nul/com1…`，长度上限 80 |
| `createDraftCase` 不消费 `check.error`、空名可建 | 改为返回 `{ item, error }`，页面按错误 toast；runtime 由模板唯一决定 |
| `rangeLabel` 模块 + tab 时分母忽略 tab | 模块与 tab 同时收窄时直接用可见数 |
| `begin()` 返回值被忽略 | 批量/单条执行按返回值决定是否关闭对话框并提示"已有执行中的任务" |
| `concurrency` 为 NaN 时状态机永久 active | `Number.isFinite` + 取整兜底；空批次时直接收尾 |
| 运行进度对读屏不可见 | `RunChip` 增加 `aria-label`；开始/结束/中止继续由 strip 的 `role="status"` 播报 |
| 两个常驻 `SidebarProvider` 同时注册 Ctrl+B，会切换隐藏页侧栏 | `SidebarProvider` 新增 `enabled`（两个页面传 `active`）；隐藏页不注册快捷键、移动端 Sheet 不渲染 |
| 数据目录页缺 `Ctrl+,`，且 `/`、`Ctrl+K` 未避开设置弹层 | 补 `,` 分支；三个快捷键都检查 `settingsOpen`，并在入口处跳过 `isComposing` / `defaultPrevented` |
| catalog 树 `data-tree-key` 与数据集 id 同名（user/order…） | key 加命名空间 `domain:` / `dataset:`，左右键按前缀判断类型；`activeKey`/`focusKey`/渲染集合同步 |
| 跨数据域依赖打开后详情索引 -1、关闭丢焦点 | `onOpenDependency` 同步 `applyFilters({tab:"all",domain,dataset})`；`focusRow` 查不到行时退回搜索框 |
| `useFocusReturn` 在触发按钮被卸载/全屏时失效 | 关闭时检查 `isConnected`，失效则回退查 `[aria-controls=<panelId>]`；首次挂载不归还焦点（修掉启动时抢 AI 按钮/tooltip 的回归）；body/documentElement 不算触发元素 |
| 跨数据域依赖打开后详情索引 -1、关闭丢焦点 | 详情翻页改用 `navigationDatasets`（活动项不在可见列表时回退全量同排序），不再改动用户筛选；`focusRow` 查不到行时退回搜索框 |
| 移动端隐藏页的 `openMobile` 未重置，返回时 Sheet 自动重开 | `SidebarProvider` 在 `enabled=false` 时于渲染期重置 `openMobile` |
| 输入法组合期间按 Esc 会关闭 AI 面板 | 两个面板的 Esc 处理都先判 `isComposing`；页面级 Esc 也跳过组合态 |
| 侧栏引擎卡"已连接 · v0.4.2"与状态栏"未连接"矛盾 | 卡片改为 `未连接 · 演示数据`（灰色 `cat-pulse.off`），动作文案同步 |
| 切页后焦点落到 body | 两页 `active` 由 false→true 时聚焦搜索框（首次挂载不抢焦点） |
| README 标题栏示例 `controls` 指向已删除的 `ai-side-panel` | 改为 `catalog-ai-panel` |
