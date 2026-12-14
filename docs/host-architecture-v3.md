# 宿主（Rust）与适配器（进程）分层 · v3

> 状态：实施中（第 1 阶段：适配器协议客户端 + 进程监管；
> 第 2 阶段完成：文本边界 / 路径策略 / 文件服务 / Git / 项目配置 / 引擎清单 / 信任 /
> 宿主项目状态 / 编辑快照与撤销，`fs.*`、`edit.undo`、`git.status` 默认由宿主回答；
> 第 3 阶段完成：工作区投影、监听 / 变更计划 / 增量分析、事件推送、运行账本与命令/
> 适配器运行均由宿主承担；前端 workspace/run 读路径已切到类型化命令。宿主核心抽成
> **`desktop/host-core`（不依赖 Tauri）**，`src-tauri/src/host/mod.rs` 只留命令与
> `HostState`；第 4 阶段进行中：`project.recent/roots/info/config.set/paths/validate`
> 与 `project.open` 返回形状已由宿主实现并与 Python 对拍，`project.open` 的自动绑定/
> 新建 descriptor 与 `scan`/`python.*` 仍在 Python）
> 替代关系：本文描述**终态**；`docs/sidecar-protocol.md` 的 `fs.*` / `git.*` /
> `watch.*` / `workspace.*` 会逐阶段迁到 Rust 宿主，迁移完成前仍由
> `desktop/sidecar`（Python）提供。删除时机见 §6。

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
| `project.rs` | 项目文件 `.autotest/autotest.project.yaml`：严格解析（未知字段/非法 id/kind/路径/重复 id）、渲染、原子写、内容未变不重写；旧位置的文件只报告不读取 |
| `manifest.rs` | 引擎清单 `autotest.engine.yaml`：`serde` 严格结构（未知字段拒绝）、占位符作用域校验、派生能力与 profile、`adapter_launch({python})`、清单/入口/完整性哈希 |
| `trust.rs` | 信任记录 `trust-v2.json`：installed 严格（清单/入口/完整性哈希任一变化即撤销）、project 会话级（变化只警告）；与 Python 记录格式互通 |
| `time.rs` | 统一的 UTC ISO-8601（秒 / 毫秒），`generatedAt` 与信任记录共用 |
| `appdata.rs` | 应用数据目录（与 Python 同一规则：`AUTOTEST_APP_DATA` → `AUTOTEST_STATE_DIR` → 平台默认 `autotest-core`）与内置引擎定位（环境变量 → 打包资源 → 开发检出） |
| `registry.rs` | 注册表 `engines-v2.json`：按 id 查找、停用即视为未找到、清单 id 必须与注册 id 一致 |
| `state.rs` | `HostProject`：项目文件 + 引擎清单 + 信任 + 路径策略合成一个打开的项目；读操作始终可用，写操作要求 `trusted`（否则 `E_UNTRUSTED`） |
| `edit.rs` | 编辑快照与一步撤销：写前把旧内容存到 `.autotest/edits/<session>/`（索引 + 备份，结构与 Python 完全一致，任一侧都能撤销另一侧的保存）；索引是项目内不可信输入，会话名/备份名与解析后的路径都重新校验 |
| `python.rs` | `{python}` 解析：`AUTOTEST_PYTHON` → 项目 `.venv/venv/env` → 引擎 `.venv` → `PATH` |
| `python_detect.rs` | `project.python.detect`：候选解释器（配置/AUTOTEST_PYTHON/项目/引擎 venv/当前/PATH）去重后逐个探测版本与 pytest 可用性；`repair_python` 选择可用解释器、可选 pip 安装 pytest 并持久化 |
| `project_config.rs` | 机器本地项目配置 `projects.json`：规范化项目根键、engineId/python/roots、原子写、损坏降级 warning、失效解释器清理 |
| `autobind.rs` | pytest 项目自动绑定：无 descriptor/配置时按有界扫描的测试文件推导 testCase/testData 根，配合内置引擎生成配置与 descriptor |
| `draft.rs` | 编辑器草稿：按 (project,path) 的 SHA-1 文件、2MB 上限、最多 50 份、原子写；`draft.save/get/list/clear` |
| `scan.rs` | `project.scan`：有界目录扫描（深度/目录/条目上限）、generic/引擎 patterns、testCase/testData/code 建议、pytest 证据与项目内引擎发现；与 Python 逐字段对拍 |
| `session_state.rs` | 最近项目 `state.json`：current/recent、去重、原子写，路径规则与 sidecar 一致 |
| `pytest_config.rs` | pytest 配置读取：pytest.ini → pyproject → tox.ini → setup.cfg，解析 addopts 与 `--junitxml` 冲突 |
| `workspace.rs` | 工作区投影：按 kind 的修订号、slim cases（共享 key 前缀）/ data（不含 rows）、`workspace.open/status/get/unit/rows/refresh/delta`；`status` 含 analyzer（state/loaded/engine/protocol/diagnostics/lastError）、watch、diagnostics 计数与 ledger stats；首个 `get` 才启动分析器，`analyze(all)` 结果先按 Python 的 `units.py` 规则归一化再进索引；namespace 变化整体失效 |
| `watch.rs` | 轮询监听：`(mtime_ns,size)` 指纹、防抖合并、扩展名/文件名过滤、`.git`/`__pycache__` 等目录排除、超限截断批、后台线程与 `prime/stop` |
| `plan.rs` | 变更计划：testCase/数据/代码根与全局输入（`conftest.py`、`**/group-meta.yaml`）→ `analyze(all)` / `analyze(files)`；运行中忽略结果目录；`**/` 与 `fnmatchcase` 语义 |
| `ledger.rs` | 运行账本**只读**实现：按 Python 的 `ledger/store.py` 路径与记录格式读取 `<appData>/runs/<engineId>`，按 `results/index.py` 组装 `workspace.runs` / `run.history` 文档；空账本、坏记录、`since` 命中、engine 作用域、stats 均与 Python 对拍一致；不写、不删 |
| `run.rs` | 结果导入（L1）与**命令/适配器模式运行**：JUnit XML 解析、`key → resultKeys → 标题启发式` join、计数规则、账本记录写入/保留清理/`artifacts` copy·reference；`RunService` 负责 argv/targets/filters/env 展开、进程组/进程树、超时与取消、有界日志尾、`run.finished` 事件、并发 `E_RUN_BUSY`；`run.status`/`run.log` 对活动运行返回内存尾、对已结束运行读账本；`run.attachment` 读取账本拷贝或 reference 目录（路径越界/大小/空名校验、mime + base64）；适配器模式的顶层/case/step 附件复制到账本；与 Python 对拍导入记录、status/log/attachment，以及命令模式**活运行**记录（归一化 id/时间戳/command 后逐字段相等） |
| `error.rs` | `HostError`：`{code, message, data}`，错误码沿用 `E_ENGINE_CRASH / E_ENGINE_TIMEOUT / E_ENGINE_PROTOCOL / E_NO_PROVIDER`，前端 `SidecarError` 可直接复用 |
| `src-tauri/src/host/mod.rs` | 薄命令层：`HostState`、`host_adapter_*`、`host_project_*`、`host_fs_*`、`host_edit_undo`、`host_git_status`、`host_workspace_*`；工作区事件转发到 `rpc:event` |

### 3.1 测试

```powershell
# 宿主核心：163 个测试，包含用真实 `python -m autotest_core` 做的逐字段对拍
cargo test --manifest-path desktop/host-core/Cargo.toml
```

> Windows 上若安全软件（如 360）拦截未知程序写入 `%TEMP%`，把 `TEMP`/`TMP` 指到
> 仓库内的临时目录再跑：`$env:TEMP="$PWD\.tmp\host-temp"`。核心测试的 git 夹具会
> 用 `GIT_CEILING_DIRECTORIES` 阻止向上发现外层仓库。

类型化命令（`host_project_open/close/status`、`host_fs_stat/read_text/list/write_text`、
`host_git_status`）与 legacy `rpc` 的关系：

- 宿主在 `project.open` / `project.close` 成功后镜像项目状态（`HostState::observe`）；
  镜像失败会先关闭旧项目，绝不拿上一个项目回答新项目的请求；
- `fs.stat/readText/list`、`fs.writeText`、`edit.undo` 与 `git.status` 默认由宿主回答
  （`AUTOTEST_HOST_FS=0` / `AUTOTEST_HOST_FS_WRITE=0` 可分别关闭读/写），宿主没有项目、
  或打开项目失败时回落到 Python；
- 写前的快照与 Python 同格式、同目录：`.autotest/edits` 由两侧共享，所以打开/关闭开关
  不会丢失「撤销一次保存」。
- `AUTOTEST_HOST_WORKSPACE=1` 时 `workspace.open/get/unit/data.rows/delta/refresh/
  diagnostics`、`watch.status`、`workspace.git`、`workspace.close` 由宿主回答
  （`workspace.runs` 账本与 `workspace.status` 的账本统计仍回落到 Python）。

对拍由 `host-core` 的 `parity` 测试保证（真实 `python -m autotest_core` 与 `HostProject` 同项目、
同请求逐字段比较：stat / readText / list / writeText / 冲突 detail / 二进制错误 /
Git 状态 / 引擎根回退 / 越界拒绝）。

启动命令解析顺序：`AUTOTEST_ADAPTER_CMD` → `AUTOTEST_ADAPTER_BIN` → 未配置时
`E_NO_PROVIDER`。**WebView 永远不能指定要执行哪个程序**；后续阶段由宿主的
项目/引擎配置解析命令（与 `sidecar.rs` 的 `AUTOTEST_CORE_CMD` 同一原则）。

## 4. 迁移阶段

| 阶段 | 内容 | 验收 |
|---|---|---|
| 1（本次） | 适配器客户端 + 监督进程 + 类型化命令 | `cargo test`：假适配器握手、collect、流式批量、坏 major、崩溃、超时、噪声行 |
| 2（完成） | 宿主接管项目配置、根与信任；`fs.*` / `edit.undo` / `git.status` 落到 Rust，legacy `rpc` 对这些方法改走宿主。**已落地**：`textio` / `paths` / `fs` / `git` / `project` / `manifest` / `trust` / `appdata` / `registry` / `state` / `edit` + 类型化命令 + `rpc` 网关 + `host::parity` 双实现对拍；读写默认走宿主。**待做**：阶段 3（`workspace.*` 投影/缓存/失效 + 前端类型化命令），之后阶段 4 删除 Python 宿主层 | `host::parity` 在真实 `python -m autotest_core` 上逐字段比较 stat / readText / list / writeText / undo（双向）/ 冲突 / 二进制 / Git / 引擎根 / 越界 |
| 3（进行中） | 宿主接管工作区：适配器 collect → 投影/缓存/版本失效 → `workspace.*`；前端改用类型化命令。**已落地**：投影与懒加载、`watch`/`plan`、增量 `analyze(files)`、`workspace.changed`/`workspace.build` 事件、宿主核心独立 crate；**待做**：前端切类型化命令、运行账本 | 打开 `engine/` 示例项目，用例/数据/诊断/运行中心全部由宿主提供；Python sidecar 只被调用来跑适配器 |
| 4 | 删除 Python sidecar 的 `fs/watch/git/project/workspace` 实现与 52 方法宿主协议；只保留 `engine/scripts/adapter_v2.py` 与 conformance 假适配器；文档与 PyInstaller 打包同步下线 | 仓库不再有 `python -m autotest_core` 入口；`desktop/sidecar` 只剩适配器与协议测试 |

阶段 3 进展：`workspace.*` 的投影、懒加载与增量分析已实现；**前端读路径已切到
类型化命令**（`openWorkspace` / `workspaceProjection` / `workspaceDelta` /
`dataRows` / `refreshWorkspace` / `watchStatus` 优先 `invoke("host_workspace_*")`，
宿主没打开项目或没实现时自动回落到 legacy `rpc`）。命令清单：
`host_workspace_open/status/get/unit/rows/refresh/delta/data_rows/diagnostics/
watch_status/git/close/runs`、`host_run_import`、`host_run_start`、`host_run_cancel`、
`host_run_status`、`host_run_log`、`host_run_attachment`、`host_run_list`、`host_run_latest`；并用同一个 conformance 假适配器与 Python 做逐字段对拍
（cases/data/unit/open/status/data.rows/refresh）。文件变化经 `watch` → `plan` →
`analyze(files)` 或 `reload_all` 后通过 `rpc:event` 推送 `workspace.changed` /
`workspace.build`。`workspace.runs` / `run.history` 的账本读写都已由 Rust 承担
（Python 仅保留 legacy 回落路径），`run.import` 也已由 Rust 实现（JUnit → join →
账本记录），`run.status`/`run.log` 对已结束的运行由 Rust 账本回答。命令模式与适配器
模式的 `run.start`/`run.cancel` 都已由 `RunService` 执行：活动运行状态在宿主内存、
结束后落账本，适配器结果的顶层/case/step 附件会复制到账本。前端 runs 投影、导入、
启动/取消/状态/日志都已优先走类型化命令（宿主不可用时才回落 legacy `rpc`）。
附件读取也已切到 `host_run_attachment`。
`workspace.status` 的可用性/计数/版本/引擎/信任/诊断/watch/ledger 字段已与 Python
对拍一致；`workspace.runs` 文档、status 与 data.rows/refresh 都有逐字段对拍。

阶段 4 进展：`project.recent`、`project.roots`、`project.info`、`project.config.set`、
`project.paths`、`project.validate`（当前项目）已由宿主回答并逐字段对拍；`host_project_open`
已返回与 `project.open` 相同的 `{schemaVersion, project}` 形状：已有配置可重建 descriptor，
pytest 目录自动绑定内置引擎并签信任记录，其余可写目录生成空 descriptor；不可写目录或
内置引擎缺失时以只读方式打开，只有非法 descriptor/路径才回落 sidecar。前端
`openProject` 已优先走 `host_project_open`。
编辑链路（`fs.writeText`、`edit.undo`、`git.diff`、`draft.*`、
`cases.create/templates/validate`）已切到类型化命令；`cases.validate` 由宿主调用
适配器 `validate`，`cases.create` 用引擎模板渲染后走宿主写入。legacy `rpc` 只剩
浏览器预览的报错路径（Tauri 内不再回落）。**sidecar 进程已从 Tauri 移除**：生产运行时
只有宿主 + 引擎适配器子进程；`desktop/sidecar` Python 包仅作为 parity 测试的参照实现保留，
不打包、不启动。
`project.scan`、`project.python.detect` 已逐字段对拍，`project.python.repair` 已由宿主实现（当前项目）。
legacy `rpc` 的 `workspace.*` 默认仍由 Python 回答；
`AUTOTEST_HOST_WORKSPACE=1` 供旧客户端/测试走宿主网关，前端已不依赖它。

## 5. 兼容与证据

- 适配器协议不变：`docs/engine-plugin-solution.md` §4.4 的方法、参数、通知、
  超时、错误码一律照旧；`desktop/sidecar/conformance` 是共同的契约测试。
- 前端错误对象形状不变：`{code, message, data?}`，现有 `SidecarError` 继续可用。
- 旧通道保留到阶段 3 结束：`rpc` 命令仍可用，避免一次性大爆炸。

## 6. 删除清单（阶段 4 完成后）

- `desktop/sidecar/autotest_core/*`（协议/方法/服务/工作区/引擎注册表）
- `desktop/sidecar/build.ps1` / `build.sh` 的 PyInstaller 打包
- `src-tauri/src/sidecar.rs` 与 `AUTOTEST_CORE_*` 启动路径
- `docs/sidecar-protocol.md` 改为「历史契约」，现行契约由本文件 + 适配器协议承担

## 7. 非目标

- 不把 pytest 语义搬进 Rust：适配器才是唯一懂测试语言的地方。
- 不嵌入 CPython（pyo3）：用户 `conftest` 的 C 扩展能段错误，子进程隔离不可放弃。
- 不为 Go/Java 单独写宿主能力：适配器协议已经语言无关，宿主只认协议。
