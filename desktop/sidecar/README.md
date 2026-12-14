# autotest-core · JSON-RPC 2.0 Sidecar（已停用）

> **生产运行时不再启动本进程。** Rust 宿主已接管文件/路径/监听/Git/项目配置/工作区/
> 运行账本/运行执行与全部前端命令；本包仅保留为 `desktop/host-core` parity 测试的
> Python 参照实现（不打包、不作为 Tauri 命令通道）。引擎适配器由宿主直接拉起。

桌面端的 Python sidecar 入口。它只做四件事：

1. **协议层**：NDJSON + JSON-RPC 2.0 over stdio（stdout 只跑协议，日志走 stderr）；
2. **文件服务**：路径校验、stat/hash、按需读取文本，错误映射成 `E_*`；
3. **文件监听 + 工作区索引**：轮询项目根、防抖合并、按文件/域失效，调用引擎适配器重算；
4. **桌面状态**：当前项目、最近项目、运行账本与事件流。

数据引擎（pytest 收集 / YAML 扫描）仍然在 `engine/`，**不复制**到
`desktop/sidecar`。sidecar 只依赖 Python 标准库；引擎侧的 pytest/PyYAML 在适配器子进程里跑。

```text
┌──────────────────────────────┐
│ Tauri / 测试脚本              │
│ invoke("rpc", {method, params})│
└──────────────┬───────────────┘
               │ NDJSON JSON-RPC 2.0 over stdio
┌──────────────▼───────────────┐
│ autotest_core                │
│  server / protocol / registry│
│  methods: system/project/    │
│           engine/fs/watch/   │
│           workspace/cases/   │
│           git/run            │
│  services: files/watch/      │
│            project/engine    │
│  engines: manifest/registry/ │
│           trust/preflight    │
│  workspace: index/service/   │
│             plan/watcher     │
└──────────────┬───────────────┘
               │ subprocess（cwd=引擎包）
┌──────────────▼───────────────┐
│ engine/scripts/adapter_v2.py │
│ pytest 收集 / YAML 扫描      │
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

开发时让 sidecar 指向仓库里的内置引擎：注册表在启动时会按
`AUTOTEST_BUILTIN_ENGINE`（或从本文件向上找 `engine/autotest.engine.yaml`）
自动登记内置引擎，并在记录缺省或由本应用为同一目录签发时自动信任，因此直接打开
`engine/` 这个自带示例项目即可：

```powershell
python -m autotest_core --project E:\Code\auto_test\engine
```

**只支持 pytest，所以用户项目不需要清单**：`project.open` 会按 `pytest.ini` /
`conftest.py` / 配置里的 `[tool.pytest]` / pytest 用例文件识别目录（`scan_tree`
返回 `pytest` 证据），自动绑定内置 `builtin-pytest`、把最强的用例目录（以及独立的
数据目录）写成根，并生成 `.autotest/autotest.project.yaml`。非 pytest 目录仍按只读
（L0）打开；显式 `engineId` 或已保存的引擎选择优先于自动识别。

**解释器是每个项目的本机选择**：`{python}` 按「项目配置 → `AUTOTEST_PYTHON` →
项目 `.venv/venv/env` → 引擎 `.venv` → 当前解释器 → `PATH`」解析，运行、Analyzer 与
体检共用同一个值；`project.config.set` 的 `python` 可覆盖（绝对路径，存
`projects.json`，不写进项目文件），`project.python.detect` 显式探测候选并报告版本与
pytest（不在打开项目时自动跑）。探测时还会找 poetry / conda / pyenv 的**项目外环境**
（`poetry env info -p`、`pyenv which python`，每个最多 2.5s）；自动解析不跑这些命令。

## 协议

一行一个 JSON 值，UTF-8，stdout 只输出协议帧。请求、响应、通知、批量都遵循
[JSON-RPC 2.0](https://www.jsonrpc.org/specification)：

```json
{"jsonrpc":"2.0","id":1,"method":"ping"}
{"jsonrpc":"2.0","id":1,"result":{"app":"autotest-core","protocolVersion":1}}
{"jsonrpc":"2.0","id":1,"method":"project.open","params":{"path":"E:\\qa\\demo"}}
{"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"PROJECT_NOT_FOUND","data":{"code":"E_PROJECT_NOT_FOUND","path":"..."}}}
```

- `id` 支持 string / number / null；**没有 id 是通知**，不写响应；
- `params` 支持对象（by-name）和数组（by-position，按方法表声明顺序）；
- 批量请求用 JSON 数组；空数组返回一条 `-32600`；全通知批量的响应为空；
- 解析失败返回 `-32700` + `id: null`；结构错误 `-32600`；未知方法 `-32601`；参数错误 `-32602`；
- 应用错误用 `-32001`…`-32020`，`data.code` 是前端可直接 switch 的 `E_*`。

完整契约（方法、参数、返回、事件、错误码）见
[`docs/sidecar-protocol.md`](../../docs/sidecar-protocol.md)。

## 方法表

| 方法 | 说明 |
| --- | --- |
| `ping` | 健康检查：版本、pid、Python、当前项目、engine、buildPolicy |
| `doctor` | 环境自检：项目、engine、信任、工具链、Git、状态目录 |
| `diagnose` | 诊断快照（环境变量已脱敏），含 `runs` 最近运行，用于排查桌面端问题 |
| `shutdown` | 先写响应，再停止读 stdin、取消运行、清理子进程 |
| `project.open` | 打开 v2 项目；pytest 项目自动绑定内置引擎并生成根；否则按「项目根清单 → 注册表 → 项目目录内按 id 搜索」解析 |
| `project.config.set` | 保存项目配置（根 + 本机解释器）并重新生成 `.autotest/autotest.project.yaml` |
| `project.python.detect` | 探测候选 Python 解释器（显式动作：探测版本与 pytest） |
| `project.python.repair` | 修复运行环境：选可启动且带 pytest 的解释器并写回配置；`install` 时才 pip 安装 pytest |
| `project.info` | 当前项目、项目配置、引擎绑定与注册表状态 |
| `project.roots` | 当前项目的根（读写边界） |
| `project.scan` | 扫描任意目录，给用例 / 数据 / 代码根的建议；项目内的引擎目录不参与候选，单独返回（只读） |
| `project.paths` | 批量检查项目相对路径是否存在（含「不能指进引擎目录」；只读） |
| `project.validate` | 校验项目配置、引擎、工具链与根 |
| `project.close` | 关闭项目并清空 `current` 状态 |
| `project.recent` | 最近项目（最多 10 条） |
| `engine.list` / `engine.register` / `engine.unregister` | 引擎注册表（保留给内置引擎与测试；桌面端没有引擎页，不再调用） |
| `engine.enable` / `engine.reload` / `engine.trust` | 启用停用 / 重读清单与信任 / 确认信任（同上，内部/测试用） |
| `engine.info` / `engine.doctor` / `engine.logs` | 单引擎信息 / 宿主侧体检 / 日志（v2 Analyzer 不保留历史） |
| `workspace.open` | 打开工作区：返回 `schemaVersion / workspaceId / roots / available / version / engine / trust` |
| `workspace.status` | 版本、计数、监听、Analyzer 与账本状态 |
| `workspace.get` | v2 瘦投影：cases/data 的 units；`since` 命中返回 `unchanged` |
| `workspace.unit` | 单个 unit 的完整 payload |
| `workspace.data.rows` | 按 group 懒加载参数行（`ids` ≤100，单组 ≤1000 行） |
| `workspace.diagnostics` | v2 分析诊断（编辑器波浪线） |
| `workspace.git` | 宿主 Git 快照透传（branch / HEAD / 变更文件） |
| `workspace.runs` | 运行账本索引（`limit` 1..200；`since` 命中返回 `unchanged`） |
| `workspace.refresh` | 重建 cases/data，返回 `{versions, changed}` delta |
| `workspace.delta` | 按 since 版本返回 `{versions, changed}` |
| `workspace.close` | 停止监听并清空缓存 |
| `fs.stat` / `fs.readText` / `fs.list` | 只读文件服务（项目根 / 只读 `engine` 根）；`readText` 返回 LF 文本 |
| `fs.writeText` | 写 LF 文本（仅 authoring 根；CAS + 原子写；按原文件恢复换行与 BOM） |
| `watch.start` / `watch.stop` / `watch.status` | 监听控制与诊断 |
| `git.status` / `git.diff` | branch / HEAD / 工作区文件；单文件或整仓差分 |
| `run.start` | 启动一次运行并立即返回 `runId`（进度走 `run.status`，结束发 `run.finished` 事件） |
| `run.status` | 运行状态 + 日志尾部（`logTail`） |
| `run.cancel` | 取消运行（Windows 用 `taskkill /T /F` 收整棵进程树） |
| `run.list` | 最近运行列表（精简 `_ui` 形状） |
| `run.history` | 运行账本索引（与 `workspace.runs` 同一份文档） |
| `run.latest` | 当前引擎最近一次运行 |
| `run.log` | 读取一次运行的持久化日志（账本 `artifacts/run.log`） |
| `run.import` | 只读导入结果目录（当前仅 JUnit），只写账本 |
| `run.attachment` | 按需读取运行附件（账本 artifacts，reference 模式按记录目录回落，≤16MB） |
| `cases.templates` / `cases.create` / `cases.validate` | 引擎模板、新建用例文件、校验（`syntax` 不执行代码） |
| `edit.undo` | 用 `.autotest/edits` 快照撤销最近一次保存 |
| `draft.save` / `draft.get` / `draft.list` / `draft.clear` | 编辑器草稿（存应用数据，不进项目） |

### `workspace.*`（v2 原生载荷）

```json
{"jsonrpc":"2.0","id":2,"method":"workspace.open"}
```

返回工作区事实（没有 `providers / built / complete / builds / phase / generatedAt`）：

```json
{
  "schemaVersion": 2,
  "workspaceId": "v2:E:/project",
  "projectRoot": "E:/project",
  "engineRoot": "E:/engines/builtin-pytest",
  "engine": {"id": "builtin-pytest", "version": "2.0.0", "root": "E:/engines/builtin-pytest", "profile": "full"},
  "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
  "available": {"cases": true, "data": true, "run": true, "edit": true},
  "version": {"cases": "v3", "data": "v7"},
  "workspaceVersion": "cases:v3-data:v7",
  "watching": false,
  "trust": {"ok": true}
}
```

- **读即阻塞到分析完成**：`workspace.open` 不启动任何进程；第一次
  `workspace.get("cases"|"data")` 启动 Analyzer 并等到分析结束才返回——只有“完成”或
  “真实错误”，没有构建轮询；
- `workspace.get` 两个分支都返回 `{kind, version, available, trusted, unchanged, units}`；
  `available` 表示**引擎能力**（与信任无关）：引擎提供但未信任时 `available:true`、
  `trusted:false`、`units:[]`（不启动 Analyzer）；引擎不提供时 `available:false`；
- `workspace.git` 原样返回宿主 `git.status`：`{available, root, branch, head, headShort,
  upstream, ahead, behind, dirty, files:[{path, index, worktree, status}], truncated,
  counts, generatedAt}`；不是仓库时 `{available:false, root:null, reason, generatedAt}`；
- `workspace.runs`（`limit` 默认 50、1..200）返回账本文档
  `{version, generatedAt, index:{source, repo, runs, notes}, warnings, full}`；
  `since` 命中返回 `unchanged:true` + 空 `runs`；
- `workspace.delta` / `workspace.refresh` / `workspace.changed` 事件同形：
  `{workspaceId, workspaceVersion, ts, reason, versions:{cases,data}, changed:{kind:true}}`；
  `refresh` 的 `changed` 只含版本确实变化的域，`delta` 的 `reason` 是 `sync`；
- 前端自己把 v2 载荷映射成展示形状——sidecar 不再产出 v1 投影
  （`workspace.cases` / `workspace.data` 已删除）。

事件（JSON-RPC 通知，`reason` 为 `watch`）：

```json
{"jsonrpc":"2.0","method":"event","params":{"type":"workspace.changed","ts":"...",
 "workspaceId":"v2:E:/project","workspaceVersion":"cases:v3-data:v7",
 "reason":"watch","versions":{"cases":"v3","data":"v7"},"changed":{"cases":true}}}
```

完整形状见 [`docs/sidecar-protocol.md`](../../docs/sidecar-protocol.md)。重建进度另发
`workspace.build`（`state: running / ok / error`）；`state:"error"` 会被前端消费并显示
错误横幅。

### `run.start` 与事件

```json
{"jsonrpc":"2.0","id":3,"method":"run.start",
 "params":{"targets":["tests/unit/test_config.py"],"filters":{"tag":"not e2e"},"timeoutSec":600}}
```

`targets` 是**项目相对路径**（或 `Case.runTarget`）；`filters` 的对象键必须由清单
`execution.filters` 声明（内置引擎声明了 `tag` / `name`）。`markers`、`extraArgs` 这类
未声明参数会被静默忽略，不会报错也不会生效。

长任务不阻塞 RPC worker。运行结束发 `run.finished` 通知：

```json
{"jsonrpc":"2.0","method":"event",
 "params":{"type":"run.finished","ts":"...","runId":"run-...","state":"succeeded",
  "status":"passed","exitCode":0,"durationMs":1234,"counts":{"total":10,"passed":10,"unmatched":0},"unmatched":0}}
```

失败分支是 `{runId, state:"failed", message}`。**日志行不发事件**：它们留在宿主内存
（`run.status.logTail`），需要持久化日志时调 `run.log`。

约束：

- 同一时间只允许一个运行；重复 `run.start` 返回 `E_RUN_BUSY`；
- `targets` 必须是项目根内的相对 POSIX 路径，拒绝绝对路径、`..` 和越界路径；
- `timeoutSec` 1..7200，默认 1800；超时/取消后由运行状态体现，宿主负责收进程树。

## 错误码

| JSON-RPC code | message | `data.code` | 场景 |
| --- | --- | --- | --- |
| -32700 | `PARSE_ERROR` | — | 行不是合法 JSON |
| -32600 | `INVALID_REQUEST` | — | 缺 `jsonrpc` / `method`、id 非法、空批量 |
| -32601 | `METHOD_NOT_FOUND` | — | 未知方法 |
| -32602 | `INVALID_PARAMS` | — | 参数缺失、类型错、位置参数过多 |
| -32603 | `INTERNAL_ERROR` | — | 未捕获异常（`data` 带 type/detail） |
| -32001 | `PROJECT_NOT_FOUND` | `E_PROJECT_NOT_FOUND` | 项目路径不存在 |
| -32002 | `PROJECT_INVALID` | `E_PROJECT_INVALID` | 路径不是目录 / 项目文件非法 |
| -32003 | `ENGINE_NOT_FOUND` | `E_ENGINE_NOT_FOUND` | 引擎未注册 / 项目未绑定引擎 |
| -32004 | `WORKSPACE_FAILED` | `E_IO / E_PARSE / E_SCHEMA / E_TIMEOUT / E_BUSY / E_NO_PROVIDER / E_STALE` | 工作区/分析失败 |
| -32006 | `RUN_NOT_FOUND` | `E_RUN_NOT_FOUND` | runId 不存在 |
| -32007 | `RUN_BUSY` | `E_RUN_BUSY` | 已有运行在跑 |
| -32008 | `UNSUPPORTED` | `E_UNSUPPORTED` | 引擎/参数不支持该能力 |
| -32009 | `TIMEOUT` | `E_ENGINE_TIMEOUT` | 适配器请求超时 |
| -32011 | `FS_FAILED` | `E_NOT_FOUND / E_NOT_DIR / E_OUTSIDE_ROOT / E_TOO_LARGE / E_BINARY / E_INVALID_PATH / E_IO / E_CONFLICT` | 文件服务/附件读取失败；CAS 冲突是这里 + `E_CONFLICT` |
| -32012 | `ENGINE_UNTRUSTED` | `E_UNTRUSTED` | 引擎未受信任 |
| -32013 | `ENGINE_TOOLCHAIN` | `E_TOOLCHAIN` | 缺运行时工具 |
| -32014 | `ENGINE_SCHEMA` | `E_ENGINE_SCHEMA` | 清单/注册表非法 |
| -32016 | `CONFLICT` | `E_ENGINE_EXISTS` | `engine.register` 同 id 已注册且未带 `replace`；CAS 冲突仍是 `-32011` + `E_CONFLICT` |
| -32017 | `ENGINE_PROTOCOL` | `E_ENGINE_PROTOCOL` | 适配器握手/应答形状非法 |
| -32018 | `ENGINE_RESULTS` | `E_RESULTS` | 结果解析/导入失败 |
| -32020 | `ENGINE_CRASH` | `E_ENGINE_CRASH` | 适配器进程崩溃 |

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
| `AUTOTEST_BUILTIN_ENGINE` | 内置引擎包目录（含 `autotest.engine.yaml`） | 从本文件向上找 `engine/` |
| `AUTOTEST_APP_DATA` | 注册表/信任/账本/草稿/日志目录 | 状态文件所在目录 |
| `AUTOTEST_PYTHON` | 启动 sidecar 的解释器；同时是引擎 `{python}` 解析的**第一优先** | 当前解释器 |
| `AUTOTEST_SIDECAR_STATE` | 状态文件路径 | 按平台 |
| `AUTOTEST_STATE_DIR` | 状态目录（与上者二选一） | 按平台 |
| `AUTOTEST_REPO_ROOT` | 解析相对项目路径时的仓库根提示 | 从本文件/当前目录向上找 |
| `AUTOTEST_SIDECAR_LOG_LEVEL` | stderr 日志级别 | `INFO` |

`AUTOTEST_BUILD_TIMEOUTS`、`AUTOTEST_SNAPSHOT_TIMEOUT`、`AUTOTEST_BUILD_RETRIES`、
`AUTOTEST_BUILD_RETRY_BACKOFF` 仍会被解析，但**只经 `ping.buildPolicy` 回报**，不约束
当前 v2 Analyzer/运行的实际行为（`--build-timeout` 同理）。监听间隔/去抖没有环境变量，
固定为 800ms / 350ms。

Tauri manager 额外识别：

| 变量 | 用途 |
| --- | --- |
| `AUTOTEST_CORE_CMD` | 完整启动命令（开发/自定义，如 `python -m autotest_core`） |
| `AUTOTEST_CORE_BIN` | 已打包 sidecar 的路径 |
| `AUTOTEST_SIDECAR_DIR` | sidecar 源码目录（`-m autotest_core` 的 cwd / `PYTHONPATH`） |

## 测试

sidecar 自带测试覆盖协议、参数、项目、引擎注册表/信任、文件服务、监听、工作区、Git、运行、CLI 与 stdio。**测试数量以实际输出为准**，不在文档里写死：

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

打包态还需要把 `engine/` 作为资源一起分发到 `<resources>/engines/builtin-pytest/`
（启动时通过 `AUTOTEST_BUILTIN_ENGINE` 指向它并自动登记）；仅打 Python 入口不包含
`engine/scripts`，内置引擎就跑不起来。

## 安全边界

- 不开本地端口，只走 stdio；
- 不通过 shell 执行命令；pytest 参数以参数数组传给 `Popen`；
- `targets` 限定在项目根内，拒绝绝对路径与 `..`；
- `diagnose` 只回显 `AUTOTEST_*` / `PYTHON*` / `GIT_*` 变量，并对含 password/token/key 等
  字样的 key 做脱敏；
- 事件与日志不包含请求参数，避免凭据泄漏；
- 文件写入仅限：应用数据（状态/注册表/信任/账本/草稿）、项目内 `.autotest/`（编辑快照与
  分析缓存），以及 `fs.writeText` 命中的 authoring 根。

## 与 Tauri 的关系

- `desktop/src-tauri/src/sidecar.rs` 负责进程启动、请求 id 匹配、超时、事件转发与 `sidecar_restart` 重启；
- 前端通过 `invoke("rpc", {method, params})` 调用；事件走 `rpc:event`；设置页用 `sidecar_status` / `sidecar_restart` 探测与重启；
- 打包前把 `build.ps1` 产物放进 `src-tauri/binaries/`，并在 `tauri.conf.json` 增加
  `bundle.externalBin: ["binaries/autotest-core"]`；
- 开发态可直接用 `python -m autotest_core`，不需要先打包。
