# autotest CLI（V4）

> **归档说明**：V4 CLI 源码已随 V4 回退移除。本文件保留 V4 实现当时的构建与用法，供后续重新引入时参考。

## 构建

```text
cargo build --manifest-path desktop/cli/Cargo.toml
```

依赖已锁定在 `desktop/cli/Cargo.lock`。离线环境可加 `--offline`。

## 快速使用

```text
autotest run D:\projects\my-tests
autotest run D:\projects\my-tests --python D:\projects\my-tests\.venv\Scripts\python.exe
autotest run                      # 使用当前目录
autotest run --json               # 机器可读摘要
autotest run --print-command      # 只查看命令与环境
autotest rerun D:\projects\my-tests
autotest env D:\projects\my-tests --all
autotest results D:\projects\my-tests --latest
autotest cases D:\projects\my-tests
```

常用选项：

- `--target <NODEID>`：只运行指定用例/文件，可重复。
- `--python <PATH>` / `--launcher <CMD>`：显式解释器或启动器前缀（例如 `"py -3"`）。
- `--pytest-arg <ARG>`：透传 pytest 选项，可重复（例如 `--pytest-arg=-n --pytest-arg=auto`）。
- `--junit[=<PATH>]`：同时生成 JUnit 报告。
- `--audit-writes`：记录测试代码对目录的写入。
- `--isolated`：忽略 `addopts`、清空 `PYTEST_ADDOPTS`。
- `--project-cache`：保留项目内的 `.pytest_cache`（显式选择写入测试目录）。
- `--allow-no-tests`：无用例时返回 0。
- `--state-dir <DIR>`：覆盖应用状态目录（默认 `%LOCALAPPDATA%/autotest-v4`）。

运行中按 Ctrl-C 会取消当前运行并返回 130。

目录登记与结果默认写入应用状态目录，不写入测试目录。`run` 首次执行会自动登记目录；`add` 可以显式登记。

退出码：0 通过，1 有失败，2 无用例，3 环境错误，4 内部错误，64 用法错误，124 超时，130 取消。
