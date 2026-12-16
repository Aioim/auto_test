# 宿主（Rust）与适配器（进程）分层 · v3

> 状态：**已完成（阶段 1–4）**。生产运行时 = **Rust 宿主 + 引擎适配器子进程**：
> 文件/路径/监听/Git/项目配置/工作区/运行账本/编辑草稿/项目扫描/解释器检测与修复/
> 用例模板与校验全部由 `desktop/host-core` + Tauri 类型化命令承担；Tauri 不再启动
> Python sidecar，也没有 legacy `rpc` 命令。
>
> `desktop/sidecar` Python 包仅保留为 host-core parity 测试的参照实现（`python -m
> autotest_core`），不打包、不启动、不参与生产；协议文档见
> `docs/sidecar-protocol.md`（已标注历史/测试用途）。

## 1. 决策

1. **宿主是 Rust**。窗口、文件服务、路径策略、监听、Git、运行账本、语义投影缓存、
   进程监管都归宿主：纯逻辑在 `desktop/host-core`（不依赖 Tauri），窗口/命令/事件在
   `desktop/src-tauri`。这些是桌面通用能力，不需要 Python，也不该为此多一层进程和协议。
2. **进程边界只保留一条：引擎适配器**。每个 `项目 × 引擎` 一个懒启动进程，走
   NDJSON + JSON-RPC 2.0（`docs/engine-plugin-solution.md` §4.4 的协议），
   `hello / analyze / rows / validate / run.start / run.cancel / doctor / shutdown`，
   通知走 `analyze.batch` / `run.log` / `run.finished` / `engine.warning`。
   协议与语言无关：Python（pytest）、Go、Java 适配器一视同仁。
3. **前端对宿主用类型化命令**（`#[tauri::command]`），不再有 52 方法的通用
   `rpc(method, params)` 宿主协议。JSON-RPC 只出现在适配器边界，因为那里天然是
   跨语言、跨版本的插件契约。
4. **语言相关的语义只在适配器里**：pytest 收集、YAML 数据解析、校验、模板、运行
   都在适配器；宿主只做「语言无关」的通用投影、缓存与失效。

## 2. 分层

```text
┌──────────────────────────── WebView (React) ────────────────────────────┐
│ invoke("host_*")  typed commands                listen("rpc:event")     │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ JSON（仅 UI 边界）
┌───────────────────────────────▼─────────────────────────────────────────┐
│ Rust 宿主核心（desktop/host-core，无 Tauri 依赖）                          │
│  paths  根与路径策略（项目根 / authoring 根 / 只读引擎根）                 │
│  fs     stat / readText / list / writeText（LF + BOM + CAS + 原子写）     │
│  git    status（git CLI，失败降级 available:false）                       │
│  watch  轮询 + 防抖 → 文件版本失效                                        │
│  store  语义投影 / 内容哈希 / 按文件失效（阶段 3）                         │
│  adapter  NDJSON 帧、id 匹配、超时、崩溃恢复、进程树终止（本阶段）          │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ NDJSON JSON-RPC 2.0（唯一长连接协议）
┌───────────────────────────────▼─────────────────────────────────────────┐
│ 适配器进程（每 项目×引擎 一个）                                           │
│  engine/scripts/adapter_v2.py（pytest）或其它语言的 analyzer              │
└─────────────────────────────────────────────────────────────────────────┘
```

## 3. 本阶段已实现（`desktop/host-core/src/`）

| 模块 | 内容 |
|---|---|
| `frame.rs` | NDJSON 读写：32MB 单行上限（超限排空并报 `E_ENGINE_PROTOCOL`）、BOM/空白、非 JSON 噪声行跳过并留证据、坏帧报协议错误 |
| `adapter.rs` | `AdapterClient`：spawn（Windows 无控制台 + 新进程组 / Unix 独立进程组）、`hello` 握手（major 必须 2，minor 取 min，features 取交集）、按 id 匹配、每方法超时、流式 `analyze` 的 ack/批量/终帧、stderr 环形尾、崩溃/提前退出把 pending 全部失败、`shutdown` 后 `taskkill /T /F`（Unix `kill -KILL -pgid`） |
| `supervisor.rs` | `AdapterSupervisor`：懒启动、单实例、`restart`、`shutdown`、状态快照（idle/starting/ready/down、pid、engine、protocol、features、stderrTail、error） |
| `textio.rs` | 文本边界：BOM 剥离、CRLF/CR→LF、逐行换行恢复、`sha1(LF文本)[:16]` 版本口径；与 Python 实现逐字节一致 |
| `paths.rs` | `PathPolicy`：根解析（最长前缀 / 歧义报错 / 引擎只读根）、越界与 symlink 逃逸拒绝、Windows 名字归一化与设备名拒绝、写入门禁（authoring / 禁止目录 / 嵌套引擎） |
| `fs.rs` | `stat` / `readText` / `list` / `writeText`：2MB 上限、二进制嗅探、CAS、原子写（临时文件 + fsync + rename）、只读/占用/目录不可写的证据字段、`fnmatch` 兼容 glob |
| `git.rs` | `git status --porcelain=v2 --branch -z` 一次调用取分支/HEAD/ahead-behind/文件与计数；stdin 置空 + 临时文件输出（避免 Windows shim 卡住管道），超时终止进程树 |
| `project.rs` | 旧版项目文件 `.autotest/autotest.project.yaml`：严格解析（未知字段/非法 id/kind/路径/重复 id）；旧 `engine` 字段接受但忽略，模型与 `describe` 不再输出引擎；宿主不再生成，仅有 `#[cfg(test)]` writer 供 parity 夹具使用；旧位置的文件只报告不读取 |
| `manifest.rs` | 引擎清单 `autotest.engine.yaml`：`serde` 严格结构（未知字段拒绝）、占位符作用域校验、派生能力与 profile、`adapter_launch({python})`、分析缓存键（adapter 入口哈希） |
| `time.rs` | 统一的 UTC ISO-8601（秒 / 毫秒），`generatedAt` 与事件时间共用 |
| `appdata.rs` | 应用数据目录（与 Python 同一规则：`AUTOTEST_APP_DATA` → `AUTOTEST_STATE_DIR` → 平台默认 `autotest-core`）与内置引擎定位（环境变量 → 打包资源 → 开发检出） |
| `state.rs` | `HostProject`：以应用数据的根配置为准（descriptor 仅作兜底），有根就挂随包 pytest 引擎；没有引擎注册表、信任记录或项目级引擎绑定，旧 engineId / descriptor engine 字段不参与解析；没有引擎时只能只读查看，写操作报 `E_ENGINE_NOT_FOUND` |
| `edit.rs` | 编辑快照与一步撤销：写前把旧内容存到 `.autotest/edits/<session>/`（索引 + 备份，结构与 Python 完全一致，任一侧都能撤销另一侧的保存）；索引是项目内不可信输入，会话名/备份名与解析后的路径都重新校验 |
| `python.rs` | `{python}` 解析：`AUTOTEST_PYTHON` → 项目 `.venv/venv/env` → 引擎 `.venv` → `PATH` |
| `python_detect.rs` | `project.python.detect`：候选解释器（配置/AUTOTEST_PYTHON/项目/引擎 venv/当前/PATH）去重后逐个探测版本与 pytest 可用性；`repair_python` 选择可用解释器、可选 pip 安装 pytest 并持久化 |
| `project_config.rs` | 机器本地项目配置 `projects.json`：规范化项目根键、python/roots、原子写、损坏降级 warning、失效解释器清理；旧 engineId 在读取时忽略 |
| `autobind.rs` | pytest 证据扫描：配置与 descriptor 都没有根时按有界扫描的测试文件推导 testCase/testData 根；引擎是应用内置的，不写入项目 |
| `draft.rs` | 编辑器草稿：按 (project,path) 的 SHA-1 文件、2MB 上限、最多 50 份、原子写；`draft.save/get/list/clear` |
| `scan.rs` | `project.scan`：有界目录扫描（深度/目录/条目上限）、generic/调用方解析的引擎 patterns、testCase/testData/code 建议与 pytest 证据；不解析、不绑定、不报告引擎包；与 Python 对拍除已移除的 engineId/engines 字段外逐字段一致 |
| `session_state.rs` | 最近项目 `state.json`：current/recent、去重、原子写，路径规则与 Python 参照实现一致 |
| `pytest_config.rs` | pytest 配置读取：pytest.ini → pyproject → tox.ini → setup.cfg，解析 addopts 与 `--junitxml` 冲突 |
| `workspace.rs` | 工作区投影：按 kind 的修订号、slim cases（共享 key 前缀）/ data（不含 rows；省略 UI 不消费的 `id/source` 与默认值，`columns`/`bindings` 只留非默认字段，字段名保持 `columns` 并兼容旧完整形状）；完整投影按 revision 缓存为共享 `Arc`，重复 `get` 不再深拷贝；`workspace.open/status/get/unit/rows/refresh/delta`；`status` 含 analyzer（state/loaded/engine/protocol/diagnostics/lastError）、watch、diagnostics 计数与 ledger stats；首个 `get` 才启动分析器，`analyze(all)` 结果先按 Python 的 `units.py` 规则归一化再进索引；namespace 变化整体失效；engines 相关载荷不再携带 trusted/source，project.info 不再带 registry |
| `watch.rs` | 轮询监听：`(mtime_ns,size)` 指纹、防抖合并、扩展名/文件名过滤、`.git`/`__pycache__` 等目录排除、超限截断批、后台线程与 `prime/stop`；后台线程用 `Condvar` 等活动到下次轮询/防抖截止或 `stop` 通知，不再 25ms 切片睡眠（原生文件监听仍留作超 5 万文件时的后续方向） |
| `plan.rs` | 变更计划：testCase/数据/代码根与全局输入（`conftest.py`、`**/group-meta.yaml`）→ `analyze(all)` / `analyze(files)`；运行中忽略结果目录；`**/` 与 `fnmatchcase` 语义 |
| `ledger.rs` | 运行账本**只读**实现：按 Python 的 `ledger/store.py` 路径与记录格式读取 `<appData>/runs/<engineId>`，按 `results/index.py` 组装 `workspace.runs` / `run.history` 文档；空账本、坏记录、`since` 命中、engine 作用域、stats 均与 Python 对拍一致；不写、不删 |
| `run.rs` | 结果导入（L1）与**命令/适配器模式运行**：JUnit XML 解析、`key → resultKeys → 标题启发式` join、计数规则、账本记录写入/保留清理/`artifacts` copy·reference；`RunService` 负责 argv/targets/filters/env 展开、进程树、超时与取消（命令模式在 Windows 用 `KILL_ON_JOB_CLOSE` Job Object 接管整棵树，创建/绑定失败回退到复制的进程句柄 + `taskkill`；其他平台仍用句柄/pid + 平台树终止；根进程退出后也关闭 job 清理继承管道的子进程；适配器模式的进程树仍由引擎侧管理）、有界日志尾、`run.finished` 事件、并发 `E_RUN_BUSY`；命令运行把 `Child` 交给退出等待线程，worker 用 `Condvar` 等退出/取消/超时，适配器运行由通知回调唤醒同一信号量，**不再 20ms 轮询**；`run.status` 默认只查状态（不读 `run.log`、不下发 `logTail/logLines`），仅 `includeTail:true` 时附带尾部；`run.log` 对活动运行返回内存尾、对已结束运行读账本，不再带未消费的 `chars`；`run.attachment` 读取账本拷贝或 reference 目录（路径越界/大小/空名校验、mime + base64）；适配器模式的顶层/case/step 附件复制到账本；与 Python 对拍导入记录、两种 status（默认/includeTail）/log/attachment，以及命令模式**活运行**记录（归一化 id/时间戳/command 后逐字段相等） |
| `error.rs` | `HostError`：`{code, message, data}`，错误码沿用 `E_ENGINE_CRASH / E_ENGINE_TIMEOUT / E_ENGINE_PROTOCOL / E_NO_PROVIDER`，前端 `HostError` 直接复用 |
| `src-tauri/src/host/mod.rs` | 薄命令层：`HostState`、`host_adapter_*`、`host_project_*`、`host_fs_*`、`host_draft_*`、`host_case_*`、`host_edit_undo`、`host_git_*`、`host_workspace_*`；工作区事件转发到 `host:event` |

### 3.1 测试

```powershell
# 宿主核心测试，包含用真实 `python -m autotest_core` 做的逐字段对拍
cargo test --manifest-path desktop/host-core/Cargo.toml
```

> Windows 上若安全软件（如 360）拦截未知程序写入 `%TEMP%`，把 `TEMP`/`TMP` 指到
> 仓库内的临时目录再跑：`$env:TEMP="$PWD\.tmp\host-temp"`。核心测试的 git 夹具会
> 用 `GIT_CEILING_DIRECTORIES` 阻止向上发现外层仓库。

类型化命令（`host_project_*`、`host_fs_*`、`host_git_*`、`host_workspace_*`）是 WebView
的唯一数据通道：Tauri 不再注册 legacy `rpc` 命令，也没有 `project.open` 镜像或
`AUTOTEST_HOST_*` 开关；每个命令直接操作当前打开的 `HostProject` / `Workspace`，
没有 Python 回落路径。写前的快照保存在 `.autotest/edits`，撤销一次保存不依赖 sidecar。

对拍由 `host-core` 的 `parity` 测试保证（真实 `python -m autotest_core` 与 `HostProject` 同项目、
同请求逐字段比较：stat / readText / list / writeText / 冲突 detail / 二进制错误 /
Git 状态 / 引擎根回退 / 越界拒绝）。

启动命令解析顺序：`AUTOTEST_ADAPTER_CMD` → `AUTOTEST_ADAPTER_BIN` → 未配置时
`E_NO_PROVIDER`。**WebView 永远不能指定要执行哪个程序**；后续阶段由宿主的
项目/引擎清单解析命令。

## 4. 迁移阶段

| 阶段 | 内容 | 验收 |
|---|---|---|
| 1（本次） | 适配器客户端 + 监督进程 + 类型化命令 | `cargo test`：假适配器握手、collect、流式批量、坏 major、崩溃、超时、噪声行 |
| 2（完成） | 宿主接管项目配置与根；`fs.*` / `edit.undo` / `git.status` 落到 Rust。`textio` / `paths` / `fs` / `git` / `project` / `manifest` / `appdata` / `state` / `edit` + 类型化命令 + `host::parity` 双实现对拍 | `host::parity` 在真实 `python -m autotest_core` 上逐字段比较 stat / readText / list / writeText / undo（双向）/ 冲突 / 二进制 / Git / 引擎根 / 越界 |
| 3（完成） | 宿主接管工作区：适配器 collect → 投影/缓存/版本失效 → `workspace.*`；前端类型化命令；运行账本与命令/适配器运行 | 打开 `engine/` 示例项目，用例/数据/诊断/运行中心全部由宿主提供 |
| 4（完成） | Tauri 移除 sidecar 进程与 `rpc` 命令；前端全部走类型化命令；项目/扫描/解释器/用例/草稿链路迁到宿主；Python sidecar 仅作为 parity 测试参照 | 生产运行时只有宿主 + 引擎适配器；Tauri 无 `sidecar.rs`/`rpc`；前端无侧车调用 |

阶段 3 进展：`workspace.*` 的投影、懒加载与增量分析已实现；**前端读路径已切到
类型化命令**（`openWorkspace` / `workspaceProjection` / `workspaceDelta` /
`dataRows` / `refreshWorkspace` / `watchStatus` 走 `invoke("host_workspace_*")`）。命令清单：
`host_workspace_open/status/get/unit/rows/refresh/delta/data_rows/diagnostics/
watch_status/git/close/runs`、`host_run_import`、`host_run_start`、`host_run_cancel`、
`host_run_status`、`host_run_log`、`host_run_attachment`、`host_run_list`、`host_run_latest`；并用同一个 conformance 假适配器与 Python 做逐字段对拍
（cases/data/unit/open/status/data.rows/refresh）。文件变化经 `watch` → `plan` →
`analyze(files)` 或 `reload_all` 后通过 `host:event` 推送 `workspace.changed` /
`workspace.build`。`workspace.runs` / `run.history` 的账本读写都已由 Rust 承担，
`run.import` 也已由 Rust 实现（JUnit → join →
账本记录），`run.status`/`run.log` 对已结束的运行由 Rust 账本回答。命令模式与适配器
模式的 `run.start`/`run.cancel` 都已由 `RunService` 执行：活动运行状态在宿主内存、
结束后落账本，适配器结果的顶层/case/step 附件会复制到账本。前端 runs 投影、导入、
启动/取消/状态/日志都走类型化命令。
附件读取也已切到 `host_run_attachment`。
`workspace.status` 的可用性/计数/版本/引擎/诊断/watch/ledger 字段已与 Python
对拍一致；`workspace.runs` 文档、status 与 data.rows/refresh 都有逐字段对拍。

阶段 4 进展：`project.recent`、`project.roots`、`project.info`、`project.config.set`、
`project.paths`、`project.validate`（当前项目）已由宿主回答并逐字段对拍；`host_project_open`
已返回与 `project.open` 相同的 `{schemaVersion, project}` 形状：以应用数据的根配置为准，
descriptor 仅作旧数据兼容读取、不再生成（其中的旧 engine 字段与旧 `engineId` 不参与解析）；
项目配置了根或有 pytest 证据时自动使用随包内置引擎，不写引擎绑定；引擎是应用代码，没有注册表或信任状态；
没有根也没有
pytest 证据的目录以只读打开，不可写目录仍能打开并保存配置。前端
`openProject` 直接走 `host_project_open`。
宿主摘要不再重复发送派生的 `healthy` / `engineRoot` / `writableRoots`：引擎是否存在、
根路径与可写根分别看 `engine` 和 `roots[].writable`。sidecar 参照仍保留这些字段，
由 parity 在比较前显式剥离。`project.info` 也不再重复顶层 `engine`：
`{runnable, editable, capabilities[]}` 已并入 `project.engine`，前端运行环境卡直接读这一份；
sidecar 参照仍按旧结构拆分，parity 只比较共享字段并把完整能力事实对齐到
`project.engine`。`run.status` 默认不读日志；只有显式 `includeTail:true` 才按行
流式读取日志尾，不把整个 `run.log` 载入内存。`run.log` 响应不再带无人消费的 `chars`。
编辑链路（`fs.writeText`、`edit.undo`、`git.diff`、`draft.*`、
`cases.create/templates/validate`）已切到类型化命令；`cases.validate` 由宿主调用
适配器 `validate`，`cases.create` 用引擎模板渲染后走宿主写入。**Tauri 内已无
`rpc` 命令**：生产运行时只有宿主 + 引擎适配器子进程；`desktop/sidecar` Python 包
仅作为 parity 测试参照保留，不打包、不启动。
`project.scan`、`project.python.detect` 已逐字段对拍，`project.python.repair` 已由宿主实现（当前项目）。

## 5. 兼容与证据

- 适配器协议不变：`docs/engine-plugin-solution.md` §4.4 的方法、参数、通知、
  超时、错误码一律照旧；`desktop/sidecar/conformance` 是共同的契约测试。
- 前端错误对象形状不变：`{code, message, data?}`，统一由 `HostError` 承载。
- 通知事件通道：`host:event`（`workspace.changed` / `workspace.build` / `run.*`）。

## 6. 阶段 4 删除结果

已删除：

- `src-tauri/src/sidecar.rs`、`SidecarState`、`rpc`/`sidecar_status`/`sidecar_restart`
- 前端 `rpc`/`sidecarCaller`/sidecar 状态流与 `Sidecar*` 命名
- 生产启动路径中的 `AUTOTEST_CORE_*` / `python -m autotest_core`

保留（仅测试参照，不打包）：

- `desktop/sidecar/autotest_core/*`：host-core parity 测试用 Python 对照实现
- `desktop/sidecar/conformance`：适配器契约测试
- `docs/sidecar-protocol.md`：历史/测试契约说明

## 7. 非目标

- 不把 pytest 语义搬进 Rust：适配器才是唯一懂测试语言的地方。
- 不嵌入 CPython（pyo3）：用户 `conftest` 的 C 扩展能段错误，子进程隔离不可放弃。
- 不为 Go/Java 单独写宿主能力：适配器协议已经语言无关，宿主只认协议。
