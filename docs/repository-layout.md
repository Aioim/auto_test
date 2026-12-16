# 仓库布局与路径约定

## 1. 目录

```text
auto_test/
├── engine/                 # Python 引擎（pytest / Playwright / 配置 / 数据）
│   ├── src/
│   ├── pages/
│   ├── tests/
│   ├── scripts/
│   ├── environments/
│   ├── test_data/
│   ├── output/             # gitignore：运行产物
│   ├── logs/               # gitignore：日志
│   ├── .env                # gitignore：本机凭据
│   ├── .env.example
│   ├── pyproject.toml
│   ├── requirements.lock
│   └── README.md
├── engines/
│   └── builtin-pytest/     # 随桌面发布的内置引擎包（清单 + 分析适配器 + semantic providers）
├── desktop/                # Tauri 2 + React 客户端
│   ├── src/
│   ├── src-tauri/
│   └── sidecar/            # Python JSON-RPC 薄层，复用 engine/
├── docs/
├── browser-extension/      # 独立 MV3 项目
├── .github/workflows/      # CI
├── .pre-commit-config.yaml
└── README.md
```

`engine/` 与 `desktop/` 是平级项目，不存在 `desktop/` 嵌套在 Python 工程里的情况。
`engines/builtin-pytest/` 是内置引擎包的唯一正式来源：只包含清单和分析适配器，
不包含用例生成模板、框架库 `src/`/`pages/` 或项目资产。`engine/` 仍是完整的 Python
开发/示例工程，不整体随桌面安装包发布；`desktop/src-tauri/target/**/engines/builtin-pytest`
是构建产物，不提交。

## 2. Python 路径

- `engine/` 是 Python 工程根；`src/config/path.py` 由自身位置推导 `PROJECT_ROOT`，即 `engine/`。
- `environments/`、`test_data/`、`output/`、`logs/`、`.env`、`backups/` 都相对 `engine/` 解析。
- 所有 Python 命令默认在 `engine/` 下执行：

```bash
cd engine
pytest
ruff check .
mypy src pages tests scripts
```

- pre-commit 在仓库根执行：

```bash
pre-commit install
pre-commit run --all-files
```

## 3. Git / 客户端路径

- Git 中持久化的用例、数据目录、配置路径是**仓库相对路径**，包含 `engine/` 前缀，例如：
  - `engine/tests/api/user/create_user.case.yaml`
  - `engine/test_data/catalog.yaml`
  - `engine/test_data/baseline/<version>/manifest.json`
- 客户端可以在展示层去掉 `engine/` 前缀（模块树显示 `tests/api/user`），但索引、API、提交和运行 pin 必须保存完整仓库路径。
- `case_id` 与文件路径解耦；移动文件走 Git PR，不改变 `case_id`。
- 项目配置页登记的项目根路径与代码 / 数据 / 用例路径当前是本机配置（localStorage），不写入 Git；相对路径以项目根路径为基准，和本节“仓库相对路径”是两套概念。迁移到 `autotest.yaml` 时再按需转成仓库相对路径。

## 4. CI 与产物

- `.github/workflows/ci.yml` 的 `run` 步骤使用 `working-directory: engine`。
- `desktop` 与 `rust` job 覆盖为 `working-directory: desktop`；`rust` job 运行两 crate 的
  `cargo fmt --check`、host-core 测试与 src-tauri `cargo check`（Linux 上安装 Tauri 系统依赖）。
- `actions/upload-artifact` 的 `path` 仍相对仓库根，因此必须写 `engine/...`：
  - `engine/coverage.xml`
  - `engine/output/allure-results`
  - `engine/output/screenshots`
  - `engine/output/videos`
  - `engine/output/traces`
- `AUTOTEST_ALLURE__RESULTS_DIR` 等配置值保持 `output/...` 的相对形式，由 `PROJECT_ROOT=engine/` 解析。

## 5. Python sidecar（仅 parity 测试参照）

- `desktop/sidecar` 仅用于 `desktop/host-core` 的 parity 对照，生产运行时不启动、不打包；
  它不复制 Python 引擎，只依赖标准库，通过 stdio 子进程调用引擎包里的适配器
  （内置引擎是 `engines/builtin-pytest/scripts/adapter_v2.py`）。
- 参照实现开发时 `cd desktop/sidecar` 后 `python -m autotest_core`。引擎不再靠路径推断：清单在
  `engines/builtin-pytest/autotest.engine.yaml`，项目配置（根 + 解释器）在 `<appData>/projects.json`，项目里的
  `.autotest/autotest.project.yaml` 仅兼容读取（内置引擎项目不再生成；项目根下的同名文件是旧位置，不再读取），
  Python 参照实现仍保留注册表 `<appData>/engines-v2.json`；生产宿主已不读写引擎注册表、
  信任记录或项目级引擎绑定，`appData` 默认 `%APPDATA%\autotest-core`；
  `AUTOTEST_BUILTIN_ENGINE` / `AUTOTEST_APP_DATA` 可覆盖内置引擎目录与应用数据目录。
  `AUTOTEST_PYTHON` 既是启动参照 sidecar 的解释器，也是引擎 `{python}` 解析的第一优先
  （其后依次是项目 `.venv`、引擎 `.venv`、当前解释器、PATH）。
- PyInstaller 打包时把 `../../engine/src` 加入 `--paths`（当前 sidecar 不 import engine，保留给后续方法）。
- 协议、方法表与错误码见 `docs/sidecar-protocol.md`（历史/测试契约）；生产宿主命令层在
  `desktop/src-tauri/src/host/mod.rs`，Tauri 不再启动 sidecar。

## 6. 历史文档

`docs/code-review-2026-12-03.md`、`docs/code-review-2026-12-04.md`、`docs/superpowers/*` 等是迁移前的历史记录，其中路径仍按旧布局，不代表当前文件位置。当前布局以本文和根 `README.md` 为准。
