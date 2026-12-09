# Config 模块文档

> 本文档与 `src/config/*.py` 的实际实现一一对应。修改配置行为时请同步更新本文。

## 模块概述

Config 模块负责为整个自动化测试框架提供统一配置，核心能力：

- **分层加载**：`base.yaml` → `{env}.yaml` → 环境变量 / `.env` → 命令行覆盖，后者覆盖前者
- **交互式初始化**：首次访问 `settings` 属性时才真正加载，导入模块无副作用（除加载 `.env`）
- **类型安全**：基于 Pydantic v2 校验，字段类型/日志级别等非法值在加载阶段即报错
- **拼写防护**：`extra="allow"` 保留环境扩展字段，同时对**递归**未知键做相似度告警，避免配置静默失效
- **凭据保护**：`password` / `api_secret_key` 等字段 `exclude=True`，不进入 `model_dump()` 与 `to_yaml()`
- **热重载**：`reload()` / `apply_overrides()` 支持运行期切换配置

## 导入约定

项目在 `pyproject.toml` 中声明了 `pythonpath = ["src", "."]`，因此统一这样导入：

```python
from config.settings import settings  # 全局单例
from config import AppConfig, ConfigManager  # 需要类型或自建实例时
from config.locators_i18n import get_text  # 国际化
```

独立脚本（不经 pytest）运行时需要自行补路径：

```python
import sys

sys.path.insert(0, "src")
from config.settings import settings
```

> 不要再使用历史上的 `from utils.config import ...`，该模块已不存在。

## 核心组件

### 1. ConfigManager（`settings`）

单例，负责聚合所有配置源。

| 方法 | 说明 |
|---|---|
| `initialize()` | 显式初始化（通常无需调用，属性访问会自动触发） |
| `get(path, default=None)` | 点号路径读取，如 `settings.get("browser.viewport.width")` |
| `apply_overrides(overrides_str)` | 应用命令行覆盖，如 `"env=prod,browser.headless=true"`；**多次调用累加**，同名键后一次覆盖前一次 |
| `clear_overrides()` | 清空全部命令行覆盖并热重载（回到"无覆盖"状态） |
| `load_from_file(config_path)` | 直接以指定 YAML **整份替换**当前配置（不合并 `base.yaml`） |
| `validate()` | 显式验证（初始化时已完成） |
| `to_yaml()` | 导出为可被 `yaml.safe_load` 回读的 YAML，凭据已排除（extra 段再做一次脱敏） |
| `reload()` | 清缓存并重新加载 |

行为约定：

- **单例线程安全**：类级 `threading.RLock` 保护单例创建与 `initialize/reload/apply_overrides/load_from_file`；`reload()` 内部会再次调用 `initialize()`，所以必须是可重入锁。
- **`get()` 走属性访问而非 `model_dump()`**：因此 `settings.get("password")` 能取到凭据（与 `settings.password` 一致），`settings.get("log")` 返回 `LogConfig` 模型而非字典。`extra` 字段若本身是 dict，下一段按 key 取值。
- **`apply_overrides()` 会自动重载**：配置已初始化时立即生效，调用方不要再手动 `reload()`。多次调用是**累加**语义：第二次 `apply_overrides("base_url=...")` 不会清掉第一次的 `env=prod`；需要重置请用 `clear_overrides()`。
- **旧的 `logging:` 段仍兼容**：与 `log:` 合并（`level` 自动映射为 `log_level`）并输出 Deprecation 告警；`base.yaml` 永远带 `log`，所以不能再按"`log` 不存在时才处理"的旧条件，否则环境文件里的 `logging` 会被静默吞掉。
- **`to_yaml()` 用 `model_dump(mode="json")` + `yaml.safe_dump`**：避免 `Path` 被序列化成 `!!python/object/apply:pathlib...` 标签导致无法回读。
- **`to_yaml()` 会对 extra 段再做一次脱敏**：`exclude=True` 只保护声明字段，`security` / `monitoring` 这类扩展段里的 `api_token` 等仍会明文导出，因此导出前统一过 `mask_dict_values`。
- **`load_from_file()` 也会提示疑似拼错的键**：模型是 `extra="allow"`，不检查的话 `browser.headles: true` 会被当扩展字段静默吞掉、用例按默认配置跑。
- **配置加载失败**会包装成 `RuntimeError: 配置加载失败: ...`，异常链保留原始 Pydantic 错误。

### 2. AppConfig

主配置模型，字段见下文「配置结构」。两个 ClassVar 常量决定环境变量行为：

- `ENV_PREFIX = "autotest_"`：带此前缀的变量一律采纳，嵌套用 `__`
- `UNSAFE_BARE_NAMES`：与操作系统变量撞名的裸名集合。真正可能撞名的（`username` / `env` / `path` / `home` / `hostname`…）**只从 `.env` 原始值读取**；`password` / `oauth_client_secret` / `api_secret_key` 不在其中，允许 CI 直接注入（`ADMIN_*` 别名仍可用）
- `OS_COLLIDING_BARE_NAMES`：上述「真撞名」子集，`from_env()` 对它只回读 `.env`，避免 Windows `USERNAME` 被当成测试账号
- `ENV_ALIASES`：白名单别名（`ADMIN_USERNAME`、`ADMIN_PASSWORD`、`API_SECRET_KEY`、`OAUTH_CLIENT_ID`、`OAUTH_CLIENT_SECRET`、`VISUAL_THRESHOLD`、`VISUAL_BASELINE_DIR`、`VISUAL_DIFF_DIR`、`SCREENSHOT_DIR`）

`extra="allow"` 允许环境特有扩展（如 `services` / `security` / `restrictions` / `worker_count`），这些字段不会被丢弃。

### 3. YamlLoader

- `load_environment(env="beta")`：加载 `environments/base.yaml` + `environments/{env}.yaml` 并深度合并
- 返回**深拷贝**，调用方修改嵌套字段不会污染 mtime 缓存
- 缓存按文件 `st_mtime` 失效；`clear_cache()` 手动清空
- 环境文件不存在时只加载 `base.yaml`（不报错）；`base.yaml` 缺失才抛 `FileNotFoundError`

### 4. EnvLoader（`import config` 时自动调用）

按 CI / 容器 / 操作系统 / CPU 情况，把优化建议写入 `os.environ`。

**调用时机**：`config/__init__.py` 在导入 `settings` 之前自动调用一次
`load_default()`，确保 `AUTOTEST_BROWSER__HEADLESS` 等变量赶在
`AppConfig.from_env()` 之前生效（此前只在自己的 `__main__` 里调用，
CI 自动 headless、自动 Allure 目录全部是空话）。重复调用是幂等的。

```python
# 通常不需要手动写：import config 时已经执行
from config.env_loader import load_default

load_default()
```

所有写入都用 `os.environ.setdefault`，显式设置的环境变量始终优先。

命名规则：凡是交给 `AppConfig` 消费的变量一律 `AUTOTEST_` 前缀；只有外部工具读取的变量（`HTTP_PROXY`、`PLAYWRIGHT_BROWSERS_PATH`、`CUSTOM_CA_BUNDLE`）和诊断标记（`CI_ENVIRONMENT`、`CONTAINER_ENVIRONMENT`）保持原名。

`.env` 由 `config.settings` 在导入时以 `override=False` 统一加载，`EnvLoader` 不重复加载；仅当显式设置 `ENV_FILE` 时补加载该文件（同样 `override=False`）。

### 5. I18nManager（`i18n_manager` / `get_text`）

- 内置 `zh` / `en` 默认映射，模块级常量不会被运行时加载污染（内部使用 `deepcopy`）
- `load_from_file(path)`：支持 `.json` / `.yaml` / `.yml`，同一文件只加载一次
- `load_from_directory(dir_path)`：按后缀过滤目录内文件，返回成功加载数
- `get_text(key, locale=None)`：未命中先回退默认语言（`zh`），仍未命中返回空字符串
- `set_default_locale(locale)` / `get_available_locales()` / `clear_cache()`（恢复默认映射）

模块导入时会尝试加载 `config/locales/`、`config/locators_i18n.json`、`config/locators_i18n.yaml`；这些路径当前项目不存在，属于空操作，需要时自行调用 `load_from_file()`。

## 配置结构

### 顶层字段（AppConfig）

| 分组 | 字段 | 默认值 |
|---|---|---|
| 运行时 | `env` | `"beta"` |
| | `debug` | `False` |
| 服务端点 | `base_url` | `""` |
| | `api_base_url` | `""` |
| | `login_url` | `""` |
| 子配置 | `project` / `timeouts` / `browser` / `allure` / `log` / `visual` / `resource_cleanup` | 见下 |
| 行为开关 | `selector_strategy` | `"lenient"` |
| | `video_recording` | `"failed"`（`always` / `failed` / `off`） |
| | `enable_network_tracing` | `False` |
| 登录与缓存 | `login_enabled` | `True` |
| | `login_success_selector` | `None` |
| | `login_timeout` | `10000` |
| | `auth_cookie_names` | `["sessionid", "token", "auth_token", "jwt"]` |
| | `browser_state_cache_enabled` | `True` |
| 凭据（`exclude=True`） | `username` / `password` / `api_secret_key` / `oauth_client_secret` | `None` |
| 凭据（可导出） | `oauth_client_id` | `None` |

> `password` 等是**普通字符串**，不是 `SecretStr`，直接用 `settings.password`，没有 `get_secret_value()`。它们只是被 `exclude=True` 挡在序列化之外。
>
> 配置层**不做任何解密**：`.env` 里写什么，`settings.password` 就是什么。若存的是加密串，需要自行经 `security` 模块解密后再使用（`SecureEnvLoader` 识别的是 `ENC[...]` 格式）。

### ProjectConfig

| 字段 | 默认值 | 说明 |
|---|---|---|
| `name` | `"auto_test"` | 项目名 |
| `root` | `PROJECT_ROOT` | 相对路径按 `PROJECT_ROOT` 解析（`base.yaml` 写的是 `"."`） |
| `version` | `"0.1.0"` | 版本号 |

### TimeoutsConfig（毫秒）

`page_load=30000`、`element_wait=10000`、`api=15000`、`navigation=30000`

### BrowserConfig

| 字段 | 默认值 | 说明 |
|---|---|---|
| `type` | `"chromium"` | `chromium` / `firefox` / `webkit` |
| `headless` | `False` | 无头模式 |
| `enable_js` | `True` | 启用 JavaScript |
| `permissions` | `["geolocation", "notifications", "clipboard-read"]` | 授权列表 |
| `locale` | `"zh-CN"` | 语言区域 |
| `geolocation` | `GeolocationConfig` | `latitude` / `longitude` |
| `viewport` | `ViewportConfig` | `width=1920` / `height=1080` |
| `auth_dir` | `"output/auth_dir"` | 登录态目录 |
| `cache_dir` | `".browser_cache"` | 浏览器状态缓存 |
| `slow_mo` | `0` | 每步延迟（毫秒） |
| `args` | `[]` | 额外启动参数 |

> 实际启动浏览器请走 `core.browser_launcher.launch_browser()`，不要在业务代码里直接 `browser_type.launch()`。

### AllureConfig

`auto_clean=True`、`results_dir="output/allure-results"`、`report_dir="output/allure-report"`、`default_severity="normal"`

### VisualConfig

`baseline_dir="test_data/visual/baseline"`、`diff_dir="test_data/visual/diff"`、`screenshot_dir="output/screenshots"`、`threshold=0.92`、`algorithm="ssim"`

> `AppConfig.screenshot_dir` / `visual_baseline_dir` / `visual_diff_dir` / `visual_threshold` 是**只读 property**，转发到 `visual.*`。配置 YAML 里必须写 `visual.screenshot_dir`，写顶层 `screenshot_dir:` 只会变成一个无效的 extra 字段。

### ResourceCleanupConfig

`timeout=5`（秒）、`max_memory_mb=1024`

### LogConfig

| 字段 | 默认值 | 说明 |
|---|---|---|
| `log_dir` | `PROJECT_ROOT / "logs"` | 相对路径按 `PROJECT_ROOT` 解析 |
| `log_level` | `"INFO"` | 大小写不敏感，非法值直接报错；兼容 YAML 里的 `level:` 别名 |
| `log_file` | `"auto_test.log"` | 日志文件名 |
| `backup_count` | `7` | 历史文件保留数 |
| `max_bytes` | `10485760` | 单文件上限（10MB） |
| `perf_max_bytes` | `5242880` | 性能日志上限（5MB） |
| `enable_colors` | `False` | 控制台着色（`ColoredFormatter`，已接线） |
| `enable_emergency_response` | `False` | 紧急响应 |
| `quiet` | `False` | 安静模式 |
| `replace_main_with_filename` | `True` | 日志中 `__main__` 替换为文件名 |
| `structured` | `False` | 文件日志输出 JSON（`JSONFormatter`，已接线；异常进 `exception` 字段） |

`LogConfig.SENSITIVE_KEYS` 提供脱敏字段名集合，供 `masking` 复用。

## 环境变量

### 优先级

```
默认值 < base.yaml < {env}.yaml < 环境变量（裸名 < ADMIN_* < AUTOTEST_*）< 命令行覆盖
```

`AUTOTEST_*` 稳定压过 `ADMIN_*` 与裸名，不依赖 `os.environ` 遍历顺序。

### 三种可被接受的写法

```env
# 1) 推荐：AUTOTEST_ 前缀，嵌套用双下划线
AUTOTEST_BASE_URL=https://example.com
AUTOTEST_BROWSER__HEADLESS=true
AUTOTEST_TIMEOUTS__PAGE_LOAD=60000

# 2) 显式别名（主要用于凭据）
ADMIN_USERNAME=admin
ADMIN_PASSWORD=secret123
API_SECRET_KEY=api_key_123

# 3) 与顶层字段同名（等价写法，前缀写法优先级更高）
BASE_URL=https://example.com
BROWSER__HEADLESS=true
```

`.env` 与 `environments/` 都在项目根目录。`.env` 由 `settings` 在导入时以 `override=False` 加载 —— 真实环境变量优先于 `.env`。

### 边界规则

- **空值 = 未配置**：`AUTOTEST_LOGIN_SUCCESS_SELECTOR=`（空串）/ 纯空白 / `null` / `none` 都解析为 `None`，直接跳过，不覆盖已有值。
- **子配置不接受裸字符串**：Linux 桌面常见的 `BROWSER=/usr/bin/firefox` 会被忽略，不会把整个 `browser` 配置变成字符串导致加载崩溃。
- **系统变量不污染配置**：`USERNAME` / `PATH` / `HOSTNAME` 等即使与字段同名也不采纳（`USERNAME` 只从 `.env` 原始值读取，避免把系统登录名当成测试账号）。
- **拼写错误会告警**：`AUTOTEST_BROWSER__HEADLES=true` 会提示 `'browser.headles' 是否应为 'browser.headless'？`，但值本身仍以 extra 字段存在，业务读取 `headless` 不受影响 —— 看到告警请修正拼写。

### 环境名优先级

```
--env（pytest 参数） > AUTOTEST_ENV > 进程 ENV > .env 的 ENV > beta
```

若选中的环境没有对应 `environments/{env}.yaml`，会回退到 `beta` 并发出 `UserWarning`（例如 shell 的 `ENV=/etc/profile`）。

推荐始终用 `AUTOTEST_ENV` 显式指定，避免与系统 `ENV` 变量混淆。

## YAML 配置

配置文件位于 `environments/`：

| 文件 | 用途 |
|---|---|
| `base.yaml` | 所有环境共享的基础配置 |
| `beta.yaml` | 本地开发（默认环境） |
| `alpha.yaml` | 预发布 / staging |
| `prod.yaml` | 生产（只读，禁止 UI 测试） |

新增环境只需添加 `environments/{name}.yaml`，然后 `AUTOTEST_ENV={name}` 或 `pytest --env {name}`。

`base.yaml` 片段：

```yaml
project:
  name: "auto_test"
  root: "."                 # 相对路径，由 PROJECT_ROOT 解析
  version: "0.1.0"

timeouts:                   # 单位：毫秒
  page_load: 30000
  element_wait: 10000
  api: 15000
  navigation: 30000

browser:
  type: "chromium"
  headless: false
  viewport:
    width: 1920
    height: 1080

log:
  log_level: "info"         # 或写 level:（兼容别名）
  log_file: "auto_test.log"

visual:
  screenshot_dir: output/screenshots
  threshold: 0.92

video_recording: "failed"   # always / failed / off
```

`beta.yaml` 片段（只写与 base 不同的部分）：

```yaml
base_url: "https://dev.example.com"
api_base_url: "https://api-dev.example.com"
login_url: "https://dev.example.com/login"

timeouts:
  page_load: 45000          # 开发环境网络较慢

log:
  log_level: "debug"
```

环境特有的非模型字段（如 `services.mock_server_port`）会被 `extra="allow"` 保留，用 `settings.get("services.mock_server_port")` 读取。

## 使用示例

### 基本读取

```python
from config.settings import settings

print(settings.env)  # beta
print(settings.base_url)  # https://dev.example.com
print(settings.browser.viewport.width)  # 1920
print(settings.get("browser.viewport.width"))  # 1920（点号路径等价）
print(settings.get("log"))  # LogConfig 模型
print(settings.get("nope.deep", "fallback"))  # fallback
```

### 命令行覆盖与热重载

```python
settings.apply_overrides("env=prod,browser.headless=true")
# 已初始化时会自动 reload，无需再调 settings.reload()
settings.apply_overrides("base_url=https://staging.example.com")  # 累加：env=prod 仍然有效
settings.clear_overrides()  # 清空覆盖并回到配置文件/环境变量

settings.reload()  # 配置文件被外部修改后手动热重载
print(settings.to_yaml())  # 凭据字段不会出现在输出里
```

pytest 侧通过 `tests/conftest.py` 的 `--env` 参数接入：

```bash
pytest --env alpha
```

### 环境自适应是自动的

```python
import config  # EnvLoader 已在导入 settings 之前执行

from config import settings

print(settings.browser.headless)  # CI 环境下为 True（显式设置的环境变量优先）
```

### 自检

```bash
PYTHONPATH=src python -m config.settings
```

会打印当前环境、URL、浏览器、超时、日志目录与截图目录。

## EnvLoader 会设置什么

所有建议均通过 `setdefault` 写入，**用户显式设置的值优先**。

> 优先级：**真实环境变量 > `.env` > 本节的自适应默认值**。
> `EnvLoader` 会先把默认 `.env` 以 `override=False` 装进 `os.environ`，再写
> 这些默认值；否则 CI 里永远无法用 `.env` 关掉 headless（历史 bug）。

| 检测项 | 设置的变量 |
|---|---|
| CI（GitHub Actions / GitLab / Jenkins / Travis / CircleCI / Bitbucket / TeamCity / Azure / 通用 `CI`） | `CI_ENVIRONMENT`、`AUTOTEST_BROWSER__HEADLESS=true`、`AUTOTEST_VIDEO_RECORDING=failed`、`AUTOTEST_ENABLE_NETWORK_TRACING=false`；GitHub 额外 `AUTOTEST_ALLURE__RESULTS_DIR`，GitLab 额外 `AUTOTEST_ALLURE__RESULTS_DIR` 与 `PLAYWRIGHT_BROWSERS_PATH` |
| 容器（`DOCKER_CONTAINER` / `KUBERNETES_SERVICE_HOST` / `CONTAINERIZED` / `/.dockerenv`） | `CONTAINER_ENVIRONMENT=true`、`AUTOTEST_BROWSER__HEADLESS=true`、`AUTOTEST_BROWSER__ENABLE_JS=true`；内存 < 2GB 时 `AUTOTEST_RESOURCE_CLEANUP__TIMEOUT` / `AUTOTEST_RESOURCE_CLEANUP__MAX_MEMORY_MB` |
| 调试（`DEBUG` / `PYTEST_DEBUG` / `TEST_DEBUG`） | `AUTOTEST_LOG__LOG_LEVEL=debug`、`AUTOTEST_BROWSER__HEADLESS=false`、`AUTOTEST_VIDEO_RECORDING=always` |
| Windows | `PLAYWRIGHT_BROWSERS_PATH`（默认 playwright 缓存目录）、`BASE_URL` / `API_BASE_URL` 反斜杠转正斜杠 |
| 代理 | `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 缺协议时补 `http://` |
| 企业 CA | `CUSTOM_CA_BUNDLE`（来自 `REQUESTS_CA_BUNDLE` / `SSL_CERT_FILE` / 系统证书路径）；`APIClient` 会把它作为 `requests` 的 `verify` |
| 离线（`NO_INTERNET` / `AIRGAPPED` / `OFFLINE_MODE`） | `AUTOTEST_ENABLE_NETWORK_TRACING=false`、`AUTOTEST_VIDEO_RECORDING=off` |

`psutil` 缺失时，CPU 与内存相关的优化自动跳过。**不会**按操作系统覆盖 `browser.type`。

> 已移除的"看起来能配、实际无人读取"的项：`AUTOTEST_PRESERVE_CONTEXT_ON_FAILURE`
> 与 `AUTOTEST_WORKER_COUNT`。并发度请显式用 `pytest -n`；CPU 检测结果只写
> debug 日志作为建议值。

## 国际化

内置默认映射：

| key | zh | en |
|---|---|---|
| `login.username` | 用户名 | Username |
| `login.password` | 密码 | Password |
| `login.submit` | 登录 | Sign in |
| `dashboard.title` | 控制台 | Dashboard |

```python
from config.locators_i18n import get_text, i18n_manager

get_text("login.submit")  # 登录（默认 zh）
get_text("login.submit", locale="en")  # Sign in
get_text("missing.key")  # ""

i18n_manager.load_from_file("locales/extra.yaml")
i18n_manager.load_from_directory("locales")
i18n_manager.clear_cache()  # 恢复内置默认值
```

自定义文件格式：

```yaml
zh:
  login.submit: "立即登录"
en:
  login.submit: "Log in now"
```

## 常见坑

| 现象 | 原因 / 正确做法 |
|---|---|
| 设了 `BROWSER_HEADLESS=true` 但不生效 | 旧裸名已被 `from_env()` 拒收，改用 `AUTOTEST_BROWSER__HEADLESS=true` |
| 设了顶层 `SCREENSHOT_DIR` 不生效 | 它是只读 property，读 `visual.screenshot_dir`；环境变量用别名 `SCREENSHOT_DIR`（映射到 `visual.screenshot_dir`），YAML 写 `visual.screenshot_dir` |
| `AUTOTEST_SCREENSHOT_DIR` 不生效 | 前缀写法会落到顶层字段，而顶层没有该字段；应写 `AUTOTEST_VISUAL__SCREENSHOT_DIR` |
| `settings.password` 为 `None` 但 `.env` 里明明有 | `PASSWORD` 属高风险裸名，只从 `.env` 原始值读取；确认键名是 `PASSWORD` 或改用 `ADMIN_PASSWORD` |
| `settings.password` 拿到一长串密文 | 配置层不解密，原样返回；`ENC[...]` 走 `security.SecureEnvLoader` 解密，其他前缀需自行处理 |
| 改了 `.env` 但配置没变 | `.env` 以 `override=False` 加载，真实环境变量优先；且 `settings` 已初始化，需要 `reload()` |
| 环境名似乎没生效 | 检查 `environments/{name}.yaml` 是否存在，否则会静默回退 `beta` 并给出告警 |
| 配置项写了但读不到 | 看启动时的拼写告警；`extra="allow"` 会把拼错的值当额外字段保留，不报错 |
| 空字符串覆盖不掉旧值 | 这是设计行为：空值 = 未配置 |

## 依赖

| 包 | 用途 |
|---|---|
| `pydantic>=2.0` | 配置模型与校验 |
| `python-dotenv>=1.0` | `.env` 加载 |
| `pyyaml>=6.0` | YAML 解析 / 导出 |
| `psutil`（可选） | CPU 核心数与内存检测，缺失时跳过 |

## 总结

- 配置键统一 **小写 + 下划线**，必须与 `AppConfig` 字段名一致
- 环境变量优先用 **`AUTOTEST_` 前缀 + 双下划线嵌套**
- 凭据走 `ADMIN_*` 或 `AUTOTEST_*`，不要依赖系统同名变量
- 修改配置行为后同步更新本文与 `tests/unit/test_config.py`
