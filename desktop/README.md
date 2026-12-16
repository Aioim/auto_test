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
│   ├── sidecar/        # parity 测试参照实现（生产不启动）
│   └── public/
└── docs/
```

原则：

- **不要把 desktop 嵌进 `engine/`**；
- **不要把 Python 引擎复制到 `desktop/sidecar`**；生产运行时由宿主从内置资源解析引擎并直接拉起适配器，
  项目不再保存引擎绑定；`sidecar` 仅保留为 host-core 的 parity 测试参照；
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

### 白屏排查（WebView2 沙箱）

现象：窗口标题栏正常，内容区纯白，DevTools 里 page target 的 `url` 为空、`Page.navigate`
被 `net::ERR_ABORTED` 中断、渲染进程随即掉线。原因是本机 WebView2 渲染进程的沙箱起不来
（`0x80000003` 同一类问题），导航阶段就崩，前端一行都没执行。

对策：dev 配置里给窗口加 `additionalBrowserArgs: "--no-sandbox"`（见
`.tauri-dev-config.json`）。**只影响开发态**，发布包不加。

> 因为 `--config` 的合并是整数组替换，`.tauri-dev-config.json` 里的 `app.windows`
> 必须完整复刻 `tauri.conf.json` 的窗口字段（label / 尺寸 / decorations / dragDropEnabled），
> 只多出 `additionalBrowserArgs`。改窗口配置时两处都要改。

如果白屏重现，按这个顺序确认：`curl http://127.0.0.1:1420/` 能通 → 前端没问题；
用 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9222"` 启动，
查 `http://127.0.0.1:9222/json/list` 里 `url` 是否为空，空就是沙箱问题。

### 端口绑定

`vite.config.ts` 把 `server.host` 钉在 `127.0.0.1`，`tauri.conf.json` 的 `devUrl` 也是
`http://127.0.0.1:1420`。不要改回 `localhost`：本机 Node 解析 `localhost` 先返回 `::1`，
Vite 8 只绑第一个地址，于是只监听 `[::1]`，而 WebView2 走 IPv4 连不上。

### 日志与诊断包

发布包是 `windows_subsystem = "windows"`，**没有控制台**：`eprintln!` 只在开发态可见。
因此 Tauri 宿主把诊断信息写进 `<appLogDir>/desktop.log`（Windows 上是
`%LOCALAPPDATA%\<identifier>\logs\desktop.log`），适配器的 stderr 行、类型化命令失败、
适配器启动失败、窗口装饰激活失败都在里面。按 2MB 滚动，保留 3 份；写入前把
`USERPROFILE` / `APPDATA` / `LOCALAPPDATA` / `TEMP` 换成 `<home>` / `<appdata>` /
`<localappdata>` / `<temp>`，`C:\Users\<name>` 里的用户名换成 `<user>`。

编辑器报错行右侧的「复制诊断包」调用 `export_diagnostics`：把应用版本、平台、日志路径、
适配器状态与启动命令、最近 200 行日志（含其中 ERROR/WARN 行）压成一份 JSON，
落到 `<appLogDir>/diagnostics-<时间>.json` 并复制到剪贴板。它不联网、不调模型，
用户可以直接把文本发给支持人员。

> 诊断包默认脱敏，所以路径是 `<home>\...` 而不是真名；需要精确路径时按日志里同一行
> 的上下文对回本机即可。不要把未脱敏的日志贴进公开 issue。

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
- YAML 源常驻，交互与用例页一致：「整个文件」默认就是编辑器（CodeMirror 6：行号、YAML 高亮、
  当前 group 高亮、停顿后自动保存、冲突三选、定位），没有额外的「编辑」开关；编辑器只读写磁盘
  原文，文档归编辑器所有——保存回执与 workspace 推送都不会重写内容，光标、选区、滚动位置不跳；
  只读 profile 下编辑器只读、改用「外部打开」；
  `fs.readText` 统一返回 LF 文本，保存时由宿主按原文件恢复逐行换行与 UTF-8 BOM（混用
  CRLF/LF 的文件不会因为改一个字被整体归一），关窗时先写回防抖窗口里最后几次按键；
  「当前组」是只读片段，凭据默认遮罩（可显式显示原文），支持换行、定位与复制；
- 列表只保留数据组 / 参数条数 / 校验 / 绑定 / 凭据 / Git 状态点，行内动作是复制 YAML；
- 环境 `beta / alpha / prod`（`all` 为只读聚合），`prod` 只读且禁止 UI 自动化；
- 详情常驻右侧：概览 / 参数行 / 引用测试 / Git；源码已上移到 YAML 面板，不再重复；
- Git 状态按文件粒度，由 `src/features/git` 提供；历史来自真实 Git；
- 树宽、收起状态、源列/导航列比例保存到 localStorage，分隔条可拖动、双击复位；
- 数据来自 `workspace.get` 的 data 投影（`features/workspace/v2.ts` 映射成页面形状）；YAML
  全文在打开源面板时通过 `fs.readText` 按需读取，静态校验 `issues` 已随投影下发，本地草稿
  仍在前端计算，新增数据组只生成内存草稿；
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
│   └── yaml-source.ts            # group 范围、文件级遮罩 + pytest 片段
└── components/
    ├── data-page-head.tsx        # 标题 + 环境 + 工具栏（同一行）
    ├── data-toolbar.tsx          # tab / 搜索 / 字段·凭据·Git 筛选 / 排序 / 新增
    ├── data-file-tree.tsx        # 可调宽、可收起的文件树
    ├── data-yaml-panel.tsx       # 常驻 YAML 源（整文件/当前组，两视图常驻只切可见性）
    ├── data-table.tsx            # 单行数据组列表
    ├── data-detail-panel.tsx     # 常驻详情外壳与页签
    ├── data-detail-sections.tsx  # 概览 / 参数行 / 引用测试 / Git
    ├── data-footer.tsx           # 范围与索引 JSON 导出
    ├── data-badges.tsx           # 来源 / 校验 / 形态 / 凭据徽标
    ├── data-ai-panel.tsx         # AI 助手
    └── new-group-dialog.tsx      # 新增数据组草稿
```

分隔条组件 `src/components/pane-resizer.tsx` 与用例页共用。

## 项目页面

`src/features/projects/` 只做「当前运行环境 + 项目配置」：

- **项目配置**（根 + 本机 Python 解释器）是事实来源，存在应用数据目录
  （`<appData>/projects.json`）；解释器只存在本机，不写进项目目录；
- 内置引擎项目不再生成 `.autotest/autotest.project.yaml`；旧版本留下的文件仅兼容读取
  （应用数据还没有根时用来补根），页面不手写、也不把它当事实来源；
  旧的项目根位置 `autotest.project.yaml` 已不再读取，只提示可以删除；
- 根由用户在页面里增删（类型 / id / 路径），不按 `tests/`、`test_data/`、`src/` 这类
  引擎约定目录发现——引擎的目录结构不代表项目的测试用例 / 测试数据结构；
- 顶部展示当前项目根、内置引擎（名称 / 版本 / profile / 解释器）；
- 「根（读写边界）」列出 `project.roots` 的 id / 类型 / 相对路径 / 绝对路径 / 可写；
- 「项目配置」卡的 **Python 解释器** 字段留空表示自动（`AUTOTEST_PYTHON` → 项目
  `.venv/venv/env` → 引擎 `.venv` → 当前解释器 → `PATH`），也可以点「探测」逐项查看候选的
  版本与 pytest（显式动作，打开项目时不会自动跑）；探测还会发现 poetry / conda / pyenv 的
  **项目外环境**（只在这时跑 `poetry env info -p` / `pyenv which python`，每个最多 2.5s），
  选中后保存为本机选择；运行、用例分析与体检共用这个解释器，它只存在 `projects.json`，
  不写进项目目录。`poetry --version` 本身不可用时（例如残留启动器指向已删除的包），
  探测会安静跳过 poetry、不影响其他候选，修好 CLI 后重新探测即可；
- 「项目配置」卡保存时调用 `project.config.set`，随后**自动重新打开项目**并按新根重读
  用例/数据（不要求用户再手动重开；重开失败时保留“重新打开后生效”的提示）；
  配置只写应用数据目录，项目目录不可写也能保存；
- 「体检」调用 `project.validate`，逐项展示引擎 / 解释器 / 工具链 / 根 / pytest
  配置 / Git 检查结果；`pytest.ini`（或 `[tool.pytest]`）的 `addopts` 已声明 `--junitxml` 时
  给 `warn` 并说明「应用运行时会用自己的结果路径，终端直接运行不受影响」；
- 工作区加载遇到 `E_TOOLCHAIN` 时，错误卡不再只说「数据加载失败」：它展示失败工具、实际
  解释器与 `hint`，并提供「修复运行环境」（`project.python.repair`：重新探测并写回可用解释器，
  不会自动联网）、只差 pytest 时的「安装 pytest」（显式 `pip install`）与「去项目配置」；
- 最近项目来自宿主会话状态（`project.recent`），可直接切换；
- 「添加项目」对话框先收测试路径（项目根目录，原生「浏览…」选择）和**多条**代码路径；
  随后在测试路径下扫描并预填测试用例、Page、测试数据目录（均支持多值，可继续增删）。
  Page Object 目录（`page` / `pages`）保存为 `code` 根。引擎不可选。填了根就先
  `project.config.set` 保存配置再打开，什么都不填则直接打开（已有配置的项目仍按已保存
  配置走）。**只支持
  pytest**：目录里没有 `autotest.engine.yaml` 也能用，`project.open` 会按 `pytest.ini` /
  `conftest.py` / `[tool.pytest]` / pytest 用例文件识别项目，自动使用内置 `builtin-pytest`
  引擎（不再把引擎 id 写进项目配置）、把扫描里互不重叠的前 3 个用例候选
  （`tests/` 与 `qa/` 两套套件都会保留，父目录覆盖的叶子会折叠）以及一个独立的 `testData`
  目录写成根；没有根也没有 pytest 证据的目录仍按只读（L0）打开。
  根 id 由路径末级自动生成，页面里仍可改；
- 弹窗里选中/输入测试路径后会调 `project.scan` 扫描目录（深度 ≤ 3、跳过依赖与缓存），按内置
  pytest 引擎的 `testPatterns` / `dataPatterns` 给出**带证据**的候选（如「3 个用例文件（test_login.py）」「git
  仓库」），并显示 pytest 识别证据。扫描不解析、不绑定、不报告引擎包，清单文件只按元数据忽略。
  测试 / Page / 数据 / 代码四组各取第一条自动预填并提示「已按目录
  结构预填，请核对」；预填按字段处理，手工改过的那一组不再被覆盖（先配置代码路径、再选测试
路径也能正常填充其余三组）。每条路径还会用 `project.paths` 当场检查是否存在，写错立刻变红并挡住提交；
- Tauri 端通过 `tauri-plugin-dialog` 提供原生目录选择器，浏览器预览里 `pickDirectory` 直接
  返回 `null`（不会给一个点了没反应的按钮）。

```text
src/features/projects/
├── project-page.tsx               # 页头 / 状态编排 / 体检 / 最近项目
├── lib/
│   ├── project-view.ts            # 纯展示逻辑：检查项分组、根分组、配置草稿校验
│   ├── add-project-form.ts        # 添加项目表单：多值路径 → 根、自动 id、校验、选择器折回
│   └── pick-directory.ts          # 原生目录选择器（Tauri dialog；浏览器返回 null）
└── components/
    ├── project-identity-card.tsx  # 项目名 / 根路径 / 运行状态
    ├── runtime-card.tsx           # 运行环境（只读：版本 / profile / 解释器）
    ├── root-list-card.tsx         # 根（读写边界）
    ├── validation-card.tsx        # 体检结果
    ├── project-config-card.tsx    # 项目配置编辑器（根 + 解释器 → 写应用数据配置）
    ├── recent-projects-card.tsx   # 最近项目（可切换）
    ├── open-project-dialog.tsx    # 添加项目：根 + 多值用例/数据/代码仓库
    └── project-switcher.tsx       # 侧栏顶部项目切换：切换 / 添加
```

旧的项目配置页（多项目 / 多路径 + localStorage 配置 + 目录识别）已整体删除。旧的「项目路径
自动扫描」Rust 命令（`inspect_project_path` / `discover_project_paths`）也已删除。

设计与迁移背景见 [`../docs/project-path-config-design.md`](../docs/project-path-config-design.md)
（历史文档，已被当前「应用数据配置 + 内置引擎」模型取代）。

## 引擎（内置，无管理页）

只支持 pytest：`builtin-pytest` 随包发布，是应用级能力；`project.open` 在项目配置了根或
有 pytest 证据时自动使用它。宿主不再保留引擎注册表、信任记录、项目级引擎绑定或绑定相关
载荷字段（项目级 `engineId` / `trust` / `engine.trusted` / `source` / `registry` / 扫描的 `engines`；
运行账本与适配器状态里的引擎 id 仍保留）；
侧栏没有「引擎」页，也没有注册 / 绑定 / 信任 / 停用入口；项目页的「运行环境」卡只读展示
引擎版本、profile 与解释器。用户侧与引擎相关的操作只剩「项目配置」里的 Python 解释器
（探测 / 填写），以及运行或体检失败时的「去项目配置」提示。

## 用例管理页面

`App.tsx` 通过侧栏在测试数据、项目、用例管理与运行中心之间切换，用例页为
`src/features/cases/case-management-page.tsx`：

- 一行 = 一个 pytest nodeid；数据来自 host-core 的 `workspace.get("cases")` 投影；
- 四栏：用例模块树 → 用例源码 → 用例列表 → 常驻详情（无 Sheet）；
- 列表只保留用例 / 参数实例 / 运行状态点 / 复制命令，其余事实在详情里；
- 快捷筛选：无跳过条件 / 跳过 / 未运行 / 失败 / 待完善 / 需关注；与 marker、跳过类型、数据绑定、Git 维度组合；
- 详情页签：数据 / 执行 / Git；源码常驻左侧并在选中时按需读取，Git 概览与历史来自 `features/git`；
- 「新建」按内置引擎的 `authoring.create` 模板渲染表单：`cases.templates` 取模板与 label/help，
  `cases.create` 渲染、校验并写文件；成功后重算 cases 并把范围切到新文件；
- 空态按原因分支，不写文件：没有运行引擎 → 「去项目配置」（配置根或打开 pytest 项目后
  自动使用内置引擎）；内置引擎没返回用例 → 提示核对解释器与用例根；索引 0 条 → 分清「没声明用例根」和
  「根里没有用例文件」，前者去项目配置，后者给「新建用例」（文件误删时从 Git 恢复）；
- 运行：勾选后走宿主 `run.start`（结果写入账本，运行中心随事件刷新；单次最多 100 条）；启动失败时
  `E_TOOLCHAIN` 的提示会带解释器路径与「去项目配置」入口，其他失败按普通告警提示。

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
│   ├── case-empty.ts             # 空态文案与出口（纯函数，单测覆盖）
│   ├── case-source.ts            # 源码切片（全文由 fs.readText 提供）
│   └── clipboard.ts
└── components/                   # head/toolbar/tree/table/code/nav/detail/badges/ai/create/gate
```

## 运行中心页面

`App.tsx` 通过侧栏在测试数据、项目、用例管理与运行中心之间切换。运行中心为
`src/features/runs/run-center-page.tsx`，数据来自宿主的**运行账本**：

- 来源：`workspace.runs` 返回的账本文档（`<appData>/runs/<engineId>/<runId>.json`）；
  命令运行由宿主执行后写入，CI 结果用「导入」写入；
- 结果解析：当前只支持 JUnit（清单 `execution.results.format`）；解析后按 `resultKeys`
  与用例清单关联，未匹配的条目进 `unmatched`；
- 导入：运行中心「导入结果」只提供「按引擎清单 / JUnit」两个选项，走 `run.import`；
  只写账本、不启动进程、导入的运行不能再次运行；
- 页面：左运行列表（可拖宽，只显示状态、名称、时间、通过/失败/跳过计数与耗时）+ 右详情
  （用例 / 套件 / 日志）；运行列表支持搜索、状态、排序，用例页签支持搜索、状态、套件筛选、
  排序与分页；日志页签集中放运行命令、run.log 与运行产物；概览页签已移除（与头部统计重复）；
- 用例展开行：只在有步骤、消息、trace、stdout 或附件时可展开；不展示账本不提供的描述、
  标签、负责人等字段；
- 附件：文本 / JSON 内联预览；图片点开时经 `run.attachment`（`runId` + `path`）读取账本
  artifacts（`reference` 模式按账本记录的结果目录回落），>16 MB 拒绝；
- 不猜：账本没记录的命令 / 环境 / Git 不伪造；命令来自清单生成的 argv（适配器模式为
  适配器回报值）；
- 轮询瘦身：`run.status` 默认只返回状态/计数，不读也不带日志尾；诊断需要时显式
  `includeTail:true`。完整日志走 `run.log`，响应只带 `runId/text/path/lines`（无 `chars`）；
- 页面不执行用例、不写产物；`run.finished` 到达后自动重取账本。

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
└── components/                   # head/toolbar/list/detail/case-detail/cases/suites/log/artifacts/status/empty
```

```powershell
cd desktop
npm run test:runs                  # 运行中心纯函数单测
```

页面结构与交互设计见 [`docs/run-center-page.md`](../docs/run-center-page.md)——该文写于 v1
Allure 聚合时期，**数据来源已改为账本/JUnit**，Allure 聚合规则不再适用。

## 实时数据层（文件服务 + 文件监听 + v2 工作区）

桌面端不再有编译期数据快照，也不再有整包 `reload_snapshot`。数据由宿主（Rust）通过类型化命令提供：

```text
src/features/workspace/
├── types.ts                    # WorkspaceState / CasesProjection / Delta / ErrorCode
├── client.ts                   # 唯一 IPC 出口：project/engine/workspace/fs/run
├── v2.ts                       # v2 载荷 → 展示形状（cases/data/git）
├── store-core.ts               # 纯 reducer（Node 单测）
├── store.ts                    # useSyncExternalStore + 事件桥 + 项目生命周期
├── file-source.ts              # 按需文件缓存（LRU）
├── use-file-source.ts          # React hook
├── use-recent-projects.ts      # 最近项目（宿主状态）
└── components/
    ├── workspace-controls.tsx  # 失败提示条 + 运行中心「重新扫描」按钮
    └── workspace-status.tsx    # 加载骨架 / 不可用 / 失败重试
```

- **启动**：`project.open` → `workspace.open` → `workspace.get("data")`；`workspace.get` **阻塞到
  Analyzer 分析完成**才返回，只有完成或真实错误（没有后台构建轮询，也没有构建进度合并）。
  cases 与 git 随后按需读取，runs 由运行中心按需取。一个按需启动的 Analyzer 进程同时服务
  cases/data，不是每域一个常驻 worker。
- **失败语义**：Analyzer / 命令失败返回结构化 `code · stage · message`；watcher 重建失败时
  `workspace.build` 的 `state:"error"` 会让页面显示错误横幅。v2 不再使用 `AUTOTEST_BUILD_*`
  的超时/重试预算。
- **增量**：watcher 只监听项目声明的根与清单 `analysis.globalInputs`；`workspace.changed` 只报
  变化的域（`changed:{kind:true}`），前端按域重取 `workspace.get`，git/runs 由前端自行重取。
  同版本复用旧切片，筛选、选中、分栏不丢。
- **投影瘦身**：data 投影不携带参数行，也不带 UI 不消费的 `id/source` 和默认值；字段压缩为
  `columns: [{name, type?, secret?}]`（只有非默认 `type`/`secret:true` 才出现），`bindings`
  省略空的可选字段。前端 `v2.ts` 同时兼容旧完整形状。cases 投影按文件去重（`keyPrefix`、省略
  重复 title/tags）。复制 YAML 等需要参数值时按 group 调 `workspace.data.rows`。数据表、文件树
  与用例模块树都虚拟滚动：只渲染视口内的行，键盘按行号移动后滚动再聚焦。
- **投影缓存**：宿主按 kind 的 revision 缓存完整 `workspace.get` 结果并返回共享 `Arc`；同版本
  重复打开/切页不再重新构造并深拷贝全部 group/case，revision 变化才重建。
- **分析缓存**：引擎适配器把 cases/data 缓存写在项目内 `.autotest/cache`（不写引擎包，也不在
  appData）；v1 的 `semantic-cache/` 与 `support-manifest.json` 已不存在。
- **按需源码**：cases 投影只有行与行号范围；代码面板/YAML 面板打开时用 `fs.readText` 取全文，
  按内容 hash 缓存。
- **手动刷新**：`Ctrl+Shift+R` = `workspace.refresh`（清空并重建指定分析域，
  没有 `force` 参数）；用例页 / 测试数据页头不再放「重新扫描」按钮，运行中心仍保留该按钮；
  git/runs 由前端在刷新时另行重读；失败保留旧数据并显示错误条。
- **浏览器预览**：没有宿主通道时明确显示「数据通道不可用」，不再内置演示数据。
- **项目切换**：当前项目根变化时重新 bootstrap（`project.open` 会停旧 watcher、关旧适配器）；
  旧 workspaceId 的事件被丢弃；已经启动的 command 运行不会被切换取消。
- **为什么解析在引擎**：pytest 收集、`skipif`/`parametrize` 实例、`yaml_data` 绑定与定义行号
  只有 pytest 能拿到；数据页优先用 PyYAML，项目环境只有 pytest 时退回引擎内置的 stdlib
  YAML 子集解析器（不支持块标量 / 锚点，遇到时报该文件的警告而不是让分析器崩溃）；
  宿主只做文件服务、监听、账本、结果解析与协议；分析与运行由引擎适配器负责。

v1 数据层的完整设计（含性能基线）见 [`docs/workspace-data-layer.md`](../docs/workspace-data-layer.md)
——该文是**历史文档**，现行契约见 [`docs/host-architecture-v3.md`](../docs/host-architecture-v3.md)。

## Git 状态（用例页 / 数据页共用）

Git 是“是否提交 / 是否合入”的唯一事实来源，前端不手工维护状态字段。

- 状态：已合入 / 待合并 / 未提交 / 已暂存 / 有改动 / 已删除 / 已忽略 / 有冲突 / 未收录；
- 粒度：**文件**；同一文件内的多条用例、多个 YAML group 共享状态；
- “合入”= 文件内容已出现在远端默认分支（如 `origin/main`），不表达 PR 评审状态；
- 数据由 `workspace.git` 提供（宿主 `git status` 原样透传）；git 不是 `workspace.changed`
  的域，窗口重新聚焦或手动刷新时重新读取；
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
cargo test --manifest-path host-core/Cargo.toml   # 宿主测试，含与 Python 参照实现的逐字段对拍

cd desktop\sidecar
..\..\.venv\Scripts\python -m pytest tests -q   # 仅参照实现自身
# 参照实现冒烟（不是生产路径）：无清单的 pytest 项目 → 打开/收集/整包跑/按用例跑/体检/解释器探测
..\..\.venv\Scripts\python ..\scripts\smoke_pytest.py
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

当前 `App.tsx` 通过 `React.lazy` 把四页拆成独立 chunk（测试数据 / 项目 / 用例 / 运行中心），入口 HTML 只预载外壳与 vendor；当前页在 `App` 挂载时即开始取包，与工作区打开重叠，加载完成后四页仍同时常驻挂载、用 `hidden` 切换（卸载会丢草稿、筛选和详情状态）。用例页与数据页通过 `active` 门控各自全局快捷键。`App.tsx` 是唯一外壳入口，负责调度四页、侧栏计数、设置、AI 面板与跨页定位。

拆包后本机 `npm run build` 产物：入口 JS `405.11 kB → 120.16 kB`（gzip `115.52 → 37.96 kB`），初始 CSS `139.44 kB → 102.52 kB`（gzip `23.09 → 17.00 kB`）；页面 chunk 为 project `30.31 kB`、run `49.67 kB`、catalog `81.13 kB`、cases `89.95 kB`，另有按需加载的共享页内 chunk。此处只比较构建体积，未做桌面进程端到端冷启动计时。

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
- 业务按钮：`actions` 数组声明，图标按钮 + tooltip；新增按钮不需要动窗口逻辑。
  「运行中心」与「AI 助手」固定显示在窗口控件（最小化）左侧，四个页面共用；当前页没有 AI 面板时
  AI 入口保留但置灰。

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
- `build.rs`：`tauri_build::AppManifest` 声明全部应用内命令，Tauri ACL 因此对应用命令生效
- `capabilities/default.json`：`core:default`、`decoration:*`、拖动/最大化，以及自动生成的
  `allow-activate-window-chrome` / `allow-open-path` / `allow-export-diagnostics` / 全部 `allow-host-*`
- `tauri.macos.conf.json`：`titleBarStyle: Overlay` + `hiddenTitle: true`
- Tauri 锁在 `2.12.5` / `tauri-build 2.7.4`：插件 3.0.5 在 Linux 固定 gtk 0.18，而 Tauri 2.13 需要 gtk 0.19

## AI 侧面板与设置

- `src/features/cases/components/case-ai-panel.tsx`：用例管理页的 AI 面板，含上下文、引用用例、动作、来源行、快捷提问；≥1351px 停靠 344px，1221–1350px 停靠 280px，≤1220px 改为悬浮卡片。收起时加 `inert`，会话保留；关闭后焦点回到触发按钮，「打开源码」只在有活动用例时可用。
- `src/components/settings-sheet.tsx`：右侧 Sheet，含外观、引擎状态、快捷键、关于；侧栏「设置」与 `Ctrl+,` 打开同一个面板。
- 快捷键：`Ctrl+B` 侧边栏（shadcn 内置）、`Ctrl+J` AI 面板、`Ctrl+,` 设置、`Ctrl/Cmd+K` 或 `/` 聚焦用例搜索。用例页与数据页常驻，快捷键只由可见页响应；项目页 / 运行中心没有 AI 面板与全局快捷键（标题栏 AI 入口仍显示，置灰不可用）。
- 主题：`src/components/theme-provider.tsx`（light / dark / system，存 `localStorage`）。没有用 `next-themes`：它会在客户端渲染 `<script>`，React 19 会报 "script tag while rendering"，且该脚本在纯 SPA 里不会执行。
- 用例页 AI 回复目前是本地预置文案，接入真实 AI 服务后替换 `CaseAiPanel` 的 `send()` 即可；两个 AI 输入框都判断 `isComposing`，中文输入法回车选词不会误发送。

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
- `src-tauri/build.rs`：用 `tauri_build::AppManifest` 声明命令表；没有它应用内命令对所有窗口放行，
  权限文件就只是装饰
- `src-tauri/capabilities/default.json`：`core:default` + 窗口装饰/拖动 + 每条命令的
  `allow-*`（由 `build.rs` 生成到 `permissions/autogenerated/`，已 gitignore）
- `src-tauri/src/lib.rs`：注册 `tauri-plugin-decoration`、`activate_window_chrome`、`open_path`、诊断命令与全部 `host_*` 命令；`open_path` 走 `ShellExecuteW`（不经 `cmd /C start`），并拒绝
  命令元字符、控制字符与 UNC 路径
- `src-tauri/src/host/mod.rs`：宿主状态、项目/文件/Git/工作区/运行命令；事件经 `host:event` 转发到 WebView
- `src/lib/host.ts`：前端宿主错误类型与事件桥：`HostError` / `HostEvent` / `onHostEvent()` / `exportDiagnostics()`
- `src-tauri/icons/*`：由 `app-icon.png` 生成

## Python sidecar（仅 parity 测试参照）

生产运行时不会启动 sidecar，也没有 `rpc` 命令；WebView 只调用 `host_*` 类型化命令。
`desktop/sidecar` 仅用于 `desktop/host-core` 的 parity 对照与 conformance 契约测试，不参与打包。

- **传输**：NDJSON + JSON-RPC 2.0 over stdio；协议版本是 `1`，与适配器握手协议 `2.1` 不同；
- **与生产宿主的差异**：参照实现仍保留项目级引擎绑定、注册表、信任记录、descriptor 自动生成与扫描引擎包发现；
  生产宿主把 pytest 引擎当成应用级能力，项目只保存根与解释器，没有注册、信任或项目级绑定；
- **协议文档**：[`sidecar/README.md`](sidecar/README.md) 与 [`../docs/sidecar-protocol.md`](../docs/sidecar-protocol.md)（均标注历史/测试用途）；
- **测试**：`cd sidecar && ..\..\.venv\Scripts\python -m pytest tests -q`；宿主侧对拍见
  [`docs/host-architecture-v3.md`](../docs/host-architecture-v3.md)。

## 注意

- 默认入口是测试数据页 `src/features/catalog/catalog-page.tsx`；侧栏“用例管理”切换到
  `src/features/cases/case-management-page.tsx`，“项目”切换到
  `src/features/projects/project-page.tsx`，“运行中心”切换到
  `src/features/runs/run-center-page.tsx`；
- 首屏数据：`workspace.open` 后按需读 `workspace.get("data")` / `("cases")`，git 与 runs 由页面
  按需读取；没有编译期数据快照，也没有后台构建轮询；
- 增量数据：文件监听推送 `workspace.changed`（只报变化的域），前端按域重取 `workspace.get`；
  git/runs 由前端自行重取；源码/YAML 全文按需 `fs.readText`；
- 四个页面同时挂载，用 `hidden` 切换；用例页 / 数据页 / 运行中心通过 `active` 门控 `body`
  class 与全局快捷键；
- 新增数据源时扩展引擎适配器（清单 + `analyze`）与 `features/workspace/v2.ts` 的映射，不改页面
  组件的筛选/详情逻辑；
- 单用户/单机：无登录、无租户、无团队；密钥后续走 OS Keychain；
- Python 引擎的完整文档在 [`../engine/README.md`](../engine/README.md)。
