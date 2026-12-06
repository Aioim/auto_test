# 可复用客户端设计（Local-First）

> 目标：把中小企业方案做成**其他团队可复用**的客户端；不建平台、不做多租户 SaaS。
> 结论：**CLI 核心 + 本地 Web UI + 可选桌面壳**；每个团队打开自己的 Git 仓库/测试库；审批仍在 Git。
> 关联：[中小企业测试数据方案](sme-test-data-solution.md)、[Git-Backed 用例管理](git-backed-case-management.md)
>
> **布局说明（2026-12）**：本文第 4 节的 `my-project/` 是通用项目模板，模板根就是项目根；在 auto_test 仓库中 Python 工程根是 `engine/`，所以实际路径要在示例前加 `engine/`。

---

## 0. 结论

- 客户端 = **一个可安装的工具**，不是共享服务；
- 核心引擎（Python 包）+ CLI + 本地 UI，三者共用同一套代码；
- 同一套命令在 CI 里跑，不需要额外服务器；
- 复用靠四件事：**项目模板、适配器、版本化配置、打包分发**；
- Git 管用例/审批；客户端管编辑/数据/运行；平台不重复。

一句话：**把 SME 方案做成 `pipx install` 就能用的本地工具，而不是让其他团队接入你的平台。**

---

## 1. 为什么不做平台

| 平台化 | 本地客户端 |
|---|---|
| 多租户、RBAC、配额、计费 | 不需要 |
| 中心调度、Agent、消息队列 | 本地/CI 执行 |
| 数据/凭证集中在服务端 | 留在各自团队环境 |
| 运维、升级、备份 | 客户端升级 |
| 开发周期长 | 2-3 个月可出 MVP |
| 其他团队要“接入” | 其他团队“安装即用” |

只有当多个团队需要**共享基线、集中审计、统一调度**时，才把同一镜像部署成单租户服务；不要一开始就做。

---

## 2. 三种客户端形态

| 形态 | 优点 | 缺点 | 建议 |
|---|---|---|---|
| **本地 Web**（FastAPI + React） | 跨平台、开发快、CLI 复用、易分发 | 浏览器 UI、本地端口 | **MVP 推荐** |
| 桌面壳（Tauri/Electron + Python sidecar） | 原生体验、自动更新、菜单/托盘 | 打包复杂、体积大 | v2 可选 |
| 共享 Web 服务 | 集中管理/审计 | 多租户/运维/安全 | 仅团队需要时 |
| VS Code 扩展 | 开发者友好 | 数据管理弱 | 可选补充 |

**建议**：先做“本地 Web + CLI”。安装后 `autotest-client ui` 启动本地服务并打开浏览器；需要桌面体验时再加 Tauri 壳，不重写核心。

> 如果前端资源不足，MVP 可用 NiceGUI/Streamlit 快速验证；但对外复用/桌面化建议 React。

---

## 3. 架构

```
┌──────────────────────────────────────────────────────────┐
│ UI（本地浏览器）                                          │
│  项目向导 │ 用例编辑 │ 数据目录 │ 基线/漂移 │ 运行/日志    │
└───────────────────────┬──────────────────────────────────┘
                        │ HTTP 127.0.0.1 + one-time token
┌───────────────────────▼──────────────────────────────────┐
│ Local API（FastAPI）                                      │
│  Project Service │ Git Adapter │ Data Engine │ Runner     │
│  DB Adapter      │ Storage     │ Secrets    │ Doctor      │
└───────────────────────┬──────────────────────────────────┘
                        │
┌───────────────────────▼──────────────────────────────────┐
│ 外部：Git 仓库 / 测试库 / 只读副本 / 对象存储              │
└──────────────────────────────────────────────────────────┘

CLI（Typer）── 同一套 core ── CI（GitHub Actions/GitLab CI）
```

核心原则：

- **没有中心 DB**：项目状态在 `autotest.yaml` + Git；本地 SQLite 只做索引缓存；
- **UI 只调本地 API**：DB 凭证、Git token 不进浏览器；
- **CLI 与 UI 共用 core**：CI 里不需要起 UI；
- **执行在本地或 CI**：不建调度服务。

---

## 4. 复用机制

### 4.1 分发

| 方式 | 命令 | 适用 |
|---|---|---|
| pipx/uv | `pipx install autotest-client` | 有 Python 的团队 |
| Docker | `docker run -p 127.0.0.1:8765:8765 ghcr.io/org/autotest-client` | 不想装 Python |
| 单文件二进制 | `autotest-client.exe` / `autotest-client` | 无 Python/受限环境 |
| 内部 PyPI/uv index | `pip install -i https://pypi.internal ...` | 企业内分发 |
| 桌面壳 | 安装包 | 需要原生体验 |

要求：

- Python 3.11+；
- Windows/macOS/Linux；
- MySQL/PostgreSQL 驱动按需安装（extras）。

### 4.2 项目模板

```bash
autotest-client init --template sme --dir my-project
```

生成：

```
my-project/
  autotest.yaml
  test_data/
    catalog.yaml
    masking.yaml
    requirements.yaml
    baseline/.gitkeep
  .github/workflows/autotest-data.yml
  README.md
```

### 4.3 项目配置（唯一入口）

```yaml
# autotest.yaml
schema_version: 1
project: demo

git:
  provider: github          # github | gitlab | gitee
  repo: org/demo-tests
  default_branch: main
  case_paths:
    - "tests/**/*.case.yaml"
    - "tests/**/test_*.py"

database:
  sandbox:  "${env:TEST_DB_URL}"       # 可写
  baseline: "${env:BASELINE_DB_URL}"   # 只读
  driver: postgres                     # postgres | mysql

data:
  catalog: test_data/catalog.yaml
  masking: test_data/masking.yaml
  requirements: test_data/requirements.yaml
  baseline_dir: test_data/baseline

storage:
  type: local                # local | s3 | minio
  path: .autotest/baselines  # 或 bucket/prefix

runner:
  type: local                # local | command | github_actions | gitlab_ci
  command: "pytest -q"       # 任何测试命令，语言无关
  timeout: 3600
```

- **不写密钥**，只写 `${env:...}` / `secret://...`；
- 配置有 `schema_version`，升级时 `autotest-client migrate`；
- 每个团队一个仓库、一个配置，互不影响。

### 4.4 适配器

| 适配器 | 首批支持 | 扩展方式 |
|---|---|---|
| Git | GitHub、GitLab | Provider 接口；Gitee/Bitbucket 后补 |
| DB | PostgreSQL、MySQL | SQLAlchemy 方言 + 驱动 extras |
| 数据源 | 只读副本、dump/snapshot | Source 接口 |
| 存储 | 本地、S3、MinIO | Storage 接口 |
| 执行器 | 本地命令、GitHub Actions、GitLab CI | Runner 接口 |
| 用例格式 | YAML case、pytest 元数据、JSON | Parser 接口 |
| 脱敏 | mask/hash/FPE/fake | Rule 接口，插件注册 |

插件入口（可选）：

```python
# pyproject.toml
[project.entry-points."autotest_client.adapters"]
my_adapter = "my_pkg.adapter:MyAdapter"
```

### 4.5 版本与兼容

- `autotest.yaml` / case / catalog 都有 `schema_version`；
- 客户端 semver；`autotest-client migrate`；
- 适配器版本记录在诊断信息；
- 旧配置至少支持 1 个大版本；
- `autotest-client doctor` 检查 Python/DB/Git/存储/权限。

---

## 5. 客户端功能（Lean）

| 页面 | 能力 | 不做什么 |
|---|---|---|
| 项目向导 | 连接 Git/DB/存储、测试连接、生成配置 | 不做多租户管理 |
| 用例库 | 列表/搜索/过滤、打开文件 | 不做平台内审批 |
| 用例编辑器 | 表单/YAML 双模、校验、Diff、提交分支/PR | 不做评论/评审 |
| 数据目录 | `catalog.yaml` 表单编辑、字段/清理策略 | 不做 TDM 全功能 |
| 基线 | 刷新向导、脱敏预览、manifest、版本、回滚 | 不做实时 CDC |
| 漂移 | `data_check` 结果、差异、阻断 | 不做复杂报表 |
| 清理 | 残留列表、dry-run/apply、journal | 不做审批流 |
| 运行 | 选用例/环境、本地或 CI 触发、日志 | 不做中心调度 |
| 设置 | 环境 profile、连接、SecretRef | 不存明文密钥 |
| 诊断 | `doctor`、日志、导出诊断包 | 不上传 PII |

---

## 6. 典型使用流程

### 6.1 新团队接入

```bash
# 1. 安装
pipx install autotest-client

# 2. 初始化
autotest-client init --template sme --dir demo-tests

# 3. 配置连接（密钥走环境变量/keychain）
export TEST_DB_URL=postgresql://...
export BASELINE_DB_URL=postgresql://...

# 4. 自检
autotest-client doctor

# 5. 打开 UI
autotest-client ui
```

### 6.2 生产数据刷新

- UI：数据 → 基线 → 刷新 → 选源/子集/脱敏规则 → 预览 → 执行；
- CLI：`autotest-client data refresh --env beta --version 2026.12.05`；
- 无 DB 网络：`--via github` 触发 CI workflow，客户端轮询状态。

### 6.3 用例编辑

- 打开用例 → 编辑 → 校验 → “提交评审”：
  - 创建分支 `testcase/{case_id}/{shortid}`；
  - commit + push + PR；
  - UI 显示 PR 状态；
  - reviewer/committer 在 Git 合并；
  - webhook/轮询后索引刷新。

### 6.4 运行

```bash
autotest-client run --env beta --cases user.create --data-profile default
autotest-client run --via github --pipeline autotest.yml
```

- 本地：直接执行 `runner.command`；
- CI：触发 `workflow_dispatch` 并轮询；
- 结果/日志本地展示；数据账本 JSONL。

---

## 7. 安全

- 本地服务绑定 `127.0.0.1`，随机端口，一次性 token；
- 关闭 CORS，校验 CSRF/Origin；
- DB/Git 凭证只在服务端内存/OS keychain，不进浏览器 localStorage；
- 项目文件只写 `${env:...}` / `secret://...`；
- 日志/UI 默认脱敏；PII 不进前端；
- Git token 最小 scope，不具 admin/bypass；
- Docker 映射到 localhost；如需远程访问，必须加 TLS + 认证；
- `diagnose` 导出前脱敏。

---

## 8. 打包与分发

| 方式 | 说明 |
|---|---|
| pipx/uv | 首选；`pipx upgrade autotest-client` |
| Docker | `ghcr.io/org/autotest-client`；挂载项目目录 |
| 单文件 | PyInstaller/Nuitka；体积大但无需 Python |
| Tauri/Electron | v2 可选；复用本地 API |
| 内部 PyPI | 企业内网分发；版本锁定 |
| 自动更新 | 检查内部 registry；提示升级，不强制 |

发布清单：

- 版本号 + changelog；
- 兼容矩阵（Python/OS/DB）；
- 模板版本；
- 迁移脚本；
- 冒烟测试（Windows/macOS/Linux）。

---

## 9. 测试策略

- core 单元测试；
- 适配器契约测试（Git/DB/Storage/Runner）；
- 端到端：示例项目 + Testcontainers；
- 打包冒烟：pipx/Docker/单文件；
- 模板 golden test（生成的 CI/YAML 不漂移）；
- 无 PII 测试数据。

---

## 10. 路线图

| 阶段 | 周期 | 交付 | 验收 |
|---|---|---|---|
| C0 核心 CLI | 2-3 周 | `init/doctor/data refresh/check/cleanup`、project 配置、DB/Git 适配 | 两个团队能用 CLI 跑通 |
| C1 本地 UI | 3-4 周 | 项目向导、用例库/编辑器、数据目录、基线、运行/日志 | 不写命令也能完成日常 |
| C2 分发 | 2 周 | pipx/Docker/单文件、CI 模板、文档/示例 | 新团队 30 分钟接入 |
| C3 增强 | 按需 | Git PR 状态、生成用例、Tauri 壳、共享 runner | 按团队反馈 |

**团队**：1 后端/全栈 + 1 前端 + 0.5 QA；MVP 2-3 个月。

---

## 11. 不要做

- 多租户 SaaS、RBAC、计费、配额；
- 中心调度/Agent/消息队列；
- 平台内用例审批/评论/评审；
- 明文密钥进项目文件/浏览器；
- 把本仓库路径/表名硬编码进客户端；
- v1 就做 TDM 虚拟克隆/CDC；
- 为“桌面”而桌面（先本地 Web，必要时加壳）。

---

## 12. 一页纸

- **形态**：本地 Web + CLI core；可选桌面壳；不做平台。
- **安装**：`pipx install autotest-client`；`autotest-client init`；`doctor`；`ui`。
- **复用**：项目模板 + 适配器 + `schema_version` + 内部 PyPI/Docker。
- **用例**：Git 为事实来源；客户端编辑/校验/提交 PR；reviewer/committer 在 Git 合并。
- **数据**：每周脱敏子集 → 测试库 → manifest；只读 baseline + 可写 sandbox。
- **执行**：本地命令或 CI dispatch；不建调度服务。
- **安全**：127.0.0.1 + token；密钥走 keychain/env；PII 不落前端。
- **目标**：新团队 30 分钟接入；两个团队先跑通，再谈平台。
