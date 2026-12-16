# 文件服务 + 文件监听 + 语义 provider 数据访问层

> ⚠️ **历史文档（v1）**：本文描述的是已删除的 v1 数据层（`semantic.*` 投影、
> `E_NOT_READY` 轮询、`services/semantic/`、`engine/scripts/semantic_worker.py` 与
> `semantic.cases/data/git/runs`）。这些方法、错误码、目录与事件都**不再存在**，
> 勿按本文实现客户端。**现行契约见 [`docs/host-architecture-v3.md`](host-architecture-v3.md)**：
> `workspace.open` 发布事实、`workspace.get` 读瘦投影、`workspace.data.rows` 懒加载行、
> `workspace.delta` 比版本。

> 组件：`desktop/sidecar/autotest_core`、`engine/scripts/semantic*`、`desktop/src/features/workspace`（均为 v1 时代）
> 状态：历史设计（v1），已废弃
> 替代：`reload_snapshot` 整包快照 / `desktop/src/features/**/data/*.ts` 编译期快照（同样已删除）

---

## 1. 为什么改

旧通道每次刷新都起一个 Python 进程扫描整个 `engine/`，返回约 800KB 的单对象 JSON；首屏还要把用例行、源码全文、YAML 全文与运行记录编译进 bundle。结果是：

- 改一个文件要重扫全仓，源码/行号/绑定必须整包替换；
- 每次刷新都把源码全文重传一遍；
- 首屏 bundle 约 1.3MB 的生成数据，且与运行时数据是两套边界。

新通道按 VS Code `IFileService` 的分层思路：**文件服务负责读，监听负责发现变化，provider 负责把文件变成语义单元，store 只推进变化的文件/域。**

## 2. 分层

```text
engine/scripts/semantic_worker.py        engine venv：pytest / PyYAML / git
        ▲ 常驻进程，每域一个：stdin/stdout JSON-lines(compute) + 请求/响应文件
        │
desktop/sidecar/autotest_core
  ├─ services/files.py      FileService：路径校验、stat/hash/readText/list、LRU
  ├─ services/watch.py      PollingWatcher：stat 指纹、防抖、批量、溢出降级
  ├─ services/policy.py     BuildPolicy：每域超时 / 重试次数 / 退避
  ├─ services/semantic/     ProviderSpec / Unit / Store / 投影 / 增量 / worker 宿主
  └─ services/workspace.py  装配、每域构建线程、状态机、事件推送
        ▲ JSON-RPC over stdio（rpc / rpc:event）
        │
desktop/src/features/workspace
  ├─ client.ts      语义/文件 RPC 客户端
  ├─ store-core.ts  纯 reducer（Node 单测）
  ├─ store.ts       useSyncExternalStore + 事件桥 + E_NOT_READY 轮询
  └─ file-source.ts 按需源码/YAML 缓存（hooks 在 use-file-source.ts）
```

## 3. 语义单元（v1，已废弃）

每个单元：`{kind, uri, version, inputs, payload, warnings}`。

| kind | 粒度 | 内容 |
| --- | --- | --- |
| `cases` | 每个 `tests/**/test_*.py` | rows、定义行号范围、`yaml_data` 绑定种子、junitKeys、sourceHash |
| `data` | 每个 `test_data/test_cases/**/*.yaml` | group、form、rows、fields、desc |
| `dataMeta` | 工作区 | `group-meta.yaml` 的 desc/sources |
| `junit` | 工作区 | 最近 junit 的 `{key: {state,durationMs,message}}` |
| `git` | 工作区 | `{repo, files}` |
| `runs` | 工作区 | Allure 聚合 `RunIndex`（复用 `scripts/export_run_index.build_index`） |

`version` 是内容 hash（排除 `generatedAt/mtimeMs`）；`inputs` 是该单元的依赖文件。

**投影**由 sidecar 在内存里物化：cases 投影合并 junit 的 `lastRun`（按 id 继承）、data 投影 join 绑定与 meta 来源。前端只拿投影，不拿 provider 内部字段。

`workspace.open` 只**排队** `data + dataMeta` 构建并立刻返回；`cases` 在第一次
`semantic.cases` 时排队，`junit`、`git`、`runs` 各自在独立构建域中懒构建。每个域一个
线程 + 一个常驻 worker 进程，所以慢 Git / 慢 Allure 永远排不到 data 前面。

**读不等待构建**（协议 v2 的核心约定）：

- 投影已就绪：返回投影 + `build` 状态（即使同一域正在后台重建，也返回上一份可用投影）。
- 还没就绪：返回 `E_NOT_READY`（`stage=build`），带 `build{state,attempt,elapsedMs}` 与
  `retryAfterMs`；前端继续轮询并显示进度，**不是错误**。
- provider 真失败（重试耗尽）：返回原始错误码（`E_TIMEOUT`/`E_PARSE`/`E_IO`...）与
  `detail`（含 worker stderr 尾部），并进入终止态；文件变化或 `workspace.refresh` 才会再试。

`builtKinds` 只表示“构建过 unit”；`completeKinds` 才表示“全量 plan 已覆盖”。watcher
先构建单文件 cases 时，后续 `semantic.cases` 仍会补一次全量收集，不会把单文件
投影当基线。

投影按依赖增量重建：Git 变化只重建 `git`，data 变化只重建 `data`，cases 变化重建
`cases + data`，junit 变化重建 `cases`；只有 unit warnings 或全局 warnings 变化才
重建全部投影。这样保存一个 YAML/测试文件不会重新计算无关的大投影。

## 4. 失效与重算（v1，已废弃）

| 变化 | 失效范围 | 请求 |
| --- | --- | --- |
| `tests/**/test_*.py` | 该文件 cases | `mode=files` |
| `conftest.py` / pytest 配置 | 全部 cases | `mode=all` |
| junit 报告 | 只重算 junit，cases 重新 join | `mode=all`（junit） |
| `test_data/**/*.yaml` | 该文件 data | `mode=files` |
| `group-meta.yaml` | dataMeta，data 重新 join | `mode=all` |
| `.git` 元数据 / 任意资产文件 | git | `mode=all` |
| `output/allure-results/**` | runs（运行中推迟到 `run.finished`） | `mode=all` |
| watcher 溢出/截断 | 全部 | `mode=all` |
| `Ctrl+Shift+R`（页头无按钮） | 指定 kinds，绕过磁盘缓存 | `mode=all` + `options.force` |

- watcher 启动时先 `prime()`：已有文件算基线，不产生「全部 created」的假事件。
- `tests`/`data` 只监听 `engine/tests`、`engine/test_data` 两个子树（`WatchSpec.subdirs`），不会遍历 `output/`、`logs/`、`.tmp/`。
- 防抖默认 350ms、轮询 800ms；可用 `AUTOTEST_WATCH_INTERVAL_MS` / `AUTOTEST_WATCH_DEBOUNCE_MS` 调整。
- 单次 files 请求超过 20 个文件自动升级为 `mode=all`。
- 计算期间文件变化：worker 返回 `stale`，sidecar 丢弃对应 unit 并最多重排 2 次。
- cases 单元、data 单元、`group-meta` 与 Git 历史落盘在 `engine/.tmp/semantic-cache/`（`cases.json` / `data.json` / `dataMeta.json` / `git-history.json`，外加记录支持文件摘要的 `support-manifest.json`，见 §8）；删掉该目录等价于一次冷启动，`workspace.refresh` 会强制重建。

## 5. RPC（v1 时代的“协议 v2”，已删除）

> **已删除（v1）**：下表的 RPC 名称与载荷（`semantic.*`、`data.rows`、`semantic.delta`、
> `E_NOT_READY`、`builds[]` 等）全部作废，仅作历史对照。现行方法表见
> [`docs/sidecar-protocol.md`](sidecar-protocol.md) §4：`workspace.get/unit`、
> `workspace.data.rows`、`workspace.delta/refresh`、`workspace.git/runs`、`fs.*`、
> `watch.*`、`run.*`。

| 方法 | 说明 |
| --- | --- |
| `workspace.open` | 已删除（v1 形状）：旧版会“启动监听、排队 data/dataMeta 构建并立即返回 `builds[]`”；现行只有发布事实 |
| `workspace.status` | 已删除（v1 形状）：现行的 `workspace.status` 不再返回 `builds[]`/`buildPolicy` |
| `workspace.refresh` | 已删除（v1 形状）：现行 `workspace.refresh` 无 `force`，只重建 cases/data |
| `workspace.close` | 已删除（v1 形状）：现行只停监听、关适配器、清索引 |
| `semantic.cases/data/git/runs` | **已删除**：改用 `workspace.get` / `workspace.git` / `workspace.runs` |
| `data.rows` | **已删除**：改用 `workspace.data.rows`（`ids`/`offset`/`limit`） |
| `semantic.delta` | **已删除**：改用 `workspace.delta` |
| `fs.stat/readText/list` | 仍存在，但契约以 `docs/sidecar-protocol.md` §4.4 为准 |
| `watch.start/stop/status` | 仍存在，但契约以 `docs/sidecar-protocol.md` §4.8 为准 |
| `run.attachment` | 已删除（v1 形状）：现行参数是 `runId` + `path`，读账本 artifacts |

事件（**同样已废弃**；现行事件只有 `workspace.changed`、`workspace.build`、`run.finished`）：

| type | 载荷 |
| --- | --- |
| `fs.changed` | **已删除**（v1；实现从不发送） |
| `workspace.build` | 每域状态迁移：`domain/kinds/state(queued\|running\|ok\|error)/attempt/elapsedMs/error`（现行只发 `running/ok/error`） |
| `workspace.changed` | 推送 delta；cases 按文件，data/git/runs 按域（带 `builds[]`）——**现行已删除（v1）**，只带 `versions/changed` |
| `workspace.error` | **已删除**（v1；实现从不发送） |
| `workspace.closed` | **已删除**（v1；实现从不发送） |
| `run.started/log/finished` | **已删除**（v1）：`run.started` 从不发送，`run.log` 不再逐行发事件 |

错误码：本节 v1 的未就绪/构建重试语义全部作废（`workspace` 读取已改为阻塞到分析完成，
`WORKSPACE_FAILED=-32004`、`FS_FAILED=-32011` 仍在用）；现行错误表见协议文档 §3。

## 6. 失败处理（v1，已废弃）

> 本节描述的是 v1 的 `E_NOT_READY` / worker 重试语义，**已全部作废**：v2 的
> `workspace.get` 只有“阻塞到分析完成”或“真实错误”两种结果，没有重试预算。保留仅作
> 历史对照。

| 场景 | 行为 |
| --- | --- |
| 没有 sidecar / 浏览器预览 | `E_NO_PROVIDER`，页面显示不可用，不加载假数据 |
| engine 缺失 | `project.open` healthy=false；工作区报 `E_NO_PROVIDER` |
| 数据基线还在构建 | 读返回 `E_NOT_READY` + 进度；页面显示“正在建立测试数据基线… 已 Ns / 第 N 次尝试”，不报错 |
| 一个测试文件收集失败 | 该文件 unit 带 `collection-error`，其它文件正常 |
| 坏 YAML / YAML 日期等非 JSON 值 | 该文件跳过或值转 ISO 字符串，其它文件正常 |
| 机器没有 Git | git unit 降级为 `available: false`，不阻断 cases/data |
| worker 超时/退出 | 该域进入 `error` 终止态：保留旧投影，读返回**原始错误**（`E_TIMEOUT`/`E_IO` + worker 日志尾部），不再有“语义基线构建超时”；重试只针对 `E_IO`/`E_TIMEOUT`，退避 0.5/2/5s，默认 2 次 |
| 重试耗尽后 | 该域不再自动重试；文件变化、`run.finished` 或 `workspace.refresh` 才重新排队 |
| 项目切换 | sidecar 关闭旧工作区（取消在跑的 worker）；前端串行 bootstrap，旧 workspaceId 的事件被丢弃 |
| 侧栏断开 | 前端标记错误；下次调用会懒启动新 sidecar 并重新 bootstrap |

### 构建预算（`services/policy.py`）

| 域 | 默认硬超时 | 说明 |
| --- | --- | --- |
| `data` | 60s | 含 `dataMeta` |
| `cases` | 300s | pytest 收集 |
| `junit` | 60s | XML 解析 |
| `git` | 180s | status + 历史 |
| `runs` | 300s | Allure 聚合 |

覆盖方式（无需重新打包）：

- `AUTOTEST_BUILD_TIMEOUTS="data=20,cases=600"`：按域覆盖；
- `AUTOTEST_SNAPSHOT_TIMEOUT=120`：一次覆盖所有域（兼容旧名）；
- `AUTOTEST_BUILD_RETRIES=2`、`AUTOTEST_BUILD_RETRY_BACKOFF="0.5,2,5"`；
- 命令行 `--build-timeout <秒>` 覆盖所有域。

预算只决定“一个卡住的 provider 什么时候被杀”，不再是“一次读的耐心”。

## 7. 前端（v1，已废弃）

> 本节的 `E_NOT_READY` / `retryAfterMs` / `builds[]` 前端流程已删除；现行前端见
> `desktop/src/features/workspace/store.ts`（只按 `changed` 重取，`workspace.build`
> 的 `error` 显示错误横幅）。

- 启动：`bootstrapWorkspace(root)` → `project.open` → `workspace.open`（立即返回，带 `builds[]`）→ `loadData()`；`semantic.data` 返回 `E_NOT_READY` 时按 `retryAfterMs` 继续轮询，同时 `workspace.build` 事件会推进 `builds` 状态并直接触发一次读取。data 就绪后 `ensureCases()` / `ensureGit()` 在后台补齐，runs 由运行中心按需取。
- 整页状态：`phase=building` 时显示“正在建立{provider}… 已 Ns / 第 N 次尝试”（每秒刷新计时）；只有 provider 真失败才显示“数据加载失败”，并给出 `code · stage · kind`、`detail`（含 worker 日志尾部）与重试按钮。超时不再用固定 35s 的读 deadline 判定。
- 用例页在 `cases === null` 时显示“正在收集用例索引”，不把 0 条用例当成空结果；失败时显示页面级错误和“重试收集”。Git chip 在 `git === null` 时显示“Git 加载中”，失败后显示真实错误。
- `workspace.changed` 用 `store-core.reduceDelta` 应用；cases `full` 时整体替换，否则按文件合并，`null` 表示删除。data 同理：`kinds.data` 只带变化的文件切片（`full:true` 时整体替换），`applyDataDelta` 合并后展平成 `groups` 供页面读。没有完整基线时，文件级 partial delta 会被忽略，不会把单文件投影当索引。
- `ensureCases()` / `ensureGit()` 会记录请求发起时的版本；请求期间如果 watcher 已推送更新投影，较慢的旧响应会被丢弃，避免覆盖新数据。
- 数据页静态校验在 sidecar 完成：data 投影直接带每个 group 的 `issues`（空组、字段不一致、绑定参数、明文凭据、缺少 desc/id），前端不再遍历所有行；本地草稿仍用 `withIssues` 在渲染前计算。
- 参数行不随投影下发：复制 YAML / YAML 源兜底才调用 `data.rows`（按 group、最多 100 条一批），行缓存按 data 投影版本失效；列表计数、排序、搜索、导出都只读 `rowCount` / `labels` / `issues`。
- 数据表虚拟滚动：只渲染视口内行（实测行高 + overscan），上下用占位行撑高度；键盘上下、选中/上一个/下一个按索引滚动后聚焦，不依赖目标行已在 DOM 里。
- 数据表行使用 `React.memo`，切换选中只重渲染受影响的行；凭据标记复用校验结果，不再在表格渲染时逐行扫描全部参数。
- 源码/YAML 全文由 `useFileSource` / `loadFileContent` 在面板打开时调用 `fs.readText`，按内容版本缓存；
  返回的 `text` 恒为 LF（换行与 BOM 由 sidecar 在写入时按原文件恢复），编辑器与只读片段共用同一次读取。
- `Ctrl+Shift+R` = `workspace.refresh`（用例页 / 测试数据页的页头已不提供按钮，运行中心仍保留）；失败保留旧数据。
- 浏览器预览明确显示「数据通道不可用」。

## 8. 性能基线（v1 实测，仅存档）

数据页首屏只等 YAML 解析；pytest 收集与 Git 已移到后台。下表是本机（Windows / Python 3.13）实测，前几行是 500 文件规模，带「1 万 YAML」的是合成 1 万文件 / 2 万组 / 10 万行规模：

| 场景 | 优化前 | 优化后 |
| --- | --- | --- |
| 48 个测试文件 / 565 条用例，全量 worker | 约 4.8s | 约 1.4s |
| 500 个测试文件 + 500 个 YAML，全量 worker | — | 约 2.2s |
| 其中 pytest 收集 | — | 约 0.95s |
| 其中按文件派生（行/区间/绑定） | 约 1.3s | 约 0.35s |
| 其中 500 个 YAML 解析 | — | 约 0.31s |
| Git 54 个资产文件 | 约 3.2s | 约 0.33s |
| Git 1000 个资产文件（合成仓库） | 约 60s（每文件 2 个 `git log`） | 约 0.7s |
| **data-first**：sidecar 到首个 data 投影（500 YAML + dataMeta） | — | 约 0.42s |
| 首个 cases 投影（500 文件，后台补齐） | — | 约 3.1s |
| Git 投影（500 文件，后台补齐） | — | 约 0.66s |
| 本仓 53 文件 / 688 用例：cases worker（冷 → 热） | — | 1.50s → **18ms** |
| 合成 2000 组 / 2 万行：data 投影 payload | 2.5MB（含 rows） | **约 1.1MB**（无 rows） |
| 同上：`content_version` + `full()` 深拷贝 + JSON | 34 + 49 + 12ms | **16 + 20 + 6ms** |
| 同上：数据页首屏静态校验 | 前端遍历 2 万行 | **sidecar 随投影返回 issues** |
| 本仓 cases 端到端（冷 → 热，新进程） | 1.6–2.2s | **约 0.15s** |
| 合成 200 YAML / 2000 组 / 2 万行：data worker（冷 → 热） | 2.68s | **0.59s → 0.11s** |
| 同上 data 投影 + 版本 + 序列化（2.5MB） | — | 约 0.13s |
| watcher `prime` / 单次 poll（本仓） | 227ms / 117ms | **3–4ms / 3–5ms** |
| 1 万 YAML / 2 万组 / 10 万行：data worker（冷 → 热） | 8.1s → 3.3s | **4.2s → 0.57s** |
| 同上：`group-meta.yaml`（1.7MB / 2 万组）解析 | 0.47s / 每次 | **首次 0.47s，之后按 stat 命中 0.02s** |
| 同上：1000 测试文件 cases worker（冷 → 热） | 6.1s → 1.13s | **5.2s → 0.51s** |
| 同上：support 指纹（1 万 YAML） | 0.95s / 每次 | **0.35s**（只重算 stat 变化的文件） |
| 同上：watcher 单次 poll（1.1 万文件） | 290ms | **57ms** |
| 同上：平铺 1 万文件的数据树构建 | 446ms | **15ms** |
| 同上：改一个 YAML 后 data 投影重建 | 495ms | **33ms** |
| 同上：改动推送的 data delta | 7.7MB / 167ms | **约 1KB / 2ms** |
| 同上：`semantic.data` 的 `full()` 深拷贝 | 252ms | **0.1ms**（共享切片） |
| 同上：前端合并 data delta + 展平 2 万组 | 整体替换 8MB | **2.6ms** |
| 同上：数据树渲染（1 万文件全部展开） | 10021 行 / 20 万节点 | **17 行 / 356 节点** |
| 同上：用例模块树渲染（1 万测试文件全部展开） | 10005 行 / 18 万节点 | **17 行 / 326 节点** |
| `workspace.open`（本仓） | 126ms | **7–8ms** |

已做的关键优化：

- **data-first bootstrap**：`workspace.open` 只等待 data/dataMeta；cases 在后台的第一次 `semantic.cases` 中收集，junit/Git 使用独立 worker plan。数据页不再被 pytest/Git 串行阻塞，Git 失败也不会连带 cases 失败。
- **用例磁盘缓存**：`cases` 全量构建按文件把 unit 写到 `engine/.tmp/semantic-cache/cases.json`。缓存 key 由「支持文件指纹 + 每个测试文件的 `sourceHash` + provider 版本 + `AUTOTEST_ENV`」组成；支持文件包括 engine 下所有非 `test_*.py` 的 Python（conftest、helper、page object、provider 自身）、pytest 配置、`.env`/`environments/` 与 `test_data/**/*.yaml`（`yaml_data` 参数化会读它们）。命中时完全跳过 pytest：改一个测试文件只重收该文件，改公共模块才整库重收；`workspace.refresh`（`Ctrl+Shift+R`）用 `options.force` 绕过缓存并重建。
- **YAML libyaml + data 磁盘缓存**：解析改用 `yaml.load(..., Loader=CSafeLoader)`（无 C 扩展的构建自动回退 `SafeLoader`），合成数据实测解析快约 7x；`data` 单元按 `sourceHash` 缓存到 `data.json`，key 由数据根、provider 文件 hash、PyYAML 版本与 loader 组成。改一个 YAML 只解析该文件，其余命中缓存；`workspace.refresh` 的 `options.force` 同样绕过。
- **data 投影瘦身 + 行懒加载**：投影不再携带 `rows`，改为 `rowCount / labels / secretPaths / issues`；静态校验移到 sidecar（规则与 `data-issues.ts` 对齐，草稿仍本地算），参数行按需 `data.rows`。2 万行合成数据下投影 2.5MB → 1.1MB，`content_version + full 深拷贝 + JSON` 约 95ms → 42ms，首屏也不再遍历所有行；数据表虚拟滚动只渲染视口内的 group。
- **Git 历史缓存**：`git log --name-only` 的结果按 HEAD（远端历史再按远端 ref 的 commit）写入 `engine/.tmp/semantic-cache/git-history.json`。历史对固定 HEAD 是常量，所以保存/改工作区（不提交）只跑 `git status`/`ls-tree`/`ls-files`，不再重扫提交历史；新提交或远端前进自动换 key。
- **watcher 收窄监听根**：`tests`/`data` spec 分别只走 `engine/tests`、`engine/test_data`（`WatchSpec.subdirs`），不再每 800ms 遍历 `output/`（allure 结果）、`logs/`、`.tmp/` 等；`prime` 从 227ms 降到个位数毫秒。
- **Git 批量历史**：`git log --follow` 只能单路径，旧实现为每个资产起 2 个进程（`--follow` 历史 + 远端 `-1`）。现在按 24KB/200 路径分块，用一次流式 `--name-only` 扫描同时得到所有文件的历史；所有文件都够 `historyLimit` 后立即终止进程。未跟踪文件不再进入批量历史（之前会让扫描一直读到 20000 提交上限），批量扫描也不跟踪重命名前的旧路径，详情里的「复制完整 git log」仍保留 `--follow`。
- **用例派生**：pytest item 路径不再逐个 `Path.resolve()`（500 文件曾耗时约 0.8s），改为按唯一路径缓存 `abspath`；每个文件的源码行只 split 一次，AST 只 parse 一次，同时产出定义区间与 `yaml_data` 绑定。
- **缓存落盘一次编码**：`cache.write` 原来用 `json.dump` 流式写（12MB 数据缓存 ≈ 250 万次小 write，约 1.5s），改为 `json.dumps` 后一次写入（约 0.1s）；一次全量扫描若所有单元都命中且没有增删，直接跳过重写。
- **data 按 stat 校验**：`data.json` 里每个单元额外记录 `(mtime_ns, size)`，命中即不再读文件；stat 变了才读内容并按 `sourceHash` 判断是否真的改过。10k 文件的热扫描从「读 1 万个文件 + 2.2s 的 `Path.resolve`」降到纯 stat。
- **`group-meta.yaml` 缓存**：`dataMeta` 单元按 stat 写入 `dataMeta.json`；1.7MB / 2 万组在 PyYAML 里要 0.47s（构造器是纯 Python），命中后降到约 0.02s。
- **支持文件指纹 manifest**：`support-manifest.json` 记录每个支持文件的 `(mtime, size, sha1)`，`support_key` 只重算 stat 变化的文件，key 仍然由内容摘要决定（不是 mtime 决定）。10k YAML 下每次 case 构建从 0.95s 降到 0.35s。
- **watcher 轻量扫描**：热循环不再 `Path(...) / name` + `relative_to` + 每次重建扩展名元组，改为 `os.path` 拼接 + 预计算匹配器；1.1 万文件单次 poll 从 290ms 降到 57ms（占空比约 7%）。

仍然存在的下限与后续方向：

- **pytest 收集是首次成本**：要拿到 allure label、skipif 求值、参数化实例和 `yaml_data` 绑定，必须让 pytest 导入测试模块。磁盘缓存把「第二次启动」变成 ~0.15s（1000 文件约 0.5s），但首次运行、改 conftest/公共模块、按 `Ctrl+Shift+R` 仍要付 1–3s；真实项目 import 更重时更长。
- **Git 状态仍是每次全量**：历史已按 HEAD 缓存，但 `git status`/`ls-tree`/`ls-files` 每次仍要跑；列表只需要 `head`，把 `history` 改成详情页按需 `git.fileHistory` 可再省投影体积。
- **cases 文件级索引**：磁盘缓存命中后仍是整文件 unit；更大规模可做「文件索引 + 按需收集」。
- **data 投影仍随 group 数线性，但默认值和写侧字段已去掉（v2 当前实现）**：v1 记录的「`labels` 随行数增长」已不适用于 v2——schema 的 `labels` 只有环境标签 `env`（`data-group.schema.json`），不再逐行下发。v2 瘦投影的 group 只保留 `name / columns / rowCount / labels / issues / desc / form / bindings`：`id/source` 走 `workspace.unit`，默认值省略，`columns` 只剩 `{name}` 及非默认 `type`/`secret:true`，`bindings` 省略空的可选字段。2000 组、每组 5 个字符串字段的合成投影从 1,107,792 字节降到 490,902 字节（约 -56%）；宿主另按 revision 缓存完整投影为共享 `Arc`，重复 `workspace.get` 不再重建/深拷贝。
- **单文件改动已按文件增量**：data 投影按 YAML 文件切片，每个切片版本 = 数据单元 + `group-meta` 版本 + 引用它的 cases 单元版本。改一个 YAML 只重建该切片（1 万文件约 33ms，未变的切片按引用复用），推送只发该文件（约 1KB）。`group-meta` 或某个测试文件的绑定变了会让相关切片失效；`group-meta` 是全局输入，改它仍会重建所有切片（频率低）。
- **数据页静态校验已从渲染期移走**：issues 在 sidecar 随切片算好并按切片缓存，前端不再遍历行；草稿仍在本地算。
- **两棵结构树都已虚拟化**：`flattenDataTree` / `flattenCaseTree` 把「展开状态下可见的行」压平（`全部数据` / `全部用例`、目录、文件都是一种行），组件只挂视口 + overscan 的行，上下用占位高度撑开；方向键 / Home / End 按行号移动、滚动后再聚焦，不依赖目标行已在 DOM 里；从用例页跳转过来时会自动把目标文件滚进视口。1 万个文件全部展开时：渲染行 10021 → 17，DOM 节点 20 万 → 356；用例模块树 10005 行 / 18 万节点 → 17 行 / 326 节点。虚拟滚动的纯逻辑（`rowWindow` / `nextRowIndex`）抽在 `src/lib/row-window.ts`，两棵树共用并有单测。
- **数据树构建**：`treeEntries` 用 Map 索引建树（平铺 1 万文件 446ms → 15ms）；每次投影变化仍需重建整棵树（约 37ms）。
- **sidecar 常驻内存**：1 万单元 / 10 万行约 130–160MB Python 堆（投影 + 行都在内存里），换来 `data.rows` 的 0–4ms 响应。

## 9. 扩展一个新 provider（v1，已废弃；v2 见清单 + 适配器 `analyze`）

1. 在 `engine/scripts/semantic/` 增加 `compute`，返回 `make_unit(kind, uri, payload, inputs=...)`。
2. 在 `engine/scripts/semantic/worker.py` 的 `run_request` 分派新的 kind。
3. 在 sidecar `services/semantic/model.py` 注册 `ProviderSpec`（file/workspace、include、global_inputs）。
4. 需要前端展示时，在 `SemanticStore` 增加投影与 delta 分支，并在 `features/workspace/types.ts` 定义形状。
5. 补 `engine/tests/unit/test_semantic_*.py` 与 sidecar `tests/test_semantic_store.py`。

## 10. 安全边界（v1 记录，部分仍适用）

- sidecar 只通过 stdio 与宿主通信，不监听网络端口；文件读取统一走 `FileService` 的 root 校验。
- semantic worker / pytest 子进程使用环境变量白名单（`AUTOTEST_*`、`PYTHON*`、`GIT_*` 与系统必需项），不再继承启动 shell 里的任意 token。
- 打开项目仍会执行 pytest 收集（包括 `conftest.py`），这是本地开发工具的信任边界；目前没有 Workspace Trust，不应把来源不可信的仓库作为项目打开。
- `inspect_project_path` 可扫描用户可读的任意绝对目录，仅在 WebView 内容可信时使用。
