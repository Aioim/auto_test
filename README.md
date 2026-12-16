# auto_test

V5 桌面自动化测试工作台：基于 Tauri 2 + React 19 + Rust，直接管理 pytest 工作区、语义索引、源码/测试数据和运行记录。

V4 的 Python 引擎、sidecar、引擎清单、注册表、信任记录和旧项目描述文件已不在运行时路径中。当前桌面端只使用 V5 工作区状态和 V5 Tauri 命令。

原引擎的分析链路另精简保留在 `engines/builtin-pytest/`（仅清单 + 分析适配器，不含模板、`src/`、`pages/` 或旧工具脚本）。V5 宿主当前使用 `desktop/host-core/src/v5/adapters/pytest/` 的内嵌适配器，尚未加载该包。

## 目录

```text
auto_test/
├── desktop/                # Tauri 2 + React 客户端
│   ├── src/                # V5 页面：结构、用例、测试数据、编辑器、运行中心
│   ├── src-tauri/          # Tauri 壳；仅注册 V5 命令
│   ├── host-core/          # Rust 宿主核心（不依赖 Tauri）
│   ├── tests/              # 前端纯逻辑测试
│   └── README.md
├── engines/
│   └── builtin-pytest/     # 精简 pytest 引擎分析包（清单 + 分析适配器；V5 暂未加载）
├── docs/                   # V5 设计、状态与历史记录
│   ├── v5-workspace-solution.md
│   ├── v5-implementation-status.md
│   └── README.md           # 文档索引
├── browser-extension/      # 独立 MV3 扩展，不参与桌面端运行
├── .github/workflows/      # desktop + host-core 两段 CI
└── README.md
```

`engine/`、`desktop/sidecar/`、`desktop/resources/engines/` 和 `desktop/scripts/pack_engine.py` 已删除。`engines/builtin-pytest/` 是独立保留的精简分析包，V5 当前不加载、也不会自动打包它。`engine_bak/` 如果存在于本地，只是备份，不参与构建、运行或测试。

## 快速开始

桌面端需要 Node.js 22+；运行 Tauri 需要 Rust 工具链。宿主不会自动安装项目依赖。要运行用户项目中的 pytest，目标环境需提供 Python 3.11+ 和 pytest 7.0+。

```bash
cd desktop
npm install
npm run dev          # 只启动前端
npm run tauri:dev    # 启动 Tauri 窗口
npm run check        # typecheck + lint + 前端测试 + vite build
```

宿主机测试：

```bash
cargo test --manifest-path desktop/host-core/Cargo.toml --lib
cargo check --manifest-path desktop/src-tauri/Cargo.toml --locked
```

## V5 能力

- **工作区与作用域**：`Workspace → Component → TestScope` 模型；Git-aware 扫描、嵌套仓库/子模块、可选 `autotest.toml` 覆盖、缺失目录保留和稳定 ID。
- **运行时**：显式运行时优先，其次项目 venv，再全局 PATH；失败关闭；原生 pytest 配置解析与来源指纹。
- **语义索引**：pytest 动态收集 + AST 补充用例元数据；YAML 数据组、行、绑定、静态数据校验、凭据遮罩；收集期校验 `yaml_data` 缺失绑定。
- **编辑与模板**：作用域内的文件读取、边界写入、乐观锁，草稿、自动保存、关窗 flush、保存快照历史、多步文本撤销/重做、语法校验；用例模板和数据组模板新建文件。
- **运行**：V5 pytest 事件流 + JUnit 降级；作用域运行锁、取消/超时/进程树终止、跨进程取消、心跳与中断恢复；每次运行后按 50 次/2GB 自动保留。
- **运行中心**：筛选、日志、重跑、取消、运行对比、按文件分组的套件视图、阶段/分段输出、附件预览、批量勾选用例运行。
- **清理**：旧前端页面、旧 Tauri 命令、旧 host-core 模块和旧引擎资源已删除；设置页只保留主题、快捷键和技术栈说明。

## 状态目录

V5 状态默认位于本机用户目录：

- Windows：`%LOCALAPPDATA%\autotest`
- macOS：`~/Library/Application Support/autotest`
- Linux：`$XDG_STATE_HOME/autotest` 或 `~/.local/state/autotest`

可用 `AUTOTEST_STATE_DIR` 覆盖。目录内保存工作区索引、各作用域状态、语义索引、草稿、编辑快照、运行记录、锁和释放的 pytest 适配器。V5 不读取 `projects.json`、`.autotest`、旧引擎清单或旧适配器状态。

## 文档

- [V5 方案与架构](docs/v5-workspace-solution.md)
- [V5 实施状态与验证](docs/v5-implementation-status.md)
- [V5 仓库布局](docs/repository-layout.md)
- [桌面端开发说明](desktop/README.md)
- [文档索引](docs/README.md)

旧引擎、sidecar、引擎清单/信任和 V4 页面文档仍可能保留在 `docs/` 中作为历史记录；它们不代表当前实现。当前设计以上面的 V5 文档为准。
