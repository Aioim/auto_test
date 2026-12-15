# AutoTest Desktop（V5）

Tauri 2 + React 19 + Vite + Tailwind + shadcn/ui 客户端，Rust 宿主在 `host-core` 中实现 V5 工作区、扫描、语义索引、编辑和 pytest 运行。

## 目录

```text
desktop/
├── src/                    # React 页面
│   ├── features/structure/ # 工作区/作用域、运行时、扫描、环境与 Git 状态
│   ├── features/v5-cases/  # 用例索引、模板新建、批量运行
│   ├── features/v5-data/   # 数据组、行、绑定、校验、数据模板
│   ├── features/v5-editor/ # 源码编辑器、草稿、自动保存、历史、撤销/重做
│   └── features/v5-runs/   # 运行中心、详情、日志、对比、套件/步骤
├── src-tauri/              # Tauri 壳和 V5 命令；窗口 chrome/打开路径辅助命令
├── host-core/              # 无 Tauri 依赖的 Rust 宿主核心
├── tests/                  # Node 纯逻辑测试
└── package.json
```

`desktop/sidecar`、`desktop/resources/engines` 和内置引擎包已删除；应用运行时不启动 sidecar，也不读取引擎清单、注册表或信任记录。

## 开发

```bash
cd desktop
npm install

npm run dev          # 仅前端
npm run tauri:dev    # Tauri 窗口
npm run build        # 前端产物
npm run check        # typecheck + lint + 前端测试 + vite build
```

宿主机测试：

```bash
cargo test --manifest-path host-core/Cargo.toml --lib
cargo check --manifest-path src-tauri/Cargo.toml --locked
```

`npm run check` 当前运行 5 个 Node 测试文件：`flush-registry`、`structure-view`、`v5-cases`、`v5-data`、`v5-runs`。

## V5 页面

- **结构**：添加/切换/扫描/重定位工作区，`Workspace → Component → TestScope` 树，作用域运行时、配置来源、扫描和语义分析入口。
- **用例**：按语义索引搜索/筛选用例，查看元数据、源码片段、最近运行结果；支持内置 pytest 模板新建用例、勾选批量运行和打开源码编辑器。
- **测试数据**：按数据组浏览 YAML 行、列、绑定、校验问题、secret 遮罩；支持内置模板新建单组 YAML。
- **运行中心**：按工作区和作用域聚合规范 Run 记录，支持日志、重跑、取消、运行对比、按文件分组的套件视图、阶段结果、report sections 和附件；测试代码可把文件写入 `AUTOTEST_ATTACHMENTS_DIR`。
- **设置**：只保留主题、快捷键和技术栈说明；不再有引擎/适配器状态或启动按钮。

编辑器支持作用域边界读写、乐观锁冲突、草稿、自动保存、关窗 flush、保存快照历史与“撤销保存”，以及多步文本撤销/重做。语义索引需由用户显式分析；分析会加载 conftest/测试模块，但不会执行测试用例。

## 状态与日志

V5 状态目录由 `AUTOTEST_STATE_DIR` 覆盖；Windows 默认 `%LOCALAPPDATA%\autotest`。目录内保存工作区索引、作用域语义索引、草稿、编辑快照、运行记录、锁和适配器脚本。旧 `projects.json`、`.autotest`、`engine` 资源均不读取。

Tauri 日志默认写入 `<appLogDir>/desktop.log`（Windows 通常在 `%LOCALAPPDATA%\<identifier>\logs`），按 2MB 滚动、保留 3 份；写入前会脱敏用户目录路径。旧 `export_diagnostics` 命令已移除。

## 开发环境注意

- `npm run tauri:dev` 使用 `.tauri-dev-config.json`，把应用数据放到 `src-tauri/target/debug/app-data`，避免本机 WebView2 用户数据目录的权限/沙箱问题。
- 如果 WebView2 白屏，开发配置已为窗口加 `additionalBrowserArgs: "--no-sandbox"`；该配置只影响开发，发布包不加。`--config` 会整体替换窗口数组，修改 `tauri.conf.json` 窗口字段时要同步 `.tauri-dev-config.json`。
- `vite.config.ts` 固定在 `127.0.0.1:1420`；不要改成 `localhost`，否则 Windows WebView2 可能只连 IPv6 而失败。
- 旧 CodeMirror 依赖已从 `package.json` 和 `package-lock.json` 移除；V5 源码编辑器使用受控文本编辑器，源码不依赖 CodeMirror。
- `Cargo.lock`/`package-lock` 使用锁定安装；不要只改 `package.json` 而不更新锁文件。

## 文档

- [V5 方案](../docs/v5-workspace-solution.md)
- [V5 实施状态](../docs/v5-implementation-status.md)
- [V5 仓库布局](../docs/repository-layout.md)
