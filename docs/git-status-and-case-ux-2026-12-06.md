# Git 状态与用例 / 测试数据列表详情优化

- 日期：2026-12-06
- 范围：`desktop/src/features/{cases,catalog,git}`、`engine/scripts/export_git_status.py`
- 关联：`docs/git-backed-case-management.md`、`docs/case-page-review-2026-12-06.md`、`docs/test-data-page-review-2026-12-06.md`

## 1. 事实核对

### 1.1 当前仓库状态

| 事实 | 值 |
|---|---|
| 分支 / HEAD | `main` / `8514824` |
| 上游 | `origin/main` |
| HEAD 与 origin/main | 领先 2 个提交，落后 0 |
| `git ls-files engine` | 0 |
| `git ls-files desktop` | 0 |
| 资产 | 43 个 `test_*.py` / 539 条 pytest 用例（含新增的 Git 状态单测）；4 个 YAML / 9 个 group |

结论：`engine/` 与 `desktop/` 尚未入库，Git 状态功能会把 539 条用例、9 个数据组全部标成“未提交”。这是迁移未提交的真实结果。提交迁移后重新生成快照即可看到“已提交 / 已合入”。

### 1.2 被清理的假数据

`desktop/src/features/catalog/data/test-data-index.ts` 原先手写了 `FILE_META.updated / commit / history`；其中 8 个 commit 哈希在仓库里全部不存在。测试数据页还有“切换分支”“重新扫描”两个只弹 toast 的假入口。本轮已删除，改为真实 Git 快照与只读信息。

## 2. 设计方案

### 2.1 原则

1. **Git 是唯一事实来源**：不新增手工“是否提交/是否合入”字段，避免漂移。
2. **只读快照**：`export_git_status.py` 读取本地 Git，生成 `git-index.ts`；页面消费快照并显示生成时间。
3. **文件粒度**：同一文件内的多条用例、多个 group 共享状态；页面明确说明。
4. **不做假动作**：新增按钮只做应用筛选、复制命令、打开详情这类真事。
5. **合入口径**：文件内容已出现在远端默认分支；本轮不接 PR 评审状态。

### 2.2 状态模型

| lifecycle | 判定 | 列表文案 | 归类 |
|---|---|---|---|
| `merged` | 工作区干净，HEAD 与远端默认分支同名文件 blob 相同 | 已合入 | 已合入 |
| `committed` | 已在 HEAD，但远端没有或内容不同 | 待合并 | 待合并 |
| `staged` | 暂存区与 HEAD 不同 | 已暂存 | 未提交 |
| `modified` | 工作区与暂存区不同 | 有改动 | 未提交 |
| `untracked` | 不在索引、文件存在、未被忽略 | 未提交 | 未提交 |
| `deleted` | HEAD 有、工作区没有 | 已删除 | 未提交 |
| `ignored` | 被 `.gitignore` 匹配 | 已忽略 | 已忽略 |
| `conflict` | 合并冲突 | 有冲突 | 未提交 |
| `missing` / `unavailable` | 文件缺失 / Git 不可用 | 文件缺失 / Git 不可用 | 不参与筛选 |

`merged` 是独立布尔值：一个文件可以“已合入，但工作区有未提交改动”。因此 Git 筛选是四个独立维度（已合入 / 待合并 / 未提交 / 已忽略），同一文件可以同时命中“已合入”和“未提交”。

### 2.3 列表与详情

**用例列表**

- 新增 Git 列：状态徽标 + 短 commit；未提交时只显示“未提交”。
- 筛选 Popover 增加 Git 状态区块；页头 chip 提供“只看未提交”。
- 新增排序“最近提交”；搜索包含最近提交作者/说明。
- 模块树文件节点增加未提交圆点。
- “已合入”筛选为空时，空态解释 `engine/` 可能尚未提交，并提供“查看未提交”。

**用例详情**

- 头部增加 Git 状态徽标。
- 概览增加 Git 状态区块：仓库/分支、仓库路径、最近提交、提交人/时间、是否合入、工作区是否干净。
- 新增“历史”tab：文件级提交历史（最多 10 条），未提交时明确空态。
- 数据 tab 显示绑定 YAML 文件的 Git 状态。

**测试数据页**

- 删除假 `updated / commit / history` 与假分支/假重新扫描。
- “更新”列改为 Git 列。
- 工具栏增加 Git 筛选；页头增加 Git chip。
- 文件树增加未提交圆点。
- 详情概览增加 Git 区块；历史 tab 使用真实提交；引用测试卡片显示测试文件的 Git 状态。
- `DataGroup.path` 统一为含 `engine/` 前缀的仓库相对路径。

### 2.4 本轮不做

- 实时 Git 刷新（需要 Tauri command / sidecar）。
- PR/MR 评审状态（需要 GitHub/GitLab API）。
- 逐用例 git blame / 负责人列。
- 用例依赖数据健康告警（等数据索引自动化）。
- 手工覆盖 Git 状态。

## 3. 生成脚本

```powershell
cd engine
.venv\Scripts\python scripts\export_git_status.py
```

- 读取：`git status --porcelain=v2 --branch -z`、`ls-files`、`ls-tree`、`log --follow`、`merge-base`。
- 默认资产：`engine/tests/**/test_*.py`、`engine/test_data/test_cases/**/*.yaml`。
- 同时把 HEAD 中已删除的资产纳入，保证“已删除”可见。
- 没有远端时 `remoteRef = null`，不会把本地 `main` 当已合入。
- Git 不可用/不是仓库时写 `available: false` 的兜底快照，页面不崩溃；`--strict` 可用于 CI 阻断。
- 输出路径：`desktop/src/features/git/data/git-index.ts`。

## 4. 验证

```powershell
cd engine
.venv\Scripts\python -m pytest tests/unit/test_export_git_status.py -q
.venv\Scripts\python -m ruff check scripts/export_git_status.py tests/unit/test_export_git_status.py
.venv\Scripts\python -m ruff format --check scripts/export_git_status.py tests/unit/test_export_git_status.py
.venv\Scripts\python scripts\export_git_status.py

cd ..\desktop
npm run check
```

当前仓库生成结果：

```text
repo=auto_test branch=main ahead=2 behind=0 files=47 merged=0 committed=0 unsubmitted=47 ignored=0
```

页面走查：

- 用例页 Git chip：`main +2 · 未提交 N`；Git 列全部“未提交”；筛选“已合入”为空且给出解释。
- 用例详情：Git 概览、历史 tab、绑定 YAML 的 Git 状态。
- 测试数据页：Git 列全部“未提交”；无假分支/假重新扫描；引用测试显示测试文件 Git 状态。
- 窄窗口：Git 列保留到 1050px（用例页始终保留）；无横向溢出。
- 控制台无错误。

## 5. 后续

1. 接入 Tauri command / sidecar 做实时 Git 刷新，同时保留快照兜底。
2. 接 GitHub/GitLab API 表达 PR 评审与合并状态。
3. 数据索引由 sidecar 扫描 YAML 生成后，再给用例列表加“依赖数据健康”告警。
4. 需要精确到单条用例时，用 `git blame` 的行级作者/时间补充负责人维度。

## 6. 第二轮：从“看得到”到“用得上”

第一轮解决“有没有 Git 状态”；第二轮把状态变成可操作入口，并清掉测试数据页剩余的假动作。

### 6.1 Git 计数可点击、跟随当前筛选

- 页头 Git chip 的四个计数块改成按钮：点击直接切换“已合入 / 待合并 / 未提交 / 已忽略”筛选，再点取消；选中态与工具栏一致。
- 计数不再固定为全量：先按“除 Git 外”的搜索、tab、目录、标记、绑定、环境等条件过滤，再统计各 Git 维度。这样：
  - 勾选 Git 筛选时数字不会跳；
  - 搜索 `login` 后 chip 会从 539 变成当前范围的 44；
  - chip 的“共 N 条用例”与列表当前范围一致。
- 用例页与测试数据页共享同一套 `GitRepoChip`；数据页工具栏也改为消费页面传入的同一份计数，避免页头 / 工具栏两套数字。
- “只看未提交”保留当前搜索与范围，不再重置全部筛选；空态动作同理。
- 四种 Git 筛选都补了空态解释，不再只有“已合入”一种。

### 6.2 快照新鲜度

- chip 触发器和弹层显示相对时间（`刚刚` / `1 小时前` / `3 天前`）。
- 超过 7 天时 chip 出现黄色小圆点，弹层提示重新生成；不改写任何状态。
- 详情里的“Git 快照”也带相对时间，避免把旧快照当成实时状态。

### 6.3 详情里的 Git 可执行动作

- Git 概览增加“远端提交”行：显示远端默认分支最后一次改该文件的 commit，可复制 SHA。
- 最近提交 / 远端提交 / 历史列表都提供复制 commit SHA。
- 概览与历史提供“复制 git log”命令：`git log --follow -n 20 -- "<repo path>"`，在仓库根执行即可看到完整历史。
- 远端分支统一显示为 `origin/main`，不再显示 `refs/remotes/origin/main`。

### 6.4 测试数据页去掉最后几个假动作

| 原交互 | 现在 |
|---|---|
| “查看校验报告”只弹 toast | 真正切到“有校验问题”tab，并提示数量 |
| “导出索引”只弹“原型” | 复制当前可见数据组的索引 JSON（group / 字段 / 绑定 / Git 状态，不含参数值） |
| 行菜单“在编辑器中打开”只弹 toast | 改为“复制文件路径”，并新增“复制 git log 命令” |
| 详情“更多”只弹 toast | 真正的下拉菜单：复制 `file#group`、文件路径、`git log`、关闭详情 |
| 校验后页脚永久显示“刚刚校验” | 显示本地时间 `校验 12-06 17:40 · Git 快照 12-06 16:14` |

### 6.5 第二轮验证

```powershell
cd desktop
npm run typecheck
npm run lint      # 0 error；仍是 7 条既有 warning
npm run build
```

无头 Edge 走查（1440×900）：

- chip 弹层四个计数可点击；“已合入”空态 → “查看未提交”后列表恢复 100 条/页。
- 搜索 `login` 后 chip 从 `未提交 539` 变为 `未提交 44`，表格 44 行，两者一致。
- 用例详情 Git 区块、历史 tab 正常；历史为空时明确说明文件未提交。
- 数据页 chip `未提交 9`；校验后页脚同时保留校验时间与 Git 快照时间。
- “查看校验报告”切到有校验问题 tab，7 个数据组。
- 数据详情“更多”菜单、行菜单“复制文件路径”均可用。
- 1024 / 1180 / 1320 宽度无横向溢出，控制台无错误。

