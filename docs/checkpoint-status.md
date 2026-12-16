# 检查点实施状态（滚动更新）

> **历史记录（已不反映当前实现）**：本文记录的是 sidecar 仍是桌面端数据层的检查点
> 时期，其中项目级引擎绑定、注册表、信任记录、descriptor 自动生成与 sidecar 打包
> 均已被移除。当前桌面端由 Rust 宿主直接运行，不启动或打包 Python sidecar；现行
> 架构见 [`host-architecture-v3.md`](host-architecture-v3.md)。保留本文仅用于追溯。
>
> 依据 `docs/engine-plugin-solution.md` v1.1。本文件只记录**已落地**与**待办**，
> 详细契约见 `docs/sidecar-protocol.md`。

## 已落地

### 检查点 A（契约层）

- `services/engines/`：`yaml_min`（标准库 YAML 子集）、`manifest`、`project_file`、
  `registry`（`engines.yaml`）、`trust`（`trust.json`）、`path_policy`、`preflight`、
  `runtime`、`profile`。
- `autotest.engine.yaml` / `autotest.project.yaml`（仓库内置示例项目）。
- `project.open{engineId?}` / `project.init` / `project.roots` / `project.validate`；
  `fs.*` 改 `rootId`（可省略，按项目相对路径唯一解析）；`engine.*` 管理方法。
- 删除：`detect_layout`、`AUTOTEST_ENGINE_ROOT`、`project.open(engineRoot)`、`--engine-root`。
- 协议版本重置为 `1`；watcher 只监听 authoring 根 + 结果根 + `.git`。

### 检查点 B（适配器 + 运行 + 账本）

- `services/engines/protocol`（JSON-RPC/NDJSON 客户端）、`host`（实例生命周期、入口哈希
  变更即重启、崩溃重试一次、stderr 环形日志）、`units`（收集载荷校验）。
- `engine/scripts/adapter.py`：`hello / collect / validate / templates / run / cancel /
  results / doctor / shutdown`；`run` 流式 `run.log`，结束于 `run.finished`。
- `services/engines/run` + `ledger` + `results`：运行快照、账本（50 次/2GB、附件 copy
  ≤16MB/文件、≤50MB/次）、Allure/JUnit/CTRF 解析；`workspace.runs` 读账本。
- `run.start/status/cancel/list/attachment`；删除 `services/jobs.py` 与旧 worker 传输。

### 检查点 C（编辑后端 + 前端数据层）

- `fs.writeText`（authoring 边界、CAS、原子写、EOL、写前快照）。
- `cases.validate`（适配器语法校验，只解析）、`cases.create`（清单模板渲染）。
- `edit.undo`（`.autotest/edits` 快照回滚）、`git.diff`（按根求值）。
- 自写抑制（2s 窗口）；`draft.*`（应用数据目录）。
- 前端：`features/editing/client.ts`、`lib/edit-state.ts`（含单测，已进 `check`）。

### 检查点 D（部分）

- `profile` = `readonly / runner / authoring / full`，随 `project.info` / `engine.info` /
  `engine.list` 下发；`engine.enable` 启停。
- 前端：`features/engines/{client,profile,use-engines}.ts`、
  `components/engine-list.tsx`、`engine-management-page.tsx`、
  `features/projects/project-page.tsx`、`workspace/client.ts` 的项目绑定 API。
- 路由：侧栏新增「引擎」视图；「项目配置」视图已改为基于 `autotest.project.yaml`
  的 `ProjectPage`（旧 `ProjectConfigPage` 文件仍在，供项目下拉的「添加项目」使用）。
- 运行中心类型已接受账本字段（`counts` / `importedFrom` / `importFormat`、
  `source.kind=ledger`），界面迁移尚未完成。

### 检查点 E（部分）

- `desktop/scripts/pack_engine.py`（打包 + `--check`）。
- `run.import{dir, format}`（只写账本，`source=import`）。
- `tauri.conf.json` `bundle.resources` + `sidecar.rs` 注入 `AUTOTEST_BUILTIN_ENGINE`。
- 测试：`test_packaged_engine.py`（打包 → 注册 → 信任 → 绑定）。

## 终态（2026-12-10）

本轮收尾：`docs/sidecar-protocol.md` 补齐全部 52 个 RPC 方法条目（新增 §4.7 编辑、
§4.8 监听，补 `engine.enable`、`run.import`、`git.diff`、`draft.*`、`cases.*`、
`fs.writeText`、`watch.*`），并复跑全部门禁。

```
sidecar  python -m unittest discover  → 232 passed (3 skipped)
lint     ruff check (sidecar)         → all checks passed
types    mypy (autotest_core)         → success (51 files)
desktop  npm run check                → typecheck + lint + 4 组测试 + 构建通过
rust     cargo check                  → Finished（2 条既有 warning）
```

### 各检查点结论

- **A 契约层**：完成。注册表/清单/信任/项目文件/PathPolicy/前置体检/能力 profile；
  删除路径推断与旧环境变量；协议重置为 1；localStorage 项目配置已移除。
- **B 适配器 + 运行 + 账本**：完成。进程协议、实例生命周期、账本（保留与附件策略）、
  Allure/JUnit/CTRF 解析、`run.*` 全套；真机跑通 `run.start → 解析 → 账本 → 投影`。
- **C 编辑子系统**：完成。`fs.writeText`（CAS/原子/EOL/快照）、`cases.validate`、
  `cases.create`、`edit.undo`、`git.diff`、自写抑制、`draft.*`；前端编辑器含行号、
  语法诊断、草稿恢复、冲突三选、外部打开。
- **D UI 门控 + 引擎管理**：完成。引擎页（列表/注册/信任/体检/日志/启停）、项目页
  （绑定/根/生成项目文件/最近项目）、`profile` 门控（编辑器、数据页、引擎列表）、
  外部打开；项目选择器改读 sidecar 状态。
- **E 只读导入 + 打包**：完成。`pack_engine.py`（含 `--check`）、打包产物注册/信任/绑定
  测试、`run.import`（后端 + 前端 + 运行中心入口）、Tauri resources 与
  `AUTOTEST_BUILTIN_ENGINE` 注入（`cargo check` 通过）、打包态解释器解析顺序。

### 仅剩人工验证（无代码待办）

1. 桌面端人工点一遍引擎页/项目页/编辑器/运行中心导入的交互回归。
2. 完整 Playwright/e2e 运行未执行（真机冒烟已覆盖单文件运行链路）。

**已完成（C 的界面部分）**：`features/editing/components/case-editor.tsx` —— 行号 + `textarea`
编辑器、保存（乐观锁）、撤销、差异、语法诊断、草稿恢复/丢弃、冲突三选（对比/覆盖/放弃）、
只读 profile 时只读并提示外部编辑。已接进用例代码面板：`case-code-panel.tsx` 新增「编辑」
开关，`canEdit(profile)` 为假时禁用。`use-project-profile.ts` 用 5s 缓存避免多面板重复请求。

**已完成（A 阶段遗留 + 项目选择器迁移）**：

- `ProjectSwitcher` 改读 sidecar 的 `project.recent`，切换/新增都走
  `openProject` + `bootstrapWorkspace`；`App.tsx` 的启动项目取自
  `use-recent-projects`（`recentProjects.current`），不再读 localStorage。
- 删除旧项目配置子系统：`project-config-page`（含 CSS）、`path-list`、
  `path-form-dialog`、`project-form-dialog`、`confirm-dialog`、`form-field`、
  `kind-icon`、`project-store`、`project-path-rules`、`path-inspection`、`types`，
  以及 `tests/project-*.test.ts` 与 `package.json` 的 `test:projects`。
  `desktop/src/features/projects/` 现在只剩 `project-page.tsx` 与 `project-switcher.tsx`。

**已完成（运行中心迁移 + Rust 验证）**：

- 运行中心全面改用账本字段：`Run.counts`（`RunTotals`）取代 `totals`，涉及
  `run-detail` / `run-list` / `run-overview` / `run-page-head` / `run-status` /
  `run-suites` / `run-filters` / `run-format` / `run-center-page` 与
  `cases/lib/case-health.ts`；后端 `run.history` 不再重复输出 `totals`，
  `tests/run-center.test.ts` 的 fixture 同步为 `counts`。
- `cargo check`（`desktop/src-tauri`）通过：`sidecar.rs` 的
  `AUTOTEST_BUILTIN_ENGINE` 注入可编译（仅 2 条既有 warning）。

**已完成（外部打开 + 只读退路）**：

- Tauri 新增 `open_path` 命令（只接受绝对且存在的路径；`cmd /C start ""` / `open` /
  `xdg-open`，不经 shell），`cargo check` 通过。
- `fs.*` 响应新增 `absolutePath`（仅用于外部打开）；编辑器头部新增「外部打开」按钮。
- 分类：只读 profile 时编辑器只读并给出「可在外部编辑器中打开」。

**已完成（打包态解释器解析 + 只读退路）**：

- `resolve_python` 顺序改为：`adapter.python` → 引擎 `.venv/` → 随包 `runtime/`
  （或 `<engine>/../python/`）→ `AUTOTEST_ENGINE_PYTHON` → `VIRTUAL_ENV` →
  当前解释器（仅当 sidecar 自身由 Python 启动）→ PATH（跳过 WindowsApps 别名）。
  原生打包的 sidecar **不会**把自己当解释器交给 pytest；都找不到时前置体检报
  `E_TOOLCHAIN` 并给出缺失项。
- 用例代码面板：可编辑引擎显示「编辑」开关；只读引擎显示「外部打开」（用
  `fs.*` 的 `absolutePath` 调 Tauri `open_path`）。

**已完成（真机运行验证 + 数据页只读提示）**：

- 真机跑了一次真实运行（内置引擎、`tests/unit/test_semantic_cache.py`）：
  `run.start` → 适配器在项目根用引擎 `.venv` 启动 pytest → `run.finished` →
  解析 9 个用例 → 写账本 → `workspace.runs` 返回该运行（`counts.total=9`，
  状态 `failed`，`exitCode=1`）。说明「运行 → 结果解析 → 账本 → 投影」在真机成立。
- 数据页头部按 `profile` 显示「只读」徽标（`readonlyReason` 非空时），
  数据页本身不写文件，新建数据组仅为本地预览，无需额外降级。

**未完成**：

1. 运行中心/引擎页在真机上的交互回归（人工点一遍）。
2. 文档收尾：`docs/sidecar-protocol.md` 中 `engine.enable`、`draft.*`、`cases.create`、
   `run.import` 等已实现方法的条目补全（部分已写）。

已完成部分见上文各检查点小节；`docs/sidecar-protocol.md` 是协议与 RPC 的现行契约。

## 验证快照（2026-12-10）

```
sidecar  python -m unittest discover -s tests -t .   → 230 passed (3 skipped)
lint     ruff check desktop/sidecar + adapter.py     → all checks passed
types    mypy desktop/sidecar/autotest_core          → success (51 files)
desktop  npm run check                               → typecheck + lint + 5 组测试 + 构建通过
desktop  npm run build                               → ✓ built
```

真机验证：内置引擎 `hello → collect → workspace ready`（4 个数据文件）、
`fs.readText` 命中项目根；打包产物（105 文件）可注册、信任、绑定为内置引擎。

## 待办

1. 前端接线：`engine-management-page` / `project-page` 已可达；缺四页按 `profile`
   门控（`canEdit/canRun/readonlyReason`）与只读时「外部打开」。
2. 运行中心：界面迁移到账本字段（`counts` / `importedFrom`），并加「只读导入」入口
   （后端 `run.import` 与前端 `importRun` 已就绪，只差按钮与刷新）。
3. 编辑器组件（`<textarea>` + 只读高亮叠加）、冲突并排面板、草稿恢复提示
   （`edit-state.ts`、`features/editing/client.ts` 已就绪）。
4. 项目选择器迁移到 `project.recent`，随后删除 `project-config-page` /
   `project-store` / `path-*` 与两个旧测试（A 阶段遗留）。
5. `cargo check` 验证 `sidecar.rs`；安装包内 Python 运行时探测。

## 前端路由现状

- 「引擎」视图：`EngineManagementPage`（侧栏可进）。
- 「项目配置」视图：已替换为 `ProjectPage`（基于 `autotest.project.yaml`）。
- 旧 `ProjectConfigPage` 仍在仓库中，仅被标题栏项目下拉的「添加项目」使用。
