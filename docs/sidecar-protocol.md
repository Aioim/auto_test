# autotest-core JSON-RPC 2.0 协议（v1）

> 组件：`desktop/sidecar`（产品名 `autotest-core`）
> 版本：协议 `1` / sidecar `0.3.0` / 适配器协议 `2.1`
> 传输：NDJSON over stdio，UTF-8，一行一个 JSON 值
> 状态：**历史 / 测试契约**。生产运行时 Tauri 不再启动 sidecar，也没有 `rpc` 命令；
> 现行架构见 `docs/host-architecture-v3.md`。本协议仅用于 `desktop/host-core` 的
> parity 测试参照实现（`python -m autotest_core`），以及 conformance 契约测试。
>
> **本协议仍描述参照实现的旧语义**：项目级引擎绑定、引擎注册表、信任记录、descriptor
> 自动生成与扫描引擎包发现。生产宿主已把 pytest 引擎当成应用级能力，项目只保存根与
> 解释器；这些 `engine.*`、信任门控或项目级 `engineId` 不再属于现行桌面端契约。
>
> **协议从 1 重新开始编号**（见 `docs/engine-plugin-solution.md` §3）：没有旧版本
> 兼容层，旧客户端、旧清单、旧项目配置一律拒绝。当前版本已落地「引擎包 + 注册表 +
> 项目文件 + 路径策略 + 信任 + 前置体检」；`semantic.*` 已改名为 `workspace.*`（投影方法）。
> 适配器自己的握手协议是 `2.1`（见 §1.5），与这里 RPC 的 `protocolVersion=1` 是两件事。

---

## 1. 设计约束

1. **不开端口**：只通过 stdin/stdout 通信，避免本地端口、防火墙与鉴权面。
2. **stdout 只跑协议**：日志、警告、pytest 输出都写 stderr；适配器还会把 fd 1 重定向
   到 stderr，并用私有副本写协议帧，用户代码的 `print`/`os.write(1, …)` 污染不了响应。
   宿主侧再加一层兜底：不以 `{` 开头、也解析不成 JSON 的行按「噪声」跳过并记 WARN
   （`analyzer stdout 混入非协议行`），只有以 `{` 开头却坏掉的行才算 `E_ENGINE_PROTOCOL`
   ——一个用户 conftest 的 DEBUG 日志不该让整个工作区读不出来。
3. **sidecar 是薄层**：pytest 收集、YAML 扫描在引擎适配器；sidecar 负责文件服务、
   监听、Git 快照、账本、结果解析、进程与协议。
4. **单用户单机**：无登录、无租户；权限来自 OS 用户与 Git/DB 凭据。
5. **长任务不阻塞**：`run.start` 立即返回 `runId`；工作区的首次读取按需启动分析并
   阻塞到分析完成，之后从内存索引读取（读操作只有“完成”或“真实错误”）。

### 1.5 根模型与信任（适配器协议 2.1）

- `projectRoot` 是**唯一**的扫描/哈希/结果根；语义 unit 的 `uri` 与 `inputs` 全部是
  项目相对 POSIX 路径。`engineRoot` 只是框架包的 import 路径，任何 provider 都不扫描它。
- 清单 `results.dir` 是**项目相对**路径；适配器在项目内创建它（打包引擎目录可只读）。
- Analyzer 的缓存写在项目内 `.autotest/cache`（不写引擎包）；运行账本写在应用数据
  `<appData>/runs/<engineId>/`。
- 信任记录绑定引擎**绝对目录 + 清单文件 + 适配器入口 + 代码全树哈希**；任一不符即
  `untrusted`。未信任时不启动适配器、不执行 `runtime.tools[].probe`、拒绝全部写/执行方法
  （`E_UNTRUSTED`）；`workspace.open` 照常返回事实，能力字段按清单声明返回（不是 false），
  只是 `trusted: false`、`workspace.get` 的 `units` 为空，且不会启动适配器。
- 写/执行方法在 `Registry.invoke` 统一门禁：`fs.writeText`、`cases.create`、`cases.validate`、
  `edit.undo`、`draft.save/clear` 需要 `trusted`；`run.start` 需要 `trusted + preflight`。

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
{"jsonrpc":"2.0","method":"event","params":{"type":"workspace.changed","ts":"2026-12-09T19:00:00.000Z","workspaceId":"v2:...","versions":{"cases":"v3","data":"v7"},"changed":{"cases":true}}}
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
| -32002 | `PROJECT_INVALID` | `E_PROJECT_INVALID` | 路径不是目录 / 项目文件非法 |
| -32003 | `ENGINE_NOT_FOUND` | `E_ENGINE_NOT_FOUND` | 引擎未注册 / 项目未绑定引擎 |
| -32004 | `WORKSPACE_FAILED` | `E_IO/E_PARSE/E_SCHEMA/E_TIMEOUT/E_BUSY/E_NO_PROVIDER/E_STALE` | 分析/工作区失败；保留 stage.message.detail |
| -32005 | `GIT_FAILED` | `E_GIT_FAILED` | 保留；`git.status` 以 `available:false` 降级 |
| -32006 | `RUN_NOT_FOUND` | `E_RUN_NOT_FOUND` | runId 不存在 |
| -32007 | `RUN_BUSY` | `E_RUN_BUSY` | 已有运行在跑 |
| -32008 | `UNSUPPORTED` | `E_UNSUPPORTED` | 引擎/参数不支持该能力（如引擎没有 execution 能力） |
| -32009 | `TIMEOUT` | `E_ENGINE_TIMEOUT` | 适配器请求超时（分析/执行） |
| -32010 | `CANCELED` | `E_CANCELED` | 保留 |
| -32011 | `FS_FAILED` | `E_NOT_FOUND/E_NOT_DIR/E_OUTSIDE_ROOT/E_TOO_LARGE/E_BINARY/E_INVALID_PATH/E_IO/E_CONFLICT` | 文件服务/附件读取失败；CAS 版本冲突走这里 `E_CONFLICT` |
| -32012 | `ENGINE_UNTRUSTED` | `E_UNTRUSTED` | 引擎未受信任（清单/适配器/完整性哈希变更） |
| -32013 | `ENGINE_TOOLCHAIN` | `E_TOOLCHAIN` | 缺运行时工具（node/java/python 等），不会启动适配器 |
| -32014 | `ENGINE_SCHEMA` | `E_ENGINE_SCHEMA` | 清单/注册表非法 |
| -32015 | `EDIT_FAILED` | `E_READONLY/E_NOT_AUTHORABLE/E_VALIDATION/E_CONFLICT` | 编辑子系统；`cases.create` 目标已存在报 `E_CONFLICT` |
| -32016 | `CONFLICT` | `E_ENGINE_EXISTS` | `engine.register` 同 id 已注册且未带 `replace`；文件乐观锁冲突仍是 `-32011 FS_FAILED` + `E_CONFLICT` |
| -32017 | `ENGINE_PROTOCOL` | `E_ENGINE_PROTOCOL` | 适配器握手/应答形状违反协议 |
| -32018 | `ENGINE_RESULTS` | `E_RESULTS` | 结果解析/导入失败 |
| -32019 | `UNSUPPORTED_FILTER` | `E_UNSUPPORTED_FILTER` | 保留；运行里用到清单未声明的过滤器会让该次运行失败 |
| -32020 | `ENGINE_CRASH` | `E_ENGINE_CRASH` | 适配器进程崩溃或异常退出 |

引擎边界相关 token：`E_ENGINE_PATH`（清单内路径越界）、`E_ENGINE_EXISTS`（同 id 重复注册）、
`E_ENGINE_PROTOCOL`、`E_ENGINE_UNAVAILABLE`、`E_ENGINE_TIMEOUT`、`E_ENGINE_CRASH`、
`E_UNSUPPORTED`、`E_UNSUPPORTED_FILTER`、`E_RESULTS`、`E_NOT_IMPLEMENTED`。

约定：应用错误的 `message` 用大写 token，人类可读句子放 `data.message`；不把 Python traceback 作为响应内容（细节只写 stderr 日志）。

---

## 4. 方法

所有方法 `params` 缺省为 `{}`。下表 `positional` 是数组参数顺序。

### 4.1 系统

#### `ping`（返回示例）

```json
{
  "app": "autotest-core",
  "appVersion": "0.3.0",
  "protocolVersion": 1,
  "pid": 4388,
  "python": "3.13.7",
  "pythonExecutable": "...",
  "platform": "win32",
  "startedAt": "...",
  "uptimeMs": 1234,
  "appData": "...",
  "project": {"id": "...", "name": "...", "root": "...", "engineId": "...", "engineRoot": "..."},
  "engine": {"id": "...", "name": "...", "version": "...", "kind": "builtin", "source": "registry", "root": "...", "trusted": true, "profile": "full", "runnable": true, "editable": true, "capabilities": ["cases", "data", "run"]},
  "workspace": {"mode": "v2", "opened": true, "available": {"cases": true, "data": true, "run": true, "edit": true}, "version": {"cases": "v3", "data": "v7"}, "executionMode": "command"},
  "buildPolicy": {"timeouts": {"cases": 300, "data": 60, "git": 180, "junit": 60, "runs": 300}, "retries": 2, "backoff": [0.5, 2, 5]}
}
```

#### `doctor` / `diagnose`

`doctor` 返回 `{ok, app, appVersion, protocolVersion, checks[], generatedAt}`；`diagnose` 返回 `{ping, environment, state, registry, trust, project, engine, workspace, runs, generatedAt}`。

#### `ping`（字段说明）

返回 `{app, appVersion, protocolVersion, pid, python, pythonExecutable, platform, startedAt, uptimeMs, appData, project, engine, workspace, buildPolicy}`。

- `project`：`{id, name, root, engineId, engineRoot}`（未打开为 `null`）；
- `engine`：`{id, name, version, kind, source, root, trusted, profile, runnable, editable, capabilities[]}`（未绑定为 `null`）；
- 旧的 `layout` / `semanticWorker` 字段已删除：引擎事实统一从 `engine` 读。

#### `shutdown`

返回 `{ok:true, pid}`，随后停止读 stdin、等待在飞请求、取消运行并退出。

### 4.2 项目

#### `project.open`（positional: `path`）

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `path` | string | 是 | 项目根目录；`"."` / 相对路径按工作区根解析 |
| `save` | boolean | 否 | 写入最近项目，默认 true |
| `engineId` | string | 否 | 显式指定引擎（覆盖项目配置里的 engineId）；未注册时直接报错 |

解析顺序（不猜路径，只按引擎清单定位）：项目根目录的 `autotest.engine.yaml`（id 与
`engineId` 一致时）→ 内置 `builtin-pytest` → 注册表 `engine.id` → **项目目录内按 id 搜索引擎包**
（深度 ≤ 3，跳过依赖、构建与运行产物目录）。最后一种就是「引擎就在项目里」的情形（引擎仓库、
随项目附带的 `engine/`、CI 副本）：不要求先全局注册，`warnings` 会注明「引擎来自项目目录内的
path（不是注册表安装）」。三种来源都要通过信任检查（见 §1.5），引擎包本身只读；都找不到时无引擎
（只读打开），显式指定的 `engineId` 找不到则报 `E_ENGINE_NOT_FOUND`。

**只支持 pytest**：当本次调用与已保存配置都没有指定引擎时，`project.open` 会按
`pytest.ini` / `conftest.py` / 配置里的 `[tool.pytest]` / pytest 用例文件识别目录（证据见
`project.scan` 的 `pytest`）。识别成功则自动绑定 `builtin-pytest`、写成根，并生成
`.autotest/autotest.project.yaml`（`warnings` 说明是自动识别的）；非 pytest 目录不写任何文件，
仍按只读打开。内置引擎被停用时不会被自动识别绕过。

自动配置的根取扫描里**互不重叠的前 3 个**用例候选（父目录覆盖的叶子会折叠，`tests/` 与
`qa/` 两套独立套件都会保留），再额外加一个**独立于用例根**的 `testData` 根；位于项目根
（`.`）或用例根里面的数据目录不自动加，避免整棵树被当成可写数据。若项目
`addopts` 已声明 `--junitxml`，打开时 `warnings` 会说明应用运行时会用应用自己的结果路径
（后加参数生效），终端直接运行 pytest 不受影响。

返回 `{schemaVersion, project}`，其中 `project`：

```json
{
  "id": "556d7eb4ecfb",
  "name": "engine",
  "root": "E:/work/engine",
  "schemaVersion": 2,
  "projectFileV2": {"schemaVersion":2, "path":"...", "engine":{"id":"builtin-pytest"}, "roots":[{"id":"cases","kind":"testCase","path":"tests"}]},
  "engine": {
    "id": "builtin-pytest", "name": "内置 pytest 引擎", "version": "2.0.0", "kind": "builtin",
    "root": "E:/tools/builtin-pytest", "trusted": true, "profile": "full"
  },
  "engineRoot": "E:/tools/builtin-pytest",
  "python": "E:/qa/demo/.venv/Scripts/python.exe",
  "roots": [{"id":"cases","kind":"testCase","path":"E:/work/engine/tests","relative":"tests","origin":"project","writable":true}],
  "writableRoots": ["cases", "data"],
  "healthy": true,
  "git": {...},
  "warnings": [],
  "openedAt": "..."
}
```

`engine` 是**对象** `{id, name, version, kind, root, trusted, profile}`，未绑定引擎时为 `null`；
`engineRoot` 是字符串或 `null`；`profile` ∈ `readonly / runner / authoring / full`，未信任恒为
`readonly`。`python` 是 `{python}` 这一次解析到的解释器**绝对路径**（项目配置优先，否则按
`AUTOTEST_PYTHON → 项目 .venv/venv/env → 引擎 .venv → 当前解释器 → PATH` 自动选择），未绑定
引擎时为 `null`。

`healthy` 只表示**引擎已绑定且已信任**；缺项目配置、缺引擎、缺工具链、未信任都**不阻断
打开**：项目只读打开，`warnings` 给出可操作原因；未信任时 `workspace.open` 不会启动引擎
进程（见 §1.5）。工具链探针不在打开时执行（`engine.doctor` 才跑）。

#### 项目配置与生成物

项目的**事实来源是项目配置**：`{engineId, roots[], python?}`，存在应用数据目录
`<appData>/projects.json`（按项目根规范化后为键，单机一份）。`python` 是**本机**选择（解释器
绝对路径），因此只存配置、**不写进项目生成物**；项目里的 `.autotest/autotest.project.yaml` 是
`{engineId, roots[]}` 的**生成产物**：

- 打开项目时按配置重新生成（内容相同则不重写，避免 watcher 抖动）；
- 项目里已有生成物但没有配置（例如别人给的项目）时，把生成物收编为配置；
- 两者都没有 → 只读打开，提示在「项目配置」页保存；
- 项目**根目录**的 `autotest.project.yaml` 是旧位置，**永不读取**，只在 `warnings` 与
  `project.validate` 的 `legacyProjectFile` 检查里提示；
- 生成失败（磁盘不可写）按 `E_PROJECT_INVALID` 上报，不会假装「未配置」。

根由用户显式配置，**不**按 `tests/`、`test_data/`、`src/` 这类引擎约定目录发现：引擎的
目录结构不代表项目的测试用例 / 测试数据结构。

#### `project.config.set`（params: `path?`, `engineId?`, `python?`, `roots?`）

保存项目配置并立即重新生成 `.autotest/autotest.project.yaml`。`roots` 是
`[{id, kind, path}]`：`id` 匹配 `^[a-z][a-z0-9._-]{0,31}$` 且唯一，`kind` ∈
`code / testCase / testData`，`path` 是项目相对 POSIX 路径（不能以 `/` 或盘符开头、不能含
`..`、不能反斜杠，`.` 表示项目根）。`engineId` 为空表示不绑定引擎；给了但在本地清单与注册表
都找不到时报 `E_ENGINE_NOT_FOUND`。

`python` 省略表示**保留**已保存的解释器；`null` 或 `""` 表示恢复自动选择；非空值必须是存在的
解释器文件，不存在报 `E_PROJECT_INVALID`（`field: "python"`）。它只写进应用数据配置，不进入
项目生成物。校验失败一律报 `E_PROJECT_INVALID`（`field` 指明位置），**不写盘、不改内存配置**。
返回 `{schemaVersion, path, relative, engineId, python, roots[], updatedAt, config}`，`config`
形状同 `project.info.config`。

`project.python.detect`（params: `path?`）是**显式**探测动作：先收集候选（含环境管理器），
再逐个启动解释器执行 `import pytest`（每个 4s 超时、整体 10s 预算），返回
`{schemaVersion, root, configured, effective, candidates[]}`；`candidates[]` 条目为
`{path, source, ok, version, pytest, error}`，`source` ∈ `项目配置 / AUTOTEST_PYTHON /
项目 .venv|venv|env / 引擎 .venv|... / poetry 环境 / conda 环境（CONDA_PREFIX） / pyenv /
当前解释器 / PATH`。

#### `project.python.repair`（params: `path?`, `install?`）

「修复运行环境」：按与运行相同的候选顺序探测解释器，选第一个能启动、且在清单要求 pytest
时确实带 pytest 的候选，写回项目配置（只改本机配置，不改项目生成物）。已保存但已失效的
解释器也会被探测后跳过，不会因为它“配置过”而继续阻塞修复。`install=true` 时，若最终选中的
解释器仍缺 pytest，会执行 `python -m pip install pytest`（180s 超时；这是唯一的联网动作，
默认关闭）。返回：

```json
{
  "schemaVersion": 2,
  "ok": true,
  "root": "E:/qa/demo",
  "engineId": "builtin-pytest",
  "previousPython": "<object object at 0x...>",
  "python": "E:/qa/demo/.venv/Scripts/python.exe",
  "changed": true,
  "installed": false,
  "checks": [{"name": "tool:python", "ok": true, "message": "python 3.13", "detail": "..."}],
  "candidates": [{"path": "...", "source": "项目 .venv", "ok": true, "version": "3.13.7",
                  "pytest": "9.0.2", "error": null}],
  "message": "运行环境可用：E:/qa/demo/.venv/Scripts/python.exe",
  "hint": null,
  "canInstall": false
}
```

`ok=false` 时 `message` 说明剩余问题；只差 pytest（缺失或版本过低）时 `canInstall=true`，
前端把「安装/升级 pytest」作为下一步按钮。前端在 `ok=true` 后重新 `project.open` + 读取投影。

poetry / conda / pyenv 的发现只在这次显式探测里发生（`poetry env info -p`、
`pyenv which python`，每个最多 2.5s，并要求项目里有 `poetry.lock`/`[tool.poetry]`、
`CONDA_PREFIX`/`conda-meta`、`.python-version` 标记）；打开项目、运行与体检的自动解析
**不会**跑这些命令，用户选中后按项目保存。打开项目与体检不会自动触发表格探测。

```json
{
  "root": "E:/qa/demo",
  "configured": true,
  "engineId": "builtin-pytest",
  "python": "C:/Python313/python.exe",
  "roots": [{"id": "cases", "kind": "testCase", "path": "qa/tests"}],
  "updatedAt": "2026-12-12T03:10:00Z",
  "file": {"path": "E:/qa/demo/.autotest/autotest.project.yaml",
           "relative": ".autotest/autotest.project.yaml", "exists": true},
  "legacyFile": {"path": "E:/qa/demo/autotest.project.yaml", "exists": false},
  "store": {"path": "C:/Users/qa/AppData/Roaming/autotest-core/projects.json", "count": 2}
}
```

#### `project.roots`

返回 `{schemaVersion, projectRoot, roots[]}`；`roots[]` 是**读写边界**：`origin` 为
`project` 或 `engine`，`writable` 只对 manifest `authoring` 声明的项目根为 true。

#### `project.scan`（params: `path`, `engineId?`）

「添加项目」弹窗的只读探测：扫描一个绝对目录（深度 ≤ 3、目录数 ≤ 400、条目预算 8000，
跳过 `.git` / `.venv` / `node_modules` / `dist` / `target` 等），返回**带证据**的候选：

- 用例候选：匹配引擎 `language.testPatterns`；未指定引擎或解析不到时用通用多语言模式
  （`test_*.py`、`*.spec.ts`、`*_test.go` …）；按 `api/`、`e2e/`、`unit/` 拆开的项目会额外给出
  共同父目录（如 `tests`，`reason` 里写「含 3 个子目录共 50 个用例文件」），叶子目录仍然保留；
- 数据候选：引擎 `language.dataPatterns`，或通用 `*.yaml/*.yml/*.json/*.csv`；`package.json`、
  `tsconfig.json` 这类工程元数据不算数据；父目录聚合规则同上；
- Page 候选：目录末级名称为 `page` / `pages`（大小写不敏感；即使目录为空也会列出，`files`
  为 0）。它们在配置里没有单独的根类型，采用后按 `code` 根保存。
- 代码候选：目录里有 `.git` 或 `pyproject.toml` / `package.json` / `Cargo.toml` / `go.mod` 等标记。

**引擎目录不算项目内容**：目录里有 `autotest.engine.yaml` 就是引擎包。项目里带着引擎（引擎
仓库里的 `engine/`、随项目附带的 `vendor/engine`、CI 副本）时，该目录既不下探、也不参与各类
候选——引擎自己的 `tests/`、`test_data/` 不是这个项目的根；根目录本身是引擎包时不受此限
（引擎仓库就是项目，它自己的 `tests/` 仍是项目用例），但根里嵌套的分析器清单会被静默跳过。
引擎包始终只读：即使项目根（常见的是 `.`）覆盖了引擎目录，写入仍以 `E_READONLY` 拒绝
（引擎根等于项目根时不受此限，那是「引擎仓库本身作为项目」）。

扫描会跳过 `.git`、`.venv`、`node_modules`、`dist`、`target` 等依赖与构建目录，也跳过
`output` / `results` / `allure-results` / `junit` 这类运行产物目录——它们不是测试数据；隐藏
文件（`.env`、`.pre-commit-config.yaml`）与引擎清单本身也按元数据处理，不会算成测试数据。

返回 `{schemaVersion, path, engineId, scanned, truncated, suggestions: {testCase, testData, pages, code},
pytest, engines, warnings?}`，每条建议是 `{path, files, reason}`（`path` 为项目相对路径，`.` 表示根）。
`pytest` 是框架识别证据 `{detected, confidence, evidence[], testFiles, testDirs[]}`：
`confidence` ∈ `none / medium / high`（`high` 来自 `pytest.ini`/`conftest.py`/配置里的 pytest
段，`medium` 只有 pytest 风格用例文件）；`project.open` 据此决定是否自动绑定内置引擎，弹窗也用它
说明「识别为 pytest 项目」。

`engines` 是扫描到的引擎包，条目为 `{path, id, name, version, kind, trusted, error?}`：
根目录自身是引擎包时 `path` 为 `.`，其余为项目相对路径；`trusted` 与当前信任记录一致
（未信任的引擎不会启动分析）；清单读不出来时 `id` 为 `null` 且 `error` 说明原因。弹窗可以把
这些引擎直接列进「引擎」下拉——绑定它们不需要先注册（`project.open` 会按 id 在项目内找到）。

返回结果**不写任何文件**，也不会自动写进项目配置：是否采用由用户在弹窗里决定。`engineId`
解析不到时为 `null`，原因在 `warnings`。

#### `project.paths`（params: `path`, `paths[]`）

逐条检查项目相对路径：返回 `{schemaVersion, root, results: [{path, exists, isDir, error}]}`。
空白项跳过；语法非法（`..`、绝对路径）、越出项目根、或落在项目内的引擎目录里（引擎只读，
不能当项目根）的条目在 `error` 里说明，不中断整批。只读，用于弹窗里「写错的路径当场变红」。

#### `project.info` / `project.validate` / `project.close` / `project.recent`

`project.info` 返回 `{schemaVersion, project, config, state}`；`project` 载荷与
`project.open` 相同，`config` 是「项目配置」页的编辑载荷（形状见 §4.2，没有打开项目时为
`null`）。引擎事实只在 `project.engine` 一处下发：
`{id, name, version, kind, root, profile, runnable, editable, capabilities[]}`（无引擎为 `null`），
不再重复顶层 `engine`，也不带注册表、信任或项目绑定字段。
`project.validate` 的 checks 名称：`root`、`projectFile`、`engine`、`python`、`tool:<工具名>`、
`root:<id>`、`roots`、`pytestConfig`、`legacyProjectFile`、`git`。每项 `status` ∈
`ok / warn / error`，`valid` 只把 `error` 视为失败：不是 Git 仓库、没有绑定引擎、项目还没有
声明根、根目录留着旧的位置文件、`pytestConfig` 的 `addopts` 已声明 `--junitxml` 都是 `warn`
（可继续使用），项目文件不可读或声明了却不存在的根才是 `error`；失败项的 `message` 直接描述
现状（例如「根 cases 不存在」），可直接展示给用户。引擎检查与
`project.open` 用同一套解析顺序（项目根清单 → 内置 `builtin-pytest` → 注册表 → 项目内按 id
搜索），所以绑定内置引擎、不自带清单的 pytest 项目在体检里也是 `ok`，不会误报「清单缺失」。

### 4.3 工作区

工作区只有一套 v2 索引：`workspace.open` 发布事实，`workspace.get` 读瘦投影，
`workspace.delta` 比较版本。sidecar **不再**把索引投影成 v1 的 UI 形状
（`workspace.cases` / `workspace.data` 已删除），展示映射由前端完成。
`git` / `runs` 也是 v2 原生载荷，sidecar 只做取数与文档组装。

#### `workspace.open`

无参数，要求当前项目已打开。不启动任何进程：引擎已绑定、已信任时，
第一次 `workspace.get` 才按需启动分析并**阻塞到分析完成**（没有后台构建轮询）。返回：

```json
{
  "schemaVersion": 2,
  "workspaceId": "v2:E:/project",
  "projectRoot": "E:/project",
  "engineRoot": "E:/engines/builtin-pytest",
  "python": "E:/project/.venv/Scripts/python.exe",
  "engine": {"id": "builtin-pytest", "version": "2.0.0", "root": "E:/engines/builtin-pytest", "profile": "full"},
  "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
  "available": {"cases": true, "data": true, "run": true, "edit": true},
  "version": {"cases": "v3", "data": "v7"},
  "workspaceVersion": "cases:v3-data:v7",
  "watching": false,
  "trust": {"ok": true, "...": "..."}
}
```

- `workspaceId` 是 `v2:<projectRoot 绝对路径>`（`Path.resolve()` 之后）；
- `engine` / `engineRoot` 来自当前引擎清单；没有引擎时 `engine: null`、`engineRoot: ""`；
  `engine.profile` ∈ `readonly / runner / authoring / full`，未信任恒为 `readonly`；
- `roots` 保持 `{id, kind, path}`；`available` 是**引擎能力**（与信任无关），不可用不是错误；
- `python` 是引擎 `{python}` 解析到的解释器（没有引擎或解析失败为 `null`）；
  前端用它拼「复制运行命令」，不再猜仓库布局；
- `version` 是每个语义域的 revision，`workspaceVersion` 是 `cases:<v>-data:<v>` 拼接；
- `trust` 是信任记录；没有引擎时为 `null`，未信任时 `{"ok": false, ...}`。

#### `workspace.status`

返回 `{mode, opened, available, counts, version, engine, trust, executionMode, namespace, manifest}`；
方法层再补 `analyzer`、`watch`、`diagnostics`、`ledger`。

#### `workspace.refresh`（params: `kinds?`）

只重建 `cases` / `data`（其它值忽略）。先记录刷新前版本，清空对应索引、
`analyzer.reset_loaded()` 后重新加载；返回与 `workspace.delta` 同形的 delta
（`reason: "refresh"`），`changed` 只含**确实发生版本变化**的域。

`kinds` 缺省或为空数组表示两个分析域都重建；显式给出的列表会被过滤，因此只点
宿主侧域（如 `["git"]`、`["runs"]`）的请求**不重建任何分析域**（`changed` 为
`{}`），前端自己重读 git/runs 即可。

#### `workspace.close`

停止监听、关闭适配器、清空索引与缓存，返回 `{ok:true}`。

#### `workspace.get`（params: `kind`, `since?`）

v2 瘦投影：`{kind, version, available, trusted, unchanged, units}`，两个分支形状相同。
`available` 表示**引擎能力**，与信任无关：

- 引擎提供该域但**未信任**：`available:true`、`trusted:false`、`units:[]`，不会启动
  Analyzer；
- 引擎不提供该域（或没绑定引擎）：`available:false`、`units:[]`；
- `since` 命中：`unchanged:true` + 空 `units`。

cases 的 unit 做过文件级去重（`keyPrefix`，重复的 `title`/`tags`/`locator.uri` 省略）。
case 在完整 key 之外还带 `runTarget`（仅当它不等于完整 key 时下发；缺省即用 key 本身作为
`run.start` 的目标）。

data 的 unit 不携带 rows；`units[].payload.groups[]` 只保留页面读取的字段：

- `name`、`rowCount`、`labels`、`issues`、`desc`、`form`、`columns`、`bindings`。
  默认值省略：`rowCount:0`、`labels:{}`、`issues:[]`、`desc:""`、`form:"mapping"`、
  空 `columns` 不出现；`labels` 目前只有环境标签 `env`，**不是** v1 的逐行标签。
- `columns` 压缩为 `{name}`；`type` 仅在非 `string` 时出现，`secret` 仅在 `true` 时出现。
- `id` 与 `source` 是写侧元数据，页面不消费，瘦投影不再下发；`workspace.unit` 仍返回完整
  group。`bindings` 始终存在（空数组表示“已知没有引用”），其中空的可选字段
  （`className`、`markerLine:0`、`params:[]`、`fixtures:[]`）省略。
- 宿主按 kind 的 revision 缓存完整投影；`workspace.get` 的返回值是共享的不可变载荷，
  Tauri 直接按引用序列化，同一 revision 的重复读不再深拷贝全部 group/case。revision
  一旦变化就重建缓存。

`kind = "data"` 的载荷还带 `dataRoot`（项目相对的 testData 根，例如 `test_data/test_cases`）：
unit uri 是项目相对路径，前端用 `dataRoot` 换算出页面按「相对数据根」展示/查找的
`file`。规范化后的 data group 始终带 `bindings`：它列出引用该 group 的测试函数；
空数组表示确实没有引用（页面适配器仍兼容缺省：字段缺失时 `bindingsKnown` 为 `false`，
不会把未知误显示成孤儿）。

#### `workspace.git`

原样返回宿主 `services.git.status(projectRoot)`，不做展示投影：

```text
{available, root, branch, head, headShort, upstream, ahead, behind, dirty,
 files: [{path, index, worktree, status}], truncated, counts, generatedAt}
```

不是 Git 仓库时只有 `{available:false, root:null, reason, generatedAt}`
（`reason` 是给人看的原因）。`files` 是数组；超过宿主上限（5000）时
`truncated:true`，且**已跟踪改动优先于未跟踪/忽略文件**（截断不会先丢真实修改）。

#### `workspace.runs`（params: `since?`, `limit?`）

运行账本文档；`limit` 默认 50，范围 1..200：

```json
{
  "version": "runs-<n>-<首条 id>",
  "generatedAt": "...",
  "index": {
    "generatedAt": "...",
    "source": {"kind": "ledger", "dir": "...", "resultFiles": 0, "containerFiles": 0,
               "results": 3, "runs": 3, "gapSeconds": 600, "maxRuns": 50},
    "repo": {"branch": null, "commit": null, "generatedAt": null},
    "runs": [{"id": "run-...", "index": 1, "status": "passed", "...": "..."}],
    "notes": []
  },
  "warnings": [],
  "full": true
}
```

`since == version` 时返回 `{version, generatedAt, unchanged:true, index:{generatedAt,
source:{kind:"ledger", dir:"", runs:n}, runs:[], notes:[]}, warnings:[], full:false}`。
`run.history` 返回同一个文档：`results.index.build_index` 是唯一生产者。

#### `workspace.data.rows`（params: `ids`, `offset?`, `limit?`）

按 `file#group` 懒加载参数行；这是行的唯一入口。`ids` 最多 100 个；`offset` 默认 0；`limit` 是**单组**最多行数（≤1000，默认 200）。
返回 `{version, groups: {id: [row...]}}`，`version` 与 data 投影一致。只用于复制 YAML、
YAML 源兜底等确实需要参数值的场景。

#### `workspace.delta`（positional/params: `since`）

`since` 是 `{cases?, data?}`（只保留非空字符串值）。返回：

```json
{
  "workspaceId": "v2:...",
  "workspaceVersion": "cases:v3-data:v7",
  "ts": "...",
  "reason": "sync",
  "versions": {"cases": "v3", "data": "v7"},
  "changed": {"cases": true}
}
```

`changed` 只含版本与 `since` 不同的域；`since` 缺省视为全变；键永远存在（可能为
`{}`）。没有 `kinds` 载荷。

### 4.4 文件服务

所有 `fs.*` 都走项目的 `PathPolicy`：`rootId` 显式给出时按该根解析；省略时按
**项目相对路径**在已声明根中唯一解析（最长前缀优先，歧义报 `E_INVALID_PATH`），
项目根都不命中时才回落到只读的 `engine` 根（引擎包）。越界（`..`、绝对路径、盘符、
symlink 逃逸）一律 `E_OUTSIDE_ROOT`。

#### `fs.stat`（params: `rootId?`, `path`）

返回 `{path, exists, kind, size, mtimeMs, version, rootId, rootKind, absolutePath, projectPath, writable}`；
不存在时 `exists:false`，不报错。

#### `fs.readText`（params: `rootId?`, `path`）

返回 `{path, version, size, mtimeMs, eol, text, rootId, rootKind, absolutePath, projectPath, writable}`；
UTF-8、去 BOM、`errors="replace"`；**`text` 恒为 LF**（CRLF / 孤立 CR 统一成 `\n`，BOM 不进
`text`），`eol` 只是原文件的主导换行（信息性）；`version = sha1(text)[:16]`，`stat.version`
与它同一口径。超过 2MB → `E_TOO_LARGE`，二进制 → `E_BINARY`。

#### `fs.list`（params: `rootId?`, `path?`, `recursive?`, `globs?`, `limit?`）

返回 `{path, entries:[{path,kind,size,mtimeMs}], truncated, rootId, rootKind, absolutePath, projectPath, writable}`，
最多 5000 条。

### 4.5 引擎

> 桌面端已没有「引擎」页：只支持 pytest，内置引擎由 `project.open` 自动绑定并自动信任。
> 本节方法保留给内置引擎自检、诊断与测试，**不再是用户操作入口**；前端不再调用
> `engine.register` / `unregister` / `enable` / `trust` / `reload`。

#### `engine.list`（params: `enabledOnly?`）

返回 `{schemaVersion, registry, builtinRoot, engines, current}`。`registry` 是注册表文件路径，
`builtinRoot` 是随包引擎根（没有时为 `null`），引擎页据此显示「配置存在哪里」，不由前端猜路径。
正常引擎条目含 `name / version / kind / manifestPath`、`profile`、`trust`、`available`、
`active`，`state` 为 `ok | attention | disabled`；停用条目的 `profile` 固定为 `readonly`
（停用即只读，避免能力行和「项目只读打开」的提示矛盾）。单个引擎清单坏掉只影响自己（该条目
降级为 `{id, root, enabled, state:"broken", error}`），不影响整个列表。这里不做前置体检
（体检在 `engine.doctor`）。

#### `engine.register`（params: `root`, `replace?`）

读取并校验 `autotest.engine.yaml`，登记为 `installed`。返回
`{schemaVersion, engine, manifestInfo, trust}`。同 id 已注册且 `replace=false` 时返回
`CONFLICT`，`data.code` 为 `E_ENGINE_EXISTS` 并带 `engineId`；引擎页据此给出「覆盖注册」，
`replace=true` 时把该 id 指向新目录（旧信任记录随清单哈希变化失效）。清单本身不可解析时
返回 `ENGINE_SCHEMA`（`E_ENGINE_SCHEMA` / `E_ENGINE_PATH`）。

#### `engine.unregister`（params: `engineId`）

移除注册与信任记录，返回 `{schemaVersion, ok, engineId}`；引擎未注册时返回
`ENGINE_NOT_FOUND`（`E_ENGINE_NOT_FOUND`），不再用 `ok:false` 冒充成功。

#### `engine.enable`（params: `engineId`, `enabled?`）

启用/停用已注册引擎（缺省 `enabled=true`）。停用当前项目正在用的引擎会立即降级为
无引擎（只读），下次打开同样只读。返回 `{schemaVersion, engine, activeProjectUsesThisEngine}`。

#### `engine.reload`

重新读取当前引擎清单与信任记录，重置 Analyzer/watcher 后返回同 `engine.list`。停用的引擎
不会被重新绑定（`workspace.manifest` 保持为空），启停只能走 `engine.enable`。

#### `engine.trust`（params: `engineId`）

记录当前 `manifestHash` / `adapterEntryHash` / `integrityHash`，返回 `{schemaVersion, engineId, trust, status}`。

#### `engine.info` / `engine.doctor` / `engine.logs`

- `engine.info`（`engineId?`）：当前绑定或指定引擎的清单、信任、可用能力（`available`）；
- `engine.doctor`（`engineId?`）：宿主侧体检（信任 + `runtime.tools` 探针），更深层检查由适配器
  `engine.doctor` 提供；返回 `{schemaVersion, engineId, python, ok, checks}`，探针里的 `{python}`
  就是项目当前解析到的解释器（内置引擎还把 `import pytest` 作为一个工具声明，选错解释器会在
  运行前被点名）；
- `engine.logs`（`engineId?`, `limit?`）：v2 Analyzer 按需启动且不保留历史日志，返回
  `{schemaVersion, engineId, lines: [], note}`（有 Analyzer 时附 `analyzer` 状态
  `{state, loaded, engine, protocol, diagnostics, lastError}`，引擎页用它显示分析进程）。

### 4.5 Git

#### `git.status`（params: `path?`）

返回 branch/HEAD/工作区文件等；`path` 只能指向当前项目内目录。`available:false` 时带
`reason`，不抛错。

### 4.6 运行

#### `run.start` / `run.status` / `run.cancel` / `run.list` / `run.history` / `run.latest` / `run.log`

`run.start` 需要引擎已信任且前置体检通过（否则 `E_UNTRUSTED`/`E_TOOLCHAIN`），
且同一时刻只允许一个运行（`E_RUN_BUSY`）。`E_TOOLCHAIN` 的 `data` 除 `detail[]`（每个工具的
`{name, ok, message, detail}`）外还带 `python`（本次使用的解释器绝对路径）、`hint`（「在
『项目配置』里选择该项目的 Python 解释器」）与 `fix`（固定 `project.python.repair`，错误卡
据此提供「修复运行环境」）；前端据此直接给出可操作入口。`targets` 是
**项目相对路径**（或 `Case.runTarget`）；`filters` 是对象，过滤器名必须由清单
`execution.filters` 声明（未声明的名字会让该次运行失败，失败信息写明不支持的过滤器）。命令
快照来自清单生成的 argv（`execution.mode=adapter` 时是适配器回报的真实 argv）；结果目录是
`<project>/<results.dir>`（运行结束由宿主解析，附件按需读取）。
运行日志不再逐行转发为事件。需要日志时调 `run.log`：活动运行返回宿主内存尾，结束后读账本
`artifacts/run.log`，响应为 `{runId, text, path, lines}`（不再带无人消费的 `chars`）。

- `run.status`（`runId`, `includeTail?`）默认只返回运行状态；**不读取日志文件**，也不带
  `logTail` / `logLines`。显式 `includeTail:true` 时才附带最近 80 行 `logTail`（运行中与
  账本记录还带 `logLines`）；
- `run.list`（`limit` 1..200，默认 20）返回 `{runs, activeRunId}`；
- `run.history`（`limit` 1..200，默认 50）与 `workspace.runs` 返回**同一份**账本索引文档；
- `run.latest` 返回 `{run}`（当前引擎最近一次运行，可能为 `null`）；
- `run.log`（`runId`）读取日志正文：`{runId, text, path, lines}`。

#### `run.attachment`（params: `runId`, `path`；没有 positional）

按需读取运行附件。`path` 是附件名（也可以是 artifacts 目录内的相对路径）：先读该运行在
账本里的 artifacts 拷贝；账本记录 `artifacts.mode = reference` 时按账本记录的目录回落读取
（仍做包含检查）。最大 16MB。
返回 `{mime, base64}`，失败映射到 `-32011 FS_FAILED`（`E_OUTSIDE_ROOT` / `E_NOT_FOUND` /
`E_TOO_LARGE` / `E_IO`）。

---

#### `run.import`（params: `dir`, `format?`, `label?`）

只读导入结果目录（**当前只支持 JUnit**）。`dir` 可以是**项目相对路径或绝对路径**，
相对路径按项目根解析，且必须仍在项目根内（否则 `E_OUTSIDE_ROOT`）。`format` 的 RPC
choices 只有 `junit`（其它值 `-32602`）；缺省用清单 `execution.results.format`，
给出时还必须与清单一致，否则 `E_UNSUPPORTED`。空目录 = 0 条的成功导入（不报 `E_PARSE`）。
**不启动任何进程**，只写账本（`source=import`），导入的运行不可再次运行。返回
**账本记录本身**（`id`、`source`、`counts`、`cases`、`artifacts`…，外加派生的 `status`），
没有 `schemaVersion` / `runId`。

### 4.7 编辑

向项目写内容的入口是 `fs.writeText`、`cases.create` 与 `edit.undo`（恢复写）；它们都必须命中
`authoring` 声明的项目根（引擎包、`.git/**`、`.venv/**`、`node_modules/**`、`output/**`、
`__pycache__/**`、`.autotest/**` 一律拒绝），并且要求引擎已信任（统一门禁见 §1.5）。
Windows 名字归一化也被拒绝：路径组件含 `:`（ADS）、以点/空格结尾、或使用设备名
（`CON`/`AUX`/`COM1`…）都是 `E_INVALID_PATH`。

#### `fs.writeText`（params: `path`, `text`, `expectedVersion?`, `rootId?`, `clearReadOnly?`）

`text` 是 `fs.readText` 口径的 **LF 文本**（含 `\r` 会先归一）。CAS + 原子写（临时文件 +
`fsync` + `os.replace`）：`expectedVersion`（`fs.readText` 的 `version`）不一致 →
`E_CONFLICT`，`data.detail` 是当前版本；与 `readText` 共用 2MB 上限。

**换行与 BOM 由宿主按被覆盖的文件恢复**：逐行沿用原换行（行数变化时公共前缀 / 后缀沿用，
新增或改写的行用主导换行；最后一行保留「有无末尾换行」），原文件带 UTF-8 BOM 时写回 BOM；
新文件统一 LF、无 BOM。客户端不再传 `eol` / `bom`。返回的 `version` 按**归一后的 LF 文本**
计算（`sha1(lf)[:16]`），因此下一次 `readText` 的版本与它一致；`size` 是实际落盘字节数。

Windows 的 `os.replace` 对「目标只读」「目录建不了临时文件」「目标被别的程序打开且没有
删除共享」都返回 `ERROR_ACCESS_DENIED`，所以保存在被拒绝时会先补两次重试（50ms、150ms，
只对这类错误重试），仍失败再按可证实的原因给 `E_IO` 文案：`文件是只读的…`、
`目录没有写权限`、`文件正被其他程序占用（记事本、Excel、同步盘或杀毒扫描）…`——
不再一律说「没有写权限」把人引去改根本没问题的地方。
被拒绝时 `data.evidence` 给出结构化证据：`{readOnly, parentWritable, occupied}` —— 前端据此
决定出哪个按钮（只读出「去掉只读并重试」、目录不可写出说明、被占用提示关闭占用程序），
不解析中文文案。`clearReadOnly: true` 表示用户已经确认：只读目标先清属性再写一次，
其余失败一律不自动改属性。
写入前把旧内容快照到 `<project>/.autotest/edits/`，供 `edit.undo` 使用。
返回 `{path, version, size, eol, writtenAt, rootId, rootKind, absolutePath, projectPath, writable}`。

#### `cases.validate`（params: `path`, `text?`, `level?`, `rootId?`）

宿主按 `PathPolicy` 解析路径，**校验规则由引擎提供**（适配器 `engine.validate`）。
`level` 缺省取清单 `validate.level`（默认 `syntax`，只解析不执行；`collect` 会执行
用户代码，必须在 doctor 明示；`none` 直接跳过）。返回
`{ok, level, path, diagnostics:[{file,line,column,severity,code,message}]}`。

#### `cases.create`（params: `templateId`, `fields?`, `target?`, `rootId?`）

模板来自清单 `authoring.create[]`：`target`（相对 testCase 根，如
`{module}/test_{name}.py`）与 `template` 文件都按字段渲染，缺字段 → `E_VALIDATION`；
目标已存在 → `E_CONFLICT`；多个 testCase 根必须指定 `rootId`。
返回 `{schemaVersion, rootId, path, version, templateId}`。

#### `edit.undo`（params: `path`, `rootId?`）

用 `.autotest/edits` 里该文件最新快照覆盖当前内容（原子写），并消费该快照；
无历史 → `E_NOT_FOUND`（`stage=undo`）。索引与快照名都按固定模式校验并做包含检查：
工程内被篡改的 `index.json` 无法把恢复指向项目外文件。返回 `{path, restoredAt, size, version}`。

#### `draft.save` / `draft.get` / `draft.list` / `draft.clear`

草稿存 `<appData>/drafts/<projectId>/<hash>.json`（应用数据，**不进项目**），
每项目最多 50 份、文本上限 2MB。`save` 收 `{path, text, version?}`；`get` 收 `{path}`
返回全文；`list` 不返回全文；`clear` 在保存或放弃后调用。

#### `git.diff`（params: `path?`, `rootId?`）

把项目相对路径换算成**仓库根相对**路径后执行 `git diff --no-color --no-textconv`（单文件或整仓）。
返回 `{available, root, path, patch, tracked, truncated}`；非 Git 仓库降级为
`available:false`；512KB 截断并置 `truncated`。git 子进程使用环境白名单，并关闭
`core.fsmonitor`/`core.hooksPath`/`textconv`：打开仓库不会执行仓库自带的程序。

### 4.8 监听

#### `watch.start` / `watch.status` / `watch.stop`

`watch.start` 启动轮询 watcher 并返回状态；`watch.status` 返回
`{watching, intervalMs, debounceMs, seq, pending, truncated, lastEventAt, roots[]}`；
`watch.stop` 停止监听并返回同形状状态。监听根是项目声明的各个根（`roots[]`）加上清单
`analysis.globalInputs` 里的文件/文件名；`.git`、`.venv`、`output`、`.autotest` 等默认
排除，**永不监听引擎包代码根**（doc O9）。

## 5. 事件

| type | 载荷 | 触发 |
| --- | --- | --- |
| `workspace.changed` | `workspaceId, workspaceVersion, ts, reason, versions, changed` | 分析/watcher 重建导致版本变化 |
| `workspace.build` | `domain, kinds, state, attempt, reason, queuedAt, startedAt, finishedAt, elapsedMs, error` | watcher 重建进度（running/ok/error） |
| `run.finished` | 正常/取消：`runId, state, status, exitCode, durationMs, counts, unmatched`；失败分支：`runId, state:"failed", message` | 进程结束/取消/失败 |

> `workspace.build` 的 `state:"error"` 会被前端消费：页面显示错误横幅（`error` 里带
> `code/stage/message`）。
>
> 运行日志由宿主收集到内存，不再逐行下发为事件：前端没有消费方，逐行事件只会放大 IPC。
> 常规 `run.status` 轮询不带日志；需要诊断时用 `run.log` 或 `run.status(includeTail:true)`。
> `fs.changed`、`run.started`、`workspace.closed` 从不发送，客户端不应监听。

`workspace.changed` 与 `workspace.delta` 完全同形（`reason: "watch"`）：`versions` 是各域
当前版本，`changed` 只含本次重建过的域（值恒为 `true`）。前端按 `changed` 重取
`workspace.get`；`git` / `runs` 由前端自行重取。载荷里没有 `kinds` 投影。

---

## 6. 生命周期与并发

```text
stdin ──▶ 读循环 ──▶ 解析/校验 ──▶ ThreadPool(4) ──▶ registry.invoke
             │                              │
             │                              ├─▶ stdout 响应（写锁）
             │                              └─▶ 事件（写锁）
             └─ shutdown：同步处理，先写响应再停
```

- Analyzer 在 RPC worker 之外运行；首次 `workspace.get` 阻塞到分析完成，之后从内存索引读取；
- `workspace.refresh` 同步清空指定分析域并按需重新分析；全量重建由全局输入（`analysis.globalInputs`）、
  `code` 根变化、`testCase` 根里的非测试文件或 watcher 截断触发，没有文件条数阈值；
- 项目切换只停止旧 watcher、关闭旧适配器（并丢弃旧 generation 的结果）；已经启动的
  **command 模式运行会继续到结束**，不会被项目切换取消；
- 退出时等待在飞请求、取消运行（含引擎侧的 pytest 进程树）、停止监听并清理适配器。

---

## 7. 版本与兼容

- `protocolVersion` 当前为 `1`（`autotest_core.PROTOCOL_VERSION`），`ping` 返回；适配器
  握手协议是另一个版本号（当前 `2.1`），两者不要混用；
- 本版删除 `snapshot.reload`、`snapshot.cache`、`catalog.read`、`catalog.validate`、`semantic.*`、`workspace.cases`、`workspace.data`、`workspace.rows`，新增 `workspace.*`、`fs.*`、`watch.*`、`run.attachment`；
- 新增方法、给结果加字段是兼容变更；删除方法/改字段语义必须升 `PROTOCOL_VERSION`；
- frontend 应把 `data.code` 当作稳定契约，`message` 只用于展示。

---

## 8. 验收清单

1. `ping` / `doctor` 在无项目时可用；
2. `project.open` 按「项目文件 → 注册表」解析引擎，缺失时 `healthy:false` 而不是崩溃；
3. `workspace.open` 返回 `schemaVersion=2`、`workspaceId="v2:<root>"`、`workspaceVersion`，没有 `providers/builds/phase`；`workspace.get` 返回瘦投影；`workspace.git` 是宿主 Git 快照；
4. 改一个测试文件 → 收到 `workspace.changed`，`changed` 含 `cases`；版本与 `workspace.delta` 一致；
5. 改 YAML / 删 group → data 投影与 `unknown-group` 同步；
6. `workspace.runs` 读取账本索引；`run.finished` 后下次读取自动包含新运行（`since` 未命中）；
7. `fs.readText` 按需读取源码，越界/二进制/超大分别得到结构化错误；
8. 坏 JSON、坏 batch、坏 id、未知方法、坏参数分别得到 `-32700/-32600/-32601/-32602`；
9. 刷新/运行过程中 stdout 仍然只有合法 NDJSON。
