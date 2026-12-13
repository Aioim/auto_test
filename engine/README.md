# auto_test 引擎（`engine/`）

## 项目简介

本目录是 auto_test 的 Python 引擎，基于 Python + Playwright + pytest 构建，负责配置、页面对象、API/DB/视觉测试、日志与安全能力。仓库根还有平级目录：`desktop/`（Tauri 客户端）、`docs/`、`browser-extension/` 等。

> 本文所有命令默认在 `engine/` 下执行；`environments/`、`test_data/`、`output/`、`logs/`、`.env` 都相对于本目录。仓库根目录说明见 [`../README.md`](../README.md)。

### 核心特性

- **智能环境检测**：自动检测 CI/CD、容器、操作系统等环境并进行优化配置
- **多环境支持**：内置开发、测试、预发布、生产环境配置管理
- **Page Object Model**：标准化的页面对象设计模式
- **高级日志系统**：支持多级别日志、结构化日志、日志轮转
- **安全管理**：环境变量加密、密钥管理
- **数据驱动测试**：支持 YAML 数据文件驱动测试
- **视觉验证**：截图对比、元素级截图
- **多格式报告**：支持 Allure、HTML、JUnit 等多种报告格式
- **性能监控**：测试执行性能监控
- **智能登录**：自动管理登录状态，支持多环境和多用户
- **错误监控**：捕获页面弹窗、控制台错误、网络请求失败等
- **数据库操作**：支持 MySQL、PostgreSQL、SQLite 等常见数据库

## 快速开始

### 环境要求

- Python 3.11+
- 支持的操作系统：Windows、macOS、Linux

### 安装步骤

1. **克隆项目**

```bash
git clone <repository-url>
cd auto_test
cd engine
```

2. **安装依赖**

```bash
# 基础依赖：playwright / pydantic / allure / requests / sqlalchemy 等
pip install -e .

# 开发依赖（pytest / ruff / mypy / pre-commit）
pip install -e ".[dev]"

# 按需安装可选依赖（默认不再拉取 100MB+ 的图形栈与数据库驱动）
pip install -e ".[db]"        # MySQL + PostgreSQL 驱动
pip install -e ".[visual]"    # 视觉回归：opencv-python / scikit-image
pip install -e ".[all]"       # 全量（CI 或本地全功能）

# 复现已验证的版本组合（lock 是 -c 约束文件，不是 -r 安装列表）
pip install -c requirements.lock -e ".[dev]"
```

> 说明：`opencv-python` / `scikit-image` / `psycopg2-binary` 已从必装依赖移到
> `extras`。未安装视觉栈时，`VisualValidator` 会在实例化时给出明确提示，
> 其余模块不受影响。
>
> ⚠️ **视觉回归必须安装 `[visual]`**：默认配置是 `algorithm: ssim`，缺少
> `scikit-image` 时视觉校验会返回 `status="error"`（用例失败），**不会**
> 降级成 MSE 后"通过"——MSE 在 0-255 量纲下对局部改动几乎无感，降级等于
> 让视觉回归静默失效。若确实要用 MSE，请在环境 YAML 里显式写
> `visual.algorithm: mse`。

3. **配置环境变量**

复制 `.env.example` 文件为 `.env` 并根据实际情况修改：

```bash
cp .env.example .env
# 编辑 .env 文件
```

4. **安装 Playwright 浏览器**

```bash
playwright install chromium
# 需要 e2e 失败录像时再装 ffmpeg（否则自动降级为不录制）
playwright install ffmpeg
```

5. **安装 Git 钩子（可选但推荐）**

```bash
# 在仓库根执行（.pre-commit-config.yaml 位于仓库根）
cd ..
pre-commit install
pre-commit run --all-files

# 手动跑类型检查钩子（manual stage；自动使用 engine/.venv 的解释器）
pre-commit run mypy --all-files --hook-stage manual
cd engine
```

> 本地钩子已改成纯 Python 实现（`engine/scripts/check_no_env_commit.py` /
> `engine/scripts/run_mypy.py`），**不再依赖 bash**：Windows 上没装 Git Bash
> 时钩子也能正常工作；mypy 钩子也不再依赖 PATH 里恰好是项目 venv。

### 运行测试

```bash
# 运行所有测试
pytest

# 运行特定测试文件
pytest tests/unit/test_cache_utils.py

# 运行特定标记的测试
pytest -m smoke
pytest -m "not slow"

# 只跑单元/接口（跳过需要浏览器或公网的用例）
pytest -m "not e2e and not network and not db"

# 运行 e2e（真实浏览器 + 公网；点了 marker 才会跑）
pytest tests/e2e -m e2e

# Allure 结果目录由 settings.allure.results_dir 决定（默认 output/allure-results），
# 可用 --alluredir 或 AUTOTEST_ALLURE__RESULTS_DIR 覆盖
pytest
allure generate output/allure-results -o output/allure-report
allure open output/allure-report
```

## 项目结构

```
engine/                    # Python 工程根；仓库根还有 desktop/、docs/
├── environments/          # 环境配置文件
│   ├── alpha.yaml         # 内测环境
│   ├── base.yaml          # 基础配置
│   ├── beta.yaml          # 公测环境
│   └── prod.yaml          # 生产环境
├── pages/                 # 页面对象层
│   ├── components/        # 可复用组件（附着于页面的局部 UI，无独立 URL）
│   │   ├── __init__.py
│   │   └── login_page.py
│   ├── __init__.py
│   ├── baidu_page.py      # 百度搜索页（含选择器与页面对象）
│   └── base_page.py       # 基础页面类
├── src/                   # 源代码
│   ├── api_client/        # API 测试客户端
│   │   ├── __init__.py
│   │   └── client.py
│   ├── auth/              # 认证和登录管理
│   │   ├── __init__.py
│   │   └── smart_login.py
│   ├── config/            # 配置管理
│   │   ├── __init__.py
│   │   ├── env_loader.py  # 环境变量加载器
│   │   ├── locators_i18n.py # 国际化定位器
│   │   ├── path.py        # 路径管理
│   │   ├── settings.py    # 配置设置
│   │   └── yaml_loader.py # YAML配置加载器
│   ├── core/              # 核心功能
│   │   ├── __init__.py
│   │   ├── cache_utils.py       # 浏览器状态缓存工具
│   │   ├── login_cache.py       # Token 缓存管理
│   │   ├── network_capture.py   # 网络请求捕获
│   │   ├── screenshot.py        # 截图工具
│   │   ├── table_helper.py      # 表格操作助手
│   │   └── visual_validator.py  # 视觉验证工具
│   ├── data/              # 数据管理
│   │   ├── __init__.py
│   │   ├── data_faker.py  # 测试数据生成
│   │   ├── db_helper.py   # 数据库操作
│   │   └── yaml_cases_loader.py # YAML测试用例加载
│   ├── logger/            # 日志系统
│   │   ├── __init__.py
│   │   ├── core.py              # 核心日志器
│   │   ├── filters.py           # 日志过滤器
│   │   ├── formatters.py        # 格式化器
│   │   ├── handlers.py          # 处理器
│   │   ├── helpers.py           # 辅助工具
│   │   ├── lazy.py              # 延迟初始化
│   │   ├── masking.py           # 敏感信息脱敏
│   │   └── metrics.py           # 性能指标
│   ├── monitoring/        # 错误监控
│   │   ├── __init__.py
│   │   └── error_monitor.py     # 页面错误监控装饰器
│   ├── security/          # 安全管理
│   │   ├── __init__.py
│   │   ├── env_encryptor.py     # 环境变量加密
│   │   ├── key_rotator.py       # 密钥轮换
│   │   ├── secret_str.py        # 安全字符串类型
│   │   ├── secrets_manager.py   # 密钥管理器
│   │   └── secure_env_loader.py # 安全环境加载器
│   ├── utils/             # 通用工具
│   │   ├── __init__.py
│   │   ├── allure_attachment.py # Allure 报告附件
│   │   └── file_utils.py        # 文件工具
│   └── __init__.py
├── scripts/               # 独立脚本（不参与包安装）
│   ├── semantic/                 # 语义 provider（cases/data/junit/git/runs）
│   ├── semantic_worker.py        # sidecar 调用：按文件/工作区产出 units
│   ├── export_run_index.py       # Allure 聚合（运行中心；semantic/runs 复用）
│   ├── generate_allure_report.py # 生成 Allure 报告（消费 settings.allure.report_dir）
│   ├── generate_login_state.py  # 生成登录态缓存
│   ├── log_monitor.py           # 实时日志泄露监控（常驻进程）
│   └── verify_security_log.py   # security.log 自检
├── test_data/             # 测试数据
│   ├── group-meta.yaml    # 数据组人工元信息（desc / sources）
│   └── test_cases/
│       ├── login_cases.yaml   # 登录测试用例
│       ├── login_page.yaml    # 登录页配置
│       └── test_cases.yaml    # 通用测试用例
├── tests/                 # 测试用例
│   ├── api/               # API 测试
│   │   ├── __init__.py
│   │   ├── conftest.py
│   │   └── test_example.py
│   ├── e2e/               # 端到端测试（真实浏览器）
│   │   ├── __init__.py
│   │   ├── conftest.py
│   │   └── test_baidu_search.py
│   ├── unit/              # 单元测试
│   │   ├── __init__.py
│   │   ├── test_baidu_page.py
│   │   ├── test_base_page.py
│   │   ├── test_cache_utils.py
│   │   ├── test_config.py
│   │   ├── test_db_helper.py
│   │   ├── test_lazy_logger.py
│   │   ├── test_login_page.py
│   │   └── ...
│   ├── __init__.py
│   └── conftest.py        # pytest 全局配置（--env、Allure 目录、YAML 数据驱动）
├── requirements.lock           # 已验证版本组合
├── README.md
└── pyproject.toml         # 项目配置（依赖/extras/pytest/ruff/mypy）
```

仓库根（与 `engine/` 平级）还有 `desktop/`、`docs/`、`browser-extension/`、`.github/workflows/ci.yml`、`.pre-commit-config.yaml` 和 `.gitignore`。

## 核心模块

### 1. 环境管理

`src/config/` 目录提供智能环境检测和配置加载功能：

- **env_loader.py**：自动检测 CI/CD 环境、容器环境和操作系统，并进行相应的优化配置
- **yaml_loader.py**：从 YAML 文件加载配置，支持多环境配置
- **settings.py**：基于 Pydantic 的配置管理，提供类型安全的配置访问
- **locators_i18n.py**：提供页面元素文本的多语言映射功能
- **path.py**：管理项目路径，提供统一的路径访问

### 2. 页面对象模型

`pages/` 目录实现了标准化的 Page Object Model：

- **base_page.py**：基础页面类，组合 11 个 Mixin 提供导航、元素操作、断言、滚动等通用方法
- **components/**：可复用组件，如头部导航、侧边栏等
- **baidu_page.py**：示例页面实现，选择器以模块级常量定义在页面类上方，展示 POM 最佳实践

### 3. 认证管理

`src/auth/` 目录提供智能登录和认证管理功能：

- **smart_login.py**：智能登录管理，自动处理登录状态，支持缓存和多环境

浏览器状态缓存和 Token 缓存已统一到 `src/core/cache_utils.py`；`login_cache.py` 是
保留历史导入路径的薄兼容层（`get_token` / `save_token` / `TokenCache` / `TOKEN_CACHE_DIR` 仍可用）。

### 4. 数据管理

`src/data/` 目录提供数据处理和生成功能：

- **data_faker.py**：基于 Faker 的测试数据生成器，支持生成各种类型的测试数据
- **yaml_cases_loader.py**：YAML 测试用例加载器，支持从 YAML 文件加载测试数据
- **db_helper.py**：数据库操作助手，支持 MySQL、PostgreSQL、SQLite 等常见数据库

### 5. 核心功能

`src/core/` 目录提供核心功能模块：

- **screenshot.py**：高级截图功能，支持页面截图、元素截图、高亮标注等
- **visual_validator.py**：视觉验证工具，支持图像比较和视觉回归测试
- **network_capture.py**：网络捕获工具，支持捕获和分析网络请求
- **cache_utils.py**：浏览器登录状态与 Token 缓存统一实现（filelock、TTL、原子写、严格校验）
- **login_cache.py**：Token 缓存薄兼容层，实际实现位于 `cache_utils.py`
- **table_helper.py**：表格操作助手，支持表格数据的提取和验证

### 6. 错误监控

`src/monitoring/` 目录提供错误监控功能：

- **error_monitor.py**：错误监控装饰器/上下文管理器，支持捕获页面弹窗、控制台错误、网络请求失败等。
  `tests/e2e/conftest.py` 提供可选的 `error_monitor` fixture（在用例签名中声明即启用）。

日志泄露监控是常驻进程工具，已移到 `scripts/log_monitor.py`：

```bash
python scripts/log_monitor.py --log-dir ./logs
```

### 7. 日志系统

`src/logger/` 目录提供高级日志功能：

- **core.py**：核心日志器，统一日志入口
- **masking.py**：敏感信息自动脱敏（password、token、secret 等字段）
- **filters.py**：日志过滤器，支持按级别/模块过滤
- **formatters.py**：日志格式化器，支持结构化输出
- **handlers.py**：日志处理器，支持文件轮转、控制台输出等
- **helpers.py**：日志辅助工具
- **lazy.py**：延迟初始化日志，提高性能
- **metrics.py**：性能指标日志

### 8. API 客户端

`src/api_client/` 目录提供 API 测试客户端：

- **client.py**：API 测试客户端，支持自动重试（指数退避）、断言链式调用、请求/响应敏感信息过滤

### 9. 安全管理

`src/security/` 目录提供安全相关功能：

- **secrets_manager.py**：密钥管理器，统一管理各类密钥
- **env_encryptor.py**：环境变量加密工具
- **key_rotator.py**：密钥轮换机制
- **secret_str.py**：安全字符串类型（Pydantic `SecretStr`），自动从日志/序列化中排除
- **secure_env_loader.py**：安全环境变量加载器

### 10. 通用工具

`src/utils/` 目录提供通用工具函数：

- **allure_attachment.py**：Allure 报告附件工具
- **file_utils.py**：文件操作工具（哈希、路径判断、gitignore 规则匹配、文件查找）

## 与桌面客户端的接口

桌面端的首屏数据与「重新加载」都由本目录的脚本产出：

| 脚本 | 输出 | 用途 |
|------|------|------|
| `scripts/semantic_worker.py` | JSON（`--request` / `--out`） | 语义 provider worker：`cases` / `data` / `dataMeta` / `junit` / `git` / `runs` 单元 |
| `scripts/export_run_index.py` | `RunIndex`（JSON 调试） | Allure 聚合；脚本自包含（自带 `build_index()`），运行中心的数据由 sidecar 账本产出 |
| `scripts/semantic/cases.py` | units | pytest 收集 + AST 行号/绑定，一个测试文件一条 unit |
| `scripts/semantic/data.py` | units | YAML group + group-meta 解析 |
| `scripts/semantic/junit.py` | unit | 最近 junit → `lastRun` |

```bash
cd engine
# 手工调试一个语义请求
.venv\Scripts\python scripts\semantic_worker.py \
  --request ../.tmp/semantic-request.json --out ../.tmp/semantic-response.json

# 手工聚合运行结果（仅供排查）
.venv\Scripts\python scripts\export_run_index.py --json-out ../.tmp/runs.json
```

- worker **不写** `desktop/src/**`；桌面端直接消费 sidecar 的投影。
- 单元结构：`{kind, uri, version, inputs, payload, warnings}`；`version` 是内容哈希（排除时间戳）。
- 失败时同一文件写 `{error: {code, stage, message, detail}}` 并以非 0 退出。
- 源的单一实现：用例/数据/Git/运行聚合都在 `scripts/semantic` 与 `export_run_index.py`，sidecar 只做缓存与增量。
- 扫描跳过 `*副本*.yaml|yml`、去除 BOM；`yaml_data` 标记可打在类或函数上。
- 分析器的 YAML 后端：项目环境有 PyYAML 就用它（可选 libyaml），只有 pytest 时退回
  `scripts/semantic/yaml_min.py` 的标准库子集解析器；块标量/锚点会按文件报错，不会让
  `hello` 之前的导入失败。
- 数据组的 `desc` / `sources` 是人工判断，放在 `test_data/group-meta.yaml`，键为 `相对 test_cases 的路径#group`；缺失条目只降级，不报错。
- 刷新不执行用例，`lastRun` 优先取 junit，其次继承 `engine/.tmp/snapshot-last-run.json`。
- 桌面端的 sidecar（`desktop/sidecar`）通过子进程调用上述脚本；协议与方法表见
  [`docs/sidecar-protocol.md`](../docs/sidecar-protocol.md)。sidecar 只依赖标准库，
  engine 的 pytest / YAML / Git 逻辑仍全部留在本目录。

## 测试用例编写

### 基本结构

```python
import pytest
from pages.baidu_page import BaiduPage
from logger import logger, log_step


def test_baidu_search(page):
    """测试百度搜索功能"""
    logger.info("开始测试百度搜索功能")

    baidu_page = BaiduPage(page)

    with log_step("打开百度首页"):
        baidu_page.open()

    with log_step("执行搜索"):
        baidu_page.search("Playwright")

    with log_step("验证搜索结果"):
        assert baidu_page.has_search_results()
        title = baidu_page.get_first_result_title()

    logger.info("百度搜索测试完成")
```

### 数据驱动测试

使用 YAML 数据文件驱动测试：

```python
import pytest
from pages.login_page import LoginPage
from data.yaml_cases_loader import load_yaml_file


def test_login_with_data(page, yaml_data):
    """使用数据驱动测试登录功能"""
    login_page = LoginPage(page)
    login_page.navigate()
    login_page.login(yaml_data["username"], yaml_data["password"])
    assert login_page.is_logged_in()
```

### 智能登录测试

使用智能登录功能进行测试：

```python
import pytest
from auth.smart_login import SmartLogin
from pages.dashboard_page import DashboardPage


def test_dashboard_access():
    """测试登录后访问仪表盘"""
    with SmartLogin(username="admin", password="password123") as (page, context):
        dashboard_page = DashboardPage(page)
        dashboard_page.navigate()
        assert dashboard_page.is_dashboard_displayed()
        assert "dashboard" in page.url.lower()
```

### API 测试

使用 API 客户端进行测试：

```python
import pytest
from api_client.client import APIClient


def test_api_endpoint(api_client):
    """测试 API 端点"""
    # 发送 GET 请求
    response = api_client.get("/api/test")
    # 验证状态码
    api_client.assert_status(response, 200)
    # 验证响应字段
    api_client.assert_field_exists(response, "data")
    # 验证响应时间
    api_client.assert_response_time(response, 2.0)
```

`tests/api/test_example.py` 是可直接参考的完整示例（CRUD、Schema 校验、链式断言、认证）。
它默认 **skip**：`api_base_url` 还是 `example.com` 模板域名时没有真实后端，
配好 `AUTOTEST_API_BASE_URL`（或改 `environments/{env}.yaml`）后自动启用：

```bash
AUTOTEST_API_BASE_URL=https://api.your-domain.com pytest tests/api -v
```

### 错误监控测试

使用错误监控装饰器捕获页面错误：

```python
import pytest
from monitoring.error_monitor import monitor_errors


def test_with_error_monitoring(page):
    """测试错误监控功能"""

    @monitor_errors(page=page, screenshot_on_error=True, screenshot_dir="./screenshots", raise_on_error=True)
    def test_login_flow():
        """测试登录流程"""
        page.goto("https://example.com/login")
        page.fill("#username", "testuser")
        page.fill("#password", "password")
        page.click("#login-button")
        page.wait_for_load_state("networkidle")

    test_login_flow()
```

## 配置管理

### 环境配置

在 `environments/` 目录下定义不同环境的配置：

- `base.yaml`：基础配置
- `alpha.yaml`：内测环境配置
- `beta.yaml`：公测环境配置
- `prod.yaml`：生产环境配置

### 环境变量

配置加载优先级（后者覆盖前者）：

```
environments/base.yaml  →  environments/{env}.yaml  →  环境变量/.env  →  命令行
```

环境变量只接受以下三类，其余系统变量（PATH/HOSTNAME/USERNAME 等）**不会**污染配置：

| 形式 | 示例 | 说明 |
|------|------|------|
| 带前缀 | `AUTOTEST_BASE_URL` | 推荐写法，最安全 |
| 带前缀+嵌套 | `AUTOTEST_BROWSER__HEADLESS=true` | 双下划线表示嵌套层级 |
| 与配置字段同名 | `BASE_URL` / `ENV` | 仅限已知字段名 |

常用变量：

| 环境变量 | 描述 | 默认值 |
|---------|------|-------|
| `ENV` / `AUTOTEST_ENV` | 运行环境（对应 `environments/{env}.yaml`） | `beta` |
| `AUTOTEST_BASE_URL` | 被测系统基础 URL | 取 YAML |
| `AUTOTEST_API_BASE_URL` | API 基础 URL | 取 YAML |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | 测试账号（别名映射到 `username`/`password`） | - |
| `AUTOTEST_BROWSER__HEADLESS` | 无头模式 | `false` |
| `AUTOTEST_BROWSER__TYPE` | 浏览器类型（chromium/webkit/firefox） | `chromium` |
| `AUTOTEST_TIMEOUTS__PAGE_LOAD` | 页面加载超时（毫秒） | `30000` |
| `AUTOTEST_TIMEOUTS__ELEMENT_WAIT` | 元素等待超时（毫秒） | `10000` |
| `AUTOTEST_LOG__LOG_LEVEL` | 日志级别 | `INFO` |
| `AUTOTEST_ALLURE__RESULTS_DIR` | Allure 结果目录（CI 用得上） | `output/allure-results` |
| `AUTOTEST_ALLURE__DEFAULT_SEVERITY` | 未标注用例的默认严重级别 | `normal` |
| `AUTOTEST_VIDEO_RECORDING` | 视频录制模式（off/failed/always） | `failed` |
| `AUTOTEST_ENABLE_NETWORK_TRACING` | 启用网络追踪（失败时保存 trace） | `true`（`environments/base.yaml`） |
| `AUTOTEST_DATABASE__HOST` / `__PORT` / `__NAME` / `__USER` / `__PASSWORD` | 数据库连接（`db` fixture 使用） | 空（未配置时 skip） |
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | 数据库的旧写法（仍兼容） | - |

> **只认 `AUTOTEST_` 前缀**：交给配置系统的变量必须写成 `AUTOTEST_` 前缀、
> 嵌套用双下划线（`AUTOTEST_BROWSER__HEADLESS`）。旧的裸名
> （`BROWSER_HEADLESS` / `LOG_LEVEL` / `ALLURE_RESULTS_DIR` …）会被直接忽略 ——
> 早期文档写的是裸名，导致「明明设了却不生效」。只有给外部工具读的变量
> （`PLAYWRIGHT_BROWSERS_PATH` / `HTTP_PROXY` / `CUSTOM_CA_BUNDLE`）保持原名。

命令行覆盖（优先级最高）：

```bash
pytest --env prod                          # 切换环境（会真正重新加载配置）
pytest --alluredir=/tmp/allure             # 临时指定报告目录（优先于配置）
```

> **配置热重载**：`settings.reload()` / `apply_overrides()` / `load_from_file()`
> 之后会通知订阅方（日志系统在这里重建 handler），因此切换 `--env` 后日志目录、
> 轮转参数、脱敏词表都会跟着更新，不再是导入时的快照。

> **配置约定**：YAML / 环境变量中的键名必须与 `src/config/settings.py` 的
> Pydantic 模型字段完全一致（小写下划线）。加载时会自动检测「疑似拼错」的键并
> 发出警告（例如把 `log` 写成 `logging`），避免配置静默失效。


## 报告生成

### Allure 报告

结果目录**只有一个来源**：`settings.allure.results_dir`（`environments/*.yaml`
或 `AUTOTEST_ALLURE__RESULTS_DIR` 覆盖）。`pyproject.toml` 不再硬编码
`--alluredir`，`tests/conftest.py` 在 `pytest_configure` 里把它注入给
allure-pytest；命令行显式传 `--alluredir` 时以命令行为准。

```bash
# 运行测试（结果目录由配置决定，默认 output/allure-results）
pytest

# CI 里换目录
AUTOTEST_ALLURE__RESULTS_DIR=reports/allure pytest

# 生成 / 查看报告
allure generate output/allure-results -o output/allure-report
allure open output/allure-report
```

`settings.allure` 的四个字段都真正生效：
`results_dir`（输出目录）、`auto_clean`（运行前清理旧结果）、
`default_severity`（未标注用例的默认级别）、`report_dir`（由
`scripts/generate_allure_report.py` 消费）。

### HTML 报告

```bash
# 运行测试并生成 HTML 报告
pytest --html=output/html/report.html
```

## 最佳实践

1. **页面对象设计**：
   - 每个页面创建单独的类
   - 页面元素使用统一的选择器管理
   - 封装页面操作方法

2. **测试用例组织**：
   - 按功能模块组织测试文件
   - 使用描述性的测试方法名
   - 添加适当的注释和文档

3. **数据管理**：
   - 使用 YAML 文件管理测试数据
   - 敏感数据使用环境变量
   - 动态数据使用数据生成器

4. **性能优化**：
   - 使用并行测试
   - 合理设置超时时间
   - 避免不必要的操作

5. **稳定性提升**：
   - 使用显式等待
   - 实现重试机制
   - 处理异常情况

6. **错误监控**：
   - 使用错误监控装饰器捕获页面错误
   - 合理设置错误过滤规则
   - 启用实时日志输出

7. **智能登录**：
   - 使用智能登录管理登录状态
   - 配置适当的缓存策略
   - 处理多环境和多用户场景

## 行为变更（容易踩到的语义修正）

| 变更 | 之前 | 现在 |
|------|------|------|
| `BasePage.is_disabled()` | 元素不存在时返回 `True`（"没这个按钮"被当成"按钮禁用"） | 元素不存在返回 `False`，只有存在且 `disabled` 才返回 `True` |
| `BasePage.download_file()` | `download.path()` 为 `None` 时返回 `None`，却标注 `-> str` | 抛 `DownloadError`，调用方立刻知道下载没落盘 |
| `is_storage_state_valid()` | `expires=-1`（Playwright 的 session cookie）判为过期 | session cookie 不再永久有效：默认 12h 上限，且校验 domain/path/账号/环境，超过 `.browser_cache` 总 TTL（默认 24h）即失效 |
| `LogConfig` / 缓存目录等模块常量 | 导入时快照，`--env` 切换后仍用旧值 | 实时代理，`reload()` 后自动跟随 |
| e2e `browser` fixture | 启动失败 `pytest.exit`，整个会话（含单元测试）终止 | 失败时 `pytest.skip`，只跳过 e2e |
| `video_recording` / `enable_network_tracing` | 配置项存在但无人消费 | e2e 真正录制/落 trace；缺 ffmpeg 时自动降级为不录制 |
| `db` fixture | 只读裸 `DB_*`，配置里没有该段 → 永远 skip | 读 `settings.database`（+ 旧变量兼容），未配置才 skip |
| `BasePage.text()` / `text_content()` / `attribute()` | 命中多个元素时抛 `strict mode violation`（`get_first_result_title()` 必挂） | 取 `locator.first`；需要全部文本用 `all_texts()` |
| `BasePage.is_checked()` | 元素不存在返回 `False`（"缺元素"被当成"未勾选"） | 抛 `ElementNotFoundError`，缺元素不再假通过 |
| `BasePage.frame_context()` 嵌套 | 在 Frame 上下文内再进一次会抛 `AttributeError` | 显式抛 `FrameContextUnsupportedError`；`title()` / `wait_for_url()` 同样受限 |
| `ScreenshotHelper` 的 `webp` | Playwright driver 直接拒绝 | 告警并回退 `png`；`screenshot_dir` / 格式运行期读配置 |
| `KeyRotator.rotate(env_files=None)` | 只告警仍换钥，存量 `ENC[...]` 永久不可解 | 默认拒绝；确认无存量密文需显式 `allow_orphan_ciphers=True` |
| `attach_file()` | 任意路径、无大小上限 | 仅项目根目录内、≤10MB，越界抛 `ValueError` |
| `apply_overrides()` | 每次调用清空历史覆盖，第二次把 `--env` 回滚 | 累加；需要重置用 `clear_overrides()` |
| `process_env_file()` | 加密失败的字段原样写出，仍打印"成功" | 任一敏感字段失败即不写出输出文件并非零退出 |

## 质量门禁

| 项 | 状态 | 说明 |
|----|------|------|
| 仓库根 `.github/workflows/ci.yml` | ✅ | `working-directory: engine`；lint → 类型检查 → 测试（py3.11/3.13）→ 归档 coverage / Allure；e2e 手动触发 |
| 仓库根 `.pre-commit-config.yaml` | ✅ | 在仓库根安装；ruff（lint+format）使用 `--config=engine/pyproject.toml`；mypy 在 `engine/` 下执行 |
| `requirements.lock` | ✅ | 由已验证 venv 生成，CI 用 `pip install -c requirements.lock` 约束版本 |
| `ruff check` | ✅ 0 error | `ruff format` 已全量刷平，CI 中为阻塞门禁 |
| `mypy src pages tests scripts` | ✅ 阻塞 | 0 error（133 files）；pre-commit 里保留为手动钩子，避免本机 mypy 版本漂移 |
| 测试 | ✅ | 收集 680 条；`pytest -m "not e2e and not network and not db"` → 638 passed / 39 skipped / 3 deselected，覆盖率 68.8%（门禁 60%） |
| 页面对象层覆盖 | ✅ | pages 63%：`base_page.py` 73%、`components/login_page.py` 98%、`support.py` 89% |

## 故障排查

### 常见问题

1. **浏览器启动失败**：
   - 检查 Playwright 是否已正确安装
   - 检查浏览器驱动是否匹配
   - 检查系统资源是否充足

2. **元素定位失败**：
   - 检查选择器是否正确
   - 检查页面是否完全加载
   - 检查元素是否在 iframe 中

3. **测试执行缓慢**：
   - 检查网络连接
   - 优化测试步骤
   - 减少不必要的操作

4. **环境配置问题**：
   - 检查 .env 文件配置
   - 检查环境变量是否正确设置
   - 检查配置文件格式

5. **登录失败**：
   - 检查用户名和密码是否正确
   - 检查登录流程是否改变
   - 检查登录缓存是否有效

### 日志分析

```bash
# 查看测试日志
cat logs/*.log

# 查看安全事件日志
cat logs/security.log
```

## CI/CD 集成

### GitHub Actions

```yaml
# .github/workflows/ci.yml
name: CI

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: engine
    steps:
      - uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -c requirements.lock -e ".[dev,db]"
          python -m playwright install --with-deps chromium
      - name: Run tests
        run: pytest -m "not e2e and not network and not db" --alluredir=output/allure-results
      - name: Generate Allure report
        run: allure generate output/allure-results -o output/allure-report
      - name: Upload Allure report
        uses: actions/upload-artifact@v4
        with:
          name: allure-report
          path: engine/output/allure-report
```

### GitLab CI

```yaml
# .gitlab-ci.yml
stages:
  - test
  - report

test:
  stage: test
  image: python:3.11
  before_script:
    - cd engine
  script:
    - pip install -e .[dev]
    - playwright install
    - pytest --alluredir=output/allure-results
  artifacts:
    paths:
      - engine/output/allure-results

report:
  stage: report
  image: frankescobar/allure-report-action
  before_script:
    - cd engine
  script:
    - allure generate output/allure-results -o output/allure-report
  artifacts:
    paths:
      - engine/output/allure-report
```

## 贡献指南

1. **Fork 项目**
2. **创建特性分支** (`git checkout -b feature/amazing-feature`)
3. **提交更改** (`git commit -m 'Add some amazing feature'`)
4. **推送到分支** (`git push origin feature/amazing-feature`)
5. **创建 Pull Request**

## 许可证

本项目采用 MIT 许可证。

## 联系我们

- 作者：chao
- 邮箱：178754558@qq.com

---

**注意**：本框架持续迭代中，如有任何问题或建议，欢迎提交 Issue 或 Pull Request。