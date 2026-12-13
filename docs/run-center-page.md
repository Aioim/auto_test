# 运行中心页面

> **历史文档（v1，已废弃）**：v1 的 Allure 结果目录聚合、`semantic/runs.py` 包装与
> `run-index` 生成脚本都已删除。现行运行中心读宿主运行账本：
> `workspace.runs` / `run.history`（生产者 `desktop/sidecar/autotest_core/results/index.py`），
> 结果来自引擎的 junit 解析 + join，契约见 `docs/sidecar-protocol.md` §4.6。
> 本文仅保留当时的聚合口径与 UI 决策作为背景，不要再按它实现。

> 目标：把 `engine/output/allure-results` 里真实存在的结果聚合成「一次运行」，
> 回答「这次跑了多少、哪里失败、为什么跳过、慢在哪、怎么重跑」，不做假运行记录。

## 1. 数据从哪来

```text
engine/output/allure-results/
├── *-result.json       # 一条用例的结果：status / start / stop / statusDetails / labels / steps / attachments
├── *-container.json    # setup / teardown 容器：children 指向 result 的 uuid，befores / afters 是前置/后置
└── *-attachment.*      # 附件：stdout、错误截图、JSON 元信息等
```

聚合实现：`engine/scripts/export_run_index.py`（唯一实现；`engine/scripts/semantic/runs.py`
只做 provider 包装，避免两份口径）。

```powershell
cd engine
# 调试：只产出 JSON，便于排查
.venv\Scripts\python scripts\export_run_index.py --json-out ..\.tmp\runs.json
```

数据来源：

- 运行时由 sidecar 的 `semantic.runs` 提供；首次进入运行中心时懒构建，之后随
  `output/allure-results` 变化或 `run.finished` 推送更新；
- **不再**生成 `desktop/src/features/runs/data/run-index.ts` 编译期快照，也没有整包
  重建命令；文件监听 + `run.finished` 会自动更新。

## 2. 聚合规则

| 字段 | 规则 |
|---|---|
| 运行边界 | 按 result 的 `start` 排序；相邻结果开始时间间隔 > 600 秒（`--gap-seconds`）视为新运行 |
| run id | `run-<开始时间 YYYYMMDD-HHMMSS>-<hash6>` |
| 用例 id | `file::Class::func[params]`，与用例页 nodeid 同源；参数实例用 `parameters` 区分 |
| 套件 | Allure `suite` 标签；套件耗时取墙钟跨度（max stop − min start） |
| 通过率 | `passed / total`，跳过计入分母；页面同时展示通过 / 跳过数量 |
| 步骤 | `result.steps` 递归展开（上限 8 层 / 每条用例 200 步），带每步状态、耗时、参数、附件、错误信息 |
| 前置 / 后置 | `container.children` 里的 uuid 把 `befores` / `afters` 挂到对应用例；没有 container 时如实为空 |
| 描述与标签 | `description`、`severity`、`parentSuite` / `subSuite`、`owner`、`epic`、`layer`、`tags`、`links` 原样保留 |
| 附件 | 文本 / JSON 内联（单条 64 KB、整次运行 2 MB 上限，超出记 `truncated` / `omitted`）；图片只登记元信息，点开时按需读取原文件；其它二进制只登记元信息 |
| 上限 | 默认保留最近 20 次运行；单字段截断见脚本常量 |

聚合规则会写进产物的 `notes`，侧栏「运行记录」弹层原样展示——这是启发式，
不是 Allure 的事实。

## 3. 页面上不猜的三件事

Allure 默认不记录执行命令、环境与 Git 提交。页面把这三项显示为「未记录」，
并提供 `title` 说明，而不是拿当前 `.env` / 当前 HEAD 冒充运行时的值：

- 环境：仅当 `allure-results/environment.properties` 有值时才显示；
- 命令：`command` 恒为 `null`；
- Git：`run.git` 恒为 `null`；侧栏的 HEAD 是**导出快照时**的仓库状态。

「重跑这次运行」给出的是**按本次涉及目录重建的等价命令**，按钮和文案都写明
「非原始命令」。

## 4. 页面结构

![运行中心概览](run-center-page.png)

```text
运行中心
├── 页头：标题 / 状态 tabs / 搜索 / 排序 / 重新加载
├── 左栏：运行记录列表（可拖宽） + 聚合规则提示 + 结果目录
└── 右栏：运行详情
    ├── 状态头：运行 ID / 时间 / 耗时 / 缺失字段 chips / 重跑命令
    ├── 关键数字：用例 / 通过 / 失败 / 跳过 / 通过率 / 耗时 + 分段条
    ├── 概览：结论、套件分布、需要关注（失败或跳过原因）、最慢用例、运行信息、等价命令
    ├── 用例：搜索 / 状态 / 套件 / 排序 + 分页；展开行看完整详情（见 4.1）
    └── 套件：42 个套件的用例数、通过 / 跳过、通过率与耗时；点行跳到该套件用例
```

![运行中心用例页签](run-center-cases.png)

### 4.1 展开行：不打开 Allure 也能看到的全部内容

- **描述与标签**：`description`、`severity`、`parentSuite / suite / subSuite`、`owner`、`layer`、`epic`、`feature`、`story`、`tags`、`links`；
- **步骤树**：每步状态、耗时、参数，嵌套步骤按层级缩进，失败步骤直接显示错误信息与附件；
- **前置 / 后置**：fixture 名称、状态、耗时及其内部步骤 / 附件；
- **错误与输出**：错误信息（跳过用例显示跳过原因）、trace、stdout；截断时标注「已截断」；
- **附件**：文本 / JSON 直接内联预览；图片点开时才经 sidecar `run.attachment` 读取原文件并预览；超过 16 MB 或路径越界时明确拒绝，不读取任意文件；
- **来源信息**：result.json 文件名、线程、historyId，便于回查原始产物。

## 5. 与其他页面的关系

- 侧栏「运行中心」计数 = 运行记录条数；「最近运行」直接取本页的 Run 记录，
  点击可定位到对应运行；
- 用例页不再维护自己的「最近运行」区，避免同一个位置出现两套口径；
- 运行中心与用例页 / 数据页共用同一套 workspace 数据层：运行记录由文件监听与
  `run.finished` 更新，页头「重新扫描」/ `Ctrl+Shift+R` 可强制重建 runs 域。

## 6. 什么时候会看到空状态

- `output/allure-results` 不存在或没有 `*-result.json`；
- 结果目录被清理（Allure 默认会在下一次运行前清空结果目录）；
- 页面会给出结果目录、聚合说明与刷新入口，不显示伪造的示例运行。

## 7. 测试

```powershell
cd desktop
npm run test:runs   # 纯函数：筛选 / 分页 / 格式化 / 跳过分组 / 重跑命令
npm run check       # typecheck + lint + projects/runs/workspace 测试 + build

cd ..\engine
.venv\Scripts\python -m pytest tests/unit/test_run_center_content.py   # 步骤 / 前后置 / 附件聚合
.venv\Scripts\python -m pytest tests/unit/test_semantic_runs.py        # provider 包装

cd ..\desktop\src-tauri
cargo test --lib    # 附件路径校验 + base64 + 快照结构
```

注意：pytest 会把结果写进 `settings.allure.results_dir`（默认 `output/allure-results`）。
在测试里覆盖产物目录用 `AUTOTEST_ALLURE__RESULTS_DIR=<临时目录>`，否则一次单测就会
清掉运行中心当前展示的那次运行。
