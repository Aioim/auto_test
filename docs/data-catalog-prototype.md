# 数据目录页面原型

> **已被 v2 取代（2026-12）**：本文描述的是「数据库数据集目录」原型（`catalog.yaml` + 基线 manifest + 漂移）。当前实现已按 [测试数据页审视意见 §7](test-data-page-review-2026-12-06.md) 改为 YAML 数据组索引（文件 → group → 参数行，保留 beta / alpha / prod 数据来源）。本文保留作为历史设计参考。

> 目标：把 Git 中的 `test_data/catalog.yaml`、基线 manifest、漂移报告，呈现成“可浏览、可筛选、可核对版本/环境绑定、可追溯引用用例”的数据目录；客户端只读索引 + 创建草稿，数据刷新/检查/清理仍由 CLI/CI 执行。
>
> 预览：[高保真 HTML](data-catalog-prototype.html) · [默认页面](data-catalog-prototype.png) · [详情](data-catalog-detail.png) · [契约](data-catalog-contract.png) · [漂移](data-catalog-drift.png) · [筛选](data-catalog-filter.png) · [结构树](data-catalog-domain.png) · [AI 助手](data-catalog-ai.png) · [staging](data-catalog-staging.png) · [新建数据集](data-catalog-new.png)
>
> 关联：[用例管理原型](case-management-prototype.md) · [测试数据管理设计](test-data-management-design.md) · [测试数据 DB 方案](test-data-db-strategy.md) · [轻量方案](sme-test-data-solution.md)
>
> **布局说明（2026-12）**：Python 工程位于 `engine/`。本文的 `test_data/...` 若指本仓库实际路径，应为 `engine/test_data/...`；展示层可省略 `engine/` 前缀。

![数据目录页面](data-catalog-prototype.png)

---

## 1. 设计目标

| 目标 | 在页面上的体现 |
|---|---|
| Git 是目录事实源 | 数据来自 `engine/test_data/catalog.yaml`；新建只生成草稿，变更走分支 + PR |
| 薄客户端 | 客户端只读目录、基线、漂移和引用关系；不承担数据刷新/清洗/物理删除 |
| 环境可切换 | `beta` / `staging` 切换后，版本、基线日期、状态计数、详情同步变化 |
| 分类治理 | `reference` / `seed` / `fixture` / `flow` / `irreversible` / `artifact` 六类，颜色只落在图标 |
| 基线/漂移可见 | 每条数据显示“一致 / 漂移 / 待发布”，漂移在看板中给出具体差异 |
| 版本可追溯 | 版本列表、当前环境绑定、manifest 入口；“当前”标签跟随环境 |
| PII 可见 | 行内 `PII` 标记、详情 PII 字段列表、PII 快捷筛选 |
| 引用关系 | 详情“使用”页和概览预览列出引用该数据集的用例 |
| 不重复概览 | 不放大 KPI；状态数量就在 tabs 上，列表直接进入首屏 |
| 单机单用户 | 无登录、无租户、无成员/角色；负责人只是用例/数据元数据 |

本页只覆盖“数据目录”；数据刷新、漂移检查、基线发布在正式实现中由 CI/脚本执行，客户端展示结果并支持复制命令/创建草稿。

---

## 2. 信息架构

```
┌────────────────────────────────────────────────────────────────────┐
│ Titlebar：品牌 / 项目 / 全局搜索 / 通知                              │
├──────────┬─────────────────────────────────────────────────────────┤
│ Sidebar  │ Page head：数据目录 / 分支 / 环境 / 同步 / 检查 / 新建    │
│          ├─────────────────────────────────────────────────────────┤
│ 工作台   │ Tabs + 搜索 + 类型 + PII + 排序                         │
│ 用例     │ ┌────────────┬─────────────────────────────────────────┐ │
│ 数据目录 │ │ 数据域     │ 数据集表格                              │ │
│ 基线     │ │ 全部/用户  │ 名称/ID、类型、表/来源、版本、           │ │
│ 运行     │ │ 订单/商品  │ 基线/漂移、负责人、更新                 │ │
│ 清理     │ └────────────┴─────────────────────────────────────────┘ │
│ 设置     │                                                         │
│ 诊断     │                                                         │
├──────────┴─────────────────────────────────────────────────────────┤
│ Statusbar：Sidecar / catalog.yaml / 环境 / 基线 / 版本              │
└────────────────────────────────────────────────────────────────────┘
```

内容区左侧是与用例页同款的结构树：`全部数据集 → 数据域（可折叠）→ 数据集`，节点右侧显示数量与当前环境版本；右侧表格占满剩余宽度。详情按需从右侧滑出，不永久占用表格列。页头的 `AI 助手` 再往右开一块辅助面板：宽屏停靠并挤压表格，窄窗口改为悬浮卡片。

桌面宽度按 1440×1000 设计；1280 宽仍可用。≤1320px 隐藏行内描述，≤1220px 隐藏负责人/最近更新列，保证名称、类型、版本、基线状态完整。

---

## 3. 页面区域

| 区域 | 内容 | 设计理由 |
|---|---|---|
| A 侧栏 | 工作台、用例、数据目录、基线/漂移、运行中心、清理、设置、诊断；最近检查；底部引擎 | 与用例页共用壳；“用例”可直接跳回用例管理 |
| B 页头 | 标题、`main` 分支、环境切换、同步、检查漂移、新建数据集 | 环境是数据目录的第一上下文；动作与标题同一行 |
| C 状态 tabs | 全部 / 基线一致 / 有漂移 / 待发布 | 状态是排障第一入口；数量随环境变化 |
| D 工具栏 | 搜索、类型、PII、排序 | 类型是治理维度；PII 是合规快捷筛选 |
| E 结构树 | `全部数据集` → 用户与权限 / 订单与支付 / 商品与库存 / 配置与字典 / 文件与工件（可折叠）→ 数据集；树内搜索 | 与用例模块树同一套样式和键盘操作；切换节点不挤压表格 |
| F 表格 | 数据集/ID、类型、表/来源、版本、基线/漂移、负责人、最近更新、行菜单 | 一屏回答“是什么、在哪、哪个版本、是否漂移、谁负责” |
| G 侧滑详情 | 状态、类型、ID、路径；概览/契约/版本/使用；检查/发布/报告 | 按需打开，不永久占用表格宽度 |
| H 页脚/状态栏 | 环境、基线版本、检查时间、报告入口、数据集/漂移汇总 | 让基线上下文始终可见 |
| I AI 助手 | 上下文（当前数据集 / 数据域 / 环境）、对话、引用用例、快捷提问、输入框 | 解释漂移、找引用用例、要脱敏建议时不用跳页 |

内容区到壳层边框的内边距统一为 **8px**：标题行、表格卡片到侧栏、标题栏、状态栏与窗口边缘的距离一致，页头与卡片之间的间隙同为 8px；标题左边缘与卡片左边缘对齐，卡片不再因上下留白不同而“悬浮”。

### 3.1 六类数据集

| class | 含义 | 典型数据 | 默认清理 | 基线 |
|---|---|---|---|---|
| `reference` | 只读基础数据 | 字典、权限、角色、配置 | `read_only` | `exact` |
| `seed` | 跨运行复用、可重置 | 测试账号、组织、租户、商品 | `upsert` | `subset` |
| `fixture` | 用例前置、可回退 | 用户、用户档案 | `api_delete` | `shape` |
| `flow` | 用例执行产生 | 订单、库存 | `api_delete` / `cancel` | `shape` |
| `irreversible` | 不可删除、需隔离 | 支付、退款、审计、消息 | `retain_ttl` | `none` |
| `artifact` | 文件/对象产物 | 头像、截图、trace | `prefix_delete` | `none` |

类型徽标采用**中性胶囊 + 彩色图标**，避免六种底色和状态色同时抢注意力；状态色只表达一致/漂移/待发布。

### 3.2 环境与基线

- 页头的 `beta` / `staging` 是同一份目录的两个环境绑定，不是两套数据。
- 切换环境后：表格版本、基线日期、状态计数、页脚、详情、状态栏同步变化。
- `beta` 基线为 `2026.12.05`，`staging` 为 `2026.11.28`；版本通常落后一版。
- 状态定义：
  - **一致**：当前环境版本与基线 manifest 对齐，最近检查通过。
  - **有漂移**：行数、枚举、schema 或校验和与基线不一致。
  - **待发布**：目录里已有新版本，但尚未绑定基线，不能用于运行。
- 页脚始终展示 `环境 · 基线版本 · 最近检查时间`，并提供“查看报告”。

### 3.3 表格

| 列 | 说明 |
|---|---|
| 数据集 | 名称 + `PII` 标记；第二行 ID + 说明 |
| 类型 | 六类之一，彩色图标 + 中性底 |
| 表 / 来源 | `users`、`sys_dict` 或 `s3://...`；过长省略，悬停看全名 |
| 版本 | 当前环境绑定版本，如 `v3` |
| 基线 / 漂移 | 状态徽标 + 第二行：一致显示基线日期；漂移显示差异摘要；待发布显示 `vN 未绑定` |
| 负责人 | 数据/用例元数据，不是登录账号 |
| 最近更新 | 目录版本更新时间 |
| 行菜单 | 查看契约、运行检查、复制 catalog 路径、版本历史、引用用例 |

表格行高 60px，12 条数据集在 1440×1000 下完整铺满；筛选到少量结果时保持 60px，不强行拉伸。

### 3.4 侧滑详情

![数据集详情](data-catalog-detail.png)

- 点击行打开 460px 右侧 `Sheet`；遮罩只覆盖标题栏与状态栏之间。
- 头部：状态徽标、名称、ID、`test_data/catalog.yaml#id`、类型/数据域/表/PII 标签。
- **概览**：说明、类型/表/负责人/当前版本、生命周期（natural key、cleanup、isolation、TTL、写模式、baseline）、基线卡、PII、依赖、引用用例预览。
- **契约**：只读 YAML，行号、语法高亮、复制、`catalog.yaml#id`、UTF-8。
- **版本**：版本列表、当前环境绑定、提交/说明、manifest 入口。
- **使用**：引用该数据集的用例（名称、ID、运行时、binding）。
- 底部：`运行检查` + 状态相关主按钮（查看基线报告 / 查看漂移报告 / 发布基线）。
- 上一条/下一条在当前筛选结果内切换，保留当前详情 tab。

![契约视图](data-catalog-contract.png)

### 3.5 漂移

![漂移详情](data-catalog-drift.png)

- 漂移详情用红色基线卡 + 差异列表展示，不把差异藏进日志。
- 示例：`sys_dict` 缺少 `order_status: REFUNDING`、多出 `payment_status: CLOSED`；`inventory` 行数 +4.2%；`orders` 新增 `channel` 列。
- 列表状态列同步显示差异摘要（如“2 个枚举缺失”“行数 +4.2%”），不用打开详情就能判断严重程度。
- `运行检查` 会刷新“最近检查”时间；`发布基线` 会把当前版本绑定到当前环境基线并清除漂移（原型模拟）。

### 3.6 新建数据集

![新建数据集](data-catalog-new.png)

- 字段：名称、ID、类型、数据域、表/来源、负责人、清理策略、基线模式、PII 字段、说明。
- 选择类型时自动带出该类型的默认清理策略和基线模式，避免用户从零填写。
- 只创建 `catalog.yaml` 草稿，不直接写入 `main`；提交后走分支 + PR。
- 新数据集以 `待发布` 状态进入列表，版本 `v1`，尚未绑定基线。
- 创建后自动打开详情，方便继续补契约或复制命令。

### 3.7 筛选与跨页

![筛选](data-catalog-filter.png)

- 类型多选、PII 快捷开关、结构树、搜索、排序可以组合。
- 结构树与用例模块树一致：数据域是可折叠分组，数据集是叶子；分组点击过滤整域，叶子点击只看该条（页脚 `1 / 12`），叶子右侧显示当前环境版本 `v3`。
- 选择数据域只在左侧树高亮，不再在表格上方重复生成“筛选 · 数据域 …”chip；筛选结果直接由高亮节点、行数据和页脚 `N / 12` 表达。
- 树内搜索同时匹配数据域与数据集（名称/ID/表），只过滤树、不改表格；命中分组时自动展开。
- 类型/PII 条件仍显示为可移除 chips；条件多时自动换行。

![结构树：选中数据域](data-catalog-domain.png)

- 侧栏“用例”跳回用例管理；“数据目录”与用例页共用同一套壳和视觉 token。
- 用例详情里的数据需求（`user@3`、`binding`、`cleanup`）与目录条目是同一份事实。

### 3.8 AI 助手

![AI 助手面板](data-catalog-ai.png)

- 入口：页头 `AI 助手` 按钮或 `Ctrl/Cmd+J`；`Esc`（焦点在面板内）、`×` 关闭；`+` 重开一段对话。
- 上下文 chip 跟随当前选择：选中数据集显示数据集名，选中数据域显示域名，否则 `全部数据集`；右侧固定显示环境。
- 回答针对目录问题，而不是通用聊天：漂移影响、谁在引用、脱敏规则、可复用性。
- 回答可带三类附件：
  - **引用用例**：`order.checkout`、`order.refund_partial`、`payment.callback`，点击提示打开用例；
  - **动作**：复制建议 / 复制 masking 草稿；`查看引用用例` 会关闭面板并打开该数据集的“使用”tab；
  - **来源行**：`catalog.yaml · N 个 case 文件 · 检查时间`，说明依据和新鲜度。
- 三枚快捷提问（解释漂移 / 谁在用 sys_dict / 生成脱敏规则）等价于输入同样的问题。
- 宽度策略：≥1221px 停靠右侧（344px，≤1320px 为 300px），表格隐藏负责人/最近更新让位；≤1220px 改为 320px 悬浮卡，不再挤压表格。
- 中文回答用短段落 + 行内 `code`，不堆 Markdown 表格；输入框下方明确“只读 · 不会直接改 Git”。

---

## 4. 关键交互

| 交互 | 行为 |
|---|---|
| 环境切换 | `beta` / `staging` 切换版本、基线、状态计数、页脚和详情 |
| 状态 tabs | 全部 / 基线一致 / 有漂移 / 待发布；数量随环境变化 |
| 结构树 · 数据域 | 点击分组过滤整域；`⌄/›` 折叠展开（不改变筛选）；当前分组高亮；不额外生成筛选 chip |
| 结构树 · 数据集 | 点击叶子只看该数据集，页脚显示 `1 / 12`；点“全部数据集”恢复 |
| 树内搜索 | 匹配数据域名称/标识与数据集名称、ID、表；只过滤树 |
| 类型 | 多选六类；按钮显示数量；菜单显示每类计数 |
| PII | 一键只看含 PII 的数据集；再点关闭 |
| 搜索 | 匹配名称、ID、表、负责人、说明、数据域、PII 字段 |
| 排序 | 最近更新 / 名称 A–Z / 状态 |
| AI 助手 | 页头按钮或 `Ctrl/Cmd+J` 开合；停靠时隐藏负责人/最近更新；≤1220px 变悬浮卡 |
| AI 提问 | `Enter` 发送、`Shift+Enter` 换行；发出后显示输入中，约 0.7s 后给出预置回答 |
| AI 动作 | 复制建议 / 复制 masking 草稿；查看引用用例 → 关闭面板并打开该数据集的“使用”tab |
| 行点击 | 打开详情，不改变筛选；支持 ↑/↓ 移动、Enter 打开 |
| 详情 tabs | 概览 / 契约 / 版本 / 使用；切换保留当前数据集 |
| 运行检查 | 刷新当前数据集或全部数据集的“最近检查”时间，结果用 toast 提示 |
| 发布基线 | 待发布/漂移数据集绑定当前环境基线；正式实现由 CI 执行 |
| 新建数据集 | 创建 catalog 草稿，进入待发布并打开详情 |
| 复制 | ID、`catalog.yaml#id`、YAML 契约 |
| 快捷键 | `Ctrl/Cmd+K` 或 `/` 聚焦搜索；tabs `←/→/Home/End`；`Esc` 关闭弹层 |

原型中的检查/发布/新建均为前端状态模拟；不连接 Git/DB/CI。

---

## 5. 状态与边界

| 状态 | 展示 |
|---|---|
| 基线一致 | 绿色 `一致` + 基线日期；详情绿色基线卡 |
| 有漂移 | 红色 `漂移` + 差异摘要；详情红色基线段与差异列表 |
| 待发布 | 蓝色 `待发布` + `vN 未绑定`；详情提示“尚未发布基线” |
| 无依赖 | 详情“无前置数据集” |
| 无用例引用 | 详情“暂无用例引用” |
| 无筛选结果 | 表格空状态 + 清除筛选 |
| PII | 行内 `PII`、详情字段 chips；只显示字段名，不显示值 |
| 不可逆数据 | 红色盾牌图标；cleanup `retain_ttl`；TTL 30d |
| 只读基础数据 | 锁图标；cleanup `read_only`；cleanup/isolation 不可改 |

---

## 6. 与 shadcn/React 的对应

| 原型 | shadcn / 库 | 实现建议 |
|---|---|---|
| 侧栏 | `Sidebar`、`SidebarProvider` | 与用例页共用；路由切换 |
| 页头 | `Button`、`DropdownMenu`、`Badge` | 环境切换用 `ToggleGroup`；分支菜单用 DropdownMenu |
| 状态 tabs | `Tabs` | 与 URL `?status=` 同步；计数来自 `catalog.summary` |
| 结构树 | `Input` + 递归自定义树（不放 Sidebar） | 与用例模块树共用组件；URL `?domain=`、`?dataset=` |
| 搜索/类型/PII/排序 | `Input`、`Popover`、`Checkbox`、`Select`、`Badge` | 全部放 URL search params |
| 表格 | `Table` + TanStack Table | 列固定；>200 行开虚拟滚动 |
| 详情 | `Sheet`（右侧 460px） | 独立 query；契约用只读 CodeBlock |
| 新建数据集 | `Dialog` + `Form` + `zod` | 提交调用 `catalog.create_draft` |
| 基线/漂移 | `Card`、`Alert`、`Progress` | 报告来自 `catalog.drift`；发布是 CI 请求 |
| AI 助手 | `ResizablePanel`（停靠）/ `Sheet`（窄屏）+ `ScrollArea`、`Textarea`、`Badge` | 消息用 Markdown 渲染；流式打字用 `ai.delta` 事件 |
| 提示 | `sonner` | 成功/警告分开；不要用 alert |
| 图标 | `lucide-react` | `lock`、`layers`、`box`、`repeat`、`git-compare` 等 |

---

## 7. 接 Sidecar 的方法

| 页面动作 | JSON-RPC 方法（建议） |
|---|---|
| 加载目录 | `catalog.list`（env/status/domain/q/classes/pii/sort） |
| 打开详情 | `catalog.read`（id + env） |
| 读取契约 | `catalog.contract`（id + version） |
| 版本列表 | `catalog.versions`（id） |
| 引用用例 | `catalog.usages`（id） |
| 基线与漂移 | `catalog.baseline`、`catalog.drift`（id + env） |
| 运行检查 | `catalog.check`（env + ids[]；触发 CI/data_check，返回 job_id） |
| 基线报告 | `catalog.report`（env + baseline） |
| 发布基线 | `catalog.publish`（env + id；正式实现只提交 CI 请求，不直接改库） |
| 新建草稿 | `catalog.create_draft`（id/class/table/...） |
| 导出目录 | `catalog.export`（返回 catalog.yaml 文本） |
| AI 提问 | `ai.ask`（prompt + context：page/domain/dataset/env；返回 job_id，流式 `ai.delta`、`ai.done`） |

不提供 `catalog.delete`、`catalog.approve`、`catalog.publish_direct`——删除/合并/物理发布属于 Git/CI/DB 运维边界。AI 只读索引与 `catalog.yaml`，不允许直接改文件或跑清理。

---

## 8. 实现备注

- 目录事实源：`test_data/catalog.yaml`；基线：`test_data/baseline/<version>/manifest.json`；漂移报告：`output/data-check/report.json`。客户端不复制一份数据集正文。
- `version/status/baseline/checked` 由 manifest 和最近检查报告派生，不在前端手工维护。
- `ready/drift/pending` 是计算状态，不是独立表字段；切换环境时重新计算。
- 新建数据集只写 `catalog.yaml` 草稿；`catalog.yaml` 合并后由 CI 生成 manifest，状态才从 `pending` 转为 `ready`。
- `owner` 是数据/用例元数据，不参与账号、权限或登录。
- PII 只展示字段名与脱敏规则版本，不展示值；原始值不落测试库。
- 类型默认值（cleanup/baseline）只用于表单初值，提交前允许调整；校验仍由 CI 做。
- 运行检查/发布基线是异步动作；前端按 job_id 轮询，不要做“点完立即变绿”的乐观合并（原型为了演示才即时更新）。
- 环境切换只改变绑定查询，不复制数据；当前环境放 URL `?env=beta`，便于深链。
- 内容区 `padding` 与页头/卡片 `gap` 固定为 8px（原为 14px 20px 12px），改壳层间距只需动 `.content` 一处。
- 结构树由 `DOMAINS` + `DATASETS.domain` 派生，不维护第二份层级；`state.domain` 是分组过滤，`state.dataset` 是叶子过滤，切分组/“全部数据集”时清空后者。
- 列宽固定；≤1320px 隐藏行内描述，≤1220px 隐藏负责人/最近更新，避免表/来源和状态被截断。
- AI 助手是原型模拟：回答来自内置文案，不调用模型；正式实现用 `ai.ask` + 流式事件，上下文只带 page/domain/dataset/env，不夹带数据行。
- 助手停靠时只让掉负责人/最近更新两列，工具栏搜索框用 `flex` 收缩，避免整行按钮被裁切；≤1220px 改悬浮卡，表格不再被挤压。
- 与用例页共享壳，不共享页面状态；侧栏“用例/数据目录”是普通路由跳转。
- 详情默认展示引用用例预览，完整列表在“使用”tab；不要为了填满侧栏重复堆 KPI。

---

## 9. 原型限制

- 12 条数据集为内置演示数据；新建只写浏览器内存，刷新恢复。
- 没有真实 Git、DB、CI；检查/发布/新建都是前端模拟，不产生真实 run 或 manifest。
- 契约 YAML 由演示字段生成，不是从 `catalog.yaml` 解析。
- 环境状态（beta/staging）是两组快照，不代表实时数据库。
- 没有数据行预览、采样、脱敏前后对比；这些在正式实现中需额外权限和审计。
- 没有暗色主题；正式实现沿用 shadcn token 即可。
- 没有虚拟滚动；12 条演示不构成性能结论。
- AI 回答是预置文案，不会真的调用模型；引用用例、漂移影响、脱敏建议都是演示数据。

---

## 10. 文件

- [data-catalog-prototype.html](data-catalog-prototype.html)：单文件、离线可开、无外部依赖。
- [data-catalog-prototype.png](data-catalog-prototype.png)：默认列表 + 结构树（beta）。
- [data-catalog-detail.png](data-catalog-detail.png)：数据集详情（概览）。
- [data-catalog-contract.png](data-catalog-contract.png)：契约 YAML 只读视图。
- [data-catalog-drift.png](data-catalog-drift.png)：漂移状态详情。
- [data-catalog-filter.png](data-catalog-filter.png)：类型筛选浮层。
- [data-catalog-ai.png](data-catalog-ai.png)：AI 助手停靠态：上下文、引用用例、动作、来源行、快捷提问。
- [data-catalog-domain.png](data-catalog-domain.png)：结构树中选中数据域，只在左侧高亮，不出现重复筛选 chip。
- [data-catalog-staging.png](data-catalog-staging.png)：staging 环境下的版本/状态差异。
- [data-catalog-new.png](data-catalog-new.png)：新建数据集弹窗。
