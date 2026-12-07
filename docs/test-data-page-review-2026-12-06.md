# 测试数据页审视意见

- 日期：2026-12-06
- 范围：`desktop/src/features/catalog`（测试数据页前端）与 `engine/test_data/test_cases/*.yaml`（真实数据）
- 对照：`engine/tests/conftest.py` 的 `yaml_data` 参数化、`engine/src/data/yaml_cases_loader.py`、`engine/tests/api/test_example.py`、`engine/environments/*.yaml`
- 结论先行：**当前「数据目录」页的视觉骨架可以保留，但数据模型与业务语义不对应，不能直接当作 YAML 测试数据的管理入口。** 它描述的是「数据库数据集目录」（表、PII、清理策略、基线漂移），而仓库里真实存在的是「按 pytest 函数分组的 YAML 参数数据」。

---

## 1. 真实数据长什么样

当前 `engine/test_data/test_cases` 只有 4 个 YAML、9 个 group、19 条参数数据：

| 文件 | group | 形态 | 条数 | 字段 | 是否绑定测试 |
|---|---|---|---:|---|---|
| `api_user_cases.yaml` | `create_user` | list | 3 | desc, request_data, expected_status, expected_fields, expected_field_contains, expected_field_exists, schema_validation | ✅ `test_example.py:102` |
| `api_user_cases.yaml` | `get_user` | list | 2 | desc, user_id, expected_status, expected_fields | ✅ `test_example.py:160` |
| `api_user_cases.yaml` | `update_user` | list | 3 | desc, user_id, update_data, expected_status, expected_fields | ✅ `test_example.py:181` |
| `login/login_cases.yaml` | `valid_login` | **mapping** | 1 | id, username, password, expected | ❌ 未找到引用 |
| `login/login_cases.yaml` | `invalid_cases` | list | 2 | id, username, password, expected | ❌ 未找到引用 |
| `login/login_page.yaml` | `login_page_case` | list | 2 | username, password, expected_error | ❌ 未找到引用 |
| `login/login_page.yaml` | `llm_model_case` | list | 2 | input_text, expected_entities, expected_relations, model | ❌ 未找到引用 |
| `login/login_page.yaml` | `llm_model` | **mapping** | 1 | input_text, expected_entities, expected_relations, model | ❌ 未找到引用 |
| `test_cases.yaml` | `user_tests` | list | 3 | id, username, password, expected_result | ❌ 未找到引用 |

结构性事实：

- 加载入口是 `@pytest.mark.yaml_data(file=..., group=...)`，参数名必须和测试函数参数名完全一致（`engine/tests/conftest.py:295`、`:363`）。
- 同一 group 内字段集合必须一致，缺字段直接 usage error（`conftest.py:363-369`）。
- group 的值允许是 dict 或 list，dict 会被归一成单条（`conftest.py:343`）。
- 重复键会被拒绝（`yaml_cases_loader.py:16-75`），空 group / 超过 10MB 会被拒绝（`:93-94`），路径必须位于 `TEST_DATA_DIR` 内（`conftest.py:273-285`）。
- 4 个文件里只有 `api_user_cases.yaml` 的 3 个 group 被测试引用；另外 3 个文件、6 个 group、11 条数据目前是「孤儿数据」。

---

## 2. 当前页面为什么不满足业务

### 2.1 实体错位（P0）

页面的一条记录是 `Dataset`：`table`、`class`、`cleanup`、`ttl`、`isolation`、`baselineMode`、`pii`、`owner`、`envs`……（`desktop/src/features/catalog/types.ts:51-73`）。

真实数据的一条记录应是「某个 YAML 文件里的一个 group / 一行参数」。它没有表名、没有清理策略、没有 TTL、也没有 baseline。页面上的 `users`、`sys_dict`、`inventory`、`s3://...` 全部是演示数据，仓库里没有 `catalog.yaml`，`engine/test_data` 下只有 `test_cases/` 和 `visual/`。

后果：测试同学打开页面找不到自己刚加的 YAML；即使找到了，字段也对不上。

### 2.2 环境与版本错位（P0）

- 页面里每个数据集有 `beta` / `staging` 两套版本、基线日期与漂移状态（`types.ts:29-36`、`data/catalog-meta.ts:14-21`）。
- 真实 YAML 是环境无关的；环境是运行期配置，来自 `engine/environments/{base,beta,alpha,prod}.yaml`，没有 `staging`。
- YAML 没有 `version` 字段，版本事实源是 Git commit；「基线漂移」无法从这些文件推导。

本次 UI 已按需求加了「全部」环境，并把它实现为**只读聚合**（版本取最高、状态取最差；聚合态禁止发布基线）。这只是 UI 兜底，不代表数据模型成立。

### 2.3 状态与校验错位（P0）

页面的 `ready / drift / pending` 是编造的。YAML 真正能校验的是：

1. YAML 语法、重复键、空 group、10MB 上限；
2. 同组字段集合是否一致；
3. group 是否被某个 `@pytest.mark.yaml_data` 引用；
4. YAML 字段是否覆盖测试函数参数（缺参数会在收集期报错）；
5. 凭据是否明文写在 YAML；
6. `desc` / `id` 是否缺失，导致 pytest case id 退化为 `group_idx`。

这些才是测试同学每天关心的「数据是否可用」，页面目前一个都没有。

### 2.4 交互错位（P1）

- 「新建数据集」生成的是 `catalog.yaml` 草稿（`catalog-page.tsx` 的 `createDataset`），真实操作应该是「在某个 YAML 里新增 group / 参数行」。
- 「复制契约」复制的是 `catalog.yaml#id`，真实应复制 YAML 片段或 `file#group`。
- 「使用 / 引用用例」应关联到 pytest 测试函数，而不是演示用例 id。
- 左侧树按「用户与权限 / 订单与支付 / 商品与库存 / 配置与字典 / 文件与工件」分组，真实文件却是 `api_user_cases / login_cases / login_page / test_cases`，分组维度对不上。

### 2.5 数据本身的质量风险（P1，需要测试确认）

- **明文口令**：`login/login_cases.yaml:3,10,14`、`test_cases.yaml:4,8,12`、`login/login_page.yaml:3,7`。即使当前是演示值，也建议改成 secret 引用，避免把「演示写法」带进真实数据。
- **断言字段命名不统一**：`expected`、`expected_status`、`expected_error`、`expected_result`、`expected_entities/relations` 各写各的；页面无法用统一列表达。
- **元数据不统一**：`desc` 只有 `api_user_cases` 有；`id` 只有 `login_cases` / `test_cases` 有；pytest id 会因此退化。
- **PII**：`api_user_cases.yaml` 里有 email、用户名等真实格式数据，但页面没有标记，也没有脱敏预览。
- **孤儿数据**：6 个 group 没有任何测试引用，删还是补测试需要业务决策；页面应能直接筛出「未绑定」。
- **单条 mapping**：`valid_login`、`llm_model` 是 dict 而非 list，加载器支持，但 UI 若只按 list 渲染会显示 0 条。

---

## 3. 建议的「测试数据」v2 信息架构

保留现有页面骨架（标题栏 / 左导航 / 状态栏 / 左侧树 / 表格 / 详情 Sheet / AI 面板），替换数据模型：

### 3.1 实体

```text
YamlFile  test_data/test_cases/api_user_cases.yaml
  └─ Group  create_user           ← 页面一行
       ├─ fields: [desc, request_data, expected_status, ...]
       ├─ rows: 3
       ├─ boundTest: tests/api/test_example.py::TestCreateUserDataDriven
       └─ validation: { syntax: ok, fieldConsistency: ok, bound: ok }
```

一行 = 一个 group；详情里再展开「参数行」表格。group 是 pytest 参数化的最小单位，也是字段契约的边界，比「数据集」更贴近真实使用方式。

### 3.2 列表列

| 列 | 内容 |
|---|---|
| 数据组 | group 名 + 文件内序号 |
| 文件 | `api_user_cases.yaml`（完整相对路径放 tooltip） |
| 形态 / 条数 | list 3 条 / mapping 1 条 |
| 字段 | 字段数与关键字段 chips |
| 绑定测试 | 测试文件::类::函数；未绑定显示「未引用」 |
| 校验 | 语法 / 字段一致性 / 绑定 / 明文凭据 / 缺失 desc |
| 最近更新 | Git 最近提交时间 + 短 commit |
| 操作 | 查看 YAML、复制 `file#group`、查看引用测试 |

### 3.3 状态 tab

`全部 / 已绑定 / 未绑定 / 有校验问题`。
不再用「基线一致 / 有漂移 / 待发布」——这三个状态没有数据来源。

### 3.4 左侧树

`全部数据 → 目录 → 文件（4）`，文件是最后层级，节点右侧显示 group 数；group 在中间列表里选中，不在树里重复出现。与用例模块树保持同一套展开/折叠、键盘导航与计数位置。搜索框按本次需求已从树里移除，搜索统一放在表格工具栏。

### 3.5 详情 Sheet

- 概览：文件路径、group、形态、条数、字段契约、绑定测试、校验结果。
- 数据：参数行表格（只读）。
- 源文件：YAML 高亮 + 复制；口令字段默认遮罩，需显式「显示」。
- 引用：pytest 测试函数 / 类 / marker。
- 历史：Git 提交记录（不是编造的 `versions`）。

### 3.6 新建 / 编辑

- 新建 = 选择文件 + 填 group + 定义字段 + 填 1~n 行，生成 YAML 草稿并跑本地校验（语法、字段一致、与测试函数参数匹配）。
- 编辑 = 修改草稿并走 PR；不在前端直接写 `main`。
- 删除 group 前先提示「仍有 n 个测试引用」或「未绑定」。

### 3.7 环境

环境选择保留，但只影响「运行上下文 / 连接目标」展示，不再伪造每个环境的版本与基线。选项应从 `engine/environments/*.yaml` 读取（当前是 `base / beta / alpha / prod`），并保留「全部」。页面不应出现 `staging`，除非真的新增了该环境配置。

---

## 4. 分阶段落地建议

| 阶段 | 内容 | 产出 |
|---|---|---|
| P0 只读索引 | sidecar 扫描 `test_data/test_cases/*.yaml`，返回 file/group/rows/fields/boundTest/validation；页面替换演示数据 | 测试能查到真实 YAML |
| P0 校验 | 语法、重复键、空组、字段一致、绑定测试、明文凭据、缺失 desc/id | 「有校验问题」tab 可用 |
| P1 安全预览 | YAML 源码脱敏、口令遮罩、复制前确认 | 不再把口令带进聊天/PR |
| P1 变更 | 新建 group / 行编辑 → 草稿 + PR | 替代当前 `catalog.yaml` 草稿 |
| P2 治理 | 孤儿数据报表、字段命名规范、CI lint（`data-contract-lint`） | 数据质量可持续 |

---

## 5. 给测试同学的 5 个下一步

1. **认领孤儿数据**：`login/login_cases.yaml`、`login/login_page.yaml`、`test_cases.yaml` 共 6 个 group 目前没有测试引用，确认是删除、归档还是补测试。
2. **统一断言字段命名**：建议 `expected_status` / `expected_fields` / `expected_error` 三选一按场景固定，group 内不要混用。
3. **补 `desc` / `id`**：让 pytest case id 可读、可定位；页面也应该能对缺失项报警。
4. **口令与 PII 脱敏**：把明文 password 改为 secret 引用；email 等 PII 在页面默认遮罩。
5. **定义 YAML schema 并进 CI**：把 `conftest.py` 的隐式规则（字段一致、参数名匹配、group 非空）固化成可执行的 lint，页面直接展示 lint 结果。

---

## 6. 本次 UI 调整与本文的关系

- 导航与页面标题已改为「测试数据」；「用例」恢复为「用例管理」（已与需求确认）。
- 标题栏、左侧导航、状态栏改为全局共用，切换页面不再变化；标题栏搜索已移除。
- 测试数据树去掉搜索并按用例模块树重做；表格改为单行；用例模块树底部文案已删除。
- 环境增加「全部」，当前实现为只读聚合，发布基线仅允许具体环境。
- 这些调整解决的是「外壳一致性 / 文案 / 布局」；数据模型已按第 3 节单独迭代，见 §7。

---

## 7. v2 落地记录（2026-12-06）

页面已从「数据库数据集目录」改为「YAML 数据组索引」，第 3 节的信息架构基本落地：

### 7.1 实体与结构

- 一行 = 一个 group；左侧树按真实目录渲染，最后层级是 YAML 文件：`全部数据 → 目录 → 文件`，文件节点右侧显示 group 数。
  - group 不作为树节点：文件节点负责过滤范围，具体 group 在中间列表选中，详情与 YAML 源跟随列表选择。
  - 2026-12-06 起 `login_cases.yaml`、`login_page.yaml` 移入 `test_cases/login/`，页面索引与树已同步为 `login/login_cases.yaml`、`login/login_page.yaml`。
- 列表列：数据组（含凭据标记与草稿标记）、文件（相对 `test_cases/` 的路径）、形态 · 条数、绑定测试、校验、来源、更新。`git commit` 与提交说明放在「更新」的 tooltip 里。
- 详情 Sheet：概览 / 参数行 / 源文件 / 引用测试 / 历史。
- 状态 tab：全部 / 已绑定 / 未绑定 / 有校验问题，计数随「来源」过滤。

### 7.2 校验

页面直接给出可操作的数据质量结论：

- 字段一致性（每行字段集合是否等于组内首行）；
- 测试参数覆盖（YAML 字段是否都被测试函数声明，反之有无静默忽略的字段）；
- 明文凭据（递归扫 `password` / `token` 等键，含 `request_data.password` 这类嵌套路径）；
- 缺 `desc` / `id`（pytest case id 会退化）；
- 空 group。

YAML 语法、重复键、10MB 上限仍由加载器负责，页面在「校验」区注明，不重复实现。

以当前快照为例：9 个 group 中 3 个已绑定、6 个未绑定；7 个有告警（5 个明文凭据 + 2 个缺 desc/id）。

### 7.3 多环境 = 数据来源（保留）

保留多环境，但语义改为「数据从哪个库取」，不再伪造每个环境的版本与基线：

- 选项来自 `engine/environments/*.yaml`：`beta` / `alpha` / `prod`，共享的 `base` 不作为运行目标。
- 每个 group 声明 `sources`；切换环境只保留该环境可取数的 group。
  - `get_user`、`valid_login` 含 `prod`（读真实数据）；
  - `create_user` / `update_user` / `llm_model_case` 含 `alpha`；
  - 其余仅 `beta`。
- `prod` 只读且禁止 UI 自动化（`prod.yaml` 的 `restrictions`），页面在切换时提示、在详情里标注、凭据默认遮罩。
- 「全部」是只读聚合：按每个 group 自己的 `sources` 展示，不写回；新增草稿遇到 `prod` 会切回 `beta`，避免把生产写成可写目标。

### 7.4 安全与交互

- 源文件、参数行、YAML 片段默认遮罩凭据与 PII；「显示原文」是按 group 的显式操作。
- 复制 `file#group`、复制 YAML 片段、复制 pytest 引用片段；源文件只读高亮。
- 新增数据组 = 选文件 + group 名 + 字段 + 行数 + 来源，生成草稿（本地状态，未写盘、未提交）。
- 侧栏「测试数据」计数 = 全量 group 数（9），与来源过滤后的列表计数区分：页脚显示「N / 9 个数据组」。

### 7.5 仍是内嵌快照的部分

- YAML group 索引仍是内嵌快照（4 文件 / 9 group / 19 行），接入 sidecar 时替换 `desktop/src/features/catalog/data/test-data-index.ts` 的 `createTestDataIndex()`。
- `updated` / `commit` / `history` 已于 2026-12-06 改为真实 Git 快照（`features/git`），不再使用手写值；快照生成时间显示在页脚与页头 Git chip。
- 编辑 / 删除 group 尚未实现（只有新增草稿）；变更仍应走分支 + PR。
- 校验规则目前在前端计算，后续应由 CI 的 `data-contract-lint` 产出、页面消费。

### 7.6 代码位置

```text
desktop/src/features/catalog/
  types.ts                     DataGroup / DataIssue / TestBinding / DataSourceKey
  data/data-sources.ts         beta / alpha / prod 与环境说明
  data/test-data-index.ts      YAML 快照 + createTestDataIndex()
  data/test-data-ai.ts         AI 面板的种子消息与回答
  data/data-meta.ts            tab / 排序 / 问题类型文案
  lib/data-issues.ts           字段识别、校验、脱敏
  lib/data-filters.ts          来源过滤、tab 计数、树节点
  lib/yaml-source.ts           YAML 片段重建 + 高亮 + pytest 片段
  components/data-*.tsx        页头 / 工具栏 / 树 / 表格 / 详情 / AI / 新建
  catalog-page.tsx             页面状态与交互
  catalog-page.css             样式（含响应式与暗色）
```

---

## 8. 后续（2026-12-06）

Git 维度已接入：测试数据页的假 updated/commit/history 与假分支/假重新扫描已删除，改为文件级 Git 快照；详情历史、引用测试的 Git 状态已接真实数据。详见 [git-status-and-case-ux-2026-12-06.md](git-status-and-case-ux-2026-12-06.md)。

---

## 9. 与用例页对齐的四栏工作区（2026-12-07）

### 9.1 布局

用例管理页改成「模块树 → 源码 → 列表 → 常驻详情」后，测试数据页同步为四栏：

```text
数据文件树 | YAML 源（整个文件/当前组） | 数据组列表 | 数据组详情（概览/参数行/引用测试/Git）
```

- 文件树可拖宽、可收起为 30px 竖条；源列与导航列、列表与详情之间各有一根分隔条；宽度 / 收起状态 / 比例写入 localStorage。
- 详情不再使用右侧 Sheet：选中行即更新源面板与详情，列表不再被遮罩打断；`catalog-sheet-open` 与遮罩规则已删除。
- 默认 `activeGroup = activeId ?? 当前筛选结果第一条`，首次进入就有内容；再次点击当前行会把 YAML 滚到该 group 起始行。

### 9.2 YAML 源面板

- 「整个文件 / 当前组」两种范围；文件模式高亮当前 group，当前组模式保留真实行号。
- 文件内容来自新增的 `data/file-sources.ts` 只读快照；草稿 / 快照缺失时回退到 `buildGroupYaml()`。
- 凭据默认遮罩，`maskYamlSource()` 覆盖行首 key、嵌套 key 与内联 `password: "..."`；显示原文与参数行页签共用同一个 reveal 状态。
- 标题栏提供定位、自动换行、显示/遮罩凭据、复制；复制消息区分文件/片段与是否含原文。

### 9.3 列表、筛选与详情

- 表格从 8 列收紧为 2 列：数据组（名称、条数、校验/绑定/凭据/Git 状态点）+ 行内复制 YAML；文件、字段、来源、校验详情都在详情/ tooltip 中。
- 工具栏与用例页同构：状态 tab、搜索、筛选 Popover（字段契约 / 凭据 / Git）、排序；活跃筛选 chips 与清除全部保留。
- 详情页签：概览 / 参数行 / 引用测试 / Git；原「源文件」页签删除，Git 状态与提交历史合并进 Git 页签。
- 页头保留数据页特有的来源 `all/beta/alpha/prod`、校验与新增数据组；新增索引快照 Popover（组数/参数/文件/最近校验/Git 快照/索引来源）。
- 校验改为同步重算，删除 `checkingAll` 假进度与 `setTimeout` 延迟。

### 9.4 树语义与跨页定位

- 文件是树的最后层级：选中文件只缩小列表范围，group 始终在中间列表选中；树里的选中态跟随文件筛选。
- 从用例页「在测试数据中查看」跳转时：同步文件范围、展开目录、选中 `file#group`、切到概览；不再打开 Sheet。

### 9.5 内嵌快照的边界

- `data/file-sources.ts` 与 `data/test-data-index.ts` 一样是只读快照；YAML 变更后需要同步，接入 sidecar 后由扫描结果替代。
- 新增数据组仍只生成内存草稿，不写盘、不提交 Git；prod 下创建会切到 beta。
- 本轮没有新增数据页 → 用例页的反向跳转。

### 9.6 代码位置

```text
desktop/src/components/pane-resizer.tsx     用例页 / 数据页共用分隔条
desktop/src/features/catalog/
  data/file-sources.ts                      完整 YAML 文件只读快照
  lib/yaml-source.ts                        group 范围、文件遮罩、高亮
  components/data-yaml-panel.tsx            常驻 YAML 源
  components/data-detail-panel.tsx          常驻详情外壳与页签
  components/data-detail-sections.tsx       概览 / 参数行 / 引用测试 / Git
  components/data-file-tree.tsx             可调宽 / 可收起文件树
  components/data-table.tsx                 单行数据组列表
  components/data-page-head.tsx             页头与索引快照
  components/data-toolbar.tsx               tab / 搜索 / 筛选 / 排序
  catalog-page.tsx                          四栏编排、筛选、快捷键、布局持久化
  catalog-page.css                          布局 / 源面板 / 参数行 / 详情 / AI / 弹窗
```

验证：`cd desktop && npm run typecheck && npm run lint && npm run build`；无头 Edge 走查 1440×900、1024×768、暗色、AI 打开、prod、草稿、空态与用例页回归。

### 9.7 走查截图

| 1440×900 四栏 | 1024×768 堆叠 |
|---|---|
| ![四栏工作区](test-data-four-pane-2026-12-07.png) | ![窄屏堆叠](test-data-four-pane-1024-2026-12-07.png) |

