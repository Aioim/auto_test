# v2 方案评审与 v2.1 修订建议（已并入主文档）

> 对象：[engine-extensibility-v2.md](engine-extensibility-v2.md)
> 状态：**已合并**。主文档 v2.1 已吸收本文的 P0/P1 结论；本文保留为评审记录，不再单独作为实施依据。
> 以下为评审原文，保留问题分析与理由；实施以主文档 v2.1 为准。
> 结论：方向成立，但 v2 初稿有 5 个契约漏洞会让 Go/Java 的“用例状态/计数/增量”返工；另有 8 项可以优化，4 块应直接砍掉或延后。

---

## 0. 总评

| 维度 | 评价 | 说明 |
|---|---|---|
| 方向 | ✅ | 执行/语义分离、命令优先、账本单一事实源，都是对的 |
| 可扩展性 | ⚠️ | 语言画像、结果解析器、trait 注册表够用；但协议没有演进机制 |
| 数据闭环 | ❌ | 结果文件 → 用例 key 的关联没有定义，逐用例状态无法落地 |
| 增量正确性 | ❌ | 共享输入/新文件/分析器语义变更都没有失效规则 |
| 范围 | ⚠️ | 协议 + 模板 + 执行器 + 数据 + 创建一起做，MVP 太重 |
| 迁移风险 | ⚠️ | P0 就删旧代码过于激进；应先并行建设、到 parity 再删 |

**最关键的三个洞：结果关联、协议演进、失效模型。** 其余问题都可以靠裁剪范围解决。

---

## 1. P0：开工前必须补的契约

### 1.1 结果与用例的关联契约缺失（最高优先）

**问题**：`Run.cases[]` 有 `key`，但 junit/allure/ctrf 解析出来的条目没有宿主认可的 `key`。junit 只有 `classname` / `name`，allure 只有 `fullName`，ctrf 只有 `name`。没有映射规则，就无法把“这次运行的失败”关联到用例树里的某一行，`lastRun`、按用例筛失败、用例级计数全部落空。

**现状代码的隐含做法**：Python 引擎把 pytest nodeid 写进 Allure 的 `fullName`，宿主再按 nodeid 关联。这套“约定”没有写进契约，换语言就断。

**修订**：

1. `Case` 增加 `resultKeys: string[]`，由 Analyzer 输出，作为该用例在结果文件中的候选标识：
   ```json
   {
     "key": "com.acme.UserTest#testCreate",
     "resultKeys": [
       "junit:com.acme.UserTest#testCreate",
       "junit:com.acme.UserTest#testCreate(int)[1]",
       "allure:com.acme.UserTest.testCreate"
     ]
   }
   ```
2. 结果解析器为每个结果条目产出 `resultKeys` 候选（同一套规范化字符串）：
   - junit：`junit:<classname>#<name>`
   - allure：`allure:<fullName>`
   - ctrf：`ctrf:<suite>#<name>`
3. 宿主 `results/join.py` 按固定顺序匹配：
   1. `case.key` 与解析 key 完全相等；
   2. `case.resultKeys` 与解析候选求交集；
   3. 同一 `uri` + 规范化标题（去参数、去空格、小写）作为**启发式**匹配，标记 `matchedBy: "heuristic"`；
   4. 仍不匹配 → 计入 `run.unmatched`，UI 显示“未关联 N 条”，不伪造关联。
4. `Run.cases[]` 增加 `matchedBy: "key" | "alias" | "heuristic" | "none"`。
5. 清单可选 `results.join: ["key","resultKeys","title"]`，默认按上述顺序；引擎可关掉启发式。

**验收**：

- Go：`gotestsum` junit 的 `classname=pkg`、`name=TestX` 能关联到 `key=pkg.TestX`；
- Java：Surefire 的 `classname` + `name`（含 `[1]` 参数化后缀）能关联到 Launcher 的 invocation；
- 故意改一个 `name`：关联失败，`unmatched=1`，不出现“假通过”。

**成本**：1~2 天（契约 + join + 两端测试）。**不做的话，Go/Java 的“用例数/状态”只能到 run 级，到不了 case 级。**

---

### 1.2 协议没有演进机制

**问题**：现稿 `protocol: 2` 是硬整数。未来加一个可选字段/方法就要升 3，所有适配器同时失效；这与“方便后期扩展”直接冲突。

**修订**：

1. 协议版本改为 `{major, minor}`，清单写字符串：
   ```yaml
   protocol: "2.1"
   ```
2. `hello` 请求/响应都带对象与 features：
   ```json
   {"method":"hello","params":{"protocol":{"major":2,"minor":1},
    "features":["stream-analyze","rows-pagination"]}}
   ```
3. 规则：
   - `major` 不同 → `E_ENGINE_PROTOCOL`；
   - `minor` 取双方较小值，**只增不改**；
   - `features` 取交集，未识别 feature 忽略；
   - 未知 JSON 字段**忽略**（前向兼容）；未知方法仍报 `-32601`。
4. 清单 `analysis.schema` 单独版本化（见 1.3），不要和协议版本混用。

**验收**：宿主加一个可选字段、适配器不认识 → 正常工作；适配器加字段、宿主不认识 → 正常工作；只有 major 不同才拒绝。

**成本**：0.5~1 天。**这是后期扩展的保险丝。**

---

### 1.3 失效模型不完整

**问题**：现稿只有 unit 的 `inputs`，只能覆盖“已经有 unit 的文件”。以下场景会漏算或算错：

- 改 `BaseTest.java` / `conftest.py` / `go.mod` / 测试配置 → 用例树不变；
- 新增一个测试文件 → 没有 unit 可失效，不知道要收集；
- Analyzer 升级后输出语义变了，但文件内容没变 → 旧 unit 被当成新结果复用。

**修订**：

1. 清单增加：
   ```yaml
   analysis:
     schema: 1                 # unit payload 语义版本；适配器改语义必须 +1
     globalInputs:             # 命中即该 kind 全量重算
       - "**/conftest.py"
       - "**/BaseTest.java"
       - "**/go.mod"
       - "**/pyproject.toml"
   ```
2. 宿主缓存命名空间 = `engine.id + analyzer 入口 hash + analysis.schema + unit.version`。Analyzer 升级或 schema 升级时，旧 unit 自动失效，不依赖适配器自觉。
3. 文件事件分三类：
   - 命中 `testPatterns` 的新文件 → 文件级 analyze；
   - 命中 `globalInputs` → 该 kind `all`；
   - 其他文件（code root）→ 该 root 的 cases `all`（宁可全量，不可漏算）。
4. `version` 只表示“该 uri 的内容版本”；**语义版本由 analysis.schema 承担**，两者不要混。

**验收**：改 BaseTest → 用例树重算；新增 `FooTest.java` → 自动出现；Analyzer 升 schema → 全量重算一次。

**成本**：1 天。**不做的话，Go/Java 的监听会“看起来能用，实际漏更新”。**

---

### 1.4 bootstrap / 懒加载 / 能力裁剪

**问题**：现稿沿用了 `data` 作为首屏 bootstrap 的假设。Go/Java 很可能不提供 `data`，一打开就 `E_UNSUPPORTED` 或空 analyze，用户看到错误而不是“该引擎无数据页”。

**修订**：

1. `workspace.open` 返回 `available: {cases: bool, data: bool, run: bool, edit: bool}`，由 `analysis.provides` / `execution` / `authoring` 推导。
2. bootstrap 只请求 `available=true` 的 kind；没有 data 就返回 `{units:[], available:false}`，UI 显示“该引擎未提供数据”，不报错。
3. **Analyzer 懒启动**：`workspace.open` 不 spawn，第一次 `workspace.get(cases/data)` 或 `run.start` 才 spawn；`hello` 在首次使用时完成。
4. 分析队列：
   - 每 kind 单飞（single-flight）；
   - 文件批次合并（去抖 150~300ms，最多 500 个路径）；
   - 同一 kind 的 `all` 计划**取代**尚未开始的 `files` 计划，避免全量后又跑一遍增量；
   - 不同 kind 可排队，但只有一个 Analyzer 进程，按 FIFO + 优先级（用户当前页 > 后台）。

**验收**：无 data 的 Go 引擎打开不报错；切换到用例页才启动 Analyzer；连续保存 10 个文件只触发一次合并 analyze。

**成本**：1~2 天。**不做的话，L2 的首屏体验会退化。**

---

### 1.5 `execution` 模板 DSL 过重

**问题**：现稿的 `{targets}` / `{target}` / `targetArgv` / `targetJoin` / `defaultTargets` / `{markers}` / `{keyword}` 混在一起，占位符作用域不清，校验和文档都会越来越难。它正在变成一门小语言。

**修订**：改成**分组 + 作用域**的结构，占位符只在各自组内生效：

```yaml
execution:
  mode: command
  cwd: "."
  argv: ["mvn", "-q", "test"]

  targets:
    mode: case                  # file | case
    argv: ["-Dtest={targets}"]  # 只允许 {target} / {targets}
    join: ","
    default: []

  filters:
    tag:  ["-Dgroups={value}"]  # 只允许 {value}
    name: ["-Dtest={value}"]

  env:
    argv: ["--env", "{value}"]  # 只允许 {value}

  results:
    format: "junit"
    dir: "target/surefire-reports"
    clean: "run"
```

规则：

- `argv` 只允许 `{resultsDir}` / `{projectRoot}`；其他占位符出现即清单校验失败。
- `targets.argv` 只允许 `{target}` / `{targets}`；`{target}` 按目标重复整组，`{targets}` 用 `join` 合并为单元素。
- `filters.*` / `env.argv` 只允许 `{value}`；UI 只展示清单声明过的过滤器。
- 未声明的过滤器被请求 → `E_UNSUPPORTED_FILTER`。

这比自由模板更好校验，也避免“某个占位符在某个位置偶发不生效”。

**成本**：1 天（schema + 校验 + 示例）。**收益是后面加语言时不再改模板解析器。**

---

## 2. P1：应优化，不阻塞开工

### 2.1 DataGroup：虚拟 URI、源范围、分页

- 允许 `uri: "virtual:db.users"` / `"virtual:inline/case-1"`，宿主只校验 `virtual:` 前缀，不做路径解析。
- `source.ranges`（`{startLine,endLine}`）让 YAML/源码视图能高亮 group；
- `rows` 增加 `offset/limit`（默认 200，上限 1000），返回 `{rows,total}`；
- `labels.env` 作为环境过滤的唯一来源（不再需要 `dataMeta` / `group-meta.yaml`）；
- `columns[].type` 参与 UI 对齐与排序，未知类型按字符串。

### 2.2 analyze 的 payload 规模

- 单行 NDJSON 装 2 万条用例会到 5~10MB；需要上限与流式：
  - `hello.features` 增加 `"stream-analyze"`；
  - `analyze` 支持 `stream: true`：适配器先回 `{analysisId}`，随后发 `analyze.batch` 通知（`{analysisId,seq,units}`），最后回 `{done:true,count}`；
  - 宿主逐批应用；中途失败丢弃整次分析，保留旧投影；
  - 不支持流式时，宿主对单次响应设 32MB/1 万 unit 上限，超限转 `files` 分批。
- 这条不放进 MVP 也行，但**契约里要预留 feature 名**，否则以后加会破坏协议。

### 2.3 信任策略要分场景

现稿统一“hash 变了就 untrusted”，对 `kind: project`（用户自己改框架）会产生“每改一行就重新信任”的噪音。

- `installed`：manifest + analyzer 入口 + 可选 `integrity.files`；建议第三方引擎强制 `integrity.files`，否则只信任入口脚本，import 的其他文件不受保护（要在 UI 明说）。
- `project`：首次需要 Analyzer 时确认一次，记录项目根；**同一次会话内** hash 变化只警告，不阻断；应用重启后重新确认一次。不要“打开项目即自动信任”，否则等于打开仓库就执行未知代码。
- `executor`：单独 scope；命令模式不需要。
- 未信任时：Analyzer 绝不 spawn；项目只读打开；`run` 仍可用（命令模式）。

### 2.4 watcher：结果目录回环与性能

- 运行期间忽略 `results.dir` 的文件事件；`run.finished` 后**只导入一次**。
- 空闲时结果目录变化（外部运行）→ 去抖 1s 后导入一次，不触发 cases 重算。
- 大仓库轮询成本：按 root 分频（cases 800ms / data 1s / git 2s），`watch.ignore` 必须生效；原生 watcher 作为后续优化，不进 MVP。

### 2.5 `workspace.get` 的传输量

- 返回**瘦投影**：`case` 只带 `key/title/uri/line/traits`，`data` 只带 `id/name/source/columns/rowCount/labels/issues`；
- 详情走 `workspace.unit {kind,uri}` 或 `workspace.rows`；
- 2 万条用例的投影应控制在 1MB 内，和现在的瘦投影目标一致。

### 2.6 删掉 `templates` RPC 和 `native` 格式

- 模板本来就是引擎包里的静态文件：`authoring.create[].template` 指向它，宿主读取 + 渲染 `fields` 即可，不需要 Analyzer 方法。
- `native` 格式容易变成私有协议；统一用 `junit` / `allure` / `ctrf`。确实需要自定义时，用 `ctrf` 扩展字段，不新增 format。
- 协议方法从 7 个降到 6 个：`hello / analyze / rows / validate / doctor / shutdown`。

### 2.7 应用数据版本与“无兼容”的落地方式

- `appData/format.json` 写 `{schema: 2}`；不匹配时把整个 appData 重命名为 `appData.bak-<ts>` 并重建，**不阻塞启动**。
- 项目文件 v1：报 `E_SCHEMA_V2_REQUIRED`，UI 给“重建 `autotest.project.yaml`”动作；不在代码里写迁移。
- CLI 加 `--reset-app-data`，便于测试和排障。

### 2.8 状态与计数口径

- 统一状态枚举：`passed / failed / skipped / broken / error / unknown`。
- `run.counts.total` = 结果文件里的用例数；`catalogCount` = 收集到的用例数；UI 分开显示（“本次运行 42 / 已收集 45”），不再混为一个“用例数”。
- `unmatched` 单独计数，不计入 `passed`。

### 2.9 路径与 Windows 启动

两个容易在真实仓库里翻车的点：

1. **路径表示**：
   - 协议内（`uri` / `locator` / `files`）统一 POSIX 相对路径；
   - 传给命令行的 `targets` 用**相对 `execution.cwd` 的 OS 原生路径**，避免 `go test` 把 `E:/repo/pkg` 当包名、pytest 在 Windows 上混用分隔符。
2. **`.cmd` / `.bat` 启动**：`mvn`、`gradlew`、`npm` 在 Windows 上是 `.cmd`，`CreateProcess` 不能直接执行。宿主需要：
   - 用 `PATHEXT` 解析 `command[0]`；
   - 命中 `.cmd` / `.bat` 时显式包一层 `cmd.exe /d /s /c`，并对参数做 Windows 命令行引用；
   - 用户追加参数拒绝 `& | < > ^` 等 cmd 元字符，或统一走 `list2cmdline` 转义；
   - `runtime.tools` 的探针命令（`mvn -version`）走同一套解析。

这一条不写进契约，Windows 上第一个 `mvn` 就会失败。

### 2.10 环境变量合并顺序

固定为：宿主白名单（PATH / PYTHON* / JAVA_HOME / GO* / GIT* / 代理）→ `runtime.env` → `execution.env` → 运行时 `{env}` 选择的环境文件。清单不能覆盖宿主安全相关变量（如 `PATH` 只能追加，不能替换）。

---

## 3. P2：应砍掉或延后的范围

| 项 | 处理 | 理由 |
|---|---|---|
| `execution.mode: adapter`（Executor） | 延后到 P5 | 命令模板覆盖 90% CLI；Docker/远程是少数 |
| `rows` / 数据组 | 延后到 P5 | Go/Java 先只做 cases；数据页保留 Python 现有实现 |
| `create` / 模板 | 延后到 P5 | 编辑先只做“改已有文件”，新建用例不是首屏需求 |
| `native` 结果格式 | 删除 | 统一 junit/allure/ctrf |
| 多引擎 / 插件市场 / 签名 | 不做 | 单机单用户，收益低 |
| PTY 终端 | 可选 | L0 先做非交互命令；“在外部终端打开”作为逃生口 |
| 通用 facet UI | 不做 | 固定 case/data + traits 足够，避免 UI 过度抽象 |

**MVP 只做**：命令运行 + junit 解析 + 账本 + Analyzer 的 `cases/validate` + 通用 watcher + 瘦投影。数据、编辑新建、执行器后续再加。

---

## 4. 修订后的 v2.1 契约摘要

### 4.1 Case

```json
{
  "key": "com.acme.UserTest#testCreate",
  "title": "testCreate",
  "locator": { "uri": "src/test/java/com/acme/UserTest.java", "line": 42, "endLine": 60 },
  "resultKeys": ["junit:com.acme.UserTest#testCreate", "allure:com.acme.UserTest.testCreate"],
  "runTarget": "com.acme.UserTest#testCreate",
  "traits": { "suite": ["com.acme"], "tags": ["smoke"], "params": [], "dataRefs": [], "skip": null }
}
```

### 4.2 Analyze

```json
// hello
{"protocol":{"major":2,"minor":1},"features":["stream-analyze"]}
// analyze
{"mode":"all","roots":[...],"options":{"projectRoot":"..."}}
// response（非流式）
{"units":[...],"diagnostics":[],"stale":[],"meta":{}}
// 流式
{"analysisId":"a1"}  → 通知 analyze.batch {analysisId,seq,units} → {"analysisId":"a1","done":true,"count":42}
```

### 4.3 Execution

见 1.5 的分组结构。

### 4.4 清单增量

```yaml
protocol: "2.1"
analysis:
  schema: 1
  provides: ["cases"]          # Go/Java 第一版不带 data
  globalInputs: ["**/BaseTest.java", "**/go.mod"]
execution:
  targets: { mode: case, argv: ["-Dtest={targets}"], join: ",", default: [] }
  filters:
    tag: ["-Dgroups={value}"]
results:
  join: ["key","resultKeys","title"]
```

---

## 5. 修订后的实施顺序

| 阶段 | 内容 | 关键验收 |
|---|---|---|
| **P0 契约**（3 天） | 合并本文 P0；写 JSON Schema；conformance 骨架 | 契约单测 + 假适配器 |
| **P1 L0/L1**（1.5 周） | 无引擎打开、命令运行、junit、join、账本、运行中心 | 任意仓库：跑 → 结果 → 按 key 关联 |
| **P2 Analyzer + Python**（2 周） | 懒启动、失效、globalInputs、analyze/validate | Python 项目与现版本对齐；改 Base 文件能重算 |
| **P3 通用 UI**（1.5 周） | 瘦投影、trait、可用性裁剪、unmatched 展示 | Go/Java 无 data 不报错 |
| **P4 Go/Java**（2~3 周） | 两个参考 Analyzer + conformance | 用例树/数、按用例运行、junit 关联 |
| **P5 数据/编辑新建**（2 周） | rows、dataView、create/templates | YAML 数据页回归；Go/Java 数据可选 |

总计约 9~12 周；P1 完成即可解决“跑测试还要引擎”的核心问题。

---

## 6. 可测的验收清单

1. `hello` minor 不同、字段未知 → 正常工作；major 不同 → `E_ENGINE_PROTOCOL`。
2. 新增 `FooTest.java` → 无需手动刷新出现在用例树。
3. 改 `BaseTest.java` → cases 全量重算一次。
4. Analyzer `analysis.schema` +1 → 旧缓存不复用。
5. Go junit 的 `classname/name` → 关联到 `key`；故意改名 → `unmatched=1`。
6. Java 参数化 `[1]` → 关联到对应 invocation；关联方式标 `alias`。
7. 运行期间结果目录变化 → 不触发循环；结束后只导入一次。
8. 无 data 能力的引擎 → 数据页显示“未提供”，不报错，不启动 Analyzer。
9. 连续保存 10 个文件 → 合并为一次 `analyze(files)`。
10. 未信任 Analyzer → 进程未启动（检查 pid/日志），UI 只读。
11. `workspace.get(cases)` 2 万条 → 传输 < 1MB；详情按需。
12. 旧 appData → 自动归档重建；旧 project.yaml → 明确报错 + 重建入口。
13. Windows 上 `mvn.cmd` / `gradlew.bat` 能启动；参数含 `&` 被拒绝。

---

## 7. 不建议做的“优化”

- **通用 facet/插件 UI**：收益低、抽象成本高；固定 case/data + traits 足够。
- **多引擎同项目**：实例模型、结果归属、UI 切换都会翻倍；单引擎已经够。
- **插件市场/签名/沙箱**：单机单用户，保持“显式信任 + 同权限”并写清楚。
- **自研结果格式**：junit/ctrf 已覆盖跨语言，私有格式只会增加适配器负担。
- **为每个语言写宿主分支**：这正是 v2 要消灭的。

---

## 8. 待决问题

1. **Go subtest**：静态收集只能拿字面量 `t.Run`；动态子测试是否要从运行结果“补”成虚拟 Case？建议：第一版不补，运行结果按父测试聚合，避免用例树抖动。
2. **Java 参数化命名**：Surefire XML 的 `name` 与 JUnit UniqueId 不完全一致；`resultKeys` 需要一套规范化规则（去空格、统一 `[n]` 后缀）。建议在 reference analyzer 里固化。
3. **数据页产品取舍**：Python 的 YAML group 视图是保留为 `yamlView`，还是所有语言统一通用表格？建议保留 `yamlView` 作为内置视图，但不再作为唯一模型。
4. **项目内引擎的信任 UX**：一次确认、会话内不重复弹窗，是否可接受？建议是。
5. **原生文件监听**：达到多大仓库量才值得把 watcher 移到 Rust？建议先按分频轮询，超过 5 万文件再评估。

---

## 9. 一句话

v2 的“执行/语义分离”是对的；但在开工前必须补上**结果 join、协议 minor/feature、失效模型**这三块契约，否则 Go/Java 接进来仍然只能“跑”，不能“看”。同时把 Executor、data rows、create/templates 从 MVP 里砍掉，先让“任意仓库能跑、能看结果、Python 能看用例”闭环，再逐语言加 Analyzer。
