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
- **桌面客户端**：用例管理、测试数据两页统一为四栏（模块树 → 源码 → 列表 → 常驻详情），Git 状态按文件粒度展示，带 AI 面板与深浅色主题。
- **运行时快照**：Tauri 窗口内可「重新加载」用例、测试数据、源码与 Git 状态，不重启、不丢筛选和选中；首屏仍用编译期快照，没有 Python 环境也能打开。
- **浏览器扩展**：独立的 MV3 项目，与引擎、客户端解耦。

## 路径约定

- `engine/` 是 Python 工程根，`PROJECT_ROOT` 指向 `engine/`。
- **所有 Python 命令默认在 `engine/` 下执行**；`environments/`、`test_data/`、`output/`、`logs/`、`.env` 都相对于 `engine/`。
- **pre-commit 在仓库根执行**；CI 的 `run` 步骤默认 `working-directory: engine`。
- Git 中持久化的用例/数据路径是**仓库相对路径**，包含 `engine/` 前缀。客户端展示时可以去掉该前缀，但索引、API 和提交必须使用完整路径。
- `desktop/sidecar` 复用 `../../engine/src`，不要复制 Python 引擎。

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
npm run check        # tsc strict + oxlint + vite build
```

Tauri / shadcn 结构与后续 sidecar 接线见 [`desktop/README.md`](desktop/README.md)。

### 数据重新加载

桌面端有两套数据来源：打包进 bundle 的**编译期快照**（首屏、离线可用）和 Tauri 命令返回的**运行时快照**。

- 在 Tauri 窗口点页头「重新加载」或按 `Ctrl+Shift+R`：`reload_snapshot` 调 `engine/scripts/export_snapshot.py` 扫描一次 `engine/`，返回 `{version, cases, data, git, warnings}`，前端一次性替换用例、源码、行号、数据组与 Git 状态。
- `version` 是排除 `generatedAt` 的内容哈希；与上次相同则直接返回 `unchanged`，不启动 Python 进程。
- 单次扫描 8 秒超时；`E_IO` / `E_TIMEOUT` 自动重试 3 次（300 / 900 / 2700 ms），失败时保留旧数据并在页头说明原因。
- 纯浏览器 `npm run dev` 没有 IPC 通道，会明确提示「当前为内置快照，无法重新加载」；此时改完 `engine/` 需重新生成快照并重启。

重新生成首屏快照（输出 `desktop/src/features/**/data/*.ts`）：

```bash
cd engine
.venv\Scripts\python scripts\export_case_index.py
.venv\Scripts\python scripts\export_git_status.py
```

测试数据的内嵌快照 `test-data-index.ts` 目前仍是手写文件；运行时快照由 `export_snapshot.py` 统一产出。

## 文档

- [`engine/README.md`](engine/README.md)：Python 引擎完整文档
- [`desktop/README.md`](desktop/README.md)：桌面客户端
- [`docs/repository-layout.md`](docs/repository-layout.md)：仓库布局与路径规则
- [`docs/case-data-reload-design.md`](docs/case-data-reload-design.md)：重新加载的触发方式、刷新范围与失败处理
- [`docs/tauri-reload-command-plan.md`](docs/tauri-reload-command-plan.md)：`reload_snapshot` 命令的实现方案
- [`docs/`](docs/)：用例管理、测试数据、客户端设计

> `docs/code-review-*`、`docs/superpowers/*` 等是迁移前的历史记录，路径仍按旧布局；定位当前文件请以本 README 和 `docs/repository-layout.md` 为准。
