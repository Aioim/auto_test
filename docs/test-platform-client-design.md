# 客户端平台化后的测试平台架构（v2）

> 前提：后续由客户端统一管理用例、生成用例、管理测试数据；**不保留旧实现的兼容包袱**。
> 结论：这不是给现有 pytest 框架加一个 UI，而是把“测试框架”升级为“测试平台”——控制面、执行面、数据面分离。
> 关联文档：[自动化测试数据治理方案（v1）](test-data-management-design.md)

> **2026-12-05 范围修订**：客户端**管理用例**，但评审/审批/合并由 **Git reviewer/committer** 完成；平台不实现审批流，不建 `CaseVersion`/`Approval` 事实表。用例事实来源仍是 Git（`git_commit + blob_sha`），平台只做索引/校验/运行编排。
> 本文的 Case/Review/Approval 章节按 [Git-Backed 用例管理设计](git-backed-case-management.md) 执行；测试数据部分以 [测试数据 DB 方案](test-data-db-strategy.md) 为准。
>
> **布局说明（2026-12）**：Python 工程位于 `engine/`；本文的 `test_data/...` 若指本仓库实际路径，应为 `engine/test_data/...`。

---

## 0. 三个转变

### 转变一：事实来源从“文件”变成“平台元数据”

v1 假设用例、数据契约、基线都是 Git 里的 YAML/CSV 文件，工程师用编辑器维护。客户端管理后：

- 用例、契约、基线、数据池都是**平台数据库里的实体**；
- 客户端通过 API 做 CRUD、校验、版本、发布、审批；
- YAML/JSON 降级为**导入/导出格式**，不再是运行时事实来源；
- 版本、权限、审计、评审由平台统一承载。

### 转变二：数据生命周期从“进程内”变成“服务端可恢复”

v1 的清理账本在 pytest 进程里；客户端触发、多 worker、崩溃、超时都会让账本丢失。平台化后：

- 每次写数据先创建 **DataLease（数据租约）**；
- 创建/清理/隔离都写入**服务端账本**；
- 执行代理本地缓冲 + 服务端对账，进程崩溃也能恢复；
- 清理是**服务端可查询、可重试、可审计**的作业，而不是用例末尾的一段代码。

### 转变三：执行边界从“单机 CLI”变成“控制面 + 执行面”

v1 里 pytest 直接连数据库、直接调 API。客户端平台化后：

- 客户端和平台服务**不直接连生产库**；
- 执行代理（Agent）部署在目标环境的网络域，拉取**签名运行包**执行；
- 代理使用**短时效、按运行/环境限权**的凭证；
- 数据写入、清理、日志回传都在代理侧完成，平台只存元数据与账本。

一句话：**客户端是控制面入口，平台是控制面，代理是数据面；任何写操作都必须有租约和账本。**

### 0.1 如果只做五件事

1. **用例/数据集变成版本化实体**：Draft/Published 分离，发布后不可变，客户端 CRUD。
2. **控制面 + Agent 分离**：Agent 在环境网络域拉签名包执行，客户端/平台不直连生产库。
3. **服务端 Lease/Ledger**：每次写数据先租约，创建/清理/隔离全部落服务端账本，崩溃可对账。
4. **准入 + 最小权限**：运行前检查环境写模式/权限/漂移/租约；生产用只读凭证，写例外需审批。
5. **客户端三屏先行**：用例库/编辑器、数据目录、运行中心；生成中心和基线看板后置。

### 0.2 与 Git-Backed 用例管理的边界

- **客户端管理用例**：列表、编辑、校验、数据绑定、提交；
- **Git 管用例事实来源**：正文、版本、分支、评审、审批、合并；
- **平台不建** `Case`/`CaseVersion`/`ApprovalRequest`/`Comment` 事实表；只建 `repo`/`case_index`/`case_draft`；
- **Git commit + blob SHA 就是用例版本**；Run pin 住 commit；
- **生成用例**也走“候选 → 分支 → PR → Git 评审”，平台不新增审批流；
- 本文第 4/5.1/8 节中关于平台内 CaseVersion/Review/Approval 的描述，以
  [Git-Backed 用例管理设计](git-backed-case-management.md) 为准。

---

## 1. 客户端带来的新要求

客户端不是“皮肤”，它会改变非功能需求：

| 新要求 | 对架构的影响 |
|---|---|
| 多用户、多项目 | 需要 Workspace/Project、RBAC、租户隔离、配额 |
| 版本与发布 | 需要 Draft/Published 分离、不可变版本、评审/审批 |
| 异步任务 | 生成用例、基线应用、漂移检测、清理、运行都必须是 Job |
| 表单与校验 | 需要 JSON Schema、服务端校验、客户端表单生成 |
| 预览与差异 | 数据计划预览、用例 Diff、基线 Diff、生成候选 Diff |
| 搜索与分页 | 用例/数据集/运行都需要索引、游标分页、批量操作 |
| 密钥与 PII | 客户端只能看引用/脱敏样本，不能拿明文 |
| 并发编辑 | 需要 ETag/乐观锁、草稿自动保存、冲突合并 |
| 运行可观测 | 运行控制台、数据账本、残留/隔离区、漂移看板 |
| 审计与合规 | 所有变更留痕；关键操作双人复核 |

> 如果客户端是桌面应用（Tauri/Electron），建议只做“UI 壳 + 只读缓存”，控制面/数据面仍在服务端；离线最多缓存目录，不允许离线写数据或绕过准入。

---

## 2. 上一版方案需要改进的 12 个点

| # | v1 的假设 | 客户端维度的问题 | v2 的调整 |
|---|---|---|---|
| 1 | 数据契约是 Git 里的 YAML | 客户端无法安全地 CRUD、校验、审批；改错无法回滚 | 契约变成 `DatasetVersion` 实体；JSON Schema 校验；版本不可变；API 管理；YAML 仅导入导出 |
| 2 | 用例是代码 + `yaml_data` 参数 | 客户端要可视化管理，但审批在 Git | Git-backed：客户端编辑文件 → 分支/PR；Git commit 是版本；平台只建 `case_index`，不做审批 |
| 3 | 没有“生成用例”能力 | 客户端要求从 OpenAPI/HAR/录制/AI 生成用例 | 引入 `GenerationSource/Job/Candidate/Provenance`；异步生成 + 人工评审 + Diff |
| 4 | 数据需求隐含在测试代码里 | 客户端无法知道“这条用例需要什么数据”，无法预览/绑定 | 数据需求变成 `DataRequirement` 实体，绑定 `DatasetVersion`，支持预览与影响分析 |
| 5 | 运行时就是本地 `pytest` | 客户端需要排队、状态、取消、并发、超时 | 引入 `RunOrchestrator + Run + RunCase + Agent`；签名运行包；SSE 事件流 |
| 6 | 清理账本在 pytest 进程内 | 客户端关闭/进程崩溃/多 worker 后账本丢失 | 服务端 `DataLease + LedgerEvent + CleanupJob`；代理缓冲 + 服务端对账；租约过期恢复 |
| 7 | 写保护是 pytest hook | 客户端/脚本可以绕过；生产写入无法审计 | 运行准入控制 + 代理 scoped token + DB 只读凭证；pytest guard 只做最后一道 |
| 8 | 基线是 manifest 文件 | 客户端无法 Diff、审批、应用、回滚、看漂移 | `Baseline/BaselineVersion/DriftReport` 实体；对象存储制品；审批 + 异步 apply/rollback |
| 9 | 密钥在 `.env`/YAML，PII 直接可见 | 客户端不能拿明文；传阅/截图会泄露 | `SecretRef`；服务端/代理运行时解析；客户端只看脱敏样本；PII 权限 + 审计 |
| 10 | 评审靠 Git PR | 客户端用户不一定会用 Git；评审与用例/数据脱节 | 平台内 Draft/Lock/Comment/Review/Approval；版本 Diff；审计 |
| 11 | 单项目、单环境、单团队 | 客户端通常多项目/多环境/多角色 | Workspace/Project/Environment 隔离；RBAC；配额；环境绑定 |
| 12 | 报告就是 Allure + 日志 | 客户端需要“运行中心 + 数据账本 + 残留 + 漂移”一体化 | 平台运行报告为主；Allure/日志作为附件；Webhook/通知 |

**保留不变的部分**：

- 数据分类（reference/seed/fixture/flow/irreversible/secret/artifact）；
- 回退四级模型（事务/补偿/隔离/快照）；
- “基础数据一致”拆成 schema/exact/subset/shape；
- 生产默认只读、不可回退数据不物理删除；
- 清理账本 LIFO、重试、隔离、GC 的思想。

**需要丢掉的部分（不考虑兼容）**：

- `@pytest.mark.yaml_data` 作为用例事实来源；
- `engine/test_data/test_cases/*.yaml` 作为唯一用例库；
- `data.create()` 作为公开 API；
- `db` fixture 作为数据访问入口；
- 进程内 `ResourceLedger` 作为系统账本；
- `environments/*.yaml` 作为唯一策略来源；
- 以 Git PR 作为唯一评审流程。

---

## 3. v2 总体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                         客户端（Web / 桌面）                          │
│  用例库 │ 用例编辑器 │ 生成中心 │ 数据目录 │ 运行中心 │ 基线/漂移    │
└───────────────────────────┬─────────────────────────────────────────┘
                            │ HTTPS / OpenAPI / SSE
┌───────────────────────────▼─────────────────────────────────────────┐
│                         控制面（Control Plane）                      │
│                                                                     │
│  Auth/RBAC   Case Service   Data Catalog   Generation Service       │
│  Run Orchestrator   Baseline/Drift   Approval/Audit   Webhook       │
│                                                                     │
│  PostgreSQL（元数据）  对象存储（制品/基线）  Job Queue   Secret Mgr  │
└───────────────────────────┬─────────────────────────────────────────┘
                            │ 签名 Run Bundle（代理主动拉取）
┌───────────────────────────▼─────────────────────────────────────────┐
│                    执行面（Execution Plane，环境网络域）             │
│                                                                     │
│  Agent（Docker/VM）                                                 │
│   ├─ Runtime：pytest / Playwright / API Client                      │
│   ├─ Data SDK：Lease / Ledger / Guard / SecretRef                   │
│   ├─ Local Buffer：事件/账本/日志（断点续传）                        │
│   └─ Scoped Credentials：短时效、按运行/环境限权                    │
└───────────────────────────┬─────────────────────────────────────────┘
                            │
                  SUT / DB / API / Sandbox / Mock
```

### 3.1 三个平面的职责

| 平面 | 职责 | 不做什么 |
|---|---|---|
| 客户端 | 编辑、预览、发布、触发、查看 | 不直连 DB；不持有生产凭证；不执行清理 |
| 控制面 | 元数据、版本、权限、编排、账本、审计 | 不直接写生产库；不执行测试代码 |
| 执行面 | 拉包、执行、写数据、清理、回传 | 不做业务决策；不持久化系统账本 |

### 3.2 关键规则

1. **控制面不直接碰生产库**：生产环境的数据操作由部署在该网络域的 Agent 执行。
2. **客户端不拿密钥/PII**：只拿 `secret_ref` 和脱敏样本；运行时由 Agent 解析。
3. **运行包必须签名**：Agent 校验签名和校验和；防止篡改。
4. **每次写数据必须有 Lease**：没有 Lease 的写操作视为违规，Data SDK 拒绝。
5. **每次变更必须审计**：用例发布、契约发布、基线应用、生产写例外都不可跳过。
6. **版本不可变**：发布后的 CaseVersion/DatasetVersion/BaselineVersion 不可修改，只能新版本或指针切换。

### 3.3 用例编译与运行时适配

客户端编辑的是结构化 `CaseVersion`，执行的是编译产物。没有这一层，结构化用例就会和 Playwright 绑死：

```
CaseVersion（IR）
  → Compiler（校验 + 生成）
  → Runtime Adapter（Playwright / HTTP / DB / Script）
  → Executable Bundle（按 case_version_hash + compiler_version 缓存）
```

| Adapter | 负责 | 说明 |
|---|---|---|
| Playwright | UI 步骤 | 选择器、等待、断言、截图 |
| HTTP | API 步骤 | 请求、提取、JSON Schema 断言 |
| DB | DB 只读断言/查询 | 禁止写；写操作走数据服务 |
| Script | 代码步骤 | 受版本管理的 Python 函数 |

规则：

- 编译产物按 hash 缓存；Run Bundle 只引用 `artifact_ref + checksum`，不传源码；
- 编译器做静态校验（变量、选择器、数据需求、secret、环境兼容性）；
- **生成候选必须通过编译校验**才能进入人工评审；
- 换运行时（Playwright → 其他）只换 Adapter，不改 CaseVersion。

Run Bundle 结构（简化）：

```json
{
  "run_id": "run_01J...",
  "environment": "beta",
  "seed": 20261205,
  "agent": {"token": "...", "expires_at": "2026-12-05T12:00:00+08:00"},
  "cases": [
    {
      "case_version_id": "casever_01J...",
      "artifact_ref": "s3://artifacts/casever_01J.../bundle.tar.zst",
      "checksum": "sha256:...",
      "data_requirements": [{"alias": "user", "dataset_version": "user@3"}]
    }
  ],
  "datasets": [{"dataset_version": "user@3", "contract": {"cleanup": {"strategy": "api_delete"}}}],
  "bindings": [{"dataset": "user@3", "baseline_version": "baseline_2026_12_05", "write_mode": "read_write"}],
  "policy": {"cleanup": {"retries": 3}, "guard": {"deny_sql": ["DROP", "TRUNCATE"]}}
}
```

签名放在 HTTP 头（如 `X-Bundle-Signature`）或包内 detached signature；Agent 先验签再执行。

---

## 4. 核心领域模型

### 4.1 实体关系

> **Git-Backed 当前方案**：`Case/CaseVersion/CaseStep/ApprovalRequest/Comment` 不落平台库，由 Git 承载；平台只保留 `repo/case_index/case_draft`。下面的 Case 相关实体作为**可选能力**保留，实际落地见 [Git-Backed 用例管理设计](git-backed-case-management.md)。

```
Workspace 1─* Project 1─* Environment
Project 1─* Case 1─* CaseVersion 1─* CaseStep
CaseVersion 1─* CaseVariable
CaseVersion 1─* DataRequirement *─1 DatasetVersion
Dataset 1─* DatasetVersion 1─* DatasetField
DatasetVersion 1─* DatasetRelation
Dataset 1─* DataPool 1─* DataPoolVersion
Environment 1─* EnvironmentBinding *─1 DatasetVersion
Environment 1─* Baseline *─1 Dataset
Baseline 1─* BaselineVersion
Project 1─* GenerationSource 1─* GenerationJob 1─* GenerationCandidate
Run *─1 Environment
Run *─1 DataProfile
Run 1─* RunCase *─1 CaseVersion
Run 1─* DataLease *─1 DatasetVersion
DataLease 1─* LedgerEvent
GenerationCandidate *─1 CaseVersion（草稿）
Project 1─* ApprovalRequest
Project 1─* AuditEvent
```

> `Environment.write_mode` 是环境默认值；`EnvironmentBinding.write_mode` 可对单个数据集覆盖。`Baseline` 按“环境 + 数据集”唯一。

### 4.2 关键实体与字段

#### 身份与项目

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `Workspace` | id, name, owner, quotas | 平台租户 |
| `Project` | id, workspace_id, key, name | 项目 |
| `Membership` | user_id, project_id, role | 项目角色 |
| `Environment` | id, project_id, kind, write_mode, agent_pool | dev/beta/prod/sandbox |
| `SecretRef` | id, project_id, name, provider, ref, scope | 只存引用，不存值 |

#### 用例

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `Case` | id, project_id, folder_id, name, owner, status, tags | 用例元数据 |
| `CaseVersion` | id, case_id, version, status, definition_json, definition_hash, source, generator_ref, review_status | 发布后不可变；`definition_json` 是执行快照，`CaseStep` 是可查询投影 |
| `CaseStep` | id, case_version_id, order, action, target_json, input_json, assert_json, extract_json, register_as | 结构化步骤；`register_as` 把创建结果绑定到数据需求 |
| `CaseVariable` | id, case_version_id, name, type, source, required, default, schema | 变量 |
| `DataRequirement` | id, case_version_id, alias, dataset_version_id, cardinality, binding, constraints, cleanup_policy | 用例需要什么数据；必须 pin 到具体 `DatasetVersion` |
| `CaseDependency` | id, case_version_id, depends_on_case_version_id, type | 用例依赖 |
| `Suite` / `SuiteItem` | id, project_id, name, case_version_ids / order | 套件 |
| `TestPlan` | id, project_id, name, suite_id, env_id, data_profile_id, schedule, notification | 测试计划/调度 |
| `Schedule` | id, test_plan_id, cron, timezone, enabled, next_run_at | 定时触发 |

#### 数据资产

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `Dataset` | id, project_id, name, class, owner, status | 数据集 |
| `DatasetVersion` | id, dataset_id, version, schema_json, natural_key, cleanup_json, baseline_json, isolation_json, pii_level, status | 契约版本 |
| `DatasetField` | dataset_version_id, name, type, required, unique, max_len, enum_values, pii, masking_rule | 字段 |
| `DatasetRelation` | dataset_version_id, name, target_dataset_id, cardinality, join_keys | 关系 |
| `DataPool` | id, dataset_id, name, kind, source, status | seed/baseline/generated |
| `DataPoolVersion` | id, pool_id, version, artifact_ref, checksum, row_count, manifest_json | 数据池版本 |
| `DataProfile` | id, project_id, name, env_id, dataset_bindings, seed, description | 命名数据配置（default/empty/large 等） |
| `Baseline` | id, dataset_id, env_id, name, current_version_id | 环境基线 |
| `BaselineVersion` | id, baseline_id, version, source_snapshot, masking_rules, artifact_ref, manifest_json, status | 不可变 |
| `DriftReport` | id, env_id, dataset_id, baseline_version_id, checked_at, status, details_json | 漂移报告 |
| `EnvironmentBinding` | id, env_id, dataset_id, dataset_version_id, baseline_version_id, write_mode, isolation_mode | 环境数据绑定 |

#### 生成

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `GenerationSource` | id, project_id, kind, ref, snapshot_hash, metadata_json | OpenAPI/HAR/扩展/录制/AI/模板 |
| `GenerationJob` | id, project_id, source_id, template_version, model_version, seed, status, stats_json | 异步作业 |
| `GenerationCandidate` | id, job_id, draft_case_id, confidence, provenance_json, status, diff_json | 候选用例 |

#### 运行与数据生命周期

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `Run` | id, project_id, env_id, requested_by, trigger, idempotency_key, status, case_version_ids, data_profile_id, data_plan_json, seed, bundle_hash, agent_id | 一次运行 |
| `RunCase` | id, run_id, case_version_id, status, result_json, duration_ms | 用例结果 |
| `RunEvent` | id, run_id, seq, type, payload_json, ts | 事件流 |
| `RunArtifact` | id, run_id, kind, object_ref, size, checksum | 日志/截图/视频/trace |
| `DataLease` | id, run_id, dataset_version_id, entity_ref, state, cleanup_strategy, expires_at, attempts, last_error | 数据租约 |
| `LedgerEvent` | id, run_id, lease_id, type, payload_json, actor, ts | 创建/清理/隔离/过期 |
| `CleanupJob` | id, lease_id, status, scheduled_at, attempts, last_error | 清理作业 |
| `QuarantineItem` | id, lease_id, reason, owner, status | 隔离区 |
| `ApprovalRequest` | id, project_id, type, target, requested_by, status, decided_by, expires_at | 审批 |
| `AuditEvent` | id, project_id, actor, action, target, before_json, after_json, ts | 审计 |

### 4.3 版本与发布规则

| 对象 | 草稿 | 发布 | 回滚 |
|---|---|---|---|
| 用例 | 可编辑、自动保存 | 冻结 `CaseVersion`，计算 hash | 指向旧版本，不修改历史 |
| 数据集 | 可编辑 schema/规则 | 冻结 `DatasetVersion`，影响分析 | 环境绑定切回旧版本 |
| 基线 | 可生成候选 | 审批后 `BaselineVersion` 不可变 | 指针切回上一版本 |
| 运行 | 不可编辑 | 固定 case/dataset/baseline 版本 + seed + bundle hash | 重跑 = 新 Run |

**版本语义**：

- 破坏性变更（删字段、改类型、改自然键）→ major 版本；必须影响分析 + 审批；旧版本继续可用。
- 增量变更（新增可选字段、新增枚举值）→ minor 版本；漂移检查只告警新增项。
- 修复性变更（注释、清理规则调整）→ patch 版本；不改变数据形状。

**数据需求与绑定**：`CaseVersion` 的 `DataRequirement` pin 到具体 `DatasetVersion`；`EnvironmentBinding` 提供 baseline、连接引用、写模式、隔离模式。Run 预检时校验两者兼容，不兼容直接阻断（例如用例 pin 的版本在当前环境未发布/未绑定）。

**运行可复现三件套**：

```
Run = CaseVersion(s) + DatasetVersion(s)/BaselineVersion(s) + Seed + BundleHash
```

任何一项变化都必须产生新 Run，不允许“就地重跑”。

---

## 5. 三条核心工作流

### 5.1 用例管理

> **当前方案（Git-Backed）**：客户端管理用例，但用例正文在 Git；编辑通过分支 + PR，状态以 Git（open/merged/closed）为准；平台不实现 DRAFT→PUBLISHED 审批流。本节以下内容为**可选能力**，详见 [Git-Backed 用例管理设计](git-backed-case-management.md)。

#### 状态机

```
DRAFT ──validate──▶ VALIDATED ──publish──▶ PUBLISHED ──deprecate──▶ DEPRECATED
  ▲                     │
  └────── edit ─────────┘
```

#### 编辑器能力

- **结构化步骤**：navigate / click / fill / select / wait / api_call / assert / extract / script；
- **代码步骤逃生口**：复杂逻辑允许引用受版本管理的 Python 函数，但仍在 CaseVersion 中登记；
- **变量选择器**：`input` / `env` / `secret` / `data` / `capture` / `generated`；
- **数据需求面板**：选择数据集、数量、绑定方式、约束、清理策略；
- **断言**：UI、API、DB（只读）、JSON Schema、视觉；
- **环境覆盖**：同一用例在不同环境的 URL/账号/数据绑定；
- **预览**：数据计划、变量样例、必填项、环境兼容性；
- **试运行**：单用例/套件，选环境与数据配置。

#### 校验规则（发布前）

- JSON Schema 合法；
- 步骤引用的变量都已定义；
- `secret_ref` 存在且有权限；
- 数据需求的数据集已发布、环境已绑定；
- 只读环境不允许写步骤；
- 选择器稳定性评分达标（可选）；
- 循环依赖/自依赖拒绝；
- 用例版本 hash 可复算。

#### 协作

- 草稿自动保存 + `ETag` 乐观锁；
- 编辑锁（软锁，可强制接管，留审计）；
- 版本 Diff（步骤/变量/数据需求）；
- 评论、@、评审、审批；
- 发布后不可变，修改生成新草稿。

#### 用例定义示例

```json
{
  "name": "创建用户后查询",
  "tags": ["user", "smoke"],
  "steps": [
    {
      "action": "api",
      "method": "POST",
      "path": "/api/users",
      "body": {
        "username": "${username}",
        "email": "${email}",
        "password": "${secret.TEST_USER_PASSWORD}"
      },
      "capture": {"user_id": "$.id"},
      "register_as": "user",
      "assert": {"status": 201}
    },
    {
      "action": "api",
      "method": "GET",
      "path": "/api/users/${user_id}",
      "assert": {"status": 200, "json": {"id": "${user_id}"}}
    }
  ],
  "variables": [
    {"name": "username", "source": "generated", "generator": "username"},
    {"name": "email", "source": "generated", "generator": "email"}
  ],
  "data_requirements": [
    {
      "alias": "user",
      "dataset_version": "user@3",
      "cardinality": {"min": 1, "max": 1},
      "binding": "case_created",
      "cleanup": "api_delete"
    }
  ]
}
```

> `binding: case_created` 表示“用例自己创建”，步骤里的 `register_as: user` 把捕获到的 `user_id` 绑定到该需求；平台据此注册 `DELETE /api/users/{id}` 清理动作。

### 5.2 用例生成

> **Git-Backed 下**：生成候选只能产出草稿文件，走“分支 → PR → Git 评审 → 合并”；平台不提供生成结果的审批/发布按钮。质量门禁作为 PR check 执行。

#### 生成源

| 来源 | 输入 | 产出 | 备注 |
|---|---|---|---|
| OpenAPI/Swagger | spec + 环境 | API 正/负/边界用例 | 自动推断 schema、状态码、必填字段 |
| HAR/抓包 | 请求序列 | API 用例 | 需要脱敏、去重、参数化 |
| 浏览器扩展 | 采集会话 | UI 用例 | 现有 `browser-extension` 应从“生成 Python 代码”改为“上传采集 JSON” |
| 录制回放 | 操作序列 | UI 用例 | 选择器稳定性评分 |
| 模板 | 参数化模板 | 批量用例 | 数据驱动 |
| AI | 自然语言/需求文档 | 草稿步骤 | 必须人工评审，保留 prompt/模型版本 |
| 现有用例 | 克隆/变体 | 新草稿 | 保留来源关系 |

#### 生成流水线

```
Source Snapshot
  → Ingest（解析/脱敏/去重）
  → Normalize（统一 capture 模型）
  → Infer（步骤/断言/变量/数据需求）
  → Generate（候选用例）
  → Validate（schema/选择器/数据绑定/重复度）
  → Score（置信度/覆盖率/稳定性）
  → Review（人工接受/拒绝/编辑）
  → Draft CaseVersion
  → Publish
```

#### 生成治理

- **Provenance**：源快照 hash、适配器版本、模板版本、模型/prompt 版本、seed 全部记录；
- **候选不覆盖已发布版本**：只能新建草稿；人工编辑后重新生成要显式 Diff；
- **质量门禁**：无断言、无数据绑定、选择器不稳定、重复用例 → 默认拒绝；
- **编译校验**：候选必须通过编译（3.3）才能进入评审；编译失败直接标记 `blocked`；
- **数据需求推断**：候选必须尝试推断数据需求；无法映射到已发布 `DatasetVersion` 的候选标记为 `blocked`，不允许发布；
- **覆盖率映射**：生成候选关联到需求/接口/页面，避免“生成一堆重复用例”；
- **可重放**：同一 source snapshot + 模板/模型版本 + seed → 同一候选集（AI 至少记录可复现参数）；
- **成本控制**：生成 Job 有配额/超时/最大候选数；大批量走队列；
- **敏感信息**：HAR/录制/扩展采集中的 `Authorization`、Cookie、PII 必须在 Ingest 阶段脱敏；原始快照加密存储并设置保留期。

#### 生成 Job 示例

```json
{
  "source": {"kind": "openapi", "ref": "artifact://specs/user-api@2026.12.05"},
  "options": {
    "include_negative": true,
    "include_boundary": true,
    "max_candidates": 50,
    "template": "api-crud@2"
  },
  "seed": 20261205
}
```

返回 `202 + job_id`；客户端通过 SSE/轮询看进度与候选。

### 5.3 测试数据管理

#### 数据集生命周期

```
草稿 DatasetVersion
  → 校验 schema/自然键/依赖/清理策略
  → 发布
  → 环境绑定（选择版本 + 基线 + 写模式）
  → 用例数据需求引用
  → 运行租约/创建/清理
  → 漂移检测/影响分析
```

#### 客户端数据管理能力

- **数据目录**：按项目/环境/类别/owner/PII 浏览；显示版本、漂移状态、最近使用；
- **数据集向导**：选择类别（reference/seed/fixture/flow/irreversible/secret/artifact）→ 定义字段/自然键/关系 → 清理策略 → 基线策略 → PII/脱敏 → 发布；
- **数据池**：seed/baseline/generated；导入 CSV/JSON；样本预览；健康检查；
- **数据配置（DataProfile）**：把数据集版本/基线/生成规则/seed 组合成命名配置（default/empty/large），运行时选择；
- **环境绑定**：数据集版本、基线版本、写模式、隔离模式、连接引用；
- **用例绑定**：从用例的数据需求跳到数据集；表单根据 schema 生成；显示数量/成本/清理方式；
- **数据计划预览**：运行前显示将创建多少数据、走 API 还是 DB、预计耗时、风险；
- **账本视图**：按运行/用例/实体查看创建、清理、隔离、过期；
- **残留/隔离区**：重试清理、审批删除、导出、通知 owner；
- **漂移看板**：按环境/数据集显示 baseline 差异、最后检查时间、阻断状态；
- **影响分析**：改数据集 schema → 受影响用例/数据集/环境绑定。

#### 数据需求与数据集示例

```json
{
  "alias": "user",
  "dataset_version": "user@3",
  "cardinality": {"min": 1, "max": 1},
  "binding": "generated",
  "constraints": {"status": "ACTIVE"},
  "cleanup": "api_delete"
}
```

```json
{
  "name": "user",
  "class": "fixture",
  "natural_key": ["username"],
  "columns": {
    "username": {"type": "string", "unique": true, "max_len": 32},
    "email": {"type": "email", "unique": true, "pii": true, "masking": "hash"},
    "password": {"type": "secret_ref", "required": true},
    "status": {"type": "enum", "values": ["ACTIVE", "DISABLED"]}
  },
  "cleanup": {
    "strategy": "api_delete",
    "endpoint": "DELETE /api/users/{id}",
    "tolerate": [404, 410],
    "retries": 3
  },
  "baseline": {"mode": "none"},
  "isolation": {"mode": "namespace"}
}
```

#### 运行前数据计划

```json
{
  "run_id": "run_01J...",
  "environment": "beta",
  "datasets": [
    {"dataset": "user@3", "count": 1, "create_via": "api", "cleanup": "api_delete"},
    {"dataset": "organization@2", "count": 1, "create_via": "seed", "cleanup": "none"}
  ],
  "estimated_seconds": 2,
  "warnings": [],
  "blocking": []
}
```

`blocking` 非空时禁止运行：例如基线漂移、环境只读但用例有写、租约冲突、无权限、secret 缺失。

#### 5.3.1 数据获取模式

不是所有数据都能“创建后删除”。客户端需要支持四种获取模式：

| 模式 | 适用 | 行为 | 清理 |
|---|---|---|---|
| `create` | 可批量创建的业务对象 | 新建实体 + 账本 + 租约 | 事务回滚/补偿删除 |
| `reserve` | 稀缺、有状态、不能删除的数据（已认证商户、特定权限账号、独占券码） | 从数据池独占租约，防止并行使用 | 释放 + 重置状态；不删除 |
| `borrow` | 只读基线/参考数据（字典、权限、商品类目） | 共享只读，不写 | 无清理 |
| `clone` | 需要修改但不想污染源的数据 | 从模板/基线复制到运行命名空间 | 删除副本 |

数据池条目状态：

```
AVAILABLE → RESERVED → IN_USE → AVAILABLE（重置成功）
                           └→ DIRTY（重置失败）→ RETIRED（人工处理）
```

`reserve` 是 v1 缺失的关键能力：它解决“不能创建、也不能删除”的数据复用问题。没有它，团队只能串行跑或共用账号。

---

## 6. 客户端信息架构

| 页面 | 核心能力 | 关键 API |
|---|---|---|
| 工作台 | 最近运行、漂移告警、残留数据、失败用例、待审批 | `/v1/dashboard` |
| 用例库 | 树/文件夹、标签、筛选、批量操作、导入导出 | `/v1/cases` |
| 用例编辑器 | 步骤、变量、数据需求、断言、预览、试运行、Diff | `/v1/case-versions/...` |
| 生成中心 | 选源、配置、Job 进度、候选评审、接受/拒绝、Provenance | `/v1/generation-jobs` |
| 数据目录 | 数据集卡片、类别、owner、版本、漂移徽标、搜索 | `/v1/datasets` |
| 数据集详情 | Schema 编辑、关系图、清理策略、基线、样本、影响分析 | `/v1/datasets/{id}` |
| 环境绑定 | 数据集版本、基线版本、写模式、隔离模式 | `/v1/environments/{id}/bindings` |
| 运行中心 | 队列、实时日志、步骤结果、数据账本、清理状态、产物 | `/v1/runs` |
| 测试计划 | 套件、环境、数据配置、定时/触发、通知 | `/v1/test-plans` |
| 基线/漂移 | 版本、Diff、审批、应用、回滚、漂移历史 | `/v1/baselines` |
| 残留/隔离区 | 列表、重试、审批删除、导出、owner 通知 | `/v1/quarantine` |
| 管理后台 | 项目/环境/角色/配额/SecretRef/审批/审计 | `/v1/admin/...` |

### 6.1 UX 原则

1. **预览优先**：发布/运行前先看数据计划、Diff、影响分析；
2. **失败关闭**：生产写、基线漂移、权限不足等必须阻断，不用“黄色警告”糊弄；
3. **异步可见**：所有 Job 有进度、日志、取消、重试；
4. **脱敏默认**：PII 默认掩码，查看明文需权限 + 审计；
5. **不传大文件**：基线/日志/视频走对象存储 + 预签名 URL；
6. **冲突可见**：并发编辑用 ETag，冲突时给 Diff 合并，不静默覆盖；
7. **批量高效**：列表支持多选、批量发布/运行/导出；
8. **深链**：用例/数据集/运行/账本都有稳定 URL，方便评审和排障。

---

## 7. API 设计

### 7.1 约定

- **OpenAPI 3.1**：客户端 SDK 由 spec 生成（TypeScript/Python）；
- **JSON Schema**：所有可编辑实体暴露 schema，客户端据此生成表单；
- **游标分页**：`?cursor=&limit=`，不提供 offset 深分页；
- **乐观锁**：`ETag` + `If-Match`，冲突返回 `409`；
- **幂等**：`POST` 支持 `Idempotency-Key`，重试不重复创建；
- **异步**：耗时操作返回 `202 + Location: /v1/jobs/{id}`；
- **事件**：`GET /v1/runs/{id}/events` 用 SSE；可选 WebSocket；
- **错误**：RFC 9457 `application/problem+json`，稳定 `code`；
- **权限**：OAuth2/OIDC scopes + 项目角色；
- **审计**：所有 mutation 写 `AuditEvent`；
- **Webhook**：运行完成、漂移、清理失败、审批请求。

### 7.2 核心端点

```http
# 用例
POST   /v1/projects/{project}/cases
GET    /v1/cases?status=&tag=&owner=&cursor=
POST   /v1/cases/{case}/versions
GET    /v1/case-versions/{version}
POST   /v1/case-versions/{version}/validate
POST   /v1/case-versions/{version}/publish
POST   /v1/case-versions/{version}/preview-data-plan
GET    /v1/case-versions/{version}/diff?against=

# 数据集
POST   /v1/projects/{project}/datasets
GET    /v1/datasets?class=&env=&owner=
POST   /v1/datasets/{dataset}/versions
POST   /v1/dataset-versions/{version}/validate
POST   /v1/dataset-versions/{version}/publish
GET    /v1/datasets/{dataset}/impact
POST   /v1/datasets/{dataset}/preview

# 环境绑定
GET    /v1/environments/{env}/bindings
PUT    /v1/environments/{env}/bindings/{dataset}

# 生成
POST   /v1/generation-jobs
GET    /v1/generation-jobs/{job}
GET    /v1/generation-jobs/{job}/candidates
POST   /v1/generation-jobs/{job}/candidates/{candidate}/accept
POST   /v1/generation-jobs/{job}/candidates/{candidate}/reject

# 运行
POST   /v1/projects/{project}/runs
GET    /v1/runs/{run}
GET    /v1/runs/{run}/events            # SSE
POST   /v1/runs/{run}/cancel
GET    /v1/runs/{run}/data-ledger
POST   /v1/runs/{run}/cleanup
GET    /v1/runs/{run}/residual

# 计划 / 数据配置
POST   /v1/test-plans
POST   /v1/data-profiles
GET    /v1/data-profiles?env=

# 基线/漂移
GET    /v1/environments/{env}/drift
POST   /v1/baselines/{baseline}/versions
POST   /v1/baseline-versions/{version}/approve
POST   /v1/baseline-versions/{version}/apply
POST   /v1/baselines/{baseline}/rollback

# 审批/审计/隔离
POST   /v1/approvals
GET    /v1/approvals?status=pending
GET    /v1/audit-events
GET    /v1/quarantine
POST   /v1/quarantine/{item}/retry
```

### 7.3 创建运行示例

```http
POST /v1/projects/demo/runs
Idempotency-Key: 9f1c2e7a-...
Content-Type: application/json

{
  "environment": "beta",
  "cases": ["casever_01J..."],
  "data_profile": "default",
  "seed": 20261205,
  "overrides": {"base_url": "https://beta.example.com"}
}
```

```http
202 Accepted
Location: /v1/runs/run_01J...
{
  "run_id": "run_01J...",
  "status": "preflight",
  "links": {"events": "/v1/runs/run_01J.../events"}
}
```

预检失败时返回 `409`/`422` + `blocking` 列表，不创建半成品运行。

### 7.4 API 版本与客户端兼容

- `/v1` 对外稳定：只做加法（新增字段/端点），不做破坏性修改；
- 破坏性变更走 `/v2`，并保留旧版本至少 N 个发布周期；
- 客户端请求带 `X-Client-Version`，服务端声明最低支持版本；
- 弃用使用 `Deprecation` / `Sunset` 响应头 + 变更日志；
- OpenAPI spec 纳入契约测试，SDK 按版本生成并锁定；
- 服务端不接受“客户端本地校验通过”作为安全依据，所有校验重跑。

---

## 8. 权限、安全与审计

### 8.1 角色

| 角色 | 用例 | 数据 | 运行 | 环境 | 说明 |
|---|---|---|---|---|---|
| Viewer | 查看 | 查看（脱敏） | 查看 | 只读 | 只读 |
| Author | 编辑草稿 | 查看/引用 | 触发测试运行 | 只读 | 不能发布 |
| Publisher | 发布 | 引用 | 运行 | 只读 | 需评审 |
| Runner | 查看 | 查看 | 运行/取消 | 指定环境 | 不能改用例/数据 |
| Data Steward | 查看 | 编辑/发布数据集 | 查看 | 绑定数据 | 管数据契约/基线 |
| Approver | 查看 | 审批基线/破坏性变更 | 查看 | 审批生产写 | 双人复核 |
| Admin | 管理 | 管理 | 管理 | 管理 | 平台管理员 |

> 用例的 Publisher/Approver 实际由 **Git reviewer/committer** 承担；平台不提供用例审批 API。平台 `Approver` 只负责**数据基线/破坏性变更/生产写例外**。

### 8.2 环境权限

| 环境 | 运行 | 写数据 | 基线应用 | 说明 |
|---|---|---|---|---|
| dev | 允许 | 允许 | 允许 | 开发自测 |
| beta | 允许 | 允许（命名空间隔离） | 允许（审批） | 日常测试 |
| sandbox | 允许 | 允许 | 允许 | 支付/消息等不可回退 |
| prod | 只读运行 | 默认禁止 | 禁止 | 例外需审批 + 短时令牌 |

### 8.3 密钥与 PII

- 客户端/API 只返回 `secret_ref`，永不返回值；
- Agent 在运行时通过 Secret Manager 解析，短 TTL；
- PII 默认脱敏；`unmask` 权限单独授予，操作审计；
- 日志、报告、事件流统一脱敏；
- 生产派生数据必须先脱敏/子集化，禁止原样入测试环境；
- 数据导出需审批，带水印/审计。

### 8.4 生产写例外

```
Approver 发起/批准
  → 生成短时 token（绑定 project/env/case/table/过期时间）
  → Run 准入校验 token
  → Agent 使用 scoped token
  → 审计记录 who/what/when/why
  → 到期自动失效
```

要求：

- 默认拒绝；
- 只允许白名单用例/表；
- 双人复核；
- 全程审计；
- 不可用于批量/自动化脚本。

### 8.5 Agent 安全

- Agent 主动拉取，不开放入站；
- mTLS + 签名 bundle + 校验和；
- 每运行短时凭证，按环境/操作限权；
- Agent 本地不持久化密钥；
- 生产 Agent 与测试 Agent 分池；
- 心跳/版本/健康上报。

### 8.6 多租户隔离与配额

- 所有业务表带 `workspace_id`/`project_id`；Repository 层强制过滤；可选 PostgreSQL RLS 兜底；
- 对象存储按 `workspace/project` 前缀；队列按项目分区；缓存 key 带项目；
- 跨项目引用默认拒绝（用例、数据集、基线、SecretRef 都不允许跨项目）；
- 配额：并发运行数、生成候选数、数据存储量、API 速率、单次运行数据量；
- 配额告警和硬限制分开：告警提前通知，硬限制在准入期拒绝；
- 审计事件按项目隔离，平台管理员可全局检索。

---

## 9. 一致性与可靠性

### 9.1 运行状态机

```
QUEUED ─▶ PREFLIGHT ─▶ DISPATCHED ─▶ RUNNING ─▶ CLEANING ─▶ SUCCEEDED
  │           │              │            │          │
  └▶CANCELLED └▶REJECTED     └▶FAILED     ├▶FAILED  ├▶CLEANUP_FAILED
                                          └▶CANCELLED└▶CANCELLED
                                                          │
                                                      ARCHIVED
```

- `PREFLIGHT` 失败：不创建租约、不派发；
- `RUNNING` 失败：仍进入 `CLEANING`；
- `CLEANING` 失败：标记 `CLEANUP_FAILED`，租约进入隔离区/重试队列；
- 取消：停止派发新用例；已执行用例正常清理。

### 9.2 租约状态机

```
RESERVED → PROVISIONING → ACTIVE → RELEASING → RELEASED
                              │          │
                              │          └→ QUARANTINED
                              └→ EXPIRED → CLEANUP_PENDING → ...
```

- `RESERVED`：准入通过，占位，防并发冲突；
- `PROVISIONING`：Agent 正在创建；
- `ACTIVE`：已创建，可被用例使用；
- `RELEASING`：清理中；
- `RELEASED/QUARANTINED/EXPIRED`：终态/待处理；
- 租约带 `expires_at`；Agent 心跳丢失后由控制面标记过期并调度清理。

### 9.3 幂等与对账

- `POST` 带 `Idempotency-Key`；同 key 返回同一结果；
- 创建/删除/归档接口必须幂等；
- 账本事件用 `(run_id, lease_id, type, entity_ref)` 去重；
- Agent 本地 buffer 断点续传；服务端按 `seq` 去重；
- 清理失败：指数退避 → 隔离区 → 人工/定时重试；
- 对账任务：定期比对租约状态与真实资源（DB/API），修正 `UNKNOWN`；
- **不追求 exactly-once**：追求“幂等 + 可对账 + 可补偿”。

### 9.4 事件与通知

- Outbox 模式：DB 事务写业务 + outbox，异步投递；
- 至少一次投递 + 消费端去重；
- 事件：`run.queued/started/finished`、`data.cleanup_failed`、`baseline.drift_detected`、`approval.requested`；
- Webhook/邮件/IM 通知；可配置订阅。

---

## 10. 性能与数据量

客户端的性能瓶颈通常不是 API，而是“数据太大、预览太慢、列表太多”。优化点：

| 场景 | 优化 |
|---|---|
| 数据集样本 | 只返回 N 条脱敏样本；支持分页/随机采样 |
| 基线浏览 | 不下载全量；显示 manifest/统计；按主键查询 |
| 用例列表 | 游标分页 + 索引（project/status/owner/tag/updated_at） |
| 生成候选 | 只返回摘要；Diff 按需加载 |
| 运行日志 | SSE 增量；历史日志对象存储 + 预签名 URL |
| 批量操作 | 异步 Job；返回 202 + 进度 |
| 搜索 | 轻量全文索引（可选 OpenSearch/Postgres FTS） |
| 目录缓存 | ETag + 短 TTL；失效事件驱动 |
| 大文件 | 对象存储；客户端直传预签名 URL，不经过 API |

### 10.1 预览与成本

运行前必须给用户：

- 将创建多少条数据；
- 走 API/DB/seed 哪条路径；
- 预计耗时；
- 是否需要审批；
- 是否有漂移/租约冲突/权限问题；
- 失败时的清理策略。

这比“跑完再说”更能防止误操作和资源浪费。

---

## 11. 技术栈与仓库结构

### 11.1 默认技术栈

| 层 | 建议 | 理由 |
|---|---|---|
| 控制面 API | FastAPI + Pydantic | 与现有 Python 技术栈一致，OpenAPI 原生 |
| 元数据 | PostgreSQL | 事务、JSONB、成熟 |
| 队列/锁 | Redis + Arq/Celery，或 Temporal | 异步 Job、分布式锁、重试 |
| 对象存储 | S3/MinIO | 基线、日志、截图、视频 |
| 密钥 | Vault/KMS/云 Secret Manager | 客户端不接触明文 |
| 客户端 | React + TypeScript；桌面用 Tauri/Electron | OpenAPI SDK 生成；跨平台 |
| 执行代理 | Python + pytest/Playwright；Docker | 复用现有运行时 |
| 认证 | OIDC/Keycloak | SSO、RBAC |
| 观测 | OpenTelemetry + Prometheus/Grafana | 运行/队列/错误 |
| 测试 | pytest + Testcontainers + 契约测试 | 平台自身的质量 |

### 11.2 仓库结构（建议）

```
platform/
  api/              # FastAPI 路由、DTO、鉴权
  domain/           # 实体、领域服务、状态机
  store/            # Postgres 仓储、迁移
  jobs/             # 生成、基线、漂移、清理
  events/           # outbox、webhook
  auth/             # OIDC、RBAC、审计
agent/
  runtime/          # pytest/Playwright 执行器
  data_sdk/         # lease/ledger/guard/secret
  transport/        # 拉包、事件流、断点续传
client/
  app/              # 页面与组件
  sdk/              # OpenAPI 生成客户端
shared/
  schemas/          # OpenAPI、JSON Schema、事件 schema
  contracts/        # 数据契约 schema
infra/
  migrations/
  docker/
  k8s/
```

**复用而非重写**：

- `DatabaseHelper` 作为 Agent 内部低层驱动；
- `TestDataGenerator` 作为生成器；
- `logger/masking` 作为脱敏库；
- `security` 作为密钥工具；
- `APIClient` 作为 Agent 的 HTTP 客户端。

这些不再作为公开 API 暴露给用例作者。

---

## 12. MVP 与路线图

### 12.1 MVP 的核心闭环

```
作者建用例 → 绑定数据需求 → 运行 → 租约/账本 → 清理 → 报告
```

**先做这个闭环，不要先做生成。** 没有可靠的执行/数据闭环，生成的用例只是“看起来能跑”的文本。

### 12.2 MVP 范围

| 模块 | 包含 | 不包含 |
|---|---|---|
| 身份 | 项目、环境、基础 RBAC | 复杂配额/计费 |
| 用例 | Git 索引、编辑器、校验、分支/PR、试运行、编译器（API/UI 步骤） | 平台内协作/审批 |
| 数据 | 数据集 CRUD、版本、环境绑定、数据需求 | 基线 apply、复杂脱敏 |
| 运行 | 编排、Agent、签名包、租约、账本、清理 | 多 Agent 池调度 |
| 客户端 | 用例库/编辑器、数据目录、运行中心 | 生成中心、漂移看板 |
| 审计 | 关键 mutation 留痕 + Git 历史 | 全量合规报表 |

### 12.3 阶段

| 阶段 | 周期 | 交付 | 验收 |
|---|---|---|---|
| M0 基础 | 2-3 周 | Repo 连接、Case Index、元数据模型、迁移、Auth/RBAC、Dataset CRUD/版本/发布 API | 客户端能浏览 Git 用例、建数据集并发布 |
| M1 闭环 | 3-4 周 | 用例编辑器、分支/commit/PR、webhook reindex、Compiler/Adapter、Run Orchestrator、Agent、Lease/Ledger/Cleanup | 客户端能改用例开 PR；合并后能端到端跑通，残留可查、可清理 |
| M2 生成 | 3-4 周 | Generation Source/Job/Candidate（产出 draft 文件）、OpenAPI/HAR/扩展适配、PR check | 生成 10 条候选，人工接受 ≥ 5 条，并走 Git 评审 |
| M3 治理 | 3-4 周 | Baseline/Drift/Apply/Rollback、审批（仅数据/生产写）、隔离区、配额/看板 | 漂移可阻断；生产写 0；清理成功率 ≥ 99.5% |

**团队**：2 后端 + 1 前端 + 1 QA/基础设施；MVP 约 2-3 个月，完整平台 5-6 个月。

### 12.4 优先级建议

1. **P0**：元数据模型 + 用例/数据集版本 + 运行闭环 + 账本 + 写保护；
2. **P1**：生成中心 + 候选评审 + 数据预览/影响分析；
3. **P2**：基线/漂移/审批 + 残留/隔离区 + 配额/看板；
4. **P3**：多 Agent 池、性能优化、开放 API/插件。

---

## 13. 验收指标

| 指标 | 定义 | 目标 |
|---|---|---|
| 用例发布校验通过率 | validate 通过 / 提交发布 | ≥ 95% |
| 用例创建耗时 | 从新建到首次试运行 | < 10 分钟 |
| 运行准入耗时 | 提交到 PREFLIGHT 完成 | P95 < 5s |
| 数据残留率 | 残留实体 / 创建实体 | < 0.1% |
| 清理成功率 | 成功清理 / 总清理 | ≥ 99.5% |
| 租约过期恢复 | 过期到清理完成 | < 5 分钟 |
| 生成候选接受率 | accepted / proposed | ≥ 50%（人工评审） |
| 生成重复率 | 重复候选 / 总候选 | < 10% |
| 漂移阻断 | 关键表漂移未阻断次数 | 0 |
| 生产写 | 未授权生产写 | 0 |
| 密钥/PII 泄露 | 客户端/日志明文事件 | 0 |
| API 性能 | 非 Job 接口 P95 | < 300ms |

---

## 14. 风险与反模式

| 风险/反模式 | 后果 | 对策 |
|---|---|---|
| 低代码用例表达力不足 | 复杂场景写不了，团队回流到脚本 | 保留“代码步骤/代码用例”逃生口，结构化模型覆盖 80% |
| 客户端直连数据库 | 权限/审计/凭证失控 | 客户端只调 API；Agent 执行 |
| 生成用例不经评审 | 假用例、错误断言、维护灾难 | 候选 + Diff + 人工接受；质量门禁 |
| 账本仍放在进程内 | 崩溃/多用户丢数据 | 服务端 Lease/Ledger + 对账 |
| 把全量基线传给客户端 | 性能/PII/成本灾难 | 只给 manifest/统计/样本 |
| 密钥/PII 下发客户端 | 泄露 | SecretRef + 脱敏 + 权限 |
| 运行准入用最终一致 | 并发租约冲突/重复创建 | 事务内创建 Run + Lease |
| 过早抽象 | 3 个月还在建模型 | MVP 只做核心实体，按场景扩展 |
| 用例模型绑死 Playwright | 以后接 API/桌面/性能测试困难 | Runtime Adapter；步骤模型与执行器解耦 |
| 忽略 schema 演进 | 老用例批量失效 | 版本 + 影响分析 + 兼容窗口 |
| 只靠 UI 做权限 | 绕过 UI 直接调 API | 服务端强制 RBAC |
| 把生成候选当已发布 | 未评审用例进套件 | 候选与发布严格分离 |

---

## 15. 一页纸清单

**必须做**

- [ ] 元数据模型：Case/CaseVersion/DataRequirement/DatasetVersion/Run/Lease/Ledger；
- [ ] 用例草稿/发布分离，发布版本不可变；
- [ ] 数据集版本/环境绑定/数据需求；
- [ ] 控制面 + Agent + 签名运行包；
- [ ] 服务端 Lease/Ledger/Cleanup + 崩溃对账；
- [ ] 运行准入 + 代理 scoped token + DB 只读凭证；
- [ ] 客户端：用例库/编辑器、数据目录、运行中心；
- [ ] 审计 + RBAC + SecretRef + PII 脱敏。

**下一步做**

- [ ] 生成中心（OpenAPI/HAR/扩展/AI）+ 候选评审；
- [ ] 基线/漂移/应用/回滚 + 审批；
- [ ] 残留/隔离区控制台；
- [ ] 影响分析 + 数据计划预览；
- [ ] Webhook/通知 + 配额/看板。

**不要做**

- [ ] 客户端直连数据库；
- [ ] 生成用例不评审直接发布；
- [ ] 全量基线下发客户端；
- [ ] 进程内账本作为系统记录；
- [ ] 生产写靠“大家注意”；
- [ ] 把用例模型绑死在 Playwright 上。
