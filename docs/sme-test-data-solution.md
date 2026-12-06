# 中小企业测试数据方案（轻量版）

> 目标：**不建平台、不买 TDM**，用 Git + CI + 一个测试库 + 几个脚本，解决三件事：
> 1）基于生产数据做验证；2）有些数据能回退、有些不能；3）基础数据与生产保持一致。
> 适用：5-20 人测试/开发团队，MySQL/PostgreSQL，单产品或少量产品，一个测试环境。
> 关联：[Git-Backed 用例管理](git-backed-case-management.md)、[测试数据 DB 方案](test-data-db-strategy.md)
>
> **布局说明（2026-12）**：Python 工程位于 `engine/`。本文脚本/路径若指本仓库，默认在 `engine/` 下执行；Git 持久化路径需带 `engine/` 前缀。

---

## 0. 一句话方案

```
用例：Git + pytest
数据：每周从生产只读副本抽一个「脱敏子集」→ 恢复到测试库 → 打基线版本
回退：DB 事务 / 补偿删除 / 不可回退数据用专用租户 + TTL
一致：参考表全量 + 校验和；CI 跑 drift check
工具：pg_dump/mydumper + Python 脱敏脚本 + pytest fixtures + 2 个运维脚本
```

不引入：控制面/Agent、K8s、TDM 平台、平台元数据库、用例审批流。

客户端只做**薄层**：编辑 Git 里的用例/数据目录，提交分支/PR；数据刷新、检查、清理用 CLI + CI，不做平台 UI。

---

## 1. 最小架构

```
Git（用例 + test_data/catalog.yaml + baseline/manifest.json）
   │
   ▼
CI（pytest）
   ├─ scripts/data_check.py         # 漂移检查
   ├─ tests（db_ro / db_rw / data / ledger / baseline）
   └─ scripts/data_cleanup.py       # 残留清理
   ▲
   │ 每周/手动
scripts/data_refresh.py
   ├─ 生产只读副本/快照
   ├─ 子集抽取（参考表全量 + 业务表按租户/时间）
   ├─ 确定性脱敏
   ├─ 加载到测试库
   └─ 生成 baseline manifest
```

四个组件：

| 组件 | 作用 | 形态 |
|---|---|---|
| Git | 用例 + 数据目录 + 基线清单 | 仓库文件 |
| 测试库 | 跑用例的 MySQL/PostgreSQL | 一台实例/一个库 |
| 运维脚本 | 刷新、检查、清理 | Python 脚本 |
| pytest fixtures | 命名空间、只读/写连接、账本、清理 | `conftest.py` |

---

## 2. 数据分类与回退策略

| 类别 | 例子 | 怎么处理 | 回退方式 |
|---|---|---|---|
| `reference` | 字典、权限、角色、配置 | 从生产全量复制，只读 | 不回退；基线校验 |
| `seed` | 测试账号、少量商品/组织 | 幂等 upsert，版本化 | 重置/覆盖 |
| `fixture/flow` | 用例前置用户、订单 | 唯一前缀创建 | DB 事务或补偿删除 |
| `irreversible` | 支付、消息、审计、流水 | 专用租户 + TTL，不删除 | 隔离/归档，不回退 |
| `secret` | 口令、token | 环境变量/Secret Manager | 不落库、不落 Git |

**判断**：

- 测试自己写、能事务包住 → 事务回滚；
- 走 API/UI、有删除接口 → 补偿删除；
- 不能删（支付/审计/消息）→ 专用租户 + TTL，别硬删；
- 只读基础数据 → 全量复制 + 校验和。

---

## 3. 测试库拓扑

### 方案 A：一个测试库（最简）

- 一套 schema，参考表只读，业务表可写；
- 写测试用 `run_id` 前缀/专用租户；
- 用例结束按前缀清理；
- 适合：并行少、数据量中等。

### 方案 B：baseline + sandbox 两个库/两个 schema（推荐）

| 库 | 内容 | 用途 |
|---|---|---|
| `baseline` | 生产脱敏子集 + 参考表全量 | 只读验证、真实数据查询 |
| `sandbox` | 小体量 seed + 可写表 | 写测试、造数据 |

- 读多写少的用例连 `baseline`；
- 写用例连 `sandbox`；
- 需要“真实数据 + 写”的用例，在 `baseline` 上用专用租户/前缀，不删基础数据。

### 方案 C：每个 CI 运行一个 Docker 库

- 适合单元/API/集成测试；
- 用迁移 + seed，不用生产数据；
- 不作为生产验证主库。

> 不要做：每个用例全量恢复一次数据库（慢、贵、不可并行）。

---

## 4. 生产数据刷新流程

### 4.1 取源

- 只读副本或一致性快照；
- 不在生产主库跑大查询；
- MySQL：`mysqldump --single-transaction` / `mydumper --consistent`；
- PostgreSQL：`pg_dump -Fc` / `pgBackRest`。

### 4.2 抽取

- 参考表全量：字典、权限、角色、配置；
- 业务表子集：按 `tenant_id` / 时间范围 / ID 区间；
- 显式纳入边界数据：VIP、失败单、大额单、异常用户；
- 保持外键闭包；必要时用 Jailer 这类 FK-aware 工具；
- 记录抽取条件（SQL/参数），便于复现。

### 4.3 脱敏

- 在**抽取阶段**完成，测试库不落原始 PII；
- 确定性：同一输入同一输出，跨表 join 一致；
- 保格式/保唯一：手机、邮箱、身份证、卡号；
- 工具：Python + Faker + keyed hash/FPE；或 `pg_anonymizer`；
- 规则写在 `test_data/masking.yaml`，版本化。

```yaml
# test_data/masking.yaml
version: 3
rules:
  users.phone:   {type: mask_middle}
  users.email:   {type: keyed_hash, domain: example.com}
  users.id_card: {type: fpe}
  users.name:    {type: fake_name}
  orders.amount: {type: keep}
```

### 4.4 加载与基线

- 恢复到 `baseline` 库；
- 重置序列到 `max(id)+1000`；
- `ANALYZE` / 更新统计；
- 生成 manifest：表、行数、主键哈希、行校验和、源时间点、脱敏规则版本；
- 保留上一版本，支持回滚。

### 4.5 刷新脚本

```bash
# 每周一/手动
python scripts/data_refresh.py \
  --env beta \
  --source replica \
  --version 2026.12.05 \
  --tables test_data/tables.yaml \
  --masking test_data/masking.yaml
```

脚本职责：

1. 从副本导出/子集；
2. 脱敏；
3. 加载到测试库；
4. 生成 `test_data/baseline/2026.12.05/manifest.json`；
5. 失败时保留旧版本，不覆盖。

---

## 5. Git 里的数据目录

不建平台元数据库，用一份 YAML 管理数据集与策略：

```yaml
# test_data/catalog.yaml
version: 1
datasets:
  sys_dict:
    class: reference
    table: sys_dict
    mode: full
    drift: exact
    read_only: true

  user:
    class: fixture
    table: users
    natural_key: [username]
    cleanup:
      strategy: api_delete
      endpoint: "DELETE /api/users/{id}"
      tolerate: [404, 410]

  payment:
    class: irreversible
    table: payments
    isolation:
      mode: tenant
      ttl: 30d
    cleanup:
      strategy: retain_ttl
```

用例/测试代码声明数据需求：

```yaml
# test_data/requirements.yaml
version: 1
cases:
  tests/api/test_user.py::test_create_user:
    datasets:
      - alias: user
        dataset: user
        binding: case_created
```

CI 读取 `requirements.yaml` + `catalog.yaml`，校验数据集存在、清理策略合法。

---

## 6. pytest fixtures（轻量）

```python
# tests/conftest.py
import json
import os
import uuid
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def run_ctx():
    run_id = os.getenv("CI_PIPELINE_ID") or uuid.uuid4().hex[:8]
    worker = os.getenv("PYTEST_XDIST_WORKER", "gw0")
    return {"run_id": run_id, "worker": worker, "ns": f"at_{run_id}_{worker}"}


@pytest.fixture
def data_ledger(run_ctx):
    actions = []
    journal = Path("output/data-ledger") / f"{run_ctx['run_id']}.jsonl"
    journal.parent.mkdir(parents=True, exist_ok=True)

    def register(name, fn):
        actions.append({"name": name, "fn": fn})

    yield {"register": register, "ns": run_ctx["ns"]}

    # LIFO 清理；失败写日志，不阻塞其他清理
    for action in reversed(actions):
        try:
            action["fn"]()
            result = "ok"
        except Exception as exc:  # noqa: BLE001
            result = f"failed: {type(exc).__name__}"
        with journal.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"name": action["name"], "result": result}, ensure_ascii=False) + "\n")
```

使用：

```python
def test_create_user(api_client, data_ledger):
    username = f"{data_ledger['ns']}_user"
    resp = api_client.post("/api/users", json_data={"username": username, "email": f"{username}@example.com"})
    user_id = resp.json()["id"]

    data_ledger["register"](
        f"user:{user_id}",
        lambda: api_client.delete(f"/api/users/{user_id}"),
    )
    assert resp.status_code == 201
```

数据库只读/写：

```python
@pytest.fixture
def db_ro():
    from data.db_helper import DatabaseHelper, resolve_db_config
    helper = DatabaseHelper(defaults=resolve_db_config())
    yield helper
    helper.close_all()


@pytest.fixture
def db_rw():
    from data.db_helper import DatabaseHelper, resolve_db_config
    helper = DatabaseHelper(defaults=resolve_db_config())
    with helper.transaction():   # 退出自动回滚
        yield helper
    helper.close_all()
```

> 这套 fixtures 只做“最小账本”；不需要平台、消息队列、Agent。
> `baseline` 库请用**只读账号**连接；`sandbox` 用可写账号。不要用同一个高权限账号连两个库。

---

## 7. 回退与清理

| 场景 | 做法 |
|---|---|
| 测试直连 DB 写 | `db_rw` 事务回滚 |
| API/UI 创建 | 唯一前缀 + `data_ledger` 补偿删除 |
| 删除接口缺失 | 软删除 + 按前缀归档；或申请测试专用清理接口 |
| 支付/消息/审计 | 专用租户 + TTL；不删除 |
| 进程崩溃 | `scripts/data_cleanup.py` 按 journal/前缀清理 |
| 清理失败 | 写 `output/data-ledger/*.jsonl`，人工/定时重试 |

清理脚本：

```bash
# 默认 dry-run
python scripts/data_cleanup.py --env beta --prefix at_ --older-than 24h

# 确认后执行
python scripts/data_cleanup.py --env beta --prefix at_ --older-than 24h --apply
```

规则：

- 只删 `catalog.yaml` 允许删的类别；
- `irreversible` 只归档/标记，不物理删除；
- 按前缀/租户扫描，不全表扫；
- 默认 dry-run，`--apply` 显式确认。

---

## 8. 基础数据一致

### 8.1 参考表全量

- 字典、权限、角色、配置从生产全量复制；
- 测试只读，不允许用例修改；
- 需要改配置的用例，用测试专用配置/租户，不改进共享表。

### 8.2 漂移检查

```bash
python scripts/data_check.py --env beta --baseline 2026.12.05
```

检查：

- 表/列/索引/迁移版本；
- 参考表行数/主键哈希/行校验和；
- 关键枚举值；
- 输出 `output/data-check/report.json`，CI 失败或告警。

### 8.3 刷新节奏

- 每周一次全量/子集刷新；
- 生产重大变更后手动刷新；
- 保留上一版本，出问题切回；
- 刷新和测试窗口错开。

---

## 9. 周度运维

| 频率 | 动作 | 负责 |
|---|---|---|
| 每周一 | 刷新 baseline；生成 manifest；跑 data_check | QA/运维 |
| 每天 | 清理残留；看 journal | CI 自动 |
| 每周 | 检查脱敏规则/新增 PII 字段 | QA + 安全 |
| 每月 | 回看数据量/耗时/失败率；调整子集 | QA |
| 变更时 | 生产 schema 变更 → 刷新 + 迁移检查 | DBA/后端 |

Runbook：

- 基线坏了：切回上一版本 + 重跑；
- 漂移失败：先确认是否生产变更，再刷新；
- 清理失败：查 journal，重试/隔离；
- PII 告警：停用基线，重新脱敏。

---

## 10. 四周落地计划

| 周 | 交付 | 验收 |
|---|---|---|
| 第 1 周 | 测试库 + 只读副本 + dump/restore + `catalog.yaml` | 能把生产数据恢复到测试库 |
| 第 2 周 | 子集 + 脱敏 + manifest + `data_check.py` | 基线可生成；漂移可检测；无原始 PII |
| 第 3 周 | `conftest.py` fixtures + 迁移 3-5 条代表用例 + `data_cleanup.py` | 写用例能清理；只读用例走 baseline |
| 第 4 周 | CI 接入 + 每周定时刷新 + runbook | CI 跑 drift/测试/清理；周度刷新可执行 |

**人力/成本**：

- 1 名工程师 3-4 周；
- 一台测试库 + 对象存储/文件共享；
- 不买商业 TDM，不建平台。

---

## 11. 取舍

| 放弃 | 原因 | 何时补 |
|---|---|---|
| 平台/控制面/Agent | 团队小，过度设计 | 多团队/多环境/审计要求高 |
| 每运行克隆 | 成本/复杂度 | 并行 > 10 或写冲突频繁 |
| 实时 CDC | 复杂、不可复现 | 需要持续同步/搜索 |
| 商业 TDM | 贵、实施长 | 多应用/强合规 |
| 平台内用例审批 | Git 已有 | 不需要 |
| 全量生产数据 | PII/成本 | 尽量不用 |

**接受的代价**：

- 数据按周刷新，不是实时；
- 共享测试库需要命名空间/清理纪律；
- 子集/脱敏规则要维护；
- 复杂 schema 的子集可能需要工具。

---

## 12. 不要做

- 原始生产数据直接进测试库；
- 从生产主库跑大查询；
- 每个用例全量恢复数据库；
- 所有测试共用一个固定账号/固定 ID；
- 把用例正文再存一份到平台 DB；
- 在平台里再做一套审批流；
- 中小企业一上来买 Delphix/Redgate；
- 用 CDC 做可复现回归。

---

## 13. 什么时候升级

出现以下情况再升级：

- 并行运行 > 10，写冲突频繁 → schema-per-run / 克隆 / 分支；
- 数据量 > 500GB，刷新窗口不够 → 存储克隆/云克隆；
- 多团队/多产品 → 数据目录服务/权限；
- 合规审计要求 → TDM/脱敏平台；
- 需要自助式数据管理 UI → 薄客户端 + 元数据服务。

在此之前，**Git + CI + 一个测试库 + 三个脚本**足够。
