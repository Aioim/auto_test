# V5 工作区与测试执行统一方案

> 状态：完整目标方案（第三稿，破坏式改造）
>
> 定位：在 [V4 目录即运行单元](v4-directory-runner.md) 的运行底座上，保留现有用例管理、测试数据、编辑器、Git、
> 运行中心等语义能力；把原来的“项目 + 根清单 + 引擎绑定”替换为
> **工作区 → 组件 → 测试作用域 → 执行配置**。
>
> 本文是目标态规范，不考虑历史兼容：旧的 `projects.json`、`.autotest/autotest.project.yaml`、
> 引擎清单、引擎注册表、信任记录、引擎包目录和 Python sidecar 均不再读取或运行。

## 0. 决策摘要

1. **用户只输入一个目录（工作区）。** 系统通过 `.git`、各类清单/构建文件、测试框架配置和测试文件，
   自动识别组件、测试作用域、测试项目/业务代码以及前端/后端等属性。识别结果带证据和置信度，
   是派生结果，不是只能接受的最终结论。
2. **执行参数和测试路径以项目自己的配置为准。** 应用不重新实现 pytest/Playwright/Vitest 等的配置合并规则；
   每个 runner 用框架原生方式解析有效配置。应用只保存解析摘要、来源链和本机状态。
3. **默认运行直接让框架读取自己的配置。** 应用不能把解析出来的参数重新拼成一条命令行再运行；
   它只追加宿主插件、目标/filter 等本次运行的增量参数。
4. **执行与语义分离。** 没有语义分析也能运行；分析失败不阻塞运行。用例/数据的静态索引与动态收集分开。
5. **执行状态按 V4 的约定存放。** 运行结果、缓存、pyc、撤销快照、草稿和历史都放在应用数据目录；
   不向项目写 `.autotest`、缓存或结果目录。
6. **不再存在“引擎”这个项目级实体。** 内置 runner/analyzer 是应用代码，没有引擎根、清单、注册表、信任、
   引擎绑定、profile 或自动绑定。
7. **解析与运行共享运行时。** 同一个组件/语言解析出的解释器用于分析、收集和运行；运行时缺失或项目
   venv 存在但缺依赖时失败关闭，不静默退回另一个环境。
8. **一次运行只有一条规范 Run 记录。** 事件流是主输入，JUnit 是有限降级输入；运行中心读取规范记录。
   xdist/并行、自定义 pytest 插件、取消、超时和崩溃恢复是运行契约的一部分。
9. **首期内置可运行适配器只有 pytest。** 扫描和标签可以识别前端/后端及多种测试框架，但未实现适配器的框架
   只能标记为“已识别，暂不支持运行/用例管理”；不能假装已经支持。

## 1. 目标、非目标与不变式

### 1.1 目标

- 用户输入一个仓库/项目目录后，得到可浏览的组件地图：哪些是业务代码，哪些是测试项目/测试框架，
  各自是前端、后端、桌面端、移动端还是共享库，使用什么语言和框架。
- 从项目配置中解析有效测试路径、测试参数、运行变体和运行入口，避免用户在应用里重复填写。
- 保留用例管理、测试数据、源码编辑器、撤销/草稿、Git 状态/diff、运行中心、历史、筛选、日志、附件、
  模板和诊断。
- 支持 Python pytest 测试的完整语义与执行；为其他语言/框架保留显式扩展点。
- 在大型 / 多语言 / monorepo / 子模块 / 只读目录下保持边界清晰、可取消、可恢复。

### 1.2 非目标

- 不做多用户、云端同步、远程执行。
- 不做安全沙箱：运行测试或解析框架配置仍会执行项目代码，必须由用户显式触发。
- 不承诺项目测试代码或第三方 pytest 插件不会在项目里产生自己的产物；只保证宿主自己的状态不写项目。
- 不在通用配置解析器里模拟所有框架语法；不解析任意 shell 包装脚本的业务语义。
- 不做第三方 runner 的在线安装/信任市场；首期 runner 是内置代码。

### 1.3 不变式

| 编号 | 不变式 |
|---|---|
| I1 | 扫描只读：读取文件、清单、配置和 VCS 元数据，不执行项目代码、不运行包管理器脚本、不导入项目模块。 |
| I2 | 项目测试配置是执行事实源；应用解析结果只是索引/展示缓存，不反向成为第二套配置。 |
| I3 | 默认运行使用框架原生入口，不重新生成完整参数集；应用只追加适配器与本次选择的增量参数。 |
| I4 | 运行不依赖语义分析成功；语义分析失败只影响用例/数据页和运行关联质量。 |
| I5 | 组件/作用域的写权限由明确策略决定，不因自动标签而获得；默认业务代码只读、测试根可编辑。 |
| I6 | 解释器/Node 等按组件和语言解析，失败关闭；分析、收集、运行共用同一运行时。 |
| I7 | 一次运行只写一个规范 Run 记录；事件/JUnit 是输入，账本视图从规范记录派生。 |
| I8 | 所有机器状态在应用数据目录；项目内不生成宿主文件。可提交的 `autotest.toml` 只由用户显式创建/修改。 |

## 2. 领域模型

### 2.1 实体

| 实体 | 含义 | 存放 |
|---|---|---|
| **Workspace 工作区** | 用户添加的目录，是扫描范围和状态根；可能包含多个仓库/子模块 | 应用数据 `workspaces.json`/工作区状态 |
| **Component 组件** | 有独立清单/构建/运行/依赖边界的代码单元；例如一个前端应用、一个后端服务、一个 Python 包、一个自动化测试项目 | 扫描派生并持久化稳定 ID 的模型 |
| **TestScope 测试作用域** | 一个框架配置根及其测试目标，是语义分析和运行单元；属于某个组件 | 组件模型内，带稳定 ID |
| **ExecutionProfile 执行配置** | 由 runner 配置解析出的执行变体，例如默认配置、Playwright project、Vitest workspace project、项目声明的 env | 解析缓存，不单独持久化为配置 |
| **RunTarget 运行目标** | 本次运行选中的子目录/文件/nodeid，或空（使用框架默认 test paths） | 运行参数，可为空 |
| **RuntimeChoice 运行时选择** | 某个组件+语言使用的解释器/Node/工具链，及自动/显式来源 | 应用数据，机器本地 |
| **Run 运行** | 一次规范运行记录及附件 | 应用数据 |
| **autotest.toml** | 可选的、用户维护的项目级覆盖配置（标签纠正、语义根、运行变体、外部路径授权等） | 项目仓库根，用户显式创建/提交 |

```text
Workspace（用户输入目录）
  └─ Component（业务/测试项目/测试框架/共享/基础设施/容器）
       ├─ TestScope（runner + 配置根；可多个）
       │    ├─ ExecutionProfile（框架解析出的变体）
       │    └─ RunTarget（本次运行选择）
       └─ RuntimeChoice（按语言解析）
```

### 2.2 组件角色（role）

| role | 判定含义 |
|---|---|
| `business` | 有生产入口/运行时/应用或服务依赖的业务代码；含测试不算测试项目 |
| `test-project` | 独立测试/自动化项目：以测试框架配置与测试代码为主，缺少生产运行时 |
| `test-framework` | 对外提供测试/断言/夹具/报告能力的框架或库，自身可有单测 |
| `shared` | 跨应用共享的库、类型包、组件库等 |
| `infra` | 部署、构建工具、CI、脚本等基础设施 |
| `container` | monorepo 根或纯聚合目录，不直接代表可运行应用 |
| `unknown` | 证据不足或冲突 |

### 2.3 端类型（sides，可多值）

`frontend` / `backend` / `desktop` / `mobile` / `fullstack` / `shared` / `unknown`。

- 业务组件的 `sides` 描述其实现/交付端。
- 测试项目的 `sides` 描述**被测对象**，不是测试代码语言。例如 Python + Playwright 测试前端时，
  language=Python，sides 可以是 frontend 或 fullstack。
- 语言、框架、端类型可多值；不能把 Tauri/Electron/fullstack 项目硬塞进“前端”或“后端”一个值。

### 2.4 作用域、分组和归属

- 组件可以嵌套（例如 monorepo 的包），但只有真实清单/构建边界产生子组件；不允许用户任意指定一个子目录就生成重复组件。
- 组件归属文件按最近组件边界确定；测试作用域归属于其 runner 配置根最近的组件，测试文件可以在该组件内部或解析出的配置路径下。
- 同一个组件可以有多个测试作用域（例如 pytest 单测 + pytest E2E、Vitest + Playwright）。
- 运行/历史/缓存按 `scopeId` 隔离；组件只聚合 UI 展示和环境选择。
- 业务组件内的测试只产生“内嵌测试作用域”，不改变业务组件 role。

## 3. 工作区发现与分类

### 3.1 添加工作区

1. 用户选择一个目录。目录必须是可读目录；规范化后作为扫描根。
2. 向上/向下发现 Git 信息：`.git` 目录、`.git` 文件（worktree）、嵌套仓库、submodule。Git 根在所选目录之上时，
   默认不静默扩大扫描范围，而是提示“按当前目录扫描 / 扩展到 Git 根”。
3. 后台扫描，支持进度、取消和超时；结果可重新解析。工作区根之间不允许重叠；重复/嵌套添加归一化到已有工作区。
4. 扫描完成后展示组件树、测试作用域、角色/端类型标签、框架和证据。用户可以纠正标签、根和运行配置；
   纠错写入可选的 `autotest.toml`，不写自动派生的结论。

### 3.2 文件枚举

- 有 Git 时优先使用 `git ls-files` 的 tracked + untracked 文件并遵循 ignore 规则；忽略目录不遍历。
- 没有 Git 或需要查看被忽略文件时，使用限定深度/文件数/时间的有界遍历。
- 默认排除：`.git`、`node_modules`、`.venv`/`venv`/`env`、`dist`、`build`、`target`、`vendor`、
  `.next`、`.nuxt`、`coverage`、缓存、输出目录和符号链接。
- 只解析清单/配置文件，不执行项目代码；不读取大 lockfile 作为主要判定输入（清单文件足够时）。

### 3.3 组件边界

按语言/生态发现清单和 workspace 配置，并用工作区聚合配置合并/裁剪：

| 生态 | 边界/聚合信号 |
|---|---|
| Node/前端 | `package.json`、workspaces、`pnpm-workspace.yaml`、`nx.json`、`turbo.json`、`lerna.json` |
| Python | `pyproject.toml`、`setup.py`/`setup.cfg`、`requirements*.txt`、`tox.ini`；uv/pdm/poetry workspace |
| Java/Kotlin | `pom.xml`、`settings.gradle(.kts)`、`build.gradle(.kts)`；Maven modules/Gradle subprojects |
| Go | `go.mod`、`go.work` |
| Rust | `Cargo.toml`、workspace members |
| .NET | `*.sln`、`*.csproj` |

规则：

- workspace/monorepo 根是 `container`，不是业务应用或测试项目。
- 只把真实包边界作为组件；`fixtures`、`examples`、`__fixtures__`、vendor 中的清单不是组件，除非用户显式声明。
- 一个组件可以有自己的外部依赖和运行时；嵌套组件允许（真实子包），父组件只聚合不覆盖子组件。

### 3.4 测试作用域发现

测试作用域由 runner 配置候选 + 测试内容共同确定，不靠单个 `tests/` 目录名：

- **pytest**：`pytest.ini`、`pyproject.toml` 的 `[tool.pytest.ini_options]`、`setup.cfg`、`tox.ini`，
  `conftest.py`，测试文件名/函数模式。
- **Node 系**：Playwright/Cypress/Jest/Vitest 配置文件、`package.json` 测试脚本与依赖。
- **Java/.NET/Go**：Maven Surefire/Gradle test 配置、JUnit/TestNG 依赖、`*_test.go`。
- 识别类型：
  - **独立测试项目**：测试框架依赖/配置和测试代码占主导，没有生产应用入口/运行时。
  - **内嵌测试作用域**：业务组件中的测试（单测、E2E），归属该业务组件。
  - **测试框架**：对外提供测试工具/夹具/报告能力的包；其自测是它自己的内嵌作用域。
- 同一组件可有多个 runner/测试作用域；解析后由 runner 给出真实配置根、测试路径和变体。

### 3.5 角色与端类型判定

采用加权证据，不只用目录名：

| 判定 | 强证据 | 弱证据/辅助 |
|---|---|---|
| 前端 | React/Vue/Angular/Svelte/Next/Vite 等依赖、浏览器入口、前端构建和路由 | `.tsx/.jsx/.vue/.svelte` 文件相对比例、`web/frontend` 目录名 |
| 后端 | FastAPI/Django/Flask、Spring、Express/Nest、Gin 等依赖，服务入口、API/数据库 | 语言为 Python/Java/Node（语言本身不决定前后端） |
| 桌面/移动 | Tauri/Electron、React Native/Flutter、原生工程文件 | 目录名 |
| 测试项目 | 独立测试框架配置/依赖、测试代码为主、无生产入口 | 包名/目录名、QA/E2E 字样 |
| 测试框架 | 包导出测试工具 API/插件、测试依赖自身 | 名称 |
| 业务组件 | 生产入口、运行时依赖、构建产物 | 被其他组件引用、部署清单 |

每个结论输出 `evidence[]`、权重/置信度和冲突信息。证据不足时输出 `unknown`/降低置信度；
用户纠正优先于自动判定，但不会自动获得写入/执行权限。

### 3.6 扫描输出（示意）

```json
{
  "workspace": {
    "id": "ws-...",
    "root": "E:/code/acme",
    "gitRoot": "E:/code/acme",
    "scanRoot": "E:/code/acme"
  },
  "components": [
    {
      "id": "cmp-...",
      "path": "apps/web",
      "role": "business",
      "sides": ["frontend"],
      "languages": ["TypeScript"],
      "stacks": ["React", "Vite"],
      "vcs": { "root": ".", "kind": "git" },
      "testScopes": [
        { "id": "scope-...", "runner": "vitest", "config": "apps/web/vitest.config.ts" }
      ],
      "confidence": 0.94,
      "evidence": [
        { "file": "apps/web/package.json", "signal": "dependencies.react / devDependencies.vite" }
      ]
    }
  ],
  "warnings": []
}
```

### 3.7 增量与重建

- 扫描结果带扫描器版本和输入指纹；缓存可删除并重建。
- 配置/清单/工作区结构变化使结果过期；普通源码编辑不触发全量分类。
- 组件/作用域 ID 在重建时按规范化路径 + 配置身份对账保留；丢失的目录保留记录并标记 `missing`，
  不立即删除历史。目录移动走显式 relocate，缓存清空、历史保留。
- 派生快照存放在工作区状态目录；用户修改的项目语义写在 `autotest.toml`，两者不混。

## 4. 测试配置、参数与路径

### 4.1 解析来源与优先级

1. **框架自己的配置和原生解析**：pytest/pyproject/ini、Playwright/Vitest/Jest 配置、Maven/Gradle 配置等。
   优先级、插件、conftest、rootdir 合并全部由框架处理。
2. **项目声明的显式入口**：标准配置不足时，`autotest.toml` 可声明命令或运行变体（argv 数组，不经 shell）。
3. **本次运行的增量参数**：目标、marker/keyword、变体、额外参数、环境选择。
4. **机器状态**：运行时路径、最近选择、历史；不改变项目测试配置。

应用不修改用户的 pytest/Playwright/package.json 配置，也不生成第二套 root/参数清单。

### 4.2 静态发现、原生解析、运行分开

- **静态发现**：找出配置文件、候选测试目录、组件/作用域、依赖和框架。可以读声明式配置作提示，
  但不能自己合并多份框架配置来确定最终值。
- **原生解析（scope.resolve）**：按需启动项目 runner/工具链，调用框架自己的配置解析，输出有效配置摘要、
  来源、变体和测试路径。解析可能加载插件或项目配置，必须由用户打开作用域、刷新或运行触发，不随扫描批量执行。
- **运行**：直接调用框架正常入口，让它应用自己的配置；宿主只追加适配器 hook 和本次增量。

对 JS/TS 配置**不做静态求值**；函数式、环境变量、异步配置都交给 Node 运行时和框架 API/CLI 解析。
解析失败不猜测，保留静态标签并给出配置/运行时错误。

### 4.3 Runner Adapter 接口

Runner/analyzer 是应用内置的代码型适配器，不是可安装引擎插件。每个适配器提供：

```text
detect(component)                  静态候选：配置文件、测试目录、框架/语言
runtime(component)                 该组件的运行时需求和候选
resolve(scope, runtime, context)   框架原生解析：有效路径、参数摘要、变体、来源
analyze(scope, runtime)            用例/数据/诊断（静态或动态，可分层）
compose_run(scope, profile, target, filters, overrides)
doctor(scope)                      运行时、框架版本、配置和依赖检查
```

能力由适配器实际实现的方法决定，不再存在引擎清单的 capability/profile 表。首期内置适配器为
**pytest**；其他框架先识别不运行，后续以代码适配器加入。

### 4.4 pytest 适配器

- **配置来源**：`pytest.ini`、`pyproject.toml [tool.pytest.ini_options]`、`setup.cfg`、`tox.ini`、
  `conftest.py` 和已安装 pytest 插件。
- **原生解析**：用选定解释器启动内置轻量插件，由 pytest 完成配置合并并输出：
  `rootdir`、testpaths、markers、已注册插件/选项摘要、测试路径；不自行重写 ini 优先级。
- **默认运行**：`{python} -m pytest`，cwd 为作用域/项目根，让 pytest 读取项目配置；追加内置事件插件、
  本次目标与 marker/keyword。
- **目标**：目录、文件、nodeid；默认不传目标，尊重 `testpaths`。
- **筛选**：内置 `-m`、`-k`、目标选择；项目自定义选项（如 `--env`）只有在适配器确认该 pytest 注册了该选项、
  或项目配置声明了变体时才暴露，不能假定所有 pytest 都有 `--env`。
- **变体**：项目声明的环境/浏览器/配置变体可出现在执行配置中；pytest 自身没有的变体由 `autotest.toml` 声明 argv。
- **并发**：支持 xdist 必须列入验收；事件插件要在 controller 侧聚合 worker 结果，不能只在 worker 写事件。
- **语义**：静态索引 + 动态收集；收集和运行共用插件与 key 生成逻辑；收集会执行 conftest/插件，必须显式/按需。
- **结果**：事件插件为主，JUnit 作为基础结果降级；结果、日志、错误、跳过原因、附件尽量由现有语义能力提供。

### 4.5 其他框架（后续适配器）

| 框架 | 配置来源（示例） | 原生解析方式 |
|---|---|---|
| Vitest / Jest | 配置文件、workspace、`package.json` | Node 运行时 + 框架 API/CLI；不静态解析 TS/JS 配置 |
| Playwright JS | `playwright.config.*` | Node + Playwright 加载配置，列出 projects/testDir |
| JUnit/Maven/Gradle | `pom.xml`/Gradle | 构建工具解析 profile/module 与 Surefire 配置 |
| Go test | `go.mod`/`go.work` | Go 工具链；Makefile 等只作提示 |
| 自定义脚本 | `Makefile`/`package.json`/CI | 不解释 shell 语义；通过显式命令/适配器声明入口 |

### 4.6 路径

- **测试路径**：以框架原生解析为准（pytest testpaths/rootdir、Playwright testDir/projects、Vitest include/workspace）。
  路径相对各自真实基准（配置目录/rootdir/cwd）解析，再归一为工作区相对 POSIX，同时保留绝对解析值供执行。
- **数据路径**：标准框架配置通常不声明数据目录。由语义分析器从测试代码引用、fixture、YAML/CSV/JSON 引用中
  推断；推断不可靠时提供一次性确认/覆盖。不能假装所有数据路径都能从测试框架配置得到。
- **代码路径**：来自组件边界、构建配置和导入关系；不是测试配置的职责。
- **多路径/多变体**：Playwright projects、Vitest workspace 等保留为变体，不展平成多个测试作用域。
- **越界**：配置引用工作区外的路径必须直接提示，并要求在 `autotest.toml` 显式授权；未授权不监听、不写入。
- **符号链接**：路径解析做规范化/containment 校验；真实路径越界拒绝。

### 4.7 参数

执行参数不进入通用“键值表单”，而是：

- `ResolvedExecution` 保存 runner、runtime、cwd、配置文件、有效路径、参数摘要（含来源）、变体列表；
- 类型化参数（如可选的 marker/项目、浏览器、重试）仅在适配器声明可安全覆盖时提供本次运行覆盖；
- 其他框架参数保持不透明，原样由框架应用，不在应用里逐个解释；
- 测试数据参数（参数化用例、YAML/CSV 行、环境数据文件）由分析器/数据层处理，不混进执行参数。

### 4.8 项目覆盖配置（可选）

`autotest.toml` 位于工作区根，用户显式创建并可以提交；只写框架配置无法表达或需要纠正的项目语义。
不使用 `.autotest` 目录，不自动生成此文件。字段示意：

```toml
schemaVersion = 1

[workspace]
ignored = ["fixtures", "vendor"]
envRoot = "."

[[components]]
path = "apps/web"
role = "business"
sides = ["frontend"]

[[scopes]]
path = "qa/e2e"
runner = "pytest"
dataRoots = ["test_data"]
codeRoots = ["src"]
variants = [
  { id = "beta", args = ["--env", "beta"] }
]
command = ["python", "-m", "pytest"]   # 仅在标准配置不足时
```

约束：

- 这里只覆盖应用语义（标签、数据/代码根、显式变体/入口、外部路径授权），不复制框架的 addopts/testpaths 规则；
- 配置值非法、路径越界、命令无法追加目标等情况会在解析/诊断中报错；
- 机器相关的解释器路径、最近状态和缓存不写入该文件。

### 4.9 缓存、过期与失败

- 解析结果按“配置文件指纹 + 适配器/框架版本 + 运行时版本 + 环境变体”缓存；配置/解释器变化标记 stale。
- 动态配置依赖环境变量时，按本次运行上下文解析；运行记录保存实际 command、cwd、运行时和配置指纹。
- 缺少运行时/工具链、配置语法错误、框架不支持运行时，给出结构化错误；不静默退回其他解释器或全局工具。
- 默认运行不依赖该缓存的正确性；即使展示解析失败，框架运行仍可能成功，反之亦然，两者错误分别呈现。

## 5. 运行时与环境

### 5.1 选择模型

- 运行时按 `(component, language)` 选择；一个组件可有 Python、Node、Java 等多个语言的独立运行时。
- 解释器/运行时的解析结果同时用于静态/动态分析、收集和运行，不能分析用一个、运行用另一个。
- 解析顺序：
  1. 用户在该组件/语言上显式选择的运行时（应用状态）；
  2. 从测试作用域配置根向上到 `envRoot`（默认工作区根，可在配置中覆盖）发现的项目运行时；
  3. 全局可用运行时（仅在未发现项目运行时且满足依赖时）。
- 显式运行时无效、或发现的项目 venv 存在但缺 pytest/版本不满足：**失败关闭**，给出修复项，不退回全局环境。
- 不使用引擎根、`VIRTUAL_ENV` 继承、全局 `AUTOTEST_PYTHON` 等隐式来源作为普通用户回退；测试覆盖通过显式 CLI/测试参数完成。

### 5.2 Python

- venv 候选：`.venv`、`venv`、`env` 从配置根向上搜索，遇到 `envRoot` 停止。
- 默认要求 Python >= 3.11、pytest >= 7.0；版本要求来自适配器内置规则，不再从引擎清单读取。
- 探测在应用状态目录内执行，避免导入项目的 `sitecustomize.py`/同名模块；探测结果缓存但每次运行前校验。
- 没有项目 venv 时允许全局 Python，但必须真实探测 pytest；不满足时报 E_TOOLCHAIN 类的可操作错误。
- 项目 venv 存在但缺依赖时，提供“安装依赖/选择其他解释器”的显式修复动作，不自动安装。

### 5.3 Node / Java / Go（后续适配器）

- 适配器声明运行时的发现规则：Node 版本、包管理器（含 lockfile 对应）、`node_modules`；
  Java JDK、Maven/Gradle wrapper；Go 工具链。
- 同样采用显式选择 > 项目发现 > 全局可用；项目声明版本不存在时失败关闭。
- 环境解析不假设 Python-only；但首期没有对应适配器时，识别出的非 pytest 作用域只显示不支持运行。

### 5.4 进程环境

- 测试进程按普通命令行方式继承用户环境，并加入适配器所需的内部变量与缓存重定向；
  不注入任何引擎变量，不把密钥写入日志/运行记录。
- 运行时 PATH 优先使用解析出的项目运行时/包管理器，避免误用系统工具。
- 项目自己的 `.env`/环境配置由项目代码或框架读取；应用只展示其键名/选择器，不复制凭据值。

## 6. 执行系统

### 6.1 入口与运行单元

- 运行单元 = `TestScope × ExecutionProfile × RunTarget`。
- 默认 target 为空，由框架自己的 testpaths/配置决定；用户选子目录/文件/nodeid 时才追加目标。
- 同一次运行可通过变体选择 Playwright project、环境配置等，不在应用里重写框架参数。
- 默认命令由适配器用“原生 runner + 事件/结果 hook”构造；不保存解析出的 addopts/testpaths 再拼命令。

### 6.2 事件与结果

- 首期 pytest 使用内置事件插件（由宿主源码内嵌、释放到状态目录）产出逐用例事件：
  nodeid/resultKeys、阶段结果（setup/call/teardown）、状态、耗时、错误/跳过原因、stdout/stderr、步骤、
  附件引用、suite/模块信息。
- 事件流为主结果源；JUnit 作为基础结果降级源。事件缺失时运行标记 `resultSource=junit` 或
  `detailUnavailable`，明确缺少哪些详情，不能假装完整。
- 事件 schema 带版本；插件与宿主版本绑定，但 run 记录保存 schema 版本和适配器版本。
- xdist/并行 run 的 worker 结果必须在 controller 汇总；覆盖 `-n auto`、`--dist` 等常见模式。
- 项目 pytest 插件可能改变配置、捕获报告和添加附件；需在验收中验证常见插件共存，宿主插件使用唯一
  名称和绝对路径加载，不遮蔽项目模块。
- 运行取消、超时、进程树终止、崩溃和部分结果按 V4 状态机处理；最终只写一条规范 Run 记录。

### 6.3 缓存与产物

- 宿主重定向 pytest 缓存和 pyc 到状态目录；其他框架由适配器提供等价机制。
- 结果、附件、日志在状态目录；默认不写项目目录。
- 项目测试/第三方插件仍可能写自己的目录（coverage、allure、截图等）；这些不由宿主保证清除，
  需要时由用户/项目配置重定向。运行记录中可以记录已知的额外产物路径。

### 6.4 状态机、锁与恢复

- 每个作用域同一时间最多一个活跃运行，使用操作系统运行锁；CLI 与桌面端共享。
- 状态：`queued / running / passed / failed / no-tests / canceled / timed-out / interrupted / error`。
- 退出码映射沿用 V4 约定（0/1/2/3/4/130/124）；运行记录带退出码和 reason。
- 宿主异常退出遗留的 running 记录在下次查看历史时改为 interrupted。

### 6.5 历史与附件

- Run 记录保存：scope/component/workspace、profile、target、command(argv)、cwd、runtime、配置文件指纹、
  adapterVersion、schemaVersion、开始/结束、状态、计数、逐用例结果、未匹配结果、日志路径、附件。
- 附件复制到状态目录；路径越界、大小和类型校验；大数据懒加载。
- 每作用域默认保留 50 次运行 / 2GB（可配置），按时间与容量清理；清理缓存不能删用户需要的历史/撤销快照。
- 历史读取不依赖原项目目录存在（已删除目录仍显示历史，但不可重跑）。

## 7. 语义层（保留能力）

### 7.1 用例

- **静态索引**：扫描测试文件/AST、标记、类/函数、参数声明、YAML 引用，提供快速树和编辑后增量刷新。
- **动态收集**：通过 runner 自己的收集能力得到参数化用例、fixture 生成项、实际 nodeid，写入缓存；
  按打开/刷新/变更触发，不阻塞运行。首期 pytest 收集与运行共用插件和 key 生成模块。
- 用例 key 由适配器生成；分析器、事件插件、JUnit 映射使用同一 key/别名契约。
- 静态结果可先展示并标明 partial；动态收集失败只影响用例精度，不影响运行。

### 7.2 测试数据

- 数据源来自测试代码/配置引用的 YAML/JSON/CSV/SQL 等；由分析器解析为 DataGroup、DataRow、绑定关系。
- 数据根默认从配置/引用推断，支持 `autotest.toml` 覆盖；无法推断时明确提示，不臆造目录。
- 参数化用例的每个参数集作为数据行/用例实例，与静态用例合并；绑定关系按代码引用维护。
- 密钥字段只显示键名/脱敏值，不复制到日志、未授权导出或运行命令明文。

### 7.3 编辑器、撤销、草稿、Git

- 保留编辑器、乐观锁冲突、撤销快照、草稿、Git 状态/diff。
- 默认可编辑根：测试作用域解析出的 `testCase`/`testData` 根；`code` 根默认只读，可在项目覆盖配置中显式开启。
- 写边界：规范化路径 containment、符号链接越界拒绝、`.git`/配置/缓存禁写；CAS 与 EOL/BOM 保留。
- 撤销快照、草稿在状态目录；Git 仓库根按组件 VCS 根解析，多仓组件分别处理。

### 7.4 监听与刷新

- 监听已打开作用域的测试/数据/代码根、测试配置文件、相关清单、`.git`；不监听状态目录。
- 文件版本/增量计划触发语义索引刷新；配置/清单变化触发重新解析和分类过期。
- 修改源码不会触发自动测试运行或自动全量动态收集。

### 7.5 模板、校验、诊断

- 内置 pytest 模板/新建用例、语法校验由适配器提供；不再从引擎清单读取。
- 诊断项：工作区/组件/作用域配置、运行时、依赖、测试路径、数据路径、适配器解析错误、Git。
- 删除引擎、信任、profile、自动绑定相关诊断。

### 7.6 运行中心

- 保留运行列表、用例/套件/日志页签、搜索/筛选/分页、失败原因、跳过原因、stdout、步骤、附件、重跑。
- 运行历史来自规范 Run 记录；用例列表的运行状态按 case key/resultKeys 关联最近一次运行。
- 行/套件信息由适配器提供；JUnit 降级运行时明确缺少无套件/步骤/附件等详情。
- 不再按 engineId 组织历史，按 scope/component/workspace 组织。

## 8. 状态与持久化

### 8.1 状态目录

单一机器本地状态目录，默认：

- Windows：`%LOCALAPPDATA%/autotest`
- macOS：`~/Library/Application Support/autotest`
- Linux：`${XDG_STATE_HOME:-~/.local/state}/autotest`

测试/CI 可用显式 `--state-dir` 或 `AUTOTEST_STATE_DIR` 覆盖；不再同时写旧应用数据目录。

```text
<state>/
  workspaces.json
  workspaces/<workspaceId>/
    model.json                    # 派生组件/作用域模型 + 稳定 ID
    runtime.json                  # 本机运行时选择
    overrides.json?               # 仅缓存/派生覆盖，可重建
    edits/                        # 撤销快照
    drafts/
    scopes/<scopeId>/
      resolved.json               # 有效配置摘要/来源/过期标记
      cache/{pytest,pyc,...}
      semantic/                   # 索引、诊断、绑定缓存
      runs/<runId>/{run.json,events.jsonl,run.log,junit.xml,artifacts/}
  adapters/pytest/<version>/      # 内嵌适配器释放文件
  locks/
```

### 8.2 身份与对账

- Workspace 根目录规范化后唯一；工作区根不可重叠，嵌套添加归一化到父工作区并定位目标。
- Component 按相对路径 + 清单身份对账；TestScope 按组件 + runner + 配置根/作用域标识对账。
- 自动分类/解析结果可重建；稳定 ID 和用户项目覆盖不可被重扫覆盖。
- 目录移动：显式 relocate；保留 ID/历史，清空路径/运行时缓存，重新解析。目录消失：状态 `missing`，
  历史仍可读；不自动删除。
- 解析出的外部路径/运行时需显式授权；授权过期或被删除时显示错误。

### 8.3 并发、损坏与版本

- `workspaces.json`/`model.json`/`runtime.json` 等元数据采用原子写 + 跨进程锁 + schemaVersion。
- 运行锁按作用域；解析、扫描任务有独立取消令牌和超时。
- 关键状态损坏时保留坏文件并给出恢复/重建动作；派生缓存可直接删除重建；用户覆盖配置损坏必须报错，不能静默忽略。
- CLI 与桌面端共用同一状态目录和锁；同一时刻不允许多个进程写同一元数据。

### 8.4 清理与旧状态

- 不读取旧 `projects.json`、`.autotest`、引擎注册表/信任/资源；旧文件留在磁盘但不参与运行，用户可手动清理。
- 首次启动使用新 schema；不迁移、不双写。应用升级时扫描器/适配器/事件 schema 版本变化会使缓存过期。
- 运行历史/附件按保留策略清理；缓存可按容量清理；编辑快照/草稿按会话和数量上限清理，清理前提示。

## 9. 安全、写入边界与失败

- 扫描只读；原生解析/收集/运行可能执行项目代码，必须由用户打开、刷新或运行触发，不能在添加工作区时自动执行全部项目。
- 运行/解析使用用户确认的运行时，不借用其他组件 venv、引擎根或系统 Python 静默替代。
- 命令使用 argv，不经 shell；`package.json`/Makefile 只作为发现提示，不解释其 shell 语义。
- 自动标签不授予执行/写入权限；标签纠正不会自动改项目文件，必须显式保存 `autotest.toml`。
- 默认可编辑根限制在测试数据/用例根；代码根只读；外部路径、越界配置、符号链接逃逸均拒绝或需显式授权。
- 解析/运行失败保持组件地图可用；错误包含来源文件、字段/选项、运行时/版本和下一步修复。
- 不在 UI/日志/历史中暴露凭据值；环境变量/数据文件中的密钥只显示键或脱敏值。
- 不做沙箱承诺；测试执行任意项目代码是产品前提，需在运行前清楚说明。

## 10. UI 流程

### 10.1 添加工作区

1. 选择目录 → 提示 Git 根/范围 → 后台扫描（可取消）→ 组件树。
2. 组件卡片显示 role/端/语言/框架/证据/置信度；测试作用域显示 runner、配置根、是否可运行。
3. 用户可纠正标签、根和变体（写入可选 `autotest.toml`）；可定位到用例/数据/运行。
4. 不因自动识别自动运行任何测试；首次打开作用域时解析有效配置并显示“需要运行时/配置错误”。

### 10.2 页面

- **工作区/结构**：组件树、标签、证据、测试作用域、解析状态、诊断入口。
- **用例**：保留现有用例树/源码/列表/详情四栏、筛选、运行、新建、编辑器；按作用域选择。
- **测试数据**：保留数据组、绑定关系、脱敏、Git 状态、详情；按作用域/数据根。
- **运行中心**：保留清单、用例/套件/日志、筛选/分页、详情/附件、重跑；增加作用域/变体过滤。
- **配置/诊断**：只读显示有效配置摘要 + 来源链 + 运行变体 + 运行时；提供“重新解析”、显式覆盖入口；
  不提供可编辑的 engine/root 绑定表单。
- **Git/编辑器**：保留文件工作流；只读根显示原因。

### 10.3 状态呈现

- `unresolved` 只表示“作用域配置未解析/失败/运行时缺失”，不再有“未绑定引擎”。
- 展示解析来源（如 `testpaths ← pyproject.toml`）、运行时来源、配置过期标记和后端错误详情。
- 低置信度/冲突标签在结构页突出显示并要求确认；不要用猜测的路径直接运行。

## 11. 接口与事件（逻辑契约）

核心命令组（Tauri/CLI 共用）：

```text
workspace.add/list/get/rescan/remove/relocate
component.list/get/updateOverrides?
scope.list/resolve/analyze/doctor
runtime.detect/select/doctor
cases.*, data.*, templates.*, cases.validate
fs.*, edit.undo, draft.*, git.*, watch.*
run.start/cancel/status/list/log/attachment/latest
```

事件：

```text
workspace.scan.progress / done / changed
scope.resolved / resolveFailed / stale
runtime.changed
workspace.changed（语义投影增量）
run.log / run.finished / run.warning
```

对象字段至少包含：稳定 ID、相对路径、runner/adapter 版本、运行时摘要、来源链、schemaVersion、stale/
error 状态。事件和对象都版本化；旧版本不兼容，不提供迁移。

## 12. 实施阶段与验收

### 阶段 1：工作区与扫描

- 新状态目录、工作区/组件/测试作用域模型、Git 感知扫描、组件/作用域分类、证据/置信度。
- UI：添加工作区、组件树、标签/证据、手动纠正（可选配置）。
- 验收：monorepo、子模块/worktree、无 Git、fixtures 假清单、内嵌测试与独立测试项目、
  前后端/桌面多标签、重叠工作区归一化、取消/超时、增量模板变化失效。

### 阶段 2：配置解析与运行时

- Runner Adapter 框架、pytest 适配器、原生配置解析、运行时选择、失败关闭、来源链、过期。
- 路径：测试路径解析、数据/代码根推断 + 覆盖、外部路径授权。
- 验收：pytest ini/pyproject 优先级由 pytest 自身决定、`testpaths`/markers、addopts 中插件、
  自定义 `--env` 变体、配置/解释器变更 stale、缺失 pytest/venv 失败关闭、祖先 venv、
  配置指向工作区外拒绝/确认、默认运行不重拼 addopts、目标/filter 追加顺序。

### 阶段 3：V4 运行核心

- 内嵌 pytest 事件插件/启动器、xdist controller 聚合、JUnit 降级、规范 Run 记录、历史/附件/日志、
  cache/pyc 重定向、运行锁、取消/超时/进程树、interrupted 恢复、保留策略。
- 验收：真实 pytest 运行的事件/结果一致性；xdist 并行；项目插件共存；捕获 stdout/附件；
  事件缺失时降级标记；取消/超时/崩溃；CLI 与桌面端并发运行锁；被删除项目仍可读历史。

### 阶段 4：语义层迁回

- 静态索引 + 动态收集、case key 共享、数据组/绑定、监听/增量、编辑器/撤销/草稿、Git、模板/校验、诊断。
- 运行与语义解耦：分析失败仍能运行；用例列表可标 partial。
- 验收：参数化/YAML 数据、绑定关系、动态收集失败、编辑冲突/撤销、只读根、Git 多仓、
  监听白名单、运行后用例关联、大文件/脱敏。

### 阶段 5：UI 收尾与清理

- 重做/迁移结构页、配置页、作用域选择；保留用例/数据/运行中心的现有交互。
- 删除引擎清单、注册表、信任、自动绑定、项目描述文件、sidecar parity、旧资源引擎包、旧文档入口、
  仅服务旧模型的测试与 schema。
- 更新当前 README/架构文档，把 V4/V5 历史文档标为历史。

### 阶段 6：其他框架适配器（可选）

- 先 Node 系（Vitest/Jest/Playwright JS）的运行时/配置解析/收集/运行；
  再 Java/Go。每加入一个适配器，复用同一模型和契约，不改宿主业务逻辑。
- 未实现的框架只显示识别标签，不显示可运行。

### 验收矩阵（最低）

| 类别 | 场景 |
|---|---|
| 扫描 | monorepo 多语言、业务内嵌测试、独立 E2E 项目、测试框架、fixtures 假清单、`.git` 文件/worktree/submodule、无 Git |
| 分类 | 前端/后端/桌面/全栈、语言≠被测端、标签冲突、低置信度、人工纠正 |
| 配置 | pytest 自身配置优先级、addopts、markers、自定义选项、JS/TS 计算型配置（适配器阶段）、配置变更过期 |
| 路径 | testpaths/rootdir、数据根推断+覆盖、外部路径确认、符号链接逃逸 |
| 运行时 | 祖先 venv、缺 pytest、缺 Node/JDK、显式运行时失效、分析与运行同一解释器 |
| 运行 | 默认运行尊重配置、target/filter、xdist、取消/超时、崩溃恢复、锁、JUnit 降级 |
| 语义 | 参数化用例、数据组/绑定、监听增量、编辑/撤销/草稿、Git、脱敏、分析失败不阻塞运行 |
| 状态 | CLI/桌面端并发、损坏恢复、relocate、缺失目录、保留清理、schema 版本 |
| 隔离 | 宿主不向项目写 `.autotest`/缓存/结果；第三方产物有明确说明和审计 |

## 13. 最终选择与边界

- **首期**：工作区扫描/分类 + pytest 配置解析/语义/运行 + 现有页面能力保留；其他框架识别但不可运行。
- **不使用**：引擎根、引擎清单、引擎注册表、信任记录、自动绑定、生成项目描述文件、sidecar 双实现、
  应用级参数/路径副本、静态解析 JS/TS 配置、自动安装依赖、自动运行测试。
- **可扩展**：Runner Adapter 以代码加入应用；每个适配器负责自己的配置解析、运行时、路径、收集、执行和结果；
  新增语言/框架不改变工作区/组件/作用域模型。
- **兼容性**：新 schema 和新状态目录，不迁移旧数据；旧项目文件/状态不读取；用户重新添加工作区即可。
