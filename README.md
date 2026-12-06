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
```

Tauri / shadcn 结构与后续 sidecar 接线见 [`desktop/README.md`](desktop/README.md)。

## 文档

- [`engine/README.md`](engine/README.md)：Python 引擎完整文档
- [`desktop/README.md`](desktop/README.md)：桌面客户端
- [`docs/repository-layout.md`](docs/repository-layout.md)：仓库布局与路径规则
- [`docs/`](docs/)：用例管理、测试数据、客户端设计

> `docs/code-review-*`、`docs/superpowers/*` 等是迁移前的历史记录，路径仍按旧布局；定位当前文件请以本 README 和 `docs/repository-layout.md` 为准。
