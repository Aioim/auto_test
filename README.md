# auto_test

自动化测试引擎 + Tauri 桌面客户端。仓库按两个平级项目组织：

```text
auto_test/
├── engine/                 # Python 引擎：pytest / Playwright / 数据与配置
│   ├── src/
│   ├── pages/
│   ├── tests/
│   ├── scripts/
│   ├── environments/
│   ├── test_data/
│   ├── pyproject.toml
│   └── README.md           # Python 引擎的完整文档
├── desktop/                # Tauri 2 + React + shadcn/ui 客户端
├── docs/                   # 设计与方案文档
├── browser-extension/      # 独立的 MV3 浏览器扩展
├── .github/workflows/      # CI
└── .pre-commit-config.yaml
```

## 能力概览

- **Python 引擎**：pytest + Playwright，页面对象模型、YAML 数据驱动、智能登录、Allure 报告、API/DB/视觉测试与配置加密。
- **桌面客户端**：用例管理、测试数据、项目配置与运行中心；用例/数据页统一为四栏（模块树 → 源码 → 列表 → 常驻详情），Git 状态按文件粒度展示，带 AI 面板与深浅色主题。
- **运行中心**：只读聚合 `engine/output/allure-results`，把 Allure 结果还原成一次运行（用例、套件、耗时、跳过原因、stdout、产物）；展开用例可看描述、标签、步骤树、前置/后置 fixture、参数、链接、错误信息与 trace、附件内容（文本/JSON 内联，图片按需读取预览），日常排查不需要再 `allure open`；列表 + 概览/用例/套件三页签，支持搜索、状态、排序、套件筛选与分页；命令/环境/Git 未记录时如实显示，不猜测。
- **项目配置**：项目配置页只展示当前选中的项目，每个项目可独立维护多组代码、测试数据与测试用例路径，支持路径新增 / 编辑 / 删除 / 启停；路径支持绝对路径、项目根相对路径或独立基准目录，不要求目录都在项目根下；语言引擎、测试框架与数据格式由桌面端扫描目录自动识别，无需手工配置；项目切换与新增在标题栏下拉中完成，新建项目时可直接登记三条初始测试路径，也可从项目根或项目外目录自动发现推荐路径（适合刚克隆或多仓库项目）。配置带版本号并做加载期自动修复。
- **实时数据层**：sidecar 用文件服务（路径校验、按需读文本、内容版本）+ 轮询文件监听 + 每文件语义 provider（用例 / YAML 数据组 / Git / 运行）替代整包快照；改完 `engine/tests/**` 或 `engine/test_data/**` 后列表、源码、行号、数据绑定与 Git 状态按文件增量更新，不重启、不丢筛选和选中；源码/YAML 全文在打开面板时按需读取。
- **浏览器扩展**：独立的 MV3 项目，与引擎、客户端解耦。
- **Sidecar 引擎**：`desktop/sidecar/autotest-core` 以 NDJSON + JSON-RPC 2.0 over stdio 暴露项目、工作区语义数据、文件服务、Git 与 pytest 运行能力；日志只走 stderr，不开端口。

## 路径约定

- `engine/` 是 Python 工程根，`PROJECT_ROOT` 指向 `engine/`。
- **所有 Python 命令默认在 `engine/` 下执行**；`environments/`、`test_data/`、`output/`、`logs/`、`.env` 都相对于 `engine/`。
- **pre-commit 在仓库根执行**；CI 的 `run` 步骤默认 `working-directory: engine`。
- Git 中持久化的用例/数据路径是**仓库相对路径**，包含 `engine/` 前缀。客户端展示时可以去掉该前缀，但索引、API 和提交必须使用完整路径。
- `desktop/sidecar` 不复制 Python 引擎；sidecar 只依赖标准库，通过子进程调用 `engine/scripts/*.py`；打包时把 `engine/src` 加入 `--paths` 以便后续方法直接 import。

## 快速开始

### Python 引擎

```bash
cd engine
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
pip install -c requirements.lock -e ".[dev,db]"

pytest -m "not e2e and not network and not db"
```

完整安装、配置、Allure、e2e 与排障说明见 [`engine/README.md`](engine/README.md)。

### 桌面客户端

```bash
cd desktop
npm install
npm run dev          # 只跑前端
npm run tauri:dev    # Tauri 窗口
npm run build        # 前端产物
npm run check        # tsc strict + oxlint + 前端单测 + vite build
```

Tauri / shadcn 结构与 sidecar 协议见 [`desktop/README.md`](desktop/README.md)。

### Sidecar 引擎（autotest-core · JSON-RPC 2.0）

```bash
cd desktop/sidecar
python -m autotest_core --call ping
python -m autotest_core --list-methods
python -m autotest_core          # 服务模式：stdin/stdout NDJSON
```

- 只依赖 Python 标准库，通过子进程调用 `engine/scripts/semantic_worker.py`；
- 方法覆盖项目打开、工作区语义数据、文件服务、Git、pytest 运行与事件流；
- Tauri 侧 `rpc` 命令懒启动 sidecar；协议见 [`docs/sidecar-protocol.md`](docs/sidecar-protocol.md)。

### 数据层（文件服务 + 文件监听 + 语义 provider）

桌面端不再有编译期数据快照，也不再有「一次扫描返回整包 JSON」的通道：

- `engine/scripts/semantic_worker.py` 按文件产出语义单元（用例、YAML group、Git、运行）；
- sidecar 的 FileService 负责路径校验与按需读取，PollingWatcher 监听 `tests/`、`test_data/`、`.git` 与 Allure 结果；
- 前端 `features/workspace` 保存按文件的投影，`workspace.changed` 只推送变化的文件/域；
- 页头「重新扫描」（`Ctrl+Shift+R`）强制全量重建；失败时旧数据继续可读。

纯浏览器 `npm run dev` 没有 sidecar 通道，会明确显示「数据通道不可用」，不再内置演示数据。

## 文档

- [`engine/README.md`](engine/README.md)：Python 引擎完整文档
- [`desktop/README.md`](desktop/README.md)：桌面客户端
- [`docs/repository-layout.md`](docs/repository-layout.md)：仓库布局与路径规则
- [`docs/workspace-data-layer.md`](docs/workspace-data-layer.md)：文件服务 / 文件监听 / 语义 provider 的设计与协议
- [`docs/sidecar-protocol.md`](docs/sidecar-protocol.md)：autotest-core 的 JSON-RPC 2.0 契约、方法表、事件与错误码
- [`docs/project-path-config-design.md`](docs/project-path-config-design.md)：项目路径配置的数据结构、存储与校验规则
- [`docs/run-center-page.md`](docs/run-center-page.md)：运行中心的数据来源、聚合规则与页面结构
- [`docs/case-data-reload-design.md`](docs/case-data-reload-design.md)、[`docs/tauri-reload-command-plan.md`](docs/tauri-reload-command-plan.md)：历史整包快照方案（已被 workspace 数据层取代）
- [`docs/`](docs/)：用例管理、测试数据、客户端设计

> `docs/code-review-*`、`docs/superpowers/*` 等是迁移前的历史记录，路径仍按旧布局；定位当前文件请以本 README 和 `docs/repository-layout.md` 为准。
