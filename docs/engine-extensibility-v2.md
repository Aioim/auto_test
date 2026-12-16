# 测试引擎可扩展方案 v2.1（破坏式，不做历史兼容）

> 状态：方案稿（已合并 2026-12-11 评审的 P0/P1）
> 评审记录：[engine-extensibility-v2-review.md](engine-extensibility-v2-review.md)（历史；结论已并入本文）
> 目标：新增语言 / 新测试框架 / 新结果格式时，**不改宿主代码**；只写清单和适配器。
> 前提：单机、单用户、单项目单引擎；不做多引擎并行、不做云端、不做沙箱。
> 兼容性：`schemaVersion: 2` / `protocol: 2.x` 起算，**不读 v1**，不写迁移。

---

## 0. 一句话

把**执行**和**理解**拆开：

- 执行 = 一条命令（宿主直接起进程），不需要引擎；
- 理解 = 可选的 Analyzer 适配器（用例树、数据、校验）；
- 语言/框架差异全部下沉到 `autotest.engine.yaml` 与 Analyzer 协议；
- 运行历史的唯一事实源是宿主账本，结果文件只是输入。

这样“只想跑”的用户零配置可用；“要看到用例数/数据组/编辑/监听”的用户再接 Analyzer；“换语言”只换清单和适配器。

### 相对上一稿的修订（已并入）

1. 增加 `Case.resultKeys` 与结果 join 契约（逐用例状态/计数闭环）。
2. 协议改为 `major.minor` + `features`，未知字段忽略（可演进）。
3. 增加 `analysis.schema` / `globalInputs` 与缓存命名空间（失效不漏算）。
4. `workspace.open` 按 `provides` 裁剪，Analyzer 懒启动、单飞、合并（无 data 引擎不报错）。
5. `execution` 改为 `targets / filters / env` 分组，占位符限定作用域。
6. 删除 `templates` RPC 与 `native` 结果格式；模板改为宿主渲染引擎包静态文件。
7. 补充 Windows `.cmd/.bat`、路径表示、环境变量合并规则。
8. 范围裁剪：Executor / data rows / create 延后到 P5。

---

## 1. 现状问题（为什么不是打补丁）

| # | 问题 | 位置 |
|---|---|---|
| 1 | 运行必须经过适配器，即使只是 `pytest -q` | `services/engines/run.py`、`engine/scripts/adapter.py` |
| 2 | 打开工作区强制要求引擎绑定 | `services/workspace.py:322`、`context.py:110` |
| 3 | 监听扩展名写死 `.py` / `.yaml` | `services/workspace.py:757-784` |
| 4 | 文件失效规则写死 `test_*.py`、YAML | `services/semantic/store.py:307-351` |
| 5 | 运行中心读 `semantic.runs`（Allure 形状），账本已有却没用上 | `features/runs/*`、`services/engines/run.py` |
| 6 | 信任只在 `run.start` 拦，`collect` 已经 spawn 适配器 | `services/workspace.py:426`、`run.py:50` |
| 7 | 数据页绑定 YAML group 模型 | `features/catalog/*` |

> 表中 `services/...` 路径均相对 `desktop/sidecar/autotest_core/`；`features/...` 相对 `desktop/src/`。

这些不是“支持 Go/Java”才暴露的，而是当前架构把“可选的语义增强”做成了“运行的前置条件”。继续加 `if language == ...` 只会让宿主变成框架知识库。

**结论：重划边界，不做兼容。**

---

## 2. 设计原则

1. **执行与语义分离**：Runner 不依赖 Analyzer；Analyzer 不决定怎么跑。
2. **宿主不认语言**：宿主只认“根、文件、命令、单位、诊断、结果”；语言知识全部由清单声明。
3. **契约优先**：Case / DataGroup / Run / Diagnostic 是公共契约；适配器输出契约，宿主校验契约。
4. **单一事实源**：运行历史只写账本；结果文件只是输入，不是历史。
5. **默认最小**：没有引擎也能打开项目、跑命令、看结果。
6. **显式信任，spawn 前强制**：第三方代码在启动前校验；未信任绝不执行。
7. **开放扩展字段**：核心字段稳定，`traits` / `labels` 开放，新框架不改宿主 schema。
8. **版本可演进**：协议 `major.minor`，只增不改；未知字段忽略。
9. **破坏式升级**：所有 schema 升到 `2`；旧文件、旧协议、旧方法直接拒绝并提示重建。

---

## 3. 总体架构

```text
┌────────────────────────────────────────────────────────────┐
│ UI（React）                                                │
│  L0 运行面板   L1 运行中心   L2 用例/数据/编辑/诊断        │
└───────────────┬────────────────────────────────────────────┘
                │ JSON-RPC（宿主 API v2）
┌───────────────▼────────────────────────────────────────────┐
│ 宿主（sidecar autotest_core）                              │
│  project/roots  workspace/index  watcher  files  git       │
│  execution      results parsers  ledger  editing  trust     │
│  analysis client（可选）                                    │
└───────┬───────────────────────────┬────────────────────────┘
        │ 命令（argv，无 shell）     │ Analyzer 协议（NDJSON）
┌───────▼──────────┐      ┌─────────▼─────────────────────────┐
│ 任意测试命令     │      │ 引擎包：manifest + analyzer       │
│ pytest/go test/  │      │ python/go/java/node/...           │
│ mvn/gradle/...   │      │ 只回答“用例/数据/诊断是什么”      │
└──────────────────┘      └───────────────────────────────────┘
```

三层能力：

| 层 | 需要什么 | 得到什么 | 谁实现 |
|---|---|---|---|
| **L0 命令** | 项目根 | 跑任意命令、日志、退出码、junit 结果 | 宿主 |
| **L1 导入** | 结果目录 | 运行历史、用例级结果、附件 | 宿主解析器 |
| **L2 语义** | manifest + Analyzer | 用例树/数、数据组、诊断 | 引擎适配器 |

---

## 4. 领域模型（宿主契约）

所有 JSON 字段用 camelCase；协议内路径用项目相对 POSIX；时间用 ISO-8601 UTC。

### 4.1 Project / Root

```yaml
# autotest.project.yaml（schemaVersion: 2）
schemaVersion: 2
engine:
  id: "builtin-pytest"        # 可省略 → L0/L1 模式
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "data",  kind: "testData", path: "test_data" }
  - { id: "src",   kind: "code",     path: "src" }
```

- 根类型固定三种：`code` / `testCase` / `testData`；数量 0..N。
- 可写性只来自引擎 `authoring.roots` + `rootKind`；没声明就只读。
- 没有 `autotest.project.yaml`：L0/L1 只读打开，L2 不可用。

### 4.2 Case（用例）

```json
{
  "key": "com.acme.UserTest#testCreate",
  "title": "testCreate",
  "locator": { "uri": "src/test/java/com/acme/UserTest.java", "line": 42, "endLine": 60 },
  "resultKeys": [
    "junit:com.acme.UserTest#testCreate",
    "junit:com.acme.UserTest#testCreate(int)[1]",
    "allure:com.acme.UserTest.testCreate"
  ],
  "runTarget": "com.acme.UserTest#testCreate",
  "traits": {
    "framework": "junit5",
    "suite": ["com.acme"],
    "tags": ["smoke"],
    "params": [],
    "dataRefs": [],
    "skip": null
  }
}
```

- `key`：引擎内稳定身份，宿主强制全局唯一；重复即 `E_ENGINE_SCHEMA`。
- `locator`：只用于展示/跳转；`line` 是定义首行（含装饰器），`endLine` 是定义末行；行号可为 0（不支持时）。内置 pytest 适配器从完整 AST 定义范围生成它。
- `resultKeys`：结果文件中的候选标识，供 join 使用；建议每个支持的格式都给一个。
- `runTarget`：`execution.targets.mode: "case"` 时的运行目标，格式由引擎定义；缺失则该用例只能随文件/全量运行。
- `traits`：开放对象。UI 按 trait 注册表渲染；新框架可加 `owner`、`severity`、`jira` 等。内置 pytest 适配器还写入 `feature`、`story`、`severity`、`doc`、`fixtures`、`skip`，以及只进完整 unit 的 `decorators`、`signature`、`defLine`。

### 4.3 DataGroup / DataRow（数据组）

```json
{
  "id": "testdata/users.csv#create",
  "name": "create",
  "desc": "创建用户",
  "form": "list",
  "source": {
    "uri": "file:testdata/users.csv",
    "format": "csv",
    "ranges": [{ "startLine": 10, "endLine": 24 }]
  },
  "columns": [
    { "name": "role", "type": "string", "secret": false }
  ],
  "rowCount": 3,
  "labels": { "env": "beta" },
  "issues": [
    { "code": "E_DUPLICATE_KEY", "level": "warn", "message": "第 3 行 role 重复" }
  ],
  "bindings": [
    {
      "testFile": "tests/api/test_user.py",
      "className": "TestUser",
      "testName": "test_create",
      "markerLine": 12,
      "params": ["role"],
      "fixtures": ["client"]
    }
  ]
}
```

- URI 两种：`file:<项目相对路径>` 或 `virtual:<引擎自定义 id>`（DB、内联数据）。宿主只对 `file:` 做路径校验。
- `format`：`yaml` / `csv` / `json` / `db` / `inline`。
- `desc` / `form` 可选，供数据页展示；`form` 取 `list` / `mapping`（YAML 列表组 vs 映射组），缺省 `mapping`。
- `ranges` 可选，供数据页源码高亮；`labels.env` 是环境过滤的唯一来源。
- `bindings` 可选：引用该 group 的测试函数（一个用例一条）。`params` 是该函数声明、且由 group 提供的
  字段，`fixtures` 是其余参数。**字段缺失表示引擎不提供引用关系**，空数组才表示「没有测试引用」——
  数据页据此决定是显示「未绑定」还是「无法判断」。
- 行不随投影下发；`rows` 按 group 分页懒加载。
- `secret` 列在 UI 脱敏，复制时需显式确认。

### 4.4 Run（账本条目）

```json
{
  "id": "run-20261211-193000-a1b2",
  "source": "live",
  "engine": { "id": "go-junit", "version": "1.0.0" },
  "label": "selected",
  "env": "beta",
  "command": ["gotestsum", "--junitfile", "output/junit/junit.xml", "--", "./..."],
  "cwd": ".",
  "startedAt": "2026-12-11T19:30:00Z",
  "finishedAt": "2026-12-11T19:31:12Z",
  "durationMs": 72000,
  "state": "succeeded",
  "exitCode": 0,
  "counts": {
    "total": 42,
    "passed": 38,
    "failed": 2,
    "skipped": 2,
    "broken": 0,
    "error": 0,
    "unknown": 0,
    "unmatched": 1
  },
  "catalogCount": 45,
  "cases": [
    {
      "key": "pkg.TestCreateUser",
      "title": "TestCreateUser",
      "status": "passed",
      "durationMs": 1200,
      "matchedBy": "key",
      "steps": [],
      "attachments": []
    }
  ],
  "unmatched": [
    { "resultKeys": ["junit:pkg#TestDeleted"], "title": "TestDeleted", "file": "pkg/user_test.go" }
  ],
  "results": { "format": "junit", "dir": "output/junit" },
  "git": { "commit": "a1b2c3d", "branch": "main", "dirty": false }
}
```

- `source`: `live` / `import` / `manual`。
- `status`: `passed` / `failed` / `skipped` / `broken` / `error` / `unknown`。
- `counts.total` = 结果文件里的用例数；`catalogCount` = 收集到的用例数；两者不混用。
- `matchedBy`: `key` / `alias` / `heuristic` / `none`。
- `manual` = L0 命令，不关联用例 key。
- 账本按引擎 + 时间保留（默认 50 次 / 2GB）；附件 `copy` 或 `reference`。
- **lastRun 不写进 Case**：前端用 `run.latest` 的 `cases[].key` 关联列表状态。

### 4.5 Diagnostic

```json
{
  "uri": "pkg/user_test.go",
  "line": 10,
  "column": 3,
  "severity": "error",
  "code": "GO_SYNTAX",
  "message": "expected ';'"
}
```

宿主只做展示与应用（编辑器波浪线），不解释 code。

### 4.6 结果与用例的 Join 契约

没有这条契约，逐用例状态、按用例筛选、lastRun 全部落空。

**候选 key 的规范化格式**：

| 格式 | 形式 |
|---|---|
| junit | `junit:<classname>#<name>` |
| allure | `allure:<fullName>` |
| ctrf | `ctrf:<suite>#<name>` |

**匹配顺序**（可由清单 `results.join` 调整）：

1. `case.key` 与解析 key 完全相等；
2. `case.resultKeys` 与解析候选求交集；
3. 同一 `locator.uri` + 规范化标题：去参数后缀 `(...)` / `[...]`、合并空白、小写；命中标记 `matchedBy: "heuristic"`；
4. 仍不匹配 → 写入 `run.unmatched`，计入 `counts.unmatched`，**不计入 passed**。

**规则**：

- 启发式只做兜底，默认开启；引擎可在清单里关掉（`results.join: ["key","resultKeys"]`）。
- 同一解析条目按标题命中多个 Case → 不关联，保留在 `unmatched` 并记 warning；不猜测第一个。
- 匹配失败不丢结果：保留在 `unmatched`，UI 显示“未关联 N 条”。

---

## 5. 引擎包与清单 v2

### 5.1 包布局

```text
acme-engine/
├── autotest.engine.yaml
├── bin/
│   └── analyzer(.exe)          # 可选；也可以用 go run / java -jar
├── templates/                  # 可选：新建用例的静态模板
├── runtime/                    # 可选：自带解释器/依赖
└── ...
```

- 引擎包**只读**；不包含项目用例/数据。
- 引擎可放在任意目录（D 盘、共享盘、CI checkout），注册表存绝对路径。

### 5.2 清单字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `schemaVersion` | 是 | 固定 `2` |
| `id` | 是 | `^[a-z0-9][a-z0-9._-]{1,63}$` |
| `name` / `version` | 否 | 展示用 |
| `kind` | 是 | `builtin` / `installed` / `project` |
| `protocol` | 是 | 字符串，如 `"2.1"`；宿主要求 major=2 |
| `language` | 是 | `id` + `extensions` + `testPatterns` + `dataPatterns` |
| `runtime` | 是 | `kind` + `tools[]` + 可选 `env` |
| `execution` | 否 | 见 5.4 |
| `analysis` | 否 | `adapter` + `provides[]` + `schema` + `globalInputs[]` |
| `authoring` | 否 | `roots[]` + `validate` + `create[]` |
| `watch` | 否 | `extensions` + `ignore[]` |
| `integrity` | 否 | `files`（SHA256SUMS），建议第三方引擎提供 |

**能力不单独声明，全部由结构推导：**

| 能力 | 条件 |
|---|---|
| `run` | `execution.mode != none` |
| `results` | `execution.results` 存在 |
| `cases` | `analysis.adapter` 存在且 `provides` 含 `cases` |
| `data` | `provides` 含 `data` |
| `edit` | `authoring.roots` 非空 |
| `validate` | `authoring.validate.level != none` 且 `analysis.adapter` 存在（hello 声明 `validate`） |
| `create` | `authoring.create` 非空 |

`workspace.open` 返回 `available: {cases, data, run, edit}`；缺失的能力显示“未提供”，不报错、不启动 Analyzer。

> `create` 能力在 P5 才启用宿主方法；MVP 不暴露“新建用例”，避免模板/校验半成品。

UI profile 仍由宿主统一推导：`readonly / runner / authoring / full`，页面不得自行拼 capability。

### 5.3 `analysis` 子字段

| 字段 | 说明 |
|---|---|
| `adapter.command` | analyzer 的 argv；必须有 |
| `adapter.cwd` | 相对引擎包根，默认 `.` |
| `adapter.env` | 追加环境变量 |
| `provides` | `cases` / `data`，决定能力 |
| `schema` | unit payload 语义版本；改语义必须 +1 |
| `globalInputs` | glob；命中即该 kind 全量重算（conftest、BaseTest、go.mod 等） |
| `extensions` | 该 analyzer 认的源文件扩展名 |
| `maxAnalyzeMs` | 单次 analyze 上限，默认 120000 |

### 5.4 `execution` 子字段

```yaml
execution:
  mode: command            # command / adapter / none
  cwd: "."
  argv: ["mvn", "-q", "test"]

  targets:
    mode: case             # file / case
    argv: ["-Dtest={targets}"]
    join: ","
    default: []

  filters:
    tag:  ["-Dgroups={value}"]
    name: ["-Dtest={value}"]

  env:
    argv: ["--env", "{value}"]

  results:
    format: junit
    dir: "target/surefire-reports"
    clean: run
    artifacts: copy
    retention: { maxRuns: 50, maxBytes: 2147483648 }
    join: ["key", "resultKeys", "title"]
```

| 字段 | 说明 |
|---|---|
| `mode` | `command` / `adapter`（执行适配器，P5 再实现） / `none` |
| `cwd` | 相对项目根，默认 `.` |
| `argv` | 基础 argv；只允许 `{resultsDir}`、`{projectRoot}`、`{python}` |
| `targets.mode` | `file`（按文件/目录）或 `case`（按 `Case.runTarget`） |
| `targets.argv` | 只允许 `{target}` / `{targets}`；`{target}` 按目标重复整组 |
| `targets.join` | `{targets}` 的分隔符，默认 `,` |
| `targets.default` | 未选中目标时使用；为空则只跑 `argv` |
| `filters.*` | 只允许 `{value}`；UI 只展示声明过的过滤器 |
| `env.argv` | 只允许 `{value}` |
| `results` | 格式/目录/清理/附件/保留/join 顺序 |

占位符作用域是强制的：越界即清单校验失败，不做“碰巧可用”。

宿主对显式目标数组设 100 条上限，并在 Windows 上对组装后的命令行做 30,000 字符安全上限预检；超限返回 `E_VALIDATION`，不启动子进程。默认目标仍受命令行长度保护。

### 5.5 示例：Go

```yaml
schemaVersion: 2
id: "go-junit"
name: "Go 测试"
version: "1.0.0"
kind: "installed"
protocol: "2.1"

language:
  id: "go"
  extensions: [".go"]
  testPatterns: ["**/*_test.go"]
  dataPatterns: ["**/testdata/**"]

runtime:
  kind: "go"
  tools:
    - { name: "go", probe: ["go", "version"], minVersion: "1.21" }

execution:
  mode: "command"
  cwd: "."
  argv: ["gotestsum", "--junitfile", "{resultsDir}/junit.xml", "--"]
  targets:
    mode: "file"
    argv: ["{target}"]
    default: ["./..."]
  results:
    format: "junit"
    dir: "output/junit"
    clean: "run"
    artifacts: "copy"
    join: ["key", "resultKeys", "title"]

analysis:
  adapter:
    command: ["./bin/analyzer"]
    cwd: "."
  provides: ["cases"]
  schema: 1
  globalInputs: ["go.mod", "go.sum"]
  extensions: [".go"]
  maxAnalyzeMs: 120000

authoring:
  roots:
    - { rootKind: "testCase", include: ["**/*_test.go"] }
  validate: { level: "syntax" }
  create: []

watch:
  extensions: [".go"]
  ignore: ["**/vendor/**", "**/bin/**"]
```

第一版不声明 `data`；用例参数放在 `traits.params`，数据页显示“未提供”。

### 5.6 示例：Java

```yaml
schemaVersion: 2
id: "java-junit5"
name: "JUnit 5"
version: "1.0.0"
kind: "installed"
protocol: "2.1"

language:
  id: "java"
  extensions: [".java"]
  testPatterns: ["**/src/test/**/*.java"]
  dataPatterns: ["**/src/test/resources/**"]

runtime:
  kind: "java"
  tools:
    - { name: "java", probe: ["java", "-version"], minVersion: "17" }

execution:
  mode: "command"
  cwd: "."
  argv: ["mvn", "-q", "test"]
  targets:
    mode: "case"
    argv: ["-Dtest={targets}"]
    join: ","
    default: []
  results:
    format: "junit"
    dir: "target/surefire-reports"
    clean: "run"
    join: ["key", "resultKeys", "title"]

analysis:
  adapter:
    command: ["java", "-jar", "bin/analyzer.jar"]
    cwd: "."
  provides: ["cases"]
  schema: 1
  globalInputs: ["**/pom.xml", "**/build.gradle", "**/src/test/**/Base*.java"]
  extensions: [".java"]

authoring:
  roots:
    - { rootKind: "testCase", include: ["**/src/test/**/*.java"] }
  validate: { level: "syntax" }
  create: []

watch:
  extensions: [".java"]
  ignore: ["**/target/**"]
```

`targets.mode: "case"` 要求 Analyzer 为每个 Case 输出 `runTarget`（如 `com.acme.UserTest#testCreate`）；缺失的用例只能随文件/全量运行。

### 5.7 示例：仅结果（无 Analyzer）

```yaml
schemaVersion: 2
id: "ci-junit"
protocol: "2.1"
kind: "installed"
language: { id: "junit", extensions: [".xml"] }
runtime: { kind: "shell", tools: [] }
execution:
  mode: "none"
  results: { format: "junit", dir: "ci-artifacts/junit" }
```

用例页空态、运行禁用，运行中心通过 `run.import` 浏览。

### 5.8 失效声明

- `analysis.globalInputs` 命中 → 该 kind 全量重算；
- `analysis.schema` 变化或 analyzer 入口 hash 变化 → 旧缓存不复用；
- `language.testPatterns` 命中新文件 → 文件级 analyze；
- `testCase` root 下未命中任何 pattern 的变更 → 该 root 的 `cases.all`（宁可全量，不可漏算）；
- `testData` root 下变更 → `data` 文件级；
- `code` root 下变更 → `cases.all` + `git`。

---

## 6. 协议 v2.1（Analyzer / 可选 Executor）

### 6.1 传输与帧

- NDJSON：一行一个 JSON；UTF-8；stdout 只跑协议；stderr 是日志（宿主环形缓冲）。
- JSON-RPC 2.0；支持通知；宿主不发批量。
- 单实例 = `project × engine`；`analyze` 单飞，`run` 最多 1 个。
- 单行上限 32MB；超过即 `E_ENGINE_PROTOCOL`，走文件分批。
- 宿主读循环 + 写锁；请求按 id 匹配；每方法独立超时。

### 6.2 版本协商

清单 `protocol: "2.1"`；`hello` 请求/响应都带对象：

```json
{"protocol":{"major":2,"minor":1},"features":["stream-analyze"]}
```

规则：

- `major` 不同 → `E_ENGINE_PROTOCOL`；
- `minor` 取双方较小值，**只增不改**；
- `features` 取交集；未识别 feature 忽略；
- 未知 JSON 字段忽略；未知方法报 `-32601`；
- `analysis.schema` 独立于协议版本，用于 unit 语义失效。

### 6.3 方法表

| 方法 | 方向 | 参数 | 返回 | 超时 | 必需 |
|---|---|---|---|---|---|
| `hello` | 宿主→适配器 | `{protocol,features}` | `{protocol,engine,capabilities,limits,features}` | 20s | 是 |
| `analyze` | 宿主→适配器 | `{analysisId,stream,mode,files,hashes,roots,options}` | `{units,diagnostics,stale,meta}` 或 `{analysisId,done,count}` | `limits.maxAnalyzeMs` | `cases`/`data` |
| `rows` | 宿主→适配器 | `{groups:[{id,offset,limit}]}` | `{groups:{id:{columns,rows,total}}}` | 30s | `data` |
| `validate` | 宿主→适配器 | `{files:[{uri,text}],level}` | `{diagnostics}` | 10s | `validate` |
| `doctor` | 宿主→适配器 | `{}` | `{checks}` | 30s | 否 |
| `shutdown` | 宿主→适配器 | `{}` | `{ok}` | 5s | 是 |

> 模板不再是 RPC：`authoring.create[].template` 指向引擎包里的静态文件，宿主读取并渲染 `fields`。
> 宿主侧的 `cases.templates` 只做投影：把清单的 `authoring.create[]` 加上项目里可写入的根交给 UI，
> 新建表单因此完全由引擎声明；没有模板的引擎，入口只解释「未提供」，不报错。

模板与字段契约：

- 模板占位符单遍替换：`{field}` 插入原值，`{{field}}` 插入带引号的 JSON 字符串字面量（对 Python 合法）；值中的花括号不会被二次解释。模板里不匹配字段的普通代码花括号原样保留。
- 目标路径只接受 `{field}` 且所有占位符必须解析；未声明的可选字段按空串参与渲染。
- `authoring.create[].fields[]` 可带可选的 `label` / `help`，`cases.templates` 原样下发给表单。内置 pytest 模板显式声明 `module` / `name` / `title`，不再使用无效的 `tags` 字段。
- 写入前，宿主用引擎的 `validate`（按清单的 level 与 timeout）校验渲染结果；有 error 级诊断或声明了 validate 却无法启动适配器时不写文件。内置模板只依赖 pytest，不再 import allure。

### 6.4 `analyze`

请求：

```json
{
  "analysisId": "an-1",
  "stream": true,
  "mode": "all",
  "files": [],
  "hashes": {},
  "roots": [
    { "id": "cases", "kind": "testCase", "path": "pkg" },
    { "id": "data",  "kind": "testData", "path": "testdata" }
  ],
  "options": { "projectRoot": "E:/repo", "engine": {} }
}
```

`mode=files` 时带 `files`（项目相对路径）与 `hashes`；适配器只重算受影响文件，无法处理的路径放 `stale`。

**非流式**响应：

```json
{
  "units": [
    {
      "kind": "case",
      "uri": "pkg/user_test.go",
      "version": "5f2c...",
      "inputs": ["pkg/user_test.go"],
      "payload": {
        "cases": [
          {
            "key": "pkg/user.TestCreateUser",
            "title": "TestCreateUser",
            "locator": { "uri": "pkg/user_test.go", "line": 42 },
            "resultKeys": ["junit:pkg/user#TestCreateUser"],
            "traits": { "suite": ["pkg/user"] }
          }
        ]
      }
    },
    {
      "kind": "data",
      "uri": "file:testdata/users.csv",
      "version": "9ab1...",
      "payload": {
        "groups": [
          {
            "id": "testdata/users.csv#create",
            "name": "create",
            "source": { "uri": "file:testdata/users.csv", "format": "csv" },
            "columns": [{ "name": "role", "type": "string", "secret": false }],
            "rowCount": 3,
            "labels": { "env": "beta" }
          }
        ]
      }
    }
  ],
  "diagnostics": [],
  "stale": [],
  "meta": {}
}
```

**流式**（`hello.features` 含 `stream-analyze` 且请求 `stream: true`）：

1. 响应 `{ "analysisId": "an-1" }`；
2. 通知 `analyze.batch {analysisId, seq, units, diagnostics}`，宿主逐批应用；
3. 最终响应 `{ "analysisId": "an-1", "done": true, "count": 42 }`。

中途失败：丢弃整次分析，保留旧投影；不写半份数据。

**宿主校验**：

- `kind ∈ {case,data}`；`uri` 为 `file:` 相对路径或 `virtual:`（无 `..`）；`version` 1..64 字符；`payload` 为对象。
- `case.key` 全局唯一；`locator.uri` 必须在项目根内；`resultKeys` 必须是字符串数组。
- 非法即 `E_ENGINE_SCHEMA`，整批拒绝。

### 6.5 `rows`

```json
{ "groups": [{ "id": "testdata/users.csv#create", "offset": 0, "limit": 200 }] }
→
{
  "groups": {
    "testdata/users.csv#create": {
      "columns": [{ "name": "role", "type": "string", "secret": false }],
      "rows": [["admin"], ["viewer"], ["guest"]],
      "total": 3
    }
  }
}
```

- `limit` 默认 200，上限 1000；`offset` 从 0 开始。
- 未知 group 返回空 rows + `total: 0`。
- `virtual:` group 跳过文件路径校验。

### 6.6 `validate`

```json
{ "files": [{ "uri": "pkg/user_test.go", "text": "..." }], "level": "syntax" }
→ { "diagnostics": [{ "uri": "...", "line": 10, "column": 3, "severity": "error", "code": "GO_SYNTAX", "message": "..." }] }
```

- `level`: `syntax` / `collect` / `none`。内置 pytest 适配器只实现 `syntax`；请求 `collect` 时返回 error 诊断 `PY_VALIDATE_UNSUPPORTED`，不会静默降级。
- 宿主只应用诊断，不解释 code；创建/保存只按 `severity: error` 判断失败。

### 6.7 `doctor` / `shutdown`

- `doctor`：更深层依赖（浏览器、数据库、JUnit jar）；宿主 preflight 已覆盖工具链。
- `shutdown`：先回 `{ok:true}`，再退出；宿主超时后收进程树。

### 6.8 可选 Executor（P5）

`execution.mode: adapter` 时预留：

| 方法 | 参数 | 返回 | 事件 |
|---|---|---|---|
| `run.start` | `{runId,targets,caseKeys,filters,env,args,timeoutSec}` | `{runId,startedAt}` | `run.log` |
| `run.cancel` | `{runId}` | `{ok}` | `run.finished` |

不在 2.1 MVP 实现；命令模式覆盖大多数 CLI。

### 6.9 错误码

| 场景 | code |
|---|---|
| 清单/单位非法 | `E_ENGINE_SCHEMA` |
| 协议版本不符 | `E_ENGINE_PROTOCOL` |
| 适配器崩溃/超时 | `E_ENGINE_CRASH` / `E_ENGINE_TIMEOUT` |
| 未信任 | `E_UNTRUSTED` |
| 缺工具链 | `E_TOOLCHAIN` |
| 能力未声明 | `E_UNSUPPORTED` |
| 过滤器不支持 | `E_UNSUPPORTED_FILTER` |
| 路径越界 | `E_OUTSIDE_ROOT` |
| 结果解析失败 | `E_RESULTS` |

### 6.10 生命周期与信任

```text
project.open
  → 读 project.yaml
  → 解析引擎（项目清单 > 注册表 id > 无）
  → 校验 manifest（清单字段严格，未知字段拒绝；协议 JSON 的未知字段忽略）
  → 预检 runtime.tools（缺失 → E_TOOLCHAIN，不 spawn）
  → 计算 available（provides / execution / authoring）
  → workspace.open（不 spawn Analyzer）
       ├─ 首次需要 cases/data：信任检查
       │    ├─ 未信任：只读打开，空投影，UI 显示「信任并分析」
       │    └─ 已信任：spawn → hello（20s）→ analyze
       └─ run.start：命令模式不需要 Analyzer 信任
```

- **信任在 spawn 之前强制**；未信任绝不执行 Analyzer。
- `installed`：信任 manifest + analyzer 入口 + 可选 `integrity.files`；建议第三方提供 SHA256SUMS（入口 hash 不覆盖 import 的其他文件）。
- `project`：首次需要 Analyzer 时确认一次，记录项目根；同一会话内 hash 变化只警告；应用重启后重新确认。
- `executor`：独立信任 scope（P5）。
- `engine.enable(false)`：绑定解析后直接按“无引擎”处理（只读），不是加一条 warning。

---

## 7. 宿主模块划分

```text
desktop/sidecar/autotest_core/
├── protocol/            # NDJSON、JSON-RPC、版本协商、超时
├── engines/             # registry、manifest、trust、preflight
├── project/             # project.yaml、roots、open/init/validate
├── workspace/           # 打开、索引、watcher、plan、投影、增量
├── analysis/            # analyzer client、队列、units 校验、生命周期
├── execution/           # 命令解析、进程树、日志、Executor client（P5）
├── results/             # parsers/{junit,allure,ctrf}.py + join.py
├── ledger/              # 账本、保留、附件
├── files/               # stat/hash/read/list
├── editing/             # 读写、CAS、备份、草稿、自写抑制
├── git/                 # 宿主侧 git status（不再走引擎）
├── appdata.py           # format.json、归档重建
├── path_policy.py       # 读写边界
└── methods/             # RPC 方法注册
```

### 7.1 宿主 RPC v2

| 分组 | 方法 |
|---|---|
| project | `project.open` / `init` / `validate` / `info` / `recent` / `close` |
| workspace | `workspace.open` / `close` / `get` / `unit` / `rows` / `refresh` / `status` |
| run | `run.start` / `cancel` / `status` / `list` / `history` / `latest` / `import` / `attachment` |
| fs/edit | `fs.stat` / `fs.readText` / `fs.list` / `fs.writeText` / `cases.validate` / `cases.create` / `cases.templates` / `edit.undo` |
| git | `git.status` / `git.diff` |
| engine | `engine.list` / `register` / `unregister` / `enable` / `trust` / `info` / `doctor` / `logs` / `reload` |

`workspace.get` 返回**瘦投影**，并做**文件级去重**（一个 case unit 就是一个文件，重复的东西提到 unit 上）：

```json
{ "kind": "cases", "since": "v12" }
→ {
  "version": "v13",
  "available": true,
  "unchanged": false,
  "units": [
    { "uri": "pkg/user_test.go",
      "keyPrefix": "pkg/user.",
      "payload": { "cases": [
        { "key": "TestCreate" },
        { "key": "TestDelete", "title": "删除用户", "line": 12, "tags": ["slow"] }
      ] } }
  ]
}
```

去重规则（契约，读写两侧都要遵守）：

| 规则 | 说明 |
|---|---|
| `key` | 局部 key；完整 key = `keyPrefix + key`。前缀按「unit 内所有 key 的最长公共前缀，切在 `::` / `#` / `.` / `/` 边界上」计算，不足 8 字符则不下发前缀、`key` 为全 key |
| `keyPrefix` | 可缺省；缺省时 `key` 即完整 key |
| `title` | 缺省表示与 key 末段同名（`TestCreate`），读取方按叶子名回填；显式标题才下发 |
| `line` | 来自 `locator.line`，为 0 时省略；`locator.uri` 恒等于 unit `uri`，不下发 |
| `endLine` | 来自 `locator.endLine`，只有大于 `line` 时下发，用于完整函数范围 |
| `feature` / `story` / `severity` / `doc` | 来自同名 traits，非空时下发；页面筛选与搜索使用 |
| `skip` / `fixtures` | 来自 traits，非空时下发；跳过归因与详情使用 |
| `tags` | 来自 `traits.tags`，为空时省略；其余 traits 走 `workspace.unit` |

- case 投影不带 `resultKeys` / 完整 `traits` / `decorators` / `signature` / `defLine` 等源码细字段；`runTarget` 仅在与 key 不同时下发。源码与其余详情走 `workspace.unit`。
- data 投影不带参数行（行走 `workspace.data.rows`），group 的瘦形状只带页面读取的 `name/columns/rowCount/labels/issues/desc/form/bindings`：`id/source` 与默认值省略，`columns` 只保留 `name` 及非默认 `type`/`secret:true`，绑定省略空的可选字段；完整 group 走 `workspace.unit`。`labels` 是 group 级标签（目前只使用 `labels.env` 做环境筛选），不是逐行标签。
- `since` 命中返回 `unchanged: true`。
- 体积：2 万条用例（400 文件 × 50 条，标题与 key 末段同名）加入定义范围后约 **1.03MB**，仍低于 1MiB 验收线；每条都带独立标题时更大，属标题本身的信息量，需要时按文件分片。
- 事件：`workspace.changed {kind, uris}`、`workspace.build {domain,state}`、`run.log`、`run.finished`、`engine.status`。

### 7.2 关键算法

**bootstrap / 懒加载**：

- `workspace.open` 只登记 `available` 的 kind，不 spawn Analyzer；
- 首屏只请求 data（若 `provides` 含 data）；cases 在首次读取/切页时排队；
- 没有 data 的引擎返回 `{units: [], available: false}`，UI 显示“未提供”，不报错；
- `workspace.get` 首次触发该 kind 的 `analyze(all)`；此后按 watcher 增量。

**watcher**：

- 扩展名 = `language.extensions ∪ watch.extensions`；`ignore` 来自清单。
- 只监听项目根、结果目录、`.git`；永不整包监听引擎。
- 分频轮询：cases 800ms、data 1s、git 2s（可配）；大仓库先靠 ignore，原生 watcher 是后续优化。
- **运行期间忽略 `results.dir` 事件**；`run.finished` 后只导入一次；空闲时外部结果变化去抖 1s 导入一次。

**invalidation**：

- 命中 `globalInputs` → 该 kind `all`；
- `testPatterns` 新文件 → 文件级；
- testCase root 未识别扩展名 → `cases.all`；
- `analysis.schema` / analyzer hash 变化 → 缓存命名空间整体失效；
- unit 的 `inputs` 命中 → 对应 uri 级失效。

**analyze 队列**：

- 每 kind 单飞；文件批次合并（去抖 150~300ms，最多 500 路径）；
- 同 kind 的 `all` 取代尚未开始的 `files`；
- 一个 Analyzer 进程，FIFO + 当前页优先；
- `stale` 保留旧 unit 并安排一次重试；连续失败进入终止态，文件变化/手动刷新解除。

**run**：

```text
run.start
  → 解析目标（targets.mode file/case，default 兜底）
  → 检查 execution / preflight / trust(executor)
  → 构造 argv（占位符作用域替换）
  → 清理 results.dir（clean=run）
  → spawn（新进程组）→ run.log 流
  → 退出 → 解析 results → join cases → ledger.append
  → run.finished（含 counts / unmatched）
```

**账本**：`runs/<engineId>/<runId>.json` + `artifacts/`；运行中心只读账本，不读引擎目录。

### 7.3 路径、Windows 与 env

- 协议内路径：项目相对 POSIX；命令行 targets：相对 `execution.cwd` 的 OS 原生路径。
- Windows `.cmd` / `.bat`：按 `PATHEXT` 解析 `command[0]`；命中时用 `cmd.exe /d /s /c` 包装，参数走 Windows 引用；用户追加参数拒绝 `& | < > ^` 等元字符；`runtime.tools` 探针走同一套。
- env 合并顺序：宿主白名单（PATH / PYTHON* / JAVA_HOME / GO* / GIT* / 代理）→ `runtime.env` → `analysis.adapter.env` → `execution.env` → 运行时 `{env}` 选择的环境文件；`PATH` 只追加，不替换。

### 7.4 应用数据版本

- `appData/format.json` 写 `{schema: 2}`；不匹配时把 appData 重命名为 `appData.bak-<ts>` 并重建，不阻塞启动。
- 项目文件 v1：`E_SCHEMA_V2_REQUIRED`，UI 给“重建 `autotest.project.yaml`”动作；代码里不写迁移。
- CLI：`--reset-app-data`。

---

## 8. UI 扩展点

1. **L0 运行面板**：项目无引擎时可用；命令历史、argv 预览、结果目录、运行到账本；提供“在外部终端打开”逃生口。
2. **Case trait 注册表**：
   ```ts
   registerTrait("params", ParamsCell)
   registerTrait("owner", OwnerCell)
   ```
   新框架新增 trait 不改列表组件；未知 trait 走通用 key/value。
3. **Data view 注册表**：`tableView` 默认；`yamlView` 是内置视图（用 `source.ranges` 高亮），按 `source.format` 选择。
4. **运行中心**：只读账本；显示 `counts` 与 `catalogCount`、`unmatched`；`source=manual` 不显示用例树。
5. **诊断**：Analyzer `diagnostics` 直接映射编辑器标记，不区分语言。
6. **可用性裁剪**：`available` 为 false 的页面显示“该引擎未提供”，不报错。
7. **新建入口**：用例页「新建」按 `cases.templates` 渲染表单（模板下拉 / 根下拉 / 字段），提交走 `cases.create`；成功后重算 cases 并把列表范围切到新文件。没有模板时对话框只解释原因。

---

## 9. 扩展场景 walkthrough

| 场景 | 要做的事 | 不改什么 |
|---|---|---|
| 新语言（如 Rust） | 写 manifest（language/execution/analysis）+ Analyzer | 宿主 watcher/索引/账本/UI |
| 同语言新框架（如 Jest） | 复用 language，写 Analyzer + 结果格式（junit/ctrf） | 宿主 |
| 新结果格式 | 加一个 `results/parsers/*.py` + 规范化候选 | 引擎协议、UI |
| 新数据源（DB/CSV） | Analyzer 输出 `virtual:` data units + `rows` | 数据页通用表格 |
| Docker/远程执行 | `execution.mode: adapter` 实现 `run.start/cancel` | 账本、结果解析 |
| 新用例属性（owner/jira） | Case.traits 加字段 + UI trait 渲染器 | 宿主 schema |

---

## 10. 代码改动清单

### 新增

```text
autotest_core/protocol/{frames,version}.py
autotest_core/workspace/{service,roots,watcher,index,plan,projection}.py
autotest_core/analysis/{client,queue,units,lifecycle}.py
autotest_core/execution/{command,runner,platform}.py
autotest_core/results/{parsers/junit.py,parsers/allure.py,parsers/ctrf.py,join.py}
autotest_core/ledger/{store,retention}.py
autotest_core/appdata.py
desktop/sidecar/conformance/                 # 假适配器 + 金样 + 校验器
docs/engine-extensibility-v2.md              # 本文
```

### 替换

| 现有 | 改为 |
|---|---|
| `services/engines/protocol.py` | `analysis/client.py` + `protocol/version.py` |
| `services/engines/host.py` | `analysis/lifecycle.py` |
| `services/engines/units.py` | `analysis/units.py`（kind: case/data） |
| `services/engines/run.py` | `execution/runner.py` + `ledger` |
| `services/engines/results.py` | `results/parsers/*` + `results/join.py` |
| `services/semantic/{model,store}.py` | `workspace/index.py` + `workspace/plan.py` |
| `services/workspace.py` | 拆分到 `workspace/*` |
| `services/engines/manifest.py` v1 | v2 严格 schema |
| `services/engines/registry.py` v1 | v2；`enabled` 真正生效 |
| `services/engines/trust.py` | 分 installed/project/executor scope；spawn 前强制 |

### 删除

- `semantic.runs`、`semantic.git`、`junit` provider 与所有 `PROVIDERS` 常量；
- `engine.collect`、`engine.run`、`engine.cancel`、`engine.results`；
- `engine.templates` RPC、`native` 结果格式；
- `snapshot.*`、`catalog.*`、`data.*` 旧方法；
- 所有 `schemaVersion: 1` 迁移代码与兼容分支；
- 前端 `features/workspace` 里的 `semantic.*` 分支，改为 `workspace.get/unit`。

---

## 11. 实施阶段与验收

| 阶段 | 内容 | 关键验收 |
|---|---|---|
| **P0 契约**（约 3 天） | 合并本稿；JSON Schema；conformance 骨架 | 契约单测 + 假适配器 |
| **P1 L0/L1**（约 1.5 周） | 无引擎打开、命令运行、junit、join、账本、运行中心 | 任意仓库：跑 → 结果 → 按 key 关联 |
| **P2 Analyzer + Python**（约 2 周） | 懒启动、失效、globalInputs、analyze/validate | Python 项目与现版本对齐；改 Base 文件能重算 |
| **P3 通用 UI**（约 1.5 周） | 瘦投影、trait、可用性裁剪、unmatched | Go/Java 无 data 不报错 |
| **P4 Go/Java**（约 2~3 周） | 两个参考 Analyzer + conformance | 用例树/数、按用例运行、junit 关联 |
| **P5 数据/编辑新建**（约 2 周） | rows、dataView、create/模板、Executor | YAML 数据页回归；Go/Java 数据可选 |

**MVP 只做 P0~P4 的 cases 部分**：命令 + junit + 账本 + Analyzer cases/validate + 通用 watcher + 瘦投影。data / create / Executor 全部延后。

### 可测的验收清单

1. `hello` minor/字段不同 → 正常工作；major 不同 → `E_ENGINE_PROTOCOL`。
2. 新增 `FooTest.java` → 无需手动刷新出现在用例树。
3. 改 `BaseTest.java` → cases 全量重算一次。
4. `analysis.schema` +1 → 旧缓存不复用。
5. Go junit `classname/name` → 关联到 `key`；故意改名 → `unmatched=1`。
6. Java 参数化 `[1]` → 关联到对应 invocation，`matchedBy=alias`。
7. 运行期间结果目录变化 → 不循环；结束后只导入一次。
8. 无 data 能力引擎 → 数据页“未提供”，不报错，不启动 Analyzer。
9. 连续保存 10 个文件 → 合并为一次 `analyze(files)`。
10. 未信任 Analyzer → 进程未启动（查 pid/日志），UI 只读。
11. `workspace.get(cases)` 2 万条 → 传输 < 1MB（文件级去重后实测 0.72MB）；详情按需。
12. 旧 appData → 自动归档重建；旧 project.yaml → 明确报错 + 重建入口。
13. Windows `mvn.cmd` / `gradlew.bat` 能启动；参数含 `&` 被拒绝。

---

## 12. 明确删除的兼容层

- 不读 `schemaVersion: 1` 的 engine/project/registry/trust/ledger；
- 不接受 `protocol` major ≠ 2 的适配器；
- 不保留 `engine.collect` / `engine.templates` / `semantic.*` / `snapshot.*` 旧方法；
- 不迁移旧 `last-run`、`semantic-cache`、`group-meta` 缓存；
- 不保留 `.py`/YAML 的默认扩展名分支。

旧状态文件存在时：自动归档 appData；项目文件报 `E_SCHEMA_V2_REQUIRED`，提示重建。

---

## 13. 风险与取舍

| 风险 | 取舍 |
|---|---|
| 结果 join 启发式误配 | 默认按 key/alias；heuristic 只兜底并标记；`unmatched` 可见 |
| Windows `.cmd` 启动 | 统一 `PATHEXT` + `cmd /c` 包装；拒绝元字符 |
| 通用数据页丢掉 YAML 体验 | `yamlView` 作为内置视图保留；先做通用表格 |
| 命令模式覆盖不了复杂编排 | Executor 二级接口预留，P5 再实现 |
| 协议重写成本 | 无兼容负担；内置 Python Analyzer 直接按新契约重写 |
| 第三方适配器质量 | conformance + 金样 + `doctor` + 日志 |
| 大仓库轮询成本 | 分频 + ignore；原生 watcher 作为后续优化 |
| 信任 UX | installed 严格、project 会话级、command 不需要；只在一个地方弹 |
| 一次性删旧代码风险 | v2 模块并行建设，到 parity 再删；不对旧协议做运行时兼容 |

---

## 14. 附录

### A. 消息样例

```json
{"jsonrpc":"2.0","id":1,"method":"hello","params":{"protocol":{"major":2,"minor":1},"features":["stream-analyze"]}}
{"jsonrpc":"2.0","id":1,"result":{"protocol":{"major":2,"minor":1},"engine":{"id":"go-junit","version":"1.0.0"},"capabilities":["analyze","rows","validate"],"limits":{"maxAnalyzeMs":120000},"features":["stream-analyze"]}}

{"jsonrpc":"2.0","id":2,"method":"analyze","params":{"analysisId":"an-1","stream":true,"mode":"all","files":[],"hashes":{},"roots":[{"id":"cases","kind":"testCase","path":"pkg"}],"options":{"projectRoot":"E:/repo"}}}
{"jsonrpc":"2.0","method":"analyze.batch","params":{"analysisId":"an-1","seq":1,"units":[{"kind":"case","uri":"pkg/user_test.go","version":"abc123","payload":{"cases":[{"key":"pkg/user.TestCreateUser","title":"TestCreateUser","locator":{"uri":"pkg/user_test.go","line":42},"resultKeys":["junit:pkg/user#TestCreateUser"],"traits":{"suite":["pkg/user"]}}]}}]}}
{"jsonrpc":"2.0","id":2,"result":{"analysisId":"an-1","done":true,"count":1}}
```

### B. Go Analyzer 骨架

```go
func main() {
    s := bufio.NewScanner(os.Stdin)
    s.Buffer(make([]byte, 64*1024), 32*1024*1024)
    out := json.NewEncoder(os.Stdout)
    for s.Scan() {
        var req struct{ ID int `json:"id"`; Method string `json:"method"`; Params json.RawMessage `json:"params"` }
        json.Unmarshal(s.Bytes(), &req)
        switch req.Method {
        case "hello":
            out.Encode(resp(req.ID, map[string]any{
                "protocol": map[string]int{"major": 2, "minor": 1},
                "engine": map[string]string{"id": "go-junit", "version": "1.0.0"},
                "capabilities": []string{"analyze", "validate"},
            }))
        case "analyze":
            out.Encode(resp(req.ID, analyzeGo(req.Params)))  // go list + go/parser + go/ast
        case "validate":
            out.Encode(resp(req.ID, validateGo(req.Params))) // go/parser.ParseFile
        case "shutdown":
            out.Encode(resp(req.ID, map[string]any{"ok": true})); return
        }
    }
}
```

要点：`go list -json ./...` 找测试文件；`go/parser` + `ast.Inspect` 找 `func TestXxx`；`fset.Position` 给行号；`resultKeys` 用 `junit:<package>#<TestName>`；subtest 只在字面量 `t.Run("x", ...)` 时可静态提取，否则交给运行结果聚合。

### C. Java Analyzer 骨架

```java
LauncherDiscoveryRequest req = LauncherDiscoveryRequestBuilder.request()
    .selectors(selectClasspathRoots(Set.of(Paths.get("target/test-classes"))))
    .build();
TestPlan plan = LauncherFactory.create().discover(req);
for (TestIdentifier id : plan.getRoots()) { /* 递归 */ }
// key = id.getUniqueId(); title = id.getDisplayName(); tags = id.getTags();
// source = id.getSource() -> MethodSource / ClassSource；行号需解析 .java 源
// resultKeys = ["junit:<classname>#<name>", "allure:<fullName>"]
```

运行结果用 `SummaryGeneratingListener` + `LegacyXmlReportGeneratingListener` 写 junit XML，交给宿主解析；参数化 invocation 的 `name` 形如 `testCreate(int)[1]`，规范化规则在 reference analyzer 里固化。

### D. Conformance 清单

- `hello` 协议 major/minor、features、capabilities、limits；
- `analyze(all)` 单位结构、`case.key` 唯一、`resultKeys` 合法；
- `analyze(files)` 只返回变更文件或 `stale`；
- 流式 batch 的顺序与最终 `done`；
- `rows` 分页、未知 group、`virtual:` URI；
- `validate` 诊断结构；
- 超时、崩溃、非 JSON stdout；
- `shutdown` 后进程退出；
- Windows `.cmd` 包装。
