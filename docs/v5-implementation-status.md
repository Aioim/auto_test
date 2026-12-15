# V5 实施进度

> 对应方案：[V5 工作区与测试执行统一方案](v5-workspace-solution.md)
>
> V5 首期核心已完成：工作区模型、原生配置解析、pytest 执行核心、后台扫描与进度事件、
> 语义索引、V5 运行中心、V5 用例/数据浏览、V5 文件/编辑器/Git、运行附件与执行变体，
> 以及应用外壳的 V5 化和旧引擎代码/资源清理。剩余事项见“后续可选与已知限制”。

## 已完成

### 工作区与扫描

- 新的 V5 状态目录，默认 `%LOCALAPPDATA%/autotest`（macOS/Linux 按方案），支持
  `AUTOTEST_STATE_DIR` 覆盖；不读取 `projects.json`、`.autotest`、旧引擎注册表/信任记录。
- `Workspace → Component → TestScope` 模型，带稳定 ID、alias 外的路径身份、证据和置信度。
- Git 感知枚举：`git ls-files`（tracked + untracked、遵循 ignore）、嵌套仓库/子模块、
  无 Git 有界遍历；不向 Git 根静默扩张，跳过符号链接、依赖/构建/缓存目录。
- 清单发现：Node/pnpm/nx/turbo/lerna、Python（pyproject/setup/requirements）、
  Java（Maven/Gradle）、Go、Rust/Cargo、.NET；monorepo 根为容器，fixtures/examples
  假清单不生成组件，除非用户显式声明。
- 作用域发现：pytest 配置/测试、Node 系（Playwright/Cypress/Jest/Vitest）、
  Java、Go、.NET、Cargo test；pytest 为首期可运行适配器，其余明确标记为仅识别。
- 组件角色与多端标签、证据、置信度；缺失目录保留模型并标记 `missing`；重扫保留组件/作用域 ID。
- 扫描任务化：添加/重扫在后台线程执行，提供阶段进度、百分比、120 秒超时和协作式取消；
  文件遍历、Git/子模块枚举和分类阶段都会检查取消/超时，结构页显示进度并支持取消。
- 添加/重扫异步命令启动后台监视线程，通过 `workspace.scan.progress` 和
  `workspace.scan.done` 推送 ScanJob；结构页订阅这两个事件并在订阅后读取一次当前
  job 以覆盖极快完成的情况，不再依赖固定频率轮询。
- 扫描仍只执行宿主代码：取消发生在目录/文件枚举和阶段边界，正在运行的单个 `git`
  子进程不会被强杀。
- 可选 `autotest.toml`：标签纠正、语义根、变体、显式命令、外部路径授权；结构页“标签纠正”
  只会在用户点击时写入该文件，不生成其他项目文件。

### 运行时与配置解析

- 运行时按组件+语言解析：显式选择 → 从作用域配置根向上到 `envRoot` 的项目 venv →
  全局 PATH；项目 venv 存在但缺 pytest/版本不满足时失败关闭，不退回全局 Python；
  不使用引擎 venv、`VIRTUAL_ENV`、`AUTOTEST_PYTHON`。
- 探测在临时目录用 `-I` 启动解释器，要求 Python >= 3.11、pytest >= 7.0。
- pytest 原生解析：宿主释放轻量插件，由 pytest 自己合并 ini/pyproject/tox/setup.cfg/
  conftest/插件并给出 rootdir、inipath、testpaths、markers、addopts、python_*、
  插件列表；解析在 `pytest_configure` 后退出，不收集测试。
- 解析结果写入 scope 的 `resolved.json`，包含来源链、配置输入指纹、运行时摘要、过期标记；
  配置/运行时变化后重新读取会标记 stale。工作区外 rootdir/配置/testpaths 需
  `autotest.toml` 的 `externalPaths` 显式授权。
- 结构页可显示运行时、候选解释器、解析结果与来源；可选择/清除显式解释器。
- 执行配置变体：`autotest.toml` 的 `variants` 支持 id、args 和 env；运行请求可指定
  profile，宿主按 id 查找变体，找不到时返回 `E_V5_PROFILE_NOT_FOUND`。变体参数追加到
  pytest 目标之前，env 在宿主内部变量设置前注入；Run 记录保存 profile，运行指纹包含
  profile 的 args/env，结构页运行面板提供配置选择器，运行详情显示配置徽标。

### pytest 执行核心

- 运行单元 = scope（默认尊重项目 testpaths）；本次可追加 marker/keyword/targets、超时。
- 宿主内嵌事件插件为第一结果源；xdist controller 侧聚合设计（worker 不写事件文件）。
  事件缺失时使用宿主写出的 JUnit 降级源，并明确标记 `resultSource=junit` 和缺失详情。
- 每次运行只有一条规范 Run 记录，写入工作区状态目录；
  `queued/running/passed/failed/no-tests/canceled/timed-out/interrupted/error` 状态、
  退出码、命令、运行时、逐用例结果、日志、事件/JUnit 路径和计数。
- 每作用域运行锁、跨进程锁文件、心跳与遗留 `running` 记录恢复；
  取消、超时、进程树终止（Windows `taskkill /T`，Unix 独立进程组 + 负 pid 终止）；
  pytest 缓存和 pyc 重定向到状态目录。项目 conftest 插件与宿主事件插件已有真实运行共存测试。
- 结构页作用域内提供运行、marker/keyword、停止、最近运行和用例结果展示。

### 运行中心（V5）

- 全局运行中心已改为读取 V5 规范 Run 记录，按当前工作区的全部作用域聚合；不再按
  engineId 或旧账本组织历史。
- 支持工作区切换、状态/作用域筛选、run id/目标/marker/作用域搜索、逐用例结果
  搜索与状态筛选、日志页、重跑和取消；运行中按规范记录轮询刷新。
- 侧栏“最近运行”和运行计数也由 V5 运行中心回填；旧运行中心页面不再挂载。
- 运行详情增加“对比”页签：可与同一作用域的任意终止运行对比。默认选择当前运行之前
  最近的一次同作用域运行；显示两边状态/耗时、计数差值，以及按 nodeid 的用例变化
  （新增、移除、状态变化、未变），默认只显示变化，单次最多列出 500 条差异。
- 用例结果支持“按文件分组”的套件视图；每个分组显示文件路径和用例数，分组仅作用于
  当前筛选结果。用例行展示 setup/call/teardown 阶段结果、stdout、stderr 以及
  pytest report sections（步骤/输出分段）。
- 运行附件：运行子进程环境变量 `AUTOTEST_ATTACHMENTS_DIR` 指向本次运行的附件目录；
  运行结束后宿主递归收集普通文件（跳过符号链接，最多 500 个）并在 Run 记录中列出
  name/size/MIME。运行中心的“附件”页签可按需读取文本和图片（预览上限 2MB）并显示
  二进制附件的元数据。
- 每次运行结束写入最终记录后自动执行作用域级保留策略：最多保留 50 个终态运行，
  运行目录总大小不超过 2GB；超出时从最旧的终态记录开始删除整个运行目录，当前运行和
  非终态记录不会被删除。
- 取消支持跨进程：同进程运行通过内存管理器取消；其他进程可在运行目录写入取消标记，
  运行线程在下一次轮询时终止进程树。已结束、不存在或运行锁失效的运行返回不可取消，
  最终记录写入前清理取消标记。运行中心和结构页运行面板都传入工作区/作用域/运行 ID。
- 当前未提供旧记录格式展示。

### 用例与数据索引（V5 语义层起步）

- 内置 pytest 语义适配器由宿主状态目录释放，使用项目运行时执行；不依赖引擎清单/引擎根。
- 动态收集通过 pytest `--collect-only` 完成，并用 AST 补充源码范围、fixture/yaml_data 绑定；
  该步骤会加载 conftest/测试模块，因此只由用户在结构页显式点击触发，不会自动运行测试。
- 收集期会校验 `yaml_data(file, group)` 绑定的目标：目标数据组不存在时输出
  `BINDING_GROUP` 错误诊断，带绑定所在的测试文件、marker 行号和测试函数名；
  目标存在的绑定不产生该诊断。
- 用例 key 使用 pytest nodeid，与运行事件/JUnit 结果映射共享同一键；索引包含用例文件、
  key/title、定位范围、markers、参数和绑定信息。
- 数据索引解析数据根下的 YAML 组，产出组、列、行、行数、labels、desc 和 bindings；
  同时计算静态数据校验：空组、首行字段不一致、未被测试函数使用的字段、明文凭据和
  缺少 desc/id。校验结果随组写入 `issues`/`issuesReady`，并输出 `secretPaths`。
  扫描会把作用域下探测到的常见数据目录（`test_data/test_cases`、`test_data`、
  `data`、`testdata`、`fixtures`）写入 `dataRoots`；`autotest.toml` 的 `dataRoots`
  覆盖仍然优先。已有工作区需要重新扫描后，自动探测的数据目录才成为可写根。
- 分析结果写入作用域状态目录的 `semantic/analysis.json` 与 `semantic/summary.json`；
  语义 provider 缓存、pytest 缓存和 pyc 都在状态目录，分析不向项目写宿主文件。
- 结构页作用域内可手动“分析用例与数据”，显示用例/数据计数、诊断，并可预览用例 key
  与数据组；完整用例/数据页已分别迁移到 V5。
- 过期判断覆盖适配器版本、配置解析指纹和已记录输入文件的内容变化；新增文件需要在
  重新分析后进入索引。
- 语义适配器当前为 `v5-pytest-4`；旧版本生成的索引会因适配器版本变化标记为过期，需要
  重新分析才能获得数据校验和 secret 标记。

### 用例页（V5）

- 侧栏“用例”入口已替换为 V5 用例页，按工作区/测试作用域浏览语义索引；不再使用旧的
  engine 投影或旧账本。
- 支持按 key、标题、文件、marker 搜索，按文件/marker/最近运行结果筛选，查看用例标题、
  nodeid、文件行号、markers、参数、skip、fixtures、decorators、doc 和函数定义片段。
- 套件/资产分类：套件优先取 `e2e/api/unit` marker，其次按路径段推断，无法证明时为
  “其他”；资产按 feature/story 归为“业务标签”，无业务标签的 e2e 归为“示例”，其余为
  “框架自测”。列表、详情和筛选器使用同一套派生逻辑。
- 用最近一次 V5 Run 的用例结果回填用例状态；可用所选用例的 nodeid 作为目标启动 V5 运行，
  并跳转到 V5 运行中心查看。该作用域最近运行仍在进行时会禁用重复启动。
- V5 数据页的绑定引用可以跳到 V5 用例页；用例页在当前作用域已有索引时会按
  nodeid 定位，否则只打开用例页。
- 用例列表支持多选和“全选当前”：可勾选任意用例，按当前筛选批量“运行所选”；
  目标按 nodeid 去重后交给同一次 V5 运行，单次最多 200 个目标，作用域已有运行在
  执行时禁用。切换工作区/作用域会清空选择。
- 用例页提供“新建用例”：读取宿主内置 `pytest-case` 模板，填写模块目录、用例名和
  标题后，在已有 `testPath` 下创建 `test_<name>.py`。文件只落在可写根内，父目录必须
  已存在，不能覆盖已有文件；标题通过 JSON 字符串字面量写入 Python 源码。创建后自动
  重新分析语义索引并定位到新用例；分析失败时保留已创建文件并提示重新分析。

### 数据页（V5）

- 侧栏“测试数据”入口已替换为 V5 数据页，按工作区/测试作用域读取语义索引中的
  YAML 数据组、列、行和 binding；不再使用旧 engine 的数据投影。
- 支持搜索数据组、查看组文件/描述/环境/行数，搜索任意列并浏览行；绑定列表显示
  params/fixtures，并用 testFile/className/testName 构造 nodeid、带作用域跳转到
  V5 用例页。
- 数据根、组 ID、行号、列类型和顶层字段 secret 标记均来自语义分析；数据页会遮罩
  顶层 secret 列，并显示组的错误/提示数量和校验详情。嵌套明文字段通过 secretPaths
  给出警告，但表格暂未做嵌套路径级遮罩。
- 数据页可打开同一 V5 源码编辑器编辑数据组所在文件，保存后索引标记为需要重新分析；
  数据源切换仍然待迁移。
- 数据页提供“新建数据”：使用宿主内置 `pytest-data` 模板，在已有 `dataRoot` 下创建
  只含单组的 YAML 文件，填写文件名、组名、说明和可选字段。文件名为单个文件名并自动
  补 `.yaml`，组名和说明写入时会做 YAML/JSON 字符串转义，字段必须为有效标识符；不会
  创建目录或覆盖已有文件。创建后自动重新分析并选中 `<file>#<group>`。

### 文件、源码编辑与 Git（V5 起步）

- V5 文件命令按 V5 工作区作用域读写文件：读取允许工作区内普通文本文件，写入默认只允许
  作用域的 `testPaths`/`dataRoots`；只有 `allowCodeEdits` 为真时 `codeRoots` 才可写。
- 写边界包含规范化路径、拒绝 `..`/绝对路径、拒绝符号链接越界、拒绝 `.git`/依赖/缓存/
  构建目录；文件不存在、非普通文件、二进制、超限和只读都会返回稳定错误码。
- 写入采用版本乐观锁（`expectedVersion` → `E_V5_FILE_CONFLICT`），保留原文件 BOM 和
  EOL；每次成功写入把旧字节快照放在 V5 状态目录的 `workspaces/<id>/edits`，
  “撤销”可逐次恢复最近快照。
- 编辑内容在 700ms 防抖后作为草稿写入状态目录的 `workspaces/<id>/drafts`，不写入项目；
  重新打开文件时如果草稿与磁盘内容不同，提示“恢复草稿/丢弃草稿”，恢复时会按草稿基线
  版本继续做乐观锁检查。编辑器默认开启自动保存，停止输入 900ms 后按同一乐观锁写入文件；
  写入失败或冲突时暂停自动保存并保留草稿。应用关窗前通过现有 flush 注册表补写文件
  （自动保存关闭时改为补存草稿）。
- V5 Git 命令按组件的 VCS 根读取 `git status` 和当前文件 diff，供源码编辑器显示分支、
  脏状态和统一 diff；不包含提交、切换分支或暂存操作。
- V5 文件语法校验：Python 只做 `compile`（不导入、不执行项目代码），YAML 复用语义
  provider 的解析器并检查顶层 mapping，JSON 使用标准库解析；使用作用域选择的项目运行时。
  编辑器打开文件时自动校验，可手动校验当前未保存缓冲区，手动保存或撤销后也重新校验。
  自动保存到文件不会每次触发校验，编辑后结果会标记“内容已变化”。
- V5 用例页和数据页都可打开源码编辑器：自动保存文件、显式保存（Ctrl/Cmd+S）、
  草稿恢复、冲突提示与重读、撤销上次保存、查看当前文件差异；保存后会把索引标记为
  需要重新分析。自动保存可以在编辑器头部关闭，偏好保存在界面本地；关窗时若自动保存
  失败会保留草稿并阻止静默关闭。
- 编辑器新增“历史”面板：列出状态目录中该文件的保存快照（最多 20 个，按时间倒序），
  可恢复任一历史版本。恢复前会先把当前内容也保存为快照，因此误恢复可以再恢复回来；
   有未保存修改或待处理草稿时禁用恢复。当前仍不提供格式化和 Git 全量状态面板。
- 源码编辑器新增多步文本撤销/重做：按约 600ms 的输入会话分组，最多保留 50 步或约
  8M 字符，恢复时同时恢复选区；支持 Ctrl/Cmd+Z、Ctrl/Cmd+Shift+Z 和 Ctrl+Y，工具栏
  也有独立按钮。文件加载、保存快照恢复和采用草稿时清空文本撤销栈，与“撤销保存”和
  “历史”面板区分。
  源码编辑器当前仍只编辑已存在文件；新建用例由用例页模板完成，不提供删除文件或
  外部路径写入。

### 应用外壳（V5）

- 顶栏和侧栏现在只挂载 V5 的结构、用例、测试数据、运行中心与设置；旧的“项目配置”
  页面、项目切换器和“诊断”入口已从侧栏移除。
- App 不再导入旧 workspace store、最近项目 hook 或 project/validate 客户端，因此
  启动时不会再自动启动旧 sidecar/适配器，也不会再做旧项目投影的 bootstrap。
- 设置面板已移除引擎/适配器状态、启动/重启和引擎协议信息，只保留主题、快捷键和
  技术栈说明。
- 旧 `features/cases`、`catalog`、`editing`、`git`、`projects`、`runs`、`workspace`
  目录、旧前端测试和 `src/lib/engine-profile.ts` 已从前端仓库删除；共享的目录选择器
  和关窗 flush 注册表移到 `src/lib/pick-directory.ts`、`src/lib/edit-flush.ts`。
- 旧前端项目页/项目切换器/编辑/数据/运行页面不再存在于代码中。

### Tauri 命令面清理

- `tauri::generate_handler!` 已移除所有旧 `host_adapter_*`、`host_project_*`、
  `host_fs_*`、`host_edit_undo`、`host_draft_*`、`host_case_*`、`host_git_*`、
  `host_workspace_*`、`host_run_*` 命令，以及旧 `export_diagnostics`。
- Tauri 不再 `manage(HostState::default())`，setup 不再向旧状态挂 app handle，退出时
  不再调用旧 adapter shutdown；运行时不会创建或启动旧 sidecar/适配器。
- 删除 `src-tauri/src/diagnostics.rs` 和前端 `src/lib/rpc.ts`、`src/lib/diagnostics.ts`；
  `logging::tail_lines` 降为测试辅助。当前命令面只剩窗口 chrome、打开路径和 V5 命令。
- `src-tauri/src/host/mod.rs` 已重写为仅包含 V5 命令和阻塞任务辅助函数，旧 HostState、
  旧命令实现和旧测试全部移除。
- host-core 只保留 `error`、`fs`、`git`、`home`、`log`、`paths`、`textio`、`time`
  与 `v5`；旧 adapter、autobind、manifest、registry、trust、project、run、scan、
  supervisor、workspace、parity 等模块和旧后端测试已删除。V5 所需的小工具分别落到
  `home.rs` 和 `v5/junit.rs`。
- 删除旧 `engine/` 项目描述目录和 `desktop/resources/engines` 资源引擎包；Tauri
  `tauri.conf.json` 的 resources 映射同步移除。删除旧 `desktop/sidecar` 源码目录、
  `desktop/scripts` 和 `desktop/cli`；CI 改为 desktop + host-core 两个 job。
- `engine_bak` 目录保留为备份，没有从构建路径读取；`desktop/sidecar` 仍残留一个因
  Windows 权限无法删除的空 `pytest-cache-files-*` 目录，其余旧 sidecar 文件已删除。

### 测试与验证

- `cargo test --manifest-path desktop/host-core/Cargo.toml --lib v5:: --offline`
  覆盖状态、扫描、分类、覆盖配置、运行时失败关闭、原生解析、真实 pytest 运行、
  JUnit 降级、取消、超时、运行锁/中断恢复、后台扫描/取消/超时、语义索引与过期判断、
  文件边界/乐观锁/BOM/EOL/撤销、保存历史、草稿、语法校验、Git 状态与文件 diff、
  静态数据校验、收集期绑定校验、运行保留策略、跨进程取消、运行附件、变体、项目插件共存、
  xdist 条件集成测试、用例和数据模板等 70 项。
- `cargo test --manifest-path desktop/host-core/Cargo.toml --lib --offline`：当前保留的
  host-core 全部测试 131 项通过（含 V5 子集 70 项和通用 fs/paths/git 测试）。
- `npm run check`（typecheck、lint、flush/结构/用例/数据/运行 5 个前端测试文件和 vite build）通过；
  旧前端测试和测试脚本已随旧页面一起删除。
- 前端新增 `v5-cases.test.ts`，覆盖语义用例 payload 到视图模型的解析和按 nodeid
  合并最近运行状态。
- `v5-cases.test.ts` 同时覆盖 marker 优先/路径回退的套件分类和 feature/e2e 回退的资产分类。
- 前端新增 `v5-data.test.ts`，覆盖 binding nodeid、数据行搜索和组搜索。
- 前端新增 `v5-runs.test.ts`，覆盖运行对比的新增/移除/变化/未变分类、计数差值符号
  和按测试文件分组的套件逻辑。
- 后端新增草稿往返/状态目录隔离/只读根/大小上限测试；草稿基线版本在编辑器侧用于
  乐观锁冲突判断。
- 后端新增语法校验测试：验证 Python 语法错误、YAML/JSON 语法错误，并确认合法但含
  `raise` 的 Python 文件只被编译而不会执行。
- `cargo check --manifest-path desktop/src-tauri/Cargo.toml --offline` 通过。

## 后续可选与已知限制

以下事项不属于 V5 首期运行路径，作为后续可选能力或环境限制保留。

1. **编辑与页面迁移**：源码编辑器已接入用例页和数据页，支持自动保存文件、草稿、
   显式保存、撤销/单文件 diff、语法校验；数据页已有组级静态校验；用例页支持内置
    pytest 模板新建用例，并有保存快照历史和多步文本撤销/重做；数据页也能新建单组
   YAML 数据文件，并支持批量勾选运行。V5 页面暂不提供 AI 助手，旧前端 AI 面板代码
   已随旧页面删除。
2. **执行细节**：xdist 集成测试已加入，CI 安装 pytest-xdist；本地无 xdist 时跳过，
   需以 CI 结果确认；Unix 负 pid 进程组终止代码已加入，
   需在 macOS/Linux 上验证；项目自定义环境变量对配置解析的间接影响仍由框架读取。
3. **事件与清理**：扫描进度已改用 `workspace.scan.*` 事件；`workspace.changed` 等语义
   变更事件尚未单独实现；
   旧 Host 模块/旧命令、旧前端页面、旧资源引擎包和旧 engine 描述目录已删除，Tauri
   运行时不再启动旧 adapter。`engine_bak` 备份和 `desktop/sidecar` 的权限残留空目录
   尚在；README、desktop README、仓库布局和文档索引已切换到 V5；CodeMirror 等旧前端
   依赖已从 package.json/package-lock.json 移除。

## 已知设计偏差（待后续统一）

- 为用绝对路径加载宿主插件且避免项目模块遮蔽，执行入口使用宿主状态目录中的
  `pytest_runner.py` 垫片，在垫片中设置 cwd `sys.path` 后调用 `pytest.main`；
  这与方案中的字面命令 `{python} -m pytest` 不同，但配置合并、收集和执行仍由 pytest
  本身完成。后续需在文档和验收命令契约中统一，或改为支持绝对路径插件的等价入口。
