# 文档索引

## 当前 V5 文档

- [V5 方案与架构](v5-workspace-solution.md)：工作区模型、扫描、语义、编辑、运行、清理边界。
- [V5 实施状态](v5-implementation-status.md)：已完成项、测试证据、设计偏差和已知限制。
- [V5 仓库布局](repository-layout.md)：目录、状态目录、适配器释放和 CI。
- [桌面端说明](../desktop/README.md)：页面、开发、构建和 WebView2/端口注意事项。
- [根 README](../README.md)：项目入口和快速开始。

## 历史文档

以下文档记录 V4 引擎、sidecar、旧引擎清单/信任、旧项目配置、旧运行中心或迁移前页面原型，仅供追溯，不代表当前文件路径和运行时：

- 引擎、sidecar 与宿主：`engine-extensibility-v2*.md`、`engine-plugin-solution.md`、`engine-v2-implementation-status.md`、`host-architecture-v3.md`、`pluggable-engine-design.md`、`sidecar-protocol.md`、`workspace-data-layer.md`、`v4-directory-runner.md`、`checkpoint-status.md`。
- 项目配置与旧页面：`project-path-config-design.md`、`project-config-*`、`case-management-*`、`data-catalog-*`、`test-data-*`、`case-page-review-*`、`run-center-page.md`。
- 迁移过程记录：`case-data-reload-design.md`、`tauri-reload-command-plan.md`、`git-backed-case-management.md`、`git-status-and-case-ux-2026-12-06.md`、`tauri-react-shadcn-client.md`、`reusable-client-design.md`、`sme-test-data-solution.md`、`test-data-db-strategy.md`、`test-platform-client-design.md`。
- 代码与页面评审：`code-review*.md`、`frontend-code-review-*`、`case-page-review-*`、`test-data-page-review-*` 等。

其他资料：`hermes-agent-advanced-learning-path.md` 为通用学习指南，不属于 V5 架构或运行时文档。

V5 不读取旧引擎清单、注册表、信任记录、`projects.json` 或 `.autotest`。如果历史文档中的路径、命令或协议与当前代码冲突，以当前 V5 文档和代码为准。
