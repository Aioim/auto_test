# 测试引擎插件化解决方案 v1.1（目标态 · 无历史兼容）

> **已被取代**：本文的清单、适配器协议与运行模型已由
> [engine-extensibility-v2.md](engine-extensibility-v2.md)（v2.1）取代；
> 本文保留为历史设计，实施以 v2.1 为准。

> **定位**：唯一方案，不是选项对比。旧协议、旧目录约定、旧配置结构一律替换，
> 不保留迁移层、不保留双写、不保留旧方法别名。
>
> **前提**：①异构引擎（Python/Node/Java/Go）；②应用内可编辑；③多引擎并存延后；
> ④用户引擎在工具目录之外，由用户自行引进。
>
> **三条不变式**
>
> 1. **引擎是包**：独立进程、独立路径、独立运行时，只通过清单与协议与宿主交互。
> 2. **项目是资产**：用例、数据、配置、备份都在项目；项目不包含引擎框架代码。
> 3. **宿主是唯一 I/O 与安全边界**：文件读写、Git、监听、路径校验、进程管理只在宿主。

---

## 0. v1.1 优化摘要

| # | 优化 | 上一稿的问题 | 本稿做法 | 收益 | 代价 |
|---|---|---|---|---|---|
| O1 | **运行账本** | 运行中心直读引擎结果目录；Allure 每次运行前清空，历史随之丢失；换引擎历史归零 | 宿主把规范化 Run 持久化到 app 数据目录，带保留策略 | 历史稳定、引擎无关、为多引擎铺路 | 存储与附件拷贝策略 |
| O2 | **authoring 按根类型** | `root: project\|engine` 与项目多根（多组 testCase）冲突；且允许写引擎包 | 改为 `rootKind: code\|testCase\|testData` + glob，引擎包永不进入可写集合 | 消除歧义、防止改坏共享引擎 | 引擎不能自带可写用例（本就不该） |
| O3 | **校验分级** | 保存前 `validate` 未定义成本；pytest 收集会 import 执行用户代码 | `validate.level = syntax \| collect \| none`，默认 syntax，带超时 | 保存不卡、不执行副作用 | 默认校验深度降低 |
| O4 | **前置体检 + 日志** | `engine.doctor` 要先进程；运行时缺失时连自检都跑不起来 | 宿主先做 manifest/tool 探针，再 spawn；新增 `engine.logs` | 缺 node/java 也能给可操作错误 | 少量重复检查 |
| O5 | **实例定义** | “每实例一个进程”未定义实例，多项目行为含糊 | 实例 = project × engine；同实例内 1 collect + 1 run | 多项目可并行、生命周期清晰 | 无 |
| O6 | **结果单一事实来源** | `run.case` 事件与 `engine.results` 可能各存一份 | 事件只驱动 UI；`engine.results`/结果文件是唯一入库来源 | 避免双份状态与口径漂移 | 无 |
| O7 | **编辑安全收紧** | 未限制写引擎包；密钥明文进编辑器；崩溃丢草稿 | 禁写引擎包；密钥字段警告；草稿自动落盘 | 防跨项目破坏、防丢改动 | 草稿清理与冲突提示 |
| O8 | **完整性校验** | 信任只盖 manifest + 入口，框架被换无感知 | 外部引擎按 `codeRoot` 全树哈希；可选 `integrity.files: SHA256SUMS` 覆盖 codeRoot | 共享/安装引擎可验证漂移 | 自包含引擎（目录在项目内）跳过全树比较 |
| O9 | **监听收敛** | 外部引擎根可能很大，轮询成本高 | 只监听 authoring 根 + 结果根 + `.git`；永不监听 codeRoot | CPU/IO 可控 | 引擎代码变更不实时（本就不该改） |
| O10 | **SDK + conformance** | 协议只写在文档里，第三方实现靠猜 | 交付 Python SDK、假宿主、conformance 用例集 | 适配器可自测、生态起步成本低 | 4~6 人日 |

---

## 1. 目标架构

```text
┌──────────────────────────── desktop（Tauri + React） ────────────────────────────┐
│  用例页 / 数据页 / 运行中心 / 项目配置 / 引擎管理                                  │
│      ▲ profile = f(capabilities) 决定可编辑、可运行、可看附件                      │
├──────┴───────────────────────────────────────────────────────────────────────────┤
│  sidecar（宿主）                                                                  │
│  ┌──────────┐ ┌───────────┐ ┌───────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ │
│  │ Registry │ │ PathPolicy│ │ EditSvc   │ │ RunSvc   │ │ RunLedger│ │ GitSvc   │ │
│  └────┬─────┘ └─────┬─────┘ └─────┬─────┘ └────┬─────┘ └────┬─────┘ └────┬─────┘ │
│       └─────────────┴─────────────┴────────────┴────────────┴────────────┘        │
│  ┌──────────────┐                                                                 │
│  │ Workspace    │  监听 / 增量重建 / 投影 / 版本                                  │
│  └──────────────┘                                                                 │
└───────────────────────────────────┬───────────────────────────────────────────────┘
                                    │ JSON-RPC over stdio（实例 = project × engine）
              ┌─────────────────────┼─────────────────────┐
              ▼                     ▼                     ▼
     builtin-pytest（app 资源）  acme-engine（用户目录）  ci-junit（只读导入）
     adapter + framework         adapter + runtime       无适配器，仅结果文件
              │                     │                     │
              └────────── 项目：tests/、test_data/、autotest.project.yaml ──────────┘
```

| 组件 | 职责 | 不做什么 |
|---|---|---|
| Registry | 安装记录、信任、版本 pin | 不猜路径、不做语言推断选引擎 |
| PathPolicy | 多根读/写边界、越界拒绝 | 不做业务判断 |
| EditSvc | 原子写、CAS、编码/EOL、备份、草稿、自写抑制 | 不写引擎包、不写 `.git`/依赖目录 |
| RunSvc | 进程、超时、取消、日志、快照 | 不解释测试语义 |
| RunLedger | 持久化规范化 Run 与附件、保留策略 | 不清理引擎自己的产物 |
| Workspace | 监听、增量重建、投影、版本 | 不做 I/O 安全 |
| Adapter | 收集、校验、执行、结果、模板 | 不写文件、不读任意路径 |

---

## 2. 目录与文件

### 2.1 仓库（保留 `engine/`，作为内置引擎包 + 自带示例项目）

```text
auto_test/
├── engine/                          # builtin-pytest 引擎包（也是自包含示例项目）
│   ├── autotest.engine.yaml         # 【新增】内置引擎清单
│   ├── autotest.project.yaml        # 【新增】自包含示例项目
│   ├── scripts/
│   │   ├── adapter.py               # 【新增】协议入口（stdin/stdout NDJSON）
│   │   ├── semantic_worker.py       # 【保留】compute 入口，供 adapter 内部调用
│   │   └── semantic/*.py            # 【保留】收集/数据/结果实现（适配器内部）
│   ├── src/  pages/                 # 【保留】框架代码（只读）
│   ├── templates/                   # 【新增】脚手架 + 用例模板
│   ├── tests/  test_data/           # 框架自身单测 + 示例用例
│   └── output/                      # 运行产物（gitignore）
├── desktop/
├── browser-extension/
└── docs/
```

### 2.2 应用数据（不随仓库）

```text
<appData>/autotest/
├── engines.yaml          # 安装注册表
├── trust.json            # 信任记录（manifest/adapter/integrity hash）
├── runs/                 # 运行账本：<engineId>/<runId>.json（+ artifacts/）
├── edits/                # 编辑备份（按会话/文件）
├── drafts/               # 未保存草稿（崩溃恢复）
└── logs/                 # 引擎 stderr 环形日志
```

### 2.3 项目

```text
<project>/
├── autotest.project.yaml # 引擎引用 + 根清单
├── tests/                # 用例（authoring: testCase）
├── test_data/            # 数据（authoring: testData）
└── .autotest/            # 缓存（gitignore）
```

---

## 3. 清除清单（不兼容）

| 旧物 | 处理 | 替代 |
|---|---|---|
| `services/engine.py::detect_layout / _is_engine_candidate / _resolve_python` | 删除 | `Registry` + `manifest.runtime` |
| 环境变量 `AUTOTEST_ENGINE_ROOT` / `AUTOTEST_PYTHON` | 删除 | 注册表 / 清单 `runtime` |
| `project.open` 的 `engineRoot` 参数 | 删除 | `engineId` |
| `scripts/semantic_worker.py --serve` 的 `{op:compute,request,out}` 协议 | 删除 | 适配器协议 |
| `run.start` 的 `markers / keyword / env / extraArgs` | 删除 | `filters{}` + `args[]` |
| `run.attachment` 硬编码 `output/allure-results` | 删除 | 清单 `results.dir` + 账本附件 |
| `workspace.runs` 直读 `output/allure-results` | 删除 | 宿主账本 + 适配器结果 |
| RPC 前缀 `semantic.*` | 改名 | `workspace.*` |
| `ping.semanticWorker` / `layout` 字段 | 删除 | `engine.info` |
| 项目配置 `autotest.project-config.v2`（localStorage）+ v1 迁移 | 删除 | `autotest.project.yaml` |
| `fs.*` 的 `root: "engine" \| "project"` | 删除 | `rootId`（多根） |
| watcher 固定根 `tests/ test_data/ .git output/allure-results/` | 删除 | 清单 `watch` + 收敛规则 |
| `case_id = nodeid` | 删除 | `caseKey`（稳定）+ `locator`（位置） |
| 协议文档 v2 / `PROTOCOL_VERSION=2` | 重写 | 协议 v1（本方案唯一版本，从 1 起） |

> 协议与清单都从 `1` 开始编号，**不是**延续之前的 v1/v2。旧客户端、旧清单、
> 旧项目配置一律拒绝加载，错误信息直接给「请用新格式重新登记」。

---

## 4. 契约

### 4.1 引擎清单 `autotest.engine.yaml`

```yaml
schemaVersion: 1
id: "builtin-pytest"                  # ^[a-z0-9][a-z0-9._-]{1,63}$
name: "内置 pytest 引擎"
version: "1.0.0"
kind: "builtin"                       # builtin | installed | project(自包含)
protocol: 1

codeRoot: "."                         # 框架代码根（只读），相对清单
adapter:
  command: ["python", "-m", "scripts.adapter"]
  cwd: "."
  python: ".venv/Scripts/python.exe"  # 可选；缺省由 runtime 解析

runtime:
  kind: python                        # python | node | java | go | shell
  env: { AUTOTEST_ENGINE: "1" }
  tools:
    - { name: python, probe: ["python", "--version"], minVersion: "3.11" }
    - { name: playwright, probe: ["python", "-c", "import playwright"] }

authoring:                            # 可写边界：只按“项目根类型”定位
  roots:
    - { rootKind: "testCase", include: ["**/*.py"], exclude: ["**/__pycache__/**"] }
    - { rootKind: "testData", include: ["**/*.yaml", "**/*.json"] }
  create:
    - id: "pytest-case"
      name: "pytest 用例"
      template: "templates/case.py.tmpl"
      target: "tests/{module}/test_{name}.py"
      fields:
        - { name: module, type: string, required: true }
        - { name: title, type: string, required: true }
        - { name: tags, type: string[], default: [] }

validate:                             # 校验深度与预算（O3）
  level: "syntax"                     # syntax | collect | none
  timeoutSec: 10

integrity:                            # 可选完整性（O8）
  files: "SHA256SUMS"                 # 覆盖 codeRoot；缺省不校验

capabilities: [catalog, run, results, artifacts, data, watch, validate, edit, create]
results:
  format: "allure"                    # allure | junit | ctrf | native
  dir: "output/allure-results"        # **项目相对**；结果写进项目，引擎包保持只读
  artifacts: "copy"                   # copy | reference
  retention: { maxRuns: 50, maxBytes: 2GB }
watch:
  include: ["**/*"]                   # 相对 authoring 根；结果根由 results.dir 推出
```

校验规则：

- `schemaVersion` 必须为 1；旧结构直接拒绝；
- `id` 合法且注册表内唯一；
- `command` 必须是 **argv 数组**（字符串一律拒绝）；
- `authoring.roots[].rootKind ∈ {code, testCase, testData}`；
  `include/exclude` 必须是相对 glob，不接受绝对路径与 `..`；
- **引擎包（codeRoot）永远不在可写集合内**；`authoring` 只解析到项目根；
- `codeRoot`、`adapter.cwd` 必须落在清单目录内（realpath 复核）；`results.dir` 是
  项目相对路径（拒绝绝对路径与 `..`），宿主在运行/读取时再校验其落在项目根内；
- 清单未知字段一律报错（`capabilites` 之类的拼写错误不会被静默忽略）；
- `integrity` 必须是 `{files: ...}` 映射；类型写错不会被当成“未声明”；
- 至少一个能力来源：`adapter` 或 `results`；
- `validate.level=collect` 必须在 `doctor` 中声明“会执行代码”的风险（见 §6）。

### 4.2 注册表 `engines.yaml`

```yaml
schemaVersion: 1
engines:
  - id: "builtin-pytest"
    name: "内置 pytest 引擎"
    kind: "builtin"
    root: "<appResources>/engines/builtin-pytest"
    manifest: "autotest.engine.yaml"
    enabled: true
  - id: "acme-pytest"
    name: "ACME pytest"
    kind: "installed"
    root: "D:/tools/acme-engine"
    manifest: "autotest.engine.yaml"
    enabled: true
```

信任记录 `trust.json`（schemaVersion 2）：

```json
{"acme-pytest": {
  "root": "E:/tools/acme-pytest",     // 信任绑定的绝对目录
  "kind": "installed",
  "manifestHash": "9c1f…",
  "adapterEntryHash": "77ab…",
  "integrityHash": "e5d2…",          // 可选，integrity.files 的汇总
  "treeHash": "d2e4…",                // codeRoot 全树（外部安装时强制）
  "trustedAt": "2026-12-10T14:20:00Z",
  "trustedBy": "local-user"
}}
```

- 记录按 `id` 取，但**必须匹配 `root`**：字节完全相同的清单/入口换个目录不会被信任；
- 清单、适配器入口或完整性文件 hash 变化 → 引擎进入 `untrusted`：
  不可运行/不可编辑，UI 展示「引擎已变更」并列出 `command`、`authoring`、`root`；
- 引擎目录在项目内（自包含、用户自己改框架）时不比较全树哈希；目录在项目外
  （安装/共享引擎）时比较 `codeRoot` 全树哈希，任何被 import 的文件改动都会失效；
- 未信任时不启动适配器、不执行清单 probe、拒绝全部写/执行方法（`E_UNTRUSTED`）；
- 运行快照记录 `manifestHash`、`integrityHash` 与 `treeHash`，结果可归因。

### 4.3 项目文件 `autotest.project.yaml`

```yaml
schemaVersion: 1
engine:
  id: "builtin-pytest"
  version: "1.0.0"                    # 可选 pin；不一致标记 drift（仍可用）
  manifest: "autotest.engine.yaml"    # 可选：自包含项目直接给清单
roots:
  - { id: "code",  kind: "code",     path: "src" }
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "data",  kind: "testData", path: "test_data" }
```

解析顺序（无猜测）：

```text
1. 项目内 engine.manifest（自包含 / 团队可复现）
2. 注册表 engine.id（版本不一致 → drift 警告，仍可用）
3. 都没有 → 项目只读打开，引导「安装/注册引擎」
```

### 4.4 适配器协议（NDJSON · JSON-RPC 2.0 · 每实例一个进程）

**实例** = `projectId × engineId`。同一实例内 `collect` 串行、`run` 最多 1 个；
不同项目互不影响，可并行。

宿主 → 适配器：

| 方法 | 参数 | 返回 | 超时 | 必需 |
|---|---|---|---|---|
| `engine.hello` | `{protocolVersion}` | `{protocolVersion, engine:{id,version}, capabilities[], limits{maxCollectMs,maxRunSec}}` | 20s | 是 |
| `engine.collect` | `{mode:"all"\|"files", files[], expectedHashes, options}` | `{cases[], dataGroups?, warnings[], stale[]}` | `limits.maxCollectMs` | `catalog` |
| `engine.validate` | `{level:"syntax"\|"collect"\|"none", files:[{uri, text?, version?}], mode:"save"\|"run"}` | `{ok, diagnostics[]}` | 10s | `validate` |
| `engine.templates` | `{}` | `{templates[]}` | 10s | `create` |
| `engine.run` | `{runId, targets[], filters{}, env?, args[], timeoutSec, label}` | `{runId, startedAt}` | 30s（启动确认） | `run` |
| `engine.cancel` | `{runId}` | `{ok, forced?}` | 10s | `run` |
| `engine.results` | `{since?}` | `{runs[]}` | 60s | `results`（宿主不解析结果文件时） |
| `engine.doctor` | `{}` | `{checks:[{name, ok, message, detail}]}` | 30s | 否 |
| `engine.shutdown` | `{}` | `{ok}` | 5s | 是 |

适配器 → 宿主（通知）：

| 通知 | 载荷 | 用途 |
|---|---|---|
| `run.log` | `{runId, stream, line}` | 实时日志（仅 UI） |
| `run.case` | `{runId, caseKey, status, durationMs}` | 进度（仅 UI，不入库） |
| `run.finished` | `{runId, state, exitCode, durationMs, counts}` | 结束信号 |
| `engine.warning` | `{code, level, message}` | 非致命提示 |

**结果来源（O6）**：`run.case` 事件只驱动 UI；入库以 `engine.results` 返回的
规范化 Run（或宿主按 `results.format` 解析结果文件）为唯一来源，两者不各存一份。

**前置体检（O4）**：spawn 之前，宿主先做 manifest 校验与 `runtime.tools` 探针；
任一必需工具缺失 → `E_TOOLCHAIN`，**不启动适配器**，直接给安装提示。
`engine.doctor` 只做更深一层的环境检查（依赖版本、浏览器、数据库连通性等）。

**生命周期**：

```text
preflight → spawn → hello（20s，失败重试 3 次：10s/30s/90s）
        → 就绪 → 请求/响应（collect 串行，run 每实例 1 个）
        → 崩溃：退避重启；仍失败 → engine.state=unavailable（旧投影可读）
        → 切项目 / 退出：shutdown → 5s 超时 → kill 进程树
```

错误码：`E_ENGINE_PROTOCOL`、`E_ENGINE_UNAVAILABLE`、`E_ENGINE_TIMEOUT`、
`E_ENGINE_CRASH`、`E_ENGINE_SCHEMA`、`E_ENGINE_PATH`、`E_VALIDATION`、
`E_TOOLCHAIN`、`E_UNTRUSTED`、`E_READONLY`、`E_NOT_AUTHORABLE`、`E_CONFLICT`。

### 4.5 数据模型

**Case**

```json
{
  "key": "TestCreateUser::test_create_user_success",
  "title": "创建用户-成功场景",
  "locator": { "file": "tests/api/test_example.py", "line": 48 },
  "ranges": { "body": [47, 69] },
  "suite": ["api", "user"],
  "tags": ["api", "smoke"],
  "params": [{ "name": "role", "value": "admin" }],
  "dataRefs": ["test_data/test_cases/user.yaml#create"],
  "skip": null
}
```

- `key`：引擎内稳定身份（跨文件移动、改行不变，由适配器保证；宿主强制唯一，
  重复即 `E_ENGINE_SCHEMA`）；
- `locator`：可重新解析的位置，编辑/移动后由下一次 `collect` 刷新；
- 宿主用 `key` 关联 lastRun、历史、AI 上下文；用 `locator` 跳转与高亮。

**Run**（账本条目）

```json
{
  "id": "run-20261210-2230-9f2c",
  "source": "live",
  "engine": { "id": "builtin-pytest", "version": "1.0.0",
              "manifestHash": "9c1f", "integrityHash": "e5d2" },
  "label": "回归",
  "env": "beta",
  "command": ["python", "-m", "pytest", "-q", "tests/api"],
  "git": { "commit": "a1b2c3d", "branch": "main", "rootId": "cases" },
  "startedAt": "2026-12-10T22:30:00+08:00",
  "finishedAt": "2026-12-10T22:31:42+08:00",
  "durationMs": 102000,
  "state": "succeeded",
  "exitCode": 0,
  "counts": { "total": 42, "passed": 38, "failed": 2, "skipped": 2, "broken": 0 },
  "files": [{ "path": "tests/api/test_example.py", "hash": "c41e0b93" }],
  "cases": [],
  "artifacts": { "mode": "copy", "totalBytes": 1830021, "missing": 0 }
}
```

**CaseResult**

```json
{
  "key": "TestCreateUser::test_create_user_success",
  "status": "passed",
  "start": "2026-12-10T22:30:01+08:00",
  "stop": "2026-12-10T22:30:02+08:00",
  "durationMs": 1200,
  "steps": [],
  "fixtures": { "before": [], "after": [] },
  "attachments": [{ "name": "screenshot.png", "kind": "image",
                    "path": "a1b2-attachment.png", "size": 18233, "mime": "image/png" }],
  "message": null, "trace": null, "stdout": null
}
```

`attachments[].path` 是**相对 `results.dir` 的路径**；宿主做 realpath 包含校验后读取，
单文件上限 16MB；适配器不得传绝对路径或 `..`。入库时按 `results.artifacts` 决定
拷贝到账本目录还是仅保留引用（见 §4.8）。

**Diagnostic**

```json
{ "file": "tests/api/test_example.py", "line": 48, "column": 5,
  "severity": "error", "code": "E_PY_SYNTAX", "message": "unexpected indent" }
```

**DataGroup**（仅 `data` 能力）

```json
{ "id": "test_data/test_cases/user.yaml#create",
  "file": "test_data/test_cases/user.yaml",
  "name": "create",
  "labels": ["beta"],
  "rowCount": 3,
  "secretPaths": ["rows[].password"],
  "issues": [] }
```

参数行不随投影下发，`workspace.data.rows{ids}` 按需读取（沿用现有上限 100 行）。

### 4.6 宿主 RPC 方法表

| 分类 | 方法 |
|---|---|
| 系统 | `ping`、`doctor`、`shutdown` |
| 项目 | `project.open`、`project.close`、`project.info`、`project.roots` |
| 引擎 | `engine.list`、`engine.register`、`engine.unregister`、`engine.reload`、`engine.trust`、`engine.info`、`engine.doctor`、`engine.logs` |
| 工作区 | `workspace.open`、`workspace.status`、`workspace.refresh`、`workspace.close`、`workspace.cases`、`workspace.data`、`workspace.data.rows`、`workspace.runs`、`workspace.git`、`workspace.delta` |
| 文件 | `fs.stat`、`fs.list`、`fs.readText`、`fs.writeText` |
| 编辑 | `cases.create`、`cases.validate`、`edit.undo`、`git.diff` |
| 运行 | `run.start`、`run.status`、`run.cancel`、`run.list`、`run.attachment` |
| 监听 | `watch.start`、`watch.status`、`watch.stop` |

`workspace.runs` 读**宿主账本**（不再读引擎结果目录）；`run.attachment` 优先读账本
拷贝，缺失时回落到引擎结果目录（只读、带校验）。

事件：`fs.changed`、`workspace.build`、`workspace.changed`、`workspace.error`、
`workspace.closed`、`run.started`、`run.log`、`run.case`、`run.finished`、
`engine.state`、`engine.trustRequired`。

`workspace.git`、`git.diff` 按 `rootId` 求值：项目与引擎可能各自是独立仓库
（甚至引擎不在 Git 中），不假设「项目根就是仓库根」。

### 4.7 编辑语义

| 规则 | 内容 |
|---|---|
| 写入口 | 只有 `fs.writeText` 与 `cases.create`；没有 shell、没有任意路径 |
| 边界 | 必须命中 `authoring.roots`（`rootKind` + include/exclude）；**引擎包永不写入** |
| 乐观锁 | `expectedVersion` = 内容 sha256 前 16 位；不一致 → `E_CONFLICT` + `currentVersion` |
| 原子性 | 同目录临时文件 + `os.replace`；保留文件 mode；失败不留半文件 |
| 编码/EOL | 沿用 `fs.readText` 的 `eol`；UTF-8 无 BOM；不转换用户换行 |
| 校验 | `validate.level=syntax` 只做解析；`collect` 会执行代码，必须在 doctor 明示 |
| 自写抑制 | 记录 `(path, hash, mtime, ts)`，2s 内匹配的 watcher 事件忽略；随后单文件 `collect` |
| 备份 | `.autotest/edits/<session>/<file>.<ts>`，保留最近 20 份；`edit.undo` 回滚一步 |
| 草稿（O7） | 输入去抖 2s 落 `<appData>/drafts/<projectId>/<hash>.json`；崩溃后可恢复/对比 |
| 密钥 | 数据页结构化视图按 `secretPaths` 掩码；文本编辑显示明文但顶部警告「含密钥」 |
| 冲突 UX | 对比（并排）→ 覆盖 / 放弃 / 另存；禁止静默覆盖 |
| dirty 运行 | 运行默认用磁盘内容；缓冲区脏时提示「保存并运行 / 运行磁盘版本 / 取消」 |
| 只读 | 引擎只读/无 `edit` 能力 → 编辑器只读 + 「在外部编辑器打开」 |

### 4.8 运行账本与附件（O1）

**写入**：`run.finished` 后，宿主把 `engine.results`（或解析后的结果文件）规范化成
`Run`，写 `<appData>/autotest/runs/<engineId>/<runId>.json`（单文件 ≤ 20MB；
超出时用例明细拆 `cases.jsonl`，索引保留摘要）。

**读取**：`workspace.runs` 只读账本；`workspace.delta` 按账本版本推送。
引擎自己的结果目录可以随时被清理，不影响历史。

**保留**：默认每引擎最近 50 次、总量 2GB，按时间淘汰最旧的；
单次运行被「固定（pin）」时跳过淘汰。

**附件**：

| 模式 | 行为 | 优点 | 缺点 |
|---|---|---|---|
| `copy`（默认） | 命中大小/数量上限的附件复制进账本 | 历史自包含、引擎清目录不丢 | 占磁盘 |
| `reference` | 只存相对路径，读取时回落引擎目录 | 省磁盘 | 引擎清理后缺失，需标记 |

上限建议：单文件 ≤ 16MB、单次运行 ≤ 50MB；超出部分转 `reference` 并标 `missing`。

**来源**：`Run.source = live`（本机运行）或 `import`（只读导入）。
导入的 Run 只写账本，不启动适配器。

---

## 5. 关键流程

### 5.1 打开项目

```text
project.open(root)
 → 读 autotest.project.yaml（缺失则只读 + 引导）
 → 解析引擎：项目清单 > 注册表 id > 无
 → 校验信任（manifest/adapter/integrity hash 变化 → engine.trustRequired）
 → 前置体检：runtime.tools 探针（缺失 → E_TOOLCHAIN，运行禁用，项目仍可读）
 → spawn 适配器 + hello（超时/崩溃 → engine.state=unavailable，项目仍只读可开）
 → engine.doctor（深度检查）
 → workspace.open（监听 = authoring 根 + 结果根 + `.git`；永不监听 codeRoot）
 → 首屏基线：cases（或 data）
```

### 5.2 收集

```text
workspace.cases（首次 / 全量）
 → adapter.collect{mode:"all"}
 → 宿主校验 cases[]（key 唯一、locator/ranges 合法）
 → 盖版本（内容 hash + provider 版本）→ 投影 → workspace.changed
文件变更（watcher）
 → 去抖 150ms + 自写抑制
 → adapter.collect{mode:"files", files[], expectedHashes}
 → 命中 stale 的文件保留旧单元，安排重试
```

### 5.3 运行与入库

```text
run.start{targets:[caseKey]|files, filters, env, args, timeoutSec}
 → 检查 trust / toolchain / 能力
 → 有 validate：按 level 校验目标文件；error 级 → 拒绝启动（可强制）
 → 记录快照（引擎 version/manifestHash/integrityHash、目标文件 hash、command、env、git）
 → adapter.run{runId,…}（流式 run.log / run.case，仅 UI）→ 超时/取消 → kill 进程树
 → run.finished → adapter.results{since?}（或解析结果文件）
 → 规范化 Run → 写账本（+ 附件按策略拷贝）→ workspace.runs → 事件推送
```

### 5.4 编辑

```text
fs.readText{rootId, path} → {text, version, eol}
（编辑器内修改；2s 后草稿落盘）
cases.validate{engineId, file, text, level} → diagnostics（实时）
fs.writeText{rootId, path, text, expectedVersion, eol}
 → 边界校验 → CAS → 原子写 → 备份 → 抑制自写 → 单文件 collect → 诊断刷新
```

### 5.5 新建

```text
engine.templates → 表单（字段来自清单）
cases.create{templateId, fields, target?}
 → 渲染模板 → 目标路径校验（authoring）→ validate → 写 → collect → 选中新用例
```

### 5.6 只读引擎 / 只读导入

- `edit` 能力缺失或目录不可写：编辑器只读，隐藏新建/保存，保留「外部打开」；
- `results` only：运行中心展示（账本 `source=import`），运行按钮禁用，
  用例页空态说明「该引擎未提供用例目录」。

---

## 6. 安全

| 面 | 规则 |
|---|---|
| 信任 | 记录绑定引擎目录 + 清单/入口/全树哈希；清单/入口/代码变更必重新确认；未信任不可执行（不 spawn、不跑 probe、写方法拒绝） |
| 命令 | 只接受 argv 数组；禁止 shell；UI 参数只进协议参数 |
| env | 白名单（PATH/PYTHON*/GIT*/AUTOTEST*/代理），清单 `runtime.env` 显式追加 |
| 读 | project roots + engine codeRoot + results dirs + 账本，realpath 包含校验 |
| 写 | 仅 authoring（项目根）；**引擎包、`.git/**`、`.venv/**`、`node_modules/**`、
  `output/**` 一律拒绝** |
| 密钥 | `secretPaths` 在结构化视图掩码；文本编辑给警告；日志/错误不落密钥 |
| 附件 | 相对 `results.dir` 的单路径；16MB 上限；禁止绝对路径与 `..` |
| 进程 | 每实例 1 collect + 1 run；超时/取消整棵进程树；崩溃退避重启 |
| 边界声明 | 不宣称沙箱：引擎与当前用户同权限，需显式信任 |

---

## 7. 内置引擎与打包

```text
构建时（desktop/scripts/pack_engine.py，新增）
  engine/autotest.engine.yaml
  engine/scripts/{adapter.py, semantic/**, export_run_index.py, …}
  engine/src/  engine/pages/  engine/templates/
        → <appResources>/engines/builtin-pytest/

运行时
  builtin 适配器使用 app 管理的 Python 运行时（随包）；用户引擎自带运行时
  首次启用 → 从 templates 生成 conftest.py / tests/ / test_data/ / pyproject 片段
  项目记录 scaffold.version；模板升级时提示「可更新脚手架」，不自动改用户文件
```

内置引擎的用例与数据永远写在**项目**（`authoring` 指向项目根），
不可能写进 app 资源目录；引擎框架升级不影响项目资产。

---

## 8. 实施步骤（直接替换，不做兼容）

| Step | 内容 | 主要改动 | 验收 | 估算 |
|---|---|---|---|---|
| 1 | 注册表 + 清单 + 项目文件 + PathPolicy + 前置体检 | 新增 `services/engines/{registry,manifest,path_policy,preflight}.py`；删 `detect_layout`；`project.open` 改 engineId；新增 `autotest.project.yaml` | 内置与外部引擎都能注册/打开；缺工具链给 `E_TOOLCHAIN`；越界读写被拒 | 10~13 人日 |
| 2 | 适配器协议 + 内置适配器 + SDK/conformance | `engine/scripts/adapter.py`；`services/engines/host.py`；`workspace` 改 `collect`；SDK/假宿主/conformance | 用例页/数据页由适配器驱动；第三方按 SDK 30 分钟跑通 hello+collect | 14~18 人日 |
| 3 | 运行 + 结果 + 账本 + 附件 + 快照 | `RunSvc` 改造；结果规范化；账本写入/保留/附件策略；`run.attachment` 走账本 | 引擎清空结果目录后历史仍在；附件可预览；运行记录含引擎与文件 hash | 11~14 人日 |
| 4 | 编辑子系统 | `fs.writeText`、`cases.create/validate`、`edit.undo`、`git.diff`；CodeMirror；草稿；自写抑制；备份 | 改→校验→保存→增量刷新→运行闭环；冲突/崩溃不丢数据 | 17~23 人日 |
| 5 | UI 能力门控 + 引擎管理页 | profile 推导；注册/信任/doctor/logs；只读降级；外部打开 | 四种 profile 行为符合矩阵 | 9~11 人日 |
| 6 | 只读导入 + 打包 | 结果目录导入；`pack_engine.py`；运行时探测 | CI JUnit 目录可浏览；安装包内置引擎可跑 | 6~8 人日 |

合计 **67~87 人日**（含 SDK/conformance 与运行账本；不含声明式用例 DSL）。
Step 1 完成即支持「引擎在工具目录外」；Step 2 完成即可用任何语言写适配器；
Step 3 完成历史就不再依赖引擎产物；Step 4 完成才具备「应用内编辑」。

---

## 9. 验收场景

1. 内置引擎、新项目、零配置：打开 → 用例列表 → 运行 → 结果 → 编辑保存 → 列表增量更新；
2. 外部引擎在 D 盘、项目在 E 盘、自带 venv：注册 → 信任 → 体检 → 收集 → 运行 → 附件；
3. 共享盘只读引擎：打开成功，编辑器只读，运行可用（若已信任），保存/新建禁用并说明；
4. 只读导入：指向 CI 的 JUnit 目录，运行中心有数据（`source=import`），运行按钮禁用；
5. **引擎运行后清空 `output/allure-results`：账本历史仍完整，附件可打开**；
6. 清单被改动：进入 `untrusted`，不可运行，确认后恢复；
7. 两个窗口改同一文件：后保存收到 `E_CONFLICT`，可对比/覆盖/放弃；
8. 保存后只重建该文件，编辑器光标与滚动不重置；
9. 编辑中崩溃：重启后可恢复草稿，不丢改动；
10. 未保存就运行：明确提示，不静默用旧内容；
11. 缺 node/python：打开项目成功，运行禁用并给安装提示（不 spawn 适配器）；
12. 适配器崩溃：退避重启，旧投影可读，`engine.state` 推送；
13. 移除引擎注册：项目只读打开并提示「引擎未安装」，不崩溃。

---

## 10. 风险

| 风险 | 缓解 |
|---|---|
| 适配器生态冷启动 | 内置适配器 + SDK/假宿主 + conformance |
| 跨进程调试难 | `engine.logs` + conformance 本地自检 |
| 账本存储增长 | 保留策略（50 次/2GB）+ pin 保护 + 附件上限 |
| 编辑与 watcher 抖动 | 自写抑制 + 单文件 collect + 150ms 去抖 |
| 多根校验遗漏 | PathPolicy 单点实现 + symlink/UNC/大小写/`..` 专项测试 |
| 内置运行时打包 | 复用现有 venv 策略；用户可指定解释器；体检明示缺失项 |
| 协议演进 | 版本号 + conformance + 只增不改语义 |

---

## 附录 A：三种引擎形态的清单

**A.1 内置（app 资源，只读框架）**

```yaml
schemaVersion: 1
id: builtin-pytest
name: 内置 pytest 引擎
version: 1.0.0
kind: builtin
codeRoot: "."
adapter: { command: ["python", "-m", "scripts.adapter"], cwd: "." }
authoring:
  roots:
    - { rootKind: "testCase", include: ["**/*.py"] }
    - { rootKind: "testData", include: ["**/*.yaml"] }
validate: { level: syntax, timeoutSec: 10 }
capabilities: [catalog, run, results, artifacts, data, watch, validate, edit, create]
results: { format: allure, dir: "output/allure-results", artifacts: copy }
```

**A.2 外部安装（引擎在共享盘，项目只引用）**

```yaml
# 项目 autotest.project.yaml
schemaVersion: 1
engine: { id: "acme-pytest", version: "2.1.0" }
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "data",  kind: "testData", path: "test_data" }
```

```yaml
# D:/tools/acme-engine/autotest.engine.yaml
schemaVersion: 1
id: acme-pytest
name: ACME 引擎
version: 2.1.0
kind: installed
codeRoot: "."
adapter: { command: ["python", "-m", "acme_engine.adapter"], cwd: "." }
runtime:
  kind: python
  tools: [{ name: python, probe: ["python", "--version"], minVersion: "3.11" }]
authoring:
  roots: [{ rootKind: "testCase", include: ["**/*.py"] }]
validate: { level: collect, timeoutSec: 20 }
integrity: { files: "SHA256SUMS" }
capabilities: [catalog, run, results, watch, validate, edit]
```

**A.3 只读导入（无适配器）**

```yaml
schemaVersion: 1
id: ci-junit
name: CI JUnit
kind: installed
capabilities: [results]
results: { format: junit, dir: "build/test-results/test" }
```

## 附录 B：协议示例

```json
// hello
{"jsonrpc":"2.0","id":1,"method":"engine.hello","params":{"protocolVersion":1}}
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":1,
  "engine":{"id":"acme-pytest","version":"2.1.0"},
  "capabilities":["catalog","run","results","watch","validate","edit"],
  "limits":{"maxCollectMs":60000,"maxRunSec":3600}}}

// collect（增量）
{"jsonrpc":"2.0","id":2,"method":"engine.collect","params":{
  "mode":"files","files":["tests/api/test_example.py"],
  "expectedHashes":{"tests/api/test_example.py":"c41e0b93"},"options":{}}}
{"jsonrpc":"2.0","id":2,"result":{"cases":[{"key":"TestCreateUser::test_create_user_success",
  "locator":{"file":"tests/api/test_example.py","line":48},"ranges":{"body":[47,69]},
  "title":"创建用户-成功场景","tags":["api"]}],"warnings":[],"stale":[]}}

// validate（syntax：只解析，不执行）
{"jsonrpc":"2.0","id":3,"method":"engine.validate","params":{
  "level":"syntax","mode":"save",
  "files":[{"uri":"tests/api/test_example.py","text":"..."}]}}
{"jsonrpc":"2.0","id":3,"result":{"ok":false,"diagnostics":[
  {"file":"tests/api/test_example.py","line":52,"column":1,
   "severity":"error","code":"E_PY_SYNTAX","message":"invalid syntax"}]}}
```

## 附录 C：确认清单

实施前需确认以下 10 项（修改任一项都会影响契约）：

- [ ] 文件命名：`autotest.engine.yaml`、`autotest.project.yaml`、`engines.yaml`
- [ ] 仓库布局：保留 `engine/` 作内置引擎包，打包时抽取到 app 资源
- [ ] 协议方法名：`engine.*` / `workspace.*` / `fs.*` / `cases.*` / `run.*`
- [ ] 编辑范围：文本编辑 + 模板新建；不做重命名/移动/跨文件重构
- [ ] 内置引擎运行时：随包 Python；用户引擎自带运行时
- [ ] 结果格式优先级：adapter `native` > Allure > JUnit > CTRF
- [ ] 信任策略：清单/适配器 hash 变更必须重新确认；完整性校验默认关（自包含）/开（共享）
- [ ] **运行账本**：宿主保存最近 50 次/2GB；附件默认 copy（≤16MB/文件、≤50MB/次）
- [ ] **校验深度**：默认 `syntax`；`collect` 需在 doctor 明示会执行代码
- [ ] 无兼容：旧清单、旧项目配置、旧 `semantic.*` 直接拒绝
