# 仓库布局与路径约定（V5）

## 1. 目录

```text
auto_test/
├── desktop/                    # Tauri 2 + React 客户端
│   ├── src/
│   │   ├── features/structure/ # 工作区、组件、作用域、运行时、扫描
│   │   ├── features/v5-cases/  # 语义用例、模板、批量运行
│   │   ├── features/v5-data/   # 数据组、行、绑定、校验
│   │   ├── features/v5-editor/ # 源码编辑、草稿、历史、撤销
│   │   └── features/v5-runs/   # 运行中心、对比、套件/步骤
│   ├── src-tauri/              # Tauri 壳与 V5 命令
│   ├── host-core/              # Rust 宿主核心（无 Tauri 依赖）
│   └── tests/                  # Node 纯逻辑测试
├── engines/
│   └── builtin-pytest/         # 精简 pytest 引擎分析包（清单 + 分析适配器；V5 暂未加载）
├── docs/                       # V5 设计与历史文档
│   ├── v5-workspace-solution.md
│   ├── v5-implementation-status.md
│   └── README.md               # 当前/历史文档索引
├── browser-extension/          # 独立 MV3 项目，不参与桌面端运行
├── .github/workflows/ci.yml    # desktop + host-core CI
└── README.md
```

V5 已删除旧 Python 引擎工程、sidecar、内置引擎资源和旧项目描述路径。运行时不存在 `engine/`、`desktop/sidecar/`、`desktop/resources/engines/` 依赖。原分析链路精简后保留为 `engines/builtin-pytest/`（仅清单、分析适配器和 semantic providers；不含模板、`src/`、`pages/`、`pyproject.toml`、独立工具脚本或缓存），它目前不在 V5 运行时路径里：V5 使用 [第 4 节](#4-语义适配器) 所述的 `desktop/host-core/src/v5/adapters/pytest/` 内嵌适配器，也不随安装包复制该目录。`engine_bak/` 若存在只是本机备份，不参与构建、运行或测试。

## 2. 工作区与路径

- 用户在结构页登记工作区根目录；扫描结果模型是 `Workspace → Component → TestScope`。
- 工作区 ID、组件 ID、作用域 ID 稳定保存；目录移动由用户显式重定位，缺失目录保留并标记。
- 相对路径以工作区根为基准；作用域内的 `testPaths`、`dataRoots` 和可编辑的 `codeRoots` 是 V5 文件写边界。
- 规范路径、绝对路径、`..`、拒绝目录和符号链接逃逸由 V5 文件层拒绝。
- 允许项目通过可选的 `autotest.toml` 覆盖扫描结果；不读取 `.autotest`、`projects.json`、引擎清单、注册表或信任记录。

## 3. 状态目录

- `AUTOTEST_STATE_DIR` 是唯一的显式状态目录覆盖。
- 默认位置：
  - Windows：`%LOCALAPPDATA%\autotest`
  - macOS：`~/Library/Application Support/autotest`
  - Linux：`$XDG_STATE_HOME/autotest`，否则 `~/.local/state/autotest`
- 状态目录内包含 `workspaces.json`、各工作区/作用域的状态、语义 `analysis.json`/`summary.json`、草稿、编辑快照、运行记录、锁和释放的 pytest 适配器。
- V5 不迁移旧状态；schema 版本不匹配时明确报错。

## 4. 语义适配器

- 宿主把 `desktop/host-core/src/v5/adapters/pytest/` 中的脚本释放到状态目录的 `adapters/v5-pytest-<N>/`。
- 适配器版本通过 `ADAPTER_VERSION` 记录在语义索引和运行记录中；版本变化会让旧索引标记为过期。
- 适配器使用作用域选定的项目运行时执行；语义收集和时间戳/缓存写入状态目录，不向项目写宿主缓存、`.pytest_cache` 或结果文件。

## 5. CI 与验证

- CI 当前只有 desktop 与 host-core 两段，不再运行 Python 引擎或 sidecar 测试。
- desktop：`npm ci` 后执行 `npm run check`（typecheck、lint、5 个 Node 测试文件、vite build）。
- host-core：CI 在仓库根创建 Python 3.11 `.venv`，安装 `pytest` 和 `pytest-xdist`，再执行
  `cargo test --manifest-path desktop/host-core/Cargo.toml --lib`。xdist 集成测试在
  本地没有 xdist 时跳过；CI 环境会实际执行。
- 运行测试产物仍在各工作区的 V5 状态目录，不参与 Git。

## 6. 文档

当前 V5 文档以 `docs/v5-workspace-solution.md`、`docs/v5-implementation-status.md` 和本文为准。旧引擎、sidecar、引擎清单/信任和 V4 页面文档属于历史记录，见[文档索引](README.md)。
