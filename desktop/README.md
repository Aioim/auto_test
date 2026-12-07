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
- Git 状态按文件粒度，由 `src/features/git` 提供；历史来自真实 Git 快照；
- 树宽、收起状态、源列/导航列比例保存到 localStorage，分隔条可拖动、双击复位；
- 首屏用 `data/test-data-index.ts` 的内嵌快照；Tauri 窗口内可「重新加载」切到运行时快照（见下文），校验在前端同步计算，新增数据组只生成内存草稿；
- 已删除假的“切换分支”“重新扫描”入口、Sheet 详情与假校验进度。

```text
src/features/catalog/
├── catalog-page.tsx              # 页面状态编排、筛选/环境/校验/快捷键/布局
├── catalog-page.css              # 四栏布局、YAML 源、参数行、详情、AI/弹窗样式
├── types.ts                      # DataGroup / TestBinding / Git 字段
├── data/
│   ├── test-data-index.ts        # YAML group 快照（4 文件 / 9 group / 19 行）
│   ├── file-sources.ts           # 完整 YAML 文件只读快照（源面板用）
│   ├── data-sources.ts           # beta / alpha / prod
│   ├── data-meta.ts              # tab / 排序 / 问题类型文案
│   └── test-data-ai.ts           # AI 种子对话与预设回答
├── lib/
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

## 用例管理页面

`App.tsx` 通过侧栏在测试数据与用例管理之间切换，用例页为
`src/features/cases/case-management-page.tsx`：

- 一行 = 一个 pytest nodeid；数据来自 `data/case-index.ts`（`export_case_index.py` 生成）；
- 四栏：用例模块树 → 用例源码 → 用例列表 → 常驻详情（无 Sheet）；
- 列表只保留用例 / 参数实例 / 运行状态点 / 复制命令，其余事实在详情里；
- tab：全部 / 可执行 / 跳过 / 最近失败 / 无元数据；Git 是独立筛选维度；
- 详情页签：数据 / 执行 / Git；源码常驻左侧，Git 概览与历史来自 `features/git`；
- 运行 = 复制 pytest 命令，页面不执行；没有新建、导入、分支切换等假入口。

```text
src/features/cases/
├── case-management-page.tsx      # 页面状态编排、筛选/选择/复制命令/快捷键
├── case-page.css                 # 自定义断点、表格、源码高亮、AI 定位
├── types.ts
├── data/
│   ├── case-index.ts             # 生成文件：pytest 收集 + 最近一次运行
│   ├── case-sources.ts           # 生成文件：真实 .py 源码快照
│   ├── case-labels.ts            # marker / suite / tab / skip 文案与色调
│   └── case-ai.ts                # AI 面板的事实与回答
├── lib/
│   ├── case-health.ts            # 可执行性、跳过归因、格式化、索引构建
│   ├── case-filters.ts           # tab 计数、过滤、排序、树聚合
│   ├── case-command.ts           # pytest 命令构造
│   ├── case-source.ts            # 源码定位
│   └── clipboard.ts
└── components/                   # head/toolbar/tree/table/code/nav/detail/badges/ai
```

## 运行时快照重新加载

两页共用同一套快照通道，解决「改完 `engine/` 里的用例或 YAML 只能重启」的问题。
首屏仍用编译期快照（`features/*/data/*.ts`），第一次刷新成功后才切到运行时数据；
没有 Python 环境时应用照常打开，只是刷新会明确失败。

```text
src/features/snapshot/
├── types.ts                    # Snapshot / RawDataGroup / ReloadErrorCode
├── provider.ts                 # 唯一 IPC 出口：reload_snapshot(since, "all")
├── store.ts                    # 模块级状态机 + useSyncExternalStore
└── components/snapshot-controls.tsx  # 页头「重新加载」与失败提示条
```

- **入口**：两页页头都有「重新加载」按钮，快捷键 `Ctrl+Shift+R`（不用 `Ctrl+R`，避免和窗口刷新混淆）。
- **契约**：`reload_snapshot(since, scope) -> Snapshot`，字段为 `{version, generatedAt, unchanged, cases, data, git, warnings}`；`scope` 目前只接受 `all`。
- **原子替换**：成功后同步 `setActiveGitIndex` / `setActiveCaseSources` / `setActiveFileSources`，再由 `createCaseIndex` / `createTestDataIndex` 整批重算；`commit()` 前先 `assertShape()`，结构不符抛 `E_SCHEMA`，不会出现「Git 换了、源码没换」。
- **缓存**：`version` 是排除 `generatedAt` 的内容哈希；`since` 命中时命令层直接返回 `unchanged: true`，不启 Python 进程，也不重传整包。
- **超时与重试**：扫描上限 8s，超时用 `taskkill /T /F` 收进程树；仅 `E_IO` / `E_TIMEOUT` 自动重试 3 次（300 / 900 / 2700 ms），其余错误直接提示。
- **状态提示**：`idle / refreshing / success / error`；超过 60s 未成功刷新标为「可能过期」，窗口重新聚焦时若已过期、无草稿且不在刷新中，会静默尝试一次（纯浏览器预览不触发）。
- **失败不清空**：错误条展示 `message + hint + detail`，旧数据继续可用；错误码 `E_NO_PROVIDER / E_IO / E_PARSE / E_SCHEMA / E_TIMEOUT / E_BUSY / E_UNKNOWN` 与 Rust 侧 `ReloadError.code` 一一对应。
- **为什么扫描在 Python**：allure 标签、`skipif`、`parametrize` 实例、`yaml_data` 绑定与定义行号只有 pytest 收集期能拿到；Rust 只负责进程编排、超时、校验与缓存。
- **路径解析**：engine 目录按 `AUTOTEST_ENGINE_ROOT` → 开发态源码树 → 打包资源目录查找；解释器按 `AUTOTEST_PYTHON` → `engine/.venv` → PATH 上的 `python` 查找。

## Git 状态快照（两页共用）

Git 是“是否提交 / 是否合入”的唯一事实来源，前端不手工维护状态字段。

```powershell
cd engine
.venv\Scripts\python scripts\export_git_status.py
```

- 输出：`desktop/src/features/git/data/git-index.ts`（生成文件，勿手改）；
- 状态：已合入 / 待合并 / 未提交 / 已暂存 / 有改动 / 已删除 / 已忽略 / 有冲突 / 未收录；
- 粒度：**文件**；同一文件内的多条用例、多个 YAML group 共享状态；
- “合入”= 文件内容已出现在远端默认分支（如 `origin/main`），不表达 PR 评审状态；
- 页面显示 Git 快照时间与相对时间（超过 7 天提示过期）；首屏来自生成文件，Tauri 下可「重新加载」获取运行时快照，也可在终端重新生成；
- 侧栏「仓库」里 Git chip 的四个计数可点击筛选，计数跟随“除 Git 外”的当前搜索 / tab / 目录 / 环境；
- 详情提供远端提交、复制 commit SHA 与 `git log --follow` 命令；
- 当前 `engine/`、`desktop/` 尚未入库时，页面会如实显示全部“未提交”，这是正确结果。

```text
src/features/git/
├── types.ts
├── data/git-index.ts             # 生成文件
├── lib/git-assets.ts             # 路径映射、状态判定、计数、文案
└── components/
    ├── git-badge.tsx             # 状态徽标 / 树圆点 / 列表单元格
    ├── git-panels.tsx            # 详情 Git 区块 / 提交历史
    └── git-repo-chip.tsx         # 侧栏仓库 chip：分支 + 未提交计数 + 重生成命令
```

验证：

```powershell
cd desktop
npm run check          # typecheck（tsc strict）+ oxlint + vite build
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

当前 `App.tsx` 两页常驻挂载、用 `hidden` 切换（卸载会丢草稿、筛选和详情状态），并通过 `active` 门控各自全局快捷键。`App.tsx` 是唯一外壳入口，负责调度用例页/数据页、侧栏计数、设置、AI 面板与跨页定位。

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
- 快捷键：`Ctrl+B` 侧边栏（shadcn 内置）、`Ctrl+J` AI 面板、`Ctrl+,` 设置、`Ctrl/Cmd+K` 或 `/` 聚焦用例搜索。两页常驻，快捷键只由可见页响应。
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
- `src-tauri/capabilities/default.json`：`core:default` + 窗口装饰 / 拖动 / 自定义命令 + `allow-snapshot`
- `src-tauri/permissions/window-chrome.toml`：`allow-window-chrome`
- `src-tauri/permissions/snapshot.toml`：`allow-snapshot`（只放行 `reload_snapshot`）
- `src-tauri/src/lib.rs`：注册 `tauri-plugin-decoration`、`activate_window_chrome` 与 `reload_snapshot`
- `src-tauri/src/snapshot.rs`：快照命令，进程编排 / 8s 超时 / 内容哈希缓存 / 错误码
- `src-tauri/icons/*`：由 `app-icon.png` 生成

后续接 sidecar：

1. `desktop/sidecar` 用 PyInstaller 打包为 `autotest-core-<target-triple>`，打包时把 `../../engine/src` 加入 `--paths`；
2. 放到 `src-tauri/binaries/`；
3. `tauri.conf.json` 加 `bundle.externalBin`；
4. Rust 增加 sidecar manager + `rpc` command。

## 注意

- 默认入口是测试数据页 `src/features/catalog/catalog-page.tsx`；侧栏“用例管理”切换到
  `src/features/cases/case-management-page.tsx`；
- 首屏数据：用例来自 `features/cases/data/case-index.ts`（pytest 收集快照），数据 group 来自
  `features/catalog/data/test-data-index.ts`（内嵌 YAML 快照），Git 状态来自 `features/git`；
- 运行时数据：Tauri 下「重新加载」经 `features/snapshot` 调 `reload_snapshot`，整包替换上述三类数据与源码，不写回 `data/*.ts`（写 TS 会触发 Vite 整页重载）；
- 两页同时挂载，用 `hidden` 切换；各自通过 `active` 门控 `body` class 与全局快捷键；
- 接入真实数据时，替换 `case-index.ts` / `test-data-index.ts` 的生成边界与快照通道，不改页面组件；
- 单用户/单机：无登录、无租户、无团队；密钥后续走 OS Keychain；
- Python 引擎的完整文档在 [`../engine/README.md`](../engine/README.md)。
