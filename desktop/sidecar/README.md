# autotest-core · JSON-RPC 2.0 Sidecar

桌面端的 Python sidecar 入口。它只做四件事：

1. **协议层**：NDJSON + JSON-RPC 2.0 over stdio（stdout 只跑协议，日志走 stderr）；
2. **文件服务**：路径校验、stat/hash、按需读取文本，错误映射成 `E_*`；
3. **文件监听 + 语义缓存**：轮询根目录、防抖合并、按文件/域失效，调用 engine worker 重算；
4. **桌面状态**：当前项目、最近项目、pytest 运行 job 与事件流。

数据引擎（pytest / Allure / YAML / Git / DB / 脱敏）仍然在 `engine/`，**不复制**到
`desktop/sidecar`。sidecar 只依赖 Python 标准库；PyYAML/pytest/Git 在 engine worker 里跑。

```text
┌──────────────────────────────┐
│ Tauri / 测试脚本              │
│ invoke("rpc", {method, params})│
└──────────────┬───────────────┘
               │ NDJSON JSON-RPC 2.0 over stdio
┌──────────────▼───────────────┐
│ autotest_core                │
│  server / protocol / registry│
│  methods: system/project/fs/ │
│           watch/workspace/   │
│           semantic/git/run   │
│  services: files/watch/      │
│            semantic/workspace│
└──────────────┬───────────────┘
               │ subprocess（cwd=engine/）
┌──────────────▼───────────────┐
│ engine/scripts/semantic_*.py │
│ pytest 收集 / YAML / Git     │
└──────────────────────────────┘
```

## 快速开始

```powershell
cd desktop\sidecar

# 版本 / 方法表 / 单次调用（不进入服务模式）
python -m autotest_core --version
python -m autotest_core --list-methods
python -m autotest_core --call ping

# 打开项目后单次调用（--state-file 可避免污染本机 APPDATA）
python -m autotest_core --state-file ..\..\.tmp\sidecar-state.json `
  --call project.open --params '{"path":"E:\\Code\\auto_test"}'

# 服务模式：stdin 写一行请求，stdout 读一行响应
'{"jsonrpc":"2.0","id":1,"method":"ping"}' | python -m autotest_core
```

Windows 下 PowerShell 的引号容易丢失，复杂 JSON 建议写文件：

```powershell
Get-Content .\request.json | python -m autotest_core
```

开发时也可以让 sidecar 直接找 `engine/.venv`：

```powershell
$env:AUTOTEST_ENGINE_ROOT = "E:\Code\auto_test\engine"
$env:AUTOTEST_PYTHON = "E:\Code\auto_test\engine\.venv\Scripts\python.exe"
python -m autotest_core
```

## 协议

一行一个 JSON 值，UTF-8，stdout 只输出协议帧。请求、响应、通知、批量都遵循
[JSON-RPC 2.0](https://www.jsonrpc.org/specification)：

```json
{"jsonrpc":"2.0","id":1,"method":"ping"}
{"jsonrpc":"2.0","id":1,"result":{"app":"autotest-core","protocolVersion":2}}
{"jsonrpc":"2.0","id":1,"method":"project.open","params":{"path":"E:\\qa\\demo"}}
{"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"PROJECT_NOT_FOUND","data":{"code":"E_PROJECT_NOT_FOUND","path":"..."}}}
```

- `id` 支持 string / number / null；**没有 id 是通知**，不写响应；
- `params` 支持对象（by-name）和数组（by-position，按方法表声明顺序）；
- 批量请求用 JSON 数组；空数组返回一条 `-32600`；全通知批量的响应为空；
- 解析失败返回 `-32700` + `id: null`；结构错误 `-32600`；未知方法 `-32601`；参数错误 `-32602`；
- 应用错误用 `-32001`…`-32011`，`data.code` 是前端可直接 switch 的 `E_*`。

完整契约（方法、参数、返回、事件、错误码）见
[`docs/sidecar-protocol.md`](../../docs/sidecar-protocol.md)。

## 方法表

| 方法 | 说明 |
| --- | --- |
| `ping` | 健康检查：版本、pid、Python、当前项目、engine 根 |
| `doctor` | 环境自检：engine、脚本、Python、pytest、Git、状态目录 |
| `diagnose` | 诊断快照（环境变量已脱敏），用于排查桌面端问题 |
| `shutdown` | 先写响应，再停止读 stdin、取消运行、清理子进程 |
| `project.open` | 打开项目；自动在 `<root>` / `<root>/engine` 发现 engine |
| `project.info` | 当前项目、engine 布局、状态文件 |
| `project.validate` | 校验目录、engine、脚本、tests、test_data、Python、Git |
| `project.close` | 关闭项目并清空 `current` 状态 |
| `project.recent` | 最近项目（最多 10 条） |
| `snapshot.reload` | 已删除（协议 v2） |
| `snapshot.cache` | 已删除（协议 v2） |
| `catalog.read` / `catalog.validate` | 已删除（协议 v2），改用 `semantic.data` |
| `workspace.open` | 打开工作区：启动 watcher 并后台构建 data/dataMeta 基线 |
| `workspace.status` | 阶段、版本、监听、计数与最近错误 |
| `workspace.refresh` | 强制全量重建（可指定 kinds） |
| `workspace.close` | 停止监听并清空缓存 |
| `semantic.cases/data/git/runs` | 取投影；`since` 命中返回 `unchanged` |
| `semantic.delta` | 按 since 版本补漏 |
| `fs.stat` / `fs.readText` / `fs.list` | 只读文件服务（`engine` / `project` 根） |
| `watch.start` / `watch.stop` / `watch.status` | 监听控制与诊断 |
| `git.status` | 当前项目或指定目录的 branch / HEAD / 工作区文件 |
| `run.start` | 启动 pytest，立即返回 `jobId`，日志走 `run.*` 事件 |
| `run.status` | 运行状态 + 日志尾部 |
| `run.cancel` | 取消运行（Windows 用 `taskkill /T /F` 收整棵进程树） |
| `run.list` | 最近运行列表 |
| `run.attachment` | 按需读取 Allure 附件（限制在结果目录，≤16MB） |

### `workspace.open` 与 `semantic.*`

```json
{"jsonrpc":"2.0","id":2,"method":"workspace.open"}
```

返回 manifest（`workspaceId / projectRoot / engineRoot / providers / watching / built / complete / phase`）。
前端先取 data（默认页），cases/git 在后台补：

```json
{"jsonrpc":"2.0","id":3,"method":"semantic.data"}
{"jsonrpc":"2.0","id":4,"method":"semantic.cases","params":{"since":null}}
{"jsonrpc":"2.0","id":5,"method":"semantic.git","params":{"since":null}}
```

- `semantic.data` 等待 dataMeta，避免默认环境过滤把 group 全部隐藏；
- `semantic.cases` 首次调用触发 pytest 收集，并单独排队 junit（不阻塞 cases 返回）；只含行/行号范围/内容 hash，不含源码全文；源码走 `fs.readText`；
- `semantic.git` 首次调用才扫描 Git；`semantic.runs` 首次调用才构建（数据量大），之后进入推送；
- 每个 provider 在独立 worker plan 中执行，Git 失败不会让 cases 请求失败；只有全量 plan 才把 kind 标记为 complete，单文件 watcher 增量不会被当作基线；
- `workspace.changed` 推送 cases 的文件级 delta 与 data/git/runs 整域；
- `workspace.error` 保留旧投影，前端显示错误条 + 重试；
- `workspace.refresh` 是手动全量重建，失败不回滚。

完整形状见 [`docs/sidecar-protocol.md`](../../docs/sidecar-protocol.md)。

### `run.start` 与事件

```json
{"jsonrpc":"2.0","id":3,"method":"run.start",
 "params":{"targets":["tests/unit/test_config.py"],"markers":"not e2e","timeoutSec":600}}
```

长任务不阻塞 RPC worker。sidecar 通过 JSON-RPC **通知**推送：

```json
{"jsonrpc":"2.0","method":"event",
 "params":{"type":"run.log","ts":"...","jobId":"a1b2c3","stream":"stdout","line":"..."}}
```

事件类型：`run.started`、`run.log`、`run.finished`。`run.finished` 带
`state`（`succeeded / failed / canceled`）、`exitCode`、`durationMs`、`timedOut`。

约束：

- 同一时间只允许一个运行；重复 `run.start` 返回 `E_RUN_BUSY`；
- `targets` 必须是 `engine/` 内的相对路径，拒绝绝对路径、`..` 和不存在路径；
- `extraArgs` 必须是以 `-` 开头的单行字符串；不会经过 shell；
- `timeoutSec` 1..7200，默认 1800；超时先置 `timedOut` 再收进程树。

## 错误码

| JSON-RPC code | message | `data.code` | 场景 |
| --- | --- | --- | --- |
| -32700 | `PARSE_ERROR` | — | 行不是合法 JSON |
| -32600 | `INVALID_REQUEST` | — | 缺 `jsonrpc` / `method`、id 非法、空批量 |
| -32601 | `METHOD_NOT_FOUND` | — | 未知方法 |
| -32602 | `INVALID_PARAMS` | — | 参数缺失、类型错、位置参数过多 |
| -32603 | `INTERNAL_ERROR` | — | 未捕获异常（`data` 带 type/detail） |
| -32001 | `PROJECT_NOT_FOUND` | `E_PROJECT_NOT_FOUND` | 项目路径不存在 |
| -32002 | `PROJECT_INVALID` | `E_PROJECT_INVALID` | 路径不是目录 / engineRoot 非法 |
| -32003 | `ENGINE_NOT_FOUND` | `E_NO_PROVIDER` | 项目没有 engine |
| -32004 | `WORKSPACE_FAILED` | `E_IO / E_PARSE / E_SCHEMA / E_TIMEOUT / E_BUSY / E_NO_PROVIDER / E_STALE` | 工作区/语义扫描失败 |
| -32006 | `RUN_NOT_FOUND` | `E_RUN_NOT_FOUND` | jobId 不存在 |
| -32007 | `RUN_BUSY` | `E_RUN_BUSY` | 已有运行在跑 |
| -32011 | `FS_FAILED` | `E_NOT_FOUND / E_NOT_DIR / E_OUTSIDE_ROOT / E_TOO_LARGE / E_BINARY / E_INVALID_PATH / E_IO` | 文件服务/附件读取失败 |

`data.code` 与桌面端 `WorkspaceFailure.code` 使用同一套 token。

## 并发、生命周期与日志

- **并发**：读循环只解析和分发；普通请求进 4 个 worker（`--max-workers`），响应可乱序，
  按 `id` 匹配；批量请求在单个 worker 内顺序处理，保持数组顺序。
- **stdout**：所有写操作串行化；`shutdown` 在读线程同步处理，确保响应先落 stdout 再退出。
- **stderr**：一行一个 JSON 日志，字段 `ts / level / logger / msg / method / requestId / durationMs`；
  不打印请求参数，避免凭据进入日志。
- **退出**：收到 `shutdown`、EOF、SIGINT/SIGTERM 时，等待在飞请求、取消运行、清理子进程。
- **状态文件**：默认 `%APPDATA%\autotest-core\state.json`（macOS `~/Library/Application Support/...`，
  Linux `$XDG_CONFIG_HOME/autotest-core/state.json`）；只存路径和时间，不存凭据。

## 环境变量

| 变量 | 用途 | 默认 |
| --- | --- | --- |
| `AUTOTEST_ENGINE_ROOT` | 显式指定 engine 目录（优先级高于项目扫描） | 扫描 `<root>/engine`、`<root>` |
| `AUTOTEST_PYTHON` | 跑 engine 脚本的解释器 | `engine/.venv` → 当前解释器 |
| `AUTOTEST_SIDECAR_STATE` | 状态文件路径 | 按平台 |
| `AUTOTEST_STATE_DIR` | 状态目录（与上者二选一） | 按平台 |
| `AUTOTEST_SNAPSHOT_TIMEOUT` | 语义扫描/工作区构建超时秒数（沿用旧名） | `30` |
| `AUTOTEST_WATCH_INTERVAL_MS` | 文件监听轮询间隔毫秒 | `800`（最小 200） |
| `AUTOTEST_WATCH_DEBOUNCE_MS` | 变化合并窗口毫秒 | `350` |
| `AUTOTEST_SIDECAR_LOG_LEVEL` | stderr 日志级别 | `INFO` |
| `AUTOTEST_SIDECAR_DEBUG` | 出错时在 `data` 里附带 traceback | 关闭 |

Tauri manager 额外识别：

| 变量 | 用途 |
| --- | --- |
| `AUTOTEST_CORE_CMD` | 完整启动命令（开发/自定义，如 `python -m autotest_core`） |
| `AUTOTEST_CORE_BIN` | 已打包 sidecar 的路径 |
| `AUTOTEST_SIDECAR_DIR` | sidecar 源码目录（`-m autotest_core` 的 cwd / `PYTHONPATH`） |

## 测试

sidecar 自带 90 条测试（协议、参数、项目、文件服务、监听、语义缓存、工作区、Git、运行、CLI、stdio）：

```powershell
cd desktop\sidecar

# 标准库 unittest（不需要额外依赖）
python -m unittest discover -s tests -t .

# 或 pytest
python -m pytest tests -q

# 只跑协议层
python -m unittest tests.test_protocol -v
```

测试会把临时目录放到仓库 `.tmp/sidecar-tests/`（当前执行环境的系统临时目录不允许
创建嵌套目录，且递归删除会被拒绝）。

真实 engine 的工作区回归（约 10s，需要 `engine/.venv`）：

```powershell
cd desktop\sidecar
python -m autotest_core --state-file ..\..\.tmp\state.json `
  --call project.open --params '{\"path\":\".\"}'
python -m autotest_core --state-file ..\..\.tmp\state.json --call workspace.open
```

## 打包

```powershell
cd desktop\sidecar
.\build.ps1                       # 产物：..\src-tauri\binaries\autotest-core-<triple>.exe
```

`build.ps1` 会：

1. 用 `rustc -vV` 取 host triple；
2. 调 PyInstaller 打包 `autotest_core/__main__.py`（`--paths ../../engine/src` 只是预留，
   sidecar 本身不 import engine）；
3. 把产物按 Tauri `externalBin` 命名复制到 `../src-tauri/binaries/`。

打包态还需要把 `engine/` 作为资源一起分发（sidecar 通过项目的 `engine/` 或
`AUTOTEST_ENGINE_ROOT` 找脚本）；仅打 Python 入口不包含 `engine/scripts`。

## 安全边界

- 不开本地端口，只走 stdio；
- 不通过 shell 执行命令；pytest 参数以参数数组传给 `Popen`；
- `targets` 限定在 engine 内，拒绝绝对路径与 `..`；
- 不读取、不返回 `.env` 内容；`diagnose` 对环境变量做 key 级脱敏；
- 事件与日志不包含请求参数，避免凭据泄漏；
- 文件写入仅限状态文件、临时请求/响应文件与 lastRun 缓存（`engine/.tmp`）。

## 与 Tauri 的关系

- `desktop/src-tauri/src/sidecar.rs` 负责进程启动、请求 id 匹配、超时、事件转发与 `sidecar_restart` 重启；
- 前端通过 `invoke("rpc", {method, params})` 调用；事件走 `rpc:event`；设置页用 `sidecar_status` / `sidecar_restart` 探测与重启；
- 打包前把 `build.ps1` 产物放进 `src-tauri/binaries/`，并在 `tauri.conf.json` 增加
  `bundle.externalBin: ["binaries/autotest-core"]`；
- 开发态可直接用 `python -m autotest_core`，不需要先打包。
