# V4 · 目录即运行单元

> **归档说明**：V4 的代码与“测试目录”页面已回退到旧版。本文件保留 V4 实现完成时的最终契约，供后续重新引入时参考；下文“已完成”“已删除”等状态描述均指 V4 当时的状态，不代表当前工作区。
>
> 状态：核心、CLI、Tauri 类型化命令和桌面端“测试目录”页面已实现；旧的
> “项目 + 引擎绑定 + 自动分析 + Sidecar/引擎打包”链路已删除。
>
> 本文件记录已落地的契约，避免实现再次回到“项目 + 根 + 引擎绑定”。

## 1. 核心模型

- 用户选择一个测试目录，目录 ID 稳定（`d-<时间>-<随机>`），不依赖路径哈希。
- 项目锚点（`anchor`）用于默认 `cwd`；仓库根（`envRoot`）作为向上搜索虚拟环境的边界。
- 工具状态、缓存、结果和事件插件全部在应用数据目录（默认 `%LOCALAPPDATA%/autotest-v4`，可用 `--state-dir` / `AUTOTEST_V4_STATE` 覆盖）。
- 测试目录本身不产生 `.autotest`、`__pycache__` 或 `.pytest_cache`（由工具写入的部分）。

## 2. 状态布局

```text
<state>/dirs.json
<state>/dirs/<dirId>/
  run.lock
  run.owner
  cache/{pytest,pyc}
  runs/<runId>/
    run.json
    events.jsonl
    run.log
    junit.xml        # --junit 时
<state>/plugins/autotest_runner/autotest_runner.py
<state>/plugins/autotest_runner/launcher.py
```

## 3. 环境解析

顺序：显式解释器 -> `AUTOTEST_PYTHON` -> 显式 launcher -> 项目虚拟环境（选中目录向上到 `envRoot`）-> 激活环境（`VIRTUAL_ENV` / `CONDA_PREFIX`）-> 全局 Python。

- 显式解释器失效、项目虚拟环境存在但没有 pytest/版本不满足时会失败，**不会静默降级到全局 Python**。
- 探测命令在状态目录中执行，避免导入项目根的 `sitecustomize.py` / `pytest.py`。
- 默认要求 Python ≥ 3.11、pytest ≥ 7.0。

## 4. 运行

宿主通过状态目录里的 launcher 运行 pytest：

```text
python <state>/plugins/autotest_runner/launcher.py [targets] [filters] [pytest args]
  -o cache_dir=<state>/dirs/<id>/cache/pytest
  --autotest-events <runDir>/events.jsonl
  --autotest-selected <selectedDir>
```

- 缓存重定向而不是禁用 `cacheprovider`，`--lf` 仍可用。
- `PYTHONPYCACHEPREFIX` 指向状态目录，字节码不写入项目。
- 默认 `cwd` 是项目锚点；选中根目录时尊重 `testpaths`；选中子目录时显式传该目录。
- 插件以事件流作为主结果；JUnit 只是可选导出。
- launcher 按绝对路径加载插件，再恢复项目目录到 `sys.path`，项目同名模块不会遮蔽宿主插件。
- Windows 用 Job Object 绑定运行时进程树，超时/取消直接终止整个 job；创建或绑定失败时回退到复制的进程句柄 + `taskkill`，其他平台仍走直接子进程句柄/pid + 平台树终止。命令 worker 把 `Child` 交给退出等待线程，自己用 `Condvar` 等待退出/取消/超时（适配器运行由 `run.finished` 通知回调唤醒），不再每 20ms 轮询。
- 宿主异常退出留下的 `running` 记录会在下一次查看历史时改为 `interrupted`。
- 运行锁使用 OS 文件锁，宿主进程结束后自动释放；`run.owner` 只记录所属运行。

## 5. 退出码与状态

| 状态 | 退出码 |
|---|---|
| `passed` | 0 |
| `failed` | 1 |
| `no-tests` | 2（`--allow-no-tests` 为 0） |
| `env-error` | 3 |
| `error` | 4 |
| `canceled`（用户/超时） | 130 / 124 |
| `interrupted`（宿主崩溃恢复） | 历史显示，不产生 CLI 退出 |

## 6. 已完成

已完成：

- `v4::anchor` / `v4::dirs` / `v4::env` / `v4::events` / `v4::plugin` / `v4::runner` / `v4::audit`。
- `autotest` CLI：`run`（含 `--json`、`--junit`、`--audit-writes`、`--print-command`）、`rerun`、`env`、`add`、`list`、`results`、`cases`、`remove`、`relocate`、`doctor`。
- 事件插件、缓存重定向、祖先虚拟环境、根/子目录目标策略、失败关闭环境选择、运行锁与恢复。
- Tauri 命令：`host_v4_list/add/remove/relocate/env/run/cancel/results/cases`。
- React“测试目录”页：添加目录、查看候选解释器、运行/取消、重跑失败、最近一次运行的用例与收集错误详情。
- 桌面端只有“测试目录”页；项目/引擎绑定、用例/数据/运行中心、自动分析、Sidecar、
  旧 host-core 模块、`desktop/engines` 与旧前端测试已删除。
- 事件插件与 launcher 源码随 host-core 编译内嵌（`v4/autotest_runner.py`、`v4/autotest_launch.py`），不再打包独立引擎目录。
- CLI 已可独立构建（`npm run build:cli`）；桌面端不再需要旧 sidecar/引擎资源。
