# 项目配置界面审视与优化方案

> 审视对象：`desktop/src/features/projects/`（项目页、配置编辑器与相关卡片组件）
> 方案基线：v2 项目模型 —— 配置存应用数据目录（`projects.json`）、`.autotest/autotest.project.yaml`
> 是生成物、pytest 项目自动绑定内置引擎、解释器为**本机**选择。
> 日期：2026-12-13

## 1. 结论

1. **页面能完成任务，但结构还是「引擎时代」的**：它按「项目 / 引擎 / 根 / 体检 / 配置 / 最近项目」六块平铺，
   而在当前模型里，用户真正能改的只有两件事——**用哪个 Python**、**声明哪些根**。
   这两件事分别被压成「右栏一个输入框 + 一次探测 + 一个原生下拉」和「每行三个控件的窄栏表单」。
2. **解释器是页面里风险最高的一条路径**：探测返回了 `configured` / `effective` / 每个候选的 `error`，
   界面一个都没用；项目外的 poetry / conda / pyenv 环境「探测了才会生效」，但页面没有任何地方提示
   「这是 poetry 项目、你却还在用引擎的 `.venv`」。这正是最近真实环境验证里最容易踩空的一步。
3. **同一个能力在两个入口强弱不一**：「添加项目」对话框有原生目录选择、`project.scan` 建议、
   `project.paths` 存在性检查；进了配置页改根，这些全部消失，写错路径要等体检才发现。
4. **两个按钮做同一件事**：页头「重新读取」和卡内「重新打开」调用的是同一个 `reopen()`。
5. 建议按「单列三区 + 粘性保存栏」重排，并把体检从一张卡变成**内联状态 + 可执行修复**；
   不改变任何后端契约就能拿到大部分收益，只有两处建议顺手补 payload（见附录 A）。

目标不是把页面做复杂，而是让它只回答三个问题：

| 问题 | 今天要在哪找答案 |
|---|---|
| 现在能不能跑？ | 体检跑完才知道；摘要信息散在 5 张卡 |
| 用哪个 Python、能读写哪些目录？ | 解释器在右栏输入框，根在左栏第三张卡，生效路径在左栏第一张卡 |
| 哪里不对、下一步点哪？ | 体检卡里读 `tool:python` / `root:data`，再自己判断该去改哪里 |

## 2. 现状走查

### 2.1 页面结构

```text
页头：项目配置 · 根路径 · [体检] [重新读取] [添加项目…]
┌──────────────────────────────────────────────┬────────────────────────┐
│ 项目（身份 / 项目文件 / 打开时告警）           │ 项目配置（唯一可写）    │
│ 运行引擎（只读：版本 / profile / 解释器）      │  Python 解释器          │
│ 根（读写边界，只读列表 + 体检状态）            │  [探测] → 原生 select   │
│ 体检（逐项结果）                               │  根编辑器（id/kind/path）│
│                                                │  [保存配置][重新打开]   │
│                                                │ 最近项目                │
└──────────────────────────────────────────────┴────────────────────────┘
```

对应代码：`project-page.tsx:392-428` 的两栏 grid（右栏 `minmax(300px,360px)`）。

### 2.2 两个核心操作路径

**换解释器**：点「探测」→ 等 2–10 秒 → 原生下拉里挑一条 → 点「保存配置」→ 等自动重开 →
滚回左栏看「运行引擎」卡的「解释器」行或跑一次体检，才知道是否生效。

**加根**：点「添加根」→ 手填 id（默认 `root2`）→ 选用途 → 手填相对路径 → 保存 →
重开 → 跑体检看 `root:<id>` 是否「存在」。

两件事都需要「跨栏回看」和「再跑一次体检」来闭环。

## 3. 问题清单

严重度：P0 = 会直接导致选错 / 白跑；P1 = 明显增加操作成本；P2 = 打磨项。

### P0

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| P01 | 「当前生效」「已保存」「自动」三种状态没有区分展示；`detect` 返回的 `effective` / `configured` 被丢弃 | `project-config-card.tsx:99-115`；`client.ts:390-398` | 用户不知道自己现在到底跑在哪个解释器上，也不知道「留空」意味着什么 |
| P02 | 探测结果用原生 `<select>`；候选的 `error`（probe 失败原因）不显示；保存后卡片 key 变化重建，候选列表消失；没有「重新探测」 | `project-config-card.tsx:191-211`；`project-page.tsx:420` | 一次探测只能选一次；失败的候选只有一个 ✗，无法判断是权限、路径还是版本问题 |
| P03 | 项目外环境（poetry / conda / pyenv）不保存就不生效，页面没有任何提示；未配置的 poetry 项目会静默使用引擎 `.venv`（或当前解释器） | `services/project.py:550-554`；`toolchain.py:182-200` | 「打开就能跑」是假象：跑的不是 poetry 环境，pytest 版本可能与项目不一致 |
| P04 | 根编辑器没有浏览、扫描建议、存在性检查；「添加项目」对话框三样都有 | 配置页 `project-config-card.tsx:236-292`；对话框 `open-project-dialog.tsx:274-367, 428-465` | 第一次加项目很顺，回头改根只能手打路径，写错要体检才发现 |
| P05 | 切换项目（标题栏下拉 / 最近项目）会静默丢弃未保存的根草稿，没有确认 | `project-page.tsx:164-167`、`:420`（key 含项目根，切项目即重建卡片） | 改到一半切去看另一个项目，刚填的根全没了 |

### P1

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| P06 | 页头「重新读取」与卡内「重新打开」是同一个 `reopen()`，只是文案不同 | `project-page.tsx:341-354` vs `project-config-card.tsx:318-328` | 用户以为一个轻一个重，实际都会重开项目 |
| P07 | 唯一可写的卡在 300–360px 右栏，根编辑行（kind + id + path + 删除）必然换行；只读的根列表在左栏 | `project-page.tsx:392-428`；`project-config-card.tsx:236-288` | 编辑与核对分离，窄屏下表单错位 |
| P08 | 体检是独立长卡；检查名直接暴露 `tool:python` / `root:data`；错误没有「去修复」入口 | `validation-card.tsx:149-175` | 用户要自己把内部名字翻译成页面位置 |
| P09 | 保存失败的字段级错误只出现在卡底部 Callout，输入框不标红 | `project-page.tsx:269-272`；`project-config-card.tsx:345-349` | 「解释器不存在」不知道自己填错了哪 |
| P10 | `ProjectValidation` 类型缺后端已返回的 `python` 字段 | `client.ts:273-282` vs `services/project.py:839` | 页面拿不到「体检用的解释器」，只能靠 `project.open` 的旧值 |
| P11 | 「解释器」检查被归到体检的「其他」分组 | `project-view.ts:57-65`（`python` 不匹配任何前缀） | 最重要的检查项被藏在最后 |
| P12 | 页面常驻挂载，只在 `workspaceId` 变化时才重读；修复运行环境或外部改动后回来是旧数据 | `project-page.tsx:164-167` | 「修好了但页面没变」 |
| P13 | 根重复校验不一致：配置页只查 id 重复，添加对话框查同 kind 下路径重复，sidecar 允许两者都重复 | `project-view.ts:325-360`；`add-project-form.ts:213-235`；`project/file.py:266-320` | 同一份配置，两个入口结论不同 |

### P2

| # | 问题 | 证据 |
|---|---|---|
| P14 | 术语混杂：根 / 读写边界 / roots / root id / `code` `testCase` `testData` / profile / schemaVersion | `root-list-card.tsx`、`engine-binding-card.tsx:82-91`、`project-identity-card.tsx:41-43` |
| P15 | 引擎卡里的 `profile` / `trusted` / `capabilities` 用户无法操作，属于内部概念 | `engine-binding-card.tsx:82-128` |
| P16 | 未配置项目时同时出现「未绑定引擎」「没有根」「配置卡」三块红黄提示，没有「先做这两步」的引导 | `project-page.tsx:377-431` |
| P17 | 根列表用 `ul/li` 模拟表格，列头与单元格没有语义关联（新增「浏览」按钮时需沿用现有 `aria-label` 规则） | `project-config-card.tsx:230-292` |
| P18 | 解释器输入框 placeholder 与说明文字漏了 `AUTOTEST_PYTHON` 和引擎 `.venv` | `project-config-card.tsx:166, 213-216`（README 的顺序才是对的：`desktop/README.md:147-153`） |
| P19 | 文档漂移：仓库布局文档仍写「项目配置是本机 localStorage」，与现行应用数据模型不符 | `docs/repository-layout.md:54-62` |

## 4. 优化方案

原型：![项目配置建议稿](project-config-prototype.png)
（HTML 版：[project-config-prototype.html](project-config-prototype.html)，可直接用浏览器打开）

解释器抽屉：![更换解释器](project-config-interpreter.png)
（[project-config-interpreter.html](project-config-interpreter.html)，背景是同一份原型）

### 4.1 三条原则

1. **一个事实只出现一次**：解释器只在「运行环境」出现，根只在「根」出现；左侧不再有第二份只读副本。
2. **就地修复**：每个「不对」旁边就是修复动作（换解释器 / 浏览目录 / 采纳建议），不需要再跑一次体检来确认。
3. **可逆**：所有写操作先进草稿，粘性保存栏统一提交；切项目、离开页面前要确认。

### 4.2 结构：单列三区 + 粘性栏

```text
页头：项目配置 · 项目名 · 根路径            [重新读取] [添加项目…]
状态摘要：● 可运行 · pytest 8.4.2 · 4 条根 · 解释器 3.13.7      上次体检 12:04 查看
┌ 运行环境 ──────────────────────────────────────────────┐
│ 当前解释器 <路径> [来源][版本][pytest][已保存]           │
│                                   [恢复自动] [更换解释器…]│
└────────────────────────────────────────────────────────┘
┌ 根（读写边界） ────────────────────────────────────────┐
│ 状态 用途 id 相对路径 绝对路径 写入 操作                  │
│ …行内：浏览 / 删除 / 缺失提示…                            │
│ 扫描建议：+ test_data（3 个数据文件） + qa/tests（8 个）  │
└────────────────────────────────────────────────────────┘
▸ 其他检查（项目文件 · pytest 配置 · Git · 工具链）   6 项通过
▸ 最近项目                                            共 3 个
粘性栏：没有改动 · 项目文件与配置一致            [保存配置]
```

为什么去掉两栏：

- 右栏只有 300–360px，但根编辑需要「用途 + id + 路径 + 绝对路径」四列才不换行；
- 配置页的读写事实本来就只有两份，合并后**编辑区就是事实区**，不再有「改这里、看那里」；
- 单列让「扫描建议」「缺失提示」有横向空间，体检结果也能落到对应行。

### 4.3 运行环境卡

**事实行**（只读区）：

| 元素 | 内容 | 来源 |
|---|---|---|
| 路径 | 当前生效的绝对路径（等宽、可复制、超长省略） | `project.python`（缺失时用 `detect.effective`） |
| 来源 badge | 项目配置 / 环境变量 / 项目 .venv / 引擎 .venv / poetry 环境 / conda 环境 / pyenv / 当前解释器 / PATH | `detect.candidates[].source` 中文映射（后端已经是中文，只需统一展示） |
| 版本 / pytest | `3.13.7` / `8.4.2` | `detect.candidates[]` 命中项 |
| 状态 | 「已保存的本机选择」/「自动选择」 | `config.python` 是否为空 |

**动作**：

- `更换解释器…` → 抽屉（见 4.4）；
- `恢复自动` → 保存 `python: null`，仅在有保存值时出现；
- 复制路径。

**提示行**（把 P03 补上）：当 `config.python` 为空、而项目目录有 `pyproject.toml` / `poetry.lock`（或 `.python-version`、`conda-meta/`）时，展示：

> 这是 poetry 项目，但当前运行使用的是 `<effective>`。项目外的环境需要点「更换解释器…」探测后才可选。

文件级判断由后端在 `project.info.config` 里给出布尔值即可（不启动进程，见附录 A）。

### 4.4 解释器抽屉

用 `Dialog`（已有 `components/ui/dialog.tsx`）替代原生 `<select>`，一屏完成「看全部候选 → 选 → 确认」：

```text
更换 Python 解释器
候选来自本机；探测会启动短进程确认版本与 pytest（每个最多 4 秒）。
  ○ 自动选择（推荐）      不保存路径：项目 .venv → 引擎 .venv → 当前解释器 → PATH
  ── 探测到 5 个候选 · 23:05 ─────────────────────── 2 个来自项目外环境
  ● poetry 环境  [项目外][可用]                        [当前已保存]
    C:\…\virtualenvs\auto-test-…\Scripts\python.exe
    Python 3.13.7 · pytest 8.4.2
  ○ 项目 .venv [可用]  E:\Code\auto_test\.venv\Scripts\python.exe   3.11.9 · 8.2.2
  ○ 引擎 .venv [引擎自带][可用]  …\engine\.venv\Scripts\python.exe   3.13.5 · 9.0.2
  ○ 当前解释器 [可用]  …\Python313\python.exe                        3.13.7 · 9.0.2
  ○ PATH [无法启动]  …\WindowsApps\python.exe
    无法使用：找不到真正的 Python 解释器
[重新探测] [手动填写路径…]                    [取消] [使用这个解释器]
```

要点：

1. 候选按**解析顺序**排列，与运行时一致（已保存的选择排在最前）；清空保存值后，第一条可用候选就是实际会用的解释器；
2. 每行显示 `source` / `path` / `version` / `pytest` / 可用性，失败时显示 `error`（P02）；
3. 「项目外」单独标出，解释为什么平时看不到它（只有探测会发现）；
4. 顶部固定「自动选择」选项，等价于清空保存值（P01）；
5. 「使用这个解释器」只写草稿，回到页面后仍需「保存配置」——与其它字段一致，避免抽屉里出现第二套保存路径；
6. 探测中显示进度（已探测 n / 剩余 m），预算耗尽时提示「还有候选未探测」；
7. 保存前不做进程探测（与后端一致：只校验文件存在 + 可执行），但**选中的候选如果来自本次探测，直接复用探测结果**，不重复启动。

选择「自动」或某个候选后，运行环境卡立即显示「待保存」与生效后的路径预览。

### 4.5 根编辑器

把「根（读写边界）」与「项目配置 → 根」合并成一张可编辑卡：

| 列 | 内容 | 说明 |
|---|---|---|
| 状态 | 存在 / 缺失 / 未检查 | 来源：`project.paths`（编辑时）或 `project.validate` 的 `root:<id>` |
| 用途 | 用例 / 数据 / 代码 | 下拉，保留 `kind` 限制 |
| id | 文本，等宽 | 新增时**从路径推导**（复用 `add-project-form.ts:131-146` 的 `rootIdFor`），不再给 `root2` |
| 相对路径 | 文本 | 失焦归一化，`.` 表示项目根 |
| 绝对路径 | 只读、次要色 | 由项目根 + 相对路径拼出，用于核对 |
| 写入 | 可写 / 只读 | 来自 `project.open` 的 `writable` |
| 操作 | 浏览… / 删除 | 浏览用 `pickDirectory`，选中后折回项目相对路径 |

配套：

- 卡头「扫描建议」：调 `project.scan`（与添加项目同一个接口），结果以 chip 呈现，点击即加一行，**不自动写入**；
- 路径失焦 350ms 后对全部草稿调一次 `project.paths`，缺失只在行内提示，**不阻止保存**（与体检的 warn 语义一致，计划中的目录可以先声明）；
- 语法错误（id 正则、绝对路径、`..`、反斜杠）才阻止保存；
- 同 `kind` 下重复路径给 warn 而不是 error（与 sidecar 一致，P13 统一为「id 必须唯一，路径重复仅提示」）；
- 「浏览」按钮与删除一致地提供 `aria-label`；列头与单元格用 `role="table"` 语义（P17）。

### 4.6 体检：从一张卡变成状态

不删除 `project.validate`，而是改变结果的落点：

| 检查项 | 落点 | 动作 |
|---|---|---|
| `root:<id>` | 根表对应行的状态点 | 缺失时行内「浏览…」 |
| `python`、`tool:*` | 运行环境卡的 badge | 失败时「更换解释器…」 |
| `projectFile`、`engine` | 状态摘要 | 未生成时「保存配置」 |
| `pytestConfig`、`legacyProjectFile`、`git`、`roots` | 「其他检查」折叠区 | 只读说明 |

- 体检按钮收敛到「其他检查」卡头一处（当前页头 + 卡内各一个）；
- 状态摘要显示「上次体检 12:04 · 6 项通过 · 1 项提示」，点击展开；
- 保存后不再清空体检结论，而是把受影响的 root / 解释器项标记为「待复检」，其余保留（P08 / P09 的闭环）。

### 4.7 保存与未保存保护

- 粘性底部栏常驻：
  - 干净：`✓ 没有改动 · 项目文件与配置一致 · 更新于 12:02` + 灰色「保存配置」；
  - 脏：`● 2 处未保存的改动` + `放弃` + 主按钮「保存并重新生成」；
- 保存流程：`project.config.set` → `project.open`（重开）→ `project.info` → 清草稿 → 体检项标「待复检」；
- 失败：错误显示在粘性栏（红），字段级错误定位到对应输入框（P09）；
- **离开保护**：切项目、关闭窗口前，若 dirty 则确认（P05）；「重新读取」不会重建编辑器，草稿保留；
- 删除卡内「重新打开」，只保留页头「重新读取」（P06）。

### 4.8 文案与术语

| 现状 | 建议 |
|---|---|
| 根（读写边界） / roots | 保留「根」，副标题解释一次；表格列头用「用途 / 路径」，不再出现 `testCase`、`root id` |
| 运行引擎 / profile / 内置 | 「运行环境」，引擎信息降级为一行「内置 pytest 2.0.0 · 可运行 / 可编辑」 |
| schemaVersion 2 | 从徽标里移除，只在项目文件状态行保留「schemaVersion 2」 |
| 留空自动选择（项目 .venv → 当前解释器 → PATH） | 「留空时按 项目 .venv → 引擎 .venv → 当前解释器 → PATH 自动选择」 |
| 体检 / 诊断 | 统一叫「体检」（侧栏的「诊断」只是它的 toast 版，建议合并） |

### 4.9 空态与异常

- **项目未配置**：只显示两件事——「选择解释器（可跳过）」和「添加至少一个根」；
  根输入下方直接给扫描建议，把「添加项目」里的引导搬过来（P16）。
- **只读打开**（非 pytest）：状态摘要写「只读 · 不是 pytest 项目」，配置卡只保留「根」并说明原因。
- **无通道 / 加载失败**：保持现有空态（已区分得很清楚）。

## 5. 备选方案

| 方案 | 内容 | 成本 | 判断 |
|---|---|---|---|
| A 最小修补 | 改 placeholder（P18）、探测结果表格化（P02）、加「恢复自动」（P01）、补重复校验（P13）、加离开确认（P05） | ~1 天 | 能止血，但结构问题（P07/P08）还在 |
| **B 单列三区（推荐）** | 4.2–4.7 全部；拆 `runtime-card` / `roots-card` / `interpreter-picker`，体检内联 | 5–7 天 | 一次到位，不动后端契约 |
| C 拆两页 | 「项目概览」+「项目设置」两个侧栏入口 | 8 天+ | 配置项只有两类，拆页后两边都要跳，不划算 |

推荐 **B**，分三期落地（见第 6 节），每期结束页面都可正常使用。

## 6. 实施计划

### M1 结构 + 运行环境（约 2.5 天）

- 新增 `components/runtime-card.tsx`、`components/interpreter-picker.tsx`；
- 新增 `lib/interpreter-view.ts`（纯逻辑：候选排序 / 去重 / 来源标签 / 是否推荐 / 与 `effective` 匹配）；
- 新增 `tests/interpreter-view.test.ts`（进 `npm run test:projects`）；
- `project-page.tsx` 改单列布局；`project-config-card.tsx` 暂时只保留根编辑器（M2 拆走）；
- 补 `ProjectValidation` 的 `python` 字段（P10）。

### M2 根编辑器 + 体检内联（约 2 天）

- 新增 `components/roots-card.tsx`：表格、浏览、扫描建议、`project.paths` 校验；
- 抽 `lib/root-drafts.ts`，`add-project-form.ts` 与配置页共用（`rootIdFor`、`validateRootDrafts`）；
- 新增 `tests/root-drafts.test.ts`；
- `validation-card.tsx` → `lib/checks.ts`（检查项 → 落点映射）+ 「其他检查」折叠区；
- `project-view.ts` 的 `checkKindOf` 增加 `python` / `pytestConfig` 分类（P11）。

### M3 保存语义与打磨（约 1.5 天）

- 粘性保存栏 + dirty 计算 + 离开确认；
- `ProjectPage` 增加 `active` 属性，重新可见时 `project.info` 刷新（P12）；
- 文案表、`aria-label`、空态引导；
- 删除卡内「重新打开」与页头重复动作（P06）。

### 后端顺手改（可选，约 0.5 天，见附录 A）

- `describe_project_config` 增加 `pythonHints`（poetry / pyenv / conda 的文件级判断）；
- `detect_pythons` 返回是否因预算截断（`truncated`）。

## 7. 验收标准

1. 未配置解释器的 poetry 项目：页面出现「这是 poetry 项目」提示；从提示到保存 ≤ 3 次交互。
2. 换解释器：不离开页面即可看到「生效路径」与「待保存」状态；保存后无需手动体检即可看到新路径。
3. 加根：可浏览选择目录；保存前能看到「存在 / 缺失」；缺失不阻止保存但会提示。
4. 有未保存改动时切项目 / 关窗，必须出现确认。
5. 体检的每个 error 至少有一个按钮直达可修复位置。
6. 键盘可达：所有行内按钮有可读名称，抽屉内焦点循环、Esc 关闭。
7. `npm run check` 通过；新增纯逻辑单测覆盖候选排序、来源标签、dirty 判定。

## 8. 边界与不做的事

- **不在打开项目时自动探测**：`poetry env info` / `pyenv which` 会 spawn 进程，保持「显式探测」；
  用文件级 hint 替代（不启动进程）。
- **不恢复引擎选择 / 注册 / 信任 UI**：产品只支持内置 pytest。
- **不按目录名猜根**：扫描建议只作为候选，必须用户点击采纳。
- 不改 `project.config.set` 的校验时机（保存时只校验文件存在 + 可执行），避免保存路径上出现 4 秒探测。

## 附录 A：需要补的 payload（都很小）

1. `project.info.config.pythonHints`

```jsonc
{
  "python": null,
  "pythonHints": { "poetry": true, "pyenv": false, "conda": false }
}
```

由 `describe_project_config()` 用文件判断（`poetry.lock` / `[tool.poetry]`、`.python-version`、`conda-meta/`），
不启动进程、耗时微秒级。

2. `project.python.detect.truncated`

```jsonc
{ "configured": null, "effective": "…", "truncated": false, "candidates": [ … ] }
```

`detect_pythons` 在预算（10s）耗尽时会静默停止，UI 需要知道「还有候选没探测完」。

3. `ProjectValidation.python` 补进前端类型（后端已返回）。

## 附录 B：涉及文件

| 文件 | 角色 |
|---|---|
| `desktop/src/features/projects/project-page.tsx` | 页面编排、两栏布局、保存 / 体检 / 重开 |
| `desktop/src/features/projects/components/project-config-card.tsx` | 解释器 + 根编辑器（唯一写入口） |
| `desktop/src/features/projects/components/root-list-card.tsx` | 只读根列表 |
| `desktop/src/features/projects/components/validation-card.tsx` | 体检结果 |
| `desktop/src/features/projects/lib/project-view.ts` | 检查项分组、草稿校验 |
| `desktop/src/features/projects/components/open-project-dialog.tsx` | 添加项目（已具备浏览 / 扫描 / 校验能力） |
| `desktop/src/features/workspace/client.ts` | `project.info` / `config.set` / `python.detect` / `scan` / `paths` |
| `desktop/sidecar/autotest_core/services/project.py` | 配置读写、体检、探测、修复 |
| `desktop/sidecar/autotest_core/engines/toolchain.py` | 解释器解析顺序与探测 |
| `desktop/sidecar/autotest_core/project/file.py` | 项目文件生成与根校验 |
