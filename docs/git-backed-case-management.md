# Git-Backed 用例管理设计

> 前提：客户端管理用例；评审/审批/合并由 Git 的 reviewer/committer 完成；平台不实现审批流。
> 结论：**Git 是唯一事实来源；客户端是 Git 的编辑器/入口；平台只做索引、校验、运行编排、数据账本。**
> 关联文档：[测试数据 DB 方案](test-data-db-strategy.md)、[客户端平台 v2](test-platform-client-design.md)
>
> **布局说明（2026-12）**：Python 工程位于 `engine/`。本文中的用例/数据 Git 路径若指本仓库，必须带 `engine/` 前缀（如 `engine/tests/api/...`、`engine/test_data/...`）；客户端展示层可以去掉该前缀，但索引/API/提交保存完整仓库路径。

---

## 0. 三个原则

### 原则一：Git 是唯一事实来源

- 用例内容、版本、变更历史、评审、审批、合并都在 Git；
- 平台不复制一套 `CaseVersion` 作为第二事实来源；
- 平台数据库只存**只读索引**（搜索/列表）和**运行快照**（pin 住 commit）；
- 索引可以随时从 Git 重建，索引坏了不影响运行正确性。

### 原则二：客户端不实现审批流

- 不做平台内 Review/Approve/Comment；
- 评审人、提交人、合并权限沿用 Git 的 reviewer/committer、CODEOWNERS、branch protection；
- 客户端只负责“编辑 + 校验 + 提交 PR + 展示状态”；
- 平台不提供“绕过 Git 直接发布用例”的入口。

### 原则三：平台做 Git 不擅长的事

| 能力 | Git | 平台 |
|---|---|---|
| 内容版本/历史 | ✅ 原生 | 只索引 |
| 评审/审批 | ✅ reviewer/committer | 不重复 |
| 分支/合并 | ✅ 原生 | 不重复 |
| 结构化编辑/表单 | ❌ | ✅ 客户端 |
| 搜索/筛选/批量 | ❌（弱） | ✅ 索引 |
| 数据需求校验 | ❌ | ✅ 数据目录 |
| 运行编排/租约/账本 | ❌ | ✅ 平台 |
| 生产数据基线/脱敏 | ❌ | ✅ 平台 |

一句话：**Git 管“用例是什么、谁批准”，平台管“用例需要什么数据、怎么跑、跑了什么”。**

---

## 1. 总体架构

```
┌─────────────────────────────────────────────────────────────┐
│ 客户端（Web / 桌面）                                         │
│  用例库 │ 用例编辑器 │ 校验 │ 提交 PR │ 运行 │ 数据绑定      │
└───────────────┬─────────────────────────────────────────────┘
                │ Git Provider API（branch / commit / PR）
┌───────────────▼─────────────────────────────────────────────┐
│ Git 仓库（事实来源）                                         │
│  tests/**/*.case.yaml │ test_*.py │ requirements.yaml         │
│  branch protection │ CODEOWNERS │ reviewers/committers       │
└───────────────┬─────────────────────────────────────────────┘
                │ webhook / CI
┌───────────────▼─────────────────────────────────────────────┐
│ 平台（控制面）                                               │
│  Git Sync/Indexer → Case Index（只读）                       │
│  Validation Service（schema/compile/data requirements）      │
│  Run Orchestrator（pin git_commit + data versions + seed）   │
│  Data Catalog / Baseline / Lease / Ledger                    │
└───────────────┬─────────────────────────────────────────────┘
                │ 签名运行包
┌───────────────▼─────────────────────────────────────────────┐
│ Agent（执行面）                                              │
│  checkout git_commit → 执行 pytest/Playwright → 回传账本     │
└─────────────────────────────────────────────────────────────┘
```

关键点：

- 客户端**不直接改 main**：所有变更通过分支 + PR/MR；
- 平台**不合并 PR**：合并由 Git reviewer/committer 完成；
- 平台**不存用例正文**：只存索引和运行 pin；
- Agent 执行的是 **Git commit**，不是平台里的“用例版本”。

---

## 2. Git 仓库结构

### 2.1 目录约定

```
engine/
  tests/
    api/
      user/
        create_user.case.yaml     # 客户端管理的结构化用例
        create_user_test.py       # 可选：手写/生成的执行代码
    e2e/
      login/
        login.case.yaml
  test_data/
    requirements.yaml             # 用例 → 数据需求（可选，也可写在 case 文件里）
    fixtures/
```

建议：

- 一个用例一个文件，便于 Diff/评审/冲突定位；
- `case_id` 稳定，文件路径可变；
- 结构化用例用 `*.case.yaml`；代码用例用 `test_*.py`；
- 大文件/截图/视频不进 Git（对象存储引用）；
- 敏感信息不进 Git（`secret_ref`）。

**模块 = 目录**：`engine/tests/api/user/create_user.case.yaml` 的 Git 路径是 `engine/tests/api/user/...`；客户端展示的 `module_path` 可以去掉 `engine/` 前缀，显示为 `tests/api/user`，但索引/API/提交保存完整仓库路径。客户端模块树由所有用例的目录前缀聚合而成，不建独立 `module` 表；空目录不显示（Git 不跟踪空目录）。目录重命名/移动走 Git PR，`case_id` 保持不变。

### 2.2 结构化用例格式

```yaml
# tests/api/user/create_user.case.yaml
schema_version: 1
id: user.create
name: 创建用户后查询
owner: qa-user
types: [smoke]
tags: [user]
runtime: api

variables:
  username: {source: generated, generator: username}
  email: {source: generated, generator: email}

steps:
  - action: api
    method: POST
    path: /api/users
    body:
      username: "${username}"
      email: "${email}"
      password: "${secret.TEST_USER_PASSWORD}"
    capture: {user_id: "$.id"}
    register_as: user
    assert: {status: 201}

  - action: api
    method: GET
    path: /api/users/${user_id}
    assert:
      status: 200
      json: {id: "${user_id}"}

data_requirements:
  - alias: user
    dataset_version: user@3
    cardinality: {min: 1, max: 1}
    binding: case_created
    cleanup: api_delete
```

规则：

- `id` 全局唯一，CI 校验重复；
- `schema_version` 用于格式演进；
- `types` 是测试类型数组，取 `smoke` / `regression` / `security` / `performance`，可多值；
- `tags` 只放业务标签（`user` / `auth` / `payment`），不要把 `smoke` 等类型混进标签；
- `dataset_version` 必须存在且已发布；
- `secret.*` 只引用，不落值；
- `register_as` 把创建结果绑定到数据需求，便于清理；
- 代码用例可以在 Python 文件头写元数据，或由 `requirements.yaml` 补充。

### 2.3 代码用例的兼容

不是所有用例都适合结构化：

```python
# tests/e2e/complex_flow_test.py
CASE_META = {
    "id": "e2e.complex_flow",
    "name": "复杂审批流",
    "owner": "qa-e2e",
    "types": ["smoke"],
    "tags": ["approval"],
    "runtime": "playwright",
    "data_requirements": [
        {"alias": "tenant", "dataset_version": "tenant@2", "binding": "reserve"},
    ],
}
```

- 客户端可以列出、搜索、打开（代码编辑器/只读）；
- 结构化编辑只对 `*.case.yaml` 生效；
- 两类用例统一进索引，统一运行。

---

## 3. 客户端工作流

### 3.1 编辑 → 校验 → 提交 PR

```
1. 列表/搜索（读平台索引）
2. 打开用例（读 Git 文件 + blob SHA）
3. 编辑草稿（本地或服务端 draft）
4. 校验（schema/compile/data requirements/secret/env）
5. 提交评审：
   - 创建分支 testcase/{case_id}/{shortid}
   - commit（作者 = 当前用户）
   - push
   - 打开 PR/MR（模板含 case_id、数据需求、校验结果）
6. CI 检查（schema/compile/data requirements/可选 dry-run）
7. Git reviewer/committer 评审、批准、合并
8. webhook → 平台重新索引 → 可选触发运行
```

### 3.2 草稿策略

| 方案 | 优点 | 缺点 | 建议 |
|---|---|---|---|
| 纯本地草稿 | 简单、无服务端状态 | 换设备丢失、无法多端 | 单人/轻量可用 |
| 服务端 `case_draft` | 多端、可恢复 | 不是事实来源，需清理 | 推荐；标记“未提交” |
| 每次保存都 commit | 实时进 Git | 噪音大、PR 难评审 | 不推荐 |

推荐：**服务端草稿（可选）+ 提交时一次 commit/PR**。草稿表不是事实来源，PR 合并/关闭后归档。

### 3.3 并发与冲突

- 打开时记录 `base_commit` + `blob_sha`；
- 提交前检查 base 是否仍是最新；过期则提示刷新/Diff；
- 不做自动 merge；冲突交给 Git/用户；
- 不对 protected branch 强推；
- 同一用例的多个 PR 由 reviewer 决定合并顺序。

### 3.4 提交身份

三种模式：

| 模式 | 说明 | 建议 |
|---|---|---|
| 用户 OAuth | 用用户 Git 身份提交，作者真实 | 推荐；需 Git App/OAuth |
| 平台 Bot | Bot 提交，PR 里注明操作人 | 备选；审计稍弱 |
| Bot + Co-authored-by | Bot 提交，Co-author 记录用户 | 折中 |

要求：

- 平台 Token 最小权限（repo/branch/PR），不具备 admin/bypass；
- 不代替 reviewer/committer 合并；
- 提交信息模板包含 case_id、变更摘要、数据需求变更。

### 3.5 PR 模板

```markdown
## Case
- id: user.create
- path: tests/api/user/create_user.case.yaml
- action: update
- types: smoke, regression

## Data requirements
- user@3 (binding: case_created, cleanup: api_delete)

## Validation
- [x] schema
- [x] compile
- [x] data requirements
- [ ] dry-run (optional)

## Run
- run_id: run_01J... (optional)
```

---

## 4. 平台侧组件

### 4.1 Git Provider Adapter

支持：

- GitHub / GitLab 优先；
- Gitee / Bitbucket 后续适配；
- 能力：读取文件/树、创建分支、commit、push、创建 PR/MR、查询 PR 状态、评论/检查状态（可选）、webhook 验签。

抽象接口（示意）：

```python
class GitProvider:
    def list_tree(self, repo, ref, path) -> list[TreeItem]: ...
    def read_file(self, repo, ref, path) -> FileContent: ...
    def create_branch(self, repo, branch, from_ref) -> None: ...
    def commit_files(self, repo, branch, files, message, author) -> Commit: ...
    def open_pr(self, repo, source, target, title, body) -> PullRequest: ...
    def get_pr(self, repo, number) -> PullRequest: ...
    def set_check(self, repo, commit, name, status, summary) -> None: ...
```

### 4.2 Git Sync / Indexer

- 触发：webhook（push/PR merged）、定时对账、手动刷新；
- 增量：按 commit diff 只解析变更文件；
- 全量：定期重建索引，修复漏 webhook；
- 解析：按 `*.case.yaml` schema + `test_*.py` 元数据 + `requirements.yaml`；
- 写入 `case_index`，记录 `git_commit`/`blob_sha`/`content_hash`；
- 索引带 `indexed_at`/`stale` 标记；运行不依赖索引。

### 4.3 Case Index（只读模型）

```sql
repo(
  id, project_id, provider, url, default_branch, auth_ref, status
)

case_index(
  id, repo_id, case_id, path, module_path, blob_sha, content_hash,
  name, owner, types, tags, runtime, schema_version,
  git_commit, indexed_at, status
)

case_draft(  -- 可选，不是事实来源
  id, project_id, case_id, base_commit, path,
  content, content_hash, author, updated_at
)

git_sync_event(
  id, repo_id, delivery_id, event, ref, commit,
  status, received_at
)
```

约束：

- `unique(repo_id, case_id)`；
- `unique(repo_id, path)`；
- `unique(repo_id, delivery_id)` 防 webhook 重放；
- 索引可 `TRUNCATE` 后从 Git 重建。

### 4.4 Validation Service

校验分三层：

| 层 | 内容 | 时机 |
|---|---|---|
| Schema | YAML/JSON 结构、字段类型、必填 | 客户端保存/提交前 + CI |
| Compile | 步骤 → IR/执行代码、变量、选择器 | 提交前 + CI |
| Data | 数据集版本存在、环境已绑定、清理策略、secret 引用 | 提交前 + CI + 运行前 |

输出统一：

```json
{
  "ok": false,
  "errors": [
    {"code": "DATA_DATASET_VERSION_MISSING", "path": "data_requirements[0]", "message": "user@4 未发布"}
  ],
  "warnings": []
}
```

### 4.5 PR Check Reporter

- 平台把校验结果回写 Git commit status/check；
- check 名称稳定：`case-schema`、`case-compile`、`case-data`；
- 分支保护要求这些 check 通过；
- 平台不可用时，CI 可在本地跑同一套校验库，避免完全阻塞。

### 4.6 Webhook Handler

事件：

- `push`（main/分支）
- `pull_request.opened/synchronize/closed`
- `release/tag`（可选）

处理：

1. 验签（HMAC）；
2. `delivery_id` 幂等；
3. 记录 `git_sync_event`；
4. 增量 reindex；
5. PR merged → 触发后置校验/运行（可配置）；
6. 失败 → 重试 + 对账任务兜底。

### 4.7 Run Orchestrator

Run 不读索引，直接读 Git：

```json
{
  "repo": "git@...:qa/auto_test.git",
  "git_ref": "main",
  "git_commit": "abc123...",
  "case_files": [
    {"case_id": "user.create", "path": "tests/api/user/create_user.case.yaml", "blob_sha": "def456..."}
  ],
  "data_profile": "default",
  "dataset_versions": ["user@3", "organization@2"],
  "baseline_versions": ["baseline_2026_12_05"],
  "seed": 20261205
}
```

- 用例正文从 Git checkout，不使用索引内容；
- 索引只用于列表/搜索/展示；
- Run 记录 `git_commit` + `blob_sha` + 数据版本 + seed，保证可复现；
- PR 分支运行标记 `source=pr`，数据隔离/只读策略可更严格。

---

## 5. 运行与版本

### 5.1 版本定义

| 对象 | 版本 | 来源 |
|---|---|---|
| 用例 | `git_commit` + `blob_sha` | Git |
| 数据契约 | `dataset_version` | 平台 |
| 基线 | `baseline_version` | 平台 |
| 运行 | `run_id` | 平台 |
| 执行产物 | `bundle_hash` | 编译器 |

Run 的复现三件套：

```
Run = git_commit + dataset_versions + baseline_versions + seed + bundle_hash
```

任何一项变化 → 新 Run。

### 5.2 运行来源

| 来源 | git_ref | 说明 |
|---|---|---|
| main | `main` | 正式回归 |
| PR | `refs/pull/{n}/head` | 预合并验证；数据隔离更严格 |
| tag | `v1.2.3` | 发布验证 |
| local | commit SHA | 本地调试 |

### 5.3 回滚

- 用例回滚 = Git revert；
- 数据回滚 = 切换 baseline 指针；
- 运行回滚 = 用旧 `git_commit` + 旧数据版本重跑；
- 平台不提供“用例版本回滚”按钮，避免与 Git 冲突。

---

## 6. 权限与安全

### 6.1 权限分工

| 能力 | 谁负责 |
|---|---|
| 编辑用例 | 客户端用户（平台 Author 角色） |
| 提交 PR | 客户端用户（Git 身份） |
| 评审/批准 | Git reviewer |
| 合并 | Git committer |
| 分支保护/CODEOWNERS | Git 管理员 |
| 数据目录/基线 | 平台 Data Steward |
| 运行 | 平台 Runner |
| 生产写例外 | 平台 Approver + 审计 |

平台**不提供**“批准用例”“合并 PR”“绕过 reviewer”的 API。

### 6.2 Git Token

- 使用 Git App / OAuth，最小 scope；
- Token 加密存储，短 TTL；
- 不具备 admin、bypass branch protection 权限；
- 按仓库授权，不跨项目复用；
- 记录操作审计（谁、何时、哪个 PR）。

### 6.3 内容安全

- 用例文件禁止明文密钥；只允许 `secret_ref`；
- 客户端校验 + CI 扫描（secret scanning）；
- 大文件/截图/视频走对象存储，不进 Git；
- 提交前脱敏（HAR/录制数据）；
- 平台日志/报告中脱敏。

### 6.4 审计

- Git 历史 = 用例变更/评审/合并审计；
- 平台 `git_sync_event` = 索引同步审计；
- 平台 `audit_event` = 数据/运行/权限变更审计；
- 不重复记录 Git 的 approval，避免双份审计。

---

## 7. 优缺点与取舍

### 7.1 优点

- **单一事实来源**：不存在 DB/Git 双写和漂移；
- **审批原生**：reviewer/committer、CODEOWNERS、branch protection 直接复用；
- **审计完整**：Git 历史不可变，Diff/Blame 成熟；
- **CI 集成**：PR check 天然适合 schema/compile/data 校验；
- **客户端轻**：不需要实现版本/审批/评论，只做编辑与入口；
- **可回滚**：Git revert 即可。

### 7.2 缺点与缓解

| 缺点 | 影响 | 缓解 |
|---|---|---|
| Git API 限流/延迟 | 保存/提交慢 | 草稿本地/服务端缓存；批量提交；退避 |
| 大仓库 clone 慢 | 索引/运行慢 | shallow clone；稀疏 checkout；增量索引 |
| 索引可能滞后 | 列表不是最新 | 显示 `stale`；webhook + 定时对账；运行读 Git |
| 合并冲突 | 多人改同一文件 | 一个用例一个文件；短分支；提交前检查 base |
| UI 复杂 | 用户要理解分支/PR | 客户端隐藏 Git 细节；一键“提交评审” |
| Git 不适合富文本/二进制 | 视觉用例难 | 结构化 YAML + 对象存储引用；LFS 备选 |
| 分支堆积 | 仓库混乱 | 自动删除已合并分支；命名规范；TTL |
| Provider 差异 | 适配成本 | 抽象 Adapter；先支持 GitHub/GitLab |
| 离线编辑 | 无网不可提交 | 本地草稿；恢复后提交 |

### 7.3 不推荐：DB-first + Git 镜像

```
DB 编辑 → 导出 YAML → 提交 Git → 再同步回 DB
```

问题：

- 双事实来源，冲突/漂移；
- Git 里的内容可能是“生成的”，reviewer 看不懂；
- 回滚/合并复杂；
- 审计分裂。

除非客户端需要 Git 无法提供的强协作/富媒体能力，否则不要这么做。

---

## 8. 与“生成用例”的关系

生成用例仍然可以保留，但产物必须走 Git：

```
生成 Job → 候选（draft 文件） → 人工筛选 → 创建分支/PR → Git 评审/合并
```

- 生成候选**不直接进 main**；
- 候选文件包含 `provenance`（源、模型/模板版本、seed）；
- 生成器只产出 `*.case.yaml` 或代码 + 元数据；
- 评审仍在 Git，平台不新增审批流；
- 生成质量门禁（schema/compile/data/重复度）作为 PR check。

---

## 9. 落地路线

| 阶段 | 周期 | 交付 | 验收 |
|---|---|---|---|
| G0 只读索引 | 1-2 周 | Repo 连接、clone/fetch、解析、Case Index、列表/详情 | 客户端能浏览 Git 用例 |
| G1 编辑/提交 | 2-3 周 | 编辑器、校验、分支/commit/PR、webhook reindex | 客户端能改用例并开 PR；合并后索引更新 |
| G2 数据/运行 | 2-3 周 | 数据需求校验、Run pin commit、PR check、运行入口 | PR 能显示数据校验；运行可复现 |
| G3 生成/优化 | 按需 | 生成候选 → PR、索引对账、批量操作 | 生成候选走 Git 评审 |

**团队**：1 后端（Git 集成/索引）+ 1 前端（编辑器）+ 0.5 平台（校验/运行）。

---

## 10. 反模式

| 反模式 | 问题 | 正确做法 |
|---|---|---|
| 平台内再建 CaseVersion/审批 | 与 Git 双事实来源 | Git 管版本/审批 |
| 客户端直接写 main | 绕过评审 | 分支 + PR |
| 平台 Token 有 admin/bypass | 可绕过保护 | 最小权限 Bot |
| 索引当事实来源 | 漏 webhook 就错 | 运行读 Git；索引可重建 |
| 每次保存都 commit | PR 噪音 | 草稿 + 一次提交 |
| 用例文件存二进制 | Diff/合并困难 | YAML + 对象存储 |
| 用例 ID = 文件路径 | 重命名断历史 | 稳定 `case_id` |
| 明文密钥进 Git | 泄露 | `secret_ref` + secret scanning |
| 长期分支 | 合并地狱 | 短分支 + 自动清理 |
| 平台不可用就完全不能提交 | 阻塞 | CI 本地校验兜底 |

---

## 11. 一页纸

- **Git 是事实来源**：用例正文、版本、评审、审批、合并都在 Git。
- **客户端是编辑器**：列表/编辑/校验/提交 PR，不实现审批。
- **平台是索引 + 校验 + 运行**：Case Index 只读；Run pin `git_commit + data versions + seed`。
- **不建 CaseVersion/Approval 表**：Git commit 就是版本；reviewer/committer 就是审批。
- **数据需求**：写在 `*.case.yaml` 或 `requirements.yaml`；平台校验并生成 data plan。
- **生成用例也走 Git**：候选 → 分支 → PR → 评审 → 合并。
- **索引可重建**：webhook + 定时对账；运行不依赖索引。
- **权限不重复**：Git 管合并；平台管数据/运行/生产写例外。
