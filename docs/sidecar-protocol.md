# autotest-core JSON-RPC 2.0 协议（v2）

> 组件：`desktop/sidecar`（产品名 `autotest-core`）
> 版本：协议 `2` / sidecar `0.2.0`
> 传输：NDJSON over stdio，UTF-8，一行一个 JSON 值
> 状态：已实现（Python）；Tauri 侧走 `rpc` 命令与 `rpc:event` 事件

---

## 1. 设计约束

1. **不开端口**：只通过 stdin/stdout 通信，避免本地端口、防火墙与鉴权面。
2. **stdout 只跑协议**：日志、警告、pytest 输出都写 stderr。
3. **sidecar 是薄层**：pytest 收集、YAML、Git、Allure 聚合在 `engine/scripts`；sidecar 负责文件服务、监听、缓存、进程与协议。
4. **单用户单机**：无登录、无租户；权限来自 OS 用户与 Git/DB 凭据。
5. **长任务不阻塞**：`run.start` 立即返回 `jobId`；工作区基线构建在后台线程，读方法等待对应 provider 就绪。

---

## 2. 帧格式

### 2.1 请求

```json
{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}
```

- `jsonrpc` 必须精确等于字符串 `"2.0"`；
- `method` 必须是非空字符串；
- `id` 可省略（通知）、字符串、数字或 `null`；布尔/对象/数组非法；
- `params` 可省略、对象或数组；数组按方法表 `positional` 顺序映射；
- 单行上限 32MB（`MAX_LINE_BYTES`）；超限行会被 drain，并返回一条 `-32600`（`detail` 说明行超限），不会把截断 JSON 当请求解析。

### 2.2 响应

成功：

```json
{"jsonrpc":"2.0","id":1,"result":{...}}
```

失败：

```json
{"jsonrpc":"2.0","id":1,"error":{"code":-32004,"message":"WORKSPACE_FAILED","data":{"code":"E_IO","stage":"collect","message":"...","detail":"..."}}}
```

### 2.3 通知与批量

- 没有 `id` 的请求是通知，永远不写响应；
- 批量用 JSON 数组；空数组返回单条 `-32600`；批量内通知不产生响应；
- 批量内每个元素独立校验。

### 2.4 事件

```json
{"jsonrpc":"2.0","method":"event","params":{"type":"workspace.changed","ts":"2026-12-09T19:00:00.000Z","workspaceId":"...","kinds":{...}}}
```

---

## 3. 错误模型

两层错误码：

- `error.code`：JSON-RPC 规范码或实现定义码；
- `error.data.code`：稳定的 `E_*` token，前端可 switch。

| code | message | data.code | 说明 |
| --- | --- | --- | --- |
| -32700 | `PARSE_ERROR` | — | 行不是合法 JSON |
| -32600 | `INVALID_REQUEST` | — | 非对象、缺/错 `jsonrpc`、缺 `method`、id 非法、空批量 |
| -32601 | `METHOD_NOT_FOUND` | — | 未知方法 |
| -32602 | `INVALID_PARAMS` | — | 参数缺失/类型错/位置参数过多 |
| -32603 | `INTERNAL_ERROR` | — | 未捕获异常（debug 下带 traceback） |
| -32001 | `PROJECT_NOT_FOUND` | `E_PROJECT_NOT_FOUND` | 项目路径不存在 |
| -32002 | `PROJECT_INVALID` | `E_PROJECT_INVALID` | 路径不是目录 / engineRoot 非法 |
| -32003 | `ENGINE_NOT_FOUND` | `E_NO_PROVIDER` | 项目没有可用 engine |
| -32004 | `WORKSPACE_FAILED` | `E_IO/E_PARSE/E_SCHEMA/E_TIMEOUT/E_BUSY/E_NO_PROVIDER/E_STALE` | 语义扫描/工作区失败；保留 stage.message.detail |
| -32005 | `GIT_FAILED` | `E_GIT_FAILED` | 保留；`git.status` 以 `available:false` 降级 |
| -32006 | `RUN_NOT_FOUND` | `E_RUN_NOT_FOUND` | jobId 不存在 |
| -32007 | `RUN_BUSY` | `E_RUN_BUSY` | 已有运行在跑 |
| -32008 | `UNSUPPORTED` | — | 保留 |
| -32009 | `TIMEOUT` | — | 保留 |
| -32010 | `CANCELED` | `E_CANCELED` | 保留 |
| -32011 | `FS_FAILED` | `E_NOT_FOUND/E_NOT_DIR/E_OUTSIDE_ROOT/E_TOO_LARGE/E_BINARY/E_INVALID_PATH/E_IO` | 文件服务/附件读取失败 |

约定：应用错误的 `message` 用大写 token，人类可读句子放 `data.message`；不把 Python traceback 作为默认响应内容，只有 `AUTOTEST_SIDECAR_DEBUG=1` 才带。

---

## 4. 方法

所有方法 `params` 缺省为 `{}`。下表 `positional` 是数组参数顺序。

### 4.1 系统

#### `ping`

```json
{
  "app": "autotest-core",
  "appVersion": "0.2.0",
  "protocolVersion": 2,
  "pid": 4388,
  "python": "3.13.7",
  "pythonExecutable": "...",
  "platform": "win32",
  "startedAt": "...",
  "uptimeMs": 1234,
  "project": {"id": "...", "name": "...", "root": "...", "engineRoot": "..."},
  "engineRoot": "...",
  "semanticWorker": true,
  "workspace": {"workspaceId": "...", "phase": "ready", "watching": true}
}
```

#### `doctor` / `diagnose`

`doctor` 返回 `{ok, app, appVersion, protocolVersion, checks[], generatedAt}`；`diagnose` 返回 `{ping, environment, state, project, layout, workspace, jobs, generatedAt}`。

#### `shutdown`

返回 `{ok:true, pid}`，随后停止读 stdin、等待在飞请求、取消运行并退出。

### 4.2 项目

#### `project.open`（positional: `path`）

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `path` | string | 是 | 项目根目录；`"."` / 相对路径按工作区根解析 |
| `save` | boolean | 否 | 写入最近项目，默认 true |
| `engineRoot` | string | 否 | 显式 engine 目录 |

返回 `{schemaVersion, project:{id,name,root,engineRoot,python,healthy,git,warnings,openedAt}}`。

#### `project.info` / `project.validate` / `project.close` / `project.recent`

同 v1；`project.validate` 的 checks 使用 `semanticWorker`。

### 4.3 工作区与语义 provider

#### `workspace.open`

无参数。要求当前项目已打开。启动文件监听并后台构建首屏基线 `data + dataMeta`；`cases`、`junit`、`git`、`runs` 都由第一次 `semantic.*` 调用懒构建。每个 provider 使用独立的 worker plan：cases 不等待 junit/Git，Git 失败也不会让 cases 请求失败。返回 manifest：

```json
{
  "workspaceId": "3d041902ddf0",
  "projectRoot": "...",
  "engineRoot": "...",
  "workspaceVersion": "...",
  "providers": [{"kind":"cases","granularity":"file","include":["tests/**/*.py"],"globalInputs":["conftest.py"],"provides":["cases","data"],"version":1}],
  "watching": true,
  "built": [],
  "complete": [],
  "phase": "building",
  "generatedAt": "..."
}
```

`built` 记录构建过 unit 的 kind；`complete` 只记录已经由全量 plan 覆盖的 kind。watcher 构建单文件 cases 后 `built` 包含 cases，但 `complete` 不包含，直到首次 `semantic.cases` 触发全量收集。

#### `workspace.status`

返回 `{workspace, phase, versions, builtKinds, completeKinds, watching, watch, counts, lastError, lastEventAt}`。

#### `workspace.refresh`（params: `kinds?`）

强制全量重建；返回与 `workspace.changed` 同形状的 delta（`reason:"refresh"`，每个域带 `full:true`）。失败抛 `WORKSPACE_FAILED`，旧投影保留。

#### `workspace.close`

停止监听、清空缓存与投影，返回 `{ok:true}`。

#### `semantic.cases` / `semantic.data` / `semantic.git` / `semantic.runs`

参数 `since`（上一份该域 version）可选。命中返回 `{version, unchanged:true}`；否则返回完整投影：

```text
cases: {version, generatedAt, meta, fileOrder, files:{uri:{uri,version,sourceHash,rows,ranges}}, warnings, full:true}
data:  {version, generatedAt, groups:[RawDataGroup], files:{file:version}, warnings, full:true}
git:   {version, generatedAt, repo, files, warnings, full:true}
runs:  {version, generatedAt, index:RunIndex, warnings, full:true}
```

首次调用会触发对应 provider 构建：`semantic.cases` 同时排队 `junit`，但两者在独立 plan 中执行，cases 不等待 junit 返回，`lastRun` 随后通过推送补齐；`semantic.data` 等待 `dataMeta`，避免默认环境过滤把 group 全部隐藏；`semantic.git` / `semantic.runs` 独立懒构建。成功后进入推送。只有全量 plan 会把 kind 标记为 complete；单文件 watcher 增量不会被当作基线。

#### `semantic.delta`（positional/params: `since`）

`since` 是 `{cases?,data?,git?,runs?}`。返回 `{workspaceId, workspaceVersion, ts, reason:"sync", versions, kinds, warnings}`；未变化的域不出现。

### 4.4 文件服务

#### `fs.stat`（params: `root?`, `path`）

`root` 为 `engine`（默认）或 `project`。返回 `{path, exists, kind, size, mtimeMs, version}`；不存在时 `exists:false`，不报错。

#### `fs.readText`（params: `root?`, `path`）

返回 `{path, version, size, mtimeMs, eol, text}`；UTF-8、去 BOM、`errors="replace"`；超过 2MB → `E_TOO_LARGE`，二进制 → `E_BINARY`，越界 → `E_OUTSIDE_ROOT`。

#### `fs.list`（params: `root?`, `path?`, `recursive?`, `globs?`, `limit?`）

返回 `{path, entries:[{path,kind,size,mtimeMs}], truncated}`，最多 5000 条。

### 4.5 Git

#### `git.status`（params: `path?`）

不变：返回 branch/HEAD/工作区文件等；`available:false` 时带 `reason`，不抛错。

### 4.6 运行

#### `run.start` / `run.status` / `run.cancel` / `run.list`

同 v1。`run.start` 额外写 `engine/.tmp/sidecar-junit.xml` 供工作区更新 `lastRun`；结束后通知工作区重算 junit/runs。

#### `run.attachment`（positional: `dir`, `source`）

按需读取 Allure 附件。`dir` 必须解析到 `engine/output/allure-results`（或其子目录），`source` 必须是单个文件名；最大 16MB。返回 `{mime, base64}`。

---

## 5. 事件

| type | 载荷 | 触发 |
| --- | --- | --- |
| `fs.changed` | `workspaceId, seq, files[], truncated` | watcher 批量交付 |
| `workspace.changed` | `workspaceId, workspaceVersion, ts, reason, versions, kinds, warnings` | 重算成功且内容变化 |
| `workspace.error` | `workspaceId, kinds, code, stage, message, detail, ts` | 重算失败（旧投影保留；`kinds` 标记失败的 provider） |
| `workspace.closed` | `workspaceId` | 工作区关闭/项目切换 |
| `run.started` | `jobId, command, cwd` | 进程启动后 |
| `run.log` | `jobId, stream:"stdout", line` | 每行输出 |
| `run.finished` | `jobId, state, exitCode, durationMs, timedOut` | 进程结束/取消 |

`workspace.changed.kinds.cases` 是文件级 delta：`{version, generatedAt, meta, fileOrder, files:{uri: unit|null}, warnings}`；`data/git/runs` 变化时整域重发。

---

## 6. 生命周期与并发

```text
stdin ──▶ 读循环 ──▶ 解析/校验 ──▶ ThreadPool(4) ──▶ registry.invoke
             │                              │
             │                              ├─▶ stdout 响应（写锁）
             │                              └─▶ 事件（写锁）
             └─ shutdown：同步处理，先写响应再停
```

- 工作区基线构建与增量重算在独立线程，不占 RPC worker；
- 手动刷新与监听推送单飞合并；文件批量超过 20 个或 watcher 溢出时升级为全量；
- 项目切换会停止旧 watcher/worker，旧 generation 的结果丢弃；
- 退出时等待在飞请求、取消运行、停止监听并清理子进程。

---

## 7. 版本与兼容

- `protocolVersion` 当前为 `2`，`ping` 返回；
- v2 删除 `snapshot.reload`、`snapshot.cache`、`catalog.read`、`catalog.validate`，新增 `workspace.*`、`semantic.*`、`fs.*`、`watch.*`、`run.attachment`；
- 新增方法、给结果加字段是兼容变更；删除方法/改字段语义必须升 `PROTOCOL_VERSION`；
- frontend 应把 `data.code` 当作稳定契约，`message` 只用于展示。

---

## 8. 验收清单

1. `ping` / `doctor` 在无项目时可用；
2. `project.open` 能发现 `<root>/engine`，缺失时 `healthy:false` 而不是崩溃；
3. `workspace.open` 后 `semantic.data` 返回基线且 `phase=ready`；`semantic.cases/git` 首次调用触发懒构建并返回完整基线（单文件 watcher 增量不算完整基线）；
4. 改一个测试文件 → 收到 `workspace.changed`，`kinds.cases.files` 只含该文件；筛选状态不丢；
5. 改 YAML / 删 group → data 投影与 `unknown-group` 同步；
6. `semantic.runs` 首次构建运行记录；`run.finished` 后自动更新；
7. `fs.readText` 按需读取源码，越界/二进制/超大分别得到结构化错误；
8. 坏 JSON、坏 batch、坏 id、未知方法、坏参数分别得到 `-32700/-32600/-32601/-32602`；
9. 刷新/运行过程中 stdout 仍然只有合法 NDJSON。
