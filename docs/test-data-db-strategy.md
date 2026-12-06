# 测试数据 DB 方案与生产数据验证选型

> 前提：客户端管理用例；用例内容/版本/评审/合并由 **Git** 承载（reviewer/committer），平台只做索引、校验、运行编排；客户端聚焦“测试数据管理 + 运行查看”。
> 结论：平台元数据用 **PostgreSQL**；生产验证数据用“**只读副本/快照 → 子集 + 确定性脱敏 → 版本化基线 → 测试库/克隆**”。
> 没有单一最优方案，按真实性、新鲜度、隔离、合规、成本选型。
> 关联文档：[数据治理 v1](test-data-management-design.md)、[客户端平台 v2](test-platform-client-design.md)、[Git-Backed 用例管理](git-backed-case-management.md)
>
> **布局说明（2026-12）**：Python 工程位于 `engine/`。本文命令/路径若指本仓库，默认在 `engine/` 下执行；Git 持久化路径需带 `engine/` 前缀。

---

## 0. 先厘清三个“DB”

很多“DB 方案”讨论会混在一起。先把三个库分开：

| DB | 用途 | 推荐 | 说明 |
|---|---|---|---|
| **平台元数据库** | 数据集、版本、环境绑定、基线、运行、租约、账本 | PostgreSQL | 不存业务数据本身；存元数据、JSONB、引用 |
| **生产数据源** | 生产数据验证的来源 | 只读副本 / 快照 | 不直连主库；不在主库上跑抽取 |
| **测试运行库** | 用例实际读写的数据库 | 恢复/克隆/分支/临时库 | 按环境或运行隔离；可写库不能全局共享 |

通常说的“DB 方案”是**第 2 + 第 3 的组合**：从哪里取生产数据、怎么变成可安全使用的测试库。不是“选 MySQL 还是 PostgreSQL”这么简单。

---

## 1. 结论：推荐分层

```
Git（用例/代码）
   │ commit + case manifest
   ▼
CI / 控制面（PostgreSQL）
   │ 数据集 / 版本 / 环境绑定 / 基线 / 运行 / 租约 / 账本
   ▼
数据管道
   │ 只读副本/快照 → 子集 → 确定性脱敏 → manifest
   ▼
测试库
   │ 恢复 / 加载 / 克隆 / 分支 / schema-per-run
   ▼
Agent 执行（签名包 + scoped credentials + lease/ledger）
```

推荐默认组合：

| 层 | 推荐 | 理由 |
|---|---|---|
| 平台元数据 | PostgreSQL | JSONB、事务、RLS、成熟 |
| 生产源 | 只读副本或存储快照 | 不影响主库；可做一致性快照 |
| 数据准备 | 子集 + 确定性脱敏 + manifest | 降体积、降 PII、可复现 |
| 测试库 | 每环境一套；并行高时按运行克隆/分支/schema | 隔离写操作 |
| 对象存储 | 基线制品、manifest、日志 | 不把大文件塞进 DB |
| 用例 | Git + CI | 不做平台内用例库/协作/审批 |

**一句话**：平台 DB 用 PostgreSQL；生产验证库用“脱敏后的生产子集/克隆”，不要用生产主库，也不要把原始 PII 落到测试环境。

### 1.1 Git 用例与平台数据的衔接

客户端负责编辑用例，但提交走 Git 分支 + PR，评审/合并由 Git reviewer/committer 完成；平台不重复建用例库。推荐用一份 **数据需求清单** 做衔接：

```yaml
# test_data/requirements.yaml（跟用例一起提交到 Git，可由客户端生成）
version: 1
cases:
  tests/api/test_user.py::test_create_user:
    datasets:
      - alias: user
        dataset: user@3
        binding: case_created
      - alias: org
        dataset: organization@2
        binding: borrow
```

流程：

```
客户端编辑用例 / requirements.yaml
  → 分支 + commit + PR
  → Git reviewer/committer 评审、合并
  → CI/webhook 解析 requirements.yaml + 用例清单
  → POST /runs { git_commit, case_manifest_hash, data_profile }
  → 平台校验 dataset 版本/环境绑定/漂移/权限
  → 生成 data plan + lease
  → Agent 拉签名包执行 Git 代码
  → 回传结果 + 账本
```

这样：

- 用例内容/版本由 Git 管；
- 评审/审批/合并由 Git reviewer/committer 管；
- 数据版本由平台管；
- Run 同时 pin `git_commit` + `dataset_versions` + `baseline_versions` + `seed`，可复现；
- 平台不需要 Case/CaseVersion/Review/Approval 表；客户端只做索引、编辑、校验入口。

### 1.2 对本仓库的具体建议

| 项 | 建议 |
|---|---|
| 平台元数据 | PostgreSQL（JSONB 存 dataset schema/manifest） |
| 生产源 | MySQL/PostgreSQL 只读副本或云快照 |
| 抽取/子集 | `mydumper`/`pg_dump` + FK-aware 子集（Jailer 或自研） |
| 脱敏 | 抽取阶段用 Python 脚本 + Faker/`pg_anonymizer`；规则版本化 |
| 基线 | 对象存储 + manifest；版本号 + 校验和 |
| 测试库 | 每环境一套；并行时 schema-per-run/tenant；需要快速重置时上克隆/分支 |
| 用例 | 客户端编辑 Git 中的 YAML/代码；分支/PR 提交；`requirements.yaml` 声明数据需求 |
| 运行 | CI/客户端触发；Run pin Git commit + 数据版本 + seed |
| 账本 | Postgres `data_lease/ledger_event/cleanup_job`；Agent 回传 |

---

## 2. 生产数据验证的 11 种方案

### 2.1 全量快照 / 备份恢复

**原理**：对生产库做一致性备份或存储快照，恢复到独立测试实例。

**成熟工具**：

- PostgreSQL：`pgBackRest`、`Barman`、`pg_dump/pg_restore`、云快照；
- MySQL：`Percona XtraBackup`、`mydumper`、云快照；
- 存储：EBS/云盘快照、NetApp/Pure 快照、ZFS/LVM 快照；
- 云：RDS snapshot restore、Aurora clone、Azure SQL copy、Cloud SQL clone。

**优点**：

- 真实性最高：schema、数据、索引、统计信息、约束全一致；
- 适合迁移演练、性能测试、复杂 SQL 验证；
- 固定快照可复现；
- 原生工具成熟，实施简单。

**缺点**：

- 体积大、恢复慢、存储成本高；
- 默认含 PII，必须叠加脱敏；
- 共享测试库时写入会互相污染；
- 新鲜度取决于刷新频率；
- 大库恢复窗口影响测试可用性。

**适用**：迁移演练、性能压测、只读验证、定期环境重置。

---

### 2.2 逻辑导出 + 子集（Subsetting）

**原理**：只抽取需要的表/行（按租户、时间、主键范围、业务场景），保持外键闭包，加载到测试库。

**成熟工具**：

- 开源：`Jailer`（FK-aware subsetting）、`pg_sample`、`mydumper`；
- 商业：Delphix、Redgate Test Data Manager、IBM Optim、Informatica TDM、Broadcom TDM；
- 自研：按主键/租户 ID 白名单抽取 + 依赖闭包。

**优点**：

- 体积小、刷新快、成本低；
- 可排除敏感表/列，降低 PII 面；
- 可针对场景挑选数据（VIP、失败单、边界值）；
- 适合功能测试和 CI。

**缺点**：

- 子集必须保持 FK/唯一约束/触发器/视图/序列，否则加载失败或数据失真；
- 需要理解业务关系，维护成本高；
- 统计信息/数据分布可能与生产不同，影响性能结论；
- 复杂 schema（分区、物化视图、存储过程）处理麻烦。

**适用**：功能测试、API 测试、生产缺陷复现、PII 敏感场景。

---

### 2.3 脱敏（静态 / 动态）

**原理**：

- **静态脱敏**：抽取时把敏感列替换/加密/哈希，再落到测试库；
- **动态脱敏**：数据原样存在，查询时按权限/规则返回脱敏值。

**成熟工具**：

- Delphix、Redgate Data Masker、Tonic、Informatica、IBM Optim、Broadcom TDM；
- PostgreSQL：`pg_anonymizer`、自定义函数/视图；
- 通用：Faker、格式保留加密（FPE）、tokenization、keyed hash。

**优点**：

- 合规使用生产数据的前提；
- 静态脱敏后测试库不含原始 PII；
- 确定性脱敏可保持 join/唯一性；
- 可保留格式/分布，测试更真实。

**缺点**：

- 脱敏不是“随便替换”：要处理唯一约束、外键、校验位、格式、枚举、金额一致性；
- 不一致脱敏会破坏 join 或让断言失真；
- 动态脱敏有性能开销，且测试库仍存原始数据；
- 需要密钥管理/映射表，避免可逆泄露；
- 覆盖所有敏感列需要数据分类和持续维护。

**适用**：任何使用生产数据的方案都必须叠加；是“前置条件”而不是独立方案。

---

### 2.4 存储级虚拟克隆（Virtual Clone）

**原理**：基于存储/文件系统的 copy-on-write 快照，秒级创建多个可写副本；每个副本只存增量。

**成熟工具**：

- Delphix（虚拟数据平台）；
- Redgate Clone（以当前产品为准）；
- Windocks；
- NetApp FlexClone、Pure Storage、Dell PowerStore；
- ZFS/Btrfs/LVM thin、EBS 快照+快速恢复。

**优点**：

- 秒级/分钟级创建，适合多团队、多并行；
- 空间效率高；
- 每个副本可写、可独立重置；
- 固定快照可复现；
- 适合“每个运行一个库”的隔离。

**缺点**：

- 依赖存储/虚拟化/商业平台，存在锁定；
- DB 引擎/版本支持有限；
- 需要一致性快照（quiesce/DB-aware）；
- 默认仍含 PII，需脱敏；
- 副本多了管理复杂（命名、回收、配额）。

**适用**：多团队/多环境、需要快速重置和并行写测试。

---

### 2.5 云数据库快照 / 克隆

**原理**：云厂商的数据库快照恢复或 copy-on-write 克隆。

**成熟工具**：

- AWS RDS snapshot restore、Aurora clone；
- Azure SQL Database copy、Managed Instance；
- GCP Cloud SQL clone；
- 阿里云/腾讯云数据库克隆。

**优点**：

- 托管、运维低；
- 克隆快、空间效率较好；
- 与云网络/IAM 集成；
- 适合云上环境。

**缺点**：

- 绑定云厂商/引擎/版本；
- 跨区域/跨账号有额外限制；
- 默认含 PII；
- 克隆实例持续计费；
- 大库首次克隆仍可能慢。

**适用**：云上业务、需要快速多环境、迁移/升级验证。

---

### 2.6 数据库分支（Branching）

**原理**：把数据库当代码仓库，支持 branch/merge/reset；底层多为 copy-on-write。

**成熟工具**：

- Neon（PostgreSQL）；
- PlanetScale（MySQL/Vitess）；
- Supabase Branching（PostgreSQL）；
- Dolt（版本化 SQL）；
- Xata/Turso 等（引擎/场景有限）。

**优点**：

- 秒级分支，天然隔离；
- 与 Git/PR 工作流契合；
- 适合每个 PR/运行一个分支；
- 成本按用量，通常比全量副本低。

**缺点**：

- 引擎/平台绑定强；
- 生产数据仍需脱敏；
- 分支数量/存储/连接数有限制；
- 复杂 schema/扩展/权限支持不完整；
- 跨分支合并/迁移需要额外流程。

**适用**：云原生 PostgreSQL/MySQL、CI 预览环境、频繁并行。

---

### 2.7 只读副本 / FDW / 外部表

**原理**：测试直接查生产只读副本，或通过 FDW/外部表/视图访问。

**成熟工具**：

- 数据库原生只读副本；
- PostgreSQL `postgres_fdw`、MySQL FEDERATED；
- 数据虚拟化层（Denodo、Dremio 等）。

**优点**：

- 数据最新、无需拷贝；
- 实现简单、成本低；
- 只读安全，不会写生产；
- 适合报表/查询/只读校验。

**缺点**：

- 不能写，无法覆盖大多数业务测试；
- 副本延迟、网络依赖、性能耦合；
- 仍然暴露 PII；
- 数据会变，不可复现；
- 生产 schema 变更会影响测试。

**适用**：只读查询、报表、数据校验、生产问题初步定位。

---

### 2.8 CDC / 逻辑复制

**原理**：通过 CDC 把生产变更持续同步到测试/分析库。

**成熟工具**：

- Debezium + Kafka；
- AWS DMS；
- Oracle GoldenGate；
- MySQL binlog / PostgreSQL logical replication。

**优点**：

- 近实时新鲜度；
- 对生产压力相对小（读日志）；
- 可持续同步，适合搜索/分析/数据管道验证。

**缺点**：

- 架构复杂（连接器、schema 演进、顺序、去重）；
- 默认含 PII；
- 不是一致性快照，不适合可复现测试；
- 测试写入会与同步流冲突；
- 大事务/DDL 处理麻烦。

**适用**：持续验证、搜索/分析、数据管道，不适合作为主要功能测试数据源。

---

### 2.9 合成数据（Synthetic Data）

**原理**：按 schema/约束/业务规则生成数据，不来自生产。

**成熟工具**：

- Faker（本仓库已有）、Mockaroo；
- Tonic、Gretel、Mostly AI；
- 自研 schema-driven generator。

**优点**：

- 无 PII，合规风险最低；
- 可复现（seed）；
- 可生成边界/异常/大规模数据；
- 成本低、速度快；
- 适合 CI。

**缺点**：

- 真实性/分布可能偏离生产；
- 复杂关系/约束/业务规则难覆盖；
- 生产特有脏数据/边界难以复现；
- 需要维护生成规则。

**适用**：单元/API/集成、CI、容量测试、PII 严格场景。

---

### 2.10 商业 TDM 平台

**原理**：端到端测试数据管理：发现、分类、子集、脱敏、 provision、刷新、审计。

**成熟产品**：

- Delphix；
- Redgate Test Data Manager / Data Masker；
- Broadcom TDM；
- IBM InfoSphere Optim；
- Informatica TDM；
- K2View；
- Tonic。

**优点**：

- 能力完整、合规审计完善；
- 支持复杂 schema/大机/多引擎；
- 虚拟克隆 + 脱敏 + 子集一体化；
- 适合多团队/多应用/严格合规。

**缺点**：

- 授权/实施成本高；
-  vendor lock-in；
- 接入周期长；
- 对小团队可能过重；
- 仍需业务方定义子集/脱敏规则。

**适用**：大型企业、多应用、强合规、需要平台化 TDM。

---

### 2.11 临时库 / Testcontainers

**原理**：每次测试启动一个数据库容器，执行迁移 + seed。

**成熟工具**：Testcontainers、Docker Compose、本地临时实例。

**优点**：

- 隔离最好、可复现；
- 适合 CI；
- 成本低；
- 不依赖生产数据。

**缺点**：

- 不是生产数据，无法验证生产特有边界；
- 启动时间/资源开销；
- 需要维护迁移/seed；
- 大库/复杂扩展不适合。

**适用**：单元/集成、契约测试、CI。

---

## 3. 方案对比矩阵

### 3.1 主方案对比

符号：◎ 强 / ○ 较好 / △ 有条件 / × 弱。

| 方案 | 真实性 | 新鲜度 | 写入/隔离 | 默认 PII 风险 | 刷新速度 | 成本 | 运维复杂度 | 可复现 |
|---|---|---|---|---|---|---|---|---|
| 全量快照/恢复 | ◎ | ○ | ○ | 高 | △ | △ | ○ | ◎ |
| 逻辑导出+子集 | ○ | ○ | ○ | 中 | ○ | ○ | △ | ◎ |
| 脱敏（叠加） | — | — | — | 低（做好后） | — | ○ | ○ | ◎ |
| 存储虚拟克隆 | ◎ | ◎ | ◎ | 高 | ◎ | △ | △ | ◎ |
| 云快照/克隆 | ◎ | ○ | ◎ | 高 | ○ | △ | ○ | ◎ |
| DB 分支 | ◎ | ◎ | ◎ | 高 | ◎ | ○ | ○ | ◎ |
| 只读副本/FDW | ◎ | ◎ | × | 高 | ◎ | ○ | ○ | × |
| CDC/逻辑复制 | ◎ | ◎ | △ | 高 | ◎ | △ | × | × |
| 合成数据 | △ | × | ◎ | 低 | ◎ | ◎ | ○ | ◎ |
| 商业 TDM | ◎ | ◎ | ◎ | 低（内置） | ◎ | × | ○ | ◎ |
| Testcontainers | × | × | ◎ | 低 | ○ | ◎ | ○ | ◎ |

> “写入/隔离”指是否支持可写副本以及能否按运行隔离；“默认 PII 风险”指不叠加脱敏时的风险，不是方案本身不可用。

### 3.2 适用性对比

| 方案 | 引擎/前提 | 成熟工具 | 典型场景 | 不适用 |
|---|---|---|---|---|
| 全量快照/恢复 | 所有主流 DB | pgBackRest、XtraBackup、云快照 | 迁移、性能、只读 | 每运行一次、超大库频繁刷新 |
| 逻辑导出+子集 | 关系型为主 | Jailer、Delphix、Redgate、IBM Optim | 功能/API 测试、缺陷复现 | 复杂 schema 无 FK 工具 |
| 脱敏 | 所有 | Delphix、Redgate、Tonic、pg_anonymizer | 任何生产数据方案 | 无数据分类/密钥管理 |
| 存储虚拟克隆 | 存储/DB 支持 | Delphix、Redgate Clone、NetApp、ZFS | 多团队并行、快速重置 | 无存储控制权/云托管限制 |
| 云快照/克隆 | 云数据库 | RDS/Aurora、Azure SQL、Cloud SQL | 云上多环境、升级验证 | 跨云/跨区限制 |
| DB 分支 | 特定 DB/平台 | Neon、PlanetScale、Supabase、Dolt | PR 预览、频繁并行 | 非支持引擎/复杂扩展 |
| 只读副本/FDW | 所有 | 原生副本、postgres_fdw | 报表、只读校验 | 写测试 |
| CDC | 支持日志的 DB | Debezium、DMS、GoldenGate | 持续同步、搜索/分析 | 可复现功能测试 |
| 合成数据 | 所有 | Faker、Tonic、Gretel | CI、单元/API、PII 严格 | 生产边界复现、性能分布 |
| 商业 TDM | 多引擎/大机 | Delphix、Redgate、Broadcom、IBM、Informatica | 企业级多应用 | 小团队/低预算 |
| Testcontainers | 容器化 DB | Testcontainers | CI 集成/契约 | 生产数据验证 |

---

## 4. 按场景选型

| 场景 | 推荐 | 理由 | 注意 |
|---|---|---|---|
| 只读查询/报表验证 | 只读副本或 FDW | 最新、简单、不拷贝 | 不可写；PII；不可复现 |
| 业务功能/API 验证 | 子集 + 确定性脱敏 + 测试库 | 体积/合规/速度平衡 | 保 FK/唯一约束；序列/统计 |
| 生产缺陷复现 | 按主键/租户子集 + 脱敏 | 精准、体积小 | 记录抽取条件，便于复现 |
| 迁移/升级演练 | 全量快照/克隆 | schema/数据/统计一致 | 独立基础设施；脱敏 |
| 性能压测 | 生产规模脱敏副本 | 分布/体积真实 | 不能子集化；隔离网络/资源 |
| 多团队并行 | 虚拟克隆/DB 分支/schema-per-run | 快速隔离 | 配额/回收/命名 |
| PII 严格/不能出生产 | 合成数据 + 非 PII 子集 | 合规风险最低 | 真实性下降；边界需补 |
| 云原生 PostgreSQL | RDS snapshot/Aurora clone/Neon | 快、托管 | 引擎/区域/成本 |
| 大型企业多应用 | Delphix/Redgate/Broadcom TDM | 平台化/合规 | 成本/实施周期 |
| CI 单元/集成 | Testcontainers + seed | 隔离/可复现/便宜 | 不验证生产数据 |
| 搜索/分析/数据管道 | CDC 或快照 | 新鲜/持续 | 复杂度/PII/可复现 |

---

## 5. 推荐目标架构

```
┌────────────────────┐
│ Git：用例/代码      │  commit + case manifest
└─────────┬──────────┘
          │ CI 触发
┌─────────▼─────────────────────────────────────────────┐
│ 控制面（PostgreSQL）                                  │
│  dataset/version · environment_binding · baseline     │
│  run · data_lease · ledger · drift · secret_ref       │
└─────────┬─────────────────────────────────────────────┘
          │ 数据计划 / 基线版本
┌─────────▼─────────────────────────────────────────────┐
│ 数据管道                                              │
│  只读副本/快照 → 子集 → 确定性脱敏 → manifest/校验和  │
└─────────┬─────────────────────────────────────────────┘
          │ 制品（对象存储）
┌─────────▼─────────────────────────────────────────────┐
│ Provisioner（Agent/Job）                              │
│  恢复/加载/克隆/分支 → 重置序列 → ANALYZE → 校验      │
└─────────┬─────────────────────────────────────────────┘
          │
┌─────────▼─────────────────────────────────────────────┐
│ 测试库（每环境；并行时按 run/schema/tenant 隔离）     │
└─────────┬─────────────────────────────────────────────┘
          │ lease/ledger
┌─────────▼─────────────────────────────────────────────┐
│ Agent 执行（Git case + data profile + seed）           │
└───────────────────────────────────────────────────────┘
```

### 5.1 数据流步骤

1. **取源**：从只读副本或一致性快照取数；不在主库跑大查询。
2. **抽取**：schema + 参考表全量 + 业务表子集；保持 FK 闭包。
3. **脱敏**：抽取阶段完成；确定性、格式保留；不落原始 PII。
4. **清单**：行数、主键哈希、行校验和、源时间点、脱敏规则版本。
5. **存储**：加密对象存储；不可变版本；保留期。
6. **供给**：恢复/加载/克隆；重置序列；更新统计；校验。
7. **绑定**：环境 → 数据集版本 → 基线版本 → 写模式。
8. **运行**：租约 + 账本；清理/隔离。
9. **漂移**：schema/主键/校验和；阻断或告警。
10. **刷新**：定时/手动；新版本，不覆盖旧版本。

---

## 6. 平台元数据 DB（PostgreSQL）

用例在 Git，平台不存用例正文的可编辑副本；只存“索引 + 数据资产 + 运行 + 账本”。

### 6.1 核心表

| 表 | 关键字段 | 说明 |
|---|---|---|
| `project` | id, name, git_repo | 项目 |
| `repo` | id, project_id, provider, url, default_branch, auth_ref | Git 仓库连接 |
| `case_index` | id, repo_id, case_id, path, blob_sha, content_hash, name, tags, owner, runtime, git_commit, indexed_at | **只读索引**，可从 Git 重建 |
| `case_draft` | id, project_id, case_id, base_commit, path, content, author, updated_at | 可选；草稿不是事实来源 |
| `environment` | id, project_id, name, kind, write_mode | dev/beta/prod/sandbox |
| `dataset` | id, project_id, name, class, owner | 数据集 |
| `dataset_version` | id, dataset_id, version, schema_json, natural_key, cleanup_json, baseline_json, isolation_json, pii_level | 不可变 |
| `dataset_field` | dataset_version_id, name, type, unique, pii, masking_rule | 字段 |
| `dataset_relation` | dataset_version_id, target_dataset_id, join_keys | 关系 |
| `data_pool` / `data_pool_version` | id, dataset_id, kind, artifact_ref, manifest_json | seed/基线/生成 |
| `data_pool_item` | pool_version_id, item_key, state, reserved_by, lease_id | reserve 模式 |
| `environment_binding` | env_id, dataset_id, dataset_version_id, baseline_version_id, write_mode, isolation_mode, connection_ref | 环境绑定 |
| `data_profile` | id, project_id, name, dataset_bindings, seed | default/empty/large |
| `baseline` | id, dataset_id, env_id, current_version_id | 环境基线 |
| `baseline_version` | id, baseline_id, version, source_snapshot, masking_rules, artifact_ref, manifest_json, status | 不可变 |
| `drift_report` | id, env_id, dataset_id, baseline_version_id, status, details_json | 漂移 |
| `run` | id, project_id, env_id, git_commit, case_manifest_hash, data_profile_id, dataset_versions, baseline_versions, seed, bundle_hash, status, idempotency_key | 运行 |
| `run_case_result` | run_id, case_id, status, result_json | 结果（case_id 来自 Git） |
| `data_lease` | id, run_id, dataset_version_id, entity_ref, state, cleanup_strategy, expires_at | 租约 |
| `ledger_event` | id, run_id, lease_id, type, payload_json, ts | 账本 |
| `cleanup_job` | id, lease_id, status, attempts, last_error | 清理 |
| `quarantine_item` | id, lease_id, reason, owner, status | 隔离区 |
| `secret_ref` | id, project_id, name, provider, ref | 密钥引用 |
| `audit_event` | id, project_id, actor, action, target, before_json, after_json, ts | 审计 |

### 6.2 关键约束/索引

```sql
-- 版本唯一
UNIQUE (dataset_id, version);

-- 运行幂等
UNIQUE (project_id, idempotency_key);

-- 同一实体只允许一个活动租约（防并发写冲突）
CREATE UNIQUE INDEX uq_active_lease
ON data_lease (dataset_version_id, entity_ref)
WHERE state IN ('RESERVED', 'PROVISIONING', 'ACTIVE');

-- 账本按运行/时间查
CREATE INDEX idx_ledger_run_ts ON ledger_event (run_id, ts);

-- 清理任务队列
CREATE INDEX idx_cleanup_pending ON cleanup_job (status, scheduled_at);

-- 账本按月分区（可选）
-- ledger_event PARTITION BY RANGE (ts);
```

其他建议：

- `ledger_event` 按时间分区，避免无限增长；
- `cleanup_job` 用 `SELECT ... FOR UPDATE SKIP LOCKED` 取任务；
- `run` 的 `dataset_versions`/`baseline_versions` 用 JSONB 快照，保证可复现；
- `case_index` 只读、可重建；运行不读索引，直接 checkout Git commit；
- `case_draft` 可选，PR 合并/关闭后归档；
- 所有表带 `project_id`，Repository 强制过滤；可选 RLS；
- `outbox` 表用于事件投递；
- 大文本/日志/基线放对象存储，DB 只存引用。

---

## 7. 生产数据管道设计

### 7.1 抽取策略

| 数据类型 | 策略 | 理由 |
|---|---|---|
| 参考/字典/权限 | 全量 | 小、需要与生产一致 |
| 业务主数据（组织/商品） | 子集或全量 | 取决于体积 |
| 交易/订单/日志 | 子集（租户/时间/ID 范围） | 体积大、PII 多 |
| 边界数据 | 定向纳入（VIP/失败/异常） | 复现生产边界 |
| 大字段/附件 | 存对象存储，DB 存引用 | 降体积 |
| 历史归档 | 不进测试库，按需查询 | 成本 |

### 7.2 子集规则

- **FK 闭包**：从选定的种子行出发，沿外键向上/向下补齐依赖；
- **参考表全量**：避免字典缺失导致业务失败；
- **唯一约束**：子集后仍满足唯一；
- **序列/自增**：重置到 `max(id)+offset`，避免与新建数据冲突；
- **统计信息**：加载后 `ANALYZE`/更新统计，避免执行计划失真；
- **边界保留**：显式 include 生产异常单/大额单/边界用户；
- **可复现**：记录抽取 SQL/参数/源时间点。

### 7.3 脱敏规则

| 字段类型 | 推荐 | 注意 |
|---|---|---|
| 姓名 | 假名/固定映射 | 保持唯一性 |
| 手机/邮箱 | 格式保留/掩码 | 保留格式，便于校验 |
| 身份证/银行卡 | FPE/tokenization | 需要密钥管理 |
| 地址 | 粗化/替换 | 保留省市，去掉门牌 |
| 密码/Token | 不导出/随机 | 绝不能带生产凭证 |
| 关联键（user_id） | 确定性哈希 | 保证跨表 join 一致 |
| 金额/时间 | 保留或扰动 | 不要破坏业务断言 |

原则：

- **确定性**：同一输入同一输出，跨表一致；
- **保格式/保唯一**：避免破坏约束和校验；
- **抽取时脱敏**：测试库不落原始 PII；
- **映射表加密**：只在需要回查时保留，严格权限；
- **规则版本化**：manifest 记录规则版本，便于复现。

### 7.4 基线清单（manifest）

```yaml
dataset: order_core
version: 2026.12.05
source:
  kind: read_replica
  snapshot_at: "2026-12-05T01:00:00+08:00"
  lsn: "0/1A2B3C4D"
tables:
  orders:
    rows: 125000
    primary_key: [id]
    pk_hash: "sha256:..."
    row_checksum: "sha256:..."
  order_items:
    rows: 430000
    primary_key: [id]
    pk_hash: "sha256:..."
    row_checksum: "sha256:..."
masking:
  version: 3
  rules: [phone:mask_middle, email:hash, id_card:fpe]
subset:
  strategy: tenant_time_range
  params: {tenant_ids: [1001, 1002], from: "2025-01-01"}
```

---

## 8. 脱敏与合规

- **数据分类**：先识别 PII/敏感字段，再决定抽取/脱敏规则；
- **最小化**：只取测试需要的表/行/列；
- **目的限制**：生产数据只用于测试验证，不用于其他用途；
- **保留期**：测试库/基线制品设置 TTL，到期删除；
- **访问控制**：谁能看明文、谁能下载、谁批准；
- **审计**：抽取、脱敏、加载、访问都留痕；
- **合规**：PIPL/GDPR/CCPA、跨境传输、DPA；必要时只用合成数据；
- **密钥管理**：FPE/tokenization 的密钥独立管理，不与数据同库；
- **禁止**：原始 PII 落测试库、生产凭证进测试数据、生产主库直接跑抽取。

---

## 9. 工具/产品清单

| 类别 | 工具/产品 | 说明 |
|---|---|---|
| 备份/恢复 | pgBackRest、Barman、Percona XtraBackup、mydumper、云快照 | 全量快照/恢复 |
| 子集 | Jailer、Delphix、Redgate TDM、IBM Optim、Informatica TDM | FK-aware 子集 |
| 脱敏 | Delphix、Redgate Data Masker、Tonic、Informatica、IBM Optim、pg_anonymizer、Faker | 静态/动态脱敏 |
| 虚拟克隆 | Delphix、Redgate Clone、Windocks、NetApp FlexClone、Pure、ZFS/LVM | 秒级可写副本 |
| 云克隆/分支 | RDS snapshot/Aurora clone、Azure SQL copy、Cloud SQL clone、Neon、PlanetScale、Supabase、Dolt | 云原生/分支 |
| CDC | Debezium、AWS DMS、GoldenGate | 持续同步 |
| 临时库 | Testcontainers、Docker Compose | CI 隔离 |
| 合成 | Faker、Tonic、Gretel、Mockaroo | 无 PII 数据 |
| TDM 平台 | Delphix、Redgate、Broadcom、IBM、Informatica、K2View | 企业级端到端 |

> 产品能力/授权随版本变化，选型前用当前版本做 PoC。

---

## 10. 按规模的推荐组合

### 10.1 小团队 / 单库 < 100GB

- 平台元数据：PostgreSQL；
- 生产源：只读副本；
- 数据准备：每周/按需 `pg_dump`/`mydumper` 子集 + 脚本脱敏；
- 测试库：一套；并行时 schema-per-run；
- 成本低、实施快；
- 缺点：手动/半自动，刷新不够快。

### 10.2 中等规模 / 多环境 / 频繁刷新

- 平台元数据：PostgreSQL；
- 生产源：只读副本 + 一致性快照；
- 数据准备：自动化子集 + 确定性脱敏 + manifest；
- 测试库：云快照/克隆或存储克隆；每环境一套，按运行 schema/tenant；
- 成本中等、可复现；
- 缺点：需要维护子集/脱敏规则。

### 10.3 大型 / 多团队 / 强合规

- 商业 TDM（Delphix/Redgate/Broadcom/IBM/Informatica）或自建虚拟克隆平台；
- 统一数据目录、脱敏策略、审批/审计；
- 每个团队/运行独立克隆；
- 成本高，但治理/合规/效率最好。

### 10.4 只读验证 / 报表

- 只读副本或 FDW；
- 不拷贝、不写、最新；
- 只适合只读场景。

---

## 11. 选型决策树

```
需要写测试数据吗？
├─ 否 → 只读副本 / FDW / 只读快照
└─ 是
   ├─ 需要生产级规模/分布（性能/迁移）？
   │  ├─ 是 → 全量脱敏快照/克隆（独立基础设施）
   │  └─ 否
   │     ├─ 需要大量并行/快速重置？
   │     │  ├─ 是 → 虚拟克隆 / DB 分支 / schema-per-run
   │     │  └─ 否 → 子集 + 脱敏 + 测试库
   └─ PII 严格/不能出生产？
      ├─ 是 → 合成数据 + 非 PII 子集；或 TDM 内置脱敏
      └─ 否 → 子集 + 确定性脱敏
```

---

## 12. 落地路线

| 阶段 | 周期 | 交付 | 验收 |
|---|---|---|---|
| P1 只读验证 | 1-2 周 | 只读副本、快照、手工脱敏、manifest | 能查生产数据；测试库无原始 PII |
| P2 自动化基线 | 2-4 周 | 子集/脱敏管道、版本化基线、漂移检查 | 一键生成基线；漂移可检测 |
| P3 可写隔离 | 2-4 周 | Provisioner、克隆/分支/schema、lease/ledger | 并行运行不冲突；残留可清理 |
| P4 规模化 | 按需 | 虚拟克隆/TDM 平台、配额/审计 | 多团队自助；合规通过 |

**度量**：

- 基线生成时间/体积；
- 脱敏覆盖率/PII 事件 = 0；
- 漂移项；
- 数据准备耗时；
- 残留率/清理成功率；
- 并行冲突数。

---

## 13. 风险与反模式

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 原始生产数据直接进测试 | PII 泄露/合规事故 | 抽取时脱敏；最小化 |
| 直连生产主库抽取 | 影响生产性能 | 只读副本/快照 |
| 每个用例全量恢复 | 慢/贵/不可并行 | 子集/克隆/schema |
| 子集不保 FK/唯一约束 | 加载失败/数据失真 | FK-aware 工具；校验 |
| 脱敏不一致 | join 断裂/断言假失败 | 确定性脱敏；统一映射 |
| 用只读副本跑写测试 | 测试失败/误写风险 | 可写测试库/克隆 |
| 用 CDC 做可复现测试 | 数据漂移/结果不稳定 | 固定基线 + 版本 |
| 所有团队共用一个可写库 | 互相污染/无法并行 | 克隆/分支/租户隔离 |
| 没有基线版本 | 无法复现/无法回滚 | manifest + 版本 + 校验和 |
| 忽略序列/统计信息 | 主键冲突/执行计划失真 | 重置序列；ANALYZE |
| 脱敏在加载后做 | 原始 PII 已落库 | 抽取阶段脱敏 |

---

## 14. 一页纸建议

- **平台元数据 DB**：PostgreSQL；存数据集/版本/绑定/基线/运行/租约/账本，不存用例内容（Git 管理）。
- **生产数据验证**：只读副本/快照 → 子集 → 确定性脱敏 → 版本化基线 → 测试库。
- **写隔离**：每环境一套库；并行高时按运行 schema/tenant/clone；不要全局共享可写库。
- **合规**：抽取时脱敏；最小化；保留期；访问审计；必要时合成数据。
- **选型**：
  - 小团队：快照/子集 + 脚本脱敏 + schema-per-run；
  - 中等：自动化子集/脱敏 + 云快照/克隆；
  - 大企业/强合规：Delphix/Redgate/Broadcom/IBM/Informatica 等 TDM 平台。
- **先行指标**：基线生成时间、脱敏覆盖率、漂移数、残留率、并行冲突。
