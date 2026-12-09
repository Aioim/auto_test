# 文件服务 + 文件监听 + 语义 provider 数据访问层

> 组件：`desktop/sidecar/autotest_core`、`engine/scripts/semantic*`、`desktop/src/features/workspace`
> 状态：已落地（协议 v2）
> 替代：`reload_snapshot` 整包快照 / `desktop/src/features/**/data/*.ts` 编译期快照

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
        ▲ request(JSON 文件) / response(units)
        │
desktop/sidecar/autotest_core
  ├─ services/files.py      FileService：路径校验、stat/hash/readText/list、LRU
  ├─ services/watch.py      PollingWatcher：stat 指纹、防抖、批量、溢出降级
  ├─ services/semantic/     ProviderSpec / Unit / Store / 投影 / 增量
  └─ services/workspace.py  装配、生命周期、单飞、事件推送
        ▲ JSON-RPC over stdio（rpc / rpc:event）
        │
desktop/src/features/workspace
  ├─ client.ts      语义/文件 RPC 客户端
  ├─ store-core.ts  纯 reducer（Node 单测）
  ├─ store.ts       useSyncExternalStore + 事件桥 + 项目生命周期
  └─ file-source.ts 按需源码/YAML 缓存（hooks 在 use-file-source.ts）
```

## 3. 语义单元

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

## 4. 失效与重算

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

- watcher 启动时先 `prime()`：已有文件算基线，不产生「全部 created」的假事件。
- 防抖默认 350ms、轮询 800ms；可用 `AUTOTEST_WATCH_INTERVAL_MS` / `AUTOTEST_WATCH_DEBOUNCE_MS` 调整。
- 单次 files 请求超过 20 个文件自动升级为 `mode=all`。
- 计算期间文件变化：worker 返回 `stale`，sidecar 丢弃对应 unit 并最多重排 2 次。

## 5. RPC（协议 v2）

| 方法 | 说明 |
| --- | --- |
| `workspace.open` | 打开当前项目工作区，启动监听并后台构建基线 |
| `workspace.status` | 阶段、版本、监听、计数、最近错误 |
| `workspace.refresh` | 强制全量重建（可指定 kinds） |
| `workspace.close` | 停止监听并清缓存 |
| `semantic.cases/data/git/runs` | 取投影；`since` 命中返回 `unchanged` |
| `semantic.delta` | 按 since 版本补漏 |
| `fs.stat/readText/list` | 只读文件服务，root = `engine` / `project` |
| `watch.start/stop/status` | 监听控制与诊断 |
| `run.attachment` | 按需读取 Allure 附件（限制在结果目录，≤16MB） |

事件：

| type | 载荷 |
| --- | --- |
| `fs.changed` | 低层文件变化（诊断） |
| `workspace.changed` | 推送 delta；cases 按文件，data/git/runs 按域 |
| `workspace.error` | 重算失败；旧投影保留 |
| `workspace.closed` | 工作区关闭 |
| `run.started/log/finished` | 运行事件（不变） |

错误码沿用 `E_*`，新增 `E_NOT_FOUND / E_NOT_DIR / E_OUTSIDE_ROOT / E_TOO_LARGE / E_BINARY / E_INVALID_PATH / E_WORKSPACE_CLOSED`；`WORKSPACE_FAILED=-32004`，`FS_FAILED=-32011`。

## 6. 失败处理

| 场景 | 行为 |
| --- | --- |
| 没有 sidecar / 浏览器预览 | `E_NO_PROVIDER`，页面显示不可用，不加载假数据 |
| engine 缺失 | `project.open` healthy=false；工作区报 `E_NO_PROVIDER` |
| 一个测试文件收集失败 | 该文件 unit 带 `collection-error`，其它文件正常 |
| 坏 YAML / YAML 日期等非 JSON 值 | 该文件跳过或值转 ISO 字符串，其它文件正常 |
| 机器没有 Git | git unit 降级为 `available: false`，不阻断 cases/data |
| worker 超时/退出 | 保留旧投影，批次最多重排 2 次后 `workspace.error`；`workspace.refresh` 会抛错而不是假成功 |
| 项目切换 | sidecar 关闭旧工作区（含取消在跑的 worker）；前端串行 bootstrap，旧 workspaceId 的事件被丢弃 |
| 侧栏断开 | 前端标记错误；下次调用会懒启动新 sidecar 并重新 bootstrap |

## 7. 前端

- 启动：`bootstrapWorkspace(root)` → `project.open` → `workspace.open` → 并行取 cases/data/git；runs 由运行中心按需取。
- `workspace.changed` 用 `store-core.reduceDelta` 应用；cases `full` 时整体替换，否则按文件合并，`null` 表示删除。
- 源码/YAML 全文由 `useFileSource` 在面板打开时调用 `fs.readText`，按内容版本缓存。
- `Ctrl+Shift+R` / 页头「重新扫描」= `workspace.refresh`；失败保留旧数据。
- 浏览器预览明确显示「数据通道不可用」。

## 8. 性能基线

首屏耗时主要在 engine worker：pytest 收集、按文件派生、Git、YAML 解析。500 文件规模下的实测（Windows / Python 3.13 / 本机）：

| 场景 | 优化前 | 优化后 |
| --- | --- | --- |
| 48 个测试文件 / 565 条用例，全量 worker | 约 4.8s | 约 1.4s |
| 500 个测试文件 + 500 个 YAML，全量 worker | — | 约 2.2s |
| 其中 pytest 收集 | — | 约 0.95s |
| 其中按文件派生（行/区间/绑定） | 约 1.3s | 约 0.35s |
| 其中 500 个 YAML 解析 | — | 约 0.31s |
| Git 54 个资产文件 | 约 3.2s | 约 0.33s |
| Git 1000 个资产文件（合成仓库） | 约 60s（每文件 2 个 `git log`） | 约 0.7s |
| sidecar 到首个 cases 投影（500 文件） | — | 约 2.4s |

已做的两项关键优化：

- **Git 批量历史**：`git log --follow` 只能单路径，旧实现为每个资产起 2 个进程（`--follow` 历史 + 远端 `-1`）。现在按 24KB/200 路径分块，用一次流式 `--name-only` 扫描同时得到所有文件的历史；所有文件都够 `historyLimit` 后立即终止进程。未跟踪文件不再进入批量历史（之前会让扫描一直读到 20000 提交上限），批量扫描也不跟踪重命名前的旧路径，详情里的「复制完整 git log」仍保留 `--follow`。
- **用例派生**：pytest item 路径不再逐个 `Path.resolve()`（500 文件曾耗时约 0.8s），改为按唯一路径缓存 `abspath`；每个文件的源码行只 split 一次，AST 只 parse 一次，同时产出定义区间与 `yaml_data` 绑定。

仍然存在的下限与后续方向：

- **pytest 收集是硬下限**：要拿到 allure label、skipif 求值、参数化实例和 `yaml_data` 绑定，必须让 pytest 导入测试模块。真实项目模块 import 更重时，500 文件可能超过 2s；再往下需要「磁盘 unit 缓存 + 启动后台校验」，用内容 hash 命中时跳过收集，属于后续增量。
- **Git 历史仍按全量资产计算**，但列表只需要 `head`；把 `history` 改成详情页按需 `git.fileHistory` 可再省一次历史扫描和一部分投影体积。
- **bootstrap 仍是一个 worker 请求**（cases/data/junit/git 同批返回）；若希望 cases 先出现，可把 git 拆到第二批并让它异步补推送。
- **投影重建仍是整域**：任意 cases 变化都会重建 cases+data 投影（data 依赖 cases 的绑定）。500 文件规模约百毫秒级；更大规模可改为按文件增量维护投影。

## 9. 扩展一个新 provider

1. 在 `engine/scripts/semantic/` 增加 `compute`，返回 `make_unit(kind, uri, payload, inputs=...)`。
2. 在 `engine/scripts/semantic/worker.py` 的 `run_request` 分派新的 kind。
3. 在 sidecar `services/semantic/model.py` 注册 `ProviderSpec`（file/workspace、include、global_inputs）。
4. 需要前端展示时，在 `SemanticStore` 增加投影与 delta 分支，并在 `features/workspace/types.ts` 定义形状。
5. 补 `engine/tests/unit/test_semantic_*.py` 与 sidecar `tests/test_semantic_store.py`。

## 10. 安全边界

- sidecar 只通过 stdio 与宿主通信，不监听网络端口；文件读取统一走 `FileService` 的 root 校验。
- semantic worker / pytest 子进程使用环境变量白名单（`AUTOTEST_*`、`PYTHON*`、`GIT_*` 与系统必需项），不再继承启动 shell 里的任意 token。
- 打开项目仍会执行 pytest 收集（包括 `conftest.py`），这是本地开发工具的信任边界；目前没有 Workspace Trust，不应把来源不可信的仓库作为项目打开。
- `inspect_project_path` 可扫描用户可读的任意绝对目录，仅在 WebView 内容可信时使用。
