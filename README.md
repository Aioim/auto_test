# auto_test

自动化测试引擎 + Tauri 桌面客户端。仓库包含 Python 引擎工程、随包发布的内置引擎包和桌面客户端：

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
├── engines/
│   └── builtin-pytest/     # 随桌面发布的内置引擎包（唯一正式来源）
│       ├── autotest.engine.yaml
│       └── scripts/        # 分析适配器 + semantic providers
├── desktop/                # Tauri 2 + React + shadcn/ui 客户端
├── docs/                   # 设计与方案文档
├── browser-extension/      # 独立的 MV3 浏览器扩展
├── .github/workflows/      # CI
└── .pre-commit-config.yaml
```

## 能力概览

- **Python 引擎**：pytest + Playwright，页面对象模型、YAML 数据驱动、智能登录、Allure 报告、API/DB/视觉测试与配置加密。
- **桌面客户端**：用例管理、测试数据、项目配置与运行中心；用例/数据页统一为四栏（模块树 → 源码 → 列表 → 常驻详情），两页的源码列默认就是编辑器（CodeMirror 6，停顿后自动保存、乐观锁冲突三选），交互一致；编辑器只读写磁盘原文——`fs.readText` 统一返回 LF，保存时由宿主按原文件恢复逐行换行与 BOM，光标与字形同源、不被自动保存或外部推送挪走；数据页的凭据遮罩只作用于只读片段，Git 状态按文件粒度展示，带 AI 面板与深浅色主题。
- **引擎（只支持 pytest，无管理页）**：内置 `builtin-pytest` 随包发布，是应用级能力而不是项目配置的一部分：打开 pytest 项目（或配置了根的目录）时自动使用，用户不需要注册、选择、绑定或写 `autotest.engine.yaml`，宿主也不保留引擎注册表、信任记录或项目级绑定字段；既没有配置根也没有 pytest 用例的目录按只读打开。项目页只读展示引擎版本、能力 profile 与本机解释器；解释器在「项目配置」里自动选择或手动探测（含 poetry/conda/pyenv）。内置引擎包在 `engines/builtin-pytest/`，只带清单、分析适配器和语义 provider，不包含用例生成模板、`src/`、`pages/` 或独立运行工具的脚本。
- **运行中心**：只读展示宿主运行账本（每次运行一条）；左侧运行记录列表只保留状态、名称、时间、通过/失败/跳过计数与耗时，右侧「用例 / 套件 / 日志」三页签——用例页签支持搜索、状态、套件筛选、排序与分页，展开用例只看账本真实提供的错误/跳过原因、trace、stdout、步骤与附件（文本/JSON 内联，图片按需读取预览）；日志页签集中放运行命令、run.log 与运行产物；没有记录的字段不伪造，重复的概览信息已移除。
- **项目配置**：事实来源是「项目配置」（根 + 本机 Python 解释器），存在应用数据目录；内置引擎项目不再生成 `.autotest/autotest.project.yaml`，旧版本留下的文件仅兼容读取（应用数据还没有根时用来补根），手工改没有意义。根由用户在页面里增删（类型 / id / 项目相对路径），**不**按 `tests/`、`test_data/`、`src/` 这类引擎约定目录发现——引擎的目录结构不代表项目的测试用例 / 测试数据结构。页头提供「体检 / 重新读取 / 打开项目」；项目卡展示根路径与运行状态；「运行环境」卡只读展示内置引擎与解释器；根按代码 / 用例 / 数据分组，逐个显示相对路径、绝对路径与可写性；体检（`project.validate`）逐项检查引擎、解释器、工具链、根目录、pytest 配置与 Git（存在旧项目文件时也会检查），只在用户点击时才探测工具链；最近项目可直接切换。项目根目录的旧 `autotest.project.yaml` 已不再读取，页内会提示删除。项目切换在标题栏下拉完成；新增项目走同一处的「添加项目…」：先填测试路径（项目根目录）与代码路径，然后在测试路径下查找测试用例、Page 与测试数据目录并预填，仍可手工增删（不配置引擎，pytest 项目自动使用内置引擎），填了根就先保存配置再打开。
- **实时数据层**：宿主（Rust）用文件服务（路径校验、按需读文本、内容版本）+ 轮询文件监听 + 每文件语义 provider（用例 / YAML 数据组 / Git / 运行）替代整包快照；改完 `engine/tests/**` 或 `engine/test_data/**` 后列表、源码、行号、数据绑定与 Git 状态按文件增量更新，不重启、不丢筛选和选中；源码/YAML 全文在打开面板时按需读取。
- **浏览器扩展**：独立的 MV3 项目，与引擎、客户端解耦。
- **Python sidecar（仅测试参照）**：`desktop/sidecar/autotest-core` 以 NDJSON + JSON-RPC 2.0 over stdio 暴露历史协议，仅保留为 `desktop/host-core` parity 测试的参照实现；生产运行时不会启动，也没有 legacy `rpc` 命令。

## 路径约定

- `engine/` 是 Python 工程根，`PROJECT_ROOT` 指向 `engine/`。
- `engines/builtin-pytest/` 是随桌面发布的内置引擎包的唯一正式来源，目录结构与取舍见该目录的 README；`engine/` 是完整的 Python 开发/示例工程，不整体随包发布。`desktop/src-tauri/target/**/engines/builtin-pytest` 只是构建产物，不提交。
- **所有 Python 命令默认在 `engine/` 下执行**；`environments/`、`test_data/`、`output/`、`logs/`、`.env` 都相对于 `engine/`。
- **pre-commit 在仓库根执行**；CI 的 `run` 步骤默认 `working-directory: engine`。
- Git 中持久化的用例/数据路径是**仓库相对路径**，包含 `engine/` 前缀。客户端展示时可以去掉该前缀，但索引、API 和提交必须使用完整路径。
- 项目配置（根 + 解释器）是**单机配置**，存在应用数据目录；引擎不属于项目配置。项目里的 `.autotest/` 放旧版生成物（`autotest.project.yaml`，仅兼容读取）与编辑备份（`edits/`），已在 `.gitignore` 与写入禁区里，不参与扫描、不进版本库。
- `desktop/sidecar` 是 parity 测试参照实现，不复制 Python 引擎、不参与生产打包；它只依赖标准库，通过子进程调用 `engines/builtin-pytest/scripts/adapter_v2.py`。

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

Tauri / shadcn 结构见 [`desktop/README.md`](desktop/README.md)，生产宿主架构见 [`docs/host-architecture-v3.md`](docs/host-architecture-v3.md)。

### Python sidecar（仅 parity 测试参照）

仅用于 `desktop/host-core` 的对照测试；生产运行时不会启动，也没有 legacy `rpc` 命令。

```bash
cd desktop/sidecar
python -m autotest_core --call ping
python -m autotest_core --list-methods
python -m autotest_core          # 服务模式：stdin/stdout NDJSON
```

- 只依赖 Python 标准库，通过子进程调用 `engines/builtin-pytest/scripts/adapter_v2.py`；
- 参照实现保留项目级引擎绑定、注册表、信任与 descriptor 自动生成等旧语义，这些**不是**生产宿主行为；
- 协议文档见 [`docs/sidecar-protocol.md`](docs/sidecar-protocol.md)（已标注历史/测试用途）。

### 数据层（文件服务 + 文件监听 + 语义 provider）

桌面端不再有编译期数据快照，也不再有「一次扫描返回整包 JSON」的通道：

- 引擎适配器按文件产出语义单元（用例、YAML group、Git、运行）；
- 宿主的文件服务负责路径校验与按需读取，轮询监听器监听项目的根、全局输入与运行结果；
- 前端 `features/workspace` 保存按文件的投影，`workspace.changed` 只推送变化的文件/域；
- `Ctrl+Shift+R` 强制全量重建（用例页与测试数据页头不再保留「重新扫描」按钮）；失败时旧数据继续可读。

纯浏览器 `npm run dev` 没有宿主通道，会明确显示「数据通道不可用」，不再内置演示数据。

## 文档

- [`engine/README.md`](engine/README.md)：Python 引擎完整文档
- [`desktop/README.md`](desktop/README.md)：桌面客户端
- [`docs/repository-layout.md`](docs/repository-layout.md)：仓库布局与路径规则
- [`docs/workspace-data-layer.md`](docs/workspace-data-layer.md)：文件服务 / 文件监听 / 语义 provider 的设计与协议
- [`docs/sidecar-protocol.md`](docs/sidecar-protocol.md)：Python 参照实现的 JSON-RPC 2.0 历史/测试契约、方法表、事件与错误码
- [`docs/host-architecture-v3.md`](docs/host-architecture-v3.md)：生产宿主（Rust）与适配器（进程）分层、迁移阶段与验收
- [`docs/project-path-config-design.md`](docs/project-path-config-design.md)：项目路径配置的数据结构、存储与校验规则
- [`docs/project-config-ui-review.md`](docs/project-config-ui-review.md)：项目配置页的现状审视与优化方案（含布局原型）
- [`docs/run-center-page.md`](docs/run-center-page.md)：运行中心的数据来源、聚合规则与页面结构
- [`docs/case-data-reload-design.md`](docs/case-data-reload-design.md)、[`docs/tauri-reload-command-plan.md`](docs/tauri-reload-command-plan.md)：历史整包快照方案（已被 workspace 数据层取代）
- [`docs/`](docs/)：用例管理、测试数据、客户端设计

> `docs/code-review-*`、`docs/superpowers/*` 等是迁移前的历史记录，路径仍按旧布局；定位当前文件请以本 README 和 `docs/repository-layout.md` 为准。
