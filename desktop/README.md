# AutoTest Desktop

Tauri 2 + React 19 + Vite + Tailwind + shadcn/ui 的桌面客户端骨架。

## 目录层级

`desktop/` 与 Python 引擎目录 `engine/` **平级**：

```
auto_test/
├── engine/             # Python 引擎
│   ├── src/            # 配置 / core / data / security ...
│   ├── tests/          # pytest 用例
│   ├── pages/          # POM
│   ├── scripts/        # Python 运维脚本
│   └── pyproject.toml
├── desktop/            # 本目录：Tauri 客户端
│   ├── src/            # React UI
│   ├── src-tauri/      # Tauri/Rust 壳
│   ├── sidecar/        # Python JSON-RPC 入口（薄层）
│   └── public/
└── docs/
```

原则：

- **不要把 desktop 嵌进 `engine/`**；
- **不要把 Python 引擎复制到 `desktop/sidecar`**；sidecar 只放 IPC/进程封装，复用 `../../engine/src`；
- Python 命令在 `engine/` 下执行，Node/Tauri 命令在 `desktop/` 下执行。

## 开发

```bash
cd desktop
npm install

# 只跑前端
npm run dev

# 跑 Tauri（需要 Rust）
npm run tauri:dev
```

`npm run tauri:dev` 带 `--config .tauri-dev-config.json`，把应用数据目录（含 WebView2
的 `EBWebView`）指到 `src-tauri/target/debug/app-data`。原因是本机 `%LOCALAPPDATA%\com.autotest.desktop`
下的 WebView2 用户数据目录写不进去（浏览器进程以 `0x80000003` 崩溃，宿主报
`failed to create webview: 0x8000FFFF`）；放到构建目录内即正常。发布包不走这份 dev 配置。

## 构建

```bash
npm run build          # 前端产物 dist/
npm run tauri:build    # 安装包
```

## 测试数据页面

`App.tsx` 默认挂载 `src/features/catalog/catalog-page.tsx`，布局与用例管理页对齐为四栏：

**数据文件树 → YAML 源 → 数据组列表 → 常驻详情**

- 一行 = 一个 YAML group（pytest 参数化的最小单位），不是数据库数据集；
- 左侧树按真实目录：目录 → YAML 文件；文件是最后层级，只负责过滤范围，group 在中间列表选中；
- YAML 源常驻，支持「整个文件 / 当前组」、行号、当前 group 高亮、定位、换行、凭据遮罩与复制；
- 列表只保留数据组 / 参数条数 / 校验 / 绑定 / 凭据 / Git 状态点，行内动作是复制 YAML；
- 环境 `beta / alpha / prod`（`all` 为只读聚合），`prod` 只读且禁止 UI 自动化；
- 详情常驻右侧：概览 / 参数行 / 引用测试 / Git；源码已上移到 YAML 面板，不再重复；
- Git 状态按文件粒度，由 `src/features/git` 提供；历史来自真实 Git；
- 树宽、收起状态、源列/导航列比例保存到 localStorage，分隔条可拖动、双击复位；
- 数据来自 workspace 的 `semantic.data` 投影；YAML 全文在打开源面板时通过 `fs.readText` 按需读取，校验在前端同步计算，新增数据组只生成内存草稿；
- 已删除假的“切换分支”“重新扫描”入口、Sheet 详情与假校验进度。

```text
src/features/catalog/
├── catalog-page.tsx              # 页面状态编排、筛选/环境/校验/快捷键/布局
├── catalog-page.css              # 四栏布局、YAML 源、参数行、详情、AI/弹窗样式
├── types.ts                      # DataGroup / TestBinding / Git 字段
├── data/
│   ├── data-sources.ts           # beta / alpha / prod
│   ├── data-meta.ts              # tab / 排序 / 问题类型文案
│   └── test-data-ai.ts           # AI 种子对话与预设回答
├── lib/
│   ├── data-index.ts             # RawDataGroup → 页面 DataGroup 的派生层
│   ├── data-filters.ts           # 来源过滤、tab 计数、Git 筛选、树聚合
│   ├── data-issues.ts            # 字段识别、校验、脱敏、敏感 key 判断
│   ├── data-export.ts            # 索引 JSON 导出（不含参数值）
│   └── yaml-source.ts            # group 范围、文件级遮罩、高亮 + pytest 片段
└── components/
    ├── data-page-head.tsx        # 标题 + 环境 + 工具栏（同一行）
    ├── data-toolbar.tsx          # tab / 搜索 / 字段·凭据·Git 筛选 / 排序 / 新增
    ├── data-file-tree.tsx        # 可调宽、可收起的文件树
    ├── data-yaml-panel.tsx       # 常驻 YAML 源（整文件/当前组）
    ├── data-table.tsx            # 单行数据组列表
    ├── data-detail-panel.tsx     # 常驻详情外壳与页签
    ├── data-detail-sections.tsx  # 概览 / 参数行 / 引用测试 / Git
    ├── data-footer.tsx           # 范围与索引 JSON 导出
    ├── data-badges.tsx           # 来源 / 校验 / 形态 / 凭据徽标
    ├── data-ai-panel.tsx         # AI 助手
    └── new-group-dialog.tsx      # 新增数据组草稿
```

分隔条组件 `src/components/pane-resizer.tsx` 与用例页共用。

## 项目配置页面

`src/features/projects/` 提供「一个工作区多个项目、每个项目多组路径」的配置能力：

- **项目配置页只展示当前选中的项目**：项目卡展示名称、根路径、说明与识别健康度；三类路径统计带识别进度；不再有左侧项目列表，也不在页面内新建项目；
- 每种类型可配置 0..N 条，路径支持新增、编辑、删除、启停；路径弹窗支持「保存并继续添加」，方便连续录入；
- 路径工具栏支持按名称 / 路径 / 基准目录 / 说明 / 识别标签搜索，以及按「已识别 / 待检测 / 有异常 / 已停用」筛选；
- 新克隆的项目可从根目录**自动发现**路径：新建弹窗「从该目录发现」只填空行，空项目页「扫描并添加」明确采纳后批量写入；扫描目录可填项目外绝对路径，适配多仓库 / 共享数据；
- 路径支持绝对路径、项目根相对路径，以及可选的独立 `basePath`（相对其他绝对目录），不要求所有目录都在项目根下；
- 只人工配置路径数据；保存后由桌面端扫描目录，**自动识别**代码语言、测试框架与数据格式，
  表单里不再有语言 / 格式 / 框架下拉框；
- 项目切换与新增都在**标题栏项目下拉**完成；新建项目弹窗可直接登记代码 / 数据 / 用例三条初始路径，
  创建后自动进入项目配置页；删除 / 编辑只作用于当前项目；
- 同一项目 + 同一类型内，名称与规范化路径都唯一；不同类型允许指向同一目录；
- 配置以带 `schemaVersion` 的 JSON 存在 localStorage（键 `autotest.project-config.v2`，
  自动迁移 v1），加载时修复 `projectId` / `activeProjectId`、丢弃非法项并提示；
- 识别结果只在内存缓存，不写入配置；目录变化时可单条或全部重新检测。

```text
src/features/projects/
├── project-config-page.tsx        # 页面：当前项目 / 统计 / 三分区 / 弹窗编排
├── project-config-page.css        # 页面与弹窗样式
├── types.ts                       # 类型与常量的公开入口
├── lib/
│   ├── project-path-rules.ts      # 领域模型、规范化、校验、筛选、存储清洗（无 React 依赖）
│   ├── path-inspection.ts         # 调 Tauri 识别 / 路径发现命令，收窄返回结构
│   └── project-store.ts           # localStorage 仓库 + CRUD + 识别缓存 + useSyncExternalStore
└── components/
    ├── project-switcher.tsx       # 标题栏项目下拉：切换 / 添加 / 管理
    ├── path-list.tsx              # 单一类型分区、路径行与识别结果
    ├── path-form-dialog.tsx       # 新增 / 编辑路径（无手工语言字段）
    ├── project-form-dialog.tsx    # 新建 / 编辑项目（新建可带初始测试路径）
    ├── confirm-dialog.tsx         # 删除确认
    ├── form-field.tsx             # 字段外壳（标签 / 错误 / 提示）
    └── kind-icon.tsx              # 三种类型的图标
```

自动扫描的 Rust 命令在 `src-tauri/src/path_inspect.rs`：深度 ≤6、条目 ≤5000，跳过
`node_modules` / `.venv` / 构建产物，按扩展名、清单文件与测试配置产出标签与证据。

设计与校验规则见 [`../docs/project-path-config-design.md`](../docs/project-path-config-design.md)。
规则单测：

```powershell
cd desktop
npm run test:projects     # 33 条用例：25 条规则 + 8 条仓库 / 识别缓存 / 迁移 / 建项带路径 / 批量添加（Node 22+ 类型剥离）
cd src-tauri
cargo test --lib path_inspect   # 15 条扫描 / 路径发现用例
```

## 用例管理页面

`App.tsx` 通过侧栏在测试数据、项目配置与用例管理之间切换，用例页为
`src/features/cases/case-management-page.tsx`：

- 一行 = 一个 pytest nodeid；数据来自 workspace 的 `semantic.cases` 投影；
- 四栏：用例模块树 → 用例源码 → 用例列表 → 常驻详情（无 Sheet）；
- 列表只保留用例 / 参数实例 / 运行状态点 / 复制命令，其余事实在详情里；
- tab：全部 / 可执行 / 跳过 / 最近失败 / 无元数据；Git 是独立筛选维度；
- 详情页签：数据 / 执行 / Git；源码常驻左侧并在选中时按需读取，Git 概览与历史来自 `features/git`；
- 运行 = 复制 pytest 命令，页面不执行；没有新建、导入、分支切换等假入口。

```text
src/features/cases/
├── case-management-page.tsx      # 页面状态编排、筛选/选择/复制命令/快捷键
├── case-page.css                 # 自定义断点、表格、源码高亮、AI 定位
├── types.ts
├── data/
│   ├── case-labels.ts            # marker / suite / tab / skip 文案与色调
│   └── case-ai.ts                # AI 面板的事实与回答
├── lib/
│   ├── case-health.ts            # 可执行性、跳过归因、格式化、索引构建
│   ├── case-filters.ts           # tab 计数、过滤、排序、树聚合
│   ├── case-command.ts           # pytest 命令构造
│   ├── case-source.ts            # 源码切片（全文由 fs.readText 提供）
│   └── clipboard.ts
└── components/                   # head/toolbar/tree/table/code/nav/detail/badges/ai
```

## 运行中心页面

`App.tsx` 通过侧栏在测试数据、项目配置、用例管理与运行中心之间切换。运行中心为
`src/features/runs/run-center-page.tsx`，数据是 **Allure 结果的只读聚合**：

- 来源：`engine/output/allure-results/*-result.json` + `*-container.json`（`export_run_index.py` 聚合，`scripts/semantic/runs.py` 复用同一实现）；
- 数据：workspace 的 `semantic.runs` 投影；首次进入运行中心时懒加载，之后随文件监听/`run.finished` 更新；
- 聚合：相邻结果开始时间间隔 > 10 分钟视为新运行，保留最近 20 次；规则写进 `notes` 并在侧栏弹层展示；
- 页面：左运行列表（可拖宽）+ 右详情（概览 / 用例 / 套件）；搜索、状态、排序、套件筛选、分页；
- 用例展开行：描述、标签 / 严重级别 / 链接、步骤树（含每步参数与附件）、前置/后置 fixture、参数、失败/跳过原因、trace、stdout、附件；
- 附件：文本 / JSON 内联预览；图片点开时经 `run.attachment` 读取原文件（限制在结果目录内，>16 MB 拒绝），投影里只放元信息；
- 不猜：Allure 没记录的命令 / 环境 / Git 显示「未记录」；「重跑命令」明确标注为按目录重建的等价命令；
- 页面不执行用例、不写产物；跑完 pytest 后结果目录变化会自动推送。

```text
src/features/runs/
├── run-center-page.tsx           # 列表 + 详情、筛选、快捷键、刷新
├── run-center-page.css
├── types.ts                      # Run / RunCase / RunStep / RunFixture / RunIndex
├── lib/
│   ├── run-format.ts             # 时间 / 时长 / 跳过原因 / 等价命令
│   ├── run-filters.ts            # 运行与用例的筛选、排序、分页
│   ├── empty-index.ts            # 尚未加载运行记录时的空索引
│   └── attachment.ts             # 图片附件按需读取（run.attachment）
└── components/                   # head/toolbar/list/detail/case-detail/overview/cases/suites/status/empty
```

```powershell
cd desktop
npm run test:runs                  # 运行中心纯函数单测
```

完整设计、聚合口径与空状态说明见 [`docs/run-center-page.md`](../docs/run-center-page.md)。

## 实时数据层（文件服务 + 文件监听 + 语义 provider）

桌面端不再有编译期数据快照，也不再有整包 `reload_snapshot`。数据由 autotest-core sidecar 提供：

```text
src/features/workspace/
├── types.ts                    # WorkspaceState / CasesProjection / Delta / ErrorCode
├── client.ts                   # 唯一 IPC 出口：project/workspace/semantic/fs
├── store-core.ts               # 纯 reducer（Node 单测）
├── store.ts                    # useSyncExternalStore + 事件桥 + 项目生命周期
├── file-source.ts              # 按需文件缓存（LRU）
├── use-file-source.ts          # React hook
└── components/
    ├── workspace-controls.tsx  # 页头「重新扫描」与失败提示条
    └── workspace-status.tsx    # 基线加载骨架 / 不可用 / 失败重试
```

- **启动**：`project.open` → `workspace.open` → 先取 `semantic.data`（含 dataMeta）；`semantic.cases`、`junit` 与 `semantic.git` 随后在后台以独立 worker plan 补齐；运行中心按需取 `semantic.runs`。
- **增量**：watcher 发现变化后 worker 只重算受影响文件；`workspace.changed` 推送 cases 文件级 delta 与 data/git/runs 整域。筛选、选中、分栏不丢。
- **按需源码**：cases 投影只有行与行号范围；代码面板/YAML 面板打开时用 `fs.readText` 取全文，按内容 hash 缓存。
- **手动刷新**：页头「重新扫描」/ `Ctrl+Shift+R` = `workspace.refresh`；失败保留旧数据并显示错误条。
- **浏览器预览**：没有 sidecar 时明确显示「数据通道不可用」，不再内置演示数据。
- **项目切换**：当前项目根变化时重新 bootstrap；旧 workspaceId 的事件被丢弃。
- **为什么解析在 Python**：allure 标签、`skipif`、`parametrize` 实例、`yaml_data` 绑定、定义行号与 Allure 聚合只有 pytest/PyYAML 能拿到；sidecar 只做文件服务、监听、缓存与协议。

完整设计见 [`docs/workspace-data-layer.md`](../docs/workspace-data-layer.md)。

## Git 状态（用例页 / 数据页共用）

Git 是“是否提交 / 是否合入”的唯一事实来源，前端不手工维护状态字段。

- 状态：已合入 / 待合并 / 未提交 / 已暂存 / 有改动 / 已删除 / 已忽略 / 有冲突 / 未收录；
- 粒度：**文件**；同一文件内的多条用例、多个 YAML group 共享状态；
- “合入”= 文件内容已出现在远端默认分支（如 `origin/main`），不表达 PR 评审状态；
- 数据由 `semantic.git` 提供；`.git` 元数据或资产文件变化时 sidecar 重算并推送；
- 侧栏「仓库」里 Git chip 的四个计数可点击筛选，计数跟随“除 Git 外”的当前搜索 / tab / 目录 / 环境；
- 详情提供远端提交、复制 commit SHA 与 `git log --follow` 命令；
- 当前 `engine/`、`desktop/` 尚未入库时，页面会如实显示全部“未提交”，这是正确结果。

```text
src/features/git/
├── types.ts
├── lib/git-assets.ts             # 运行时注册表、路径映射、状态判定、计数、文案
└── components/
    ├── git-badge.tsx             # 状态徽标 / 树圆点 / 列表单元格
    ├── git-panels.tsx            # 详情 Git 区块 / 提交历史
    └── git-repo-chip.tsx         # 侧栏仓库 chip：分支 + 未提交计数 + 数据来源
```

验证：

```powershell
cd desktop
npm run check          # typecheck + oxlint + projects/runs/workspace 单测 + vite build
npm run dev            # http://localhost:1420
```

Git 状态单元测试：

```powershell
cd engine
.venv\Scripts\python -m pytest tests/unit/test_export_git_status.py -q
```

## shadcn dashboard-01（模板参考）

已执行：

```bash
npx shadcn@latest add dashboard-01 -y -o
```

生成内容曾作为工作台参考，2026-12-06 清理时删除（`desktop/` 尚未入库，删除不可恢复）：

- 页面：`src/app/dashboard/page.tsx` + `data.json`
- 业务组件：`src/components/app-sidebar.tsx`、`chart-area-interactive.tsx`、`data-table.tsx`、`nav-*.tsx`、`section-cards.tsx`、`ai-side-panel.tsx`
- 只被上述文件引用的 UI 原语：`avatar / breadcrumb / card / chart / checkbox / drawer / label / select / table / tabs / textarea`
- 同步移除只服务这些文件的依赖：`recharts`、`@tanstack/react-table`、`zod`、`@dnd-kit/*`、`vaul`

保留的部分：`window-title-bar.tsx`、`use-mobile.ts`、`sidebar` / `sheet` / `dialog` / `dropdown-menu` / `popover` / `tooltip` / `skeleton` / `button` / `badge` / `input` / `separator` / `toggle` / `toggle-group` / `sonner`。

当前 `App.tsx` 三页常驻挂载、用 `hidden` 切换（卸载会丢草稿、筛选和详情状态），用例页与数据页通过 `active` 门控各自全局快捷键。`App.tsx` 是唯一外壳入口，负责调度用例页/数据页/项目配置页、侧栏计数、设置、AI 面板与跨页定位。

> CLI 在 Vite 项目里会跳过 `registry:page` 类型的页面文件，所以原 `src/app/dashboard/page.tsx` 是手工补的；其余文件由 shadcn 生成。需要模板时可按上面的命令重新生成。

## 窗口标题栏（tauri-plugin-decoration）

与 `E:\Code\analysis_project` 采用同一套方案：窗口保留原生装饰启动，前端挂载后调用
`activate_window_chrome`，由 [`tauri-plugin-decoration`](https://crates.io/crates/tauri-plugin-decoration)
把原生标题栏换成应用内标题栏。最小化 / 最大化 / 关闭、Windows 11 Snap Layout、macOS 红绿灯由插件绘制，
React 只负责左侧导航、标题、拖动区与业务按钮。

- 标题栏：`src/components/window-title-bar.tsx`（`.window-chrome`，32px，与插件控件同高）
- 激活：`src/lib/window-chrome.ts` → Rust `activate_window_chrome`（`src-tauri/src/lib.rs`）；失败时恢复原生标题栏并返回 `native`
- 回退约定：**只有 `custom`（以及纯浏览器预览的 `browser`）才渲染自绘标题栏**；`native` 先自动重试一次激活，仍失败则整条让位给系统标题栏。否则会出现「系统标题栏 + 32px 应用条」两条并存
- 诊断：激活失败时 Rust 用 `eprintln!` 打出 `kind`（`FrontendUnavailable` / `StylesheetLoad` / `ActivationTimeout` / `NativeApply` …）与 `detail`，终端可见；不要再把 `DecorationError` 只换成 `"native"` 丢掉
- 拖动：只有空白区带 `data-tauri-drag-region`，双击由插件处理为最大化；左右留白用插件测量的
  `--tauri-plugin-decoration-left/right-clearance`，不写死控件宽度
- 业务按钮：`actions` 数组声明，图标按钮 + tooltip；新增按钮不需要动窗口逻辑

```tsx
const actions: TitleBarAction[] = [
  {
    id: "ai-panel",
    label: "AI 助手",
    icon: SparklesIcon,
    active: aiOpen,
    onSelect: () => setAiOpen((open) => !open),
    shortcut: "Ctrl J",
    controls: "catalog-ai-panel",
  },
  {
    id: "settings",
    label: "设置",
    icon: Settings2Icon,
    onSelect: () => setSettingsOpen(true),
    shortcut: "Ctrl ,",
  },
]

<WindowTitleBar title="AutoTest Desktop" actions={actions} />
```

| 字段 | 说明 |
|---|---|
| `id` | React key / 调试用 |
| `label` | 无障碍名称 + tooltip 文案 |
| `icon` | lucide 图标组件 |
| `onSelect` | 点击回调 |
| `active` | 激活态（`aria-pressed` + 高亮） |
| `shortcut` | tooltip 中的快捷键提示 |
| `controls` | `aria-controls` 指向的面板 id |

窗口侧配置：

- `tauri.conf.json`：`decorations: true`（插件激活后才移除原生边框），CSP 放行 `tauri-plugin-decoration:` 的样式源
- `capabilities/default.json`：`decoration:default`、`core:window:allow-start-dragging`、`core:window:allow-internal-toggle-maximize`、自定义命令 `allow-window-chrome`
- `permissions/window-chrome.toml`：只放行 `activate_window_chrome`
- `tauri.macos.conf.json`：`titleBarStyle: Overlay` + `hiddenTitle: true`
- Tauri 锁在 `2.12.5` / `tauri-build 2.7.4`：插件 3.0.5 在 Linux 固定 gtk 0.18，而 Tauri 2.13 需要 gtk 0.19

## AI 侧面板与设置

- `src/features/cases/components/case-ai-panel.tsx`：用例管理页的 AI 面板，含上下文、引用用例、动作、来源行、快捷提问；≥1351px 停靠 344px，1221–1350px 停靠 280px，≤1220px 改为悬浮卡片。收起时加 `inert`，会话保留；关闭后焦点回到触发按钮，「打开源码」只在有活动用例时可用。
- `src/components/settings-sheet.tsx`：右侧 Sheet，含外观、引擎状态、快捷键、关于；侧栏「设置」与 `Ctrl+,` 打开同一个面板。
- 快捷键：`Ctrl+B` 侧边栏（shadcn 内置）、`Ctrl+J` AI 面板、`Ctrl+,` 设置、`Ctrl/Cmd+K` 或 `/` 聚焦用例搜索。用例页与数据页常驻，快捷键只由可见页响应；项目配置页没有 AI 面板与全局快捷键。
- 主题：`src/components/theme-provider.tsx`（light / dark / system，存 `localStorage`）。没有用 `next-themes`：它会在客户端渲染 `<script>`，React 19 会报 "script tag while rendering"，且该脚本在纯 SPA 里不会执行。
- 用例页 AI 回复目前是本地预置文案，接入 sidecar 后替换 `CaseAiPanel` 的 `send()` 即可；两个 AI 输入框都判断 `isComposing`，中文输入法回车选词不会误发送。

## Tooltip

- 全局只有一层 `src/components/global-tooltip.tsx`，挂在 `App` 的 `TooltipProvider` 内；页面不需要逐个包
  `<Tooltip>`。它会自动处理三类目标：
  - 内容被 `truncate` / `line-clamp` 截断：悬停显示完整文本；
  - 非文字的操作按钮（只有图标）：用 `aria-label` 作为文案；`role=checkbox/radio/switch` 不弹；
  - 显式 `title`：沿用原文案，但改由 shadcn `Tooltip` 渲染，并在悬停期间摘掉原生 `title`。
- 所有提示统一走 `@/components/ui/tooltip`（Radix + shadcn 样式），不要再加自绘 tooltip；需要富文本
  （例如快捷键 `kbd`）时显式写 `<Tooltip>`，全局层会跳过已在 `TooltipTrigger` 里的元素。
- 悬停延迟 320ms；点击、滚动、窗口缩放、失焦即收起；键盘聚焦立即显示。

## Tauri

- `src-tauri/tauri.conf.json`：窗口、CSP、bundle、图标
- `src-tauri/capabilities/default.json`：`core:default` + 窗口装饰 / 拖动 / 自定义命令 + `allow-path-inspect` + `allow-sidecar`
- `src-tauri/permissions/window-chrome.toml`：`allow-window-chrome`
- `src-tauri/permissions/path-inspect.toml`：`allow-path-inspect`（只放行 `inspect_project_path` / `discover_project_paths`）
- `src-tauri/permissions/sidecar.toml`：`allow-sidecar`（只放行 `rpc` / `sidecar_status` / `sidecar_restart`）
- `src-tauri/src/lib.rs`：注册 `tauri-plugin-decoration`、`activate_window_chrome`、`inspect_project_path`、`discover_project_paths`、`rpc`、`sidecar_status` 与 `sidecar_restart`
- `src-tauri/src/path_inspect.rs`：项目路径扫描、语言 / 测试框架 / 数据格式识别，以及新项目路径发现
- `src-tauri/src/sidecar.rs`：autotest-core 进程管理：懒启动、stdin/stdout、按 id 匹配、超时、`rpc:event` / `sidecar:status` 透传
- `src/lib/rpc.ts`：前端唯一 sidecar 出口：`rpc()` / `sidecarStatus()` / `restartSidecar()` / `onSidecarEvent()` / `onSidecarStatus()`
- `src-tauri/icons/*`：由 `app-icon.png` 生成

## Sidecar（autotest-core · JSON-RPC 2.0）

Python sidecar 已实现，协议与方法表见
[`sidecar/README.md`](sidecar/README.md) 和 [`../docs/sidecar-protocol.md`](../docs/sidecar-protocol.md)。

- **传输**：NDJSON + JSON-RPC 2.0 over stdio；stdout 只跑协议，stderr 是 JSON 日志；
- **能力**：`ping` / `doctor` / `diagnose` / `project.*` / `workspace.*` / `semantic.*` / `fs.*` / `watch.*` / `git.status` / `run.start|status|cancel|list|attachment`；
- **懒启动**：第一次 `rpc` 调用才 spawn Python；找不到解释器或 sidecar 时返回 `E_NO_PROVIDER`，不阻塞应用启动；
- **开发态**：Rust 默认在 `desktop/sidecar` 下执行 `python -m autotest_core`，优先用 `engine/.venv`；
- **打包态**：先 `cd sidecar && .\build.ps1`，产物 `autotest-core-<target-triple>[.exe]` 放到 `src-tauri/binaries/`，再在 `tauri.conf.json` 加 `bundle.externalBin`；
- **前端**：`rpc("ping")` 即可；事件走 `onSidecarEvent()`；浏览器预览没有通道，`rpc` 明确报 `E_NO_PROVIDER`；
- **权限**：只放行 `rpc` / `sidecar_status` / `sidecar_restart`；sidecar 不开放任意 shell，`run.start` 的 target 限定在 engine 内。
- **设置页**：`src/components/settings-sheet.tsx` 打开时探测 sidecar，显示未启动 / 已就绪（pid、protocol、版本）/ 连接失败；按钮首次启动、再次重启，事件走 `sidecar:status`。

## 注意

- 默认入口是测试数据页 `src/features/catalog/catalog-page.tsx`；侧栏“用例管理”切换到
  `src/features/cases/case-management-page.tsx`，“项目配置”切换到
  `src/features/projects/project-config-page.tsx`，“运行中心”切换到
  `src/features/runs/run-center-page.tsx`；
- 首屏数据：启动时先取 data/dataMeta 基线，cases、junit 与 git 在后台以独立 worker plan 补；运行记录由运行中心懒加载；没有编译期数据快照；
- 增量数据：文件监听推送 `workspace.changed`，cases 按文件替换，data/git/runs 整域替换；源码/YAML 全文按需 `fs.readText`；
- 四个页面同时挂载，用 `hidden` 切换；用例页 / 数据页 / 运行中心通过 `active` 门控 `body` class 与全局快捷键；
- 新增数据源时扩展 sidecar 的 provider 与 `features/workspace` 投影，不改页面组件的筛选/详情逻辑；
- 单用户/单机：无登录、无租户、无团队；密钥后续走 OS Keychain；
- Python 引擎的完整文档在 [`../engine/README.md`](../engine/README.md)。
