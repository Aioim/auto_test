# 可插拔测试引擎设计 v2（自带引擎 + 用户自带引擎 + 应用内编辑）

> **状态：设计推演稿（备查）**。最终方案见
> [`engine-extensibility-v2.md`](engine-extensibility-v2.md)（v2.1）；
> 本文保留方案对比与复审过程。

> **注意**：本文与 `engine-plugin-solution.md` 中的协议、清单、运行模型均为历史稿，
> 已被 v2.1 取代。

> **v2 修订依据**：①支持异构引擎（Python/Node/Java/Go）；②应用内要能编辑；
> ③多引擎并存延后；④用户引擎**不在工具目录内**，由用户自己引进。
>
> v1 的核心判断（适配器进程协议为骨架、按能力降级）仍然成立，但有四处必须改：
> **引擎包与项目分离**、**新增编辑子系统**、**注册/信任/路径/工具链成为一等公民**、
> **内置引擎改成「只读框架 + 项目侧脚手架」**。
>
> 约束：不考虑历史兼容；单机单用户；不开端口；优先本地可调试。

---

## 0. 结论

1. **引擎接入用方案 D（适配器进程协议）**：异构是硬需求，进程内 Python 插件（E）直接出局；
   声明式运行（C）与结果导入（B）保留为低能力档位。
2. **编辑不能承诺「表单化编辑任意代码」**。分三层落地：
   - **T1 文本编辑**（通用，所有引擎）：CodeMirror + `fs.writeText` + 乐观锁；
   - **T2 模板新建**（结构化入口）：引擎声明模板与字段，宿主渲染表单生成文件；
   - **T3 声明式用例**（真正的步骤/断言表单）：只有引擎实现「声明式用例格式 + 执行器」才有，
     仓库现有用例是纯 Python，T3 等于新增一层用例 DSL，属于独立产品决策。
3. **引擎 = 只读包，项目 = 可写资产**。清单拆 `codeRoot`（只读）与 `authoring.roots`（可写），
   这样「内置引擎随 app 发布（只读）」与「应用内编辑用例（可写）」才不矛盾。
4. **注册用「全局注册表 + 项目 pin」**：引擎在任意盘/共享目录；项目只存引用与版本 pin；
   换机器缺失时明确降级，而不是假装能跑。
5. **写文件由宿主统一执行**：路径白名单、原子写、CAS 冲突、自写抑制、备份、Git diff 都在宿主；
   适配器只产出内容/校验结果，不直接碰文件系统。
6. **多引擎延后，但 `engineId` 从第一天进 ID、缓存键与运行记录**（零额外成本，免二次迁移）。

### 0.1 v1 → v2 变更对照

| 主题 | v1 | v2 | 原因 |
|---|---|---|---|
| 引擎位置 | 项目内 `engine/`，可配置路径 | 引擎包可在任意位置，注册表引用 | 用户引擎在工具目录外 |
| 根模型 | 单一 `engineRoot` | `codeRoot(s)` + 项目 `roots` + `authoring.roots` + `results` | 只读代码与可写用例必须分离 |
| 编辑 | 明确列为非目标 | 独立子系统：写 API/CAS/模板/校验/冲突 | 应用内编辑成为需求 |
| 内置引擎 | 随 app 发布适配器 + 框架 | 只读框架 + 项目脚手架 + app 管运行时 | 资源目录不可写、升级会覆盖 |
| 配置 | 项目路径清单 | 路径 + `engine` 引用（id/version/pin） | 外部引擎无法自包含 |
| 信任 | 项目级确认 | 安装级（清单/入口 hash）+ 项目 pin + 运行快照 | 清单在项目外、可能被换 |
| 协议 | hello/collect/run/cancel/results | 增加 validate / templates / doctor；用例带稳定 key + locator | 编辑后要校验、新建、自检 |
| ID | `case_id = nodeid` | `caseKey`（稳定）+ `locator`（可变）+ `engineId` 命名空间 | 编辑/移动后 nodeid 会变 |

---

## 1. v1 复审：13 个问题

| # | 问题 | 证据 | 后果 | 严重度 |
|---|---|---|---|---|
| P1 | 引擎根被当成项目的子目录 | `services/engine.py::detect_layout` 只找 `<root>/engine` 或 root；watch、fs、附件、git 都以它为中心 | 引擎在 D 盘、项目在 E 盘时，用例页/数据页/运行全不可用 | 高 |
| P2 | 引擎代码与用例资产没分离 | v1 §7.5 既说「内置引擎随 app 发布」，又说「项目不再要求 engine/」；app 资源目录只读 | 用户编辑内置引擎用例时写到只读/升级会被覆盖的目录 | 高 |
| P3 | 没有编辑子系统 | RPC 只有 `fs.readText/list/stat`，无写方法；v1 §2.2 明确把编辑列为非目标 | 需求直接不成立 | 高 |
| P4 | 「编辑对象」没定义 | 仓库用例是纯 Python（`engine/tests/**` 无 `.case.yaml`）；原型文档的 `create_user.case.yaml`、步骤编辑器在引擎里不存在 | 会把「文本编辑」误当「结构化编辑」报价，或反过来低估 T3 的工作量 | 高 |
| P5 | 项目配置无法表达外部引擎 | `project-path-config-design.md` 只存三组路径；无引擎引用/版本 | 换机器、换队友无法复现；引擎升级不可控 | 高 |
| P6 | 信任模型只覆盖项目内清单 | v1 只做「项目首次确认」 | 清单在用户目录/共享盘，可能被其它工具改动；无完整性校验 | 中高 |
| P7 | 没有运行时/工具链抽象 | v1 只有 `exec.command` + `python` 字段 | GUI 进程 PATH 通常缺 node/java/go；报错不可诊断 | 中高 |
| P8 | 结果与内容版本无关联 | 运行中心 `command/git` 恒为 null（`run-center-page.md`） | 编辑后跑出的结果无法归因到「哪版内容」 | 中 |
| P9 | 路径校验是单根 | `run.attachment` 只认 `engine/output/allure-results`；`fs.*` 只有 engine/project 两个根 | 多根（项目/引擎/结果）无法表达；写入没有边界设计 | 中 |
| P10 | `case_id = nodeid` 不稳定 | `semantic/cases.py` 直接 `"id": item.nodeid` | 编辑改行、移动文件、参数化变化都会断索引与历史 | 中 |
| P11 | 单引擎 UI 但 ID 未预留 | v1 建议 P4 再加 `engineId` | 将来加多引擎要迁移 ID/缓存/历史 | 中 |
| P12 | 协议缺 validate/doctor/templates | 现有 worker 只有 collect；运行只有 run/cancel | 保存前无法校验；外部引擎装不上时无自检 | 中 |
| P13 | Git 归属单一 | `git.status` 只按项目根求值 | 引擎可能在另一个仓库或根本不在 Git；编辑后 diff/提交找错仓库 | 中 |

**最需要先解决的三件事**：P2（只读/可写分离）、P3+P4（编辑到底编辑什么）、P9+P10（多根与稳定 ID）。
它们决定后面所有契约的形状，不能留到实现阶段再补。

---

## 2. 目标与边界

### 2.1 目标

| 目标 | 说明 |
|---|---|
| G1 内置引擎开箱即用 | 新项目零配置可用；内置引擎不占用户目录 |
| G2 用户引擎任意位置 | 注册后即可用；跨盘、共享盘、只读盘都要有明确行为 |
| G3 能力降级 | 只出结果的引擎也能用；没有编辑能力时明确只读 |
| G4 应用内编辑闭环 | 改 → 校验 → 保存 → 增量重建 → 运行 → 看结果，全在应用内 |
| G5 故障隔离 | 引擎崩溃/卡死/取消不拖垮宿主；旧数据仍可读 |
| G6 语言无关 | Python/Node/Java/Go 至少各有一个真实适配器 |
| G7 可复现 | 每次运行记录「引擎版本/hash + 用例文件 hash + 命令」 |
| G8 契约版本化 | 清单/协议/模型都有版本；不兼容时给可操作错误 |

### 2.2 非目标

- 多引擎在同一项目内并存（延后，但 ID 预留）；
- 全语言 LSP（补全/跳转/重构不做，编辑是「文本 + 校验」级别）；
- 远程/分布式执行、多用户协作、云端结果；
- 对第三方引擎做沙箱（本机单用户，按「用户显式信任」处理）；
- 平台统一声明式用例 DSL（T3）**作为本期必做项**——见 §4.2，它是独立决策。

---

## 3. 能力模型 v2

### 3.1 能力清单

| 能力 | 语义 | 缺失时 |
|---|---|---|
| `catalog` | 用例目录：key/标题/位置/标签/参数/数据引用 | 用例页空态或只显示运行记录 |
| `run` | 按用例/文件/筛选执行，可取消/超时/流式日志 | 运行按钮禁用（只读导入） |
| `results` | 结构化结果：状态/耗时/步骤/前后置/错误/附件引用 | 运行中心空态 |
| `artifacts` | 附件按需读取 | 详情隐藏附件区 |
| `data` | 数据目录与用例绑定 | 数据页对该引擎隐藏 |
| `watch` | 声明监听根，宿主增量重建 | 只能手动重扫 |
| `validate` | 保存前/运行前校验，返回 diagnostics | 保存后异步 lint，错误靠运行暴露 |
| `edit.text` | 可写文本文件（authoring 白名单内） | 编辑器只读，给「在外部编辑器打开」 |
| `edit.create` | 模板新建（表单 → 文件） | 隐藏「新建用例」 |
| `doctor` | 环境/工具链自检 | 首次失败时才暴露问题，诊断差 |

### 3.2 能力档位（UI 用它，而不是 10 个布尔）

| 档位 | 能力组合 | 典型引擎 | 可用页面 |
|---|---|---|---|
| `readonly` | results | CI 产物导入 | 运行中心（只读） |
| `runner` | run + results | Jest/JUnit/Go + 声明式清单 | 运行中心 + 运行按钮 |
| `full` | catalog + run + results + artifacts + data + watch | 内置引擎、成熟适配器 | 全部页面（用例只读） |
| `authoring` | full + validate + edit.text (+ edit.create) | 内置引擎、可写目录的自研引擎 | 全部页面 + 编辑/新建 |

档位由能力集合推导（`profile = f(capabilities)`），前端只渲染 `profile` 决定的部分。

---

## 4. 优化方案空间

### 4.1 引擎接入（结论沿用 v1）

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A 目录替换 | 便宜 | 只能同构 fork | 只作为 D 的退化形态 |
| B 结果导入 | 零代码、语言无关 | 不能跑、无用例目录 | 保留：`readonly` 档 |
| C 声明式运行 | 零代码、能跑、标准结果 | 字段贫、目录弱 | 保留：`runner` 档 |
| D 适配器协议 | 能力全、语言无关、可隔离 | 适配器成本、宿主改造大 | **骨架** |
| E 进程内插件 | 开发最省事 | 语言锁定、打包/稳定/安全全崩 | 淘汰 |
| F 多引擎 | 多栈一屏 | 复杂度最高 | 延后（ID 预留） |

### 4.2 编辑方案（新增，核心决策）

#### E-A 文本编辑（推荐基线）

宿主用 CodeMirror 6 打开 `authoring.roots` 内的文件，保存走 `fs.writeText` + 乐观锁；
保存后单文件增量 `collect`；AI 产出 diff，用户预览后走同一条写入路径。

- **优点**：所有语言/所有引擎一套实现；与 Git diff、AI 编辑天然衔接；引擎侧零改造
  （只可选加 `validate`）；编辑器内可做语法高亮与行内诊断。
- **缺点**：不是「步骤表单」，用户仍在写代码；语法/语义错误依赖 `validate` 或运行暴露；
  非技术角色不可用；补全/重构达不到 IDE。
- **适用**：本期所有引擎的默认编辑方式。

#### E-B 平台声明式用例（原型愿景，独立工作流）

平台定义用例 schema（步骤/变量/断言/数据需求），用例存 YAML/JSON。执行有三种接法：

| 子方案 | 机制 | 优点 | 缺点 |
|---|---|---|---|
| B1 引擎内置解释器 | 每种语言提供 runtime 库解释 schema | 行为确定、无需代码生成 | Python/JS/Java/Go 各写一套 runtime，工作量 ×4 |
| B2 编译成原生代码 | 平台把 schema 编译成 pytest/Jest 源码 | 引擎零改造、可复用现有生态 | 代码生成与手改冲突、调试跳转困难、每引擎一套模板 |
| B3 适配器执行 | 适配器自己解释 schema | 灵活、尊重引擎语义 | 语义不一致、conformance 难、跨引擎结果不可比 |

- **整体优点**：真正的表单编辑、可做 schema/引用校验、结构化 diff、试运行预览；
  与 `docs/case-management-prototype.md`、`test-platform-client-design.md` 的编辑器愿景一致。
- **整体缺点**：等于自建测试 DSL + 执行器；与仓库现有纯 Python 用例形成双轨；
  需要引擎侧新增用例格式与执行路径；估算 +30~50 人日，且是**产品级决策**，不是 sidecar 改造。
- **结论**：本期只做 E-A + T2 模板新建；E-B 单独立项（建议先在内置引擎做一层声明式用例，
  验证「双轨」成本后再决定是否推广到外部引擎）。

#### E-C 适配器自定义 schema

适配器 `edit.describe` 返回自身用例的可编辑模型（字段 + patch 策略），宿主渲染通用表单。

- **优点**：尊重各引擎生态；比 E-B 轻；可渐进（有 schema 的引擎先支持）。
- **缺点**：每引擎一套 UI 描述，嵌套步骤/动态字段的表单泛化很难；适配器成本高；
  跨引擎体验不一致。
- **结论**：等出现 2~3 个真实引擎需求再做，不列入本期。

#### E-D 跳外部编辑器

- **优点**：零成本、最稳、尊重用户已有 IDE。
- **缺点**：不满足「应用内编辑」；AI 闭环断。
- **结论**：作为 `edit.text` 缺失（只读盘/只读引擎）时的兜底动作。

**编辑方案结论**：`E-A` 为基线，`T2 模板新建` 为结构化入口，`E-B` 独立立项，
`E-C` 缓做，`E-D` 兜底。这样「应用内编辑」本周就能交付可用形态，
而「步骤表单」不会被悄悄承诺成 sidecar 的工作量。

### 4.3 引擎安装模型

| 方案 | 机制 | 优点 | 缺点 |
|---|---|---|---|
| S1 自包含 | 引擎与清单都在项目内（v1 唯一形态） | 可提交 Git、队友开箱即用、路径简单 | 引擎在外部时无法表达；共享要复制 N 份；内置引擎无法随 app 升级 |
| S2 全局注册 | 引擎在任意路径，注册到 app；项目只存 id | 符合「用户自己引进」；一份引擎多项目共享；独立升级 | 项目不自包含；换机器/队友缺引擎；注册表是机器状态 |
| S3 混合 pin | 全局注册 + 项目引用 + 版本/清单 hash pin + 可选项目内清单 | 共享与可复现兼得；缺失时有明确降级 | 概念多（id/pin/hint/fallback），优先级与诊断要设计好 |

**推荐 S3**。解析优先级（无猜测）：

```text
1. 项目内清单（autotest.engine.yaml）      → 强调可复现 / 团队共享
2. 项目 pin 的 engineId（注册表命中且版本匹配）
3. 项目 pin 的 engineId（注册表命中但版本不匹配）→ 可用但标记 drift
4. 未配置 → 内置引擎（若启用）
5. 都没有 → 项目只读打开 + 「安装/注册引擎」引导
```

### 4.4 写入归属

| 方案 | 机制 | 优点 | 缺点 |
|---|---|---|---|
| H1 宿主写（推荐） | 适配器给内容/patch；宿主校验路径、原子写、CAS、备份、抑制自写 | 安全集中、审计与撤销统一、适配器不必碰 FS | 结构化编辑要靠适配器产出完整新内容（大文件传输；但文本文件通常 <1MB） |
| H2 适配器写 | 适配器直接改文件 | 格式保真最好（AST/codemod）、不必传输 | 路径校验散落在第三方；难审计/回滚；崩溃可能半写 |
| H3 混合 | 默认 H1；适配器可声明 `writesFiles`，但仅限 authoring 根 | 兼顾 | 两套语义，测试面翻倍 |

**推荐 H1**。H3 留到「有引擎确实需要 AST 级保真编辑」时再开。

### 4.5 校验时机

| 方案 | 机制 | 优点 | 缺点 |
|---|---|---|---|
| V1 保存前 | 适配器对「未落盘的新内容」校验 | 用户不会保存出坏文件 | 需要引擎支持内存校验（pytest 要临时文件/收集钩子） |
| V2 保存后 + 回滚 | 先写，校验失败自动回滚 | 通用、实现简单 | 有短暂坏状态；两次 I/O；watcher 抖动 |
| V3 异步 lint | 保存后异步检查 | 最便宜、不阻塞 | 用户可能带着错误保存/运行 |

**推荐 V1（适配器支持时）+ V2（兜底）**；`run.start` 始终先跑一次 validate，
有 error 级 diagnostic 就不启动（可在 UI 强制覆盖）。

### 4.6 结构化 vs 文本：双轨问题

若将来做 E-B，存量纯 Python 用例只有三条路：

| 路线 | 优点 | 缺点 |
|---|---|---|
| 双轨（声明式新用例 + 代码存量） | 不打断现有工作 | 两套索引/编辑/运行语义，长期维护成本 |
| 迁移存量到声明式 | 一致 | 存量用例改写成 YAML，成本与风险极高 |
| 代码用例只读 + 只编辑声明式 | 边界清晰 | 老用例无法在应用内改 |

**推荐双轨**，但**先不引入声明式**：等 E-B 立项时再定，本期不背这个包袱。

### 4.7 组合推荐

| 决策点 | 推荐 | 备选 | 代价 |
|---|---|---|---|
| 引擎接入 | D + B/C 档位 | — | 宿主改造 15~18 人日 |
| 安装模型 | S3 混合 pin | S2 | 诊断/优先级设计 |
| 写入归属 | H1 宿主写 | H3 | — |
| 编辑 | E-A + T2 | E-B（单独立项） | T3 +30~50 人日 |
| 校验 | V1 + V2 兜底 | V3 | 适配器加 validate |
| 内置引擎 | 只读框架 + 脚手架 + app 管运行时 | 复制到项目 | 运行时打包体积 |
| ID | `engineId` + 稳定 `caseKey` + `locator` | nodeid | 用例契约小改 |
| 路径 | 多根 PathPolicy | 单根 | 一次实现、处处复用 |

---

## 5. 推荐架构 v2

### 5.1 三个对象

```text
EnginePackage（安装态，只读）              Project（用户所有，可写）
├─ id / version / kind                    ├─ roots[]（code / testData / testCase）
├─ manifest（含 codeRoot、runtime、      ├─ engineRef {id, version, manifestHash}
│   toolchain、authoring、capabilities）   ├─ authoringRoots[]（解析后的可写根）
├─ adapter（进程入口）                     ├─ scaffold {version}（内置引擎脚手架）
└─ codeRoots[]（框架代码，只读）           └─ resultsDirs[]

Run（快照，只读）
├─ engine {id, version, manifestHash}
├─ files [{path, hash}]（参与本次运行的用例/数据）
├─ command / env / startedAt / finishedAt
└─ results（规范化 RunIndex）
```

关系：Project **引用** EnginePackage（不复制）；EnginePackage **不知道** Project；
Run 固定三者的版本，回答「这次到底跑了什么」。

### 5.2 清单 v2

```yaml
schemaVersion: 2
id: "acme-pytest"
name: "ACME pytest 引擎"
version: "2.1.0"
kind: "installed"                 # builtin | installed | project
protocol: 1                       # 适配器协议版本

codeRoot: "."                     # 引擎代码根（只读），相对清单

adapter:
  command: ["python", "-m", "acme_engine.adapter"]
  cwd: "."
  python: ".venv/Scripts/python.exe"   # 可选；缺省用 runtime 解析

runtime:                          # 怎么启动、怎么自检（P7）
  kind: python
  env: { ACME_ENGINE: "1" }
  tools:
    - { name: python, probe: ["python", "--version"], minVersion: "3.11" }
    - { name: playwright, probe: ["python", "-c", "import playwright"] }

authoring:                        # 可写边界（P3/P9），路径相对 project 或 engine
  roots:
    - { root: "project", include: ["tests/**/*.py"], exclude: ["**/__pycache__/**"] }
    - { root: "project", include: ["test_data/**/*.yaml", "test_data/**/*.json"] }
  create:                         # T2：模板新建
    - id: "pytest-case"
      name: "pytest 用例"
      template: "templates/case.py.tmpl"
      target: "tests/{module}/test_{name}.py"
      fields:
        - { name: title, type: string, required: true }
        - { name: tags, type: string[], default: [] }
        - { name: module, type: string, required: true }

capabilities: [catalog, run, results, artifacts, data, watch, validate, edit.text, edit.create]

results: { format: "allure", dir: "output/allure-results" }
watch:   { include: ["tests/**", "test_data/**", "output/allure-results/**"],
           ignore: [".venv/**", "**/__pycache__/**"] }
```

清单校验点：`schemaVersion==2`；`id` 合法；`authoring.roots[].root ∈ {project, engine}`；
`include` 必须是相对 glob（拒绝绝对路径与 `..`）；`command` 必须是 argv 数组；
`codeRoot` 与所有根解析后必须落在声明的根内（symlink 用 realpath 复核）。

### 5.3 路径与信任

**多根 PathPolicy**（一次实现，fs/attachment/editor/git 全部复用）：

```text
readRoots  = projectRoots + codeRoots + resultsDirs
writeRoots = authoring.roots（解析后），且必须匹配 include、不匹配 exclude
deny       = .git/**, .venv/**, node_modules/**, output/**, 二进制, > 2MB 文本
```

规则：Windows 大小写不敏感前缀比较；POSIX realpath；拒绝 `..`、绝对路径、
symlink 逃逸；UNC 仅在清单显式声明时允许；写入前检查目标文件可写（属性 + ACL 探测），
不可写时把 `edit.text` 降级为只读并给出原因。

**信任模型**：

```text
安装记录（app 数据目录 engines.yaml）
{ id, path, manifestHash, adapterEntryHash, trustedAt, trustedBy }

项目 pin（项目配置）
{ engineId, version, manifestHash, allowDrift: bool }
```

- 首次启用引擎：弹窗展示 `command / cwd / authoring roots`，确认后写入信任记录；
- 清单或适配器入口 hash 变化 → 重新确认（团队仓库改清单等同于改代码，这是必要的摩擦）；
- 运行快照写入 `manifestHash`，结果可归因；
- 只读引擎（共享盘/Program Files）→ `edit.*` 关闭，UI 明确「该引擎只读」。

### 5.4 编辑子系统（P3 的落地）

**RPC 新增**

| 方法 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `fs.writeText` | `root, path, text, expectedVersion, create?, eol?, encoding?` | `{version, size, mtimeMs, backupId}` | 乐观锁；冲突返回 `E_CONFLICT` + 当前 version |
| `edit.undo` | `root, path` | `{version, restored}` | 单步回滚到最近备份 |
| `cases.create` | `engineId, templateId, fields, target?` | `{caseKey, file, line, version}` | 渲染模板 → validate → 写 → 单文件 collect |
| `cases.validate` | `engineId, file, text?` | `{ok, diagnostics[], cases[]}` | 保存前校验 |
| `git.diff` | `root?, path?` | `{patch, stats}` | 编辑后审查（现有只有 status） |

**行为约定**

- 原子写：同目录临时文件 + `os.replace`；保留文件 mode；失败不留半文件；
- 编码/EOL/BOM：沿用 `fs.readText` 返回的 `eol`；默认 UTF-8 无 BOM；不改用户换行风格；
- 乐观锁：`expectedVersion` 与当前 `version` 不一致 → 不写，返回冲突与两侧 hash；
  UI 提供「对比/覆盖/放弃」，绝不静默覆盖；
- 自写抑制：宿主记录 `(path, hash, mtime, ts)`，2 秒内匹配的 watcher 事件忽略，
  然后主动触发单文件 `collect`，避免「保存 → 全量重建 → 编辑器内容被刷新」；
- 备份：`.autotest/edits/<session>/<file>.<iso>` 保留最近 N 份（非 Git 项目的兜底）；
- dirty 语义：运行默认用**磁盘内容**；缓冲区有未保存修改时提示
  「保存并运行 / 运行磁盘版本 / 取消」，不静默；
- diagnostics：保存后 inline 标注；`run.start` 前再校验一次；
- 编辑器：CodeMirror 6（python/typescript/yaml 语法高亮），无编辑能力时只读 + 外部打开；
- AI：只产出 diff 预览，apply 走同一条写入路径（不在编辑器里直接改 DOM）。

### 5.5 适配器协议 v2

方法与事件（NDJSON / JSON-RPC 2.0 / 每引擎实例一个进程）：

| 方法 | 参数 | 返回 | 新增 |
|---|---|---|---|
| `hello` | `{protocolVersion}` | `{protocolVersion, engine:{id,version}, capabilities[], limits}` | 保留 |
| `collect` | `{mode, files[], expectedHashes, options}` | `{cases[], dataGroups?, warnings[], stale[]}` | 用例加 `key` + `locator` |
| `validate` | `{files:[{uri, text?, version?}], mode:"save"\|"run"}` | `{ok, diagnostics[]}` | **新增** |
| `templates` | `{}` | `{templates:[{id,name,fields[],targetPattern}]}` | **新增**（T2） |
| `doctor` | `{}` | `{checks:[{name, ok, message, detail}]}` | **新增** |
| `run` | `{runId, targets[], filters, env?, extraArgs, timeoutSec, label}` | `{runId, startedAt}` | 保留 |
| `cancel` | `{runId}` | `{ok, forced?}` | 保留 |
| `results` | `{since?}` | `{runs[], warnings[]}` | 保留 |
| `shutdown` | `{}` | `{ok}` | 保留 |

事件：`run.log`、`run.case`、`run.finished`、`warning`（沿用 v1）。
用例返回值增加：

```json
{
  "key": "TestCreateUser::test_create_user_success",
  "locator": { "file": "tests/api/test_example.py", "line": 48 },
  "ranges": { "body": [47, 69] },
  "title": "创建用户-成功场景",
  "tags": ["api"],
  "params": []
}
```

- `key` 是**稳定身份**（跨文件移动/改行不变，由适配器保证）；
- `locator` 是**可重新解析的位置**，编辑/移动后由下一次 `collect` 刷新；
- 宿主用 `key` 关联 lastRun/历史/AI 上下文，用 `locator` 做跳转与高亮。

错误码新增：`E_CONFLICT`、`E_READONLY`、`E_NOT_AUTHORABLE`、`E_VALIDATION`、
`E_TOOLCHAIN`、`E_UNTRUSTED`、`E_ENGINE_PROTOCOL`（其余沿用 v1）。

### 5.6 能力/编辑模式矩阵

| 能力 | 用例页 | 编辑 | 数据页 | 运行中心 | 项目页 |
|---|---|---|---|---|---|
| `catalog` | 列表/搜索/详情 | — | — | 结果↔用例对齐 | 用例数 |
| `run` | 行内运行 | — | — | 重跑/取消 | 运行可用 |
| `results` | lastRun | — | — | 全部 | 结果来源 |
| `artifacts` | — | — | — | 附件预览 | — |
| `data` | 数据引用 | 数据 YAML 可编辑 | 数据页 | — | 数据目录 |
| `watch` | 实时 | 保存后增量刷新 | 实时 | 自动出现新运行 | — |
| `validate` | — | 行内诊断/保存前拦截 | YAML 校验 | 运行前拦截 | — |
| `edit.text` | — | 编辑器可写 | 可写 | — | 引擎可写 |
| `edit.create` | 新建按钮 | 模板表单 | — | — | — |

只读引擎：编辑器降级为只读 + 「在外部编辑器打开」，`edit.*` 不显示。

### 5.7 内置引擎的分发（P2）

```text
<app-resources>/engines/builtin-pytest/
├─ autotest.engine.yaml        # kind: builtin, codeRoot: "."
├─ adapter/                    # 协议实现（Python）
├─ framework/                  # src/、pages/ 等库（只读）
└─ templates/                  # 脚手架 + 用例模板（T2）
```

- **app 管理运行时**：随包 Python 环境（或用户指定解释器），版本与 app 对齐；
- **项目侧脚手架**：首次启用时把 `conftest.py`、`tests/`、`test_data/`、
  `pyproject.toml` 片段生成到项目，记录 `scaffold.version`；
- **升级**：框架随 app 升级；项目资产不动；模板变更时提示「脚手架可升级」；
- **编辑**：只写项目侧（`authoring.roots` 指向 project），不可能写进资源目录；
- **备选**：把引擎复制进项目（用户可改框架，但升级断链）——作为高级选项提供，
  不作为默认，否则「内置引擎随 app 升级」和「用户可编辑」永远二选一。

### 5.8 sidecar 改造清单

| 现有 | 改造 |
|---|---|
| `services/engine.py` | 拆 `engines/manifest.py`（v2 清单解析）、`engines/registry.py`（安装/信任/pin）、`engines/host.py`（进程/能力/生命周期）、`engines/toolchain.py`（探测/PATH） |
| `services/jobs.py` | 命令构造改为适配器 `run`/L2 模板；`Job` 增加 `engineId`；运行前 validate；运行快照 |
| `services/semantic/providers.py` | 改为 `EngineHost.collect`；spawn 清单入口而不是写死 `scripts/semantic_worker.py` |
| `services/semantic/model.py` | `include` 来自清单；新增 `capabilities` 映射；用例 payload 加 `key/locator` |
| `services/watch.py` | 监听根来自 `watch.include`（含项目外引擎根）；自写抑制 |
| `services/files.py` | 多根 PathPolicy；新增写方法（原子/CAS/备份） |
| `methods/fs.py` | `fs.writeText`、`edit.undo` |
| `methods/run.py` | `run.attachment` 边界改为 `results.dir`；`run.start` 增加 engineId/validate |
| `methods/project.py` | 解析 `engineRef`；`project.validate` 改为「清单/信任/工具链/能力」四项检查 |
| `services/git.py` | 按根选择仓库；新增 `git.diff` |
| `engine/scripts/*` | 保留为内置引擎适配器的实现（Allure/JUnit 解析、pytest 收集），抽成可复用模块 |

协议文档 `docs/sidecar-protocol.md` 升 `PROTOCOL_VERSION=3`，方法表与事件同步。

### 5.9 版本

- 清单 `schemaVersion=2`（v1 清单不兼容，直接拒绝并提示）；
- 适配器 `protocol=1`（新增方法算兼容，删改语义升级版本）；
- 用例/运行模型 `schemaVersion=2`（加 `key`/`locator`/`engineId`）；
- sidecar RPC 协议 `3`。

---

## 6. 实施计划

| 阶段 | 内容 | 验收 | 估算 |
|---|---|---|---|
| P0 地基 | `EngineAdapter` 接口、多根 PathPolicy、`engineId`+`caseKey` 预留、保持现有行为 | 现有测试全绿；行为不回退 | 5~6 人日 |
| P1 包/项目分离 | 清单 v2、注册表、pin、声明式运行（C 档）、JUnit 解析 | 外部目录引擎能注册、能跑、能看结果 | 10~12 人日 |
| P2 协议 + 内置引擎 | 适配器协议、内置适配器、能力协商、UI 降级 | 内置引擎全部页面可用；假适配器 conformance 通过 | 15~18 人日 |
| P3 编辑 | 写 API、CAS、编辑器、模板新建、validate、自写抑制、备份、Git diff | 改→校验→保存→增量刷新→运行闭环；冲突不丢数据 | 15~20 人日 |
| P4 外部引擎体验 | toolchain/doctor、信任/hash、只读探测、缺失降级 | 缺 node/java 有可操作提示；换机器缺失不崩 | 6~8 人日 |
| P5 只读导入 | 结果目录导入、空态引导 | 指向 CI 产物即可浏览 | 4~5 人日 |

合计约 **55~69 人日**（不含 E-B 声明式用例 DSL，后者 +30~50 人日，需单独立项）。

**P3 验收要点**

1. 保存触发单文件重建，不触发全量；编辑器光标/滚动不被重置；
2. 两处同时改同一文件：后保存者收到 `E_CONFLICT`，可对比/覆盖/放弃，不静默丢改动；
3. 保存前 validate 失败：文件不落盘（V1 支持时），或落盘后自动回滚（V2）；
4. 只读引擎/只读盘：编辑器只读，新建/保存按钮禁用并说明原因；
5. 写入 `.git/`、`.venv/`、结果目录、authoring 之外的路径：一律 `E_NOT_AUTHORABLE`；
6. 关闭应用再打开：未提交的修改仍在（磁盘），备份可回滚；
7. 未保存就运行：明确提示，不静默用旧内容。

---

## 7. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 编辑被理解成「表单化任意代码」 | 预期落空、工期失控 | 文档明确 T1/T2/T3；T3 独立立项；UI 文案写明「源码编辑」 |
| 外部引擎不可写/共享只读 | 编辑功能对这类引擎不可用 | 可写探测 + 只读降级 + 外部编辑器兜底 |
| 清单在项目外可被替换 | 执行任意代码的信任面扩大 | 安装级 hash 信任 + 变更确认 + 运行快照记录 hash |
| 多根路径校验遗漏 | 越界读写 | PathPolicy 单一实现 + 针对性测试（symlink/UNC/大小写/`..`） |
| 编辑与 watcher 抖动 | 内容被刷新、重复重建 | 自写抑制 + 单文件 collect + 去抖 |
| 内置引擎运行时打包 | 安装包体积、平台差异 | 复用现有 venv 策略；用户可指定解释器；doctor 明示 |
| 协议/模型演进 | 第三方适配器碎 | conformance 测试 + 版本号 + 只增不改语义 |

---

## 8. 待决策

1. **内置引擎分发**：只读框架 + 脚手架（推荐）vs 复制进项目（可改框架、升级断链）。
2. **T3 声明式用例是否立项**：若立项，选 B1 解释器 / B2 代码生成 / B3 适配器执行；
   不立项则明确「编辑 = 源码编辑 + 模板新建」。
3. **新建/移动范围**：本期只支持「新建用例文件」还是也要「在已有文件追加 / 重命名 / 移动」
   （移动涉及 import、conftest、包结构，风险高）。
4. **数据页是否也可编辑**（YAML 结构化编辑比用例代码简单，可先做）。
5. **AI 编辑**：接入真实模型产出 diff，还是沿用现有模板化 AI 面板。
6. **共享引擎只读挂载**是否需要一等支持（多人共用引擎目录、无写权限）。

---

## 附录 A：清单示例

**A.1 自包含（用户自己的 pytest 仓库，引擎与用例同仓）**

```yaml
schemaVersion: 2
id: "team-pytest"
name: "团队 pytest 仓库"
kind: project
codeRoot: "."
adapter: { command: ["python", "-m", "team_engine.adapter"], cwd: "." }
authoring:
  roots:
    - { root: "engine", include: ["tests/**/*.py"] }
    - { root: "engine", include: ["test_data/**/*.yaml"] }
capabilities: [catalog, run, results, artifacts, data, watch, validate, edit.text]
results: { format: "allure", dir: "engine/output/allure-results" }
```

**A.2 外部安装（引擎共享目录，项目只挂引用）**

```yaml
# 项目配置
engine:
  id: "acme-pytest"
  version: "2.1.0"
  manifestHash: "a1b2c3d4"
```

```yaml
# <共享盘>/acme-engine/autotest.engine.yaml
schemaVersion: 2
id: "acme-pytest"
name: "ACME 引擎"
version: "2.1.0"
kind: installed
codeRoot: "."
adapter: { command: ["python", "-m", "acme_engine.adapter"], cwd: "." }
authoring:
  roots:
    - { root: "project", include: ["tests/**/*.py"] }
capabilities: [catalog, run, results, watch, validate]
```

**A.3 只读导入（CI 产物）**

```yaml
schemaVersion: 2
id: "ci-junit"
kind: installed
capabilities: [results]
results: { format: "junit", dir: "build/test-results/test" }
```

## 附录 B：写入与冲突

```json
// 请求
{"jsonrpc":"2.0","id":7,"method":"fs.writeText","params":{
  "root":"project","path":"tests/api/test_example.py",
  "expectedVersion":"9f2c1a77","text":"...","eol":"\n"}}

// 成功
{"jsonrpc":"2.0","id":7,"result":{"version":"c41e0b93","size":11449,
  "mtimeMs":1765450000123,"backupId":"edits/20261210T2230/9f2c1a77"}}

// 冲突（文件在打开后被外部修改）
{"jsonrpc":"2.0","id":7,"error":{"code":-32012,"message":"FS_FAILED",
  "data":{"code":"E_CONFLICT","path":"tests/api/test_example.py",
          "expectedVersion":"9f2c1a77","currentVersion":"5d0be201"}}}
```

## 附录 C：适配器骨架（最小）

```python
import json, sys

CAPS = ["catalog", "run", "results", "watch", "validate"]

def reply(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n"); sys.stdout.flush()

def handle(method, params):
    if method == "hello":
        return {"protocolVersion": 1,
                "engine": {"id": "acme-pytest", "version": "2.1.0"},
                "capabilities": CAPS}
    if method == "collect":
        return {"cases": collect(params.get("mode"), params.get("files") or []), "warnings": []}
    if method == "validate":
        return {"ok": True, "diagnostics": []}
    if method == "run":
        return {"runId": params["runId"], "startedAt": now_iso()}
    if method == "cancel":
        return {"ok": True}
    if method == "shutdown":
        raise SystemExit(0)
    raise KeyError(method)

for line in sys.stdin:
    msg = json.loads(line)
    try:
        reply({"jsonrpc": "2.0", "id": msg["id"],
               "result": handle(msg["method"], msg.get("params") or {})})
    except Exception as exc:  # noqa: BLE001
        reply({"jsonrpc": "2.0", "id": msg["id"],
               "error": {"code": -32000, "message": "ENGINE_ERROR",
                         "data": {"code": "E_ENGINE_CRASH", "detail": str(exc)}}})
```

`collect` 的每条用例必须返回 `key`（稳定）与 `locator`（文件/行），
否则编辑后的历史与 AI 上下文无法对齐——这是 v2 相对 v1 最容易漏掉、代价最高的一条。
