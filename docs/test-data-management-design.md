# 自动化测试数据治理方案

> 适用仓库：`auto_test`（pytest + Playwright + SQLAlchemy + YAML 数据驱动）
> 文档版本：v1.0 / 2026-12-05
> 目标读者：测试平台负责人、测试开发、后端/DBA、CI 维护者

> **后续修订（2026-12-05）**：如果后续以客户端统一管理用例、生成用例、测试数据，请优先阅读
> [客户端平台化后的测试平台架构（v2）](test-platform-client-design.md)。
> 本文中“YAML 作为契约/用例事实来源、进程内账本、pytest 钩子写保护、Git PR 评审”等假设需要按 v2 调整；
> v1 的数据分类、回退四级模型、基线一致性思路仍然适用。
>
> **布局说明（2026-12）**：Python 工程已迁入 `engine/`。本文中的 `src/`、`tests/`、`test_data/`、`output/` 若指本仓库，均相对于 `engine/`；Git/客户端持久化路径需带 `engine/` 前缀。

**目录**

- [0. 结论摘要](#0-结论摘要)
- [1. 现状盘点](#1-现状盘点)
- [2. 不足分析](#2-不足分析)
- [3. 设计目标与原则](#3-设计目标与原则)
- [4. 目标架构](#4-目标架构)
- [5. 数据分类与回退策略](#5-数据分类与回退策略)
- [6. 关键机制设计](#6-关键机制设计)
- [7. 落地设计（贴合本仓库）](#7-落地设计贴合本仓库)
- [8. 分阶段实施计划](#8-分阶段实施计划)
- [9. 验收标准与度量](#9-验收标准与度量)
- [10. 风险与取舍](#10-风险与取舍)
- [11. 附录](#11-附录)
- [12. 附：一页纸落地清单](#12-附一页纸落地清单)

---

## 0. 结论摘要

### 0.1 三个核心判断

**判断一：当前系统缺的不是“数据生成器”，而是“数据生命周期治理”。**

仓库里已经有 `TestDataGenerator`（Faker）、`DatabaseHelper`（SQLAlchemy）、`yaml_data` 数据驱动三件套，但它们分别解决“造数据”“连数据库”“读用例参数”三个孤立问题。真正决定测试数据是否可控的四个问题——**这条数据属于谁、能不能删、删失败怎么办、基础数据和生产差多少**——目前没有统一答案。

**判断二：“能不能回退”由写入路径决定，不能靠测试代码自觉。**

- 只有测试自己持有事务句柄的数据库写入，才能用事务回滚；
- 通过 API/UI 提交、被业务逻辑 commit、触发消息/支付/审计的写入，**事务回滚不了**；
- 对这类数据，正确做法不是“想办法删掉”，而是**隔离影响范围 + 留痕 + TTL 回收**。

当前系统把 `db` fixture 的 `transaction()` 当作通用回退手段，但 API/UI 用例根本不经过它；而真正写数据的示例用例（`tests/api/test_example.py`）又没有注册任何清理动作。这是“回退能力被高估”的典型表现。

**判断三：“测试环境基础数据与生产一致”不能等同于“把生产库导一份”。**

应拆成四层一致性契约，按数据集分别声明：

| 一致性级别 | 含义 | 适用数据 | 校验方式 |
|---|---|---|---|
| `schema` | 表结构、索引、迁移版本一致 | 所有表 | DDL 比对 + 迁移版本号 |
| `exact` | 行级内容完全一致 | 字典、权限、角色、配置 | 主键集合 + 行校验和 |
| `subset` | 关键业务子集一致 | 商品类目、组织、区域 | 契约选定主键 + 校验和 |
| `shape` | 结构/分布/约束一致，值可脱敏 | 用户、订单等业务数据 | 行数区间 + 字段分布 + 约束 |

把“一致”定义清楚，才能既满足业务真实性，又不把生产 PII、数据量和成本带进测试环境。

### 0.2 推荐架构一句话

> **以“数据契约”为单一事实来源，以“运行上下文”给数据打身份，以“数据账本”承接回退与补偿，以“基线快照 + 漂移检测”保证基础数据一致，以“写保护 + TTL 隔离”兜住不可回退数据。**

### 0.3 预期收益

- 生产环境误写从“靠人自觉”变为“默认拒绝、凭证级兜底”；
- API/UI 用例产生的脏数据从“无人清理”变为“有账本、可重试、可审计”；
- 基础数据漂移从“上线才发现”变为“每次运行前可检测、可阻断”；
- 并行（xdist）冲突从“固定用户名互撞”变为“运行级命名空间隔离”；
- 不可回退业务（支付、消息、审批）从“不敢测/删流水”变为“沙箱 + 专用租户 + TTL”。

### 0.4 如果只做三件事

1. **生产只读 + 凭证级兜底**：`prod` 默认拒绝写；只读账号 + 应用层 Guard 双保险。
2. **运行命名空间 + 清理账本**：所有写数据带 `run_id/worker` 身份；创建即注册清理，失败可隔离、崩溃可 GC。
3. **基础数据契约 + 漂移检测**：字典/权限/配置有基线、有校验和、每次运行前比对，漂移可阻断。

---

## 1. 现状盘点

### 1.1 已有能力

| 能力 | 现状 | 代码位置 | 评价 |
|---|---|---|---|
| 静态用例数据 | YAML 分组 + `@pytest.mark.yaml_data` 参数化 | `tests/conftest.py:288-397`、`src/data/yaml_cases_loader.py` | 能用，但只支持扁平参数，无引用/依赖/生命周期 |
| 随机数据生成 | Faker 封装、实例级 seed、批内唯一 | `src/data/data_faker.py` | 工具本身不错，但没有接入 fixture/用例 |
| 数据库访问 | 多数据库、参数化、标识符校验、事务上下文 | `src/data/db_helper.py` | 作为“低层驱动”合格，但没有表级策略/只读模式/快照 |
| DB 回滚 | `transaction()` 退出回滚同一 session 的写入 | `src/data/db_helper.py:265-300` | 仅覆盖经该 helper 的 DB 写，不覆盖 API/UI/异步 |
| 数据库 fixture | `db` fixture 在事务中 yield | `tests/api/conftest.py:117-143` | **全仓零用例引用**，装配从未被真实业务验证 |
| 环境配置 | 多环境 YAML、数据库连接、生产 restrictions | `environments/*.yaml`、`src/config/settings.py:195-230` | 只有连接信息，没有数据策略；`prod.yaml` 注释说只读，配置却允许 API 测试 |
| 凭证管理 | `.env` + `ENC[...]` 加密、日志脱敏 | `src/security/*`、`src/logger/masking.py` | 有安全基础设施，但用例 YAML 里仍有明文口令 |
| 视觉基线 | `test_data/visual/baseline` + SSIM | `src/core/visual_validator.py` | 只覆盖截图，不覆盖业务基础数据 |
| 并行 | 依赖里有 `pytest-xdist` | `pyproject.toml` | 日志有 worker 后缀，但数据没有 worker 隔离 |

### 1.2 关键代码证据

| 位置 | 事实 | 说明 |
|---|---|---|
| `tests/api/conftest.py:117-143` | `db` fixture 用 `DatabaseHelper.transaction()` 包住 yield | 只回滚该 helper 的 DB 会话；API 请求、其他连接、异步任务都不在事务内 |
| `tests/api/conftest.py:118` | `db` fixture 零引用 | 用 grep 检索 `def test_*(..., db)` 无命中；这条“安全路径”没有真实用例验证 |
| `tests/api/test_example.py:48-96` | 创建用户后不删除，固定用户名/邮箱 | 一旦启用真实环境，每次运行都会留下数据或撞 409 |
| `test_data/test_cases/api_user_cases.yaml:50-70` | `user_id: 1`、`id: 1` 硬编码 | 用例依赖环境里恰好存在 id=1 的用户，无法跨环境/跨运行稳定 |
| `test_data/test_cases/login_cases.yaml:1-16` | 明文账号口令 | 与仓库已有的加密/脱敏体系不一致 |
| `environments/prod.yaml:1-15` | 头注释“只读，禁止自动化测试”，但 `allow_api_tests: true` | 生产 API 测试被允许；`security.block_sensitive_operations` 无任何消费方 |
| `environments/base.yaml:60-72` | `database:` 只有 type/host/name/user | 没有读写角色、只读开关、基线、脱敏、清理策略 |
| `src/config/settings.py:195-230` | `DatabaseConfig` 无 `read_only`/`role`/`schema` 字段 | 无法在配置层表达“这个连接只读” |
| `src/data/db_helper.py:57-1038` | 只有 CRUD + 事务，没有 snapshot/restore/schema 反射/清理账本 | 低层驱动，不应承担治理职责，但上层也没有 |
| `src/data/data_faker.py:34-47` | seed 只作用于实例 | 没有从 run_id/用例派生种子，跨运行不可复现 |
| `tests/conftest.py:288-397` | YAML 只做参数化 | 不支持 `${ref}`、`{{ generator }}`、setup/teardown、依赖数据集 |
| `pyproject.toml` | 已装 `pytest-xdist` | 但 `test_data` 没有 `worker_id`/命名空间概念 |
| `.github/workflows/ci.yml` | `-m "not e2e and not network and not db"` | DB 路径在 CI 中完全不跑；`db` marker 也没有真实用例 |

---

## 2. 不足分析

### 2.1 七个结构性缺口

#### 2.1.1 数据没有“身份”

当前数据只有业务字段，没有运行元数据：

- 不知道是哪次 CI、哪个 worker、哪个用例创建的；
- 唯一约束靠手写固定值（`yaml_user_001`、`testuser001`）；
- 失败/崩溃后无法按前缀批量识别和回收；
- 并行时两个 worker 用同一个用户名，必然互撞。

**后果**：清理只能“按业务条件猜”，并行只能“串行跑”，残留数据只能人工排查。

#### 2.1.2 数据没有“契约”

YAML 只是测试参数的容器，没有声明：

- 这个数据集对应哪张表/哪个 API；
- 自然键是什么、依赖哪些前置数据；
- 哪些字段唯一、哪些字段是 PII；
- 允许什么环境写、写坏了走什么清理策略；
- 基础数据的版本和来源是什么。

**后果**：字段漂移、表结构变更、硬编码 ID、环境耦合都只能在运行期以模糊错误暴露。

#### 2.1.3 回退能力被高估

| 写入路径 | 事务能回滚吗 | 当前系统是否覆盖 |
|---|---|---|
| 测试直接经 `db_helper` 写库 | 能（同一 session） | 有 `transaction()`，但 `db` fixture 零引用 |
| API 创建用户/订单 | 不能（服务端已 commit） | 无补偿删除 |
| UI 操作产生数据 | 不能 | 无补偿删除 |
| 消息/支付/审批等业务副作用 | 不能，且通常不允许删除 | 无隔离/TTL 方案 |
| 异步任务/定时任务写入 | 不能 | 无追踪 |
| 第三方系统 | 不能 | 无沙箱/Mock 约定 |

**本质原因**：测试写入跨越多个一致性边界——数据库事务、服务端业务事务、消息队列、外部系统。事务回滚只能覆盖它所在的那一个边界；跨边界的写入必须用补偿（L2）或隔离（L3），不存在“一个 rollback 解决所有问题”的方案。

**后果**：`transaction()` 给人一种“数据不会污染”的错觉，但真正产生数据的 API/UI 用例完全在保护范围之外。

#### 2.1.4 不可回退数据没有处置策略

支付流水、退款单、审计日志、消息投递、审批状态机，这些数据的业务语义就是“不可删除”。当前系统没有：

- 不可回退标记；
- 专用租户/沙箱环境；
- TTL 归档；
- 只读断言模式；
- 人工审批/隔离区。

**后果**：要么不敢测，要么测完留下永久脏数据，要么误删引发业务事故。

#### 2.1.5 基础数据没有治理

- 没有基线目录、清单、校验和、版本号；
- 没有“生产 → 测试”的抽取/脱敏/子集化流程；
- 没有漂移检测；
- 没有幂等 seed 脚本；
- 字典/权限/角色被手工改动后，测试仍然绿，上线才暴露。

**后果**：“测试环境基础数据与生产一致”只能靠口头约定和人工比对。

#### 2.1.6 没有兜底与观测

- 进程被 kill、CI 超时、fixture teardown 异常时，没有残留清理；
- 清理失败没有重试/隔离/告警；
- 没有数据账本、没有 Allure 数据附件、没有残留指标；
- 无法回答“这次运行到底创建了哪些数据、删干净了没有”。

#### 2.1.7 安全边界缺失

- `prod.yaml` 允许 API 测试，且没有写保护；
- `block_sensitive_operations` 写了但零消费；
- 数据库配置没有只读账号概念；
- 用例 YAML 存在明文口令；
- 生产派生数据没有脱敏管道。

### 2.2 缺陷清单（按优先级）

| ID | 级别 | 缺陷 | 证据 | 影响 | 修复方向 |
|---|---|---|---|---|---|
| D1 | P0 | 生产环境无写保护，API 测试被允许 | `environments/prod.yaml:13-15`；无代码消费 `block_sensitive_operations` | 误写生产，数据不可逆 | 默认只读 + 凭证级只读账号 + 显式审批开关 |
| D2 | P0 | 无运行级命名空间/唯一键 | `api_user_cases.yaml:14`、`test_example.py:50` 固定值 | 并行冲突、重复运行冲突 | `run_id + worker + seq` 命名与幂等键 |
| D3 | P0 | API/UI 创建的数据无清理 | `test_example.py:48-96` 创建后不删除 | 脏数据累积、后续用例 409 | 资源账本 + 补偿删除 |
| D4 | P0 | 回退只覆盖 DB 事务，且 fixture 零引用 | `tests/api/conftest.py:117-143` | 误以为安全，实际不生效 | 按写入路径分级：事务/补偿/隔离/TTL |
| D5 | P1 | YAML 硬编码环境相关 ID | `api_user_cases.yaml:50-70` | 跨环境不可执行 | 运行时捕获 + `${ref}` 引用 |
| D6 | P1 | 无基础数据基线/契约 | `test_data/` 仅 `test_cases` + `visual` | 基础数据漂移不可见 | 数据契约 + 基线清单 + 漂移检测 |
| D7 | P1 | 无生产→测试的脱敏/子集管道 | 无相关模块 | PII 风险或无法用真实数据 | 只读副本 + 脱敏 + 子集抽取 |
| D8 | P1 | 用例 YAML 明文口令 | `login_cases.yaml:1-16` | 凭证泄露 | 引用 secret manager/环境变量 |
| D9 | P1 | 无幂等 seed/upsert | 无相关能力 | 重复执行产生重复基础数据 | 自然键 + upsert + 版本化 seed |
| D10 | P2 | Faker 未接入运行上下文 | `data_faker.py:34-47` | 不可复现、批间不唯一 | seed 从 run/case 派生 + 全局唯一性 |
| D11 | P2 | 无崩溃兜底/GC/TTL | 无相关能力 | 残留数据长期累积 | 前缀扫描 + TTL + 隔离区 |
| D12 | P2 | 无数据审计/指标 | 无相关能力 | 问题不可定位 | 数据账本 JSONL + Allure + 指标 |
| D13 | P2 | 无 schema/引用完整性校验 | `db_helper` 无反射能力 | 失败晚、错误模糊 | 契约校验 + 运行前预检 |
| D14 | P2 | 配置项写了不生效 | `block_sensitive_operations` 零消费 | 虚假安全感 | 配置消费测试 + 启动自检 |
| D15 | P2 | 测试数据目录混杂 | `test_data/test_cases` 与 `test_data/visual` 混放 | 职责不清、误提交产物 | 按 contracts/cases/seeds/baseline 分层 |

### 2.3 五个典型失败场景

**场景 A：并行创建用户互相撞车**

两个 xdist worker 同时跑 `test_create_user_success`，都用 `testuser001`。一个成功，另一个 409；重跑时两者都 409。当前没有运行级后缀，也没有“先清理再创建”的幂等封装。

**场景 B：API 创建订单后用例失败**

用例在“创建订单 → 支付 → 断言”中途失败。服务端已 commit，`db` fixture 的事务管不到 API 写入；teardown 没有删除动作。下次运行可能因为库存/优惠券被占用而出现新的失败，排查成本极高。

**场景 C：测试环境字典被手工改坏**

有人在测试环境把 `order_status` 字典加了一个生产没有的值，用例恰好只断言“状态存在”，于是全绿。上线后前端遇到未知状态崩溃。当前没有基线校验，也没有字典值的精确比对。

**场景 D：支付用例想“删掉流水”**

支付流水按业务/合规要求不可删除。团队要么不测支付，要么在测试库直接 `DELETE`，要么用生产账号试。三种做法都不可接受。正确做法是沙箱支付 + 专用租户 + TTL 归档，而不是回退。

**场景 E：CI 超时被 kill**

pytest 进程被 SIGKILL，fixture teardown 不执行，事务随连接断开回滚（DB 部分），但 API 创建的数据、上传的文件、发送的消息都留下了。没有账本和 GC，没人知道残留了什么。

---

## 3. 设计目标与原则

### 3.1 目标

1. **安全（Safe by default）**：生产默认只读；未知表/未知操作默认拒绝；破坏性操作需要显式开关。
2. **可回退（Reversible where possible）**：能事务回滚的走事务；不能的走补偿；不能补偿的走隔离/TTL。
3. **可复现（Reproducible）**：同一 `run_id + 用例` 生成同一批数据；随机种子可重放。
4. **可隔离（Isolated）**：并行 worker、不同用例、不同运行之间不共享可变数据。
5. **可一致（Consistent）**：基础数据有契约、有基线、有漂移检测。
6. **可审计（Auditable）**：每条数据的创建/清理/残留都有记录。

### 3.2 原则

- **数据是一等资产**：有 owner、有分类、有生命周期、有保留策略。
- **回退能力按写入路径分级**：不承诺做不到的回退。
- **不做“假回退”**：不可回退数据不删，改为隔离、留痕、TTL。
- **契约先行**：表/数据集的生命周期在 YAML 契约里声明，代码消费契约。
- **基线写时复制（Copy-on-Write）**：基线只读；用例写自己的命名空间/租户。
- **最小权限**：生产只读账号；写账号只对测试库；应用层 Guard 只是第二道防线。
- **幂等**：seed/ensure/cleanup 都可重复执行。
- **失败关闭（Fail-closed）**：生产写保护、未知策略、清理失败都按“拒绝/隔离”处理，不静默放过。

---

## 4. 目标架构

```
┌──────────────────────────────────────────────────────────────────────┐
│                         用例层（pytest）                              │
│  @pytest.mark.data(datasets=[...])   fixtures: data/db_ro/db_rw      │
└───────────────┬──────────────────────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────────────┐
│ 6. 观测治理层  Data Journal / Allure / Metrics / 残留报告 / 告警       │
├──────────────────────────────────────────────────────────────────────┤
│ 5. 基线层      Contract → Snapshot → Mask/Subset → Apply → Drift      │
├──────────────────────────────────────────────────────────────────────┤
│ 4. 回收层      Resource Ledger（LIFO）/ 补偿 / 重试 / GC / 隔离区      │
├──────────────────────────────────────────────────────────────────────┤
│ 3. 隔离层      RunContext / Namespace / Tenant / Schema / WriteGuard  │
├──────────────────────────────────────────────────────────────────────┤
│ 2. 供给层      Dataset Registry / Factory / ensure / 依赖图 / 捕获     │
├──────────────────────────────────────────────────────────────────────┤
│ 1. 契约层      Data Contract / Table Policy / Masking / Baseline 定义  │
└──────────────────────────────────────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────────────┐
│ 基础设施：DatabaseHelper（低层驱动）/ APIClient / Object Storage       │
└──────────────────────────────────────────────────────────────────────┘
```

各层职责：

| 层 | 职责 | 不做什么 |
|---|---|---|
| 契约层 | 声明数据集分类、自然键、依赖、清理策略、基线策略、脱敏规则 | 不执行 IO |
| 供给层 | 按契约创建/确保数据、解析引用、维护依赖顺序、捕获 ID | 不决定环境是否可写 |
| 隔离层 | 生成运行上下文、命名空间、租户/schema、写保护判定 | 不负责清理 |
| 回收层 | 注册清理动作、LIFO 执行、重试、残留隔离、GC | 不删除标记为不可回退的数据 |
| 基线层 | 生成/发布基线、应用基线、检测漂移 | 不参与用例级写操作 |
| 观测层 | 记录、聚合、报告、告警 | 不改变业务结果 |

---

## 5. 数据分类与回退策略

### 5.1 数据分类矩阵

| 类别 | 典型数据 | 是否可回退 | 推荐策略 | 环境约束 |
|---|---|---|---|---|
| `reference` | 字典、权限、角色、国家/地区、系统配置 | 否（用例不应改） | 只读 + 基线 + 漂移检测 | 所有环境只读 |
| `seed` | 测试账号、商品、组织、门店 | 可重置 | 幂等 upsert + 版本化 seed | 测试环境；生产不 seed |
| `fixture` | 用例前置的用户/订单/优惠券 | 可回退 | 事务回滚或补偿删除 | 测试环境 |
| `flow` | 用例执行中产生的业务对象 | 优先回退 | 账本 + 补偿删除 | 测试环境 |
| `irreversible` | 支付、退款、消息、审计、流水、状态流转 | **否** | 沙箱 + 专用租户 + TTL + 不删 | 测试/沙箱；生产只读 |
| `secret` | 密码、token、密钥、证书 | 不适用 | Secret Manager / 环境变量引用 | 所有环境 |
| `artifact` | 截图、视频、trace、报告 | 可清理 | 按保留策略清理/归档 | 所有环境 |

**快速分类问四句**：

1. 用例会写它吗？不会 → `reference`（只读 + 基线）。
2. 写了能删/能撤销吗？能 → `fixture` / `flow`；不能 → `irreversible`。
3. 需要跨运行复用吗？需要 → `seed`（幂等 upsert）；不需要 → `fixture`。
4. 含 PII/口令/密钥吗？含 → 脱敏规则或 `secret`（引用，不落 YAML）。

### 5.2 回退能力四级模型

| 级别 | 机制 | 覆盖范围 | 成本 | 适用 |
|---|---|---|---|---|
| L1 事务回滚 | 同一 DB session 的 `ROLLBACK` | 仅测试直连 DB 的写入 | 最低 | 纯 DB 前置数据 |
| L2 补偿操作 | 调用删除/作废/取消接口 | API/UI 产生的数据 | 低-中 | 有逆操作的业务对象 |
| L3 隔离 | 专用租户/schema/命名空间 + TTL | 不可回退/不可删除的数据 | 中 | 支付、消息、审批、第三方 |
| L4 快照恢复 | 备份/快照 + 恢复 | 整个库/schema | 高 | 环境级重置，不用于单用例 |

**关键取舍**：L4 不要用于每个用例。全库快照/恢复慢、影响并发、可能覆盖他人数据。它适合“每日环境重置”或“独立的按运行数据库”，不适合作为通用回退手段。

### 5.3 可回退判定树

```
这条数据是测试写入的吗？
├─ 否 → 只读依赖：走 baseline/read-only，不注册清理
└─ 是
   ├─ 是否经过测试可控的 DB 连接/事务？
   │  ├─ 是 → L1：transaction rollback
   │  └─ 否
   │     ├─ 是否有幂等删除/作废 API，且无外部副作用？
   │     │  ├─ 是 → L2：compensating delete（账本 LIFO）
   │     │  └─ 否
   │     │     ├─ 是否必须保留（审计/流水/消息/状态机）？
   │     │     │  ├─ 是 → L3：专用租户/沙箱 + TTL + 不删
   │     │     │  └─ 否 → L3：命名空间隔离 + TTL + 隔离区
   │     │     └─ 是否可整体恢复？
   │     │        └─ 仅独立 schema/库 → L4（环境级）
```

### 5.4 不可回退数据的四条出路

1. **沙箱化**：支付网关、短信、邮件、对象存储、第三方回调都指向 sandbox/mock；测试只验证“请求已发出/状态已变更”，不产生真实副作用。
2. **专用租户**：为测试运行创建独立 tenant，业务上允许“整租户归档”，从而避免逐条删除不可删数据。
3. **TTL 归档**：数据保留 N 天，由 GC 归档到对象存储后清理；清理动作只针对“测试租户”，且默认 dry-run。
4. **只读断言**：对生产/准生产只做查询与契约校验；写操作用例在收集期直接拒绝。

补充：如果用例**必须**修改配置/开关/字典（例如验证 feature flag），不要直接改共享 `reference` 表，而应：

- 使用测试专用配置命名空间/租户；
- 修改前快照原值，`finally` 恢复；
- 或通过配置中心 SDK 的“测试覆盖”能力，避免落库；
- 恢复动作同样注册到账本，失败进隔离区。

### 5.5 写入路径 × 数据类别策略矩阵

| 写入路径 \ 类别 | reference | seed | fixture/flow | irreversible | secret |
|---|---|---|---|---|---|
| 测试直连 DB | 禁止 | upsert | 事务回滚 | 禁止 | 不落库 |
| API | 禁止 | 测试环境 upsert | 补偿删除 | 专用租户 + TTL | 引用 |
| UI | 禁止 | 测试环境 seed | 补偿删除 | 沙箱 + 专用租户 | 引用 |
| 异步/定时任务 | 禁止 | 不适用 | 命名空间 + TTL | 专用租户 + TTL | 引用 |
| 第三方 | 禁止 | 不适用 | Mock/沙箱 | Mock/沙箱 | 引用 |

### 5.6 典型业务场景处置表

| 业务场景 | 典型数据 | 分类 | 回退级别 | 推荐方案 | 关键注意 |
|---|---|---|---|---|---|
| 用户注册 / 登录 | `user`、`session`、`token` | fixture / secret | L1 / L2 | API 创建 + 账本补偿删除；token 短 TTL | 用户名/邮箱带运行命名空间 |
| 组织 / 多租户 | `organization`、`tenant` | seed | L2 / L3 | 幂等 upsert + 每运行专用租户 | 不要复用共享租户做写操作 |
| 商品 / 库存 | `product`、`stock` | seed / flow | L1 / L2 | seed 独立 SKU；事务或补偿 | 库存是共享资源，避免扣减公共 SKU |
| 下单 | `order` | flow | L2 → L3 | 未支付前可取消；进入支付后转 L3 | 状态机跨过不可逆点后不能再删 |
| 支付 / 退款 | `payment`、`refund` | irreversible | L3 | 沙箱支付 + 专用租户 + TTL 归档 | 永不删除流水；只断言状态 |
| 审批 / 工单 | `approval`、`task` | irreversible | L3 | 专用租户 + 状态快照 + TTL | “撤回”接口未必等价于回退 |
| 消息 / 短信 / 邮件 | `notification`、`outbox` | irreversible | L3 | Mock/Outbox + 白名单收件人 | 不直连真实通道；验证 outbox 而非“真发送” |
| 文件 / 对象存储 | `file`、`attachment` | fixture / artifact | L2 | 前缀命名空间 + bucket lifecycle | 防止路径穿越；清理只删本运行前缀 |
| 字典 / 权限 / 配置 | `sys_dict`、`role`、`permission` | reference | 只读 | 基线 + 漂移检测 | 用例禁止写；变更走发布流程 |
| 报表 / 统计 | `report`、`metric` | derived | L3 | 独立租户/时间窗 + 容差断言 | 不依赖全局聚合值；避免“别人写的数据影响我” |
| 第三方回调 | `webhook`、`callback` | irreversible | L3 | Mock server + 签名校验 + 幂等键 | 支持重放；验证幂等而非重复副作用 |
| 定时任务 | `job`、`schedule` | irreversible | L3 | Test clock / feature flag + 专用租户 | 防止触发真实批量任务；记录触发次数 |

---

## 6. 关键机制设计

### 6.1 运行上下文与命名空间

**目的**：给每条数据打上“运行身份”，同时解决并行冲突和崩溃后识别问题。

```python
from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import count


@dataclass(frozen=True)
class RunContext:
    env: str
    run_id: str
    worker_id: str
    seed: int
    _seq: Iterator[int] = field(default_factory=lambda: count(1), compare=False, repr=False)

    @property
    def namespace(self) -> str:
        # 只保留安全字符，限制长度，避免超出业务字段/表名限制
        raw = f"at_{self.run_id}_{self.worker_id}"
        safe = re.sub(r"[^a-zA-Z0-9_]", "_", raw)[:40]
        return safe

    def unique(self, kind: str) -> str:
        """生成运行内唯一的业务键，例如 at_ci1234_gw0_user_7"""
        return f"{self.namespace}_{kind}_{next(self._seq)}"[:64]

    def derive_seed(self, nodeid: str) -> int:
        """同一 run + 同一用例 → 同一随机序列，便于复现"""
        digest = hashlib.sha256(f"{self.seed}:{nodeid}".encode()).digest()
        return int.from_bytes(digest[:4], "big")

    @classmethod
    def create(cls, env: str) -> RunContext:
        run_id = os.getenv("AUTOTEST_RUN_ID") or os.getenv("GITHUB_RUN_ID") or uuid.uuid4().hex[:10]
        worker = os.getenv("PYTEST_XDIST_WORKER", "gw0")
        raw_seed = os.getenv("AUTOTEST_DATA_SEED", "").strip()
        seed = (
            int(raw_seed)
            if raw_seed.isdigit()
            else int(hashlib.sha256(run_id.encode()).hexdigest()[:8], 16)
        )
        return cls(env=env, run_id=run_id, worker_id=worker, seed=seed)
```

约定：

- 业务唯一字段（username/email/order_no/tenant_code）统一带 `namespace` 前缀；
- 外部系统有长度限制时，用 `namespace` 的短哈希后缀；
- 数据账本、日志、Allure 都记录 `run_id/worker_id`；
- 崩溃后 GC 按 `namespace` 前缀扫描，不靠模糊业务条件。

### 6.2 数据契约（Data Contract）

**目的**：把“数据集长什么样、属于谁、怎么清理、怎么对齐生产”从代码注释变成可校验的配置。

目录建议：

```
test_data/contracts/
  user.yaml
  order.yaml
  payment.yaml
  reference/
    sys_dict.yaml
    role_permission.yaml
```

契约示例（业务数据集）：

```yaml
dataset: user
version: 3
owner: user-platform
class: fixture
table: users
natural_key: [username]
description: 普通用户，供注册/登录/权限用例使用

create:
  via: api                 # api | db | factory
  endpoint: POST /api/users
  id_field: id

cleanup:
  strategy: api_delete     # tx | api_delete | db_delete | soft_delete | retain_ttl | quarantine
  endpoint: DELETE /api/users/{id}
  tolerate: [404, 410]
  retries: 3
  order: 100               # LIFO 排序，依赖方先删

columns:
  username:
    type: string
    unique: true
    max_len: 32
  email:
    type: email
    unique: true
  password:
    type: secret
    ref: env:TEST_USER_PASSWORD
  status:
    type: enum
    values: [ACTIVE, DISABLED]

depends_on: [organization]
baseline:
  mode: none               # none | shape | subset | exact
  masking: [email, phone]
```

契约示例（基础数据）：

```yaml
dataset: sys_dict
version: 12
owner: platform-config
class: reference
table: sys_dict
natural_key: [dict_type, dict_code]
read_only: true

baseline:
  mode: exact
  source: prod_replica
  compare: [schema, primary_keys, row_checksum]
  masking: none
  apply_order: 10

drift_policy: fail          # fail | warn | off
```

契约示例（不可回退数据）：

```yaml
dataset: payment_order
version: 2
owner: payment-platform
class: irreversible
table: payment_orders
natural_key: [order_no]
description: 支付流水，业务与合规要求不可删除

isolation:
  mode: tenant              # tenant | schema | namespace
  tenant_field: tenant_code
  ttl: 7d

cleanup:
  strategy: retain_ttl
  archive_to: s3://qa-archive/payment/
  notify: qa-data@example.com
  physical_delete: false    # 永不物理删除，只归档/标记
```

契约校验（收集期）：

- 必填字段：`dataset/class/owner/natural_key/cleanup|baseline`；
- `reference` 必须 `read_only: true` 且有 `baseline`；
- `irreversible` 不允许 `api_delete/db_delete`；
- `secret` 不允许字面量，必须 `ref`；
- `depends_on` 必须能解析到已注册数据集；
- 同一 `table` 的契约冲突直接失败。

### 6.3 数据供给（Dataset / Factory）

**目的**：用例不再手写 `payload = {...}`，而是声明“我要一个用户”，由供给层负责创建、捕获、登记清理。

接口草案：

```python
class DataBag:
    def create(self, dataset: str, **overrides) -> Entity:
        """按契约创建一条新数据；失败自动清理已创建的前置依赖。"""

    def ensure(self, dataset: str, **overrides) -> Entity:
        """按自然键幂等获取/创建；用于 seed 和跨用例共享的只读数据。"""

    def unique(self, kind: str) -> str:
        """生成带命名空间的唯一值，如 email/username/order_no。"""

    def secret(self, name: str) -> str:
        """从 secret manager/环境变量读取，不落 YAML。"""

    def tenant(self, purpose: str) -> Tenant:
        """创建/获取专用租户，登记 TTL 归档。"""
```

创建优先级：

1. **API 优先**：走真实业务路径，顺便验证创建接口；需要契约声明 `create.endpoint`。
2. **DB 次之**：仅用于“业务不提供创建接口”或“构造边界数据”；必须显式声明 `create.via: db`，并登记事务/删除。
3. **Factory 最后**：纯内存/消息/文件类数据，由 factory 生成并登记清理。

工程约束：

- **幂等键**：API 创建请求带 `Idempotency-Key: {run_id}:{dataset}:{seq}`，重试不会重复创建；
- **性能取舍**：API 创建适合 1-10 条/用例；批量数据（100+）走 seed/DB 批量插入，否则准备时间会压垮套件；
- **UI 创建**：UI 不返回结构化 ID 时，通过“网络响应捕获”或“按自然键回查”拿到 ID，再注册清理；
- **只读缓存**：session 级只读 fixture 可以缓存，但不得缓存可变业务对象；
- **失败回滚**：`create("payment")` 依赖链中任一步失败，逆序清理已创建对象，避免半成品。

依赖图：

```
organization ──▶ user ──▶ order ──▶ payment
                     └──▶ coupon
role ──▶ user_role
```

- `create("payment")` 自动确保 `order → user → organization`；
- 依赖失败时，按已创建顺序逆序清理，不留半成品；
- 循环依赖在契约校验期拒绝。

YAML 数据驱动升级：

```yaml
create_user:
  - desc: "创建用户后立即查询"
    request:
      username: "{{ unique.username }}"
      email: "{{ unique.email }}"
      password: "{{ secret:TEST_USER_PASSWORD }}"
    expect:
      status: 201
    capture:
      user_id: "$.id"

get_user:
  - desc: "查询刚创建的用户"
    user_id: "${user_id}"
    expect:
      status: 200
```

- `{{ unique.* }}`：由供给层生成，带命名空间；
- `{{ secret:* }}`：从密钥系统读取；
- `${name}`：从当前用例/会话的数据袋捕获值；
- 未解析的引用在**收集期**报 `UsageError`，不允许静默传空字符串。

### 6.4 清理账本（Resource Ledger）

**目的**：把“创建”和“清理”配对，保证失败/异常路径也能收尾。

```python
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class CleanupStrategy(StrEnum):
    TX = "tx"
    API_DELETE = "api_delete"
    DB_DELETE = "db_delete"
    SOFT_DELETE = "soft_delete"
    SNAPSHOT_RESTORE = "snapshot_restore"
    RETAIN_TTL = "retain_ttl"
    QUARANTINE = "quarantine"


@dataclass
class CleanupAction:
    name: str
    strategy: CleanupStrategy
    run: Callable[[], None]
    critical: bool = False
    retries: int = 3
    metadata: dict = field(default_factory=dict)


class ResourceLedger:
    def register(self, action: CleanupAction) -> None: ...
    def cleanup(self, *, dry_run: bool = False) -> CleanupReport: ...
    def quarantine(self, action: CleanupAction, error: Exception) -> None: ...
```

执行规则：

1. **LIFO**：后创建的先清理，尊重外键/业务依赖；
2. **不中断**：单个动作失败继续执行其余动作，最后汇总；
3. **幂等**：404/410 视为“已删除”；删除接口需支持重复调用；
4. **重试**：指数退避，默认 3 次；
5. **失败隔离**：重试仍失败 → `quarantine`，写残留记录，不静默吞掉；
6. **dry-run**：默认允许 `--data-dry-run` 打印将执行的动作，不真正删除；
7. **不可回退**：`retain_ttl` 不注册删除动作，只登记归档/通知；
8. **报告**：`CleanupReport` 包含总数/成功/失败/跳过/耗时/残留清单。

关于软删除：

- 软删除（`deleted_at`/`status=DELETED`）不等于清理：唯一键仍被占用，查询仍可能命中；
- 如果只能软删除，必须同时做两件事：命名空间唯一键 + GC 物理归档；
- 软删除接口必须幂等，重复调用返回成功；
- 对外可见性断言要显式过滤软删除数据，否则“已删除”断言会假通过。

清理时机：

- `function` fixture teardown：用例级数据；
- `module/class` fixture teardown：共享前置数据；
- `pytest_sessionfinish`：会话级兜底 + 汇总报告；
- 独立 `scripts/data_gc.py`：清理崩溃残留、过期租户、隔离区。

一次用例的数据时序：

```
setup:
  data_ctx -> 契约校验 -> 创建依赖 -> 注册清理动作 -> 捕获 ID -> yield
call:
  执行业务/断言
teardown:
  账本 LIFO 清理 -> 失败重试 -> 仍失败进隔离区 -> 写 journal
sessionfinish:
  汇总残留 -> GC dry-run -> Allure 附件 -> 指标上报
```

关键点：**清理动作要在“创建成功”后立刻注册**，而不是在用例末尾统一写。否则创建成功后、注册前发生异常，数据就漏了。

### 6.5 基线一致性（与生产对齐）

**目的**：让“基础数据与生产一致”成为可执行、可验证、可回滚的流程，而不是一次性导库。

#### 6.5.1 四步管道

```
生产只读副本
   │ 1. 按契约抽取（表/列/主键范围）
   ▼
脱敏 + 子集化 + 稳定化（去掉时间戳/自增/随机值）
   │ 2. 生成 manifest（行数 + 主键集合哈希 + 行校验和）
   ▼
不可变基线制品（对象存储 / Git LFS / artifact）
   │ 3. 审核 + 版本发布
   ▼
测试环境应用（幂等 upsert / 按依赖顺序）
   │ 4. 应用后校验 + 记录环境基线版本
   ▼
每次运行前 drift check（schema / 主键 / 校验和）
```

#### 6.5.2 基线清单（manifest）

```yaml
dataset: reference_core
version: 2026.12.05
source: prod-replica-shanghai
generated_at: "2026-12-05T02:00:00+08:00"
generator: scripts/build_baseline.py@v1
tables:
  sys_dict:
    rows: 128
    primary_key: [dict_type, dict_code]
    pk_hash: "sha256:6f1c..."
    row_checksum: "sha256:9ab3..."
  role_permission:
    rows: 42
    primary_key: [role_id, permission_id]
    pk_hash: "sha256:31d0..."
    row_checksum: "sha256:77e2..."
masking:
  applied: true
  rules: [email:hash, phone:mask_middle, address:drop]
approvals:
  owner: platform-config
  reviewer: qa-lead
  ticket: QA-1234
```

#### 6.5.3 漂移检测

在每个测试会话开始（或 CI 单独 job）执行：

| 检查项 | 方法 | 失败策略 |
|---|---|---|
| Schema 漂移 | 比对表/列/类型/索引/迁移版本 | `fail` |
| 主键集合漂移 | 比对 manifest 的 `pk_hash` | `fail`（reference）/ `warn`（subset） |
| 行校验和漂移 | 规范化后计算 `row_checksum` | `fail`（exact）/ `warn`（subset） |
| 行数漂移 | 允许阈值 | `warn` |
| PII 泄露 | 抽样扫描敏感列 | `fail` |

输出：

- 控制台摘要；
- Allure attachment（`baseline-drift.json`）；
- CI job 失败/告警；
- 可选：自动创建工单。

#### 6.5.4 版本与发布

- 基线版本号：`YYYY.MM.DD` 或 `v<N>`；
- 每次发布保留上一版本，支持一键回滚；
- 基线变更必须走 review（owner + QA），禁止直接从生产覆盖；
- 测试环境记录“当前基线版本”，运行报告带上该版本；
- 与代码版本解耦：应用版本/迁移版本单独记录。

**与应用版本的配合**：

```
应用升级 -> 执行 DB 迁移 -> 应用匹配的新基线 -> 校验 schema/数据 -> 记录版本矩阵
```

- manifest 增加 `app_version` / `migration_version`；
- 只做**增量兼容**变更（新增表/列/枚举值）时，旧基线可继续用，漂移检查只告警新增项；
- 删除/重命名/改类型属于破坏性变更，必须发布新基线，并保留旧版本用于回滚；
- 基线应用顺序由 `apply_order` 和 `depends_on` 决定，禁止依赖数据库自增 ID 的隐式顺序。

#### 6.5.5 “一致”的边界

不要追求：

- 全量业务数据一致（PII、数据量、成本都不允许）；
- 自增 ID 一致（应使用自然键）；
- 时间戳/随机字段一致（应稳定化或排除）；
- 生产写入实时同步（测试环境不应跟随生产写入）。

应该追求：

- 字典/权限/配置的**值域**一致；
- 关键业务对象的**结构与约束**一致；
- 查询/报表依赖的**子集**一致；
- 性能测试需要的**数据分布**近似一致。

### 6.6 写保护（Write Guard）

四道防线，从强到弱：

| 防线 | 实现 | 说明 |
|---|---|---|
| 1. 凭证级 | 生产只读 DB 账号；写账号只授权测试库 | 最可靠，应用层绕过也没用 |
| 2. 连接级 | `DatabaseConfig.read_only` / `role` 字段；只读连接拒绝写 SQL | 配置层显式表达 |
| 3. 应用级 | `DataGateway` 检查 env + table policy + SQL 动词 + 影响行数 | 可给出清晰错误 |
| 4. 收集级 | pytest 收集期拦截 `prod + write` 标记 | 最早失败，零副作用 |

环境矩阵：

| 环境 | UI 测试 | API 读 | API 写 | DB 读 | DB 写 | 说明 |
|---|---|---|---|---|---|---|
| `alpha` | 允许 | 允许 | 允许 | 允许 | 允许 | 内测，可重置 |
| `beta` | 允许 | 允许 | 允许 | 允许 | 允许 | 公测，命名空间隔离 |
| `prod` | 禁止 | 允许（只读账号） | **禁止** | 允许（只读） | **禁止** | 默认只读；写需显式审批 |
| `sandbox` | 允许 | 允许 | 允许 | 允许 | 允许 | 支付/消息等不可回退场景 |

写保护配置：

```yaml
test_data:
  write_guard:
    mode: read_only            # read_only | read_write
    allow_sql: [SELECT, SHOW, EXPLAIN]
    deny_sql: [INSERT, UPDATE, DELETE, DROP, TRUNCATE, ALTER, GRANT]
    prod_requires_flag: true   # 生产写需 --allow-prod-write + 审批令牌
    unknown_table: deny        # 未在契约中声明的表默认拒绝
```

生产写开关（仅限例外场景）：

```bash
AUTOTEST_PROD_WRITE_TOKEN=... pytest --env prod --allow-prod-write \
  --data-allow-table=qa_scratch --data-allow-test=test_prod_smoke
```

要求：

- 令牌由 QA 负责人签发，短时效；
- 只允许白名单表/用例；
- 全程审计（谁、何时、哪条数据）；
- 默认拒绝，未配置即只读。

Guard 伪代码（应用层第二道防线）：

```python
class DataWriteDenied(RuntimeError):
    pass


class WriteGuard:
    def __init__(self, policy: DataPolicy, contracts: ContractRegistry):
        self.policy = policy
        self.contracts = contracts

    def check_sql(self, sql: str, table: str | None = None) -> None:
        verb = sql.lstrip().split(maxsplit=1)[0].upper()
        if self.policy.read_only and verb not in self.policy.allow_sql:
            raise DataWriteDenied(f"{self.policy.env} 只读，拒绝 {verb}")
        if table and not self.contracts.has_table(table):
            raise DataWriteDenied(f"表 {table} 未在数据契约中声明，拒绝写入")
        if verb in self.policy.deny_sql:
            raise DataWriteDenied(f"禁止的 SQL 动词: {verb}")

    def check_api(self, method: str, path: str, *, test_marker: str) -> None:
        write = method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
        if write and self.policy.read_only:
            raise DataWriteDenied(f"{self.policy.env} 只读，拒绝 {method} {path}")
        if write and test_marker == "prod" and not self.policy.prod_write_allowed:
            raise DataWriteDenied("生产写未获授权（缺少 --allow-prod-write/令牌）")
```

注意：Guard 只能提高可观测性和错误提示，**真正的兜底是数据库账号权限**。没有只读账号，任何 Guard 都可以被脚本绕过。

### 6.7 并行隔离

| 方案 | 隔离强度 | 成本 | 适用 |
|---|---|---|---|
| `schema_per_worker` | 强 | 中（DDL + seed） | 中大型 DB、xdist 多 worker |
| `tenant_per_run` | 中 | 低 | 应用天然多租户 |
| `database_per_run` | 最强 | 高 | 小库、强隔离要求 |
| `namespace_prefix` | 弱 | 最低 | 仅有唯一键的简单数据 |

推荐：

- 默认 `tenant_per_run`（若应用支持多租户）；
- 基线/参考数据放在共享只读 schema；
- 每个 worker 使用独立命名空间/租户；
- 不允许跨 worker 共享可变 fixture；
- session 级只读基线可以共享，但必须只读。

xdist 接入：

```python
@pytest.fixture(scope="session")
def data_ctx() -> RunContext:
    return RunContext.create(env=settings.env)
```

- `PYTEST_XDIST_WORKER` 自动带入；
- 账本/日志/报告按 worker 分文件，sessionfinish 汇总；
- 数据库 schema/租户创建放在 worker 启动时，销毁放在 worker 结束/GC。

### 6.8 残留清理与 GC

残留来源：

- teardown 异常/超时；
- CI 取消/SIGKILL；
- 清理接口暂时不可用；
- 不可回退数据的 TTL 到期。

GC 设计：

```bash
# 只报告，不删除（默认）
python scripts/data_gc.py --env beta --older-than 24h --dry-run

# 确认后执行
python scripts/data_gc.py --env beta --older-than 24h --apply

# 只处理某个运行
python scripts/data_gc.py --env beta --run-id ci-12345 --apply
```

规则：

- 按 `namespace`/`tenant` 前缀扫描，禁止全表扫描业务表；
- 只删除契约允许删除的类别；
- `irreversible` 只归档/标记，不物理删除；
- 每次 GC 输出 JSON 报告 + 审计日志；
- 清理失败进入隔离区，人工复核；
- 默认 `dry-run`，`--apply` 需要显式参数 + 环境白名单。

### 6.9 数据审计与可观测性

**数据账本（JSONL）**：

```json
{
  "ts": "2026-12-05T10:12:33.123+08:00",
  "run_id": "ci-12345",
  "worker": "gw0",
  "env": "beta",
  "test": "tests/api/test_user.py::test_create_user",
  "dataset": "user",
  "entity_id": "10086",
  "operation": "create",
  "strategy": "api_delete",
  "result": "success",
  "duration_ms": 12
}
```

**Allure 集成**：

- 每个用例附 `data-journal`（创建/清理了哪些实体）；
- 会话级附 `cleanup-report`、`baseline-drift`、`residual-list`；
- 失败用例附清理失败详情，避免“失败原因被清理噪音掩盖”。

**指标**：

| 指标 | 定义 | 目标 |
|---|---|---|
| 残留率 | 残留实体 / 创建实体 | < 0.1% |
| 清理成功率 | 成功清理动作 / 总动作 | ≥ 99.5% |
| 并行冲突率 | 唯一键冲突次数 / 运行数 | 0 |
| 基线漂移项 | 关键表漂移数量 | 0 |
| 不可回退标记覆盖率 | 已标记表 / 不可回退表 | 100% |
| 数据准备耗时 | fixture 创建 P95 | < 2s |
| 生产写入事件 | 生产写操作数 | 0 |

### 6.10 安全与合规

- **最小权限**：生产只读账号；测试写账号只授权测试库；禁止 DDL 账号用于日常测试。
- **PII 最小化**：生产派生数据先脱敏再入测试环境；能合成就不复制。
- **密钥不落 YAML**：`{{ secret:NAME }}` 引用 secret manager/环境变量；日志/报告脱敏。
- **保留策略**：不可回退数据 TTL + 归档；测试数据不长期保留生产 PII。
- **审计**：谁创建、谁清理、谁批准生产写；保留 N 天。
- **合规**：涉及个人信息/支付卡的数据，遵循公司数据分级与脱敏规范；必要时使用合成数据。

---

## 7. 落地设计（贴合本仓库）

### 7.1 新增模块与职责

| 模块 | 职责 | 依赖 |
|---|---|---|
| `src/data/contract.py` | 加载/校验数据契约，暴露 `DatasetSpec/TablePolicy` | PyYAML, pydantic（可选） |
| `src/data/context.py` | `RunContext`、命名空间、seed 派生 | 标准库 |
| `src/data/ledger.py` | 清理动作注册、LIFO 执行、重试、报告 | 标准库 + logger |
| `src/data/gateway.py` | 策略感知的 DB/API 读写、写保护 | `db_helper`, `api_client` |
| `src/data/provision.py` | Dataset Registry、Factory、`ensure/create`、依赖图 | `gateway`, `context` |
| `src/data/baseline.py` | manifest、校验和、应用、漂移检测 | `db_helper`, `gateway` |
| `src/data/refs.py` | YAML 引用/模板解析（`${}`、`{{ }}`） | 标准库 |
| `src/data/journal.py` | JSONL 账本、Allure 附件 | logger, allure |
| `scripts/data_gc.py` | 残留扫描/归档/清理 | `ledger`, `baseline` |

**不要做的事**：

- 不要把治理逻辑塞进 `DatabaseHelper`。它保持“低层驱动”定位，最多增加 `read_only` 连接参数。
- 不要重写 `yaml_data`。保留现有参数化能力，在加载后增加引用解析层。
- 不要让 `DataGateway` 变成新的“万能类”。它只做策略判定和委托，不做业务构造。

### 7.2 配置变更

`environments/base.yaml` 增加（示意）：

```yaml
test_data:
  enabled: true
  dir: test_data
  contracts_dir: test_data/contracts
  baseline_dir: test_data/baseline
  journal_dir: output/data-journal

  run:
    id: "${AUTOTEST_RUN_ID:-local}"     # CI 注入；本地自动生成
    namespace: "at_{run_id}_{worker}"
    seed: auto                          # auto | 固定整数

  write_guard:
    mode: read_write
    deny_sql: [DROP, TRUNCATE, ALTER, GRANT]
    unknown_table: deny
    prod_requires_flag: true

  cleanup:
    on_success: true
    on_failure: true
    retries: 3
    retry_backoff: 0.5
    dry_run: false
    gc_after_hours: 24

  baseline:
    drift_policy: fail                  # fail | warn | off
    compare: [schema, primary_keys, row_checksum]
    fail_on_pii: true
```

`environments/prod.yaml` 覆盖：

```yaml
test_data:
  write_guard:
    mode: read_only
    allow_sql: [SELECT, SHOW, EXPLAIN]
```

`src/config/settings.py`：

- 新增 `TestDataConfig`（`extra="allow"` 保持扩展性）；
- `DatabaseConfig` 增加 `read_only: bool = False`、`role: str = ""`；
- 启动自检：`test_data.enabled` 时校验 contracts 目录/契约必填字段；
- 消费 `block_sensitive_operations` 或删除该配置，避免“写了不生效”。

### 7.3 pytest 集成

**marker**：

```python
@pytest.mark.data(
    datasets=["user:basic"],        # 需要的数据集
    class_="fixture",               # 覆盖分类（可选）
    irreversible=False,             # 是否涉及不可回退数据
    cleanup="ledger",               # ledger | manual | none
)
def test_create_user(data, api_client):
    ...
```

**fixtures**：

```python
@pytest.fixture(scope="session")
def data_ctx() -> RunContext: ...

@pytest.fixture(scope="session")
def data_contracts() -> ContractRegistry: ...

@pytest.fixture
def data(data_ctx, data_contracts, data_ledger) -> DataBag: ...

@pytest.fixture
def db_ro(data_ctx) -> DatabaseHelper: ...   # 只读连接

@pytest.fixture
def db_rw(data_ctx, data_ledger) -> DatabaseHelper: ...  # 测试库写连接

@pytest.fixture(scope="session")
def baseline(data_ctx) -> BaselineChecker: ...
```

**hooks**：

```python
def pytest_configure(config):
    policy = DataPolicy.load(settings.env)
    if policy.read_only and config.getoption("--data-write"):
        raise pytest.UsageError("当前环境只读，禁止 --data-write")
    if settings.env == "prod" and not config.getoption("--allow-prod-write"):
        # 仅允许只读用例；写用例在收集期失败
        ...

def pytest_collection_modifyitems(config, items):
    # 校验 data marker、契约存在、不可回退标记
    ...

def pytest_sessionfinish(session, exitstatus):
    report = session.config._data_ledger.cleanup()
    write_journal(report)
    attach_allure(report)
```

**CLI**：

```bash
--data-write                # 显式允许写（非生产；默认按环境策略）
--data-dry-run              # 只打印清理动作，不执行
--data-keep                 # 保留数据（调试），跳过清理
--data-gc                   # 会话结束后执行 GC（默认 dry-run）
--data-run-id=ci-12345      # 指定运行 ID
--allow-prod-write          # 生产写开关（需令牌 + 白名单）
```

### 7.4 数据目录规范

```
test_data/
├── contracts/                 # 数据契约（单一事实来源）
│   ├── user.yaml
│   ├── order.yaml
│   ├── payment.yaml
│   └── reference/
│       ├── sys_dict.yaml
│       └── role_permission.yaml
├── cases/                     # 数据驱动用例（按域分目录）
│   └── user/
│       └── create_user.yaml
├── seeds/                     # 版本化 seed（小体积、可审查）
│   └── reference/
│       └── sys_dict.csv
├── baseline/                  # 基线制品 + manifest（大文件走对象存储）
│   └── reference_core/
│       └── 2026.12.05/
│           ├── manifest.yaml
│           └── sys_dict.csv.gz
├── fixtures/                  # 文件/图片/证书等测试素材
│   └── upload/
└── baselines/
    └── visual/                # 视觉基线（从 test_data/visual 迁移）
```

迁移映射：

| 现有 | 目标 | 兼容策略 |
|---|---|---|
| `test_data/test_cases/*.yaml` | `test_data/cases/<domain>/*.yaml` | 旧路径保留一个版本，加载器支持双路径 |
| `test_data/visual/*` | `test_data/baselines/visual/*` | 配置项指向新目录，旧目录软链接/迁移脚本 |
| `db` fixture | `db_ro`/`db_rw` | `db` 保留为 `db_rw` 别名，标注 deprecated |
| `yaml_data` | 保留 + 引用解析 | 未使用引用时行为不变 |
| `data_faker` | 包装为 `SyntheticProvider` | 现有 API 不变，seed 从 context 注入 |
| `output/data_faker` | `output/data/` | 输出目录配置化 |

### 7.5 与现有代码的兼容/迁移

**保留**：

- `DatabaseHelper`：继续做低层执行器；新增 `read_only` 参数，拒绝写 SQL。
- `yaml_cases_loader`：继续做严格加载；新增 `resolve_refs(case, bag)`。
- `data_faker`：继续做合成数据；新增 `SyntheticProvider(ctx)`，seed 从 `ctx.derive_seed(nodeid)` 注入。
- `tests/conftest.py` 的 `yaml_data` hook：保留参数化逻辑，增加“引用未解析即 UsageError”。

**改造**：

- `db` fixture：拆成 `db_ro`/`db_rw`，默认 `db_rw` 在测试库事务中运行；生产只提供 `db_ro`。
- `tests/api/test_example.py`：改为 `data.create("user")` + 账本清理；删除硬编码 payload。
- `test_data/test_cases/api_user_cases.yaml`：`user_id: 1` 改为 `${user_id}` + `capture`；固定用户名改为 `{{ unique.username }}`。
- `environments/prod.yaml`：`allow_api_tests` 保持只读用例；新增 `test_data.write_guard.mode: read_only`；删除/消费 `block_sensitive_operations`。
- CI：新增 `data-contract-lint`、`baseline-drift`（nightly）、`data-gc --dry-run` 三个 job。

**不动**：

- 现有单元测试的公开 API；
- `APIClient` 的请求/断言契约；
- 安全/日志模块的脱敏机制（复用，不重写）。

### 7.6 三条业务链路的落地示例

#### 示例 1：用户注册 / 登录（可回退）

```python
@pytest.mark.data(datasets=["user:basic"], cleanup="ledger")
def test_register_then_login(data, api_client):
    user = data.create(
        "user",
        username=data.unique("user"),
        email=data.unique("email"),
        password=data.secret("TEST_USER_PASSWORD"),
    )

    resp = api_client.post("/api/login", json={"username": user.username, "password": user.password})
    api_client.assert_status(resp, 200)
    # teardown: 账本 LIFO 调用 DELETE /api/users/{id}
```

要点：

- 用户名/邮箱带运行命名空间，xdist 不冲突；
- 创建走真实 API，顺便验证注册链路；
- 清理走账本，失败重试 + 隔离；
- 口令来自 secret，不落 YAML。

#### 示例 2：下单支付（不可回退）

```python
@pytest.mark.data(datasets=["payment:order"], irreversible=True)
def test_pay_order(data, api_client):
    tenant = data.tenant("payment")          # 专用租户，TTL 7d
    order = data.create("order", tenant=tenant, amount=100, channel="sandbox")

    resp = api_client.post(f"/api/orders/{order.id}/pay", json={"channel": "sandbox"})
    api_client.assert_status(resp, 200)
    assert resp.json()["status"] == "PAID"

    # 不注册删除；账本记录 retain_ttl
    # GC 到期只归档到对象存储，不物理删除流水
```

要点：

- 支付网关指向 sandbox；
- 专用租户让“整租户归档”可行；
- 不用 `DELETE` 删流水；
- 用例只断言状态，不依赖全局聚合。

#### 示例 3：基础字典/权限（只读 + 漂移）

```python
@pytest.mark.data(datasets=["reference:sys_dict"])
def test_order_status_dict(baseline):
    drift = baseline.check("reference_core")
    assert not drift.missing, drift.summary

    values = baseline.read("sys_dict", dict_type="order_status")
    assert values == ["CREATED", "PAID", "SHIPPED", "COMPLETED", "CANCELLED"]
```

要点：

- 基础数据只读；
- 漂移在会话开始就检测，失败早；
- 断言精确值域，而不是“存在即可”；
- 基线版本进入报告。

---

## 8. 分阶段实施计划

| 阶段 | 周期 | 范围 | 交付物 | 验收标准 |
|---|---|---|---|---|
| **P0 安全止血** | 1-2 周 | 运行上下文、写保护、账本、审计、生产只读 | `context.py`、`gateway.py`、`ledger.py`、`journal.py`、pytest 集成、prod 配置 | 生产写操作 0（写用例收集期拒绝）；所有经 `data/ledger` 的创建有记录；清理报告可查；beta 存量用例行为不变 |
| **P1 可回退与隔离** | 2-3 周 | 契约、Dataset/Factory、YAML 引用、补偿清理、xdist 隔离 | `contract.py`、`provision.py`、`refs.py`、内置清理器、迁移 3-5 条代表用例 | `-n 4` 重复 10 次 0 冲突；残留率 < 0.1%；清理成功率 ≥ 99.5% |
| **P2 基线一致性** | 2-4 周 | manifest、抽取/脱敏/子集、应用、漂移检测、CI job | `baseline.py`、`scripts/build_baseline.py`、`scripts/data_gc.py`、CI 集成 | 关键表漂移可检测；生产派生数据无明文 PII；一键重建测试基线 |
| **P3 规模化** | 2-3 周 | schema/tenant 隔离、不可回退沙箱、TTL、看板 | 隔离策略、GC 定时任务、指标看板 | 100+ 用例并行稳定；不可回退数据 100% 标记；GC 默认 dry-run |

**建议顺序**：P0 先做，因为它可以旁路接入（Guard + 账本），只增加“保护”不改变存量用例写法；P1 再通过 `data.create` 逐步替换示例用例；P2 与 DBA/后端协作抽取基线；P3 按业务痛点逐步推进。P0 阶段允许存量用例暂不迁移，但必须在报告中列出“未接入账本”的用例清单，作为 P1 的输入。

**估算口径**：表中的周期是 1 名熟悉本仓库的工程师的净开发时间，不含 DBA/后端排期、评审等待和环境申请。跨团队依赖越多，日历周期越长。

**人力估算**：1 名测试基础设施工程师 + 0.5 名后端/DBA，P0-P2 约 6-8 周净开发；P3 视隔离方案另计。

---

## 9. 验收标准与度量

### 9.1 Definition of Done

- [ ] 每个写数据的用例都有 `@pytest.mark.data(...)` 或显式 `cleanup="manual"`；
- [ ] 每条创建的数据都有账本记录（成功/失败/跳过）；
- [ ] 每张被测试读写的表都有契约（分类 + 清理策略 + owner）；
- [ ] 生产环境默认只读，写操作需要令牌 + 白名单 + 审计；
- [ ] 基础数据有 manifest、版本号、漂移报告；
- [ ] 不可回退数据 100% 标记，且有租户/TTL/归档方案；
- [ ] CI 包含契约 lint、漂移检测、GC dry-run；
- [ ] 有残留/隔离区处理 runbook。

### 9.2 度量看板

| 指标 | 采集方式 | 目标 |
|---|---|---|
| 残留率 | 账本 + GC 扫描 | < 0.1% |
| 清理成功率 | 账本报告 | ≥ 99.5% |
| 并行冲突 | 唯一键错误日志 | 0 |
| 基线漂移 | drift check | 0（关键表） |
| 数据准备耗时 | fixture 计时 | P95 < 2s |
| 生产写入 | 审计日志 | 0 |
| 不可回退标记覆盖率 | 契约扫描 | 100% |

---

## 10. 风险与取舍

| 风险 | 影响 | 缓解 |
|---|---|---|
| 业务没有删除/作废接口 | 无法补偿清理 | 推动测试专用清理接口；退化为软删除/TTL 租户 |
| DBA 不给建 schema/租户权限 | 隔离方案无法落地 | 先用命名空间 + 前缀；申请独立测试库；用 Testcontainers 做局部验证 |
| 生产快照含 PII | 合规风险 | 只读副本 + 脱敏 + 子集 + 审批；优先合成数据 |
| 测试环境与手工测试共享 | 互相污染 | 命名空间 + TTL + 运行窗口协调；独立测试库 |
| schema-per-worker 成本高 | 启动慢 | 模板库克隆/快照恢复；按需降级 tenant |
| 契约维护成本 | 配置漂移 | 契约 lint + owner + 代码评审；从核心表开始 |
| 清理误删 | 数据事故 | 默认 dry-run；白名单；不可回退禁止删除；审计 |
| 过度隔离导致不真实 | 漏测 | 保留少量“共享基线 + 串行”用例；分层测试 |

### 10.1 不建议的做法

| 做法 | 为什么不行 |
|---|---|
| 每个用例前后 `TRUNCATE` 全库 | 慢、破坏 seed、并行互相影响、误删基础数据 |
| 每个用例全库快照/恢复 | 成本极高，无法并行，恢复期间环境不可用 |
| 用 `DELETE` 清理支付/审计/消息 | 违反业务/合规，可能引发事故 |
| 所有测试共用一个测试账号 | 无法并行，状态互相污染，无法归因 |
| 把生产数据原样导入测试 | PII 泄露、数据量过大、法律风险 |
| 只靠应用层 Guard 保护生产 | 代码绕过/脚本直连就失效；必须凭证级兜底 |
| 把“清理”写在用例末尾 | 用例失败/中断时不会执行；必须用 fixture/账本 |

### 10.2 关键决策记录（ADR 摘要）

| 决策 | 选择 | 理由 |
|---|---|---|
| 回退主策略 | 事务 + 补偿 + 隔离，而非全库快照 | 成本/并发/安全综合最优 |
| 数据身份 | `run_id + worker + seq` 命名空间 | 简单、可扫描、对业务侵入小 |
| 基础数据一致 | 契约 + 基线 + 漂移，而非实时同步 | 可控、可审计、避免 PII |
| 不可回退数据 | 不删除，租户/TTL/沙箱 | 尊重业务语义，避免事故 |
| 写保护 | 凭证级 + 应用级双保险 | 单层都可被绕过 |
| 契约格式 | YAML + 严格校验 | 与现有技术栈一致，易评审 |

---

## 11. 附录

### 11.1 现状证据索引

| 证据 | 位置 |
|---|---|
| `db` fixture 事务回滚 | `tests/api/conftest.py:117-143` |
| YAML 数据驱动 hook | `tests/conftest.py:288-397` |
| DB helper 事务 | `src/data/db_helper.py:265-300` |
| Faker seed | `src/data/data_faker.py:34-47` |
| 硬编码 `user_id: 1` | `test_data/test_cases/api_user_cases.yaml:50-70` |
| 明文登录口令 | `test_data/test_cases/login_cases.yaml:1-16` |
| 生产 restrictions | `environments/prod.yaml:12-15` |
| 数据库配置 | `environments/base.yaml:60-72`、`src/config/settings.py:195-230` |
| 创建后不清理 | `tests/api/test_example.py:48-96` |
| CI 跳过 DB | `.github/workflows/ci.yml`（`-m "not ... db"`） |
| README 数据实践 | `README.md:547-550` |

### 11.2 数据契约模板（最小版）

```yaml
dataset: <name>
version: 1
owner: <team>
class: reference | seed | fixture | flow | irreversible | secret | artifact
table: <table>
natural_key: [<col>, ...]
description: <一句话>

create:                    # fixture/flow 必填
  via: api | db | factory
  endpoint: POST /api/...
  id_field: id

cleanup:
  strategy: tx | api_delete | db_delete | soft_delete | retain_ttl | quarantine
  endpoint: DELETE /api/.../{id}
  tolerate: [404, 410]
  retries: 3
  order: 100

columns:
  <col>:
    type: string | int | email | enum | secret | datetime
    unique: true
    max_len: 64
    ref: env:NAME

depends_on: [<dataset>, ...]

baseline:
  mode: none | shape | subset | exact
  source: prod_replica
  compare: [schema, primary_keys, row_checksum]
  masking: [email, phone]

isolation:                 # irreversible 必填
  mode: tenant | schema | namespace
  tenant_field: tenant_code
  ttl: 7d

drift_policy: fail | warn | off
read_only: true            # reference 必填
```

### 11.3 术语表

| 术语 | 含义 |
|---|---|
| 数据契约 | 描述数据集分类、结构、生命周期、基线策略的 YAML |
| 运行上下文 | 一次测试运行的 `env/run_id/worker/seed` 元数据 |
| 数据账本 | 记录创建与清理动作的运行时注册表 |
| 补偿删除 | 通过业务删除/作废接口抵消创建操作 |
| 基线 | 测试环境基础数据的版本化快照 + 清单 |
| 漂移 | 测试环境实际数据/结构与基线不一致 |
| 不可回退数据 | 业务/合规不允许删除或撤销的数据 |
| 隔离区 | 清理失败数据的暂存区，等待人工处理 |
| TTL | 数据保留时限，到期归档/清理 |

---

## 12. 附：一页纸落地清单

**本周可做（P0）**

1. `RunContext` + 命名空间，接入 `tests/conftest.py`；
2. `prod.yaml` 改为只读，收集期拦截写用例；
3. `ResourceLedger` + teardown 清理，先接入 `test_example.py`；
4. 数据账本 JSONL + Allure 附件；
5. 现有写用例全部标记 `@pytest.mark.data(...)`。

**本月可做（P1）**

6. 用户/订单/字典三个契约；
7. `data.create/ensure/unique/secret`；
8. YAML `${ref}` + `{{ unique }}`；
9. xdist `-n 4` 稳定性验证；
10. 清理失败隔离 + 重试。

**本季度可做（P2/P3）**

11. 基线 manifest + 漂移 CI；
12. 生产只读副本抽取/脱敏/子集；
13. 支付/消息/审批专用租户 + TTL；
14. GC 定时任务 + 看板；
15. 契约 lint 纳入 CI 门禁。
