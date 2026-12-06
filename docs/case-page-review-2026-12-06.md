# 用例管理页审视意见

- 日期：2026-12-06
- 范围：`desktop/src/features/cases`（用例管理页前端）与 `engine/tests`（真实用例资产）
- 对照：`docs/git-backed-case-management.md`（用例管理设计）、`engine/pyproject.toml` 的 pytest 配置、`engine/tests/conftest.py`、`engine/tests/api/test_example.py`、`engine/environments/*.yaml`
- 结论先行：**页面骨架（页头 / 模块树 / 表格 / 详情 / 运行条 / AI 面板）可以保留，但它描述的用例库和仓库里的真实用例资产不是同一批东西。**
  - 当前页面：128 个 `.case.yaml` 结构化用例，7 个虚构模块目录，4 个负责人，Git PR + 数据需求 + 三段校验。
  - 真实仓库：**532 个 pytest 用例**分布在 42 个 `test_*.py` 里，**0 个 `.case.yaml`**，只有 `api / e2e / unit` 三个目录，**没有任何负责人、PR、数据需求元数据**。
  - 与「测试数据」页的对比更刺眼：数据页的 4 文件 / 9 group / 19 行是从真实 YAML 数出来的，用例页的 128 是写死的。**两页真实度不一致，用户会先相信用例页，然后被误导。**

---

## 1. 真实用例资产长什么样

### 1.1 规模

`engine/.venv/Scripts/python -m pytest --collect-only -q` 的实测结果：

| 目录 | 文件数 | 收集用例数 | 说明 |
|---|---:|---:|---|
| `tests/api` | 2 | 40 | `test_example.py` 17、`test_api_client_offline.py` 23 |
| `tests/e2e` | 1 | 3 | `test_baidu_search.py` |
| `tests/unit` | 39 | 489 | 框架自测（logger / config / db / cache / page / screenshot …） |
| **合计** | **42** | **532** | 另有 3 个 `conftest.py` 提供 14 个 fixture |

一次实际运行（`pytest tests/unit tests/api -q`，7.5s）：

```
1 failed, 489 passed, 39 skipped
```

跳过原因只有两类，且都是**环境前置条件**，不是用例失败：

| 原因 | 数量 |
|---|---:|
| 无法启动浏览器（未安装或无可用通道） | 22 |
| 未配置真实 API 环境（`api_base_url` 仍是 example.com 模板） | 17 |

唯一失败的是 `tests/unit/test_allure_attachment.py::test_attach_file_rejects_path_outside_project_root`：它没有固定 `allure_attachment.PROJECT_ROOT`（同文件另外两条用例都 `monkeypatch` 了），断言依赖 `tmp_path` 落在项目根**之外**；当 `tempfile.gettempdir()` 回落到项目内时必然失败。**这是用例自身的环境依赖，不是产品缺陷**，但它恰好说明「用例可靠性」是这类页面必须表达的一个维度。

### 1.2 元数据现状（这才是页面的数据源）

| 维度 | 真实情况 | 覆盖 |
|---|---|---|
| 模块层级 | 只有 `api / e2e / unit` 三个一级目录，无二级子目录 | 42 个文件 |
| 用例来源 | 全部是 `test_*.py` 代码用例；`.case.yaml` 数量为 **0** | 532 / 532 |
| pytest marker | 全仓库只用到 `api`（1 处）、`e2e` + `network` + `smoke`（1 处）；`unit` 下 **0 个 marker** | 20 / 532 |
| 已注册 marker | `yaml_data`、`env`、`api`、`smoke`、`regression`、`e2e`、`network`、`db`、`allure_label`（`pyproject.toml:101-110`） | — |
| Allure 元数据 | 只有 `api/test_example.py` 用了 `feature/story/title/step`，8 个 `feature` 全是「用户管理」 | 17 / 532 |
| 数据绑定 | `@pytest.mark.yaml_data` 3 处，指向 `api_user_cases.yaml` 的 `create_user / get_user / update_user` | 8 / 532（3 处 marker 展开 8 条） |
| 负责人 | 无 `CODEOWNERS`，无 `CASE_META`，无 `requirements.yaml` | 0 / 532 |
| 跳过条件 | 模块级 `skipif`（API 环境、视觉依赖）+ `env` marker + fixture 内 `pytest.skip`（浏览器、网络、站点风控） | 39 个确定性跳过 |

### 1.3 页面声称的事实

| 页面里的字段 | 值 | 代码位置 |
|---|---|---|
| 用例总数 | **128**（已合并 112 / 待提交 7 / 校验失败 3 / 草稿 4） | `data/demo-cases.ts:7-13` |
| 模块目录 | `tests/api/user`、`tests/api/order`、`tests/api/tenant`、`tests/api/report`、`tests/api/file`、`tests/e2e/auth`、`tests/e2e/order` | `data/demo-cases.ts:15-52`、`data/case-meta.ts:54-62` |
| 用例文件 | `tests/api/user/create_user.case.yaml` … 全是 `.case.yaml` | `data/demo-cases.ts:67` 等 |
| 负责人 | 张倩 / 李明 / 王蕊 / 陈浩 | `data/case-meta.ts:80-91` |
| 类型 | Smoke / Regression / Security / Performance | `data/case-meta.ts:28-33` |
| 运行时 | API / E2E / PERF | `data/case-meta.ts:22-26` |
| 环境 | `beta · 测试环境` / `staging · 预发布` | `data/case-meta.ts:93-96` |
| 数据需求 | `user@3` / `account@2` / `order@5`，binding `case_created`、cleanup `api_delete` | `data/demo-cases.ts:70-77` |

**这 8 行里没有一行能在仓库里找到对应物。**

---

## 2. 问题与不足

### P0-1 规模失真，最大的资产完全缺失（致命）

页面 128，真实 532。更严重的是 `tests/unit` 的 **489 条用例（92%）在页面上不存在**——那是框架自测，恰恰是最应该被看见、最容易回归的部分。

因此左侧导航「用例管理 128」是一个假数字（`components/app-sidebar.tsx:170-173`）。用户打开应用看到的第一个数字就是错的。

### P0-2 模块树是编的，且三处硬编码（致命）

- 树的两个分组、七个叶子目录全部写死在 `MODULE_GROUPS`（`data/demo-cases.ts:35-52`），计数写死在 `MODULE_COUNTS`（`:15-23`）；新建用例的目录下拉同样写死在 `DIRECTORY_OPTIONS`（`data/case-meta.ts:54-62`）。
- 树头徽标写着 `tests/`，全部用例的 tooltip 是 `tests/**/*.case.yaml`（`components/case-module-tree.tsx:106,125`）——仓库里 `.case.yaml` 是 0 个。
- `moduleOf()` 用 `path.split("/").slice(0, -1)` 推断目录（`lib/case-filters.ts:10-12`），但真实路径里还有 `class`（如 `TestCreateUser`）这一层，页面完全没有「类」的概念。而 pytest nodeid 的稳定三级结构就是 `file::class::function`，其中 class 才是 `allure.story` 的天然载体。

设计文档明确写了「客户端模块树由所有用例的目录前缀聚合而成，不建独立 `module` 表；空目录不显示」（`git-backed-case-management.md:108`）。当前实现与之相反：**树是常量，不是聚合结果**。

### P0-3 「状态」把 Git 生命周期、校验结果、运行结果三件事混成一个枚举

`CaseStatus = merged | review | failed | draft`（`types.ts:3`），而 `failed` 实际表示「数据需求未发布」（`lib/case-factory.ts:245-247`）。

真实世界里这三件事是正交的：

| 维度 | 真实来源 | 可能取值 |
|---|---|---|
| 变更生命周期 | Git / PR | 已合并 / 待评审 / 草稿 / 未提交 |
| 静态可用性 | 收集期可跑 | 可执行 / 缺 fixture / 缺 YAML group / 被 `restrictions` 禁止 |
| 最近运行 | pytest 结果 | 通过 / 失败 / 跳过（原因）/ 错误 / 未运行 |

现在 `failed` 同时被用来表示「校验失败」和「数据缺失」和「不可运行」（`case-factory.ts:105-121`）。结果：**1 条真实失败的用例在这个模型里无处安放**，而 `已合并 112` 这种数字在仓库里根本没有来源。

### P0-4 类型 / 标签 / 运行时是自造枚举，且有一个会直接炸

- `Security`、`Performance`（`case-meta.ts:28-33`）在 `pyproject.toml` 的 `markers` 里**没有注册**。而 pytest 跑的是 `--strict-markers`（`:115`），新建一条 `type=security` 的用例如果真写成 `@pytest.mark.security`，**整套用例收集直接报错**。
- 反过来，真实存在且有价值的 `network`、`db`、`env` 三个 marker 在 UI 里没有位置。
- `PERF` 运行时（`case-meta.ts:22-26`）在全仓库找不到任何性能用例；真实缺的是 `unit`。
- `unit` 下 489 条用例 **0 个 marker**，所以「类型」列在 92% 的行上是空的——这不是 UI 问题，是仓库欠了元数据，但页面必须显示「无元数据」这种状态，而不是留白。

### P0-5 负责人没有数据源

`OWNER_OPTIONS`（`case-meta.ts:80-91`）是四个虚构人名。仓库里既没有 `CODEOWNERS`，也没有 `CASE_META`，也没有 `allure.label(owner)`。真实能拿到的只有 `git blame` / `git log --format=%an`。

于是「按负责人筛选」是个纯装饰功能；新建用例的负责人永远落回 `OWNER_OPTIONS[0]`（`case-factory.ts:12,216`）。

### P0-6 数据需求模型与真实 `yaml_data` 冲突，且和测试数据页是两套模型（致命）

| | 用例管理页 | 测试数据页 | 真实 |
|---|---|---|---|
| 绑定单位 | `DataRequirement {name, meta, state, binding, cleanup}` | `TestBinding {testFile, className, testName, markerLine, params, fixtures, unusedFields}` | `@pytest.mark.yaml_data(file, group)` → `TestBinding` |
| 数量 | 10 条演示用例全部有绑定（共 11 条需求） | 9 个 group 里 3 个有绑定 | 3 处，全在 `api/test_example.py:102,160,181` |

同一个「用例 ↔ 数据」关系，两个页面用两个类型描述：数据页那套是照真实代码解析出来的，用例页那套（`dataset_version user@3`、`binding case_created`、`cleanup api_delete`）来自设计文档的**未来**格式 `data_requirements`（`git-backed-case-management.md:145-151`），仓库里一行都没有。

**结论：用例页的「数据」tab 和数据页的「引用测试」互相点不通、也互相对不上。**

### P0-7 环境选项与真实的 `engine/environments` 冲突

`ENV_OPTIONS = beta · 测试环境 / staging · 预发布`（`case-meta.ts:93-96`），但真实环境是 `base / beta / alpha / prod`，**没有 staging**，`prod` 还有 `restrictions.allow_ui_tests: false`（`environments/prod.yaml:13-15`）。

这正是 12-06 给测试数据页修过的同一个问题：数据页已经改成 `beta / alpha / prod` 并实现了 `prod` 只读与「禁止 UI 自动化」提示，**用例页还停在旧口径**。两个页面并排看会直接自相矛盾。

另外环境只出现在批量执行对话框里；单条「运行」直接吃 `DEFAULT_BATCH_OPTIONS`（`case-management-page.tsx:456-459`），**单跑一条用例根本没有选择环境的机会**，而 `--env` 恰恰会改变跳过判定甚至让收集失败（`conftest.py:192-213`）。

### P0-8 「运行」是纯函数，不是运行

`demoRunOutcome()`（`lib/case-factory.ts:114-121`）根据「数据需求未发布 → 失败，否则通过」返回字符串，`useCaseRunner` 只是用定时器把它演成进度条；耗时用 `hashName()` 编（`:182-185`）。

真实运行需要的是：`pytest <nodeid> --env <env> -m <marker> -k <expr> -n <并发> --lf`，读 `--alluredir` 的结果，再把 `run_id / git_commit / env` 落到运行记录。现在页面上「运行条」的通过/失败/耗时/run_id **全部不可信**，而它看起来完全可信——这比空白更危险。

### P1-1 四个主入口是 toast

| 入口 | 现状 |
|---|---|
| 分页「下一页」 | `第 2 页（原型仅展示第 1 页）`（`case-management-page.tsx:779-781`） |
| 导出 | `导出 N 个用例为 YAML`（`:775-777`） |
| 导入 | `选择 YAML / OpenAPI / Postman 文件导入（原型）`（`:713-715`） |
| 编辑器 | `正在打开 xxx 的用例编辑器…`（`:863-865`、`:538`） |

10 条演示数据配 128 的总数，页脚却是 `1–10 / 128`——**表格永远只有一页，分页控件永远无法工作**。

### P1-2 tab 计数与行数自相矛盾

`已合并 112`，但演示数据里 `merged` 只有 6 条。点这个 tab 会看到 6 行 + 页脚 `1–6 / 112`。

计数应该 `= 该 tab 过滤后的行数`，这是列表页最基本的自洽要求。`rangeLabel()`（`lib/case-filters.ts:128-144`）在这件事上已经做了很细的兜底，但源头 `CASE_TOTALS` 是编的，兜不住。

### P1-3 列信息密度错位

- **`更新/运行` 合并成一列**（`components/case-table.tsx:220`），两件不相干的事共用一个排序键；`SortKey` 只有 `updated | name | status`（`types.ts:12`），无法按「最近运行失败」「耗时」排序。
- **缺最该有的三列**：最近运行结果（含跳过原因）、`nodeid`/文件行号（定位）、数据绑定（`file#group`）。
- `用例 ID`、`模块`、`运行时` 三列在真实数据里高度冗余：`id` 就是 nodeid 的末段，`模块` 已经在左侧树里选中，`运行时` 等价于一级目录。

### P1-4 详情「源码」渲染的是拼出来的 YAML

`buildYamlSource()`（`lib/yaml-source.ts`）把 `CaseItem` 的字段反向拼成一段 `*.case.yaml`（`schema_version / steps / data_requirements`）。对 532 条真实用例里的任意一条，**这段"源码"在磁盘上都不存在**，用户复制走也跑不起来。

真实的「源码」应该是那个 `.py` 文件的高亮 + 定位到 `def test_xxx` 行；`allure.title`/docstring 才是「概览」的正文。

### P1-5 校验三件套是假的

`CHECK_NAMES = ["Schema", "Compile", "Data"]`（`components/case-detail-sheet.tsx:53`）、`checks: ["Schema","Compile","Data"]`、模板里还有 `"Assertion"` / `"Selector"`（`lib/case-factory.ts:139,158,177`）——五个名字，零个实现。

而真实可校验、且会真的挡住运行的项目恰好都现成：

1. marker 是否注册（`--strict-markers`）；
2. `yaml_data` 引用的 file / group 是否存在、字段是否与函数参数名匹配（`conftest.py:288-398`）；
3. 跳过条件是否成立（`skipif` / `env` / `restrictions`）；
4. 是否缺 `allure.title`（缺了报告里只有函数名）；
5. 是否依赖浏览器 / 网络 / 数据库 / 视觉栈（决定这条用例在本机能不能跑）。

### P1-6 搜索维度不对

`applyCaseFilters()` 搜 `name / id / path / owner / runtime / types / tags`（`lib/case-filters.ts:54-70`），**不搜 `desc`、不搜 `nodeid`、不搜 `allure.feature/story`**。

真实场景里测试同学是先想到「用户管理 → 创建用户」再找用例的，`allure.feature="用户管理"` / `story="创建用户"` 就是现成的两级标签，却被丢掉了。

### P1-7 缺「不可运行」的原因表达

39 条确定性跳过（22 条浏览器缺失、17 条 API 未配置）是这个仓库**当天的真实状态**。页面没有任何位置表达「这条为什么跑不了」：`blocked` 只用来表示「数据未发布」（`data/demo-cases.ts:246-251`），而这 39 条一条都不属于这种情况。

### P2 视觉 / 交互细节

- 模块树 `title` 与徽标写 `tests/**/*.case.yaml`、`tests/`（`case-module-tree.tsx:106,125`）——应显示真实根路径。
- 树只支持两级（`aria-level={1,2}`），真实目录 + 文件 + 类是三级。
- 「新建用例」的模板预览写死 API/E2E 两种（`TEMPLATE_SPECS`），没有「单元测试」模板。
- AI 面板的回答基于 `CASE_IDS` 演示用例（`data/ai-content.ts`），问「unit 里有多少用例」会答错。
- 状态栏 `环境 beta`（`components/app-status-bar.tsx`）与页面内 `ENV_OPTIONS` 是两套来源，且都不来自 `settings.env`。

---

## 3. 建议的目标信息架构

### 3.1 实体：一行 = 一个 pytest nodeid

```text
tests/unit/test_cache_utils.py::TestTTLCache::test_expired_entry_removed
  ├─ title        allure.title / docstring 首行
  ├─ file         tests/unit/test_cache_utils.py:120
  ├─ markers      []（无）→ 显示「无元数据」
  ├─ data         —（无 yaml_data）
  ├─ owner        git blame 最近一次改动者（无 CODEOWNERS 时的兜底）
  ├─ lifecycle    已合并（默认分支）/ 待评审（有 PR）/ 草稿（本地）
  └─ lastRun      passed · 0.02s · 2026-12-06 13:30
```

`case_id` 用 nodeid 的稳定部分（`file::class::function`），文件路径可变、`case_id` 不变——与设计文档 §10「用例 ID ≠ 文件路径」一致。

### 3.2 左侧树：真实目录聚合，三级

`全部用例(532)` → `api(40) / e2e(3) / unit(489)` → `文件(39)` → `类(TestXxx)`，节点右侧显示收集数。**从 `--collect-only` 的结果聚合，不写常量。**

### 3.3 状态 tab：按「能不能跑 / 跑成什么样」

`全部 / 可执行 / 将跳过(39) / 最近失败(1) / 无元数据(489) / 未运行`

——每一个都能从真实数据算出来。「已合并 / 待评审 / 草稿」是 Git 维度，应该在标签页之外作为**筛选**存在，且在没有 Git 连接时明确显示「Git 未连接」。

### 3.4 列（7 列，删掉 3 列冗余）

| 列 | 内容 | 来源 |
|---|---|---|
| 用例 | `allure.title`（缺则函数名）+ 所在一级目录 | collect |
| 文件:行 | `test_cache_utils.py:120`（tooltip 全 nodeid） | collect |
| 标记 | `smoke` / `e2e` / `network` … chips；无则「—」 | markers |
| 数据 | `api_user_cases.yaml#create_user` → 跳测试数据页 | yaml_data |
| 最近运行 | `通过 0.02s` / `跳过 · 浏览器不可用` / `失败` | run 记录 |
| 负责人 | `git blame` 作者 + 相对时间 | git |
| 操作 | 运行 / 看源码 / 复制 nodeid | — |

### 3.5 详情

- **概览**：title、nodeid、marker、allure feature/story/severity、跳过条件（`skipif` 表达式原文）、所属 fixture。
- **源码**：真实 `.py` 高亮，定位到 `def` 行；只读。
- **数据**：`yaml_data` 的 file/group → 直接跳「测试数据」页对应 group（两个页面共用一套 `TestBinding`）。
- **历史**：`git log --follow` 该文件；PR 存在时显示 PR 状态。
- **运行**：最近 N 次结果、耗时趋势、allure 报告链接。

### 3.6 运行：真跑 pytest

```
pytest <nodeids...> --env <beta|alpha|prod> [-m <expr>] [-k <expr>] [-n <并发>] [--lf]
```

- 环境选项来自 `engine/environments/*.yaml`（`base` 不作为运行目标），`prod` 需提示 `allow_ui_tests: false`；
- 并发 = `pytest-xdist` 的 `-n`；失败即停 = `-x`；
- 结果读 `--alluredir` 的 JSON，把 `run_id / git_commit / env / seed` 写进运行记录；
- 「运行」按钮在一批 nodeid 上等价于「用 `-m` 选中它们」，比逐个跑更快。

---

## 4. 分阶段落地

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P0 只读索引** | sidecar 跑 `pytest --collect-only -q --json` 输出 nodeid/title/markers/file;line；前端替换 `createDemoState()`；左侧导航计数改为 532 | 页面能查到真实用例、能按 unit 过滤 |
| **P0 真实树 + 状态** | 树改为按目录/文件/类聚合；tab 改为 全部/可执行/将跳过/最近失败/无元数据；删掉编造的 `CASE_TOTALS` | 计数与行数恒等 |
| **P0 环境与标记对齐** | `ENV_OPTIONS` → `beta/alpha/prod`；`CaseType` → 已注册 marker 集合（`smoke/regression/api/e2e/network/db/env`）；删除 `security/performance/PERF` | 与 `pyproject.toml` 的 `markers` 一一对应 |
| **P1 真实运行** | 「运行」调 sidecar 起 pytest，事件流驱动运行条；结果写运行记录 | 单条/批量运行可复现，跳过原因可见 |
| **P1 源码与数据** | 详情「源码」渲染真实 `.py`；「数据」跳转数据页 group | 两个页面的用例↔数据关系一致 |
| **P1 元数据补齐** | 为 `unit` 补 marker + `allure.title`；`CASE_META` 或 `requirements.yaml` 落一版 | 「无元数据」tab 收敛到 0 |
| **P2 Git 维度** | `git log --follow` / blame / PR 状态接入 | 「更新 / 负责人」不再靠猜 |

---

## 5. 给测试同学的 5 个下一步

1. **`unit/` 补 marker**：489 条用例零标记，`-m` 完全选不动它们。至少给 `db` / `network` / `smoke` 三类打上，`-m "not network and not db"` 才有可能作为本地默认。
2. **删掉或实现 `security` / `performance`**：这两个类型现在只在 UI 里存在；`--strict-markers` 下真的写出来会炸收集。要么注册 marker 并补用例，要么从 UI 移除。
3. **统一「负责人」来源**：加 `CODEOWNERS`（按目录）比每条例用写 `owner` 便宜得多；没有它就只能在页面显示 git blame 作者。
4. **修 `test_allure_attachment.py:21` 的环境依赖**：同文件另外两条都 `monkeypatch` 了 `PROJECT_ROOT`，这条没有，导致结果随 `tempdir` 位置翻转——这是典型的「本机能过 CI 也过、换台机器就红」。
5. **合并 `test_db_helper.py` / `test_db_helper_p2.py`**：按体积拆文件而不是按领域拆，会让「模块 = 目录」的树天然长出 `p2` 这种噪声节点；顺带把 `test_e2e_conftest` / `test_fixture_scopes` 这类「测测试框架」的用例单独归到 `unit/meta/`。

---

## 6. 一句话总结

**改造前这个页面是一份很漂亮的原型稿，但它描述的是一个不存在的用例库。**

最小可信版本只需要三件事：数字从 `--collect-only` 来、树从目录聚合来、状态从「能不能跑 / 跑成什么样」来。做完这三件，128 会变成 532，`tests/api/user/create_user.case.yaml` 会变成 `tests/unit/test_cache_utils.py::TestTTLCache::test_expired_entry_removed`，页面才第一次真正「属于」这个仓库。

---

## 7. 落地记录（2026-12-06）

第 3、4 节的 P0 与「源码 / 数据跳转」已落地，页面现在读的是真实索引。

### 7.1 索引怎么来

新增 `engine/scripts/export_case_index.py`：收集期抓 `pytest --collect-only` 的 item，把
nodeid、文件行号、装饰器、def 块、docstring、marker、allure 标签、静态 skipif、`yaml_data`
绑定、fixture 一次性导出成 `desktop/src/features/cases/data/case-index.ts`。可选 `--run`
再执行一遍套件（默认 `tests/unit tests/api`），把 junit 结果合并成每条例的 `lastRun`。

```powershell
cd engine
.venv\Scripts\python scripts\export_case_index.py --run
# cases=532 files=42 static_skip=17 observed_skip=17 failed=0 lastRun=529
```

两个必须知道的实现细节（都写进了脚本注释）：

- `item.location[0]` 在本仓库返回 `..\tests\api\...`，只有 `item.path` 相对 `engine/` 才可靠；
- `item.location[1]` 指向**装饰器**首行而不是 `def`，所以要向下扫描出 def 块（多行签名读到 `:` 为止）；
- 运行子进程必须把 `TEMP/TMP/TMPDIR` 指到仓库外：`utils.allure_attachment` 只允许项目根内的附件路径，
  且 Playwright 的临时 profile 落在仓库内会让浏览器启动失败、整批用例被 skip（这也是之前"39 skipped"的来源）；
- 不要给 pytest 传 `--env`：`tests/unit/test_config.py` 有一条断言 `--env` 默认为 None，传了就会红。

### 7.2 页面结构（对照第 3 节）

| 区域 | 落地 |
|---|---|
| 计数 | 侧栏 532；页头「索引快照 · 12-06 13:50」，Popover 里给用例数/文件数/环境/pytest 版本/生成命令 + 复制 |
| 树 | `全部用例 532 → api 40 / e2e 3 / unit 489 → 42 个文件`，全部由索引聚合，无硬编码目录 |
| tab | 全部 532 / 可执行 515 / 跳过 17 / 最近失败 0 / 无元数据 512；每个 tab 独立计数，行数与计数恒等 |
| 列 | 用例（allure 标题，退化时去 `test_`）/ 文件:行 / 标记 / 数据 / 最近运行 / 操作 |
| 分页 | 每页 100，页脚 `1–100 / 532 第 1 / 6 页`，上一页/下一页真实可用 |
| 详情 | 概览（定位 / 数据绑定 / 跳过条件 / 标记 / allure 标签 / fixture）、源码（装饰器 + 完整 def 块，真实行号）、数据、运行 |
| 跨页 | 数据 tab 的「在测试数据中查看」直接定位到数据页的 `file#group`（数据页新增 `focus` prop） |
| AI 面板 | 种子与回答改由索引统计生成（532 / 42 / 515 / 17 / 512），不再出现演示数 |

### 7.3 删掉的东西（都是没有数据支撑的入口）

| 删除 | 原因 |
|---|---|
| `data/demo-cases.ts`、`data/case-meta.ts` | 128 条演示用例与 7 个虚构目录 |
| `lib/case-factory.ts`、`components/new-case-dialog.tsx` | 新建用例需要写文件/开 PR，当前无 sidecar，只能生成内存草稿 |
| `components/batch-run-dialog.tsx`、`components/case-run-strip.tsx`、`hooks/use-case-runner.ts`、`lib/yaml-source.ts` | 模拟运行状态机与"拼出来的 YAML 源码" |
| 负责人列 / 负责人筛选 | 无 CODEOWNERS、`engine/` 未纳入 Git，没有任何数据源 |
| 分支切换、导入、同步索引 | 无 Git 连接，点击只能是 toast |
| 「历史」tab | 同上 |

「运行」改为**复制 pytest 命令**（`cd engine` + `.venv\Scripts\python -m pytest "<nodeid>"`），批量选择时按
条数降级为文件或目录，保证粘进终端就能跑。

### 7.4 与建议的偏差（有意为之）

1. **树停在「文件」层，没有「类」层**：42 个文件里只有 7 个有 `TestXxx` 类，单子节点是噪声；类名放进了表格 tooltip、搜索与详情。
2. **跳过 = 静态 skipif ∪ 上次运行 skipped**：只有 17 条能被静态判定（API 环境），浏览器/网络类跳过来自 fixture，必须靠运行结果才看得见。
3. **「无元数据」= 无 marker 且无 feature/story**：512 条（不只是 unit 的 489，还有 `test_api_client_offline.py` 的 23 条）。这是仓库元数据缺口，不是页面缺陷。
4. **仍然没有真实执行**：`lastRun` 是"生成索引时那一次"的快照，页头与详情都明确标注；接入 sidecar 后把 `lastRun` 换成事件流即可，其余结构不用改。

### 7.5 现在的数字怎么读

| 指标 | 值 | 含义 |
|---|---:|---|
| 用例 | 532 | 收集期展开后的 nodeid 数（含参数化） |
| 可执行 | 515 | 没有静态 skipif、上次也没跳过 |
| 跳过 | 17 | 全部是 `api_base_url` 仍是 example.com |
| 最近失败 | 0 | 本机浏览器可用、TEMP 修正后是干净的 |
| 无元数据 | 512 | 无 marker、无 feature/story |
| 数据绑定 | 8 | 3 个 `yaml_data` group 展开的 8 条 |

> 若在浏览器没装好的机器上重新生成，unit 里依赖浏览器的用例会变成 skip，计数随之变化 —— 这正是快照要表达的信息。

### 7.6 代码位置

```text
engine/scripts/export_case_index.py     收集 + 运行 + 生成索引
desktop/src/features/cases/
  data/case-index.ts                    生成文件（532 行，勿手改）
  data/case-labels.ts                   marker / suite / tab / skip 文案与色调
  data/case-ai.ts                       AI 面板的事实与回答
  lib/case-health.ts                    可执行性、跳过归因、格式化、createCaseIndex()
  lib/case-filters.ts                   tab 计数、过滤、排序、树聚合
  lib/case-command.ts                   pytest 命令构造
  components/case-*.tsx                 页头 / 工具栏 / 树 / 表格 / 详情 / 徽标 / AI
  case-management-page.tsx              页面状态编排
```

---

## 8. 后续（2026-12-06）

Git 维度已接入：用例列表/详情现在显示文件级 Git 状态、筛选、历史与绑定数据的 Git 状态。原文「无 Git 连接 / 删除负责人列」的结论以本日后半段为准，详见 [git-status-and-case-ux-2026-12-06.md](git-status-and-case-ux-2026-12-06.md)。

业务视角的后续审视（2026-12-06）：[case-management-review-2026-12-06-business.md](case-management-review-2026-12-06-business.md) —— 讨论真实数据是否足以支撑“用例管理”，以及业务分层、执行闭环、列与详情的呈现问题。

