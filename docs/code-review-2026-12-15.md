# 代码审视 + 方案审视（2026-12-15）

> 审视对象：
> - 工作区未提交改动（`git status`：`engine/` 167 个文件被删除、`desktop/` 22 个文件修改、`desktop/resources/` 与 `desktop/host-core/tests/` 未跟踪）
> - 引擎代码 `engine_bak/`（Python 引擎、adapter_v2 与语义 provider）
> - 方案文档：`docs/host-architecture-v3.md`、`docs/repository-layout.md`、`docs/engine-extensibility-v2.md`、`docs/engine-v2-implementation-status.md`
>
> 验证：`cargo test --manifest-path desktop/host-core/Cargo.toml --lib -- session_state appdata:: project:: manifest:: config_set`
> 在 `TEMP=.tmp/host-temp` 下 **26 个测试全部通过**（系统 temp 不可写时 `session_state` 3 个用例会因 `temp_dir()` 失败，属已知环境问题）。

---

## 0. 结论摘要

方向（Rust 宿主 + 引擎适配器、桌面端自带内置引擎包、不再依赖同级 `engine/`）是对的，本次改动的代码质量整体可以。但**当前工作区状态不能提交**，且方案层有 3 个必须先定口径的问题：

| 级别 | 问题 | 位置 |
|---|---|---|
| 阻断 | `engine/` 被整体移走且 `engine_bak/` 被 `.gitignore` 忽略，提交会从 Git 删除 167 个文件并让 CI 全红 | 工作区 / `.gitignore:51` |
| 阻断 | `desktop/resources/`、`desktop/host-core/tests/` 未跟踪，漏提交则内置引擎直接缺失 | `git status` |
| P1 | 内置引擎"唯一事实源"三处说法互相矛盾，且没有任何同步/漂移校验 | `pack_engine.py:9`、`desktop/README.md:52`、`README.md` |
| P1 | `host_project_config_set(path=…)` 绕过信任与路径策略，可向任意已存在目录写 `.autotest/autotest.project.yaml` | `src-tauri/src/host/mod.rs:668-691` |
| P1 | 语义缓存指纹硬编码 `test_data/`，与 v2 可配置 `testData` 根冲突，会导致用例缓存漏失效 | `scripts/semantic/cache.py:57,109` |
| P1 | 方案文档与已落地架构脱节：v2 方案 §7 仍把 sidecar 当宿主；host v3 文档仍描述 legacy rpc 回落 | `engine-extensibility-v2.md:761-793`、`host-architecture-v3.md:97-118,128-156` |
| P2 | CI 没有 Rust 门禁、没有引擎副本一致性门禁 | `.github/workflows/ci.yml` |

---

## 1. 阻断项（提交前必须处理）

### 1.1 `engine/` 在工作区被整体删除

- `git ls-files engine | wc -l` = **167**；`git status` 显示 `D engine/...` 167 项。
- 当前 `engine/` 只剩 `.autotest/autotest.project.yaml`；唯一完整副本在 `engine_bak/`，而 `.gitignore:51` 的 `*_bak/` 把它忽略了（`git check-ignore -v engine_bak` → `.gitignore:51:*_bak/`）。
- 直接提交的后果：Python 引擎源码、`tests/unit`、`test_data`、`environments`、`analyzer_v2*`、`scripts/` 全部从仓库消失；CI 的 `quality`/`unit`/`e2e` job（`working-directory: engine`、`engine/requirements.lock`、`engine/pyproject.toml`）全部失败；pre-commit 的 `engine/scripts/run_mypy.py`、`--config=engine/pyproject.toml` 也失效。
- **处理**：先把 `engine_bak/` 的内容还原回 `engine/`（或明确决定退役 `engine/` 并同步改 CI、pre-commit、README、docs），不要带着 167 个 `D` 提交。

### 1.2 新增目录未纳入 Git

- `desktop/resources/engines/builtin-pytest/`（90 个文件）与 `desktop/host-core/tests/fixtures/sample-project/` 都是 `??` 未跟踪。
- 只提交源码改动而漏掉 `desktop/resources/`，新克隆的仓库里 `appdata::builtin_engine_root` 找不到内置引擎，`tauri.conf.json` 的 resources 也会构建失败。
- **处理**：`git add desktop/resources desktop/host-core/tests`，并在提交前用 `git status` 复核。

---

## 2. 本次未提交改动的代码审视

### 2.1 [P1] `host_project_config_set` 放开了任意路径写入

`desktop/src-tauri/src/host/mod.rs:668-691`：

```rust
if let Some(path) = path.as_deref() {
    if let Some(workspace) = state.workspace() {
        if workspace.project().is_open_for(Path::new(path)) {
            return workspace.save_project_config(...);
        }
    }
    return Workspace::save_project_config_for(Path::new(path), &default_app_data(), ...);
}
```

- `path` 来自前端输入框（`open-project-dialog.tsx` 的 `rootText`），WebView 可以传任意已存在目录。
- `save_project_config_for`（`workspace.rs:1110-1119`）用 `HostProject::open_read_only` 构造项目，再走 `save_project_config` → `write_project_file`（`project.rs:170-191`，直接 `create_dir_all` + `atomic_write`），**不检查信任状态、不经过 `PathPolicy` 写入门禁**。
- 影响：
  1. 可向任意可写目录创建 `.autotest/autotest.project.yaml`；
  2. 如果目标恰好是另一个已有项目，会用表单的 roots 和 `engineId: null` 覆盖它原有的项目文件（丢引擎绑定/根）；
  3. 与方案里"写操作要求 trusted"的声明（`host-architecture-v3.md:68`）不一致。
- **建议**：明确这是"仅用于添加项目"的窄口：
  - 校验目标目录不存在既有 `.autotest/autotest.project.yaml`（或只允许合并而不覆盖 engineId）；
  - 或要求前端同时传一个"目标为新增项目"的显式标记，并在后端拒绝指向当前/已登记项目的路径；
  - 把 `write_project_file` 的写入门禁纳入 `PathPolicy`，至少记录"未信任目录写入"这一事实。

### 2.2 [P1] 内置引擎双份拷贝、无同步校验

- `desktop/resources/engines/builtin-pytest` 与 `engine_bak` 的发布子集今天内容一致（90 个文件逐个 SHA-1 比对 0 差异），但这是一次性手工拷贝。
- `desktop/scripts/pack_engine.py:31-34` 现在只从 `desktop/resources/...` 打包到 `--out`，**没有任何脚本从 `engine/` 同步到 `desktop/resources/`**；`pack_engine.py:9` 却写 "The source of truth ... is the copy shipped inside desktop/resources"，而 `desktop/README.md:52` 写"升级引擎框架时把 `engine/` 的清单、scripts、src、pages、templates 同步到这里"。
- 两处对"谁是源"表述相反；没有 `--check` 漂移门禁，改了 `engine/scripts/adapter_v2.py` 忘了同步，桌面端会静默跑旧适配器，parity/集成测试也不一定发现。
- **建议**（二选一，写进方案）：
  - **A（推荐）**：`engine/` 是唯一源码；新增 `desktop/scripts/sync_engine.py`（`--check` 模式做逐文件哈希比较），在 CI 和 pre-commit 加漂移门禁；`desktop/resources/...` 作为可提交的发布副本。
  - **B**：`desktop/resources/...` 是唯一源码，`engine/` 只保留测试/示例项目资产，删掉文档里"从 engine/ 同步"的说法，并调整 CI 的 `working-directory: engine` 与配置路径。

### 2.3 [P2] `tauri.conf.json` 的资源清单与 `pack_engine.py` 重复且已不一致

- `tauri.conf.json:34-42` 手写枚举 7 个资源项；`pack_engine.py:47` 的 `INCLUDE_DIRS` 包含 `config`，但 `tauri.conf.json` 没有 `config`。
- 现在引擎恰好没有 `config/` 目录所以不炸；以后新增任何顶层目录（或 `config/` 真的出现），`tauri build` 会漏文件而 `pack_engine.py` 检查不出来（它检查的是 `--out` 目录，不是 Tauri 资源表）。
- **建议**：让 `tauri.conf.json` 直接映射整个目录（或指向 `pack_engine.py --out` 的产物），只维护一份清单；同时让 `pack_engine.py --check` 校验资源目录完整性。

### 2.4 [P2] 未打开项目保存配置时 `engineId` 校验会误报

- `save_project_config`（`workspace.rs:1155-1172`）判断 engine 是否已知时只看 `self.project.engine`（read-only 项目为 `None`）或 `Registry`（`engines-v2.json`）。
- 当前前端"添加项目"不传 `engineId`（`App.tsx:277-280`），所以现在不会触发；但契约上 `project.config.set` 接受 `engineId`，一旦前端或调用方传 `"builtin-pytest"`，对未打开的新项目会返回 `E_ENGINE_NOT_FOUND`，与 `open_or_materialize` 的"自动绑定内置引擎"语义不一致。
- **建议**：`save_project_config_for` 里把内置引擎 id 视为已知（或在 read-only 打开时解析内置引擎清单）。

### 2.5 [P3] 文档/注释残留

- `desktop/resources/engines/builtin-pytest/autotest.engine.yaml` 头注释仍写"本目录同时是引擎包与自带示例项目"，但发布副本已剔除 `tests/`/`test_data/`，不再是示例项目。
- `desktop/README.md:560`、`README.md:58,102` 仍指向 `../engine/README.md`，而 `engine/` 当前已被清空。
- `desktop/scripts/smoke_pytest.py` 删掉了 `engine/` 示例项目校验，但没有补一个"用 `desktop/resources/engines/builtin-pytest` 作为示例项目"的冒烟，等于把内置引擎的端到端校验丢了。

### 2.6 本次改动做得好的部分

- `session_state.rs` 的路径归一化：加载时把旧版 `\\?\C:\...` 转成用户可读形式，写入时统一 `simplify_path`，并补了回归测试；`TEMP` 指到可写目录后 3 个用例通过。
- `pack_engine.py` 增加了"输出目录不能位于内置引擎源目录内"的保护，避免 `--out` 指到 `desktop/resources/engines` 时把源目录删掉；方向正确。
- `appdata.rs` 新增 `the_desktop_ships_its_bundled_engine_package` 断言，比原来的"缺文件就 skip"更能防漏包。

---

## 3. 引擎代码审视（`engine_bak/`）

### 3.1 [P1] 语义缓存指纹硬编码 `test_data/`

- `scripts/semantic/cache.py:57` `DATA_ROOT = "test_data"`；`_support_files()`（`:89-112`）只把 `test_data/` 与 `environments/` 下的 YAML 计入 support 指纹。
- `scripts/semantic/cases.py:609` 调 `cache.support_key(...)` 时没有传数据根；v2 清单允许项目把 `testData` 根配置成任意路径（`autotest.engine.yaml` 的 `roots`）。
- 后果：项目使用非 `test_data` 数据根时，修改被 `yaml_data` 引用的 YAML 不会让用例缓存失效，`analyze(files)` 可能继续返回旧的参数化实例；`docs/engine-extensibility-v2.md` 的"失效不漏算"承诺在这条路径上不成立。
- **建议**：把 `testData` 根（以及 `metaFile`）传进 `support_key`/`_support_files`，或直接把 `analysis.globalInputs` 与数据根 YAML 模式纳入指纹；补一个"自定义数据根 + 改 YAML → 用例重算"的回归测试。

### 3.2 [P2] `adapter_v2.py` 的 `_ROWS` 在增量分析时不会清理

- `adapter_v2.py:49,468-470`：`_ROWS.clear()` 只在 `mode == "all"` 执行；增量 `analyze(files)` 时被删除/改名的数据文件对应的 group 仍留在 `_ROWS`。
- 虽然宿主通常不会再请求已不在索引里的 group id，但内存会随删除累积；若后续有"按 group id 查询"的路径（或数据文件被删后又重建同名 group），会返回旧行。
- 对比 `_BINDINGS`（`:242-275`）已经做了按文件的增量移除，`_ROWS` 缺少对称逻辑。
- **建议**：按数据文件 URI 维护 `_ROWS_BY_FILE`，增量时先清除该 URI 的旧 group 再写入新结果；`mode == "all"` 时全清。

### 3.3 [P2] 适配器对坏帧静默忽略，可能让宿主等到超时

- `adapter_v2.py:651-656`：`json.JSONDecodeError` 或非 dict 请求直接 `continue`，不返回任何响应。
- 协议是 JSON-RPC 2.0，宿主按 id 匹配并设置每方法超时；如果坏帧恰好带 id，宿主只能等超时（`E_ENGINE_TIMEOUT`）而不是立刻得到协议错误。`frame.rs` 对坏帧是报 `E_ENGINE_PROTOCOL`，两侧口径不一致。
- **建议**：能解析出 id 时返回 `-32700`/`-32600`；无法解析时至少向 stderr 打一行证据（宿主会收进 stderr 环形尾），并明确写入协议文档。

### 3.4 [P3] 数据组 `fields` 只取首行键

- `scripts/semantic/data.py:187`：`fields = list(rows[0].keys()) if rows else []`；`adapter_v2.py:306-313` 按 `fields` 投影所有行。
- 若同一 group 的后续行出现首行没有的键，该列会被静默丢弃；如果这是有意的"首行定义 schema"，建议在清单/文档里写明，并对不一致行给一条 warning（当前没有）。

### 3.5 [P3] 其他质量观察

- 版本号双写：`adapter_v2.py:42` 的 `ENGINE = {"id": "builtin-pytest", "version": "2.0.0"}` 与 `autotest.engine.yaml` 的 `version` 各自维护，升级时容易只改一处。
- `scripts/` + `src/` 中宽泛 `except Exception` / `except:` 共约 119 处，大部分在容错边界上可以接受，但建议在关键路径（缓存读写、协议循环）区分"可恢复"与"必须上报"。
- `src/data/yaml_cases_loader.py:98` 的 `yaml.load(..., Loader=_UniqueKeySafeLoader)` 已核实继承自 `yaml.SafeLoader`（`:16`），无对象构造风险，无需修改。

---

## 4. 方案审视

### 4.1 单一事实源没有定论

三份文档对"内置引擎的源在哪"给出三种说法：

| 文档 | 说法 |
|---|---|
| `desktop/scripts/pack_engine.py:9` | `desktop/resources/engines/builtin-pytest` 是 source of truth |
| `desktop/README.md:52` | 从 `engine/` 的清单、`scripts/`、`src/`、`pages/`、`templates/` 同步到 `desktop/resources/...` |
| `README.md` / `docs/repository-layout.md:7-20` | `engine/` 是 Python 工程根，所有 Python 命令在 `engine/` 下执行；CI `working-directory: engine` |

这不是措辞问题：它决定了以后改适配器时改哪份、CI 校验哪份、`engine/tests` 是否还属于仓库。**建议在方案里明确写一节"内置引擎发布流程"**：源目录、生成命令、漂移检查命令、CI 门禁、版本号来源；然后按 §2.2 的二选一落地。

### 4.2 v2 方案与 host v3 已落地的架构脱节

- `docs/engine-extensibility-v2.md` §7（`:761-779`）仍把宿主模块写在 `desktop/sidecar/autotest_core/`，§7.1 仍是"宿主 RPC v2"方法表；而 `docs/host-architecture-v3.md` 明确生产运行时是 Rust 宿主 + 类型化 Tauri 命令，JSON-RPC 只存在于适配器边界。两份都是"当前实施依据"，读者无法判断以哪份为准。
- `docs/engine-v2-implementation-status.md` 的"模块落点"全部指向 `autotest_core/*` 与 `engine/analyzer_v2*`，没有一行说明这些能力在 `desktop/host-core` 的对应实现与状态；在 `engine/` 被移走的今天，这份"实施状态"已不能反映生产代码。
- `docs/host-architecture-v3.md` 内部也有前后矛盾：顶部声明"没有 legacy `rpc` 命令"，但 `:97-118` 仍在讲 `AUTOTEST_HOST_FS=0` 回落 Python、`:128-156` 仍写"前端 runs 投影……宿主不可用时才回落 legacy `rpc`"、"`workspace.runs` 账本……仍回落到 Python"。
- **建议**：
  1. 给 `engine-extensibility-v2.md` 加显式"§7/§7.1 已被 host-architecture-v3 取代"的标注，或把宿主章节重写为 Rust 模块映射（`host-core` 文件 ↔ 协议方法）；
  2. 重写 `engine-v2-implementation-status.md` 的落点表，区分"生产实现（Rust）"与"parity 参照（Python sidecar）"；
  3. 清理 `host-architecture-v3.md` 里阶段 2/3 的旧开关描述，只保留历史附录。

### 4.3 CI 门禁与"parity 参照"的成本

- `.github/workflows/ci.yml` 没有任何 Rust job：`host-core` 25,582 行 + `src-tauri` 1,955 行没有 `cargo fmt --check` / `clippy` / `cargo test` 门禁。本次改动涉及 `workspace.rs`、`session_state.rs`、`host/mod.rs`，全靠本地跑测试。
- 也没有"内置引擎副本与 `engine/` 一致"的检查，没有 `pack_engine.py --check` 的 CI 步骤。
- `sidecar` job 仍在跑 30k 行 Python 的 unittest；`quality` job 仍在 ruff/mypy `desktop/sidecar`。作为 parity oracle 保留可以，但需要定退出条件（例如"阶段 4 冻结后 1 个迭代只修 parity 失败，不再加功能"），否则每加一个宿主能力都要双实现。
- **建议**：CI 增加 `rust` job（`cargo fmt --check`、`cargo clippy -- -D warnings`、`cargo test --manifest-path desktop/host-core/Cargo.toml`，`TEMP` 指向仓库内目录）和 `engine-sync` 检查；在方案里写明 sidecar 的退役/冻结计划。

### 4.4 信任模型需要覆盖新写入路径

`host-architecture-v3.md:68` 写"写操作要求 `trusted`（否则 `E_UNTRUSTED`）"，但 §2.1 的 `save_project_config_for` 是这条规则之外的写路径。建议把"哪些 typed command 可以在未信任目录落盘"列成表（目前应只有：项目配置保存、项目文件生成、草稿/编辑备份按设计需要），并在方案里写清边界与理由，避免后续再加命令时默认绕过。

### 4.5 建议的落地顺序

1. 还原 `engine/`（或正式退役并同步 CI/pre-commit/文档），`git add desktop/resources`、`desktop/host-core/tests`；
2. 修 `host_project_config_set` 的路径/信任边界（§2.1）；
3. 定"内置引擎发布流程"并加同步 `--check` 门禁（§2.2/§4.1）；
4. 补 CI Rust job + 引擎副本检查（§4.3）；
5. 修 `support_key` 的数据根硬编码 + 补回归测试（§3.1）；
6. 统一方案文档口径（§4.2），再进入下一阶段功能开发。
