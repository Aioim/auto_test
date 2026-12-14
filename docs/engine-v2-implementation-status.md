# 引擎可扩展 v2.1 实现状态

> 对照 [engine-extensibility-v2.md](engine-extensibility-v2.md) 的落地清单。
> 更新于 2026-12-14。

## 总览

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 契约 | JSON Schema、协议版本、conformance | 完成 |
| P1 L0/L1 | 无引擎打开、命令运行、junit、join、账本 | 完成 |
| P2 Analyzer | 懒启动、信任门、失效、globalInputs | 完成 |
| P3 UI | 瘦投影直读、运行详情（兼容桥后来已删除） | 基本完成（见差异） |
| P4 Go/Java | 参考 Analyzer + conformance | 完成（静态解析） |
| P5 数据/编辑/Executor | rows、create 入口、Executor steps | 完成（数据组结构化编辑 UX 仍缺；YAML 源已支持整文件文本编辑） |

## 用例链路优化（2026-12-14）

- 引擎 case payload 投影 `locator` 的完整定义范围（装饰器首行到函数末行），并在 traits 中携带 feature / story / severity / doc / fixtures / skip；源码细字段（decorators / signature / defLine）留在完整 unit。
- 宿主瘦投影与前端映射恢复上述元数据；源码切片与高亮改用完整范围。
- 用例模块树按真实相对目录递归生成（支持任意根/根级文件）；套件由 marker 优先推导，未知归 `other`。
- 新建模板改为纯 pytest，支持 `label` / `help`、显式 `name`、`{{field}}` 字符串字面量转义与创建前 syntax 校验；内置清单移除无效 tags。
- 内置 validate 对 collect 返回明确不支持；用例代码保存后做非阻断语法提示。
- 批量运行前后端限制 100 条；标题启发式仅唯一命中，歧义结果进 unmatched。

## 模块落点

| 文档模块 | 代码 |
|---|---|
| `protocol/` | `autotest_core/protocol/{frames,version,rpc}.py` |
| `engines/` | `engines/manifest.py`、`registry.py`、`trust.py`、`preflight.py` |
| `project/` | `project/file.py` |
| `workspace/` | `workspace/{index,service,plan,watcher}.py` |
| 新建/编辑 | `methods/cases.py`（`cases.templates` / `cases.create`）+ `features/cases/components/create-case-dialog.tsx` |
| `analysis/` | `analysis/{client,lifecycle,units,executor}.py` |
| `execution/` | `execution/{command,runner,pipeline,service,platform}.py` |
| `results/` | `results/{join.py,parsers/junit.py}` |
| `ledger/` | `ledger/store.py` |
| conformance | `conformance/{runner.py,fake_adapter.py,run_all.py}` + profiles/fixtures |
| 参考引擎 | `engine/analyzer_v2`、`engine/analyzer_v2_go`、`engine/analyzer_v2_java` |

## 验收清单（§11）

| # | 验收 | 覆盖 |
|---|---|---|
| 1 | hello minor/字段不同、major 不同拒绝 | `test_protocol_version`、`test_acceptance_v2` |
| 2 | 新增文件出现在用例树 | `test_acceptance_v2`、watcher 单测 |
| 3 | 改 Base 文件 cases 全量 | `plan_changes` + `test_acceptance_v2` |
| 4 | analysis.schema +1 旧缓存不复用 | `test_engine_v2_rpc`（自动刷新 + reload） |
| 5 | Go junit 关联，改名 unmatched | `test_results_join`、`test_acceptance_v2` |
| 6 | Java 参数化 `[1]` 关联 | `test_results_join`、`test_acceptance_v2` |
| 7 | 运行期间结果目录不循环 | `test_workspace_watcher`、`test_acceptance_v2` |
| 8 | 无 data 引擎不报错、不 spawn | `test_workspace_service`、`test_acceptance_v2` |
| 9 | 连续保存合并为一次 analyze(files) | `PollingWatcher` 去抖 + `test_workspace_watcher` |
| 10 | 未信任不 spawn | `test_engine_v2_rpc` |
| 11 | 2 万条 cases 传输 <1MB | **达标**：0.72MB（文件级去重）；`test_projection_size` |
| 12 | 旧 appData 自动归档；旧 project.yaml 报错 | `test_appdata`、`test_project` |
| 13 | Windows `.cmd` 启动、元字符拒绝 | `test_execution_command`、`test_execution_runner` |

## 已解决（原差异 #1、P5 的 create/steps）

**投影体积**：按方案 A 做文件级去重——`keyPrefix` 提到 unit、`locator.uri` 等于 unit `uri`、`title` 与 key 末段同名时省略、`traits` 只带非空 `tags`。2 万条实测 **0.72MB**（原 2.1MB）。残余边界：每条用例都带独立标题时 1.16MB，属标题本身的信息量；超过需要时按文件分片。

**新建入口**：`cases.templates` 把 `authoring.create[]` 与可写入的根交给 UI，用例页「新建」按模板渲染表单、走 `cases.create`，成功后重算 cases 并把列表范围切到新文件（`test_cases_templates`、`create-form.test`）。

**Executor steps**：`run.finished` 的 `cases[].steps` 支持嵌套、参数与附件；case/step 附件会抄进运行目录（`{name,path,size,mime}`），`workspace.runs` 归一化成 UI 的 `kind/source`，运行详情按 `runId` 从账本读附件（`test_run_service_v2`）。

## 已知差异

1. ~~**v1 兼容层仍保留**~~：v1 服务栈与 UI 兼容桥都已删除（见下两节）；`schemaVersion: 1`
   项目按 §12 拒绝。
2. **Go/Java Analyzer 是静态解析**：不执行 `go list`/JUnit Platform collection；参数化实例靠运行结果 + 标题启发式关联。
3. **P5 未完成项**：数据组的结构化编辑 UX（行内改字段 / 增删参数行）；YAML 源「整个文件」
   默认就是编辑器（与用例页一致，停顿后自动保存），「当前组」仍只读。
4. ~~**内置 `engine/` 仍是 v1**~~：已迁到 v2（见下节）。

## 内置引擎 v2（2026-12-11 晚）

`engine/` 已从「v1 清单 + worker 传输」迁到 v2 契约，参考实现见
`engine/scripts/adapter_v2.py` 与 `engine/autotest.engine.yaml`：

- 清单：`schemaVersion: 2`、`protocol: "2.1"`、`language` / `runtime` / `analysis` /
  `execution` / `authoring` / `watch` 全部按 §5 声明；能力由结构推导（cases/data/run/
  results/edit/validate/create）。
- 适配器：`hello / analyze / rows / validate / doctor / shutdown`，复用
  `scripts/semantic` 的 pytest 收集与 YAML 扫描；case unit 输出
  `key/title/locator/resultKeys/runTarget/traits`，data unit 输出
  `id/name/source/columns/rowCount/labels/desc/form`。
- 结果关联：case `resultKeys` 统一为 `junit:<classname>#<name>`，与
  `results/parsers/junit.py` 对齐；真机运行 10 条 → `passed=10`、`unmatched=0`。
- 项目文件：`engine/autotest.project.yaml` 改为 `schemaVersion: 2`（cases=`tests`、
  data=`test_data/test_cases`、code=`src`），引擎根与项目根可分离。
- 宿主：
  - `{python}` 占位符（`engines/toolchain.py`）用于 `analysis.adapter.command`、
    `runtime.tools[].probe` 与 `execution.argv`：解析顺序
    `AUTOTEST_PYTHON` → 项目 `.venv` → 引擎 `.venv` → 当前解释器（非 frozen）→ PATH。
  - 启动时把内置引擎登记进 v2 注册表（`RegistryV2`）并只在「记录缺省或由本应用为同一目录
    签发」时自动信任（`app._seed_builtin_v2`）。
  - DataGroup 增加可选 `desc` / `form`（宿主校验 + 投影 + 前端 `v2.ts`），避免数据页
    丢失描述与列表/映射形态。
- 打包：`pack_engine.py --check` 改为校验 `scripts/adapter_v2.py`；不再要求 v1 worker。
- 测试：`test_cross_root.py` / `test_packaged_engine.py` 改为 v2 注册表 + v2 项目文件 +
  `workspace.get` 断言（引擎根 ≠ 项目根、打包引擎服务外部项目）。

**真机验证（本机，`project.open → workspace.get → run.start → 账本`）**：

```
open    schemaVersion=2, engine=builtin-pytest
cases   55 units（708 条用例）
data    9 组；rows 按 group 分页返回
run     tests/unit/test_semantic_cache.py → succeeded, counts.total=10, passed=10, unmatched=0
ledger  workspace.runs 返回 1 条运行，明细含 cases/附件
```

## v1 服务栈删除（2026-12-12 凌晨）

v2 落地完成后，v1 主机栈已整体删除，sidecar 现在只走 v2：

- 移动（保留为共用工具）：`services/engines/path_policy.py` → `autotest_core/path_policy.py`
  （改为按 `ProjectRootV2` 校验），`services/engines/yaml_min.py` → `autotest_core/engines/yaml_min.py`。
- 删除 22 个源文件：`services/engines/`（host/ledger/manifest/registry/trust/runtime/profile/
  preflight/protocol/run/results/units/project_file/issues）、`services/semantic/`
  （issues/model/store）、`services/workspace.py`，以及 `engine/scripts/{adapter.py,
  semantic_worker.py}` 与 `engine/scripts/semantic/worker.py`。
- `Context` 去掉 `registry/trust/workspace/runs/engine/require_*`；methods 的 v1 分支全部删除；
  `project.open` 改为 v2-only：`schemaVersion: 1` 返回
  `-32002 SCHEMA_V2_REQUIRED` + `data.code=E_SCHEMA_V2_REQUIRED`；`project.init` 默认且只生成 v2。
- 信任闸门改读 `workspace_v2.trust_state`（同一把锁、同一错误码）；`project.info` /
  `engine.logs` / `doctor` 等只描述 v2 注册表、信任与工作区。`git.status`/`git.diff` 在没有
  打开项目时返回 `E_PROJECT_NOT_FOUND`（不再回落到引擎根）。
- 测试：v1-only 的 17 个文件删除，其余夹具改为 v2（`make_v2_project` / `trust_engine`）。

**验证（同机复跑）**：

```
sidecar unittest  117 passed（3 skipped，原 273）
sidecar pytest    432 passed（3 skipped）
engine pytest     644 passed（原 660，删掉 v1 adapter/worker 测试）
ruff / mypy       all checks passed / 68 + 138 files
conformance       python / go / java PASS
desktop           npm run check 通过
rust              cargo check 通过（0 warning）
真机 smoke        project.open→workspace.get→run.start：52 case units、9 data 组、
                  10 passed、unmatched=0
```

## UI 兼容桥删除（2026-12-12 凌晨）

`workspace/compat.py`（672 行）删除，sidecar 不再产出任何 UI 形状：

| RPC | 现在返回 |
|---|---|
| `workspace.open` | v2 清单：`schemaVersion / workspaceId / projectRoot / engineRoot / engine{id,version,root} / roots / available / version / workspaceVersion / watching / trust` |
| `workspace.git` | 宿主 `services.git.status(projectRoot)` 原样透传（`files: [{path,index,worktree,status}]`） |
| `workspace.runs` | 账本索引 `{version, generatedAt, index: RunIndex, warnings, unchanged?}`（`results/index.py::build_index` 唯一生产者，`run.history` 返回同一文档） |
| `workspace.delta` / `workspace.refresh` / `workspace.changed` | `{workspaceId, workspaceVersion, ts, reason, versions, changed}`，`changed` 只报变化的域 |
| `workspace.cases` / `workspace.data` | **删除**（前端早就不调用；读 `workspace.get`） |

前端承接展示映射，同时删掉 v1 阶段的状态机：

- `v2.ts`：新增 `gitFromV2`（porcelain 两列 → 生命周期标签、HEAD/分支/远端字段）。
  cases/data 映射保持原规则，`workspace.open` 载荷本身即 store 的清单形状。
- `store.ts`：不再轮询构建进度、也不再合并构建状态——`workspace.get` 阻塞到分析
  完成；收到 `workspace.changed` 只按 `changed` 重读对应域（`ensureData/ensureCases/
  ensureGit/ensureRuns`），`workspace.build` 的 `running/ok` 用于"重建中"指示，`error`
  时页面显示错误横幅（`markError`）。
- `store-core.ts`：`reduceDelta`/`applyCasesDelta`/`applyDataDelta` 换成
  `applyWorkspaceDelta`（只推进版本）+ `changedKinds` + `withData`（整域替换，同版本
  复用旧切片，保住选择/筛选/滚动位置）。
- `types.ts`：删 `CasesDelta`/`DataDelta`/`BuildInfo.build`/`retryAfterMs`/`E_NOT_READY`，
  `WorkspaceManifest` 换成 v2 清单形状。
- `client.ts`：删 `workspaceSchema` 分支与 `asBuildInfo`；`project.init` 不再暴露
  `schemaVersion: 1`（v1 已被拒绝），「项目」页合并成一个「生成 v2」按钮。
- 顺带清理：`engine/scripts/semantic/{git,runs}.py` 与它们的 v1 单测删除（只被彼此引用）。

**验证（同机复跑）**：

```
sidecar unittest  117 passed（3 skipped）
sidecar pytest    447 passed（3 skipped，24 subtests）
engine pytest     656 passed（17 skipped，3 deselected）
ruff / mypy       All checks passed / 68 files OK
desktop           npm run check 通过（typecheck + oxlint + 前端单测 + vite build）
rust              cargo check 通过
真机映射探针      .tmp/dump_ws_payloads.py + .tmp/map_probe.ts（本机脚本，.tmp/ 未入库）：
                  真实 payload 走真实 v2.ts → open v2:E:\Code\auto_test\engine、
                  cases 50 文件/676 行、data 9 组/19 行、git 5000 文件（MAX_FILES 截断）、
                  runs 2 条（含 10 个 case 结果）、delta/refresh 同形
真机运行          run.start（tests/unit/test_semantic_cache.py）→ 10 passed、unmatched=0、
                  workspace.runs 的 Run 条目 cases=10 / suites=1 / passRate=100%
```

口径说明：`workspace.refresh` 显式给出 `kinds` 时只重建 cases/data；只点 `git`/`runs`
的请求不重建分析域（`changed: {}`），空数组按历史语义等于"全部"。

## 优化轮（2026-12-12 上午）

依据一轮代码审视（真机探针 + 四个并行审视），修掉 v2 迁移遗留的行为错误，并统一契约。
不再考虑历史兼容：能删的旧形状/旧参数直接删。

**协议与 sidecar**

| 变更 | 说明 |
|---|---|
| `workspace.open` 增 `python` | 引擎 `{python}` 解析到的解释器；前端拼「复制运行命令」不再假设 `cd engine; .venv\\...` |
| `workspace.open.engine` 增 `profile` | `readonly/runner/authoring/full`，由 `EngineManifest.profile(trusted=…)` 单点计算 |
| `project.open` / `project.info` 的 `project.engine` | 不再恒为 `null`：`{id,name,version,kind,root,trusted,profile}`，`projectFile`/`python` 字段删除 |
| `workspace.get` | 两分支同形，恒有 `trusted`；`available` 只表示引擎能力 |
| `workspace.rows` | **删除**（与 `workspace.data.rows` 形状不同、只有后者被文档化） |
| `run.attachment` | 只接受 `runId` + `path`（v1 的 `dir/source` 已删） |
| `run.import` | 只支持 junit；相对目录按项目根解析；返回账本记录（不是 `runId`） |
| `run.finished` | 增 `exitCode`/`durationMs`；`run.log` 不再逐行发事件 |
| `engine.register` | `replace` 参数生效（此前 `... or True` 恒覆盖） |
| `edit.undo`/`draft.*` | 删除无意义的 `schemaVersion: 1` |
| `ERROR_CODES` | 补 `E_UNSUPPORTED/E_UNSUPPORTED_FILTER/E_RESULTS`；`tests/test_error_catalogue.py` 钉住「发射的码必须登记」 |
| git 截断 | 5000 上限改为「已跟踪改动 → 未跟踪 → 忽略」排序后截断（pnpm store 曾吃掉全部配额） |
| data 投影增 `dataRoot` | 项目相对的 testData 根；前端据此把 unit uri 换算成页面使用的数据根相对 `file` |
| data group 增 `bindings` | 引用该 group 的测试函数（`testFile/className/testName/markerLine/params/fixtures`），由适配器在分析时 join；缺字段=引擎不提供，空数组=确实没有引用 |

**运行时 bug**

- `workspace.get` 每次都会 `watcher.start()` → `prime()`，把排队中的文件变更清空。
  现在 `prime` 只在监听真正启动时跑一次（`test_start_is_idempotent_and_never_reprimes`）。
- 分析器关闭时漏关 stdout/stderr 管道（ResourceWarning / 句柄泄漏）。
- Rust stderr 排空线程遇非 UTF-8 字节即退出 → 改为 `read_until` + lossy 解码。
- 生产 CSP 不再包含 Vite HMR 源（`devCsp` 单独给开发用）。
- `open_path` 增加项目根约束（`project_root` 必填，canonicalize 后必须在根内），并去掉
  `ShellExecuteW` 时代已无必要的元字符黑名单。

**前端**

- `gitFromV2(raw, projectRoot)`：仓库相对路径 → 项目相对路径（项目根是仓库子目录时，
  用例/数据页的 Git 徽标此前 0/50 命中，现在命中真实改动）；`truncated` 透传并显示警告。
- `FileSourceCache` 按工作区命名空间分桶、切换项目整体清空；`reloadKey` 跟随 cases/data
  投影版本，外部编辑后面板会重读。删除 v2 不存在的 `sourceHash` 伪契约。
- store：force 刷新命中在途请求时排队补跑（`pendingForce`），响应版本落后时丢弃并重取；
  `runsError` 独立错误槽；delta 不再清除 `refreshing`；`workspace.build` 的 `error` 显示横幅；
  `workspace.closed`（从不发送）分支删除；窗口聚焦时补读 Git。
- **引用关系修复**：引擎 `_bindings_of_tree` 之前把 marker 解析出的 `file`/`group` 丢掉，
  导致 v1 的 join 键恒为 `None#None`（引用测试从未生效）；现在 seed 带上两者，适配器按
  `file#group` join 到 data unit 并下发 `bindings`。前端数据页恢复「引用测试」与
  bound/orphan 筛选；用例页的「数据」页签与 bound 筛选由 store 从同一份 bindings 反推。
- 用例 nodeid 解析修正：pytest 的 `file::Class::func[param]` 之前 className 恒 null、
  func 带参数后缀；现在正确拆出 class/param，参数实例共享同一函数定义（也用于绑定匹配）。
- 用例行 `lastRun` 从最新一次运行账本推导（v2 投影没有该字段）。
- 数据组路径修正：v2 的 `file` 改为数据根相对（`dataRoot` 由 `workspace.get` 提供），
  `path` 不再被二次拼接；YAML 面板、文件树、Git 状态用的是同一条路径。
- 引擎不提供 cases/data 时，用例页给「当前引擎不提供用例」面板、数据页给横幅，
  不再把能力缺失显示成「0 条」。`WorkspaceState.available` 来自 `workspace.open`。
- 删掉伪造的索引元信息：用例索引 chip/AI 面板此前展示映射时的 `generatedAt`、
  空 `env`、`pytest: "v2"`、写死的「tests/unit + tests/api」；`CaseIndexMeta` 只留
  `fileCount/caseCount`，运行页签改为「账本最近一次结果」。
- 运行中心：空账本加载态与真实空态分开；结论/失败数用 `counts`（「10 条 unknown」不再显示
  「全部通过」）；重跑命令用账本记录的 argv；`run.index` 改为时间顺序（1 = 最早）；
  套件耗时标注为「用例耗时之和」；`run.attachment` 的死回退与 Allure 口径文案删除。

**第三轮补齐（界面真实化 + 可运行）**

- 侧栏/标题栏删掉原型假数据：工作台、基线/漂移、清理三个未实现入口删除；标题栏的
  永久「通知」红点删除；「诊断」改为真正调用 `engine.doctor`（信任 + 工具链检查），
  结果按通过/失败项提示。
- 用例页新增「运行选中」：调用 `run.start`（targets 取 `CaseRow.runTarget ?? id`），
  `run.status` 轮询、完成后自动刷新运行账本（`workspace.changed`/`run.finished` 之外
  再加一次显式 `ensureRuns`）；运行中可「停止运行」（`run.cancel`）。引擎没有 execution
  能力时入口隐藏。
- `workspace.get(cases)` 的瘦投影在 `runTarget != key` 时下发 `runTarget`，前端不再为
  每条用例额外请求 `workspace.unit`。
- 运行中心与用例详情不再展示 v2 不存在的字段：`RunCase` 删除 `historyId`/`thread`/
  `fileSource`；`results/index.py` 同步删除；用例详情底部改为「运行账本记录 · 文件」。
- 数据/用例树与页头去掉 v1 路径文案（`engine/tests/**`、`engine/test_data/test_cases`），
  改用 `activeDataRootPath()` / 项目相对路径。
- `docs/run-center-page.md` 标注为 v1 历史文档。

**验证（同机复跑）**

```
sidecar unittest  118 passed（3 skipped）
sidecar pytest    456 passed（3 skipped，24 subtests）
engine unit       628 passed（-m "not e2e and not network and not db"）
conformance       python / go / java PASS
ruff / mypy       All checks passed / 68 files OK
desktop           npm run check 通过（typecheck + oxlint + 6 组前端单测 + vite build）
rust              cargo check 通过
watcher 探针      .tmp/probe_watcher_prime.py：第二次 get 后批次仍送达（修复前会丢）
git 映射探针      .tmp/probe_git_mapping.ts：50 个用例文件命中 2 个真实改动（修复前 0 个），
                  项目根外的条目 0 泄漏，truncated=true 透出
引用关系探针      .tmp/probe_bindings.ts：9 个 group、3 个有引用、8 条参数实例行绑定成功，
                  group.file 为数据根相对、group.path 无重复前缀
运行链路探针      .tmp/probe_run_ui.py：完整 nodeid → run.start → run.status → workspace.runs，
                  final=succeeded、counts.total=1、账本条目 cases=1/suites=1
真机载荷          .tmp/dump_ws_payloads.py：open 含 python/profile；data 含 dataRoot/bindings
```

**仍待下一轮**

- 运行中心还没有「运行全部」入口（用例页已能运行选中；运行中心仍只读聚合）。
- 用例「执行」页签只展示最后一次结果，历史多次运行还需要按 run 切换。

## 运行方式

```bash
cd desktop/sidecar
python -m pytest -q
python -m conformance.run_all
```

## 门禁（2026-12-11 夜间复跑）

| 门禁 | 命令 | 结果 |
|---|---|---|
| sidecar 单测 | `python -m unittest discover -s tests -t .` | 273 passed（5 skipped） |
| sidecar lint | `ruff check --config engine/pyproject.toml desktop/sidecar` | all checks passed |
| sidecar types | `mypy --config-file engine/pyproject.toml desktop/sidecar/autotest_core` | success（86 files） |
| engine 单测 | `python -m pytest engine/tests/unit -q` | 660 passed |
| engine lint | 同上（`engine/scripts`、`engine/tests`、`engine/analyzer_v2*`） | all checks passed |
| conformance | `python -m conformance.run_all` | python / go / java 全 PASS |
| desktop | `npm run check` | typecheck + lint + 5 组测试 + build 通过 |
| rust | `cargo check` / `cargo test --lib` | 0 warning；11 passed |

### 本轮修复

1. **测试夹具的包遮蔽**（`tests/helpers.py`）：`.venv` 里 `auto_test` 的 editable install
   把仓库 `engine/` 放进了 `sys.path`，而假引擎的 `scripts/` 没有 `__init__.py`（只是
   namespace 包），`python -m scripts.adapter` 会优先命中后出现的常规包 `engine/scripts`，
   于是测试启动的是**真正的内置适配器**——18 个 v1 适配器测试因此在 `.venv` 下失败。
   假引擎现在写入 `scripts/__init__.py`，两种解释器下都是 273 passed。
2. **语义缓存的「racy clean」判定**（`engine/scripts/semantic/{cache,data}.py`）：Windows
   同一时钟刻度内的两次写入可能得到**完全相同**的 `st_mtime_ns`，同长度改写时
   `(mtime, size)` 也完全相同，只按 stat 复用会返回旧数据。新增 `cache.is_racy()`
   （修改后 2s 内的文件），命中时按内容哈希判定；覆盖 `_meta_cache_key`、数据单元
   `compute()` 与 `support_key()`，并补 3 个「同长度 + 钉住 mtime」回归测试。
3. **类型与 lint 清零**：v2 新代码遗留的 36 个 mypy 错误、55 个 ruff 问题
   （I001 / SIM105 / SIM300 / C420 / W292 / F401）全部修掉，未改行为（`contextlib.suppress`
   为等价改写）。
4. **Rust 小修**：`sidecar.rs` 删除未使用 import；`lib.rs` 的 `open_path` 测试改用
   `target/` 而非系统 temp，受限 temp 环境下也能通过。

### 环境注意

- `pytest` 的 `tmp_path` 以 0700 创建目录，在 workspace-write 沙箱下创建后立即无法访问，
  引擎单测会大面积 setup error。跑引擎单测需要完全权限，或把 `--basetemp` 指到可写目录。
- 本机 `E:\Code\auto_test\.tmp\pytest-tmp-engine`、`engine/.pytest_cache` 等历史目录
  存在访问被拒（ACL 问题），尚未修复；跑 pytest 时用 `--basetemp` 新目录 +
  `-p no:cacheprovider` 绕开。
- `desktop/sidecar` 的测试临时目录固定在 `.tmp/sidecar-tests`（见 `tests/__init__.py`），
  原因是沙箱拒绝递归删除系统 temp 目录。
