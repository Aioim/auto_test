# 用例 / 测试数据「重新加载」设计

> **历史方案，已被 [workspace-data-layer.md](workspace-data-layer.md) 取代。**
> 当前实现不再有整包 `reload_snapshot` 或编译期数据快照；保留本文用于追溯设计取舍。
>
> 适用：`desktop/` 用例管理页、测试数据页
> 文档版本：v1.1 / 2026-12-08
> 状态：已废弃（由文件服务 + 文件监听 + 语义 provider 取代）

---

## 0. 结论摘要

| 维度 | 决定 |
| --- | --- |
| 触发方式 | **手动刷新为主**（页头「刷新」按钮 + `Ctrl+Shift+R`），**自动刷新为辅**（窗口重新获得焦点且快照过期 > 60s、无未落盘草稿时静默执行）。不做定时轮询。 |
| 刷新范围 | **一次整包、原子替换**：用例索引 + 用例源码 + 测试数据 group/参数/绑定/校验 + YAML 全文 + Git 文件快照 + 运行记录（Allure 聚合）+ 元信息。关联关系（用例↔YAML group、用例↔源码行号、文件↔Git）在同一次事务内重建。 |
| 状态提示 | 五态：`idle / refreshing / success / stale / error`。刷新期间**保留旧数据不卸载**（不闪白），按钮转 spinner，页头 1px 进度条，快照 chip 显示「更新中」。成功 toast 摘要；无变化提示「已是最新」。 |
| 失败处理 | **旧数据继续可读，version 不变**。页头错误条给出失败阶段 + 原因 + 「重试」；`E_IO / E_TIMEOUT` 自动重试 3 次（300 / 900 / 2700ms），`E_PARSE / E_SCHEMA` 不自动重试。 |

一句话：**刷新是一次只读的全量重建，成功才提交，失败不动现场。**

---

## 1. 触发方式

### 1.1 入口清单

| 入口 | 行为 | 说明 |
| --- | --- | --- |
| 页头工具栏「刷新」按钮（用例页、数据页同位置：工具栏最右） | 全量刷新 | 主入口。图标 `RefreshCwIcon`，文案「刷新」，`title="重新加载用例与测试数据（Ctrl+Shift+R）"` |
| `Ctrl+Shift+R` | 全量刷新 | 只在当前页可见时生效（沿用 `active` 判断），避免与其他页抢键 |
| 窗口 `focus` / `visibilitychange` | 条件静默刷新 | 快照 `generatedAt` 距现在 > 60s，且无未落盘草稿、无进行中的刷新 |
| 应用启动 | 首次加载 | 与刷新共用同一加载器，但走骨架屏而不是「刷新中」 |

### 1.2 明确不做

- **不做定时轮询**：快照是全量只读，轮询只带来无效 IO，还会打断筛选/选中态。
- **不做文件监听**（`notify` / `chokidar`）：留给 sidecar 落地后再加；当前无进程可监听。
- **刷新中再次点击不排队、不取消**：按钮 `disabled` + `aria-busy`，重复点击直接忽略（扫描幂等，取消收益低于复杂度）。超过 8s 走超时。

### 1.3 自动刷新的静默语义

自动刷新**不出现** loading 遮罩、不弹成功 toast，只做两件事：

1. 快照 chip 的时间/计数更新；
2. 内容确实变化时，在 chip 上闪一次「已更新 · +3 / -1」小徽标（3s 后消失）。

理由：用户没主动操作，弹 toast 会打断阅读；但数据变了必须留痕。

---

## 2. 刷新范围（一次原子替换）

### 2.1 数据域与字段

| # | 域 | 字段 | 来源（当前生成文件） |
| --- | --- | --- | --- |
| 1 | 用例元信息 | `generatedAt / env / fileCount / caseCount / pytest / command / hasRun` | `cases/data/case-index.ts` → `CASE_INDEX_META` |
| 2 | 用例行 | `id / file / line / defLine / className / func / param / title / doc / markers / feature / story / severity / skip / data / fixtures / decorators / signature / lastRun` | 同上 → `CASE_ROWS` |
| 3 | 用例源码 | 每个被引用文件的全文 + 每条用例的 `[startLine, endLine]` | `cases/data/case-sources.ts` |
| 4 | 测试数据 group | `id / file / path / group / position / form / desc / rows / fields / bindings / issues / sources` | `catalog/data/test-data-index.ts` |
| 5 | YAML 全文 | `Record<file, source>` | `catalog/data/file-sources.ts` |
| 6 | Git 快照 | `GitRepoMeta` + `Record<path, GitFileState>`（`lifecycle / tracked / merged / dirty / staged / status / head / remote / history`） | `git/data/git-index.ts` |
| 7 | 运行记录 | `RunIndex { generatedAt, source, repo, runs[], notes }`，`Run` 含 totals / suites / cases / artifacts | `runs/data/run-index.ts`（`export_run_index.py` 聚合 `output/allure-results`） |
| 8 | 派生层 | `suite / asset / description / paramTotal / skipInfo / displayTitle / git / order` | `createCaseIndex()` 纯函数，**输入换了就整批重算**，不缓存 |

> 3 必须与 2 同批。源码与索引不同批会让代码面板高亮整段错位——这是当前生成脚本里已经写明的约束（"不要绕过 `--run` 单独刷新源码"），刷新机制不能破坏它。

### 2.2 关联关系（刷新后必须自洽）

| 关联 | 一侧 | 另一侧 | 不一致时的处理 |
| --- | --- | --- | --- |
| 用例 ↔ 测试数据 | `CaseRow.data = {file, group, fields}` | `DataGroup.bindings[] = {testFile, className, testName, markerLine, params, fixtures}` | 找不到 group → 该用例的 `data` 置 `null`，详情标「孤儿绑定」，数据页产生 `unknown-group` issue；**不静默丢弃** |
| 用例 ↔ 源码 | `CaseRow.line` + `case-sources` 行号区间 | 同批源码文本 | 区间越界 → 该用例源码面板显示「源码与索引不同批」错误态，不渲染错误行号 |
| 文件 ↔ Git | `repoPathOfCase(file)` / YAML `path` | `GIT_INDEX.files[path]` | 未收录 → `git: null`，筛选「未提交」不含它（与现状一致） |
| 数据文件 ↔ Git | `DataGroup.git` | `GIT_INDEX.files[engine/test_data/...]` | 同上 |

### 2.3 刷新后保留 / 重置的 UI 状态

| 状态 | 处理 |
| --- | --- |
| 筛选条件（tab / quick / q / scope / markers / skipKinds / bound / git） | **保留** |
| 排序、模块树展开、分栏宽度（localStorage） | **保留** |
| 当前选中用例 / group | id 仍存在 → 保留；已消失 → 回退到当前筛选结果首条 + toast「原选中项已不存在」 |
| 勾选集合 | 丢弃已消失 id，保留仍存在的；若全部消失则清空并关闭批量条 |
| 分页 | 当前页越界 → 收敛到最后一页 |
| 数据页未落盘草稿（`draft: true`） | **不覆盖**；若草稿所属文件内容已变 → 保留草稿并提示「文件已在磁盘变更，草稿未同步」 |
| 滚动位置 | 列表保留；若选中项变化则滚到新选中行 |

---

## 3. 加载过程中的状态提示

### 3.1 状态机

```
idle ──refresh()──▶ refreshing ──ok(有变化)──▶ success ──(60s)──▶ stale
                        │                     └─ok(无变化)──▶ idle(提示"已是最新")
                        └──fail──▶ error ──retry──▶ refreshing
```

| 状态 | 触发 | 视觉 |
| --- | --- | --- |
| `idle` | 初始且已有快照 | 常态；chip 显示「索引快照 · 12-06 19:17」 |
| `refreshing` | 点击刷新 / 自动刷新 / 重试 | 按钮：图标旋转 + 文案「刷新中」+ `disabled`；页头下方 1px 不确定进度条；chip 文案「更新中…」；列表容器 `aria-busy="true"`，**旧数据保持可见可滚** |
| `success` | 成功且有变化 | toast「已刷新 · 539 条用例 / 43 文件」；chip 时间更新；变化徽标 |
| `stale` | 快照 `generatedAt` 超过 60s | chip 加一个淡黄点（仅提示，不阻塞） |
| `error` | 任一阶段失败 | 页头下方错误条（见 4.1）；旧数据不变 |

### 3.2 首次加载（无旧数据）

不用 spinner，用骨架：表格区 8 行灰色占位条 + 左侧树 6 个占位节点 + 右侧详情 3 个占位块，`aria-live="polite"` 播报「正在加载用例索引」。

### 3.3 文案规范

- 成功有变化：`已刷新 · {caseCount} 条用例 / {fileCount} 文件`
- 成功无变化：`已是最新 · 无变更`
- 数据页成功：`已刷新 · {fileCount} 文件 / {groupCount} 组 / {rowCount} 参数`
- 刷新中：`刷新中…`（按钮内），`更新中…`（chip）

---

## 4. 加载失败：错误处理与重试

### 4.1 错误分类与用户可见信息

| code | 触发 | 文案（错误条主行 + 次行） | 自动重试 |
| --- | --- | --- | --- |
| `E_NO_PROVIDER` | 打包态无数据通道 | 「当前为内置快照，无法重新加载」/「需重新生成索引后重启应用」+「复制生成命令」 | 否 |
| `E_IO` | 读文件 / 目录失败 | 「读取失败：{path}」/「{errno 描述}」 | 是（3 次） |
| `E_PARSE` | YAML / JSON 解析失败 | 「{file} 解析失败」/「第 {line} 行：{reason}」 | 否 |
| `E_SCHEMA` | 字段缺失 / 类型不符 | 「索引结构不兼容」/「{字段路径} 缺失或类型不符」 | 否 |
| `E_TIMEOUT` | 单次 > 8s | 「扫描超时（> 8s）」/「可缩小范围或检查仓库体积」 | 是（3 次） |
| `E_BUSY` | 已有刷新在跑 | 不提示（忽略） | — |

错误条形态：页头下方整宽、`role="alert"`、左边 3px 危险色条、右侧「重试」+「关闭」。**不自动消失**，直到刷新成功或用户关闭。

### 4.2 重试策略

- 自动重试：仅 `E_IO / E_TIMEOUT`，指数退避 `300ms / 900ms / 2700ms`，共 3 次；重试期间按钮显示「重试中 (2/3)」。
- 手动重试：无次数限制；每次手动重试重置自动计数。
- `E_PARSE / E_SCHEMA` 不自动重试——数据本身有问题，重试只会重复失败，应直接引导用户去修 YAML / 重新生成索引。
- 手动重试成功后清空错误条。

### 4.3 原子性与一致性

- 加载顺序：读取 → 解析 → 结构校验 → 关联校验 → **一次性提交**（`setState` 一个 `Snapshot` 对象）。
- 任一步失败：`version` 不变，内存里仍是上一份完整快照；**绝不出现"用例更新了但 YAML 没更新"的中间态**。
- 校验失败清单（关联校验）不阻断提交，但会计入 `warnings`，在数据页 issue 面板可见。

### 4.4 可观测性

- 失败写 `console.error("[snapshot] stage=parse file=... ", err)`。
- 错误条可展开「详情」：阶段、耗时、版本号、错误堆栈首行（仅开发态 `import.meta.env.DEV`）。

---

## 5. 数据通道契约（阻塞项）

### 5.1 现状

页面数据 100% 编译进 bundle；运行时通道已落地为 Tauri 命令 `reload_snapshot`
（`src-tauri/src/snapshot.rs`），sidecar 也提供同契约的 `snapshot.reload`
（`desktop/sidecar`，见 [sidecar-protocol.md](sidecar-protocol.md)）。当前页面仍走
Rust 命令，二者返回同一个 `Snapshot` 形状。

### 5.2 契约

```ts
type ReloadScope = "all" | "cases" | "data"

interface Snapshot {
  version: string          // 内容 hash，用于判定"是否有变化"
  generatedAt: string      // ISO8601
  cases: { meta: CaseIndexMeta; rows: CaseRow[]; sources: Record<string, string> }
  data:  { groups: RawGroup[]; files: Record<string, string> }
  git:   { repo: GitRepoMeta; files: Record<string, GitFileState> }
  runs:  RunIndex           // Allure 结果的只读聚合（运行中心）
  warnings: DataIssue[]
}

reloadSnapshot(scope: ReloadScope): Promise<Snapshot>
```

实现优先级：

1. **Tauri command** `reload_snapshot`（已实现，页面当前使用）：Rust 侧扫描 `engine/tests`、`engine/test_data`，复用 `export_case_index.py` / `export_git_status.py` 的解析逻辑（或直接调用 `engine/.venv` 的 Python），返回 JSON。
2. **Sidecar** `snapshot.reload`（已实现）：同契约；适合把项目/运行/Git 都收拢到一个 JSON-RPC 进程后切换。
3. **本地 HTTP** `GET /snapshot?since=<version>`：dev 模式下由 Vite 插件或独立 sidecar 提供（未实现）。
4. **Bundled**（纯浏览器预览 / 无 Python）：返回内置快照，`version` 恒定 → 刷新结果恒为「已是最新」；打包态点击刷新报 `E_NO_PROVIDER`。

`scope` 默认 `all`。`cases` / `data` 仅作为通道层能力预留，**页面只发 `all`**——两者有绑定关系，单独刷一侧必然不一致。

---

## 6. 验收标准

1. 点击刷新：旧列表不消失、不闪白，按钮进入 busy，≤ 8s 内完成或给出错误条。
2. 改 `engine/tests/**/test_*.py`（增删用例、改行号）→ 刷新 → 列表条数、模块树计数、代码面板行号与高亮**同批变化**，无错位。
3. 改 `engine/test_data/test_cases/*.yaml`（增删 group / 参数行）→ 刷新 → 数据页 group 数、参数行数、YAML 源码面板、用例详情「测试数据」卡片**同时**更新。
4. 删除被用例引用的 group → 刷新 → 用例详情显示「孤儿绑定」，数据页出现 `unknown-group` issue，**不出现空白卡片**。
5. 断开 provider / 制造 `E_IO` → 刷新 → 错误条 + 「重试」，旧数据仍可筛选、可看源码。
6. 刷新中连续点击 5 次 → 只产生 1 次请求，无重复 toast。
7. 刷新后筛选条件、排序、分栏宽度、仍存在的选中项全部保留。
8. 自动刷新：切走 2 分钟再切回 → 静默更新 chip 时间，不弹 toast；有变化时 chip 出现变化徽标。
9. 数据页存在未落盘草稿时切回窗口 → 不触发自动刷新（避免草稿与磁盘内容冲突）。

---

## 7. 代码落点

| 文件 | 改动 |
| --- | --- |
| `desktop/src/features/snapshot/provider.ts`（新增） | `reloadSnapshot()`、`SnapshotError`（含 code/stage/path）、bundled 兜底实现 |
| `desktop/src/features/snapshot/use-snapshot.ts`（新增） | 状态机 hook：`{ status, snapshot, error, reload, retryCount }`；自动刷新条件判断 |
| `desktop/src/features/cases/case-management-page.tsx` | `useState(() => createCaseIndex())` → 改为消费 hook 的 snapshot；选中/勾选 id 的对账逻辑；错误条 |
| `desktop/src/features/catalog/catalog-page.tsx` | 同上；草稿与自动刷新的互斥判断 |
| `desktop/src/features/cases/components/case-page-head.tsx` | `CasePageHead` 增加 `onReload / reloading`；`CaseSnapshotChip` 增加 `stale` / `refreshing` 视觉 |
| `desktop/src/features/catalog/components/data-page-head.tsx` | 同上（`DataSnapshotChip`） |
| `desktop/src/features/cases/components/case-toolbar.tsx`、`catalog/components/data-toolbar.tsx` | 工具栏最右放刷新按钮 |
| `desktop/src-tauri/src/lib.rs` | 新增 `reload_snapshot` command（通道落地阶段） |

复用而非新写：`createCaseIndex()`、`createTestDataIndex()`、`analyzeGroup()` 保持纯函数签名不变，只是把「模块常量」换成「入参快照」，派生逻辑一行不改。

---

## 8. 风险与取舍

| 风险 | 影响 | 取舍 |
| --- | --- | --- |
| 全量扫描 539 用例 + 43 文件源码 | 单次刷新 0.5–2s | 可接受；不做增量，增量的一致性成本高于收益 |
| 无 provider 时按钮形同虚设 | 用户困惑 | 打包态按钮直接报 `E_NO_PROVIDER` 并给生成命令，不假装成功 |
| 自动刷新打断草稿 | 数据丢失 | 有草稿即不自动刷新（硬条件） |
| 刷新后选中项消失 | 上下文丢失 | 回退首条 + toast 说明，不静默跳转 |
| 关联校验失败但已提交 | 页面出现孤儿绑定 | 允许提交并标警告，比"整页报错"更可用 |
